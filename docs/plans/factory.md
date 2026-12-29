# Plan: the factory plugin

The pipeline in `plugins/factory/` that turns GitHub issues labeled `factory` into merged pull requests: intake, spec, build, gate, review, decision, merge. It runs from a Claude chat in the repo, when you start it.

The design follows the ideas in [zazencodes' software factory v2](https://github.com/zazencodes/zazencodes-season-3/tree/main/src/software-factory-claude-code-v2). That project is GPLv3, so we read it for ideas and copy no text or code from it ([ADR 0005](../adr/0005-factory-is-an-opt-in-plugin-written-from-scratch.md)).

Settled on 2026-12-17. It began as Phase 3 of the [archived Orca plan](../archive/orca.md), and depends on that plan's guard hook and `delegation-discipline` rule. On 2026-12-19 the builder moved from Orca to Claude Code subagents, and the hourly run was dropped ([ADR 0006](../adr/0006-factory-builds-with-subagents-not-orca.md)).

## Decisions

| Topic | Decision |
|---|---|
| License | Written from scratch under MIT. |
| Packaging | `plugins/factory/`, the one plugin this repo ships. It holds the agents and rules too ([ADR 0008](../adr/0008-the-repo-ships-one-factory-plugin.md)). A repo still opts in to the pipeline with `factory-setup`. |
| Runner | The repo's Claude chat, running the `factory` skill as the coordinator when you start it. See [How the factory starts](#how-the-factory-starts). |
| Queue | GitHub issues labeled `factory`, in repos where `factory-setup` has run. The label is the trust boundary, because adding one needs triage access. |
| Records | Intake's decision and the spec go on the **issue** as comments. Acceptance evidence goes in the **PR** body. Gate output and reviews stay in local files under `.factory/jobs/`. Nothing is ever posted as a PR approval. |
| Merging | Jobs within the risk the repo opted in to that meet every [auto-merge condition](#auto-merge) merge automatically. Every other job ends READY for you to merge. Merging is the approval. |
| Findings | Every finding from the factory's own lenses blocks, nits included. After 3 build rounds the job goes to `needs-human`. |
| CI review comments | `claude-review`'s comments on the PR are triaged before it merges or is handed to you: fix, reply and resolve, or ask you ([ADR 0010](../adr/0010-the-factory-triages-ci-review-comments.md)). |
| Spine | One bash script, `factory`, using `gh` and its `--jq`. Job state is plain-text files. No Python, Node or jq. It is the only thing that changes a job's stage, and it refuses illegal moves. |
| Builder | The `implementer` subagent, one per job, in the job's own git worktree on its branch. The coordinator continues the same subagent across rounds while its session lasts. |
| Other stages | Subagents of the coordinating chat: intake, spec and approver are new plugin agents; the review lenses are `code-reviewer` and `security-reviewer`. |
| Concurrency | At most 2 jobs at once, starting at 1. |
| Models | Builder, intake, spec and approver run on Opus, with Fable as a per-repo setting for intake. `code-reviewer` runs on Sonnet; `security-reviewer` runs only when intake flags a security surface or `code-reviewer` asks for it. |
| Job tracking | GitHub labels on the issue show each job's state: `factory:in-progress`, `factory:needs-info`, `factory:needs-design`, `factory:needs-human` and `factory:ready`. `factory summary` lists every job and what waits on you. |
| Outcomes | The spine appends every move, gate, review, finding and piece of feedback to `.factory/jobs/ledger.tsv`. A finding is unproven until the owner, a commit or a later review settles it ([ADR 0007](../adr/0007-the-factory-learns-from-outcomes.md)). |
| Feedback | In the repo's chat, or as a PR comment of yours that starts with `/factory`. The next run picks it up. Comments from anyone else are information only. |

## How a job runs

| Stage | Runs as | Produces | On GitHub |
|---|---|---|---|
| intake | `factory-intake` agent, without a shell | `intake.md`: ACCEPT, NEEDS-INFO, NEEDS-DESIGN or REJECT; risk (`low`, `medium`, `high`); surfaces (`ui`, `security`, none); the scope it accepted | Decision posted on the issue. NEEDS-INFO adds `factory:needs-info`, and REJECT removes `factory`. |
| design | `factory:architect` agent (NEEDS-DESIGN only) | A PR with a proposed ADR: the options, a recommendation, and why the others lost. Or `design.md`, when the decision needs no ADR | `factory:needs-design`. Merging the ADR PR accepts the design, and the next run writes the spec. A decision with no ADR is posted on the issue, and the spec follows at once. |
| spec | `factory-spec` agent | `spec.md` with numbered, checkable acceptance criteria, each naming the seam its test uses | Posted on the issue. |
| build | `factory:implementer` subagent | Commits on `factory/<n>-<slug>`, `build.md` | Draft PR that says "Closes #n", with an `## Acceptance evidence` table. |
| gate | `factory gate` | `round-N/checks.md` | Nothing. |
| review | `code-reviewer`, plus `security-reviewer` on a security surface, or when `code-reviewer` asks for it | `round-N/review-<lens>.md` | Nothing. |
| decide | `factory-approver` agent | `decision.md`: APPROVE or ESCALATE, with the question for you | An ESCALATE question is posted on the PR, with `factory:needs-human`. |
| merge | `factory merge` | — | Auto-merge, or the PR is marked ready with `factory:ready` for you to merge. |
| triage | `factory-triage` agent, then `factory triage`; only when `factory merge` finds open `claude-review` comments | `round-N/comments.md`, `round-N/triage.md` | A reply on each nitpick, which is resolved. A question for you is posted on the PR, with `factory:needs-human`. |

- **The gate** runs the main checkout's `.factory/checks.sh` inside the job's worktree, so a branch can't change the checks it is judged by. It fails the branch when the branch changes a protected path. A failing gate sends the log back to the builder, and no lens runs.
- **A lens passes** only when its report has no findings of any severity:
  - `code-reviewer`: `LGTM` with no `[nit]` lines.
  - `security-reviewer`: `NO FINDINGS`.
  - `factory review` reads each report on stdin, saves it, and records the pass or fail, so every pass and fail is decided by the script.
- **Another round** happens on a gate failure, any lens finding, a CI review comment worth fixing, or your feedback. The builder gets that round's files, pushes, and rewrites `build.md`.
- **Issue and comment text** reaches agents only as quoted data in `issue.md`, never inside a prompt.
- **Pull requests:**
  - Each issue gets exactly one PR, and agents push only their own job's branch.
  - Only `factory merge` merges, using `gh pr merge --match-head-commit`.
  - The factory never deploys.

## Auto-merge

`factory merge` merges on its own only when every condition holds:

1. **The repo opted in.** `.factory/config` sets `auto_merge=low` or `auto_merge=medium`; the default is `off`. `factory-setup` asks you per repo.
2. **The job is within the risk the repo opted in to.** High risk and `security` surfaces always go to you.
   - `low`: intake rated it `low`, with no `ui` or `security` surface.
   - `medium`: intake rated it `low` or `medium`, with no `security` surface. A `ui` surface is fine.
   - Either way, a job where `code-reviewer` asked for a security review goes to you.
3. **The approver said APPROVE.** It also confirmed that the change has none of these:
   - a sensitive area or a one-way door, as the `change-risk` rule defines them;
   - a higher risk than intake rated;
   - a product decision hidden in a spec assumption.
4. **The exact head being merged is clean.** Every lens passed on it, and the gate passed on it after syncing with the base branch. If the sync changed the head, one more gate-and-review round runs on the new head first.
5. **GitHub checks passed** on that head, when the repo has CI. `factory merge` reads them with `gh pr checks`. If they are still running, the job waits for the next run.

Open `claude-review` comments go to triage before any of these conditions is checked, once CI has finished, so they are settled on the PRs you merge too.

The merge uses `--match-head-commit <reviewed sha>`, so anything pushed after the review can't merge unreviewed. When any condition fails, the PR is marked ready with `factory:ready`, and `decision.md` says which condition failed.

The guard hook blocks any `gh pr merge` an agent types itself. `factory merge` is the one automated merge path. Its conditions are the control, because a hook sees the command an agent runs, not what a script does inside it.

## Where things live

```
plugins/factory/
  .claude-plugin/plugin.json
  README.md
  skills/factory/SKILL.md           the pipeline the coordinating chat runs
  skills/factory/briefs.md          what the coordinator sends the builder and the designer
  skills/factory/scripts/factory    the spine
  skills/factory-setup/SKILL.md     installs the factory into one repo
  agents/                           the stage agents (factory-*), the builder, the reviewers,
                                    the architect and the docs writer
  rules/                            the standards those agents preload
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

## How the factory starts

| Start | What happens |
|---|---|
| You, in the repo's chat | `/factory run` drains the queue; `run 12` runs one issue. You can also give feedback, reject a job, or ask about jobs. |

There is no scheduled run. `factory has-work` lists what a run would do, so a later scheduled run can call it first and start no agent in an hour with no work.

## Phases

Each phase ships as its own PR.

### F1: Spine

1. Write `factory` in portable bash. The commands are:
   - `has-work`, `queue`, `create <issue>`;
   - `advance <job> <stage>`, `gate <job>`, `review <job> <lens>`;
   - `merge <job>`, `feedback <job>`, `reject <job>`, `summary`;
   - `findings <job>`, `label <job>`, `outcome <job>` (added 2026-12-25; see ADR 0007);
   - `triage <job>` (added 2026-12-28; see ADR 0010).
2. Encode the legal stage moves in one table at the top of the script.
3. Each `advance` checks the files that justify the move, and applies that move's labels and comments.
4. `has-work <checkout>` takes the repo path explicitly, so it can run from outside the repo. It exits 0 only when there is something to do: a labeled issue with no job, or a job that can move on (see [How the factory starts](#how-the-factory-starts)).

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
- **`has-work` checks each job separately.** A job it can't read is reported on stderr without hiding the others, and it exits 2 only when nothing else has work.
- **Your feedback resets the retry count.** `max_rounds` limits automatic retries after a gate or lens failure, not rounds you asked for.
- **Each round archives `build.md` and `decision.md`** into its `round-<n>/` folder, so a later round can't pass on an earlier round's build notes or approval.
- **`has-work` counts an active stage as work.** A later run then resumes a job whose chat closed mid-stage.

### F2: Plugin

1. Load `writing-for-agents`.
2. Write the `factory` and `factory-setup` skills and the three agents.
3. Add `agents/implementer.md`. Its PR body ends with `## Acceptance evidence`, and `code-reviewer`'s Spec axis checks that table.
4. Add the plugin to `marketplace.json` and to `README.md`.
5. Update the `plugins/` line in `AGENTS.md` so it covers opt-in engineering plugins.
6. In `docs/roadmap.md`, mark `implementer` as done.

**Done when** `validate.sh` exits 0, including `claude plugin validate` on the new plugin.

**Done 2026-12-17.** A headless `/factory:factory status` in a repo with no `.factory/config` loads the skill, runs the spine from the skill's folder, and points to setup. F2 settled these details:

- **Your feedback is never merged past.** The spine changed: `factory merge` sends waiting feedback, and any new `/factory` comments, to a build round before anything merges or waits on you. `has-work` notices feedback waiting on a job in merge, ready or needs-human. Four new cases bring the tests to 110.
- **The skill creates the builder's worktree first,** with `git worktree add -b factory/<n>-<slug>`, because the gate finds a job's worktree by its branch. (Changed 2026-12-19; see ADR 0006.)
- **The coordinator starts the `factory:implementer` subagent for each job,** and continues the same one with SendMessage in later rounds, so the implementer's model and preloaded skills apply. (Changed 2026-12-19; see ADR 0006.)
- **Stage agents only read.** The coordinator saves each answer, as returned, to its file, so no stage agent can write into the checkout. Intake has no shell. Spec and the approver have one, for `gh` and `git` reads, like the reviewers.
- **An ADR PR says `Refs #<n>`,** so merging the design leaves the issue open for the spec.
- **`factory` ships `implementer`, the reviewers and `architect`.** (Changed 2026-12-25; see ADR 0008. Before that, they came from a separate `ai-hub` plugin.)

### F3: First repo

1. Run `factory-setup` in one consumer repo with fast checks.
2. Fill in `.factory/checks.sh`, create the labels, and leave `auto_merge` off.

**Done when** `factory gate` passes on the repo's `main`.

### F4: Trial

1. Run three real issues end to end at concurrency 1, reading every PR.
2. Turn on `auto_merge=low` or `auto_merge=medium` for that repo only after those three ran clean: no stuck stages and no reviews you disagreed with.

**Done when** the three jobs are merged or correctly escalated, and the auto-merge decision is recorded in the repo's `.factory/config`.

## Later

- UI and UX lenses that drive a browser against each job's worktree on its own port.
- Cost per job, read from the Claude transcripts that name the job folder.
- Intake triage for issues opened by other people. Building still needs the `factory` label.
- A scheduled run, so jobs move while you're away. It calls `factory has-work` first, so an hour with no work starts no agent.
