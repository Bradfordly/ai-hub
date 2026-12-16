#!/usr/bin/env bash
# PreToolUse guard for Claude Code's Bash and PowerShell tools.
#
#   deny: force pushes (--force, -f, --force-with-lease, +refspec, --mirror),
#         recursive deletes whose target is outside the workspace or /tmp.
#   ask:  pushes to the default branch, gh pr merge, cdk deploy/destroy,
#         terraform apply/destroy, and AWS delete, terminate, or remove calls.
#
# Reads the hook JSON on stdin and prints a permissionDecision, or nothing to
# let the call through. Portable bash (Git Bash, macOS bash 3.2, Linux) with no
# jq. It matches text, so a pattern inside a quoted string also counts.
set -u
shopt -s nocasematch

input="$(tr -d '\r\n')"

# Print the unescaped value of top-level-or-nested string field $1 (last match).
json_field() {
  printf '%s' "$input" |
    sed -nE 's/.*"'"$1"'"[[:space:]]*:[[:space:]]*"(([^"\\]|\\.)*)".*/\1/p' |
    sed -e 's/\\n/;/g' -e 's/\\t/ /g' -e 's/\\"/"/g' -e 's/\\\\/\\/g'
}

cmd="$(json_field command)"
[ -n "$cmd" ] || exit 0
cwd="$(json_field cwd)"

# Lowercase, forward slashes, and C:/x -> /c/x, so Windows and POSIX paths compare.
norm() {
  printf '%s' "$1" | tr '\\' '/' | tr '[:upper:]' '[:lower:]' |
    sed -E 's#^([a-z]):/#/\1/#; s#/+$##'
}
roots=()
for r in "$cwd" "${CLAUDE_PROJECT_DIR:-}"; do
  [ -n "$r" ] && roots+=("$(norm "$r")")
done

default_branches=" main master "
if [ -n "$cwd" ]; then
  head="$(git -C "$cwd" symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>/dev/null)"
  [ -n "$head" ] && default_branches="$default_branches${head#origin/} "
  current="$(git -C "$cwd" branch --show-current 2>/dev/null)"
fi
current="${current:-}"

decision="" reason=""
flag() { # $1 = deny|ask, $2 = reason; deny outranks ask.
  if [ "$1" = deny ] || [ -z "$decision" ]; then
    [ "$decision" = deny ] && return
    decision="$1" reason="$2"
  fi
}

is_default() { case "$default_branches" in *" $1 "*) return 0 ;; esac; return 1; }

# Is path $1 outside every workspace root and /tmp?
outside() {
  local p
  p="$(printf '%s' "$1" | tr -d "\"'")"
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

check_push() { # tokens after "push"
  local t skip="" positional=() dest
  for t in "$@"; do
    if [ -n "$skip" ]; then skip=""; continue; fi
    case "$t" in
      --force | --force-with-lease* | --force-if-includes | --mirror)
        flag deny "force push ($t)"; return ;;
      -o | --push-option | --repo | --receive-pack | --exec) skip=1 ;;
      --*) ;;
      -*f*) [[ "$t" =~ ^-[a-z0-9]+$ ]] && { flag deny "force push ($t)"; return; } ;;
      -*) ;;
      +*) flag deny "force push ($t)"; return ;;
      *) positional+=("$t") ;;
    esac
  done
  if [ "${#positional[@]}" -le 1 ]; then
    [ -n "$current" ] && is_default "$current" && flag ask "push to default branch $current"
    return
  fi
  for t in "${positional[@]:1}"; do
    dest="${t##*:}"
    dest="${dest#refs/heads/}"
    [ "$dest" = HEAD ] && dest="$current"
    [ -n "$dest" ] && is_default "$dest" && flag ask "push to default branch $dest"
  done
}

check_rm() { # $1 = command word, rest = arguments
  local t recursive="" targets=()
  shift
  for t in "$@"; do
    # POSIX flag clusters (-rf, -Rfv) or a PowerShell prefix of -Recurse (-r, -rec).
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
    outside "$t" && { flag deny "recursive delete outside the workspace ($t)"; return; }
  done
}

check_segment() {
  local seg="$1" words=() i j w
  [[ "$seg" =~ (^|[[:space:]])gh[[:space:]]+pr[[:space:]]+merge ]] && flag ask "gh pr merge"
  [[ "$seg" =~ (^|[[:space:]])cdk[[:space:]]+(deploy|destroy) ]] && flag ask "cdk ${BASH_REMATCH[2]}"
  [[ "$seg" =~ (^|[[:space:]])(terraform|tofu)[[:space:]]+(apply|destroy) ]] && flag ask "${BASH_REMATCH[2]} ${BASH_REMATCH[3]}"
  if [[ "$seg" =~ (^|[[:space:]])aws[[:space:]] ]]; then
    [[ "$seg" =~ [[:space:]](delete|terminate|remove|deregister)-[a-z-]+ ]] && flag ask "aws ${BASH_REMATCH[0]# }"
    [[ "$seg" =~ [[:space:]]s3[[:space:]]+(rm|rb)([[:space:]]|$) ]] && flag ask "aws s3 ${BASH_REMATCH[1]}"
    return 0
  fi
  read -r -a words <<<"$seg"
  for ((i = 0; i < ${#words[@]}; i++)); do
    w="${words[i]}"
    case "$w" in
      git)
        j=$((i + 1))
        while [ "$j" -lt "${#words[@]}" ] && [[ "${words[j]}" == -* ]]; do
          case "${words[j]}" in -C | -c) j=$((j + 2)) ;; *) j=$((j + 1)) ;; esac
        done
        [ "${words[j]:-}" = push ] && check_push "${words[@]:j+1}"
        return 0 ;;
      rm | rmdir | rd | del | erase | ri | remove-item)
        check_rm "${words[@]:i}"
        return 0 ;;
    esac
  done
  return 0
}

while IFS= read -r seg; do
  check_segment "$seg"
done < <(printf '%s\n' "$cmd" | awk '{ gsub(/&&|\|\||;|\|/, "\n"); print }')

[ -n "$decision" ] || exit 0
printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"%s","permissionDecisionReason":"ai-hub guard: %s. See .claude/hooks/guard.sh."}}\n' \
  "$decision" "$(printf '%s' "$reason" | tr -d '"\\')"
