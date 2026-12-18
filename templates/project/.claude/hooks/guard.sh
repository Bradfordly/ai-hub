#!/usr/bin/env bash
# PreToolUse guard for Claude Code's Bash and PowerShell tools. It denies:
#
#   - force pushes (--force, -f, --force-with-lease, +refspec, --mirror);
#   - recursive deletes whose target is outside the workspace or /tmp;
#   - pushes to the default branch, gh pr merge, cdk deploy/destroy,
#     terraform apply/destroy, and AWS delete, terminate, or remove calls.
#
# Everything is deny, not ask: under full-access permission modes (Orca's chat
# default) a hook's "ask" runs the command without prompting. Each reason names
# what to do instead, so the agent can route the work.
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

reason=""
deny() { [ -n "$reason" ] || reason="$1"; } # the first reason wins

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
        deny "force push ($t)"; return ;;
      -o | --push-option | --repo | --receive-pack | --exec) skip=1 ;;
      --*) ;;
      -*f*) [[ "$t" =~ ^-[a-z0-9]+$ ]] && { deny "force push ($t)"; return; } ;;
      -*) ;;
      +*) deny "force push ($t)"; return ;;
      *) positional+=("$t") ;;
    esac
  done
  if [ "${#positional[@]}" -le 1 ]; then
    [ -n "$current" ] && is_default "$current" && deny "push to default branch $current: push a branch and open a pull request instead"
    return
  fi
  for t in "${positional[@]:1}"; do
    dest="${t##*:}"
    dest="${dest#refs/heads/}"
    [ "$dest" = HEAD ] && dest="$current"
    [ -n "$dest" ] && is_default "$dest" && deny "push to default branch $dest: push a branch and open a pull request instead"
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
    outside "$t" && { deny "recursive delete outside the workspace ($t)"; return; }
  done
}

check_segment() {
  local seg="$1" words=() i j w
  [[ "$seg" =~ (^|[[:space:]])gh[[:space:]]+pr[[:space:]]+merge ]] && deny "gh pr merge: the owner merges on GitHub, or the factory merges through its own merge command"
  [[ "$seg" =~ (^|[[:space:]])cdk[[:space:]]+(deploy|destroy) ]] && deny "cdk ${BASH_REMATCH[2]}: the owner runs deploys"
  [[ "$seg" =~ (^|[[:space:]])(terraform|tofu)[[:space:]]+(apply|destroy) ]] && deny "${BASH_REMATCH[2]} ${BASH_REMATCH[3]}: the owner runs deploys"
  if [[ "$seg" =~ (^|[[:space:]])aws[[:space:]] ]]; then
    [[ "$seg" =~ [[:space:]](delete|terminate|remove|deregister)-[a-z-]+ ]] && deny "aws ${BASH_REMATCH[0]# }: the owner runs destructive cloud calls"
    [[ "$seg" =~ [[:space:]]s3[[:space:]]+(rm|rb)([[:space:]]|$) ]] && deny "aws s3 ${BASH_REMATCH[1]}: the owner runs destructive cloud calls"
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

[ -n "$reason" ] || exit 0
printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"ai-hub guard: %s. If this only matched text inside a message or heredoc, write that text to a file and pass it by path (git commit -F, gh --body-file). See .claude/hooks/guard.sh."}}\n' \
  "$(printf '%s' "$reason" | tr -d '"\\')"
