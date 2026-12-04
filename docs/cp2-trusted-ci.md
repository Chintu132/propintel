# Trusted CP2 evidence checks

Paid execution stays local and requires separate owner authorization for the
candidate, dated model, caps and budget. No provider key is configured in
either workflow. The ordinary pull-request workflow runs the offline tests
with read-only permissions and ephemeral synthetic databases.

The trusted workflow runs from protected `main` in the base repository. It
checks out only that branch. It reads the exact base and head comparison as
GitHub API data, including both paths of each rename. It does not fetch,
check out or execute the PR tree and does not accept candidate artifacts.
Unavailable or potentially truncated comparisons fail closed. For relevant
paths the verifier reads only files under `eval/verified` on protected
`main`, checks the exact head and report bytes, then runs the base branch's
gate with protected fixture, case and label hashes and the reviewed prompt
fingerprint. Relevant changes also require the protected `eval/baseline.json`.
The approved comparable baseline is 20/20. A missing, invalid, or incompatible
baseline fails verification. The separate status-only job publishes `propintel/cp2-trusted`
to the PR head SHA. [GitHub workflow trust guidance](https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target) · [Commit comparison API](https://docs.github.com/en/rest/commits/commits#compare-two-commits) · [Commit status API](https://docs.github.com/en/rest/commits/statuses#create-a-commit-status)

## Owner configuration before use

1. Bootstrap the trusted verifier, workflow, dependencies and frozen grading
   inputs onto `main` through a separately reviewed setup change. Require
   pull requests, designated owner or code-owner approval, dismissal of stale
   approvals, and up-to-date branches. Protect the workflows, verifier,
   grading files, baselines and receipt directory. Restrict direct writes
   and bypasses to a controlled bootstrap path. Future changes to the policy
   need their own review.
2. Keep untrusted contributors on fork PRs. Disable write tokens and secrets
   for fork workflows, and limit same-repository workflow authors to trusted
   maintainers. Leave provider credentials out of repository and organization
   Actions secrets accessible to this repo. Require the offline check and
   `propintel/cp2-trusted` from GitHub Actions. An app source alone does not
   distinguish two workflows from that same app. The owner must verify the
   exact head status links to the protected workflow run before approval and
   confirm no other untrusted workflow can publish that context.
3. After a separately authorized evaluation, independently review its report,
   the exact candidate, model, fingerprints, and limits. Publish the exact
   report under `eval/verified/<head-sha>.report.json` via the protected
   review process. Publish a companion `<head-sha>.json` with only
   `candidate_sha`, `report_sha256`, `fingerprints` and `approval`. Use
   the SHA-256 of the actual stored report bytes and copy the independently
   reviewed fingerprints and approval object. Store the report with stable
   LF endings before calculating its digest. An owner-approved receipt is
   evidence custody. It is distinct from CP2 closure.
4. Rerun the protected verifier after the receipt reaches `main`. Require
   the status on the exact current head and verify missing, stale and changed
   receipts fail in the hosted repository before relying on this check. If
   GitHub cannot compare a fork head or return all paths, leave the check
   failed. Do not enable merge queue without separate verification of its
   required check behavior.

No Git remote or protected branch is configured for this local checkout. The
verifier and workflow contract are tested offline. GitHub event delivery,
permissions and branch protections remain to be verified by the owner.
[Required status checks](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks)
