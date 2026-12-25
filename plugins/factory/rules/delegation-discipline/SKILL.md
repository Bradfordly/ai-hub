---
name: delegation-discipline
description: Bradfordly's rules for coordinating workers (coordinators delegate code changes, escalate only five kinds of decision, cap workers at 2 and retries at 2). Use when handing work to workers, deciding whether to ask the owner, or retrying a failing check.
---

# Delegation discipline

A **coordinator** is any session that hands work to workers: the factory, or a repo chat splitting a feature into tickets. A **worker** is the subagent doing one ticket in its own worktree, such as `factory:implementer`. The coordinator's job is the brief, supervision, and judgment calls; the worker's job is the code.

## Coordinators delegate

- **Code changes go through workers.** Each ticket gets one fresh worktree (`git worktree add`) and one worker, a subagent whose brief names that worktree. The coordinator's own checkout stays as it found it.
- **The brief carries everything the worker needs**: the ticket or spec, its acceptance criteria, and the standards to follow (the project's `AGENTS.md` first). A worker that has to ask what "done" means got a thin brief.
- **Workers report short**: one status line, the PR link, and anything blocked. Details live in the PR and its files, so the coordinator's context lasts the whole run.
- **Findings go back to the worker that wrote the code.** The coordinator routes review findings and failing checks; it doesn't fix them itself.

## Escalate only these

Ask the owner only for these five kinds of decision. Give one question, the options, your recommendation, and what stays blocked. Keep working on everything else in the meantime.

| Escalate | Looks like |
|---|---|
| **Scope change** | The ticket can't be done as written, or doing it well needs work the ticket didn't ask for. |
| **A fork between approaches** with lasting consequences | A data model, a library or service choice, a public interface. Anything hard to reverse or spanning components. |
| **Credentials or access** | A missing token, a new secret, a permission or repo setting. |
| **Payment** | A paid service, a plan upgrade, anything that changes a bill. |
| **An irreversible action** | Deleting data, rewriting history, deploying, publishing, or merging outside an agreed auto-merge path. |

**Decide everything else, then report it.** Naming, file layout, which tests to write, ticket order, a refactor inside the ticket's scope, rerunning a flaky check: make the call and put the decision and its one-line reason in the next status.

## Limits

| Limit | Why |
|---|---|
| **At most 2 workers at once** per coordinator. Queue the rest. | Review capacity, not agent count, sets the pace. More workers pile up unreviewed PRs and merge conflicts. |
| **At most 2 retries of the same failing check** per worker: the same command failing with the same error. A different failure starts a new count. | Two retries catch flaky runs and quick fixes. A third identical failure means the approach is wrong. |

On the third identical failure, stop and escalate with the failing output, what each retry changed, and your best hypothesis.
