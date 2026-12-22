-- Tables for day-to-day operations: the synthetic ticket inbox and how each ticket was sorted.
-- Safe to run more than once. Ticket text is stored only after contact details were taken out.
CREATE SCHEMA IF NOT EXISTS ops;
GRANT USAGE ON SCHEMA ops TO propintel_reader;

CREATE TABLE IF NOT EXISTS ops.ticket_set (
    identity text PRIMARY KEY,
    fingerprint text NOT NULL
);

CREATE TABLE IF NOT EXISTS ops.ticket (
    ticket_id text PRIMARY KEY,
    property_id text NOT NULL,
    opened_on date NOT NULL,
    month_end date NOT NULL,
    text text NOT NULL,
    category text NOT NULL,
    topic text NOT NULL,
    urgent boolean NOT NULL,
    queue text NOT NULL CHECK (queue IN ('urgent', 'review', 'sorted')),
    decided_by text NOT NULL CHECK (decided_by IN ('rule', 'model', 'llm')),
    confidence numeric(4, 3) NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    reason text NOT NULL,
    CHECK (urgent = (queue = 'urgent'))
);
CREATE INDEX IF NOT EXISTS ticket_month_idx ON ops.ticket (month_end, property_id);

CREATE OR REPLACE VIEW ops.triaged_tickets AS
SELECT ticket_id, property_id, opened_on, month_end, text, category, topic, urgent, queue, decided_by, confidence, reason
FROM ops.ticket;
GRANT SELECT ON ops.triaged_tickets TO propintel_reader;

-- Proposed actions and the decisions on them. A decision is only recorded; nothing outside the app changes.
CREATE TABLE IF NOT EXISTS ops.proposed_action (
    proposal_id uuid PRIMARY KEY,
    session_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    source text NOT NULL CHECK (source IN ('agent', 'person')),
    action text NOT NULL,
    property_id text NOT NULL,
    month text NOT NULL,
    evidence_ids text[] NOT NULL CHECK (cardinality(evidence_ids) > 0),
    status text NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed', 'approved', 'rejected')),
    decided_at timestamptz,
    CHECK ((status = 'proposed') = (decided_at IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS proposed_action_open_idx
    ON ops.proposed_action (session_id, action, property_id, month) WHERE status = 'proposed';

-- Append only: the app may add rows and read them, never change them.
CREATE TABLE IF NOT EXISTS ops.action_audit (
    audit_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    proposal_id uuid NOT NULL REFERENCES ops.proposed_action,
    event text NOT NULL CHECK (event IN ('proposed', 'approved', 'rejected')),
    session_id uuid NOT NULL,
    at timestamptz NOT NULL DEFAULT now()
);

-- One row per question to the AI analyst and one per model or tool call. No question text and no session.
CREATE TABLE IF NOT EXISTS ops.ai_run (
    run_id uuid PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL,
    grounding_failures integer NOT NULL,
    cost_micro bigint NOT NULL
);
CREATE TABLE IF NOT EXISTS ops.ai_call (
    run_id uuid NOT NULL REFERENCES ops.ai_run,
    kind text NOT NULL CHECK (kind IN ('model', 'tool')),
    name text NOT NULL,
    ms integer NOT NULL CHECK (ms >= 0),
    error text
);
CREATE INDEX IF NOT EXISTS ai_run_created_idx ON ops.ai_run (created_at);
CREATE INDEX IF NOT EXISTS ai_call_run_idx ON ops.ai_call (run_id);

GRANT USAGE ON SCHEMA ops TO propintel_writer;
GRANT SELECT, INSERT ON ops.proposed_action, ops.action_audit, ops.ai_run, ops.ai_call TO propintel_writer;
GRANT UPDATE (status, decided_at) ON ops.proposed_action TO propintel_writer;
