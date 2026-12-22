"""What the AI Health page shows: latency, cost against the caps, failures and the latest evaluation.

It holds counts and timings only. No question or answer text is read or stored here.
"""
from decimal import Decimal
import json
from pathlib import Path
from uuid import uuid4

import psycopg

DAYS = 30
MICRO = Decimal(1_000_000)
EVALS = Path(__file__).with_name("eval_results.json")


def record(dsn, result):
    """Save one finished question: its outcome and how long each model and tool call took."""
    failures = sum(1 for step in result.steps if step.get("grounding") == "failed")
    run_id = uuid4()
    with psycopg.connect(dsn, connect_timeout=3, options="-c statement_timeout=3000") as conn:
        conn.execute("INSERT INTO ops.ai_run (run_id, status, grounding_failures, cost_micro) VALUES (%s, %s, %s, %s)",
                     (run_id, result.status, failures, result.usage.cost_micro))
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO ops.ai_call (run_id, kind, name, ms, error) VALUES (%s, %s, %s, %s, %s)",
                            [(run_id, t["kind"], t["name"][:80], t["ms"], t["error"]) for t in result.timings])


def summary(dsn, budget):
    """Numbers for the last 30 days, plus spending in the current day and month."""
    recent = f"created_at > now() - interval '{DAYS} days'"
    with psycopg.connect(dsn, connect_timeout=5, options="-c statement_timeout=3000") as conn:
        statuses = dict(conn.execute(f"SELECT status, count(*) FROM ops.ai_run WHERE {recent} GROUP BY 1").fetchall())
        failures = conn.execute(f"SELECT coalesce(sum(grounding_failures), 0) FROM ops.ai_run WHERE {recent}").fetchone()[0]
        calls = conn.execute(f"""
            SELECT kind, name, count(*), percentile_cont(0.5) WITHIN GROUP (ORDER BY ms),
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY ms), count(error)
            FROM ops.ai_call JOIN ops.ai_run USING (run_id) WHERE {recent} GROUP BY 1, 2 ORDER BY 1, 3 DESC, 2""").fetchall()
        day, month = budget._periods()
        spent = {kind: used for kind, used in conn.execute(
            "SELECT period_kind, spent_micro FROM app.ai_budget "
            "WHERE (period_kind, period_start) IN (('day', %s), ('month', %s))", (day, month))}
    config = budget.config
    usd = lambda micro: float(Decimal(micro) / MICRO)
    return {
        "days": DAYS, "questions": sum(statuses.values()), "by_status": statuses,
        "grounding_failures": int(failures), "tables_only": statuses.get("tables_only", 0),
        "tool_errors": sum(e for kind, *_, e in calls if kind == "tool"),
        "calls": [{"kind": k, "name": n, "calls": c, "p50_ms": round(p50), "p95_ms": round(p95), "errors": e}
                  for k, n, c, p50, p95, e in calls],
        "spend": [{"period": label, "spent_usd": usd(spent.get(kind, 0)), "cap_usd": float(cap) if cap else None}
                  for kind, label, cap in (("day", "Today (UTC)", config.daily_usd), ("month", "This month (UTC)", config.monthly_usd))],
        "evaluation": json.loads(EVALS.read_text(encoding="utf-8")),
    }
