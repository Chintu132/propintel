
"""Load only the bundled synthetic datasets into the local development database."""
import argparse
from datetime import date
from hashlib import sha256
import json
import os
from pathlib import Path

import psycopg
from psycopg import sql

from data.generate import TABLES, generate

ROOT = Path(__file__).resolve().parents[1]
MINI = ROOT / "tests" / "fixtures" / "mini.json"
# Columns indexed from zero containing ISO calendar dates in the miniature fixture.
DATES = {
    "dim_lease": (2, 3), "property_snapshot": (1,), "fact_unit_status_daily": (2, 4),
    "receivable_charge": (2, 3), "receivable_application": (2,),
    "fact_lease_expiry": (2,), "fact_make_ready": (2, 3, 4),
}


def mini_rows():
    tables = json.loads(MINI.read_text(encoding="utf-8"))
    for table, indexes in DATES.items():
        for row in tables[table]:
            for index in indexes:
                if row[index] is not None:
                    row[index] = date.fromisoformat(row[index])
    return tables


def local_admin():
    return psycopg.connect(
        host="127.0.0.1", hostaddr="127.0.0.1",
        port=int(os.getenv("PROPINTEL_DB_PORT", "55432")),
        dbname="propintel", user="propintel_admin",
        password=os.getenv("PROPINTEL_ADMIN_PASSWORD", "propintel-local-admin"),
        connect_timeout=3, options="-c statement_timeout=60000",
    )


def seed(connection, dataset):
    if dataset not in ("demo-v1", "mini-v1"):
        raise ValueError("Unknown fixture")
    rows = generate() if dataset == "demo-v1" else mini_rows()
    with connection.transaction():
        connection.execute("SELECT pg_advisory_xact_lock(260102)")
        connection.execute((ROOT / "sql" / "002_property_facts.sql").read_text(encoding="utf-8"))
        existing = connection.execute("SELECT identity FROM analytics.dataset").fetchone()
        if existing and existing != (dataset,):
            raise ValueError("Fixture identity differs. Use a separate local database for each fixture.")
        connection.execute(sql.SQL("TRUNCATE {}").format(sql.SQL(", ").join(
            sql.Identifier("analytics", table)
            for table in (*TABLES, "fact_receivable_snapshot", "dataset")
        )))
        for table in TABLES:
            with connection.cursor().copy(
                sql.SQL("COPY {} FROM STDIN").format(sql.Identifier("analytics", table))
            ) as writer:
                for row in rows[table]:
                    writer.write_row(row)
        connection.execute("""
            INSERT INTO analytics.fact_receivable_snapshot
                (charge_id, as_of, due_cents, paid_cents, credit_cents)
            SELECT c.charge_id, s.as_of, c.cents,
                coalesce(sum(a.cents) FILTER (WHERE a.kind = 'payment'), 0),
                coalesce(sum(a.cents) FILTER (WHERE a.kind = 'credit'), 0)
            FROM analytics.receivable_charge c
            JOIN analytics.dim_lease l USING (lease_id)
            JOIN analytics.dim_unit u USING (unit_id)
            JOIN analytics.property_snapshot s
                ON s.property_id = u.property_id AND s.as_of >= c.due_on
            LEFT JOIN analytics.receivable_application a
                ON a.charge_id = c.charge_id AND a.applied_on BETWEEN c.posted_on AND s.as_of
            GROUP BY c.charge_id, s.as_of
        """)
        fingerprint = sha256(MINI.read_text(encoding="utf-8").encode()).hexdigest() if dataset == "mini-v1" else None
        connection.execute(
            "INSERT INTO analytics.dataset (identity, fixture_sha256) VALUES (%s, %s)",
            (dataset, fingerprint),
        )
        for filename in ("003_semantic_views.sql", "004_trace_details.sql"):
            migration = ROOT / "sql" / filename
            if migration.exists():
                connection.execute(migration.read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--reset-demo", action="store_true")
    mode.add_argument("--reset-mini", action="store_true")
    args = parser.parse_args()
    dataset = "demo-v1" if args.reset_demo else "mini-v1"
    with local_admin() as connection:
        seed(connection, dataset)
    print(f"Loaded synthetic dataset {dataset}")


if __name__ == "__main__":
    main()
