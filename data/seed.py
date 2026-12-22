"""Load the synthetic Northwind Residential portfolio into PostgreSQL.

Run `python -m data.seed --reset-demo`. It rebuilds the analytics schema contents and
reloads the data, so it is safe to run again. It never creates or changes roles, and it
leaves the roles and their grants alone.

Set PROPINTEL_ADMIN_DSN to use a full connection string (for a hosted database).
Without it the local development database is used.
"""
import argparse
from functools import lru_cache
import hashlib
import os
import sys
from datetime import timedelta
from pathlib import Path

import psycopg
from psycopg import sql

from app import triage
from app.config import dsn_from_env
from data import tickets as inbox
from data.generate import IDENTITY, TABLES, fingerprint, generate

ROOT = Path(__file__).resolve().parents[1]


def admin_connection():
    # PROPINTEL_DB_NAME, when set, points this at a different database on the same server.
    dsn = dsn_from_env("PROPINTEL_ADMIN_DSN")
    if dsn:
        return psycopg.connect(dsn, connect_timeout=15)
    return psycopg.connect(
        host="127.0.0.1", hostaddr="127.0.0.1",
        port=int(os.getenv("PROPINTEL_DB_PORT", "55432")),
        dbname="propintel", user="propintel_admin",
        password=os.getenv("PROPINTEL_ADMIN_PASSWORD", "propintel-local-admin"),
        connect_timeout=3,
    )


def run_file(connection, name):
    connection.execute((ROOT / "sql" / name).read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def sorted_tickets():
    """The synthetic inbox after triage by the rules and the trained model. No LLM is used here."""
    rows = []
    for t in inbox.tickets():
        d = triage.classify(t["text"])
        month_end = (t["opened_on"].replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        rows.append((t["id"], t["property_id"], t["opened_on"], month_end, triage.redact(t["text"]), d.category, d.topic,
                     d.urgent, d.queue, d.decided_by, d.confidence, d.reason))
    return rows


def load_tickets(connection):
    """Replace the demo inbox. Other ops tables are left alone."""
    run_file(connection, "006_ops.sql")
    rows = sorted_tickets()
    mark = hashlib.sha256(repr(rows).encode()).hexdigest()[:16]
    if connection.execute("SELECT identity, fingerprint FROM ops.ticket_set").fetchall() == [(inbox.IDENTITY, mark)]:
        return
    connection.execute("TRUNCATE ops.ticket, ops.ticket_set")
    with connection.cursor().copy("COPY ops.ticket FROM STDIN") as writer:
        for row in rows:
            writer.write_row(row)
    connection.execute("INSERT INTO ops.ticket_set (identity, fingerprint) VALUES (%s, %s)", (inbox.IDENTITY, mark))


def seed(connection, tables=None):
    """Rebuild the analytics tables and views, then load the data."""
    tables = tables or generate()
    with connection.transaction():
        connection.execute("SET LOCAL statement_timeout = '300s'")
        connection.execute("SELECT pg_advisory_xact_lock(260102)")
        run_file(connection, "002_schema.sql")
        for table in TABLES:
            with connection.cursor().copy(
                sql.SQL("COPY {} FROM STDIN").format(sql.Identifier("analytics", table))
            ) as writer:
                for row in tables[table]:
                    writer.write_row(row)
        connection.execute(
            "INSERT INTO analytics.dataset (identity, fingerprint) VALUES (%s, %s)",
            (IDENTITY, fingerprint(tables)),
        )
        run_file(connection, "003_semantic_views.sql")
        run_file(connection, "005_ai_budget.sql")
        load_tickets(connection)
    connection.execute("ANALYZE")


def create_database(base_dsn, name):
    """Make a fresh database next to the current one, with the same logins and grants as sql/001.

    The current database is only used to run CREATE DATABASE; nothing in it is changed.
    """
    base = psycopg.conninfo.conninfo_to_dict(base_dsn)
    if base.get("dbname") == name:
        sys.exit(f"Refusing: {name} is the database the current release uses.")
    with psycopg.connect(base_dsn, connect_timeout=15, autocommit=True) as conn:
        roles = {r for (r,) in conn.execute(
            "SELECT rolname FROM pg_roles WHERE rolname IN ('propintel_reader', 'propintel_writer')")}
        if roles != {"propintel_reader", "propintel_writer"}:
            sys.exit("Refusing: the propintel_reader and propintel_writer logins don't exist on this server.")
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
        if not exists:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            print(f"Created database {name}")
    target = psycopg.conninfo.make_conninfo(**{**base, "dbname": name})
    with psycopg.connect(target, connect_timeout=15) as conn:
        db = sql.Identifier(name)
        conn.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(db))
        conn.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO propintel_reader, propintel_writer").format(db))
        conn.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
        conn.execute("CREATE SCHEMA IF NOT EXISTS analytics")
        conn.execute("GRANT USAGE ON SCHEMA analytics TO propintel_reader")


ACTION = "proposal_id, session_id, created_at, source, action, property_id, month, evidence_ids, status, decided_at"


def keep_ai_records(base_dsn, old, new):
    """Copy AI spending, today's question counts, pinned answers, and proposed actions with their audit history.

    A release then can't reset the spending caps or lose a decision. It can run again to pick up what changed since."""
    base = psycopg.conninfo.conninfo_to_dict(base_dsn)
    connect = lambda name: psycopg.connect(psycopg.conninfo.make_conninfo(**{**base, "dbname": name}), connect_timeout=15)
    with connect(old) as source, connect(new) as target:
        # Money still reserved in the old database counts as spent here, to be safe.
        budget = source.execute("SELECT period_kind, period_start, spent_micro + reserved_micro FROM app.ai_budget").fetchall()
        usage = source.execute("SELECT session_id, day, questions FROM app.ai_session_usage "
                               "WHERE day >= (now() AT TIME ZONE 'utc')::date").fetchall()
        names = ("trace_id, session_id, created_at, question, status, answer_markdown, evidence::text, chart::text, "
                 "follow_ups::text, steps::text, usage::text, pinned_at")
        pinned = source.execute(f"SELECT {names} FROM app.ai_turns WHERE pinned_at IS NOT NULL").fetchall()
        # Releases from before the approvals feature have no such tables.
        actions, audit = [], []
        if source.execute("SELECT to_regclass('ops.action_audit') IS NOT NULL").fetchone()[0]:
            source.execute("LOCK TABLE ops.proposed_action, ops.action_audit IN SHARE MODE")  # both tables from the same moment
            actions = source.execute(f"SELECT {ACTION} FROM ops.proposed_action").fetchall()
            audit = source.execute("SELECT proposal_id, event, session_id, at FROM ops.action_audit ORDER BY audit_id").fetchall()
        with target.cursor() as cur:
            cur.executemany(f"INSERT INTO ops.proposed_action ({ACTION}) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                            "ON CONFLICT (proposal_id) DO UPDATE SET status = excluded.status, decided_at = excluded.decided_at "
                            "WHERE proposed_action.status = 'proposed'", actions)
            # An event happens at most once per proposal, so a second copy adds only the new ones.
            cur.executemany("INSERT INTO ops.action_audit (proposal_id, event, session_id, at) SELECT %s, %s, %s, %s "
                            "WHERE NOT EXISTS (SELECT 1 FROM ops.action_audit WHERE proposal_id = %s AND event = %s)",
                            [(*row, row[0], row[1]) for row in audit])
            cur.executemany(
                "INSERT INTO app.ai_budget (period_kind, period_start, spent_micro) VALUES (%s, %s, %s) "
                "ON CONFLICT (period_kind, period_start) DO UPDATE "
                "SET spent_micro = greatest(ai_budget.spent_micro, excluded.spent_micro)", budget)
            cur.executemany(
                "INSERT INTO app.ai_session_usage VALUES (%s, %s, %s) ON CONFLICT (session_id, day) DO UPDATE "
                "SET questions = greatest(ai_session_usage.questions, excluded.questions)", usage)
            cur.executemany(f"INSERT INTO app.ai_turns ({names.replace('::text', '')}) "
                            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING", pinned)
    print(f"Kept {len(budget)} AI budget rows, {len(pinned)} pinned answers and {len(actions)} proposed actions from {old}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reset-demo", action="store_true", help="Rebuild and load the demo data.")
    parser.add_argument("--create-database", action="store_true",
                        help="Create the database named by PROPINTEL_DB_NAME next to the one in "
                             "PROPINTEL_ADMIN_DSN (if missing), then load the data into it.")
    parser.add_argument("--keep-ai-records-from", metavar="DATABASE",
                        help="Copy AI spending, pinned answers and proposed actions from this database into the one named by PROPINTEL_DB_NAME.")
    args = parser.parse_args()
    if not args.reset_demo and (args.create_database or not args.keep_ai_records_from):
        parser.error("add --reset-demo to rebuild the demo data")
    name = os.getenv("PROPINTEL_DB_NAME", "").strip()
    base_dsn = os.getenv("PROPINTEL_ADMIN_DSN", "")
    try:
        psycopg.conninfo.conninfo_to_dict(base_dsn)
    except psycopg.ProgrammingError:  # its message can repeat the password, so it is not shown
        parser.exit(2, "PROPINTEL_ADMIN_DSN is not a valid connection string.\n")
    if (args.create_database or args.keep_ai_records_from) and (not name or not base_dsn):
        sys.exit("--create-database and --keep-ai-records-from need PROPINTEL_ADMIN_DSN and PROPINTEL_DB_NAME.")
    if args.keep_ai_records_from == name and name:
        sys.exit("--keep-ai-records-from must name a different database.")
    if not args.reset_demo:
        keep_ai_records(base_dsn, args.keep_ai_records_from, name)
        return
    if args.create_database:
        create_database(base_dsn, name)
    with admin_connection() as connection:
        seed(connection)
    if args.keep_ai_records_from:
        keep_ai_records(base_dsn, args.keep_ai_records_from, name)
    print(f"Loaded synthetic dataset {IDENTITY}")


if __name__ == "__main__":
    main()
