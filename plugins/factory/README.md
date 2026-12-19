# factory

Turns GitHub issues labeled `factory` into reviewed pull requests. Each job runs intake, spec, build, gate, review, decide and merge. A Claude chat in the repo coordinates the work, an Orca worker builds each job in its own worktree, and an hourly Orca automation keeps jobs moving while you're away. The design and its reasons are in [the plan](../../docs/plans/factory.md).

```bash
claude plugin install factory --marketplace Bradfordly/ai-hub
```

It installs `ai-hub` too, for the `implementer`, `code-reviewer`, `security-reviewer` and `architect` agents. It needs `bash` 3.2+, `git` 2.31+, a signed-in `gh`, and Orca.

## Set up a repo

Run `/factory-setup` in the repo's chat. It writes `.factory/config` and `.factory/checks.sh`, creates the labels, opens a PR with those files, and prints the command that creates the repo's hourly automation. Auto-merge starts off; turn on `auto_merge=low` once three jobs have run clean.

## Use it

| You | The factory |
|---|---|
| Label an issue `factory` | Picks it up on the next run. |
| `/factory run`, or `run 12` | Works every job that can move, or just #12. |
| `/factory status` | Lists every job and what it waits on. |
| `/factory feedback 12 <text>`, or a PR comment of yours starting `/factory` | Sends your feedback to the builder in a new round. |
| `/factory reject 12 <reason>` | Stops the job and closes its PR. |
| Merge a `factory:ready` PR | Marks the job done. |

The short names work while no other command is called `factory` or `factory-setup`. If one is, use the full names, `/factory:factory` and `/factory:factory-setup`. The hourly automation always uses the full name.

The issue's labels show each job's state: `factory:in-progress`, `factory:needs-info`, `factory:needs-design`, `factory:needs-human` and `factory:ready`.

## What's inside

| Path | Is |
|---|---|
| `skills/factory/` | The coordinator's pipeline, worker briefs, and the spine script `scripts/factory`, which is the only thing that changes a job's stage. Run `bash scripts/factory help`. |
| `skills/factory-setup/` | Installs the factory in one repo. |
| `agents/` | `factory-intake`, `factory-spec` and `factory-approver`, all read-only. |
| `tests/run.sh` | The spine's fixture tests, run by `scripts/validate.sh`. |
