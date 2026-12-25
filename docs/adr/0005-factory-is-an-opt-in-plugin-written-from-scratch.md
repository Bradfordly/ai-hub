# The factory is an opt-in plugin, written from scratch under MIT

**Partly superseded by [0008](0008-the-repo-ships-one-factory-plugin.md):** the factory is now the plugin that holds everything, so installing it is no longer a separate opt-in. The MIT, bash and written-from-scratch decisions stand.

The software factory (GitHub issues in, merged pull requests out, run from a repo chat; see 0006 for how it builds) lives in `plugins/factory/` as its own Claude Code plugin, listed in the hub's `marketplace.json` and installed opt-in. This extends 0004 from domain plugins to heavy engineering workflows.

Three constraints drove this:

- The factory opens and merges real pull requests, labels issues, and ships a state-machine script. Every `ai-hub` install, including CI runners and cloud sessions, would load its agents and skill descriptions. Only machines that run the factory should load it.
- Its design follows zazencodes' software factory v2, which is GPLv3. The hub is MIT. Contributors read the reference for its ideas (pipeline stages, a script that moves state and refuses illegal moves, a gate that runs the main checkout's checks). They write every prompt, script, and doc in their own words and copy no text or code from it.
- The hub's tooling assumptions hold. The factory's scripts are bash plus `gh` (whose `--jq` reads GitHub's JSON), with plain-text state files, so they run in Git Bash on Windows without Python, Node, or jq. Its review lenses are the hub's own `code-reviewer` and `security-reviewer`.

**Simplest viable option, rejected:** install the reference factory into each repo with its installer. It needs Python and Unix-only calls (`fcntl`, `lsof`), merges without the owner's review rules, and would put GPLv3 code into consumer repos.

**Also rejected:** ship the factory inside the root `ai-hub` plugin. Every engineering session would pay for agents it never runs.

**Also rejected:** a GPLv3 `plugins/factory/` folder that adapts the reference's files. It mixes licenses in one repo and ties every later change to the reference's wording.

**Revisit** if the factory gains its own release cadence or outside contributors. At that point, move it to its own repo and keep a marketplace entry that points to it.
