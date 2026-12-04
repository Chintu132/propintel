"""Synthetic "Northwind Residential" portfolio.

Everything here is invented. The generator is deterministic (fixed seed, stdlib only)
and simulates every unit and lease day by day, then builds the monthly tables from that.
"""
from bisect import bisect_right
from calendar import monthrange
from datetime import date, timedelta
from hashlib import sha256
import math
import random

IDENTITY = "northwind-v2"
SEED = 20260630
# Re-roll value per community (all zero except where a planted story needed a different roll).
SALTS = {"pecan-grove": 1, "harbor-point": 14, "cedar-commons": 7, "willow-creek-flats": 4, "summit-view": 113, "sandpiper-cove": 1}

HORIZON = date(2026, 6, 30)  # last day of data
PRELEASE_MOVE_IN_DAYS = 40  # days after the unit is ready that a pre-leasing resident moves in, at most
PRELEASE_SPEED = 0.4  # a unit on notice is leased in about 40% of the usual wait
SIM_START = date(2025, 1, 1)


def month_end(year, month):
    return date(year, month, monthrange(year, month)[1])


MONTH_ENDS = [month_end(2025 + (i // 12), i % 12 + 1) for i in range(18)]

TABLES = (
    "dim_region", "dim_property", "dim_unit", "dim_month", "fact_lease",
    "fact_unit_month", "fact_ledger_month", "fact_make_ready", "fact_work_order",
)

REGIONS = [
    ("metro-north", "Metro North"),
    ("lakeshore", "Lakeshore"),
    ("southgate", "Southgate"),
]

# slug, name, region, class, year built, units, city, quality (-1 weak .. +1 strong)
PROPERTIES = [
    ("aspen-ridge", "Aspen Ridge", "metro-north", "A", 2019, 262, "Ridgemont", 1.0),
    ("birchwood-terrace", "Birchwood Terrace", "metro-north", "B", 2004, 214, "Ridgemont", 0.1),
    ("cedar-commons", "Cedar Commons", "metro-north", "B", 1998, 188, "Northfield", 0.2),
    ("fairview-heights", "Fairview Heights", "metro-north", "A", 2016, 336, "Fairview", 0.5),
    ("maple-station", "Maple Station", "metro-north", "B", 2008, 248, "Fairview", 0.3),
    ("northgate-lofts", "Northgate Lofts", "metro-north", "A", 2022, 176, "Northfield", 0.6),
    ("oakmont-park", "Oakmont Park", "metro-north", "B", 2011, 296, "Oakmont", 0.9),
    ("stonebridge-crossing", "Stonebridge Crossing", "metro-north", "C", 1985, 128, "Oakmont", 0.0),
    ("harbor-point", "Harbor Point", "lakeshore", "B", 2001, 312, "Port Alder", 0.0),
    ("lakeview-landing", "Lakeview Landing", "lakeshore", "A", 2018, 384, "Port Alder", 0.4),
    ("pier-nine-residences", "Pier Nine Residences", "lakeshore", "A", 2021, 230, "Bayport", 0.3),
    ("shoreline-commons", "Shoreline Commons", "lakeshore", "B", 1999, 272, "Bayport", -0.1),
    ("sandpiper-cove", "Sandpiper Cove", "lakeshore", "C", 1981, 96, "Gull Harbor", 0.3),
    ("the-lighthouse", "The Lighthouse", "lakeshore", "B", 2007, 204, "Gull Harbor", 0.2),
    ("bayfront-terrace", "Bayfront Terrace", "lakeshore", "B", 1994, 158, "Port Alder", 0.0),
    ("marina-pointe", "Marina Pointe", "lakeshore", "A", 2014, 420, "Bayport", 0.2),
    ("willow-creek-flats", "Willow Creek Flats", "southgate", "B", 1990, 264, "Dunmore", 0.0),
    ("summit-view", "Summit View", "southgate", "C", 1978, 140, "Red Mesa", -0.2),
    ("magnolia-gardens", "Magnolia Gardens", "southgate", "B", 2003, 232, "Dunmore", 0.1),
    ("pecan-grove", "Pecan Grove", "southgate", "C", 1986, 180, "Calloway", -0.1),
    ("red-clay-village", "Red Clay Village", "southgate", "C", 1982, 80, "Calloway", -0.1),
    ("sunset-meadows", "Sunset Meadows", "southgate", "B", 1996, 308, "Red Mesa", 0.0),
    ("cypress-point", "Cypress Point", "southgate", "C", 1989, 118, "Dunmore", -0.4),
    ("palmetto-square", "Palmetto Square", "southgate", "B", 2000, 200, "Calloway", -0.3),
]

UNIT_TYPES = ("studio", "1BR", "2BR", "3BR")
TYPE_RENT = {"studio": 0.8, "1BR": 1.0, "2BR": 1.2, "3BR": 1.3}
TYPE_SQFT = {"studio": 520, "1BR": 720, "2BR": 1020, "3BR": 1300}
MIX = {  # share of studio, 1BR, 2BR, 3BR
    "A": (0.08, 0.46, 0.38, 0.08),
    "B": (0.05, 0.40, 0.42, 0.13),
    "C": (0.10, 0.45, 0.37, 0.08),
}
REGION_RENT = {"metro-north": 1.08, "lakeshore": 1.0, "southgate": 0.93}
CLASS_RENT = {"A": 1.1, "B": 1.0, "C": 0.9}
BASE_1BR = 1500
REGION_GROWTH = {"metro-north": 0.035, "lakeshore": 0.03, "southgate": 0.022}
REGION_GAP = {"metro-north": 22, "lakeshore": 28, "southgate": 26}  # days from ready to signed lease
CLASS_GAP = {"A": -2, "B": 0, "C": 1}
REGION_RENEW = {"metro-north": 0.62, "lakeshore": 0.585, "southgate": 0.56}
REGION_INC = {"metro-north": 4.4, "lakeshore": 4.0, "southgate": 3.5}
# leasing is faster in summer and slower in winter
SEASON_GAP = {1: 1.55, 2: 1.5, 3: 1.2, 4: 1.0, 5: 0.85, 6: 0.7, 7: 0.7, 8: 0.8, 9: 0.95, 10: 1.15, 11: 1.35, 12: 1.55}
WO_CATEGORIES = (  # name, share, average days to complete
    ("plumbing", 0.20, 1.8), ("hvac", 0.18, 2.6), ("electrical", 0.10, 1.6),
    ("appliance", 0.16, 3.0), ("pest", 0.07, 2.2), ("locksmith", 0.05, 0.6),
    ("general", 0.24, 2.0),
)


def add_months(day, months):
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))


def month_end_of(day):
    return month_end(day.year, day.month)


def years_since_2024(day):
    return (day - date(2024, 1, 1)).days / 365.25


class Property:
    """Settings that drive one community's simulation."""

    def __init__(self, row):
        (self.slug, self.name, self.region, self.cls, self.year, self.units,
         self.city, self.q) = row
        self.rng = random.Random(f"{SEED}:{self.slug}:{SALTS.get(self.slug, 0)}")
        r = self.rng
        self.growth = REGION_GROWTH[self.region] + r.uniform(-0.004, 0.004)
        self.rent_scale = REGION_RENT[self.region] * CLASS_RENT[self.cls] * r.uniform(0.96, 1.04)
        self.gap = max(8.0, REGION_GAP[self.region] + CLASS_GAP[self.cls] - 2 * self.q + r.uniform(-2.5, 2.5))
        self.turn = max(6.0, min(11.5, 9.0 - 1.8 * self.q + r.uniform(-0.8, 0.8)))
        self.renew = REGION_RENEW[self.region] + {"A": 0.01, "B": 0, "C": -0.01}[self.cls] + 0.025 * self.q
        self.inc = REGION_INC[self.region] + r.uniform(-0.4, 0.4)
        self.late = max(0.45, 1.0 - 0.35 * self.q + r.uniform(-0.1, 0.1))  # multiplier on late payment
        self.wo_rate = 0.105 + 0.012 * (1 - self.q) + (0.012 if self.year < 1995 else 0)
        self.wo_days = 1.0 - 0.1 * self.q
        self.reno = 0.05 if (self.cls == "C" or self.year < 1990) else 0.012
        if self.slug == "harbor-point":
            self.late = 1.0  # pays well until the story starts
        self.concession_odds = 0.12 + (0.08 if self.region == "southgate" else 0) + (0.06 if self.cls == "C" else 0)

    # --- planted stories, kept in one place so they are easy to find ---
    def gap_multiplier(self, d):
        m = 1.0
        if self.slug == "summit-view":
            if d >= date(2026, 4, 1):
                t = min(1.0, (d - date(2026, 4, 1)).days / 75)
                m = 1.6 + (0.25 - 1.6) * t  # heavy concessions fill the building over about 2 to 3 months
            elif d >= date(2025, 10, 1):
                m = 2.2  # soft leasing before the specials
        if self.slug == "willow-creek-flats" and d >= date(2026, 2, 1):
            m = 1.5  # asking rents above what the market accepts
        return m

    def prelease_share(self, d):
        """Share of move-out notices that get a signed lease for the next resident before the move-out."""
        p = 0.74 + 0.2 * self.q
        if self.slug == "willow-creek-flats" and d >= date(2026, 2, 1):
            p -= 0.5  # asking rents above the market scare off prospects
        if self.slug == "summit-view" and date(2025, 10, 1) <= d < date(2026, 4, 1):
            p -= 0.45  # soft demand before the specials
        if self.slug == "cedar-commons" and d >= date(2026, 3, 1):
            p -= 0.5  # prospects do not sign for units that will not be ready
        return min(0.97, max(0.1, p))

    def turn_days(self, d):
        """Days to make a vacated unit ready."""
        r = self.rng
        if self.slug == "cedar-commons" and d >= date(2026, 3, 1):
            ramp = min(1.0, (d - date(2026, 3, 1)).days / 21)
            if r.random() < 0.85 * ramp:
                return r.randint(50, 75)  # stuck waiting on a vendor, but not for ever
            return lognormal_days(r, self.turn + 10 * ramp, 0.5)
        return lognormal_days(r, self.turn, 0.32)

    def renewal_increase(self, end_on):
        if self.slug == "willow-creek-flats" and end_on >= date(2026, 1, 1):
            return self.rng.uniform(8.0, 10.0)
        return max(1.0, self.rng.gauss(self.inc, 1.0))

    def renewal_odds(self, end_on, inc):
        p = self.renew - 0.03 * (inc - 4.0)
        p += {5: -0.03, 6: -0.03, 7: -0.03, 8: -0.03, 11: 0.03, 12: 0.03, 1: 0.03, 2: 0.03}.get(end_on.month, 0)
        if self.slug == "willow-creek-flats":
            p += 0.03
            if end_on >= date(2026, 1, 1):
                p -= 0.06  # residents push back on 8 to 10% increases
        if self.slug == "cedar-commons" and end_on >= date(2026, 3, 1):
            p -= 0.12  # slow repairs push residents out
        return min(0.9, max(0.2, p))

    def concession(self, signed_on, rent):
        """Concession dollars on a new lease."""
        r = self.rng
        if self.slug == "summit-view" and signed_on >= date(2026, 4, 1):
            return round(rent * r.uniform(0.92, 1.0))
        odds = self.concession_odds * (1.8 if signed_on.month in (12, 1, 2) else 0.7 if signed_on.month in (5, 6, 7) else 1.0)
        if r.random() < odds:
            return round(rent * r.uniform(0.2, 0.7))
        return 0

    def market_index(self, d):
        season = 1 + 0.012 * math.sin(2 * math.pi * (d.month - 3) / 12)
        return (1 + self.growth) ** years_since_2024(d) * season

    def market_rent(self, unit_type, d, premium):
        return round(BASE_1BR * self.rent_scale * TYPE_RENT[unit_type] * self.market_index(d) * premium)

    def gap_mean(self, d):
        return self.gap * SEASON_GAP[d.month] * self.gap_multiplier(d)


def pick_term(r):
    x = r.random()
    return 12 if x < 0.72 else 15 if x < 0.85 else 9 if x < 0.93 else 6


def lognormal_days(r, mean, spread):
    mu = math.log(mean) - spread * spread / 2
    return max(2, round(r.lognormvariate(mu, spread)))


def simulate_property(prop, unit_start, lease_start, wo_start):
    """Return rows for one community. ids start at the given offsets."""
    r = prop.rng
    mix = (0.08, 0.62, 0.27, 0.03) if prop.slug == "summit-view" else MIX[prop.cls]
    types = []
    for t, share in zip(UNIT_TYPES, mix):
        types += [t] * round(prop.units * share)
    while len(types) < prop.units:
        types.append("2BR")
    types = types[:prop.units]
    r.shuffle(types)

    models = set(r.sample(range(prop.units), 1 if prop.units < 150 else 2))
    units, leases, make_ready = [], [], []
    segments = {}  # unit_id -> list of (start, status, in_place_rent), sorted by start
    unit_meta = {}
    lease_id = lease_start

    for i in range(prop.units):
        unit_id = unit_start + i
        building, rest = divmod(i, 30)
        number = f"{chr(65 + building)}{rest // 10 + 1}{rest % 10 + 1:02d}"
        sqft = round(TYPE_SQFT[types[i]] * r.uniform(0.9, 1.12) * {"A": 1.05, "B": 1.0, "C": 0.95}[prop.cls] / 5) * 5
        units.append((unit_id, prop.slug, number, types[i], sqft, i in models))
        unit_meta[unit_id] = (types[i], r.uniform(0.96, 1.05))

    def lease_row(unit_id, start, term, rent, ltype, prev, signed, notice, inc, concession):
        nonlocal lease_id
        lease_id += 1
        end = add_months(start, term) - timedelta(days=1)
        row = [lease_id, unit_id, prop.slug, start, end, rent, concession, ltype, prev, signed,
               start if ltype == "new" else None, notice, None, inc, term]
        leases.append(row)
        return row

    def gap_sign(day_from, speed=1.0):
        """Day a lease is signed. Daily leasing speed follows the season; the wait is steadier than a coin flip.
        speed below 1 means a shorter wait (a unit that is about to be vacated and is already being shown)."""
        need = r.gammavariate(3, 1 / 3)  # mean 1
        used = 0.0
        d = day_from
        while d <= HORIZON:
            used += 1.0 / (prop.gap_mean(d) * speed)
            if used >= need:
                return d
            d += timedelta(days=1)
        return None

    def vacancy(unit_id, vacated, renovate, pre_signed=None):
        """Run a vacancy from the vacated day. pre_signed is the day the next lease was signed, when that
        happened before the move-out. Returns the new lease row or None."""
        utype, premium = unit_meta[unit_id]
        seg = segments[unit_id]
        cursor = vacated
        if renovate:
            down_days = r.randint(45, 140)
            seg.append((cursor, "down", None))
            cursor = cursor + timedelta(days=down_days)
            ready = cursor
        else:
            days = prop.turn_days(vacated)
            ready = vacated + timedelta(days=days)
            if vacated <= HORIZON:
                make_ready.append([unit_id, prop.slug, vacated, ready if ready <= HORIZON else None])
            seg.append((cursor, "vacant_not_ready", None))
        if pre_signed is not None:
            signed = pre_signed
        else:
            if ready > HORIZON:
                return None
            pre = r.randint(0, 14) if r.random() < 0.5 else 0
            signed = gap_sign(max(vacated, ready - timedelta(days=pre)))
            if signed is None:
                seg.append((ready, "vacant_ready", None))
                return None
        if pre_signed is not None:
            move_in = ready + timedelta(days=r.randint(0, PRELEASE_MOVE_IN_DAYS))  # the new resident picks a date
        else:
            move_in = max(ready, signed + timedelta(days=r.randint(3, 14)))
        if signed > ready:
            seg.append((ready, "vacant_ready", None))
        seg.append((max(signed, vacated), "vacant_leased", None))
        rent = round(prop.market_rent(utype, signed, premium) * r.uniform(0.985, 1.015) / 5) * 5
        concession = prop.concession(signed, rent)
        return lease_row(unit_id, move_in, pick_term(r), rent, "new", None, signed, None, None, concession)

    def run_lease(unit_id, lease):
        """Follow a lease through renewals until the horizon."""
        utype, premium = unit_meta[unit_id]
        seg = segments[unit_id]
        while True:
            start, end, rent = lease[3], lease[4], lease[5]
            if start > HORIZON:
                return
            seg.append((start, "occupied", rent))
            inc = prop.renewal_increase(end)
            renews = r.random() < prop.renewal_odds(end, inc)
            if renews:
                signed = end - timedelta(days=r.randint(30, 75))
                if signed > HORIZON:
                    return
                new_rent = round(rent * (1 + inc / 100) / 5) * 5
                lease[12] = None
                nxt = lease_row(unit_id, end + timedelta(days=1), pick_term(r), new_rent, "renewal",
                                lease[0], signed, None, round((new_rent / rent - 1) * 100, 2), 0)
                lease = nxt
                continue
            notice = end - timedelta(days=r.randint(30, 60))
            renovate = r.random() < prop.reno
            pre_signed = None
            if notice <= HORIZON:  # later notices are not known yet
                lease[11] = notice
                lease[12] = end  # move-out day
                shown_from = max(notice, start)
                if notice >= start:
                    seg.append((notice, "occupied_notice", rent))
                if not renovate and r.random() < prop.prelease_share(notice):
                    got = gap_sign(shown_from, PRELEASE_SPEED)
                    if got is not None and got < end:
                        pre_signed = got
                        seg.append((got, "occupied_notice_leased", rent))
            if end > HORIZON:
                if pre_signed is not None:
                    vacancy(unit_id, end, False, pre_signed)  # a lease signed now that starts after the data ends
                return
            nxt = vacancy(unit_id, end, renovate, pre_signed)
            if nxt is None:
                return
            lease = nxt

    # --- starting position on 2025-01-01 ---
    occ0 = {"metro-north": 0.955, "lakeshore": 0.945, "southgate": 0.93}[prop.region] + 0.01 * prop.q
    for i in range(prop.units):
        unit_id = unit_start + i
        segments[unit_id] = []
        if i in models:
            segments[unit_id].append((SIM_START, "model", None))
            continue
        utype, premium = unit_meta[unit_id]
        if r.random() < 0.007:
            segments[unit_id].append((SIM_START, "down", None))
            back = SIM_START + timedelta(days=r.randint(30, 260))
            nxt = None
            ready = back
            if ready <= HORIZON:
                signed = gap_sign(ready)
                if signed is not None:
                    segments[unit_id].append((ready, "vacant_ready", None))
                    segments[unit_id].append((signed, "vacant_leased", None))
                    move_in = signed + timedelta(days=r.randint(3, 14))
                    rent = round(prop.market_rent(utype, signed, premium) / 5) * 5
                    nxt = lease_row(unit_id, move_in, pick_term(r), rent, "new", None, signed, None, None, 0)
                else:
                    segments[unit_id].append((ready, "vacant_ready", None))
            if nxt:
                run_lease(unit_id, nxt)
            continue
        if r.random() < occ0:
            term = pick_term(r)
            age = r.randint(1, int(term * 30.4) - 3)
            start = SIM_START - timedelta(days=age)
            rent = round(prop.market_rent(utype, start, premium) * r.uniform(0.98, 1.02) / 5) * 5
            lease = lease_row(unit_id, start, term, rent, "new", None, start - timedelta(days=10), None, None, 0)
            run_lease(unit_id, lease)
        else:
            vacated = SIM_START - timedelta(days=r.randint(1, 30))
            nxt = vacancy(unit_id, vacated, r.random() < prop.reno)
            if nxt:
                run_lease(unit_id, nxt)

    # --- unit status at each month end ---
    unit_months = []
    for unit_id, seg in segments.items():
        seg.sort(key=lambda s: s[0])
        starts = [s[0] for s in seg]
        utype, premium = unit_meta[unit_id]
        for d in MONTH_ENDS:
            idx = bisect_right(starts, d) - 1
            status, rent = (seg[idx][1], seg[idx][2]) if idx >= 0 else ("vacant_ready", None)
            unit_months.append([unit_id, d, prop.slug, status,
                                prop.market_rent(utype, d, premium), rent])

    # --- ledger ---
    ledger = build_ledger(prop, leases, lease_start)

    # --- service requests ---
    orders = []
    occupied_by_month = {}
    for row in unit_months:
        if row[3] in ("occupied", "occupied_notice", "occupied_notice_leased"):
            occupied_by_month[row[1]] = occupied_by_month.get(row[1], 0) + 1
    wo = wo_start
    for d in MONTH_ENDS:
        season = 1 + 0.22 * (d.month in (6, 7, 8, 12, 1, 2))
        mean = occupied_by_month.get(d, 0) * prop.wo_rate * season
        for _ in range(max(0, round(r.gauss(mean, math.sqrt(mean))))):
            wo += 1
            opened = date(d.year, d.month, r.randint(1, d.day))
            x, acc = r.random(), 0
            for name, share, days in WO_CATEGORIES:
                acc += share
                if x <= acc:
                    break
            slow = 1.0
            if prop.slug == "cedar-commons" and opened >= date(2026, 3, 1):
                slow = 1.6  # vendor shortage hits service requests too
            took = int(r.expovariate(1.0 / max(0.3, days * prop.wo_days * slow)))
            done = opened + timedelta(days=took)
            orders.append([wo, prop.slug, name, opened, done if done <= HORIZON else None])
    for mr in make_ready:  # each vacancy also has a make-ready order
        wo += 1
        orders.append([wo, prop.slug, "make_ready", mr[2], mr[3]])
    return units, leases, unit_months, ledger, make_ready, orders


HARBOR_ONSET = {(2026, 2): 0.009, (2026, 3): 0.009, (2026, 4): 0.004, (2026, 5): 0.002, (2026, 6): 0.001}
WARM_UP = [month_end(2024, m) for m in range(7, 13)]  # months run before the data starts, so balances are realistic in Jan 2025


def build_ledger(prop, leases, lease_start):
    """Monthly charges, payments and aged balances for each lease."""
    r = random.Random(f"{SEED}:{prop.slug}:{SALTS.get(prop.slug, 0)}:ledger")
    successors = {row[8] for row in leases if row[8] is not None}
    closing = {}  # lease_id -> balances at its last month; a renewal inherits them
    out = []
    for row in leases:
        lid, start, end, rent, concession, prev = row[0], row[3], row[4], row[5], row[6], row[8]
        renewed = lid in successors
        x = r.random()
        if x < 0.93:
            pay, catch = 0.994, 0.96  # pays on time, clears any backlog
        elif x < 0.9995:
            pay, catch = 0.87, 0.88  # sometimes late
        else:
            pay, catch = 0.30, 0.15  # chronic
        miss = 1 - pay
        distress = False
        buckets = list(closing.get(prev, [0.0] * 4))
        first = prev is None
        gone = 0
        for d in WARM_UP + MONTH_ENDS:
            if d < start:
                continue
            occupying = d <= end if renewed else d < end
            if not occupying:
                if renewed:
                    break
                gone += 1
                if sum(buckets) <= 0.5 or gone > 6:
                    break
            buckets = [0.0, buckets[0], buckets[1], buckets[2] + buckets[3]]  # age the balances
            charged = collected = 0.0
            former = not occupying
            if occupying:
                charged = float(rent)
                if first:
                    charged = max(0.0, rent - concession)
                    first = False
                if prop.slug == "harbor-point" and not distress and r.random() < HARBOR_ONSET.get((d.year, d.month), 0):
                    distress = True  # this resident stops paying
                if distress:
                    p_now, p_catch = 0.07, 0.03
                else:
                    p_now, p_catch = 1 - miss * prop.late, catch
                    if prop.slug == "harbor-point" and d >= date(2026, 2, 1):
                        p_now -= 0.002 * ((d.year - 2026) * 12 + d.month - 1)
                collected = charged if r.random() < p_now else 0.0
                buckets[0] = charged - collected
                if sum(buckets[1:]) > 0 and r.random() < p_catch:
                    buckets[1] = buckets[2] = buckets[3] = 0.0
                elif buckets[3] > 1.2 * rent and not distress and r.random() < 0.6:
                    buckets[3] = 0.0  # old debt written off or settled
            elif r.random() < 0.06:
                buckets = [0.0] * 4  # a former resident pays up
            closing[lid] = list(buckets)
            if d >= MONTH_ENDS[0]:
                out.append([lid, d, prop.slug, round(charged, 2), round(collected, 2)]
                           + [round(b, 2) for b in buckets] + [former])
    return out


def generate():
    """Build every table as a list of rows."""
    tables = {name: [] for name in TABLES}
    tables["dim_region"] = [list(r) for r in REGIONS]
    tables["dim_month"] = [[d] for d in MONTH_ENDS]
    unit_id, lease_id, wo_id = 0, 0, 0
    for row in PROPERTIES:
        prop = Property(row)
        units, leases, unit_months, ledger, make_ready, orders = simulate_property(
            prop, unit_id + 1, lease_id, wo_id)
        unit_id += len(units)
        lease_id += len(leases)
        wo_id += len(orders)
        tables["dim_property"].append([prop.slug, prop.name, prop.region, prop.cls, prop.year,
                                       prop.units, prop.city])
        tables["dim_unit"] += units
        tables["fact_lease"] += leases
        tables["fact_unit_month"] += unit_months
        tables["fact_ledger_month"] += ledger
        tables["fact_make_ready"] += make_ready
        tables["fact_work_order"] += orders
    return tables


def fingerprint(tables):
    """Short hash of all rows; identifies this exact dataset."""
    h = sha256()
    for name in TABLES:
        h.update(name.encode())
        for row in tables[name]:
            h.update(repr(row).encode())
    return h.hexdigest()[:16]
