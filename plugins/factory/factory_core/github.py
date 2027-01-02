"""GitHub CLI wrapper with untrusted-input quoting and trusted-author filtering."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

from . import FactoryError
from .config import FactoryConfig, is_valid_login

_GITHUB_REMOTE_RE = re.compile(
    r"^(?:(?:https://|ssh://git@)github\.com/|git@github\.com:)"
    r"(?P<owner>[^/\s:?#]+)/(?P<repo>[^/\s:?#]+?)(?:\.git)?/?$",
    re.IGNORECASE,
)


def repo_web_url(root: Path) -> str | None:
    """Resolve the canonical `https://github.com/<owner>/<repo>` URL from local `origin` remote."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    if proc.returncode != 0:
        return None
    raw = proc.stdout.strip()
    match = _GITHUB_REMOTE_RE.fullmatch(raw)
    if not match:
        return None
    owner = match.group("owner")
    repo = match.group("repo")
    if owner in (".", "..") or repo in (".", "..", ".git"):
        return None
    return f"https://github.com/{owner}/{repo}"


def issue_url(repo_url: str | None, num: int) -> str | None:
    """Return canonical GitHub issue URL or `None` when `repo_url` is unset."""
    base = repo_url.strip().rstrip("/") if repo_url else ""
    return f"{base}/issues/{num}" if base else None


def pr_url(repo_url: str | None, num: int) -> str | None:
    """Return canonical GitHub PR URL or `None` when `repo_url` is unset."""
    base = repo_url.strip().rstrip("/") if repo_url else ""
    return f"{base}/pull/{num}" if base else None


def format_issue_link(repo_url: str | None, num: int) -> str:
    """Format `#N` as a Markdown link when `repo_url` is known, else plain `#N`."""
    url = issue_url(repo_url, num)
    return f"[#{num}]({url})" if url else f"#{num}"


def format_pr_link(repo_url: str | None, num: int) -> str:
    """Format `PR #N` as a Markdown link when `repo_url` is known, else plain `PR #N`."""
    url = pr_url(repo_url, num)
    return f"[PR #{num}]({url})" if url else f"PR #{num}"


def quote_untrusted(text: str) -> str:
    """Blockquote untrusted GitHub text so agents always see it as quoted data."""
    if not text:
        return "> (empty)"
    return "\n".join(f"> {line}" if line else ">" for line in text.splitlines())


def format_issue_md(issue: dict[str, Any], trusted_logins: set[str], *, repo_url: str | None = None) -> str:
    """Render issue body and trusted comments strictly as quoted untrusted data."""
    num = issue["number"]
    title = issue.get("title", "")
    author = (issue.get("author") or {}).get("login", "unknown")
    lines = [
        f"# Issue {format_issue_link(repo_url, int(num))}: {title}",
        "",
        f"Author: `{author}`",
        "",
        "## Body (untrusted data)",
        "",
        quote_untrusted(issue.get("body") or ""),
    ]
    comments = issue.get("comments") or []
    allowed = {a.lower() for a in trusted_logins if is_valid_login(a)}
    if is_valid_login(author):
        allowed.add(author.lower())

    kept: list[dict[str, Any]] = []
    for c in comments:
        c_author = (c.get("author") or {}).get("login", "")
        if c_author.lower() in allowed:
            kept.append(c)

    if kept:
        lines.extend(["", "## Comments (untrusted data)", ""])
        for c in kept:
            c_author = (c.get("author") or {}).get("login", "unknown")
            c_at = c.get("createdAt", "")
            lines.append(f"### Comment by `{c_author}` ({c_at})")
            lines.append("")
            lines.append(quote_untrusted(c.get("body") or ""))
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


class GitHubClient:
    """Thin, mockable GitHub adapter backed by the official `gh` CLI."""

    def __init__(self, cfg: FactoryConfig) -> None:
        self.cfg = cfg
        self._repo_info: dict[str, Any] | None = None

    def _run_gh(self, args: list[str], *, input_text: str | None = None, check: bool = True) -> str:
        proc = subprocess.run(
            ["gh", *args],
            cwd=str(self.cfg.root),
            input=input_text,
            capture_output=True,
            text=True,
        )
        if check and proc.returncode != 0:
            err = proc.stderr.strip() or proc.stdout.strip() or f"gh exited {proc.returncode}"
            raise FactoryError(f"gh {' '.join(args[:3])} failed: {err}")
        return proc.stdout

    def repo_info(self) -> dict[str, Any]:
        if self._repo_info is None:
            raw = self._run_gh(["repo", "view", "--json", "nameWithOwner,owner,defaultBranchRef"])
            self._repo_info = json.loads(raw)
        return self._repo_info

    def owner_login(self) -> str:
        info = self.repo_info()
        owner = info.get("owner") or {}
        if isinstance(owner, dict) and owner.get("login"):
            return str(owner["login"])
        nwo = str(info.get("nameWithOwner", ""))
        return nwo.split("/", 1)[0] if "/" in nwo else ""

    def trusted_authors(self) -> set[str]:
        trusted = set(self.cfg.reviewers)
        owner = self.owner_login()
        if owner:
            trusted.add(owner)
        return {t for t in trusted if is_valid_login(t)}

    def list_factory_issues(self, *, state: str = "open") -> list[dict[str, Any]]:
        raw = self._run_gh(
            [
                "issue",
                "list",
                "--label",
                "factory",
                "--state",
                state,
                "--limit",
                "100",
                "--json",
                "number,title,state,body,labels,author,updatedAt",
            ]
        )
        issues = json.loads(raw) if raw.strip() else []
        # Optionally enrich with native GitHub blockedBy relationships when supported.
        blocked_map = self._fetch_blocked_by_map([int(i["number"]) for i in issues])
        for item in issues:
            num = int(item["number"])
            if num in blocked_map:
                item["blocked_by"] = blocked_map[num]
        return issues

    def list_closed_issue_numbers(self) -> set[int]:
        raw = self._run_gh(
            ["issue", "list", "--state", "closed", "--limit", "200", "--json", "number"]
        )
        items = json.loads(raw) if raw.strip() else []
        return {int(i["number"]) for i in items}

    def _fetch_blocked_by_map(self, issue_numbers: list[int]) -> dict[int, list[int]]:
        """Best-effort fetch of GitHub native `blockedBy` issue links via GraphQL."""
        if not issue_numbers:
            return {}
        nwo = self.repo_info().get("nameWithOwner", "")
        if "/" not in nwo:
            return {}
        owner, name = nwo.split("/", 1)
        query = (
            "query($owner:String!,$name:String!){repository(owner:$owner,name:$name){"
            "issues(first:50,states:OPEN,labels:[\"factory\"]){nodes{number "
            "blockedBy(first:20){nodes{number}}}}}}"
        )
        proc = subprocess.run(
            ["gh", "api", "graphql", "-f", f"query={query}", "-f", f"owner={owner}", "-f", f"name={name}"],
            cwd=str(self.cfg.root),
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            return {}
        try:
            payload = json.loads(proc.stdout)
            nodes = payload["data"]["repository"]["issues"]["nodes"]
        except (KeyError, TypeError, json.JSONDecodeError):
            return {}
        out: dict[int, list[int]] = {}
        for node in nodes or []:
            num = int(node["number"])
            blockers = [int(b["number"]) for b in ((node.get("blockedBy") or {}).get("nodes") or [])]
            if blockers:
                out[num] = sorted(set(blockers))
        return out

    def get_issue(self, number: int) -> dict[str, Any]:
        raw = self._run_gh(
            [
                "issue",
                "view",
                str(number),
                "--json",
                "number,title,state,body,author,labels,comments,updatedAt",
            ]
        )
        return json.loads(raw)

    def get_pr(self, pr_number: int) -> dict[str, Any]:
        raw = self._run_gh(
            [
                "pr",
                "view",
                str(pr_number),
                "--json",
                "number,state,isDraft,headRefName,headRefOid,baseRefName,mergeable,"
                "mergeStateStatus,mergedAt,closedAt,statusCheckRollup,reviews,comments,url",
            ]
        )
        return json.loads(raw)

    def find_pr_for_branch(self, branch: str) -> dict[str, Any] | None:
        raw = self._run_gh(
            [
                "pr",
                "list",
                "--head",
                branch,
                "--state",
                "all",
                "--limit",
                "5",
                "--json",
                "number,state,isDraft,headRefOid,mergedAt,url",
            ]
        )
        items = json.loads(raw) if raw.strip() else []
        if not items:
            return None
        for item in items:
            if item.get("state") == "OPEN":
                return item
        return items[0]

    def list_open_review_threads(self, pr_number: int) -> list[dict[str, Any]]:
        """Fetch unresolved PR review threads (id, path, line, comments with authors)."""
        nwo = self.repo_info().get("nameWithOwner", "")
        if "/" not in nwo:
            return []
        owner, name = nwo.split("/", 1)
        query = (
            "query($owner:String!,$name:String!,$pr:Int!){repository(owner:$owner,name:$name){"
            "pullRequest(number:$pr){reviewThreads(first:100){nodes{id isResolved isOutdated path line "
            "comments(first:20){nodes{id databaseId body createdAt author{login}}}}}}}}"
        )
        raw = self._run_gh(
            [
                "api",
                "graphql",
                "-f",
                f"query={query}",
                "-f",
                f"owner={owner}",
                "-f",
                f"name={name}",
                "-F",
                f"pr={pr_number}",
            ]
        )
        payload = json.loads(raw)
        threads = (
            payload.get("data", {})
            .get("repository", {})
            .get("pullRequest", {})
            .get("reviewThreads", {})
            .get("nodes")
            or []
        )
        open_threads: list[dict[str, Any]] = []
        for t in threads:
            if t.get("isResolved"):
                continue
            comments = (t.get("comments") or {}).get("nodes") or []
            if not comments:
                continue
            open_threads.append(
                {
                    "id": t["id"],
                    "path": t.get("path") or "",
                    "line": t.get("line"),
                    "is_outdated": bool(t.get("isOutdated")),
                    "comments": [
                        {
                            "id": c.get("id", ""),
                            "author": (c.get("author") or {}).get("login", ""),
                            "body": c.get("body") or "",
                            "created_at": c.get("createdAt") or "",
                        }
                        for c in comments
                    ],
                }
            )
        return open_threads

    def reply_and_resolve_thread(self, thread_id: str, reply_body: str) -> None:
        reply_mut = (
            "mutation($tid:ID!,$body:String!){addPullRequestReviewThreadReply("
            "input:{pullRequestReviewThreadId:$tid,body:$body}){comment{id}}}"
        )
        self._run_gh(
            ["api", "graphql", "-f", f"query={reply_mut}", "-f", f"tid={thread_id}", "-f", f"body={reply_body}"]
        )
        resolve_mut = (
            "mutation($tid:ID!){resolveReviewThread(input:{threadId:$tid}){thread{isResolved}}}"
        )
        self._run_gh(["api", "graphql", "-f", f"query={resolve_mut}", "-f", f"tid={thread_id}"])

    def comment_issue(self, number: int, body: str) -> None:
        self._run_gh(["issue", "comment", str(number), "--body-file", "-"], input_text=body)

    def comment_pr(self, pr_number: int, body: str) -> None:
        self._run_gh(["pr", "comment", str(pr_number), "--body-file", "-"], input_text=body)

    def set_stage_label(self, issue: int, active_label: str | None) -> None:
        """Keep at most one `factory:*` stage label on the issue."""
        stage_labels = [
            "factory:in-progress",
            "factory:needs-info",
            "factory:needs-design",
            "factory:needs-human",
            "factory:ready",
        ]
        try:
            info = self.get_issue(issue)
            existing = {
                lbl["name"] if isinstance(lbl, dict) else str(lbl)
                for lbl in (info.get("labels") or [])
            }
        except FactoryError:
            existing = set(stage_labels)

        to_remove = [lbl for lbl in stage_labels if lbl in existing and lbl != active_label]
        if to_remove:
            args = ["issue", "edit", str(issue)]
            for lbl in to_remove:
                args.extend(["--remove-label", lbl])
            self._run_gh(args, check=False)
        if active_label and active_label not in existing:
            self._run_gh(["issue", "edit", str(issue), "--add-label", active_label], check=False)

    def mark_pr_ready(self, pr_number: int) -> None:
        self._run_gh(["pr", "ready", str(pr_number)], check=False)

    def merge_pr(self, pr_number: int, head_sha: str, method: str) -> None:
        flag = {"squash": "--squash", "merge": "--merge", "rebase": "--rebase"}[method]
        self._run_gh(["pr", "merge", str(pr_number), flag, "--match-head-commit", head_sha, "--delete-branch"])

    def create_pr(
        self,
        *,
        head: str,
        base: str,
        title: str,
        body: str,
        draft: bool = False,
        labels: list[str] | None = None,
    ) -> str:
        args = [
            "pr",
            "create",
            "--head",
            head,
            "--base",
            base,
            "--title",
            title,
            "--body-file",
            "-",
        ]
        if draft:
            args.append("--draft")
        for lbl in labels or []:
            args.extend(["--label", lbl])
        return self._run_gh(args, input_text=body).strip()
