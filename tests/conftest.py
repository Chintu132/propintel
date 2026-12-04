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


@pytest.fixture(scope="session")
def analytics(settings):
    return Analytics(settings.reader_dsn)
