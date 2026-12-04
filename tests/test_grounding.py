import pytest

from app.grounding import extract_claims, unverified_numbers


def ev(function="rank", args=None, rows=None, **extra):
    return {"function": function, "evidence_id": "ev-" + "0" * 24, "args": args or {}, "rows": rows or [], **extra}


RANK = ev(
    args={"metric_id": "delinquency_pct", "level": "property", "month": "2026-06", "order": "worst", "limit": 3},
    rows=[
        {"group_id": "harbor-point", "group_name": "Harbor Point", "value": 8.76, "previous_value": 8.41,
         "change": 0.35, "rank": 1},
        {"group_id": "bayfront-terrace", "group_name": "Bayfront Terrace", "value": 5.62, "previous_value": 3.74,
         "change": 1.88, "rank": 2},
        {"group_id": "willow-creek-flats", "group_name": "Willow Creek Flats", "value": 4.76, "previous_value": 5.2,
         "change": -0.44, "rank": 3},
    ],
    portfolio={"value": 3.23, "previous_value": 3.04}, total_groups=24)

MONEY = ev("metrics", {"metric_ids": ["delinquent_balance", "avg_in_place_rent", "avg_turn_days"]}, rows=[
    {"scope": "Harbor Point", "month": "2026-06", "delinquent_balance": 123456.0, "avg_in_place_rent": 1543.37,
     "avg_turn_days": 12.34},
    {"scope": "Cedar Commons", "month": "2026-06", "delinquent_balance": 20000, "avg_in_place_rent": 1400.5,
     "avg_turn_days": 24.0}])

CHANGED = ev("what_changed", {"from_month": "2026-02", "to_month": "2026-06"}, rows=[
    {"area": "occupancy", "metric": "occupancy_pct", "unit": "pct", "from": 94.09, "to": 88.71, "change": -5.38},
    {"area": "occupancy", "metric": "vacant_not_ready_units", "unit": "count", "from": 6, "to": 18, "change": 12},
], findings=["Cedar Commons: occupancy fell 5.4 points, from 94.1% to 88.7% (2026-02 to 2026-06). "
             "Vacant not-ready units went from 6 to 18."])


@pytest.mark.parametrize("text, evidence", [
    ("Harbor Point is worst at 8.8% delinquency.", [RANK]),
    ("Harbor Point is worst at 8.76%.", [RANK]),
    ("Portfolio delinquency is 3.2%, up from 3.0% last month.", [RANK]),
    ("Harbor Point is up 0.4 points from 8.4%.", [RANK]),
    ("Harbor Point is 3.1 points above Willow Creek Flats at 4.8%... 8.8% vs 4.8%.", [RANK]),
    ("The top 3 of 24 properties are Harbor Point, Bayfront Terrace and Willow Creek Flats.", [RANK]),
    ("1. Harbor Point (8.8%)\n2. Bayfront Terrace (5.6%)\n3. Willow Creek Flats (4.8%)", [RANK]),
    ("As of 2026-06 (June 30, 2026), in 2026 the figure is 8.8%.", [RANK]),
    ("Balance is $123,456 and rent averages $1,543 ($1,543.37 exactly).", [MONEY]),
    ("That is about $123k across the property.", [MONEY]),
    ("Turn time is 12.3 days at Harbor Point and 24.0 days at Cedar Commons.", [MONEY]),
    ("Cedar Commons turns take 11.7 days longer than Harbor Point.", [MONEY]),
    ("Cedar Commons occupancy fell 5.4 points, from 94.1% to 88.7%.", [CHANGED]),
    ("Vacant not-ready units rose from 6 to 18, up 12 units.", [CHANGED]),
    ("Vacant not-ready units rose by 12.", [CHANGED]),
    ("Cedar Commons: occupancy fell 5.4 points, from 94.1% to 88.7% (2026-02 to 2026-06). The 2BR and 3BR mix is unchanged.", [CHANGED]),
    ("No numbers here, just a plain explanation.", []),
    ("The 1st and 2nd properties, then the 3rd.", []),
    ("Balances over 61-90 days and 90+ days grew.", []),
])
def test_good_answers_pass(text, evidence):
    assert unverified_numbers(text, evidence) == []


@pytest.mark.parametrize("text, evidence, bad", [
    ("Harbor Point is worst at 9.8% delinquency.", [RANK], ["9.8%"]),
    ("Harbor Point is worst at 8.7% delinquency.", [RANK], ["8.7%"]),
    ("Harbor Point delinquency is 8.9%.", [RANK], ["8.9%"]),
    ("Harbor Point delinquency is 9%.", [RANK], ["9%"]),          # 8.76 rounds to 8.8, not 9
    ("Delinquency is 7%.", [RANK], ["7%"]),
    ("Harbor Point is up 7.7 points.", [RANK], ["7.7 points"]),
    ("Harbor Point has 40 units behind.", [RANK], ["40"]),
    ("The top 4 properties are listed.", [RANK], ["4"]),         # request limit was 3
    ("Delinquency is 8.8 days.", [RANK], ["8.8 days"]),           # wrong unit
    ("Rent is $1,544.", [MONEY], ["$1,544"]),
    ("Rent is $1,500.", [MONEY], ["$1,500"]),
    ("Balance is $124k.", [MONEY], ["$124k"]),
    ("Balance is $123,457.", [MONEY], ["$123,457"]),
    ("Turn time is 12.4 days.", [MONEY], ["12.4 days"]),
    ("Turn time is 12 days.", [MONEY], ["12 days"]),               # rounding trick: 12.34 is not 12.0
    ("Turn time is 25 days.", [MONEY], ["25 days"]),
    ("Occupancy fell 6 points.", [CHANGED], ["6 points"]),
    ("Occupancy fell 5.5 points to 88.7%.", [CHANGED], ["5.5 points"]),
    ("Occupancy dropped to 88%.", [CHANGED], ["88%"]),
    ("Vacant not-ready units rose by 13.", [CHANGED], ["13"]),
    ("Over the last 6 months it fell.", [CHANGED], []),            # 2026-02 to 2026-06 is 5 months
])
def test_wrong_numbers_fail(text, evidence, bad):
    found = unverified_numbers(text, evidence)
    if bad:
        assert found == bad
    else:
        assert found == ["6 months"]


def test_numbers_need_evidence_that_was_cited():
    assert unverified_numbers("Harbor Point is at 8.8%.", []) == ["8.8%"]
    assert unverified_numbers("Cedar Commons fell to 88.7%.", [RANK]) == ["88.7%"]


def test_day_windows_and_month_counts_come_from_the_request():
    expirations = ev("upcoming_expirations", {"days": 60, "month": "2026-06"},
                     rows=[], summary=[{"property_name": "Harbor Point", "expiring": 14, "renewed": 5}])
    assert unverified_numbers("14 leases end in the next 60 days and 5 renewed.", [expirations]) == []
    assert unverified_numbers("14 leases end in the next 45 days.", [expirations]) == ["45 days"]
    trend = ev("trend", {"start": "2026-01", "end": "2026-06"},
               rows=[{"month": f"2026-0{n}", "occupancy_pct": 90 + n} for n in range(1, 7)])
    assert unverified_numbers("Over 6 months occupancy rose 5.0 points.", [trend]) == []
    assert unverified_numbers("Over 12 months occupancy rose.", [trend]) == ["12 months"]


def test_bucket_thresholds_are_only_allowed_for_delinquency_evidence():
    delinquency = ev("metrics", rows=[{"scope": "x", "delinquency_pct": 4.0, "balance_90_plus": 2000}])
    assert unverified_numbers("Balances over 90 days total $2,000.", [delinquency]) == []
    assert unverified_numbers("The portfolio has 90 days of cash.", [RANK]) == ["90 days"]


def test_extraction_skips_dates_years_ordinals_and_markers():
    text = ("1) Update for June 30, 2026 and 2026-06-30, in 2025, Q2 results; 2BR units; the 3rd property; "
            "buckets 0-30, 31-60, 61-90, 90+ days; on 6/30. Value 7.5% and $1,200.")
    assert [c.text for c in extract_claims(text)] == ["7.5%", "$1,200"]
    assert [c.text for c in extract_claims("2026 units and 2,026 units")] == ["2026", "2,026"]


def test_extraction_reads_units_and_signs():
    claims = extract_claims("Up 2.3 percentage points, down -4.5%, −3.0 pts, $12.5M, 6 months, 15 days, 12.")
    assert [(c.value, c.unit) for c in claims][:3] == [
        (claims[0].value, "points"), (claims[1].value, "pct"), (claims[2].value, "points")]
    assert [c.unit for c in claims] == ["points", "pct", "points", "usd", "months", "days", None]
    assert claims[3].scale == 1_000_000 and claims[3].decimals == 1


def test_sentences_inside_evidence_count_as_evidence():
    watch = ev("watchlist", rows=[{"property_name": "Harbor Point", "value": 8.76,
                                   "message": "Delinquency is 8.8%, above the 5% limit. Last month: 8.4%."}])
    assert unverified_numbers("Harbor Point is above the 5% limit.", [watch]) == []
    assert unverified_numbers("Harbor Point is above the 6% limit.", [watch]) == ["6%"]
