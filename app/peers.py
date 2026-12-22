"""Finds the communities most like one community, and what to do about the gaps to them.

Peers are the five nearest neighbours on what a building is, not on how it performs: class, age, size, market
rent and unit mix. With only 24 communities, clusters would suggest more structure than the data can show.
"""
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
from statistics import mean, median, pstdev

PEER_COUNT = 5
MIN_PEERS = 3  # a median of fewer values says little
MIX = ("studio", "1BR", "2BR", "3BR")
# Feature: (label, weight). The four unit mix shares move together, so they count for half each.
FEATURES = {"class_rank": ("class", 1.0), "year_built": ("age", 1.0), "units": ("size", 1.0), "market_rent": ("market rent", 1.0),
            **{f"share_{t}": (f"{t} share", 0.5) for t in MIX}}
CLASS_RANK = {"A": 3, "B": 2, "C": 1}


def standardize(rows, features):
    """{id: {feature: distance from the portfolio average in standard deviations}}"""
    out = {pid: {} for pid in rows}
    for name in features:
        values = [row[name] for row in rows.values()]
        middle, spread = mean(values), pstdev(values) or 1.0
        for pid, row in rows.items():
            out[pid][name] = (row[name] - middle) / spread
    return out


def nearest(rows, pid, features=tuple(FEATURES), count=PEER_COUNT):
    """The closest communities, with the features that match best and the one that differs most."""
    scaled = standardize(rows, features)
    found = []
    for other in rows:
        if other == pid:
            continue
        gaps = {f: FEATURES[f][1] * abs(scaled[pid][f] - scaled[other][f]) for f in features}
        by_gap = sorted(gaps, key=lambda f: (gaps[f], f))
        found.append({"property_id": other, "distance": round(math.sqrt(sum(g * g for g in gaps.values())), 3),
                      "similar": [FEATURES[f][0] for f in by_gap[:3]], "differs": FEATURES[by_gap[-1]][0]})
    return sorted(found, key=lambda r: (r["distance"], r["property_id"]))[:count]


# ---------------------------------------------------------------- the playbook

@dataclass(frozen=True)
class Play:
    """One possible action. `gap` turns a community's numbers and the peer median into homes or dollars."""
    id: str
    title: str
    metric: str
    higher_is_worse: bool
    min_gap: float  # in the metric's own unit (percent of homes for unit counts)
    min_homes: int  # smallest number of homes or leases behind the gap
    step: str
    partners: tuple = ()


PLAYBOOK = [
    Play("make_ready_backlog", "Clear the make-ready backlog", "vacant_not_ready_units", True, 2.0, 3,
         "List the units waiting longest, then add vendor crews until the backlog is back to the peer level.",
         ("painting and cleaning", "flooring", "general repair")),
    Play("renewal_pricing", "Review renewal pricing", "renewal_conversion_3m_pct", False, 10.0, 3,
         "Compare recent renewal increases with the peers' and rework the offers that are still open.", ("moving and relocation",)),
    Play("collections_follow_up", "Follow up on unpaid rent", "delinquency_pct", True, 2.0, 0,
         "Call the oldest balances first, agree payment plans and check that notices go out on time.", ("rent assistance",)),
    Play("concession_use", "Cut back concessions", "concession_rate_pct", True, 25.0, 5,
         "Check which offers are still needed at today's occupancy and end the rest.", ()),
    Play("lease_ready_homes", "Lease the vacant ready homes", "vacant_ready_units", True, 2.0, 3,
         "Check pricing, photos and tour follow-up for the homes that are ready but not leased.",
         ("moving and relocation", "local employer")),
]
PLAY_METRICS = [p.metric for p in PLAYBOOK] + ["avg_market_rent"]


def _dollars(value):
    return f"${value:,.0f}"


def _homes(value):
    return f"{value:.1f}".removesuffix(".0")


def _noise(rate, count):
    """Two standard errors of a percentage, in points: a smaller gap could be chance."""
    share = rate / 100
    return 200 * math.sqrt(share * (1 - share) / count) if count else math.inf


def actions(mine, peers, months=3):
    """Actions for one community, largest dollar gap first. Empty when nothing is far enough from the peers.

    `months` is how many months the three-month renewal rate really covers (fewer at the start of the data).
    `mine` and each peer hold the metric values plus `parts`, their numerators and denominators."""
    rent, out = mine["avg_market_rent"], []
    for play in PLAYBOOK:
        per_home = play.metric.endswith("_units")

        def level(row):
            return 100 * row[play.metric] / row["parts"]["avg_market_rent"][1] if per_home else row[play.metric]

        value, others = level(mine), [level(p) for p in peers if level(p) is not None]
        if value is None or len(others) < MIN_PEERS:
            continue
        middle = median(others)
        gap = value - middle if play.higher_is_worse else middle - value
        base = mine["parts"][play.metric][1]
        if per_home:
            homes_here = mine["parts"]["avg_market_rent"][1]
            homes, expected = gap / 100 * homes_here, middle / 100 * homes_here
            dollars = homes * rent
            sums = (f"{mine[play.metric]} homes here, {_homes(expected)} at the peer median of {middle:.1f}% of {homes_here}. "
                    f"{_homes(homes)} homes x {_dollars(rent)} market rent = {_dollars(dollars)} a month.")
        elif play.id == "renewal_pricing":
            homes = gap / 100 * base
            dollars = homes * rent
            sums = (f"{value:.1f}% renewed over {months} month{'s' if months > 1 else ''}, peer median {middle:.1f}%. {gap:.1f} points of {base} decided leases = "
                    f"{_homes(homes)} homes x {_dollars(rent)} market rent = {_dollars(dollars)} a month. "
                    "Some of those homes may have been leased again since.")
        else:
            homes = None
            dollars = gap / 100 * base
            what = {"collections_follow_up": "rent charged this month", "concession_use": "monthly rent on new leases"}[play.id]
            sums = (f"{value:.1f}% here, peer median {middle:.1f}%. {gap:.1f} points of {_dollars(base)} {what} = {_dollars(dollars)}.")
        behind = homes if homes is not None else mine["new_leases"] if play.id == "concession_use" else play.min_homes
        smallest = max(play.min_gap, _noise(middle, base)) if play.id == "renewal_pricing" else play.min_gap
        if gap < smallest or behind < play.min_homes:
            continue
        out.append({"action": play.id, "title": play.title, "metric": play.metric, "value": round(value, 2),
                    "peer_median": round(middle, 2), "gap": round(gap, 2), "gap_homes": None if homes is None else round(homes, 1),
                    "gap_usd": round(dollars), "arithmetic": sums, "step": play.step})
    return sorted(out, key=lambda a: (-a["gap_usd"], a["action"]))


# ---------------------------------------------------------------- local partners (a small demo)

def _places():
    return json.loads((Path(__file__).parent / "partners.json").read_text(encoding="utf-8"))


def position(pid, city):
    """An invented map position: the town centre plus a small shift that depends only on the community id."""
    x, y = _places()["towns"][city]
    shift = hashlib.sha256(pid.encode()).digest()
    return x + shift[0] / 64 - 2, y + shift[1] / 64 - 2


def partners(pid, city, play_ids, limit=5):
    """Invented businesses that fit the recommended actions, nearest first."""
    places = _places()
    wanted = [c for play in PLAYBOOK if play.id in play_ids for c in play.partners]
    if not play_ids:  # nothing to fix, so suggest something pleasant
        wanted = ["resident events", "local employer"]
    here, found = position(pid, city), []
    for shop in places["businesses"]:
        far = math.dist(here, shop["at"])
        if shop["category"] in wanted and far <= places["max_miles"]:
            found.append({"business": shop["name"], "category": shop["category"], "miles": round(far, 1),
                          "why": f"{shop['category'].capitalize()}, {far:.1f} miles away"})
    return sorted(found, key=lambda r: (r["miles"], r["business"]))[:limit]
