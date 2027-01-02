#!/usr/bin/env bash
# Scaffold Antigravity starter files into a repository without overwriting existing files.
#
# Usage:
#   scripts/new-project.sh <target-dir>
set -euo pipefail

if [ "$#" -ne 1 ]; then
  echo "usage: $0 <target-dir>" >&2
  exit 2
fi

REPO="$(cd "$(dirname "$0")/.." && pwd)"
TARGET="$1"

mkdir -p "$TARGET"
if [ -e "$TARGET/AGENTS.md" ]; then
  echo "kept existing $TARGET/AGENTS.md"
else
  cp "$REPO/templates/project/AGENTS.md" "$TARGET/AGENTS.md"
  echo "created $TARGET/AGENTS.md"
fi

cat <<EOF

Next steps in $TARGET:
  1. Fill in stack, commands, public surface, and security rules in AGENTS.md.
  2. Run /factory-setup to configure .factory/config, .factory/checks.sh, and GitHub labels.
EOF
