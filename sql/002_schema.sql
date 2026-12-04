-- Synthetic "Northwind Residential" tables. Safe to run again: it rebuilds the analytics schema contents.
-- Roles are not touched here. The old, unused trace schema is dropped if it is still around.
DROP SCHEMA IF EXISTS trace CASCADE;

DO $$
DECLARE
    item record;
BEGIN
    FOR item IN SELECT matviewname AS name FROM pg_matviews WHERE schemaname = 'analytics' LOOP
        EXECUTE format('DROP MATERIALIZED VIEW analytics.%I CASCADE', item.name);
    END LOOP;
    FOR item IN SELECT viewname AS name FROM pg_views WHERE schemaname = 'analytics' LOOP
        EXECUTE format('DROP VIEW analytics.%I CASCADE', item.name);
    END LOOP;
    FOR item IN SELECT tablename AS name FROM pg_tables WHERE schemaname = 'analytics' LOOP
        EXECUTE format('DROP TABLE analytics.%I CASCADE', item.name);
    END LOOP;
END;
$$;

CREATE TABLE analytics.dataset (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    identity text NOT NULL,
    fingerprint text NOT NULL
);

CREATE TABLE analytics.dim_region (
    region_id text PRIMARY KEY,
    name text NOT NULL UNIQUE
);

CREATE TABLE analytics.dim_property (
    property_id text PRIMARY KEY,
    name text NOT NULL UNIQUE,
    region_id text NOT NULL REFERENCES analytics.dim_region,
    class char(1) NOT NULL CHECK (class IN ('A', 'B', 'C')),
    year_built integer NOT NULL,
    units integer NOT NULL CHECK (units BETWEEN 80 AND 420),
    city text NOT NULL
);

CREATE TABLE analytics.dim_unit (
    unit_id integer PRIMARY KEY,
    property_id text NOT NULL REFERENCES analytics.dim_property,
    unit_number text NOT NULL,
    unit_type text NOT NULL CHECK (unit_type IN ('studio', '1BR', '2BR', '3BR')),
    sqft integer NOT NULL,
    is_model boolean NOT NULL,
    UNIQUE (property_id, unit_number)
);

CREATE TABLE analytics.dim_month (
    month_end date PRIMARY KEY
);

-- property_id is repeated on the fact tables so roll-ups do not need extra joins.
CREATE TABLE analytics.fact_lease (
    lease_id integer PRIMARY KEY,
    unit_id integer NOT NULL REFERENCES analytics.dim_unit,
    property_id text NOT NULL REFERENCES analytics.dim_property,
    start_on date NOT NULL,
    end_on date NOT NULL,
    monthly_rent numeric(9, 2) NOT NULL,
    concession_total numeric(9, 2) NOT NULL,
    lease_type text NOT NULL CHECK (lease_type IN ('new', 'renewal')),
    previous_lease_id integer REFERENCES analytics.fact_lease,
    signed_on date NOT NULL,
    move_in_on date,
    notice_on date,
    move_out_on date,
    renewal_increase_pct numeric(5, 2),
    term_months integer NOT NULL
);

CREATE TABLE analytics.fact_unit_month (
    unit_id integer NOT NULL REFERENCES analytics.dim_unit,
    month_end date NOT NULL REFERENCES analytics.dim_month,
    property_id text NOT NULL REFERENCES analytics.dim_property,
    status text NOT NULL CHECK (status IN (
        'occupied', 'occupied_notice', 'occupied_notice_leased', 'vacant_leased', 'vacant_ready',
        'vacant_not_ready', 'down', 'model')),
    market_rent numeric(9, 2) NOT NULL,
    in_place_rent numeric(9, 2),
    PRIMARY KEY (unit_id, month_end)
);

CREATE TABLE analytics.fact_ledger_month (
    lease_id integer NOT NULL REFERENCES analytics.fact_lease,
    month_end date NOT NULL REFERENCES analytics.dim_month,
    property_id text NOT NULL REFERENCES analytics.dim_property,
    charged numeric(10, 2) NOT NULL,
    collected numeric(10, 2) NOT NULL,
    balance_0_30 numeric(10, 2) NOT NULL,
    balance_31_60 numeric(10, 2) NOT NULL,
    balance_61_90 numeric(10, 2) NOT NULL,
    balance_90_plus numeric(10, 2) NOT NULL,
    former_resident boolean NOT NULL,  -- true once the resident has moved out and the balance is still open
    PRIMARY KEY (lease_id, month_end)
);

CREATE TABLE analytics.fact_make_ready (
    unit_id integer NOT NULL REFERENCES analytics.dim_unit,
    property_id text NOT NULL REFERENCES analytics.dim_property,
    vacated_on date NOT NULL,
    ready_on date
);

CREATE TABLE analytics.fact_work_order (
    wo_id integer PRIMARY KEY,
    property_id text NOT NULL REFERENCES analytics.dim_property,
    category text NOT NULL,
    opened_on date NOT NULL,
    completed_on date
);
