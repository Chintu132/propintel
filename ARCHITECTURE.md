# PropIntel architecture

PropIntel turns property operations questions into reproducible PostgreSQL metrics over synthetic data.

```mermaid
flowchart LR
    Gen[Synthetic data generator] --> Facts[(Facts and dimensions)]
    Facts --> Views[Read-only views at property x month grain]
    Views --> Analytics[Analytics functions]
    Analytics --> API[FastAPI]
    API --> UI[Browser]
    API --> App[(App tables: AI budget and answered turns)]
    API --> Ops[(Ops tables: approvals, audit log, AI timings)]
    Analytics --> MCP[MCP server for local clients]
    Tickets[Synthetic tickets] --> Rules[Safety rules, then a small model] --> Inbox[(Ticket inbox)] --> Analytics
    Gen --> Feeds[Three property systems and a CRM] --> Lake[(Bronze, Silver, Gold in Delta Lake)]
    Lake -. compared in tests .-> Views
```

All data access goes through `app/analytics.py`. Each function validates its arguments, checks ids against the catalog, binds every value as a parameter and builds SQL only from the column names in the metric registry. Queries run through a read-only database role. A separate writer role can reach the `app` schema (the AI budget, per-session question counts and answered turns) and four tables in `ops` (proposed actions, their audit log and AI timings). It cannot read the analytics views or the tickets.

Every result holds its rows, the definitions of the metrics used, the dataset identity and an evidence id. The evidence id is a hash of the function name, the validated arguments, the dataset and the rows, so the same question on the same data always gives the same id.

## Tools, actions and AI records

`app/tools.py` defines each analytics tool once. The analyst's tool list and the [MCP server](docs/mcp.md) are built from it. The analyst's prompt and tool list are 14.9 KB together (13.1 KB before the triage, peer and action tools were added), against a limit of 48 KB for a whole request.

The analyst may draft one action with its answer. The code keeps the draft only if the action is on the allow-list (the playbook in `app/peers.py`) and it cites evidence from this question about that community. A person then approves or rejects it. A decision can be made once, and only from the browser session that owns the draft. Approval is recorded in `ops.action_audit`, which the app can add to but not change. Nothing outside the app happens.

Each question records its outcome, cost and the time of every model and tool call. These two tables (`ops.ai_run` and `ops.ai_call`) hold no question text and no session id, so the AI Health page can be public. Answered questions are kept separately in `app.ai_turns`, for follow-up questions.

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
| `app/` | API, analytics functions, AI budget and recorded answers |
| `data/`, `sql/` | Synthetic data generator, loader, schema, roles and read-only views |
| `lakehouse/` | PySpark and Delta pipeline with its own tests and image |
| `eval/` | Golden questions, triage test set and saved reports |
| `scripts/` | Screenshots, regression fixture and the release command |
| `tests/` | Generator, data realism, analytics, API, agent, MCP and permission tests |
| `.github/workflows/` | Test workflow |
