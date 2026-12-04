# Deployment

PropIntel runs as a non-root container and reads the port from `PORT`. Build the image with `docker build -t propintel:v1 .`.

1. Provision a dedicated PostgreSQL database and apply the versioned schema and synthetic seed from a reviewed operator environment. Keep migration credentials outside the runtime.
2. Configure the metric reader and trace writer separately with `PROPINTEL_READER_DSN` and `PROPINTEL_WRITER_DSN`. Use verified TLS for remote connections and inject secrets at runtime.
3. Set `PROPINTEL_ENABLE_LIVE_MODEL=0` for a recorded demo. The dashboard and recordings work without a provider key.
4. Check `/health` before routing traffic. Confirm that the dashboard loads, filters return SQL results, and recorded answers display their provenance. Retain the last working image and configuration for rollback.

For a disposable local database, see the [README](../README.md). The [data dictionary](data-dictionary.md) describes the synthetic data and evaluation fixture.
