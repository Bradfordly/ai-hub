#!/usr/bin/env bash
# Proves a branch is good. The factory's gate runs this from the job's worktree,
# so paths are relative to the working directory, not to this script.
set -euo pipefail

# Defense-in-depth scrubbing (factory_core.gate also scrubs host secrets).
unset AWS_PROFILE AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN GH_TOKEN GITHUB_TOKEN

bash ./scripts/validate.sh
