# PropIntel AI — one-page revised architecture

**Goal:** Answer property operations questions with accurate, traceable SQL metrics. Deep skills: SQL semantic modeling and grounded function-tool calling. No RAG, policies, MCP, autonomous actions or generic recommendations. This replaces the old offline assistant architecture, not the existing Medallion-to-RAG project.

```mermaid
flowchart LR
  A[Synthetic Yardi-shaped tables] --> B[Seed and validation]
  B --> D[(Postgres facts and dimensions)]
  D --> S[Read-only SQL semantic views]
  S --> T[Four typed metric functions]
  T <--> F[FastAPI: OpenAI tool loop]
  F --> L[(Postgres agent steps)]
  U[Dashboard and question UI] <--> F
  E[Eval cases and expected answers] --> F
```

**Runtime:** Python/FastAPI, Postgres, OpenAI API, small HTML/JS frontend, Docker, GitHub Actions. Independent `propintel` repository, same lean stack as Pipeline Rescue. Use synthetic relational data with original names inspired by property/unit/tenant/lease/charges/payments/work-order concepts, not proprietary Yardi schema or extracts. Preserve original ZIP outside repo; rebuild only the revised paths. No Fabric dependency in MVP.

**Semantic layer:** Fixed deterministic snapshot and explicit `as_of` dates. `dim_property`, `dim_unit`, `dim_lease`; `fact_unit_status_daily`, `fact_receivable_snapshot`, `fact_lease_expiry`, `fact_make_ready` with declared grain and keys. Seed 24 fictional communities over six months, with smaller test fixtures containing edge cases. Parameterized, bounded read-only views/functions, dedicated SELECT-only database role; no model-generated SQL. Separate app role writes only its own traces. Join at documented grain; avoid multiplying units, receivables or leases. Scope by property/region/date; missing records are not silently treated as zero.

**Tools and definitions:** `get_occupancy`: occupied rentable units / rentable units at snapshot; exclude nonrentable units from both terms. `get_delinquency`: unpaid due amounts at as-of date after applied payments/credits, excluding future charges; return dollars and denominators. `get_renewals`: unique eligible leases expiring within requested future window; return eligible and renewed counts/rate, excluding cancelled leases and counting each lease once. `get_make_ready`: vacant units with open make-ready work, average days from vacancy to as-of date for open cases, optionally completed cycle time separately; exclude occupied units. Return counts, numerators/denominators, units, filters, date, and stable evidence IDs; null rate for zero denominator. These are demo definitions, not official Yardi accounting rules.

**Application paths:** Dashboard filters call the four typed tools directly and display SQL values, reporting dates, units, and evidence. The question endpoint uses a bounded model loop. It validates tool arguments and checks answer claims against observed evidence before rendering. Trace writes use a separate scoped database role. Recorded examples use a separate miniature fixture and include the historical run date and SHA. Public live questions remain pending atomic per-session and daily model-call caps. The local browser demo uses the disabled model setting by default.

**Eval:** 20 fixed questions, four per metric plus four cross-metric/edge/adversarial questions; run the entire eval against the hand-calculated miniature fixture database, never the 24-community demo dataset; independent gold values, not derived from the tool under test. Score correct metric, filter, date, numeric value and evidence; proposed gate 18/20 (90%), all critical safety cases pass and no regression below approved comparable baseline. Numeric tolerance: exact currency cents/counts and ≤0.01 percentage point for displayed percentages. Publish misses; no-key runs only validate offline behavior.

## Target folder structure
```
propintel/
  ARCHITECTURE.md  TASKS.md  README.md  STATUS.md  pyproject.toml  .env.example
  Dockerfile  compose.yml
  app/           # config, database, FastAPI, SQL tool functions, agent
  sql/           # schema, seed roles, semantic views
  data/          # deterministic generator, not real data
  app/static/    # HTML, JS, CSS
  eval/          # questions, expected answers, runner, baseline, reports
  tests/         # SQL, tool, agent, eval, UI tests
```
Deterministic tests run on PRs. The protected-base workflow checks relevant changes against a reviewed receipt and a passing live report for the exact PR head. Paid evaluation requires separate authorization and runs locally. The hosted target is a non-root Cloud Run container and a dedicated synthetic PostgreSQL database. The runtime uses verified TLS and separate reader and trace-writer roles. Public questions use recordings with the provider key unset and live access disabled. Hosted live questions require atomic per-session and daily spending limits before enablement.
