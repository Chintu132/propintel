"""Load the synthetic Northwind Residential portfolio into PostgreSQL.

Run `python -m data.seed --reset-demo`. It rebuilds the analytics schema contents and
reloads the data, so it is safe to run again. It never creates or changes roles, and it
leaves the trace schema and its grants alone.

Set PROPINTEL_ADMIN_DSN to use a full connection string (for a hosted database).
Without it the local development database is used.
"""
import argparse
import os
from pathlib import Path

import psycopg
from psycopg import sql

from data.generate import IDENTITY, TABLES, fingerprint, generate

ROOT = Path(__file__).resolve().parents[1]


def admin_connection():
    dsn = os.getenv("PROPINTEL_ADMIN_DSN")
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
        run_file(connection, "004_trace_details.sql")
        run_file(connection, "005_ai_budget.sql")
    connection.execute("ANALYZE")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reset-demo", action="store_true", required=True)
    parser.parse_args()
    with admin_connection() as connection:
        seed(connection)
    print(f"Loaded synthetic dataset {IDENTITY}")


if __name__ == "__main__":
    main()
