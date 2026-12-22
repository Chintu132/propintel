"""Turn raw records into the common tables, driven only by a source's mapping file.

A mapping says which raw field fills each common column and how to read it. Everything below is generic:
there is no source name in this file. A value that can't be read is never guessed; the record keeps a list
of reasons and goes to quarantine.
"""
from difflib import SequenceMatcher
import hashlib
import json
from pathlib import Path
import re

from pyspark.sql import functions as F
from pyspark.sql.types import StringType
import yaml

from lakehouse.parse import SEALED

MAPPINGS = Path(__file__).with_name("mappings")

# Common tables: column -> type. A trailing ! marks a column that must have a value.
COMMON = {
    "property": {"property_id": "community!", "name": "text!", "region_id": "text!", "property_class": "text!",
                 "year_built": "int!", "units": "int!", "city": "text!"},
    "unit": {"property_id": "community!", "unit_number": "text!", "unit_type": "text!", "sqft": "int!",
             "is_model": "flag!"},
    "lease": {"unit_key": "ref!", "property_id": "community!", "start_on": "date!", "end_on": "date!",
              "monthly_rent": "money!", "concession_total": "money!", "lease_type": "text!",
              "previous_lease_key": "ref", "signed_on": "date!", "move_in_on": "date", "notice_on": "date",
              "move_out_on": "date", "renewal_increase_pct": "percent", "term_months": "positive!",
              "resident_name_token": "text", "resident_email_token": "text", "resident_phone_token": "text"},
    "unit_month": {"unit_key": "ref!", "month_end": "date!", "property_id": "community!", "status": "text!",
                   "market_rent": "money!", "in_place_rent": "money"},
    "ledger_month": {"lease_key": "ref!", "month_end": "date!", "property_id": "community!", "charged": "money!",
                     "collected": "money!", "balance_0_30": "money!", "balance_31_60": "money!",
                     "balance_61_90": "money!", "balance_90_plus": "money!", "former_resident": "flag!"},
    "make_ready": {"unit_key": "ref!", "property_id": "community!", "vacated_on": "date!", "ready_on": "date"},
    "work_order": {"property_id": "community!", "category": "text!", "opened_on": "date!", "completed_on": "date"},
    "lead": {"property_id": "community_name!", "created_on": "date!", "channel": "text!", "stage": "text!",
             "name_token": "text", "email_token": "text", "phone_token": "text"},
    "visit": {"lead_key": "ref!", "visited_on": "date!", "result": "text!"},
}
# Which table a row depends on: child -> (column, parent table, parent column)
PARENTS = {
    "property": [], "unit": [("property_id", "property", "property_id")],
    "lease": [("unit_key", "unit", "key")], "unit_month": [("unit_key", "unit", "key")],
    "ledger_month": [("lease_key", "lease", "key")], "make_ready": [("unit_key", "unit", "key")],
    "work_order": [("property_id", "property", "property_id")], "lead": [("property_id", "property", "property_id")],
    "visit": [("lead_key", "lead", "key")],
}


def load_mappings(*folders):
    found = {}
    for folder in folders or (MAPPINGS,):
        for path in sorted(Path(folder).glob("*.yml")):
            mapping = yaml.safe_load(path.read_text(encoding="utf-8"))
            check_mapping(mapping)
            found[mapping["source"]] = mapping
    return found


def check_mapping(mapping):
    """Fail early, with the place, when a mapping can't work."""
    for raw, spec in mapping["entities"].items():
        where = f"{mapping['source']}.{raw}"
        columns = COMMON.get(spec["to"])
        if columns is None:
            raise ValueError(f"{where}: unknown table '{spec['to']}'")
        unknown = set(spec["columns"]) - set(columns)
        missing = {c for c, kind in columns.items() if kind.endswith("!")} - set(spec["columns"])
        if unknown or missing:
            raise ValueError(f"{where}: unknown columns {sorted(unknown)}, missing columns {sorted(missing)}")
        plain = {c for c, raw_field in spec["columns"].items() if c.endswith("_token")
                 and raw_field not in mapping.get("contacts", {})}
        if plain:  # without this a real name would be stored in a column that is called a token
            raise ValueError(f"{where}: {sorted(plain)} must read fields listed under contacts")


def mapping_version(mapping, raw_entity):
    """Changes when anything that affects this entity's rows changes, so that old rows are read again."""
    parts = {k: v for k, v in mapping.items() if k != "entities"}
    text = json.dumps([parts, mapping["entities"][raw_entity], COMMON[mapping["entities"][raw_entity]["to"]]], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


# ---------------------------------------------------------------- community names typed by people

_FILLER = {"the", "apts", "apt", "apartments"}


def _plain(name):
    return " ".join(w for w in re.sub(r"[^a-z0-9 ]", " ", name.lower()).split() if w not in _FILLER)


def match_community(text, names, floor=0.85, lead=0.08):
    """The community id for a typed name, or None. A close match must also be clearly better than the next one."""
    wanted = _plain(text or "")
    scored = sorted(((SequenceMatcher(None, wanted, _plain(name)).ratio(), slug) for slug, name in names.items()),
                    reverse=True)
    if not wanted or not scored or scored[0][0] < floor:
        return None
    if scored[0][0] < 1 and len(scored) > 1 and scored[0][0] - scored[1][0] < lead:
        return None
    return scored[0][1]


# ---------------------------------------------------------------- one column

_AMOUNT = r"^-?(\d{1,3}(,\d{3})+|\d+)(\.\d{1,2})?$"


def _sealed(raw):
    """True for a value that was hidden at load time because no mapping mentioned its field yet."""
    return F.coalesce(raw.startswith(f"tok_{SEALED}_"), F.lit(False))


def _lookup(raw, table):
    pairs = [F.lit(x) for item in table.items() for x in (str(item[0]), str(item[1]))]
    return F.create_map(*pairs)[raw]


def _column(source, mapping, name, kind, rule):
    """(value, reason or null) for one common column."""
    rule = rule if isinstance(rule, dict) else {"from": rule}
    must, kind = kind.endswith("!"), kind.rstrip("!")
    raw = F.trim(F.col("payload")[rule["from"]])
    problem = "bad_value"
    if "codes" in rule:
        value, problem = _lookup(raw, rule["codes"]), "unknown_code"
        if kind == "flag":
            value = value == "true"
    elif kind == "text":
        value = raw
    elif kind == "ref":
        value = F.concat(F.lit(f"{source}|"), raw)
    elif kind == "date":
        value = F.to_date(F.try_to_timestamp(raw, F.lit(mapping["dates"])))
    elif kind == "int":
        value = F.expr(f"try_cast(trim(payload['{rule['from']}']) AS INT)")
    elif kind == "positive":  # a number that is divided by later
        number = F.expr(f"try_cast(trim(payload['{rule['from']}']) AS INT)")
        value = F.when(number > 0, number)
    elif kind == "percent":
        value = F.when(raw.rlike(_AMOUNT), F.expr(f"try_cast(trim(payload['{rule['from']}']) AS DECIMAL(5,2))"))
    elif kind == "money" and mapping["money"] == "cents":
        whole = F.expr(f"try_cast(trim(payload['{rule['from']}']) AS DECIMAL(16,0))")
        value = F.when(raw.rlike(r"^-?\d+$"), (whole / F.lit(100)).cast("decimal(18,2)"))
    elif kind == "money":  # "1.234,00" or a third decimal is refused, not rounded
        value = F.when(raw.rlike(_AMOUNT), F.expr(f"try_cast(replace(trim(payload['{rule['from']}']), ',', '') AS DECIMAL(18,2))"))
    elif kind == "flag":
        value, problem = _lookup(F.lower(raw), {"true": "true", "false": "false"}) == "true", "unknown_code"
    elif kind == "community":
        value, problem = _lookup(raw, mapping["communities"]), "orphan_key:property"
    elif kind == "community_name":
        names = mapping["community_names"]
        value = F.udf(lambda text: match_community(text, names), StringType())(raw)
        problem = "unmatched_community"
    else:
        raise ValueError(f"unknown type {kind}")
    label = problem if kind.startswith("community") else f"{problem}:{name}"
    # A mapping added later can't read a sealed value. The record is held back, so a token never passes as data.
    value = F.when(~_sealed(raw), value)
    reason = F.when(_sealed(raw), F.lit(f"sealed_value:{name}")).when(raw.isNotNull() & value.isNull(), F.lit(label))
    if must:
        reason = reason.when(raw.isNull(), F.lit(f"missing_value:{name}"))
    return value, reason


# ---------------------------------------------------------------- one entity

SYSTEM = ["record_id", "file_hash", "mapping_version", "source", "raw_entity", "key", "raw_key", "seq", "effective_at", "op",
          "snapshot", "reasons"]


def normalize(bronze, mapping, raw_entity):
    """Records of one raw entity as rows of its common table, with the reasons any of them is not usable."""
    spec, source = mapping["entities"][raw_entity], mapping["source"]
    rows = bronze.where((F.col("source") == source) & (F.col("entity") == raw_entity))
    pairs = {c: _column(source, mapping, c, kind, spec["columns"][c]) if c in spec["columns"]
             else (F.lit(None), F.lit(None)) for c, kind in COMMON[spec["to"]].items()}
    raw_key = F.concat_ws("|", *[F.trim(F.col("payload")[k]) for k in spec["key"]])
    no_key = F.greatest(*[F.trim(F.col("payload")[k]).isNull() for k in spec["key"]], F.lit(False))
    sealed_key = F.greatest(*[_sealed(F.trim(F.col("payload")[k])) for k in spec["key"]], F.lit(False))
    order, when = mapping["sequence"], mapping["effective"]
    at = F.try_to_timestamp(F.col("payload")[when["from"]], F.lit(when["format"]))
    seq = F.unix_seconds(at) if order.get("type") == "time" else F.expr(f"try_cast(payload['{order['from']}'] AS BIGINT)")
    checks = F.when(F.col("op") == "delete", F.array().cast("array<string>")).otherwise(
        F.filter(F.array(*[reason.cast("string") for _, reason in pairs.values()]), lambda x: x.isNotNull()))
    always = F.filter(F.array(F.when(no_key, F.lit("missing_key")), F.when(sealed_key, F.lit("sealed_key")), F.when(F.col("op") == "unknown", F.lit("unknown_operation")),
                              F.when(seq.isNull() | at.isNull(), F.lit("missing_sequence"))), lambda x: x.isNotNull())
    # For a snapshot feed: which export this record belongs to. A key missing from the next one was removed.
    snapshot = F.lit(None).cast("string")
    if "snapshot" in spec:
        group = spec["snapshot"].get("per")
        snapshot = F.coalesce(F.col("payload")[group], F.lit("")) if group else F.lit("")
    values = [value.cast(TYPES[COMMON[spec["to"]][c].rstrip("!")]).alias(c) for c, (value, _) in pairs.items()]
    return rows.select(
        "record_id", "file_hash", F.lit(mapping_version(mapping, raw_entity)).alias("mapping_version"), "source",
        F.col("entity").alias("raw_entity"),
        F.concat(F.lit(f"{source}|"), raw_key).alias("key"), raw_key.alias("raw_key"), seq.alias("seq"),
        at.alias("effective_at"), "op", snapshot.alias("snapshot"), F.concat(always, checks).alias("reasons"), *values)


TYPES = {"text": "string", "ref": "string", "community": "string", "community_name": "string", "date": "date",
          "int": "int", "positive": "int", "percent": "decimal(5,2)", "money": "decimal(18,2)", "flag": "boolean"}
