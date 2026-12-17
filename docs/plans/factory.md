# Plan: the factory plugin

An opt-in plugin, `plugins/factory/`, that turns GitHub issues labeled `factory` into merged pull requests. The Orca **Factory Foreman** bot runs it: intake, spec, build, gate, review, decision, merge.

The design follows the ideas in [zazencodes' software factory v2](https://github.com/zazencodes/zazencodes-season-3/tree/main/src/software-factory-claude-code-v2). That project is GPLv3, so we read it for ideas and copy no text or code from it ([ADR 0005](../adr/0005-factory-is-an-opt-in-plugin-written-from-scratch.md)).

Settled on 2026-12-17. This plan replaces Phase 3 of [orca-bots.md](orca-bots.md). It depends on that plan's Phase 1 (guard hook) and Phase 2 (`delegation-discipline`).

## Decisions

| Topic | Decision |
|---|---|
| License | Written from scratch under MIT. |
| Packaging | `plugins/factory/`, installed opt-in, with its own `plugin.json` and a marketplace entry. |
| Runner | The Factory Foreman bot (Engineer, renamed on 2026-12-17). Any Claude chat in Orca can also run the `factory` skill. |
| Queue | GitHub issues labeled `factory`, in repos where `factory-setup` has run. The label is the trust boundary, because adding one needs triage access. |
| Records | Intake's decision and the spec go on the **issue** as comments. Acceptance evidence goes in the **PR** body. Gate output and reviews stay in local files under `.factory/jobs/`. Nothing is ever posted as a PR approval. |
| Merging | Low-risk jobs that meet every [auto-merge condition](#auto-merge) merge automatically. Every other job ends READY for you to merge. Merging is the approval. |
| Findings | Every finding blocks, nits included. After 3 build rounds the job goes to `needs-human`. |
| Spine | One bash script, `factory`, using `gh` and its `--jq`. Job state is plain-text files. No Python, Node or jq. It is the only thing that changes a job's stage, and it refuses illegal moves. |
| Builder | One Orca worker per job in its own top-level worktree (`worker-start --worktree new-top-level --setup run`), kept open across rounds. It follows the `implementer` agent. |
| Other stages | Subagents of the Foreman's chat: intake, spec and approver are new plugin agents; the review lenses are the hub's `code-reviewer` and `security-reviewer`. |
| Concurrency | At most 2 jobs at once, starting at 1. |
| Models | Builder, intake, spec and approver run on Opus, with Fable as a per-repo setting for intake. `code-reviewer` runs on Sonnet; `security-reviewer` runs only when intake flags a security surface. |
| Job tracking | One Orca item per job, with workers linked to it, so jobs show In progress, Needs you or Done. This changes orca-bots.md's "Orca items track bot-to-bot handoffs only" decision. |

## How a job runs

| Stage | Runs as | Produces | On GitHub |
|---|---|---|---|
| intake | `factory-intake` agent, without a shell | `intake.md`: ACCEPT, NEEDS-INFO, NEEDS-DESIGN or REJECT; risk (`low`, `medium`, `high`); surfaces (`ui`, `security`, none); the scope it accepted | Decision posted on the issue. NEEDS-INFO adds `factory:needs-info`, and REJECT removes `factory`. |
| design | Handoff to the Architect bot (NEEDS-DESIGN only) | An ADR PR | The job waits as Needs you until you resume it. |
| spec | `factory-spec` agent | `spec.md` with numbered, checkable acceptance criteria | Posted on the issue. |
| build | Orca worker following `implementer` | Commits on `factory/<n>-<slug>`, `build.md` | Draft PR that says "Closes #n", with an `## Acceptance evidence` table. |
| gate | `factory gate` | `round-N/checks.md` | Nothing. |
| review | `code-reviewer`, plus `security-reviewer` on a security surface | `round-N/review-<lens>.md` | Nothing. |
| decide | `factory-approver` agent | `decision.md`: APPROVE or ESCALATE, with the question for you | An ESCALATE question is posted on the PR, with `factory:needs-human`. |
| merge | `factory merge` | — | Auto-merge, or the PR is marked ready and its item moves to Needs you. |

- **The gate** runs the main checkout's `.factory/checks.sh` inside the job's worktree, so a branch can't change the checks it is judged by. It fails the branch when the branch changes a protected path. A failing gate sends the log back to the builder, and no lens runs.
- **A lens passes** only when its report has no findings of any severity:
  - `code-reviewer`: `LGTM` with no `[nit]` lines.
  - `security-reviewer`: `NO FINDINGS`.
  - `factory review` reads each report on stdin, saves it, and records the pass or fail, so every pass and fail is decided by the script.
- **Another round** happens on a gate failure, any lens finding, or your feedback. The builder worker gets that round's files, pushes, and rewrites `build.md`.
- **Issue and comment text** reaches agents only as quoted data in `issue.md`, never inside a prompt.
- **Pull requests:**
  - Each issue gets exactly one PR, and agents push only their own job's branch.
  - Only `factory merge` merges, using `gh pr merge --match-head-commit`.
  - The factory never deploys.

## Auto-merge

`factory merge` merges on its own only when every condition holds:

1. **The repo opted in.** `.factory/config` sets `auto_merge=low`. `factory-setup` asks you per repo.
2. **The job is low risk.** Intake rated it `low`, with no `ui` or `security` surface.
3. **The approver said APPROVE.** It also confirmed that the change touches none of these:
   - auth or permissions, money, or data migrations;
   - deploy, CI or infrastructure config;
   - dependencies;
   - a product decision hidden in a spec assumption.
4. **The exact head being merged is clean.** Every lens passed on it, and the gate passed on it after syncing with the base branch. If the sync changed the head, one more gate-and-review round runs on the new head first.
5. **GitHub checks passed** on that head, when the repo has CI. The Foreman waits for them with `orca automations watch-pr`.

The merge uses `--match-head-commit <reviewed sha>`, so anything pushed after the review can't merge unreviewed. When any condition fails, the PR is marked ready, its item moves to Needs you, and `decision.md` says which condition failed.

The guard hook still asks before any `gh pr merge` an agent types itself. `factory merge` is the one automated merge path. Its conditions are the control, because a hook sees the command an agent runs, not what a script does inside it.

## Where things live

```
plugins/factory/
  .claude-plugin/plugin.json
  skills/factory/SKILL.md           the pipeline the Factory Foreman runs
  skills/factory/scripts/factory    the spine
  skills/factory-setup/SKILL.md     installs the factory into one repo
  agents/factory-intake.md
  agents/factory-spec.md
  agents/factory-approver.md
  tests/run.sh                      spine fixture tests, with a stub gh on PATH
```

In each consumer repo, added by `factory-setup` and listed in `templates/project/`:

```
.factory/config      base branch, concurrency, max rounds, auto_merge, protected paths, model routing
.factory/checks.sh   install, lint, typecheck, test and build: the exact commands
.factory/jobs/       gitignored: one folder per job with its state files and step files
```

- **Protected paths** default to `.factory/*`, `.claude/hooks/*` and `.claude/settings.json`.
- **On each machine,** `factory-setup` copies the spine to `~/.factory/bin/factory`, so automations and prechecks have a stable path. It also adds the repo to `~/.factory/repos`, which keeps repo names out of the hub.

## Factory Foreman triggers

Orca never starts a bot on your own labels, comments or pushes. It does start one on:

- merges;
- CI results;
- PRs that you or your workers open;
- comments that @-mention the bot.

| Trigger | What the run does |
|---|---|
| Chat with the bot | "Run the queue", "run #12", feedback on a job, reject a job, questions about jobs. |
| Weekday schedule, hourly from 08:00 to 18:00, with `--precheck "bash ~/.factory/bin/factory has-work"` | Drains the queue. The precheck only lists issues with `gh`, so an hour with no work starts no agent. |
| An @-mention of the bot in an issue or PR comment | Treats the comment as your feedback on that job, or as "build this" on a labeled issue. |
| `github.pr_merged`, in the factory repos | Closes the job, marks its item Done, and starts the next job if a slot is free. |
| `orca automations watch-pr`, one per open job PR | Wakes on CI finishing, a conflict, or a review or comment. It re-gates after a conflict and continues the job. |

## Phases

Each phase ships as its own PR.

### F1: Spine

1. Write `factory` in portable bash. The commands are:
   - `has-work`, `queue`, `create <issue>`;
   - `advance <job> <stage>`, `gate <job>`, `review <job> <lens>`;
   - `merge <job>`, `feedback <job>`, `reject <job>`, `summary`.
2. Encode the legal stage moves in one table at the top of the script.
3. Each `advance` checks the files that justify the move, and applies that move's labels, comments and item status.

**Done when** `plugins/factory/tests/run.sh` passes in `validate.sh`, covering:

- every legal move;
- a refusal for each illegal move;
- a gate failure for a changed protected path;
- a merge refusal for each auto-merge condition.

### F2: Plugin

1. Load `writing-for-agents`.
2. Write the `factory` and `factory-setup` skills and the three agents.
3. Add `agents/implementer.md`, as in orca-bots.md's former Phase 3. Its PR body ends with `## Acceptance evidence`, and `code-reviewer`'s Spec axis checks that table.
4. Add the plugin to `marketplace.json` and to `README.md`.
5. Update the `plugins/` line in `AGENTS.md` so it covers opt-in engineering plugins.
6. In `docs/roadmap.md`, mark `implementer` as done.

**Done when** `validate.sh` exits 0, including `claude plugin validate` on the new plugin.

### F3: First repo

1. Run `factory-setup` in one consumer repo with fast checks.
2. Fill in `.factory/checks.sh`, create the labels, and leave `auto_merge` off.

**Done when** `factory gate` passes on the repo's `main`.

### F4: Bots

Folded into orca-bots.md Phase 4:

- Factory Foreman (formerly Engineer) gets its SOUL and automations from the hub.
- Reviewer skips `factory/*` branches.
- Operator proposes `factory` issues.
- Architect takes NEEDS-DESIGN handoffs.

### F5: Trial

1. Run three real issues end to end at concurrency 1, reading every PR.
2. Turn on `auto_merge=low` for that repo only after those three ran clean: no stuck stages and no reviews you disagreed with.

**Done when** the three jobs are merged or correctly escalated, and the auto-merge decision is recorded in the repo's `.factory/config`.

## Later

- UI and UX lenses that use Orca's built-in browser on per-worktree ports. These come after orca-bots.md Phase 5.
- Cost per job, read from the Claude transcripts that name the job folder.
- Intake for issues opened by other people, through `github.issue_opened`, triaging only. Building still needs the `factory` label.
