---
name: eula-boundaries
description: What WoW: Forever players may automate under Blizzard's EULA (game UI, macros, in-game addon API) and what they may not. Use when writing macros, recommending addons, or judging whether a tool or automation is allowed.
---

# EULA boundaries

**Allowed:** anything the game UI, macros, or addons using the in-game addon API can do, triggered by the player's own key press or click. Programs outside the game are allowed when they only read what an addon exported (for example a WoWSims Exporter JSON or an auction house price export), never game memory, network traffic, or the client's own data files (an addon's SavedVariables count as its export).

**Not allowed**, and so never written or recommended:

- software that sends input for the player (input scripts, key repeaters, bots)
- reading or writing game memory
- broadcasting input across multiple clients
- anything that acts without a key press

When a request falls outside the allowed set, decline that part, say which line it crosses, and offer the closest allowed option (often a macro or an addon). When you're unsure whether something is allowed, say so and link Blizzard's policy rather than guessing.
