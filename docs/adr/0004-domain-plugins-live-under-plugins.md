# Domain plugins live under plugins/, outside the engineering hub

**Amended by [0008](0008-the-repo-ships-one-factory-plugin.md):** there is no root plugin any more. Every plugin lives under `plugins/`, and `wow-forever` is no longer listed in the marketplace.

Agents and skills for a non-engineering domain, starting with `wow-forever` (WoW: Forever strategy), live in `plugins/<name>/` as their own Claude Code plugin. The hub's `marketplace.json` lists them next to `ai-hub`.

Two constraints drove this:

- Every `ai-hub` install, including CI runners and cloud setup scripts, loads everything the root plugin ships. Domain content there would cost context in every engineering session and would break the "project-agnostic" rule in `AGENTS.md`.
- One repo and one marketplace keep a single source of truth and a single `validate.sh`, which now lints each plugin root.

Each domain plugin follows the hub's own layout (`agents/`, `skills/`, and `rules/` as reference skills per 0002), and installs opt-in with `claude plugin install <name> --marketplace Bradfordly/ai-hub`. `bootstrap.sh` installs only `ai-hub`.

**Simplest viable option, rejected:** put the WoW skills in the root `skills/`. That ships them to every engineering install.

**Also rejected:** a separate repo per domain. That needs a second marketplace and a duplicated validator for a handful of files.

**Revisit** if a domain plugin grows its own release cadence or contributors. At that point, move it to its own repo and keep a marketplace entry that points to it.
