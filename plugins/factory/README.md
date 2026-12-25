# factory

Turns GitHub issues labeled `factory` into reviewed pull requests. Each job runs intake, spec, build, gate, review, decide and merge. A Claude chat in the repo coordinates the work, and the `implementer` subagent builds each job in its own git worktree. The factory runs when you start it; there is no scheduled run yet. The design and its reasons are in [the plan](../../docs/plans/factory.md).

```bash
claude plugin install factory --marketplace Bradfordly/ai-hub
```

It installs `ai-hub` too, for the `implementer`, `code-reviewer`, `security-reviewer` and `architect` agents. It needs `bash` 3.2+, `git` 2.31+, and a signed-in `gh`.

## Set up a repo

Run `/factory-setup` in the repo's chat. It writes `.factory/config` and `.factory/checks.sh`, creates the labels, and opens a PR with those files. Auto-merge starts off; turn it on once three jobs have run clean. `auto_merge=low` merges low-risk jobs with no `ui` or `security` surface. `auto_merge=medium` also merges medium-risk jobs and `ui` changes. With either, high-risk jobs, `security` surfaces and anything the approver flags wait for you.

## Use it

| You | The factory |
|---|---|
| Label an issue `factory` | Picks it up on your next `/factory run`. |
| `/factory run`, or `run 12` | Works every job that can move, or just #12. |
| `/factory status` | Lists every job and what it waits on. |
| `/factory feedback 12 <text>`, or a PR comment of yours starting `/factory` | Sends your feedback to the builder in a new round. |
| `/factory reject 12 <reason>` | Stops the job and closes its PR. |
| Merge a `factory:ready` PR | Marks the job done. |

The short names work while no other command is called `factory` or `factory-setup`. If one is, use the full names, `/factory:factory` and `/factory:factory-setup`.

The issue's labels show each job's state: `factory:in-progress`, `factory:needs-info`, `factory:needs-design`, `factory:needs-human` and `factory:ready`.

## What it records

`.factory/jobs/ledger.tsv` gets a row for every stage move, gate, review, finding and piece of feedback, with the plugin versions and the model behind it. A review finding counts as unproven until you, a commit or a later review settles it, because a builder also acts on findings that are wrong. Tell the chat when a finding was right or wrong, or when a merged job had to be corrected, and it records that too. `factory findings <n>` lists a job's findings. The reasons are in [ADR 0007](../../docs/adr/0007-the-factory-learns-from-outcomes.md).

The ledger is gitignored, like the rest of `.factory/jobs/`, so it stays on the machine that ran the job.

## What's inside

| Path | Is |
|---|---|
| `skills/factory/` | The coordinator's pipeline, builder and designer briefs, and the spine script `scripts/factory`, which is the only thing that changes a job's stage. Run `bash scripts/factory help`. |
| `skills/factory-setup/` | Installs the factory in one repo. |
| `agents/` | `factory-intake`, `factory-spec` and `factory-approver`, all read-only. |
| `tests/run.sh` | The spine's fixture tests, run by `scripts/validate.sh`. |
