from dataclasses import replace

from fastapi.testclient import TestClient
import psycopg
import pytest

from app.config import Settings
from app.main import create_app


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
                "SELECT * FROM app.ai_turns",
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


def test_writer_uses_the_app_schema_only(writer):
    assert writer.execute("SELECT count(*) FROM app.ai_budget").fetchone() is not None
    for statement in (
        "SELECT * FROM analytics.properties",
        "CREATE TABLE app.pi01_denied (value integer)",
        "DELETE FROM app.ai_turns",
        "UPDATE app.ai_turns SET question = 'x'",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), writer.transaction():
            writer.execute(statement)


def test_no_trace_schema_is_left(admin):
    assert admin.execute("SELECT count(*) FROM pg_namespace WHERE nspname = 'trace'").fetchone() == (0,)
