## How to read this

- **False alarms are the price of the safety result.** One in three ordinary test tickets is marked urgent. The test set is harder than a normal inbox: 35 of its 144 ordinary tickets were written to look like emergencies.
- **The first scored run was worse.** It marked 44 of 56 emergencies as urgent, with macro F1 0.694 and 23 false alarms. Nobody read the misses. Instead, about 630 more training tickets were written by authors who had not seen the test set, the rules were widened on those, and the model was trained again: 56 of 56, macro F1 0.794, 47 false alarms. A check then found a few phrases that the training data shared with the test set by coincidence. They were removed from the training data, tickets below 50% confidence were sent to review, and the table shows that third run.
- **The trained model alone scores a little higher on macro F1 than rules plus model.** The rules stay because their result doesn't depend on training data.
- **All tickets and labels were written by AI models**, the test set by one and checked blind by another, which agreed on all 200. Real residents will write differently, so expect lower numbers on real tickets.
- The training tickets include the definitions in `app/taxonomy.json`, which the test author also used. The two sets share no run of six words.
