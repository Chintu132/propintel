"""Candidate identity and the limits of one explicitly approved evaluation."""
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re

from app.agent import MAX_MODEL_CALLS, MAX_TOOL_CALLS, SYSTEM
from app.model_client import MAX_METERED_INPUT, MAX_REQUEST_BYTES, MODEL_OUTPUT_LIMIT
from app.tool_contracts import tool_definitions
from eval.score import ROOT


def text_hash(path):
    return sha256(path.read_text(encoding="utf-8").encode()).hexdigest()


def fingerprints():
    prompt = json.dumps({"system": SYSTEM, "tools": tool_definitions()}, sort_keys=True)
    return {
        "prompt": sha256(prompt.encode()).hexdigest(),
        "fixture": text_hash(ROOT.parent / "tests" / "fixtures" / "mini.json"),
        "cases": text_hash(ROOT / "cases.json"),
        "labels": text_hash(ROOT / "labels.json"),
    }


def limits(case_count):
    return {
        "max_requests": MAX_MODEL_CALLS * case_count,
        "max_requests_per_case": MAX_MODEL_CALLS,
        "max_request_bytes": MAX_REQUEST_BYTES,
        "max_input_tokens_per_request": MAX_METERED_INPUT,
        "max_output_tokens_per_request": MODEL_OUTPUT_LIMIT,
        "max_tool_calls_per_case": MAX_TOOL_CALLS,
    }


def money(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,8})?", value):
        raise ValueError("Invalid approval amount or rate")
    return Decimal(value)


def approval_rates(approval, sha, case_count):
    if (
        not isinstance(approval, dict) or set(approval) != {
            "candidate_sha", "model", "limits", "max_usd", "input_usd_per_million", "output_usd_per_million",
        }
        or approval["candidate_sha"] != sha or not re.fullmatch(r"[0-9a-f]{40}", sha)
        or not isinstance(approval["model"], str)
        or not re.fullmatch(r"gpt-[a-z0-9.-]+-\d{4}-\d{2}-\d{2}", approval["model"])
        or approval["limits"] != limits(case_count)
    ):
        raise ValueError("Missing or mismatched exact-candidate live approval")
    rate_in = money(approval["input_usd_per_million"])
    rate_out = money(approval["output_usd_per_million"])
    maximum = money(approval["max_usd"])
    bound = (MAX_METERED_INPUT * rate_in + MODEL_OUTPUT_LIMIT * rate_out) * limits(case_count)["max_requests"] / 1_000_000
    if not 0 < maximum or bound > maximum:
        raise ValueError("Live approval budget is insufficient")
    return rate_in, rate_out, maximum, bound


def load_approval(path, checkout, sha, case_count):
    if path is None or path.resolve().is_relative_to(Path(checkout).resolve()):
        raise ValueError("Use an owner approval record outside the candidate checkout")
    try:
        approval = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("Owner approval record unavailable") from None
    approval_rates(approval, sha, case_count)
    return approval
