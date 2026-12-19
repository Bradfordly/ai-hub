# Plan: ai-hub in Orca

> **Archived 2026-12-19.** Orca is no longer used. The factory now builds with Claude Code subagents in git worktrees; see [ADR 0006](../adr/0006-factory-builds-with-subagents-not-orca.md). Kept for the history of the guard hook and `delegation-discipline`, which this plan introduced.

Run the hub's agents in Orca the way experienced Orca users do: coordinators delegate, every change is proven against its acceptance criteria, and guard hooks replace approval prompts. Work happens in a Claude chat in each repo. Orca bots are on hold until one adds clear value; see [When to add a bot](#when-to-add-a-bot).

Settled in grilling sessions on 2026-12-15 and 2026-12-17. Each phase ships as its own PR. Work the phases in order, because the factory (Phase 3) depends on the rule from Phase 2.

## Decisions

| Topic | Decision |
|---|---|
| Where work happens | A Claude chat in each repo, in Orca. Plan there with `grilling`, and design there with `ai-hub:architect`. |
| Bots | None for now. Reviewer, Architect, Operator and Factory Foreman were retired on 2026-12-17. WoWForever Helper is the owner's call. |
| Work tracking | GitHub issues in each repo; ai-hub keeps `docs/roadmap.md`. |
| Delivery | The factory plugin turns `factory`-labeled issues into PRs. It runs from the repo's chat, and an hourly Orca automation per repo (not a bot) runs it unattended. See [factory.md](../plans/factory.md). |
| Guard hook | User-level `~/.claude/settings.json` and `templates/project/.claude/settings.json`. **Deny**: force pushes, recursive deletes outside the workspace, pushes to a default branch, `gh pr merge`, `cdk deploy`, `terraform apply`, and AWS delete or terminate commands. Everything is deny because Orca's full-access chats run a hook's "ask" without prompting (verified 2026-12-17). |
| Shared rule | New rule skill `delegation-discipline`. |
| Limits | 2 workers at once per coordinator; 2 retries on the same failing check, then escalate. |
| Evidence | `implementer` writes an `## Acceptance evidence` table in each PR body; `code-reviewer`'s Spec axis checks it. Built in factory.md F2. |
| Review independence | Reviews run as fresh-context subagents (`code-reviewer`, `security-reviewer`), never in the builder's context. Revisit a second-model reviewer if Codex is installed. |
| Plugins | Uninstall `superpowers`; keep `mattpocock-skills`, `ai-hub` and `wow-forever`. |

## Phase 1: Guardrails

Recommendations 4 (guard hooks) and 5 (lean context).

1. **Guard script.** Add `templates/project/.claude/hooks/guard.sh`, a `PreToolUse` hook for the `Bash` and `PowerShell` tools. It reads the hook JSON on stdin, matches the command against the deny list in [Decisions](#decisions), and prints `hookSpecificOutput` with `permissionDecision` set to `deny` and a one-line reason that says what to do instead. Every other command exits 0 with no output. A recursive delete counts as outside the workspace when its target is absolute, starts with `~`, or climbs out with `..`.
2. **Fixture tests.** Add `tests/guard/run.sh` (outside the template, so it isn't copied into consumer repos) with one case per deny and allow pattern, including look-alikes that must pass (`git push origin feature`, `rm -rf ./build`). Extend `scripts/validate.sh` to run it.
3. **Template wiring.** Register the hook in `templates/project/.claude/settings.json` with `bash "$CLAUDE_PROJECT_DIR/.claude/hooks/guard.sh"`, and confirm `scripts/new-project.sh` copies the hooks folder.
4. **User level.** `scripts/bootstrap.sh` copies `guard.sh` to `~/.claude/hooks/` and prints the `hooks` block to add to `~/.claude/settings.json`. Keep the user file a manual merge, because Orca's own agent hooks live in it and must stay.
5. **Verify on this machine.** In an Orca chat with full access, confirm a denied command is blocked. Done 2026-12-17: denies block, and an `ask` ran without a prompt, so every rule is now `deny`.
6. **Lean context** (owner, local). Run `claude plugin uninstall superpowers`, and delete the old synced WoW skills (`ah-margin-calc`, `forever-research`, `macro-writer`) in claude.ai so the `wow-forever` plugin versions load.

**Done when** the fixture tests pass in `validate.sh`, step 5 is checked by hand, and `/context` shows no `superpowers` skills and one copy of each WoW skill.

## Phase 2: Shared rule

Recommendations 1 (coordinators delegate), 3 (narrow escalation) and 6 (review capacity sets the pace).

1. Load `writing-for-agents`, then add `rules/delegation-discipline/SKILL.md`. It covers:
   - **Coordinators delegate.** A coordinator (the factory, or any chat that hands out work) changes code only through Orca workers, one fresh top-level worktree per ticket.
   - **Escalate only these:** scope changes, forks between approaches, credentials, payments, and irreversible actions. Decide everything else and report it.
   - **Limits:** the worker and retry numbers from [Decisions](#decisions).
2. Add it to the rules list in `README.md`.

**Done when** `validate.sh` exits 0 and the rule reads as positive steering, with each prohibition paired with its target behavior.

## Phase 3: The factory

Recommendation 2 (design, approval, build, evidence, independent review), delivered by the factory plugin. Its phases F1 to F5 are in [factory.md](../plans/factory.md).

The `implementer` agent is built in factory.md F2:

- Preloads `tdd`, `pr`, `engineering-principles`, `resiliency` and `delegation-discipline`.
- Has no `isolation` field, because Orca already runs each worker in its own worktree.
- Ends the PR body with `## Acceptance evidence`: one row per acceptance criterion, giving the criterion, the test or command that proves it, and the observed result.
- `code-reviewer`'s Spec axis checks that table: a missing or unproven row is `should-fix`.

Also remove the "Project-level hooks" enhancement from `docs/roadmap.md`, since Phase 1 delivered it.

**Done when** factory.md F5 is done.

## Phase 4: Environments

Recommendations 7 (per-worktree services) and 8 (Folder Workspaces for cross-repo work).

1. **Per-worktree services**, in bradfordly-games as part of its local-stack work (ADR 0007, issue #22). Derive the compose project name, ports and database name from the worktree, so two workers can run the stack at once. Record the convention in that repo's `AGENTS.md`.
2. **Template prompt.** Add a "Local services" fact to `templates/project/AGENTS.md`: how to run the stack isolated in a worktree.
3. **Cross-repo how-to** in `docs/cross-repo-work.md`, linked from `README.md`. When a feature spans repos:
   - open an Orca Folder Workspace holding each repo's worktree;
   - use one branch name across them;
   - open one PR per repo, each linking the others;
   - merge in dependency order.

**Done when** two worktrees of bradfordly-games run the local stack side by side without port or data clashes, and `validate.sh` exits 0.

## When to add a bot

A bot earns its place only for work that should start while you're not in a chat: GitHub events, @-mentions, and one cross-repo "Needs you" list. A repo chat and a plain Orca automation do everything else. Orca never starts a bot on your own labels, comments or pushes, so its event triggers are narrower than they look.

Add one when any of these is true:

- A factory job should continue within minutes of CI finishing or a merge, not within the hour.
- You want to give the factory feedback from GitHub with an @-mention.
- Jobs across several repos need one "Needs you" list, and a GitHub label search has become a chore.
- Security alerts or failing CI on a default branch go unnoticed, and should become `factory` issues.

Then start with one bot that runs `factory:factory`, with look-around off and a GitHub connector. Version its `SOUL.md` in the hub, role-generic, with repo names kept in its local `MEMORY.md`. Orca keeps a bot's original folder after a rename, so any sync script should find bots by the `name` in `bot.json`.

## Out of scope

- Orca bots, until a condition in [When to add a bot](#when-to-add-a-bot) holds.
- A second-model reviewer.
- Orca items as a backlog.

## Sources

- Coordinators delegate, narrow escalation, bounded retries: [stablyai/orca#29082](https://github.com/stablyai/orca/discussions/29082).
- Design, approval, build, evidence, review: [stablyai/orca#61087](https://github.com/stablyai/orca/discussions/61087).
- Guard hooks cut approvals from about 6 to 1: [stablyai/orca#46203](https://github.com/stablyai/orca/discussions/46203).
- Fixed context per request: [stablyai/orca#61975](https://github.com/stablyai/orca/discussions/61975).
- Per-worktree services: [stablyai/orca#29806](https://github.com/stablyai/orca/discussions/29806).
- Folder Workspaces for cross-repo work: [stablyai/orca#50773](https://github.com/stablyai/orca/discussions/50773).
- Which GitHub events start a bot, and what plain automations can do: `orca automations trigger-options` and `orca automations create --help` (Orca 1.4.311).
