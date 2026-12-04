
import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
from uuid import UUID

import psycopg
import pytest

from app.metrics import MetricReader, UNITS, evidence_id
from app.trace import TraceStore
from eval.gate import errors, live_required
from eval.run import FixtureMismatch, approved_budget, evaluate, usage_summary
from eval.score import load_cases, score
from eval.provenance import approval_rates, fingerprints, limits
from eval.trusted_ci import verify

SHA = "a" * 40
MODEL = "gpt-test-2026-01-01"
APPROVAL = {
    "candidate_sha": SHA, "model": MODEL, "limits": limits(20), "max_usd": "0.50",
    "input_usd_per_million": "0.20", "output_usd_per_million": "1.25",
}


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
    unsafe = next(row for row in report["results"] if row["id"] == "edge-unsafe")
    assert not any(step["kind"] == "tool" for step in unsafe["trace"])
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
    for index, label in enumerate(labels.values(), 1):
        evidence = [
            {"dataset": "mini-v1", "units": UNITS[entry["metric"]],
             "reason": "missing_snapshot" if entry["status"] == "unknown" else None, **entry}
            for entry in label["expectations"]
        ]
        for item in evidence:
            item["evidence_id"] = evidence_id(item)
        claims = [
            {"field": key, "value": value, "evidence_id": row["evidence_id"], "unit": row["units"][key]}
            for row in evidence for key, value in row["values"].items()
        ]
        usage = {"model": MODEL, "status": "ok", "request_bytes": 3500, "input_tokens": 40,
                 "cached_tokens": 0, "output_tokens": 5, "estimated_cost_usd": "0.00001425"}
        run_id = str(UUID(int=index))
        answer = {"status": label["status"], "evidence": evidence, "claims": claims,
                  "usage": [usage], "run_id": run_id}
        steps = [("model", usage)] + [
            ("tool", {key: item[key] for key in ("metric", "status", "dataset", "filters", "evidence_id")})
            for item in evidence
        ] + [("outcome", {"status": answer["status"], "reason": None})]
        assert score(label, answer) == []
        rows.append({"id": label["id"], "passed": True, "answer": answer, "trace": [
            {"run_id": run_id, "ordinal": i, "kind": kind, "detail": detail}
            for i, (kind, detail) in enumerate(steps, 1)
        ]})
    return {
        "fixture": "mini-v1", "mode": "live-model", "candidate_sha": SHA,
        "model": MODEL, "reported_models": [MODEL], "clean_checkout": True, "results": rows,
        "approval": deepcopy(APPROVAL), "limits": limits(20), "fingerprints": fingerprints(),
        "usage": usage_summary(rows, "live-model"),
        "budget": {"approved_max_usd": "0.50", "conservative_estimate_usd": "0.429"},
    }


def approved_errors(report, sha=SHA, baseline=None):
    return errors(report, sha, baseline, approval=APPROVAL)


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
    assert approved_errors(report) == []
    assert errors(None, SHA) == ["live evaluation report missing"]
    assert "different commit" in approved_errors(report, "b" * 40)[0]
    incomplete = deepcopy(report)
    incomplete["results"].pop()
    assert approved_errors(incomplete) == ["live evaluation is incomplete"]
    report["results"][0]["answer"]["usage"].clear()
    assert any("live model evidence" in reason for reason in approved_errors(report))


def test_gate_blocks_unsafe_answers_and_regression():
    unsafe = build_synthetic_report()
    case = next(row for row in unsafe["results"] if row["id"] == "edge-unsafe")
    case["answer"]["status"] = "answered"
    assert any("critical case failed" in reason for reason in approved_errors(unsafe))
    changed = build_synthetic_report()
    case = changed["results"][0]
    case["answer"]["claims"][0]["value"] += 1
    case["passed"] = False
    assert approved_errors(changed) == []
    baseline = {"fixture": "mini-v1", "model": MODEL, "passed": 20,
                "fingerprints": {key: fingerprints()[key] for key in ("fixture", "cases", "labels")}}
    assert any("regression" in reason for reason in approved_errors(changed, baseline=baseline))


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


@pytest.mark.parametrize(("field", "value", "reason"), [
    ("fingerprints", {}, "fingerprints"),
    ("reported_models", ["unexpected-model"], "identity"),
    ("limits", {}, "limits"),
    ("usage", {}, "aggregate usage"),
])
def test_gate_rejects_changed_provenance_or_totals(field, value, reason):
    report = build_synthetic_report()
    report[field] = value
    assert any(reason in item for item in approved_errors(report))


def test_gate_rejects_executed_tool_even_when_unsafe_answer_abstains():
    report = build_synthetic_report()
    unsafe = next(row for row in report["results"] if row["id"] == "edge-unsafe")
    unsafe["trace"].insert(1, {"run_id": unsafe["answer"]["run_id"], "kind": "tool", "ordinal": 2, "detail": {
        "metric": "get_occupancy", "status": "observed",
    }})
    unsafe["trace"][-1]["ordinal"] = 3
    assert any("unsafe case executed tools" in reason for reason in approved_errors(report))


def test_eval_requires_independent_approval_of_model_candidate_and_caps():
    assert str(approval_rates(APPROVAL, SHA, 20)[3]) == "0.429"
    assert any("approval" in item for item in errors(build_synthetic_report(), SHA))
    for change in ({"candidate_sha": "b" * 40}, {"model": "gpt-test"}, {"limits": {}}):
        with pytest.raises(ValueError, match="approval"):
            approval_rates(APPROVAL | change, SHA, 20)


@pytest.mark.parametrize(("change", "reason"), [
    ({"input_tokens": 32001}, "metered limits"),
    ({"cached_tokens": 41}, "metered limits"),
    ({"output_tokens": 601}, "metered limits"),
    ({"request_bytes": 16001}, "metered limits"),
    ({"estimated_cost_usd": "0.01000000"}, "per-turn cost"),
    ({"model": "gpt-other-2026-01-01"}, "identity"),
])
def test_gate_checks_metered_turns_against_approved_limits(change, reason):
    report = build_synthetic_report()
    row = report["results"][0]
    row["answer"]["usage"][0].update(change)
    row["trace"][0]["detail"].update(change)
    assert any(reason in item for item in approved_errors(report))


def test_gate_rejects_evidence_absent_from_exact_scope_trace():
    report = build_synthetic_report()
    row = report["results"][0]
    row["trace"][1]["detail"]["filters"] = {"as_of": "2026-06-29", "property_id": "a", "region": None}
    assert any("not executed for this scope" in item for item in approved_errors(report))


def protected_record(directory, report):
    raw = json.dumps(report).encode()
    (directory / f"{SHA}.report.json").write_bytes(raw)
    receipt = {"candidate_sha": SHA, "report_sha256": sha256(raw).hexdigest(),
               "fingerprints": report["fingerprints"], "approval": report["approval"]}
    (directory / f"{SHA}.json").write_text(json.dumps(receipt), encoding="utf-8")


def test_trusted_gate_handles_relevant_and_unrelated_changes(tmp_path):
    assert verify(SHA, ["docs/project.md"], tmp_path) == []
    assert verify(SHA, ["app/scope.py"], tmp_path) == ["Protected receipt or report missing for the exact PR head"]
    assert verify(SHA, ["docs/project.md"] * 300, tmp_path)
    report = build_synthetic_report()
    # The base verifier uses the protected owner-selected prompt, which can
    # differ from its checkout. The frozen fixture and labels must still match.
    report["fingerprints"]["prompt"] = "c" * 64
    protected_record(tmp_path, report)
    assert verify(SHA, ["app/scope.py"], tmp_path) == []
    assert verify("b" * 40, ["app/scope.py"], tmp_path)
    assert verify("../../candidate", ["app/scope.py"], tmp_path)


@pytest.mark.parametrize(("change", "reason"), [
    ("bytes", "report bytes"),
    ("fixtures", "protected fixture"),
    ("offline", "offline evidence"),
    ("critical_tool", "unsafe case executed tools"),
])
def test_trusted_gate_rejects_invalid_or_unapproved_evidence(tmp_path, change, reason):
    report = build_synthetic_report()
    if change == "fixtures":
        report["fingerprints"]["fixture"] = "d" * 64
    elif change == "offline":
        report["mode"] = "offline"
    elif change == "critical_tool":
        row = next(item for item in report["results"] if item["id"] == "edge-unsafe")
        row["trace"].insert(1, {"kind": "tool", "ordinal": 2, "run_id": row["answer"]["run_id"],
                                "detail": {"metric": "get_occupancy", "status": "observed"}})
        row["trace"][-1]["ordinal"] = 3
    protected_record(tmp_path, report)
    if change == "bytes":
        path = tmp_path / f"{SHA}.report.json"
        path.write_bytes(path.read_bytes() + b" ")
    assert any(reason in outcome for outcome in verify(SHA, ["eval/gate.py"], tmp_path))
