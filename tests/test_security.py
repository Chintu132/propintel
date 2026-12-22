import psycopg
import pytest

VIEWS = ["regions", "properties", "months", "dataset_info", "property_month", "unit_mix_month",
         "lease_expirations", "make_ready_detail"]


def test_reader_can_read_the_reviewed_views(settings):
    with psycopg.connect(settings.reader_dsn) as reader:
        for view in VIEWS:
            assert reader.execute(f"SELECT count(*) FROM analytics.{view}").fetchone()[0] > 0


@pytest.mark.parametrize("statement", [
    "INSERT INTO analytics.properties (property_id) VALUES ('x')",
    "UPDATE analytics.property_month SET occupied_units = 0",
    "DELETE FROM analytics.property_month",
    "TRUNCATE analytics.property_month",
    "DROP MATERIALIZED VIEW analytics.property_month",
    "CREATE TABLE analytics.evil (a int)",
    "REFRESH MATERIALIZED VIEW analytics.property_month",
    "SELECT * FROM analytics.fact_lease",
    "SELECT * FROM analytics.fact_ledger_month",
    "SELECT * FROM analytics.dim_unit",
    "SELECT * FROM app.ai_turns",
    "SELECT * FROM ops.ticket",
    "SELECT * FROM ops.proposed_action",
    "SELECT * FROM ops.ai_run",
    "DELETE FROM ops.triaged_tickets",
    "CREATE TABLE ops.evil (a int)",
    "CREATE TEMP TABLE t (a int)",
])
def test_reader_cannot_write_or_see_base_tables(settings, statement):
    with psycopg.connect(settings.reader_dsn) as reader:
        # either the privilege check or the object type stops it; nothing is allowed through
        with pytest.raises((psycopg.errors.InsufficientPrivilege, psycopg.errors.WrongObjectType,
                            psycopg.errors.ObjectNotInPrerequisiteState)), reader.transaction():
            reader.execute(statement)


def test_reader_has_no_write_privilege_on_any_view(admin):
    rows = admin.execute("""
        SELECT c.relname, has_table_privilege('propintel_reader', c.oid, 'INSERT,UPDATE,DELETE,TRUNCATE')
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'analytics' AND c.relkind IN ('v', 'm', 'r')""").fetchall()
    assert rows and not any(flag for _, flag in rows)


def test_views_are_granted_to_the_reader_only(admin):
    rows = admin.execute("""
        SELECT c.relname, has_table_privilege('propintel_reader', c.oid, 'SELECT'),
               has_table_privilege('propintel_writer', c.oid, 'SELECT'),
               has_table_privilege('public', c.oid, 'SELECT')
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'analytics' AND c.relkind IN ('v', 'm', 'r')""").fetchall()
    for name, reader, writer, public in rows:
        assert not writer and not public, name
        assert reader == (name in VIEWS), name
