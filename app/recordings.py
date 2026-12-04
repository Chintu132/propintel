"""Pin good live answers so they can be shown as recorded demos when live AI is off.

Usage (needs PROPINTEL_WRITER_DSN):
    python -m app.recordings list          answered traces, newest first
    python -m app.recordings pin <trace_id>
    python -m app.recordings unpin <trace_id>
"""
import argparse
import os
import sys
from uuid import UUID

import psycopg

from app.config import dsn_from_env


def _connect(dsn):
    if not dsn:
        raise SystemExit("Set PROPINTEL_WRITER_DSN first.")
    return psycopg.connect(dsn, connect_timeout=3, options="-c statement_timeout=3000")


def pinned(dsn):
    """Pinned answers, oldest pin first, in the same shape as a live /api/ask answer."""
    try:
        with _connect(dsn) as conn:
            rows = conn.execute(
                "SELECT trace_id, question, answer_markdown, evidence, chart, follow_ups, usage, pinned_at "
                "FROM app.ai_turns WHERE pinned_at IS NOT NULL ORDER BY pinned_at, trace_id").fetchall()
    except (psycopg.Error, SystemExit):
        return []
    return [{"mode": "recorded", "trace_id": str(t), "question": q, "answer_markdown": a, "evidence": e,
             "chart": c, "follow_ups": f, "usage": u, "pinned_at": p.isoformat()}
            for t, q, a, e, c, f, u, p in rows]


def pin(dsn, trace_id, on=True):
    """Pin (or unpin) an answered trace. Only answers whose numbers were all verified can be pinned."""
    with _connect(dsn) as conn:
        if on:
            done = conn.execute(
                "UPDATE app.ai_turns SET pinned_at = now() WHERE trace_id = %s AND status = 'answered' "
                "AND pinned_at IS NULL RETURNING trace_id", (trace_id,)).fetchone()
        else:
            done = conn.execute("UPDATE app.ai_turns SET pinned_at = NULL WHERE trace_id = %s RETURNING trace_id",
                                (trace_id,)).fetchone()
        return done is not None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["list", "pin", "unpin"])
    parser.add_argument("trace_id", nargs="?", type=UUID)
    args = parser.parse_args(argv)
    dsn = dsn_from_env("PROPINTEL_WRITER_DSN")
    if args.action == "list":
        with _connect(dsn) as conn:
            for trace_id, created, question, status, pinned_at in conn.execute(
                    "SELECT trace_id, created_at, question, status, pinned_at FROM app.ai_turns "
                    "WHERE status = 'answered' ORDER BY created_at DESC LIMIT 30"):
                print(trace_id, created.strftime("%Y-%m-%d %H:%M"), "PINNED" if pinned_at else "      ", question[:70])
        return 0
    if args.trace_id is None:
        parser.error("trace_id is required")
    changed = pin(dsn, args.trace_id, args.action == "pin")
    print("done" if changed else "nothing changed (unknown id, not an answered trace, or already in that state)")
    return 0 if changed else 1


if __name__ == "__main__":
    sys.exit(main())
