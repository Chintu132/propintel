"""Run tracking: every question that reaches the model leaves a run row, and /api/ops summarises them."""
from decimal import Decimal

from fastapi.testclient import TestClient

from app import ops
from app.analytics import Analytics
from app.ask import AskService
from app.budget import AIConfig
from app.main import create_app
from app.model_client import ModelFailure
from fakes import FakeModel, answer, evidence_ids, factory_for, fmt_pct, last_result, tool, turn

CONFIG = AIConfig(daily_usd=Decimal("1"), monthly_usd=Decimal("10"), input_usd_per_million=Decimal(1),
                  output_usd_per_million=Decimal(2), session_questions=5)


def client_for(settings, clock, model, config=CONFIG):
    service = AskService(settings, None, config, factory_for(model), lambda: True, clock)
    service.analytics = Analytics(settings.reader_dsn)
    return TestClient(create_app(settings, service))


def lowest_occupancy(messages):
    row = last_result(messages)["rows"][0]
    return turn(content=answer(f"{row['group_name']} has the lowest occupancy at {fmt_pct(row['value'])}.",
                               evidence_ids(messages)))


def test_answered_failed_and_budget_stopped_questions_are_all_recorded(settings, clock, ai_clean, admin):
    rank = turn([tool("rank", metric_id="occupancy_pct", order="worst", limit=3)])
    client = client_for(settings, clock, FakeModel(rank, lowest_occupancy))
    body = client.post("/api/ask", json={"question": "Lowest occupancy?"}).json()
    assert body["status"] == "answered"

    client_for(settings, clock, FakeModel(ModelFailure("model_timeout"))).post("/api/ask", json={"question": "x"})

    tiny = AIConfig(daily_usd=Decimal("0.000001"), monthly_usd=Decimal("10"), input_usd_per_million=Decimal(1),
                    output_usd_per_million=Decimal(2), session_questions=5)
    stopped = client_for(settings, clock, FakeModel(), tiny).post("/api/ask", json={"question": "x"}).json()
    assert stopped["mode"] == "budget_exhausted"  # stopped before the model: no run row for this one

    rows = admin.execute("SELECT status, trace_id::text, tools, latency_ms, cost_micro, error FROM app.ai_runs "
                         "ORDER BY created_at").fetchall()
    assert [r[0] for r in rows] == ["answered", "failed"]
    answered, failed = rows
    assert answered[1] == body["trace_id"] and answered[2] == ["rank"] and answered[4] > 0 and answered[3] >= 0
    assert failed[1] is None and failed[5] == "model_timeout"


def test_runs_hold_no_question_text_or_session(admin):
    columns = {c for (c,) in admin.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = 'app' AND table_name = 'ai_runs'")}
    assert "question" not in columns and "session_id" not in columns


def test_ops_summary_counts_cost_latency_and_tools(settings, clock, ai_clean):
    rank = turn([tool("rank", metric_id="occupancy_pct", order="worst", limit=3)])
    client = client_for(settings, clock, FakeModel(rank, lowest_occupancy))
    client.post("/api/ask", json={"question": "Lowest occupancy?"})
    summary = client.get("/api/ops").json()
    assert set(summary) == {"today", "month"}
    today = summary["today"]
    assert today["runs"] == 1 and today["status"]["answered"] == 1 and today["status"]["failed"] == 0
    assert today["run_cost_usd"] > 0 and today["cap_usd"] == 1.0 and summary["month"]["cap_usd"] == 10.0
    assert isinstance(today["spent_usd"], float) and isinstance(summary["month"]["spent_usd"], float)
    assert today["latency_ms"]["p50"] is not None and today["top_tools"] == [{"tool": "rank", "calls": 1}]


def test_a_lost_run_row_never_breaks_an_answer():
    from app.agent import Usage
    assert ops.record_run("host=127.0.0.1 port=1 connect_timeout=1", "answered", 5, Usage(), []) is False


def test_ops_needs_the_database(clock):
    from app.config import Settings
    client = TestClient(create_app(Settings(), AskService(Settings(), None, CONFIG, clock=clock)))
    assert client.get("/api/ops").status_code == 503


def test_spent_comes_from_the_budget_table(settings, admin, ai_clean):
    from datetime import datetime, timezone
    when = datetime(2031, 3, 15, 12, tzinfo=timezone.utc)
    admin.execute("INSERT INTO app.ai_budget (period_kind, period_start, spent_micro, reserved_micro) VALUES "
                  "('day', '2031-03-15', 40000, 5000), ('month', '2031-03-01', 900000, 0)")
    admin.commit()
    summary = ops.summary(settings.writer_dsn, CONFIG, when)
    assert summary["today"]["spent_usd"] == 0.045 and summary["month"]["spent_usd"] == 0.9
    assert summary["today"]["runs"] == 0  # eval or other spend shows up even with no app runs
