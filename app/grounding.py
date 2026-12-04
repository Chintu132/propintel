"""Server-side check that every number in an answer comes from the evidence it cites.

The check is deterministic and does not call a model. It pulls each number out of the answer text
and looks for it among the numbers in the cited tool results:

* a value shown in the results, after display rounding (percent and days to 1 decimal, dollars to
  whole dollars or cents, counts exactly), or a number written in the result's own sentences;
* the absolute difference of two values of the same column (for "up 2.3 points");
* a row count, a month count or a request limit that the results show (for "top 3", "last 6 months").

Years, dates, ordinals, list markers, unit types such as 2BR and aging-bucket labels are not claims.
Anything else that does not match is reported back as unverified.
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


@dataclass(frozen=True)
class Claim:
    text: str
    value: Decimal
    decimals: int
    unit: str | None  # pct, points, usd, days, months, or None for a plain number
    scale: Decimal = Decimal(1)
    limit_word: bool = False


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
        claims.append(Claim(shown.strip(), value, decimals, unit, scale, m.start("num") in limit_starts))
    return claims


# ------------------------------------------------------------------ pool of numbers in the evidence

@dataclass(frozen=True)
class Entry:
    value: Decimal
    unit: str | None
    column: str | None


_SKIP_KEYS = {"evidence_id", "dataset", "metric_definitions", "group_id", "property_id", "region_id", "id"}
_VALUE_KEYS = {"value", "previous_value", "change", "from", "to", "portfolio_value"}
_UNIT_NAMES = {"pct", "usd", "count", "days"}


def _decimal(value):
    return Decimal(str(value))


def _words(text):
    """Numbers written inside a result's own sentences (findings, notes)."""
    out = []
    for claim in extract_claims(text):
        unit = "pct" if claim.unit in ("pct", "points") else claim.unit
        out.append(Entry(claim.value * claim.scale, unit, None))
    return out


def _walk(node, entries, unit=None, column=None):
    if isinstance(node, bool) or node is None:
        return
    if isinstance(node, (int, float)):
        entries.append(Entry(abs(_decimal(node)), unit, column))
    elif isinstance(node, str):
        if len(node.split()) >= 4:
            entries.extend(_words(node))
    elif isinstance(node, list):
        for item in node:
            _walk(item, entries, unit, column)
    elif isinstance(node, dict):
        here_unit, here_column = unit, column
        if node.get("unit") in _UNIT_NAMES:
            here_unit = node["unit"]
        if node.get("metric") in BY_ID:
            here_unit, here_column = BY_ID[node["metric"]].unit, node["metric"]
        for key, value in node.items():
            if key in _SKIP_KEYS:
                continue
            if key in BY_ID:
                _walk(value, entries, BY_ID[key].unit, key)
            elif key in _VALUE_KEYS:
                base = here_column or key
                _walk(value, entries, here_unit, base + ":change" if key == "change" else base)
            elif isinstance(value, (dict, list)):
                _walk(value, entries, here_unit, here_column)
            else:
                _walk(value, entries, _unit_from_name(key), key)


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


def build_pool(payloads):
    """Numbers (with unit and column when known) from the cited tool results, plus the counts they imply.

    Returns (entries, counts) where counts has "plain" (row counts, request limits), "days" (day windows
    used in the request or the metric definitions) and "months" (month spans)."""
    entries, counts = [], {"plain": set(), "days": set(), "months": set()}
    for payload in payloads:
        args = payload.get("args") or {}
        is_rank = payload.get("function") == "rank"
        metric_id = args.get("metric_id") if is_rank else None
        ctx_unit = BY_ID[metric_id].unit if metric_id in BY_ID else None
        body = {k: v for k, v in payload.items() if k != "args"}
        _walk(body, entries, ctx_unit, metric_id)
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
        if re.search(r"delinq|balance|aging|expir", repr(body)):
            counts["days"].update({30, 60, 90})
    return entries, counts


# ------------------------------------------------------------------ matching

def _q(value, places):
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


_COMPAT = {"pct": {"pct"}, "points": {"pct", "points"}, "usd": {"usd"}, "days": {"days"}}


def _shows(value, claim, entry_unit):
    """Does `value`, displayed the way the claim writes it, equal the claim?"""
    value = value / claim.scale
    c, d = claim.value, claim.decimals
    strict = claim.unit in ("pct", "points", "days") or (claim.unit is None and entry_unit in ("pct", "days"))
    if d == 0:
        return _q(value, 1) == c if strict else _q(value, 0) == c
    if d == 1:
        return _q(value, 1) == c
    return _q(value, d) == c and _q(value, d) == value


def _matches(claim, entries, counts):
    whole = claim.decimals == 0 and claim.scale == 1
    if whole and claim.unit == "months":
        return claim.value in counts["months"]
    if whole and claim.unit == "days" and claim.value in counts["days"]:
        return True
    if whole and (claim.unit is None) and claim.value in counts["plain"]:
        return True
    if claim.unit == "months":
        return False
    allowed = _COMPAT.get(claim.unit)
    for entry in entries:
        if allowed is not None and entry.unit not in allowed:
            continue
        if _shows(entry.value, claim, entry.unit):
            return True
    return _matches_difference(claim, entries)


def _matches_difference(claim, entries):
    """The claim is the absolute difference of two values of the same column (never of different metrics)."""
    groups = {}
    for entry in entries:
        if entry.column is not None and entry.unit is not None:
            if claim.unit is None and entry.unit not in ("count", "usd", "days"):
                continue  # a bare number is a count or an amount, not a percentage difference
            groups.setdefault((entry.column, entry.unit), []).append(entry.value)
    d = claim.decimals
    for (column, unit), values in groups.items():
        allowed = _COMPAT.get(claim.unit)
        if allowed is not None and unit not in allowed:
            continue
        values = sorted(set(values))[:200]
        for i, a in enumerate(values):
            for b in values[i + 1:]:
                if _shows(b - a, claim, unit):
                    return True
                if d >= 1 and _shows(abs(_q(b, d) - _q(a, d)), claim, unit):
                    return True
    return False


def unverified_numbers(text, payloads):
    """Numbers in `text` that the payloads (the cited tool results) do not support."""
    entries, counts = build_pool(payloads)
    bad = []
    for claim in extract_claims(text):
        if not _matches(claim, entries, counts) and claim.text not in bad:
            bad.append(claim.text)
    return bad
