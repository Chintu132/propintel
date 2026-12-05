"""The approval queue: the analyst can only propose follow-ups, a person decides, and nothing is executed."""
import asyncio
from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from app.agent import MAX_PROPOSALS, Agent, build_system_prompt
from app.ask import AskService
from app.budget import AIConfig, Budget
from app.main import create_app
from fakes import FakeModel, answer, evidence_ids, factory_for, fmt_pct, last_result, tool, tool_results, turn

CONFIG = AIConfig(daily_usd=Decimal("1"), monthly_usd=Decimal("10"), input_usd_per_million=Decimal(1),
                  output_usd_per_million=Decimal(2), session_questions=5)


@pytest.fixture
def prompt(analytics):
    return build_system_prompt(analytics.catalog())


@pytest.fixture
def budget(settings, clock, ai_clean):
    return Budget(settings.writer_dsn, CONFIG, clock)


def run(analytics, budget, prompt, model, question):
    return asyncio.run(Agent(analytics, model, budget, prompt).ask(question))


def propose(messages, **overrides):
    """A proposal for the worst property in the last rank result, built from numbers in that result."""
    rank = next(r for r in tool_results(messages) if r.get("function") == "rank")
    row = rank["rows"][0]
    args = {"property_id": row["group_id"], "action": "review_delinquent_accounts",
            "reason": f"Delinquency is {fmt_pct(row['value'])}, the highest in the portfolio.",
            "evidence_ids": [rank["evidence_id"]]}
    args.update(overrides)
    return tool("propose_follow_up", call_id=f"call_p{len(tool_results(messages))}", **args)


def finish(messages):
    return turn(content=answer("Harbor Point has the highest delinquency. A follow-up is waiting for approval.",
                               evidence_ids(messages)))


def script(*proposal_overrides):
    steps = [turn([tool("rank", metric_id="delinquency_pct", order="worst", limit=3)])]
    for overrides in proposal_overrides:
        steps.append(lambda messages, o=overrides: turn([propose(messages, **o)]))
    steps.append(finish)
    return steps


def test_a_grounded_proposal_is_queued_not_executed(analytics, budget, prompt):
    model = FakeModel(*script({}))
    result = run(analytics, budget, prompt, model, "Who should we chase on delinquency?")
    assert result.status == "answered"
    [proposal] = result.proposals
    assert proposal["property_id"] == "harbor-point" and proposal["property_name"] == "Harbor Point"
    assert proposal["action"] == "review_delinquent_accounts" and "9.3%" in proposal["reason"]
    reply = tool_results(model.requests[2][0])[-1]
    assert reply["status"] == "pending_approval" and "Nothing has been done" in reply["note"]
    assert [s["status"] for s in result.steps] == ["ok", "queued"]


@pytest.mark.parametrize("overrides, problem", [
    ({"reason": "Delinquency is 42.0%, the highest in the portfolio."}, "not in the cited evidence"),
    ({"property_id": "no-such-place"}, "Unknown property id"),
    ({"action": "evict_resident"}, "Unknown action"),
    ({"evidence_ids": ["ev-000000000000000000000000"]}, "not returned by any tool"),
    ({"reason": ""}, "reason must be text"),
    ({"reason": "x" * 301}, "reason must be text"),
])
def test_bad_proposals_are_refused_and_nothing_is_queued(analytics, budget, prompt, overrides, problem):
    model = FakeModel(*script(overrides))
    result = run(analytics, budget, prompt, model, "Chase delinquency")
    assert result.proposals == []
    reply = tool_results(model.requests[2][0])[-1]
    assert problem in reply["error"]
    assert result.steps[-1]["status"] == "invalid"


def test_extra_arguments_and_duplicates_and_the_limit_are_refused(analytics, budget, prompt):
    model = FakeModel(*script({"note": "x"}))
    assert run(analytics, budget, prompt, model, "q").proposals == []

    model = FakeModel(*script({}, {}))
    result = run(analytics, budget, prompt, model, "q")
    assert len(result.proposals) == 1 and "already queued" in tool_results(model.requests[3][0])[-1]["error"]

    actions = ["review_delinquent_accounts", "call_property_manager", "review_leasing_activity",
               "review_renewal_pricing"]
    model = FakeModel(*script(*({"action": a} for a in actions)))
    result = run(analytics, budget, prompt, model, "q")
    assert len(result.proposals) == MAX_PROPOSALS
    assert "limit" in tool_results(model.requests[MAX_PROPOSALS + 2][0])[-1]["error"]


def test_the_prompt_tells_the_model_proposals_only_wait_for_approval(prompt):
    assert "propose_follow_up" in prompt and "Never say an action was taken" in prompt


# ---------------------------------------------------------------- API

def make_client(settings, clock, model):
    service = AskService(settings, None, CONFIG, factory_for(model), lambda: True, clock)
    from app.analytics import Analytics
    service.analytics = Analytics(settings.reader_dsn)
    return TestClient(create_app(settings, service))


def test_proposals_are_stored_with_the_turn_and_only_the_session_can_decide(settings, clock, ai_clean, admin):
    client = make_client(settings, clock, FakeModel(*script({})))
    body = client.post("/api/ask", json={"question": "Who should we chase on delinquency?"}).json()
    [proposal] = body["proposals"]
    assert proposal["status"] == "pending" and proposal["property_id"] == "harbor-point"
    stored = admin.execute("SELECT trace_id::text, status, decided_at FROM app.ai_proposals WHERE proposal_id = %s",
                           (proposal["proposal_id"],)).fetchone()
    assert stored == (body["trace_id"], "pending", None)

    listed = client.get("/api/proposals").json()["proposals"]
    assert [p["proposal_id"] for p in listed] == [proposal["proposal_id"]]

    stranger = TestClient(client.app)
    assert stranger.get("/api/proposals").json() == {"proposals": []}
    stranger.cookies.set("propintel_session", str(uuid4()))
    path = f"/api/proposals/{proposal['proposal_id']}/decision"
    assert stranger.post(path, json={"decision": "approve"}).status_code == 404

    decided = client.post(path, json={"decision": "approve", "note": "Calling Monday"}).json()
    assert decided["status"] == "approved" and decided["decision_note"] == "Calling Monday" and decided["decided_at"]
    assert client.post(path, json={"decision": "reject"}).status_code == 404  # already decided
    assert client.post(path, json={"decision": "delete"}).status_code == 422


def test_writer_can_only_change_the_decision_columns(writer, ai_clean):
    import psycopg
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        writer.execute("UPDATE app.ai_proposals SET reason = 'changed'")
    writer.rollback()
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        writer.execute("DELETE FROM app.ai_proposals")


def test_proposal_rows_reject_bad_states(admin, ai_clean):
    import psycopg
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute(
            "INSERT INTO app.ai_proposals (proposal_id, trace_id, session_id, property_id, property_name, action, "
            "reason, status) VALUES (%s, %s, %s, 'x', 'X', 'call_property_manager', 'r', 'approved')",
            (uuid4(), uuid4(), uuid4()))
    admin.rollback()


def test_a_number_from_another_property_does_not_pass(analytics, budget, prompt):
    def wrong_property(messages):
        rank = next(r for r in tool_results(messages) if r.get("function") == "rank")
        return turn([propose(messages, property_id=rank["rows"][1]["group_id"])])  # reason quotes row 0's value

    model = FakeModel(turn([tool("rank", metric_id="delinquency_pct", order="worst", limit=3)]), wrong_property,
                      finish)
    result = run(analytics, budget, prompt, model, "q")
    assert result.proposals == [] and "not in the cited evidence" in tool_results(model.requests[2][0])[-1]["error"]


def test_a_reason_about_another_property_is_refused(analytics, budget, prompt):
    def other(messages):
        rank = next(r for r in tool_results(messages) if r.get("function") == "rank")
        top, second = rank["rows"][0], rank["rows"][1]
        return turn([propose(messages, property_id=second["group_id"],
                             reason=f"{top['group_name']} delinquency is {fmt_pct(top['value'])}.")])

    model = FakeModel(turn([tool("rank", metric_id="delinquency_pct", order="worst", limit=3)]), other, finish)
    result = run(analytics, budget, prompt, model, "q")
    assert result.proposals == []
    assert "only talk about the proposed property" in tool_results(model.requests[2][0])[-1]["error"]


def test_the_turn_is_kept_when_the_queue_fails(settings, clock, ai_clean, admin, monkeypatch):
    import psycopg
    from app import proposals as queue

    def broken(*args, **kwargs):
        raise psycopg.errors.UndefinedTable("relation app.ai_proposals does not exist")

    monkeypatch.setattr(queue, "insert", broken)
    client = make_client(settings, clock, FakeModel(*script({})))
    body = client.post("/api/ask", json={"question": "Who should we chase on delinquency?"}).json()
    assert body["proposals"] == [] and "could not be queued" in body["answer_markdown"]
    stored = admin.execute("SELECT status FROM app.ai_turns WHERE trace_id = %s", (body["trace_id"],)).fetchone()
    assert stored == ("answered",)
