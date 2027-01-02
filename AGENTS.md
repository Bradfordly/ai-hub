# ai-hub

Bradfordly's Antigravity-native plugin hub. It ships one plugin, `factory` (`v2.0.0`, preserving the Claude Code v1 release at GitHub tag `v1.0.0`). See `README.md` for installation and usage.

## Layout

- `plugins/factory/`: the Antigravity-native software factory plugin (`plugin.json`, `hooks.json`, `hooks/guard.sh`, `rules/`, `agents/`, `skills/`, `factory_core/`, `bin/factory`, `workflows/factory_run.py`, `tests/`).
- `templates/project/`: starter `AGENTS.md` template scaffolded by `scripts/new-project.sh`.
- `scripts/`:
  - `install-agy-plugin.sh`: symlinks `plugins/factory` into `~/.gemini/config/plugins/factory`.
  - `new-project.sh`: scaffolds `AGENTS.md` into a new repository.
  - `validate.sh`: full validation suite (manifests, frontmatter, leakage checks, guard tests, Python unit tests, workflow syntax). Run before every commit.
- `docs/adr/`: architectural decision records (`0001`–`0011`).

## Conventions

- Keep agents, rules, and skills **project-agnostic**. Project facts belong in each consumer repository's `AGENTS.md` and `.factory/config`.
- Give every concept **one home**. Reusable standards live in `plugins/factory/rules/<name>/SKILL.md` and are preloaded by stage agents.
- Keep `factory_core/` zero-dependency Python 3.10+ (stdlib only) so any machine or CI runner executes it cleanly.
- Follow Semantic Versioning (`vX.Y.Z` GitHub tags/releases) while keeping the plugin `"name": "factory"`.
- Run `scripts/validate.sh` before every commit; it must exit 0.
