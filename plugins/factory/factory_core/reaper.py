"""Deterministic post-merge and orphaned-worktree reaper.

Runs at the start of status/has-work/queue/run so human merges on GitHub never
leave behind stale local stages, orphaned sibling worktrees, or stale factory:* labels.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from . import FactoryError
from .config import FactoryConfig
from .github import GitHubClient
from .state import TERMINAL_STAGES, JobStore


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)


def _list_worktrees(repo_root: Path) -> list[dict[str, str]]:
    proc = _git(repo_root, "worktree", "list", "--porcelain")
    if proc.returncode != 0:
        return []
    entries: list[dict[str, str]] = []
    cur: dict[str, str] = {}
    for raw in proc.stdout.splitlines():
        line = raw.strip()
        if not line:
            if cur:
                entries.append(cur)
                cur = {}
            continue
        if " " in line:
            k, v = line.split(" ", 1)
            cur[k] = v
        else:
            cur[line] = "true"
    if cur:
        entries.append(cur)
    return entries


def _is_clean_worktree(path: Path) -> bool:
    if not path.is_dir():
        return True
    proc = _git(path, "status", "--porcelain")
    return proc.returncode == 0 and proc.stdout.strip() == ""


def _remove_worktree_safely(
    repo_root: Path, wt_path: Path, branch: str | None, *, delete_branch: bool
) -> tuple[bool, str]:
    """Remove a linked worktree only if clean; never destroys uncommitted work."""
    if wt_path.exists():
        if not _is_clean_worktree(wt_path):
            return False, f"skipped dirty worktree {wt_path}"
        proc = _git(repo_root, "worktree", "remove", str(wt_path))
        if proc.returncode != 0:
            return False, f"git worktree remove failed for {wt_path}: {proc.stderr.strip()}"
    if delete_branch and branch:
        _git(repo_root, "branch", "-D", branch)
    return True, f"removed {wt_path}"


def reap_workspace(cfg: FactoryConfig, store: JobStore, gh: GitHubClient) -> dict[str, Any]:
    """Reconcile local job state, sibling worktrees, and GitHub labels against merged/closed PRs."""
    reaped_jobs: list[dict[str, Any]] = []
    removed_worktrees: list[str] = []
    warnings: list[str] = []
    checked_worktrees: set[Path] = set()

    for issue in store.list_issue_numbers():
        state = store.load_job(issue)
        stage = state["stage"]
        if stage in TERMINAL_STAGES:
            continue

        pr_num = state.get("pr")
        pr_info: dict[str, Any] | None = None
        if pr_num:
            try:
                pr_info = gh.get_pr(int(pr_num))
            except FactoryError:
                pr_info = None
        elif state.get("branch"):
            try:
                pr_info = gh.find_pr_for_branch(state["branch"])
                if pr_info:
                    state["pr"] = int(pr_info["number"])
                    store.save_job(state)
            except FactoryError:
                pr_info = None

        pr_state = str((pr_info or {}).get("state", "")).upper()
        merged = pr_state == "MERGED" or bool((pr_info or {}).get("mergedAt"))
        closed_unmerged = pr_state == "CLOSED" and not merged

        # If no PR yet, check whether the issue itself was closed externally.
        issue_closed = False
        if not merged and not closed_unmerged and pr_info is None:
            try:
                issue_info = gh.get_issue(issue)
                issue_closed = str(issue_info.get("state", "")).upper() == "CLOSED"
            except FactoryError:
                issue_closed = False

        if merged:
            pr_ref = f"PR#{state.get('pr')}" if state.get("pr") else f"issue#{issue}"
            store.move_stage(issue, "done", source="reaper", note=f"reaped merged {pr_ref}")
            store.record_outcome(issue, "merged", pr_ref, "merged on GitHub (reaped)")
            gh.set_stage_label(issue, None)
            wt_p = Path(state["worktree"])
            checked_worktrees.add(wt_p.resolve())
            ok, msg = _remove_worktree_safely(
                cfg.root, wt_p, state.get("branch"), delete_branch=True
            )
            if ok:
                removed_worktrees.append(state["worktree"])
            else:
                warnings.append(msg)
            reaped_jobs.append({"issue": issue, "pr": state.get("pr"), "outcome": "done"})

        elif closed_unmerged or issue_closed:
            ref = f"PR#{state.get('pr')}" if closed_unmerged else f"issue#{issue}"
            store.move_stage(issue, "rejected", source="reaper", note=f"reaped closed {ref}")
            store.record_outcome(issue, "closed", ref, "closed unmerged on GitHub (reaped)")
            gh.set_stage_label(issue, None)
            wt_p = Path(state["worktree"])
            checked_worktrees.add(wt_p.resolve())
            ok, msg = _remove_worktree_safely(
                cfg.root, wt_p, state.get("branch"), delete_branch=False
            )
            if ok:
                removed_worktrees.append(state["worktree"])
            else:
                warnings.append(msg)
            reaped_jobs.append({"issue": issue, "pr": state.get("pr"), "outcome": "rejected"})

    # Second pass: clean orphaned `<repo>-factory-<n>` worktrees whose local job is already terminal.
    prefix = f"{cfg.root.name}-factory-"
    for entry in _list_worktrees(cfg.root):
        wt_str = entry.get("worktree", "")
        if not wt_str:
            continue
        wt_path = Path(wt_str)
        if wt_path.resolve() == cfg.root.resolve() or wt_path.resolve() in checked_worktrees:
            continue
        if not wt_path.name.startswith(prefix):
            continue
        suffix = wt_path.name[len(prefix) :]
        if not suffix.isdigit():
            continue
        num = int(suffix)
        if not store.exists(num):
            continue
        st = store.load_job(num)
        if st["stage"] in TERMINAL_STAGES:
            ok, msg = _remove_worktree_safely(
                cfg.root, wt_path, st.get("branch"), delete_branch=(st["stage"] == "done")
            )
            if ok:
                removed_worktrees.append(str(wt_path))
            else:
                warnings.append(msg)

    _git(cfg.root, "worktree", "prune")
    return {
        "reaped_jobs": reaped_jobs,
        "removed_worktrees": sorted(set(removed_worktrees)),
        "warnings": warnings,
    }
