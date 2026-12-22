"""The lakehouse claims, checked on real Delta tables. Every expected number comes from the fault manifest or Postgres."""
import os
from pathlib import Path
import random
import re
import shutil

import psycopg
import pytest
from pyspark.sql import functions as F

from conftest import SLICE, digest
from lakehouse import reconcile
from lakehouse.feeds import person
from lakehouse.gold import ADDITIVE
from lakehouse.normalize import load_mappings, match_community
from lakehouse.pipeline import Lakehouse
from lakehouse.privacy import Keys

# Every form a fake contact can take. Plain digits must stand alone, or hex hashes would match by chance.
CONTACT = r"(?i)fakename|fake\.resident|000[- ]555[- ]?\d|(?<![0-9a-z])000555\d{5}(?![0-9a-z])"


def faults(run, *kinds):
    found = [f for f in run["manifest"]["faults"] if f["kind"] in kinds]
    assert found
    return found


# ---------------------------------------------------------------- Gold equals the app's own numbers

def test_gold_property_month_equals_the_postgres_view(house):
    expected = reconcile.from_postgres(os.environ["PROPINTEL_READER_DSN"])
    actual = reconcile.from_gold(house.read("gold/property_month"))
    assert len(expected) == 24 * 18 and len(ADDITIVE) == 35
    assert reconcile.differences(expected, actual) == []


def test_every_additive_postgres_column_is_compared():
    with psycopg.connect(os.environ["PROPINTEL_READER_DSN"]) as conn:
        columns = [c.name for c in conn.execute("SELECT * FROM analytics.property_month LIMIT 0").description]
    assert set(columns) - {"property_id", "region_id", "month_end"} == set(ADDITIVE)


def test_the_comparison_notices_one_cent_and_one_unit(house):
    actual = reconcile.from_gold(house.read("gold/property_month"))
    wrong = {k: dict(v) for k, v in actual.items()}
    first = min(wrong)
    wrong[first]["rent_charged"] += type(wrong[first]["rent_charged"])("0.01")
    wrong[first]["occupied_units"] += 1
    assert {d[2] for d in reconcile.differences(actual, wrong)} == {"rent_charged", "occupied_units"}


# ---------------------------------------------------------------- every planted fault

def test_every_raw_record_has_exactly_one_outcome(house):
    records, results = house.read("bronze/records"), house.read("silver/record_outcomes")
    assert records.count() == results.count() == results.select("record_id").distinct().count()
    assert records.join(results, "record_id", "left_anti").count() == 0


def test_the_quarantine_holds_the_planted_bad_records_and_nothing_else(house, full):
    planted = faults(full, "bad_type", "unknown_code", "orphan_key", "unknown_community")
    expected = {(f["source"], f["key"], f["reason"]) for f in planted}
    rows = house.read("silver/quarantine").collect()
    assert {(r.source, r.raw_key, reason) for r in rows for reason in r.reasons} == expected
    replayed = {f["key"] for f in planted if f["source"] == "pms_beta" and f["kind"] == "bad_type"}  # sent twice
    assert len(rows) == len(planted) + len(replayed)
    status = {(r.source, r.raw_key): r.status for r in rows}
    for f in planted:
        later = f["kind"] in ("bad_type", "unknown_code")
        assert status[(f["source"], f["key"])] == ("corrected" if later else "open"), f


def test_duplicate_files_are_skipped(house, full):
    """The two files are identical, so either may be the one that is loaded, but only one of them."""
    log = {r.file: r.outcome for r in house.read("bronze/files").collect()}
    planted = faults(full, "duplicate_file")
    for f in planted:
        assert sorted((log[f["file"]], log[f["original"]])) == ["duplicate_content", "loaded"]
    skipped = [file for file, outcome in log.items() if outcome == "duplicate_content"]
    assert len(skipped) == len(planted)
    assert house.read("bronze/records").where(F.col("file").isin(skipped)).count() == 0


def test_a_replayed_batch_changes_nothing(house, full):
    (fault,) = faults(full, "replayed_batch")
    results = house.read("silver/record_outcomes").where("outcome = 'duplicate'")
    assert results.count() == fault["records"] - len([f for f in faults(full, "bad_type") if f["source"] == "pms_beta"])


def test_late_events_lose_to_newer_ones_and_history_keeps_both(house, full):
    late = faults(full, "late_event")
    results = {(r.raw_key, r.seq): r.outcome for r in house.read("silver/record_outcomes")
               .where("source = 'pms_beta' AND raw_entity = 'contract'").collect()}
    history = {}
    for r in house.read("silver/lease_history").where("source = 'pms_beta'").orderBy("seq").collect():
        history.setdefault(r.key, []).append(r)
    for f in late:
        assert results[(f["key"], f["seq"])] == "superseded", f
        versions = history[f"pms_beta|{f['key']}"]
        assert len(versions) == 2 and f["seq"] in [v.seq for v in versions]
        assert versions[0].valid_to == versions[1].valid_from and not versions[0].is_current


def test_removed_records_stay_removed(house, full):
    leases = {r.key: r for r in house.read("silver/lease").where("is_deleted").collect()}
    assert set(leases) == {f"{f['source']}|{f['key']}" for f in faults(full, "removed_record")}
    assert house.read("gold/fact_lease").where(F.col("lease_key").isin(list(leases))).count() == 0
    assert house.read("silver/lease_history").where(F.col("key").isin(list(leases)) & F.col("is_current")).count() == 0


def test_new_columns_are_logged(house, full):
    drift = {(r.source, r.entity, r.field): r for r in house.read("silver/schema_drift").collect()}
    planted = {(f["source"], f["entity"], f["column"]) for f in faults(full, "new_column", "contact_in_free_text")}
    assert set(drift) == planted
    assert drift[("pms_alpha", "agreements", "paperless")].first_file == "pms_alpha/2025-07-31/agreements.csv"


def test_all_faults_in_the_manifest_have_a_test(full):
    assert {f["kind"] for f in full["manifest"]["faults"]} == {
        "bad_type", "unknown_code", "orphan_key", "unknown_community", "duplicate_file", "replayed_batch", "late_event",
        "removed_record", "new_column", "contact_in_free_text"}


def test_typed_community_names_were_all_matched_correctly(full):
    names = load_mappings()["crm"]["community_names"]
    wrong = {text: match_community(text, names) for text, slug in full["manifest"]["community_names"].items()
             if match_community(text, names) != slug}
    assert wrong == {}


# ---------------------------------------------------------------- lease history

def test_lease_history_has_no_gaps_or_overlaps(house):
    history = house.read("silver/lease_history")
    assert history.where("is_current").groupBy("key").count().where("count > 1").count() == 0
    assert history.where("valid_to <= valid_from").count() == 0
    live = house.read("silver/lease").where("NOT is_deleted")
    columns = ["key", "end_on", "notice_on", "move_out_on", "monthly_rent"]
    assert live.select(columns).exceptAll(history.where("is_current").select(columns)).count() == 0


# ---------------------------------------------------------------- privacy

def leaks(house, folder):
    found = {}
    for path in Path(house.path(folder)).rglob("_delta_log"):
        table = path.parent.relative_to(house.root).as_posix()
        text = F.to_json(F.struct("*"))
        found[table] = house.read(table).where(text.rlike(CONTACT)).count()
    assert found
    return {t: n for t, n in found.items() if n}


def test_no_contact_value_in_gold_silver_bronze_or_logs(house, full):
    assert leaks(house, "gold") == {}
    assert leaks(house, "silver") == {}
    assert leaks(house, "bronze") == {}
    assert "outcomes:" in full["log"] and not re.search(CONTACT, full["log"])
    for key in ("LAKEHOUSE_TOKEN_KEY", "LAKEHOUSE_VAULT_KEY"):
        assert os.environ[key] not in full["log"]


def test_the_scan_would_find_a_leak(spark, tmp_path):
    who = person(12345)
    values = [*who.values(), who["email"].upper(), who["phone"].replace("-", ""), who["phone"].replace("-", " ")]
    probe = Lakehouse(spark, tmp_path, Keys.from_env())
    probe.save(spark.createDataFrame([(v,) for v in [*values, "a000555b0001", "harmless"]], "note string"), "gold/probe")
    assert leaks(probe, "gold") == {"gold/probe": len(values)}


def test_gold_has_no_resident_tokens(house):
    for path in Path(house.path("gold")).iterdir():
        frame = house.read(f"gold/{path.name}")
        assert not [c for c in frame.columns if "token" in c]
        assert frame.where(F.to_json(F.struct("*")).contains("tok_")).count() == 0


def test_postgres_never_sees_a_contact_or_a_token():
    """Nothing loads lakehouse data into Postgres today. This fails if that changes and brings contacts along."""
    with psycopg.connect(os.environ["PROPINTEL_ADMIN_DSN"]) as conn:
        tables = conn.execute("SELECT schemaname, tablename FROM pg_tables WHERE schemaname IN ('analytics', 'app', 'ops')").fetchall()
        assert tables
        for schema, table in tables:
            assert conn.execute(f"SELECT count(*) FROM {schema}.{table} t WHERE t::text ~* %s",
                                ("fakename|fake[.]resident|000[- ]?555[- ]?[0-9]{5}|tok_",)).fetchone() == (0,), table


def test_originals_are_only_in_the_encrypted_table(house):
    vault = house.read("restricted/contacts")
    assert vault.columns == ["token", "kind", "ciphertext"]
    assert vault.where(F.col("ciphertext").rlike(CONTACT)).count() == 0
    row = vault.where("kind = 'email'").first()
    assert b"@example.invalid" in Keys.from_env().cipher().decrypt(row.ciphertext.encode()).lower()


def test_a_prospect_can_be_linked_to_a_lease_without_contact_details(house):
    row = house.read("gold/leasing_month").agg(F.sum("signed_leads").alias("a"), F.sum("leads_matched_to_a_lease").alias("b")).first()
    assert row.a > 0 and row.a == row.b


# ---------------------------------------------------------------- running again, and in any order

def test_running_twice_gives_identical_gold(house, full):
    before, records = digest(house), house.read("bronze/records").count()
    again = house.run(full["landing"])
    assert again["new_files"] == 0 and house.read("bronze/records").count() == records
    assert digest(house) == before


def test_files_in_any_order_give_identical_gold(spark, small, ordered):
    files = [p.relative_to(small["landing"]).as_posix() for p in small["landing"].rglob("*") if p.is_file()]
    files.remove("manifest.json")
    random.Random(5).shuffle(files)
    third = len(files) // 3
    shuffled = Lakehouse(spark, small["base"] / "shuffled", Keys.from_env())
    shuffled.run(small["landing"], set(files[:third]))
    shuffled.bronze(small["landing"], set(files[third:2 * third]))  # this run stops after Bronze
    shuffled.run(small["landing"])
    assert digest(shuffled) == digest(ordered)
    columns = ["key", "seq", "valid_from", "valid_to", "is_current", "end_on", "notice_on"]
    a, b = (lake.read("silver/lease_history").select(columns) for lake in (ordered, shuffled))
    assert a.exceptAll(b).count() == 0 and b.exceptAll(a).count() == 0
    assert {r.property_id for r in ordered.read("gold/dim_property").collect()} == set(SLICE)


def test_a_fourth_property_system_needs_only_a_mapping(spark, small, ordered):
    folder = small["base"] / "fourth" / "pms_delta" / "2025-01-31"
    folder.mkdir(parents=True)
    (folder / "houses.csv").write_text("version,written,house,called,part,cls,yr,n,town\n1,2025-01-31,TC,Test Court,southgate,B,2001,2,Dunmore\n")
    (folder / "rooms.csv").write_text("version,written,house,room,beds,ft,demo\n1,2025-01-31,TC,1,one,700,n\n1,2025-01-31,TC,2,two,900,n\n")
    (folder / "lets.csv").write_text("version,written,house,let,room,a,b,rent,free,t,s,m,who\n"
                                     "1,2025-01-31,TC,L1,1,20250105,20260104,1000.50,120,n,20250102,12,Avery Fakename99999\n")
    (folder / "room_months.csv").write_text("version,written,house,room,month,st,ask,pay\n"
                                            "1,2025-01-31,TC,1,20250131,full,1100,1000.50\n1,2025-01-31,TC,2,20250131,free,1300,\n")
    before = {tuple(r) for r in ordered.read("gold/property_month").collect()}
    copy = shutil.copytree(ordered.root, small["base"] / "with_fourth")
    lake = Lakehouse(spark, copy, Keys.from_env(), {**load_mappings(), **load_mappings(Path(__file__).parent)})
    lake.run(small["base"] / "fourth")
    rows = lake.read("gold/property_month").collect()
    (new,) = [r for r in rows if r.property_id == "test-court"]
    assert (new.total_units, new.occupied_units, new.vacant_ready_units, new.new_leases, new.move_ins) == (2, 1, 1, 1, 1)
    assert (str(new.in_place_rent_total), str(new.sum_new_effective_rent)) == ("1000.50", "990.50")
    assert {tuple(r) for r in rows if r.property_id != "test-court"} == before
    assert leaks(lake, "gold") == leaks(lake, "silver") == leaks(lake, "bronze") == {}
