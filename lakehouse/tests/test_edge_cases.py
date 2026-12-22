"""Awkward loads, on a tiny source with its own mapping: files in parts, contradictions, late mapping fixes."""
from pathlib import Path

from pyspark.sql import functions as F

from lakehouse import silver
from lakehouse.normalize import load_mappings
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


def small_lake(spark, tmp_path, rows):
    """Houses and rooms files for each version, loaded with a mapping that the test may change."""
    mapping = load_mappings(Path(__file__).parent)["pms_delta"]
    mapping["entities"] = {k: v for k, v in mapping["entities"].items() if k in ("houses", "rooms")}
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
