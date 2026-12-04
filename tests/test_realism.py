"""Portfolio numbers should look believable to a property manager."""
import pytest


@pytest.fixture(scope="module")
def portfolio(analytics):
    ids = ["occupancy_pct", "delinquency_pct", "collections_pct", "renewal_conversion_pct", "avg_turn_days"]
    first = analytics.metrics(metric_ids=ids, start="2025-01", end="2026-06", by_month=True)["rows"]
    second = analytics.metrics(metric_ids=["avg_wo_days", "avg_in_place_rent", "avg_renewal_increase_pct"],
                               start="2025-01", end="2026-06", by_month=True)["rows"]
    return [a | b for a, b in zip(first, second)]


def test_portfolio_occupancy_stays_in_range_and_moves(portfolio):
    values = [r["occupancy_pct"] for r in portfolio]
    assert len(values) == 18
    assert all(90 <= v <= 97 for v in values)
    assert max(values) - min(values) >= 1.5  # seasonal movement, not a flat line
    assert len({round(v, 1) for v in values}) >= 12


def test_baselines(portfolio):
    assert all(1.2 <= r["delinquency_pct"] <= 4.5 for r in portfolio)
    assert all(96 <= r["collections_pct"] <= 99.5 for r in portfolio)
    assert all(45 <= r["renewal_conversion_pct"] <= 66 for r in portfolio)
    assert all(6 <= r["avg_turn_days"] <= 12 for r in portfolio)
    assert all(1 <= r["avg_wo_days"] <= 4 for r in portfolio)
    assert all(3 <= r["avg_renewal_increase_pct"] <= 5.5 for r in portfolio)


def test_rents_rise_over_time(portfolio):
    assert portfolio[-1]["avg_in_place_rent"] > portfolio[0]["avg_in_place_rent"]
    growth = portfolio[-1]["avg_in_place_rent"] / portfolio[0]["avg_in_place_rent"] - 1
    assert 0.02 <= growth <= 0.10


def test_most_properties_look_healthy(analytics):
    rows = analytics.metrics(metric_ids=["occupancy_pct", "delinquency_pct", "avg_turn_days"],
                             month="2025-12", group_by="property")["rows"]
    assert len(rows) == 24
    assert sum(90 <= r["occupancy_pct"] <= 98 for r in rows) >= 20
    assert sum(r["delinquency_pct"] <= 5 for r in rows) >= 20
    assert all(r["avg_turn_days"] is None or r["avg_turn_days"] <= 14 for r in rows)


def test_regions_differ_the_way_the_story_says(analytics):
    rows = analytics.metrics(metric_ids=["occupancy_pct", "avg_in_place_rent"], start="2025-01", end="2025-12",
                             group_by="region")["rows"]
    by = {r["group_id"]: r for r in rows}
    assert by["metro-north"]["occupancy_pct"] > by["southgate"]["occupancy_pct"]
    assert by["metro-north"]["avg_in_place_rent"] > by["southgate"]["avg_in_place_rent"]


def test_upcoming_expirations_reach_december_2026(admin):
    last = admin.execute("SELECT max(end_on) FROM analytics.fact_lease").fetchone()[0]
    assert last.isoformat() >= "2026-12-01"
