# PropIntel

PropIntel gives property operations teams one place to check occupancy, unpaid balances, lease renewals, and vacant units awaiting make-ready work. Each result shows the reporting date, filters, units, and evidence behind the number. The demo covers 24 fictional communities across three regions from January through June 2026.

**Designed & Developed by Laxmiprasad Nalgonda.**

[Open the live demo](https://propintel-elfvf4d5na-uc.a.run.app/) · [Architecture](ARCHITECTURE.md) · [Data dictionary](docs/data-dictionary.md)

## What you can do

- Filter the portfolio by date, region, or community and inspect individual metric evidence.
- See which balances remain unpaid, which leases are due to expire, and which vacant units are still being prepared.
- Replay an evaluated question to see how the application links an answer to its source. Recordings identify the separate synthetic fixture used for evaluation. The public demo serves recorded answers alongside the interactive SQL dashboard.

## Screenshots

![PropIntel portfolio dashboard with date, region, and community filters and four operating metrics](docs/screenshots/dashboard.png)

![PropIntel recorded question showing a verified answer and its source evidence](docs/screenshots/recorded-evidence.png)

## Architecture and stack

The browser calls a FastAPI API. Four typed metric tools query PostgreSQL views with bound parameters. A read-only role supplies the metrics, and a separate role writes session-scoped traces. Each answer is tied to validated SQL evidence. See the [architecture](ARCHITECTURE.md) for metric definitions and the query flow.

| Layer | Technology |
| --- | --- |
| Interface | HTML, CSS, JavaScript |
| API and metric tools | Python, FastAPI, psycopg |
| Data | PostgreSQL with synthetic data and read-only metric views |
| Build and verification | Docker, Docker Compose, pytest, GitHub Actions |

## Run and test locally

Use Python 3.11 with an activated virtual environment and Docker Compose. The default local database port is 55432.

```powershell
docker compose up -d --wait db
python -m pip install -e '.[dev]'
python -m data.seed --reset-demo
$env:PROPINTEL_READER_DSN = 'postgresql://propintel_reader:propintel-local-reader@127.0.0.1:55432/propintel'
$env:PROPINTEL_WRITER_DSN = 'postgresql://propintel_writer:propintel-local-writer@127.0.0.1:55432/propintel'
python -m uvicorn app.main:app --host 127.0.0.1
```

Open [the local dashboard](http://127.0.0.1:8000/). The DSNs above use disposable local credentials. Run `python -m pytest -q` from another shell with the virtual environment active and the database running. Tests cover data integrity, metric calculations, input validation, database permissions, evidence grounding, and dashboard behavior. GitHub Actions runs the deterministic suite for pull requests. See the [CI guide](docs/ci.md) and [deployment guide](docs/deployment.md).
