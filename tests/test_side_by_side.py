"""A new release can run on its own database next to the old one, so rolling back is only a traffic switch."""

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from app.config import Settings, dsn_from_env
from data.seed import create_database, keep_ai_records, seed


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


def test_a_release_keeps_ai_spending_and_pinned_answers(local_database, tables, ai_clean):
    admin = psycopg.conninfo.make_conninfo(**local_database, user="propintel_admin", password="propintel-local-admin")
    new, trace = "propintel_side_budget", "00000000-0000-4000-8000-0000000000aa"
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {new}")
        conn.execute("INSERT INTO app.ai_budget VALUES ('month', '2031-03-01', 900, 100)")
        conn.execute("INSERT INTO app.ai_turns (trace_id, session_id, question, status, evidence, pinned_at) "
                     "VALUES (%s, %s, 'q', 'answered', '[{\"a\": 1}]', now())", (trace, trace))
    try:
        create_database(admin, new)
        target = psycopg.conninfo.make_conninfo(**{**local_database, "dbname": new}, user="propintel_admin",
                                                password="propintel-local-admin")
        with psycopg.connect(target) as conn:
            seed(conn, tables)
        keep_ai_records(admin, "propintel", new)
        with psycopg.connect(target) as conn:
            conn.execute("UPDATE app.ai_budget SET spent_micro = 5000 WHERE period_start = '2031-03-01'")
        keep_ai_records(admin, "propintel", new)  # running it again never lowers a count
        with psycopg.connect(target) as conn:
            assert conn.execute("SELECT spent_micro, reserved_micro FROM app.ai_budget WHERE period_start = '2031-03-01'"
                                ).fetchall() == [(5000, 0)]
            assert conn.execute("SELECT evidence FROM app.ai_turns WHERE trace_id = %s", (trace,)).fetchone() == ([{"a": 1}],)
        with psycopg.connect(admin) as conn:
            assert conn.execute("SELECT spent_micro, reserved_micro FROM app.ai_budget WHERE period_start = '2031-03-01'"
                                ).fetchone() == (900, 100)
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(f"DROP DATABASE IF EXISTS {new}")


def test_a_release_keeps_proposed_actions_and_their_audit_history(local_database, tables):
    admin = psycopg.conninfo.make_conninfo(**local_database, user="propintel_admin", password="propintel-local-admin")
    old, new = "propintel_side_old", "propintel_side_new"
    at = lambda name: psycopg.conninfo.make_conninfo(admin, dbname=name)
    first, second, session = (f"00000000-0000-4000-8000-0000000000b{n}" for n in "123")

    def add(conn, proposal, action):
        conn.execute("INSERT INTO ops.proposed_action (proposal_id, session_id, source, action, property_id, month, evidence_ids) "
                     "VALUES (%s, %s, 'person', %s, 'cedar-commons', '2026-06', '{ev-1}')", (proposal, session, action))
        conn.execute("INSERT INTO ops.action_audit (proposal_id, event, session_id) VALUES (%s, 'proposed', %s)", (proposal, session))

    def approve(conn, proposal):
        conn.execute("UPDATE ops.proposed_action SET status = 'approved', decided_at = now() WHERE proposal_id = %s", (proposal,))
        conn.execute("INSERT INTO ops.action_audit (proposal_id, event, session_id) VALUES (%s, 'approved', %s)", (proposal, session))

    def everything(name):
        with psycopg.connect(at(name)) as conn:
            return (conn.execute("SELECT * FROM ops.proposed_action ORDER BY proposal_id").fetchall(),
                    conn.execute("SELECT proposal_id, event, session_id, at FROM ops.action_audit ORDER BY audit_id").fetchall())

    def drop():
        with psycopg.connect(admin, autocommit=True) as conn:
            for name in (old, new):
                conn.execute(f"DROP DATABASE IF EXISTS {name}")

    drop()
    try:
        for name in (old, new):
            create_database(admin, name)
            with psycopg.connect(at(name)) as conn:
                seed(conn, tables)
        with psycopg.connect(at(old)) as conn:
            add(conn, first, "a")
            approve(conn, first)
            add(conn, second, "b")
        keep_ai_records(admin, old, new)
        assert everything(new) == everything(old)
        with psycopg.connect(at(old)) as conn:
            approve(conn, second)  # a visitor decides while the new release is being checked
        keep_ai_records(admin, old, new)
        assert everything(new) == everything(old) and len(everything(new)[1]) == 4
        with psycopg.connect(at(old)) as conn:
            conn.execute("DROP SCHEMA ops CASCADE")  # like a release from before approvals existed
        keep_ai_records(admin, old, new)
        assert len(everything(new)[0]) == 2
    finally:
        drop()


def test_a_bad_connection_string_is_never_printed(monkeypatch, capsys):
    from data import seed as module
    monkeypatch.setenv("PROPINTEL_ADMIN_DSN", "postgresql://owner:top-secret@host:notaport/db?bad")
    monkeypatch.setattr("sys.argv", ["seed", "--reset-demo"])
    with pytest.raises(SystemExit) as stopped:
        module.main()
    out = capsys.readouterr()
    assert "top-secret" not in out.out + out.err + str(stopped.value) and "not a valid" in out.err


def test_the_seed_still_asks_for_reset_demo(monkeypatch):
    from data import seed as module
    monkeypatch.delenv("PROPINTEL_ADMIN_DSN", raising=False)
    for arguments in ([], ["--create-database"], ["--create-database", "--keep-ai-records-from", "old"]):
        monkeypatch.setattr("sys.argv", ["seed", *arguments])
        with pytest.raises(SystemExit) as stopped:
            module.main()
        assert stopped.value.code == 2
