-- Approval queue and run tracking for the AI analyst. Safe to run more than once. Only the writer role touches it.

-- Follow-ups the analyst proposed. A proposal is only a record: approving it changes its status and nothing else.
CREATE TABLE IF NOT EXISTS app.ai_proposals (
    proposal_id uuid PRIMARY KEY,
    trace_id uuid NOT NULL,
    session_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    property_id text NOT NULL,
    property_name text NOT NULL,
    action text NOT NULL CHECK (action IN ('call_property_manager', 'review_delinquent_accounts',
        'review_renewal_pricing', 'speed_up_make_readies', 'review_leasing_activity')),
    reason text NOT NULL CHECK (length(reason) BETWEEN 1 AND 300),
    evidence_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
    decided_at timestamptz,
    decision_note text CHECK (decision_note IS NULL OR length(decision_note) <= 300),
    CHECK ((status = 'pending') = (decided_at IS NULL))
);
CREATE INDEX IF NOT EXISTS ai_proposals_session_idx ON app.ai_proposals (session_id, created_at);

GRANT SELECT, INSERT ON app.ai_proposals TO propintel_writer;
GRANT UPDATE (status, decided_at, decision_note) ON app.ai_proposals TO propintel_writer;

-- Every question that reached the model, including the ones that failed or ran out of budget,
-- with how long it took. Answered turns keep their full record in app.ai_turns as before.
CREATE TABLE IF NOT EXISTS app.ai_runs (
    run_id uuid PRIMARY KEY,
    trace_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL CHECK (status IN ('answered', 'tables_only', 'budget_exhausted', 'failed')),
    error text CHECK (error IS NULL OR length(error) <= 120),
    latency_ms integer NOT NULL CHECK (latency_ms >= 0),
    model_calls integer NOT NULL DEFAULT 0,
    tool_calls integer NOT NULL DEFAULT 0,
    input_tokens integer NOT NULL DEFAULT 0,
    output_tokens integer NOT NULL DEFAULT 0,
    cost_micro bigint NOT NULL DEFAULT 0,
    tools jsonb NOT NULL DEFAULT '[]'::jsonb,
    proposals integer NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ai_runs_created_idx ON app.ai_runs (created_at);

GRANT SELECT, INSERT ON app.ai_runs TO propintel_writer;
