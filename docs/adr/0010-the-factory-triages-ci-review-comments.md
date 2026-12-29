# The factory triages CI review comments, nits included

A consumer repo can require every review comment on a PR to be resolved before it merges. Its `claude-review` check comments on the factory's PRs, and nothing in the factory read those comments, so two nits were enough to block a merge. The factory now triages each one before a PR merges or is handed to the owner: it fixes the real ones, answers and resolves the nitpicks, and asks the owner only when it is unsure.

- **A read-only agent decides, and the spine acts.** `factory-triage` returns one decision per comment. The spine refuses an answer that skips or invents a comment, or that was written before the comments changed, and only then replies and resolves.
- **Nits differ by source.** A nit from the factory's own `code-reviewer` still blocks, because that agent reports only what should change now. `claude-review` runs outside the factory's rules, so its nits can be declined with a reason.
- **Fixes use build rounds.** A push makes `claude-review` run again and maybe comment again. `max_rounds` stops that loop, and what is left goes to the owner.
- **People's comments stay open.** The spine reads only threads started by the Claude Code action's bots and joined by nobody but the owner.

**Rejected:** drop the rule that every comment must be resolved. It is what makes a real finding from CI stop a merge.

**Rejected:** let the builder judge the comments. It would be ruling on complaints about its own work.

**Limits:** the action posts as `github-actions` when it runs on the workflow's own token, so a comment thread from another workflow on that token is triaged too. Replies come from the owner's GitHub account, because `gh` runs as the owner, so each starts with "Factory:".
