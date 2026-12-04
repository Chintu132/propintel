-- One-time setup, run by the database owner before the first seed. It creates the two login roles and the
-- analytics schema. It works in whatever database you are connected to.
--
--   export PROPINTEL_READER_PASSWORD='...'   # passwords for the new roles; they must differ
--   export PROPINTEL_WRITER_PASSWORD='...'
--   psql "$PROPINTEL_ADMIN_DSN" -f sql/001_schema.sql
--
-- Run it once. It is not meant to be repeated (the roles already exist the second time).
-- The seed (data/seed.py) never creates or changes roles.
\set ON_ERROR_STOP on
\getenv reader_password PROPINTEL_READER_PASSWORD
\getenv writer_password PROPINTEL_WRITER_PASSWORD

BEGIN;
CREATE ROLE propintel_reader LOGIN NOINHERIT PASSWORD :'reader_password';
CREATE ROLE propintel_writer LOGIN NOINHERIT PASSWORD :'writer_password';

DO $$
BEGIN
    EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO propintel_reader, propintel_writer', current_database());
END;
$$;
REVOKE ALL ON SCHEMA public FROM PUBLIC;

CREATE SCHEMA analytics;
GRANT USAGE ON SCHEMA analytics TO propintel_reader;
COMMIT;
