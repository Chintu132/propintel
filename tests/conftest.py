from contextlib import closing
import os

import psycopg
import pytest

from app.analytics import Analytics
from app.config import Settings
from data import generate as gen
from data.seed import seed


@pytest.fixture(scope="session")
def local_database():
    return {
        "host": "127.0.0.1",
        "port": int(os.getenv("PROPINTEL_DB_PORT", "55432")),
        "dbname": "propintel",
        "connect_timeout": 3,
        "options": "-c statement_timeout=30000",
    }


@pytest.fixture(scope="session")
def settings(local_database):
    def dsn(role, default):
        return psycopg.conninfo.make_conninfo(
            **local_database,
            user=f"propintel_{role.lower()}",
            password=os.getenv(f"PROPINTEL_{role}_PASSWORD", default),
        )

    return Settings(
        reader_dsn=dsn("READER", "propintel-local-reader"),
        writer_dsn=dsn("WRITER", "propintel-local-writer"),
    )


def _admin_dsn(local_database):
    return psycopg.conninfo.make_conninfo(
        **local_database, user="propintel_admin",
        password=os.getenv("PROPINTEL_ADMIN_PASSWORD", "propintel-local-admin"),
    )


@pytest.fixture
def admin(local_database):
    with closing(psycopg.connect(_admin_dsn(local_database))) as connection:
        yield connection


@pytest.fixture
def writer(settings):
    with closing(psycopg.connect(settings.writer_dsn)) as connection:
        yield connection


@pytest.fixture(scope="session")
def tables():
    """The generated data, built once for the whole run."""
    return gen.generate()


@pytest.fixture(scope="session", autouse=True)
def demo_data(local_database, tables):
    """Make sure the local database holds the current demo data."""
    with closing(psycopg.connect(_admin_dsn(local_database))) as connection:
        try:
            current = connection.execute("SELECT identity, fingerprint FROM analytics.dataset").fetchone()
        except psycopg.Error:
            current = None
        connection.rollback()
        if current != (gen.IDENTITY, gen.fingerprint(tables)):
            seed(connection, tables)
    return tables


@pytest.fixture(scope="session", autouse=True)
def ai_schema(local_database, demo_data):
    """Make sure the AI tables exist (the script is safe to run again)."""
    from data.seed import ROOT, load_tickets
    with closing(psycopg.connect(_admin_dsn(local_database))) as connection:
        connection.execute((ROOT / "sql" / "005_ai_budget.sql").read_text(encoding="utf-8"))
        load_tickets(connection)
        connection.commit()


@pytest.fixture(scope="session")
def analytics(settings):
    return Analytics(settings.reader_dsn)


# ---- helpers for the AI tests: a fixed clock far from real dates, and cleanup of what a test wrote

@pytest.fixture
def clock():
    """A mutable UTC clock. Test budgets use 2031 so they never touch real rows."""
    from datetime import datetime, timezone

    class Clock:
        now = datetime(2031, 3, 15, 12, 0, tzinfo=timezone.utc)

        def __call__(self):
            return self.now

    return Clock()


@pytest.fixture
def ai_clean(local_database):
    """Delete the AI rows a test created (budget rows dated 2031 or later, and turns written during the test)."""
    with closing(psycopg.connect(_admin_dsn(local_database))) as connection:
        started = connection.execute("SELECT now()").fetchone()[0]
        yield
        connection.rollback()
        connection.execute("DELETE FROM app.ai_budget WHERE period_start >= '2031-01-01'")
        connection.execute("DELETE FROM app.ai_reservations WHERE day >= '2031-01-01'")
        connection.execute("DELETE FROM app.ai_session_usage WHERE day >= '2031-01-01'")
        connection.execute("DELETE FROM app.ai_turns WHERE created_at >= %s", (started,))
        connection.execute("DELETE FROM ops.ai_call USING ops.ai_run r WHERE r.run_id = ai_call.run_id AND r.created_at >= %s", (started,))
        connection.execute("DELETE FROM ops.ai_run WHERE created_at >= %s", (started,))
        connection.execute("DELETE FROM ops.action_audit WHERE at >= %s", (started,))
        connection.execute("DELETE FROM ops.proposed_action WHERE created_at >= %s", (started,))
        connection.commit()
