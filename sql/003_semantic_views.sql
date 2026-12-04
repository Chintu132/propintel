-- Reviewed views for the analytics layer. Run after the tables are loaded.
-- Everything is additive at property x month grain: any roll-up is sum(numerator) / sum(denominator).

CREATE OR REPLACE FUNCTION analytics.month_end_of(d date) RETURNS date
    LANGUAGE sql IMMUTABLE
    AS $$ SELECT (date_trunc('month', d) + interval '1 month - 1 day')::date $$;

CREATE VIEW analytics.regions AS
    SELECT region_id, name AS region_name FROM analytics.dim_region;

CREATE VIEW analytics.properties AS
    SELECT p.property_id, p.name AS property_name, p.region_id, r.name AS region_name,
           p.class AS property_class, p.year_built, p.units, p.city
    FROM analytics.dim_property p
    JOIN analytics.dim_region r USING (region_id);

CREATE VIEW analytics.months AS
    SELECT month_end FROM analytics.dim_month;

CREATE VIEW analytics.dataset_info AS
    SELECT identity, fingerprint FROM analytics.dataset;

CREATE MATERIALIZED VIEW analytics.property_month AS
WITH units AS (
    SELECT property_id, month_end,
        count(*) AS total_units,
        count(*) FILTER (WHERE status NOT IN ('model', 'down')) AS rentable_units,
        count(*) FILTER (WHERE status IN ('occupied', 'occupied_notice', 'occupied_notice_leased')) AS occupied_units,
        count(*) FILTER (WHERE status IN ('occupied_notice', 'occupied_notice_leased')) AS notice_units,
        count(*) FILTER (WHERE status = 'occupied_notice_leased') AS notice_leased_units,
        count(*) FILTER (WHERE status = 'vacant_leased') AS vacant_leased_units,
        count(*) FILTER (WHERE status = 'vacant_ready') AS vacant_ready_units,
        count(*) FILTER (WHERE status = 'vacant_not_ready') AS vacant_not_ready_units,
        count(*) FILTER (WHERE status = 'down') AS down_units,
        count(*) FILTER (WHERE status = 'model') AS model_units,
        coalesce(sum(market_rent) FILTER (WHERE status NOT IN ('model', 'down')), 0) AS gross_potential_rent,
        coalesce(sum(in_place_rent), 0) AS in_place_rent_total
    FROM analytics.fact_unit_month
    GROUP BY property_id, month_end
), ledger AS (
    SELECT property_id, month_end,
        sum(charged) AS rent_charged,
        sum(collected) AS rent_collected,
        sum(balance_0_30) AS balance_0_30,
        sum(balance_31_60) AS balance_31_60,
        sum(balance_61_90) AS balance_61_90,
        sum(balance_90_plus) AS balance_90_plus,
        sum(balance_0_30 + balance_31_60 + balance_61_90 + balance_90_plus) FILTER (WHERE former_resident) AS former_resident_balance
    FROM analytics.fact_ledger_month
    GROUP BY property_id, month_end
), move_ins AS (
    SELECT property_id, analytics.month_end_of(move_in_on) AS month_end, count(*) AS move_ins
    FROM analytics.fact_lease WHERE lease_type = 'new' AND move_in_on IS NOT NULL
    GROUP BY 1, 2
), move_outs AS (
    SELECT property_id, analytics.month_end_of(move_out_on) AS month_end, count(*) AS move_outs
    FROM analytics.fact_lease WHERE move_out_on IS NOT NULL
    GROUP BY 1, 2
), expiring AS (
    SELECT l.property_id, analytics.month_end_of(l.end_on) AS month_end,
        count(*) AS expirations,
        count(s.lease_id) AS renewals,
        count(*) FILTER (WHERE s.lease_id IS NOT NULL OR l.move_out_on IS NOT NULL) AS renewal_decided,
        coalesce(sum(s.renewal_increase_pct), 0) AS sum_renewal_increase_pct
    FROM analytics.fact_lease l
    LEFT JOIN analytics.fact_lease s ON s.previous_lease_id = l.lease_id
    GROUP BY 1, 2
), make_ready AS (
    SELECT property_id, analytics.month_end_of(ready_on) AS month_end,
        count(*) AS make_ready_completed,
        sum(ready_on - vacated_on) AS sum_turn_days
    FROM analytics.fact_make_ready WHERE ready_on IS NOT NULL
    GROUP BY 1, 2
), new_leases AS (
    SELECT property_id, analytics.month_end_of(signed_on) AS month_end,
        count(*) AS new_leases,
        sum(monthly_rent) AS sum_new_face_rent,
        sum(monthly_rent - concession_total / term_months) AS sum_new_effective_rent,
        sum(concession_total) AS sum_new_concessions
    FROM analytics.fact_lease WHERE lease_type = 'new'
    GROUP BY 1, 2
), wo_opened AS (
    SELECT property_id, analytics.month_end_of(opened_on) AS month_end, count(*) AS work_orders_opened
    FROM analytics.fact_work_order WHERE category <> 'make_ready'
    GROUP BY 1, 2
), wo_done AS (
    SELECT property_id, analytics.month_end_of(completed_on) AS month_end,
        count(*) AS work_orders_completed,
        sum(completed_on - opened_on) AS sum_wo_days
    FROM analytics.fact_work_order WHERE category <> 'make_ready' AND completed_on IS NOT NULL
    GROUP BY 1, 2
)
SELECT p.property_id, p.region_id, m.month_end,
    u.total_units, u.rentable_units, u.occupied_units, u.notice_units, u.notice_leased_units,
    u.vacant_leased_units, u.vacant_ready_units, u.vacant_not_ready_units,
    u.down_units, u.model_units, u.gross_potential_rent, u.in_place_rent_total,
    coalesce(l.rent_charged, 0) AS rent_charged,
    coalesce(l.rent_collected, 0) AS rent_collected,
    coalesce(l.balance_0_30, 0) AS balance_0_30,
    coalesce(l.balance_31_60, 0) AS balance_31_60,
    coalesce(l.balance_61_90, 0) AS balance_61_90,
    coalesce(l.balance_90_plus, 0) AS balance_90_plus,
    coalesce(l.balance_0_30 + l.balance_31_60 + l.balance_61_90 + l.balance_90_plus, 0) AS delinquent_balance,
    coalesce(l.former_resident_balance, 0) AS former_resident_balance,
    coalesce(mi.move_ins, 0) AS move_ins,
    coalesce(mo.move_outs, 0) AS move_outs,
    coalesce(e.expirations, 0) AS expirations,
    coalesce(e.renewals, 0) AS renewals,
    coalesce(e.renewal_decided, 0) AS renewal_decided,
    coalesce(e.sum_renewal_increase_pct, 0) AS sum_renewal_increase_pct,
    coalesce(mr.make_ready_completed, 0) AS make_ready_completed,
    coalesce(mr.sum_turn_days, 0) AS sum_turn_days,
    coalesce(n.new_leases, 0) AS new_leases,
    coalesce(n.sum_new_face_rent, 0) AS sum_new_face_rent,
    coalesce(n.sum_new_effective_rent, 0) AS sum_new_effective_rent,
    coalesce(n.sum_new_concessions, 0) AS sum_new_concessions,
    coalesce(wo.work_orders_opened, 0) AS work_orders_opened,
    coalesce(wd.work_orders_completed, 0) AS work_orders_completed,
    coalesce(wd.sum_wo_days, 0) AS sum_wo_days
FROM analytics.dim_property p
CROSS JOIN analytics.dim_month m
JOIN units u ON u.property_id = p.property_id AND u.month_end = m.month_end
LEFT JOIN ledger l ON l.property_id = p.property_id AND l.month_end = m.month_end
LEFT JOIN move_ins mi ON mi.property_id = p.property_id AND mi.month_end = m.month_end
LEFT JOIN move_outs mo ON mo.property_id = p.property_id AND mo.month_end = m.month_end
LEFT JOIN expiring e ON e.property_id = p.property_id AND e.month_end = m.month_end
LEFT JOIN make_ready mr ON mr.property_id = p.property_id AND mr.month_end = m.month_end
LEFT JOIN new_leases n ON n.property_id = p.property_id AND n.month_end = m.month_end
LEFT JOIN wo_opened wo ON wo.property_id = p.property_id AND wo.month_end = m.month_end
LEFT JOIN wo_done wd ON wd.property_id = p.property_id AND wd.month_end = m.month_end;

CREATE UNIQUE INDEX property_month_key ON analytics.property_month (property_id, month_end);
CREATE INDEX property_month_region ON analytics.property_month (region_id, month_end);

-- Unit mix by property, type and month (additive sums).
CREATE VIEW analytics.unit_mix_month AS
    SELECT um.property_id, um.month_end, u.unit_type,
        count(*) AS units,
        count(*) FILTER (WHERE um.status NOT IN ('model', 'down')) AS rentable_units,
        count(*) FILTER (WHERE um.status IN ('occupied', 'occupied_notice', 'occupied_notice_leased')) AS occupied_units,
        sum(u.sqft) AS sum_sqft,
        coalesce(sum(um.market_rent) FILTER (WHERE um.status NOT IN ('model', 'down')), 0) AS sum_market_rent,
        coalesce(sum(um.in_place_rent), 0) AS sum_in_place_rent
    FROM analytics.fact_unit_month um
    JOIN analytics.dim_unit u USING (unit_id)
    GROUP BY um.property_id, um.month_end, u.unit_type;

-- One row per lease with its outcome dates (no resident information exists in this data).
CREATE VIEW analytics.lease_expirations AS
    SELECT l.lease_id, l.property_id, u.unit_number, u.unit_type, l.end_on, l.monthly_rent,
        l.notice_on, s.signed_on AS renewal_signed_on
    FROM analytics.fact_lease l
    JOIN analytics.dim_unit u USING (unit_id)
    LEFT JOIN analytics.fact_lease s ON s.previous_lease_id = l.lease_id;

-- Make-ready jobs; ready_on is empty while the unit is still waiting.
CREATE VIEW analytics.make_ready_detail AS
    SELECT m.property_id, u.unit_number, u.unit_type, m.vacated_on, m.ready_on
    FROM analytics.fact_make_ready m
    JOIN analytics.dim_unit u USING (unit_id);

GRANT SELECT ON
    analytics.regions, analytics.properties, analytics.months, analytics.dataset_info,
    analytics.property_month, analytics.unit_mix_month, analytics.lease_expirations,
    analytics.make_ready_detail
TO propintel_reader;
