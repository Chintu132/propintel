"""Run the golden questions against a real model and report accuracy, grounding and cost.

    python -m eval.run_live              all 40 questions (needs a key and the budget settings)
    python -m eval.run_live --limit 5    the first five
    python -m eval.run_live --list       print the questions only (spends nothing)

Each run is saved in eval/reports/live as JSON and markdown. It refuses to run unless the budget settings are present and valid, and every model call is reserved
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
import re
import subprocess
import sys

from app.agent import Agent, build_system_prompt
from app.analytics import Analytics
from app.ask import env_model_configured
from app.budget import AIConfig, Budget
from app.config import Settings
from app.model_client import ModelFailure, open_model
from eval import golden

REPORTS = Path(__file__).with_name("reports") / "live"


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
            wrong = golden.problems(entry, expected, result.status, result.answer_markdown, result.draft,
                                    golden.expected_names(analytics, entry))
            rows.append({"id": entry["id"], "kind": entry.get("kind", "metrics"), "status": result.status, "found": found,
                         "problems": wrong, "usage": result.usage,
                         "seconds": round(sum(t["ms"] for t in result.timings) / 1000, 1)})
            history[entry["id"]] = {"question": entry["question"], "answer": result.answer_markdown, "tools": [
                {"fn": s["tool"], "args": s["args"]} for s in result.steps if s.get("status") == "ok"]}
            print(f"{entry['id']} {result.status:16} numbers {sum(found)}/{len(found)} "
                  f"{'PASS' if not wrong else 'FAIL'} calls {result.usage.model_calls} cost ${Decimal(result.usage.cost_micro) / 1_000_000:.6f}")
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
    passed = [r for r in rows if not r["problems"]]
    cost = sum(r["usage"].cost_micro for r in rows)
    calls = sum(r["usage"].model_calls for r in rows)
    print("-" * 60)
    print(f"questions run          {total}")
    print(f"passed every check     {len(passed)}/{total} = {len(passed) / total:.0%}")
    print(f"key numbers found      {hit}/{numbers} = {hit / max(1, numbers):.0%}")
    print(f"numbers grounded       {len(answered)}/{total} answers passed the grounding check "
          f"({total - len(answered)} fell back to tables or failed)")
    print(f"model calls            {calls}")
    print(f"cost                   ${Decimal(cost) / 1_000_000:.6f} (${Decimal(cost) / 1_000_000 / total:.6f} per question)")


def _commit():
    def git(*args):
        return subprocess.run(["git", *args], capture_output=True, text=True, cwd=Path(__file__).parent).stdout.strip()
    return (git("rev-parse", "--short", "HEAD") or "unknown") + ("+changes" if git("status", "--porcelain", "-uno") else "")


def save(rows, model, folder=REPORTS, now=None):
    """Write the run as dated JSON and markdown. Only golden question ids are saved, never a key or a setting."""
    now = now or datetime.now(timezone.utc)
    body = {"date": now.date().isoformat(), "model": model, "commit": _commit(), "questions": len(rows),
            "set_size": len(golden.load()),
            "passed": sum(1 for r in rows if not r["problems"]),
            "cost_usd": float(Decimal(sum(r["usage"].cost_micro for r in rows)) / 1_000_000),
            "rows": [{**r, "usage": r["usage"].as_dict()} for r in rows]}
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{now:%Y-%m-%d-%H%M%S}-{re.sub(r'[^A-Za-z0-9.-]+', '-', model)}"
    (folder / f"{name}.json").write_text(json.dumps(body, indent=1) + "\n", encoding="utf-8", newline="\n")
    lines = [f"# Live evaluation, {body['date']}", "", f"Model `{model}`, commit `{body['commit']}`. "
             f"{body['passed']} of {body['questions']} questions passed. Cost ${body['cost_usd']:.4f}.", "",
             "| Question | Kind | Status | Seconds | Problems |", "| --- | --- | --- | --- | --- |"]
    lines += [f"| {r['id']} | {r['kind']} | {r['status']} | {r['seconds']} | {'; '.join(r['problems']) or 'none'} |" for r in rows]
    (folder / f"{name}.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return folder / f"{name}.md"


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
    if rows:
        print("saved", save(rows, os.environ["PROPINTEL_OPENAI_MODEL"].strip()))
        print("run python -m eval.publish_results to show it on the AI Health page")
    return 0


if __name__ == "__main__":
    sys.exit(main())
