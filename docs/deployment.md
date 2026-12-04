# Deployment

PropIntel runs as a non-root container and reads the port from `PORT`. Build the image with `docker build -t propintel:v2 .`.

1. Provision a dedicated PostgreSQL database, apply `sql/001_schema.sql` once, then run `python -m data.seed --reset-demo` from a reviewed operator environment (set `PROPINTEL_ADMIN_DSN` for a hosted database). The seed can be re-run safely and never changes roles. Keep migration credentials outside the runtime.
2. Configure the read-only analytics role and the trace writer separately with `PROPINTEL_READER_DSN` and `PROPINTEL_WRITER_DSN`. Use verified TLS for remote connections and inject secrets at runtime.
3. Check `/health` before routing traffic, then confirm `/api/catalog` and `/api/watchlist` return data. Retain the last working image and configuration for rollback.

## Live AI analyst (optional)

The seed also creates the `app` tables the analyst uses for its budget, per-session question counts and answered traces. Live mode stays off unless all of these are set; with any missing or not positive it answers every question with a pointer to the analyses that need no AI.

- `PROPINTEL_ENABLE_LIVE_MODEL=1`, `PROPINTEL_OPENAI_API_KEY`, `PROPINTEL_OPENAI_MODEL`
- `PROPINTEL_INPUT_USD_PER_MILLION` and `PROPINTEL_OUTPUT_USD_PER_MILLION` (dollars per million tokens)
- `PROPINTEL_AI_DAILY_USD` (default 0.10), `PROPINTEL_AI_MONTHLY_USD` (default 3.00), `PROPINTEL_AI_SESSION_QUESTIONS` (default 5)

Budgets reset by UTC day and calendar month. Pin a good live answer as a recorded demo with `python -m app.recordings pin <trace_id>` (uses `PROPINTEL_WRITER_DSN`); `GET /api/recorded` serves pinned answers. `python -m eval.run_live` scores the 25 golden questions against a real model under the same caps.

For a disposable local database, see the [README](../README.md). The [data dictionary](data-dictionary.md) describes the synthetic data.
