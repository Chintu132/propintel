"""Collect the saved evaluation results into app/eval_results.json for the AI Health page.

    python -m eval.publish_results
"""
import json
from pathlib import Path

from eval import golden

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "app" / "eval_results.json"


def collect():
    triage = json.loads((ROOT / "eval/reports/triage.json").read_text(encoding="utf-8"))["results"]["app"]
    checks = [
        {"check": "Ticket triage, 200 test tickets",
         "result": f"{triage['emergencies_urgent']} of {triage['emergencies']} emergencies marked urgent, "
                   f"{triage['false_alarms']} false alarms, category F1 {triage['macro_f1']:.2f}",
         "command": "python -m eval.triage_eval"},
        {"check": f"Golden questions, scripted model ({len(golden.load())})",
         "result": "Checked by the tests in every pull request. This tests the tools and the checks, not a real model.",
         "command": "python -m pytest tests/test_golden.py"},
    ]
    runs = sorted((ROOT / "eval/reports/live").glob("*.json"))
    if runs:
        live = json.loads(runs[-1].read_text(encoding="utf-8"))
        result = (f"{live['passed']} of {live['questions']} passed with {live['model']} on {live['date']}, "
                  f"${live['cost_usd']:.4f}, commit {live['commit']}")
    else:
        result = "Not run"
    checks.append({"check": "Golden questions, real model", "result": result, "command": "python -m eval.run_live"})
    return {"checks": checks}


if __name__ == "__main__":
    OUT.write_text(json.dumps(collect(), indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"Wrote {OUT.relative_to(ROOT)}")
