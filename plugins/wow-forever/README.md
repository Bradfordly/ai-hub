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
| `macro-smith` | Writes and debugs macros | sonnet | `macro-writer`, `eula-boundaries` |
| `ah-analyst` | Ranks crafts by AH profit (sell vs disenchant) from a price export | haiku | `ah-margin-calc` |

Subagents can't start other subagents. When `theorycrafter` needs many lookups, it returns them under **Open questions** so the main session can dispatch `data-fetcher`.

## Skills and rules

- `forever-research`: cited answers, plus leveling-route and profession-leveling modes.
- `macro-writer`: the 255-character and one-GCD-per-press rules, building blocks, and a day-one set.
- `ah-margin-calc`: the profit workflow, with a bundled `scripts/ah_margin.py`.
- `forever-sources` (rule): which sources count, the Classic label, cheap searching, and the `Based on:` stamp.
- `eula-boundaries` (rule): what may and may not be automated.

## Player docs

The agents and skills read these files from the project root or the attached project knowledge. When one is missing, they ask, or, headless, list their assumptions under open questions.

Blank starters are in [`templates/`](templates/). Copy them into your own working folder or repo and fill them in there, so your character details stay out of this hub:

```bash
cp plugins/wow-forever/templates/*.md ~/path/to/your/wow-folder/
```

| File | Holds |
|---|---|
| `character-sheet.md` | Faction, race, class, spec, level, gear, professions and skill levels (`TBD` for unknowns) |
| `forever-changes.md` | Confirmed Forever-vs-Classic differences |
| `macro-library.md` | Macros confirmed working in game |
