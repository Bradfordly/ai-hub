# ai-hub

Bradfordly's home for Claude Code plugins. It ships one today: [`factory`](plugins/factory/), a software factory for spec-driven, AI-assisted development.

The factory has two parts that work together or alone:

- **Agents and rules:** an architect, a builder, two reviewers and a docs writer, held to the same written standards in every repo.
- **A pipeline** that turns GitHub issues labeled `factory` into reviewed pull requests, in each repo you set up for it.

Clone this repo into any environment, whether a laptop, a CI runner, or a headless Claude Code session in the cloud, run one script, and the agent there works the same way every time. The factory builds on [mattpocock/skills](https://github.com/mattpocock/skills), which installs with it.

## Contents

| Path | What's there |
|---|---|
| [`plugins/factory/`](plugins/factory/) | The plugin: agents, rules, and the issue pipeline. Its README lists them all |
| [`plugins/wow-forever/`](plugins/wow-forever/) | WoW: Forever strategy agents. Source only; the marketplace doesn't ship it |
| [`templates/project/`](templates/project/) | Starter `AGENTS.md` and Claude settings for a new repo |
| [`scripts/`](scripts/) | `bootstrap.sh`, `new-project.sh`, `validate.sh` |
| [`docs/`](docs/) | [ADRs](docs/adr/), [agent authoring guide](docs/authoring-agents.md), [roadmap](docs/roadmap.md) |

## Install

### Claude Code on your machine

Run this in a shell:

```bash
claude plugin install factory --marketplace Bradfordly/ai-hub
```

To pick up later commits, refresh the marketplace, update the plugin, then restart Claude Code:

```bash
claude plugin marketplace update ai-hub && claude plugin update factory@ai-hub
```

The plugin declares `mattpocock-skills` as a dependency and installs it too. Agents appear as `factory:<name>`. Alternatively, run the script from a clone:

```bash
git clone https://github.com/Bradfordly/ai-hub ~/code/ai-hub && ~/code/ai-hub/scripts/bootstrap.sh
```

### Claude Code headless (`claude -p`, CI)

Install once per machine or runner image, then run headless as usual:

```bash
git clone --depth 1 https://github.com/Bradfordly/ai-hub /tmp/ai-hub && /tmp/ai-hub/scripts/bootstrap.sh
```

Then, for example:

```bash
claude -p "Use the factory:code-reviewer agent to review the diff against main"
```

A consumer repo's committed `.claude/settings.json` declares the plugin too. It doesn't install it, though, and a `-p` run in a folder you haven't trusted ignores it. Run `bootstrap.sh` wherever you need it installed.

### Claude Code cloud sessions

Cloud sessions don't install plugins that a repo declares, and they don't see your local `~/.claude` ([ADR 0003](docs/adr/0003-cloud-sessions-bootstrap-by-setup-script.md)). Instead, add this to the cloud environment's **setup script** (on claude.ai/code, edit the environment and open **Setup script**):

```bash
git clone --depth 1 https://github.com/Bradfordly/ai-hub "$HOME/.ai-hub"
"$HOME/.ai-hub/scripts/bootstrap.sh" || "$HOME/.ai-hub/scripts/bootstrap.sh" --link
```

The environment cache keeps the result, so later sessions start with the plugin already installed. The cache is rebuilt about every 7 days, or when you edit the script, which picks up updates.

### Other harnesses (Codex, Gemini CLI, Cursor, and others)

```bash
scripts/bootstrap.sh --link
```

This links the general agents into `~/.claude/agents`, and the factory's rules plus the upstream mattpocock skills (cloned into `~/.cache/ai-hub`) into `~/.claude/skills` and `~/.agents/skills`. After a `git pull`, run it again. The `SKILL.md` files follow the Agent Skills format, so any harness that reads skill folders can use them. The agent profiles use Claude Code's subagent format. The issue pipeline needs the plugin install.

## Bootstrap a new project

```bash
scripts/new-project.sh ~/code/my-new-project
```

This copies the [project templates](templates/project/), skipping any file that already exists:

- `AGENTS.md`, with the project facts agents read: stack, commands, intentionally public surface, and which security rules to apply.
- `.claude/CLAUDE.md`, which imports `AGENTS.md`.
- `.claude/settings.json`, which enables `factory` and `mattpocock-skills` and registers the guard hook.
- `.claude/hooks/guard.sh`, a `PreToolUse` hook for the Bash and PowerShell tools. It blocks force pushes, recursive deletes outside the workspace, pushes to the default branch, `gh pr merge`, `cdk deploy`, `terraform apply`, and AWS delete or terminate calls. Each block tells the agent what to do instead, such as opening a PR. These are blocks, not prompts, because full-access permission modes run a hook's "ask" without prompting. `bootstrap.sh` also copies it to `~/.claude/hooks/` and prints the entry that turns it on for every session.

Fill in the TODOs, open Claude Code in the folder, trust it, and run `/setup-matt-pocock-skills` once to configure the issue tracker and domain docs. To run the issue pipeline there too, run `/factory-setup`.

## Recommended flow

For work you drive yourself, the factory's agents slot into the upstream [mattpocock/skills](https://github.com/mattpocock/skills) flow. `/ask-matt` maps the whole flow.

1. `/grill-with-docs` sharpens the idea, and records `GLOSSARY.md` terms and ADRs as you go. For decisions that are hard to reverse, delegate to `factory:architect`.
2. `/to-spec`, then `/to-tickets`, turn it into a spec and tracer-bullet tickets.
3. `/implement` (one ticket) or `/implement-spec` (the whole graph) builds it test-first with `/tdd`.
4. `factory:code-reviewer` and `factory:security-reviewer` review the diff before the PR. `/pr` writes the body.
5. `/retro` turns what went wrong into changes to this repo: a new rule, a sharper agent, or an automated check.

For work you want to hand off, label a GitHub issue `factory` and run `/factory run` ([how it works](plugins/factory/README.md)).

## Contributing

Agents working in this repo follow [`AGENTS.md`](AGENTS.md). Before committing, run:

```bash
scripts/validate.sh
```

To try changes without installing, run `claude --plugin-dir plugins/factory`.

## License

[MIT](LICENSE)
