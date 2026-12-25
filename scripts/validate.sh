#!/usr/bin/env bash
# Lint the hub: skill and agent frontmatter, then the Claude Code plugin manifests.
# Covers each plugin under plugins/, whether or not the marketplace lists it.
# Exits non-zero on the first category of failure. Run before every commit.
set -euo pipefail
shopt -s nullglob

REPO="$(cd "$(dirname "$0")/.." && pwd)"
fail=0
err() { echo "error: $*" >&2; fail=1; }

# Print the value of frontmatter field $2 in file $1 (first match only).
field() { sed -n '/^---$/,/^---$/{s/^'"$2"': *//p;}' "$1" | head -n1; }

# Print each entry of agent $1's skills: list.
preloads() { sed -n '/^---$/,/^---$/p' "$1" | sed -n '/^skills:/,/^[^ ]/s/^  *- *//p'; }

# An installed copy of plugin $1 (the newest), or nothing. Its skills are <root>/skills/**/<name>/SKILL.md.
installed() { find "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins/cache" -mindepth 3 -maxdepth 3 -path "*/$1/*" -type d 2>/dev/null | sort -V | tail -n1; }

# Check preload $3 of agent $2 in plugin $1. A bare name is the plugin's own skill; anything else
# must be written <plugin>:<skill>, because a bare name can load a Claude Code skill of the same
# name instead. A skill with disable-model-invocation can't be preloaded at all.
check_preload() {
  local root="$1" agent="$2" skill="$3" plugin upstream file
  case "$skill" in
    *:*)
      plugin="${skill%%:*}"
      grep -q "\"name\": *\"$plugin\"" <(sed -n '/"dependencies"/,/]/p' "$root/.claude-plugin/plugin.json") ||
        err "$agent: preloads $skill, but plugin.json doesn't depend on $plugin"
      upstream="$(installed "$plugin")"
      [ -n "$upstream" ] || { echo "$plugin isn't installed; skipped checking $skill" >&2; return 0; }
      file="$(find "$upstream/skills" -path "*/${skill#*:}/SKILL.md" 2>/dev/null | head -n1)"
      [ -n "$file" ] || { err "$agent: $plugin has no skill ${skill#*:}"; return 0; } ;;
    *)
      for file in "$root/rules/$skill/SKILL.md" "$root/skills/$skill/SKILL.md"; do [ -f "$file" ] && break; done
      [ -f "$file" ] || { err "$agent: this plugin has no skill $skill; write another plugin's as <plugin>:<skill>"; return 0; } ;;
  esac
  [ "$(field "$file" disable-model-invocation)" != true ] || err "$agent: $skill sets disable-model-invocation, so it can't be preloaded"
}

roots=()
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
    while IFS= read -r skill; do
      [ -z "$skill" ] || check_preload "$root" "${agent#"$REPO"/}" "$skill"
    done <<< "$(preloads "$agent")"
  done
done

# No project leakage into the factory's agents, rules, or skills.
factory="$REPO/plugins/factory"
leaks="$(grep -rIl -i 'bradfordly-games' "$factory/agents" "$factory/rules" "$factory/skills" | tr '\n' ' ' || true)"
[ -z "$leaks" ] || err "project-specific name found in agents/rules/skills: $leaks"

# The guard hook's fixture tests.
bash "$REPO/tests/guard/run.sh" >/dev/null || err "tests/guard/run.sh failed; run it for details"

# Each plugin's bundled-script fixture tests, when it has them.
for tests in "$REPO"/plugins/*/tests/run.sh; do
  sh "$tests" >/dev/null || { err "$tests failed; run it for details"; }
done

# Plugins track commits: Claude Code versions each install by its commit SHA when no manifest sets one.
# So no manifest sets a version, and strict validation lets its missing-version warning through.
manifests=("$REPO/.claude-plugin/marketplace.json")
for root in "${roots[@]}"; do manifests+=("$root/.claude-plugin/plugin.json"); done
for manifest in "${manifests[@]}"; do
  if grep -q '"version"' "$manifest"; then
    err "$manifest: remove \"version\" so updates track commits; a version pins every install until someone bumps it"
  fi
done

# Strict validation of manifest $1 that passes when its only warnings are the missing version.
# Any error, any other warning, or output this can't read fails, and prints the report.
validate_manifest() {
  local out warnings versions
  out="$(claude plugin validate "$1" --strict 2>&1)" && return 0
  warnings="$(printf '%s\n' "$out" | sed -n 's/.*Found \([0-9][0-9]*\) warnings\{0,1\}:.*/\1/p' | awk '{n += $1} END {print n + 0}')"
  versions="$(printf '%s\n' "$out" | grep -c 'version: No version specified' || true)"
  if [ "$versions" -gt 0 ] && [ "$warnings" -eq "$versions" ] &&
    ! printf '%s\n' "$out" | grep -q 'Found [0-9][0-9]* errors\{0,1\}:'; then
    return 0
  fi
  printf '%s\n' "$out" >&2
  return 1
}

if command -v claude >/dev/null 2>&1; then
  for manifest in "${manifests[@]}"; do
    validate_manifest "$manifest" || fail=1
  done
else
  echo "claude CLI not found; skipped plugin manifest validation" >&2
fi

[ "$fail" -eq 0 ] && echo "ok"
exit "$fail"
