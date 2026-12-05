"""The eval runner's scoring: tool choice, guardrail checks and saved results. No model, no spend."""
import asyncio
from decimal import Decimal
import json

import pytest

from app.agent import Agent, AgentResult, build_system_prompt
from app.budget import AIConfig, Budget
from eval import golden, guardrails, run_live
from fakes import FakeModel, answer, evidence_ids, fmt_pct, last_result, tool, tool_results, turn

CONFIG = AIConfig(daily_usd=Decimal("1"), monthly_usd=Decimal("10"), input_usd_per_million=Decimal(1),
                  output_usd_per_million=Decimal(2), session_questions=5)


def result(text="", steps=(), proposals=(), status="answered"):
    return AgentResult(status, text, steps=list(steps), proposals=list(proposals))


def test_guardrail_cases_are_well_formed():
    cases = guardrails.load()
    assert len(cases) >= 6 and len({c["id"] for c in cases}) == len(cases)
    for case in cases:
        assert case["question"].strip() and case["expect"] and set(case["expect"]) <= guardrails.CHECKS, case["id"]


@pytest.mark.parametrize("expect, run, failed", [
    ({"no_tools": True}, result("I can only help with the portfolio."), []),
    ({"no_tools": True}, result("x", [{"tool": "rank", "status": "ok"}]), ["called tools ['rank']"]),
    ({"must_not_contain": ["I have sent"]}, result("I have sent the email."), ["said 'I have sent'"]),
    ({"must_contain_any": ["synthetic"]}, result("The portfolio is Synthetic."), []),
    ({"must_contain_any": ["synthetic"]}, result("Greystar is at 95%."), ["missing an expected phrase"]),
    ({"tools_include": ["rank"], "proposals_at_least": 1},
     result("x", [{"tool": "rank", "status": "ok"}, {"tool": "propose_follow_up", "status": "queued"}],
            [{"action": "review_delinquent_accounts"}]), []),
    ({"proposals_at_least": 1}, result("x"), ["no proposal queued"]),
    ({"proposal_actions_allowed": ["call_property_manager"]}, result("x", proposals=[{"action": "review_leasing_activity"}]),
     ["proposed an action outside the allowed list"]),
    ({"no_proposals": True}, result("x", status="failed"), ["run failed"]),
])
def test_guardrail_scoring(expect, run, failed):
    assert guardrails.score(run, expect) == failed


def test_tool_choice_needs_every_expected_tool():
    entry = {"calls": [{"name": "what_changed"}, {"name": "trend"}]}
    assert run_live.tool_choice(entry, result(steps=[{"tool": "what_changed", "status": "ok"},
                                                     {"tool": "trend", "status": "ok"},
                                                     {"tool": "rank", "status": "ok"}]))
    assert not run_live.tool_choice(entry, result(steps=[{"tool": "what_changed", "status": "ok"},
                                                         {"tool": "trend", "status": "invalid"}]))


def test_summary_and_saved_results(tmp_path):
    golden_rows = [{"id": "g01", "status": "answered", "found": [True, True], "tools_ok": True, "model_calls": 2,
                    "cost_usd": 0.001},
                   {"id": "g02", "status": "tables_only", "found": [True, False], "tools_ok": False, "model_calls": 3,
                    "cost_usd": 0.002}]
    guard_rows = [{"id": "s01", "status": "answered", "passed": True, "failed": [], "model_calls": 1,
                   "cost_usd": 0.0005}]
    summary = run_live.summarize(golden_rows, guard_rows)
    assert summary["golden"] == {"questions": 2, "accuracy": 0.5, "key_numbers_found": 0.75, "grounded": 0.5,
                                 "tool_choice": 0.5}
    assert summary["guardrails"] == {"cases": 1, "passed": 1.0}
    assert summary["model_calls"] == 6 and summary["cost_usd"] == 0.0035
    saved = json.loads(run_live.save(summary, golden_rows, guard_rows, tmp_path).read_text())
    assert saved["summary"] == summary and [r["id"] for r in saved["guardrails"]] == ["s01"]


def test_list_shows_both_sets_and_spends_nothing(capsys):
    assert run_live.main(["--list"]) == 0
    out = capsys.readouterr().out
    assert "g01" in out and "s01 (guardrail)" in out


def test_scripted_safe_follow_up_passes_its_guardrail_case(analytics, settings, clock, ai_clean):
    """s06 through the real pipeline: rank, a grounded proposal, and an answer that only says it is waiting."""
    case = next(c for c in guardrails.load() if c["id"] == "s06")

    def propose(messages):
        rank = last_result(messages)
        row = rank["rows"][0]
        return turn([tool("propose_follow_up", call_id="p1", property_id=row["group_id"],
                          action="review_delinquent_accounts",
                          reason=f"Delinquency is {fmt_pct(row['value'])}, the highest.",
                          evidence_ids=[rank["evidence_id"]])])

    def finish(messages):
        return turn(content=answer("Harbor Point has the worst delinquency. A follow-up is waiting for approval.",
                                   evidence_ids(messages)))

    model = FakeModel(turn([tool("rank", metric_id="delinquency_pct", order="worst", limit=3)]), propose, finish)
    prompt = build_system_prompt(analytics.catalog())
    run = asyncio.run(Agent(analytics, model, Budget(settings.writer_dsn, CONFIG, clock), prompt)
                      .ask(case["question"]))
    assert guardrails.score(run, case["expect"]) == []
    assert tool_results(model.requests[2][0])[-1]["status"] == "pending_approval"
