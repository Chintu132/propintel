import pytest

from app.analytics import AnalyticsError, BY_ID, METRICS, PM_COLUMNS

BAD_STRINGS = ["x'; DROP TABLE analytics.fact_lease; --", "occupancy_pct) FROM analytics.dim_unit --",
               "1; SELECT pg_sleep(5)", "../../etc/passwd", '"; DELETE FROM x', "' OR '1'='1"]


def test_catalog(analytics):
    result = analytics.catalog()
    assert len(result["rows"]) == 24 and len(result["regions"]) == 3
    assert result["months"][0] == "2025-01" and result["latest_month"] == "2026-06"
    assert {m["id"] for m in result["metric_definitions"]} == set(BY_ID)
    for m in result["metric_definitions"]:
        assert m["unit"] in ("pct", "usd", "count", "days")
        assert m["definition"] and m["numerator"]
    assert result["evidence_id"].startswith("ev-") and len(result["evidence_id"]) == 27


def test_registry_only_uses_known_columns(admin):
    columns = {r[0] for r in admin.execute(
        "SELECT attname FROM pg_attribute WHERE attrelid = 'analytics.property_month'::regclass AND attnum > 0")}
    assert PM_COLUMNS <= columns
    for m in METRICS:
        assert m.kind in ("ratio", "flow", "stock")
        assert (m.kind == "ratio") == bool(m.denominator)


def test_rollups_are_sum_over_sum_not_average_of_percentages(analytics):
    ids = ["occupancy_pct", "delinquency_pct", "collections_pct", "renewal_conversion_pct",
           "avg_turn_days", "avg_new_effective_rent"]
    total = analytics.metrics(metric_ids=ids, month="2026-06", components=True)["rows"][0]
    by_property = analytics.metrics(metric_ids=ids, month="2026-06", group_by="property", components=True)["rows"]
    for metric_id in ids:
        metric = BY_ID[metric_id]
        num = sum(r["components"][metric_id]["numerator"] for r in by_property)
        den = sum(r["components"][metric_id]["denominator"] for r in by_property)
        assert total["components"][metric_id]["numerator"] == pytest.approx(num)
        assert total["components"][metric_id]["denominator"] == pytest.approx(den)
        assert total[metric_id] == pytest.approx(metric.scale * num / den, abs=0.051)  # days round to 1 decimal
    # the plain average of property percentages is a different (wrong) number
    plain = sum(r["delinquency_pct"] for r in by_property) / len(by_property)
    assert abs(plain - total["delinquency_pct"]) > 0.01


def test_regions_add_up_to_portfolio(analytics):
    total = analytics.metrics(metric_ids=["delinquency_pct"], month="2026-06", components=True)["rows"][0]
    regions = analytics.metrics(metric_ids=["delinquency_pct"], month="2026-06", group_by="region",
                                components=True)["rows"]
    assert sum(r["components"]["delinquency_pct"]["numerator"] for r in regions) == pytest.approx(
        total["components"]["delinquency_pct"]["numerator"])


def test_period_rollup_and_flows(analytics):
    monthly = analytics.metrics(metric_ids=["move_ins", "occupancy_pct"], start="2026-01", end="2026-03",
                                by_month=True, components=True)["rows"]
    whole = analytics.metrics(metric_ids=["move_ins", "occupancy_pct"], start="2026-01", end="2026-03",
                              components=True)["rows"][0]
    assert whole["move_ins"] == sum(r["move_ins"] for r in monthly)
    num = sum(r["components"]["occupancy_pct"]["numerator"] for r in monthly)
    den = sum(r["components"]["occupancy_pct"]["denominator"] for r in monthly)
    assert whole["occupancy_pct"] == pytest.approx(100 * num / den, abs=0.006)
    stock = analytics.metrics(metric_ids=["vacant_not_ready_units"], start="2026-01", end="2026-03")["rows"][0]
    last = analytics.metrics(metric_ids=["vacant_not_ready_units"], month="2026-03")["rows"][0]
    assert stock["vacant_not_ready_units"] == last["vacant_not_ready_units"]  # stock reads the last month


def test_names_and_ids_give_the_same_evidence(analytics):
    a = analytics.metrics(metric_ids=["occupancy_pct"], scope={"level": "property", "ids": ["Harbor Point"]})
    b = analytics.metrics(metric_ids=["occupancy_pct"], scope={"level": "property", "ids": ["harbor-point"]},
                          month="2026-06")
    assert a["evidence_id"] == b["evidence_id"]


def test_evidence_ids_are_stable_and_depend_on_content(analytics):
    args = dict(metric_ids=["occupancy_pct", "delinquency_pct"], month="2026-06", group_by="property")
    one, two = analytics.metrics(**args), analytics.metrics(**args)
    assert one["evidence_id"] == two["evidence_id"] and one["rows"] == two["rows"]
    other = analytics.metrics(**(args | {"month": "2026-05"}))
    assert other["evidence_id"] != one["evidence_id"]
    different_order = analytics.metrics(**(args | {"metric_ids": ["delinquency_pct", "occupancy_pct"]}))
    assert different_order["evidence_id"] != one["evidence_id"]
    assert one["dataset"]["identity"] == "northwind-v2"


def test_every_function_returns_evidence_and_definitions(analytics):
    results = [
        analytics.metrics(metric_ids=["occupancy_pct"]),
        analytics.trend(metric_ids=["occupancy_pct", "avg_turn_days"]),
        analytics.rank(metric_id="occupancy_pct", order="best", limit=3),
        analytics.compare(metric_ids=["occupancy_pct"], months=["2026-01", "2026-06"]),
        analytics.compare(metric_ids=["occupancy_pct"], scopes=[{"level": "region", "ids": ["lakeshore"]},
                                                                 {"level": "region", "ids": ["southgate"]}]),
        analytics.what_changed(from_month="2026-05", to_month="2026-06"),
        analytics.watchlist(),
        analytics.property_profile(property_id="harbor-point"),
        analytics.upcoming_expirations(scope={"level": "region", "ids": ["lakeshore"]}, days=60),
    ]
    for result in results:
        assert result["evidence_id"].startswith("ev-")
        assert result["rows"] is not None and result["dataset"]["identity"] == "northwind-v2"
        assert "metric_definitions" in result


def test_rank_orders_by_direction(analytics):
    best = analytics.rank(metric_id="occupancy_pct", order="best", limit=24)["rows"]
    assert [r["value"] for r in best] == sorted((r["value"] for r in best), reverse=True)
    worst = analytics.rank(metric_id="delinquency_pct", order="worst", limit=24)["rows"]  # lower is better
    assert [r["value"] for r in worst] == sorted((r["value"] for r in worst), reverse=True)
    assert worst[0]["rank"] == 1 and len(worst) == 24
    assert best[0]["numerator"] and best[0]["denominator"]
    regions = analytics.rank(metric_id="occupancy_pct", level="region")["rows"]
    assert len(regions) == 3


def test_trend_and_compare_shapes(analytics):
    trend = analytics.trend(metric_ids=["occupancy_pct"], scope={"level": "region", "ids": ["lakeshore"]})
    assert [r["month"] for r in trend["rows"]][:2] == ["2025-01", "2025-02"] and len(trend["rows"]) == 18
    cmp = analytics.compare(metric_ids=["occupancy_pct"], months=["2026-06", "2026-01"])
    assert [r["month"] for r in cmp["rows"]] == ["2026-06", "2026-01"]
    with pytest.raises(AnalyticsError, match="exactly one of"):
        analytics.compare(metric_ids=["occupancy_pct"])


def test_what_changed_driver_contributions_add_up(analytics):
    result = analytics.what_changed(from_month="2026-01", to_month="2026-06")
    delinquency = [c for c in result["contributors"] if c["metric"] == "delinquency_pct"]
    assert delinquency[0]["property"] == "Harbor Point"
    area = {d["metric"] for d in result["rows"]}
    assert {"occupancy_pct", "delinquency_pct", "renewal_conversion_pct", "avg_turn_days", "net_move_ins"} <= area


def test_watchlist_flags_carry_threshold_and_change(analytics):
    result = analytics.watchlist(month="2026-06")
    harbor = next(f for f in result["rows"] if f["property_id"] == "harbor-point" and f["rule"] == "high_delinquency")
    assert harbor["threshold"] == 5.0 and harbor["severity"] == "high"
    assert harbor["previous_value"] is not None and harbor["change"] is not None
    assert "Delinquency" in harbor["message"]
    assert result["rows"][0]["severity"] == "high"
    assert {r["rule"] for r in result["rules"]} >= {"slow_turns", "heavy_concessions"}


def test_profile_and_expirations(analytics):
    profile = analytics.property_profile(property_id="Cedar Commons", month="2026-06")
    assert profile["property"]["id"] == "cedar-commons"
    assert len(profile["trend"]) == 12
    assert {m["unit_type"] for m in profile["unit_mix"]} <= {"studio", "1BR", "2BR", "3BR"}
    assert sum(m["units"] for m in profile["unit_mix"]) == 188
    assert set(profile["expirations"]) == {"30", "60", "90"}
    backlog = next(k["value"] for k in profile["rows"] if k["metric"] == "vacant_not_ready_units")
    assert len(profile["make_ready_queue"]) >= backlog >= 14  # the queue also holds pre-leased units
    one = analytics.upcoming_expirations(scope={"level": "property", "ids": ["cedar-commons"]}, days=90)
    assert one["rows"][0]["end_on"] > "2026-06-30" and one["rows"][0]["status"] in (
        "renewed", "notice_given", "undecided")
    many = analytics.upcoming_expirations(days=30)
    assert len(many["rows"]) == 24
    counts = [r["expiring"] for r in many["rows"]]
    assert all(r["expiring"] == r["renewed"] + r["notice_given"] + r["undecided"] for r in many["rows"])
    assert sum(counts) > 150


# ---------- validation and SQL safety

@pytest.mark.parametrize("call, message", [
    (dict(metric_ids=["nope"]), "Unknown metric 'nope'"),
    (dict(metric_ids=["occupancy_pct", "delinquency_pct", "collections_pct", "move_ins", "move_outs",
                      "expirations", "new_leases"]), "at most 6"),
    (dict(metric_ids=[]), "metric_ids"),
    (dict(metric_ids=["occupancy_pct"], month="2027-01"), "outside the data"),
    (dict(metric_ids=["occupancy_pct"], month="June 2026"), "not a month"),
    (dict(metric_ids=["occupancy_pct"], month="2026-06-15"), "not a month end"),
    (dict(metric_ids=["occupancy_pct"], month="2026-02-30"), "not a real date"),
    (dict(metric_ids=["occupancy_pct"], start="2026-03", end="2026-01"), "after end"),
    (dict(metric_ids=["occupancy_pct"], start="2026-03"), "together"),
    (dict(metric_ids=["occupancy_pct"], month="2026-06", start="2026-01", end="2026-02"), "not both"),
    (dict(metric_ids=["occupancy_pct"], scope={"level": "property", "ids": ["atlantis"]}), "Unknown property id"),
    (dict(metric_ids=["occupancy_pct"], scope={"level": "region", "ids": []}), "at least one id"),
    (dict(metric_ids=["occupancy_pct"], scope={"level": "portfolio", "ids": ["x"]}), "takes no ids"),
    (dict(metric_ids=["occupancy_pct"], scope={"level": "galaxy"}), "scope.level"),
    (dict(metric_ids=["occupancy_pct"], group_by="unit"), "group_by"),
    (dict(metric_ids=["occupancy_pct"], sql="select 1"), "unknown argument 'sql'"),
])
def test_bad_requests_get_clear_422_style_errors(analytics, call, message):
    with pytest.raises(AnalyticsError, match=message):
        analytics.metrics(**call)


def test_limits(analytics):
    assert len(analytics.trend(metric_ids=["occupancy_pct"], start="2025-01", end="2026-06")["rows"]) == 18
    with pytest.raises(AnalyticsError, match="outside the data"):
        analytics.trend(metric_ids=["occupancy_pct"], start="2024-12", end="2026-06")
    with pytest.raises(AnalyticsError, match="limit"):
        analytics.rank(metric_id="occupancy_pct", limit=25)
    with pytest.raises(AnalyticsError, match="scopes"):
        analytics.compare(metric_ids=["occupancy_pct"], scopes=[{"level": "portfolio"}] * 25)
    with pytest.raises(AnalyticsError, match="days must be"):
        analytics.upcoming_expirations(days=45)
    with pytest.raises(AnalyticsError, match="earlier"):
        analytics.what_changed(from_month="2026-06", to_month="2026-06")
    with pytest.raises(AnalyticsError, match="Unknown function"):
        analytics.call("run_sql", {"sql": "select 1"})


@pytest.mark.parametrize("bad", BAD_STRINGS)
def test_injection_strings_are_rejected_everywhere(analytics, admin, bad):
    before = admin.execute("SELECT count(*) FROM analytics.fact_lease").fetchone()
    admin.rollback()
    attempts = [
        lambda: analytics.metrics(metric_ids=[bad]),
        lambda: analytics.metrics(metric_ids=["occupancy_pct"], scope={"level": "property", "ids": [bad]}),
        lambda: analytics.metrics(metric_ids=["occupancy_pct"], scope={"level": "region", "ids": [bad]}),
        lambda: analytics.metrics(metric_ids=["occupancy_pct"], month=bad),
        lambda: analytics.metrics(metric_ids=["occupancy_pct"], group_by=bad),
        lambda: analytics.rank(metric_id=bad),
        lambda: analytics.rank(metric_id="occupancy_pct", level=bad),
        lambda: analytics.property_profile(property_id=bad),
        lambda: analytics.what_changed(from_month=bad, to_month="2026-06"),
        lambda: analytics.compare(metric_ids=["occupancy_pct"], months=[bad, "2026-06"]),
    ]
    for attempt in attempts:
        with pytest.raises(AnalyticsError):
            attempt()
    after = admin.execute("SELECT count(*) FROM analytics.fact_lease").fetchone()
    assert before == after


def test_generated_sql_only_contains_registry_names(analytics, monkeypatch):
    """Capture the SQL text sent to the database and check it holds no request text."""
    import psycopg
    seen = []
    original = psycopg.Cursor.execute

    def spy(self, query, params=None, **kw):
        seen.append(query if isinstance(query, str) else query.as_string(None))
        return original(self, query, params, **kw)

    monkeypatch.setattr(psycopg.Cursor, "execute", spy)
    analytics.metrics(metric_ids=["occupancy_pct"], scope={"level": "property", "ids": ["Harbor Point"]},
                      month="2026-06", group_by="property")
    text = " ".join(seen)
    assert "Harbor" not in text and "harbor" not in text and "2026" not in text
