"""Repository discovery, .factory/config loading, and protected-path matching."""

from __future__ import annotations

import fnmatch
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from . import ConfigError

BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]+$")
LOGIN_RE = re.compile(r"^[A-Za-z0-9-]+(\[bot\])?$")

VALID_AUTO_MERGE = ("off", "low", "medium")
VALID_CI = ("required", "none")
VALID_MERGE_METHOD = ("squash", "merge", "rebase")
VALID_UI_LENS = ("off", "auto", "always")
VALID_MODELS = ("pro", "flash", "flash_lite", "inherit")
VALID_CONCURRENCY = (1, 2)

DEFAULT_PROTECTED = [
    ".factory/*",
    ".factory/**",
    ".github/workflows/*",
    ".github/workflows/**",
    "AGENTS.md",
    "GEMINI.md",
    ".agents/*",
    "**/.agents/*",
    "**/.agents/**",
    ".claude/hooks/*",
    ".claude/settings.json",
]

DEFAULT_TRIAGE_BOTS = ["claude[bot]", "claude-review[bot]"]


def is_valid_login(login: str) -> bool:
    return bool(login and LOGIN_RE.match(login))


def find_main_checkout(start_dir: str | Path | None = None) -> Path:
    """Resolve the main Git checkout root, even when invoked from a linked worktree."""
    cwd = Path(start_dir).resolve() if start_dir else Path.cwd().resolve()
    if not cwd.exists():
        raise ConfigError(f"no such directory: {cwd}")
    proc = subprocess.run(
        ["git", "-C", str(cwd), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise ConfigError(f"not in a git repository: {cwd}")
    common_dir = Path(proc.stdout.strip())
    root = common_dir.parent.resolve()
    if not root.exists():
        raise ConfigError(f"cannot find main checkout from {cwd}")
    return root


def _parse_bool(key: str, raw: str) -> bool:
    low = raw.strip().lower()
    if low in ("on", "true", "yes", "1"):
        return True
    if low in ("off", "false", "no", "0"):
        return False
    raise ConfigError(f"{key} in .factory/config must be on or off (got {raw!r})")


def _parse_int(key: str, raw: str, minimum: int = 1) -> int:
    try:
        val = int(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"{key} in .factory/config must be an integer (got {raw!r})") from exc
    if val < minimum:
        raise ConfigError(f"{key} in .factory/config must be >= {minimum} (got {val})")
    return val


@dataclass
class FactoryConfig:
    root: Path
    base: str = "main"
    concurrency: int = 1
    max_rounds: int = 3
    auto_merge: str = "off"
    ci: str = "required"
    merge_method: str = "squash"
    gate_timeout: int = 1800
    protected: list[str] = field(default_factory=lambda: list(DEFAULT_PROTECTED))
    reviewers: list[str] = field(default_factory=list)
    triage_bots: list[str] = field(default_factory=lambda: list(DEFAULT_TRIAGE_BOTS))
    ui_lens: str = "off"
    retro_pr: bool = True
    intake_model: str = "flash"
    spec_model: str = "pro"
    design_model: str = "pro"
    build_model: str = "pro"
    review_model: str = "pro"
    triage_model: str = "flash"
    approver_model: str = "pro"
    retro_model: str = "flash"
    ui_model: str = "flash"
    budget_tokens: int = 20_000_000
    budget_agents: int = 25
    budget_seconds: int = 1800

    @property
    def jobs_dir(self) -> Path:
        return self.root / ".factory" / "jobs"

    @property
    def checks_script(self) -> Path:
        return self.root / ".factory" / "checks.sh"

    @property
    def learnings_file(self) -> Path:
        return self.root / ".factory" / "learnings.md"

    def stage_model(self, stage: str) -> str:
        mapping = {
            "intake": self.intake_model,
            "spec": self.spec_model,
            "design": self.design_model,
            "build": self.build_model,
            "review": self.review_model,
            "triage": self.triage_model,
            "decide": self.approver_model,
            "approver": self.approver_model,
            "retro": self.retro_model,
            "ui": self.ui_model,
        }
        return mapping.get(stage, "pro")

    def to_dict(self) -> dict:
        return {
            "root": str(self.root),
            "base": self.base,
            "concurrency": self.concurrency,
            "max_rounds": self.max_rounds,
            "auto_merge": self.auto_merge,
            "ci": self.ci,
            "merge_method": self.merge_method,
            "gate_timeout": self.gate_timeout,
            "protected": list(self.protected),
            "reviewers": list(self.reviewers),
            "triage_bots": list(self.triage_bots),
            "ui_lens": self.ui_lens,
            "retro_pr": self.retro_pr,
            "models": {
                "intake": self.intake_model,
                "spec": self.spec_model,
                "design": self.design_model,
                "build": self.build_model,
                "review": self.review_model,
                "triage": self.triage_model,
                "approver": self.approver_model,
                "retro": self.retro_model,
                "ui": self.ui_model,
            },
            "budget": {
                "tokens": self.budget_tokens,
                "agents": self.budget_agents,
                "seconds": self.budget_seconds,
            },
        }


def load_config(checkout: str | Path | None = None) -> FactoryConfig:
    """Load and validate .factory/config from the repository's main checkout."""
    root = find_main_checkout(checkout)
    cfg_path = root / ".factory" / "config"
    if not cfg_path.is_file():
        raise ConfigError(f"{root} has no .factory/config; run /factory-setup first")

    cfg = FactoryConfig(root=root)
    extra_protected: list[str] | None = None

    for raw_line in cfg_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()

        if key == "base":
            cfg.base = value
        elif key == "concurrency":
            cfg.concurrency = _parse_int("concurrency", value, minimum=1)
        elif key == "max_rounds":
            cfg.max_rounds = _parse_int("max_rounds", value, minimum=1)
        elif key == "auto_merge":
            cfg.auto_merge = value
        elif key == "ci":
            cfg.ci = value
        elif key == "merge_method":
            cfg.merge_method = value
        elif key == "gate_timeout":
            cfg.gate_timeout = _parse_int("gate_timeout", value, minimum=1)
        elif key == "protected":
            extra_protected = [p for p in value.split() if p]
        elif key == "reviewers":
            cfg.reviewers = [r for r in value.split() if r]
        elif key == "triage_bots":
            cfg.triage_bots = [b for b in value.split() if b]
        elif key == "ui_lens":
            cfg.ui_lens = value
        elif key == "retro_pr":
            cfg.retro_pr = _parse_bool("retro_pr", value)
        elif key == "budget_tokens":
            cfg.budget_tokens = _parse_int("budget_tokens", value, minimum=1)
        elif key == "budget_agents":
            cfg.budget_agents = _parse_int("budget_agents", value, minimum=1)
        elif key == "budget_seconds":
            cfg.budget_seconds = _parse_int("budget_seconds", value, minimum=1)
        elif key in (
            "intake_model",
            "spec_model",
            "design_model",
            "build_model",
            "review_model",
            "triage_model",
            "approver_model",
            "retro_model",
            "ui_model",
        ):
            if value:
                setattr(cfg, key, value)

    if extra_protected is not None:
        # Always preserve core security-protected paths while honoring repo additions.
        merged = list(DEFAULT_PROTECTED)
        for pat in extra_protected:
            if pat not in merged:
                merged.append(pat)
        cfg.protected = merged

    validate_config(cfg)
    return cfg


def validate_config(cfg: FactoryConfig) -> None:
    if not BRANCH_RE.match(cfg.base):
        raise ConfigError(f"base in .factory/config must be a branch name (got {cfg.base!r})")
    if cfg.concurrency not in VALID_CONCURRENCY:
        raise ConfigError(f"concurrency in .factory/config must be 1 or 2 (got {cfg.concurrency})")
    if cfg.max_rounds < 1:
        raise ConfigError(f"max_rounds in .factory/config must be 1 or more (got {cfg.max_rounds})")
    if cfg.auto_merge not in VALID_AUTO_MERGE:
        raise ConfigError(
            f"auto_merge in .factory/config must be off, low, or medium (got {cfg.auto_merge!r})"
        )
    if cfg.ci not in VALID_CI:
        raise ConfigError(f"ci in .factory/config must be required or none (got {cfg.ci!r})")
    if cfg.merge_method not in VALID_MERGE_METHOD:
        raise ConfigError(
            f"merge_method in .factory/config must be squash, merge, or rebase (got {cfg.merge_method!r})"
        )
    if cfg.ui_lens not in VALID_UI_LENS:
        raise ConfigError(f"ui_lens in .factory/config must be off, auto, or always (got {cfg.ui_lens!r})")
    for login in cfg.reviewers:
        if not is_valid_login(login):
            raise ConfigError(f"invalid GitHub login in reviewers: {login!r}")
    for bot in cfg.triage_bots:
        if not is_valid_login(bot):
            raise ConfigError(f"invalid GitHub login in triage_bots: {bot!r}")
    for field_name in (
        "intake_model",
        "spec_model",
        "design_model",
        "build_model",
        "review_model",
        "triage_model",
        "approver_model",
        "retro_model",
        "ui_model",
    ):
        val = getattr(cfg, field_name)
        if val not in VALID_MODELS:
            raise ConfigError(
                f"{field_name} in .factory/config must be one of {', '.join(VALID_MODELS)} (got {val!r})"
            )


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Translate a POSIX path glob supporting `**` recursive segments into a regex."""
    pat = pattern.strip().lstrip("./")
    parts: list[str] = ["^"]
    i = 0
    n = len(pat)
    while i < n:
        if pat[i : i + 3] == "**/":
            parts.append("(?:.*/)?")
            i += 3
        elif pat[i : i + 2] == "**":
            parts.append(".*")
            i += 2
        elif pat[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif pat[i] == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(pat[i]))
            i += 1
    parts.append("$")
    return re.compile("".join(parts))


def matches_protected(rel_path: str, patterns: list[str]) -> bool:
    """Return True when a repo-relative path matches any protected pattern."""
    norm = rel_path.strip().replace("\\", "/").lstrip("./")
    if not norm:
        return False
    for pat in patterns:
        p = pat.strip().replace("\\", "/").lstrip("./")
        if not p:
            continue
        if "**" in p:
            if _glob_to_regex(p).match(norm):
                return True
        else:
            # Match both direct glob and directory-prefix (e.g. `.factory/*` matches `.factory/sub/a`).
            if fnmatch.fnmatchcase(norm, p):
                return True
            if p.endswith("/*") and norm.startswith(p[:-1]):
                return True
    return False


def find_protected_hits(changed_files: list[str], patterns: list[str]) -> list[str]:
    """Return sorted unique changed files that violate protected path patterns."""
    hits = sorted({f for f in changed_files if matches_protected(f, patterns)})
    return hits
