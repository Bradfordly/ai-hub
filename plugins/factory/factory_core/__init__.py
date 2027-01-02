"""Antigravity-native Software Factory v2 core package.

Shared by:
- ``plugins/factory/bin/factory`` (thin deterministic CLI)
- ``plugins/factory/workflows/factory_run.py`` (Antigravity run_workflow orchestrator)
- ``plugins/factory/mcp/factory_ui_server.py`` (Swarm-style MCP App visualization)
"""

VERSION = "2.0.0"


class FactoryError(Exception):
    """Base error for factory operations."""

    exit_code = 2


class ConfigError(FactoryError):
    """Invalid or missing .factory/config."""

    exit_code = 2


class RefusalError(FactoryError):
    """Deterministic precondition or stage transition refusal."""

    exit_code = 2


class WaitingError(FactoryError):
    """Non-fatal status indicating the job is waiting on CI, GitHub, or human."""

    exit_code = 1


__all__ = [
    "VERSION",
    "FactoryError",
    "ConfigError",
    "RefusalError",
    "WaitingError",
]
