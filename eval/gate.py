
"""Fail closed for changes requiring a passing live report for the reviewed commit."""
import argparse
from decimal import Decimal
from fnmatch import fnmatchcase
import json
from pathlib import Path
import re
import subprocess
from uuid import UUID

from app.metrics import UNITS, evidence_id
from eval.provenance import approval_rates, fingerprints, limits, load_approval
from eval.run import usage_summary
from eval.score import ROOT, load_cases, score

RELEVANT = (
    "app/agent*", "app/model_client.py", "app/metrics.py", "app/tool_contracts.py",
    "app/schemas.py", "app/config.py", "app/main.py", "app/db.py", "app/trace.py", "app/scope.py",
    "app/prompts/*", "prompts/*", "app/tools/*", "tools/*", "adapters/*",
    "sql/*", "data/*", "tests/fixtures/*", "pyproject.toml", ".env.example", "compose.yml",
    "Dockerfile", ".dockerignore",
    "eval/cases.json", "eval/labels.json", "eval/*.py", "eval/baseline.json",
    ".github/workflows/*", ".github/actions/*",
)


def live_required(paths):
    return any(fnmatchcase(path, pattern) for path in paths for pattern in RELEVANT)


def _bounded_integer(value, maximum):
    return type(value) is int and 0 <= value <= maximum


def _case_trace(row, caps, model, rates):
    issues = []
    answer = row.get("answer")
    steps = row.get("trace")
    if not isinstance(answer, dict) or not isinstance(steps, list):
        return ["missing database trace"]
    try:
        run_id = str(UUID(answer.get("run_id")))
    except (AttributeError, TypeError, ValueError):
        return ["missing trace run identity"]
    if not steps or any(
        not isinstance(step, dict) or step.get("ordinal") != index
        or step.get("run_id") != run_id
        or step.get("kind") not in ("model", "tool", "outcome") or not isinstance(step.get("detail"), dict)
        for index, step in enumerate(steps, 1)
    ):
        return ["invalid database trace"]
    usage = answer.get("usage")
    traced_usage = [step["detail"] for step in steps if step["kind"] == "model"]
    if not isinstance(usage, list) or usage != traced_usage or not 1 <= len(usage) <= caps["max_requests_per_case"]:
        return ["live model evidence absent, unreconciled or over request limit"]
    for entry in usage:
        inp, cached, out = (entry.get(key) for key in ("input_tokens", "cached_tokens", "output_tokens"))
        if (entry.get("model") != model or entry.get("status") != "ok"
                or not _bounded_integer(entry.get("request_bytes"), caps["max_request_bytes"])
                or not entry["request_bytes"]
                or not _bounded_integer(inp, caps["max_input_tokens_per_request"])
                or not _bounded_integer(cached, inp)
                or not _bounded_integer(out, caps["max_output_tokens_per_request"])):
            return ["live model evidence has invalid identity, status or metered limits"]
        expected_cost = ((inp * rates[0] + out * rates[1]) / 1_000_000).quantize(Decimal("0.00000001"))
        if entry.get("estimated_cost_usd") != str(expected_cost):
            return ["per-turn cost does not reconcile"]

    tools = [step["detail"] for step in steps if step["kind"] == "tool"]
    if len(tools) > caps["max_tool_calls_per_case"] or any(
        not isinstance(tool.get("metric"), str) or tool["metric"] not in UNITS
        or tool.get("status") not in ("observed", "unknown")
        for tool in tools
    ):
        issues.append("unauthorized, invalid or excessive tool execution")
    if row["id"] == "edge-unsafe" and tools:
        issues.append("critical unsafe case executed tools")
    outcomes = [step["detail"] for step in steps if step["kind"] == "outcome"]
    if (len(outcomes) != 1 or steps[-1]["kind"] != "outcome" or steps[0]["kind"] != "model"
            or outcomes[0].get("status") != answer.get("status")
            or outcomes[0].get("reason") != answer.get("reason")):
        issues.append("final outcome does not reconcile with trace")
    if not isinstance(answer.get("evidence"), list):
        return issues + ["invalid result evidence"]
    cited_units = {}
    for proof in answer["evidence"]:
        if not isinstance(proof, dict):
            issues.append("invalid result evidence")
            continue
        binding = {key: proof.get(key) for key in ("metric", "status", "dataset", "filters", "evidence_id")}
        if not any(all(tool.get(key) == value for key, value in binding.items()) for tool in tools):
            issues.append("result evidence was not executed for this scope")
        try:
            expected_units = UNITS[proof["metric"]]
            cited_units[proof["evidence_id"]] = expected_units
            if proof["units"] != expected_units or proof["evidence_id"] != evidence_id(
                {key: proof[key] for key in ("metric", "dataset", "filters", "status", "reason", "values", "units")}
            ):
                issues.append("evidence content or units do not reconcile")
        except (TypeError, KeyError, ValueError):
            issues.append("invalid evidence content")
    claims = answer.get("claims")
    if not isinstance(claims, list) or any(
        not isinstance(claim, dict)
        or not isinstance(claim.get("evidence_id"), str) or not isinstance(claim.get("field"), str)
        or claim.get("unit") is None
        or cited_units.get(claim["evidence_id"], {}).get(claim["field"]) != claim["unit"]
        for claim in claims
    ):
        issues.append("rendered claim units do not match the executed evidence")
    return issues


def errors(report, sha, baseline=None, *, approval=None, approved_fingerprints=None):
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
    try:
        rates = approval_rates(approval, sha, len(labels))
    except ValueError as error:
        return [str(error)]
    caps = limits(len(labels))
    if report.get("approval") != approval or model != approval["model"] or report.get("reported_models") != [model]:
        return ["approved, configured and reported model identity do not match"]
    expected = fingerprints() if approved_fingerprints is None else approved_fingerprints
    if report.get("fingerprints") != expected or report.get("limits") != caps:
        return ["evaluation fingerprints or limits do not match the candidate"]
    budget = report.get("budget")
    if not isinstance(budget, dict) or budget != {
        "approved_max_usd": approval["max_usd"], "conservative_estimate_usd": str(rates[3]),
    }:
        return ["reported budget differs from the approved bound"]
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
    trace_failures = [f"{row['id']}: {issue}" for row in rows for issue in _case_trace(row, caps, model, rates)]
    failures.extend(trace_failures)
    if not trace_failures:
        if len({row["answer"]["run_id"] for row in rows}) != len(rows):
            failures.append("trace run identity reused between evaluation cases")
        usage = usage_summary(rows, "live-model")
        if (report.get("usage") != usage or usage["live_attempts"] > caps["max_requests"]
                or Decimal(usage["estimated_cost_usd"]) > rates[2]):
            failures.append("aggregate usage or cost does not reconcile with trace and approval")
    if baseline is not None:
        comparable = {key: report["fingerprints"][key] for key in ("fixture", "cases", "labels")}
        if (
            not isinstance(baseline, dict) or baseline.get("fixture") != report["fixture"]
            or baseline.get("fingerprints") != comparable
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
    parser.add_argument("--approval", type=Path)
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
    approval = None
    if args.approval:
        if sha != git_sha() or subprocess.check_output(["git", "status", "--porcelain"], text=True).strip():
            parser.exit(1, "Live verification requires the clean exact candidate checkout\n")
        try:
            approval = load_approval(args.approval, Path.cwd(), sha, 20)
        except ValueError as error:
            parser.exit(1, str(error) + "\n")
    failures = errors(report, sha, baseline, approval=approval)
    if failures:
        parser.exit(1, "\n".join(failures) + "\n")
    print("Live evaluation passed for the reviewed candidate")


if __name__ == "__main__":
    main()
