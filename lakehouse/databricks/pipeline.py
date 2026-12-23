"""The lakehouse as a Lakeflow declarative pipeline. Not run on Databricks yet.

Only the reading of files and the table definitions are Databricks-specific. The rules come from the same
modules as the local pipeline. What differs from the local run:

* Current rows are worked out from the version log on each refresh, where the local pipeline uses MERGE.
  The result is the same, because both keep the highest sequence number per key.
* Auto Loader remembers file names, not content. A copy of a file under another name is loaded, and its
  records are then marked as duplicates; locally the whole file is skipped. Gold is the same.
* Masks apply to whoever runs the pipeline. The run-as identity must have the privacy role in access_roles, or every
  token reads as '***' and gold_leasing_month links every prospect to a lease.
"""
import json

from pyspark import cloudpickle, pipelines as dp
from pyspark.sql import functions as F

import lakehouse
from lakehouse import gold, silver
from lakehouse.normalize import COMMON, TYPES, load_mappings, normalize
from lakehouse.parse import parse_file
from lakehouse.privacy import Keys

RECORD = ("record_no int, entity string, op string, payload map<string,string>, "
          "contacts array<struct<token:string,kind:string,ciphertext:string>>")
cloudpickle.register_pickle_by_value(lakehouse)  # sends our parsing code to the workers along with the functions that use it
MAPPINGS = load_mappings()
FUNCTIONS = spark.conf.get("propintel.functions")  # noqa: F821  (spark and dbutils are provided by the pipeline)
CONTACT_COLUMNS = {name for columns in COMMON.values() for name in columns if name.endswith("_token")}


def keys():
    scope = spark.conf.get("propintel.secret_scope")  # noqa: F821
    return Keys(*(dbutils.secrets.get(scope, name).encode() for name in ("token_key", "vault_key")))  # noqa: F821


def new_files():
    """Auto Loader: each new file once, as bytes."""
    return (spark.readStream.format("cloudFiles").option("cloudFiles.format", "binaryFile")  # noqa: F821
            .option("cloudFiles.allowOverwrites", "true").option("recursiveFileLookup", "true").load(spark.conf.get("propintel.landing"))  # noqa: F821
            .where("path NOT LIKE '%manifest.json'"))


def landed():
    """New files with their path inside the landing folder, and whether their top folder has a mapping."""
    landing = spark.conf.get("propintel.landing")  # noqa: F821
    return (new_files().select(F.expr(f"substring(path, instr(path, '{landing}') + {len(landing) + 1})").alias("file"),
                               "content", F.sha2("content", 256).alias("file_hash"))
            .withColumn("mapped", F.substring_index("file", "/", 1).isin(list(MAPPINGS))))


def parsed():
    mappings, secret = MAPPINGS, keys()
    read = F.udf(lambda file, content: [json.dumps(r) for r in parse_file(
        file, bytes(content), mappings[file.split("/")[0]], secret)], "array<string>")
    return (landed().where("mapped").select("file", "file_hash", F.explode(read("file", "content")).alias("r"))
            .withColumn("r", F.from_json("r", RECORD)))


@dp.table(name="restricted_contacts", comment="Encrypted originals. The only place they exist.",
          schema=f"token STRING, kind STRING, ciphertext STRING MASK {FUNCTIONS}.contact_mask")
def restricted_contacts():
    return parsed().select(F.explode("r.contacts").alias("c")).select("c.*")


@dp.table(name="bronze_skipped_files", comment="Files in a folder that has no mapping. They are listed here and not read.")
def bronze_skipped_files():
    return landed().where("NOT mapped").select("file", "file_hash", F.current_timestamp().alias("seen_at"))


@dp.table(name="bronze_records", comment="Every raw record once per file, contact fields already replaced by tokens.")
def bronze_records():
    return parsed().select(
        F.sha2(F.concat_ws(":", "file", "file_hash", "r.record_no"), 256).alias("record_id"),
        F.substring_index("file", "/", 1).alias("source"), "file", "file_hash",
        F.current_timestamp().alias("loaded_at"), "r.record_no", "r.entity", "r.op", "r.payload")


def version_log(entity):
    bronze = spark.read.table("bronze_records")  # noqa: F821
    frames = [normalize(bronze, mapping, raw) for mapping in MAPPINGS.values()
              for raw, spec in mapping["entities"].items() if spec["to"] == entity]
    out = frames[0]
    for frame in frames[1:]:
        out = out.unionByName(frame)
    return out


def column_list(entity, extra):
    """Column definitions for a Silver table, written out so that masks can be attached."""
    columns = extra + [(c, TYPES[kind.rstrip("!")]) for c, kind in COMMON[entity].items()]
    return ", ".join(f"{name} {kind}" + (f" MASK {FUNCTIONS}.contact_mask" if name in CONTACT_COLUMNS else "")
                     for name, kind in columns)


CURRENT = [("key", "string"), ("source", "string"), ("seq", "bigint"), ("effective_at", "timestamp"),
           ("is_deleted", "boolean"), ("row_hash", "string")]
LOG = [("record_id", "string"), ("file_hash", "string"), ("mapping_version", "string"), ("source", "string"), ("raw_entity", "string"),
       ("key", "string"), ("raw_key", "string"), ("seq", "bigint"), ("effective_at", "timestamp"), ("op", "string"),
       ("snapshot", "string"), ("reasons", "array<string>")]


def silver_tables(entity):
    @dp.materialized_view(name=f"silver_log_{entity}", schema=column_list(entity, LOG))
    def log():
        return version_log(entity)

    @dp.materialized_view(name=f"silver_{entity}", schema=column_list(entity, CURRENT))
    def current():
        rows = spark.read.table(f"silver_log_{entity}")  # noqa: F821
        return silver.current(silver.good(rows).unionByName(silver.snapshot_deletes(rows)), entity)


for _entity in COMMON:
    silver_tables(_entity)


@dp.materialized_view(name="silver_lease_history", comment="Lease history, slowly changing dimension type 2.")
def silver_lease_history():
    return silver.history(spark.read.table("silver_log_lease"), "lease").drop(*CONTACT_COLUMNS)  # noqa: F821


def split():
    return silver.split_orphans({e: spark.read.table(f"silver_{e}") for e in COMMON})  # noqa: F821


@dp.materialized_view(name="silver_record_outcomes", comment="What happened to every raw record.")
def silver_record_outcomes():
    orphans, out = split()[1], silver.unmapped(spark.read.table("bronze_records"), MAPPINGS)  # noqa: F821
    for entity in COMMON:
        log = spark.read.table(f"silver_log_{entity}")  # noqa: F821
        out = out.unionByName(silver.outcomes(log, entity, orphans.get(entity)))
    return out


@dp.materialized_view(name="silver_quarantine", comment="Records held back, with the reasons.")
def silver_quarantine():
    good = None
    for entity in COMMON:
        rows = silver.good(spark.read.table(f"silver_log_{entity}")).select("raw_entity", "key", "seq")  # noqa: F821
        good = rows if good is None else good.union(rows)
    return silver.quarantine(spark.read.table("silver_record_outcomes"), good)  # noqa: F821


@dp.materialized_view(name="silver_schema_drift", comment="Fields that no mapping mentions.")
def silver_schema_drift():
    return silver.drift(spark.read.table("bronze_records"), MAPPINGS)  # noqa: F821


# In a pipeline, spark.sql can't be given DataFrames, so the live rows get names that the Gold SQL can use.
def live_view(entity):
    @dp.temporary_view(name=f"live_{entity}", comment="Silver rows whose parents all exist.")
    def live():
        return split()[0][entity]


for _entity in COMMON:
    live_view(_entity)
LIVE = {entity: f"live_{entity}" for entity in COMMON}


# region_id is on the table, so regional managers can query it directly and see only their rows.
@dp.materialized_view(name="gold_property_month", row_filter=f"ROW FILTER {FUNCTIONS}.region_filter ON (region_id)")
def gold_property_month():
    return spark.sql(gold.property_month_sql().format_map(LIVE))  # noqa: F821


@dp.materialized_view(name="gold_dim_property", row_filter=f"ROW FILTER {FUNCTIONS}.region_filter ON (region_id)")
def gold_dim_property():
    return gold.dim_property(spark.read.table("live_property"))  # noqa: F821


@dp.materialized_view(name="gold_leasing_month", row_filter=f"ROW FILTER {FUNCTIONS}.region_filter ON (region_id)")
def gold_leasing_month():
    return spark.sql(gold.LEASING.format_map(LIVE))  # noqa: F821
