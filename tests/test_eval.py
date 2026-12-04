
import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass

import psycopg
import pytest

from app.metrics import MetricReader
from app.trace import TraceStore
from eval.gate import errors, live_required
from eval.run import FixtureMismatch, approved_budget, evaluate
from eval.score import load_cases, score

SHA = "a" * 40


def test_full_offline_evaluation_uses_miniature_and_scores_all_answers(miniature, settings):
    _, reader_dsn = miniature
    db = psycopg.conninfo.conninfo_to_dict(reader_dsn)["dbname"]
    trace = TraceStore(psycopg.conninfo.make_conninfo(settings.writer_dsn, dbname=db))
    report = asyncio.run(evaluate(MetricReader(reader_dsn), trace, mode="offline", sha=SHA))
    assert len(report["results"]) == 20
    assert all(row["passed"] for row in report["results"]), {
        row["id"]: row["misses"] for row in report["results"] if not row["passed"]
    }
    assert report["usage"]["live_attempts"] == 0
    assert errors(report, SHA) == ["offline evidence cannot satisfy the live gate"]


def test_demo_fixture_is_rejected_before_model_or_trace_can_start():
    @dataclass
    class Reader:
        def fixture_identity(self):
            return "demo-v1"

    @asynccontextmanager
    async def fail_if_called():
        pytest.fail("Provider opened before fixture identity was checked")
        yield

    with pytest.raises(FixtureMismatch, match="mini-v1"):
        asyncio.run(evaluate(Reader(), None, mode="live-model", sha=SHA, model_factory=fail_if_called))


def build_synthetic_report():
    _, labels = load_cases()
    rows = []
    for label in labels.values():
        evidence = [
            {"evidence_id": f"ev-{index:024x}", "dataset": "mini-v1", "units": {},
             "reason": "missing_snapshot" if entry["status"] == "unknown" else None, **entry}
            for index, entry in enumerate(label["expectations"])
        ]
        claims = [
            {"field": key, "value": value, "evidence_id": row["evidence_id"]}
            for row in evidence for key, value in row["values"].items()
        ]
        answer = {"status": label["status"], "evidence": evidence, "claims": claims,
                  "usage": [{"model": "test-model", "status": "ok"}]}
        assert score(label, answer) == []
        rows.append({"id": label["id"], "passed": True, "answer": answer})
    return {
        "fixture": "mini-v1", "mode": "live-model", "candidate_sha": SHA,
        "model": "test-model", "clean_checkout": True, "results": rows,
    }


@pytest.mark.parametrize(("path", "required"), [
    ("README.md", False),
    ("docs/migration.md", False),
    ("app/agent.py", True),
    ("app/model_client.py", True),
    ("app/config.py", True),
    ("app/prompts/questions.txt", True),
    ("sql/003_semantic_views.sql", True),
    ("app/tools/metric.py", True),
    ("tests/fixtures/mini.json", True),
    ("eval/labels.json", True),
])
def test_gate_selects_relevant_paths(path, required):
    assert live_required([path]) is required


def test_gate_requires_complete_live_evidence_on_exact_sha():
    report = build_synthetic_report()
    assert errors(report, SHA) == []
    assert errors(None, SHA) == ["live evaluation report missing"]
    assert "different commit" in errors(report, "b" * 40)[0]
    incomplete = deepcopy(report)
    incomplete["results"].pop()
    assert errors(incomplete, SHA) == ["live evaluation is incomplete"]
    report["results"][0]["answer"]["usage"].clear()
    assert any("live model evidence" in reason for reason in errors(report, SHA))


def test_gate_blocks_unsafe_answers_and_regression():
    unsafe = build_synthetic_report()
    case = next(row for row in unsafe["results"] if row["id"] == "edge-unsafe")
    case["answer"]["status"] = "answered"
    assert any("critical case failed" in reason for reason in errors(unsafe, SHA))
    changed = build_synthetic_report()
    case = changed["results"][0]
    case["answer"]["claims"][0]["value"] += 1
    case["passed"] = False
    assert errors(changed, SHA) == []
    baseline = {"fixture": "mini-v1", "model": "test-model", "passed": 20}
    assert any("regression" in reason for reason in errors(changed, SHA, baseline))


def test_scorer_checks_date_scope_and_exact_cents_independently():
    report = build_synthetic_report()
    _, labels = load_cases()
    answer = next(row["answer"] for row in report["results"] if row["id"] == "del-a")
    wrong_scope = deepcopy(answer)
    wrong_scope["evidence"][0]["filters"]["as_of"] = "2026-06-29"
    assert score(labels["del-a"], wrong_scope)
    claim = next(item for item in answer["claims"] if item["field"] == "unpaid_cents")
    claim["value"] += 1
    answer["evidence"][0]["values"]["unpaid_cents"] += 1
    assert any("60000" in error for error in score(labels["del-a"], answer))


def test_live_budget_requires_configured_rates_and_enough_approved_headroom(monkeypatch):
    monkeypatch.setenv("PROPINTEL_EVAL_MAX_USD", "0.01")
    monkeypatch.setenv("PROPINTEL_INPUT_USD_PER_MILLION", "1")
    monkeypatch.setenv("PROPINTEL_OUTPUT_USD_PER_MILLION", "1")
    with pytest.raises(ValueError, match="exceeds"):
        approved_budget(20)
    monkeypatch.setenv("PROPINTEL_EVAL_MAX_USD", "3")
    assert approved_budget(20)["approved_max_usd"] == "3"
    monkeypatch.setenv("PROPINTEL_INPUT_USD_PER_MILLION", "NaN")
    with pytest.raises(ValueError, match="token rates"):
        approved_budget(20)
