# factory

A software factory for Claude Code: agents that design, build, review and document code to the same written standards, and a pipeline that turns GitHub issues labeled `factory` into reviewed pull requests.

```bash
claude plugin install factory --marketplace Bradfordly/ai-hub
```

It installs [`mattpocock-skills`](https://github.com/mattpocock/skills) too, which its agents build on. The agents work in any repo as soon as it's installed. The pipeline also needs `bash` 3.2+, `git` 2.31+ and a signed-in `gh`, and runs only in repos you [set up](#set-up-a-repo).

## Agents

| Agent | Does | Preloads |
|---|---|---|
| `architect` | Design decisions, recorded as lean ADRs in `docs/adr/` | `engineering-principles`, `domain-modeling`\*, `codebase-design`\* |
| `implementer` | Builds one ticket test-first in its own worktree, and opens a draft PR that ends with an acceptance evidence table | `tdd`\*, `pr`\*, `engineering-principles`, `resiliency`, `delegation-discipline` |
| `code-reviewer` | Reviews a diff for correctness, standards and spec, ending in `LGTM` or `CHANGES REQUESTED`. Read-only | `code-review`\*, `engineering-principles`, `resiliency`, `change-risk` |
| `security-reviewer` | Scanner-first CVE pass plus a CWE review. Read-only | `security-baseline` (and `security-aws` on demand) |
| `docs-writer` | Diátaxis- and Google-style docs, verified against the code | `writing-for-agents`\* |
| `factory-intake` | Pipeline only: triages an issue and rates its risk. Read-only | `delegation-discipline`, `change-risk` |
| `factory-spec` | Pipeline only: writes the acceptance criteria and agrees the test seams. Read-only | `engineering-principles`, `codebase-design`\* |
| `factory-approver` | Pipeline only: the last call before a merge. Read-only | `delegation-discipline`, `change-risk` |
| `factory-triage` | Pipeline only: judges the `claude-review` comments on a job's PR. Read-only | `delegation-discipline` |

\* From `mattpocock-skills`. `implementer` also loads its `diagnosing-bugs` when a ticket reports a bug.

## Rules

Standards written as reference skills ([why](../../docs/adr/0002-rules-are-reference-skills.md)):

- `engineering-principles`: KISS/YAGNI, DRY by the rule of three, 12-factor, and security and cost as requirements.
- `resiliency`: timeouts, bounded retries, idempotency, cleanup, graceful shutdown, and concurrency ceilings.
- `delegation-discipline`: coordinators delegate code to subagents in their own worktrees, escalate only five kinds of decision, and cap workers and retries at 2.
- `change-risk`: what makes a change low, medium or high risk, which areas need a security review, and which changes the owner merges.
- `security-baseline`: scanner-first CVEs, CWE checklist, redaction, and finding format.
- `security-aws`: opt-in AWS checks (IAM, exposure, encryption, cost-based DoS).

## The pipeline

Each job runs intake, spec, build, gate, review, decide and merge. A Claude chat in the repo coordinates the work, and the `implementer` subagent builds each job in its own git worktree. It runs when you start it; there is no scheduled run yet. The design and its reasons are in [the plan](../../docs/plans/factory.md).

Before a PR merges or is handed to you, the factory triages the open comments that `claude-review` (the [Claude Code action](https://github.com/anthropics/claude-code-action) in the repo's CI) left on it, so a base branch that requires every comment resolved doesn't block the merge:

| Comment | The factory |
|---|---|
| Real | Sends it to the builder as a new round, then resolves it once the fix is in. |
| Nitpick, wrong, or already fixed | Replies with the reason and resolves it. The reply comes from your GitHub account and starts with **Factory:**. |
| Unsure | Leaves it open and asks you on the PR, with `factory:needs-human`. |

It leaves people's comments, and any thread one of them joined, for you.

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

`.factory/jobs/ledger.tsv` gets a row for every stage move, gate, review, finding, triaged comment and piece of feedback, with the plugin versions and the model behind it. A review finding counts as unproven until you, a commit or a later review settles it, because a builder also acts on findings that are wrong. Tell the chat when a finding was right or wrong, or when a merged job had to be corrected, and it records that too. `factory findings <n>` lists a job's findings. The reasons are in [ADR 0007](../../docs/adr/0007-the-factory-learns-from-outcomes.md).

The ledger is gitignored, like the rest of `.factory/jobs/`, so it stays on the machine that ran the job.

## What's inside

| Path | Is |
|---|---|
| `skills/factory/` | The coordinator's pipeline, builder and designer briefs, and the spine script `scripts/factory`, which is the only thing that changes a job's stage. Run `bash scripts/factory help`. |
| `skills/factory-setup/` | Installs the factory in one repo. |
| `agents/`, `rules/` | The agents and standards listed above. |
| `tests/run.sh` | The spine's fixture tests, run by `scripts/validate.sh`. |
