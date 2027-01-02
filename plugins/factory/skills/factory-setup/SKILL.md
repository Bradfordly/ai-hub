---
name: factory-setup
description: Configures the Antigravity software factory (v2) in a repository (.factory/config, secret-scrubbed .factory/checks.sh, .gitignore, GitHub labels) and opens the setup PR.
---

# Factory Setup (v2)

Configures a repository for the Antigravity Software Factory v2 (`plugins/factory/bin/factory`). Every step is safe to re-run.

## Steps

1. **Verify prerequisites:** Confirm `gh auth status`, `git --version` (>= 2.31), `python3 --version` (>= 3.10), and `gh repo view --json nameWithOwner,defaultBranchRef,squashMergeAllowed,mergeCommitAllowed,rebaseMergeAllowed`.
2. **Choose `.factory/config` settings** with the user:

   | Key | Default / Recommended | Notes |
   |---|---|---|
   | `base` | Repo default branch (`main`) | Target base branch |
   | `auto_merge` | `off` (graduate to `low` or `medium` after 3 clean jobs) | `medium` enables dark-factory auto-merge on routine low/medium PRs without security surfaces or triggers |
   | `ci` | `required` (or `none` if no CI) | Required CI checks + self-healing |
   | `merge_method` | `squash` | `squash`, `merge`, or `rebase` |
   | `concurrency` | `1` (or `2`) | Max parallel jobs (DAG-gated) |
   | `max_rounds` | `3` | Max build/review rounds before `needs-human` |
   | `ui_lens` | `off` | `off`, `auto`, or `always` |
   | `retro_pr` | `on` | Opens human-review-required retro PRs to `.factory/learnings.md` |
   | `budget_tokens` | `20000000` | Includes `cache_read_tokens` across multi-stage runs |

3. **Create executable `.factory/checks.sh` (`chmod +x`):** Start with `set -euo pipefail`, keep it macOS bash 3.2 compatible (avoid bash 4+ `mapfile`), run install/lint/typecheck/test/build using paths relative to the working directory, and never deploy/publish. Note: `factory_core.gate` automatically scrubs `AWS_*`, `GH_TOKEN`, `GITHUB_TOKEN`, and API keys before executing `checks.sh`.
4. **Ignore local job state:** Add `.factory/jobs/` to `.gitignore`.
5. **Create GitHub labels:** `factory`, `factory:in-progress`, `factory:needs-info`, `factory:needs-design`, `factory:needs-human`, `factory:ready`.
6. **Open setup PR** from a feature branch (never commit directly to `main`), run `factory status --offline`, and report the PR link and check runtime.
