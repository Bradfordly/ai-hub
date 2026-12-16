#!/usr/bin/env bash
# Lint the hub: skill and agent frontmatter, then the Claude Code plugin manifests.
# Covers the root ai-hub plugin and each plugin under plugins/.
# Exits non-zero on the first category of failure. Run before every commit.
set -euo pipefail
shopt -s nullglob

REPO="$(cd "$(dirname "$0")/.." && pwd)"
fail=0
err() { echo "error: $*" >&2; fail=1; }

# Print the value of frontmatter field $2 in file $1 (first match only).
field() { sed -n '/^---$/,/^---$/{s/^'"$2"': *//p;}' "$1" | head -n1; }

# Plugin roots: the hub itself, plus each nested plugin.
roots=("$REPO")
for dir in "$REPO"/plugins/*/; do roots+=("${dir%/}"); done

for root in "${roots[@]}"; do
  # Skills and rules: name matches the directory, and a description exists.
  while IFS= read -r -d '' skill_md; do
    dir="$(basename "$(dirname "$skill_md")")"
    [ "$(field "$skill_md" name)" = "$dir" ] || err "$skill_md: name must equal '$dir'"
    [ -n "$(field "$skill_md" description)" ] || err "$skill_md: missing description"
  done < <(find "$root/skills" "$root/rules" -mindepth 2 -maxdepth 2 -name SKILL.md -print0 2>/dev/null)

  # Agents: name matches the filename, description and model are set.
  for agent in "$root"/agents/*.md; do
    base="$(basename "$agent" .md)"
    [ "$(field "$agent" name)" = "$base" ] || err "$agent: name must equal '$base'"
    [ -n "$(field "$agent" description)" ] || err "$agent: missing description"
    [ -n "$(field "$agent" model)" ] || err "$agent: set a model (see docs/authoring-agents.md)"
  done
done

# No project leakage into the engineering hub's agents, rules, or skills.
if grep -rIl -i 'bradfordly-games' "$REPO/agents" "$REPO/rules" "$REPO/skills" >/dev/null 2>&1; then
  err "project-specific name found in agents/rules/skills: $(grep -rIl -i 'bradfordly-games' "$REPO/agents" "$REPO/rules" "$REPO/skills" | tr '\n' ' ')"
fi

# The guard hook's fixture tests.
bash "$REPO/tests/guard/run.sh" >/dev/null || err "tests/guard/run.sh failed; run it for details"

# Each plugin's bundled-script fixture tests, when it has them.
for tests in "$REPO"/plugins/*/tests/run.sh; do
  sh "$tests" >/dev/null || { err "$tests failed; run it for details"; }
done

if command -v claude >/dev/null 2>&1; then
  for root in "${roots[@]}"; do
    claude plugin validate "$root/.claude-plugin/plugin.json" --strict || fail=1
  done
  claude plugin validate "$REPO/.claude-plugin/marketplace.json" --strict || fail=1
else
  echo "claude CLI not found; skipped plugin manifest validation" >&2
fi

[ "$fail" -eq 0 ] && echo "ok"
exit "$fail"
