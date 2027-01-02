#!/usr/bin/env bash
# Validate the Antigravity-native ai-hub repository:
#   1. Plugin manifest (plugin.json) and hooks.json schema checks
#   2. Skill, rule, and agent frontmatter checks (and preload resolution)
#   3. Project-leakage check (no consumer repo names in plugin files)
#   4. PreToolUse guard hook fixture tests
#   5. Python factory_core unit test suite
#   6. Top-level-await syntax compilation of workflows/factory_run.py
set -euo pipefail
shopt -s nullglob

REPO="$(cd "$(dirname "$0")/.." && pwd)"
PLUGIN="$REPO/plugins/factory"
fail=0
err() { echo "error: $*" >&2; fail=1; }

field() { sed -n '/^---$/,/^---$/{s/^'"$2"': *//p;}' "$1" | head -n1; }
preloads() { sed -n '/^---$/,/^---$/p' "$1" | sed -n '/^skills:/,/^[^ ]/s/^  *- *//p'; }

# 1. Validate plugin.json, hooks.json, mcp_config.json, and bundled MCP App UI
python3 - "$PLUGIN/plugin.json" "$PLUGIN/hooks.json" "$PLUGIN/mcp_config.json" "$PLUGIN/mcp/ui/app.html" <<'PY' || fail=1
import json, re, sys
from pathlib import Path

plugin_path, hooks_path, mcp_path, ui_path = [Path(p) for p in sys.argv[1:5]]
manifest = json.loads(plugin_path.read_text(encoding="utf-8"))
if manifest.get("name") != "factory":
    sys.exit(f"error: plugin.json name must be 'factory', got {manifest.get('name')!r}")
ver = str(manifest.get("version", ""))
if not re.match(r"^\d+\.\d+\.\d+(-[A-Za-z0-9.-]+)?$", ver):
    sys.exit(f"error: plugin.json version must be valid SemVer, got {ver!r}")
hooks = json.loads(hooks_path.read_text(encoding="utf-8"))
if not isinstance(hooks, dict) or not hooks:
    sys.exit("error: hooks.json must be a non-empty JSON object")
mcp = json.loads(mcp_path.read_text(encoding="utf-8"))
if not isinstance(mcp.get("mcpServers"), dict) or not mcp["mcpServers"]:
    sys.exit("error: mcp_config.json must declare at least one mcpServer")
if not ui_path.is_file() or ui_path.stat().st_size == 0:
    sys.exit(f"error: missing or empty MCP App bundle at {ui_path}")
if ui_path.stat().st_size >= 10 * 1024 * 1024:
    sys.exit(f"error: MCP App bundle exceeds 10 MiB limit: {ui_path}")
PY

# 2. Skills and rules frontmatter checks
while IFS= read -r -d '' skill_md; do
  dir="$(basename "$(dirname "$skill_md")")"
  [ "$(field "$skill_md" name)" = "$dir" ] || err "$skill_md: name must equal '$dir'"
  [ -n "$(field "$skill_md" description)" ] || err "$skill_md: missing description"
done < <(find "$PLUGIN/skills" "$PLUGIN/rules" -mindepth 2 -maxdepth 2 -name SKILL.md -print0 2>/dev/null)

# 3. Agent frontmatter checks (name, description, valid Antigravity model tier, local rule preloads)
for agent in "$PLUGIN"/agents/*.md; do
  base="$(basename "$agent" .md)"
  [ "$(field "$agent" name)" = "$base" ] || err "$agent: name must equal '$base'"
  [ -n "$(field "$agent" description)" ] || err "$agent: missing description"
  model="$(field "$agent" model)"
  case "$model" in
    pro | flash | flash_lite | inherit) ;;
    *) err "$agent: model must be one of pro|flash|flash_lite|inherit (got '$model')" ;;
  esac
  while IFS= read -r skill; do
    [ -z "$skill" ] && continue
    if [ ! -f "$PLUGIN/rules/$skill/SKILL.md" ] && [ ! -f "$PLUGIN/skills/$skill/SKILL.md" ]; then
      err "$agent: preloads unknown local skill '$skill'"
    fi
  done <<< "$(preloads "$agent")"
done

# 4. No consumer project leakage
leaks="$(grep -rIl -iE 'bradfordly-games|bradfordly-core|forever-layover|forever-bis-checklist' \
  "$PLUGIN/agents" "$PLUGIN/rules" "$PLUGIN/skills" "$PLUGIN/factory_core" "$PLUGIN/workflows" | tr '\n' ' ' || true)"
[ -z "$leaks" ] || err "project-specific name found in factory plugin: $leaks"

# 5. Guard hook fixture tests
bash "$PLUGIN/tests/guard_test.sh" >/dev/null || err "plugins/factory/tests/guard_test.sh failed; run it for details"

# 6. Python factory_core & workflow unit tests
PYTHONPATH="$PLUGIN" python3 -m unittest discover -s "$PLUGIN/tests" -p "test_*.py" -q || \
  err "Python unit tests failed; run PYTHONPATH=$PLUGIN python3 -m unittest discover -s $PLUGIN/tests -v"

# 7. Compile factory_run.py with top-level await enabled (Antigravity run_workflow syntax)
python3 - "$PLUGIN/workflows/factory_run.py" <<'PY' || err "factory_run.py syntax error"
import ast, sys
from pathlib import Path
src = Path(sys.argv[1]).read_text(encoding="utf-8")
compile(src, sys.argv[1], "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
PY

[ "$fail" -eq 0 ] && echo "ok"
exit "$fail"
