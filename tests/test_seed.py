import os

import psycopg
import pytest

from data import generate as gen
from data import seed as seeding

COUNTED = ["dim_unit", "fact_lease", "fact_unit_month", "fact_ledger_month", "fact_make_ready", "fact_work_order"]


def snapshot(admin):
    counts = {t: admin.execute(f"SELECT count(*) FROM analytics.{t}").fetchone()[0] for t in COUNTED}
    fingerprint = admin.execute("SELECT fingerprint FROM analytics.dataset").fetchone()[0]
    rollup = admin.execute("SELECT sum(rent_charged), sum(occupied_units), sum(delinquent_balance) "
                           "FROM analytics.property_month").fetchone()
    return counts, fingerprint, rollup


def role_state(admin):
    roles = admin.execute("""SELECT rolname, oid, rolpassword FROM pg_authid
                             WHERE rolname IN ('propintel_reader', 'propintel_writer') ORDER BY 1""").fetchall()
    grants = admin.execute("""SELECT r, t, has_table_privilege(r, t, 'SELECT'), has_table_privilege(r, t, 'INSERT')
                              FROM unnest(ARRAY['propintel_reader', 'propintel_writer']) r,
                                   unnest(ARRAY['app.ai_budget', 'app.ai_reservations', 'app.ai_session_usage', 'app.ai_turns']) t""").fetchall()
    return roles, grants


def test_running_the_seed_twice_gives_identical_data_and_leaves_roles_alone(admin, tables, settings):
    roles_before = role_state(admin)
    admin.rollback()
    seeding.seed(admin, tables)
    first = snapshot(admin)
    admin.rollback()
    seeding.seed(admin, tables)
    second = snapshot(admin)
    admin.rollback()
    assert first == second
    assert first[1] == gen.fingerprint(tables)
    assert role_state(admin) == roles_before  # no role created, dropped or given a new password
    admin.rollback()
    with psycopg.connect(settings.reader_dsn) as reader:  # existing reader login still works with its grants
        assert reader.execute("SELECT count(*) FROM analytics.properties").fetchone() == (24,)


def test_seed_from_scratch_matches_a_fresh_generation(admin):
    again = gen.generate()
    seeding.seed(admin, again)
    assert snapshot(admin)[1] == gen.fingerprint(gen.generate())


def test_admin_dsn_environment_variable_is_used(monkeypatch, local_database):
    dsn = psycopg.conninfo.make_conninfo(
        **local_database, user="propintel_admin",
        password=os.getenv("PROPINTEL_ADMIN_PASSWORD", "propintel-local-admin"))
    monkeypatch.setenv("PROPINTEL_ADMIN_DSN", dsn)
    with seeding.admin_connection() as connection:
        assert connection.execute("SELECT current_user, current_database()").fetchone() == (
            "propintel_admin", "propintel")
    monkeypatch.setenv("PROPINTEL_ADMIN_DSN", "postgresql://nobody:x@127.0.0.1:1/none?connect_timeout=1")
    with pytest.raises(psycopg.OperationalError):
        seeding.admin_connection()


def test_seed_script_does_not_touch_roles():
    text = "".join(open(f"{seeding.ROOT}/sql/{n}").read().upper() for n in
                   ("002_schema.sql", "003_semantic_views.sql", "005_ai_budget.sql", "006_ai_ops.sql"))
    for word in ("CREATE ROLE", "DROP ROLE", "ALTER ROLE", "PASSWORD", "REVOKE"):
        assert word not in text
    assert text.count("DROP SCHEMA") == 1 and "DROP SCHEMA IF EXISTS TRACE CASCADE" in text  # only the unused trace schema


def test_seed_drops_a_leftover_trace_schema_and_nothing_else(admin, tables):
    roles_before = role_state(admin)
    admin.rollback()
    admin.execute("CREATE SCHEMA IF NOT EXISTS trace")
    admin.execute("CREATE TABLE IF NOT EXISTS trace.sessions (session_id uuid PRIMARY KEY)")
    admin.commit()
    seeding.seed(admin, tables)
    admin.rollback()
    assert admin.execute("SELECT count(*) FROM pg_namespace WHERE nspname = 'trace'").fetchone() == (0,)
    assert admin.execute("SELECT count(*) FROM app.ai_turns").fetchone() is not None  # the app schema is kept
    assert role_state(admin) == roles_before
