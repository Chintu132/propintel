"""Server-side check that the numbers in an answer come from the evidence it cites.

The check is deterministic and does not call a model. It pulls each number out of the answer text
and looks for a supporting value in the cited tool results, after display rounding (percent, points
and days to 1 decimal, dollars to whole dollars or cents, counts exactly).

What a number must match
* A level ("8.8%", "$1,543", "12.3 days", "18 units") must be a value in the results. A value from
  an earlier month (previous_value, the "from" side, older rows of a trend) only counts when the
  sentence signals the earlier period ("last month", "was", "from", "since", or names a month).
* "points" / "pts" only match a change (the change field, a result's own "went 2.4 points" sentence)
  or the difference of a related pair. Never a plain level.
* A difference is only accepted for related pairs: a row's from/to, previous_value/value or
  value/portfolio_value; the same community and metric in consecutive months (or first and last
  month) of a trend; the same metric for two groups compared side by side (adjacent ranks, first
  and last, against the portfolio, or any pair when six or fewer groups are shown). Arbitrary pairs
  of columns are not tried.
* Whole-number percentages are accepted only when the value rounds to that whole number and the
  sentence hedges ("about", "roughly", "around", "nearly", "~"). Otherwise 12.34 days is not "12".
* Row counts, request limits ("top 3"), day windows ("next 60 days") and month counts ("6 months")
  must match what the results show. A count of units can come from the catalog ("312 units").

Entity binding (when it can be done simply)
When a sentence names a community or region that appears in the evidence, the number must come from
that entity's row (nearest name before the number, or the nearest after it), from the latest month
unless the sentence signals another. When the sentence also names a metric (occupancy, delinquency,
turn time, units on notice, ...) the value must be that metric's. A sentence that names no known
entity, or only entities the evidence has no rows for, falls back to the presence check above.

What it does not guarantee
It does not understand sentences. A number that happens to equal another value of the right unit
for the same entity and metric passes even if the sentence means something else. Words are never
checked ("rose" versus "fell", "highest" versus "lowest"), nor are numbers in other languages or
spelled out ("three"). With no named entity, a number only has to exist somewhere in the cited
results with the right unit. Years, dates, ordinals, list markers, 1BR/2BR and aging-bucket labels
are not treated as claims.
"""
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
import re

from app.analytics import BY_ID

MONTHS = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|"
          r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)")

_IGNORED = [
    re.compile(r"\]\([^)]*\)"),                                           # link targets
    re.compile(r"\b\d{4}-\d{2}(?:-\d{2})?\b"),                            # 2026-06, 2026-06-30
    re.compile(rf"\b{MONTHS}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+\d{{4}})?\b"),  # June 30, June 30, 2026
    re.compile(rf"\b{MONTHS}\.?,?\s+\d{{4}}\b"),                          # June 2026
    re.compile(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b"),                      # 6/30, 6/30/2026
    re.compile(r"\b\d+(?:st|nd|rd|th)\b", re.I),                          # ordinals
    re.compile(r"(?<![\w.])\d(?=BR\b)", re.I),                            # 1BR, 2BR
    re.compile(r"(?<![\w.])(?:0-30|31-60|61-90|90\+|60\+)(?!\w)"),        # aging bucket labels
    re.compile(r"(?m)^\s*\d{1,2}[.)](?=\s)"),                             # numbered list markers
    re.compile(r"\bQ[1-4]\b"),
]
_YEAR = re.compile(r"(?<![\w.,$])(?:19|20)\d{2}(?![\w]|,\d|\.\d|%)(?!\s+(?:units|leases|days|properties|residents))")
_NUMBER = re.compile(
    r"(?<![\w.])(?P<dollar>\$)?(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?![\d])"
    r"(?P<tail>\s?(?:%|percent(?:age)?\b(?:\s+points?\b)?|pts?\b|points?\b|days?\b|months?\b|[kKmM]\b))?")
_LIMIT_WORDS = re.compile(r"\b(?:top|bottom|worst|best|highest|lowest|first|last|next)\s+(\d+)\b", re.I)
_SCALES = {"k": Decimal(1000), "m": Decimal(1_000_000)}
_HEDGE = re.compile(r"(?:\babout|\baround|\broughly|\bapproximately|\bapprox\.?|\bnearly|\balmost|~)\s*(?:\w+\s+){0,2}$", re.I)
_NEXT_WORD = re.compile(r"\s*([A-Za-z]+)")


@dataclass(frozen=True)
class Claim:
    text: str
    value: Decimal
    decimals: int
    unit: str | None  # pct, points, usd, days, months, or None for a plain number
    scale: Decimal = Decimal(1)
    limit_word: bool = False
    start: int = 0
    next_word: str = ""
    hedged: bool = False


def _blank(text, pattern):
    return pattern.sub(lambda m: " " * len(m.group(0)), text)


def extract_claims(text):
    """Every number in the text that needs to be backed by evidence."""
    cleaned = text.replace("−", "-")
    for pattern in _IGNORED:
        cleaned = _blank(cleaned, pattern)
    cleaned = _blank(cleaned, _YEAR)
    limit_starts = {m.start(1) for m in _LIMIT_WORDS.finditer(cleaned)}
    claims = []
    for m in _NUMBER.finditer(cleaned):
        raw = m.group("num")
        value = Decimal(raw.replace(",", ""))
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        tail = (m.group("tail") or "").strip().lower()
        unit, scale = None, Decimal(1)
        if tail.startswith("%") or tail.startswith("percent"):
            unit = "points" if "point" in tail else "pct"
        elif tail.startswith(("point", "pt")):
            unit = "points"
        elif tail.startswith("day"):
            unit = "days"
        elif tail.startswith("month"):
            unit = "months"
        elif tail in _SCALES:
            scale = _SCALES[tail]
        if m.group("dollar"):
            unit = "usd"
        shown = (m.group("dollar") or "") + raw + (m.group("tail") or "")
        before = cleaned[max(0, m.start() - 30):m.start()]
        following = _NEXT_WORD.match(cleaned, m.end())
        claims.append(Claim(shown.strip(), value, decimals, unit, scale, m.start("num") in limit_starts,
                            m.start(), following.group(1).lower() if following else "",
                            bool(_HEDGE.search(before))))
    return claims




# ------------------------------------------------------------------ pool of numbers in the evidence

@dataclass(frozen=True)
class Entry:
    value: Decimal
    unit: str | None          # pct, usd, days, count or None
    column: str | None        # metric id or field name
    entity: object = None     # slug, frozenset of slugs (pairs), "combined", or None
    month: str | None = None
    kind: str = "level"       # level, prior, change, pair, text, catalog
    other: Decimal | None = None   # second value of a pair (value is |other - first|)
    first: Decimal | None = None
    points: bool = False      # text entry that was written as "points"


_SKIP_KEYS = {"evidence_id", "dataset", "metric_definitions", "args", "function"}
_ENTITY_KEYS = ("group_id", "property_id")
_UNIT_NAMES = {"pct", "usd", "count", "days"}
_FULL_PAIRS = 6


def _decimal(value):
    return Decimal(str(value))


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")


def _unit_from_name(key):
    """Unit for a result field that is not a registry metric (for example avg_rent or days_waiting)."""
    if "pct" in key:
        return "pct"
    if "rent" in key or "balance" in key or "usd" in key or "concession" in key:
        return "usd"
    if "days" in key:
        return "days"
    return None


def _month_span(first, last):
    try:
        (y1, m1), (y2, m2) = (int(x) for x in first.split("-")), (int(x) for x in last.split("-"))
        return abs((y2 - y1) * 12 + m2 - m1) + 1
    except (ValueError, AttributeError):
        return None


def _entity_of(node, ctx):
    """The entity a dict describes, from its own id or label fields."""
    for key in _ENTITY_KEYS:
        if isinstance(node.get(key), str):
            return slug(node[key])
    if isinstance(node.get("id"), str) and "region_id" in node:
        return slug(node["id"])
    label = node.get("scope") if isinstance(node.get("scope"), str) else node.get("group_name") or node.get("property_name")
    if isinstance(label, str):
        return "combined" if " + " in label else slug(label)
    return ctx["entity"]


class _Collector:
    def __init__(self, latest):
        self.entries = []
        self.latest = latest
        self.names = {}

    def name(self, label):
        if isinstance(label, str) and label and " + " not in label:
            self.names[label.lower()] = slug(label)

    def add(self, value, unit, column, entity, month, kind, **extra):
        if month is not None and self.latest and month != self.latest and kind == "level":
            kind = "prior"
        self.entries.append(Entry(abs(_decimal(value)), unit, column, entity, month, kind, **extra))

    def walk(self, node, ctx):
        if isinstance(node, list):
            for item in node:
                self.walk(item, ctx)
            return
        if isinstance(node, str):
            if len(node.split()) >= 4:
                self._sentence(node, ctx)
            return
        if not isinstance(node, dict):
            return
        ctx = dict(ctx)
        ctx["entity"] = _entity_of(node, ctx)
        for key in ("group_name", "property_name", "scope", "name"):
            self.name(node.get(key))
        if isinstance(node.get("month"), str):
            ctx["month"] = node["month"]
        if node.get("metric") in BY_ID:
            ctx["column"], ctx["unit"] = node["metric"], BY_ID[node["metric"]].unit
        if node.get("unit") in _UNIT_NAMES:
            ctx["unit"] = node["unit"]
        number = lambda k: node.get(k) if isinstance(node.get(k), (int, float)) and not isinstance(node.get(k), bool) else None
        ent, col, unit, month = ctx["entity"], ctx["column"], ctx["unit"], ctx["month"]
        for key, value in node.items():
            if key in _SKIP_KEYS or key in _ENTITY_KEYS:
                continue
            if key == "portfolio" and isinstance(value, dict):
                self.walk(value, {**ctx, "entity": "portfolio"})
            elif isinstance(value, bool) or value is None:
                continue
            elif isinstance(value, (dict, list, str)):
                self.walk(value, ctx)
            elif key in BY_ID:
                self.add(value, BY_ID[key].unit, key, ent, month, "level")
            elif key in ("value", "to"):
                self.add(value, unit, col or key, ent, month, "level")
            elif key in ("previous_value", "from"):
                self.add(value, unit, col or key, ent, month, "prior")
            elif key == "change":
                self.add(value, unit, col or key, ent, month, "change")
            elif key == "portfolio_value":
                self.add(value, unit, col or key, "portfolio", month, "level")
            else:
                self.add(value, _unit_from_name(key), key, ent, month, "level")
        # related pairs inside one row
        for a_key, b_key in (("from", "to"), ("previous_value", "value")):
            a, b = number(a_key), number(b_key)
            if a is not None and b is not None and unit:
                self._pair(a, b, unit, col, ent, month)
        if number("value") is not None and number("portfolio_value") is not None and unit:
            self._pair(node["value"], node["portfolio_value"], unit, col, frozenset({ent, "portfolio"}), month)

    def _pair(self, a, b, unit, column, entity, month=None):
        a, b = _decimal(a), _decimal(b)
        self.entries.append(Entry(abs(b - a), unit, column, entity, month, "pair", other=b, first=a))

    def _sentence(self, text, ctx):
        ents = _find_entities(text, self.names)
        entity = ctx["entity"] if ctx["entity"] else (ents[0][1] if len({e for _, e in ents}) == 1 else None)
        for claim in extract_claims(text):
            unit = "pct" if claim.unit in ("pct", "points") else claim.unit
            self.entries.append(Entry(claim.value * claim.scale, unit, None, entity, None, "text",
                                      points=claim.unit == "points"))


def _latest_month(payload):
    months = []

    def scan(node):
        if isinstance(node, dict):
            if isinstance(node.get("month"), str) and re.fullmatch(r"\d{4}-\d{2}", node["month"]):
                months.append(node["month"])
            for key, value in node.items():
                if key != "args":
                    scan(value)
        elif isinstance(node, list):
            for item in node:
                scan(item)

    scan(payload)
    return max(months) if months else None


def _series_pairs(entries):
    """Pairs for the same entity and metric across the months of a series: consecutive and first to last."""
    groups = {}
    for e in entries:
        if e.month and e.kind in ("level", "prior") and e.column in BY_ID:
            groups.setdefault((e.entity, e.column), {})[e.month] = e
    out = []
    for (entity, column), by_month in groups.items():
        ordered = [by_month[m] for m in sorted(by_month)]
        wanted = list(zip(ordered, ordered[1:]))
        if len(ordered) > 2:
            wanted.append((ordered[0], ordered[-1]))
        for a, b in wanted:
            out.append(Entry(abs(b.value - a.value), a.unit, column, entity, None, "pair", other=b.value, first=a.value))
    return out


def _group_pairs(entries):
    """Pairs for one metric across different groups shown side by side in the same month."""
    groups = {}
    for e in entries:
        if e.kind == "level" and e.entity not in (None, "combined") and e.column in BY_ID or (
                e.kind == "level" and e.entity == "portfolio" and e.column):
            groups.setdefault((e.column, e.month), []).append(e)
    out = []
    for (column, month), items in groups.items():
        items = [i for n, i in enumerate(items) if all(i.entity != j.entity for j in items[:n])]
        if len(items) < 2:
            continue
        if len(items) <= _FULL_PAIRS:
            wanted = [(a, b) for n, a in enumerate(items) for b in items[n + 1:]]
        else:
            wanted = list(zip(items, items[1:])) + [(items[0], items[-1])]
            wanted += [(i, p) for p in items if p.entity == "portfolio" for i in items if i is not p]
        for a, b in wanted:
            if a.entity == b.entity:
                continue
            out.append(Entry(abs(b.value - a.value), a.unit, column, frozenset({a.entity, b.entity}), month,
                             "pair", other=b.value, first=a.value))
    return out


@dataclass
class Pool:
    entries: list
    counts: dict
    names: dict          # lowercase name -> entity slug
    entities: set        # entities that have data in the evidence


def build_pool(payloads, catalog=None):
    """Numbers (with unit, column, entity, month and kind) from the cited tool results, plus implied counts."""
    entries, counts, names = [], {"plain": set(), "days": set(), "months": set()}, {"portfolio": "portfolio"}
    for payload in payloads:
        args = payload.get("args") or {}
        collector = _Collector(_latest_month(payload))
        root_entity, root_column, root_unit = None, None, None
        scope = args.get("scope") if isinstance(args.get("scope"), dict) else None
        if scope:
            if scope.get("level") == "portfolio":
                root_entity = "portfolio"
            elif len(scope.get("ids") or []) == 1:
                root_entity = slug(scope["ids"][0])
        if args.get("property_id"):
            root_entity = slug(args["property_id"])
        if payload.get("function") == "rank" and args.get("metric_id") in BY_ID:
            root_column, root_unit = args["metric_id"], BY_ID[args["metric_id"]].unit
        body = {k: v for k, v in payload.items() if k != "args"}
        collector.walk(body, {"entity": root_entity, "column": root_column, "unit": root_unit,
                              "month": args.get("month") if payload.get("function") == "rank" else None})
        found = collector.entries
        found += _series_pairs(found) + _group_pairs(found)
        entries.extend(found)
        names.update(collector.names)
        rows = payload.get("rows") or []
        counts["plain"].add(len(rows))
        if isinstance(payload.get("total_groups"), int):
            counts["plain"].add(payload["total_groups"])
        if isinstance(args.get("limit"), int):
            counts["plain"].add(args["limit"])
        if isinstance(args.get("days"), int):
            counts["days"].add(args["days"])
        span = _month_span(args.get("start"), args.get("end")) if args.get("start") else None
        span = span or (_month_span(args.get("from_month"), args.get("to_month")) if args.get("from_month") else None)
        if span:
            counts["months"].add(span)
        if isinstance(args.get("months"), list):
            counts["months"].add(len(args["months"]))
        months = {r.get("month") for r in rows if isinstance(r, dict) and r.get("month")}
        if months:
            counts["months"].add(len(months))
        for row in rows:  # "renewed over 3 months" in the arithmetic of a recommended action
            if isinstance(row, dict) and isinstance(row.get("arithmetic"), str):
                counts["months"].update(int(n) for n in re.findall(r"\b(\d{1,2}) months?\b", row["arithmetic"]))
        if re.search(r"delinq|balance|aging|expir", repr(body)):
            counts["days"].update({30, 60, 90})
    entities = {e.entity for e in entries if isinstance(e.entity, str) and e.entity != "combined"}
    entities |= {x for e in entries if isinstance(e.entity, frozenset) for x in e.entity}
    if catalog:
        for p in catalog.get("rows", []):
            names[p["name"].lower()] = slug(p["id"])
            entries.append(Entry(Decimal(p["units"]), "count", "units", slug(p["id"]), None, "catalog"))
        for r in catalog.get("regions", []):
            names[r["name"].lower()] = slug(r["id"])
            entries.append(Entry(Decimal(r["units"]), "count", "units", slug(r["id"]), None, "catalog"))
        entries.append(Entry(Decimal(sum(r["units"] for r in catalog.get("regions", []))), "count", "units",
                             "portfolio", None, "catalog"))
    return Pool(entries, counts, names, entities)


# ------------------------------------------------------------------ sentences

_METRIC_WORDS = [
    (r"occupan", ["occupancy_pct", "occupied_units"]),
    (r"\bleased\b", ["leased_pct"]),
    (r"delinquen|past due|arrears", ["delinquency_pct", "delinquency_60_plus_pct", "delinquent_balance", "balance_90_plus"]),
    (r"collection|collected", ["collections_pct"]),
    (r"turn time|turn days|turnaround|\bturns?\b", ["avg_turn_days"]),
    (r"renewal increase|rent increase", ["avg_renewal_increase_pct"]),
    (r"renewal|renew", ["renewal_conversion_pct", "avg_renewal_increase_pct"]),
    (r"concession", ["concessions_total", "concession_rate_pct"]),
    (r"effective rent", ["avg_new_effective_rent"]),
    (r"market rent", ["avg_market_rent"]),
    (r"in-place rent|in place rent", ["avg_in_place_rent"]),
    (r"move-ins?|move ins?", ["move_ins"]),
    (r"move-outs?|move outs?", ["move_outs"]),
    (r"\bnotice\b", ["notice_units"]),
    (r"not[- ]ready|backlog|make-ready", ["vacant_not_ready_units"]),
    (r"vacant[- ]ready", ["vacant_ready_units"]),
    (r"\bvacan", ["vacant_ready_units", "vacant_not_ready_units"]),
    (r"expir", ["expirations"]),
    (r"service request|work order", ["work_orders_opened", "avg_wo_days"]),
    (r"new leases", ["new_leases"]),
]
_METRIC_WORDS = [(re.compile(p, re.I), ids) for p, ids in _METRIC_WORDS]
_CUE = re.compile(r"\b(?:last month|previous|previously|prior|before|earlier|was|were|from|since|ago|had|compared|"
                  r"versus|vs|started|began|then)\b", re.I)
_SENTENCE = re.compile(r"(?:[^\n.!?]|[.!?](?!\s|$))+")
_ISO_MONTH = re.compile(r"\b(\d{4}-\d{2})\b")
_MONTH_NAME = re.compile(rf"\b({MONTHS})\b\.?(?:,?\s+(\d{{4}}))?", re.I)
_MONTH_NUMBERS = {name: n for n, name in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _find_entities(text, names):
    """(position, slug) for each known community or region named in the text, longest names first."""
    taken, found = [], []
    for name in sorted(names, key=len, reverse=True):
        for m in re.finditer(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", text, re.I):
            if all(m.end() <= s or m.start() >= e for s, e in taken):
                taken.append((m.start(), m.end()))
                found.append((m.start(), names[name]))
    return sorted(found)


def _months_named(text):
    labels, numbers = set(), set()
    for m in _ISO_MONTH.finditer(text):
        labels.add(m.group(1))
    for m in _MONTH_NAME.finditer(text):
        number = _MONTH_NUMBERS[m.group(1).lower()[:3]]
        if m.group(2):
            labels.add(f"{m.group(2)}-{number:02d}")
        else:
            numbers.add(number)
    return labels, numbers


@dataclass
class Sentence:
    text: str
    entities: list   # (position, slug)
    metrics: set
    labels: set
    numbers: set
    cue: bool


def _sentences(text, pool):
    out = []
    for m in _SENTENCE.finditer(text):
        piece = m.group(0)
        metrics = set()
        for pattern, ids in _METRIC_WORDS:
            if pattern.search(piece):
                metrics.update(ids)
        labels, numbers = _months_named(piece)
        out.append((m.start(), m.end(), Sentence(piece, [(m.start() + p, e) for p, e in _find_entities(piece, pool.names)
                                                          if e in pool.entities], metrics, labels, numbers,
                                                 bool(_CUE.search(piece)) or bool(labels or numbers))))
    return out


def _bound(claim, sentence):
    """Entities the claim may belong to: the nearest named one before it and the nearest after it."""
    before = [e for p, e in sentence.entities if p < claim.start]
    after = [e for p, e in sentence.entities if p >= claim.start]
    return ({before[-1]} if before else set()) | ({after[0]} if after else set())


# ------------------------------------------------------------------ matching

def _q(value, places):
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


_COMPAT = {"pct": {"pct"}, "points": {"pct"}, "usd": {"usd"}, "days": {"days"}}


def _shows(value, claim, entry_unit, hedged=False):
    """Does `value`, displayed the way the claim writes it, equal the claim?"""
    value = value / claim.scale
    c, d = claim.value, claim.decimals
    strict = claim.unit in ("pct", "points", "days") or (claim.unit is None and entry_unit in ("pct", "days"))
    if d == 0:
        if strict and hedged:
            return _q(value, 0) == c
        return _q(value, 1) == c if strict else _q(value, 0) == c
    if d == 1:
        return _q(value, 1) == c
    return _q(value, d) == c and _q(value, d) == value


def _entry_matches(entry, claim):
    if entry.kind == "pair":
        d = claim.decimals
        if _shows(entry.value, claim, entry.unit, claim.hedged):
            return True
        return d >= 1 and _shows(abs(_q(entry.other, d) - _q(entry.first, d)), claim, entry.unit)
    return _shows(entry.value, claim, entry.unit, claim.hedged)


def _usable(entry, claim, sentence, bound, metrics_known):
    if claim.unit in _COMPAT:
        if entry.unit not in _COMPAT[claim.unit]:
            return False
    if claim.unit == "points":
        if entry.kind == "text":
            if not entry.points:
                return False
        elif entry.kind not in ("change", "pair"):
            return False
    if claim.unit is None and entry.kind == "pair" and entry.unit not in ("count", "usd", "days"):
        return False  # a bare number is a count or an amount, not a percentage difference
    if entry.kind == "catalog":
        return claim.next_word in ("unit", "units") and (not bound or entry.entity in bound)
    if entry.kind == "prior" and not sentence.cue:
        return False
    if entry.month and entry.kind in ("level", "prior") and (sentence.labels or sentence.numbers):
        if entry.month not in sentence.labels and int(entry.month[5:7]) not in sentence.numbers:
            return False
    if bound and entry.kind != "text":
        members = entry.entity if isinstance(entry.entity, frozenset) else {entry.entity}
        if not members & bound:
            return False
    elif bound and entry.kind == "text" and entry.entity not in (None,) and entry.entity not in bound:
        return False
    if sentence.metrics and entry.column in BY_ID and entry.column not in sentence.metrics and entry.kind != "text":
        return False
    return True


def _matches(claim, sentence, pool):
    whole = claim.decimals == 0 and claim.scale == 1
    if whole and claim.unit == "months":
        return claim.value in pool.counts["months"]
    if whole and claim.unit == "days" and claim.value in pool.counts["days"]:
        return True
    if whole and claim.unit is None and claim.value in pool.counts["plain"]:
        return True
    if claim.unit == "months":
        return False
    bound = _bound(claim, sentence)
    return any(_usable(e, claim, sentence, bound, True) and _entry_matches(e, claim) for e in pool.entries)


def unverified_numbers(text, payloads, catalog=None):
    """Numbers in `text` that the payloads (the cited tool results) do not support."""
    pool = build_pool(payloads, catalog)
    sentences = _sentences(text, pool)
    bad = []
    for claim in extract_claims(text):
        sentence = next((s for a, b, s in sentences if a <= claim.start < b), None)
        if sentence is None:
            sentence = Sentence("", [], set(), set(), set(), False)
        if not _matches(claim, sentence, pool) and claim.text not in bad:
            bad.append(claim.text)
    return bad
