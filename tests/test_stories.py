"""The four planted stories must be findable through the analytics functions."""
import pytest

IDS = ["occupancy_pct", "delinquency_pct", "collections_pct", "delinquency_60_plus_pct", "avg_turn_days",
       "vacant_not_ready_units", "renewal_conversion_pct", "avg_renewal_increase_pct",
       "avg_new_effective_rent", "concession_rate_pct"]


def month_row(analytics, property_id, month, ids=IDS):
    out = {}
    for chunk in (ids[:6], ids[6:]):
        out |= analytics.metrics(metric_ids=chunk, scope={"level": "property", "ids": [property_id]},
                                 month=month)["rows"][0]
    return out


def test_harbor_point_delinquency(analytics):
    top = analytics.rank(metric_id="delinquency_pct", month="2026-06", order="worst", limit=3)["rows"]
    assert top[0]["group_id"] == "harbor-point"
    assert top[0]["value"] > top[1]["value"] * 1.4
    jan, jun = (month_row(analytics, "harbor-point", m) for m in ("2026-01", "2026-06"))
    assert 1.2 <= jan["delinquency_pct"] <= 3.5
    assert 7.5 <= jun["delinquency_pct"] <= 11
    assert jun["delinquency_pct"] >= 2.5 * jan["delinquency_pct"]  # roughly tripled or more
    assert jun["delinquency_60_plus_pct"] >= 5 * max(jan["delinquency_60_plus_pct"], 0.2)
    assert jun["collections_pct"] < jan["collections_pct"] - 1.0
    aging = analytics.what_changed(scope={"level": "property", "ids": ["harbor-point"]},
                                   from_month="2026-01", to_month="2026-06")
    assert any("delinquency rose" in f and "older than 60 days" in f for f in aging["findings"])


def test_cedar_commons_turn_time_and_backlog(analytics):
    feb, jun = (month_row(analytics, "cedar-commons", m) for m in ("2026-02", "2026-06"))
    assert feb["avg_turn_days"] < 12 and feb["vacant_not_ready_units"] <= 8
    assert jun["avg_turn_days"] > 18
    assert jun["vacant_not_ready_units"] >= 10
    assert jun["occupancy_pct"] < feb["occupancy_pct"] - 3.5
    flags = analytics.watchlist(month="2026-06")["rows"]
    cedar = {f["rule"] for f in flags if f["property_id"] == "cedar-commons"}
    assert "low_occupancy" in cedar and cedar & {"make_ready_slowdown", "make_ready_backlog", "slow_turns"}
    change = analytics.what_changed(scope={"level": "property", "ids": ["cedar-commons"]},
                                    from_month="2026-02", to_month="2026-06")
    assert any("turn time rose" in f for f in change["findings"])


def test_willow_creek_renewals(analytics):
    scope = {"level": "property", "ids": ["willow-creek-flats"]}
    before = analytics.metrics(metric_ids=["renewal_conversion_pct", "avg_renewal_increase_pct"], scope=scope,
                               start="2025-07", end="2025-12")["rows"][0]
    after = analytics.metrics(metric_ids=["renewal_conversion_pct", "avg_renewal_increase_pct", "move_outs"],
                              scope=scope, start="2026-01", end="2026-06")["rows"][0]
    assert before["renewal_conversion_pct"] >= 52
    assert after["renewal_conversion_pct"] <= 46
    assert before["renewal_conversion_pct"] - after["renewal_conversion_pct"] >= 10
    assert before["avg_renewal_increase_pct"] < 5 and 8 <= after["avg_renewal_increase_pct"] <= 10
    occ = analytics.trend(metric_ids=["occupancy_pct"], scope=scope, start="2026-01", end="2026-06")["rows"]
    assert min(r["occupancy_pct"] for r in occ) < occ[0]["occupancy_pct"] - 3
    rules = {f["rule"] for f in analytics.watchlist(month="2026-06")["rows"] if f["property_id"] == "willow-creek-flats"}
    assert "renewal_pressure" in rules  # weak conversion and steep increases are one finding


def test_summit_view_concessions(analytics):
    scope = {"level": "property", "ids": ["summit-view"]}
    jan = month_row(analytics, "summit-view", "2026-01")
    mar = month_row(analytics, "summit-view", "2026-03")
    jun = month_row(analytics, "summit-view", "2026-06")
    assert 87 <= jan["occupancy_pct"] <= 92
    assert jun["occupancy_pct"] >= 95
    assert jun["occupancy_pct"] - mar["occupancy_pct"] >= 4
    assert jun["concession_rate_pct"] >= 70 and jan["concession_rate_pct"] <= 40
    q1 = analytics.metrics(metric_ids=["avg_new_effective_rent"], scope=scope, start="2026-01", end="2026-03")["rows"][0]
    q2 = analytics.metrics(metric_ids=["avg_new_effective_rent"], scope=scope, start="2026-04", end="2026-06")["rows"][0]
    drop = q2["avg_new_effective_rent"] / q1["avg_new_effective_rent"] - 1
    assert -0.10 <= drop <= -0.04
    rules = {f["rule"] for f in analytics.watchlist(month="2026-06")["rows"] if f["property_id"] == "summit-view"}
    assert "heavy_concessions" in rules


def test_portfolio_what_changed_names_harbor_point(analytics):
    result = analytics.what_changed(from_month="2026-01", to_month="2026-06")
    assert any("Harbor Point" in f and "delinquency" in f for f in result["findings"])
