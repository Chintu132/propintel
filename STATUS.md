# PropIntel status

## PI01 — Revision foundation

Owner authorized PI01 on `feat/pi-foundation`. Implemented and locally verified on December 3, 2026. The files are in a separate local repository on the named branch. No commit or remote push was made.

The targeted search inspected 111 ZIP inventories in Desktop, Downloads, and Documents/Codex, plus available portfolio folders, source names and Git configurations. The three ZIPs with PropIntel entries contained Markdown planning material. No executable original MVP or PropIntel Git remote was located. CP1 calls for a clean revision, so implementation proceeded using its approved requirements. See [migration.md](docs/migration.md) for what carries forward and the limits of comparison with the original MVP.

| Local verification | Result |
| --- | --- |
| Fresh virtual environment and editable install with development dependencies | Passed. `pip check` reported no broken requirements. |
| Fresh local Compose database using cached Postgres 17.12 | Healthy. Database published only on `127.0.0.1:55432`. |
| `python -m pytest -q` against the real database | 9 passed in 1.78 seconds. |
| HTTP smoke with Uvicorn and database ready | 200 with `{"status":"ready"}`. |
| Health check after stopping the database | 503 with `{"status":"not_ready"}`. The local volume was retained. |
| Deterministic pull-request job | Configured. Equivalent install, Compose readiness and test commands passed locally. GitHub-hosted CI awaits the first PR. |
| Existing orchestrator suite with fake providers | 46 passed in 184 seconds using its documented `python -B -m unittest discover -s poc_tests` command. |

Tests exercised the required runtime identities, an explicitly granted analytics view, blocked reads from its backing table, blocked writes and schema changes, append-only traces, denied cross-session reads and writes, and transaction-local scope cleanup. The writer's session context must be bound to a trusted application session when later tasks add trace handling.

Codex built PI01 directly. The workflow uses the verified orchestrator practices of bounded scope, deterministic evidence and separate review and approval records. CP2 and CP3 remain manual independent review gates. Each needs evidence for the exact candidate and separate owner authorization for the next transition.

**Next task:** PI02 on `feat/pi-synthetic-data`. Implement 24 fictional communities across six months, explicit fact grain and date keys, validated relationships and an idempotent seed. Add an independently hand-calculated miniature fixture for deterministic tests and subsequent evaluation. No missing MVP dependency blocks PI02.

## PI02 — Synthetic data and validated facts

Implemented 24 fictional communities with 181 observed dates each. A separate miniature fixture covers missing data, zero denominators, partial payments and credits, future charges, cancelled renewals, and multiple work orders per vacancy. The real Postgres tests check keys and constraints, source-to-snapshot balances, fixture isolation and reproducible content after a repeat seed. The full suite passed **21 tests in 20.93 seconds**, including PI01. The demo seed command completed successfully.

## PI03 — SQL semantic layer and four tools

The four parameterized tools matched independently worked answers, including weighted aggregation, scoped dates, renewal boundaries, observed zeros and unknown coverage. The reader can select the reviewed views only. The tests rejected extra SQL inputs, invalid dates and windows, direct base-table access, writes, and administrator credentials in the metric reader. **35 tests passed in 17.81 seconds** against local Postgres.

## PI04 — Bounded question endpoint

The question endpoint accepts a short query, calls at most three model turns and four typed SQL tools, validates every returned claim against observed tool evidence, and writes append-only usage and outcome traces. Model execution requires explicit opt-in, a key and an approved model. **46 tests passed in 21.37 seconds** against local Postgres with fake models or a mocked HTTP transport. Live model calls were zero.

## PI05 — Evaluation and CP2 hold

- **Local acceptance:** 62 tests passed in 24.88 seconds. The full offline suite matched 20 hand-authored answers against an independently seeded miniature database. Gate tests reject missing or stale evidence, failed critical cases, score regressions and unapproved cost estimates. Deterministic GitHub CI is configured. The hosted workflow has not run.
- **Live acceptance:** Pending. No live credential or spend was authorized. No approved live baseline exists. Relevant changes fail the gate without a complete passing live report for the exact candidate SHA.
- **Work and usage:** Codex built directly in the local repository. Approximately 16 minutes elapsed through implementation and the final regression pass. No additional owner intervention was required. Verified orchestrator practices used were bounded task scopes, evidence tied to local Git commits, deterministic checks and manual approval gates. There were zero orchestrator worker launches and zero live provider requests. Codex session token usage and account credits were not observable.
- **CP2 transition:** Review the exact candidate and test evidence. Separately authorize any live evaluation budget and model. CP2 requires passing live evidence, a manual independent review and distinct owner approval before PI06. No push, deployment or purchases were made.

## CP2 remediation — offline only

The owner accepted REVISE and authorized local remediation from
`dc9648a860411cb4373e720047329416d8a20f9a`. The original 15/20 live report,
archive, questions, labels and fixture remain historical evidence. The
approved review findings in the handoff and the five recorded failures
defined the remediation.

- The four tools share a catalog resolver. It normalizes case, repairs a
  lone misrouted ID only when the question and catalog disambiguate it, and
  preserves explicit intersections, the reporting date and the renewal
  window. Typed IDs or clear catalog matches are supported. Fuzzy name
  matching and date or scope comparisons are outside the resolver's scope.
- Final model replies select evidence IDs and fields. The server renders
  verified values and units. The answer path rejects extra values, forged
  IDs, duplicate claims and mismatched evidence. The trace records finite
  validation codes. The original `occ-h` completion text was not retained.
- The live gate keeps 18/20, all critical checks and any approved comparable
  baseline. It reconciles database trace rows, exact result bindings, the
  approved and reported model, request and token caps, estimated usage and
  cost. It records the prompt, fixture, cases and labels hashes. The seed
  fingerprint identifies fixture input. It does not attest to subsequent
  privileged database changes.
- The repository has no configured Git remote. Local CI has no provider
  credential reference and no live dispatch. Hosted environment protection,
  approval identity and artifact provenance remain unverified. Live
  evaluation requires a new, separate owner approval. CP2 and PI06 remain
  paused pending live evidence, independent review and owner approval.

## CP2 request-completeness remediation

The owner accepted REVISE and authorized offline changes from
`6d13a4f44a647f8cc985f10e0129955a101c46a6`. Both previous live results
remain historical evidence. The frozen questions, labels, fixture, SQL
definitions and 18/20 gate remain the baseline.

- Validate one complete scope, date and metric set before metric SQL. Reject
  unresolved locations, location lists, unsupported combinations and
  conflicting scope. Require verified claims for every requested metric in
  an answered response.
- Parse explicit forward days or weeks, including common number words.
  Unsupported windows abstain. A two-week request binds to 14 days when the
  tool proposal leaves the value unstated. The default remains 30 only for
  genuinely omitted durations.
- The trusted verification workflow uses protected-base code and
  owner-reviewed receipts to check the exact PR head. Candidate code and
  provider credentials stay outside the privileged jobs. The
  [owner setup](docs/cp2-trusted-ci.md) remains pending because the project
  has no GitHub remote. No hosted status or paid rerun was performed.

## CP2 direct rendering remediation

The two misses in the historical 18/20 run produced correct SQL for the
requested scope. Both stopped at `answer_shape` in the final model turn.
This candidate renders a complete, verified single-metric record on the
server and preserves the model for tool selection and multi-metric
selections. Unrecognized report requests abstain. Partial, mismatched,
unknown and unsupported evidence cannot be rendered as a complete report.
The frozen evaluation and the comparable live baseline remain unchanged.

The follow-up CP2 correction distinguishes qualified occupancy fields from
total inventory at request validation. Total-inventory counts or alternative
denominators cause clarification before model or metric SQL execution.
Mixed answers must cover explicitly requested occupancy fields. SQL business
definitions, frozen inputs and the approved gate are unchanged.

## Consolidated V1 verification

The archived live run for `4c27fb3b67e95d9d43d4e4d051bfd439552a46ff`
scored 19/20 and passed all critical cases. It failed the approved 20/20
comparable baseline. The make-ready miss stopped at invalid tool arguments.
The archive does not include the rejected arguments.

The local V1 work adds the dashboard and recorded-question playback,
requires all explicitly requested occupancy fields in mixed answers, and
requires the checked-in approved baseline in protected CI for relevant
changes. The recordings are selected examples from the historical
miniature-fixture run. They do not establish acceptance for the local tree.

Release remains on hold for passing exact-candidate live evidence,
independent review, and owner approval. The checkout has no Git remote
for verifying hosted CI or branch protections. Hosted live usage requires
atomic usage limits before enablement.
