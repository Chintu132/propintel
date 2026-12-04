
"""Run the full suite on the independent miniature database."""
import argparse
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import subprocess
from time import perf_counter

from app.agent import Agent, MAX_MODEL_CALLS
from app.config import Settings
from app.metrics import MetricReader, MetricUnavailable
from app.model_client import (
    FunctionCall, MAX_METERED_INPUT, MODEL_OUTPUT_LIMIT, ModelFailure, ModelTurn,
    configured_rates, open_model,
)
from app.trace import TraceStore, TraceUnavailable
from eval.score import load_cases, score
from eval.provenance import approval_rates, fingerprints, limits, load_approval


class FixtureMismatch(ValueError):
    pass


class ScriptedModel:
    """Exercise tools with a declared plan and relay observed values for offline testing."""
    model = "offline-script"

    def __init__(self, plan):
        self.plan = plan

    async def complete(self, messages, tools):
        observations = [json.loads(row["content"]) for row in messages if row["role"] == "tool"]
        if self.plan and not observations:
            return ModelTurn(self.model, calls=tuple(
                FunctionCall(f"offline-{index}", entry["metric"], json.dumps(entry["filters"]))
                for index, entry in enumerate(self.plan)
            ))
        claims = [
            {"evidence_id": result["evidence_id"], "field": name}
            for entry, result in zip(self.plan, observations, strict=True)
            if result["status"] == "observed"
            for name in entry["fields"]
        ]
        status = "answered" if claims else "insufficient_data"
        return ModelTurn(self.model, content=json.dumps({"status": status, "claims": claims}))


def full_sha(require_clean):
    def git(*args):
        return subprocess.check_output(["git", *args], text=True).strip()
    if require_clean and git("status", "--porcelain", "--untracked-files=all"):
        raise ValueError("A live evaluation requires a clean candidate checkout")
    return git("rev-parse", "HEAD")


def approved_budget(case_count):
    rates = configured_rates()
    try:
        approved = Decimal(os.environ["PROPINTEL_EVAL_MAX_USD"])
    except (KeyError, InvalidOperation):
        raise ValueError("Set the separately approved evaluation budget") from None
    if not rates or not approved.is_finite() or approved <= 0:
        raise ValueError("Set approved token rates and a positive evaluation budget")
    # One token per encoded byte plus framing margin conservatively estimates input.
    reserve_per_call = (
        MAX_METERED_INPUT * rates[0] + MODEL_OUTPUT_LIMIT * rates[1]
    ) / 1_000_000
    estimate = reserve_per_call * MAX_MODEL_CALLS * case_count
    if estimate > approved:
        raise ValueError("The conservative maximum exceeds the approved budget")
    return {"approved_max_usd": str(approved), "conservative_estimate_usd": str(estimate)}


def usage_summary(results, mode):
    calls = [call for row in results for call in row["answer"]["usage"]]
    if mode == "offline":
        return {"live_attempts": 0, "input_tokens": None, "cached_tokens": None,
                "output_tokens": None, "estimated_cost_usd": None}
    summary = {"live_attempts": len(calls)}
    for field in ("input_tokens", "cached_tokens", "output_tokens"):
        values = [call[field] for call in calls]
        summary[field] = sum(values) if values and all(type(value) is int for value in values) else None
    values = [call["estimated_cost_usd"] for call in calls]
    summary["estimated_cost_usd"] = (
        str(sum(Decimal(value) for value in values))
        if values and all(value is not None for value in values) else None
    )
    return summary


@asynccontextmanager
async def offline_factory():
    yield None


async def evaluate(reader, trace, *, mode, sha, model_factory=open_model, started_clean=False, approval=None):
    if mode not in ("offline", "live-model"):
        raise ValueError("Unsupported evaluation mode")
    if reader.fixture_identity() != "mini-v1":
        raise FixtureMismatch("Evaluation requires the isolated mini-v1 database")
    cases, labels = load_cases()
    hashes = fingerprints()
    if reader.fixture_hash() != hashes["fixture"]:
        raise FixtureMismatch("Seeded miniature fingerprint differs from the frozen fixture")
    budget = None
    if mode == "live-model":
        rate_in, rate_out, maximum, bound = approval_rates(approval, sha, len(cases))
        configured_budget = approved_budget(len(cases))
        if (not started_clean or os.getenv("PROPINTEL_OPENAI_MODEL") != approval["model"]
                or configured_rates() != (rate_in, rate_out)
                or Decimal(configured_budget["approved_max_usd"]) != maximum):
            raise ValueError("Live configuration differs from the owner approval")
        budget = {"approved_max_usd": approval["max_usd"], "conservative_estimate_usd": str(bound)}
    results = []
    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    started = perf_counter()
    factory = model_factory if mode == "live-model" else offline_factory
    async with factory() as live_model:
        if mode == "live-model" and (live_model is None or live_model.model != approval["model"]):
            raise ValueError("Live model identity differs from owner approval")
        for case in cases:
            case_started = perf_counter()
            model = live_model if live_model is not None else ScriptedModel(case["offline_plan"])
            agent = Agent(reader, trace, model, capture_trace=True)
            answer = (await agent.run(case["question"])).model_dump(mode="json")
            reasons = score(labels[case["id"]], answer)
            results.append({
                "id": case["id"], "passed": not reasons, "misses": reasons,
                "duration_ms": round((perf_counter() - case_started) * 1000), "answer": answer,
                "trace": agent.recorded_steps,
            })
            if mode == "live-model" and answer["status"] == "model_unavailable":
                # Preserve the failed call and stop instead of repeatedly hitting an unavailable provider.
                break
    measured = {step["model"] for row in results for step in row["answer"]["usage"]}
    return {
        "mode": mode, "fixture": "mini-v1", "candidate_sha": sha, "started_at": started_at,
        "clean_checkout": started_clean, "fingerprints": hashes, "limits": limits(len(cases)),
        "approval": approval if mode == "live-model" else None,
        "model": live_model.model if live_model else "offline-script", "reported_models": sorted(measured),
        "duration_ms": round((perf_counter() - started) * 1000), "budget": budget,
        "usage": usage_summary(results, mode), "results": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true", required=True)
    parser.add_argument("--mode", choices=("offline", "live-model"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--approve-live", action="store_true")
    parser.add_argument("--approval", type=Path)
    args = parser.parse_args()
    live = args.mode == "live-model"
    if live and not args.approve_live:
        parser.exit(2, "Live evaluation is blocked pending explicit authorization.\n")
    if args.output.exists():
        parser.exit(2, "Choose a new output path to preserve prior evidence.\n")
    settings = Settings.from_env()
    try:
        sha = full_sha(require_clean=live)
        clean = live or not subprocess.check_output(["git", "status", "--porcelain"], text=True).strip()
        approval = load_approval(args.approval, Path.cwd(), sha, 20) if live else None
        report = asyncio.run(evaluate(
            MetricReader(settings.reader_dsn), TraceStore(settings.writer_dsn),
            mode=args.mode, sha=sha, started_clean=clean, approval=approval,
        ))
    except (ValueError, ModelFailure, MetricUnavailable, TraceUnavailable) as error:
        parser.exit(2, f"Evaluation blocked: {error}\n")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")
    passed = sum(row["passed"] for row in report["results"])
    print(f"{report['mode']}: {passed}/20, {report['usage']['live_attempts']} live attempts")
    if not live and passed != 20:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
