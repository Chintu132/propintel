import asyncio
from decimal import Decimal

import pytest

from app.agent import Agent, build_system_prompt
from app.budget import AIConfig, Budget
from eval import golden
from fakes import FakeModel, answer, evidence_ids, tool, turn

CONFIG = AIConfig(daily_usd=Decimal(50), monthly_usd=Decimal(500), input_usd_per_million=Decimal(1),
                  output_usd_per_million=Decimal(2), session_questions=50)
ENTRIES = golden.load()


def test_the_set_has_25_questions_and_5_follow_ups():
    assert len(ENTRIES) == 25 and len({e["id"] for e in ENTRIES}) == 25
    follow_ups = [e for e in ENTRIES if e["follow_up_of"]]
    assert len(follow_ups) == 5
    ids = [e["id"] for e in ENTRIES]
    assert all(ids.index(e["follow_up_of"]) < ids.index(e["id"]) for e in follow_ups)
    assert {c["name"] for e in ENTRIES for c in e["calls"]} == {
        "rank", "trend", "what_changed", "compare", "watchlist", "property_profile", "upcoming_expirations", "metrics"}


@pytest.mark.parametrize("entry", ENTRIES, ids=[e["id"] for e in ENTRIES])
def test_every_key_number_resolves_from_the_analytics_layer(analytics, entry):
    shown = golden.expected_numbers(analytics, entry)
    assert shown and all(any(ch.isdigit() for ch in s) for s in shown)


def test_known_values_match_the_planted_stories(analytics):
    by_id = {e["id"]: e for e in ENTRIES}
    assert golden.expected_numbers(analytics, by_id["g01"])[0] == "9.3%"            # Harbor Point leads delinquency
    cedar = golden.expected_numbers(analytics, by_id["g06"])
    assert cedar[0].endswith("%") and float(cedar[0][:-1]) > 93 and float(cedar[1][:-1]) < 90
    assert golden.expected_numbers(analytics, by_id["g13"])[2] == "12"             # Cedar Commons make-ready backlog


def test_appears_matches_whole_numbers_only():
    assert golden.appears("Harbor Point is at 9.3% now.", "9.3%")
    assert not golden.appears("Harbor Point is at 19.3% now.", "9.3%")
    assert not golden.appears("Rent is $11,234.", "$1,234")
    assert golden.appears("Rent is $1,234, up.", "$1,234")


def test_scripted_model_answers_all_25_through_the_whole_pipeline(analytics, settings, clock, ai_clean):
    """A scripted model calls the expected tools and states the expected numbers: the answers must pass the
    grounding check, cite their evidence, and contain every key number (follow-ups use the session history)."""
    prompt = build_system_prompt(analytics.catalog())
    history, finished = [], {}
    for entry in ENTRIES:
        calls = [tool(c["name"], call_id=f"c{n}", **c["args"]) for n, c in enumerate(entry["calls"])]
        shown = golden.expected_numbers(analytics, entry)

        def finish(messages, shown=shown):
            return turn(content=answer("Key figures, including earlier values that were reported: " + "; ".join(shown) + ".", evidence_ids(messages)))

        model = FakeModel(turn(calls), finish)
        prior = [h for h in history if h["id"] == entry["follow_up_of"]] if entry["follow_up_of"] else []
        result = asyncio.run(Agent(analytics, model, Budget(settings.writer_dsn, CONFIG, clock), prompt)
                             .ask(entry["question"], prior))
        assert result.status == "answered", entry["id"]
        assert all(golden.appears(result.answer_markdown, s) for s in shown), entry["id"]
        assert result.usage.model_calls == 2
        if prior:
            assert entry["follow_up_of"] in model.requests[0][0][1]["content"] or prior[0]["question"] in \
                model.requests[0][0][1]["content"]
        history.append({"id": entry["id"], "question": entry["question"], "answer": result.answer_markdown,
                        "tools": [{"fn": s["tool"], "args": s["args"]} for s in result.steps if s.get("status") == "ok"]})
        finished[entry["id"]] = result
    assert len(finished) == 25


def test_live_runner_refuses_without_budget_settings_or_a_key(monkeypatch, capsys):
    from eval import run_live
    for name in ("PROPINTEL_INPUT_USD_PER_MILLION", "PROPINTEL_OUTPUT_USD_PER_MILLION", "PROPINTEL_OPENAI_API_KEY",
                 "PROPINTEL_ENABLE_LIVE_MODEL", "PROPINTEL_OPENAI_MODEL"):
        monkeypatch.delenv(name, raising=False)
    assert run_live.main([]) == 2
    out = capsys.readouterr().out
    assert "Refusing to run" in out and "PROPINTEL_INPUT_USD_PER_MILLION" in out
    # a key alone is not enough: the budget settings are what it insists on
    monkeypatch.setenv("PROPINTEL_ENABLE_LIVE_MODEL", "1")
    monkeypatch.setenv("PROPINTEL_OPENAI_API_KEY", "sk-test-not-real")
    monkeypatch.setenv("PROPINTEL_OPENAI_MODEL", "some-model")
    assert run_live.main(["--limit", "3"]) == 2
    assert run_live.main(["--list"]) == 0
