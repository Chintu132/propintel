"""Governed analytics layer.

Every number the dashboard or a report shows comes from the functions in
this module. They read only reviewed views through the read-only database role. Arguments are
validated first, ids are checked against the catalog, values are always bound parameters, and
SQL text is built only from the column names in the metric registry below.

Roll-ups are always sum(numerator) / sum(denominator), never an average of percentages.
"""
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from difflib import get_close_matches
import hashlib
import json
import re
from typing import Literal

import psycopg
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.db import reader_connection

MAX_METRICS = 6
MAX_GROUPS = 24
MAX_MONTHS = 18
MAX_LEASE_ROWS = 300


class AnalyticsError(ValueError):
    """A request problem. The message says what to change so the caller can fix the request and retry."""


class Unavailable(RuntimeError):
    """The database could not be reached."""


# ---------------------------------------------------------------- metric registry

@dataclass(frozen=True)
class Metric:
    id: str
    label: str
    unit: str  # pct | usd | count | days
    higher_is_better: bool | None  # None: neither direction is better
    definition: str
    kind: str  # ratio: sum(num)/sum(den); flow: summed over months; stock: value at the last month
    numerator: tuple
    denominator: tuple = ()
    scale: int = 1  # 100 for percentages
    trailing: int = 0  # ratio over this many months ending at the month (0: just the month)


def _m(id, label, unit, better, definition, kind, num, den=(), scale=1):
    return Metric(id, label, unit, better, definition, kind, tuple(num), tuple(den), scale)


METRICS = [
    _m("occupancy_pct", "Physical occupancy", "pct", True,
       "Occupied units (including units on notice) divided by rentable units.",
       "ratio", ["occupied_units"], ["rentable_units"], 100),
    _m("leased_pct", "Leased", "pct", True,
       "Occupied units not on notice, plus vacant units already leased, divided by rentable units.",
       "ratio", ["occupied_units", "-notice_units", "vacant_leased_units"], ["rentable_units"], 100),
    _m("total_units", "Total units", "count", None, "All units at the property, including models and down units.",
       "stock", ["total_units"]),
    _m("occupied_units", "Occupied units", "count", True, "Units with a resident, including units on notice.",
       "stock", ["occupied_units"]),
    _m("notice_units", "Units on notice", "count", False, "Occupied units whose resident has given notice.",
       "stock", ["notice_units"]),
    _m("vacant_ready_units", "Vacant ready units", "count", False,
       "Vacant units that are ready to rent and not yet leased.", "stock", ["vacant_ready_units"]),
    _m("vacant_not_ready_units", "Vacant not ready units", "count", False,
       "Vacant units still waiting on make-ready work and not yet leased (the make-ready backlog).",
       "stock", ["vacant_not_ready_units"]),
    _m("collections_pct", "Collections", "pct", True,
       "Rent collected against the month's charges divided by rent charged that month.",
       "ratio", ["rent_collected"], ["rent_charged"], 100),
    _m("delinquency_pct", "Delinquency", "pct", False,
       "Unpaid resident balance at month end divided by rent charged that month.",
       "ratio", ["delinquent_balance"], ["rent_charged"], 100),
    _m("delinquency_60_plus_pct", "Delinquency over 60 days", "pct", False,
       "Balances 61 or more days old divided by rent charged that month.",
       "ratio", ["balance_61_90", "balance_90_plus"], ["rent_charged"], 100),
    _m("delinquent_balance", "Delinquent balance", "usd", False,
       "Total unpaid resident balance at month end (all aging buckets).", "stock", ["delinquent_balance"]),
    _m("balance_90_plus", "Balance over 90 days", "usd", False,
       "Unpaid resident balance older than 90 days at month end.", "stock", ["balance_90_plus"]),
    _m("avg_in_place_rent", "Average in-place rent", "usd", True,
       "Monthly rent on current leases divided by occupied units.",
       "ratio", ["in_place_rent_total"], ["occupied_units"]),
    _m("avg_market_rent", "Average market rent", "usd", True,
       "Market rent of rentable units divided by rentable units.",
       "ratio", ["gross_potential_rent"], ["rentable_units"]),
    _m("avg_new_effective_rent", "Average new-lease effective rent", "usd", True,
       "Monthly rent on new leases signed in the month, net of concessions spread over the lease term, "
       "divided by new leases.", "ratio", ["sum_new_effective_rent"], ["new_leases"]),
    _m("concessions_total", "Concessions on new leases", "usd", False,
       "Concession dollars given on new leases signed in the period.", "flow", ["sum_new_concessions"]),
    _m("concession_rate_pct", "Concession rate", "pct", False,
       "Concession dollars on new leases divided by their monthly rent (100% means about one month free).",
       "ratio", ["sum_new_concessions"], ["sum_new_face_rent"], 100),
    _m("new_leases", "New leases signed", "count", True, "New (non-renewal) leases signed in the period.",
       "flow", ["new_leases"]),
    _m("move_ins", "Move-ins", "count", True, "Residents who moved in during the period.", "flow", ["move_ins"]),
    _m("move_outs", "Move-outs", "count", False, "Residents who moved out during the period.",
       "flow", ["move_outs"]),
    _m("expirations", "Lease expirations", "count", None, "Leases that reached their end date in the period.",
       "flow", ["expirations"]),
    _m("renewal_conversion_pct", "Renewal conversion", "pct", True,
       "Renewals divided by expiring leases whose outcome is known (renewed or moved out).",
       "ratio", ["renewals"], ["renewal_decided"], 100),
    Metric("renewal_conversion_3m_pct", "Renewal conversion (3-month)", "pct", True,
           "Renewals divided by expiring leases whose outcome is known, summed over the three months ending at "
           "the month (fewer months at the start of the data). Steadier than the single-month figure for small "
           "communities.", "ratio", ("renewals",), ("renewal_decided",), 100, 3),
    _m("avg_renewal_increase_pct", "Average renewal increase", "pct", None,
       "Average rent increase on leases renewed in the period (renewal rent versus prior rent).",
       "ratio", ["sum_renewal_increase_pct"], ["renewals"]),
    _m("avg_turn_days", "Average turn time", "days", False,
       "Days from move-out to ready, summed over make-readies completed in the period, divided by "
       "make-readies completed.", "ratio", ["sum_turn_days"], ["make_ready_completed"]),
    _m("work_orders_opened", "Service requests opened", "count", None,
       "Resident service requests opened in the period (make-ready jobs are not included).",
       "flow", ["work_orders_opened"]),
    _m("avg_wo_days", "Average service request time", "days", False,
       "Days from open to complete, summed over service requests completed in the period, divided by "
       "requests completed.", "ratio", ["sum_wo_days"], ["work_orders_completed"]),
]
BY_ID = {m.id: m for m in METRICS}

# Columns of analytics.property_month. Registry SQL may only use these.
PM_COLUMNS = frozenset("""
    total_units rentable_units occupied_units notice_units vacant_leased_units vacant_ready_units
    vacant_not_ready_units down_units model_units gross_potential_rent in_place_rent_total rent_charged
    rent_collected balance_0_30 balance_31_60 balance_61_90 balance_90_plus delinquent_balance move_ins
    move_outs expirations renewals renewal_decided sum_renewal_increase_pct make_ready_completed
    sum_turn_days new_leases sum_new_face_rent sum_new_effective_rent sum_new_concessions
    work_orders_opened work_orders_completed sum_wo_days
""".split())
for _metric in METRICS:
    for _col in _metric.numerator + _metric.denominator:
        assert _col.lstrip("-") in PM_COLUMNS, _col


def _terms(columns):
    return " + ".join(("-" if c.startswith("-") else "") + c.lstrip("-") for c in columns).replace("+ -", "- ")


def definition_of(metric):
    return {
        "id": metric.id, "label": metric.label, "unit": metric.unit,
        "higher_is_better": metric.higher_is_better, "definition": metric.definition,
        "numerator": _terms(metric.numerator),
        "denominator": _terms(metric.denominator) if metric.denominator else None,
        "rollup": ("sum(numerator) / sum(denominator) over the trailing %d months" % metric.trailing
                   if metric.trailing else
                   {"ratio": "sum(numerator) / sum(denominator)", "flow": "sum over the months",
                    "stock": "value at the last month in the range"}[metric.kind]),
    }


# ---------------------------------------------------------------- argument models

class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Scope(_Args):
    level: Literal["portfolio", "region", "property"] = "portfolio"
    ids: list[str] = Field(default_factory=list, max_length=MAX_GROUPS)


class MetricsArgs(_Args):
    metric_ids: list[str] = Field(min_length=1, max_length=MAX_METRICS)
    scope: Scope = Field(default_factory=Scope)
    month: str | None = None
    start: str | None = None
    end: str | None = None
    group_by: Literal["none", "region", "property"] = "none"
    by_month: bool = False
    components: bool = False


class TrendArgs(_Args):
    metric_ids: list[str] = Field(min_length=1, max_length=MAX_METRICS)
    scope: Scope = Field(default_factory=Scope)
    start: str | None = None
    end: str | None = None


class RankArgs(_Args):
    metric_id: str
    level: Literal["property", "region"] = "property"
    month: str | None = None
    order: Literal["best", "worst"] = "worst"
    limit: int = Field(default=5, ge=1, le=MAX_GROUPS)


class CompareArgs(_Args):
    metric_ids: list[str] = Field(min_length=1, max_length=MAX_METRICS)
    scopes: list[Scope] | None = Field(default=None, min_length=2, max_length=MAX_GROUPS)
    months: list[str] | None = Field(default=None, min_length=2, max_length=MAX_MONTHS)
    scope: Scope = Field(default_factory=Scope)  # used with months
    month: str | None = None  # used with scopes


class WhatChangedArgs(_Args):
    scope: Scope = Field(default_factory=Scope)
    from_month: str
    to_month: str


class WatchlistArgs(_Args):
    month: str | None = None


class ProfileArgs(_Args):
    property_id: str
    month: str | None = None


class ExpirationsArgs(_Args):
    scope: Scope = Field(default_factory=Scope)
    month: str | None = None
    days: int = 90


def _check(model, raw):
    try:
        return model.model_validate(raw or {})
    except ValidationError as error:
        problems = []
        for item in error.errors():
            where = ".".join(str(p) for p in item["loc"]) or "arguments"
            if item["type"] == "extra_forbidden":
                names = ", ".join(model.model_fields)
                problems.append(f"unknown argument '{where}' (allowed: {names})")
            else:
                problems.append(f"{where}: {item['msg']}")
        raise AnalyticsError("Invalid arguments: " + "; ".join(problems)) from None


# ---------------------------------------------------------------- catalog helpers

@dataclass
class Catalog:
    dataset: dict
    months: list  # of date
    regions: dict  # id -> name
    properties: dict  # id -> dict

    @property
    def latest(self):
        return self.months[-1]


def _load_catalog(cur):
    cur.execute("SELECT identity, fingerprint FROM analytics.dataset_info")
    row = cur.fetchone()
    if row is None:
        raise Unavailable("The analytics dataset is not loaded.")
    dataset = {"identity": row[0], "fingerprint": row[1]}
    cur.execute("SELECT month_end FROM analytics.months ORDER BY month_end")
    months = [r[0] for r in cur.fetchall()]
    cur.execute("SELECT region_id, region_name FROM analytics.regions ORDER BY region_name")
    regions = {r[0]: r[1] for r in cur.fetchall()}
    cur.execute("""SELECT property_id, property_name, region_id, region_name, property_class, units,
                          year_built, city FROM analytics.properties ORDER BY property_name""")
    properties = {
        r[0]: {"id": r[0], "name": r[1], "region_id": r[2], "region": r[3], "class": r[4],
               "units": r[5], "year_built": r[6], "city": r[7]}
        for r in cur.fetchall()
    }
    return Catalog(dataset, months, regions, properties)


def _label(day):
    return day.strftime("%Y-%m")


def _month(cat, value, name, default=None):
    """Turn 'YYYY-MM' (or a month-end date) into a month-end date in the dataset."""
    if value is None:
        if default is None:
            raise AnalyticsError(f"{name} is required (format YYYY-MM).")
        return default
    text = str(value).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            day = date.fromisoformat(text)
        except ValueError:
            raise AnalyticsError(f"{name} '{text}' is not a real date. Use YYYY-MM.") from None
        if (day + timedelta(days=1)).day != 1:
            raise AnalyticsError(f"{name} '{text}' is not a month end. Use YYYY-MM, for example {_label(cat.latest)}.")
        text = text[:7]
    if not re.fullmatch(r"\d{4}-\d{2}", text):
        raise AnalyticsError(f"{name} '{text}' is not a month. Use YYYY-MM, for example {_label(cat.latest)}.")
    for day in cat.months:
        if _label(day) == text:
            return day
    raise AnalyticsError(
        f"{name} {text} is outside the data. Available months run from {_label(cat.months[0])} "
        f"to {_label(cat.latest)}.")


def _metrics(ids):
    found = []
    for metric_id in ids:
        if metric_id not in BY_ID:
            close = get_close_matches(metric_id, BY_ID, n=3)
            hint = f" Did you mean {', '.join(close)}?" if close else ""
            raise AnalyticsError(f"Unknown metric '{metric_id}'.{hint} Call catalog to list valid metric ids.")
        if BY_ID[metric_id] not in found:
            found.append(BY_ID[metric_id])
    return found


@dataclass
class Resolved:
    level: str
    ids: list
    label: str
    property_ids: list


def _resolve_scope(cat, scope):
    if scope.level == "portfolio":
        if scope.ids:
            raise AnalyticsError("A portfolio scope takes no ids. Use level 'region' or 'property' to pick specific ones.")
        return Resolved("portfolio", [], "Portfolio", list(cat.properties))
    if not scope.ids:
        raise AnalyticsError(f"Scope level '{scope.level}' needs at least one id.")
    if scope.level == "region":
        names = {k: v for k, v in cat.regions.items()}
    else:
        names = {k: v["name"] for k, v in cat.properties.items()}
    chosen = []
    for raw in scope.ids:
        key = raw.strip().casefold()
        match = next((k for k, v in names.items() if k == key or v.casefold() == key), None)
        if match is None:
            close = get_close_matches(key, list(names) + [v.casefold() for v in names.values()], n=3)
            hint = f" Did you mean {', '.join(close)}?" if close else ""
            raise AnalyticsError(f"Unknown {scope.level} id '{raw}'.{hint} Valid ids: {', '.join(names)}.")
        if match not in chosen:
            chosen.append(match)
    if scope.level == "region":
        props = [p for p, v in cat.properties.items() if v["region_id"] in chosen]
    else:
        props = chosen
    label = " + ".join(names[c] for c in chosen)
    return Resolved(scope.level, chosen, label, props)


def _group_count(cat, resolved, group_by):
    if group_by == "none":
        return 1
    if group_by == "property":
        return len(resolved.property_ids)
    return len({cat.properties[p]["region_id"] for p in resolved.property_ids})


def _range(cat, month, start, end):
    """Work out the first and last month from month or start/end (default: latest month)."""
    if month is not None and (start is not None or end is not None):
        raise AnalyticsError("Give either month, or start and end, not both.")
    if month is not None:
        day = _month(cat, month, "month")
        return day, day
    if (start is None) != (end is None):
        raise AnalyticsError("start and end must be given together.")
    if start is None:
        return cat.latest, cat.latest
    first, last = _month(cat, start, "start"), _month(cat, end, "end")
    if first > last:
        raise AnalyticsError(f"start {_label(first)} is after end {_label(last)}.")
    count = sum(1 for d in cat.months if first <= d <= last)
    if count > MAX_MONTHS:
        raise AnalyticsError(f"At most {MAX_MONTHS} months per call; the range has {count}.")
    return first, last


# ---------------------------------------------------------------- SQL building

_GROUP_SQL = {
    "none": [],
    "region": [("p.region_id", "group_id"), ("p.region_name", "group_name")],
    "property": [("p.property_id", "group_id"), ("p.property_name", "group_name")],
}


def _sum(columns, month_filter):
    parts = ["0"]
    for column in columns:
        name = column.lstrip("-")
        assert name in PM_COLUMNS
        sign = "-" if column.startswith("-") else "+"
        parts.append(f"{sign} sum(pm.{name}){month_filter}")
    return "(" + " ".join(parts) + ")"


def _number(value):
    if value is None:
        return None
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def _value(metric, num, den):
    if num is None:
        return None
    if metric.kind == "ratio":
        if not den:
            return None
        value = Decimal(num) * metric.scale / Decimal(den)
    else:
        value = Decimal(num)
    places = {"pct": 2, "usd": 2, "days": 1, "count": 0}[metric.unit]
    value = round(value, places)
    return int(value) if places == 0 else float(value)


def _query(cur, cat, metrics, resolved, first, last, group_by, by_month, components=False):
    """Aggregate rows for the metrics. Trailing metrics are built from monthly parts, summed over the window."""
    trail = [m for m in metrics if m.trailing]
    plain = [m for m in metrics if not m.trailing]
    if not trail:
        return _query_plain(cur, cat, metrics, resolved, first, last, group_by, by_month, components)
    reach = max(m.trailing for m in trail) - 1
    start = cat.months[max(0, cat.months.index(first) - reach)]
    monthly = _query_plain(cur, cat, [replace(m, trailing=0) for m in trail], resolved, start, last,
                           group_by, True, True)
    labels = [_label(d) for d in cat.months]
    parts = {(r.get("group_id"), r["month"]): r["components"] for r in monthly}
    if plain:
        rows = _query_plain(cur, cat, plain, resolved, first, last, group_by, by_month, components)
    else:
        wanted = [_label(d) for d in cat.months if first <= d <= last] if by_month else [_label(last)]
        rows = []
        for r in monthly:
            if r["month"] in wanted:
                row = {k: v for k, v in r.items() if k in ("group_id", "group_name", "scope")}
                if by_month:
                    row["month"] = r["month"]
                rows.append(row)
        if components:
            for row in rows:
                row["components"] = {}
    for row in rows:
        at = labels.index(row.get("month") or _label(last))
        for m in trail:
            window = [parts.get((row.get("group_id"), labels[j])) for j in range(max(0, at - m.trailing + 1), at + 1)]
            num = sum((w[m.id]["numerator"] or 0) for w in window if w)
            den = sum((w[m.id]["denominator"] or 0) for w in window if w)
            row[m.id] = _value(m, num, den)
            if components:
                row["components"][m.id] = {"numerator": _number(num), "denominator": _number(den)}
    return rows


def _query_plain(cur, cat, metrics, resolved, first, last, group_by, by_month, components=False):
    """One aggregate query over property_month. Returns plain rows (dicts)."""
    # a stock metric over a range is read at the last month, unless we are listing every month
    ranged = first != last and not by_month
    selects = [f"{expr} AS {alias}" for expr, alias in _GROUP_SQL[group_by]]
    if by_month:
        selects.append("pm.month_end AS month_end")
    for m in metrics:
        flt = f" FILTER (WHERE pm.month_end = %(last)s)" if (m.kind == "stock" and ranged) else ""
        selects.append(f"{_sum(m.numerator, flt)} AS {m.id}__n")
        if m.kind == "ratio":
            selects.append(f"{_sum(m.denominator, flt)} AS {m.id}__d")
    if resolved.level == "portfolio":
        where = "TRUE"
    elif resolved.level == "region":
        where = "p.region_id = ANY(%(ids)s)"
    else:
        where = "p.property_id = ANY(%(ids)s)"
    group_cols = [alias for _, alias in _GROUP_SQL[group_by]]
    group_exprs = [expr for expr, _ in _GROUP_SQL[group_by]]
    if by_month:
        group_exprs.append("pm.month_end")
    order = [c for c in ["group_name"] if group_by != "none"] + (["month_end"] if by_month else [])
    query = (
        "SELECT " + ", ".join(selects)
        + " FROM analytics.property_month pm JOIN analytics.properties p ON p.property_id = pm.property_id"
        + f" WHERE pm.month_end BETWEEN %(first)s AND %(last)s AND {where}"
        + (" GROUP BY " + ", ".join(group_exprs) if group_exprs else "")
        + (" ORDER BY " + ", ".join(order) if order else "")
    )
    params = {"first": first, "last": last, "ids": resolved.ids}
    try:
        cur.execute(query, params)
    except psycopg.errors.QueryCanceled:
        raise AnalyticsError("The query took too long. Ask for fewer metrics, groups or months.") from None
    names = [c.name for c in cur.description]
    out = []
    for raw in cur.fetchall():
        record = dict(zip(names, raw))
        row = {}
        if group_by != "none":
            row["group_id"], row["group_name"] = record["group_id"], record["group_name"]
        else:
            row["scope"] = resolved.label
        if by_month:
            row["month"] = _label(record["month_end"])
        parts = {}
        for m in metrics:
            num = record[f"{m.id}__n"]
            den = record.get(f"{m.id}__d")
            row[m.id] = _value(m, num, den)
            parts[m.id] = {"numerator": _number(num), "denominator": _number(den)}
        if components:
            row["components"] = parts
        out.append(row)
    return out


# ---------------------------------------------------------------- results and evidence

def _finish(cat, function, args, rows, metrics, **extra):
    body = {"function": function, "args": args, "dataset": cat.dataset, "rows": rows, **extra}
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    evidence_id = "ev-" + hashlib.sha256(text.encode()).hexdigest()[:24]
    return {
        "function": function, "evidence_id": evidence_id, "dataset": cat.dataset, "args": args,
        "rows": rows, **extra, "metric_definitions": [definition_of(m) for m in metrics],
    }


def _scope_args(resolved):
    return {"level": resolved.level, "ids": resolved.ids}


def _change(a, b):
    return None if a is None or b is None else round(b - a, 2)


class Analytics:
    """The only data access path for the dashboard and reports."""

    def __init__(self, reader_dsn):
        self.dsn = reader_dsn

    def _run(self, work):
        try:
            with reader_connection(self.dsn) as conn, conn.cursor() as cur:
                return work(cur, _load_catalog(cur))
        except (psycopg.OperationalError, ConnectionError):
            raise Unavailable("The analytics database is unavailable.") from None

    def call(self, name, arguments=None):
        """Run a function by name with a dict of arguments (used by the API)."""
        if name not in FUNCTIONS:
            raise AnalyticsError(f"Unknown function '{name}'. Available: {', '.join(FUNCTIONS)}.")
        return getattr(self, name)(**(arguments or {}))

    # ------------------------------------------------------------ catalog
    def catalog(self):
        def work(cur, cat):
            regions = []
            for rid, name in cat.regions.items():
                props = [p for p in cat.properties.values() if p["region_id"] == rid]
                regions.append({"id": rid, "name": name, "properties": len(props),
                                "units": sum(p["units"] for p in props)})
            body = {
                "regions": regions,
                "months": [_label(d) for d in cat.months],
                "latest_month": _label(cat.latest),
                "limits": {"max_metrics": MAX_METRICS, "max_groups": MAX_GROUPS, "max_months": MAX_MONTHS},
                "note": "Synthetic data for a fictional portfolio.",
            }
            rows = list(cat.properties.values())
            return _finish(cat, "catalog", {}, rows, METRICS, **body)
        return self._run(work)

    # ------------------------------------------------------------ metrics
    def metrics(self, **raw):
        args = _check(MetricsArgs, raw)

        def work(cur, cat):
            metrics = _metrics(args.metric_ids)
            resolved = _resolve_scope(cat, args.scope)
            first, last = _range(cat, args.month, args.start, args.end)
            groups = _group_count(cat, resolved, args.group_by)
            if groups > MAX_GROUPS:
                raise AnalyticsError(f"At most {MAX_GROUPS} groups per call; this asks for {groups}.")
            rows = _query(cur, cat, metrics, resolved, first, last, args.group_by, args.by_month, args.components)
            norm = {"metric_ids": [m.id for m in metrics], "scope": _scope_args(resolved),
                    "start": _label(first), "end": _label(last), "group_by": args.group_by,
                    "by_month": args.by_month, "components": args.components}
            return _finish(cat, "metrics", norm, rows, metrics)
        return self._run(work)

    # ------------------------------------------------------------ trend
    def trend(self, **raw):
        args = _check(TrendArgs, raw)

        def work(cur, cat):
            metrics = _metrics(args.metric_ids)
            resolved = _resolve_scope(cat, args.scope)
            first, last = _range(cat, None, args.start or _label(cat.months[0]), args.end or _label(cat.latest))
            rows = _query(cur, cat, metrics, resolved, first, last, "none", True)
            norm = {"metric_ids": [m.id for m in metrics], "scope": _scope_args(resolved),
                    "start": _label(first), "end": _label(last)}
            return _finish(cat, "trend", norm, rows, metrics)
        return self._run(work)

    # ------------------------------------------------------------ rank
    def rank(self, **raw):
        args = _check(RankArgs, raw)

        def work(cur, cat):
            metric = _metrics([args.metric_id])[0]
            month = _month(cat, args.month, "month", cat.latest)
            index = cat.months.index(month)
            first = cat.months[index - 1] if index > 0 else month
            everyone = Resolved("portfolio", [], "Portfolio", list(cat.properties))
            rows = _query(cur, cat, [metric], everyone, first, month, args.level, True, components=True)
            now = {r["group_id"]: r for r in rows if r["month"] == _label(month)}
            before = {r["group_id"]: r for r in rows if r["month"] == _label(first) and first != month}
            ranked = []
            for gid, r in now.items():
                prev = before.get(gid, {}).get(metric.id)
                part = r["components"][metric.id]
                info = cat.properties.get(gid)
                ranked.append({
                    "group_id": gid, "group_name": r["group_name"],
                    "region": info["region"] if info else None,
                    "value": r[metric.id], "previous_value": prev, "change": _change(prev, r[metric.id]),
                    "numerator": part["numerator"], "denominator": part["denominator"],
                })
            high_first = (metric.higher_is_better is not False) == (args.order == "best")
            with_value = sorted((r for r in ranked if r["value"] is not None),
                                key=lambda r: (-r["value"] if high_first else r["value"], r["group_name"]))
            ranked = with_value + [r for r in ranked if r["value"] is None]
            for n, r in enumerate(ranked, 1):
                r["rank"] = n
            total = _query(cur, cat, [metric], everyone, first, month, "none", True)
            by = {r["month"]: r[metric.id] for r in total}
            portfolio = {"value": by.get(_label(month)),
                         "previous_value": by.get(_label(first)) if first != month else None}
            norm = {"metric_id": metric.id, "level": args.level, "month": _label(month),
                    "order": args.order, "limit": args.limit}
            return _finish(cat, "rank", norm, ranked[:args.limit], [metric], portfolio=portfolio,
                           total_groups=len(ranked))
        return self._run(work)

    # ------------------------------------------------------------ compare
    def compare(self, **raw):
        args = _check(CompareArgs, raw)
        if (args.scopes is None) == (args.months is None):
            raise AnalyticsError("Give exactly one of scopes (compare places in one month) or months "
                                 "(compare months for one scope).")

        def work(cur, cat):
            metrics = _metrics(args.metric_ids)
            rows = []
            if args.scopes is not None:
                month = _month(cat, args.month, "month", cat.latest)
                resolved_list = [_resolve_scope(cat, s) for s in args.scopes]
                for res in resolved_list:
                    got = _query(cur, cat, metrics, res, month, month, "none", True)
                    rows += got
                norm = {"metric_ids": [m.id for m in metrics], "month": _label(month),
                        "scopes": [_scope_args(r) for r in resolved_list]}
            else:
                res = _resolve_scope(cat, args.scope)
                days = [_month(cat, m, "months") for m in args.months]
                first, last = min(days), max(days)
                got = {r["month"]: r for r in _query(cur, cat, metrics, res, first, last, "none", True)}
                rows = [got[_label(d)] for d in days]
                norm = {"metric_ids": [m.id for m in metrics], "scope": _scope_args(res),
                        "months": [_label(d) for d in days]}
            return _finish(cat, "compare", norm, rows, metrics)
        return self._run(work)

    # ------------------------------------------------------------ what changed
    def what_changed(self, **raw):
        args = _check(WhatChangedArgs, raw)

        def work(cur, cat):
            resolved = _resolve_scope(cat, args.scope)
            a = _month(cat, args.from_month, "from_month")
            b = _month(cat, args.to_month, "to_month")
            if a >= b:
                raise AnalyticsError("from_month must be earlier than to_month.")
            ids = [m for m in DRIVER_METRICS]
            metrics = _metrics(ids)
            both = {r["month"]: r for r in _query(cur, cat, metrics, resolved, a, b, "none", True, True)}
            before, after = both[_label(a)], both[_label(b)]
            nxt = cat.months[cat.months.index(a) + 1]
            flows = _query(cur, cat, _metrics(["move_ins", "move_outs"]), resolved, nxt, b, "none", False)[0]
            drivers = []
            for area, metric_ids in DRIVER_AREAS:
                for mid in metric_ids:
                    m = BY_ID[mid]
                    drivers.append({"area": area, "metric": mid, "label": m.label, "unit": m.unit,
                                    "from": before[mid], "to": after[mid], "change": _change(before[mid], after[mid])})
            drivers.append({"area": "occupancy", "metric": "net_move_ins", "label": "Net move-ins (move-ins minus move-outs)",
                            "unit": "count", "from": None, "to": flows["move_ins"] - flows["move_outs"],
                            "change": None})
            contributors = []
            if len(resolved.property_ids) > 1:
                contributors = self._contributors(cur, cat, resolved, a, b)
            findings = _findings(cat, resolved, a, b, before, after, flows, contributors)
            norm = {"scope": _scope_args(resolved), "from_month": _label(a), "to_month": _label(b)}
            return _finish(cat, "what_changed", norm, drivers, metrics, findings=findings,
                           contributors=contributors)
        return self._run(work)

    def _contributors(self, cur, cat, resolved, a, b):
        """Share of each ratio metric's change that comes from each property (sums to the total)."""
        out = []
        ids = [m for m in CONTRIBUTION_METRICS]
        metrics = _metrics(ids)
        rows = _query(cur, cat, metrics, resolved, a, b, "property", True, True)
        for m in metrics:
            totals = {}
            for r in rows:
                part = r["components"][m.id]
                totals.setdefault(r["month"], [0, 0])
                totals[r["month"]][0] += part["numerator"] or 0
                totals[r["month"]][1] += part["denominator"] or 0
            d0, d1 = totals[_label(a)][1], totals[_label(b)][1]
            if not d0 or not d1:
                continue
            items = []
            for r in rows:
                if r["month"] != _label(b):
                    continue
                n1 = r["components"][m.id]["numerator"] or 0
                old = next(x for x in rows if x["group_id"] == r["group_id"] and x["month"] == _label(a))
                n0 = old["components"][m.id]["numerator"] or 0
                items.append((r["group_name"], m.scale * (n1 / d1 - n0 / d0)))
            items.sort(key=lambda t: -abs(t[1]))
            total = sum(v for _, v in items)
            for name, v in items[:3]:
                out.append({"metric": m.id, "property": name, "contribution": round(v, 2),
                            "total_change": round(total, 2)})
        return out

    # ------------------------------------------------------------ watchlist
    def watchlist(self, **raw):
        args = _check(WatchlistArgs, raw)

        def work(cur, cat):
            month = _month(cat, args.month, "month", cat.latest)
            index = cat.months.index(month)
            first = cat.months[index - 1] if index > 0 else month
            ids = sorted({r["metric"] for r in WATCH_RULES} | {"occupancy_pct"})
            metrics = _metrics(ids)
            everyone = Resolved("portfolio", [], "Portfolio", list(cat.properties))
            rows = _query(cur, cat, metrics, everyone, first, month, "property", True, True)
            by = {(r["group_id"], r["month"]): r for r in rows}
            portfolio_occ = _query(cur, cat, _metrics(["occupancy_pct"]), everyone, month, month, "none", False)[0][
                "occupancy_pct"]
            flags = []
            for pid, info in cat.properties.items():
                now = by[(pid, _label(month))]
                old = by.get((pid, _label(first))) if first != month else None
                found = {}
                for rule in WATCH_RULES:
                    flag = _apply_rule(rule, info, now, old, portfolio_occ)
                    if flag:
                        found[rule["rule"]] = flag
                flags += _merge_related(found)
            flags.sort(key=lambda f: (f["severity"] != "high", f["property_name"], f["rule"]))
            rules = [{"rule": r["rule"], "metric": r["metric"], "test": r["test"], "threshold": r["threshold"],
                      "high_threshold": r.get("high"), "next_step": r["step"]} for r in WATCH_RULES]
            norm = {"month": _label(month)}
            return _finish(cat, "watchlist", norm, flags, metrics, rules=rules)
        return self._run(work)

    # ------------------------------------------------------------ upcoming expirations
    def upcoming_expirations(self, **raw):
        args = _check(ExpirationsArgs, raw)
        if args.days not in (30, 60, 90):
            raise AnalyticsError("days must be 30, 60 or 90.")

        def work(cur, cat):
            resolved = _resolve_scope(cat, args.scope)
            month = _month(cat, args.month, "month", cat.latest)
            summary, rows = _expirations(cur, month, resolved.property_ids, args.days,
                                         detail=len(resolved.property_ids) == 1)
            norm = {"scope": _scope_args(resolved), "month": _label(month), "days": args.days}
            return _finish(cat, "upcoming_expirations", norm, rows, [], summary=summary,
                           note="Expirations after the month end; status is as known on that date.")
        return self._run(work)

    # ------------------------------------------------------------ property profile
    def property_profile(self, **raw):
        args = _check(ProfileArgs, raw)

        def work(cur, cat):
            info = _resolve_scope(cat, Scope(level="property", ids=[args.property_id]))
            pid = info.ids[0]
            month = _month(cat, args.month, "month", cat.latest)
            index = cat.months.index(month)
            first = cat.months[index - 1] if index > 0 else month
            metrics = _metrics(PROFILE_KPIS)
            mine = _query(cur, cat, metrics, info, first, month, "none", True)
            everyone = Resolved("portfolio", [], "Portfolio", list(cat.properties))
            port = _query(cur, cat, metrics, everyone, month, month, "none", False)[0]
            now = mine[-1]
            before = mine[0] if first != month else None
            kpis = []
            for m in metrics:
                prev = before[m.id] if before else None
                kpis.append({"metric": m.id, "label": m.label, "unit": m.unit, "value": now[m.id],
                             "previous_value": prev, "change": _change(prev, now[m.id]),
                             "portfolio_value": port[m.id]})
            start = cat.months[max(0, index - 11)]
            trend = _query(cur, cat, _metrics(PROFILE_TREND), info, start, month, "none", True)
            cur.execute("""SELECT unit_type, sum(units), sum(rentable_units), sum(occupied_units), sum(sum_sqft),
                                  sum(sum_market_rent), sum(sum_in_place_rent)
                           FROM analytics.unit_mix_month WHERE property_id = %s AND month_end = %s
                           GROUP BY unit_type""", (pid, month))
            order = {"studio": 0, "1BR": 1, "2BR": 2, "3BR": 3}
            mix = []
            for t, units, rentable, occupied, sqft, market, placed in sorted(cur.fetchall(), key=lambda r: order[r[0]]):
                mix.append({"unit_type": t, "units": int(units), "occupied_units": int(occupied),
                            "avg_sqft": round(float(sqft) / int(units)),
                            "avg_market_rent": round(float(market) / int(rentable), 2) if rentable else None,
                            "avg_in_place_rent": round(float(placed) / int(occupied), 2) if occupied else None})
            windows = {}
            for days in (30, 60, 90):
                s, _ = _expirations(cur, month, [pid], days, detail=False)
                windows[str(days)] = s[0] if s else {"expiring": 0, "renewed": 0, "notice_given": 0, "undecided": 0}
            cur.execute("""SELECT unit_number, unit_type, vacated_on, %s - vacated_on FROM analytics.make_ready_detail
                           WHERE property_id = %s AND vacated_on <= %s AND (ready_on IS NULL OR ready_on > %s)
                           ORDER BY vacated_on, unit_number""", (month, pid, month, month))
            queue = [{"unit_number": u, "unit_type": t, "vacated_on": v.isoformat(), "days_waiting": int(d)}
                     for u, t, v, d in cur.fetchall()]
            p = cat.properties[pid]
            norm = {"property_id": pid, "month": _label(month)}
            return _finish(cat, "property_profile", norm, kpis, metrics, property=p, trend=trend,
                           unit_mix=mix, expirations=windows, make_ready_queue=queue)
        return self._run(work)


FUNCTIONS = ("catalog", "metrics", "rank", "trend", "compare", "what_changed", "watchlist",
             "property_profile", "upcoming_expirations")

PROFILE_KPIS = ["occupancy_pct", "leased_pct", "vacant_not_ready_units", "notice_units", "delinquency_pct",
                "collections_pct", "avg_in_place_rent", "avg_market_rent", "avg_new_effective_rent",
                "concession_rate_pct", "renewal_conversion_3m_pct", "avg_renewal_increase_pct",
                "avg_turn_days", "avg_wo_days", "move_ins", "move_outs"]
PROFILE_TREND = ["occupancy_pct", "delinquency_pct", "collections_pct", "renewal_conversion_3m_pct",
                 "avg_turn_days", "avg_new_effective_rent"]

DRIVER_AREAS = [
    ("occupancy", ["occupancy_pct", "leased_pct", "occupied_units", "notice_units", "vacant_not_ready_units",
                   "vacant_ready_units"]),
    ("delinquency", ["delinquency_pct", "delinquency_60_plus_pct", "collections_pct", "delinquent_balance",
                     "balance_90_plus"]),
    ("renewals", ["renewal_conversion_3m_pct", "renewal_conversion_pct", "avg_renewal_increase_pct", "expirations", "move_outs"]),
    ("turn time", ["avg_turn_days", "vacant_not_ready_units"]),
    ("pricing", ["avg_new_effective_rent", "concession_rate_pct", "avg_market_rent", "avg_in_place_rent"]),
]
DRIVER_METRICS = list(dict.fromkeys(m for _, ids in DRIVER_AREAS for m in ids))
CONTRIBUTION_METRICS = ["occupancy_pct", "delinquency_pct", "renewal_conversion_3m_pct", "avg_turn_days"]


def _expirations(cur, month, property_ids, days, detail):
    """Leases ending in the `days` after month end, with status as known on that date."""
    params = {"asof": month, "days": days, "ids": property_ids}
    base = """FROM analytics.lease_expirations e JOIN analytics.properties p ON p.property_id = e.property_id
              WHERE e.property_id = ANY(%(ids)s) AND e.end_on > %(asof)s AND e.end_on <= %(asof)s + %(days)s::int"""
    status = """CASE WHEN e.renewal_signed_on <= %(asof)s THEN 'renewed'
                      WHEN e.notice_on <= %(asof)s THEN 'notice_given' ELSE 'undecided' END"""
    cur.execute(f"""SELECT p.property_id, p.property_name, count(*),
                           count(*) FILTER (WHERE {status} = 'renewed'),
                           count(*) FILTER (WHERE {status} = 'notice_given'),
                           count(*) FILTER (WHERE {status} = 'undecided'),
                           round(avg(e.monthly_rent), 2) {base} GROUP BY 1, 2 ORDER BY 2""", params)
    summary = [{"property_id": a, "property_name": b, "expiring": c, "renewed": d, "notice_given": e,
                "undecided": f, "avg_rent": float(g)} for a, b, c, d, e, f, g in cur.fetchall()]
    rows = summary
    if detail:
        cur.execute(f"""SELECT e.unit_number, e.unit_type, e.end_on, e.monthly_rent, {status}, e.notice_on
                        {base} ORDER BY e.end_on, e.unit_number LIMIT {MAX_LEASE_ROWS}""", params)
        rows = [{"unit_number": u, "unit_type": t, "end_on": d.isoformat(), "monthly_rent": float(r),
                 "status": s, "notice_on": n.isoformat() if n and n <= month else None}
                for u, t, d, r, s, n in cur.fetchall()]
    return summary, rows


# ---------------------------------------------------------------- watchlist rules

# Tests: below / above on the month's value; drop / rise against last month's value.
# min_den is the smallest denominator for the value to count (small samples are ignored).
WATCH_RULES = [
    {"rule": "low_occupancy", "metric": "occupancy_pct", "test": "low_occupancy", "threshold": 91.0, "high": 90.0,
     "step": "Review the vacant and not-ready list, pricing against comps and leasing traffic."},
    {"rule": "occupancy_drop", "metric": "occupancy_pct", "test": "drop", "threshold": 3.0, "high": 4.0,
     "step": "Check this month's move-outs and units waiting on make-ready."},
    {"rule": "high_delinquency", "metric": "delinquency_pct", "test": "above", "threshold": 5.0, "high": 7.0,
     "step": "Review 61+ day balances and payment plans; confirm notices are going out on time."},
    {"rule": "delinquency_rising", "metric": "delinquency_pct", "test": "rise", "threshold": 1.5,
     "min_value": 4.0, "step": "Early warning: look at who moved into the 31-60 day bucket and call them now."},
    {"rule": "low_collections", "metric": "collections_pct", "test": "below", "threshold": 95.0, "high": 92.0,
     "step": "Check payment channels and the late-fee and notice process."},
    {"rule": "slow_turns", "metric": "avg_turn_days", "test": "above", "threshold": 14.0, "high": 18.0, "min_den": 3,
     "step": "Check make-ready vendor capacity and the units waiting the longest."},
    {"rule": "make_ready_backlog", "metric": "vacant_not_ready_units", "test": "above", "threshold": 8, "high": 12,
     "step": "Work the not-ready list oldest first and add vendor or in-house capacity."},
    {"rule": "weak_renewals", "metric": "renewal_conversion_3m_pct", "test": "below", "threshold": 45.0,
     "high": 38.0, "min_den": 15,
     "step": "Compare renewal offers with market rent and talk to residents who did not renew."},
    {"rule": "steep_renewal_increases", "metric": "avg_renewal_increase_pct", "test": "above", "threshold": 7.0,
     "min_den": 5, "step": "Test smaller increases or retention offers on leases coming up."},
    {"rule": "heavy_concessions", "metric": "concession_rate_pct", "test": "above", "threshold": 60.0, "high": 90.0,
     "min_den": 1, "step": "Compare effective rent against comps before extending the special."},
    {"rule": "slow_service_requests", "metric": "avg_wo_days", "test": "above", "threshold": 4.5, "min_den": 20,
     "step": "Review open requests by category and vendor response times."},
]
_WORDS = {
    "below": "below the {threshold} floor", "above": "above the {threshold} limit",
    "drop": "down {change} points on last month (alert at {threshold})",
    "rise": "up {change} points on last month (alert at {threshold})",
}


def _apply_rule(rule, info, now, old, portfolio_occ=None):
    metric = BY_ID[rule["metric"]]
    value = now[metric.id]
    if value is None:
        return None
    if rule.get("min_den"):
        denominator = now["components"][metric.id]["denominator"]
        size = denominator if metric.kind == "ratio" else value
        if not size or size < rule["min_den"]:
            return None
    previous = old[metric.id] if old else None
    change = _change(previous, value)
    test = rule["test"]
    severity = "medium"
    why = None
    if test == "low_occupancy":
        low = value < rule["threshold"]
        gap = portfolio_occ is not None and portfolio_occ - value >= 3.0
        twice = value < 92.0 and previous is not None and previous < 92.0
        if not (low or gap or twice):
            return None
        severity = "high" if value < rule["high"] else "medium"
        why = (f"below the {rule['threshold']:g}% floor" if low else
               f"{portfolio_occ - value:.1f} points below the portfolio ({portfolio_occ:.1f}%)" if gap else
               "below 92% for the second month in a row")
    elif test == "below" and value < rule["threshold"]:
        severity = "high" if "high" in rule and value < rule["high"] else "medium"
    elif test == "above" and value > rule["threshold"]:
        severity = "high" if "high" in rule and value > rule["high"] else "medium"
    elif test == "drop" and change is not None and -change >= rule["threshold"]:
        severity = "high" if -change >= rule["high"] else "medium"
        change = round(-change, 2)
    elif test == "rise" and change is not None and change >= rule["threshold"] and 4.0 <= value <= 5.0:
        pass  # early warning only once the level (4% or more) is worth a look; above 5% the delinquency rule covers it
    else:
        return None
    unit = {"pct": "%", "usd": "", "count": "", "days": " days"}[metric.unit]
    digits = 0 if metric.unit == "count" else 1
    if why is None:
        shown = change if test in ("drop", "rise") else None
        why = _WORDS[test].format(threshold=f"{rule['threshold']:g}{unit}", change=shown)
    message = f"{metric.label} is {_fmt(value, digits)}{unit}, {why}."
    if previous is not None and test not in ("drop", "rise"):
        message += f" Last month: {_fmt(previous, digits)}{unit}."
    return {
        "property_id": info["id"], "property_name": info["name"], "region": info["region"],
        "rule": rule["rule"], "metric": metric.id, "severity": severity, "value": value,
        "threshold": rule["threshold"], "previous_value": previous,
        "change": _change(previous, value), "message": message, "next_step": rule["step"],
    }


def _fmt(value, digits=1):
    """Round half up, so a flag reads the same as the dashboard (9.25 shows as 9.3)."""
    return str(Decimal(str(value)).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP))


def _worse(*flags):
    return "high" if any(f["severity"] == "high" for f in flags) else "medium"


def _merge_related(found):
    """One finding per topic: related rules that fire for the same community are combined."""
    # renewals: weak conversion together with steep increases
    weak, steep = found.get("weak_renewals"), found.get("steep_renewal_increases")
    if weak and steep:
        found.pop("weak_renewals"), found.pop("steep_renewal_increases")
        found["renewal_pressure"] = dict(
            weak, rule="renewal_pressure",
            message=(f"Renewals are converting at {weak['value']:.0f}% (last 3 months) while average renewal "
                     f"increases are {steep['value']:.1f}%."),
            next_step="Compare renewal offers with market rent; smaller increases or retention offers may "
                      "keep more residents.")
    # make-ready: slow turns together with a backlog
    turns, backlog = found.get("slow_turns"), found.get("make_ready_backlog")
    if turns and backlog:
        found.pop("slow_turns"), found.pop("make_ready_backlog")
        found["make_ready_slowdown"] = dict(
            turns, rule="make_ready_slowdown", severity=_worse(turns, backlog),
            message=(f"Average turn time is {turns['value']:.1f} days and {backlog['value']:.0f} units are "
                     "waiting on make-ready."))
    # delinquency: balances, early warning and collections
    parts = [found.pop(n) for n in ("high_delinquency", "delinquency_rising", "low_collections") if n in found]
    if parts:
        main = dict(parts[0])
        for extra in parts[1:]:
            if extra["rule"] == "low_collections":
                main["message"] += f" Collections are {extra['value']:.1f}%."
            else:
                main["message"] += f" Up {extra['change']:.1f} points on last month."
        main["severity"] = _worse(*parts)
        found[main["rule"]] = main
    # occupancy: low level together with a sharp drop
    parts = [found.pop(n) for n in ("low_occupancy", "occupancy_drop") if n in found]
    if parts:
        main = dict(parts[0])
        for extra in parts[1:]:
            main["message"] += f" Down {-extra['change']:.1f} points on last month." if extra["change"] else ""
        main["severity"] = _worse(*parts)
        found[main["rule"]] = main
    return list(found.values())


# ---------------------------------------------------------------- plain-language findings

def _f(value, unit):
    if value is None:
        return "n/a"
    if unit == "pct":
        return f"{value:.1f}%"
    if unit == "usd":
        return f"${value:,.0f}"
    if unit == "days":
        return f"{value:.1f} days"
    return f"{value:,.0f}"


def _findings(cat, resolved, a, b, before, after, flows, contributors):
    """Short rule-based sentences. Each uses only numbers from the two months compared."""
    who = resolved.label
    span = f"{_label(a)} to {_label(b)}"
    out = []

    def move(metric_id):
        return after[metric_id], before[metric_id], _change(before[metric_id], after[metric_id])

    now, was, delta = move("occupancy_pct")
    if delta is not None and abs(delta) >= 1.0:
        net = flows["move_ins"] - flows["move_outs"]
        text = (f"{who}: occupancy {'rose' if delta > 0 else 'fell'} {abs(delta):.1f} points, from "
                f"{was:.1f}% to {now:.1f}% ({span}).")
        text += (f" Move-ins {'exceeded' if net >= 0 else 'trailed'} move-outs by {abs(net)} over the period.")
        vnr0, vnr1 = before["vacant_not_ready_units"], after["vacant_not_ready_units"]
        if abs(vnr1 - vnr0) >= 3:
            text += f" Vacant not-ready units went from {vnr0} to {vnr1}."
        out.append(text)

    now, was, delta = move("delinquency_pct")
    if delta is not None and abs(delta) >= 0.75:
        text = (f"{who}: delinquency {'rose' if delta > 0 else 'fell'} from {was:.1f}% to {now:.1f}% of rent charged "
                f"({delta:+.1f} points).")
        o1, o0 = after["delinquency_60_plus_pct"], before["delinquency_60_plus_pct"]
        if o1 is not None and o0 is not None and abs(o1 - o0) >= 0.5:
            text += f" Balances older than 60 days went from {o0:.1f}% to {o1:.1f}% of rent charged."
        c1, c0 = after["collections_pct"], before["collections_pct"]
        if c1 is not None and c0 is not None and abs(c1 - c0) >= 1.0:
            text += f" Collections went from {c0:.1f}% to {c1:.1f}%."
        out.append(text)

    now, was, delta = move("renewal_conversion_3m_pct")
    d0 = before["components"]["renewal_conversion_3m_pct"]["denominator"]
    d1 = after["components"]["renewal_conversion_3m_pct"]["denominator"]
    if delta is not None and abs(delta) >= 6 and (d0 or 0) >= 15 and (d1 or 0) >= 15:
        text = (f"{who}: renewal conversion (3-month) {'rose' if delta > 0 else 'fell'} from {was:.1f}% to "
                f"{now:.1f}% ({d0} and {d1} leases decided).")
        i1, i0 = after["avg_renewal_increase_pct"], before["avg_renewal_increase_pct"]
        if i1 is not None and i0 is not None and abs(i1 - i0) >= 1.0:
            text += f" Average renewal increase went from {i0:.1f}% to {i1:.1f}%."
        out.append(text)

    now, was, delta = move("avg_turn_days")
    if delta is not None and abs(delta) >= 3:
        text = (f"{who}: average turn time {'rose' if delta > 0 else 'fell'} from {was:.1f} to {now:.1f} days.")
        vnr0, vnr1 = before["vacant_not_ready_units"], after["vacant_not_ready_units"]
        if vnr0 != vnr1:
            text += f" Vacant not-ready units went from {vnr0} to {vnr1}."
        out.append(text)

    now, was, delta = move("concession_rate_pct")
    if delta is not None and abs(delta) >= 25:
        text = (f"{who}: concessions on new leases went from {was:.0f}% to {now:.0f}% of a month's rent.")
        e1, e0 = after["avg_new_effective_rent"], before["avg_new_effective_rent"]
        if e1 and e0:
            pct = (e1 / e0 - 1) * 100
            text += (f" Average effective rent on new leases {'rose' if pct > 0 else 'fell'} {abs(pct):.1f}% "
                     f"(${e0:,.0f} to ${e1:,.0f}).")
        out.append(text)
    else:
        e1, e0 = after["avg_new_effective_rent"], before["avg_new_effective_rent"]
        if e1 and e0 and abs(e1 / e0 - 1) >= 0.05:
            pct = (e1 / e0 - 1) * 100
            out.append(f"{who}: average effective rent on new leases {'rose' if pct > 0 else 'fell'} {abs(pct):.1f}% "
                       f"(${e0:,.0f} to ${e1:,.0f}).")

    names = {"occupancy_pct": "occupancy", "delinquency_pct": "delinquency",
             "renewal_conversion_3m_pct": "renewal conversion", "avg_turn_days": "turn time"}
    for metric_id, noun in names.items():
        top = next((c for c in contributors if c["metric"] == metric_id), None)
        unit = "days" if metric_id == "avg_turn_days" else "points"
        floor = 0.5 if metric_id == "avg_turn_days" else 0.25
        if top and abs(top["contribution"]) >= floor:
            out.append(f"{top['property']} is the biggest single driver of the change in {noun} "
                       f"({top['contribution']:+.2f} of {top['total_change']:+.2f} {unit}).")

    if not out:
        out.append(f"{who}: no large changes between {_label(a)} and {_label(b)} on occupancy, delinquency, "
                   "renewals, turn time or concessions.")
    return out
