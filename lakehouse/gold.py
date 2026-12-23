"""Gold tables. Built only from live Silver rows; resident tokens stop here and are not carried over."""

# The additive columns, same names and same rules as analytics.property_month in sql/003_semantic_views.sql.
PROPERTY_MONTH = """
WITH units AS (
    SELECT property_id, month_end,
        count(*) AS total_units,
        count_if(status NOT IN ('model', 'down')) AS rentable_units,
        count_if(status IN ('occupied', 'occupied_notice', 'occupied_notice_leased')) AS occupied_units,
        count_if(status IN ('occupied_notice', 'occupied_notice_leased')) AS notice_units,
        count_if(status = 'occupied_notice_leased') AS notice_leased_units,
        count_if(status = 'vacant_leased') AS vacant_leased_units,
        count_if(status = 'vacant_ready') AS vacant_ready_units,
        count_if(status = 'vacant_not_ready') AS vacant_not_ready_units,
        count_if(status = 'down') AS down_units,
        count_if(status = 'model') AS model_units,
        coalesce(sum(market_rent) FILTER (WHERE status NOT IN ('model', 'down')), 0) AS gross_potential_rent,
        coalesce(sum(in_place_rent), 0) AS in_place_rent_total
    FROM {unit_month} GROUP BY property_id, month_end
), ledger AS (
    SELECT property_id, month_end, sum(charged) AS rent_charged, sum(collected) AS rent_collected,
        sum(balance_0_30) AS balance_0_30, sum(balance_31_60) AS balance_31_60,
        sum(balance_61_90) AS balance_61_90, sum(balance_90_plus) AS balance_90_plus,
        sum(balance_0_30 + balance_31_60 + balance_61_90 + balance_90_plus) AS delinquent_balance,
        coalesce(sum(balance_0_30 + balance_31_60 + balance_61_90 + balance_90_plus)
                 FILTER (WHERE former_resident), 0) AS former_resident_balance
    FROM {ledger_month} GROUP BY property_id, month_end
), move_ins AS (
    SELECT property_id, last_day(move_in_on) AS month_end, count(*) AS move_ins
    FROM {lease} WHERE lease_type = 'new' AND move_in_on IS NOT NULL GROUP BY 1, 2
), move_outs AS (
    SELECT property_id, last_day(move_out_on) AS month_end, count(*) AS move_outs
    FROM {lease} WHERE move_out_on IS NOT NULL GROUP BY 1, 2
), expiring AS (
    SELECT l.property_id, last_day(l.end_on) AS month_end, count(*) AS expirations, count(s.key) AS renewals,
        count_if(s.key IS NOT NULL OR l.move_out_on IS NOT NULL) AS renewal_decided,
        coalesce(sum(s.renewal_increase_pct), 0) AS sum_renewal_increase_pct
    FROM {lease} l LEFT JOIN {lease} s ON s.previous_lease_key = l.key GROUP BY 1, 2
), turns AS (
    SELECT property_id, last_day(ready_on) AS month_end, count(*) AS make_ready_completed,
        sum(datediff(ready_on, vacated_on)) AS sum_turn_days
    FROM {make_ready} WHERE ready_on IS NOT NULL GROUP BY 1, 2
), signed AS (
    SELECT property_id, last_day(signed_on) AS month_end, count(*) AS new_leases,
        sum(monthly_rent) AS sum_new_face_rent,
        sum(monthly_rent - CAST(concession_total AS DECIMAL(20,12)) / term_months) AS sum_new_effective_rent,
        sum(concession_total) AS sum_new_concessions
    FROM {lease} WHERE lease_type = 'new' GROUP BY 1, 2
), opened AS (
    SELECT property_id, last_day(opened_on) AS month_end, count(*) AS work_orders_opened
    FROM {work_order} WHERE category <> 'make_ready' GROUP BY 1, 2
), done AS (
    SELECT property_id, last_day(completed_on) AS month_end, count(*) AS work_orders_completed,
        sum(datediff(completed_on, opened_on)) AS sum_wo_days
    FROM {work_order} WHERE category <> 'make_ready' AND completed_on IS NOT NULL GROUP BY 1, 2
)
SELECT p.property_id, p.region_id, u.month_end, %s
FROM {property} p JOIN units u USING (property_id)
LEFT JOIN ledger USING (property_id, month_end) LEFT JOIN move_ins USING (property_id, month_end)
LEFT JOIN move_outs USING (property_id, month_end) LEFT JOIN expiring USING (property_id, month_end)
LEFT JOIN turns USING (property_id, month_end) LEFT JOIN signed USING (property_id, month_end)
LEFT JOIN opened USING (property_id, month_end) LEFT JOIN done USING (property_id, month_end)
"""
COUNTS = """total_units rentable_units occupied_units notice_units notice_leased_units vacant_leased_units
    vacant_ready_units vacant_not_ready_units down_units model_units move_ins move_outs expirations renewals
    renewal_decided make_ready_completed sum_turn_days new_leases work_orders_opened work_orders_completed
    sum_wo_days""".split()
AMOUNTS = """gross_potential_rent in_place_rent_total rent_charged rent_collected balance_0_30 balance_31_60
    balance_61_90 balance_90_plus delinquent_balance former_resident_balance sum_renewal_increase_pct
    sum_new_face_rent sum_new_effective_rent sum_new_concessions""".split()
ADDITIVE = COUNTS + AMOUNTS

LEASING = """
WITH toured AS (SELECT DISTINCT lead_key FROM {visit} WHERE result = 'toured'),
     residents AS (SELECT DISTINCT property_id, resident_email_token AS token FROM {lease} WHERE resident_email_token IS NOT NULL)
SELECT l.property_id, p.region_id, last_day(l.created_on) AS month_end, count(*) AS leads, count(t.lead_key) AS toured_leads,
    count_if(l.stage = 'signed') AS signed_leads, count(r.token) AS leads_matched_to_a_lease
FROM {lead} l JOIN {property} p ON p.property_id = l.property_id LEFT JOIN toured t ON t.lead_key = l.key
LEFT JOIN residents r ON r.token = l.email_token AND r.property_id = l.property_id
GROUP BY 1, 2, 3
"""
_KEEP = {
    "dim_property": ("property", ["property_id", "name", "region_id", "property_class", "year_built", "units", "city"]),
    "dim_unit": ("unit", ["key", "property_id", "unit_number", "unit_type", "sqft", "is_model"]),
    "fact_lease": ("lease", ["key", "unit_key", "property_id", "start_on", "end_on", "monthly_rent",
                             "concession_total", "lease_type", "previous_lease_key", "signed_on", "move_in_on",
                             "notice_on", "move_out_on", "renewal_increase_pct", "term_months"]),
    "fact_unit_month": ("unit_month", ["key", "unit_key", "month_end", "property_id", "status", "market_rent",
                                       "in_place_rent"]),
    "fact_ledger_month": ("ledger_month", ["key", "lease_key", "month_end", "property_id", "charged", "collected",
                                           "balance_0_30", "balance_31_60", "balance_61_90", "balance_90_plus",
                                           "former_resident"]),
    "fact_make_ready": ("make_ready", ["key", "unit_key", "property_id", "vacated_on", "ready_on"]),
    "fact_work_order": ("work_order", ["key", "property_id", "category", "opened_on", "completed_on"]),
}


def dim_property(properties):
    return properties.select(*_KEEP["dim_property"][1])


def property_month_sql():
    """The query with a {name} for each table it reads. Fill those with DataFrames or with table names."""
    columns = ", ".join([f"CAST(coalesce({c}, 0) AS BIGINT) AS {c}" for c in COUNTS]
                        + [f"CAST(round(coalesce({c}, 0), 2) AS DECIMAL(18,2)) AS {c}" for c in AMOUNTS])
    return PROPERTY_MONTH % columns


def property_month(spark, live):
    names = ("property", "lease", "unit_month", "ledger_month", "make_ready", "work_order")
    return spark.sql(property_month_sql(), **{n: live[n] for n in names})


def build(spark, live):
    """{table name: DataFrame}. `live` holds the Silver rows whose parents all exist."""
    out = {name: live[entity].select(*columns) for name, (entity, columns) in _KEEP.items() if entity in live}
    out["dim_month"] = live["unit_month"].select("month_end").distinct()
    out["property_month"] = property_month(spark, live)
    if {"lead", "visit"} <= set(live):
        out["leasing_month"] = spark.sql(LEASING, **{n: live[n] for n in ("lead", "visit", "lease", "property")})
    return {name: frame.withColumnRenamed("key", {"dim_unit": "unit_key"}.get(name, name.split("_", 1)[1] + "_key"))
            if "key" in frame.columns else frame for name, frame in out.items()}


