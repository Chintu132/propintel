"""Awkward loads, on a tiny source with its own mapping: files in parts, contradictions, late mapping fixes."""
from pathlib import Path

from pyspark.sql import functions as F

from lakehouse import silver
from lakehouse.normalize import load_mappings, normalize
from lakehouse.pipeline import Lakehouse
from lakehouse.privacy import Keys

HOUSE = "version,written,house,called,part,cls,yr,n,town\n1,2025-01-31,TC,Test Court,southgate,B,2001,3,Dunmore\n"
ROOMS = "version,written,house,room,beds,ft,demo\n"


def room(number, version=1, beds="one", feet=700, written="2025-01-31"):
    return f"{version},{written},TC,{number},{beds},{feet},n\n"


def test_awkward_loads(spark, tmp_path):
    landing, mapping = tmp_path / "landing", load_mappings(Path(__file__).parent)["pms_delta"]
    mapping["entities"] = {k: v for k, v in mapping["entities"].items() if k in ("houses", "rooms")}
    mapping["entities"]["rooms"]["snapshot"] = {}
    lake = Lakehouse(spark, tmp_path / "out", Keys.from_env(), {"pms_delta": mapping})

    def load(folder, name, text):
        path = landing / "pms_delta" / folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def rooms():
        lake.bronze(landing)
        lake.silver()
        return {r.unit_number: r.sqft for r in lake.read("silver/unit").where("NOT is_deleted").collect()}

    def held():
        return {(r.raw_key, *r.reasons) for r in lake.read("silver/quarantine").collect()}

    # Export 2 arrives in two parts. After the first part room 2 looks removed; the second part brings it back.
    load("1", "houses.csv", HOUSE)
    load("1", "rooms.csv", ROOMS + room(1) + room(2))
    load("2a", "rooms.csv", ROOMS + room(1, 2, feet=710))
    assert rooms() == {"1": 710}
    load("2b", "rooms.csv", ROOMS + room(2, 2, feet=720))
    assert rooms() == {"1": 710, "2": 720}

    # The same key and version with other content is reported. An unreadable version does not look like a removal.
    load("2c", "rooms.csv", ROOMS + room(2, 2, feet=999))
    load("3", "rooms.csv", ROOMS + room(1, 3, feet=730) + room(2, "??") + room(3, 3, beds="loft"))
    after = rooms()
    assert after["1"] == 730 and after["2"] in (720, 999) and "3" not in after
    assert held() == {("2", "conflicting_version"), ("2", "missing_sequence"), ("3", "unknown_code:unit_type")}

    # A later fix to the mapping releases rows from files that were loaded before, and a folder with no mapping is logged.
    mapping["entities"]["rooms"]["columns"]["unit_type"]["codes"]["loft"] = "studio"
    (landing / "pms_unknown").mkdir()
    assert rooms()["3"] == 700
    assert held() == {("2", "conflicting_version"), ("2", "missing_sequence")}
    log = {r.file: r.outcome for r in lake.read("bronze/files").collect()}
    assert log.pop("pms_unknown") == "no_mapping" and set(log.values()) == {"loaded"}
    assert lake.read("silver/record_outcomes").count() == lake.read("bronze/records").count()

    # A run that stopped after writing Bronze but before its file log repeats cleanly.
    spark.sql(f"DELETE FROM delta.`{lake.path('bronze/files')}`")
    before = lake.read("bronze/records").count()
    assert lake.bronze(landing) == 0 and lake.read("bronze/records").count() == before
    assert {r.outcome for r in lake.read("bronze/files").where("file <> 'pms_unknown'").collect()} == {"loaded"}


def small_lake(spark, tmp_path, rows, entities=("houses", "rooms")):
    """Houses and rooms files for each version, loaded with a mapping that the test may change."""
    mapping = load_mappings(Path(__file__).parent)["pms_delta"]
    mapping["entities"] = {k: v for k, v in mapping["entities"].items() if k in entities}
    for version, text in rows.items():
        folder = tmp_path / "landing" / "pms_delta" / version
        folder.mkdir(parents=True)
        (folder / "houses.csv").write_text(HOUSE, encoding="utf-8")
        (folder / "rooms.csv").write_text(ROOMS + text, encoding="utf-8")
    lake = Lakehouse(spark, tmp_path / "out", Keys.from_env(), {"pms_delta": mapping})
    lake.bronze(tmp_path / "landing")
    return lake, mapping


def test_a_mapping_change_takes_back_rows_it_makes_invalid(spark, tmp_path):
    lake, mapping = small_lake(spark, tmp_path, {
        "1": room(1) + room(2, beds="two") + room(3), "2": room(1, 2, beds="two", feet=710)})

    def rooms(live):
        return {r.unit_number: (r.unit_type, r.sqft) for r in live["unit"].collect()}

    assert rooms(lake.silver()) == {"1": ("2BR", 710), "2": ("2BR", 700), "3": ("1BR", 700)}
    del mapping["entities"]["rooms"]["columns"]["unit_type"]["codes"]["two"]
    # Room 1 goes back to its last valid version and room 2, which has none, disappears.
    assert rooms(lake.silver()) == {"1": ("1BR", 700), "3": ("1BR", 700)}
    assert {(r.raw_key, r.seq) for r in lake.read("silver/quarantine").collect()} == {("1", 2), ("2", 1)}


def test_a_conflict_reports_the_version_that_is_really_used(spark, tmp_path):
    lake, _ = small_lake(spark, tmp_path, {"1": room(1)})
    lake.silver()
    update = lake.read("silver/log/unit").withColumn("record_id", F.lit("a"))
    # A delete with the same key and sequence number, and a higher record id than the update.
    log = update.unionByName(update.withColumn("record_id", F.lit("b")).withColumn("op", F.lit("delete")))
    used = silver.latest(silver.good(log)).first().record_id
    found = {r.record_id: (r.outcome, r.reasons) for r in silver.outcomes(log, "unit").collect()}
    assert used == "b" and found == {"b": ("applied", []), "a": ("quarantined", ["conflicting_version"])}


def test_a_sealed_value_is_held_back_and_never_used_as_data(spark, tmp_path):
    lake, mapping = small_lake(spark, tmp_path, {"1": room(1)}, entities=("houses",))
    lake.silver()
    mapping["entities"]["rooms"] = load_mappings(Path(__file__).parent)["pms_delta"]["entities"]["rooms"]  # mapped too late
    assert lake.silver()["unit"].count() == 0
    (row,) = lake.read("silver/quarantine").collect()
    assert set(row.reasons) == {"sealed_key", *(f"sealed_value:{c}" for c in (
        "property_id", "unit_number", "unit_type", "sqft", "is_model"))}


def test_a_lease_without_a_positive_term_is_held_back(spark):
    mapping = load_mappings(Path(__file__).parent)["pms_delta"]
    text = {"version": "1", "written": "2025-01-31", "house": "TC", "room": "1", "a": "20250105", "b": "20260104",
            "rent": "1000", "free": "0", "t": "n", "s": "20250102"}
    rows = [(term, "f", "pms_delta", "lets", "upsert", {**text, "let": f"L{term}", "m": term}) for term in ("12", "0", "-1")]
    bronze = spark.createDataFrame(rows, "record_id string, file_hash string, source string, entity string, op string, "
                                         "payload map<string,string>")
    found = {r.record_id: (r.term_months, r.reasons) for r in normalize(bronze, mapping, "lets").collect()}
    bad = (None, ["bad_value:term_months"])
    assert found == {"12": (12, []), "0": bad, "-1": bad}


def test_only_the_same_entity_can_correct_a_bad_record(spark):
    """A lease and a unit can both be called 7. A good unit says nothing about the lease."""
    held = [(e, "s", e, "7", "s|7", 1, "quarantined", ["bad_value:x"]) for e in ("lets", "rooms")]
    results = spark.createDataFrame(held, "record_id string, source string, raw_entity string, raw_key string, key string, "
                                          "seq bigint, outcome string, reasons array<string>")
    good = spark.createDataFrame([("rooms", "s|7", 2)], "raw_entity string, key string, seq bigint")
    assert {r.raw_entity: r.status for r in silver.quarantine(results, good).collect()} == {"lets": "open", "rooms": "corrected"}
