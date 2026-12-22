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


# ---- review findings: related pairs, points, entity binding, hedged whole numbers, catalog units

import random

CATALOG = {"rows": [{"id": "harbor-point", "name": "Harbor Point", "units": 312},
                    {"id": "bayfront-terrace", "name": "Bayfront Terrace", "units": 200},
                    {"id": "willow-creek-flats", "name": "Willow Creek Flats", "units": 264}],
           "regions": [{"id": "lakeshore", "name": "Lakeshore", "units": 2076}]}

BIG_RANK = ev(
    args={"metric_id": "occupancy_pct", "level": "property", "month": "2026-06", "order": "best", "limit": 24},
    rows=[{"group_id": f"property-{chr(97 + n)}", "group_name": f"Property {chr(65 + n)}", "value": round(88 + (n * 37 % 100) / 14, 2),
           "previous_value": round(88 + (n * 53 % 100) / 14, 2), "change": round(((n * 29) % 50 - 25) / 10, 2),
           "rank": n + 1} for n in range(24)],
    portfolio={"value": 94.1, "previous_value": 93.8}, total_groups=24)

NOTICE = ev("metrics", {"metric_ids": ["notice_units", "occupancy_pct"]}, rows=[
    {"scope": "Harbor Point", "month": "2026-06", "notice_units": 20, "occupancy_pct": 93.4},
    {"scope": "Bayfront Terrace", "month": "2026-06", "notice_units": 17, "occupancy_pct": 91.0}])

TREND = ev("trend", {"metric_ids": ["delinquency_pct"], "start": "2026-01", "end": "2026-06"}, rows=[
    {"scope": "Harbor Point", "month": f"2026-0{n}", "delinquency_pct": v}
    for n, v in enumerate([2.5, 3.1, 4.4, 5.9, 7.9, 8.76], 1)])


def test_random_points_claims_on_a_24_row_rank_rarely_pass():
    rng = random.Random(7)
    claims = [f"{rng.randint(0, 99) / 10:.1f}" for _ in range(150)]
    unbound = sum(not unverified_numbers(f"Occupancy rose {c} points.", [BIG_RANK]) for c in claims)
    named = sum(not unverified_numbers(f"Property C occupancy rose {c} points.", [BIG_RANK]) for c in claims)
    assert unbound < 70          # was 97 of 150; an unnamed sentence can only be checked for presence
    assert named <= 12           # only that property's own change or related pairs can match


def test_a_prior_month_value_is_not_the_current_value():
    assert unverified_numbers("Harbor Point delinquency is 8.4%.", [RANK]) == ["8.4%"]      # last month's value
    assert unverified_numbers("Harbor Point delinquency was 8.4% last month.", [RANK]) == []
    assert unverified_numbers("Harbor Point delinquency is 8.8%.", [RANK]) == []
    assert unverified_numbers("Harbor Point delinquency is 7.9%.", [TREND]) == ["7.9%"]      # May, not June
    assert unverified_numbers("Harbor Point delinquency reached 7.9% in 2026-05.", [TREND]) == []
    assert unverified_numbers("Harbor Point delinquency was 7.9% in May.", [TREND]) == []
    assert unverified_numbers("Harbor Point delinquency was 7.9% in March.", [TREND]) == ["7.9%"]


def test_units_on_notice_must_match_the_named_community_and_metric():
    assert unverified_numbers("Harbor Point has 17 units on notice.", [NOTICE]) == ["17"]
    assert unverified_numbers("Harbor Point has 20 units on notice.", [NOTICE]) == []
    assert unverified_numbers("Bayfront Terrace has 17 units on notice.", [NOTICE]) == []
    assert unverified_numbers("Harbor Point has 93.4 units on notice.", [NOTICE]) == ["93.4"]


def test_numbers_must_belong_to_the_named_community():
    assert unverified_numbers("Bayfront Terrace delinquency is 8.8%.", [RANK]) == ["8.8%"]
    assert unverified_numbers("Bayfront Terrace delinquency is 5.6%.", [RANK]) == []
    assert unverified_numbers("Harbor Point is at 8.8% while Bayfront Terrace is at 5.6%.", [RANK]) == []
    assert unverified_numbers("Willow Creek Flats fell 0.4 points.", [RANK]) == []
    assert unverified_numbers("Harbor Point fell 0.5 points.", [RANK]) == ["0.5 points"]
    assert unverified_numbers("Harbor Point rose 0.4 points to 8.8%.", [RANK]) == []   # 0.35 rounds to 0.4


def test_points_never_match_a_plain_level():
    assert unverified_numbers("Harbor Point is 8.8 points.", [RANK]) == ["8.8 points"]
    assert unverified_numbers("Portfolio delinquency is 3.2 points.", [RANK]) == ["3.2 points"]
    assert unverified_numbers("Delinquency is 3.2%.", [RANK]) == []


def test_differences_only_between_related_pairs():
    assert unverified_numbers("Harbor Point is 3.1 points above Bayfront Terrace.", [RANK]) == []   # adjacent ranks
    assert unverified_numbers("Delinquency rose 5.1 points over the period.", [TREND]) == ["5.1 points"]
    assert unverified_numbers("Harbor Point rose 6.3 points since January.", [TREND]) == []          # 2.5 to 8.76
    assert unverified_numbers("Harbor Point rose 4.0 points since January.", [TREND]) == ["4.0 points"]
    # May to June is 0.86; January to May (2.5 to 7.9) is not a consecutive or first-to-last pair
    assert unverified_numbers("Harbor Point rose 0.9 points in June.", [TREND]) == []


def test_whole_percentages_need_a_hedge():
    assert unverified_numbers("Harbor Point delinquency is 9%.", [RANK]) == ["9%"]
    assert unverified_numbers("Harbor Point delinquency is about 9%.", [RANK]) == []
    assert unverified_numbers("Harbor Point delinquency is roughly 9%.", [RANK]) == []
    assert unverified_numbers("Harbor Point delinquency is ~9%.", [RANK]) == []
    assert unverified_numbers("Harbor Point delinquency is about 10%.", [RANK]) == ["10%"]


def test_unit_counts_come_from_the_catalog():
    assert unverified_numbers("Harbor Point has 312 units.", [RANK], CATALOG) == []
    assert unverified_numbers("Harbor Point has 313 units.", [RANK], CATALOG) == ["313"]
    assert unverified_numbers("Bayfront Terrace has 312 units.", [RANK], CATALOG) == ["312"]
    assert unverified_numbers("Lakeshore has 2,076 units.", [RANK], CATALOG) == []
    assert unverified_numbers("The portfolio has 312 units.", [RANK], CATALOG) == ["312"]


def test_sentences_without_a_known_name_fall_back_to_presence():
    assert unverified_numbers("The worst property is at 8.8%.", [RANK]) == []
    assert unverified_numbers("Lakeshore properties lead with 8.8% delinquency.", [RANK], CATALOG) == []


def test_the_arithmetic_of_every_action_can_be_quoted(analytics):
    catalog = analytics.catalog()
    for month in catalog["months"]:
        result = analytics.recommended_actions(month=month)
        for row in result["rows"]:
            assert unverified_numbers(f"{row['property']}: {row['arithmetic']}", [result], catalog) == [], row
        assert unverified_numbers("Renewals fell over 7 months.", [result], catalog)
