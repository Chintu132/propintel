"""Proposed actions, their approval, and the AI Health records."""
import json

from fastapi.testclient import TestClient
import psycopg
import pytest

from app.main import create_app
from app.proposals import MAX_PER_SESSION, ProposalError, Proposals
from fakes import FakeModel, answer, evidence_ids, tool, turn
from test_ask_api import make_client

DRAFT = {"action": "make_ready_backlog", "property_id": "cedar-commons", "month": "2026-06"}


@pytest.fixture
def visitor(settings, ai_clean):
    return TestClient(create_app(settings))


def audit(admin, proposal_id):
    return [e for e, in admin.execute("SELECT event FROM ops.action_audit WHERE proposal_id = %s ORDER BY audit_id", (proposal_id,))]


def test_an_action_waits_until_a_person_approves_it(visitor, admin):
    made = visitor.post("/api/proposals", json=DRAFT).json()
    assert made["status"] == "proposed" and made["decided_at"] is None and audit(admin, made["proposal_id"]) == ["proposed"]
    plan = visitor.get("/api/actions", params={"property_id": "cedar-commons", "month": "2026-06"}).json()
    assert made["evidence_ids"] == [plan["evidence_id"]]
    assert visitor.post("/api/proposals", json=DRAFT).json()["proposal_id"] == made["proposal_id"]  # no duplicate draft
    done = visitor.post(f"/api/proposals/{made['proposal_id']}/decision", json={"decision": "approved"}).json()
    assert done["status"] == "approved" and done["decided_at"]
    assert audit(admin, made["proposal_id"]) == ["proposed", "approved"]
    assert [r["status"] for r in visitor.get("/api/proposals").json()["rows"]] == ["approved"]


@pytest.mark.parametrize("second", ["approved", "rejected"])
def test_a_decision_is_final(visitor, admin, second):
    key = visitor.post("/api/proposals", json=DRAFT).json()["proposal_id"]
    assert visitor.post(f"/api/proposals/{key}/decision", json={"decision": "approved"}).status_code == 200
    again = visitor.post(f"/api/proposals/{key}/decision", json={"decision": second})
    assert again.status_code == 409 and "already approved" in again.json()["detail"]
    assert audit(admin, key) == ["proposed", "approved"]


def test_another_session_cannot_see_or_approve_it(visitor, settings, admin):
    key = visitor.post("/api/proposals", json=DRAFT).json()["proposal_id"]
    stranger = TestClient(create_app(settings))
    assert stranger.get("/api/proposals").json()["rows"] == []
    assert stranger.post(f"/api/proposals/{key}/decision", json={"decision": "approved"}).status_code == 404
    assert audit(admin, key) == ["proposed"]


@pytest.mark.parametrize("change", [{"action": "evict_everyone"}, {"action": "renewal_pricing"}, {"property_id": "nowhere"},
                                    {"month": "2031-01"}, {"month": "x"}, {"evidence_ids": ["ev-" + "0" * 24]}, {"source": "agent"}])
def test_only_recommended_actions_can_be_proposed(visitor, admin, change):
    before = admin.execute("SELECT count(*) FROM ops.proposed_action").fetchone()
    assert visitor.post("/api/proposals", json={**DRAFT, **change}).status_code in (400, 404, 422)
    admin.rollback()
    assert admin.execute("SELECT count(*) FROM ops.proposed_action").fetchone() == before


def test_the_log_itself_refuses_unlisted_actions_and_missing_evidence(settings, ai_clean):
    from uuid import uuid4
    log, me = Proposals(settings.writer_dsn), uuid4()
    for action, evidence in (("evict_everyone", ["ev-1"]), ("make_ready_backlog", [])):
        with pytest.raises(ProposalError) as error:
            log.create(me, "agent", action, "cedar-commons", "2026-06", evidence)
        assert error.value.status == 422
    for n in range(MAX_PER_SESSION):
        log.create(me, "agent", "make_ready_backlog", f"p{n}", "2026-06", ["ev-1"])
    with pytest.raises(ProposalError) as error:
        log.create(me, "agent", "make_ready_backlog", "one-more", "2026-06", ["ev-1"])
    assert error.value.status == 429


@pytest.mark.parametrize("statement", [
    "UPDATE ops.action_audit SET event = 'approved'", "DELETE FROM ops.action_audit", "DELETE FROM ops.proposed_action",
    "UPDATE ops.proposed_action SET action = 'x'", "SELECT * FROM ops.ticket", "UPDATE ops.ai_run SET cost_micro = 0"])
def test_the_app_cannot_rewrite_history(writer, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        writer.execute(statement)


def drafting(action="make_ready_backlog", property_id="cedar-commons", evidence=None,
             calls=(("recommended_actions", {"property_id": "cedar-commons"}),)):
    def finish(messages):
        body = json.loads(answer("Here is a draft for you to decide on.", evidence_ids(messages)))
        body["proposed_action"] = {"action": action, "property_id": property_id, "evidence_ids": evidence or evidence_ids(messages)}
        return turn(content=json.dumps(body))
    return FakeModel(turn([tool(name, call_id=f"c{n}", **args) for n, (name, args) in enumerate(calls)]), finish)


def test_the_analyst_can_draft_but_not_approve(settings, clock, ai_clean, admin):
    client, _ = make_client(settings, clock, drafting())
    body = client.post("/api/ask", json={"question": "Draft the top action for Cedar Commons"}).json()
    assert body["status"] == "answered" and body["proposal"]["status"] == "proposed" and body["proposal"]["source"] == "agent"
    assert body["proposal"]["month"] == "2026-06" and body["proposal"]["evidence_ids"] == [body["evidence"][0]["evidence_id"]]
    assert audit(admin, body["proposal"]["proposal_id"]) == ["proposed"]


@pytest.mark.parametrize("bad", [
    {"action": "evict_everyone"}, {"action": "concession_use"}, {"property_id": "harbor-point"}, {"property_id": "cedar"},
    {"evidence": ["ev-" + "0" * 24]}, {"calls": [("property_profile", {"property_id": "cedar-commons"})]},
    {"calls": [("recommended_actions", {"property_id": "cedar-commons", "month": "2025-03"})]}])
def test_a_bad_draft_from_the_analyst_is_dropped(settings, clock, ai_clean, bad):
    client, _ = make_client(settings, clock, drafting(**bad))
    body = client.post("/api/ask", json={"question": "Draft something"}).json()
    assert body["status"] == "answered" and "proposal" not in body
    assert client.get("/api/proposals").json()["rows"] == []


def test_the_draft_uses_the_month_of_the_result_that_recommends_it(settings, clock, ai_clean):
    calls = [("rank", {"metric_id": "occupancy_pct", "month": "2025-03"}), ("recommended_actions", {"month": "2026-05"})]
    client, _ = make_client(settings, clock, drafting(calls=calls))
    assert client.post("/api/ask", json={"question": "Draft it"}).json()["proposal"]["month"] == "2026-05"


def test_health_counts_calls_failures_and_cost_without_any_question_text(settings, clock, ai_clean, admin):
    before = TestClient(create_app(settings)).get("/api/ai-health").json()
    wrong = turn(content=answer("Occupancy is 12.34%."))
    model = FakeModel(turn([tool("rank", metric_id="nope"), tool("evil secret name", call_id="c2"), tool("watchlist", call_id="c3")]), wrong, wrong)
    client, _ = make_client(settings, clock, model)
    question = "A very private question 98765"
    assert client.post("/api/ask", json={"question": question}).json()["status"] == "tables_only"
    data = client.get("/api/ai-health").json()
    assert data["questions"] == before["questions"] + 1 and data["tables_only"] == before["tables_only"] + 1
    assert data["grounding_failures"] == before["grounding_failures"] + 2 and data["tool_errors"] == before["tool_errors"] + 2
    calls = {(c["kind"], c["name"]): c for c in data["calls"]}
    assert calls["model", "fake-model"]["calls"] >= 3 and calls["tool", "watchlist"]["p95_ms"] >= calls["tool", "watchlist"]["p50_ms"] >= 0
    assert ("tool", "unknown") in calls
    assert data["spend"][0]["spent_usd"] > 0 and data["spend"][0]["cap_usd"] == 1.0
    text = json.dumps(data)
    assert "98765" not in text and "secret" not in text and "session" not in text
    columns = {c for c, in admin.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = 'ops' "
                                         "AND table_name IN ('ai_run', 'ai_call')")}
    assert columns == {"run_id", "created_at", "status", "grounding_failures", "cost_micro", "kind", "name", "ms", "error"}


def test_without_a_database_the_new_pages_fail_politely():
    from app.config import Settings
    client = TestClient(create_app(Settings(reader_dsn="", writer_dsn="")))
    assert client.get("/api/ai-health").status_code == 503 and client.get("/api/proposals").status_code == 503
