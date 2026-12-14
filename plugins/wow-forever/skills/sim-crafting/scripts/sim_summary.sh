#!/bin/sh
# Rank wowsimcli results: read each `wowsimcli sim --outfile` JSON and print a Markdown table.
#
# Usage: sim_summary.sh baseline.out.json variant.out.json ...
# The first file is the baseline. A setup's label is its file name without `.out.json`.
# DPS is raidMetrics.dps.avg; SE is the standard error of that mean, stdev / sqrt(iterations).
# A difference is "yes" in the `Real?` column when it exceeds 2 combined SEs (about 95%).
# Exits 1 when a file holds a sim error or no DPS. Plain POSIX sh and awk: Git Bash, Linux, macOS.

LC_ALL=C
export LC_ALL
[ "$#" -ge 1 ] || { echo "usage: sim_summary.sh baseline.out.json [variant.out.json ...]" >&2; exit 2; }

# Print "avg stdev n" for one result file, from the raid's own dps block (raidMetrics.dps).
# protojson spaces its output at random and omits zero fields, so strip whitespace, take the
# block up to the first "hps" or "parties" key, and read each key's first value in it.
read_dps() {
  tr -d ' \t\r\n' < "$1" | awk -v file="$1" '
    { s = s $0 }
    END {
      e = index(s, "\"error\":{")
      if (e > 0) { print "error: " file ": " substr(s, e, 200) > "/dev/stderr"; exit 1 }
      i = index(s, "\"raidMetrics\":{\"dps\":{")
      if (i == 0) { print "error: " file ": no raidMetrics.dps" > "/dev/stderr"; exit 1 }
      b = substr(s, i + 22)
      cut = length(b) + 1
      h = index(b, "\"hps\":"); if (h > 0 && h < cut) cut = h
      p = index(b, "\"parties\":"); if (p > 0 && p < cut) cut = p
      b = substr(b, 1, cut - 1)
      avg = val(b, "avg")
      if (avg == "") { print "error: " file ": no dps.avg" > "/dev/stderr"; exit 1 }
      sd = val(b, "stdev"); n = val(b, "n")
      print avg, (sd == "" ? 0 : sd), (n == "" ? 1 : n)
    }
    function val(b, key,   k, rest) {
      k = index(b, "\"" key "\":")
      if (k == 0) return ""
      rest = substr(b, k + length(key) + 3)
      if (match(rest, /^-?[0-9.eE+]+/) == 0) return ""
      return substr(rest, 1, RLENGTH)
    }'
}

rows=""
for f in "$@"; do
  label=$(basename "$f"); label=${label%.out.json}; label=${label%.json}
  vals=$(read_dps "$f") || exit 1
  rows="${rows}${label} ${vals}
"
done

printf '%s' "$rows" | awk '
  NR == 1 { base_avg = $2; base_se = ($4 > 0 ? $3 / sqrt($4) : 0) }
  { label[NR] = $1; avg[NR] = $2; sd[NR] = $3; n[NR] = $4; se[NR] = ($4 > 0 ? $3 / sqrt($4) : 0); count = NR }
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
