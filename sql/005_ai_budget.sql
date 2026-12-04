-- App-owned tables for the AI analyst: budget, per-session question counts and answered turns.
-- Safe to run more than once. Only the writer role touches this schema.
CREATE SCHEMA IF NOT EXISTS app;
GRANT USAGE ON SCHEMA app TO propintel_writer;

-- One row per UTC day and per calendar month. Amounts are millionths of a dollar.
CREATE TABLE IF NOT EXISTS app.ai_budget (
    period_kind text NOT NULL CHECK (period_kind IN ('day', 'month')),
    period_start date NOT NULL,
    spent_micro bigint NOT NULL DEFAULT 0 CHECK (spent_micro >= 0),
    reserved_micro bigint NOT NULL DEFAULT 0 CHECK (reserved_micro >= 0),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (period_kind, period_start)
);

CREATE TABLE IF NOT EXISTS app.ai_reservations (
    reservation_id uuid PRIMARY KEY,
    day date NOT NULL,
    month date NOT NULL,
    cost_micro bigint NOT NULL CHECK (cost_micro > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    settled_at timestamptz
);

CREATE TABLE IF NOT EXISTS app.ai_session_usage (
    session_id uuid NOT NULL,
    day date NOT NULL,
    questions integer NOT NULL DEFAULT 0 CHECK (questions >= 0),
    PRIMARY KEY (session_id, day)
);

CREATE TABLE IF NOT EXISTS app.ai_turns (
    trace_id uuid PRIMARY KEY,
    session_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    question text NOT NULL,
    status text NOT NULL CHECK (status IN ('answered', 'tables_only', 'failed')),
    answer_markdown text NOT NULL DEFAULT '',
    evidence jsonb NOT NULL DEFAULT '[]'::jsonb,
    chart jsonb,
    follow_ups jsonb NOT NULL DEFAULT '[]'::jsonb,
    steps jsonb NOT NULL DEFAULT '[]'::jsonb,
    usage jsonb NOT NULL DEFAULT '{}'::jsonb,
    pinned_at timestamptz
);
CREATE INDEX IF NOT EXISTS ai_turns_session_idx ON app.ai_turns (session_id, created_at);
CREATE INDEX IF NOT EXISTS ai_turns_pinned_idx ON app.ai_turns (pinned_at) WHERE pinned_at IS NOT NULL;

GRANT SELECT, INSERT, UPDATE ON app.ai_budget, app.ai_reservations, app.ai_session_usage TO propintel_writer;
GRANT SELECT, INSERT ON app.ai_turns TO propintel_writer;
GRANT UPDATE (pinned_at) ON app.ai_turns TO propintel_writer;
