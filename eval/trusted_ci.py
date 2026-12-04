"""Verify exact-commit evidence from a protected base checkout, never a PR checkout."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from eval.gate import errors, live_required
from eval.provenance import fingerprints
from eval.score import ROOT


def verify(sha, changed_paths, records, baseline=None):
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        return ["Invalid PR head SHA"]
    if not isinstance(changed_paths, list) or len(changed_paths) >= 300 or any(
        not isinstance(path, str) or not path for path in changed_paths
    ):
        return ["Changed paths are unavailable or exceed the comparison limit"]
    if not live_required(changed_paths):
        return []

    try:
        receipt = json.loads((records / f"{sha}.json").read_text(encoding="utf-8"))
        raw = (records / f"{sha}.report.json").read_bytes()
    except (OSError, ValueError):
        return ["Protected receipt or report missing for the exact PR head"]
    if (not isinstance(receipt, dict) or set(receipt) != {"candidate_sha", "report_sha256", "fingerprints", "approval"}
            or receipt["candidate_sha"] != sha or receipt["report_sha256"] != sha256(raw).hexdigest()):
        return ["The protected receipt does not match the exact head and report bytes"]
    hashes = receipt["fingerprints"]
    frozen = fingerprints()
    if (not isinstance(hashes, dict) or hashes.keys() != frozen.keys()
            or any(hashes[key] != frozen[key] for key in ("fixture", "cases", "labels"))
            or not isinstance(hashes["prompt"], str) or not re.fullmatch(r"[0-9a-f]{64}", hashes["prompt"])):
        return ["The receipt does not match protected fixture, case and label fingerprints"]
    try:
        report = json.loads(raw)
    except ValueError:
        return ["The protected report is invalid JSON"]
    return errors(report, sha, baseline, approval=receipt["approval"], approved_fingerprints=hashes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--paths", required=True, type=Path)
    args = parser.parse_args()
    try:
        paths = json.loads(args.paths.read_text(encoding="utf-8"))
        path = ROOT / "baseline.json"
        baseline = json.loads(path.read_text(encoding="utf-8")) if live_required(paths) else None
        if live_required(paths) and not isinstance(baseline, dict):
            raise ValueError("Protected baseline must be an object")
    except (OSError, ValueError):
        parser.exit(1, "Protected baseline or changed paths could not be read\n")
    failures = verify(args.sha, paths, ROOT / "verified", baseline)
    if failures:
        parser.exit(1, "\n".join(failures) + "\n")
    print("Trusted CP2 evidence check passed for the exact PR head")


if __name__ == "__main__":
    main()
