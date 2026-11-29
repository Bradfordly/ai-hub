---
name: forever-research
description: Answer WoW: Forever game-knowledge questions (talents, quests, recipes, leveling routes, profession skill-ups, patch changes) with patch-stamped, cited answers. Includes leveling-route and profession-leveling modes.
---

# Forever research

Follow the `forever-sources` rule for which sources count, the Classic label, cheap searching, and citations. Load it with the Skill tool if it isn't already in context.

## 1. Load the player's context

Read the character sheet first: `character-sheet.md` in the project root or the attached project knowledge. Take faction, race, class, spec, level, and professions from it.

When no sheet exists, or a field the question needs is missing or `TBD`, ask for only those fields. Headless, state the assumption you made right after the `Based on:` line instead.

**Done when** you know every character fact the question depends on, or you've stated the assumption.

## 2. Check the notes before searching

Read `forever-changes.md` (same locations) when it exists. If it answers the question, answer from it and cite it.

## 3. Research and answer

Search per `forever-sources`, then answer as a table or numbered steps with no preamble, stamped and cited per that rule.

If you confirmed a Forever-vs-Classic difference that will come up again, offer in one line to add it to `forever-changes.md`. Write it only when the user agrees.

**Done when** every fact in the answer is sourced, Classic-labelled, or marked unverified.

## Leveling route mode

Plan one level bracket at a time (for example 1-12 on Zephras Isle, then 12-20) unless the user asks for more. For each bracket, give:

| Step | Zone | Quests / action | Notes |
|---|---|---|---|

Then list the hearthstone location, class trainer visits, profession stops, and the hand-off to the next bracket. Prefer quest chains whose rewards fit the player's armor type and spec, or whose drops feed their professions (for example cloth for Tailoring, ore for Mining).

## Profession leveling mode

For skill-ups in any profession, give a table of skill range, recipe, mats per craft, and total mats. Mark crafts whose output feeds another of the player's professions (for example disenchantable items when they also have Enchanting). For "sell or disenchant" decisions, point to the `ah-margin-calc` skill.
