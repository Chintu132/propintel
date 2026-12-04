
from collections import Counter
from datetime import date

import psycopg
import pytest

from data.generate import END, START, generate
from data.seed import seed


def test_demo_generator_has_complete_and_varied_coverage():
    demo = generate()
    assert demo == generate()
    assert len(demo["dim_property"]) == 24
    per_community = Counter(prop for prop, _ in demo["property_snapshot"])
    assert set(per_community.values()) == {181}
    assert {min(s for _, s in demo["property_snapshot"]), max(s for _, s in demo["property_snapshot"])} == {START, END}
    assert {row[3] for row in demo["fact_unit_status_daily"]} == {"occupied", "vacant", "nonrentable"}
    assert {row[1] for row in demo["fact_lease_expiry"]} == {"pending", "renewed", "cancelled"}
    assert any(row[-1] > END for row in demo["fact_make_ready"])
    assert any(row[-1] < END for row in demo["fact_make_ready"])


def test_demo_seed_is_atomic_and_repeatable(admin):
    admin.execute("SET LOCAL statement_timeout = 60000")

    def snapshot():
        return admin.execute("""
            SELECT count(*), sum(outstanding_cents),
                md5(string_agg(row_to_json(s)::text, ',' ORDER BY charge_id, as_of))
            FROM analytics.fact_receivable_snapshot s
        """).fetchone()

    seed(admin, "demo-v1")
    first = snapshot()
    assert first[0] > 50000 and first[1] > 0
    seed(admin, "demo-v1")
    assert snapshot() == first
    with pytest.raises(ValueError, match="identity"):
        seed(admin, "mini-v1")
    assert snapshot() == first


def test_miniature_has_hand_calculated_inputs(miniature):
    connection, _ = miniature
    assert connection.execute("""
        SELECT charge_id, due_cents, paid_cents, credit_cents, outstanding_cents
        FROM analytics.fact_receivable_snapshot ORDER BY charge_id
    """).fetchall() == [
        ("ca1", 100000, 50000, 10000, 40000),
        ("ca2", 20000, 0, 0, 20000),
        ("cb1", 80000, 80000, 0, 0),
    ]
    assert connection.execute("""
        SELECT property_id, count(*) FILTER (WHERE status = 'occupied'),
               count(*) FILTER (WHERE status != 'nonrentable')
        FROM analytics.fact_unit_status_daily GROUP BY property_id ORDER BY property_id
    """).fetchall() == [("a", 1, 2), ("b", 3, 4), ("z", 0, 0)]
    assert connection.execute("""
        SELECT count(*) FROM analytics.fact_make_ready WHERE unit_id = 'a2'
    """).fetchone() == (2,)


@pytest.mark.parametrize(("statement", "error"), [
    ("INSERT INTO analytics.dim_unit VALUES ('new','a','1')", psycopg.errors.UniqueViolation),
    ("INSERT INTO analytics.dim_unit VALUES ('new','absent','1')", psycopg.errors.ForeignKeyViolation),
    ("INSERT INTO analytics.dim_lease VALUES ('new','a1','2025-07-11','2026-08-01')", psycopg.errors.UniqueViolation),
    ("INSERT INTO analytics.fact_unit_status_daily VALUES ('a1','a','2026-06-30','occupied',null)", psycopg.errors.UniqueViolation),
    ("INSERT INTO analytics.fact_unit_status_daily VALUES ('m1','a','2026-06-30','occupied',null)", psycopg.errors.ForeignKeyViolation),
    ("UPDATE analytics.fact_unit_status_daily SET vacant_since = null WHERE unit_id='a2'", psycopg.errors.CheckViolation),
    ("UPDATE analytics.fact_lease_expiry SET decided_on=null WHERE lease_id='la1'", psycopg.errors.CheckViolation),
    ("UPDATE analytics.fact_make_ready SET completed_on='2026-06-01' WHERE work_id='wa1'", psycopg.errors.CheckViolation),
    ("UPDATE analytics.receivable_application SET cents=-1 WHERE application_id='pa1'", psycopg.errors.CheckViolation),
])
def test_database_rejects_invalid_facts(miniature, statement, error):
    connection, _ = miniature
    with pytest.raises(error), connection.transaction():
        connection.execute(statement)
