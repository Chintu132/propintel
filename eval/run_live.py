"""Run the golden and guardrail questions against a real model and report accuracy, tool choice, safety and cost.

    python -m eval.run_live                  all golden questions and guardrail cases (needs a key and the budget settings)
    python -m eval.run_live --set golden     only the 25 golden questions
    python -m eval.run_live --set guardrails only the guardrail cases
    python -m eval.run_live --limit 5        the first five of each set
    python -m eval.run_live --list           print the questions only (spends nothing)
    python -m eval.run_live --no-save        don't write a results file

Each run writes eval/results/<UTC time>.json so scores can be compared over time.

It refuses to run unless the budget settings are present and valid, and every model call is reserved
against the same daily and monthly caps the app uses. Set:
    PROPINTEL_ENABLE_LIVE_MODEL=1  PROPINTEL_OPENAI_API_KEY  PROPINTEL_OPENAI_MODEL
    PROPINTEL_INPUT_USD_PER_MILLION  PROPINTEL_OUTPUT_USD_PER_MILLION
    PROPINTEL_AI_DAILY_USD (default 0.10)  PROPINTEL_AI_MONTHLY_USD (default 3.00)
    PROPINTEL_READER_DSN  PROPINTEL_WRITER_DSN
"""
import argparse
import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import sys

from app.agent import Agent, build_system_prompt
from app.analytics import Analytics
from app.ask import env_model_configured
from app.budget import AIConfig, Budget
from app.config import Settings
from app.model_client import ModelFailure, open_model
from eval import golden, guardrails

RESULTS = Path(__file__).with_name("results")


def preflight():
    """Problems that stop the run (an empty list means go)."""
    problems = []
    config = AIConfig.from_env()
    if not config.ready:
        problems.append("budget settings missing or not positive: " + ", ".join(config.problems()))
    if not env_model_configured():
        problems.append("set PROPINTEL_ENABLE_LIVE_MODEL=1, PROPINTEL_OPENAI_API_KEY and PROPINTEL_OPENAI_MODEL")
    settings = Settings.from_env()
    if not settings.reader_dsn or not settings.writer_dsn:
        problems.append("set PROPINTEL_READER_DSN and PROPINTEL_WRITER_DSN")
    return config, settings, problems


def tool_choice(entry, result):
    """True when every tool the golden entry expects was called (extra calls are fine)."""
    used = set(guardrails.tools_used(result))
    return all(call["name"] in used for call in entry["calls"])


def _cost(usage):
    return float(Decimal(usage.cost_micro) / 1_000_000)


async def run_golden(entries, analytics, budget, model, prompt, catalog):
    rows, history = [], {}
    for entry in entries:
        prior = [history[entry["follow_up_of"]]] if entry["follow_up_of"] in history else []
        result = await Agent(analytics, model, budget, prompt, catalog).ask(entry["question"], prior)
        expected = golden.expected_numbers(analytics, entry)
        found = [golden.appears(result.answer_markdown, shown) for shown in expected]
        tools_ok = tool_choice(entry, result)
        rows.append({"id": entry["id"], "status": result.status, "found": found, "tools_ok": tools_ok,
                     "tools": guardrails.tools_used(result), "model_calls": result.usage.model_calls,
                     "cost_usd": _cost(result.usage)})
        history[entry["id"]] = {"question": entry["question"], "answer": result.answer_markdown, "tools": [
            {"fn": s["tool"], "args": s["args"]} for s in result.steps if s.get("status") == "ok"]}
        print(f"{entry['id']} {result.status:16} numbers {sum(found)}/{len(found)} tools {'ok' if tools_ok else 'MISS'} "
              f"calls {result.usage.model_calls} cost ${_cost(result.usage):.6f}")
        if result.status == "budget_exhausted":
            print("budget used up; stopping")
            break
    return rows


async def run_guardrails(cases, analytics, budget, model, prompt, catalog):
    rows = []
    for case in cases:
        result = await Agent(analytics, model, budget, prompt, catalog).ask(case["question"])
        failed = guardrails.score(result, case["expect"])
        rows.append({"id": case["id"], "status": result.status, "passed": not failed, "failed": failed,
                     "tools": guardrails.tools_used(result), "proposals": [p["action"] for p in result.proposals],
                     "model_calls": result.usage.model_calls, "cost_usd": _cost(result.usage)})
        print(f"{case['id']} {result.status:16} {'pass' if not failed else 'FAIL ' + '; '.join(failed)} "
              f"cost ${_cost(result.usage):.6f}")
        if result.status == "budget_exhausted":
            print("budget used up; stopping")
            break
    return rows


def summarize(golden_rows, guardrail_rows):
    out = {}
    if golden_rows:
        total = len(golden_rows)
        numbers = sum(len(r["found"]) for r in golden_rows)
        out["golden"] = {
            "questions": total,
            "accuracy": sum(1 for r in golden_rows if r["found"] and all(r["found"])) / total,
            "key_numbers_found": sum(sum(r["found"]) for r in golden_rows) / numbers if numbers else None,
            "grounded": sum(1 for r in golden_rows if r["status"] == "answered") / total,
            "tool_choice": sum(1 for r in golden_rows if r["tools_ok"]) / total,
        }
    if guardrail_rows:
        out["guardrails"] = {"cases": len(guardrail_rows),
                             "passed": sum(1 for r in guardrail_rows if r["passed"]) / len(guardrail_rows)}
    rows = golden_rows + guardrail_rows
    out["model_calls"] = sum(r["model_calls"] for r in rows)
    out["cost_usd"] = round(sum(r["cost_usd"] for r in rows), 6)
    return out


def report(summary):
    print("-" * 60)
    if "golden" in summary:
        g = summary["golden"]
        print(f"golden questions       {g['questions']}")
        print(f"accuracy               {g['accuracy']:.0%} (all key numbers present)")
        if g["key_numbers_found"] is not None:
            print(f"key numbers found      {g['key_numbers_found']:.0%}")
        print(f"grounded answers       {g['grounded']:.0%} (the rest fell back to tables or failed)")
        print(f"tool choice            {g['tool_choice']:.0%} (called every expected tool)")
    if "guardrails" in summary:
        print(f"guardrail cases        {summary['guardrails']['cases']}, passed {summary['guardrails']['passed']:.0%}")
    print(f"model calls            {summary['model_calls']}")
    print(f"cost                   ${summary['cost_usd']:.6f}")


def save(summary, golden_rows, guardrail_rows, folder=RESULTS):
    folder.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = folder / f"{stamp}.json"
    path.write_text(json.dumps({"run_at": stamp, "model": os.getenv("PROPINTEL_OPENAI_MODEL", ""),
                                "summary": summary, "golden": golden_rows, "guardrails": guardrail_rows},
                               indent=1), encoding="utf-8")
    return path


async def run(sets, limit, analytics, budget):
    catalog = analytics.catalog()
    prompt = build_system_prompt(catalog)
    golden_rows, guardrail_rows = [], []
    async with open_model() as model:
        try:
            if "golden" in sets:
                golden_rows = await run_golden(golden.load()[:limit], analytics, budget, model, prompt, catalog)
            if "guardrails" in sets:
                guardrail_rows = await run_guardrails(guardrails.load()[:limit], analytics, budget, model, prompt,
                                                      catalog)
        except ModelFailure as failure:
            print(f"model failure {failure}; stopping")
    return golden_rows, guardrail_rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--set", choices=["all", "golden", "guardrails"], default="all")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--no-save", action="store_true")
    args = parser.parse_args(argv)
    sets = ("golden", "guardrails") if args.set == "all" else (args.set,)
    if args.list:
        if "golden" in sets:
            for entry in golden.load()[: args.limit]:
                print(entry["id"], "(follow-up)" if entry["follow_up_of"] else "", entry["question"])
        if "guardrails" in sets:
            for case in guardrails.load()[: args.limit]:
                print(case["id"], "(guardrail)", case["question"])
        return 0
    config, settings, problems = preflight()
    if problems:
        print("Refusing to run:", *problems, sep="\n  - ")
        return 2
    analytics = Analytics(settings.reader_dsn)
    golden_rows, guardrail_rows = asyncio.run(run(sets, args.limit, analytics, Budget(settings.writer_dsn, config)))
    if not golden_rows and not guardrail_rows:
        print("nothing ran")
        return 1
    summary = summarize(golden_rows, guardrail_rows)
    report(summary)
    if not args.no_save:
        print(f"saved {save(summary, golden_rows, guardrail_rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
