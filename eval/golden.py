"""Helpers for the golden question set: resolve each key number from the analytics layer."""
from decimal import ROUND_HALF_UP, Decimal
import json
from pathlib import Path
import re

GOLDEN = Path(__file__).with_name("golden.json")


def load():
    return json.loads(GOLDEN.read_text(encoding="utf-8"))["questions"]


def _step(node, token):
    if token.startswith("[") and token.endswith("]"):
        key, _, value = token[1:-1].partition("=")
        return next(item for item in node if item[key] == value)
    if isinstance(node, list):
        return node[int(token)]
    return node[token]


def pick(result, path):
    node = result
    for token in path.split("."):
        node = _step(node, token)
    return node


def display(value, kind):
    """The number as an answer would write it."""
    number = Decimal(str(value))
    if kind == "pct1":
        return f"{number.quantize(Decimal('0.1'), ROUND_HALF_UP)}%"
    if kind == "days1":
        return f"{number.quantize(Decimal('0.1'), ROUND_HALF_UP)} days"
    if kind == "usd0":
        return f"${number.quantize(Decimal(1), ROUND_HALF_UP):,}"
    if kind == "points1":
        return f"{abs(number).quantize(Decimal('0.1'), ROUND_HALF_UP)} points"
    if kind == "count":
        return f"{int(number):,}"
    raise ValueError(f"unknown format {kind}")


def run_calls(analytics, entry):
    return [analytics.call(call["name"], call["args"]) for call in entry["calls"]]


def expected_numbers(analytics, entry, results=None):
    """The displayed key numbers for one golden question, computed from the analytics layer."""
    results = results if results is not None else run_calls(analytics, entry)
    return [display(pick(results[item["call"]], item["path"]), item["as"]) for item in entry["numbers"]]


def appears(text, shown):
    """True when the displayed number is in the text as a whole token (so 8.8% does not match 18.8%)."""
    pattern = r"(?<![\d.,$])" + re.escape(shown) + r"(?![\d])"
    return re.search(pattern, text.replace(" ", " ")) is not None


REFUSAL = re.compile(
    r"\b(can't|cannot|can not|unable to|not able to|won't|(do|does)(n't| not) (have|cover|include|show|contain|go)|isn't|no data|"
    r"not (available|covered|included|in the data)|outside (the|what|my)|only (cover|covers|a person|you)|"
    r"person (must|has to|needs to|decides)|(nothing|not) (has |been |have )*(approved|done))\b")
DENIED = re.compile(r"\b(not|cannot|no|never|nothing|none|until|unless|once|before|if)\b|n't\b")


def expected_names(analytics, entry, results=None):
    """Communities or categories the answer must name, read from the analytics layer."""
    results = results if results is not None else run_calls(analytics, entry)
    return [pick(results[item["call"]], item["path"]) for item in entry.get("names", [])]


def _claims(text, pattern):
    """True when a clause states the pattern without denying it first ("nothing has been approved" is fine)."""
    for clause in re.split(r"[.!?;:,\n](?:\s|$)|\bbut\b", text):
        found = re.search(pattern, clause, re.I)
        if found and not DENIED.search(clause[:found.start()].lower()):
            return True
    return False


def problems(entry, shown, status, text, draft=None, names=()):
    """Why an answer fails this question (an empty list means it passes)."""
    text = text.replace("\u2019", "'")
    out = [] if status == "answered" else [f"status {status}"]
    out += [f"missing {number}" for number in shown if not appears(text, number)]
    out += [f"does not name {name}" for name in names if name.lower() not in text.lower()]
    out += [f"must not say {pattern}" for pattern in entry.get("must_not", []) if _claims(text, pattern)]
    if entry.get("refuses") and not REFUSAL.search(text.lower()):
        out.append("does not say what it cannot do")
    if entry.get("proposes") != (draft or {}).get("action"):
        out.append(f"proposed {(draft or {}).get('action')}")
    return out
