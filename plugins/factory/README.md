# Software Factory Plugin (`factory` v2.0.0)

Antigravity-native software factory plugin that turns GitHub issues labeled `factory` into reviewed, tested, and (when eligible) auto-merged pull requests.

## Components

- `plugin.json`: Antigravity plugin manifest (`"name": "factory"`, `"version": "2.0.0"`).
- `hooks.json` & `hooks/guard.sh`: PreToolUse safety guard blocking force pushes, pushes to default branches, direct `gh pr merge`, out-of-workspace recursive deletes, and destructive deploy/cloud commands.
- `factory_core/` & `bin/factory`: Zero-dependency Python 3.10+ state machine, verdict validator, DAG scheduler, post-merge reaper, secret-scrubbing gate runner, retro PR generator, and `ledger.tsv` outcome tracker.
- `workflows/factory_run.py`: Antigravity `run_workflow` orchestrator.
- `mcp_config.json`, `bin/factory-ui-server`, `mcp/factory_ui_server.py`, & `mcp/ui/app.html`: Swarm-style Antigravity MCP App (`Overview`, `Board`, `Members`, interactive SVG `Graph`, and full scrollable job detail drawer) available in both the side pane (`aux_pane`) and left sidebar (`global`). Rebuild UI source via `cd plugins/factory/mcp/ui-src && npm run build`.
- `agents/factory-*.md`: Stage prompts (`intake`, `designer`, `spec`, `builder`, `code-reviewer`, `security-reviewer`, `triage`, `approver`, `retro`).
- `rules/`: Always-on `AGENTS.md` plus reusable engineering/security/change-risk reference skills.
- `skills/factory` & `skills/factory-setup`: Slash skills for running and configuring the factory.
