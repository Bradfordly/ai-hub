"""Dependency-aware issue DAG parser and topological readiness scheduler."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .github import issue_url, pr_url

# Strip fenced code blocks and inline code spans before scanning for dependency directives.
FENCED_CODE_RE = re.compile(r"```.*?```", re.DOTALL)
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")

# Matches phrases like:
#   Depends on #43
#   Depends on: #43, #44 and #45
#   Blocked by #12 & #15
#   Requires #7
#   After #3, #4
DEP_LINE_RE = re.compile(
    r"\b(?:depends\s+on|blocked\s+by|requires|after)\b\s*:?\s*((?:#\d+(?:\s*(?:,|&|\band\b)\s*)?)+)",
    re.IGNORECASE,
)
ISSUE_NUM_RE = re.compile(r"#(\d+)")


def parse_dependencies(text: str, self_issue: int | None = None) -> list[int]:
    """Extract sorted unique upstream issue numbers referenced as dependencies."""
    if not text:
        return []
    cleaned = FENCED_CODE_RE.sub("", text)
    cleaned = INLINE_CODE_RE.sub("", cleaned)
    deps: set[int] = set()
    for match in DEP_LINE_RE.finditer(cleaned):
        for num_match in ISSUE_NUM_RE.finditer(match.group(1)):
            n = int(num_match.group(1))
            if self_issue is None or n != self_issue:
                deps.add(n)
    return sorted(deps)


@dataclass
class IssueNode:
    number: int
    title: str
    state: str  # "OPEN" or "CLOSED"
    labels: list[str] = field(default_factory=list)
    depends_on: list[int] = field(default_factory=list)
    job_stage: str | None = None
    pr: int | None = None


@dataclass
class DependencyGraph:
    nodes: dict[int, IssueNode]
    closed_issues: set[int]
    repo_url: str | None = None

    def unmet_dependencies(self, issue: int) -> list[int]:
        node = self.nodes.get(issue)
        if not node:
            return []
        unmet: list[int] = []
        for dep in node.depends_on:
            if dep in self.closed_issues:
                continue
            dep_node = self.nodes.get(dep)
            if dep_node is not None and dep_node.state.upper() == "CLOSED":
                continue
            if dep_node is not None and dep_node.job_stage == "done":
                continue
            unmet.append(dep)
        return sorted(unmet)

    def detect_cycles(self) -> list[list[int]]:
        """Detect dependency cycles among known nodes."""
        visited: dict[int, int] = {}  # 0=unvisited, 1=visiting, 2=done
        stack: list[int] = []
        cycles: list[list[int]] = []

        def dfs(u: int) -> None:
            visited[u] = 1
            stack.append(u)
            node = self.nodes.get(u)
            if node:
                for v in node.depends_on:
                    if v not in self.nodes:
                        continue
                    state = visited.get(v, 0)
                    if state == 0:
                        dfs(v)
                    elif state == 1:
                        idx = stack.index(v)
                        cycles.append(stack[idx:] + [v])
            stack.pop()
            visited[u] = 2

        for num in sorted(self.nodes):
            if visited.get(num, 0) == 0:
                dfs(num)
        return cycles

    def ready_queue(self, active_or_existing: set[int], slots: int) -> list[int]:
        """Return up to `slots` queued open issues whose upstream dependencies are satisfied."""
        if slots <= 0:
            return []
        cycle_nodes = {n for cyc in self.detect_cycles() for n in cyc}
        ready: list[int] = []
        for num in sorted(self.nodes):
            node = self.nodes[num]
            if node.state.upper() != "OPEN":
                continue
            if num in active_or_existing:
                continue
            if num in cycle_nodes:
                continue
            if not self.unmet_dependencies(num):
                ready.append(num)
                if len(ready) >= slots:
                    break
        return ready

    def blocked_map(self) -> dict[int, list[int]]:
        out: dict[int, list[int]] = {}
        for num in sorted(self.nodes):
            node = self.nodes[num]
            if node.state.upper() != "OPEN":
                continue
            unmet = self.unmet_dependencies(num)
            if unmet:
                out[num] = unmet
        return out

    def to_dict(self) -> dict[str, Any]:
        """Serialize nodes and directed edges (upstream -> downstream) for CLI and UI Graph."""
        edges: list[dict[str, int]] = []
        nodes_out: list[dict[str, Any]] = []
        cycle_nodes = {n for cyc in self.detect_cycles() for n in cyc}
        for num in sorted(self.nodes):
            node = self.nodes[num]
            unmet = self.unmet_dependencies(num)
            for dep in node.depends_on:
                edges.append({"from": dep, "to": num})
            if node.state.upper() == "CLOSED" or node.job_stage == "done":
                status = "done"
            elif num in cycle_nodes:
                status = "cycle"
            elif node.job_stage:
                status = node.job_stage
            elif unmet:
                status = "blocked"
            else:
                status = "ready"
            nodes_out.append(
                {
                    "issue": num,
                    "title": node.title,
                    "state": node.state,
                    "labels": node.labels,
                    "depends_on": node.depends_on,
                    "unmet": unmet,
                    "job_stage": node.job_stage,
                    "status": status,
                    "issue_url": issue_url(self.repo_url, num),
                    "pr_url": pr_url(self.repo_url, node.pr) if node.pr is not None else None,
                }
            )
        return {
            "nodes": nodes_out,
            "edges": edges,
            "cycles": self.detect_cycles(),
        }


def build_dag(
    issues: list[dict[str, Any]],
    *,
    closed_issues: set[int] | None = None,
    job_stages: dict[int, str] | None = None,
    job_prs: dict[int, int | None] | None = None,
    repo_url: str | None = None,
) -> DependencyGraph:
    """Build a DependencyGraph from GitHub issue dicts.

    Each issue dict may include ``number``, ``title``, ``state``, ``body``, ``labels``,
    and optional ``blocked_by`` (from GitHub GraphQL issue relationships).
    """
    closed = set(closed_issues or set())
    stages = job_stages or {}
    prs = job_prs or {}
    nodes: dict[int, IssueNode] = {}
    for raw in issues:
        num = int(raw["number"])
        state = str(raw.get("state", "OPEN")).upper()
        if state == "CLOSED":
            closed.add(num)
        body_deps = parse_dependencies(str(raw.get("body", "")), self_issue=num)
        gh_deps = [int(x) for x in (raw.get("blocked_by") or []) if int(x) != num]
        deps = sorted(set(body_deps) | set(gh_deps))
        labels = [
            lbl["name"] if isinstance(lbl, dict) else str(lbl)
            for lbl in (raw.get("labels") or [])
        ]
        nodes[num] = IssueNode(
            number=num,
            title=str(raw.get("title", f"Issue #{num}")),
            state=state,
            labels=labels,
            depends_on=deps,
            job_stage=stages.get(num),
            pr=prs.get(num),
        )
    return DependencyGraph(nodes=nodes, closed_issues=closed, repo_url=repo_url)
