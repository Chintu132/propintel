"""Run the lakehouse locally: raw files to Bronze, Silver and Gold Delta tables.

    python -m lakehouse.pipeline --landing landing --out warehouse

It can be run again at any time; files that were already loaded are skipped. The two keys come from
LAKEHOUSE_TOKEN_KEY and LAKEHOUSE_VAULT_KEY.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import reduce
import json
from pathlib import Path
import sys
import time
from uuid import uuid4

from delta import DeltaTable, configure_spark_with_delta_pip
from pyspark import StorageLevel
from pyspark.sql import SparkSession, functions as F

from lakehouse import gold, silver
from lakehouse.normalize import COMMON, known_fields, load_mappings, normalize
from lakehouse.parse import parse_file
from lakehouse.privacy import Keys

RECORD = ("record_no int, entity string, op string, payload map<string,string>, "
          "contacts array<struct<token:string,kind:string,ciphertext:string>>")


def local_spark():
    builder = (SparkSession.builder.master("local[4]").appName("propintel-lakehouse")
               .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
               .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog")
               # Short jobs: the JVM's slower, deeper compiler would cost more than it saves.
               .config("spark.driver.extraJavaOptions", "-XX:TieredStopAtLevel=1 -XX:+UseSerialGC")
               .config("spark.driver.memory", "1200m").config("spark.sql.shuffle.partitions", "4")
               .config("spark.databricks.delta.snapshotPartitions", "1").config("spark.ui.enabled", "false")
               .config("spark.sql.session.timeZone", "UTC").config("spark.sql.debug.maxToStringFields", "0"))
    spark = configure_spark_with_delta_pip(builder).getOrCreate()
    spark.sparkContext.setLogLevel("ERROR")
    return spark


class Lakehouse:
    def __init__(self, spark, root, keys, mappings=None):
        self.spark, self.root, self.keys = spark, Path(root), keys
        self.mappings = mappings or load_mappings()

    # ---- storage
    def path(self, table):
        return str(self.root / table)

    def exists(self, table):
        return DeltaTable.isDeltaTable(self.spark, self.path(table))

    def read(self, table):
        return self.spark.read.format("delta").load(self.path(table))

    def save(self, frame, table, mode="overwrite"):
        writer = frame.write.format("delta").mode(mode)
        (writer.option("overwriteSchema", "true") if mode == "overwrite" else writer).save(self.path(table))

    def merge(self, frame, table, match, update=None):
        """Insert new rows and, when `update` is given, replace a stored row only if the condition holds."""
        if not self.exists(table):
            self.save(frame.limit(0), table)
        step = DeltaTable.forPath(self.spark, self.path(table)).alias("t").merge(frame.alias("s"), match)
        if update:
            step = step.whenMatchedUpdateAll(condition=update)
        step.whenNotMatchedInsertAll().execute()

    # ---- bronze
    def bronze(self, landing, only=None):
        """Load new files once each, by content. A copy under another name is logged and skipped."""
        batch, landing = str(uuid4()), Path(landing).resolve()
        wanted = sorted(p for s in self.mappings if (landing / s).exists() for p in (landing / s).rglob("*") if p.is_file())
        wanted = [p for p in wanted if only is None or p.relative_to(landing).as_posix() in only]
        if not wanted:
            return 0
        prefix = len(landing.as_posix()) + 1
        files = (self.spark.read.format("binaryFile").load([p.as_posix() for p in wanted])
                 .select(F.expr(f"substring(replace(path, 'file:', ''), instr(replace(path, 'file:', ''), "
                                f"'{landing.as_posix()}') + {prefix})").alias("file"), "content",
                         F.sha2("content", 256).alias("file_hash")))
        listed = files.select("file", "file_hash").collect()
        log = {(r.file, r.file_hash) for r in self.read("bronze/files").select("file", "file_hash").collect()
               } if self.exists("bronze/files") else set()
        # Bronze itself decides what is loaded: a run that stopped before writing its file log is safe to repeat.
        loaded = {r.file_hash for r in self.read("bronze/records").select("file_hash").distinct().collect()
                  } if self.exists("bronze/records") else set()
        fresh, entries = [], []
        for file, file_hash in sorted((r.file, r.file_hash) for r in listed):
            first = file_hash not in loaded
            if first:
                loaded.add(file_hash)
                fresh.append(file)
            if (file, file_hash) not in log:
                entries.append((file, file_hash, batch, "loaded" if first else "duplicate_content"))
        if fresh:
            mappings, keys = self.mappings, self.keys
            # Records cross from Python to Spark as JSON text, which is about twice as fast as nested types.
            read = F.udf(lambda file, content: [json.dumps(r) for r in parse_file(
                file, bytes(content), mappings[file.split("/")[0]], keys)], "array<string>")
            parsed = (files.where(F.col("file").isin(fresh)).repartition(8)
                      .select("file", "file_hash", F.explode(read("file", "content")).alias("r"))
                      .withColumn("r", F.from_json("r", RECORD)).persist(StorageLevel.DISK_ONLY))
            contacts = parsed.select(F.explode("r.contacts").alias("c")).select("c.*").dropDuplicates(["token"])
            self.merge(contacts, "restricted/contacts", "t.token = s.token")  # originals are safe before tokens are used
            self.save(parsed.select(
                F.sha2(F.concat_ws(":", "file_hash", "r.record_no"), 256).alias("record_id"),
                F.substring_index("file", "/", 1).alias("source"), "file", "file_hash", F.lit(batch).alias("batch_id"),
                F.current_timestamp().alias("loaded_at"), "r.record_no", "r.entity", "r.op", "r.payload"),
                "bronze/records", "append")
            parsed.unpersist()
        if entries:
            self.save(self.spark.createDataFrame(entries, "file string, file_hash string, batch_id string, outcome string")
                      .withColumn("logged_at", F.current_timestamp()), "bronze/files", "append")
        return len(fresh)

    # ---- silver
    def _new_versions(self, entity):
        """Normalise the Bronze files this table has not seen, and add them to its version log."""
        table, bronze = f"silver/log/{entity}", self.read("bronze/records")
        feeds = [(mapping, raw) for mapping in self.mappings.values()
                 for raw, spec in mapping["entities"].items() if spec["to"] == entity]
        if not feeds:
            return False
        if self.exists(table):
            bronze = bronze.join(self.read(table).select("file_hash").distinct(), "file_hash", "left_anti")
            if bronze.where(F.col("entity").isin([raw for _, raw in feeds])).isEmpty():
                return True
        frames = [normalize(bronze, mapping, raw) for mapping, raw in feeds]
        new = frames[0]
        for frame in frames[1:]:
            new = new.unionByName(frame)
        self.save(new, table, "append")
        return True

    def _apply(self, entity):
        if not self._new_versions(entity):
            return None
        log = self.read(f"silver/log/{entity}")
        changes = silver.current(silver.good(log).unionByName(silver.snapshot_deletes(log)), entity)
        self.merge(changes, f"silver/{entity}", "t.key = s.key", update="s.seq > t.seq")
        return entity

    def silver(self):
        with ThreadPoolExecutor(3) as pool:
            entities = [e for e in pool.map(self._apply, COMMON) if e]
        self.save(silver.history(self.read("silver/log/lease"), "lease"), "silver/lease_history")
        live, orphans = silver.split_orphans({e: self.read(f"silver/{e}") for e in entities})
        results = self._unmapped()
        for entity in entities:
            results = results.unionByName(silver.outcomes(self.read(f"silver/log/{entity}"), orphans.get(entity)))
        self.save(results, "silver/record_outcomes")
        logs = [silver.good(self.read(f"silver/log/{entity}")).select("key", "seq") for entity in entities]
        self.save(silver.quarantine(self.read("silver/record_outcomes"), reduce(lambda a, b: a.union(b), logs)),
                  "silver/quarantine")
        self._drift()
        return live

    def _unmapped(self):
        """Records no mapping covers (a new entity, or text that could not be read) are held back, not dropped."""
        known = [F.struct(F.lit(s).alias("source"), F.lit(raw).alias("entity"))
                 for s, m in self.mappings.items() for raw in m["entities"]]
        rows = self.read("bronze/records").where(~F.struct("source", "entity").isin(known))
        reason = F.when(F.col("entity") == "_unreadable", "unreadable_record").otherwise("unknown_entity")
        nothing = F.lit(None).cast("string")
        return rows.select("record_id", "file_hash", "source", F.col("entity").alias("raw_entity"),
                           nothing.alias("raw_key"), nothing.alias("key"), F.lit(None).cast("bigint").alias("seq"),
                           F.lit("quarantined").alias("outcome"), F.array(reason).alias("reasons"))

    def _drift(self):
        """Fields that no mapping mentions: kept in Bronze and listed here for someone to look at."""
        known = [f"{s}/{raw}/{name}" for s, m in self.mappings.items() for raw in m["entities"]
                 for name in known_fields(m, raw)]
        seen = (self.read("bronze/records").where("entity <> '_unreadable'")
                .select("source", "entity", "file", F.explode(F.map_keys("payload")).alias("field"))
                .groupBy("source", "entity", "field").agg(F.min("file").alias("first_file"), F.count("*").alias("records")))
        self.save(seen.where(~F.concat_ws("/", "source", "entity", "field").isin(known)), "silver/schema_drift")

    # ---- gold
    def gold(self, live):
        frames = gold.build(self.spark, live)
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(lambda item: self.save(item[1].coalesce(1), f"gold/{item[0]}"), frames.items()))
        return sorted(frames)

    def run(self, landing, only=None):
        started = time.time()
        files = self.bronze(landing, only)
        live = self.silver()
        tables = self.gold(live)
        counts = {r.outcome: r["count"] for r in self.read("silver/record_outcomes").groupBy("outcome").count().collect()}
        return {"new_files": files, "outcomes": counts, "gold_tables": tables, "seconds": round(time.time() - started)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--landing", default="landing")
    parser.add_argument("--out", default="warehouse")
    args = parser.parse_args(argv)
    result = Lakehouse(local_spark(), args.out, Keys.from_env()).run(args.landing)
    for name, value in result.items():
        print(f"{name}: {value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
