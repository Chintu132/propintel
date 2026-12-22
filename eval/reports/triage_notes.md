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
