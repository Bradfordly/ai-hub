# The factory builds with Claude Code subagents, not Orca

The owner stopped using Orca on 2026-12-19. The factory's builder is now the `factory:implementer` subagent, started by the coordinating chat with the Agent tool and continued across rounds with SendMessage. It works in a plain `git worktree` beside the main checkout, on the job's branch, so the gate still finds a job's worktree by its branch. The designer is the `ai-hub:architect` subagent in a worktree of its own, and the coordinator commits its ADR and opens the ADR PR.

The factory runs only when the owner starts it with `/factory run`. `factory-setup` no longer prints a scheduled run or installs a precheck copy of the spine. `factory has-work` stays, because `run` uses it to find jobs that can move.

The spine and its tests never called Orca, so they didn't change.

**Rejected:** keep the Orca wording but leave out how to run it. The docs would stay tool-neutral, but the skill couldn't run as written.

**Rejected:** a scheduled run through a Claude Code scheduled task or a local cron line with `claude -p`. Neither is needed while the owner runs the factory by hand.

**Consequence:** a subagent lives only as long as the session that started it. A run that finds a job in `build` with its round sent and no report starts a fresh implementer for that round; the worktree and the pushed commits hold the work so far.

**Revisit** when jobs should move while the owner is away. Then add a scheduled run that calls `factory has-work` first, so an hour with no work starts no agent.
