# PropIntel

PropIntel is a local property operations analytics project. PI01 establishes the FastAPI service, Postgres access roles, and session-scoped traces. The approved scope is in [ARCHITECTURE.md](ARCHITECTURE.md) and [TASKS.md](TASKS.md). Local setup uses Docker and Python 3.11.

From this directory in PowerShell, using an activated Python virtual environment:

```powershell
docker compose up -d --wait db
python -m pip install -e '.[dev]'
python -m pytest -q
$env:PROPINTEL_READER_DSN = 'postgresql://propintel_reader:propintel-local-reader@127.0.0.1:55432/propintel'
$env:PROPINTEL_WRITER_DSN = 'postgresql://propintel_writer:propintel-local-writer@127.0.0.1:55432/propintel'
python -m uvicorn app.main:app --host 127.0.0.1
```

Request `http://127.0.0.1:8000/health`. The endpoint returns HTTP 200 after both runtime roles pass readiness, or HTTP 503 when the database checks fail. The example passwords are for disposable local use. The tests use the local Compose database and a separate administrator for test setup. Set `PROPINTEL_DB_PORT` in the test shell if you override the local port.

Run `docker compose down` to stop the project while retaining local data. See [migration.md](docs/migration.md) for the transition from the original MVP and the review gates.
