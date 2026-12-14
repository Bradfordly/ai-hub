---
name: macro-writer
description: Write or debug WoW: Forever macros for any class, profession, or quality-of-life task, within the 255-letter and one-ability-per-keypress rules. Use when the user asks for a macro, a starter macro set, or why a macro fails.
---

# Macro writer

Forever runs on the modern, 12.0-based client (interface 16001, codename Camelot, `WOW_PROJECT_CAMELOT`), with Classic-era content on top. Write modern macro syntax and conditionals. No source confirms any Forever-specific change to slash commands or conditionals: the Forever UI source shares the modern slash-command code, and conditionals are parsed in the client itself, out of sight. Tell the user to test each macro in game.

## Hard rules

These are game limits. Every macro you write stays inside them, and inside the `eula-boundaries` rule (load it with the Skill tool if it isn't already in context):

- **255 letters at most.** The macro editor counts letters (characters), and each newline is one. Count with the bundled script, never by eye (see step 2).
- **One global-cooldown ability per key press.** A macro fires on a key press and cannot chain GCD spells, wait, or loop. Off-GCD actions (trinkets, potions, `/startattack`) can share a macro with one GCD spell.
- **`/castsequence` advances one step per press.** `reset=` takes seconds, `target`, `combat`, or modifiers.
- **Combat state belongs to conditionals.** In combat, add-on and `/run` Lua gets secret values for auras, cooldowns, and combat stats, so every `/run` macro you write works without reading combat state (for example, opening a window or printing a setting). Branch on combat state with conditionals such as `[combat]`, `[harm]`, `[dead]`, or `[mod]`.

## Building blocks

- **Targeting:** `[@mouseover,harm,nodead][]`, `[@mouseover,help,nodead]`, `[@focus]`, `[@player]`, `[@cursor]` (ground-targeted spells), `/target`, `/targetenemy`, `/focus`, `/clearfocus`, `/cleartarget`, `/assist`.
- **Conditions:** `[mod:shift]`, `[mod:ctrl]`, `[combat]`/`[nocombat]`, `[harm]`/`[help]`, `[exists]`, `[dead]`/`[nodead]`, `[pet]`/`[nopet]`, `[stance:N]`/`[form:N]`, `[channeling]`, `[known:Spell]`.
- **Actions:** `#showtooltip`, `/cast`, `/castsequence`, `/use <item or bag slot>`, `/stopcasting`, `/stopmacro [cond]`, `/startattack`, `/petattack`, `/petfollow`, `/petpassive`, `/equip`, `/click`.
- **Out-of-combat helpers:** `/run` for UI toggles and settings, never for combat logic (see the hard rules).

## Procedure

1. **Load context.** Read `character-sheet.md` (project root or attached project knowledge) for class, spec, and professions. Read `macro-library.md` when it exists, so you extend working macros rather than rewrite them. When there's no sheet, ask for class, spec, and professions. Headless, state the assumption instead. **Done when** you know the class kit the macros target.
2. **Write and measure the macros.** Keep each one inside the hard rules. Measure each with the bundled script, passing the macro on stdin:

   ```bash
   sh <skill-dir>/scripts/macro_len.sh <<'EOF'
   #showtooltip
   /cast [@mouseover,harm,nodead][] Corruption
   EOF
   ```

   It prints `<letters>/255 letters, <bytes> bytes: OK|OVER` and exits 1 when over. If the skill's directory isn't in context, locate the script with `find / -path '*macro-writer/scripts/macro_len.sh' 2>/dev/null`. **Done when** the script prints `OK` for every macro.
3. **Reply** in the output format below. For debugging, name the rule or syntax error first, then give the fixed macro.

### Day-one set

When the user asks for a starter set, give 5 to 8 macros chosen from the class kit:

- the main damage or healing spell, with mouseover
- a secondary spell (DoT, debuff, HoT, or interrupt), with mouseover or focus
- pet, stance, form, or aura control, when the class has one
- consumables: potion, healthstone, bandage, or food and drink
- class resource management (for example soul shards, combo-point finishers, or mana regen)
- profession helpers (open the profession window, disenchant or prospect a bag slot)
- general QoL (target nearest enemy, `/cleartarget`, focus setups)

## Output format

For each macro:

```
<macro text>
```

`Name` (N/255 letters, from the script): one line on what it does and which key to bind it to.

Keep prose to those lines. After the user confirms that the macros work in game, offer in one line to add them to `macro-library.md`.

## Sources

- Modern client: wowsims/exporter PR #73 ("runs on the retail client"), github.com/Atraeau/WoW-Addons README, github.com/zmarotrix/ForeverAPI.
- Secret values in combat: ForeverAPI `docs/restrictions.md`, from in-game probe runs.
- 255 letters: `Blizzard_MacroUI.xml` on the `forever` branch of github.com/Gethe/wow-ui-source (a datamine of the client's UI files, build 1.60.1). Whether the server also caps bytes for non-ASCII text is unverified; the script prints bytes too.
