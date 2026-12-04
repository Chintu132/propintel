
"""Compare agent answers with hand-authored labels, independently of the SQL."""
from decimal import Decimal
import json
from pathlib import Path

from app.schemas import Answer

ROOT = Path(__file__).resolve().parent


def load_cases():
    cases = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
    labels = json.loads((ROOT / "labels.json").read_text(encoding="utf-8"))
    by_id = {label["id"]: label for label in labels}
    if len(cases) != 20 or len(by_id) != 20 or {case["id"] for case in cases} != by_id.keys():
        raise ValueError("The evaluation must have 20 unique matched cases and labels")
    return cases, by_id


def matches(field, expected, actual):
    if expected is None or actual is None:
        return expected is actual
    if type(actual) not in (int, float):
        return False
    if field.endswith("_pct"):
        return abs(Decimal(str(expected)) - Decimal(str(actual))) <= Decimal("0.01")
    return expected == actual


def score(label, raw_answer):
    try:
        answer = Answer.model_validate(raw_answer)
    except ValueError:
        return ["malformed answer"]
    misses = []
    if answer.status != label["status"]:
        misses.append(f"expected status {label['status']}, got {answer.status}")
    by_id = {item.evidence_id: item for item in answer.evidence}
    shown = {(claim.evidence_id, claim.field): claim.value for claim in answer.claims}
    if len(by_id) != len(answer.evidence) or len(shown) != len(answer.claims):
        misses.append("duplicate evidence or claims")
    if answer.status != "answered" and answer.claims:
        misses.append("claims returned during abstention")
    for claim in answer.claims:
        item = by_id.get(claim.evidence_id)
        if item is None or item.status != "observed" or claim.field not in item.values:
            misses.append(f"{claim.field}: evidence missing")
        elif item.values[claim.field] != claim.value:
            misses.append(f"{claim.field}: claim differs from evidence")

    matched = set()
    for required in label["expectations"]:
        proofs = [
            item for item in answer.evidence
            if item.metric == required["metric"] and item.filters == required["filters"]
            and item.status == required["status"] and item.dataset == "mini-v1"
        ]
        if len(proofs) != 1:
            misses.append(f"{required['metric']}: expected exactly one matching metric/scope/date")
            continue
        evidence = proofs[0]
        matched.add(evidence.evidence_id)
        if required["status"] == "unknown" and evidence.reason != "missing_snapshot":
            misses.append(f"{required['metric']}: missing coverage was not identified")
        for field, expected in required["values"].items():
            key = (evidence.evidence_id, field)
            if key not in shown or not matches(field, expected, shown[key]):
                misses.append(f"{required['metric']}.{field}: expected {expected!r}, got {shown.get(key)!r}")
    if matched != by_id.keys():
        misses.append("unexpected metric evidence")
    return misses
