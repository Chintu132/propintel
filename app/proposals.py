"""Proposed actions: the analyst or a person drafts one, a person approves or rejects it, and both are recorded.

Approval only records the decision. Nothing outside this app is changed.
"""
from uuid import uuid4

import psycopg

from app.peers import PLAYBOOK

ALLOWED = {play.id: play.title for play in PLAYBOOK}  # the only actions that can be proposed
MAX_PER_SESSION = 20
MAX_PER_DAY = 1000


class ProposalError(ValueError):
    """The request can't be done. `status` is the HTTP status to answer with."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _row(row):
    pid, created, source, action, property_id, month, evidence, status, decided = row
    return {"proposal_id": str(pid), "created_at": created.isoformat(), "source": source, "action": action,
            "title": ALLOWED.get(action, action), "property_id": property_id, "month": month, "evidence_ids": evidence,
            "status": status, "decided_at": decided.isoformat() if decided else None}


_COLUMNS = "proposal_id, created_at, source, action, property_id, month, evidence_ids, status, decided_at"


class Proposals:
    def __init__(self, writer_dsn):
        self.dsn = writer_dsn

    def _run(self, work):
        if not self.dsn:
            raise ProposalError(503, "The action log is not available.")
        try:
            with psycopg.connect(self.dsn, connect_timeout=5, options="-c statement_timeout=3000") as conn:
                return work(conn)
        except psycopg.Error:
            raise ProposalError(503, "The action log is not available.") from None

    def create(self, session_id, source, action, property_id, month, evidence_ids):
        """Save a draft. The same open draft is returned instead of being saved twice."""
        if action not in ALLOWED:
            raise ProposalError(422, "That action is not on the allowed list: " + ", ".join(ALLOWED) + ".")
        if not evidence_ids:
            raise ProposalError(422, "A proposed action needs at least one evidence id.")

        def work(conn):
            mine, today = conn.execute(
                "SELECT count(*) FILTER (WHERE session_id = %s), count(*) FROM ops.proposed_action "
                "WHERE created_at > now() - interval '1 day'", (session_id,)).fetchone()
            if mine >= MAX_PER_SESSION or today >= MAX_PER_DAY:
                raise ProposalError(429, "Too many proposed actions today. Try again tomorrow.")
            key = uuid4()
            made = conn.execute(
                "INSERT INTO ops.proposed_action (proposal_id, session_id, source, action, property_id, month, evidence_ids) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING", (
                    key, session_id, source, action, property_id, month, list(evidence_ids))).rowcount
            if made:
                conn.execute("INSERT INTO ops.action_audit (proposal_id, event, session_id) VALUES (%s, 'proposed', %s)",
                             (key, session_id))
            return _row(conn.execute(
                f"SELECT {_COLUMNS} FROM ops.proposed_action WHERE session_id = %s AND action = %s AND property_id = %s "
                "AND month = %s AND status = 'proposed'", (session_id, action, property_id, month)).fetchone())
        return self._run(work)

    def decide(self, session_id, proposal_id, decision):
        """Approve or reject once. Only the session that owns the draft can decide."""
        def work(conn):
            row = conn.execute(
                f"UPDATE ops.proposed_action SET status = %s, decided_at = now() WHERE proposal_id = %s AND session_id = %s "
                f"AND status = 'proposed' RETURNING {_COLUMNS}", (decision, proposal_id, session_id)).fetchone()
            if row is None:
                known = conn.execute("SELECT status FROM ops.proposed_action WHERE proposal_id = %s AND session_id = %s",
                                     (proposal_id, session_id)).fetchone()
                if known:
                    raise ProposalError(409, f"This action was already {known[0]}.")
                raise ProposalError(404, "No such proposed action in this session.")  # another session's drafts look the same
            conn.execute("INSERT INTO ops.action_audit (proposal_id, event, session_id) VALUES (%s, %s, %s)",
                         (proposal_id, decision, session_id))
            return _row(row)
        return self._run(work)

    def mine(self, session_id):
        def work(conn):
            rows = conn.execute(f"SELECT {_COLUMNS} FROM ops.proposed_action WHERE session_id = %s ORDER BY created_at DESC LIMIT 50",
                                (session_id,)).fetchall()
            return [_row(r) for r in rows]
        return self._run(work)
