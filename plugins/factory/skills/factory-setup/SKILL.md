---
name: factory-setup
description: Installs the factory in this repo (settings, checks, labels, precheck script), opens the setup PR, and prints the Orca automation command.
disable-model-invocation: true
---

# Factory setup

Installs the factory in the repo this chat runs in. Run it once per repo, and again to change a setting; every step is safe to repeat. The spine is `${CLAUDE_SKILL_DIR}/../factory/scripts/factory`, written `factory` below. `factory help` lists the files a job uses.

## Steps

1. **Check the tools.** Run `gh auth status`, `git --version` and `bash --version`, and `gh repo view --json nameWithOwner,defaultBranchRef,squashMergeAllowed,mergeCommitAllowed,rebaseMergeAllowed`. *Done when* gh is signed in, git is 2.31 or later, bash is 3.2 or later, and the repo is on GitHub. Otherwise, tell the user what is missing and stop.

2. **Choose the settings.** Ask the user, in one AskUserQuestion, about each setting whose answer isn't clear from the repo, with the recommendation first:

   | Key | Recommend |
   |---|---|
   | `base` | The repo's default branch. |
   | `auto_merge` | `off`. Turn on `low` only after three jobs ran clean: no stuck stages, and no reviews the user disagreed with. |
   | `ci` | `required` when the repo has CI (`.github/workflows/`, or checks on recent PRs), otherwise `none`. |
   | `merge_method` | `squash`, or the method the repo allows. |
   | `intake_model` | Leave it out to triage on Opus. `fable` triages on Fable. |

   Write `.factory/config` in the main checkout: those keys, plus `concurrency=1` and `max_rounds=3`, one `key=value` per line. The spine's `load` function lists every key with its default and its allowed values. *Done when* `factory summary` runs without a config error.

3. **Write `.factory/checks.sh`.** Write the exact commands that prove a branch is good: install, lint, typecheck, test and build, taken from the repo's `AGENTS.md`, CI workflows and build files. Start it with `set -euo pipefail`, keep it non-interactive, and leave out anything that deploys or publishes. The gate runs it from the job's worktree, while the script itself stays in the main checkout, so use paths relative to the working directory, never to the script's own folder. *Done when* `bash .factory/checks.sh` exits 0 in the main checkout on `base`, and you have told the user how long it took.

4. **Ignore job state.** Add `.factory/jobs/` to `.gitignore`. *Done when* `git check-ignore .factory/jobs/x` prints the path.

5. **Create the labels.** Run `gh label create <name> --color <hex> --description <text> --force` for `factory` (the queue) and for `factory:in-progress`, `factory:needs-info`, `factory:needs-design`, `factory:needs-human` and `factory:ready`. *Done when* `gh label list --search factory` shows all six.

6. **Install the precheck's copy of the spine.** Copy it to `~/.factory/bin/factory`. The automation's precheck runs that copy, and each factory run refreshes it. *Done when* `bash ~/.factory/bin/factory has-work <main checkout>` exits 0 or 1.

7. **Open the setup PR.** Branch from `origin/<base>`, commit `.factory/config`, `.factory/checks.sh` and `.gitignore`, push, and open a PR. Pass the message and body as files. Then switch the main checkout back to the branch it was on. The factory reads these files from the main checkout, and the gate stops any job's branch from changing them, so they belong on `base`. *Done when* the PR is open.

8. **Print the automation command,** with absolute paths, because the precheck may run where `~` doesn't expand:

   ```bash
   orca automations create --name "Factory: <repo>" --provider claude \
     --workspace path:<main checkout> --reuse-session \
     --trigger "0 8-18 * * 1-5" --timezone <user's time zone> \
     --precheck "bash <home>/.factory/bin/factory has-work <main checkout>" \
     --prompt "/factory:factory run"
   ```

## Report

Give the settings you wrote, how long the checks took, the setup PR link, and the automation command. End with the next steps: merge the PR and pull `base` in the main checkout, label an issue `factory`, and run `/factory:factory run`.
