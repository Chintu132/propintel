"""The approval queue: follow-ups the analyst proposed, waiting for a person to approve or reject.

Approving a proposal only records the decision. Nothing is sent, scheduled or changed anywhere else.
A visitor sees and decides only the proposals made in their own session.
"""
import json
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

DECISIONS = {"approve": "approved", "reject": "rejected"}
COLUMNS = ("proposal_id", "trace_id", "created_at", "property_id", "property_name", "action", "reason",
           "evidence_ids", "status", "decided_at", "decision_note")


class ProposalError(ValueError):
    """The decision can't be made (not found, not this session, or already decided)."""


def _connect(dsn):
    return psycopg.connect(dsn, connect_timeout=3, options="-c statement_timeout=3000")


def _row(values):
    row = dict(zip(COLUMNS, values))
    for key in ("proposal_id", "trace_id"):
        row[key] = str(row[key])
    for key in ("created_at", "decided_at"):
        row[key] = row[key].isoformat() if row[key] else None
    return row


def insert(conn, trace_id, session_id, proposals):
    """Save the proposals from one answered question. Runs inside the caller's transaction."""
    saved = []
    for item in proposals:
        proposal_id = uuid4()
        conn.execute(
            "INSERT INTO app.ai_proposals (proposal_id, trace_id, session_id, property_id, property_name, action, "
            "reason, evidence_ids) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (proposal_id, trace_id, session_id, item["property_id"], item["property_name"], item["action"],
             item["reason"], Jsonb(item["evidence_ids"], dumps=json.dumps)))
        saved.append({**item, "proposal_id": str(proposal_id), "status": "pending"})
    return saved


def for_session(dsn, session_id: UUID, limit=20):
    """The newest proposals made in this session."""
    with _connect(dsn) as conn:
        rows = conn.execute(
            f"SELECT {', '.join(COLUMNS)} FROM app.ai_proposals WHERE session_id = %s "
            "ORDER BY created_at DESC LIMIT %s", (session_id, limit)).fetchall()
    return [_row(r) for r in rows]


def decide(dsn, session_id: UUID, proposal_id: UUID, decision: str, note: str | None = None):
    """Approve or reject one pending proposal from this session. Returns the updated proposal."""
    if decision not in DECISIONS:
        raise ProposalError("decision must be approve or reject")
    with _connect(dsn) as conn:
        row = conn.execute(
            "UPDATE app.ai_proposals SET status = %s, decided_at = now(), decision_note = %s "
            f"WHERE proposal_id = %s AND session_id = %s AND status = 'pending' RETURNING {', '.join(COLUMNS)}",
            (DECISIONS[decision], note, proposal_id, session_id)).fetchone()
    if row is None:
        raise ProposalError("No pending proposal with that id in this session")
    return _row(row)
