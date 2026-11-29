---
name: macro-writer
description: Write or debug WoW: Forever macros for any class, profession, or quality-of-life task, within the 255-character and one-ability-per-keypress rules. Use when the user asks for a macro, a starter macro set, or why a macro fails.
---

# Macro writer

Forever's client is Classic-based, so assume Classic macro behavior. Tell the user to test each macro in game, because Forever may have changed abilities or slash commands.

## Hard rules

These are game limits. Every macro you write stays inside them, and inside the `eula-boundaries` rule (load it with the Skill tool if it isn't already in context):

- **255 characters at most.** Count the length and report it.
- **One global-cooldown ability per key press.** A macro fires on a key press and cannot chain GCD spells, wait, or loop. Off-GCD actions (trinkets, potions, `/startattack`) can share a macro with one GCD spell.
- **`/castsequence` advances one step per press.** `reset=` takes seconds, `target`, `combat`, or modifiers.

## Building blocks

`#showtooltip`, `/cast [@mouseover,harm,nodead][] Spell`, `[@mouseover,help,nodead]`, `[mod:shift]`, `[mod:ctrl]`, `[combat]`/`[nocombat]`, `[@player]`, `[pet]`/`[nopet]`, `[stance:N]`/`[form:N]`, `/stopcasting`, `/startattack`, `/petattack`, `/petfollow`, `/use <item or bag slot>`, `/cleartarget`, `/target`, `/run` (some functions are blocked in combat, so avoid it when unsure).

## Procedure

1. **Load context.** Read `character-sheet.md` (project root or attached project knowledge) for class, spec, and professions. Read `macro-library.md` when it exists, so you extend working macros rather than rewrite them. When there's no sheet, ask for class, spec, and professions. Headless, state the assumption instead. **Done when** you know the class kit the macros target.
2. **Write the macros.** Keep each one inside the hard rules. **Done when** every macro has its length counted at 255 or less.
3. **Reply** in the output format below. For debugging, name the rule or syntax error first, then give the fixed macro.

### Day-one set

When the user asks for a starter set, give 5 to 8 macros chosen from the class kit:

- the main damage or healing spell, with mouseover
- a secondary spell (DoT, debuff, HoT, or interrupt), with mouseover
- pet, stance, form, or aura control, when the class has one
- consumables: potion, healthstone, bandage, or food and drink
- class resource management (for example soul shards, combo-point finishers, or mana regen)
- profession helpers (open the profession window, disenchant or prospect a bag slot)
- general QoL (target nearest enemy, `/cleartarget`, focus-style setups where supported)

## Output format

For each macro:

```
<macro text>
```

`Name` (N/255 chars): one line on what it does and which key to bind it to.

Keep prose to those lines. After the user confirms that the macros work in game, offer in one line to add them to `macro-library.md`.
