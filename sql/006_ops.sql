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
