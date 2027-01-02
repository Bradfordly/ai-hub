"""Evidence-backed retro PR generator (never mutates main; always human-reviewed)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from . import FactoryError, RefusalError
from .config import FactoryConfig
from .github import GitHubClient, format_issue_link, format_pr_link, repo_web_url
from .state import JobStore
from .verdicts import render_retro_pr_body, validate_retro


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)


def _format_learning_entry(item: dict[str, Any], *, repo_url: str | None = None) -> str:
    return (
        f"- {item['rule']} "
        f"*(evidence: issue {format_issue_link(repo_url, item['evidence_issue'])}, "
        f"{format_pr_link(repo_url, item['evidence_pr'])}, "
        f"`{item['evidence_sha'][:10]}` — {item['evidence_summary']})*\n"
    )


def open_retro_pr(
    cfg: FactoryConfig,
    store: JobStore,
    gh: GitHubClient,
    issue: int,
    retro_data: dict[str, Any],
) -> dict[str, Any]:
    """Open a human-review-required PR appending evidence-backed learnings to `.factory/learnings.md`.

    Never modifies the main checkout and never allows auto-merge.
    """
    cleaned = validate_retro(retro_data)
    learnings = cleaned["proposed_learnings"]
    if not learnings:
        return {"created": False, "reason": "no reusable learnings proposed"}

    state = store.load_job(issue)
    job_pr = int(state.get("pr") or learnings[0]["evidence_pr"])
    repo_url = repo_web_url(cfg.root)

    branch = f"factory/retro-{issue}"
    wt = cfg.root.parent / f"{cfg.root.name}-factory-retro-{issue}"

    fetch = _git(cfg.root, "fetch", "origin", cfg.base)
    if fetch.returncode != 0:
        raise FactoryError(f"git fetch origin {cfg.base} failed: {fetch.stderr.strip()}")

    if wt.exists():
        raise RefusalError(f"retro worktree already exists: {wt}")

    add = _git(cfg.root, "worktree", "add", "-B", branch, str(wt), f"origin/{cfg.base}")
    if add.returncode != 0:
        raise FactoryError(f"failed to create retro worktree: {add.stderr.strip()}")

    try:
        learnings_path = wt / ".factory" / "learnings.md"
        learnings_path.parent.mkdir(parents=True, exist_ok=True)
        if learnings_path.is_file():
            existing = learnings_path.read_text(encoding="utf-8")
            if existing and not existing.endswith("\n"):
                existing += "\n"
        else:
            existing = "# Factory Learnings\n\nCurated, human-reviewed conventions distilled from past factory jobs.\n\n"

        addition = "".join(_format_learning_entry(item, repo_url=repo_url) for item in learnings)
        learnings_path.write_text(existing + addition, encoding="utf-8")

        stage = _git(wt, "add", ".factory/learnings.md")
        if stage.returncode != 0:
            raise FactoryError(f"git add failed in retro worktree: {stage.stderr.strip()}")

        commit_msg = f"docs(factory): propose retro learnings from #{issue}"
        commit = _git(wt, "commit", "-m", commit_msg)
        if commit.returncode != 0:
            raise FactoryError(f"git commit failed in retro worktree: {commit.stderr.strip()}")

        push = _git(wt, "push", "-u", "origin", branch)
        if push.returncode != 0:
            raise FactoryError(f"git push failed in retro worktree: {push.stderr.strip()}")

        body = render_retro_pr_body(issue, job_pr, cleaned, repo_url=repo_url)
        pr_url = gh.create_pr(
            head=branch,
            base=cfg.base,
            title=f"[Human Review] Factory retro learnings from #{issue}",
            body=body,
            draft=False,
            labels=["factory:needs-human"],
        )
    finally:
        _git(cfg.root, "worktree", "remove", "--force", str(wt))
        _git(cfg.root, "branch", "-D", branch)

    store.emit_event(
        issue,
        "retro_pr_opened",
        pr_url=pr_url,
        count=len(learnings),
        human_review_required=True,
    )
    store.append_ledger(
        issue,
        int(state.get("round", 0)),
        "retro",
        "learnings.md",
        "pr-opened",
        "factory-retro",
        head=state.get("head_sha") or "",
        note=f"{len(learnings)} evidence-backed learning(s): {pr_url}",
    )
    return {
        "created": True,
        "pr_url": pr_url,
        "count": len(learnings),
        "human_review_required": True,
    }
