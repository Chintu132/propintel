"""Rounding, contributor split, pre-leasing, delinquency split, plain messages, sample sizes and the catalog cache."""
from decimal import Decimal, ROUND_HALF_UP
import re

from fastapi.testclient import TestClient
import pytest

import app.analytics as ana
from app.analytics import AnalyticsError, BY_ID, _apply_rule, _fmt, rate_and_mix
from app.db import CONNECT_TIMEOUT
from app.main import create_app

STORY_IDS = ["harbor-point", "cedar-commons", "willow-creek-flats", "summit-view"]


# ---- rounding: text reads the same as the tiles

def test_fmt_rounds_half_up():
    assert _fmt(9.25) == "9.3" and _fmt(89.25) == "89.3" and _fmt(0.05) == "0.1"
    assert _fmt(-9.25) == "-9.3" and _fmt(9.249) == "9.2" and _fmt(8.35) == "8.4"
    assert _fmt(0.95, 2) == "0.95" and _fmt(1234.5, 0, comma=True) == "1,235"
    assert _fmt(2.25, 1, sign=True) == "+2.3" and _fmt(None) == "n/a"


def test_rule_messages_use_half_up_for_x5_values():
    info = {"id": "x", "name": "X", "region": "r"}
    rules = {r["rule"]: r for r in ana.WATCH_RULES}
    flag = _apply_rule(rules["high_delinquency"], info, {"delinquency_pct": 9.25}, {"delinquency_pct": 8.25})
    assert "Delinquency is 9.3%" in flag["message"] and "Last month: 8.3%" in flag["message"]
    flag = _apply_rule(rules["low_occupancy"], info, {"occupancy_pct": 89.25}, {"occupancy_pct": 90.25})
    assert "Physical occupancy is 89.3%" in flag["message"] and "Last month: 90.3%" in flag["message"]


def test_harbor_and_cedar_read_the_same_in_messages_and_tiles(analytics):
    flags = {(f["property_id"], f["rule"]): f for f in analytics.watchlist(month="2026-06")["rows"]}
    harbor = flags[("harbor-point", "high_delinquency")]
    cedar = flags[("cedar-commons", "low_occupancy")]
    assert harbor["value"] == pytest.approx(9.28, abs=0.03) and "9.3%" in harbor["message"]
    assert cedar["value"] == pytest.approx(89.25, abs=0.005) and "89.3%" in cedar["message"]
    for flag in flags.values():  # no flag shows its number rounded the other way
        metric = BY_ID[flag["metric"]]
        if metric.unit == "pct" and flag["rule"] in ("high_delinquency", "low_occupancy", "low_collections"):
            shown = Decimal(str(flag["value"])).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
            assert f"{shown}%" in flag["message"]
    change = analytics.what_changed(scope={"level": "property", "ids": ["harbor-point"]},
                                    from_month="2026-01", to_month="2026-06")
    assert any("9.3%" in f for f in change["findings"])
    tile = analytics.metrics(metric_ids=["delinquency_pct"], scope={"level": "property", "ids": ["harbor-point"]},
                             month="2026-06")["rows"][0]["delinquency_pct"]
    assert _fmt(tile) == "9.3"
    cedar_tile = analytics.metrics(metric_ids=["occupancy_pct"], scope={"level": "property", "ids": ["cedar-commons"]},
                                   month="2026-06")["rows"][0]["occupancy_pct"]
    assert _fmt(cedar_tile) == "89.3"


# ---- contributors: rate effect apart from mix effect

def test_rate_and_mix_add_up_to_the_total_change():
    before = {"a": (50, 100), "b": (30, 100), "c": (5, 10)}
    after = {"a": (40, 100), "b": (60, 300), "c": (0, 0)}
    total, items = rate_and_mix(before, after, 100)
    assert total == pytest.approx(100 * (100 / 400 - 85 / 210))
    assert sum(rate + mix for _, rate, mix in items) == pytest.approx(total)
    assert rate_and_mix({"a": (0, 0)}, {"a": (1, 2)}) is None


def test_a_community_that_only_got_bigger_is_not_blamed_for_the_rate():
    total, items = rate_and_mix({"a": (10, 100), "b": (10, 100)}, {"a": (10, 100), "b": (30, 300)}, 1)
    rates = {g: rate for g, rate, _ in items}
    assert rates["b"] == pytest.approx(0) and rates["a"] == pytest.approx(0)
    assert sum(mix for *_, mix in items) == pytest.approx(total)


def test_portfolio_turn_time_change_points_to_cedar_commons(analytics):
    result = analytics.what_changed(from_month="2026-01", to_month="2026-06")
    turn = [c for c in result["contributors"] if c["metric"] == "avg_turn_days"]
    assert turn[0]["property"] == "Cedar Commons"
    assert turn[0]["contribution"] > 0.5 * turn[0]["total_change"] > 0
    assert all("mix_effect" in c for c in result["contributors"])
    assert any(f.startswith("Cedar Commons is the biggest single driver of the change in turn time")
               for f in result["findings"])
    assert not any("Harbor Point" in f and "turn time" in f for f in result["findings"])


# ---- pre-leasing: leased % against physical occupancy

def test_leased_runs_above_occupancy_for_healthy_communities_and_below_for_struggling_ones(analytics):
    rows = analytics.metrics(metric_ids=["occupancy_pct", "leased_pct"], group_by="property",
                             start="2026-01", end="2026-06", by_month=True)["rows"]
    gap = {}
    for r in rows:
        gap.setdefault(r["group_id"], []).append(r["leased_pct"] - r["occupancy_pct"])
    average = {k: sum(v) / len(v) for k, v in gap.items()}
    healthy = ["aspen-ridge", "northgate-lofts", "fairview-heights", "marina-pointe", "lakeview-landing"]
    assert all(0 < average[k] < 3 for k in healthy)
    assert average["willow-creek-flats"] < -1 and average["cedar-commons"] < 0
    spring = {r["group_id"]: r["leased_pct"] - r["occupancy_pct"] for r in rows if r["month"] == "2026-06"}
    assert spring["willow-creek-flats"] < 0 and spring["cedar-commons"] < 0
    portfolio = analytics.metrics(metric_ids=["occupancy_pct", "leased_pct", "preleased_units", "notice_units"],
                                  month="2026-06")["rows"][0]
    assert 0 < portfolio["leased_pct"] - portfolio["occupancy_pct"] < 2
    assert 0.3 < portfolio["preleased_units"] / portfolio["notice_units"] < 0.9


def test_pre_leased_units_are_on_notice_and_have_a_lease_signed_before_move_out(admin):
    bad = admin.execute("""
        SELECT count(*) FROM analytics.fact_unit_month um
        WHERE um.status = 'occupied_notice_leased' AND NOT EXISTS (
            SELECT 1 FROM analytics.fact_lease cur
            JOIN analytics.fact_lease nxt ON nxt.unit_id = cur.unit_id AND nxt.lease_type = 'new'
                 AND nxt.signed_on <= um.month_end AND nxt.start_on > um.month_end
            WHERE cur.unit_id = um.unit_id AND cur.move_out_on IS NOT NULL AND cur.move_out_on > um.month_end
              AND cur.start_on <= um.month_end)""").fetchone()
    assert bad == (0,)
    assert admin.execute("SELECT count(*) FROM analytics.fact_unit_month WHERE status = 'occupied_notice_leased'"
                         ).fetchone()[0] > 500


# ---- story shapes after the changes

def test_cedar_oldest_not_ready_units_top_out_around_two_months(admin):
    oldest = admin.execute("""SELECT max(date '2026-06-30' - m.vacated_on) FROM analytics.fact_make_ready m
                              JOIN analytics.dim_unit u USING (unit_id)
                              WHERE u.property_id = 'cedar-commons' AND m.ready_on IS NULL""").fetchone()[0]
    assert 55 <= oldest <= 75
    longest = admin.execute("""SELECT max(m.ready_on - m.vacated_on) FROM analytics.fact_make_ready m
                               JOIN analytics.dim_unit u USING (unit_id) WHERE u.property_id = 'cedar-commons'
                               AND m.ready_on IS NOT NULL""").fetchone()[0]
    assert longest <= 75


def test_summit_view_gain_builds_over_two_to_three_months(analytics):
    rows = analytics.trend(metric_ids=["occupancy_pct"], scope={"level": "property", "ids": ["summit-view"]},
                           start="2026-03", end="2026-06")["rows"]
    values = [r["occupancy_pct"] for r in rows]
    steps = [b - a for a, b in zip(values, values[1:])]
    assert values[-1] - values[0] >= 5
    assert all(0 < s <= 4 for s in steps)  # no single month does most of the work


# ---- delinquency: current against former residents

def test_delinquency_splits_into_current_and_former_residents(analytics):
    ids = ["delinquency_pct", "current_resident_delinquency_pct", "former_resident_balance", "delinquent_balance"]
    rows = analytics.metrics(metric_ids=ids, group_by="property", month="2026-06", components=True)["rows"]
    assert len(rows) == 24 and any(r["former_resident_balance"] > 0 for r in rows)
    for r in rows:
        assert r["current_resident_delinquency_pct"] <= r["delinquency_pct"] + 1e-9
        parts = r["components"]
        assert (parts["current_resident_delinquency_pct"]["numerator"] + r["former_resident_balance"]
                == pytest.approx(parts["delinquency_pct"]["numerator"]))
        assert parts["current_resident_delinquency_pct"]["denominator"] == parts["delinquency_pct"]["denominator"]
    total = analytics.metrics(metric_ids=ids, month="2026-06")["rows"][0]
    assert total["former_resident_balance"] > 0
    assert total["current_resident_delinquency_pct"] < total["delinquency_pct"]


def test_harbor_point_is_a_current_resident_problem(analytics):
    row = analytics.metrics(metric_ids=["delinquency_pct", "current_resident_delinquency_pct"],
                            scope={"level": "property", "ids": ["harbor-point"]}, month="2026-06")["rows"][0]
    assert row["current_resident_delinquency_pct"] >= 0.85 * row["delinquency_pct"] > 7


def test_former_balances_only_sit_on_leases_that_have_ended(admin):
    assert admin.execute("""SELECT count(*) FROM analytics.fact_ledger_month g JOIN analytics.fact_lease l USING (lease_id)
                            WHERE g.former_resident AND g.month_end < l.end_on""").fetchone() == (0,)
    assert admin.execute("""SELECT count(*) FROM analytics.fact_ledger_month g JOIN analytics.fact_lease l USING (lease_id)
                            WHERE NOT g.former_resident AND g.month_end > l.end_on""").fetchone() == (0,)


# ---- plain wording for concessions

def test_heavy_concessions_message_explains_the_number(analytics):
    flag = next(f for f in analytics.watchlist(month="2026-06")["rows"]
                if f["property_id"] == "summit-view" and f["rule"] == "heavy_concessions")
    found = re.match(r"New leases carry about (\d\.\d\d) months free \(concessions equal (\d+\.\d)% of one month's rent\)",
                     flag["message"])
    assert found
    assert float(found[1]) == pytest.approx(flag["value"] / 100, abs=0.006)
    assert float(found[2]) == pytest.approx(flag["value"], abs=0.06)


def test_concession_rate_is_defined_in_plain_words():
    metric = BY_ID["concession_rate_pct"]
    assert "one month's rent" in metric.label
    assert "100% means about one month free" in metric.definition


# ---- trailing metrics over a range

@pytest.fixture(scope="module")
def client(settings):
    return TestClient(create_app(settings))


def test_trailing_metric_over_a_range_is_refused(analytics):
    with pytest.raises(AnalyticsError, match="trailing 3-month.*by_month"):
        analytics.metrics(metric_ids=["renewal_conversion_3m_pct"], start="2026-01", end="2026-06")
    one = analytics.metrics(metric_ids=["renewal_conversion_3m_pct"], start="2026-06", end="2026-06")["rows"]
    assert len(one) == 1 and one[0]["renewal_conversion_3m_pct"] is not None
    monthly = analytics.metrics(metric_ids=["renewal_conversion_3m_pct"], start="2026-01", end="2026-06",
                                by_month=True)["rows"]
    assert len(monthly) == 6
    assert analytics.metrics(metric_ids=["renewal_conversion_pct"], start="2026-01", end="2026-06")["rows"]


def test_trailing_metric_over_a_range_is_a_422_with_a_message(client):
    response = client.get("/api/metrics", params={"metric_ids": "renewal_conversion_3m_pct",
                                                  "start": "2026-01", "end": "2026-06"})
    assert response.status_code == 422
    assert "by_month" in response.text
    ok = client.get("/api/metrics", params={"metric_ids": "renewal_conversion_3m_pct", "start": "2026-01",
                                            "end": "2026-06", "by_month": "true"})
    assert ok.status_code == 200 and len(ok.json()["rows"]) == 6


# ---- sample sizes

def test_rows_carry_the_count_behind_averages_and_flag_small_samples(analytics):
    rows = analytics.metrics(metric_ids=["avg_turn_days", "renewal_conversion_pct", "occupancy_pct"],
                             group_by="property", start="2025-01", end="2026-06", by_month=True,
                             components=True)["rows"]
    small = 0
    for r in rows:
        count = r["components"]["avg_turn_days"]["denominator"]
        assert r["n"]["avg_turn_days"] == count
        assert r["n"]["renewal_conversion_pct"] == r["components"]["renewal_conversion_pct"]["denominator"]
        assert "occupancy_pct" not in r["n"]
        assert ("avg_turn_days" in r.get("low_sample", [])) == (count < 3)
        small += count < 3
    assert small > 0  # the data does have thin months, so the flag is exercised


def test_n_appears_without_asking_for_components(analytics):
    row = analytics.metrics(metric_ids=["avg_turn_days"], scope={"level": "property", "ids": ["cedar-commons"]},
                            month="2026-06")["rows"][0]
    assert "components" not in row and row["n"]["avg_turn_days"] >= 3 and "low_sample" not in row
    tiny = analytics.metrics(metric_ids=["avg_turn_days"], scope={"level": "property", "ids": ["sandpiper-cove"]},
                             start="2026-01", end="2026-01")["rows"][0]
    assert tiny["n"]["avg_turn_days"] < 3 and tiny["low_sample"] == ["avg_turn_days"]


# ---- hosted database robustness

def test_connect_timeout_allows_a_sleeping_database_to_wake():
    assert CONNECT_TIMEOUT == 10


def test_catalog_is_cached_by_dataset_fingerprint(analytics, monkeypatch):
    ana._CATALOGS.clear()
    reads = []
    original = ana._read_catalog
    monkeypatch.setattr(ana, "_read_catalog", lambda cur, dataset: reads.append(dataset) or original(cur, dataset))
    first = analytics.catalog()
    second = analytics.catalog()
    analytics.metrics(metric_ids=["occupancy_pct"], month="2026-06")
    assert len(reads) == 1 and first["evidence_id"] == second["evidence_id"]
    assert len(ana._CATALOGS) == 1
    key = next(iter(ana._CATALOGS))
    ana._CATALOGS[(key[0], key[1], "an-older-fingerprint")] = ana._CATALOGS.pop(key)  # a reseed changes the fingerprint
    analytics.catalog()
    assert len(reads) == 2 and len(ana._CATALOGS) == 1
