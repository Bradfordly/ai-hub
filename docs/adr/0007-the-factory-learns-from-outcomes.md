# The factory learns from outcomes, not from its own reviews

The factory should improve its own prompts over time. The signal it learns from is what happened to each job: the owner's words, a commit whose test failed first or that fixed a merged job, a revert. A review finding is a claim until one of those settles it. The spine records all of it in `.factory/jobs/ledger.tsv`, an append-only table stamped with the plugin versions and the configured model.

The first three jobs built in a consumer repo showed why, across 14 review rounds:

- **A wrong finding looked like a right one.** The reviewer called a version number scope creep, the builder removed it, and the review passed. The owner later confirmed that the removed number was the correct one. A loop that counted "the builder fixed it" as proof would have learned the opposite of the truth.
- **Most failed reviews asked for nothing.** 9 of the 14 reviews failed, and in 5 of those every finding was a nit whose own suggested fix was "none", "optional" or "later".
- **The coordinator's notes were filed as the owner's.** Chat feedback now names its source.

So `code-reviewer` reports only what should change before the merge, and `factory-intake` sources its suggested answers and asks when an answer conflicts with the repo's docs. The rule that every finding blocks stays.

**Rejected:** run a retrospective over the agents' session logs. They hold the agents' own account of their work, which is the claim that needs checking.

**Rejected:** ask another model whether each finding was right. It shares the reviewer's blind spots, and it would look like independent evidence.

**Limits:** the coordinator writes the labels, so the spine checks what it can (the finding exists, the commit exists, a reviewer can't uphold its own finding) and keeps the evidence for the owner to audit. The ledger stays on the machine that ran the job. The model is the configured name, such as `opus`, not the exact version it resolved to.

**Next:** replay evals built from finished jobs. No agent proposes prompt changes from the ledger until those exist, because the ledger alone can't show what a more lenient reviewer would miss.

**Revisit** when about 10 jobs have finished, or when the factory runs on more than one machine.
