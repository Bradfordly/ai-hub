# ai-hub

Bradfordly's Antigravity-native hub for the **Software Factory** plugin (`factory`).

> Looking for the legacy Claude Code v1 plugin? It is preserved permanently at GitHub release [`v1.0.0`](https://github.com/Bradfordly/ai-hub/releases/tag/v1.0.0).

## Install (Antigravity)

```sh
./scripts/install-agy-plugin.sh
```

This symlinks `plugins/factory` to `~/.gemini/config/plugins/factory` while preserving the plugin name `"factory"` (`version: 2.0.0`).

## Scaffold a New Project

```sh
./scripts/new-project.sh /path/to/repo
```

Then run `/factory-setup` inside the target repository to generate `.factory/config`, `.factory/checks.sh`, `.gitignore`, and the `factory:*` GitHub labels.

## Software Factory v2 Highlights

- **Python-first core (`plugins/factory/factory_core/`) + thin CLI (`plugins/factory/bin/factory`):** Zero third-party Python dependencies, file locking, atomic JSON state (`state.json`, `events.jsonl`, `cost.json`), and objective outcome tracking (`ledger.tsv`).
- **Antigravity `run_workflow` orchestration (`plugins/factory/workflows/factory_run.py`):** Structured JSON `finish` schemas, `phase()` cards, isolated `parallel()` execution, per-stage Gemini model tiers, and realistic `with_budget()` controls.
- **Advisory-only nits:** Only `blocker` / `should-fix` (and `critical`/`high`/`medium` security) trigger extra build rounds.
- **Dark-factory `auto_merge=medium` + `factory-triage`:** Routine low/medium PRs auto-merge safely via `--match-head-commit` after automated CI/conflict self-healing and bot-thread triage. High-risk, security-surface, trigger-flagged, and retro PRs always wait for human review.
- **Dependency-aware DAG dispatch & automatic reaping:** Respects `Depends on #N` / GitHub `blockedBy` edges and automatically cleans merged/closed worktrees and stale `factory:*` labels on every `status`/`run`.
- **Evidence-backed retro PRs:** `factory-retro` proposes `.factory/learnings.md` updates exclusively via human-review-required PRs citing exact issue, PR, and commit SHA evidence (never mutating `main`).

## Validation

```sh
./scripts/validate.sh
```
