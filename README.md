# PropIntel

PropIntel helps a property operations manager review occupancy, unpaid balances, upcoming renewals, and vacant-unit make-ready work. The dashboard runs over 24 fictional communities and covers January through June 2026. Each metric exposes its reporting date, filters, units, and SQL evidence identifier. The [architecture](ARCHITECTURE.md) describes the data and access boundaries.

[Try the public PropIntel demo](https://propintel-elfvf4d5na-uc.a.run.app/). Select a region and community, inspect the four metrics, or choose **Recordings** to replay an evaluated question.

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

Open [the local dashboard](http://127.0.0.1:8000/). Choose a property or region and a reporting date, then inspect the metric evidence. Explore the recorded questions without a provider key. Their provenance identifies the earlier candidate and the separate miniature fixture.

The `/health` endpoint returns HTTP 200 after both runtime roles pass readiness, or HTTP 503 when the database checks fail. The example passwords are for disposable local use. The tests use the local Compose database and a separate administrator for test setup. Set `PROPINTEL_DB_PORT` in the test shell if you override the local port.

Run `docker compose down` to stop the project while retaining local data. See [migration.md](docs/migration.md) for the transition from the original MVP and the review gates.

## Container

Build the image with `docker build -t propintel:v1 .`. It serves the app on
`PORT` (8000 by default) as a non-root user. Apply the SQL and synthetic
seed as an operator before starting the app. Use dedicated reader and
writer DSNs, verified TLS for a remote database, and keep administrator
credentials outside the runtime. Keep `PROPINTEL_ENABLE_LIVE_MODEL=0`
for the recorded demo. Check `/health` before routing traffic.

The hosted candidate `5af30ea` passed 189 offline tests and the
independently verified 20/20 live evaluation. Browser checks confirmed
SQL-backed filters, recorded answers, and unavailable live questions.
The public service uses a dedicated synthetic Neon database with the
model key unset.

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

## V2 backlog

- Rankings across comparable properties with explicit coverage and tie rules.
- Trends on fixed reporting intervals with missing snapshots visible.
- Period and peer comparisons with consistent denominators and scope.
- Cross-metric investigations with evidence and coverage for each conclusion.
- Claude and Gemini integrations behind the same validated tool and evaluation boundaries.
