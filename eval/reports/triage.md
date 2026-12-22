# Ticket triage results

Scored on 200 frozen test tickets that share no wording with the training data. All tickets are synthetic. Written by `python -m eval.triage_eval`.

| Setup | Macro F1 | Emergencies marked urgent | False alarms | Sent to review | Sorted tickets in the right category | Cost per 1,000 | p50 / p95 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Rules only | 0.436 | 48 of 56 | 8 of 144 | 24% | 32 of 97 | $0 | 0.5 / 1.0 ms |
| Trained model only | 0.823 | 56 of 56 | 45 of 144 | 14% | 70 of 72 | $0 | 1.4 / 3.2 ms |
| Rules + trained model (what the app runs) | 0.785 | 56 of 56 | 48 of 144 | 12% | 69 of 71 | $0 | 1.7 / 3.4 ms |
| Rules + trained model + LLM | not run | not run | not run | not run | not run | not run | not run |

The LLM row was not run. It costs money, so run it yourself with a key set: `python -m eval.triage_eval --live`

Macro F1 averages the ten categories equally and also counts tickets that went to a person. Latency is for one laptop run.

## How to read this

- **False alarms are the price of the safety result.** One in three ordinary test tickets is marked urgent. The test set is harder than a normal inbox: 35 of its 144 ordinary tickets were written to look like emergencies.
- **The first scored run was worse.** It marked 44 of 56 emergencies as urgent, with macro F1 0.694 and 23 false alarms. Nobody read the misses. Instead, about 630 more training tickets were written by authors who had not seen the test set, the rules were widened on those, and the model was trained again: 56 of 56, macro F1 0.794, 47 false alarms. A check then found a few phrases that the training data shared with the test set by coincidence. They were removed from the training data, tickets below 50% confidence were sent to review, and the table shows that third run.
- **The trained model alone scores a little higher on macro F1 than rules plus model.** The rules stay because their result doesn't depend on training data.
- **All tickets and labels were written by AI models**, the test set by one and checked blind by another, which agreed on all 200. Real residents will write differently, so expect lower numbers on real tickets.
- The training tickets include the definitions in `app/taxonomy.json`, which the test author also used. The two sets share no run of six words.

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
