"""The Databricks pipeline file, run locally with stand-ins for what only Databricks provides.

This proves that its table functions fit together and give the same Gold as the local pipeline. It does not
prove that the bundle deploys (scripts/databricks_run.py does that): the decorators, Auto Loader, secrets, masks and row filters are not exercised.
"""
from pathlib import Path
import shutil
import sys
import types

import pyspark
import yaml

from lakehouse.privacy import Keys

BUNDLE = Path(__file__).resolve().parents[1] / "databricks"


def test_the_bundle_points_at_files_that_exist():
    bundle = yaml.safe_load((BUNDLE / "databricks.yml").read_text(encoding="utf-8"))
    pipeline = bundle["resources"]["pipelines"]["lakehouse"]
    assert (BUNDLE / pipeline["libraries"][0]["file"]["path"]).exists() and pipeline["serverless"] is True
    for pattern in bundle["sync"]["exclude"]:  # matched at any depth, so an excluded name hides ours too
        assert not (BUNDLE / pattern.split("/")[2]).exists(), pattern
    first, second = bundle["resources"]["jobs"]["refresh"]["tasks"]
    assert (BUNDLE / first["sql_task"]["file"]["path"]).exists() and second["depends_on"] == [{"task_key": "access_rules"}]
    rules = (BUNDLE / "sql" / "access_rules.sql").read_text(encoding="utf-8")
    assert "FUNCTION region_filter" in rules and "FUNCTION contact_mask" in rules


def test_the_databricks_tables_equal_the_local_gold(spark, small, ordered, tmp_path, monkeypatch):
    tables = {}

    def register(name, **options):
        def keep(function):
            tables[name] = (function, options)
            return function
        return keep

    fake = types.ModuleType("pyspark.pipelines")
    fake.table = fake.materialized_view = fake.temporary_view = register
    monkeypatch.setitem(sys.modules, "pyspark.pipelines", fake)
    monkeypatch.setattr(pyspark, "pipelines", fake, raising=False)
    shutil.copytree(small["landing"], tmp_path / "landing")
    (tmp_path / "landing" / "pms_unknown" / "2025-01-31").mkdir(parents=True)  # a system nobody has mapped yet
    (tmp_path / "landing" / "pms_unknown" / "2025-01-31" / "doors.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    landing = (tmp_path / "landing").as_posix()
    spark.conf.set("propintel.functions", "c.s")
    spark.conf.set("propintel.landing", landing)
    keys = Keys.from_env()
    code = (BUNDLE / "pipeline.py").read_text(encoding="utf-8")
    scope = {"spark": spark, "__name__": "bundle"}
    exec(compile(code, "pipeline.py", "exec"), scope)
    scope["keys"] = lambda: keys
    scope["new_files"] = lambda: (spark.read.format("binaryFile").option("recursiveFileLookup", "true").load(landing)
                                  .where("path NOT LIKE '%manifest.json'"))
    spark.sql(f"CREATE DATABASE bundle LOCATION '{(tmp_path / 'bundle').as_posix()}'")
    spark.sql("USE bundle")
    # spark.sql in a pipeline takes no DataFrame arguments. It failed there for this reason once.
    class PipelineSpark:
        def __getattr__(self, name):
            return getattr(spark, name)

        def sql(self, query):
            return spark.sql(query)

    scope["spark"] = PipelineSpark()
    try:
        for name, (function, options) in tables.items():
            frame = function()
            declared = [part.split()[0] for part in options.get("schema", "").replace("array<string>", "a").split(", ") if part]
            assert not declared or declared == frame.columns, name
            if name.startswith("live_"):
                frame.createOrReplaceTempView(name)
            if name.startswith(("gold_", "live_")):
                continue
            frame.write.format("delta").saveAsTable(name)
        masked = [n for n, (_, o) in tables.items() if "contact_mask" in o.get("schema", "")]
        assert {"restricted_contacts", "silver_lease", "silver_log_lease", "silver_lead", "silver_log_lead"} == set(masked)
        for name in ("property_month", "dim_property", "leasing_month"):
            a, b = tables[f"gold_{name}"][0](), ordered.read(f"gold/{name}")
            assert a.count() == b.count() > 0
            assert a.exceptAll(b).count() == 0 and b.exceptAll(a).count() == 0
        assert spark.table("silver_record_outcomes").count() == spark.table("bronze_records").count()
        assert [r.file for r in spark.table("bronze_skipped_files").collect()] == ["pms_unknown/2025-01-31/doors.csv"]
        assert spark.table("bronze_records").where("source = 'pms_unknown'").count() == 0
        assert spark.table("silver_quarantine").count() >= ordered.read("silver/quarantine").count() > 0
        assert not [f for f in spark.table("silver_lease_history").columns if "token" in f]
    finally:
        for name in [n for n in tables if n.startswith("live_")]:
            spark.catalog.dropTempView(name)
        spark.sql("USE default")
        spark.sql("DROP DATABASE bundle CASCADE")
