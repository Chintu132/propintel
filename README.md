# PropIntel

PropIntel is a local property operations analytics project. PI01 establishes the FastAPI service, Postgres access roles, and session-scoped traces. The approved scope is in [ARCHITECTURE.md](ARCHITECTURE.md) and [TASKS.md](TASKS.md). Local setup uses Docker and Python 3.11.

From this directory in PowerShell, using an activated Python virtual environment:

```powershell
docker compose up -d --wait db
python -m pip install -e '.[dev]'
python -m data.seed --reset-demo
python -m pytest -q
$env:PROPINTEL_READER_DSN = 'postgresql://propintel_reader:propintel-local-reader@127.0.0.1:55432/propintel'
$env:PROPINTEL_WRITER_DSN = 'postgresql://propintel_writer:propintel-local-writer@127.0.0.1:55432/propintel'
python -m uvicorn app.main:app --host 127.0.0.1
```

Request `http://127.0.0.1:8000/health`. The endpoint returns HTTP 200 after both runtime roles pass readiness, or HTTP 503 when the database checks fail. The example passwords are for disposable local use. The tests use the local Compose database and a separate administrator for test setup. Set `PROPINTEL_DB_PORT` in the test shell if you override the local port.

Run `docker compose down` to stop the project while retaining local data. See [migration.md](docs/migration.md) for the transition from the original MVP and the review gates.

## Evaluation and CP2

The offline evaluation uses all 20 cases and the separate miniature database.
After following the [miniature database setup](docs/data-dictionary.md), run:

```powershell
$env:PROPINTEL_READER_DSN = 'postgresql://propintel_reader:propintel-local-reader@127.0.0.1:55433/propintel'
$env:PROPINTEL_WRITER_DSN = 'postgresql://propintel_writer:propintel-local-writer@127.0.0.1:55433/propintel'
python -m eval.run --all --mode offline --output '../propintel-cp2-offline.json'
```

The offline model exercises tool selection as scripted and checks the actual
SQL results against independent expected answers. Live evaluation measures
the provider's own tool selection and grounding. Relevant PRs require a
passing live report for their exact head commit. The PR test workflow has no
provider credentials and cannot publish the trusted status. A separate
[protected-base workflow](docs/cp2-trusted-ci.md) verifies owner-reviewed
evidence without loading PR code.

A separately authorized local evaluation requires a clean checkout and an
owner approval record outside the candidate repository. The record binds
`candidate_sha`, the dated `model`, exact `limits`, `max_usd`,
`input_usd_per_million` and `output_usd_per_million`. The runner checks the
effective configuration against that record before opening the provider.
The gate needs the same independently supplied approval and the trusted
report. A matching record confirms configuration. It does not authenticate
the owner or attest the machine that produced the report.

Live evaluation remains a separately authorized local operation. Hosted
branch protection and status publication still need owner setup and hosted
verification.

## Supported requests

Use one explicit reporting date and a known property ID, region ID, explicit
property-within-region intersection, or an explicit portfolio request.
Multiple point-in-time metrics can share those filters. Renewal windows
accept one future duration in days or weeks, from 1 to 90 calendar days.
The 30-day default applies only when the question omits a duration.
Lists, exclusions, fuzzy names, independent scopes in one question, relative
or multiple dates, and mixed-metric questions with an explicit renewal
window require clarification. Unsupported calendar units, ranges and
past-looking windows also require clarification. The endpoint returns
`insufficient_data` with a bounded reason and clarification where applicable.

For a straightforward single-metric question, the model selects the tool.
Once the tool returns its complete verified record, the server renders the
values, units and evidence IDs without a final model response. Requests
must use supported metric wording and fields. Unsupported projections
require clarification. Multi-metric questions still use model selections
that the server checks against the complete requested evidence.

Occupancy divides occupied rentable units by rentable units. Requests for
a total-inventory count or a different denominator receive clarification
before a model or SQL tool runs. A mixed-metric answer must include the
occupancy fields explicitly requested.
