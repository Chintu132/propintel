# Deployment

PropIntel runs as a non-root container and reads the port from `PORT`. Build the image with `docker build -t propintel:v2 .`.

1. Provision a dedicated PostgreSQL database, apply `sql/001_schema.sql` once, then run `python -m data.seed --reset-demo` from a reviewed operator environment (set `PROPINTEL_ADMIN_DSN` for a hosted database). The seed can be re-run safely and never changes roles. Keep migration credentials outside the runtime.
2. Configure the read-only analytics role and the trace writer separately with `PROPINTEL_READER_DSN` and `PROPINTEL_WRITER_DSN`. Use verified TLS for remote connections and inject secrets at runtime.
3. Check `/health` before routing traffic, then confirm `/api/catalog` and `/api/watchlist` return data. Retain the last working image and configuration for rollback.

For a disposable local database, see the [README](../README.md). The [data dictionary](data-dictionary.md) describes the synthetic data.
