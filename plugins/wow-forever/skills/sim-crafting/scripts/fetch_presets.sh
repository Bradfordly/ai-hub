#!/bin/sh
# Mirror one spec's WoWSims Forever presets at a release tag, for the sim-crafting skill.
#
# Usage: fetch_presets.sh <tag> <class>/<spec> <dest-dir>
#   e.g. fetch_presets.sh v1.0.52 warlock/dps sims/presets
# Writes <dest-dir>/<tag>/ui/specs/<class>/<spec>/... and prints each file it wrote.
# Accepts only a tag like v1.2.3, a lower-case <class>/<spec>, and repository paths under that
# spec's folder ending in .json or .siml. Every download must look like JSON or SIML.
# Exits non-zero, writing nothing more, on any failure. Plain POSIX sh with curl.

set -eu
LC_ALL=C
export LC_ALL

[ "$#" -eq 3 ] || { echo "usage: fetch_presets.sh <tag> <class>/<spec> <dest-dir>" >&2; exit 2; }
tag=$1 spec=$2 dest=$3
printf '%s' "$tag" | grep -Eqx 'v[0-9]+(\.[0-9]+)*' || { echo "error: tag must look like v1.0.52: $tag" >&2; exit 2; }
printf '%s' "$spec" | grep -Eqx '[a-z_]+/[a-z_]+' || { echo "error: spec must look like warlock/dps: $spec" >&2; exit 2; }

fetch() { curl --fail --silent --show-error --location --proto '=https' --connect-timeout 10 --max-time 60 --retry 3 "$@"; }

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT INT TERM

fetch "https://api.github.com/repos/wowsims/forever/git/trees/$tag?recursive=1" -o "$work/tree.json"
tr -d ' \t\r\n' < "$work/tree.json" > "$work/tree.flat"
grep -q '"truncated":false' "$work/tree.flat" || { echo "error: the tree for $tag is truncated or unreadable" >&2; exit 1; }

prefix="ui/specs/$spec/"
grep -o "\"path\":\"ui/specs/$spec/[^\"]*\"" "$work/tree.flat" | sed 's/^"path":"//; s/"$//' \
  | grep -E "^ui/specs/$spec/[A-Za-z0-9_][A-Za-z0-9_./-]*\.(json|siml)$" | grep -v '\.\.' > "$work/paths" || true
[ -s "$work/paths" ] || { echo "error: $tag has no presets under $prefix" >&2; exit 1; }

while IFS= read -r path; do
  out="$dest/$tag/$path"
  mkdir -p "$(dirname "$out")"
  fetch "https://raw.githubusercontent.com/wowsims/forever/$tag/$path" -o "$work/file"
  first=$(tr -d ' \t\r\n' < "$work/file" | cut -c1-6)
  case "$path:$first" in
    *.json:\{*|*.siml:siml1*|*.siml://*) ;;
    *) echo "error: $path is not JSON or SIML; nothing more written" >&2; exit 1 ;;
  esac
  mv "$work/file" "$out"
  echo "$out"
done < "$work/paths"
