# Ticket triage results

Scored on 200 frozen test tickets. No run of six words appears in both the test and the training data; shorter everyday phrases do. All tickets are synthetic. Written by `python -m eval.triage_eval`.

| Setup | Macro F1 | Emergencies marked urgent | False alarms | Sent to review | Sorted tickets in the right category | Cost per 1,000 | p50 / p95 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Rules only | 0.436 | 48 of 56 | 8 of 144 | 24% | 32 of 97 | $0 | 0.3 / 0.6 ms |
| Trained model only | 0.823 | 56 of 56 | 45 of 144 | 14% | 70 of 72 | $0 | 0.9 / 2.0 ms |
| Rules + trained model (what the app runs) | 0.785 | 56 of 56 | 48 of 144 | 12% | 69 of 71 | $0 | 1.1 / 2.6 ms |
| Rules + trained model + LLM | not run | not run | not run | not run | not run | not run | not run |

The LLM row was not run. It costs money, so run it yourself with a key set: `python -m eval.triage_eval --live`

Macro F1 averages the ten categories equally and also counts tickets that went to a person. Latency is for one laptop run.

False alarms in the app: 16 of 35 tickets written to look like emergencies, and 32 of the other 109.

## How to read this

- **False alarms are the price of the safety result.** About one in three ordinary test tickets is marked urgent, and most of those were not written to be tricky.
- **This is not an untouched test set.** It was scored five times:
  1. 44 of 56 emergencies marked urgent, macro F1 0.694, 23 false alarms.
  2. About 630 hand-written training tickets were added, by authors who had not seen the test set, and the safety rules were widened on them: 56 of 56, macro F1 0.794, 47 false alarms.
  3. Phrases that the training data shared with the test set by coincidence were removed, and tickets below 50% confidence went to review: 56 of 56, macro F1 0.785, 48 false alarms.
  4. A code review found sentences where an unrelated phrase could hide a hazard. That was fixed. The totals stayed the same.
  5. A second review found that "No fire, smoke is filling the hallway" was read as no smoke. That was fixed too. The totals stayed the same again, as in the table above.

  The rules were never changed by reading the test tickets that were missed.
- **The trained model alone scores a little higher on macro F1 than rules plus model.** The rules stay because a person can read and check them, and a new model can't change them.
- **All tickets and labels were written by AI models**, the test set by one and checked blind by another, which agreed on all 200. Real residents will write differently, so expect lower numbers on real tickets.
- The training data includes the definitions in `app/taxonomy.json`, which the test author also used.
- English only. An emergency written in another language goes to the review queue at best.

## By category, rules + trained model

| Category | Tickets | Precision | Recall |
| --- | --- | --- | --- |
| Safety | 34 | 0.62 | 0.97 |
| Plumbing | 21 | 0.66 | 0.90 |
| Electrical | 16 | 0.74 | 0.88 |
| Heating and cooling | 17 | 0.94 | 0.88 |
| Appliances | 12 | 1.00 | 0.75 |
| Keys and access | 21 | 0.90 | 0.86 |
| Building and grounds | 20 | 0.82 | 0.45 |
| Rent and billing | 14 | 0.91 | 0.71 |
| Lease | 15 | 0.92 | 0.80 |
| Community and general | 30 | 0.84 | 0.53 |
