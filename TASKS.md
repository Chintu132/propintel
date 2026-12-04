# PropIntel AI — seven ordered revision tasks

Begin only after Pipeline Rescue release review and owner approval. Paths relative to the independent `propintel` repository root. Each task may append evidence to its own STATUS.md. Preserve original ZIP separately, not in public repo. New revision uses the specified clean layout rather than migrating the SQLite application in place. Run from project directory with activated Python env; `docker compose up -d db` before DB tests. Test commands describe future acceptance tests; none ran during planning. Run prior tests as well.

## PI01 — Revision foundation
Branch: `feat/pi-foundation`

Goal: inspect original ZIP, record what is reused (business ideas/data rules) and deliberately retired (SQLite/static assistant/policies); scaffold lean FastAPI/Postgres service.

Files: `pyproject.toml`, `.env.example`, `.gitignore`, `app/__init__.py`, `app/config.py`, `app/db.py`, `app/main.py`, `compose.yml`, `sql/001_schema.sql`, `docs/migration.md`, `tests/conftest.py`, `tests/test_foundation.py`, `.github/workflows/propintel.yml` (initial deterministic test workflow; extend in PI05).

Acceptance: deterministic tests run on every PR from the foundation task onward; clean setup, health with database readiness, separate read-only and trace-write roles, trace schema/session ownership; no old policy code, RAG or MCP dependency. Original backup unchanged. No old results presented as new. Plain-English migration note.

Test: `docker compose up -d db`; `python -m pip install -e ".[dev]"`; `python -m pytest -q tests/test_foundation.py`.

## PI02 — Synthetic data and validated facts
Branch: `feat/pi-synthetic-data`

Goal: generate realistic Yardi-shaped data with documented grain and reproducibility.

Files: `data/generate.py`, `data/seed.py`, `sql/002_property_facts.sql`, `tests/test_data.py`, `tests/fixtures/**`, `docs/data-dictionary.md`.

Acceptance: 24 fictional communities and six months, explicit date keys; unique property/unit/lease and fact grain; realistic occupied/nonrentable/vacant states, charges/credits/payments reflected in receivable snapshots, eligible renewal leases, open/completed make-ready work; repeat seed idempotent; reject duplicates/invalid states and orphan keys. Include zero denominator, missing snapshot, multi-payment, cancelled lease and multiple work-order edge cases. No proprietary schema/data. Known hand-calculated miniature fixture for tests and later eval.

Test: `python -m data.seed --reset-demo`; `python -m pytest -q tests/test_data.py`.

## PI03 — SQL semantic layer and four tools
Branch: `feat/pi-sql-tools`

Goal: implement stable metric definitions and scoped, read-only query functions.

Files: `sql/003_semantic_views.sql`, `app/metrics.py`, `app/tool_contracts.py`, `app/schemas.py`, `tests/test_metrics.py`, `tests/test_tool_security.py`, `docs/data-dictionary.md`.

Acceptance: occupancy ratio of sums, delinquency correct cents/as-of, unique eligible/renewed counts, make-ready vacant units and duration; test dates, region/property filtering, weighted aggregation, duplicates and zero denominators; missing data marked unknown; parameterized SELECT-only access, invalid args rejected, no arbitrary SQL; evidence IDs, filters, counts/units in tool results. Independent mini-fixture values match all four tools.

Test: `python -m pytest -q tests/test_metrics.py tests/test_tool_security.py`.

## PI04 — Plain tool-calling agent
Branch: `feat/pi-agent`

Goal: expose a real question endpoint that uses only four metric functions.

Files: `app/agent.py`, `app/model_client.py`, `app/trace.py`, `app/main.py`, `app/schemas.py`, `pyproject.toml`, `.env.example`, `tests/test_agent.py`, `tests/test_trace.py`.

Acceptance: bounded OpenAI loop; validate typed arguments; response numeric claims and evidence references match results; multiple tools supported; unsupported cause/recommendation/unsafe request gets honest insufficient-data response; no hallucinated metric; model failure explicit. Tool and model-call trace rows show correct grain and usage/latency/estimated cost. No key yields explicit model-unavailable state; PI06 handles recorded-trace fallback. No MCP, RAG or free-form SQL. Tests mock provider and cover injection/timeout/invalid arguments.

Test: `python -m pytest -q tests/test_agent.py tests/test_trace.py`.

## PI05 — Evaluation and CI gate
Branch: `feat/pi-eval-gate`

Goal: build independent question/answer suite and enforce numerical grounding.

Files: `eval/cases.json`, `eval/labels.json`, `eval/run.py`, `eval/score.py`, `eval/gate.py`, `eval/baseline.json` (after approval), `eval/reports/**`, `tests/test_eval.py`, `.github/workflows/propintel.yml`.

Acceptance: 20 fixed cases (four per metric, four edge/adversarial/cross-metric); run against the hand-calculated mini fixture DB seeded independently, never the 24-community demo dataset; assert fixture identity before evaluation; values derived independently from that fixture; verify metric/filter/date/evidence/numeric tolerance and abstention expectations; 18/20 plus all critical safety cases and no regression; full report with actual misses, usage and cost; save sanitized real eval traces with run date and commit SHA for hosted fallback. No live key = blocked live gate, not pass. CI tests deliberately failed/regressing/unsafe reports. Deterministic tests run on every PR. Live eval runs only on PRs changing agent/model-client code (`app/agent*`, `app/model_client.py`), prompts, tools (including MCP/adapters or SQL metric tools), eval data (including scenario evidence and mini-fixture data), or model configuration (including relevant changes to `app/config.py`), and on manual `workflow_dispatch`. An always-running gate checks the changed paths: irrelevant PRs may pass with live eval explicitly not required; relevant PRs must have a complete passing live result for the reviewed SHA, or fail closed. Test both paths and missing-result behavior. Run paid live eval only with approved budget.

Test: `python -m pytest -q tests/test_eval.py`; approved key/model: `python -m eval.run --all --mode live-model --output eval/reports/local.json`; `python -m eval.gate --report eval/reports/local.json`.

**STOP: checkpoint 2.** Claude must verify local agent + SQL + full eval before deployment.

## PI06 — Dashboard and container
Branch: `feat/pi-dashboard`

Goal: simple web interface and lean Docker image.

Files: `web/**`, `app/main.py`, `app/config.py`, `Dockerfile`, `.dockerignore`, `compose.yml`, `.env.example`, `tests/test_ui.py`, `tests/test_hosted_mode.py`, `app/demo_limits.py`, `app/model_client.py`, `app/agent.py`, `app/db.py`, `sql/004_demo_limits.sql`, `web/recordings/**` (sanitized real eval traces only).

Acceptance: four KPIs, property/date filters, natural-language query, evidence and agent step trace; dashboard and agent use same semantic layer; no generic recommendations, policy citations or action queue. Hosted live model is ON by default when a server-side key and approved usage budget are available, using a pinned small model. Enforce hard app-side per-session run and global daily model-call caps (atomic Postgres counters, including concurrent requests); bound calls/tokens per run. No demo token. If either cap is reached or no key is configured, show sanitized recorded traces from real eval runs, explicitly labeled recorded, with run date and commit SHA; never present them as a fresh response. If no such recording exists, say unavailable. Never include answer keys or credentials in runtime recordings. Keep dashboard SQL active; recordings show the mini-fixture context and are not fresh answers about the demo dataset. Test default live mode, no-key/cap fallback, provenance labels, session isolation and concurrent hard-cap enforcement; no DB or model keys in frontend. Docker runs, health and browser smoke tested.

Test: `docker compose up -d --build --wait`; `python -m pytest -q tests/test_ui.py tests/test_hosted_mode.py`.

## PI07 — Documentation and release handoff
Branch: `feat/pi-release-docs`

Goal: package verified revision, plain English README, demo and resume evidence; deploy only after approval.

Files: `README.md`, `docs/demo.md`, `docs/resume-evidence.md`, `docs/deployment.md`, `eval/reports/**`, `tests/test_release.py`, `render.yaml` (only if approved).

Acceptance: clearly explain SQL metric definitions, demo data vs mini-fixture eval, exact setup, actual live eval/test results and limitations, live model vs recorded traces; own README and verified live link or Not deployed; compare to old MVP without pretending old tests cover revision; verify exact release SHA, secrets absent, working local demo. Owner approves hosting before publishing; verify HTTPS and browser UI against actual URL, or record blocked. Claude checkpoint 3 reviews docs and claims. Private study guide outside public repo.

Test: `python -m pytest -q`; `python -m eval.gate --report eval/reports/local.json`; `python -m pytest -q tests/test_release.py`; after approved deployment, `python -m pytest -q tests/test_release.py -m hosted` with `DEMO_BASE_URL` set.
