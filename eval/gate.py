
"""Fail closed for changes requiring a passing live report for the reviewed commit."""
import argparse
from fnmatch import fnmatchcase
import json
from pathlib import Path
import re
import subprocess

from eval.score import ROOT, load_cases, score

RELEVANT = (
    "app/agent*", "app/model_client.py", "app/metrics.py", "app/tool_contracts.py",
    "app/schemas.py", "app/config.py", "app/main.py", "app/db.py", "app/trace.py",
    "app/prompts/*", "prompts/*", "app/tools/*", "tools/*", "adapters/*",
    "sql/*", "data/*", "tests/fixtures/*", "pyproject.toml", ".env.example", "compose.yml",
    "eval/cases.json", "eval/labels.json", "eval/run.py", "eval/score.py",
    "eval/gate.py", "eval/baseline.json", ".github/workflows/propintel.yml",
)


def live_required(paths):
    return any(fnmatchcase(path, pattern) for path in paths for pattern in RELEVANT)


def errors(report, sha, baseline=None):
    if not isinstance(report, dict):
        return ["live evaluation report missing"]
    if report.get("mode") != "live-model":
        return ["offline evidence cannot satisfy the live gate"]
    if not re.fullmatch(r"[0-9a-f]{40}", sha) or report.get("candidate_sha") != sha:
        return ["report is for a different commit"]
    if report.get("fixture") != "mini-v1" or report.get("clean_checkout") is not True:
        return ["incorrect fixture or candidate checkout"]
    model = report.get("model")
    if not isinstance(model, str) or not model or model == "offline-script":
        return ["live model identity missing"]
    rows = report.get("results")
    _, labels = load_cases()
    if (
        not isinstance(rows, list) or len(rows) != len(labels)
        or any(not isinstance(row, dict) or not isinstance(row.get("id"), str) for row in rows)
        or {row["id"] for row in rows} != labels.keys()
    ):
        return ["live evaluation is incomplete"]
    misses = {row["id"]: score(labels[row["id"]], row.get("answer")) for row in rows}
    passed = sum(not findings for findings in misses.values())
    failures = [
        f"{case_id}: critical case failed" for case_id, findings in misses.items()
        if findings and labels[case_id]["critical"]
    ]
    if passed < 18:
        failures.append(f"score below 18/20 ({passed}/20)")
    if any(row.get("passed") is not (not misses[row["id"]]) for row in rows):
        failures.append("report verdicts differ from independently scored answers")
    for row in rows:
        answer = row.get("answer")
        usage = answer.get("usage") if isinstance(answer, dict) else None
        if not isinstance(usage, list) or not usage or not all(
            isinstance(step, dict) and step.get("model") not in (None, "", "offline-script")
            and step.get("status") == "ok" for step in usage
        ):
            failures.append(f"{row['id']}: live model evidence is absent or failed")
    if baseline is not None:
        if (
            not isinstance(baseline, dict) or baseline.get("fixture") != report["fixture"]
            or baseline.get("model") != model or type(baseline.get("passed")) is not int
            or not 18 <= baseline["passed"] <= 20
        ):
            failures.append("approved baseline is invalid or not comparable")
        elif passed < baseline["passed"]:
            failures.append(f"regression below approved baseline ({passed}/{baseline['passed']})")
    return failures


def git_sha():
    return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base")
    parser.add_argument("--sha")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--check-paths", action="store_true")
    args = parser.parse_args()
    sha = args.sha or git_sha()
    if args.check_paths and not args.base:
        parser.error("--check-paths requires --base")
    if args.base:
        if not re.fullmatch(r"[0-9a-f]{40}", args.base) or not re.fullmatch(r"[0-9a-f]{40}", sha):
            parser.error("Expected full Git commit IDs")
        changed = subprocess.check_output(
            ["git", "diff", "--name-only", "-z", f"{args.base}...{sha}"], text=True
        ).split("\0")
        required = live_required(changed)
        if args.check_paths:
            print("required" if required else "not-required")
            return
        if not required:
            print("Live evaluation is not required for these changes")
            return
    try:
        report = json.loads(args.report.read_text(encoding="utf-8")) if args.report and args.report.exists() else None
        path = ROOT / "baseline.json"
        baseline = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    except (OSError, ValueError):
        parser.exit(1, "The evaluation report or baseline could not be read\n")
    failures = errors(report, sha, baseline)
    if failures:
        parser.exit(1, "\n".join(failures) + "\n")
    print("Live evaluation passed for the reviewed candidate")


if __name__ == "__main__":
    main()
