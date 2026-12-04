
import psycopg
import pytest

from app.trace import TraceStore, TraceUnavailable


def test_trace_stays_append_only_and_bound_to_server_owned_session(miniature, settings):
    admin, reader_dsn = miniature
    db = psycopg.conninfo.conninfo_to_dict(reader_dsn)["dbname"]
    dsn = psycopg.conninfo.make_conninfo(settings.writer_dsn, dbname=db)
    traced = TraceStore(dsn)
    first = traced.start()
    second = traced.start()
    traced.append(first, "tool", {"status": "observed"})
    traced.append(first, "outcome", {"status": "answered"})
    assert first.session_id != second.session_id and first.run_id != second.run_id
    with psycopg.connect(dsn) as writer:
        writer.execute("SELECT set_config('propintel.session_id', %s, true)", (str(second.session_id),))
        assert writer.execute("SELECT * FROM trace.steps").fetchall() == []
        with pytest.raises(psycopg.errors.InsufficientPrivilege), writer.transaction():
            writer.execute("UPDATE trace.steps SET detail='{}'")
    assert admin.execute("SELECT ordinal, kind FROM trace.steps ORDER BY ordinal").fetchall() == [
        (1, "tool"), (2, "outcome"),
    ]


def test_trace_writer_refuses_reader_role(miniature):
    _, reader_dsn = miniature
    with pytest.raises(TraceUnavailable, match="role rejected"):
        TraceStore(reader_dsn).start()
