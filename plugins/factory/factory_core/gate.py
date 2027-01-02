"""Deterministic quality gate runner: protected paths, secret scrubbing, and real timeouts."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Any

from . import RefusalError
from .config import FactoryConfig, find_protected_hits
from .state import JobStore, atomic_write_json, atomic_write_text, utc_now

SCRUBBED_EXACT = frozenset(
    {
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "OPENAI_API_KEY",
        "NPM_TOKEN",
        "CARGO_REGISTRY_TOKEN",
    }
)
SCRUBBED_PREFIXES = ("AWS_", "GITHUB_", "ANTIGRAVITY_")


def scrub_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Return a copy of the environment with host secrets stripped before running branch code."""
    src = dict(os.environ if base_env is None else base_env)
    cleaned: dict[str, str] = {}
    for k, v in src.items():
        if k in SCRUBBED_EXACT:
            continue
        if any(k.startswith(pref) for pref in SCRUBBED_PREFIXES):
            continue
        cleaned[k] = v
    return cleaned


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)


def run_gate(cfg: FactoryConfig, store: JobStore, issue: int) -> tuple[bool, dict[str, Any]]:
    """Run main-checkout .factory/checks.sh inside the job worktree with secret scrubbing and timeout.

    Returns ``(passed, report_dict)`` and persists ``round-<r>/checks.json`` and ``checks.md``.
    """
    state = store.load_job(issue)
    if state["stage"] != "gate":
        raise RefusalError(f"job #{issue} is in stage {state['stage']!r}, not 'gate'")

    wt = Path(state["worktree"])
    if not wt.is_dir():
        raise RefusalError(f"worktree missing for job #{issue}: {wt}")

    if not cfg.checks_script.is_file():
        raise RefusalError(f"missing checks script on main checkout: {cfg.checks_script}")

    # 1. Verify clean working tree in worktree.
    st = _git(wt, "status", "--porcelain")
    if st.returncode != 0:
        raise RefusalError(f"git status failed in {wt}: {st.stderr.strip()}")
    if st.stdout.strip():
        return _record_gate(
            cfg,
            store,
            state,
            passed=False,
            head_sha="",
            reason="worktree has uncommitted changes",
            output=st.stdout.strip(),
            protected_hits=[],
            duration=0.0,
        )

    # 2. Verify branch HEAD is pushed to origin/<branch>.
    head = _git(wt, "rev-parse", "HEAD").stdout.strip()
    branch = state["branch"]
    remote_head = _git(wt, "rev-parse", f"origin/{branch}")
    if remote_head.returncode != 0 or remote_head.stdout.strip() != head:
        return _record_gate(
            cfg,
            store,
            state,
            passed=False,
            head_sha=head,
            reason=f"branch {branch} is not pushed to origin/{branch} at HEAD {head[:10]}",
            output=remote_head.stderr.strip(),
            protected_hits=[],
            duration=0.0,
        )

    # 3. Check protected paths against origin/<base>...HEAD.
    diff = _git(wt, "diff", "--name-only", f"origin/{cfg.base}...HEAD")
    changed = [line.strip() for line in diff.stdout.splitlines() if line.strip()]
    hits = find_protected_hits(changed, cfg.protected)
    if hits:
        return _record_gate(
            cfg,
            store,
            state,
            passed=False,
            head_sha=head,
            reason=f"branch modified protected path(s): {', '.join(hits)}",
            output="\n".join(hits),
            protected_hits=hits,
            duration=0.0,
        )

    # 4. Run main checkout's .factory/checks.sh inside the worktree with scrubbed env and real timeout.
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            ["bash", str(cfg.checks_script)],
            cwd=str(wt),
            env=scrub_env(),
            capture_output=True,
            text=True,
            timeout=cfg.gate_timeout,
        )
        duration = round(time.monotonic() - t0, 2)
        combined = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
        passed = proc.returncode == 0
        reason = "checks passed" if passed else f"checks.sh exited {proc.returncode}"
    except subprocess.TimeoutExpired as exc:
        duration = round(time.monotonic() - t0, 2)
        out = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        err = (exc.stderr or "") if isinstance(exc.stderr, str) else ""
        combined = (out + "\n" + err).strip()
        passed = False
        reason = f"checks.sh timed out after {cfg.gate_timeout}s"

    return _record_gate(
        cfg,
        store,
        state,
        passed=passed,
        head_sha=head,
        reason=reason,
        output=combined.strip(),
        protected_hits=[],
        duration=duration,
    )


def _record_gate(
    cfg: FactoryConfig,
    store: JobStore,
    state: dict[str, Any],
    *,
    passed: bool,
    head_sha: str,
    reason: str,
    output: str,
    protected_hits: list[str],
    duration: float,
) -> tuple[bool, dict[str, Any]]:
    issue = int(state["issue"])
    round_num = int(state.get("round", 1)) or 1
    rdir = store.round_dir(issue, round_num)
    rdir.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "issue": issue,
        "round": round_num,
        "passed": passed,
        "head_sha": head_sha,
        "reason": reason,
        "protected_hits": protected_hits,
        "duration_seconds": duration,
        "output": output[-20_000:],
        "recorded_at": utc_now(),
    }
    atomic_write_json(rdir / "checks.json", report)
    md = (
        f"# Gate — {'PASS' if passed else 'FAIL'}\n\n"
        f"- **HEAD:** `{head_sha[:10] if head_sha else 'unknown'}`\n"
        f"- **Result:** {reason} ({duration}s)\n"
    )
    if protected_hits:
        md += f"- **Protected hits:** {', '.join(f'`{h}`' for h in protected_hits)}\n"
    if output:
        md += f"\n```\n{output[-8000:]}\n```\n"
    atomic_write_text(rdir / "checks.md", md)

    if head_sha:
        state["head_sha"] = head_sha
        store.save_job(state)

    store.append_ledger(
        issue,
        round_num,
        "gate",
        "checks.sh",
        "pass" if passed else "fail",
        "gate",
        head=head_sha,
        note=reason,
    )
    store.emit_event(
        issue,
        "gate_completed",
        round=round_num,
        passed=passed,
        head_sha=head_sha,
        reason=reason,
        duration_seconds=duration,
    )
    return passed, report
