\set ON_ERROR_STOP on
\getenv reader_password PROPINTEL_READER_PASSWORD
\getenv writer_password PROPINTEL_WRITER_PASSWORD

BEGIN;
CREATE ROLE propintel_reader LOGIN NOINHERIT PASSWORD :'reader_password';
CREATE ROLE propintel_writer LOGIN NOINHERIT PASSWORD :'writer_password';

REVOKE ALL ON DATABASE propintel FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT CONNECT ON DATABASE propintel TO propintel_reader, propintel_writer;

CREATE SCHEMA analytics;
CREATE SCHEMA trace;
GRANT USAGE ON SCHEMA analytics TO propintel_reader;
GRANT USAGE ON SCHEMA trace TO propintel_writer;

CREATE TABLE trace.sessions (
    session_id uuid PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE trace.runs (
    session_id uuid NOT NULL REFERENCES trace.sessions,
    run_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (session_id, run_id)
);

CREATE TABLE trace.steps (
    session_id uuid NOT NULL,
    run_id uuid NOT NULL,
    ordinal integer NOT NULL CHECK (ordinal > 0),
    kind text NOT NULL CHECK (kind <> ''),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (session_id, run_id, ordinal),
    FOREIGN KEY (session_id, run_id) REFERENCES trace.runs
);

DO $$
DECLARE
    table_name text;
BEGIN
    FOREACH table_name IN ARRAY ARRAY['sessions', 'runs', 'steps'] LOOP
        EXECUTE format('ALTER TABLE trace.%I ENABLE ROW LEVEL SECURITY', table_name);
        EXECUTE format(
            'CREATE POLICY session_owner ON trace.%I TO propintel_writer '
            'USING (session_id = nullif(current_setting(''propintel.session_id'', true), '''')::uuid)',
            table_name
        );
    END LOOP;
END;
$$;

GRANT SELECT, INSERT ON trace.sessions, trace.runs, trace.steps TO propintel_writer;
COMMIT;
