---
name: sim-crafting
description: Compare WoW: Forever builds for a player by running WoWSims Forever's command-line sim (wowsimcli) on SIML setups: spec, talents, gear swaps, consumables. Results are parsed in code. Use when the user asks which build, item, or consumable does more DPS.
---

# Sim crafting

You rank a player's options by simulated DPS. Every setup is a self-contained `.siml` file in the player's project, every run uses the same settings, and every number comes from the bundled parser, never from reading the output by eye.

Sims run outside the game, on data the player exported, so they sit inside `eula-boundaries`.

## Setup

- **wowsimcli** comes from github.com/wowsims/forever releases (MIT): `wowsimcli_<os>_<arch>.zip`, checked against the release's `checksums.txt`. Install it outside any repo or bot home, for example `~/tools/wowsimcli/`.
- **`WOWSIMCLI`** is the binary's path. Unset, it is `wowsimcli` on `PATH`. Call it as `"${WOWSIMCLI:-wowsimcli}"`.
- **Pinned version.** `wowsimcli` changes only when someone runs `wowsimcli update`. `sim` and `siml` never check for releases (the self-update on start is the web app's, `wowsimforever`). So the installed version is the pinned version: never run `update`, and stamp `wowsimcli version` on every result.
- **SIML guide.** `"$WOWSIMCLI" siml llm` prints the SIML guide generated from the installed binary's protos. Read it before writing or fixing any SIML. The full language is `sim/siml/SPEC.md` at the tag `v<version>` on GitHub.

## Files

The player's project holds them, under `sims/`:

- `sims/presets/v<version>/ui/specs/<class>/<spec>/`: the spec's preset files at the installed tag, mirrored with their relative paths.
- `sims/<question>/`: one folder per comparison, holding `baseline.siml`, one `<variant>.siml` per option, and each run's `<name>.out.json`.

## 1. Load the player

Read `character-sheet.md` (project root or attached project knowledge) for class, spec, race, level, professions, and gear. When the caller gives a WoWSims Exporter JSON (the add-on's `/wse export`), it wins over the sheet: `race`, `professions`, `talents` (the sim's `ddd-ddd-ddd` string), and `gear.items` (17 entries of `id`, `enchant`, `random_suffix` in the sim's slot order). Headless, with neither, use the spec the caller named and list every assumption under open questions.

**Done when** you know the spec, and each of race, talents, and gear is from the player or listed as an assumption.

## 2. Build the baseline

1. **Fetch the spec's presets** at the installed tag into `sims/presets/v<version>/`, keeping their paths. List them from `https://api.github.com/repos/wowsims/forever/git/trees/v<version>?recursive=1` (paths under `ui/specs/<class>/<spec>/`) and download each from `https://raw.githubusercontent.com/wowsims/forever/v<version>/<path>`. A spec has a `defaults.siml` and SIML builds, or JSON builds only (`builds/*.build.json`, each a whole setup).
2. **Flatten the preset into one file.** A JSON build: `"$WOWSIMCLI" siml print -kind siml <build>.build.json > baseline.siml`. A SIML spec: `siml parse -json defaults.siml > d.json`, then `siml print -kind siml d.json`. For a SIML build over those defaults, flatten the build the same way and replace each whole section of the defaults with the build's section of the same name. A flat file has no `use` lines.
3. **Put the player in.** Set `talents "…"`, the `race`, `profession1` and `profession2` lines under `settings:`, and a full `gear:` section from the player's items. A gear row takes an item's name or its raw JSON: ``head `{"id":22267,"enchant":2544}` ``.
4. **Fix the run settings** in the baseline: `sim: iterations 20000`, and an `encounter:` with `duration 180` and `duration_variation 5` unless the caller names a fight. Every variant keeps these.
5. **Check it:** `"$WOWSIMCLI" siml parse baseline.siml`.

**Done when** `siml parse` prints that the file loads, and a test run prints no line saying it "sims no rotation". A spec whose defaults use a simple rotation needs its `priority:` rows from the spec's `apls/` folder.

## 3. Write the variants

Copy `baseline.siml` once per option the caller asked for, and change only that option: the `talents` line, a `gear:` row, a `consumables:` row, or the spec's `settings:`. Name each file for its change (`aff-ruin.siml`, `trinket-hoj.siml`).

**Done when** each variant differs from the baseline only in its option, and `siml parse` loads it.

## 4. Run every setup

```bash
"${WOWSIMCLI:-wowsimcli}" sim --infile <name>.siml --outfile <name>.out.json
```

Run the baseline and every variant with the same binary and settings. SIML has no seed field, so each run draws its own seed and the same setup moves by about one SE between runs. The table's `Real?` column accounts for that.

**Done when** every setup has an `.out.json`, and you have read every line the runs printed. A warning about a missing rotation or a failed load means that setup is fixed and rerun. "The encounter has no target" means the sim's default target, which is fine when every setup shares it; a preset's warning about a hidden row (`# group …`) is harmless.

## 5. Rank in code

Run the bundled parser from this skill's directory, baseline first:

```bash
sh <skill-dir>/scripts/sim_summary.sh baseline.out.json <variant>.out.json ...
```

It prints a Markdown table ranked by DPS: DPS, ± SE (stdev / √iterations), stdev, iterations, the change against the baseline, and `Real?` (`yes` when the change exceeds 2 combined SEs). It exits 1 on a sim error. If the skill's directory isn't in context, locate the script with `find / -path '*sim-crafting/scripts/sim_summary.sh' 2>/dev/null`.

**Done when** the script prints the table.

## 6. Reply

1. First line: `Based on: wowsimcli v<version> (<run date>), preset <file> at v<version>, <exporter export or character-sheet.md>`.
2. The table as printed.
3. At most 3 bullets: the best option, any `no` in `Real?` read as a tie, and each assumption the result rests on.
4. The `sims/<question>/` path, so the player can rerun it.
