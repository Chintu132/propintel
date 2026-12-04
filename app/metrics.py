
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
import json

import psycopg
from psycopg.rows import dict_row

from app.schemas import MetricResult
from app.tool_contracts import TOOL_TYPES


class MetricUnavailable(RuntimeError):
    pass


QUERIES = {
    "get_occupancy": """
        SELECT coalesce(sum(occupied_units), 0)::bigint AS occupied_units,
               coalesce(sum(rentable_units), 0)::bigint AS rentable_units
        FROM analytics.metric_occupancy
        WHERE property_id = ANY(%(properties)s) AND as_of = %(as_of)s
    """,
    "get_delinquency": """
        SELECT coalesce(sum(due_charges), 0)::bigint AS due_charges,
               coalesce(sum(unpaid_charges), 0)::bigint AS unpaid_charges,
               coalesce(sum(due_cents), 0)::bigint AS due_cents,
               coalesce(sum(unpaid_cents), 0)::bigint AS unpaid_cents
        FROM analytics.metric_delinquency
        WHERE property_id = ANY(%(properties)s) AND as_of = %(as_of)s
    """,
    "get_renewals": """
        SELECT count(*) AS eligible_leases,
               count(*) FILTER (WHERE decision = 'renewed' AND decided_on <= %(as_of)s)
                   AS renewed_leases
        FROM analytics.metric_renewals
        WHERE property_id = ANY(%(properties)s) AND starts_on <= %(as_of)s
            AND expires_on > %(as_of)s AND expires_on <= %(as_of)s + %(window_days)s
            AND (decision <> 'cancelled' OR decided_on > %(as_of)s)
    """,
    "get_make_ready": """
        SELECT count(DISTINCT unit_id) FILTER (WHERE open_vacant) AS open_units,
               avg(open_days) FILTER (WHERE open_vacant) AS avg_open_days,
               count(*) FILTER (WHERE completed_cycle) AS completed_cycles,
               avg(completed_days) FILTER (WHERE completed_cycle) AS avg_completed_days
        FROM analytics.metric_make_ready
        WHERE property_id = ANY(%(properties)s) AND as_of = %(as_of)s
    """,
}

UNITS = {
    "get_occupancy": {"occupied_units": "units", "rentable_units": "units", "occupancy_pct": "%"},
    "get_delinquency": {"due_charges": "charges", "unpaid_charges": "charges",
                        "due_cents": "USD cents", "unpaid_cents": "USD cents"},
    "get_renewals": {"eligible_leases": "leases", "renewed_leases": "leases", "renewal_pct": "%"},
    "get_make_ready": {"open_units": "units", "avg_open_days": "days",
                       "completed_cycles": "cycles", "avg_completed_days": "days"},
}


def rounded(value):
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if value is not None else None


def rate(numerator, denominator):
    return rounded(Decimal(100 * numerator) / denominator) if denominator else None


class MetricReader:
    def __init__(self, dsn):
        self.dsn = dsn

    def fixture_identity(self):
        try:
            with self._connect() as connection:
                return self._identity(connection)
        except psycopg.Error:
            raise MetricUnavailable("Metric database unavailable") from None

    def catalog(self):
        try:
            with self._connect() as connection:
                dataset = self._identity(connection)
                rows = connection.execute("SELECT property_id, region FROM analytics.metric_properties")
                return dataset, {row["property_id"]: row["region"] for row in rows}
        except psycopg.Error:
            raise MetricUnavailable("Metric catalog unavailable") from None

    def fixture_hash(self):
        try:
            with self._connect() as connection:
                self._identity(connection)
                return connection.execute("SELECT fixture_sha256 FROM analytics.metric_identity").fetchone()["fixture_sha256"]
        except psycopg.Error:
            raise MetricUnavailable("Metric fixture identity unavailable") from None

    def _connect(self):
        if not self.dsn:
            raise MetricUnavailable("Metric database unavailable")
        return psycopg.connect(self.dsn, connect_timeout=3, options="-c statement_timeout=3000", row_factory=dict_row)

    @staticmethod
    def _identity(connection):
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        if connection.execute("SELECT current_user AS role").fetchone()["role"] != "propintel_reader":
            raise MetricUnavailable("Metric database role rejected")
        row = connection.execute("SELECT identity FROM analytics.metric_identity").fetchone()
        if not row:
            raise MetricUnavailable("Metric dataset unavailable")
        return row["identity"]

    def call(self, name, arguments):
        if name not in TOOL_TYPES:
            raise ValueError("Unknown metric")
        filters = TOOL_TYPES[name][0].model_validate(arguments)
        params = filters.model_dump()
        try:
            with self._connect() as connection:
                dataset = self._identity(connection)
                coverage = connection.execute("""
                    SELECT p.property_id, c.as_of IS NOT NULL AS observed
                    FROM analytics.metric_properties p
                    LEFT JOIN analytics.metric_coverage c
                        ON c.property_id = p.property_id AND c.as_of = %(as_of)s
                    WHERE (%(property_id)s::text IS NULL OR p.property_id = %(property_id)s)
                      AND (%(region)s::text IS NULL OR p.region = %(region)s)
                    ORDER BY p.property_id
                """, params).fetchall()
                if not coverage:
                    reason = "unknown_scope"
                elif not all(row["observed"] for row in coverage):
                    reason = "missing_snapshot"
                else:
                    reason = None
                values = {} if reason else connection.execute(
                    QUERIES[name], params | {"properties": [row["property_id"] for row in coverage]}
                ).fetchone()
        except psycopg.Error:
            raise MetricUnavailable("Metric database unavailable") from None

        if reason is None and name == "get_occupancy":
            values["occupancy_pct"] = rate(values["occupied_units"], values["rentable_units"])
        elif reason is None and name == "get_renewals":
            values["renewal_pct"] = rate(values["renewed_leases"], values["eligible_leases"])
        elif reason is None and name == "get_make_ready":
            for field in ("avg_open_days", "avg_completed_days"):
                values[field] = rounded(values[field])
        payload = {
            "metric": name, "dataset": dataset, "filters": filters.model_dump(mode="json"),
            "status": "unknown" if reason else "observed", "reason": reason,
            "values": values, "units": UNITS[name],
        }
        return MetricResult(**payload, evidence_id=evidence_id(payload))


def evidence_id(payload):
    digest = sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:24]
    return f"ev-{digest}"
