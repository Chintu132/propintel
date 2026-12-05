# PropIntel runbook

For whoever runs the demo or uses the AI analyst day to day. Everything here uses synthetic data.

## What the AI analyst does

It answers questions about the portfolio (occupancy, delinquency, renewals, turn times, rents) by calling the same analytics the dashboard uses. Every number in its answer is checked against the data before you see it. If a number can't be checked, you get the exact data tables instead of the written answer.

## What it is not allowed to do

- It can't write SQL or reach the database directly. It only calls fixed, validated analytics functions.
- It can't take any action. It can only propose a follow-up, and a proposal waits for you.
- It won't answer questions about real companies, the weather or anything outside this portfolio.
- It won't show its instructions, keys or settings.

## Proposed follow-ups

When a next step follows from the numbers, the analyst may propose one of five follow-ups on a property: call the property manager, review delinquent accounts, review renewal pricing, speed up make-readies, or review leasing activity. Each one comes with a short reason built only from numbers in the evidence.

They appear under the answer in the Ask tab as **pending**. Click **Approve** or **Reject**. That records your decision and nothing else: no email goes out and no data changes. You only see and decide the proposals from your own session.

## Cost and limits

- Live AI spending is capped per day and per month (by default $0.10 and $3.00), plus a few questions per visitor per day.
- When a cap is reached, questions get the no-cost analyses instead. Caps reset at the UTC day and month boundary.
- `GET /api/ops` shows today's and this month's AI use: spend against the cap (`spent_usd`, eval runs included), typical and slow response times (p50 and p95), how many questions were answered, fell back to tables, ran out of budget or failed, and which tools were used most.

## Turning the AI off

Unset `PROPINTEL_ENABLE_LIVE_MODEL` (or set it to anything other than `1`) and redeploy. The dashboard, report and analysis buttons keep working. Turning it back on is the reverse.

## When something looks wrong

| You see | What it means | What to do |
| --- | --- | --- |
| "AI analyst offline" | Live mode is off, or the model couldn't be reached | Use the analysis buttons; check the live-mode settings if it should be on |
| "Daily AI allowance used" | A budget cap was reached | Wait for the reset, or raise the cap on purpose |
| Tables instead of a written answer | A number in the draft answer couldn't be verified, so it was dropped | The tables are exact; rephrase the question if needed |
| `/api/ops` returns 503 | Run tracking tables are missing or the database is down | Run `sql/006_ai_ops.sql` once (see the deployment guide) |
| Failed runs climbing in `/api/ops` | Model timeouts or provider errors | Check the provider status and the key; the app keeps working without AI |

## Checking quality

Run `python -m eval.run_live` with live settings to score the analyst on the 25 golden questions and the guardrail cases. Results are saved in `eval/results/`. Compare the latest run with the previous one before changing the model or the prompt.
