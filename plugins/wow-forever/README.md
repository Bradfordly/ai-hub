# wow-forever

WoW: Forever strategy agents and skills, for any class and profession. It's an opt-in plugin in the ai-hub marketplace ([why it's separate](../../docs/adr/0004-domain-plugins-live-under-plugins.md)).

```bash
claude plugin install wow-forever --marketplace Bradfordly/ai-hub
```

## Agents

| Agent | Does | Model | Preloads |
|---|---|---|---|
| `data-fetcher` | Single-fact and list lookups, under 200 words, no advice | haiku | `forever-sources` |
| `theorycrafter` | Trade-off calls: specs, talents, BiS, race/class options, EULA questions | opus | `forever-sources`, `eula-boundaries` |
| `route-planner` | Leveling brackets and profession skill-up paths | sonnet | `forever-sources`, `forever-research` |
| `macro-smith` | Writes and debugs macros, length-checked by script | sonnet | `macro-writer`, `eula-boundaries` |
| `sim-smith` | Compares builds, gear, and consumables with wowsimcli; ranked DPS table with error | sonnet | `sim-crafting`, `forever-sources` |
| `ah-analyst` | Ranks crafts by AH profit (sell vs disenchant) from a price export | haiku | `ah-margin-calc` |

Subagents can't start other subagents. When `theorycrafter` needs many lookups, it returns them under **Open questions** so the main session can dispatch `data-fetcher`.

## Skills and rules

- `forever-research`: cited answers, plus leveling-route and profession-leveling modes.
- `macro-writer`: the 255-letter and one-GCD-per-press rules for the modern client, building blocks, a day-one set, and a bundled `scripts/macro_len.sh`.
- `sim-crafting`: the wowsimcli workflow (install, `WOWSIMCLI`, SIML setups in your `sims/` folder), with a bundled `scripts/sim_summary.sh`.
- `ah-margin-calc`: the profit workflow, with a bundled `scripts/ah_margin.py`.
- `forever-sources` (rule): which sources count, the Classic label, cheap searching, and the `Based on:` stamp.
- `eula-boundaries` (rule): what may and may not be automated.

## Player docs

The agents and skills read these files from the project root or the attached project knowledge. When one is missing, they ask, or, headless, list their assumptions under open questions.

Blank starters are in [`templates/`](templates/). Copy them into your own working folder or repo and fill them in there, so your character details stay out of this hub:

```bash
# From an installed plugin, fetch them from GitHub:
for f in character-sheet forever-changes macro-library; do
  curl -fsSL "https://raw.githubusercontent.com/Bradfordly/ai-hub/main/plugins/wow-forever/templates/$f.md" -o "$f.md"
done
# From a clone of this hub:
cp plugins/wow-forever/templates/*.md ~/path/to/your/wow-folder/
```

| File | Holds |
|---|---|
| `character-sheet.md` | Faction, race, class, spec, level, gear, professions and skill levels (`TBD` for unknowns) |
| `forever-changes.md` | Confirmed Forever-vs-Classic differences |
| `macro-library.md` | Macros confirmed working in game |
| `sims/` (folder) | Created by `sim-smith`, not a template: its SIML setups and results, one folder per comparison |

## Sims

`sim-smith` needs WoWSims Forever's command-line sim. Download `wowsimcli_<os>_<arch>.zip` from [the releases](https://github.com/wowsims/forever/releases), verify it with `gh release verify-asset <tag> <zip> -R wowsims/forever`, and unzip it outside any repo (for example `~/tools/wowsimcli/`). Then either put it on `PATH` or set `WOWSIMCLI` to its full path:

```bash
export WOWSIMCLI="$HOME/tools/wowsimcli/wowsimcli.exe"   # unset: `wowsimcli` on PATH
```

It updates only when you run `wowsimcli update`, so results stay reproducible until you choose to update.
