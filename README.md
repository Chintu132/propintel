# PropIntel

**Which apartment communities need attention this month, why, and what should we do first?** PropIntel answers that for a regional manager, with the evidence behind every number.

**Live demo: https://propintel-elfvf4d5na-uc.a.run.app/** (the latest deployed release, which can be behind this repository)

All data is synthetic. The portfolio, "Northwind Residential", is fictional: 24 communities, 5,446 units and 18 months, from January 2025 to June 2026.

## The problem

Regional managers rebuild the same spreadsheet every month: occupancy, late rent, renewals, and a guess at what went wrong. Averaging percentages gives wrong totals, and a number without a definition starts arguments. PropIntel works out every figure one way, in SQL, and shows how.

## What it does

**1. Finds the communities that need attention.** Fixed rules explain each flag in plain English. No AI is involved.

![Portfolio dashboard](docs/screenshots/dashboard-desktop.png)

**2. Says what to do first.** Each community is compared with its five closest peers. Gaps become ranked actions with the arithmetic shown, and a person approves or rejects each one.

![Recommended actions for one community](docs/screenshots/actions-desktop.png)

**3. Sorts resident tickets.** Safety rules catch possible emergencies first, then a small trained model picks the category. Anything unsure goes to a person.

![Ticket triage](docs/screenshots/triage-desktop.png)

**4. Answers questions with evidence.** The AI analyst can't write SQL. It calls the same functions as the dashboard, and code checks every number in its answer. If a number fails the check twice, you get the data tables instead. Ready-made analyses work without AI.

![A ready-made analysis, with live AI switched off](docs/screenshots/ask-desktop.png)

There is also a [monthly report](docs/screenshots/report-desktop.png) to print or download, and an AI Health page with speed, cost and failed checks. Everything works at phone width.

## Results

Each result comes from a command in this repository.

| What was measured | Result | Source |
| --- | --- | --- |
| Emergencies marked urgent, 200 synthetic test tickets | 56 of 56, with 48 false alarms among the 144 other tickets | [Triage report](eval/reports/triage.md) |
| Ticket category (macro F1) | 0.79 for the full app. The trained model alone scored higher, 0.82 | [Triage report](eval/reports/triage.md) |
| Top action when one of a community's peers is removed | Unchanged in 35 of 35 cases | [Peer report](eval/reports/peers.md) |
| Spark Gold table against PostgreSQL | All 15,120 values match | [Lakehouse notes](docs/lakehouse.md) |
| MCP client against the web API | Same numbers and evidence ids for all 12 tools | `tests/test_mcp.py` |
| 40 golden questions with a real AI model | **Not run** | `python -m eval.run_live` |

## Architecture

```mermaid
flowchart LR
    Browser["Browser"] --> API["FastAPI"]
    API --> Layer["Analytics functions<br/>checked arguments, evidence ids"]
    Layer --> Views[("PostgreSQL views<br/>read-only role")]
    API --> Analyst["AI analyst"]
    Analyst --> Tools["12 read-only tools"]
    MCP["MCP client, such as Claude"] --> Tools
    Tools --> Layer
    Analyst --> Guard["Budget caps"]
    API --> Log[("Approvals and<br/>audit log")]
```

- The dashboard, the report, the analyst and [MCP clients](docs/mcp.md) all use the same functions, so they give the same numbers.
- Every AI call is reserved against a daily and a monthly cap first. When the money runs out, everything except live AI answers keeps working.
- A separate [lakehouse](docs/lakehouse.md) loads three invented property systems and a CRM through Bronze, Silver and Gold tables with PySpark and Delta Lake.

More detail: [architecture](ARCHITECTURE.md), [data dictionary](docs/data-dictionary.md), [deployment](docs/deployment.md), [CI](docs/ci.md).

## Limits

- The data, tickets, businesses and property systems are invented. Results on real tickets would probably be lower.
- The ticket labels were written and checked by AI, not by property staff.
- The triage result is the fifth scoring run on the same test set. The first caught 44 of 56 emergencies. The rules and training data were then widened without reading the missed tickets, but a new test set would be a fairer check.
- A third of the tickets that weren't emergencies were still marked urgent. That is the price of missing none in this test.
- "Gap to peer median" shows the size of a difference. It is not a promise of savings.
- Approving an action only records the decision. Nothing outside the app changes.
- The number check proves that a number is in the evidence. It doesn't prove that the sentence around it is right.
- The Databricks version has run on a Free Edition workspace with one user and one full load of synthetic data. It has not been used in production.
- Month-end data only, with no connection to a real property management system.

## Four stories to find

The data contains four situations a manager would want to catch. Start at the Portfolio tab for June 2026.

1. **Harbor Point (Lakeshore): rising delinquency.** Delinquency climbs month after month from the start of 2026, balances age into the 61 to 90 and 90+ day buckets, and collections slip. Open the community and run What changed from January to June.
2. **Cedar Commons (Metro North): slow make-readies.** Turn time rises sharply from March and the vacant-not-ready backlog keeps growing, pulling occupancy below the 91% watchlist floor. The make-ready backlog table shows units waiting for months.
3. **Willow Creek Flats (Southgate): renewals falling.** Steep renewal increases from January 2026 push renewal conversion sharply down, with more move-outs than move-ins and softer occupancy.
4. **Summit View (Southgate): occupancy bought with concessions.** Occupancy climbs from April to June, but concessions on new leases rise sharply and new-lease effective rent falls. A higher occupancy number is not automatically good news, and the What changed panel shows why.

## Run locally

Use Python 3.11 or newer with an activated virtual environment and Docker Compose. The default local database port is 55432.

PowerShell:

```powershell
docker compose up -d --wait db
python -m pip install -e '.[dev]'
python -m data.seed --reset-demo
$env:PROPINTEL_READER_DSN = 'postgresql://propintel_reader:propintel-local-reader@127.0.0.1:55432/propintel'
$env:PROPINTEL_WRITER_DSN = 'postgresql://propintel_writer:propintel-local-writer@127.0.0.1:55432/propintel'
python -m uvicorn app.main:app --host 127.0.0.1
```

bash:

```bash
docker compose up -d --wait db
python -m pip install -e '.[dev]'
python -m data.seed --reset-demo
export PROPINTEL_READER_DSN='postgresql://propintel_reader:propintel-local-reader@127.0.0.1:55432/propintel'
export PROPINTEL_WRITER_DSN='postgresql://propintel_writer:propintel-local-writer@127.0.0.1:55432/propintel'
python -m uvicorn app.main:app --host 127.0.0.1
```

Then open http://127.0.0.1:8000 for the app, or try [the catalog](http://127.0.0.1:8000/api/catalog) or `/api/rank?metric_id=delinquency_pct`. The seed takes a few seconds and can be run again at any time; it rebuilds the analytics tables and views and never touches database roles. Set `PROPINTEL_ADMIN_DSN` to seed a hosted database with a full connection string. The DSNs above are disposable local credentials.

## Tests

With the database running and the two connection strings set, run `python -m pytest -q`. For the browser tests, first run `python -m pip install -e '.[ui]'` and `python -m playwright install chromium`; without them those tests are skipped. The Spark tests run in Docker, as described in the [lakehouse notes](docs/lakehouse.md). The screenshots come from `python scripts/capture_screenshots.py http://127.0.0.1:8000`.

## API

| Endpoint | Purpose |
| --- | --- |
| `GET /api/catalog` | Regions, communities, months and the metric registry with definitions |
| `GET /api/metrics` | Metrics for a scope and month or range, optionally grouped by region or property |
| `GET /api/rank` | Best or worst communities (or regions) for one metric |
| `GET /api/trend` | Monthly trend for up to six metrics |
| `GET /api/compare` | Compare scopes in one month, or months for one scope |
| `GET /api/what-changed` | Driver changes between two months with plain-language findings |
| `GET /api/watchlist` | Rule-based flags with thresholds and month-over-month change |
| `GET /api/property/{id}` | One community: KPIs, trends, unit mix, expirations, make-ready queue |
| `GET /api/expirations` | Leases ending in the next 30, 60 or 90 days |
| `GET /api/peers/{id}`, `GET /api/actions` | Closest peers, and recommended actions with their arithmetic |
| `GET /api/partners/{id}` | Invented local businesses that fit the actions |
| `GET /api/triage/summary`, `/queue`, `/taxonomy` | Sorted tickets, the urgent and review queues, and the categories |
| `POST /api/triage/try` | Sort one message without storing it |
| `POST /api/ask` | Ask the AI analyst a question |
| `GET /api/ask/status`, `GET /api/recorded` | Whether live AI is on, and pinned answers |
| `GET`, `POST /api/proposals` | Proposed actions in this browser session, or draft one |
| `POST /api/proposals/{id}/decision` | Approve or reject a draft once |
| `GET /api/ai-health` | Latency, cost against the caps, failures and the latest evaluation |
| `GET /health` | Database readiness |

## Tech stack

Python, FastAPI, PostgreSQL, PySpark, Delta Lake, scikit-learn (training only), the MCP Python SDK, plain JavaScript with Chart.js, Docker, pytest, Playwright and GitHub Actions.

Designed & Developed by Laxmiprasad Nalgonda. [GitHub](https://github.com/Chintu132/propintel)
