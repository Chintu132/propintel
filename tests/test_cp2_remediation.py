"""Replay failed routing and test separate synthetic catalog holdouts."""
import json
from pathlib import Path

import pytest

from app.metrics import MetricReader, evidence_id
from app.model_client import FunctionCall, ModelTurn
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
    question = "Harbor occupancy and delinquency on 2026-06-30"
    calls = [tool("one", "get_occupancy"), tool("two", "get_delinquency")]
    malformed = ModelTurn("offline-test", content='{"claims": [synthetic-marker')
    result, steps = answer(miniature, settings, question, calls, malformed)
    assert result["reason"] == "invalid_answer" and result["claims"] == []
    assert [detail["status"] for kind, detail in steps if kind == "tool"] == ["observed", "observed"]
    assert steps[-1][1]["diagnostic"] == "answer_json"
    assert "synthetic-marker" not in json.dumps(steps)
    result, _ = answer(miniature, settings, question, calls)
    assert result["status"] == "answered"
    assert next(claim for claim in result["claims"] if claim["field"] == "occupancy_pct")["value"] == 66.67


@pytest.mark.parametrize(("change", "diagnostic"), [
    ("unknown_id", "unobserved_evidence"), ("duplicate", "duplicate_selection"),
    ("bad_field", "unknown_evidence_field"), ("value", "model_supplied_value"),
])
def test_untrusted_final_selections_never_become_claims(miniature, settings, change, diagnostic):
    def final(messages):
        evidence = next(json.loads(row["content"]) for row in messages if row["role"] == "tool")
        item = {"evidence_id": evidence["evidence_id"], "field": "occupied_units"}
        if change == "unknown_id":
            item["evidence_id"] = "ev-" + "b" * 24
        elif change == "bad_field":
            item["field"] = "unobserved_count"
        elif change == "value":
            item["value"] = 999
        claims = [item, item] if change == "duplicate" else [item]
        return ModelTurn("offline-test", content=json.dumps({"status": "answered", "claims": claims}))

    result, steps = answer(
        miniature, settings, "Harbor occupancy and delinquency on 2026-06-30",
        [tool("one", "get_occupancy"), tool("two", "get_delinquency")], final,
    )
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


def test_review_mixed_known_and_unresolved_places_cannot_execute(miniature, settings):
    result, steps = answer(
        miniature, settings, "Give occupancy in Harbor and Nowhere on 2026-06-30.",
        [tool("one", "get_occupancy", DAY | {"region": "harbor"})],
    )
    assert result["status"] == "insufficient_data" and result["reason"] == "scope_conflict"
    assert result["clarification"]
    assert not result["claims"] and not any(kind == "tool" for kind, _ in steps)


@pytest.mark.parametrize(("case", "metric", "property_id"), [
    ("del-b", "get_delinquency", "b"),
    ("make-a", "get_make_ready", "a"),
])
@pytest.mark.parametrize("filters", [{}, {"region": "harbor"}, {"region": "inland"}, {"property_id": "z"}])
def test_validated_single_property_binds_an_unscoped_or_parent_region_proposal(
    miniature, settings, case, metric, property_id, filters,
):
    result, steps = answer(miniature, settings, QUESTIONS[case], [tool("one", metric, DAY | filters)])
    if filters in ({}, {"region": "harbor"}):
        assert result["status"] == "answered"
        assert result["evidence"][0]["filters"] == DAY | {"region": None, "property_id": property_id}
    else:
        assert result["reason"] == "scope_mismatch"
        assert not any(kind == "tool" for kind, _ in steps)


def test_standard_make_ready_reconstructs_invalid_arguments_from_the_request(miniature, settings):
    result, _ = answer(miniature, settings, QUESTIONS["make-a"], [
        tool("one", "get_make_ready", {"property_id": "Property A"}),
    ])
    assert result["status"] == "answered"
    assert result["evidence"][0]["filters"] == DAY | {"region": None, "property_id": "a"}


@pytest.mark.parametrize("question", [
    "Give open vacant-unit count for property a and property b on 2026-06-30.",
    "Give open vacant-unit count for property a within Inland on 2026-06-30.",
    "Give open vacant-unit count for property a within Harbor on 2026-06-30.",
])
def test_make_ready_reconstruction_cannot_bypass_request_validation(miniature, settings, question):
    result, steps = answer(miniature, settings, question, [
        tool("one", "get_make_ready", {"property_id": "Property A"}),
    ])
    assert result["status"] == "insufficient_data"
    assert not any(kind == "tool" for kind, _ in steps)


@pytest.mark.parametrize("arguments", [
    "[" * 1024,
    '{"property_id":"Property A","sql":"SELECT 1"}',
])
def test_make_ready_reconstruction_rejects_malformed_json_and_unknown_fields(miniature, settings, arguments):
    result, steps = answer(miniature, settings, QUESTIONS["make-a"], [
        FunctionCall("one", "get_make_ready", arguments),
    ])
    assert result["reason"] == "invalid_tool_arguments"
    assert not any(kind == "tool" for kind, _ in steps)


def test_review_omitted_tool_window_does_not_drop_two_weeks(miniature, settings):
    result, steps = answer(
        miniature, settings, "Give renewals in Harbor over the next two weeks as of 2026-06-30.",
        [tool("one", "get_renewals", DAY | {"region": "harbor"})],
    )
    assert result["status"] == "answered"
    assert next(detail for kind, detail in steps if kind == "tool")["filters"]["window_days"] == 14
    assert {item["field"]: item["value"] for item in result["claims"]} == {
        "eligible_leases": 2, "renewed_leases": 1, "renewal_pct": 50,
    }


@pytest.mark.parametrize(("scope", "reason"), [
    ("in Prairie and Sunvale", "scope_conflict"),
    ("for Sunvale, Prairie", "scope_conflict"),
    ("for Prairie plus Sunvale", "scope_conflict"),
    ("for Prairie as well as Sunvale", "scope_conflict"),
    ("at property Oak or property Ash", "scope_conflict"),
    ("at property Oak and in Prairie", "scope_conflict"),
    ("for Prairie across Sunvale", "unsupported_combination"),
    ("for Prairie near Sunvale", "unsupported_combination"),
    ("for Prairie at Sunvale", "unknown_scope"),
    ("in Prairie Junction", "unknown_scope"),
    ("Junction Prairie", "unknown_scope"),
    ("at property Oak Junction", "unknown_scope"),
    ("in Prairie and region Mesa", "scope_conflict"),
    ("for Prairie with a breakdown by property", "unsupported_combination"),
])
def test_alternate_locations_or_combinations_do_not_execute_metrics(alternate_catalog, settings, scope, reason):
    result, steps = answer(
        alternate_catalog, settings, f"Occupancy {scope} on 2026-06-30.",
        [tool("one", "get_occupancy", DAY | {"region": "prairie"})],
    )
    assert result["reason"] == reason and result["claims"] == []
    assert not any(kind == "tool" for kind, _ in steps)


@pytest.mark.parametrize(("duration", "days"), [
    ("", 30), ("over the next 2 weeks", 14), ("over the next fourteen days", 14),
    ("over the next 14 days", 14), ("over the next 2-week window", 14), ("over a calendar week", 7),
    ("over the next month", None), ("over the next several days", None),
    ("over the next 1.5 weeks", None), ("over the next 14-21 days", None),
    ("over the next 10 business days", None), ("in the past two weeks", None),
    ("over the next 90 days", 90), ("over the next 13 weeks", None),
    ("within two weeks", 14), ("over the next twenty-one days", 21),
    ("over one to two weeks", None), ("2wks", None),
])
def test_alternate_reporting_durations_apply_or_abstain(alternate_catalog, settings, duration, days):
    result, steps = answer(
        alternate_catalog, settings, f"Renewals in Prairie {duration} as of 2026-06-30.",
        [tool("one", "get_renewals", DAY | {"region": "prairie"})],
    )
    tools = [detail for kind, detail in steps if kind == "tool"]
    if days is None:
        assert result["reason"] == "unsupported_duration" and not tools
    else:
        assert result["status"] == "answered"
        assert tools[0]["filters"]["window_days"] == days
        assert next(item["value"] for item in result["claims"] if item["field"] == "eligible_leases") == (
            2 if days == 90 else 1 if days == 30 else 0
        )


@pytest.mark.parametrize(("question", "metric", "extras", "reason"), [
    ("Renewals in Prairie in two weeks as of 2026-06-30", "get_renewals", {"window_days": 30}, "window_mismatch"),
    ("Renewals in Prairie over 2 weeks and 30 days as of 2026-06-30", "get_renewals", {}, "unsupported_duration"),
    ("Occupancy in Prairie for the next 2 weeks as of 2026-06-30", "get_occupancy", {}, "unsupported_combination"),
    ("Occupancy and renewals in Prairie for the next two weeks as of 2026-06-30", "get_occupancy", {}, "unsupported_combination"),
    ("Occupancy in Prairie on 2026-06-30 versus 2026-06-29", "get_occupancy", {}, "unsupported_combination"),
    ("Occupancy in Prairie after 2026-06-30", "get_occupancy", {}, "date_mismatch"),
])
def test_unsupported_metric_date_or_window_never_executes_partial_request(
    alternate_catalog, settings, question, metric, extras, reason,
):
    result, steps = answer(
        alternate_catalog, settings, question, [tool("one", metric, DAY | extras | {"region": "prairie"})],
    )
    assert result["reason"] == reason and not result["claims"]
    assert not any(kind == "tool" for kind, _ in steps)


def test_answer_cannot_omit_requested_metric(alternate_catalog, settings):
    result, _ = answer(
        alternate_catalog, settings, "Occupancy and delinquency in Prairie on 2026-06-30",
        [tool("one", "get_occupancy", DAY | {"region": "prairie"})],
    )
    assert result["reason"] == "incomplete_request" and not result["claims"]


@pytest.mark.parametrize(("case", "metric"), [
    ("occ-h", "get_occupancy"),
    ("del-h", "get_delinquency"),
])
def test_complete_observed_report_never_requests_malformed_final_turn(miniature, settings, case, metric):
    # The historical payloads were not retained. This represents answer_shape.
    would_fail = ModelTurn("offline-test", content='{"status":"answered","claims":[{"field":"count"}]}')
    result, steps = answer(miniature, settings, QUESTIONS[case], [tool("one", metric)], would_fail)
    expected = LABELS[case]["expectations"][0]
    assert result["status"] == "answered" and result["evidence"][0]["filters"] == expected["filters"]
    assert {claim["field"]: claim["value"] for claim in result["claims"]} == expected["values"]
    assert all(claim["unit"] == result["evidence"][0]["units"][claim["field"]] for claim in result["claims"])
    assert [kind for kind, _ in steps] == ["model", "tool", "outcome"]
    assert steps[-1][1]["rendering"] == "verified_sql"


@pytest.mark.parametrize(("metric", "words", "values"), [
    ("get_occupancy", "occupancy percent", {"occupied_units": 2, "rentable_units": 3, "occupancy_pct": 66.67}),
    ("get_delinquency", "total unpaid and due charge counts",
     {"due_charges": 0, "unpaid_charges": 0, "due_cents": 0, "unpaid_cents": 0}),
])
def test_other_community_reports_are_rendered_from_sql(alternate_catalog, settings, metric, words, values):
    result, steps = answer(
        alternate_catalog, settings, f"Show the Prairie region {words} on 2026-06-30.",
        [tool("one", metric, DAY | {"region": "prairie"})],
        ModelTurn("offline-test", content='{"claims":null}'),
    )
    assert {claim["field"]: claim["value"] for claim in result["claims"]} == values
    assert result["evidence"][0]["filters"]["region"] == "prairie"
    assert [kind for kind, _ in steps] == ["model", "tool", "outcome"]


@pytest.mark.parametrize(("question", "metric"), [
    ("Occupancy in Prairie on 2026-06-30 by building", "get_occupancy"),
    ("Delinquency rate in Prairie on 2026-06-30", "get_delinquency"),
    ("Occupancy in Prairie on 2026-06-30 with tenant names", "get_occupancy"),
])
def test_unsupported_output_does_not_fall_back_to_a_partial_report(alternate_catalog, settings, question, metric):
    result, steps = answer(
        alternate_catalog, settings, question, [tool("one", metric, DAY | {"region": "prairie"})],
    )
    assert result["reason"] == "unsupported_report" and not result["claims"]
    assert all(kind != "tool" for kind, _ in steps)


def test_partial_sql_record_is_never_rendered(alternate_catalog, settings, monkeypatch):
    call = MetricReader.call

    def partial(self, name, args):
        proof = call(self, name, args)
        payload = proof.model_dump(exclude={"evidence_id"})
        payload["values"].pop("rentable_units")
        return type(proof)(**payload, evidence_id=evidence_id(payload))

    monkeypatch.setattr(MetricReader, "call", partial)
    result, steps = answer(
        alternate_catalog, settings, "Occupancy in Prairie on 2026-06-30",
        [tool("one", "get_occupancy", DAY | {"region": "prairie"})],
    )
    assert result["reason"] == "evidence_mismatch" and not result["claims"]
    assert next(detail["status"] for kind, detail in steps if kind == "tool") == "rejected_evidence"


@pytest.mark.parametrize("region", ["harbor", "prairie"])
@pytest.mark.parametrize(("measurement", "reason"), [
    ("occupancy percent and total unit count", "unsupported_occupancy_projection"),
    ("occupied units as a percentage of total units", "unsupported_occupancy_denominator"),
])
def test_total_inventory_probes_require_clarification_before_execution(
    alternate_catalog, settings, region, measurement, reason,
):
    result, steps = answer(
        alternate_catalog, settings, f"For region {region} on 2026-06-30 give {measurement}.",
        [tool("one", "get_occupancy", DAY | {"region": region})],
    )
    assert result["status"] == "insufficient_data" and result["reason"] == reason
    assert "rentable units" in result["clarification"]
    assert result["claims"] == result["evidence"] == result["usage"] == []
    assert [kind for kind, _ in steps] == ["outcome"]


@pytest.mark.parametrize(("request_text", "reason"), [
    ("Give the total number of units in region Prairie on 2026-06-30", "unsupported_occupancy_projection"),
    ("Give occupancy in Prairie on 2026-06-30 with occupied units as the denominator",
     "unsupported_occupancy_denominator"),
    ("Give rentable units divided by rentable units in region Prairie on 2026-06-30",
     "unsupported_occupancy_projection"),
])
def test_inventory_or_nonrentable_formula_cannot_use_standard_report(
    alternate_catalog, settings, request_text, reason,
):
    result, steps = answer(
        alternate_catalog, settings, request_text,
        [tool("one", "get_occupancy", DAY | {"region": "prairie"})],
    )
    assert result["reason"] == reason and result["clarification"] and not result["claims"]
    assert all(kind != "tool" for kind, _ in steps)


@pytest.mark.parametrize(("region", "occupied", "rentable"), [("harbor", 4, 6), ("prairie", 2, 3)])
def test_qualified_rentable_denominator_remains_supported(alternate_catalog, settings, region, occupied, rentable):
    result, steps = answer(
        alternate_catalog, settings,
        f"For region {region} on 2026-06-30 give occupied rentable units divided by total rentable units.",
        [tool("one", "get_occupancy", DAY | {"region": region})],
    )
    assert {row["field"]: row["value"] for row in result["claims"]} == {
        "occupied_units": occupied, "rentable_units": rentable, "occupancy_pct": 66.67,
    }
    assert steps[-1][1]["rendering"] == "verified_sql"


def test_model_selection_cannot_omit_explicit_occupancy_measurement(alternate_catalog, settings):
    def omit_rentable(messages):
        proofs = [json.loads(row["content"]) for row in messages if row["role"] == "tool"]
        fields = {"get_occupancy": "occupancy_pct", "get_delinquency": "unpaid_cents"}
        return ModelTurn("offline-test", content=json.dumps({
            "status": "answered",
            "claims": [{"evidence_id": proof["evidence_id"], "field": fields[proof["metric"]]} for proof in proofs],
        }))

    result, steps = answer(
        alternate_catalog, settings,
        "For region Prairie on 2026-06-30 give occupancy percent, rentable unit count and unpaid balance.",
        [tool("one", "get_occupancy", DAY | {"region": "prairie"}),
         tool("two", "get_delinquency", DAY | {"region": "prairie"})],
        omit_rentable,
    )
    assert result["status"] == "insufficient_data" and result["reason"] == "incomplete_request"
    assert result["claims"] == [] and sum(kind == "tool" for kind, _ in steps) == 2


def test_local_ci_has_no_live_dispatch_provider_secrets_or_candidate_artifact_download():
    root = Path(__file__).resolve().parents[1] / ".github/workflows"
    workflow = (root / "propintel.yml").read_text()
    trusted = (root / "propintel-trusted.yml").read_text()
    assert "pull_request:" in workflow and "contents: read" in workflow
    assert "eval.gate" not in workflow and "statuses: write" not in workflow
    assert "pull_request_target:" in trusted and "ref: refs/heads/main" in trusted
    assert "eval.trusted_ci --sha" in trusted and "statuses: write" in trusted
    assert trusted.count("actions/checkout@") == 1 and "gh run download" not in trusted
    assert "ref: ${{ github.event.pull_request.head.sha }}" not in trusted
    assert "persist-credentials: true" not in workflow
    for forbidden in ("workflow_dispatch:", "pull_request_target:", "secrets.", "--approve-live", "gh run download"):
        assert forbidden not in workflow
    for forbidden in ("workflow_dispatch:", "secrets.", "--approve-live", "PROPINTEL_OPENAI"):
        assert forbidden not in trusted
