
CREATE TABLE IF NOT EXISTS analytics.dataset (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    identity text NOT NULL CHECK (identity IN ('demo-v1', 'mini-v1'))
);
ALTER TABLE analytics.dataset ADD COLUMN IF NOT EXISTS fixture_sha256 text;
CREATE TABLE IF NOT EXISTS analytics.dim_property (
    property_id text PRIMARY KEY,
    name text NOT NULL UNIQUE,
    region text NOT NULL
);
CREATE TABLE IF NOT EXISTS analytics.dim_unit (
    unit_id text PRIMARY KEY,
    property_id text NOT NULL REFERENCES analytics.dim_property,
    unit_number text NOT NULL,
    UNIQUE (property_id, unit_number),
    UNIQUE (unit_id, property_id)
);
CREATE TABLE IF NOT EXISTS analytics.dim_lease (
    lease_id text PRIMARY KEY,
    unit_id text NOT NULL REFERENCES analytics.dim_unit,
    starts_on date NOT NULL,
    expires_on date NOT NULL CHECK (expires_on > starts_on),
    UNIQUE (unit_id, starts_on)
);
CREATE TABLE IF NOT EXISTS analytics.property_snapshot (
    property_id text REFERENCES analytics.dim_property,
    as_of date,
    PRIMARY KEY (property_id, as_of)
);
CREATE TABLE IF NOT EXISTS analytics.fact_unit_status_daily (
    unit_id text,
    property_id text NOT NULL,
    as_of date,
    status text NOT NULL CHECK (status IN ('occupied', 'vacant', 'nonrentable')),
    vacant_since date,
    PRIMARY KEY (unit_id, as_of),
    FOREIGN KEY (unit_id, property_id) REFERENCES analytics.dim_unit (unit_id, property_id),
    FOREIGN KEY (property_id, as_of) REFERENCES analytics.property_snapshot,
    CHECK ((status = 'vacant') = (vacant_since IS NOT NULL) AND vacant_since <= as_of)
);
CREATE TABLE IF NOT EXISTS analytics.receivable_charge (
    charge_id text PRIMARY KEY,
    lease_id text NOT NULL REFERENCES analytics.dim_lease,
    posted_on date NOT NULL,
    due_on date NOT NULL CHECK (due_on >= posted_on),
    cents bigint NOT NULL CHECK (cents > 0),
    UNIQUE (lease_id, posted_on)
);
CREATE TABLE IF NOT EXISTS analytics.receivable_application (
    application_id text PRIMARY KEY,
    charge_id text NOT NULL REFERENCES analytics.receivable_charge,
    applied_on date NOT NULL,
    kind text NOT NULL CHECK (kind IN ('payment', 'credit')),
    cents bigint NOT NULL CHECK (cents > 0)
);
CREATE TABLE IF NOT EXISTS analytics.fact_receivable_snapshot (
    charge_id text REFERENCES analytics.receivable_charge,
    as_of date,
    due_cents bigint NOT NULL CHECK (due_cents > 0),
    paid_cents bigint NOT NULL CHECK (paid_cents >= 0),
    credit_cents bigint NOT NULL CHECK (credit_cents >= 0),
    outstanding_cents bigint GENERATED ALWAYS AS
        (greatest(due_cents - paid_cents - credit_cents, 0)) STORED,
    PRIMARY KEY (charge_id, as_of)
);
CREATE TABLE IF NOT EXISTS analytics.fact_lease_expiry (
    lease_id text PRIMARY KEY REFERENCES analytics.dim_lease,
    decision text NOT NULL CHECK (decision IN ('pending', 'renewed', 'cancelled')),
    decided_on date,
    CHECK ((decision = 'pending') = (decided_on IS NULL))
);
CREATE TABLE IF NOT EXISTS analytics.fact_make_ready (
    work_id text PRIMARY KEY,
    unit_id text NOT NULL REFERENCES analytics.dim_unit,
    vacant_since date NOT NULL,
    opened_on date NOT NULL CHECK (opened_on >= vacant_since),
    completed_on date CHECK (completed_on >= opened_on)
);
