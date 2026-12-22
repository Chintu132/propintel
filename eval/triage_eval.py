"""Score ticket triage on the frozen test set and write eval/reports/triage.md and triage.json.

    python -m eval.triage_eval            # free: rules and trained model
    python -m eval.triage_eval --live     # also calls the LLM for unsure tickets, through the budget guard
"""
import argparse
import asyncio
from collections import Counter
import hashlib
import json
from pathlib import Path
import statistics
import time

from app import triage

ROOT = Path(__file__).resolve().parents[1]
TEST_SET = ROOT / "eval" / "triage" / "test_set.jsonl"
REPORTS = ROOT / "eval" / "reports"
CATEGORIES = [c["id"] for c in triage.taxonomy()["categories"]]
LIVE_COMMAND = "python -m eval.triage_eval --live"


def load():
    return [json.loads(line) for line in TEST_SET.read_text(encoding="utf-8").splitlines()]


def test_set_hash():
    return hashlib.sha256(TEST_SET.read_text(encoding="utf-8").encode()).hexdigest()


def rules_only(text):
    """Safety rules, then the category whose taxonomy keywords appear most often."""
    text = triage.redact(text)
    found = triage.hazards(text)
    if found:
        return triage.topic_category()[triage.HAZARD_TOPIC[found[0]]], True, False
    low = text.lower()
    hits = Counter({c["id"]: sum(k in low for t in c["topics"] for k in t["keywords"]) for c in triage.taxonomy()["categories"]})
    best, count = hits.most_common(1)[0]
    return (best, False, False) if count else ("community", False, True)


def model_only(text):
    category, topic, sure, danger = triage._model_view(triage.redact(text))
    limits = triage.topic_model().thresholds
    urgent = sum(danger.values()) >= limits["urgent"]
    return category, urgent, not urgent and (topic == "unclear" or sure < limits["review"])


def as_tuple(d):
    return d.category, d.urgent, d.queue == "review"


def score(rows, answers, times=()):
    truth, guess = [r["category"] for r in rows], [a[0] for a in answers]
    table = {}
    for c in CATEGORIES:
        hit = sum(t == g == c for t, g in zip(truth, guess))
        precision, recall = hit / max(1, guess.count(c)), hit / max(1, truth.count(c))
        table[c] = {"precision": precision, "recall": recall, "tickets": truth.count(c),
                    "f1": 2 * precision * recall / (precision + recall) if hit else 0.0}
    emergencies = [a[1] for r, a in zip(rows, answers) if r["emergency"]]
    sorted_ones = [(r, a) for r, a in zip(rows, answers) if not a[1] and not a[2]]
    out = {"macro_f1": sum(v["f1"] for v in table.values()) / len(table), "by_category": table,
           "emergencies": len(emergencies), "emergencies_urgent": sum(emergencies),
           "false_alarms": sum(a[1] and not r["emergency"] for r, a in zip(rows, answers)),
           "review": sum(a[2] for a in answers), "sorted": len(sorted_ones),
           "sorted_correct": sum(r["category"] == a[0] for r, a in sorted_ones)}
    hard = [a[1] for r, a in zip(rows, answers) if "lookalike" in r["traits"] and not r["emergency"]]
    out["lookalikes"], out["lookalike_alarms"] = len(hard), sum(hard)
    if times:
        ordered = sorted(times)
        out["latency_ms"] = {"p50": statistics.median(ordered), "p95": ordered[int(0.95 * len(ordered))]}
    return out


def run(rows, decide):
    answers, times = [], []
    for row in rows:
        started = time.perf_counter()
        answers.append(decide(row["text"]))
        times.append(1000 * (time.perf_counter() - started))
    return score(rows, answers, times)


async def run_live(rows):
    """One LLM call at most per unsure ticket. Every call is reserved against the daily and monthly caps."""
    from app.budget import AIConfig, Budget
    from app.config import Settings
    from app.model_client import open_model
    config = AIConfig.from_env()
    spent = {"calls": 0, "failed": 0, "usd": 0.0}
    answers, times = [], []

    async with open_model() as model:
        class Counted:
            async def complete(self, *args, **kwargs):
                spent["calls"] += 1
                try:
                    turn = await model.complete(*args, **kwargs)
                except Exception:
                    spent["failed"] += 1
                    raise
                spent["usd"] += float(turn.estimated_cost_usd or 0)
                return turn

        budget = Budget(Settings.from_env().writer_dsn, config)
        for row in rows:
            started = time.perf_counter()
            answers.append(as_tuple(await triage.classify_with_llm(row["text"], Counted(), budget)))
            times.append(1000 * (time.perf_counter() - started))
    unsure = sum(triage.classify(row["text"]).queue == "review" for row in rows)
    return {**score(rows, answers, times), "unsure": unsure, "llm_calls": spent["calls"], "llm_failed": spent["failed"],
            "cost_per_1000": 1000 * spent["usd"] / len(rows)}


def report(results, rows):
    names = {"rules": "Rules only", "model": "Trained model only", "app": "Rules + trained model (what the app runs)",
             "llm": "Rules + trained model + LLM"}
    lines = ["# Ticket triage results", "",
             f"Scored on {len(rows)} frozen test tickets. No run of six words appears in both the test and the training data; shorter everyday phrases do. All tickets are synthetic. "
             "Written by `python -m eval.triage_eval`.", "",
             "| Setup | Macro F1 | Emergencies marked urgent | False alarms | Sent to review | Sorted tickets in the right category | Cost per 1,000 | p50 / p95 |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    calm = sum(not r["emergency"] for r in rows)
    for key, name in names.items():
        r = results.get(key)
        if r is None:
            lines.append(f"| {name} | not run | not run | not run | not run | not run | not run | not run |")
            continue
        cost = f"${r['cost_per_1000']:.2f}" if key == "llm" else "$0"
        lines.append(f"| {name} | {r['macro_f1']:.3f} | {r['emergencies_urgent']} of {r['emergencies']} | {r['false_alarms']} of {calm} | "
                     f"{r['review'] / len(rows):.0%} | {r['sorted_correct']} of {r['sorted']} | {cost} | "
                     f"{r['latency_ms']['p50']:.1f} / {r['latency_ms']['p95']:.1f} ms |")
    if "llm" in results:
        r = results["llm"]
        lines += ["", f"LLM calls: {r['llm_calls']} for {r['unsure']} unsure tickets, {r['llm_failed']} failed."]
        if r["llm_calls"] < r["unsure"] or r["llm_failed"]:
            lines += ["", "**The LLM row is incomplete.** Tickets without an LLM answer kept the trained model's result, and failed calls "
                      "may cost more than shown."]
    else:
        lines += ["", f"The LLM row was not run. It costs money, so run it yourself with a key set: `{LIVE_COMMAND}`"]
    lines += ["", "Macro F1 averages the ten categories equally and also counts tickets that went to a person. Latency is for one laptop run.", ""]
    app = results["app"]
    plain = calm - app["lookalikes"]
    lines += [f"False alarms in the app: {app['lookalike_alarms']} of {app['lookalikes']} tickets written to look like emergencies, and "
              f"{app['false_alarms'] - app['lookalike_alarms']} of the other {plain}.", ""]
    notes = REPORTS / "triage_notes.md"
    if notes.exists():
        lines += [notes.read_text(encoding="utf-8").strip(), ""]
    lines += ["## By category, rules + trained model", "", "| Category | Tickets | Precision | Recall |", "| --- | --- | --- | --- |"]
    labels = {c["id"]: c["label"] for c in triage.taxonomy()["categories"]}
    for c, v in results["app"]["by_category"].items():
        lines.append(f"| {labels[c]} | {v['tickets']} | {v['precision']:.2f} | {v['recall']:.2f} |")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live", action="store_true", help="also call the paid LLM for unsure tickets")
    args = parser.parse_args()
    rows = load()
    results = {"rules": run(rows, rules_only), "model": run(rows, model_only),
               "app": run(rows, lambda text: as_tuple(triage.classify(text)))}
    if args.live:
        results["llm"] = asyncio.run(run_live(rows))
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / "triage.md").write_text(report(results, rows), encoding="utf-8", newline="\n")
    kept = {k: {n: v[n] for n in ("macro_f1", "emergencies", "emergencies_urgent", "false_alarms", "review")} for k, v in results.items()}
    (REPORTS / "triage.json").write_text(json.dumps({"test_set_sha256": test_set_hash(), "results": kept}, indent=1) + "\n",
                                         encoding="utf-8", newline="\n")
    print((REPORTS / "triage.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
