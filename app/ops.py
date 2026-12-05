"""Run tracking for the AI analyst: one row per question that reached the model, and a summary for /api/ops.

A run row holds no question text and no session id, only counts, cost, timing and tool names,
so the summary can be shown publicly.
"""
import json
from datetime import timezone
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

MICRO = 1_000_000


def _connect(dsn):
    return psycopg.connect(dsn, connect_timeout=3, options="-c statement_timeout=3000")


def record_run(dsn, status, latency_ms, usage, tools, trace_id=None, error=None, proposals=0):
    """Save one run. Losing a run row must never break an answer, so database errors are swallowed."""
    try:
        with _connect(dsn) as conn:
            conn.execute(
                "INSERT INTO app.ai_runs (run_id, trace_id, status, error, latency_ms, model_calls, tool_calls, "
                "input_tokens, output_tokens, cost_micro, tools, proposals) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (uuid4(), trace_id, status, (error or None) and str(error)[:120], max(0, int(latency_ms)),
                 usage.model_calls, usage.tool_calls, usage.input_tokens, usage.output_tokens, usage.cost_micro,
                 Jsonb(list(tools), dumps=json.dumps), proposals))
        return True
    except psycopg.Error:
        return False


def _period(conn, since):
    totals = conn.execute(
        "SELECT count(*), coalesce(sum(cost_micro), 0), "
        "percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms), "
        "percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms), coalesce(sum(proposals), 0) "
        "FROM app.ai_runs WHERE created_at >= %s", (since,)).fetchone()
    statuses = dict(conn.execute(
        "SELECT status, count(*) FROM app.ai_runs WHERE created_at >= %s GROUP BY status", (since,)).fetchall())
    tools = conn.execute(
        "SELECT t.name, count(*) FROM app.ai_runs r, jsonb_array_elements_text(r.tools) AS t(name) "
        "WHERE r.created_at >= %s GROUP BY t.name ORDER BY count(*) DESC, t.name LIMIT 5", (since,)).fetchall()
    runs, cost, p50, p95, proposals = totals
    return {
        "runs": runs,
        "run_cost_usd": cost / MICRO,
        "latency_ms": {"p50": None if p50 is None else round(p50), "p95": None if p95 is None else round(p95)},
        "status": {s: statuses.get(s, 0) for s in ("answered", "tables_only", "budget_exhausted", "failed")},
        "proposals": proposals,
        "top_tools": [{"tool": name, "calls": count} for name, count in tools],
    }


def summary(dsn, config, now):
    """Today's and this month's runs (UTC), and what the budget has spent against its caps.

    spent_usd comes from the budget table, so it counts every call the cap counts (eval runs too).
    run_cost_usd is only the app questions recorded in app.ai_runs."""
    now = now.astimezone(timezone.utc)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = day_start.replace(day=1)
    with _connect(dsn) as conn:
        today, month = _period(conn, day_start), _period(conn, month_start)
        # What the cap actually counts: every reserved and settled call, including eval runs.
        spent = dict(conn.execute(
            "SELECT period_kind, spent_micro + reserved_micro FROM app.ai_budget "
            "WHERE (period_kind, period_start) IN (('day', %s), ('month', %s))",
            (day_start.date(), month_start.date())).fetchall())
    today["spent_usd"] = spent.get("day", 0) / MICRO
    month["spent_usd"] = spent.get("month", 0) / MICRO
    today["cap_usd"] = float(config.daily_usd) if config.daily_usd is not None else None
    month["cap_usd"] = float(config.monthly_usd) if config.monthly_usd is not None else None
    return {"today": today, "month": month}
