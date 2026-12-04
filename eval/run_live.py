"""Run the golden questions against a real model and report accuracy, grounding and cost.

    python -m eval.run_live              all 25 questions (needs a key and the budget settings)
    python -m eval.run_live --limit 5    the first five
    python -m eval.run_live --list       print the questions only (spends nothing)

It refuses to run unless the budget settings are present and valid, and every model call is reserved
against the same daily and monthly caps the app uses. Set:
    PROPINTEL_ENABLE_LIVE_MODEL=1  PROPINTEL_OPENAI_API_KEY  PROPINTEL_OPENAI_MODEL
    PROPINTEL_INPUT_USD_PER_MILLION  PROPINTEL_OUTPUT_USD_PER_MILLION
    PROPINTEL_AI_DAILY_USD (default 0.10)  PROPINTEL_AI_MONTHLY_USD (default 3.00)
    PROPINTEL_READER_DSN  PROPINTEL_WRITER_DSN
"""
import argparse
import asyncio
from decimal import Decimal
import sys

from app.agent import Agent, build_system_prompt
from app.analytics import Analytics
from app.ask import env_model_configured
from app.budget import AIConfig, Budget
from app.config import Settings
from app.model_client import ModelFailure, open_model
from eval import golden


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


async def run(entries, analytics, budget):
    catalog = analytics.catalog()
    prompt = build_system_prompt(catalog)
    rows, history = [], {}
    async with open_model() as model:
        for entry in entries:
            prior = [history[entry["follow_up_of"]]] if entry["follow_up_of"] in history else []
            try:
                result = await Agent(analytics, model, budget, prompt, catalog).ask(entry["question"], prior)
            except ModelFailure as failure:
                print(f"{entry['id']}: model failure {failure}")
                break
            expected = golden.expected_numbers(analytics, entry)
            found = [golden.appears(result.answer_markdown, shown) for shown in expected]
            rows.append({"id": entry["id"], "status": result.status, "found": found, "usage": result.usage})
            history[entry["id"]] = {"question": entry["question"], "answer": result.answer_markdown, "tools": [
                {"fn": s["tool"], "args": s["args"]} for s in result.steps if s.get("status") == "ok"]}
            print(f"{entry['id']} {result.status:16} numbers {sum(found)}/{len(found)} "
                  f"calls {result.usage.model_calls} cost ${Decimal(result.usage.cost_micro) / 1_000_000:.6f}")
            if result.status == "budget_exhausted":
                print("budget used up; stopping")
                break
    return rows


def report(rows):
    total = len(rows)
    if not total:
        print("nothing ran")
        return
    numbers = sum(len(r["found"]) for r in rows)
    hit = sum(sum(r["found"]) for r in rows)
    answered = [r for r in rows if r["status"] == "answered"]
    perfect = [r for r in rows if r["found"] and all(r["found"])]
    cost = sum(r["usage"].cost_micro for r in rows)
    calls = sum(r["usage"].model_calls for r in rows)
    print("-" * 60)
    print(f"questions run          {total}")
    print(f"accuracy (all key numbers present)  {len(perfect)}/{total} = {len(perfect) / total:.0%}")
    print(f"key numbers found      {hit}/{numbers} = {hit / numbers:.0%}")
    print(f"numbers grounded       {len(answered)}/{total} answers passed the grounding check "
          f"({total - len(answered)} fell back to tables or failed)")
    print(f"model calls            {calls}")
    print(f"cost                   ${Decimal(cost) / 1_000_000:.6f} (${Decimal(cost) / 1_000_000 / total:.6f} per question)")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args(argv)
    entries = golden.load()[: args.limit]
    if args.list:
        for entry in entries:
            print(entry["id"], "(follow-up)" if entry["follow_up_of"] else "", entry["question"])
        return 0
    config, settings, problems = preflight()
    if problems:
        print("Refusing to run:", *problems, sep="\n  - ")
        return 2
    analytics = Analytics(settings.reader_dsn)
    rows = asyncio.run(run(entries, analytics, Budget(settings.writer_dsn, config)))
    report(rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
