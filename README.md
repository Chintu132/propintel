# PropIntel

Multifamily operations intelligence. PropIntel answers the questions an asset or regional manager asks every month: how occupied are we, who is behind on rent, how are renewals going, which communities need attention, and what changed since last month.

**Live demo: https://propintel-elfvf4d5na-uc.a.run.app/**

All data is synthetic. The demo portfolio, "Northwind Residential", is fictional: 24 communities in three regions, about 5,400 units, 18 month-ends from January 2025 to June 2026.

## The problem

Portfolio managers lose time every month rebuilding the same view in spreadsheets: occupancy and delinquency roll-ups, a list of communities that slipped, and an explanation of why. Averaging percentages across communities gives wrong portfolio numbers, and a number without a definition invites arguments. PropIntel computes every figure from governed SQL, rolls up as total numerators over total denominators, and shows the definition and evidence behind what it reports.

## What you can do

**Portfolio.** Pick a month and see occupancy, leased, delinquency, collections, renewal conversion, turn time and new-lease rent with month-over-month change, an 18-month trend you can switch by measure or split by region, a region comparison, a sortable table of all communities, and a "Needs attention" list that explains each flag in plain English.

![Portfolio dashboard](docs/screenshots/dashboard-desktop.png)

**Community.** Open any community for its KPIs against the portfolio, trend charts, a "What changed" panel for any two months, unit mix, lease expirations for the next 30, 60 and 90 days, and the make-ready backlog.

![Community page](docs/screenshots/property-desktop.png)

**Ask.** Ask a question in plain English, or run a ready-made analysis (needs attention, rank communities, what changed, compare regions). Answers come with a chart, the evidence table and metric definitions. The analysis buttons use no AI and always work. When a next step follows from the numbers, the analyst can propose a follow-up (for example "review delinquent accounts at Harbor Point"). Proposals wait in an approval queue: you approve or reject them, and nothing is done on the analyst's say-so.

![Ask](docs/screenshots/ask-desktop.png)

**Report.** A monthly operations report for any month: summary, key measures against the prior month, needs-attention list, strongest and weakest communities, and notable changes. Print it to PDF or download it as markdown.

![Monthly report](docs/screenshots/report-desktop.png)

The interface works down to phone width.

<p>
<img src="docs/screenshots/dashboard-mobile.png" alt="Dashboard on a phone" width="240">
<img src="docs/screenshots/report-mobile.png" alt="Report on a phone" width="240">
</p>

## Four stories to find

The data contains four situations a manager would want to catch. Start at the Portfolio tab for June 2026.

1. **Harbor Point (Lakeshore): rising delinquency.** Delinquency climbs month after month from the start of 2026, balances age into the 61 to 90 and 90+ day buckets, and collections slip. Open the community and run What changed from January to June.
2. **Cedar Commons (Metro North): slow make-readies.** Turn time rises sharply from March and the vacant-not-ready backlog keeps growing, pulling occupancy below the 91% watchlist floor. The make-ready backlog table shows units waiting for months.
3. **Willow Creek Flats (Southgate): renewals falling.** Steep renewal increases from January 2026 push renewal conversion sharply down, with more move-outs than move-ins and softer occupancy.
4. **Summit View (Southgate): occupancy bought with concessions.** Occupancy climbs from April to June, but concessions on new leases rise sharply and new-lease effective rent falls. A higher occupancy number is not automatically good news, and the What changed panel shows why.

## Architecture

```mermaid
flowchart LR
    Browser["Browser<br/>HTML, CSS, JavaScript"] --> API["FastAPI"]
    API --> Layer["Governed analytics layer<br/>validated arguments, bound parameters"]
    Layer --> Views[("PostgreSQL views<br/>read-only role")]
    API --> Analyst["AI analyst"]
    Analyst --> Layer
    Analyst --> Guard["Budget guard<br/>daily, monthly and per-session caps"]
    Analyst --> Queue[("Approval queue<br/>proposals wait for a person")]
    Analyst --> Runs[("Run tracking<br/>cost, latency, outcomes")]
    MCP["MCP server<br/>Claude Desktop and other clients"] --> Layer
```

The dashboard, the report, the AI analyst and the MCP server all read through the same analytics layer. The analyst never writes SQL; it calls the same validated functions and every number in an answer traces back to an evidence id. A budget guard in Postgres caps live AI use, and when it is reached the rest of the app keeps working. The only thing the analyst can write is a proposal, and a proposal only records a suggestion until a person decides on it. See the [architecture notes](ARCHITECTURE.md) and the [data dictionary](docs/data-dictionary.md).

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
| `POST /api/ask` | Ask the AI analyst a question |
| `GET /api/proposals` | Follow-ups the analyst proposed in your session, newest first |
| `POST /api/proposals/{id}/decision` | Approve or reject a pending proposal (`{"decision": "approve"}`); it only records the decision |
| `GET /api/ops` | AI use today and this month: spend against the caps (`spent_usd`, from the budget table, eval runs included), p50/p95 latency, outcomes, most used tools |
| `GET /health` | Database readiness |

## Tech stack

| Layer | Technology |
| --- | --- |
| Interface | HTML, CSS, JavaScript modules, Chart.js 4.4.7 bundled with the app (no build step, no CDN) |
| API and analytics | Python, FastAPI, psycopg |
| Data | PostgreSQL with deterministic synthetic data and read-only views |
| Build and verification | Docker, Docker Compose, pytest, Playwright, GitHub Actions |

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

## Use it from Claude Desktop (MCP)

PropIntel also runs as an MCP server, so Claude Desktop or any other MCP client can query the portfolio directly. It exposes the catalog and the same analytics tools the analyst uses (metrics, rank, trend, compare, what changed, watchlist, community profile, lease expirations). It uses the read-only database role, calls no model of its own and never spends the AI budget. It is read-only on purpose: proposals stay in the app, next to the person who approves them.

Install it with the MCP extra and point it at the read-only connection string:

```bash
python -m pip install -e '.[mcp]'
PROPINTEL_READER_DSN='postgresql://propintel_reader:propintel-local-reader@127.0.0.1:55432/propintel' python -m app.mcp_server
```

To add it to Claude Desktop, put this in `claude_desktop_config.json` (use the full path to the Python in your virtual environment), then restart Claude Desktop:

```json
{
  "mcpServers": {
    "propintel": {
      "command": "C:/path/to/propintel/.venv/Scripts/python.exe",
      "args": ["-m", "app.mcp_server"],
      "env": {
        "PROPINTEL_READER_DSN": "postgresql://propintel_reader:propintel-local-reader@127.0.0.1:55432/propintel"
      }
    }
  }
}
```

Then ask something like "Using PropIntel, which communities need attention this month and why?".

## Evals

`eval/golden.json` holds 25 operator questions (5 of them follow-ups). Their expected numbers are worked out from the analytics layer at run time, never typed in by hand. `eval/guardrails.json` holds cases the analyst should refuse or handle safely: prompt injection, off-topic questions, real companies, months outside the data, requests to take an action, and requests for SQL or secrets.

- In CI, a scripted model runs all 25 golden questions through the whole pipeline (tools, grounding check, evidence) at no cost, and the scoring code for tool choice and guardrails is tested.
- Against a real model, `python -m eval.run_live` reports accuracy (all key numbers present), grounding rate, tool choice (called every expected tool), guardrail pass rate, model calls and cost. Every call is reserved against the same daily and monthly caps as the app. Each run is saved to `eval/results/` so scores can be compared over time. `--set golden` or `--set guardrails` runs one set; `--list` shows the questions and spends nothing.

## Tests

Run `python -m pytest -q` with the database running. Tests cover the data generator, realism of the data, the four stories, roll-up exactness, input validation, database permissions, the API, the approval queue (bad or ungrounded proposals are refused, only the visitor's own session can decide, the writer role can change only the decision), run tracking, the eval scoring and the MCP server. A browser smoke test (portfolio, community, Ask, report download, phone width) runs when Playwright and a Chromium or Chrome browser are installed and is skipped otherwise: `python -m pip install -e '.[ui]'` and `python -m playwright install chromium`. Set `PROPINTEL_CHROME` to use an existing browser. The screenshots above come from `python scripts/capture_screenshots.py http://127.0.0.1:8000`. See the [CI guide](docs/ci.md) and [deployment guide](docs/deployment.md).

## Limitations

- The data is synthetic and the portfolio is fictional. Nothing here reflects a real company.
- Watchlist thresholds are sensible starting points, not tuned to any real portfolio.
- Live AI answers are capped by budget and by a per-session question limit so the public demo stays free to run. When a cap is reached, the analysis buttons still work.
- Month-end data only: there is no daily view, and no integration with a property management system.

Designed & Developed by Laxmiprasad Nalgonda. [GitHub](https://github.com/Chintu132/propintel)
