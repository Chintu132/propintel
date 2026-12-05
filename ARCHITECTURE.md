# PropIntel architecture

PropIntel turns property operations questions into reproducible PostgreSQL metrics over synthetic data.

```mermaid
flowchart LR
    Gen[Synthetic data generator] --> Facts[(Facts and dimensions)]
    Facts --> Views[Read-only views at property x month grain]
    Views --> Analytics[Analytics functions]
    Analytics --> API[FastAPI]
    API --> UI[Browser]
    API --> App[(App tables: AI budget, answered turns, approval queue, runs)]
    MCP[MCP server] --> Analytics
```

All data access goes through `app/analytics.py`. Each function validates its arguments, checks ids against the catalog, binds every value as a parameter and builds SQL only from the column names in the metric registry. Queries run through a read-only database role. A separate writer role can reach only the `app` schema (the AI budget, per-session question counts and answered turns); it cannot read the analytics views.

Every result holds its rows, the definitions of the metrics used, the dataset identity and an evidence id. The evidence id is a hash of the function name, the validated arguments, the dataset and the rows, so the same question on the same data always gives the same id.

## The AI analyst

The analyst is a small tool-calling loop (`app/agent.py`). It can call the eight analytics functions and one more tool, `propose_follow_up`. Every model call is reserved against the budget first (`app/budget.py`). Before an answer is shown, every number in it is checked against the tool results it cites (`app/grounding.py`); if the check fails twice, the visitor gets the exact tables instead of the text.

**Approval queue.** `propose_follow_up` takes a property, one of five fixed actions, a reason and the evidence ids the reason rests on. It is refused unless the property exists, the action is on the list, the evidence ids came from this question's tool calls, and every number in the reason is found in that evidence for that property. It also can't name a different property in the reason. At most three per question. Accepted proposals are saved in `app.ai_proposals` with the answered turn, as `pending`. Only the visitor's own session can approve or reject them, and the writer role can change only the decision columns. Approving records the decision and nothing else: no email, no task, no change to any data.

**Run tracking.** Every question that reaches the model leaves a row in `app.ai_runs` with its outcome (answered, tables only, budget exhausted, failed), latency, model and tool calls, tokens, cost and the tools used. It holds no question text and no session id, so `GET /api/ops` can show today's and this month's totals publicly: p50/p95 latency, outcome counts and the most used tools. Spend against the caps (`spent_usd`) comes from the budget table itself, so it also counts eval runs.

**Kill switch.** Live mode needs `PROPINTEL_ENABLE_LIVE_MODEL=1`, a key, a model and valid budget settings. Without them, or when the budget is used up, every question gets the deterministic analyses instead.

## MCP server

`app/mcp_server.py` exposes the catalog and the analytics functions over MCP (stdio), using the official MCP Python SDK. Each tool calls `Analytics.call`, so validation, the metric registry and the read-only role are shared with the app. It calls no model and has no proposal tool.

## Metrics

The metric registry defines each metric's id, label, unit (percent, dollars, count or days), direction, definition, numerator and denominator. The view `analytics.property_month` holds additive components for each community and month, so any roll-up is `sum(numerator) / sum(denominator)`. Examples:

| Metric | Rule |
| --- | --- |
| Occupancy | Occupied units, including units on notice, divided by rentable units |
| Delinquency | Unpaid balance at month end (current and former residents) divided by rent charged that month. `current_resident_delinquency_pct` and `former_resident_balance` split it |
| Leased | Occupied units not on notice, plus units already leased to the next resident (including pre-leased units on notice), divided by rentable units |
| Renewal conversion | Renewals divided by expiring leases whose outcome is known |
| Average turn time | Days from move-out to ready, summed, divided by make-readies completed |

Averages and rates that rest on a count (turn time, renewal conversion, renewal increase, service request time, new-lease rent) return that count as `n` in each row, and list the metric under `low_sample` when the count is too small to trust (for example, fewer than 3 make-readies completed). Trailing metrics such as the 3-month renewal conversion have no single value over a date range, so a ranged `metrics` call needs `by_month` (or one month).

Rates are empty when the denominator is zero. The [data dictionary](docs/data-dictionary.md) lists the tables and views.

## Repository map

| Path | Contents |
| --- | --- |
| `app/` | API, analytics functions, AI analyst, budget, approval queue, run tracking, MCP server and recorded answers |
| `data/`, `sql/` | Synthetic data generator, loader, schema, roles and read-only views |
| `eval/` | Golden questions, guardrail cases, live eval runner and saved results |
| `tests/` | Generator, data realism, analytics, API, permission, approval queue, run tracking, eval and MCP tests |
| `.github/workflows/` | Test workflow |
