#!/bin/sh
# Rank wowsimcli results: read each `wowsimcli sim --outfile` JSON and print a Markdown table.
#
# Usage: sim_summary.sh baseline.out.json [variant.out.json ...]
# The first file is the baseline. A setup's label is its file name without `.out.json`, with
# any character outside A-Z a-z 0-9 . _ - replaced by `_`.
# DPS is raidMetrics.dps.avg; SE is the standard error of that mean, stdev / sqrt(iterations).
# A difference is "yes" in the `Real?` column when it exceeds 2 combined SEs (about 95%).
# Exits 1 when a file is missing, holds a sim error, lacks avg, stdev or n, or is older than
# the `<name>.siml` beside it (a stale result). Plain POSIX sh and awk: Git Bash, Linux, macOS.

LC_ALL=C
export LC_ALL
[ "$#" -ge 1 ] || { echo "usage: sim_summary.sh baseline.out.json [variant.out.json ...]" >&2; exit 2; }

# Print "avg<TAB>stdev<TAB>n" for one result file, from the raid's own dps block (raidMetrics.dps).
# protojson spaces its output at random and may quote 64-bit numbers, so strip whitespace, take
# the block up to the first "hps" or "parties" key, and read each key's first value in it.
read_dps() {
  tr -d ' \t\r\n' < "$1" | awk -v file="$1" '
    function fail(msg) { print "error: " file ": " msg > "/dev/stderr"; bad = 1; exit 1 }
    function val(b, key,   k, rest) {
      k = index(b, "\"" key "\":")
      if (k == 0) return ""
      rest = substr(b, k + length(key) + 3)
      if (substr(rest, 1, 1) == "\"") rest = substr(rest, 2)
      if (match(rest, /^-?[0-9]+(\.[0-9]+)?([eE][-+]?[0-9]+)?/) == 0) return ""
      return substr(rest, 1, RLENGTH)
    }
    { s = s $0 }
    END {
      if (bad) exit 1
      if (index(s, "\"error\":{") > 0) {
        m = s; sub(/.*"error":\{("message":)?"?/, "", m); sub(/".*/, "", m)
        gsub(/[^A-Za-z0-9.,:;_()\/-]/, " ", m)
        fail("the sim reported an error: " substr(m, 1, 120))
      }
      i = index(s, "\"raidMetrics\":{\"dps\":{")
      if (i == 0) fail("no raidMetrics.dps")
      b = substr(s, i + 22)
      cut = length(b) + 1
      h = index(b, "\"hps\":"); if (h > 0 && h < cut) cut = h
      p = index(b, "\"parties\":"); if (p > 0 && p < cut) cut = p
      b = substr(b, 1, cut - 1)
      avg = val(b, "avg"); sd = val(b, "stdev"); n = val(b, "n")
      if (avg == "") fail("no numeric dps.avg")
      if (sd == "") fail("no numeric dps.stdev (a one-iteration run has none; run more iterations)")
      if (n == "" || n + 0 < 2) fail("no iteration count of 2 or more (dps.aggregatorData.n)")
      printf "%s\t%s\t%s\n", avg, sd, n
    }'
}

tab=$(printf '\t')
rows=""
for f in "$@"; do
  [ -f "$f" ] && [ -r "$f" ] || { echo "error: $f: no readable file" >&2; exit 1; }
  setup="${f%.out.json}.siml"
  if [ "$setup" != "$f" ] && [ -f "$setup" ] && [ "$setup" -nt "$f" ]; then
    echo "error: $f is older than $setup: rerun that setup" >&2; exit 1
  fi
  label=$(basename "$f"); label=${label%.out.json}; label=${label%.json}
  label=$(printf '%s' "$label" | tr -c 'A-Za-z0-9._-' '_')
  vals=$(read_dps "$f") || exit 1
  rows="${rows}${label}${tab}${vals}
"
done

printf '%s' "$rows" | awk -F '\t' '
  NR == 1 { base_avg = $2; base_se = $3 / sqrt($4) }
  { label[NR] = $1; avg[NR] = $2; sd[NR] = $3; n[NR] = $4; se[NR] = $3 / sqrt($4); count = NR }
  END {
    # Rank by DPS, highest first (insertion sort; the lists are short).
    for (i = 1; i <= count; i++) order[i] = i
    for (i = 2; i <= count; i++) {
      j = i; while (j > 1 && avg[order[j]] > avg[order[j - 1]]) { t = order[j]; order[j] = order[j - 1]; order[j - 1] = t; j-- }
    }
    print "| Rank | Setup | DPS | ± SE | Stdev | Iterations | vs baseline | Real? |"
    print "|---|---|---|---|---|---|---|---|"
    for (r = 1; r <= count; r++) {
      k = order[r]
      if (k == 1) { delta = "baseline"; real = "-" }
      else {
        d = avg[k] - base_avg; pct = (base_avg != 0 ? 100 * d / base_avg : 0)
        delta = sprintf("%+.1f (%+.2f%%)", d, pct)
        real = (d * d > 4 * (se[k] * se[k] + base_se * base_se)) ? "yes" : "no"
      }
      printf "| %d | %s | %.1f | %.1f | %.1f | %d | %s | %s |\n", r, label[k], avg[k], se[k], sd[k], n[k], delta, real
    }
  }'
