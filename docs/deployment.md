# Deployment

PropIntel runs as a non-root container and reads the port from `PORT`. Build the image with `docker build -t propintel:v2 .`.

## One-time database setup

Use a dedicated PostgreSQL database (for example a Neon project). You need an owner connection string for setup, called `PROPINTEL_ADMIN_DSN` here. It is only for setup and reseeding, and must never be given to the running app.

1. Create the two login roles and the `analytics` schema. Pick two different passwords and export them first; the script reads them from the environment and works in whatever database you connect to:

   ```
   export PROPINTEL_READER_PASSWORD='choose-a-long-password'
   export PROPINTEL_WRITER_PASSWORD='choose-another-long-password'
   psql "$PROPINTEL_ADMIN_DSN" -f sql/001_schema.sql
   ```

   Run this once. The seed never creates, drops or changes roles, so these passwords stay as they are.

2. Load the data and the reviewed views. This also creates the `app` tables used by the AI analyst, and it is safe to run again at any time (it rebuilds the analytics objects and reloads the same data):

   ```
   PROPINTEL_ADMIN_DSN='postgresql://owner:...@host/dbname?sslmode=require' python -m data.seed --reset-demo
   ```

   A database that still has the old, unused `trace` schema loses only that schema; nothing else is dropped.

3. Give the app its two connection strings, with `sslmode=require` (or `verify-full`) for a hosted database, injected as secrets at runtime:

   - `PROPINTEL_READER_DSN` for the `propintel_reader` role (read-only analytics views)
   - `PROPINTEL_WRITER_DSN` for the `propintel_writer` role (the `app` tables only)

4. Check `/health` before routing traffic, then confirm `/api/catalog` and `/api/watchlist` return data. Retain the last working image and configuration for rollback.

### Releasing a schema change next to the old release

When a release changes the data, load it into a new database on the same server instead of the one the running release uses. The old release keeps its database, so rolling back is only a traffic switch.

```
PROPINTEL_ADMIN_DSN='...current database...' PROPINTEL_DB_NAME=propintel_v2 python -m data.seed --reset-demo --create-database
```

This creates `propintel_v2` (if missing) with the same logins and grants, then loads the data into it. It refuses to run against the database the admin connection string points at. Then deploy the new revision with `PROPINTEL_DB_NAME=propintel_v2` and no traffic, check it on its own URL, and move traffic to it. The reader and writer connection strings stay as they are; `PROPINTEL_DB_NAME` only swaps the database name in them.

### Neon: use the direct endpoint

- Use the **direct** (non-pooled) host everywhere: setup, seed and both runtime DSNs. The seed takes an advisory lock and runs one long transaction, and the app sets a statement timeout when it connects with a startup option (`options=-c statement_timeout=...`). Neon's pooled host (the one with `-pooler` in its name) does not accept startup options, so connections through it are refused.
- A project that has been idle may need a few seconds to wake up. The app waits up to 10 seconds to connect; a first request after a long pause can be slow.
- The app opens one short connection per request (no connection pool), which is fine for a demo. The metric catalog (regions, properties, months) is kept in memory and only the dataset fingerprint is checked on each request, so a reseed is picked up without a restart.

## Live AI analyst (optional)

The seed also creates the `app` tables the analyst uses for its budget, per-session question counts, answered turns, the approval queue (`app.ai_proposals`) and run tracking (`app.ai_runs`). Those last two come from `sql/006_ai_ops.sql`. On a database seeded before they existed, either reseed or run that file once as the owner before deploying the new release: `psql "$PROPINTEL_ADMIN_DSN" -f sql/006_ai_ops.sql` (it is safe to run more than once). Until it has run, proposals can't be queued (the answer says so), runs aren't tracked and `/api/ops` returns 503; answers and everything else keep working. Live mode stays off unless all of these are set; with any missing or not positive it answers every question with a pointer to the analyses that need no AI.

- `PROPINTEL_ENABLE_LIVE_MODEL=1`, `PROPINTEL_OPENAI_API_KEY`, `PROPINTEL_OPENAI_MODEL`
- `PROPINTEL_INPUT_USD_PER_MILLION` and `PROPINTEL_OUTPUT_USD_PER_MILLION` (dollars per million tokens)
- `PROPINTEL_AI_DAILY_USD` (default 0.10), `PROPINTEL_AI_MONTHLY_USD` (default 3.00), `PROPINTEL_AI_SESSION_QUESTIONS` (default 5)

Set `PROPINTEL_OPENAI_MODEL` to the model you want to use and run `python -m eval.run_live` first; it scores the 25 golden questions and the guardrail cases against the real model under the same caps and saves the scores to `eval/results/`, so you can check the model before turning live mode on.

To switch the AI off at any time, unset `PROPINTEL_ENABLE_LIVE_MODEL` (or set it to anything other than `1`) and redeploy. The dashboard, report and analysis buttons keep working without it. See the [runbook](runbook.md).

Budgets reset by UTC day and calendar month. Pin a good live answer as a recorded demo with `python -m app.recordings pin <trace_id>` (uses `PROPINTEL_WRITER_DSN`); `GET /api/recorded` serves pinned answers.

For a disposable local database, see the [README](../README.md). The [data dictionary](data-dictionary.md) describes the synthetic data.
