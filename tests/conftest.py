from contextlib import closing
import os

import psycopg
import pytest

from app.config import Settings


@pytest.fixture
def local_database():
    return {
        "host": "127.0.0.1",
        "port": int(os.getenv("PROPINTEL_DB_PORT", "55432")),
        "dbname": "propintel",
        "connect_timeout": 3,
        "options": "-c statement_timeout=3000",
    }


@pytest.fixture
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


@pytest.fixture
def admin(local_database):
    with closing(psycopg.connect(
        **local_database,
        user="propintel_admin",
        password=os.getenv("PROPINTEL_ADMIN_PASSWORD", "propintel-local-admin"),
    )) as connection:
        yield connection


@pytest.fixture
def writer(settings):
    with closing(psycopg.connect(settings.writer_dsn)) as connection:
        yield connection
