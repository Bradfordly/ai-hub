# Plan: Orca bots on ai-hub

Run the hub's agents as Orca bots the way experienced Orca users do: coordinators delegate, every change is proven against its acceptance criteria, guard hooks replace approval prompts, and bot definitions are versioned here.

Settled in a grilling session on 2026-12-15. Each phase ships as its own PR, reviewed by the Reviewer bot. Work the phases in order, because Phase 4 depends on the rule from Phase 2. Phase 3 became the factory plugin on 2026-12-17; see [factory.md](factory.md).

## Decisions

| Topic | Decision |
|---|---|
| Planning | Use a Claude chat in each project, not a Planner bot. See [When to add a Planner bot](#when-to-add-a-planner-bot). |
| Work tracking | GitHub issues in each repo; ai-hub keeps `docs/roadmap.md`. Orca items track bot-to-bot handoffs and factory jobs (one item per job), never the backlog itself. |
| Delivery | The factory plugin turns `factory`-labeled issues into PRs, run by the Factory Foreman bot (Engineer, renamed). See [factory.md](factory.md). |
| Look-around | Off on every bot. Bots act on automations and handoffs. |
| Architect | Design consults and ADRs only, on request or by handoff. |
| Bot definitions | Role-generic `SOUL.md`, skills and an `automations.md` live in the hub. Repo scope and memory stay in each bot's local `MEMORY.md`. |
| Sync | Copies one way, hub to `~/.orca/bots/`, and stops on local drift. Automations are created by hand from `automations.md`. |
| Guard hook | User-level `~/.claude/settings.json` and `templates/project/.claude/settings.json`. **Deny**: force pushes and recursive deletes outside the workspace. **Ask**: pushes to a default branch, `gh pr merge`, `cdk deploy`, `terraform apply`, and AWS delete or terminate commands. |
| Shared rule | New rule skill `delegation-discipline`. |
| Limits | 2 workers at once per coordinating bot; 2 retries on the same failing check, then escalate. |
| Evidence | `implementer` writes an `## Acceptance evidence` table in each PR body; `code-reviewer`'s Spec axis checks it. Built in factory.md F2. |
| Reviewer model | Claude, with independence from a separate bot and fresh context. Revisit a Codex reviewer if Codex is installed. |
| Plugins | Uninstall `superpowers`; keep `mattpocock-skills`, `ai-hub` and `wow-forever`. |

## Phase 1: Guardrails

Recommendations 4 (guard hooks) and 5 (lean context).

1. **Guard script.** Add `templates/project/.claude/hooks/guard.sh`, a `PreToolUse` hook for the `Bash` and `PowerShell` tools. It reads the hook JSON on stdin, matches the command against the deny and ask lists in [Decisions](#decisions), and prints `hookSpecificOutput` with `permissionDecision` set to `deny` or `ask` and a one-line reason. Every other command exits 0 with no output. A recursive delete counts as outside the workspace when its target is absolute, starts with `~`, or climbs out with `..`.
2. **Fixture tests.** Add `tests/guard/run.sh` (outside the template, so it isn't copied into consumer repos) with one case per deny, ask and allow pattern, including look-alikes that must pass (`git push origin feature`, `rm -rf ./build`). Extend `scripts/validate.sh` to run it.
3. **Template wiring.** Register the hook in `templates/project/.claude/settings.json` with `bash "$CLAUDE_PROJECT_DIR/.claude/hooks/guard.sh"`, and confirm `scripts/new-project.sh` copies the hooks folder.
4. **User level.** `scripts/bootstrap.sh` copies `guard.sh` to `~/.claude/hooks/` and prints the `hooks` block to add to `~/.claude/settings.json`. Keep the user file a manual merge, because Orca's own agent hooks live in it and must stay.
5. **Verify on this machine.** On Windows under Orca's full-access chat mode, confirm a denied command is blocked and an ask command prompts. If `ask` doesn't prompt under full access, move those commands to `deny` and record that in the PR.
6. **Lean context** (owner, local). Run `claude plugin uninstall superpowers`, and delete the old synced WoW skills (`ah-margin-calc`, `forever-research`, `macro-writer`) in claude.ai so the `wow-forever` plugin versions load.

**Done when** the fixture tests pass in `validate.sh`, step 5 is checked by hand, and `/context` shows no `superpowers` skills and one copy of each WoW skill.

## Phase 2: Shared rule

Recommendations 1 (coordinators delegate), 3 (narrow escalation) and 6 (review capacity sets the pace).

1. Load `writing-for-agents`, then add `rules/delegation-discipline/SKILL.md`. It covers:
   - **Coordinators delegate.** A coordinating bot changes code only through Orca workers, one fresh top-level worktree per ticket.
   - **Escalate only these:** scope changes, forks between approaches, credentials, payments, and irreversible actions. Decide everything else and report it.
   - **Limits:** the worker and retry numbers from [Decisions](#decisions).
2. Add it to the rules list in `README.md`.

**Done when** `validate.sh` exits 0 and the rule reads as positive steering, with each prohibition paired with its target behavior.

## Phase 3: The factory

Recommendation 2 (design, approval, build, evidence, independent review), delivered by the factory plugin. Its phases F1 to F5 are in [factory.md](factory.md).

The `implementer` agent from this phase's first draft is built in factory.md F2:

- Preloads `tdd`, `pr`, `engineering-principles`, `resiliency` and `delegation-discipline`.
- Has no `isolation` field, because Orca already runs each worker in its own worktree.
- Ends the PR body with `## Acceptance evidence`: one row per acceptance criterion, giving the criterion, the test or command that proves it, and the observed result.
- `code-reviewer`'s Spec axis checks that table: a missing or unproven row is `should-fix`.

Also remove the "Project-level hooks" enhancement from `docs/roadmap.md`, since Phase 1 delivered it.

**Done when** factory.md F5 is done.

## Phase 4: Bots as code

Recommendation 9 (one bot per role across projects, with project notes in memory).

1. **ADR `docs/adr/0006-orca-bots-live-in-the-hub.md`:**
   - Bot definitions live in `orca/bots/<name>/` (`SOUL.md`, `skills/`, `automations.md`) and stay project-agnostic.
   - Domain bots live in their plugin, for example `plugins/wow-forever/orca/bots/forever/`.
   - Memory and repo scope stay local, because Orca owns `MEMORY.md` and it holds the owner's facts.
   - Rejected: local-only bots, which have no history and drift; syncing memory.
2. **Import the bots.**
   - Copy the SOULs of Reviewer, Architect, Factory Foreman, Operator and WoWForever Helper, plus WoWForever Helper's `install-forever-addon` skill.
   - Strip repo names into a line in each bot's local `MEMORY.md` (Reviewer's three repos, for example).
   - **Factory Foreman** lives at `orca/bots/factory-foreman/`. Its SOUL was re-scoped from Engineer's on 2026-12-17, and once the plugin exists it runs the `factory:factory` skill.
   - **Change the merge policy in memory.** Factory Foreman's and Reviewer's lines about the owner always merging get replaced with a new one: factory jobs that meet factory.md's auto-merge conditions merge automatically, and every other PR still waits for the owner. Use `orca bot memory forget` for the old lines. Nits still block, and approvals are still never posted on PRs.
   - **Rewrite Architect's SOUL** to design consults and ADRs only, on request or by handoff, including the factory's NEEDS-DESIGN handoffs.
   - **Reviewer** skips PRs on `factory/*` branches, because the factory reviews those itself.
   - **Operator** proposes `factory` issues for failing CI on the default branch, Dependabot alerts and scanner gaps, and you add the label.
   - Have Factory Foreman and Operator load `ai-hub:delegation-discipline`.
3. **`automations.md` per bot**, giving each intended automation's name, trigger, schedule and prompt with repo lists as placeholders:
   - Reviewer: review new PRs, triage security alerts, weekly security sweep.
   - Operator: CI failures, once it has a GitHub connector.
   - Factory Foreman: the triggers in factory.md's [Factory Foreman triggers](factory.md#factory-foreman-triggers).
   - Architect: none.
4. **`scripts/sync-bots.sh`.**
   - Copies `SOUL.md` and `skills/` into existing bot folders; it never creates bots.
   - Finds each bot's folder by the `name` in its `bot.json`, not by folder name. Orca keeps the original folder after a rename: Factory Foreman still lives in `~/.orca/bots/engineer/`.
   - Records the hash of each synced SOUL in `.ai-hub-sync` inside that bot's folder.
   - When a local SOUL no longer matches its recorded hash, it prints the diff, skips that bot and exits 1.
   - `--check` reports drift without copying.
   - It never touches `AGENTS.md`, `CLAUDE.md`, `bot.json` or `MEMORY.md`, because Orca writes those.
5. **`scripts/validate.sh`.** Extend the project-name leak check to `orca/` and to every consumer repo name, not only `bradfordly-games`.
6. **In the Orca app** (owner):
   - Turn look-around off on every bot.
   - Connect GitHub to Operator and Factory Foreman.
   - Create Operator's and Factory Foreman's automations from their `automations.md`.
   - Resume the bots.

**Done when** `sync-bots.sh --check` reports no drift for all five bots, `validate.sh` exits 0, and no bot has look-around on.

## Phase 5: Environments

Recommendations 7 (per-worktree services) and 8 (Folder Workspaces for cross-repo work).

1. **Per-worktree services**, in bradfordly-games as part of its local-stack work (ADR 0007, issue #22). Derive the compose project name, ports and database name from the worktree, so two workers can run the stack at once. Record the convention in that repo's `AGENTS.md`.
2. **Template prompt.** Add a "Local services" fact to `templates/project/AGENTS.md`: how to run the stack isolated in a worktree.
3. **Cross-repo how-to** in `docs/cross-repo-work.md`, linked from `README.md`. When a feature spans repos:
   - open an Orca Folder Workspace holding each repo's worktree;
   - use one branch name across them;
   - open one PR per repo, each linking the others;
   - merge in dependency order.

**Done when** two worktrees of bradfordly-games run the local stack side by side without port or data clashes, and `validate.sh` exits 0.

## When to add a Planner bot

Add one when any of these is true, and give it the `status-brief` skill and a weekday brief automation:

- Operator finishes tickets unattended, and something has to queue the next one. (Factory Foreman queues its own jobs from the `factory` label.)
- Work across repos goes stale unnoticed and a daily brief would have caught it.
- More than 2 workers run at once and tracking handoffs has become a chore.

## Out of scope

- Syncing automations or memory.
- A second-model reviewer.
- Orca items as a backlog.

## Sources

- Coordinators delegate, narrow escalation, bounded retries: [stablyai/orca#29082](https://github.com/stablyai/orca/discussions/29082).
- Design, approval, build, evidence, review: [stablyai/orca#61087](https://github.com/stablyai/orca/discussions/61087).
- Guard hooks cut approvals from about 6 to 1: [stablyai/orca#46203](https://github.com/stablyai/orca/discussions/46203).
- Fixed context per request: [stablyai/orca#61975](https://github.com/stablyai/orca/discussions/61975).
- Per-worktree services: [stablyai/orca#29806](https://github.com/stablyai/orca/discussions/29806).
- Folder Workspaces for cross-repo work: [stablyai/orca#50773](https://github.com/stablyai/orca/discussions/50773).
- One bot per role with project notes in memory: [stablyai/orca#45748](https://github.com/stablyai/orca/discussions/45748).
- Which GitHub events start a bot: `orca automations trigger-options` (Orca 1.4.311).
