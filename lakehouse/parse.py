"""Read one raw file into records. Three file shapes are known; the mapping says which one a source uses.

Plain Python with no Spark, so the same code runs in the local pipeline, on Databricks and in unit tests.
Contact fields are masked here: the original values never leave this function unencrypted.
"""
import csv
import hashlib
import io
import json

from lakehouse.privacy import Masker

UNREADABLE = "_unreadable"
SEALED = "unmapped"  # the kind of token that hides a value no mapping mentions
OPERATIONS = {"insert": "upsert", "update": "upsert", "upsert": "upsert", "delete": "delete"}
csv.field_size_limit(10_000_000)


def known_fields(mapping, entity):
    """Fields the mapping reads or knowingly ignores. Anything else is new: its values are sealed and it is logged."""
    spec = mapping["entities"].get(entity, {"columns": {}, "key": []})
    used = {rule["from"] if isinstance(rule, dict) else rule for rule in spec["columns"].values()}
    extra = {mapping["sequence"]["from"], mapping["effective"]["from"]}
    return used | set(spec["key"]) | set(mapping.get("ignore", [])) | extra


def _flat(row, prefix=""):
    """Nested objects become dotted names; every value is text exactly as the source wrote it."""
    out = {}
    for key, value in row.items():
        if isinstance(value, dict):
            out.update(_flat(value, f"{prefix}{key}."))
        elif value is None or isinstance(value, str):
            out[prefix + key] = value
        else:
            out[prefix + key] = json.dumps(value)
    return out


def _json(text):
    return json.loads(text, parse_float=str)  # keep 1505.10 as it was written, never as a float


def _csv(name, text, shape):
    for row in csv.DictReader(io.StringIO(text)):
        if None in row or None in row.values():  # more or fewer cells than the header
            yield _unreadable(json.dumps(list(row.values())))
        else:
            yield name.rsplit("/", 1)[-1].split(".")[0], "upsert", row


def _events(line, shape):
    event = _json(line)
    row = _flat(event[shape["data"]])
    row.update({f"_{k}": v if isinstance(v, str) else json.dumps(v) for k, v in event.items() if k != shape["data"]})
    return event[shape["entity"]], OPERATIONS.get(event[shape["op"]], "unknown"), row


def _pages(name, text, shape):
    page = _json(text)
    for item in page[shape["items"]]:
        if not isinstance(item, dict):
            yield _unreadable(json.dumps(item))
            continue
        yield page[shape["entity"]], "delete" if item.get(shape["removed"]) else "upsert", _flat(item)


def _unreadable(text):
    # Only a hash and a length are kept: broken text could hold a contact detail we can't find.
    return UNREADABLE, "upsert", {"sha256": hashlib.sha256(text.encode()).hexdigest(), "length": str(len(text))}


def raw_records(name, text, shape):
    kind = shape["type"]
    if kind == "json_events":
        for line in filter(str.strip, text.splitlines()):
            try:
                yield _events(line, shape)
            except (ValueError, KeyError, AttributeError, TypeError):
                yield _unreadable(line)
        return
    try:
        yield from list({"csv": _csv, "json_pages": _pages}[kind](name, text, shape))
    except (ValueError, KeyError, AttributeError, TypeError, csv.Error):
        yield _unreadable(text)


def parse_file(name, content, mapping, keys):
    """One dict per record: record_no, entity, op, payload {field: text}, contacts [{token, kind, ciphertext}]."""
    out = []
    contacts, masker, sent = mapping.get("contacts", {}), Masker(keys), set()
    for number, (entity, op, row) in enumerate(raw_records(name, content.decode("utf-8", "replace"), mapping["format"])):
        safe, expected = {}, known_fields(mapping, entity)
        for key, value in row.items():
            if value is None or not value.strip():
                safe[key] = None
            elif key in contacts:
                safe[key] = masker.token(contacts[key], value)
            elif entity == UNREADABLE:
                safe[key] = value
            elif key not in expected:  # nobody has said what this is, so it is sealed like a contact
                safe[key] = masker.token(SEALED, value)
            else:
                safe[key] = masker.text(value)
        new = []
        if len(masker.found) > len(sent):  # each original is handed over once per file
            new = [(token, *found) for token, found in masker.found.items() if token not in sent]
            sent.update(token for token, _, _ in new)
        out.append({"record_no": number, "entity": entity, "op": op, "payload": safe,
                    "contacts": [{"token": t, "kind": k, "ciphertext": c} for t, k, c in new]})
    return out
