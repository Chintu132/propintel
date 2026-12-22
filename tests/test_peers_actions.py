"""Peer groups, recommended actions and the local partner demo."""
import re
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app import peers
from app.main import create_app
from eval import peer_stability

ROOT = Path(__file__).resolve().parents[1]
PLAYS = {p.id: p for p in peers.PLAYBOOK}


@pytest.mark.parametrize("community, action", [
    ("harbor-point", "collections_follow_up"), ("cedar-commons", "make_ready_backlog"),
    ("willow-creek-flats", "renewal_pricing"), ("summit-view", "concession_use")])
def test_the_top_action_matches_the_known_cause(analytics, community, action):
    assert analytics.recommended_actions(property_id=community)["rows"][0]["action"] == action


def test_no_community_is_named_in_the_code(analytics):
    code = "".join((ROOT / "app" / n).read_text(encoding="utf-8").lower() for n in ("peers.py", "analytics.py", "partners.json"))
    for row in analytics.catalog()["rows"]:
        assert row["id"] not in code and row["name"].lower() not in code


def test_most_healthy_communities_need_no_action(analytics):
    everyone = analytics.recommended_actions()
    assert len(everyone["rows"]) + len(everyone["no_action_needed"]) == 24 and len(everyone["no_action_needed"]) >= 12
    one = analytics.recommended_actions(property_id="aspen-ridge")
    assert one["rows"] == [] and one["no_action_needed"] is True
    flagged = {r["property_id"] for r in analytics.watchlist()["rows"] if r["severity"] == "high"}
    assert flagged <= {r["property_id"] for r in everyone["rows"]}


def test_peers_are_matched_on_buildings_and_not_on_results(analytics):
    got = analytics.peer_group(property_id="cedar-commons")
    assert len(got["rows"]) == 5 and "cedar-commons" not in [r["property_id"] for r in got["rows"]]
    assert [r["distance"] for r in got["rows"]] == sorted(r["distance"] for r in got["rows"])
    assert all(len(r["similar"]) == 3 and r["differs"] for r in got["rows"])
    metrics = {p.metric for p in peers.PLAYBOOK}
    assert not metrics & set(peers.FEATURES)
    assert set(peers.FEATURES) == {"class_rank", "year_built", "units", "market_rent", "share_studio", "share_1BR", "share_2BR", "share_3BR"}


def test_the_arithmetic_adds_up(analytics):
    """Every dollar figure can be worked out again from the governed metrics."""
    for row in analytics.recommended_actions()["rows"]:
        pid, play = row["property_id"], PLAYS[row["action"]]
        group = analytics.recommended_actions(property_id=pid)["peers"]
        got = analytics.metrics(metric_ids=[play.metric, "avg_market_rent"], group_by="property", components=True)["rows"]
        by = {r["group_id"]: r for r in got}

        def level(p):
            r = by[p]
            return 100 * r[play.metric] / r["components"]["avg_market_rent"]["denominator"] if play.metric.endswith("_units") else r[play.metric]

        middle = sorted(level(p) for p in group)[2]
        gap = (level(pid) - middle) * (1 if play.higher_is_worse else -1) / 100
        parts = by[pid]["components"]
        if play.metric.endswith("_units"):
            dollars = gap * parts["avg_market_rent"]["denominator"] * by[pid]["avg_market_rent"]
        else:
            dollars = gap * parts[play.metric]["denominator"] * (by[pid]["avg_market_rent"] if play.id == "renewal_pricing" else 1)
        assert row["gap_usd"] == pytest.approx(dollars, abs=1)
        assert f"${row['gap_usd']:,}" in row["arithmetic"]


def test_nothing_promises_savings(analytics):
    words = " ".join((ROOT / "app" / n).read_text(encoding="utf-8").lower() for n in ("peers.py", "static/actions.js"))
    assert not re.search(r"expected saving|will save|you save|savings", words)
    assert "gap to peer median" in analytics.recommended_actions()["note"].lower()


def test_ties_and_missing_values_are_handled():
    base = {p.metric: 0 for p in peers.PLAYBOOK} | {"avg_market_rent": 1000, "new_leases": 0}
    base["parts"] = {m: (0, 100) for m in peers.PLAY_METRICS}
    assert peers.actions(base, [base] * 5) == []
    assert peers.actions({**base, "renewal_conversion_3m_pct": None}, [base] * 5) == []
    assert peers.actions(base, [{**base, "delinquency_pct": None}] * 5) == []


def test_the_stability_report_is_current(analytics):
    result = peer_stability.stability(*peer_stability.inputs(analytics))
    assert peer_stability.report(result) == peer_stability.REPORT.read_text(encoding="utf-8")
    assert result["own_peer_cases"] >= 25 and result["own_peer"][0] >= 0.85 and result["own_peer"][1] >= 0.85


def test_partners_fit_the_action_and_are_near(analytics):
    got = analytics.local_partners(property_id="cedar-commons")
    assert got["rows"] and all(r["category"] in PLAYS["make_ready_backlog"].partners and r["miles"] <= 15 for r in got["rows"])
    assert [r["miles"] for r in got["rows"]] == sorted(r["miles"] for r in got["rows"])
    assert "invented" in got["note"]


def test_no_unrelated_partner_is_suggested(analytics):
    assert analytics.local_partners(property_id="summit-view")["rows"] == []  # cutting concessions needs no vendor
    assert analytics.local_partners(property_id="aspen-ridge")["rows"]


def test_every_month_gives_sensible_actions(analytics):
    for index, month in enumerate(analytics.catalog()["months"]):
        rows = analytics.recommended_actions(month=month)["rows"]
        assert len(rows) <= 12, month
        for row in rows:
            assert row["gap"] >= PLAYS[row["action"]].min_gap and 0 < row["gap_usd"] < 100_000
            if row["action"] == "renewal_pricing":
                assert f"over {min(3, index + 1)} month" in row["arithmetic"]


def test_a_gap_that_could_be_chance_is_not_an_action():
    def community(rate, decided):
        row = {p.metric: 0 for p in peers.PLAYBOOK} | {"avg_market_rent": 1000, "new_leases": 0, "renewal_conversion_3m_pct": rate}
        row["parts"] = {m: (0, 100) for m in peers.PLAY_METRICS} | {"renewal_conversion_3m_pct": (0, decided)}
        return row
    group = [community(55, 60)] * 5
    assert peers.actions(community(40, 13), group) == []
    assert [a["action"] for a in peers.actions(community(35, 69), group)] == ["renewal_pricing"]
    assert peers.actions(community(35, 69), group[:2]) == []


def test_the_api(settings):
    client = TestClient(create_app(settings))
    for path in ("/api/peers/cedar-commons", "/api/actions", "/api/actions?property_id=cedar-commons&month=2026-05", "/api/partners/cedar-commons"):
        body = client.get(path).json()
        assert re.fullmatch(r"ev-[0-9a-f]{24}", body["evidence_id"])
    assert client.get("/api/peers/nowhere").status_code == 422
    assert client.get("/api/actions?month=2031-01").status_code == 422
