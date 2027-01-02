#!/usr/bin/env bash
# Antigravity PreToolUse guard for the factory plugin (MIT).
#
# Blocks irreversible or bypass commands on run_command:
#   - force pushes (--force, -f, --force-with-lease, +refspec, --mirror), including
#     `git --work-tree <dir> push --force`;
#   - recursive deletes targeting paths outside the workspace or /tmp;
#   - pushes to the default branch, direct `gh pr merge`, `cdk deploy/destroy`,
#     `terraform/tofu apply/destroy`, and destructive AWS delete/terminate/rm calls;
#   - shell wrappers (`bash -c "..."`, `sh -c "..."`, `$(...)`, backticks) containing
#     any of the above blocked operations.
#
# Reads Antigravity camelCase PreToolUse JSON on stdin and prints strict protojson
# (`{"decision":"deny","reason":"..."}` or `{}`) on stdout. Portable bash 3.2+, no jq.
set -u
shopt -s nocasematch

input="$(tr -d '\r\n')"

json_field() {
  printf '%s' "$input" |
    sed -nE 's/.*"'"$1"'"[[:space:]]*:[[:space:]]*"(([^"\\]|\\.)*)".*/\1/p' |
    sed -e 's/\\n/;/g' -e 's/\\t/ /g' -e 's/\\"/"/g' -e 's/\\\\/\\/g'
}

cmd="$(json_field CommandLine)"
if [ -z "$cmd" ]; then
  printf '{}\n'
  exit 0
fi
cwd="$(json_field cwd)"

norm() {
  printf '%s' "$1" | tr '\\' '/' | tr '[:upper:]' '[:lower:]' |
    sed -E 's#^([a-z]):/#/\1/#; s#/+$##'
}

roots=()
if [ -n "$cwd" ]; then
  roots+=("$(norm "$cwd")")
fi
ws_block="$(printf '%s' "$input" | sed -nE 's/.*"workspacePaths"[[:space:]]*:[[:space:]]*\[([^]]*)\].*/\1/p')"
if [ -n "$ws_block" ]; then
  while IFS= read -r wp; do
    [ -n "$wp" ] && roots+=("$(norm "$wp")")
  done < <(printf '%s' "$ws_block" | grep -oE '"([^"\\]|\\.)*"' | sed -e 's/^"//; s/"$//; s/\\\\/\\/g')
fi

default_branches=" main master "
current=""
if [ -n "$cwd" ] && [ -d "$cwd" ]; then
  head="$(git -C "$cwd" symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>/dev/null || true)"
  [ -n "$head" ] && default_branches="$default_branches${head#origin/} "
  current="$(git -C "$cwd" branch --show-current 2>/dev/null || true)"
fi

reason=""
deny() { [ -n "$reason" ] || reason="$1"; }
is_default() { case "$default_branches" in *" $1 "*) return 0 ;; esac; return 1; }

outside() {
  local p
  p="$(printf '%s' "$1" | tr -d "\"'")"
  [ -z "$p" ] && return 1
  case "$p" in
    *..*) return 0 ;;
    "~"* | '$HOME'* | '${HOME}'* | '$env:'* | '%'*) return 0 ;;
  esac
  case "$p" in
    /* | [A-Za-z]:[/\\]* | \\*) ;;
    *) return 1 ;;
  esac
  p="$(norm "$p")"
  case "$p" in /tmp | /tmp/*) return 1 ;; esac
  local r
  for r in ${roots[@]+"${roots[@]}"}; do
    case "$p" in "$r" | "$r"/*) return 1 ;; esac
  done
  return 0
}

check_push() {
  local t skip="" positional=() dest
  for t in "$@"; do
    if [ -n "$skip" ]; then skip=""; continue; fi
    case "$t" in
      --force | --force-with-lease* | --force-if-includes | --mirror)
        deny "force push ($t): fix forward with a new commit"; return ;;
      -o | --push-option | --repo | --receive-pack | --exec) skip=1 ;;
      --*) ;;
      -*f*) [[ "$t" =~ ^-[a-z0-9]+$ ]] && { deny "force push ($t): fix forward with a new commit"; return; } ;;
      -*) ;;
      +*) deny "force push ($t): fix forward with a new commit"; return ;;
      *) positional+=("$t") ;;
    esac
  done
  if [ "${#positional[@]}" -le 1 ]; then
    [ -n "$current" ] && is_default "$current" && deny "push to default branch $current: push a feature branch and open a pull request instead"
    return
  fi
  for t in "${positional[@]:1}"; do
    dest="${t##*:}"
    dest="${dest#refs/heads/}"
    [ "$dest" = HEAD ] && dest="$current"
    [ -n "$dest" ] && is_default "$dest" && deny "push to default branch $dest: push a feature branch and open a pull request instead"
  done
}

check_rm() {
  local t recursive="" targets=()
  shift
  for t in "$@"; do
    if [[ "$t" =~ ^--recursive$|^/s$|^-r(e(c(u(r(se?)?)?)?)?)?$|^-[fivd]*r[fivdr]*$ ]]; then
      recursive=1
      continue
    fi
    case "$t" in
      -* | /q) ;;
      *) targets+=("$t") ;;
    esac
  done
  [ -n "$recursive" ] || return
  for t in ${targets[@]+"${targets[@]}"}; do
    outside "$t" && { deny "recursive delete outside the workspace ($t)"; return; }
  done
}

check_segment() {
  local seg="$1" words=() i j w
  [[ "$seg" =~ (^|[[:space:]\(\`\"\'])gh[[:space:]]+pr[[:space:]]+merge ]] &&
    deny "direct gh pr merge: merge through the factory CLI (factory merge) or let the owner merge on GitHub"
  [[ "$seg" =~ (^|[[:space:]\(\`\"\'])cdk[[:space:]]+(deploy|destroy) ]] &&
    deny "cdk ${BASH_REMATCH[2]}: the owner runs deploys"
  [[ "$seg" =~ (^|[[:space:]\(\`\"\'])(terraform|tofu)[[:space:]]+(apply|destroy) ]] &&
    deny "${BASH_REMATCH[2]} ${BASH_REMATCH[3]}: the owner runs deploys"
  if [[ "$seg" =~ (^|[[:space:]\(\`\"\'])aws[[:space:]] ]]; then
    [[ "$seg" =~ [[:space:]](delete|terminate|remove|deregister)-[a-z-]+ ]] &&
      deny "aws ${BASH_REMATCH[0]# }: the owner runs destructive cloud calls"
    [[ "$seg" =~ [[:space:]]s3[[:space:]]+(rm|rb)([[:space:]\)\`\"\']|$) ]] &&
      deny "aws s3 ${BASH_REMATCH[1]}: the owner runs destructive cloud calls"
    return 0
  fi
  # Unwrap subshell/quoted command invocations (e.g. bash -c "...", $(...), `...`)
  local unwrapped
  unwrapped="$(printf '%s' "$seg" | sed -E 's/\$\(/ /g; s/[`"]/ /g; s/\)/ /g')"
  read -r -a words <<<"$unwrapped"
  for ((i = 0; i < ${#words[@]}; i++)); do
    w="${words[i]}"
    case "$w" in
      git)
        j=$((i + 1))
        while [ "$j" -lt "${#words[@]}" ] && [[ "${words[j]}" == -* ]]; do
          case "${words[j]}" in
            -C | -c | --git-dir | --work-tree | --namespace) j=$((j + 2)) ;;
            *) j=$((j + 1)) ;;
          esac
        done
        [ "${words[j]:-}" = push ] && check_push "${words[@]:j+1}"
        ;;
      rm | rmdir | rd | del | erase | ri | remove-item)
        check_rm "${words[@]:i}"
        ;;
    esac
  done
  return 0
}

# Normalize escaped backslash-semicolon line continuations before splitting segments.
clean_cmd="$(printf '%s\n' "$cmd" | sed -E 's/\\;/ /g')"
while IFS= read -r seg; do
  check_segment "$seg"
done < <(printf '%s\n' "$clean_cmd" | awk '{ gsub(/&&|\|\||;|\|/, "\n"); print }')

if [ -z "$reason" ]; then
  printf '{}\n'
  exit 0
fi

safe_reason="$(printf '%s' "$reason" | tr -d '"\\')"
printf '{"decision":"deny","reason":"factory guard: %s. If this matched text inside a commit or PR body, write the text to a file and pass it via -F or --body-file."}\n' "$safe_reason"
