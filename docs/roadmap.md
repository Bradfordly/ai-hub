# Roadmap

Planned additions, ranked by value to headless and cloud runs. Each new agent follows [authoring-agents.md](authoring-agents.md) and preloads upstream skills by name.

## New agents

| Agent | Purpose | Preloads | Notes |
|---|---|---|---|
| `researcher` | Answers a question from primary sources and writes cited notes to `docs/research/` | `research` | `architect` delegates fact-finding to it. |
| `debugger` | Drives a hard bug to a fix with a regression test | `diagnosing-bugs` | Done when one command goes red on the bug, then green after the fix. `implementer` already loads this skill for a bug ticket, so build this only for bugs with no ticket. |
| `test-reviewer` | Reviews tests for implementation coupling, tautologies, and horizontal slicing | `tdd` | Could become another axis of `code-reviewer` instead. Decide after the first runs. |
| `retro-curator` | Runs `retro` over session logs and opens PRs against this hub | `writing-for-agents` | Closes the loop that keeps agents improving. `retro` sets `disable-model-invocation`, so it can't be preloaded. |

## Enhancements

- **Evals per agent.** Add `evals/` cases (`claude plugin eval`) with a fixture diff or repo and graders for the output contract, so prompt edits are measured, not guessed.
- **Release tags.** Plugins track commits today, so `validate.sh` rejects a `version`. If a consumer needs to pin `factory` to a semver range, drop that check, bump `version` on every release, and run `claude plugin tag`.
- **`memory: project` for `architect`.** This would let it accumulate decisions and context across sessions. Check how that interacts with plugin install first.
- **CI for the hub.** Add a GitHub Actions job that runs `scripts/validate.sh`. After that, run each agent against a fixture with `claude -p`.
- **Cross-harness agent export.** If another harness becomes a daily driver, generate its agent format (for example, Codex `agents/openai.yaml`) from `plugins/factory/agents/*.md` instead of hand-maintaining copies.
- **More workflow skills in the factory.** Create one only when a gap shows up that upstream skills don't cover, for example a `cdk-deploy` runbook or a `release` checklist.

## Done

- **One plugin** (2026-12-25, [ADR 0008](adr/0008-the-repo-ships-one-factory-plugin.md)). The `ai-hub` plugin became part of `factory`.
- **`implementer`** (2026-12-17, [factory](plans/factory.md) F2). It builds in the worktree its brief names, one per ticket, and it leaves review to `code-reviewer` and `security-reviewer`, which run in a fresh context.
- **Project-level hooks** (2026-12-17, [archived Orca plan](archive/orca.md) Phase 1). The guard hook ships in `templates/project/.claude/`.
