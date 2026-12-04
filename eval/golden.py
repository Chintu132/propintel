"""Helpers for the golden question set: resolve each key number from the analytics layer."""
from decimal import ROUND_HALF_UP, Decimal
import json
from pathlib import Path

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
    import re
    pattern = r"(?<![\d.,$])" + re.escape(shown) + r"(?![\d])"
    return re.search(pattern, text.replace(" ", " ")) is not None
