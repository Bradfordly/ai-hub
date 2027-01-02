#!/usr/bin/env bash
# Install (symlink) an Antigravity-native plugin from plugins/<name> into
# ~/.gemini/config/plugins/<name>. Idempotent; refuses to overwrite a non-symlink directory.
#
# Usage:
#   scripts/install-agy-plugin.sh [plugin-name]   # default: factory
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
NAME="${1:-factory}"
SRC="$REPO/plugins/$NAME"
DEST_ROOT="${AGY_CONFIG_DIR:-$HOME/.gemini/config}/plugins"
DEST="$DEST_ROOT/$NAME"

if [ ! -f "$SRC/plugin.json" ]; then
  echo "error: $SRC/plugin.json not found (not an Antigravity-native plugin)" >&2
  exit 2
fi

mkdir -p "$DEST_ROOT"
if [ -e "$DEST" ] && [ ! -L "$DEST" ]; then
  echo "error: $DEST exists and is not a symlink; remove or move it first" >&2
  exit 2
fi

ln -sfn "$SRC" "$DEST"
echo "installed Antigravity plugin: $DEST -> $SRC"
