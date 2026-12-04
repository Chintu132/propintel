
CREATE OR REPLACE VIEW analytics.metric_identity AS
SELECT identity, fixture_sha256 FROM analytics.dataset;

CREATE OR REPLACE VIEW analytics.metric_properties AS
SELECT property_id, region FROM analytics.dim_property;

CREATE OR REPLACE VIEW analytics.metric_coverage AS
SELECT property_id, as_of FROM analytics.property_snapshot;

CREATE OR REPLACE VIEW analytics.metric_occupancy AS
SELECT property_id, as_of,
    count(*) FILTER (WHERE status = 'occupied') AS occupied_units,
    count(*) FILTER (WHERE status <> 'nonrentable') AS rentable_units
FROM analytics.fact_unit_status_daily
GROUP BY property_id, as_of;

CREATE OR REPLACE VIEW analytics.metric_delinquency AS
SELECT u.property_id, s.as_of, count(*) AS due_charges,
    count(*) FILTER (WHERE s.outstanding_cents > 0) AS unpaid_charges,
    sum(s.due_cents)::bigint AS due_cents,
    sum(s.outstanding_cents)::bigint AS unpaid_cents
FROM analytics.fact_receivable_snapshot s
JOIN analytics.receivable_charge c USING (charge_id)
JOIN analytics.dim_lease l USING (lease_id)
JOIN analytics.dim_unit u USING (unit_id)
GROUP BY u.property_id, s.as_of;

CREATE OR REPLACE VIEW analytics.metric_renewals AS
SELECT u.property_id, l.lease_id, l.starts_on, l.expires_on, e.decision, e.decided_on
FROM analytics.fact_lease_expiry e
JOIN analytics.dim_lease l USING (lease_id)
JOIN analytics.dim_unit u USING (unit_id);

CREATE OR REPLACE VIEW analytics.metric_make_ready AS
WITH cycle AS (
    SELECT u.property_id, w.unit_id, s.as_of, w.vacant_since,
        bool_or(w.completed_on IS NULL OR w.completed_on > s.as_of) AS is_open,
        max(w.completed_on) AS completed_on
    FROM analytics.fact_make_ready w
    JOIN analytics.dim_unit u USING (unit_id)
    JOIN analytics.property_snapshot s
        ON s.property_id = u.property_id AND w.opened_on <= s.as_of
    GROUP BY u.property_id, w.unit_id, s.as_of, w.vacant_since
)
SELECT c.property_id, c.as_of, c.unit_id, c.vacant_since,
    (c.is_open AND coalesce(st.status = 'vacant' AND st.vacant_since = c.vacant_since, false))
        AS open_vacant,
    c.as_of - c.vacant_since AS open_days,
    NOT c.is_open AS completed_cycle,
    c.completed_on - c.vacant_since AS completed_days
FROM cycle c
LEFT JOIN analytics.fact_unit_status_daily st USING (unit_id, property_id, as_of);

GRANT SELECT ON analytics.metric_identity, analytics.metric_properties,
    analytics.metric_coverage, analytics.metric_occupancy, analytics.metric_delinquency,
    analytics.metric_renewals, analytics.metric_make_ready TO propintel_reader;
