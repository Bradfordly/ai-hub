#!/bin/sh
# Fixture tests for the wow-forever bundled scripts. scripts/validate.sh runs this.
# Plain POSIX sh: Git Bash, Linux, macOS. Exits 1 when any case fails.

LC_ALL=C
export LC_ALL
here=$(cd "$(dirname "$0")" && pwd)
macro_len="$here/../skills/macro-writer/scripts/macro_len.sh"
sim_summary="$here/../skills/sim-crafting/scripts/sim_summary.sh"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT INT TERM
failed=0

# check <name> <expected exit> <expected output fragment> <command...>
check() {
  name=$1 want_rc=$2 want_out=$3
  shift 3
  out=$("$@" 2>&1); rc=$?
  case "$out" in
    *"$want_out"*) found=1 ;;
    *) found=0 ;;
  esac
  if [ "$rc" -eq "$want_rc" ] && [ "$found" -eq 1 ]; then
    echo "ok   $name"
  else
    echo "FAIL $name: exit $rc (want $want_rc), output: $out" >&2
    failed=1
  fi
}

# Write N copies of the letter $2 (no final newline).
letters() { awk -v n="$1" -v c="$2" 'BEGIN { for (i = 0; i < n; i++) printf "%s", c }'; }

# --- macro_len.sh ---------------------------------------------------------------
letters 255 a > "$work/m255.macro"; printf '\n' >> "$work/m255.macro"
letters 256 a > "$work/m256.macro"
printf '#showtooltip\n/cast Corruption\n' > "$work/plain.macro"
printf '#showtooltip\r\n/cast Corruption\r\n' > "$work/crlf.macro"
printf '/s \303\251\303\251\n' > "$work/multibyte.macro"              # "/s éé": 5 letters, 7 bytes
letters 128 "$(printf '\303\251')" > "$work/bytes.macro"            # 128 letters, 256 bytes
printf '/cast A\n\n' > "$work/blank-line.macro"                     # a blank line counts as one
printf '#showtooltip\nEOF\necho PWNED > %s/pwned\n' "$work" > "$work/eof.macro"

check "macro: 255 letters is OK"          0 "255/255 letters, 255 bytes: OK"  sh "$macro_len" "$work/m255.macro"
check "macro: 256 letters is OVER"        1 "256/255 letters, 256 bytes: OVER" sh "$macro_len" "$work/m256.macro"
check "macro: CRLF counts like LF"        0 "29/255 letters, 29 bytes: OK"    sh "$macro_len" "$work/crlf.macro"
check "macro: LF baseline"                0 "29/255 letters, 29 bytes: OK"    sh "$macro_len" "$work/plain.macro"
check "macro: multibyte counts letters"   0 "5/255 letters, 7 bytes: OK"      sh "$macro_len" "$work/multibyte.macro"
check "macro: over 255 bytes is CHECK"    1 "128/255 letters, 256 bytes: CHECK" sh "$macro_len" "$work/bytes.macro"
check "macro: trailing blank line counts" 0 "8/255 letters"                   sh "$macro_len" "$work/blank-line.macro"
check "macro: missing file exits 2"       2 "no readable file"                sh "$macro_len" "$work/nope.macro"
check "macro: no arguments exits 2"       2 "usage"                           sh "$macro_len"
check "macro: EOF line stays data"        0 ": OK"                            sh "$macro_len" "$work/eof.macro"
if [ -e "$work/pwned" ]; then echo "FAIL macro: EOF line ran as shell" >&2; failed=1; fi

# --- sim_summary.sh ---------------------------------------------------------------
# result <file> <dps block body>: a minimal wowsimcli output with an hps block after it.
result() {
  printf '{"raidMetrics":{"dps":{%s},"hps":{"avg":36.0,"stdev":2.0,"aggregatorData":{"n":9}},"parties":[]}}\n' "$2" > "$1"
}
result "$work/baseline.out.json" '"avg": 1000.0, "stdev": 50.0, "max": 1200, "hist": {"1000": 5}, "aggregatorData": {"n": 10000}'
result "$work/better.out.json"   '"avg":1100.5,"stdev":50.0,"aggregatorData":{"n":"10000"}'
result "$work/tie.out.json"      '"avg":1000.4,"stdev":50.0,"aggregatorData":{"n":10000}'
result "$work/no-n.out.json"     '"avg":1000.0,"stdev":50.0'
result "$work/no-stdev.out.json" '"avg":1000.0,"aggregatorData":{"n":1}'
result "$work/my var.out.json"   '"avg":900.0,"stdev":50.0,"aggregatorData":{"n":10000}'
result "$work/tiny.out.json"     '"avg":1.5e-05,"stdev":2.5E-06,"aggregatorData":{"n":10000}'
printf '{"error":{"message":"failed to load: unknown name"}}\n' > "$work/error.out.json"

check "sim: baseline-only run"            0 "| 1 | baseline | 1000.0 | 0.5 | 50.0 | 10000 | baseline | - |" sh "$sim_summary" "$work/baseline.out.json"
check "sim: quoted n is read"             0 "| 1 | better | 1100.5 | 0.5 | 50.0 | 10000 | +100.5 (+10.05%) | yes |" sh "$sim_summary" "$work/baseline.out.json" "$work/better.out.json"
check "sim: small change is a tie"        0 "| tie | 1000.4 | 0.5 | 50.0 | 10000 | +0.4 (+0.04%) | no |" sh "$sim_summary" "$work/baseline.out.json" "$work/tie.out.json"
check "sim: label with a space"           0 "| 2 | my_var | 900.0 |"         sh "$sim_summary" "$work/baseline.out.json" "$work/my var.out.json"
check "sim: negative exponent (1.5e-05, not 1e)" 0 "| 2 | tiny | 0.0 | 0.0 | 0.0 | 10000 |" sh "$sim_summary" "$work/baseline.out.json" "$work/tiny.out.json"
check "sim: missing n is an error"        1 "no iteration count"            sh "$sim_summary" "$work/baseline.out.json" "$work/no-n.out.json"
check "sim: missing stdev is an error"    1 "no numeric dps.stdev"          sh "$sim_summary" "$work/no-stdev.out.json"
check "sim: error object is an error"     1 "the sim reported an error: failedtoload:unknownname" sh "$sim_summary" "$work/error.out.json"
check "sim: missing file is an error"     1 "no readable file"              sh "$sim_summary" "$work/nope.out.json"
printf 'siml 1\n' > "$work/stale.siml"; result "$work/stale.out.json" '"avg":1.0,"stdev":1.0,"aggregatorData":{"n":10}'
touch -t 200001010000 "$work/stale.out.json"
check "sim: stale result is an error"     1 "is older than"                 sh "$sim_summary" "$work/stale.out.json"

[ "$failed" -eq 0 ] && echo "all wow-forever script tests passed"
exit "$failed"
