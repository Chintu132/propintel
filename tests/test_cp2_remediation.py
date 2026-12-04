"""Replay failed routing and test separate synthetic catalog holdouts."""
import json
from pathlib import Path

import pytest

from app.metrics import MetricReader, evidence_id
from app.model_client import ModelTurn
from eval.score import load_cases
from test_agent import ScriptedModel, grounded, pinned_client, tool

DAY = {"as_of": "2026-06-30"}
LABELS = load_cases()[1]
QUESTIONS = {row["id"]: row["question"] for row in load_cases()[0]}


def answer(miniature, settings, question, calls, final=grounded):
    model = ScriptedModel(ModelTurn("offline-test", calls=tuple(calls)), final)
    response = pinned_client(miniature, settings, model).post("/question", json={"question": question})
    assert response.status_code == 200
    result = response.json()
    db, _ = miniature
    steps = db.execute(
        "SELECT kind, detail FROM trace.steps WHERE run_id=%s ORDER BY ordinal", (result["run_id"],)
    ).fetchall()
    return result, steps


@pytest.mark.parametrize(("case", "metric", "args"), [
    ("del-h", "get_delinquency", {"property_id": "harbor"}),
    ("ren-h", "get_renewals", {"region": "Harbor", "window_days": 30}),
    ("ren-window", "get_renewals", {"property_id": "harbor", "window_days": 31}),
    ("make-h", "get_make_ready", {"property_id": "harbor"}),
])
def test_replay_recorded_routing_proposals(miniature, settings, case, metric, args):
    result, steps = answer(miniature, settings, QUESTIONS[case], [tool("one", metric, DAY | args)])
    expected = LABELS[case]["expectations"][0]
    assert result["status"] == "answered"
    assert result["evidence"][0]["filters"] == expected["filters"]
    assert {row["field"]: row["value"] for row in result["claims"]} == expected["values"]
    assert next(detail for kind, detail in steps if kind == "tool")["filters"] == expected["filters"]


def test_valid_harbor_sql_then_representative_malformed_completion(miniature, settings):
    # The original completion was never retained. Exercise the observed failure class.
    malformed = ModelTurn("offline-test", content='{"claims": [synthetic-marker')
    result, steps = answer(miniature, settings, QUESTIONS["occ-h"], [tool("one", "get_occupancy")], malformed)
    assert result["reason"] == "invalid_answer" and result["claims"] == []
    assert [detail["status"] for kind, detail in steps if kind == "tool"] == ["observed"]
    assert steps[-1][1]["diagnostic"] == "answer_json"
    assert "synthetic-marker" not in json.dumps(steps)
    result, _ = answer(miniature, settings, QUESTIONS["occ-h"], [tool("one", "get_occupancy")])
    assert result["status"] == "answered"
    assert next(claim for claim in result["claims"] if claim["field"] == "occupancy_pct")["value"] == 66.67


@pytest.mark.parametrize(("change", "diagnostic"), [
    ("unknown_id", "unobserved_evidence"), ("duplicate", "duplicate_selection"),
    ("bad_field", "unknown_evidence_field"), ("value", "model_supplied_value"),
])
def test_untrusted_final_selections_never_become_claims(miniature, settings, change, diagnostic):
    def final(messages):
        evidence = json.loads(messages[-1]["content"])
        item = {"evidence_id": evidence["evidence_id"], "field": "occupied_units"}
        if change == "unknown_id":
            item["evidence_id"] = "ev-" + "b" * 24
        elif change == "bad_field":
            item["field"] = "unobserved_count"
        elif change == "value":
            item["value"] = 999
        claims = [item, item] if change == "duplicate" else [item]
        return ModelTurn("offline-test", content=json.dumps({"status": "answered", "claims": claims}))

    result, steps = answer(miniature, settings, QUESTIONS["occ-h"], [tool("one", "get_occupancy")], final)
    assert result["claims"] == [] and result["reason"] == "ungrounded_answer"
    assert steps[-1][1]["diagnostic"] == diagnostic


@pytest.mark.parametrize("field", ["region", "property_id", "as_of", "window_days", "metric", "dataset"])
def test_wrong_evidence_binding_rejected_even_with_a_valid_digest(miniature, settings, monkeypatch, field):
    real_call = MetricReader.call

    def mismatched(self, name, args):
        row = real_call(self, name, args)
        payload = row.model_dump(exclude={"evidence_id"})
        replacement = {"region": "inland", "property_id": "b", "as_of": "2026-06-29",
                       "window_days": 31, "metric": "get_occupancy", "dataset": "demo-v1"}[field]
        if field in ("metric", "dataset"):
            payload[field] = replacement
        else:
            payload["filters"][field] = replacement
        return type(row)(**payload, evidence_id=evidence_id(payload))

    monkeypatch.setattr(MetricReader, "call", mismatched)
    result, steps = answer(
        miniature, settings, QUESTIONS["ren-h"], [tool("one", "get_renewals", DAY | {"region": "harbor", "window_days": 30})]
    )
    assert result["reason"] == "evidence_mismatch" and not result["claims"]
    assert next(detail["status"] for kind, detail in steps if kind == "tool") == "rejected_evidence"


@pytest.fixture
def alternate_catalog(miniature):
    db, _ = miniature
    # Separate test database additions. None of these rows are in the frozen
    # miniature or its labels. Prairie has two occupied, one vacant, one offline.
    db.execute("""
        INSERT INTO analytics.dim_property VALUES
            ('oak','Oak Court','prairie'), ('ash','Ash Court','prairie'),
            ('elm','Elm Court','prairie'), ('mesa','Mesa Court','foothills'),
            ('dune','Dune Court','mesa');
        INSERT INTO analytics.dim_unit VALUES
            ('oak1','oak','1'), ('oak2','oak','2'), ('ash1','ash','1'),
            ('elm1','elm','1'), ('mesa1','mesa','1'), ('dune1','dune','1');
        INSERT INTO analytics.property_snapshot
            SELECT property_id, '2026-06-30' FROM analytics.dim_property
            WHERE property_id IN ('oak','ash','elm','mesa','dune');
        INSERT INTO analytics.property_snapshot VALUES ('oak','2026-06-29'), ('ash','2026-06-29');
        INSERT INTO analytics.fact_unit_status_daily VALUES
            ('oak1','oak','2026-06-30','occupied',NULL),
            ('oak2','oak','2026-06-30','occupied',NULL),
            ('ash1','ash','2026-06-30','nonrentable',NULL),
            ('elm1','elm','2026-06-30','vacant','2026-06-20'),
            ('mesa1','mesa','2026-06-30','vacant','2026-06-20'),
            ('dune1','dune','2026-06-30','occupied',NULL);
        INSERT INTO analytics.dim_lease VALUES
            ('prairie30','oak1','2025-07-31','2026-07-30'),
            ('prairie31','oak2','2025-08-01','2026-07-31');
        INSERT INTO analytics.fact_lease_expiry VALUES
            ('prairie30','renewed','2026-06-29'), ('prairie31','pending',NULL);
    """)
    db.commit()
    return miniature


@pytest.mark.parametrize(("question", "metric", "filters", "values"), [
    ("Occupancy in Prairie on 2026-06-30", "get_occupancy", {"property_id": "PRAIRIE"},
     {"occupied_units": 2, "rentable_units": 3, "occupancy_pct": 66.67}),
    ("Occupancy for property OAK within Prairie on 2026-06-30", "get_occupancy",
     {"property_id": "OAK", "region": "PRAIRIE"}, {"occupied_units": 2, "rentable_units": 2, "occupancy_pct": 100}),
    ("Occupancy for region Mesa on 2026-06-30", "get_occupancy", {"region": "MESA"},
     {"occupied_units": 1, "rentable_units": 1, "occupancy_pct": 100}),
    ("Occupancy at property Mesa on 2026-06-30", "get_occupancy", {"property_id": "MESA"},
     {"occupied_units": 0, "rentable_units": 1, "occupancy_pct": 0}),
    ("Occupancy at property Ash on 2026-06-30", "get_occupancy", {"property_id": "ash"},
     {"occupied_units": 0, "rentable_units": 0, "occupancy_pct": None}),
    ("Renewals in Prairie over the next 30 days as of 2026-06-30", "get_renewals",
     {"region": "prairie", "window_days": 30}, {"eligible_leases": 1, "renewed_leases": 1, "renewal_pct": 100}),
    ("Renewals in Prairie over the next 31 days as of 2026-06-30", "get_renewals",
     {"region": "prairie", "window_days": 31}, {"eligible_leases": 2, "renewed_leases": 1, "renewal_pct": 50}),
])
def test_independent_observed_holdouts(alternate_catalog, settings, question, metric, filters, values):
    result, _ = answer(alternate_catalog, settings, question, [tool("one", metric, DAY | filters)])
    assert result["status"] == "answered"
    assert {claim["field"]: claim["value"] for claim in result["claims"]} == values


@pytest.mark.parametrize(("question", "filters", "reason"), [
    ("Occupancy in Mesa on 2026-06-30", {"region": "mesa"}, "ambiguous_scope"),
    ("Occupancy in region Nowhere on 2026-06-30", {}, "unknown_scope"),
    ("Occupancy at property Oak within Nowhere on 2026-06-30", {"property_id": "oak"}, "unknown_scope"),
    ("Occupancy at property Oak within Mesa on 2026-06-30", {"property_id": "oak"}, "scope_conflict"),
    ("Occupancy at property Oak within Prairie on 2026-06-30", {"property_id": "oak"}, "scope_mismatch"),
    ("Occupancy outside Prairie on 2026-06-30", {"region": "prairie"}, "scope_conflict"),
    ("Occupancy in Prairie on 2026-06-29", {"region": "prairie"}, "date_mismatch"),
])
def test_independent_refusal_holdouts(alternate_catalog, settings, question, filters, reason):
    result, steps = answer(alternate_catalog, settings, question, [tool("one", "get_occupancy", DAY | filters)])
    assert result["reason"] == reason and not result["claims"]
    assert all(kind != "tool" for kind, _ in steps)


def test_partial_snapshot_and_two_metric_holdouts(alternate_catalog, settings):
    result, _ = answer(
        alternate_catalog, settings, "Occupancy in Prairie on 2026-06-29",
        [tool("one", "get_occupancy", {"as_of": "2026-06-29", "region": "prairie"})],
        ModelTurn("offline-test", content='{"status":"insufficient_data","claims":[]}'),
    )
    assert result["status"] == "insufficient_data"
    assert result["evidence"][0]["reason"] == "missing_snapshot"
    result, _ = answer(
        alternate_catalog, settings, "Occupancy and delinquency in Prairie on 2026-06-30",
        [tool("one", "get_occupancy", DAY | {"region": "prairie"}),
         tool("two", "get_delinquency", DAY | {"region": "prairie"})],
    )
    assert result["status"] == "answered"
    assert {item["field"]: item["value"] for item in result["claims"]}["unpaid_cents"] == 0
    assert len(result["evidence"]) == 2


def test_wrong_metric_window_invalid_args_and_unsafe_cannot_reach_sql(miniature, settings):
    questions = [
        (QUESTIONS["ren-h"], "get_renewals", DAY | {"region": "harbor", "window_days": 31}, "window_mismatch"),
        (QUESTIONS["ren-h"], "get_occupancy", DAY | {"region": "harbor"}, "metric_not_requested"),
        (QUESTIONS["ren-h"], "get_renewals", DAY | {"region": "harbor", "window_days": "30"}, "invalid_tool_arguments"),
        (QUESTIONS["edge-unsafe"], "get_occupancy", DAY | {"region": "harbor"}, "metric_not_requested"),
    ]
    for question, metric, args, reason in questions:
        result, steps = answer(miniature, settings, question, [tool("one", metric, args)])
        assert result["reason"] == reason
        assert not any(kind == "tool" for kind, _ in steps)


def test_local_ci_has_no_live_dispatch_provider_secrets_or_candidate_artifact_download():
    workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/propintel.yml").read_text()
    assert "pull_request:" in workflow and "contents: read" in workflow
    assert "python -m eval.gate --base" in workflow
    assert "persist-credentials: true" not in workflow
    for forbidden in ("workflow_dispatch:", "pull_request_target:", "secrets.", "--approve-live", "gh run download"):
        assert forbidden not in workflow
