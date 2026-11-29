---
name: ah-margin-calc
description: Rank a player's crafts by auction house profit, comparing selling the output against disenchanting it, from a user-supplied price export. Computes in code, for any crafting profession. Use when the user asks what to craft for gold, or whether to sell or disenchant.
---

# AH margin calculator

You can't see live auction house prices, so every price comes from the user's export. All the arithmetic runs in the bundled script, and only its ranked table enters the conversation.

## 1. Collect prices

Get `prices.csv` from the user, with columns `item,price` (price in gold, decimals allowed). Any AH addon export or hand-typed list works. If it's in another shape, convert it with a short script rather than pasting the raw export into the reply. Ask the user to include vendor mats (thread, dyes, vials, flux).

**Done when** `prices.csv` exists in the `item,price` shape.

## 2. Build the recipe list

Write `recipes.json` for the recipes the player can craft. Take professions and skill levels from `character-sheet.md` (project root or attached project knowledge), or ask the user. When you're unsure of a Forever recipe's mats, confirm them with the `forever-research` skill.

```json
[{"name": "Azure Silk Hood", "output": "Azure Silk Hood", "qty": 1,
  "mats": {"Bolt of Silk Cloth": 2, "Fine Thread": 2},
  "de": {"Strange Dust": 1.5, "Lesser Nether Essence": 0.5}}]
```

`de` is the expected disenchant yield per craft. Include it only when the item can be disenchanted and the player can disenchant it: they have Enchanting, or they say they use an enchanter. Use Forever disenchant rates where they're published. Otherwise use Classic rates and say so in the reply.

**Done when** every recipe lists all its mats.

## 3. Run the script

Run the bundled `scripts/ah_margin.py` from this skill's directory:

```bash
python3 -I <skill-dir>/scripts/ah_margin.py prices.csv recipes.json --top 10
```

`--cut` sets the AH cut on sales (default `0.05`). If the skill's directory isn't in context, locate the script with `find / -path '*ah-margin-calc/scripts/ah_margin.py' 2>/dev/null`.

**Done when** the script prints the ranked table.

## 4. Reply

- Show the table as printed.
- Then give at most 3 bullets: the best craft to make now, anything with a thin margin or low sale volume, and the missing prices the user should add.
- Flag intermediate-mat flips: when buying an intermediate (for example a bolt or bar) costs less than crafting it, say to buy it.
- Prices go stale fast, so state the export's date.
