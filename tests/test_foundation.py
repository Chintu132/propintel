from dataclasses import replace
from uuid import UUID

from fastapi.testclient import TestClient
import psycopg
import pytest

from app.config import Settings
from app.main import create_app


ALICE = UUID(int=1)
BOB = UUID(int=2)
RUN = UUID(int=3)


def select_session(connection, session_id):
    connection.execute(
        "SELECT set_config('propintel.session_id', %s, true)", (str(session_id),)
    )


def test_health_probes_both_database_roles(settings, monkeypatch):
    monkeypatch.setenv("PROPINTEL_READER_DSN", settings.reader_dsn)
    monkeypatch.setenv("PROPINTEL_WRITER_DSN", settings.writer_dsn)
    response = TestClient(create_app()).get("/health")
    assert (response.status_code, response.json()) == (200, {"status": "ready"})


def test_health_without_configuration():
    response = TestClient(create_app(Settings())).get("/health")
    assert (response.status_code, response.json()) == (503, {"status": "not_ready"})


@pytest.mark.parametrize("role", ["reader_dsn", "writer_dsn"])
def test_health_fails_closed_on_bad_connection(settings, role):
    rejected = psycopg.conninfo.make_conninfo(
        getattr(settings, role), dbname="missing_pi01_database"
    )
    response = TestClient(create_app(replace(settings, **{role: rejected}))).get("/health")
    assert (response.status_code, response.json()) == (503, {"status": "not_ready"})


def test_health_rejects_wrong_role(settings):
    config = replace(settings, writer_dsn=settings.reader_dsn)
    assert TestClient(create_app(config)).get("/health").status_code == 503


def test_analytics_reader_can_select_only_reviewed_objects(admin, settings, writer):
    admin.execute("CREATE TABLE analytics.pi01_private (value integer)")
    admin.execute("INSERT INTO analytics.pi01_private VALUES (1)")
    admin.execute(
        "CREATE VIEW analytics.pi01_reviewed AS SELECT value FROM analytics.pi01_private"
    )
    admin.execute("GRANT SELECT ON analytics.pi01_reviewed TO propintel_reader")
    admin.commit()
    try:
        with psycopg.connect(settings.reader_dsn) as reader:
            assert reader.execute("SELECT * FROM analytics.pi01_reviewed").fetchall() == [(1,)]
            for statement in (
                "SELECT * FROM analytics.pi01_private",
                "INSERT INTO analytics.pi01_reviewed VALUES (1)",
                "SELECT * FROM trace.steps",
                "CREATE TABLE analytics.pi01_denied (value integer)",
                "CREATE TEMP TABLE pi01_denied (value integer)",
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege), reader.transaction():
                    reader.execute(statement)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), writer.transaction():
            writer.execute("SELECT * FROM analytics.pi01_reviewed")
    finally:
        admin.execute("DROP VIEW analytics.pi01_reviewed")
        admin.execute("DROP TABLE analytics.pi01_private")
        admin.commit()


def test_writer_cannot_change_existing_traces(writer):
    select_session(writer, ALICE)
    writer.execute("INSERT INTO trace.sessions VALUES (%s)", (ALICE,))
    for statement in (
        "CREATE TABLE trace.pi01_denied (value integer)",
        "UPDATE trace.sessions SET created_at = now()",
        "DELETE FROM trace.sessions",
        "TRUNCATE trace.sessions",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), writer.transaction():
            writer.execute(statement)


def test_writer_session_scope_and_trace_links(writer):
    for session_id in (ALICE, BOB):
        select_session(writer, session_id)
        writer.execute("INSERT INTO trace.sessions VALUES (%s)", (session_id,))

    select_session(writer, ALICE)
    writer.execute("INSERT INTO trace.runs VALUES (%s, %s)", (ALICE, RUN))
    writer.execute(
        "INSERT INTO trace.steps VALUES (%s, %s, 1, 'fixture')", (ALICE, RUN)
    )
    assert writer.execute("SELECT session_id FROM trace.sessions").fetchall() == [(ALICE,)]
    assert writer.execute("SELECT ordinal FROM trace.steps").fetchall() == [(1,)]

    select_session(writer, BOB)
    assert writer.execute("SELECT session_id FROM trace.sessions").fetchall() == [(BOB,)]
    assert writer.execute("SELECT run_id FROM trace.runs").fetchall() == []
    assert writer.execute("SELECT ordinal FROM trace.steps").fetchall() == []
    with pytest.raises(psycopg.errors.ForeignKeyViolation), writer.transaction():
        writer.execute(
            "INSERT INTO trace.steps VALUES (%s, %s, 1, 'fixture')", (BOB, RUN)
        )
    with pytest.raises(psycopg.errors.InsufficientPrivilege), writer.transaction():
        writer.execute(
            "INSERT INTO trace.runs VALUES (%s, %s)", (ALICE, UUID(int=4))
        )


def test_writer_has_no_scope_in_new_transaction(writer):
    select_session(writer, ALICE)
    writer.execute("INSERT INTO trace.sessions VALUES (%s)", (ALICE,))
    writer.rollback()
    assert writer.execute(
        "SELECT nullif(current_setting('propintel.session_id', true), '')"
    ).fetchone() == (None,)
    assert writer.execute("SELECT session_id FROM trace.sessions").fetchall() == []
    with pytest.raises(psycopg.errors.InsufficientPrivilege), writer.transaction():
        writer.execute("INSERT INTO trace.sessions VALUES (%s)", (ALICE,))
