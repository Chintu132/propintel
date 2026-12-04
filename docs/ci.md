# Continuous integration

The deterministic workflow runs pytest for pull requests against a disposable PostgreSQL database. It needs no model credentials.

The protected workflow compares the exact pull-request head and base. For changes that affect evaluation, it verifies an exact-head receipt and report under `eval/verified/` in the protected base branch. It reads the comparison as data and does not execute pull-request code. For other changes, the evidence requirement is skipped.

When adopting the workflows, protect the default branch and the workflow, verifier, baseline and receipt paths. Use read-only permissions for pull-request jobs, restrict who can publish the trusted status and require checks on the exact head commit. Keep provider credentials outside pull-request workflows.
