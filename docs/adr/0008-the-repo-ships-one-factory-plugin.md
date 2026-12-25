# The repo ships one plugin, the factory

`plugins/factory/` holds every engineering agent and rule, along with the issue pipeline. The root `ai-hub` plugin is gone. `ai-hub` stays as the name of the repo and its marketplace, which is the home for any later plugin.

The factory had been a second plugin that depended on `ai-hub` for its builder and reviewers. That split cost more than it saved:

- **A change to one pipeline spanned two plugins.** The spine reads `code-reviewer`'s report line by line, while the agent that writes it shipped and updated separately. The ledger had to look up two versions to say what ran.
- **Nobody used the halves apart.** The reason for the split (0005) was to spare other sessions the factory's agents. That is three agents and two skill descriptions, and a repo still opts in to the pipeline by running `factory-setup`.

**Consequences:**

- Agents are now `factory:<name>`. `marketplace.json` maps the old plugin name through `renames`, so existing installs move over. That map is append-only history, so keep the entry.
- The factory depends on `mattpocock-skills` directly.
- `bootstrap.sh --link` links the general agents and the rules. The pipeline needs a real plugin install.
- `wow-forever` is no longer listed in the marketplace. Its source stays in `plugins/wow-forever/`, and an entry in `marketplace.json` ships it again.

**Simplest viable option, rejected:** keep two plugins and describe them as one. The install would still show two, and the version skew would remain.
