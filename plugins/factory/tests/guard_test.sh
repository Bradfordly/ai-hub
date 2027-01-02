#!/usr/bin/env bash
# Fixture tests for plugins/factory/hooks/guard.sh (Antigravity PreToolUse JSON).
set -euo pipefail

PLUGIN="$(cd "$(dirname "$0")/.." && pwd)"
GUARD="$PLUGIN/hooks/guard.sh"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

for b in main feature; do
  git init -q -b "$b" "$tmp/$b"
done

fails=0
json_escape() { printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'; }

check() {
  local expect="$1" ws="$2" cmd="$3" out got dir
  case "$ws" in main | feature) dir="$tmp/$ws" ;; *) dir="$ws" ;; esac
  out="$(printf '{"hookEventName":"PreToolUse","cwd":"%s","workspacePaths":["%s"],"toolName":"run_command","toolInput":{"CommandLine":"%s"}}' \
    "$(json_escape "$dir")" "$(json_escape "$dir")" "$(json_escape "$cmd")" | bash "$GUARD")"
  got="$(printf '%s' "$out" | sed -nE 's/.*"decision":"([a-z]+)".*/\1/p')"
  got="${got:-allow}"
  if [ "$got" != "$expect" ]; then
    echo "FAIL [$ws] expected $expect, got $got: $cmd" >&2
    fails=$((fails + 1))
  fi
}

# Force pushes (direct, chained, work-tree flag, and subshell wrappers).
check deny feature 'git push --force origin feature'
check deny feature 'git push -f'
check deny feature 'git push -uf origin feature'
check deny feature 'git push --force-with-lease origin feature'
check deny feature 'git push origin +feature'
check deny feature 'git push --mirror origin'
check deny feature 'npm test && git push --force'
check deny feature 'git -C sub push --force'
check deny feature 'git --work-tree /tmp/wt push --force'
check deny feature 'bash -c "git push --force origin feature"'

# Pushes to default branch.
check deny feature 'git push origin main'
check deny feature 'git push origin HEAD:master'
check deny feature 'git push origin --delete main'
check deny main 'git push'
check deny main 'git push origin HEAD'
check allow feature 'git push'
check allow feature 'git push -u origin feature'
check allow feature 'git push origin feature:feature-2'
check allow feature 'git push --push-option ci.skip origin feature'

# Recursive deletes.
check deny feature 'rm -rf /'
check deny feature 'rm -rf ~/projects'
check deny feature 'rm -rf $HOME/x'
check deny feature 'rm -rf ../other-repo'
check deny feature 'rm -Rf /etc/thing'
check deny feature 'rm -r -f C:\Users\someone'
check deny feature 'Remove-Item -Recurse -Force C:\Windows\Temp\x'
check deny feature 'Remove-Item C:/dev/other -Recurse'
check deny feature 'rd /s /q D:\data'
check allow feature 'rm -rf ./build node_modules'
check allow feature "rm -rf $tmp/feature/dist"
check allow feature 'rm -rf /tmp/scratch'
check allow feature 'rm -f /etc/hosts.bak'
check allow feature 'Remove-Item -Force C:\Windows\x.txt'
check allow feature 'Remove-Item -Recurse .\out'
check allow 'C:\work\proj' 'rm -rf C:/work/proj/dist'
check allow 'C:\work\proj' 'rm -rf /c/work/proj/dist'
check allow 'C:\work\proj' 'Remove-Item -Recurse C:\Work\Proj\out'
check deny 'C:\work\proj' 'rm -rf C:\work\other'
check deny 'C:\work\proj' 'rm -rf C:\work\project-2'

# Merges, deploys, destructive cloud calls, and subshell bypasses.
check deny feature 'gh pr merge 12 --squash'
check deny feature '$(gh pr merge 12)'
check deny feature 'sh -c "gh pr merge 12 --squash"'
check deny feature 'npx cdk deploy --all'
check deny feature 'cdk destroy MyStack'
check deny feature 'terraform apply -auto-approve'
check deny feature 'tofu destroy'
check deny feature 'aws ec2 terminate-instances --instance-ids i-1'
check deny feature 'aws cloudformation delete-stack --stack-name s'
check deny feature 'aws s3 rm s3://bucket/key --recursive'
check deny feature 'aws s3 rb s3://bucket'
check allow feature 'aws s3 ls'
check allow feature 'aws ec2 describe-instances'
check allow feature 'cdk synth'
check allow feature 'terraform plan'
check allow feature 'gh pr view 12'
check allow feature 'git status && npm test'
check allow feature 'echo "done"'

[ "$fails" -eq 0 ] || { echo "$fails guard test(s) failed" >&2; exit 1; }
echo "guard tests ok"
