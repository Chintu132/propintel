from decimal import Decimal

from fastapi.testclient import TestClient
import pytest

from app import recordings
from app.ask import AskService
from app.budget import AIConfig
from app.main import create_app
from app.model_client import ModelFailure
from fakes import FakeModel, answer, evidence_ids, factory_for, fmt_pct, last_result, tool, turn

CONFIG = AIConfig(daily_usd=Decimal("1"), monthly_usd=Decimal("10"), input_usd_per_million=Decimal(1),
                  output_usd_per_million=Decimal(2), session_questions=3)
TOP_KEYS = {"mode", "status", "answer_markdown", "message", "evidence", "chart", "follow_ups", "usage", "trace_id",
            "proposals", "suggestions"}
USAGE_KEYS = {"model_calls", "tool_calls", "input_tokens", "output_tokens", "cost_usd"}


def make_client(settings, clock, model=None, config=CONFIG, configured=True):
    service = AskService(settings, None, config, factory_for(model), lambda: configured, clock)
    from app.analytics import Analytics
    service.analytics = Analytics(settings.reader_dsn)
    return TestClient(create_app(settings, service)), service


def occupancy_script():
    def finish(messages):
        row = last_result(messages)["rows"][0]
        chart = {"evidence_id": last_result(messages)["evidence_id"], "type": "bar", "x": "group_name",
                 "y": ["value"], "title": "Lowest occupancy"}
        return turn(content=answer(f"{row['group_name']} has the lowest occupancy at {fmt_pct(row['value'])}.",
                                   evidence_ids(messages), chart, ["Why is it low?"]))
    return [turn([tool("rank", metric_id="occupancy_pct", order="worst", limit=3)]), finish]


def test_unconfigured_deployment_answers_helpfully_instead_of_failing(settings, clock, ai_clean):
    client, _ = make_client(settings, clock, FakeModel(), AIConfig(), configured=False)
    body = client.post("/api/ask", json={"question": "Which properties need attention?"}).json()
    assert set(body) == TOP_KEYS and body["mode"] == "unavailable"
    assert body["evidence"] == [] and body["chart"] is None and body["follow_ups"] == []
    assert set(body["usage"]) == USAGE_KEYS and body["usage"]["model_calls"] == 0
    assert any(s["path"] == "/api/watchlist" for s in body["suggestions"])
    assert "no AI" in body["answer_markdown"] or "need no AI" in body["answer_markdown"]
    assert client.get("/api/ask/status").json() == {"live": False, "budget": "off"}


def test_suggestions_point_at_matching_analyses(settings, clock, ai_clean):
    client, _ = make_client(settings, clock, FakeModel(), AIConfig(), configured=False)
    paths = [s["path"] for s in client.post("/api/ask", json={"question": "Why did Cedar Commons occupancy drop?"}
                                              ).json()["suggestions"]]
    assert "/api/property/cedar-commons" in paths
    assert any(p.startswith("/api/what-changed?") and "cedar-commons" in p for p in paths)
    ranking = client.post("/api/ask", json={"question": "Rank properties by delinquency"}).json()["suggestions"]
    assert any("delinquency_pct" in s["path"] for s in ranking)
    assert "Rank communities by delinquency" in [s["label"] for s in ranking][-1]
    assert all("this metric" not in s["label"] for s in ranking)


def test_live_answer_has_the_contracted_shape(settings, clock, ai_clean, admin):
    model = FakeModel(*occupancy_script())
    client, _ = make_client(settings, clock, model)
    assert client.get("/api/ask/status").json() == {"live": True, "budget": "available"}
    response = client.post("/api/ask", json={"question": "Which property has the lowest occupancy?"})
    body = response.json()
    assert response.status_code == 200 and set(body) == TOP_KEYS and body["mode"] == "live" and body["status"] == "answered"
    assert "lowest occupancy at" in body["answer_markdown"] and body["follow_ups"] == ["Why is it low?"]
    [evidence] = body["evidence"]
    assert {"evidence_id", "function", "rows", "definitions"} <= set(evidence) and evidence["function"] == "rank"
    assert evidence["definitions"][0]["id"] == "occupancy_pct" and len(evidence["rows"]) == 3
    assert set(body["chart"]) == {"evidence_id", "type", "x", "y", "title"}
    assert body["chart"]["evidence_id"] == evidence["evidence_id"]
    assert set(body["usage"]) == USAGE_KEYS and body["usage"]["model_calls"] == 2 and body["usage"]["tool_calls"] == 1
    assert isinstance(body["usage"]["cost_usd"], float) and body["usage"]["cost_usd"] > 0
    assert "propintel_session" in response.cookies and "httponly" in response.headers["set-cookie"].lower()
    stored = admin.execute("SELECT status, question FROM app.ai_turns WHERE trace_id = %s", (body["trace_id"],)).fetchone()
    assert stored == ("answered", "Which property has the lowest occupancy?")


def test_follow_up_question_sees_the_previous_turn(settings, clock, ai_clean):
    def first(messages):
        row = last_result(messages)["rows"][0]
        return turn(content=answer(f"Harbor Point occupancy is {fmt_pct(row['occupancy_pct'])}.", evidence_ids(messages)))

    def second_call(messages):
        context = messages[1]["content"]
        assert "Harbor Point" in context and "harbor-point" in context and "metrics" in context
        assert messages[-1]["content"] == "and how about Lakeshore?"
        return turn([tool("metrics", metric_ids=["occupancy_pct"], scope={"level": "region", "ids": ["lakeshore"]})])

    def second(messages):
        row = last_result(messages)["rows"][0]
        return turn(content=answer(f"Lakeshore occupancy is {fmt_pct(row['occupancy_pct'])}.", evidence_ids(messages)))

    model = FakeModel(
        turn([tool("metrics", metric_ids=["occupancy_pct"], scope={"level": "property", "ids": ["harbor-point"]})]),
        first, second_call, second)
    client, _ = make_client(settings, clock, model)
    one = client.post("/api/ask", json={"question": "What is Harbor Point occupancy?"}).json()
    two = client.post("/api/ask", json={"question": "and how about Lakeshore?"}).json()
    assert one["mode"] == two["mode"] == "live" and "Lakeshore occupancy is" in two["answer_markdown"]
    # a different browser (no cookie) starts with no history
    fresh = TestClient(client.app)
    model.steps += [lambda m: turn(content=answer("I need to know which property."))]
    fresh.post("/api/ask", json={"question": "and how about Lakeshore?"})
    assert len(model.requests[-1][0]) == 2  # system + question only


def test_session_limit_then_other_sessions_still_work(settings, clock, ai_clean):
    model = FakeModel(*[turn(content=answer("I can only discuss portfolio analytics.")) for _ in range(5)])
    client, _ = make_client(settings, clock, model)
    modes = [client.post("/api/ask", json={"question": f"hello {n}"}).json()["mode"] for n in range(4)]
    assert modes == ["live", "live", "live", "session_limit"] and model.calls == 3
    limited = client.post("/api/ask", json={"question": "again"}).json()
    assert set(limited) == TOP_KEYS and limited["suggestions"] and "3 AI questions" in limited["message"]
    assert TestClient(client.app).post("/api/ask", json={"question": "new browser"}).json()["mode"] == "live"


def test_budget_exhausted_payload_and_status(settings, clock, ai_clean):
    tiny = AIConfig(daily_usd=Decimal("0.000001"), monthly_usd=Decimal(1), input_usd_per_million=Decimal(1),
                    output_usd_per_million=Decimal(2), session_questions=3)
    model = FakeModel()
    client, _ = make_client(settings, clock, model, tiny)
    body = client.post("/api/ask", json={"question": "Rank properties by delinquency"}).json()
    assert body["mode"] == "budget_exhausted" and set(body) == TOP_KEYS and body["suggestions"]
    assert model.calls == 0 and client.get("/api/ask/status").json() == {"live": True, "budget": "used up"}


def test_spending_flips_the_status_band(settings, clock, ai_clean):
    cfg = AIConfig(daily_usd=Decimal("0.02"), monthly_usd=Decimal(10), input_usd_per_million=Decimal(1),
                   output_usd_per_million=Decimal(2), session_questions=9)
    client, service = make_client(settings, clock, FakeModel(), cfg)
    assert client.get("/api/ask/status").json()["budget"] == "available"
    service.budget.settle(service.budget.reserve(1000, 500), 19_000)
    assert client.get("/api/ask/status").json()["budget"] == "used up"
    clock.now = clock.now.replace(day=16)
    assert client.get("/api/ask/status").json()["budget"] == "available"


def test_unverifiable_answer_returns_tables_not_the_narrative(settings, clock, ai_clean):
    bad = lambda m: turn(content=answer("Occupancy is 71.3% there.", evidence_ids(m)))
    model = FakeModel(turn([tool("rank", metric_id="occupancy_pct", limit=2)]), bad, bad)
    client, _ = make_client(settings, clock, model)
    body = client.post("/api/ask", json={"question": "lowest occupancy?"}).json()
    assert body["mode"] == "live" and "71.3" not in body["answer_markdown"] and "verify" in body["answer_markdown"]
    assert body["evidence"][0]["function"] == "rank" and body["chart"] is None and body["follow_ups"] == []


def test_model_outage_degrades_to_unavailable_and_gives_the_question_back(settings, clock, ai_clean):
    model = FakeModel(ModelFailure("model_unavailable"), turn(content=answer("I can only discuss analytics.")))
    client, _ = make_client(settings, clock, model)
    bodies = [client.post("/api/ask", json={"question": f"q{n}"}).json() for n in range(2)]
    assert bodies[0]["mode"] == "unavailable" and set(bodies[0]) == TOP_KEYS and bodies[0]["suggestions"]
    assert bodies[1]["mode"] == "live"  # the failed attempt did not use one of the session's questions


def test_bad_requests_are_rejected_without_calling_the_model(settings, clock, ai_clean):
    model = FakeModel()
    client, _ = make_client(settings, clock, model)
    assert client.post("/api/ask", json={"question": "   "}).status_code == 422
    assert client.post("/api/ask", json={"question": "x" * 401}).status_code == 422
    assert client.post("/api/ask", json={"question": "hi", "extra": 1}).status_code == 422
    assert client.post("/api/ask", json={}).status_code == 422 and model.calls == 0


def test_a_malformed_session_cookie_is_replaced_by_a_fresh_server_issued_one(settings, clock, ai_clean):
    model = FakeModel(turn(content=answer("Nothing yet.")))
    client, _ = make_client(settings, clock, model)
    response = client.post("/api/ask", json={"question": "hi"}, headers={"Cookie": "propintel_session=not-a-uuid"})
    assert response.json()["mode"] == "live"
    assert "not-a-uuid" not in response.headers["set-cookie"]


def test_recorded_endpoint_serves_only_pinned_answers(settings, clock, ai_clean):
    model = FakeModel(*occupancy_script(), turn(content=answer("I can only discuss analytics.")))
    client, _ = make_client(settings, clock, model)
    assert client.get("/api/recorded").json() == []
    good = client.post("/api/ask", json={"question": "Which property has the lowest occupancy?"}).json()
    other = client.post("/api/ask", json={"question": "other"}).json()
    assert client.get("/api/recorded").json() == []
    assert recordings.pin(settings.writer_dsn, good["trace_id"]) is True
    assert recordings.pin(settings.writer_dsn, good["trace_id"]) is False  # already pinned
    [item] = client.get("/api/recorded").json()
    assert item["mode"] == "recorded" and item["question"] == "Which property has the lowest occupancy?"
    assert item["answer_markdown"] == good["answer_markdown"] and item["chart"] == good["chart"]
    assert item["evidence"][0]["evidence_id"] == good["evidence"][0]["evidence_id"]
    assert recordings.pin(settings.writer_dsn, other["trace_id"]) is True  # an answered trace with no numbers
    assert recordings.pin(settings.writer_dsn, "00000000-0000-0000-0000-000000000000") is False
    assert recordings.pin(settings.writer_dsn, good["trace_id"], on=False) is True
    assert [i["trace_id"] for i in client.get("/api/recorded").json()] == [other["trace_id"]]


def test_unverified_tables_only_traces_cannot_be_pinned(settings, clock, ai_clean):
    bad = lambda m: turn(content=answer("Occupancy is 71.3%.", evidence_ids(m)))
    model = FakeModel(turn([tool("rank", metric_id="occupancy_pct", limit=2)]), bad, bad)
    client, _ = make_client(settings, clock, model)
    body = client.post("/api/ask", json={"question": "x"}).json()
    assert recordings.pin(settings.writer_dsn, body["trace_id"]) is False
    assert client.get("/api/recorded").json() == []


def test_recordings_cli_pins_with_the_writer_dsn(settings, clock, ai_clean, monkeypatch, capsys):
    model = FakeModel(turn(content=answer("I can only discuss portfolio analytics.")))
    client, _ = make_client(settings, clock, model)
    trace_id = client.post("/api/ask", json={"question": "hello"}).json()["trace_id"]
    monkeypatch.setenv("PROPINTEL_WRITER_DSN", settings.writer_dsn)
    assert recordings.main(["pin", trace_id]) == 0
    assert recordings.main(["list"]) == 0 and "PINNED" in capsys.readouterr().out
    assert recordings.main(["unpin", trace_id]) == 0
    assert recordings.main(["pin", "00000000-0000-0000-0000-000000000000"]) == 1
    monkeypatch.delenv("PROPINTEL_WRITER_DSN")
    with pytest.raises(SystemExit):
        recordings.main(["pin", trace_id])


def test_existing_endpoints_still_work_without_a_database():
    client = TestClient(create_app(__import__("app.config", fromlist=["Settings"]).Settings()))
    body = client.post("/api/ask", json={"question": "anything"}).json()
    assert body["mode"] == "unavailable" and client.get("/api/recorded").json() == []
    assert client.get("/api/ask/status").json()["live"] is False
