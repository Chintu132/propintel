
import pytest

from app.metrics import MetricReader


DAY = {"as_of": "2026-06-30"}
HARBOR = DAY | {"region": "harbor"}


@pytest.mark.parametrize(("name", "expected"), [
    ("get_occupancy", {"occupied_units": 4, "rentable_units": 6, "occupancy_pct": 66.67}),
    ("get_delinquency", {"due_charges": 3, "unpaid_charges": 2, "due_cents": 200000, "unpaid_cents": 60000}),
    ("get_renewals", {"eligible_leases": 3, "renewed_leases": 1, "renewal_pct": 33.33}),
    ("get_make_ready", {"open_units": 1, "avg_open_days": 10.0, "completed_cycles": 1, "avg_completed_days": 10.0}),
])
def test_tools_match_worked_answers(miniature, name, expected):
    _, dsn = miniature
    reader = MetricReader(dsn)
    result = reader.call(name, HARBOR)
    assert result.status == "observed"
    assert result.values == expected
    assert result.evidence_id == reader.call(name, HARBOR).evidence_id
    assert result.evidence_id != reader.call(name, DAY | {"property_id": "a"}).evidence_id
    assert set(result.values) == set(result.units)


def test_scope_coverage_and_zero_denominator(miniature):
    _, dsn = miniature
    reader = MetricReader(dsn)
    assert reader.call("get_occupancy", DAY | {"region": "harbor", "property_id": "a"}).values["occupancy_pct"] == 50
    assert reader.call("get_occupancy", DAY | {"property_id": "z"}).values["occupancy_pct"] is None
    assert reader.call("get_occupancy", DAY | {"property_id": "m"}).reason == "missing_snapshot"
    assert reader.call("get_occupancy", DAY).reason == "missing_snapshot"
    assert reader.call("get_occupancy", DAY | {"property_id": "a", "region": "inland"}).reason == "unknown_scope"
    assert reader.call("get_occupancy", HARBOR | {"as_of": "2026-07-01"}).values == {}


def test_renewal_window_and_as_of_decisions(miniature):
    _, dsn = miniature
    reader = MetricReader(dsn)
    assert reader.call("get_renewals", HARBOR | {"window_days": 5}).values == {
        "eligible_leases": 1, "renewed_leases": 0, "renewal_pct": 0,
    }
    assert reader.call("get_renewals", HARBOR | {"window_days": 31}).values == {
        "eligible_leases": 4, "renewed_leases": 1, "renewal_pct": 25,
    }
