"""Silver rules as plain DataFrame functions, shared by the local pipeline and the Databricks bundle.

The version log of a table holds every record ever received for it, good or bad. Everything here is worked
out from that log by sequence number, so the order in which files arrive doesn't matter.
"""
from pyspark.sql import Window, functions as F

from lakehouse.normalize import COMMON, PARENTS, SYSTEM
from lakehouse.parse import UNREADABLE, known_fields


TIES = ("op", "record_id")  # who wins when versions share a key and sequence number: a delete first, then the lowest id


def good(log):
    return log.where(F.size("reasons") == 0)


def snapshot_deletes(log):
    """A key that is missing from the next snapshot was removed at the source. Bad rows still count as present."""
    # A row whose own export time can't be read still belongs to its file's export.
    file_seq = F.max("seq").over(Window.partitionBy("file_hash", "raw_entity"))
    file_time = F.max("effective_at").over(Window.partitionBy("file_hash", "raw_entity"))
    rows = (log.where("snapshot IS NOT NULL").withColumn("seq", F.coalesce("seq", file_seq))
            .withColumn("effective_at", F.coalesce("effective_at", file_time)).where("seq IS NOT NULL"))
    exports = rows.select("source", "raw_entity", "snapshot", "seq", "effective_at").distinct()
    order = Window.partitionBy("source", "raw_entity", "snapshot").orderBy("seq")
    following = exports.select("source", "raw_entity", "snapshot", "seq", F.lead("seq").over(order).alias("next_seq"),
                               F.lead("effective_at").over(order).alias("next_at")).where("next_seq IS NOT NULL")
    held = rows.select("source", "raw_entity", "snapshot", "key", "raw_key", "seq").distinct()
    later = held.select("source", "raw_entity", "snapshot", "key", F.col("seq").alias("next_seq"))
    gone = (held.join(following, ["source", "raw_entity", "snapshot", "seq"])
            .join(later, ["source", "raw_entity", "snapshot", "key", "next_seq"], "left_anti"))
    made = {"seq": F.col("next_seq"), "effective_at": F.col("next_at"), "op": F.lit("delete"),
            "reasons": F.array().cast("array<string>")}
    kept = ("source", "raw_entity", "key", "raw_key", "snapshot")
    return gone.select(*kept, *[made.get(c, F.lit(None).cast(log.schema[c].dataType)).alias(c)
                                for c in log.columns if c not in kept])


def latest(changes):
    """The newest version of each key."""
    order = Window.partitionBy("key").orderBy(F.col("seq").desc(), *TIES)
    return changes.withColumn("_n", F.row_number().over(order)).where("_n = 1").drop("_n")


def content(entity):
    """A hash of what a row says, to tell a repeat from a change."""
    return F.sha2(F.to_json(F.struct("op", *COMMON[entity])), 256)


def current(changes, entity):
    return latest(changes).select("key", "source", "seq", "effective_at", (F.col("op") == "delete").alias("is_deleted"),
                                  content(entity).alias("row_hash"), *COMMON[entity])


def history(log, entity):
    """Slowly changing dimension, type 2: one row per version that really differs, with its dates.

    Versions follow the sequence number. If a source's clock steps back, the later version keeps the earlier
    one's time, so intervals never overlap. Two changes at the same moment give the first one no duration."""
    columns = list(COMMON[entity])
    versions = good(log).unionByName(snapshot_deletes(log))
    first = Window.partitionBy("key", "seq").orderBy(*TIES)
    versions = versions.withColumn("_n", F.row_number().over(first)).where("_n = 1")
    state = F.when(F.col("op") == "delete", F.lit("deleted")).otherwise(F.sha2(F.to_json(F.struct(*columns)), 256))
    order = Window.partitionBy("key").orderBy("seq")
    versions = (versions.withColumn("_state", state).withColumn("_before", F.lag("_state").over(order))
                .where("_before IS NULL OR _before <> _state"))
    so_far = order.rowsBetween(Window.unboundedPreceding, Window.currentRow)
    versions = versions.withColumn("effective_at", F.max("effective_at").over(so_far))
    return (versions.withColumn("valid_to", F.lead("effective_at").over(order))
            .where("op <> 'delete'")
            .select("key", "source", "seq", F.col("effective_at").alias("valid_from"), "valid_to",
                    F.col("valid_to").isNull().alias("is_current"), *columns))


def split_orphans(tables):
    """{table: rows whose parents all exist}, {table: rows with a missing parent and the reason}.

    Checked after every merge and not at load time, so a row that arrives before its parent is only held back
    until the parent turns up."""
    live, orphans = {}, {}
    for entity, parents in PARENTS.items():  # parents come before children in this order
        if entity not in tables:
            continue
        rows = tables[entity].where("NOT is_deleted")
        for column, parent, parent_column in parents:
            ids = live[parent].select(F.col(parent_column).alias(column)).distinct()
            missing = rows.join(ids, column, "left_anti").select("key", F.lit(f"orphan_key:{parent}").alias("reason"))
            orphans[entity] = orphans[entity].unionByName(missing) if entity in orphans else missing
            rows = rows.join(ids, column, "left_semi")
        live[entity] = rows
    return live, orphans


def outcomes(log, entity, orphans=None):
    """What happened to every record: applied, superseded, duplicate, quarantined or orphan. Nothing is left out."""
    usable = F.size("reasons") == 0
    base = log.select(*SYSTEM, content(entity).alias("_content"))
    # The same key and sequence number with other content is a contradiction, not a repeat. The one that
    # the current table and the history use is kept, and the others are reported.
    first = F.first("_content").over(Window.partitionBy("key", "seq", usable).orderBy(*TIES))
    base = base.withColumn("_first", first).withColumn(
        "reasons", F.when(usable & (F.col("_content") != F.col("_first")), F.array(F.lit("conflicting_version")))
        .otherwise(F.col("reasons")))
    same = Window.partitionBy("key", "seq", usable).orderBy(*TIES)
    newest = Window.partitionBy("key", usable)
    ranked = base.withColumn("_copy", F.row_number().over(same)).withColumn("_top", F.max("seq").over(newest))
    if orphans is None:
        ranked = ranked.withColumn("reason", F.lit(None).cast("string"))
    else:
        ranked = ranked.join(orphans.groupBy("key").agg(F.min("reason").alias("reason")), "key", "left")
    outcome = (F.when(~usable, "quarantined").when(F.col("_copy") > 1, "duplicate")
               .when(F.col("seq") < F.col("_top"), "superseded")
               .when(F.col("reason").isNotNull(), "orphan").otherwise("applied"))
    return ranked.withColumn("outcome", outcome).select(
        "record_id", "file_hash", "source", "raw_entity", "raw_key", "key", "seq", "outcome",
        F.when(~usable, F.col("reasons")).when(F.col("outcome") == "orphan", F.array("reason"))
        .otherwise(F.array().cast("array<string>")).alias("reasons"))


def quarantine(results, good_versions):
    """Rows held back, with their reasons. 'corrected' means a later good version of the same record arrived.

    Different entities can use the same key, so the entity is compared too."""
    held = results.where(F.col("outcome").isin("quarantined", "orphan"))
    fixed = (good_versions.join(F.broadcast(held.select("raw_entity", "key").distinct()), ["raw_entity", "key"], "left_semi")
             .groupBy("raw_entity", "key").agg(F.max("seq").alias("_good")))
    status = F.when((F.col("outcome") == "quarantined") & (F.col("_good") > F.col("seq")), "corrected").otherwise("open")
    return held.join(fixed, ["raw_entity", "key"], "left").withColumn("status", status).select(
        "record_id", "source", "raw_entity", "raw_key", "seq", "outcome", "reasons", "status")


def unmapped(bronze, mappings):
    """Records no mapping covers (a new entity, or text that could not be read) are held back, not dropped."""
    known = [F.struct(F.lit(s).alias("source"), F.lit(raw).alias("entity")) for s, m in mappings.items() for raw in m["entities"]]
    reason = F.when(F.col("entity") == UNREADABLE, "unreadable_record").otherwise("unknown_entity")
    nothing = F.lit(None).cast("string")
    return bronze.where(~F.struct("source", "entity").isin(known)).select(
        "record_id", "file_hash", "source", F.col("entity").alias("raw_entity"), nothing.alias("raw_key"),
        nothing.alias("key"), F.lit(None).cast("bigint").alias("seq"), F.lit("quarantined").alias("outcome"),
        F.array(reason).alias("reasons"))


def drift(bronze, mappings):
    """Fields that no mapping mentions, and the file each one first appeared in."""
    known = [f"{s}/{raw}/{name}" for s, m in mappings.items() for raw in m["entities"] for name in known_fields(m, raw)]
    seen = (bronze.where(F.col("entity") != UNREADABLE)
            .select("source", "entity", "file", F.explode(F.map_keys("payload")).alias("field"))
            .groupBy("source", "entity", "field").agg(F.min("file").alias("first_file"), F.count("*").alias("records")))
    return seen.where(~F.concat_ws("/", "source", "entity", "field").isin(known))
