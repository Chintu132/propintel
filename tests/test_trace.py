import psycopg
import pytest

from app.trace import TraceStore, TraceUnavailable


def test_trace_stays_append_only_and_bound_to_server_owned_session(admin, settings):
    traced = TraceStore(settings.writer_dsn)
    first = traced.start()
    second = traced.start()
    try:
        traced.append(first, "tool", {"status": "observed"})
        traced.append(first, "outcome", {"status": "answered"})
        assert first.session_id != second.session_id and first.run_id != second.run_id
        with psycopg.connect(settings.writer_dsn) as writer:
            writer.execute("SELECT set_config('propintel.session_id', %s, true)", (str(second.session_id),))
            assert writer.execute("SELECT * FROM trace.steps").fetchall() == []
            with pytest.raises(psycopg.errors.InsufficientPrivilege), writer.transaction():
                writer.execute("UPDATE trace.steps SET detail='{}'")
        assert admin.execute(
            "SELECT ordinal, kind FROM trace.steps WHERE session_id = %s ORDER BY ordinal", (first.session_id,)
        ).fetchall() == [(1, "tool"), (2, "outcome")]
    finally:
        ids = [first.session_id, second.session_id]
        for table in ("steps", "runs", "sessions"):
            admin.execute(f"DELETE FROM trace.{table} WHERE session_id = ANY(%s)", (ids,))
        admin.commit()


def test_trace_writer_refuses_reader_role(settings):
    with pytest.raises(TraceUnavailable, match="role rejected"):
        TraceStore(settings.reader_dsn).start()
