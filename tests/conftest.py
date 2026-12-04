from contextlib import closing
import os
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
import pytest

from app.config import Settings
from data.seed import seed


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


@pytest.fixture
def miniature(admin, local_database, settings):
    name = "pi_test_" + uuid4().hex
    database = sql.Identifier(name)
    admin.autocommit = True
    admin.execute(sql.SQL("CREATE DATABASE {}").format(database))
    try:
        admin.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(database))
        admin.execute(sql.SQL(
            "GRANT CONNECT ON DATABASE {} TO propintel_reader, propintel_writer"
        ).format(database))
        with psycopg.connect(
            **(local_database | {"dbname": name, "options": "-c statement_timeout=60000"}),
            user="propintel_admin",
            password=os.getenv("PROPINTEL_ADMIN_PASSWORD", "propintel-local-admin"),
        ) as connection:
            foundation = (Path(__file__).resolve().parents[1] / "sql" / "001_schema.sql").read_text()
            marker = "CREATE SCHEMA analytics;"
            database_setup = marker + foundation.split(marker, 1)[1].rsplit("COMMIT;", 1)[0]
            connection.execute(database_setup)
            seed(connection, "mini-v1")
            connection.commit()
            yield connection, psycopg.conninfo.make_conninfo(settings.reader_dsn, dbname=name)
    finally:
        admin.execute(sql.SQL("DROP DATABASE {}").format(database))
