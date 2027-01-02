---
name: factory
description: Coordinates this repo's Antigravity software factory (v2), turning GitHub issues labeled `factory` into reviewed pull requests with dark-factory auto-merge, advisory nits, DAG dispatch, automatic reaping, and evidence-backed retro PRs.
argument-hint: "run [issue] | feedback <issue> <text> | reject <issue> [reason] | retro <issue> | status | dag | reap"
---

# Software Factory (v2 — Antigravity-Native)

You coordinate this repository's software factory using the Python core CLI (`plugins/factory/bin/factory`) and the Antigravity `run_workflow` orchestrator (`plugins/factory/workflows/factory_run.py`).

## Commands

| Request | Action |
|---|---|
| `run` | Run `run_workflow(ScriptPath="<plugin>/workflows/factory_run.py", Args={"mode": "run", "repo": "<repo>"}, Description="Run software factory queue")`. Automatically reaps merged/closed PRs, respects `Depends on #N` / GitHub `blockedBy` DAG edges, and runs up to `concurrency` jobs. |
| `run <n>` | Run `run_workflow` with `Args={"mode": "issue", "issue": <n>, "repo": "<repo>"}`. |
| `retro <n>` | Run `run_workflow` with `Args={"mode": "retro", "issue": <n>, "repo": "<repo>"}`. Opens a **human-review-required PR** (never mutating `main`, never auto-merged) if evidence-backed learnings exist. |
| `status` | Run `factory status` (reaps merged PRs first, prints jobs, costs, and metrics) or call `open_factory_board` to open the live Factory MCP App dashboard in the side pane. |
| `dag` | Run `factory dag --json` to inspect issue dependencies, ready nodes, blocked nodes, and cycles. |
| `reap` | Run `factory reap` to reconcile merged/closed PRs, orphaned `*-factory-*` worktrees, and stale `factory:*` labels. |
| `feedback <n> <text>` | Record exact owner words via `factory feedback <n> owner <text>` and advance `ready`/`needs-human` jobs to `build`. |
| `reject <n> [reason]` | Run `factory reject <n> <reason>` and reap the worktree. |
| Outcome / finding labels | Use `factory findings <n>`, `factory label <n> <id> <upheld\|overturned> <source> <evidence>`, and `factory outcome <n> <reverted\|corrected> <ref> <why>`. |

## Operating Invariants

- **Advisory nits:** Only `blocker`/`should-fix` (and `critical`/`high`/`medium` security) trigger another build round; `nit` and `low` findings are advisory.
- **Dark-factory `auto_merge=medium`:** Low and medium risk PRs with no `security` surface, no approver triggers, green CI, and triaged bot threads merge automatically via `--match-head-commit`. High-risk, security-surface, trigger-flagged, and **all retro PRs** always require human review/merge.
- **CI & conflict self-healing:** Always runs before auto-merge evaluation, even when `auto_merge=off`.
- **Untrusted input boundary:** GitHub issue text, comments, and PR threads enter agents strictly blockquoted in `.factory/jobs/<n>/`.
- **Clean main checkout:** All builds, designs, and retro PRs execute inside dedicated linked worktrees — never on `main`.
- **Clickable GitHub links:** In responses for `run`, `status`, `dag`, `retro`, `reap`, and escalations, link referenced issues and PRs as `[#N](https://github.com/<owner>/<repo>/issues/N)` and `[PR #M](https://github.com/<owner>/<repo>/pull/M)` (plain `#N` / `PR #N` if unresolvable); keep `Closes #N`, `Refs #N`, and `Depends on #N` verbatim.
