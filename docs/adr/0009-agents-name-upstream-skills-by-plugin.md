# Agents name upstream skills by plugin

An agent preloads another plugin's skill as `<plugin>:<skill>`, such as `mattpocock-skills:tdd`. A bare name means the plugin's own skill. `validate.sh` enforces both.

`code-reviewer` listed a bare `code-review`, meaning the mattpocock skill with a Standards and a Spec axis. Claude Code ships its own `code-review`, and that is the one the agent got. It tells a reviewer to err on the side of surfacing findings and to aim for at least five, while the profile tells it to drop weak ones. Nothing reported the mix-up; it showed only in a subagent's transcript.

With the right skill loaded, two gaps appeared, and the profile fills them instead of copying the skill:

- **Correctness.** The upstream skill checks standards and spec, not bugs, so the profile adds a Correctness axis and runs it first.
- **Sub-agents.** The upstream skill runs its axes in parallel sub-agents. `code-reviewer` has no Agent tool, because a sub-agent could edit files during a read-only review. It runs the axes one after another.

**Consequence:** a symlinked skill has no plugin prefix, so `bootstrap.sh --link` links copies of the agents with the prefix removed.

**Simplest viable option, rejected:** qualify only `code-review`. The next built-in skill that shares a name would break another agent just as quietly.
