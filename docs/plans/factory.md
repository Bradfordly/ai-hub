# Plan: the factory plugin

An opt-in plugin, `plugins/factory/`, that turns GitHub issues labeled `factory` into merged pull requests: intake, spec, build, gate, review, decision, merge. It runs from a Claude chat in the repo, in Orca, and an hourly Orca automation runs it unattended. No Orca bot is involved.

The design follows the ideas in [zazencodes' software factory v2](https://github.com/zazencodes/zazencodes-season-3/tree/main/src/software-factory-claude-code-v2). That project is GPLv3, so we read it for ideas and copy no text or code from it ([ADR 0005](../adr/0005-factory-is-an-opt-in-plugin-written-from-scratch.md)).

Settled on 2026-12-17. This plan is Phase 3 of [orca.md](orca.md). It depends on that plan's Phase 1 (guard hook) and Phase 2 (`delegation-discipline`).

## Decisions

| Topic | Decision |
|---|---|
| License | Written from scratch under MIT. |
| Packaging | `plugins/factory/`, installed opt-in, with its own `plugin.json` and a marketplace entry. |
| Runner | The repo's Claude chat in Orca, running the `factory` skill as the coordinator. One plain Orca automation per repo (not a bot) runs it hourly on weekdays. See [How the factory starts](#how-the-factory-starts). |
| Queue | GitHub issues labeled `factory`, in repos where `factory-setup` has run. The label is the trust boundary, because adding one needs triage access. |
| Records | Intake's decision and the spec go on the **issue** as comments. Acceptance evidence goes in the **PR** body. Gate output and reviews stay in local files under `.factory/jobs/`. Nothing is ever posted as a PR approval. |
| Merging | Low-risk jobs that meet every [auto-merge condition](#auto-merge) merge automatically. Every other job ends READY for you to merge. Merging is the approval. |
| Findings | Every finding blocks, nits included. After 3 build rounds the job goes to `needs-human`. |
| Spine | One bash script, `factory`, using `gh` and its `--jq`. Job state is plain-text files. No Python, Node or jq. It is the only thing that changes a job's stage, and it refuses illegal moves. |
| Builder | One Orca worker per job in its own top-level worktree on the job's branch, kept open across rounds. It hands each round to the `implementer` agent. |
| Other stages | Subagents of the coordinating chat: intake, spec and approver are new plugin agents; the review lenses are the hub's `code-reviewer` and `security-reviewer`. |
| Concurrency | At most 2 jobs at once, starting at 1. |
| Models | Builder, intake, spec and approver run on Opus, with Fable as a per-repo setting for intake. `code-reviewer` runs on Sonnet; `security-reviewer` runs only when intake flags a security surface. |
| Job tracking | GitHub labels on the issue show each job's state: `factory:in-progress`, `factory:needs-info`, `factory:needs-design`, `factory:needs-human` and `factory:ready`. `factory summary` lists every job and what waits on you. |
| Feedback | In the repo's chat, or as a PR comment of yours that starts with `/factory`. The next run picks it up. Comments from anyone else are information only. |

## How a job runs

| Stage | Runs as | Produces | On GitHub |
|---|---|---|---|
| intake | `factory-intake` agent, without a shell | `intake.md`: ACCEPT, NEEDS-INFO, NEEDS-DESIGN or REJECT; risk (`low`, `medium`, `high`); surfaces (`ui`, `security`, none); the scope it accepted | Decision posted on the issue. NEEDS-INFO adds `factory:needs-info`, and REJECT removes `factory`. |
| design | `ai-hub:architect` agent (NEEDS-DESIGN only) | A PR with a proposed ADR: the options, a recommendation, and why the others lost | `factory:needs-design`. Merging the ADR PR accepts the design, and the next run writes the spec. |
| spec | `factory-spec` agent | `spec.md` with numbered, checkable acceptance criteria | Posted on the issue. |
| build | Orca worker following `implementer` | Commits on `factory/<n>-<slug>`, `build.md` | Draft PR that says "Closes #n", with an `## Acceptance evidence` table. |
| gate | `factory gate` | `round-N/checks.md` | Nothing. |
| review | `code-reviewer`, plus `security-reviewer` on a security surface | `round-N/review-<lens>.md` | Nothing. |
| decide | `factory-approver` agent | `decision.md`: APPROVE or ESCALATE, with the question for you | An ESCALATE question is posted on the PR, with `factory:needs-human`. |
| merge | `factory merge` | — | Auto-merge, or the PR is marked ready with `factory:ready` for you to merge. |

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
5. **GitHub checks passed** on that head, when the repo has CI. `factory merge` reads them with `gh pr checks`. If they are still running, the job waits for the next run.

The merge uses `--match-head-commit <reviewed sha>`, so anything pushed after the review can't merge unreviewed. When any condition fails, the PR is marked ready with `factory:ready`, and `decision.md` says which condition failed.

The guard hook blocks any `gh pr merge` an agent types itself. `factory merge` is the one automated merge path. Its conditions are the control, because a hook sees the command an agent runs, not what a script does inside it.

## Where things live

```
plugins/factory/
  .claude-plugin/plugin.json
  README.md
  skills/factory/SKILL.md           the pipeline the coordinating chat runs
  skills/factory/briefs.md          what the coordinator sends to Orca workers
  skills/factory/scripts/factory    the spine
  skills/factory-setup/SKILL.md     installs the factory into one repo
  agents/factory-intake.md
  agents/factory-spec.md
  agents/factory-approver.md
  tests/run.sh                      spine fixture tests, with a stub gh on PATH
```

In each consumer repo, added by `factory-setup` and listed in `templates/project/`:

```
.factory/config      key=value lines: base, concurrency, max_rounds, auto_merge, ci, merge_method,
                     gate_timeout, protected, and model routing such as intake_model
.factory/checks.sh   install, lint, typecheck, test and build: the exact commands
.factory/jobs/       gitignored: one folder per job with its state files and step files
```

- **Protected paths** default to `.factory/*`, `.claude/hooks/*` and `.claude/settings.json`.
- **On each machine,** `factory-setup` copies the spine to `~/.factory/bin/factory`, so the automation's precheck has a stable path.

## How the factory starts

| Start | What happens |
|---|---|
| You, in the repo's chat | `/factory:factory run` drains the queue; `run 12` runs one issue. You can also give feedback, reject a job, or ask about jobs. |
| The repo's Orca automation, weekdays hourly from 08:00 to 18:00 | Drains the queue and moves waiting jobs on. A job moves on when its CI finished, its PR was merged or closed, its ADR PR merged, its author replied, or you left a `/factory` comment. The precheck uses only `gh`, so an hour with no work starts no agent. |

`factory-setup` prints the automation command for the repo:

```bash
orca automations create --name "Factory: <repo>" --provider claude \
  --workspace path:<main checkout> --reuse-session \
  --trigger "0 8-18 * * 1-5" --timezone America/New_York \
  --precheck "bash ~/.factory/bin/factory has-work <main checkout>" \
  --prompt "/factory:factory run"
```

- **`--reuse-session`** sends each run to the same live chat while it is still open, so the coordinator keeps its context across the day.
- **The cost of having no bot** is latency: a job continues up to an hour after CI finishes or you merge. Revisit with [orca.md's bot conditions](orca.md#when-to-add-a-bot).

## Phases

Each phase ships as its own PR.

### F1: Spine

1. Write `factory` in portable bash. The commands are:
   - `has-work`, `queue`, `create <issue>`;
   - `advance <job> <stage>`, `gate <job>`, `review <job> <lens>`;
   - `merge <job>`, `feedback <job>`, `reject <job>`, `summary`.
2. Encode the legal stage moves in one table at the top of the script.
3. Each `advance` checks the files that justify the move, and applies that move's labels and comments.
4. `has-work <checkout>` takes the repo path explicitly, because a precheck may not run inside the repo. It exits 0 only when there is something to do: a labeled issue with no job, or a job that can move on (see [How the factory starts](#how-the-factory-starts)).

**Done when** `plugins/factory/tests/run.sh` passes in `validate.sh`, covering:

- every legal move;
- a refusal for each illegal move;
- `has-work` for each reason a job can move on, and for no work;
- `/factory` PR comments from you picked up, and from anyone else ignored;
- a gate failure for a changed protected path;
- a merge refusal for each auto-merge condition.

**Done 2026-12-17.** 106 cases, including all 157 illegal moves, run in parallel lanes in about 35 seconds on Windows. The file contracts that agents write to live in `factory help`, so F2's skill and agents point there instead of restating them. F1 settled these details:

- **`ci=required|none`** in `.factory/config` says whether the repo has CI. With `required`, a PR with no checks reported waits rather than counting as passed, because checks can appear a few seconds after a push.
- **A merge conflict goes back to the builder** as a new round, or to `needs-human` once the rounds are used up. The plan didn't cover conflicts, and READY would stall an unattended job on work the builder can do.
- **`build → gate` checks the PR's base branch**, because `factory merge` merges into whatever base the PR names.
- **`has-work` checks each job separately.** A job it can't read is reported on stderr without hiding the others, and the precheck exits 2 only when nothing else has work.
- **Your feedback resets the retry count.** `max_rounds` limits automatic retries after a gate or lens failure, not rounds you asked for.
- **Each round archives `build.md` and `decision.md`** into its `round-<n>/` folder, so a later round can't pass on an earlier round's build notes or approval.
- **`has-work` counts an active stage as work.** An hourly run then resumes a job whose chat closed mid-stage.

### F2: Plugin

1. Load `writing-for-agents`.
2. Write the `factory` and `factory-setup` skills and the three agents.
3. Add `agents/implementer.md`, as described in orca.md Phase 3. Its PR body ends with `## Acceptance evidence`, and `code-reviewer`'s Spec axis checks that table.
4. Add the plugin to `marketplace.json` and to `README.md`.
5. Update the `plugins/` line in `AGENTS.md` so it covers opt-in engineering plugins.
6. In `docs/roadmap.md`, mark `implementer` as done.

**Done when** `validate.sh` exits 0, including `claude plugin validate` on the new plugin.

**Done 2026-12-17.** A headless `/factory:factory status` in a repo with no `.factory/config` loads the skill, runs the spine from the skill's folder, and points to setup. F2 settled these details:

- **Your feedback is never merged past.** The spine changed: `factory merge` sends waiting feedback, and any new `/factory` comments, to a build round before anything merges or waits on you. `has-work` notices feedback waiting on a job in merge, ready or needs-human. Four new cases bring the tests to 110.
- **The skill creates the builder's worktree first,** with `orca worktree create --branch factory/<n>-<slug>`, then starts the worker in it. `worker-start` can't name a branch, and the gate finds a job's worktree by its branch.
- **The builder worker hands each round to the `ai-hub:implementer` subagent,** and continues the same one with SendMessage in later rounds. Orca starts a worker as a plain Claude chat, so this is how the implementer's model and preloaded skills apply.
- **Stage agents only read.** The coordinator saves each answer, as returned, to its file, so no stage agent can write into the checkout. Intake has no shell. Spec and the approver have one, for `gh` and `git` reads, like the reviewers.
- **An ADR PR says `Refs #<n>`,** so merging the design leaves the issue open for the spec.
- **Each run refreshes `~/.factory/bin/factory`** from the plugin, so the precheck never runs a stale spine. The printed automation command uses absolute paths, because a precheck may run where `~` doesn't expand.
- **`factory` depends on `ai-hub`** for `implementer`, the reviewers and `architect`.

### F3: First repo

1. Run `factory-setup` in one consumer repo with fast checks.
2. Fill in `.factory/checks.sh`, create the labels, and leave `auto_merge` off.

**Done when** `factory gate` passes on the repo's `main`.

### F4: Automation

1. Create the first repo's automation with the command `factory-setup` printed.
2. Leave it running for a working day.

**Done when** `orca automations runs` shows hours with no work as `skipped_precheck`, and a newly labeled issue gets picked up within the hour.

### F5: Trial

1. Run three real issues end to end at concurrency 1, reading every PR.
2. Turn on `auto_merge=low` for that repo only after those three ran clean: no stuck stages and no reviews you disagreed with.

**Done when** the three jobs are merged or correctly escalated, and the auto-merge decision is recorded in the repo's `.factory/config`.

## Later

- UI and UX lenses that use Orca's built-in browser on per-worktree ports. These come after orca.md Phase 4.
- Cost per job, read from the Claude transcripts that name the job folder.
- Intake triage for issues opened by other people. Building still needs the `factory` label.
- A bot, for event wake-ups and @-mention feedback, once a condition in [orca.md](orca.md#when-to-add-a-bot) holds.
