"""Watchlist rules, the 3-month renewal metric and how many flags a manager sees."""
from app.analytics import BY_ID, _apply_rule, _merge_related, WATCH_RULES
import pytest

STORY = {"harbor-point", "cedar-commons", "willow-creek-flats", "summit-view"}
RULE = {r["rule"]: r for r in WATCH_RULES}
INFO = {"id": "x", "name": "X Place", "region": "Lakeshore"}


def row(**values):
    """A fake month row with components, just enough for _apply_rule."""
    out = {"components": {}}
    for key, (value, den) in values.items():
        out[key] = value
        out["components"][key] = {"numerator": None, "denominator": den}
    return out


def test_three_month_conversion_is_sum_over_sum(analytics):
    ids = ["renewal_conversion_3m_pct"]
    for scope in ({"level": "property", "ids": ["cedar-commons"]}, {}):
        got = analytics.metrics(metric_ids=ids, scope=scope, month="2026-06", components=True)["rows"][0]
        months = analytics.metrics(metric_ids=["renewal_conversion_pct"], scope=scope, start="2026-04",
                                   end="2026-06", by_month=True, components=True)["rows"]
        num = sum(r["components"]["renewal_conversion_pct"]["numerator"] for r in months)
        den = sum(r["components"]["renewal_conversion_pct"]["denominator"] for r in months)
        assert got["components"][ids[0]] == {"numerator": num, "denominator": den}
        assert got[ids[0]] == pytest.approx(100 * num / den, abs=0.006)


def test_three_month_conversion_is_steadier_and_available_everywhere(analytics):
    single = analytics.trend(metric_ids=["renewal_conversion_pct"], scope={"level": "property", "ids": ["cedar-commons"]})["rows"]
    smooth = analytics.trend(metric_ids=["renewal_conversion_3m_pct"], scope={"level": "property", "ids": ["cedar-commons"]})["rows"]
    assert len(smooth) == 18 and smooth[0]["renewal_conversion_3m_pct"] is not None  # short window at the start

    def biggest_jump(rows, key):
        return max(abs(a[key] - b[key]) for a, b in zip(rows, rows[1:]) if a[key] is not None and b[key] is not None)
    assert biggest_jump(smooth, "renewal_conversion_3m_pct") < biggest_jump(single, "renewal_conversion_pct")
    definition = BY_ID["renewal_conversion_3m_pct"]
    assert "three months" in definition.definition and definition.trailing == 3
    ranked = analytics.rank(metric_id="renewal_conversion_3m_pct", order="worst", limit=3)["rows"]
    assert len(ranked) == 3 and ranked[0]["value"] <= ranked[1]["value"]
    assert analytics.metrics(metric_ids=["renewal_conversion_pct", "renewal_conversion_3m_pct"], group_by="region")["rows"]


def test_profile_uses_the_three_month_figure(analytics):
    profile = analytics.property_profile(property_id="willow-creek-flats")
    kpis = {k["metric"] for k in profile["rows"]}
    assert "renewal_conversion_3m_pct" in kpis and "renewal_conversion_pct" not in kpis


def test_june_watchlist_is_short_and_led_by_the_story_communities(analytics):
    result = analytics.watchlist(month="2026-06")
    flags = result["rows"]
    assert 5 <= len(flags) <= 8
    assert {f["property_id"] for f in flags if f["severity"] == "high"} == STORY
    assert all(f["next_step"] for f in flags)
    assert all(r["next_step"] for r in result["rules"])
    by_rule = {f["rule"]: f for f in flags}
    assert "Review 61+ day balances" in next(f for f in flags if f["rule"] == "high_delinquency")["next_step"]
    assert "effective rent against comps" in by_rule["heavy_concessions"]["next_step"]


def test_flags_per_month_stay_reasonable(analytics):
    months = analytics.catalog()["months"]
    counts = [len(analytics.watchlist(month=m)["rows"]) for m in months]
    assert max(counts) <= 12
    assert sum(2 <= c <= 8 for c in counts) >= 13, counts


def test_renewal_rules_merge_into_one_flag(analytics):
    flags = [f for f in analytics.watchlist(month="2026-06")["rows"] if f["property_id"] == "willow-creek-flats"]
    merged = [f for f in flags if f["rule"] == "renewal_pressure"]
    assert len(merged) == 1 and not any(f["rule"] in ("weak_renewals", "steep_renewal_increases") for f in flags)
    assert "converting at" in merged[0]["message"] and "average renewal increases are" in merged[0]["message"]


# ---------- the rules themselves, on made-up numbers

def test_low_occupancy_triggers():
    rule = RULE["low_occupancy"]
    fire = lambda now, prev, port: _apply_rule(rule, INFO, row(occupancy_pct=(now, 100)),
                                               row(occupancy_pct=(prev, 100)) if prev else None, port)
    assert fire(90.5, 95, 95)["severity"] == "medium"
    assert fire(89.9, 95, 95)["severity"] == "high"
    assert fire(92.5, 95, 96) and "points below the portfolio" in fire(92.5, 95, 96)["message"]  # 3.5 below
    assert fire(91.5, 91.8, 92.5)  # below 92 two months running
    assert fire(91.5, 93.0, 92.5) is None
    assert fire(93.0, 94.0, 95.0) is None


def test_occupancy_drop_levels():
    rule = RULE["occupancy_drop"]
    run = lambda now, prev: _apply_rule(rule, INFO, row(occupancy_pct=(now, 100)), row(occupancy_pct=(prev, 100)), 95)
    assert run(95.0, 97.9) is None
    assert run(94.0, 97.0)["severity"] == "medium"
    assert run(93.0, 97.0)["severity"] == "high"


def test_delinquency_levels_and_early_warning():
    high, rise = RULE["high_delinquency"], RULE["delinquency_rising"]
    run = lambda rule, now, prev: _apply_rule(rule, INFO, row(delinquency_pct=(now, 1000)),
                                              row(delinquency_pct=(prev, 1000)), 95)
    assert run(high, 5.5, 5.0)["severity"] == "medium" and run(high, 7.5, 5.0)["severity"] == "high"
    assert run(high, 4.9, 3.0) is None
    early = run(rise, 4.6, 3.0)
    assert early["severity"] == "medium" and early["change"] == 1.6
    assert run(rise, 4.4, 3.0) is None  # rise is big enough but the level is still low
    assert run(rise, 5.5, 3.0) is None  # above 5%: the delinquency rule already covers it


def test_weak_renewals_needs_enough_decided_leases():
    rule = RULE["weak_renewals"]
    run = lambda value, den: _apply_rule(rule, INFO, row(renewal_conversion_3m_pct=(value, den)), None, 95)
    assert run(40.0, 14) is None
    assert run(44.0, 15)["severity"] == "medium"
    assert run(37.0, 30)["severity"] == "high"
    assert run(46.0, 30) is None


def test_merging_related_rules():
    weak = _apply_rule(RULE["weak_renewals"], INFO, row(renewal_conversion_3m_pct=(40.0, 30)), None, 95)
    steep = _apply_rule(RULE["steep_renewal_increases"], INFO, row(avg_renewal_increase_pct=(9.0, 12)), None, 95)
    merged = _merge_related({"weak_renewals": weak, "steep_renewal_increases": steep})
    assert len(merged) == 1 and merged[0]["rule"] == "renewal_pressure"
    assert merged[0]["message"] == ("Renewals are converting at 40% (last 3 months) while average renewal "
                                    "increases are 9.0%.")
    assert [f["rule"] for f in _merge_related({"weak_renewals": weak})] == ["weak_renewals"]
    turns = _apply_rule(RULE["slow_turns"], INFO, row(avg_turn_days=(20.0, 6)), None, 95)
    backlog = _apply_rule(RULE["make_ready_backlog"], INFO, row(vacant_not_ready_units=(15, None)), None, 95)
    one = _merge_related({"slow_turns": turns, "make_ready_backlog": backlog})
    assert len(one) == 1 and one[0]["rule"] == "make_ready_slowdown" and one[0]["severity"] == "high"
