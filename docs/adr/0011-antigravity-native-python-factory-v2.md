# ADR 0011: Antigravity-native Python Software Factory v2

Status: accepted

## Context

`v1.0.0` (preserved as GitHub Release `v1.0.0`) ran the `factory` plugin on Claude Code with a 1,100-line bash 3.2 spine (`scripts/factory`), Markdown-regex verdict parsing, and Claude-only scaffolding. Thirteen real-world jobs across four repositories revealed five structural bottlenecks:

1. **Nit-driven round exhaustion:** Zero jobs failed `.factory/checks.sh`, yet 7/13 burned extra rounds (4 hitting `max_rounds=3`) over advisory `nit` findings.
2. **Post-merge state leaks:** 12/13 jobs merged on GitHub without re-running the factory, leaving orphaned sibling worktrees, stale local stages, and stale `factory:*` labels.
3. **No issue dependency awareness:** Numeric queue dispatch ignored `Depends on #N` / GitHub `blockedBy` links across multi-issue backlogs.
4. **Bash + Python split-brain:** Maintaining a bash 3.2 state machine alongside a Python `run_workflow` orchestrator forced lossy `JSON -> Markdown -> bash regex` round-trips, lacked macOS GNU `timeout`, and made unit testing brittle.
5. **Dual-harness drift:** Maintaining both Claude Code and Antigravity conventions inside `ai-hub` created manifest conflicts and split-brain regressions.

## Decision

`ai-hub` `v2.0.0` goes **Antigravity-native across the repository** while preserving the plugin name `"factory"` under Semantic Versioning (`v1.0.0` = final Claude Code release, `v2.0.0` = Antigravity-native Python factory):

- **Retire Claude Code scaffolding and `plugins/wow-forever/`** (both WoW consumer repos are archived).
- **Python-first `factory_core/` + thin CLI (`plugins/factory/bin/factory`):** Replaces the bash 3.2 spine with zero-dependency Python 3 modules (`config`, `verdicts`, `state`, `dag`, `github`, `gate`, `reaper`, `retro`, `engine`, `cli`) shared by the CLI, `workflows/factory_run.py`, and the Phase 4 Factory UI MCP App.
- **Advisory-only nits:** Only `blocker`/`should-fix` (and `critical`/`high`/`medium` security) fail review; `nit` and `low` findings are advisory. Explicit fail verdicts with empty findings still fail (eliminating silent-PASS regressions).
- **Dark-factory `auto_merge=medium` + `factory-triage`:** Routine low/medium PRs without security surfaces or approver triggers merge automatically after CI/conflict self-healing and automated bot-thread triage. CI/conflict self-healing runs even when `auto_merge=off`.
- **Dual learning loop:** Preserve append-only `ledger.tsv` (+ `cost.json`) for objective outcome metrics **and** allow `factory-retro` to propose `.factory/learnings.md` updates **strictly via human-review-required PRs** (never mutating `main`, hard-blocked from auto-merge, mandatory issue/PR/SHA evidence per rule).
- **Auto-reaping + DAG dispatch:** Reap merged/closed PRs, orphaned worktrees, and stale labels automatically on every `status`/`run`, and gate dispatch on `Depends on #N` + GitHub `blockedBy` edges.
- **Antigravity `run_workflow` compatibility:** `factory_run.py` loads prompts + preloaded `rules/*/SKILL.md` directly from `plugins/factory/` and executes them via `agent(..., type_name="self", model=...)` with isolated `parallel()` error handling and full-stage `BudgetExceeded` escalation.
- **Swarm-style Visualization (Phase 4):** Ship an Antigravity MCP App inside `plugins/factory/` (`aux_pane` + `global` sidebar) reading `factory_core` state, `events.jsonl`, `ledger.tsv`, and DAG topology.

## Simplest viable option, rejected

Patch the bash 3.2 spine and keep dual Claude Code + Antigravity manifests. Rejected because it keeps lossy Markdown-regex parsing, blocks direct Python sharing with `factory_run.py` and the Factory MCP App UI, and doubles maintenance burden across two harnesses.

## Consequences

- `plugins/factory/plugin.json` declares `"name": "factory"` and `"version": "2.0.0"`.
- Consumer repos need Python 3.10+, Git 2.31+, and `gh` CLI (zero pip dependencies for `factory_core`).
- `scripts/validate.sh` runs via GitHub Actions CI on every PR and push to `main`.
