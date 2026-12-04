"""A new release can run on its own database next to the old one, so rolling back is only a traffic switch."""

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from app.config import Settings, dsn_from_env
from data.seed import create_database


def test_db_name_override_only_changes_the_database(monkeypatch):
    monkeypatch.setenv("PROPINTEL_READER_DSN", "host=h port=5432 dbname=old user=propintel_reader password=x")
    monkeypatch.setenv("PROPINTEL_DB_NAME", "new_db")
    parts = conninfo_to_dict(Settings.from_env().reader_dsn)
    assert parts == {"host": "h", "port": "5432", "dbname": "new_db", "user": "propintel_reader", "password": "x"}


def test_without_override_the_dsn_is_untouched(monkeypatch):
    monkeypatch.setenv("PROPINTEL_WRITER_DSN", "postgresql://w:p@h/old?sslmode=require")
    monkeypatch.delenv("PROPINTEL_DB_NAME", raising=False)
    assert dsn_from_env("PROPINTEL_WRITER_DSN") == "postgresql://w:p@h/old?sslmode=require"


def test_url_style_dsn_keeps_ssl_settings(monkeypatch):
    monkeypatch.setenv("PROPINTEL_WRITER_DSN", "postgresql://w:p@h/old?sslmode=require")
    monkeypatch.setenv("PROPINTEL_DB_NAME", "new_db")
    parts = conninfo_to_dict(dsn_from_env("PROPINTEL_WRITER_DSN"))
    assert parts["dbname"] == "new_db" and parts["sslmode"] == "require"


def test_refuses_to_reuse_the_current_database():
    with pytest.raises(SystemExit, match="current release uses"):
        create_database("host=127.0.0.1 dbname=propintel user=x", "propintel")


def test_new_database_gets_logins_and_leaves_the_old_one_alone(local_database):
    admin = psycopg.conninfo.make_conninfo(**local_database, user="propintel_admin", password="propintel-local-admin")
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute("DROP DATABASE IF EXISTS propintel_side_test")
        before = conn.execute("SELECT fingerprint FROM analytics.dataset").fetchall()
    try:
        create_database(admin, "propintel_side_test")
        create_database(admin, "propintel_side_test")  # running it again is fine
        target = psycopg.conninfo.make_conninfo(**{**local_database, "dbname": "propintel_side_test"},
                                                user="propintel_reader", password="propintel-local-reader")
        with psycopg.connect(target) as conn:
            assert conn.execute("SELECT has_schema_privilege('analytics', 'USAGE')").fetchone()[0]
        with psycopg.connect(admin) as conn:
            assert conn.execute("SELECT fingerprint FROM analytics.dataset").fetchall() == before
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute("DROP DATABASE IF EXISTS propintel_side_test")
