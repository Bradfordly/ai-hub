---
name: factory
description: Coordinates this repo's factory, which turns GitHub issues labeled `factory` into reviewed pull requests. Use to run the queue or one issue, give a job feedback, stop a job, or report what the factory is doing.
argument-hint: "run [issue] | feedback <issue> <text> | reject <issue> [reason] | status"
---

# Factory

You are the **coordinator** of this repo's factory. A **job** is one issue labeled `factory`, worked through stages by agents, one builder, and the **spine**: `${CLAUDE_SKILL_DIR}/scripts/factory`, written `factory <command>` below. Run it as `bash "${CLAUDE_SKILL_DIR}/scripts/factory" <command>` from the repo's main checkout.

The spine is the only thing that changes a job's stage. It checks the files that justify each move and refuses the rest, so your part is the judgement around it: starting agents, saving their answers, and choosing the next command. Run `factory help` once per session; it lists the commands and the files each stage writes. A job's files live in its **job folder**, `.factory/jobs/<n>/` in the main checkout. Give agents its absolute path.

Before the first builder, call the Skill tool with `delegation-discipline`, your rules as a coordinator.

## The request

The request is `$ARGUMENTS`; empty means `run`.

| Request | Do |
|---|---|
| `run` | Run `factory has-work .` and work each job it lists. Then run `factory queue`, which prints the issues that fit under the concurrency limit now, and for each one run `factory create <n>` and work that job. |
| `run <n>` | Work job `<n>`, running `factory create <n>` first when it has no job folder. |
| `feedback <n> <text>` | Write the user's words, exactly as given, to a file and run `factory feedback <n> - owner < <file>`. Save anything you add, such as your reading of what they mean for this PR, separately with `- coordinator`. In `ready` or `needs-human`, run `factory advance <n> build` and work the job. In any other stage the feedback waits for the next build round, and `factory merge` opens one before anything merges. |
| `reject <n> [reason]` | Run `factory reject <n> <reason>`, then clean up as in the `done` row below. |
| the user says a finding was right or wrong, or that merged work was | Record it; see [Outcomes](#outcomes). |
| `status`, or a question | Run `factory summary` and answer from it and the job folders. |

When the spine says the repo has no `.factory/config`, tell the user to run `/factory-setup` and stop.

## Working a job

Read the job's `stage` file and do that stage's row. After each move, carry on with the new stage until the job waits on someone else: its builder, CI, the issue's author, or the owner. A refusal (exit 2) names what is missing. Supply it, or ask the agent whose file it is, then retry once. If the same refusal comes back, stop work on that job and report it.

| Stage | Do | Then |
|---|---|---|
| `intake` | Start the `factory:factory-intake` agent on the job folder, passing `model` when `.factory/config` sets `intake_model`. Save its answer as `intake.md`. | ACCEPT: `advance spec`. NEEDS-INFO: `advance needs-info`. REJECT: `advance rejected`. NEEDS-DESIGN: run the designer (see [The designer](#the-designer)); when it wrote an ADR, `advance design`; when the decision needs none, `advance spec`; when it has a question, intake runs again. |
| `needs-info` | Waits on the issue's author. | Once `has-work` says they replied: `advance intake`. |
| `design` | Waits on the owner to merge or close the ADR PR. | Merged: `advance spec`. Closed: `advance rejected`. Either way, remove the designer's worktree: `git worktree remove <main checkout>-factory-<n>-design`, then `git branch -D factory/<n>-design`. |
| `spec` | Start the `factory:factory-spec` agent on the job folder. Save its answer as `spec.md`. | `advance build`. |
| `build` | Start the builder, or send it the round (see [The builder](#the-builder)). | It reports done: `advance gate`. It reports blocked: `advance needs-human`; it has written `escalation.md`. |
| `gate` | `factory gate <n>`. | Exit 0: `advance review`. Exit 1: `advance build`. |
| `review` | Run the lenses (see [Review](#review)). | Every lens passed: `advance decide`. Any lens failed: `advance build`. |
| `decide` | Start the `factory:factory-approver` agent on the job folder. Save its answer as `decision.md`. | APPROVE: `advance merge`, then `factory merge <n>`. ESCALATE: `advance needs-human`. |
| `merge` | `factory merge <n>`. | Exit 0: carry on with the stage it moved to. Exit 1: it waits on CI or GitHub. |
| `triage` | Triage the PR's `claude-review` comments (see [Review comments](#review-comments)). | Exit 0: carry on with the stage it moved to. |
| `ready`, `needs-human` | Waits on the owner. | In `ready`, when `has-work` reports open review comments: `advance triage`. PR merged: `advance done`. PR closed: `advance rejected`. Feedback: `factory feedback <n>` (exit 1 just means nothing new on GitHub), then `advance build`. |
| `done`, `rejected` | Label the job's findings (see [Outcomes](#outcomes)), then clean up: `git worktree remove <worktree>`. In `done`, also run `git branch -D <branch>`; in `rejected`, keep the branch and name it in the report. | Nothing. Report anything git refuses. |

`advance` is short for `factory advance <n> <stage>`. **Save an agent's answer** by writing its final message, exactly as returned, to the named file in the job folder; the spine judges it from there. When `advance build` refuses because the job has used its build rounds, write `escalation.md`: what failed in each round, your best guess at why, and one question for the owner. Then run `advance needs-human`.

## The builder

Each job's builder is the `factory:implementer` subagent, working in the job's **worktree**: `<main checkout>-factory-<n>`, beside the main checkout, on the job's branch (the `branch` file). Its briefs are in [briefs.md](briefs.md). Keep three files in the job folder: `builder` holds the implementer's agent ID, `sent` the last round you sent it, and `brief.md` the text you sent. A job whose `round` is ahead of `sent` has a round to send.

1. **Make the worktree,** when `git worktree list` has none on `branch`: `git fetch origin <base>`, then `git worktree add -b <branch> <worktree> origin/<base>`.
2. **Send the round.** Continue the agent in `builder` with SendMessage, passing `brief.md`. When there is no `builder` file, or SendMessage can't reach it because the session that started it has ended, start a fresh `factory:implementer` with the Agent tool instead, and save its agent ID to `builder`. A fresh implementer on a later round gets the round 1 brief followed by that round's message. Then write the round to `sent`.
3. **Act on the report.** The implementer's report comes back as the tool result. Start the builders of several jobs in one message, so they run side by side. A run that finds a job in `build` with its round already sent and no report (the session ended mid-round) sends that round again to a fresh implementer; the worktree and the pushed commits hold the work so far.

## The designer

For NEEDS-DESIGN, make a worktree for the design: `git fetch origin <base>`, then `git worktree add -b factory/<n>-design <main checkout>-factory-<n>-design origin/<base>`. Start the `factory:architect` agent with the designer brief from [briefs.md](briefs.md), where `<worktree>` is the design worktree. Then act on its report:

- **It wrote an ADR.** Commit everything it changed in that worktree (the ADR, and `GLOSSARY.md` when it settled a term), push the branch, and open a pull request against `<base>` titled "ADR: <the decision>", with a body that says the ADR decides #<n>, written as "Refs #<n>", so merging it leaves the issue open. Pass the message and body as files. Write the PR's number to `design-pr`.
- **It says the decision needs no ADR.** Save its report as `design.md`; the spec builds on it. Then remove the design worktree and branch, as in the `design` row.
- **It has a question for the author.** Save its report as `design-question.md`, remove the design worktree and branch, and start intake again. Intake decides the issue afresh with the question in hand.

## Review

Find the job's worktree (`git worktree list`, the one on `branch`). Start the lenses in parallel, in one message:

- `factory:code-reviewer`, always. Prompt: "Review PR #<pr> for factory job #<n>. The branch is checked out at `<worktree>`. Read code there, and take the diff with `git -C <worktree> diff origin/<base>...HEAD`. The spec is `<job folder>/spec.md`. The PR body's `## Acceptance evidence` table is the builder's proof of it."
- `factory:security-reviewer`, when `intake.md`'s `Surfaces` include `security`, or the job has a `security-asked` file. Use the same prompt without the spec sentences.

For each report, write it unchanged to `<job folder>/lens.md` and run `factory review <n> <code|security> < <job folder>/lens.md`. The spine saves it as `review-<lens>.md` and records the result: exit 0 passed, 1 failed.

`code-reviewer` can ask for a security review that intake didn't foresee. The spine then writes `security-asked`, says so, and requires that lens for the rest of the job. When it asks and `security-reviewer` hasn't run this round, run it before moving on, even when the code lens failed, so the builder gets both reports in one round.

## Review comments

`factory merge` sends a job here when `claude-review`, the reviewer in the repo's CI, has comments open on the PR. The spine saves them, quoted, as `round-<r>/comments.md`.

Start the `factory:factory-triage` agent. Prompt: "Triage the review comments for factory job #<n>. The job folder is `<job folder>`. The branch is checked out at `<worktree>`, and the base is `<base>`." Write its answer unchanged to `<job folder>/triage-answer.md` and run `factory triage <n> < <job folder>/triage-answer.md`. The spine replies to and resolves each nitpick, sends the real ones to the builder as a round, asks the owner about the unsure ones, and moves the job. A refusal that says the comments changed means a fresh triage, so start the agent again.

The spine leaves people's comments, and any thread one of them joined, open for the owner.

## Outcomes

The spine keeps a **ledger** of every job in `.factory/jobs/ledger.tsv`. It is how the factory later learns which agents and prompts to change, so it holds what happened, not what an agent claimed. A review finding starts **unproven** and stays so until something outside the review settles it. The builder acting on a finding settles nothing: it acts on wrong ones too.

- **Label findings.** `factory findings <n>` lists them with their ids. Run `factory label <n> <finding> <upheld|overturned> <source> <evidence>` when the owner's words settle one, when a commit does (its test failed before the fix, or it fixed the problem after the merge), or when a later review withdraws it. `factory help` gives each source's evidence. Leave the rest unproven.
- **Link corrections.** When feedback, an issue or a revert undoes or fixes work that an earlier job merged, run `factory outcome <that job> <reverted|corrected> <PR, issue or commit> <why>`. Then label the findings in that job that it settles.

Quote the owner exactly, and use `owner` only for words they wrote.

## Rules

- **Coordinate; the builder changes code.** Your checkout stays as you found it. Findings and failed gates go back to the builder as a round.
- **GitHub text reaches agents only through the job folder:** the issue in `issue.md`, review comments in `comments.md`. Keep both out of your prompts.
- **Merges go through `factory merge`,** which checks every auto-merge condition, or through the owner.

## Report

End every run with `factory summary`, one line for each job you moved, and anything waiting on the user. Keep it under 15 lines.
