# PropIntel

PropIntel is a property operations analytics app for multifamily portfolios. It answers the questions an asset or regional manager asks every month: how occupied are we, who is behind on rent, how are renewals going, which communities need attention, and what changed since last month. Every number comes from governed SQL, and every result carries an evidence id and the definition of each metric it used.

**Designed & Developed by Laxmiprasad Nalgonda.**

[Architecture](ARCHITECTURE.md) · [Data dictionary](docs/data-dictionary.md)

## The data

The demo portfolio is "Northwind Residential", entirely synthetic and fictional: 24 communities across three regions (Metro North, Lakeshore, Southgate), about 5,400 units, 18 month-ends from January 2025 to June 2026. The generator simulates every unit and lease (renewals, notices, move-outs, make-ready, leasing speed, concessions, down and model units), then builds a monthly resident ledger with aging buckets and service requests. It is deterministic, so everyone gets the same data.

## What the API offers

| Endpoint | Purpose |
| --- | --- |
| `GET /api/catalog` | Regions, communities, months and the metric registry with definitions |
| `GET /api/metrics` | Metrics for a scope and month or range, optionally grouped by region or property |
| `GET /api/rank` | Best or worst communities (or regions) for one metric |
| `GET /api/trend` | Monthly trend for up to six metrics |
| `GET /api/compare` | Compare scopes in one month, or months for one scope |
| `GET /api/what-changed` | Driver changes between two months with plain-language findings |
| `GET /api/watchlist` | Rule-based flags with thresholds and month-over-month change |
| `GET /api/property/{id}` | One community: KPIs, 12-month trends, unit mix, expirations, make-ready queue |
| `GET /api/expirations` | Leases ending in the next 30, 60 or 90 days |
| `GET /health` | Database readiness |

Roll-ups are always the sum of numerators over the sum of denominators, never an average of percentages. Bad requests return a 422 with a message that says what to change.

## Architecture and stack

FastAPI and psycopg read reviewed PostgreSQL views through a read-only role. Arguments are validated, ids are checked against the catalog, values are bound parameters, and SQL is built only from the metric registry. A separate role writes session-scoped traces. See the [architecture](ARCHITECTURE.md).

| Layer | Technology |
| --- | --- |
| Interface | HTML, CSS, JavaScript |
| API and analytics | Python, FastAPI, psycopg |
| Data | PostgreSQL with synthetic data and read-only views |
| Build and verification | Docker, Docker Compose, pytest, GitHub Actions |

## Run and test locally

Use Python 3.11 or newer with an activated virtual environment and Docker Compose. The default local database port is 55432.

```powershell
docker compose up -d --wait db
python -m pip install -e '.[dev]'
python -m data.seed --reset-demo
$env:PROPINTEL_READER_DSN = 'postgresql://propintel_reader:propintel-local-reader@127.0.0.1:55432/propintel'
$env:PROPINTEL_WRITER_DSN = 'postgresql://propintel_writer:propintel-local-writer@127.0.0.1:55432/propintel'
python -m uvicorn app.main:app --host 127.0.0.1
```

Then try [the catalog](http://127.0.0.1:8000/api/catalog) or `/api/rank?metric_id=delinquency_pct`. The seed takes a few seconds and can be run again at any time; it rebuilds the analytics tables and views and never touches database roles. Set `PROPINTEL_ADMIN_DSN` to seed a hosted database with a full connection string. The DSNs above are disposable local credentials. Run `python -m pytest -q` with the database running. Tests cover the generator, realism of the data, the planted stories, roll-up exactness, input validation, database permissions and the API. See the [CI guide](docs/ci.md) and [deployment guide](docs/deployment.md).
