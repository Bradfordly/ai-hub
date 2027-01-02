"""Reusable helpers for Antigravity workflows (importable in normal Python and tests)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from . import FactoryError
from .config import FactoryConfig
from .engine import STAGE_TO_LABEL
from .github import GitHubClient, format_issue_link, repo_web_url
from .state import JobStore, atomic_write_text

FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n(.*)$", re.DOTALL)


def load_agent_instructions(plugin_root: Path, agent_name: str) -> str:
    """Load an agent prompt from `agents/<agent_name>.md` and inline its preloaded `rules/` skills."""
    agent_path = plugin_root / "agents" / f"{agent_name}.md"
    raw = agent_path.read_text(encoding="utf-8")
    skills: list[str] = []
    body = raw
    m = FRONTMATTER_RE.match(raw)
    if m:
        fm, body = m.group(1), m.group(2).strip()
        in_skills = False
        for line in fm.splitlines():
            if line.startswith("skills:"):
                in_skills = True
                continue
            if in_skills:
                if line.startswith("  -") or line.startswith("-"):
                    skill_name = line.split("-", 1)[1].strip()
                    if skill_name:
                        skills.append(skill_name)
                elif line.strip() and not line.startswith(" "):
                    in_skills = False

    sections = [body]
    for skill in skills:
        skill_file = plugin_root / "rules" / skill / "SKILL.md"
        if skill_file.is_file():
            s_raw = skill_file.read_text(encoding="utf-8")
            sm = FRONTMATTER_RE.match(s_raw)
            s_body = sm.group(2).strip() if sm else s_raw.strip()
            sections.append(f"\n\n---\n## Reference Rule: {skill}\n\n{s_body}")
    return "\n".join(sections)


def build_stage_prompt(plugin_root: Path, agent_name: str, task_context: str) -> str:
    instructions = load_agent_instructions(plugin_root, agent_name)
    return f"{instructions}\n\n---\n## Current Assignment\n\n{task_context}"


def ensure_worktree(cfg: FactoryConfig, branch: str, worktree: Path) -> None:
    """Ensure the job worktree exists on `branch` based on `origin/<base>`."""
    if worktree.is_dir():
        return
    fetch = subprocess.run(
        ["git", "-C", str(cfg.root), "fetch", "origin", cfg.base],
        capture_output=True,
        text=True,
    )
    if fetch.returncode != 0:
        raise FactoryError(f"git fetch origin {cfg.base} failed: {fetch.stderr.strip()}")
    chk = subprocess.run(
        ["git", "-C", str(cfg.root), "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
        capture_output=True,
        text=True,
    )
    if chk.returncode == 0:
        add = subprocess.run(
            ["git", "-C", str(cfg.root), "worktree", "add", str(worktree), branch],
            capture_output=True,
            text=True,
        )
    else:
        add = subprocess.run(
            ["git", "-C", str(cfg.root), "worktree", "add", "-b", branch, str(worktree), f"origin/{cfg.base}"],
            capture_output=True,
            text=True,
        )
    if add.returncode != 0:
        raise FactoryError(f"git worktree add failed for {worktree}: {add.stderr.strip()}")


def commit_and_open_design_pr(
    cfg: FactoryConfig, gh: GitHubClient, issue: int, design_wt: Path, design_branch: str, res: dict[str, Any]
) -> str:
    """Commit ADR (and optional GLOSSARY.md only if present) and open the design PR.

    Checks every git exit code and cleans up the design worktree on failure.
    """
    try:
        paths_to_add = ["docs/adr"]
        if (design_wt / "GLOSSARY.md").exists():
            paths_to_add.append("GLOSSARY.md")
        add = subprocess.run(
            ["git", "-C", str(design_wt), "add", *paths_to_add],
            capture_output=True,
            text=True,
        )
        if add.returncode != 0:
            raise FactoryError(f"git add failed in design worktree: {add.stderr.strip()}")
        diff = subprocess.run(
            ["git", "-C", str(design_wt), "diff", "--cached", "--quiet"],
            capture_output=True,
            text=True,
        )
        if diff.returncode == 0:
            raise FactoryError("designer reported outcome='adr' but staged no ADR files under docs/adr")

        title = f"ADR: {res['decision_title']}"
        commit = subprocess.run(
            ["git", "-C", str(design_wt), "commit", "-m", title],
            capture_output=True,
            text=True,
        )
        if commit.returncode != 0:
            raise FactoryError(f"git commit failed in design worktree: {commit.stderr.strip()}")

        push = subprocess.run(
            ["git", "-C", str(design_wt), "push", "-u", "origin", design_branch],
            capture_output=True,
            text=True,
        )
        if push.returncode != 0:
            raise FactoryError(f"git push failed in design worktree: {push.stderr.strip()}")

        repo_url = repo_web_url(cfg.root)
        body = (
            f"{res['summary']}\n\n"
            f"Issue: {format_issue_link(repo_url, issue)}\n"
            f"ADR: `{res.get('adr_path') or 'docs/adr/'}`\n\n"
            f"Refs #{issue}\n"
        )
        return gh.create_pr(head=design_branch, base=cfg.base, title=title, body=body, draft=False)
    except Exception:
        subprocess.run(["git", "-C", str(cfg.root), "worktree", "remove", "--force", str(design_wt)], capture_output=True)
        subprocess.run(["git", "-C", str(cfg.root), "branch", "-D", design_branch], capture_output=True)
        raise


def escalate_budget_exceeded(
    store: JobStore,
    gh: GitHubClient,
    issue: int,
    exc: Exception,
    *,
    tokens: dict[str, Any] | None = None,
) -> None:
    """Escalate BudgetExceeded across ANY non-terminal stage and record spent tokens."""
    state = store.load_job(issue)
    if state["stage"] in ("done", "rejected", "needs-human"):
        return
    tok_lines = ""
    if tokens:
        store.record_cost(issue, state["stage"], tokens, agents_delta=0)
        tok_lines = (
            f"\n- **Total tokens:** `{int(tokens.get('total_tokens', 0)):,}`\n"
            f"- **Input tokens:** `{int(tokens.get('input_tokens', 0)):,}`\n"
            f"- **Output tokens:** `{int(tokens.get('output_tokens', 0)):,}`\n"
            f"- **Cache read tokens:** `{int(tokens.get('cache_read_tokens', 0)):,}`\n"
        )
    repo_url = repo_web_url(store.cfg.root)
    atomic_write_text(
        store.job_dir(issue) / "escalation.md",
        f"# Budget Exceeded\n\nJob {format_issue_link(repo_url, issue)} hit its workflow budget during stage `{state['stage']}` (round {state['round']}): {exc}\n{tok_lines}",
    )
    store.move_stage(issue, "needs-human", source="factory", note=f"budget exceeded in {state['stage']}")
    gh.set_stage_label(issue, STAGE_TO_LABEL["needs-human"])
    if state.get("pr"):
        gh.comment_pr(int(state["pr"]), f"<!-- factory:budget -->\nFactory paused in `{state['stage']}`: budget exceeded ({exc}).")
