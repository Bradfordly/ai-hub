"""Antigravity MCP App server for Software Factory v2 (pure Python stdlib).

Implements MCP JSON-RPC 2.0 over stdio plus SEP-1865 / Antigravity MCP Apps:
- Resource `ui://factory/app.html` (`text/html;profile=mcp-app`)
- Tool `open_factory_board` with `aux_pane` and `global` entrypoints
- App-only tools (`visibility: ["app"]`) for live snapshots, full untruncated
  job detail drawers, GitHub DAG refreshes, and post-merge reaping.
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from factory_core import FactoryError, VERSION  # noqa: E402
from factory_core.config import load_config  # noqa: E402
from factory_core.engine import build_repo_dag, summarize_repo  # noqa: E402
from factory_core.github import GitHubClient, issue_url, pr_url, repo_web_url  # noqa: E402
from factory_core.reaper import reap_workspace  # noqa: E402
from factory_core.state import JobStore, atomic_write_json, utc_now  # noqa: E402
from factory_core.workflow_helpers import FRONTMATTER_RE  # noqa: E402

APP_URI = "ui://factory/app.html"
APP_MIME = "text/html;profile=mcp-app"

FACTORY_ROSTER = [
    {"name": "factory-intake", "stage": "intake", "role": "Issue Triage"},
    {"name": "factory-designer", "stage": "design", "role": "Architecture ADR"},
    {"name": "factory-spec", "stage": "spec", "role": "Acceptance Spec"},
    {"name": "factory-builder", "stage": "build", "role": "TDD Implementation"},
    {"name": "factory-code-reviewer", "stage": "review", "role": "Code Review"},
    {"name": "factory-security-reviewer", "stage": "review", "role": "Security Review"},
    {"name": "factory-triage", "stage": "triage", "role": "CI Bot Triage"},
    {"name": "factory-approver", "stage": "decide", "role": "Merge Approver"},
    {"name": "factory-retro", "stage": "retro", "role": "Evidence Retro"},
]

_ROSTER_BY_NAME: dict[str, dict[str, str]] = {entry["name"]: entry for entry in FACTORY_ROSTER}

_EVENT_TYPE_TO_AGENT: dict[str, tuple[str, str]] = {
    "intake_recorded": ("factory-intake", "intake"),
    "spec_recorded": ("factory-spec", "spec"),
    "approver_recorded": ("factory-approver", "decide"),
    "triage_completed": ("factory-triage", "triage"),
    "retro_pr_opened": ("factory-retro", "retro"),
}

_REVIEW_LENS_TO_AGENT: dict[str, str] = {
    "code": "factory-code-reviewer",
    "security": "factory-security-reviewer",
}


def _safe_int(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, int):
        return value if value >= 0 else 0
    text = str(value).strip()
    return int(text) if text.isdigit() else 0


def _stage_model_key(stage: str) -> str:
    return "approver" if stage == "decide" else stage


def _aggregate_stage_costs(costs: list[dict[str, Any]]) -> tuple[dict[str, int], dict[str, int]]:
    tokens_by_stage: dict[str, int] = {}
    runs_by_stage: dict[str, int] = {}
    for cost in costs:
        by_stage = cost.get("by_stage") if isinstance(cost, dict) else None
        if not isinstance(by_stage, dict):
            continue
        for st_key, stats in by_stage.items():
            if not isinstance(stats, dict):
                continue
            tokens_by_stage[st_key] = tokens_by_stage.get(st_key, 0) + _safe_int(stats.get("total_tokens"))
            runs_by_stage[st_key] = runs_by_stage.get(st_key, 0) + _safe_int(stats.get("runs"))
    return tokens_by_stage, runs_by_stage


def _strip_yaml_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def _parse_agent_profile(agent_name: str) -> dict[str, Any]:
    """Parse an agent's YAML frontmatter and raw Markdown instructions using stdlib only."""
    agent_path = PLUGIN_ROOT / "agents" / f"{agent_name}.md"
    if not agent_path.is_file():
        raise FactoryError(f"agent profile not found for {agent_name!r}")
    raw = agent_path.read_text(encoding="utf-8")
    fm = ""
    body = raw.strip()
    match = FRONTMATTER_RE.match(raw)
    if match:
        fm, body = match.group(1), match.group(2).strip()

    scalars: dict[str, str] = {}
    skills: list[str] = []
    in_skills = False
    for line in fm.splitlines():
        if in_skills:
            if line.startswith("  -") or line.startswith("-"):
                skill_name = _strip_yaml_quotes(line.split("-", 1)[1].strip())
                if skill_name:
                    skills.append(skill_name)
                continue
            if line.strip() and not line.startswith(" "):
                in_skills = False
            else:
                continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if line.startswith("skills:"):
            rest = line.split(":", 1)[1].strip()
            if not rest:
                in_skills = True
            continue
        if not line.startswith(" ") and ":" in line:
            key, val = line.split(":", 1)
            key = key.strip()
            if key in ("name", "description", "model"):
                scalars[key] = _strip_yaml_quotes(val.strip())

    return {
        "description": scalars.get("description", ""),
        "default_model": scalars.get("model", ""),
        "skills": skills,
        "instructions_md": body,
    }


def _parse_events_file(path: Path) -> list[dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    events: list[dict[str, Any]] = []
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            events.append(obj)
    return events


def _read_full_events(store: JobStore) -> list[dict[str, Any]]:
    """Read full repo-level events.jsonl, falling back to per-job logs only if absent."""
    if store.repo_events_path.is_file():
        return _parse_events_file(store.repo_events_path)
    events: list[dict[str, Any]] = []
    for num in store.list_issue_numbers():
        per_job = store.job_dir(num) / "events.jsonl"
        if per_job.is_file():
            events.extend(_parse_events_file(per_job))
    return events


def _job_urls(
    repo_url: str | None,
    issue_num: int,
    state: dict[str, Any] | None,
) -> tuple[str, str | None, int | None, str | None]:
    title = str(state.get("title") or "") if state else ""
    i_url = issue_url(repo_url, issue_num) if (repo_url and issue_num > 0) else None
    raw_pr = _safe_int(state.get("pr")) if state else 0
    pr_num = raw_pr if raw_pr > 0 else None
    p_url = pr_url(repo_url, pr_num) if (repo_url and pr_num is not None) else None
    return title, i_url, pr_num, p_url


def _event_to_history_entry(ev: dict[str, Any], agent_name: str, default_stage: str) -> dict[str, Any] | None:
    ev_type = str(ev.get("type") or "")
    if ev_type == "agent_status":
        if ev.get("agent") != agent_name:
            return None
        status = str(ev.get("status") or "")
        if status == "working":
            return None
        return {
            "ts": str(ev.get("ts") or ""),
            "issue": _safe_int(ev.get("issue")),
            "round": _safe_int(ev.get("round")),
            "stage": str(ev.get("stage") or default_stage),
            "result": status,
            "model": str(ev.get("model") or ""),
            "note": str(ev.get("detail") or ""),
            "event": "agent_status",
        }

    if ev_type == "review_completed":
        lens = str(ev.get("lens") or "")
        mapped_agent = _REVIEW_LENS_TO_AGENT.get(lens)
        if mapped_agent != agent_name:
            return None
        blocking = _safe_int(ev.get("blocking_count"))
        advisory = _safe_int(ev.get("advisory_count"))
        return {
            "ts": str(ev.get("ts") or ""),
            "issue": _safe_int(ev.get("issue")),
            "round": _safe_int(ev.get("round")),
            "stage": "review",
            "result": "pass" if ev.get("passed") else "fail",
            "model": str(ev.get("model") or ""),
            "note": f"blocking={blocking} advisory={advisory}",
            "event": "review_completed",
        }

    mapped = _EVENT_TYPE_TO_AGENT.get(ev_type)
    if not mapped or mapped[0] != agent_name:
        return None

    stage = mapped[1]
    result = ""
    note = ""
    if ev_type == "intake_recorded":
        result = str(ev.get("decision") or ev.get("risk") or "")
        parts: list[str] = []
        if ev.get("risk"):
            parts.append(f"risk={ev['risk']}")
        surfaces = ev.get("surfaces")
        if isinstance(surfaces, list) and surfaces:
            parts.append(f"surfaces={','.join(str(s) for s in surfaces)}")
        note = " ".join(parts)
    elif ev_type == "spec_recorded":
        result = "recorded"
        if "criteria_count" in ev:
            note = f"criteria={_safe_int(ev.get('criteria_count'))}"
    elif ev_type == "approver_recorded":
        result = str(ev.get("decision") or "")
        triggers = ev.get("triggers")
        trigger_count = len(triggers) if isinstance(triggers, list) else 0
        parts = [f"triggers={trigger_count}"]
        if ev.get("risk_override"):
            parts.append(f"risk_override={ev['risk_override']}")
        note = " ".join(parts)
    elif ev_type == "triage_completed":
        result = (
            f"fix={_safe_int(ev.get('fixes'))},"
            f"resolve={_safe_int(ev.get('resolved'))},"
            f"ask={_safe_int(ev.get('asks'))}"
        )
    elif ev_type == "retro_pr_opened":
        result = "pr-opened"
        note = f"count={_safe_int(ev.get('count'))} {ev.get('pr_url') or ''}".strip()

    return {
        "ts": str(ev.get("ts") or ""),
        "issue": _safe_int(ev.get("issue")),
        "round": _safe_int(ev.get("round")),
        "stage": stage,
        "result": result,
        "model": str(ev.get("model") or ""),
        "note": note,
        "event": ev_type,
    }


def _ledger_to_history_entry(row: dict[str, str], agent_name: str, default_stage: str) -> dict[str, Any] | None:
    ev_name = str(row.get("event") or "").strip()
    source = str(row.get("source") or "").strip()
    if ev_name == "finding" or source != agent_name:
        return None
    return {
        "ts": str(row.get("time") or ""),
        "issue": _safe_int(row.get("job")),
        "round": _safe_int(row.get("round")),
        "stage": default_stage,
        "result": str(row.get("result") or ""),
        "model": str(row.get("model") or ""),
        "note": str(row.get("note") or ""),
        "event": f"ledger:{ev_name or 'event'}",
    }


def discover_factory_repos(search_roots: list[Path] | None = None) -> list[Path]:
    """Find main git checkouts containing `.factory/config` (skips linked worktrees)."""
    roots = list(search_roots or [])
    env_roots = os.environ.get("FACTORY_WORKSPACE_ROOTS", "")
    if env_roots and not roots:
        roots = [Path(p).expanduser().resolve() for p in env_roots.split(os.pathsep) if p.strip()]
    if not roots:
        candidates = [Path.cwd().resolve(), Path.home() / "code"]
        roots = [p for p in candidates if p.is_dir()]

    found: dict[Path, Path] = {}
    for root in roots:
        # Direct repo check
        if (root / ".factory" / "config").is_file() and (root / ".git").is_dir():
            found[root.resolve()] = root.resolve()
            continue
        # Bounded depth walk (max depth 3, e.g. ~/code/github.com/<owner>/<repo>)
        for depth_glob in (".factory/config", "*/.factory/config", "*/*/.factory/config", "*/*/*/.factory/config"):
            for cfg_file in root.glob(depth_glob):
                repo_dir = cfg_file.parent.parent.resolve()
                # Main checkout has a `.git/` directory; linked worktrees have a `.git` file.
                if (repo_dir / ".git").is_dir():
                    found[repo_dir] = repo_dir
    return sorted(found.values(), key=lambda p: p.name.lower())


def _load_cached_dag(jobs_dir: Path) -> dict[str, Any] | None:
    cache = jobs_dir / "dag-cache.json"
    if not cache.is_file():
        return None
    try:
        return json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _synthesize_board_events(summary: dict[str, Any], store: JobStore) -> list[dict[str, Any]]:
    """Return structured events from events.jsonl, falling back to ledger.tsv for v1 repos."""
    events = list(summary.get("events") or [])
    if events:
        return events[-100:]
    ledger_rows = store.read_ledger()[-100:]
    synthesized: list[dict[str, Any]] = []
    for r in ledger_rows:
        synthesized.append(
            {
                "ts": r.get("time", ""),
                "repo": summary["repo"],
                "issue": int(r["job"]) if str(r.get("job", "")).isdigit() else 0,
                "type": f"ledger:{r.get('event', 'event')}",
                "round": int(r["round"]) if str(r.get("round", "")).isdigit() else 0,
                "subject": r.get("subject", ""),
                "result": r.get("result", ""),
                "source": r.get("source", ""),
                "model": r.get("model", ""),
                "note": r.get("note", ""),
            }
        )
    return synthesized


def _normalize_dag_urls(
    dag_data: dict[str, Any] | None,
    repo_url: str | None,
    jobs: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Backfill `issue_url` and `pr_url` on cached DAG nodes (or clear them for local-only repos)."""
    if not isinstance(dag_data, dict):
        return dag_data
    nodes = dag_data.get("nodes")
    if not isinstance(nodes, list):
        return dag_data
    jobs_by_issue = {int(j["issue"]): j for j in jobs if "issue" in j}
    normalized: list[dict[str, Any]] = []
    for n in nodes:
        if not isinstance(n, dict):
            normalized.append(n)
            continue
        item = dict(n)
        if not repo_url:
            item["issue_url"] = None
            item["pr_url"] = None
        else:
            raw_issue = item.get("issue")
            issue_num = (
                int(raw_issue)
                if raw_issue is not None and not isinstance(raw_issue, bool) and str(raw_issue).isdigit() and int(raw_issue) > 0
                else None
            )
            existing_issue_url = str(item.get("issue_url") or "").strip()
            item["issue_url"] = existing_issue_url or (issue_url(repo_url, issue_num) if issue_num is not None else None)

            existing_pr_url = str(item.get("pr_url") or "").strip()
            matching_job = jobs_by_issue.get(issue_num) if issue_num is not None else None
            raw_pr = item.get("pr")
            pr_num = (
                int(raw_pr)
                if raw_pr is not None and not isinstance(raw_pr, bool) and str(raw_pr).isdigit() and int(raw_pr) > 0
                else None
            )
            item["pr_url"] = (
                existing_pr_url
                or (matching_job.get("pr_url") if matching_job else None)
                or (pr_url(repo_url, pr_num) if pr_num is not None else None)
            )
        normalized.append(item)
    return {**dag_data, "nodes": normalized}


def _build_members_roster(summary: dict[str, Any]) -> list[dict[str, Any]]:
    cfg_models = (summary.get("config") or {}).get("models") or {}
    jobs = summary.get("jobs") or []
    events = summary.get("events") or []

    active_by_agent: dict[str, dict[str, Any]] = {}
    for j in jobs:
        aa = j.get("active_agent")
        if isinstance(aa, dict) and aa.get("name"):
            active_by_agent[aa["name"]] = {
                "issue": j["issue"],
                "title": j.get("title", ""),
                "stage": j.get("stage", ""),
                "round": j.get("round", 0),
                "status": aa.get("status", "working"),
                "updated_at": aa.get("updated_at", ""),
                "issue_url": j.get("issue_url"),
                "pr_url": j.get("pr_url"),
            }

    last_event_by_agent: dict[str, dict[str, Any]] = {}
    for ev in events:
        name = ev.get("agent") or ev.get("source")
        if name:
            last_event_by_agent[str(name)] = ev

    # Aggregate tokens per stage across jobs
    tokens_by_stage, runs_by_stage = _aggregate_stage_costs([j.get("cost") or {} for j in jobs])

    members: list[dict[str, Any]] = []
    for entry in FACTORY_ROSTER:
        name = entry["name"]
        stage = entry["stage"]
        model_key = _stage_model_key(stage)
        active = active_by_agent.get(name)
        last_ev = last_event_by_agent.get(name)
        members.append(
            {
                "name": name,
                "role": entry["role"],
                "stage": stage,
                "model": cfg_models.get(model_key, "pro"),
                "status": active["status"] if active else "idle",
                "active_job": active,
                "last_seen": (active or {}).get("updated_at") or (last_ev or {}).get("ts") or "",
                "total_tokens": tokens_by_stage.get(model_key, 0),
                "runs": runs_by_stage.get(model_key, 0),
            }
        )
    return members


def build_repo_snapshot(repo_path: Path, *, refresh_dag: bool = False) -> dict[str, Any]:
    cfg = load_config(repo_path)
    store = JobStore(cfg)
    summary = summarize_repo(cfg, store, gh=None)
    dag_data = _load_cached_dag(cfg.jobs_dir)
    if refresh_dag:
        gh = GitHubClient(cfg)
        dag_data = build_repo_dag(cfg, store, gh).to_dict()
        dag_data["refreshed_at"] = utc_now()
        atomic_write_json(cfg.jobs_dir / "dag-cache.json", dag_data)
    dag_data = _normalize_dag_urls(dag_data, summary.get("repo_url"), summary["jobs"])
    events = _synthesize_board_events(summary, store)
    summary["events"] = events
    summary["dag"] = dag_data
    summary["members"] = _build_members_roster(summary)
    summary["needs_attention"] = [
        {
            "issue": j["issue"],
            "title": j.get("title", ""),
            "stage": j["stage"],
            "pr": j.get("pr"),
            "round": j.get("round", 0),
            "risk": j.get("risk"),
            "issue_url": j.get("issue_url"),
            "pr_url": j.get("pr_url"),
            "has_escalation": (store.job_dir(int(j["issue"])) / "escalation.md").is_file(),
            "has_decision": (store.job_dir(int(j["issue"])) / "decision.md").is_file(),
        }
        for j in summary["jobs"]
        if j["stage"] in ("needs-human", "needs-info", "design", "ready")
    ]
    return summary


def build_workspace_snapshot(
    selected_repo: str | None = None,
    *,
    search_roots: list[Path] | None = None,
    refresh_dag: bool = False,
) -> dict[str, Any]:
    repos = discover_factory_repos(search_roots)
    if selected_repo:
        sel = Path(selected_repo).expanduser().resolve()
        if sel not in repos and (sel / ".factory" / "config").is_file():
            repos.insert(0, sel)

    repo_summaries: list[dict[str, Any]] = []
    errors: list[str] = []
    for r in repos:
        try:
            do_dag = refresh_dag and (selected_repo is None or Path(selected_repo).resolve() == r)
            repo_summaries.append(build_repo_snapshot(r, refresh_dag=do_dag))
        except Exception as exc:
            errors.append(f"{r.name}: {exc}")

    active_repo = None
    if selected_repo:
        for rs in repo_summaries:
            if rs["root"] == str(Path(selected_repo).expanduser().resolve()) or rs["repo"] == selected_repo:
                active_repo = rs["root"]
                break
    if active_repo is None and repo_summaries:
        active_repo = repo_summaries[0]["root"]

    return {
        "version": VERSION,
        "generated_at": utc_now(),
        "active_repo": active_repo,
        "repos": repo_summaries,
        "errors": errors,
    }


def get_job_detail(repo_path: str, issue: int) -> dict[str, Any]:
    """Return full, untruncated job artifacts for the detail drawer."""
    cfg = load_config(repo_path)
    store = JobStore(cfg)
    state = store.load_job(issue)
    jdir = store.job_dir(issue)

    def _read_opt(p: Path) -> str | None:
        return p.read_text(encoding="utf-8") if p.is_file() else None

    rounds: list[dict[str, Any]] = []
    for rdir in sorted(jdir.glob("round-*"), key=lambda p: int(p.name.split("-")[1]) if p.name.split("-")[1].isdigit() else 0):
        rounds.append(
            {
                "name": rdir.name,
                "feedback_md": _read_opt(rdir / "feedback.md"),
                "checks_md": _read_opt(rdir / "checks.md"),
                "review_code_md": _read_opt(rdir / "review-code.md"),
                "review_security_md": _read_opt(rdir / "review-security.md"),
                "review_ui_md": _read_opt(rdir / "review-ui.md"),
                "comments_md": _read_opt(rdir / "comments.md"),
                "triage_json": json.loads((rdir / "triage.json").read_text(encoding="utf-8"))
                if (rdir / "triage.json").is_file()
                else None,
            }
        )

    repo_url = repo_web_url(cfg.root)
    pr = state.get("pr")
    return {
        "repo": cfg.root.name,
        "repo_url": repo_url,
        "root": str(cfg.root),
        "issue_url": issue_url(repo_url, int(state["issue"])),
        "pr_url": pr_url(repo_url, int(pr)) if pr else None,
        "state": state,
        "cost": store.load_cost(issue),
        "findings": store.list_findings(issue),
        "events": store.read_events(issue=issue, limit=100),
        "artifacts": {
            "issue_md": _read_opt(jdir / "issue.md"),
            "intake_md": _read_opt(jdir / "intake.md"),
            "spec_md": _read_opt(jdir / "spec.md"),
            "build_md": _read_opt(jdir / "build.md"),
            "decision_md": _read_opt(jdir / "decision.md"),
            "escalation_md": _read_opt(jdir / "escalation.md"),
        },
        "rounds": rounds,
    }


def get_member_detail(repo_path: str | Path, agent_name: str) -> dict[str, Any]:
    """Return a factory member's parsed profile, active tasks, task history, and aggregate metrics."""
    if not isinstance(agent_name, str) or agent_name not in _ROSTER_BY_NAME:
        raise FactoryError(f"unknown factory agent: {agent_name!r}")

    cfg = load_config(repo_path)
    store = JobStore(cfg)
    repo_url = repo_web_url(cfg.root)
    roster = _ROSTER_BY_NAME[agent_name]
    stage = roster["stage"]
    model_key = _stage_model_key(stage)
    profile = _parse_agent_profile(agent_name)

    states_by_issue: dict[int, dict[str, Any]] = {}
    costs: list[dict[str, Any]] = []
    for num in store.list_issue_numbers():
        try:
            states_by_issue[num] = store.load_job(num)
        except (FactoryError, OSError, json.JSONDecodeError):
            pass
        try:
            costs.append(store.load_cost(num))
        except (OSError, json.JSONDecodeError):
            pass

    tokens_by_stage, runs_by_stage = _aggregate_stage_costs(costs)
    all_events = _read_full_events(store)

    latest_detail_by_issue: dict[int, tuple[str, int, str]] = {}
    raw_history: list[dict[str, Any]] = []
    for idx, ev in enumerate(all_events):
        if ev.get("type") == "agent_status" and ev.get("agent") == agent_name:
            issue_num = _safe_int(ev.get("issue"))
            if issue_num > 0:
                candidate = (str(ev.get("ts") or ""), idx, str(ev.get("detail") or ""))
                prev = latest_detail_by_issue.get(issue_num)
                if prev is None or (candidate[0], candidate[1]) >= (prev[0], prev[1]):
                    latest_detail_by_issue[issue_num] = candidate
        entry = _event_to_history_entry(ev, agent_name, stage)
        if entry is not None:
            raw_history.append(entry)

    for row in store.read_ledger():
        entry = _ledger_to_history_entry(row, agent_name, stage)
        if entry is not None:
            raw_history.append(entry)

    active_tasks: list[dict[str, Any]] = []
    for issue_num, st in states_by_issue.items():
        aa = st.get("active_agent")
        if not isinstance(aa, dict) or aa.get("name") != agent_name:
            continue
        title, i_url, pr_num, p_url = _job_urls(repo_url, issue_num, st)
        fallback_detail = latest_detail_by_issue[issue_num][2] if issue_num in latest_detail_by_issue else ""
        active_tasks.append(
            {
                "issue": issue_num,
                "title": title,
                "stage": str(st.get("stage") or ""),
                "round": _safe_int(st.get("round")),
                "status": str(aa.get("status") or "working"),
                "detail": str(aa.get("detail") or fallback_detail or ""),
                "updated_at": str(aa.get("updated_at") or ""),
                "issue_url": i_url,
                "pr": pr_num,
                "pr_url": p_url,
            }
        )
    active_tasks.sort(key=lambda t: t["issue"])
    active_tasks.sort(key=lambda t: t["updated_at"], reverse=True)

    task_history: list[dict[str, Any]] = []
    for entry in raw_history:
        issue_num = entry["issue"]
        title, i_url, pr_num, p_url = _job_urls(repo_url, issue_num, states_by_issue.get(issue_num))
        task_history.append(
            {
                "ts": entry["ts"],
                "issue": issue_num,
                "title": title,
                "issue_url": i_url,
                "pr": pr_num,
                "pr_url": p_url,
                "round": entry["round"],
                "stage": entry["stage"],
                "result": entry["result"],
                "model": entry["model"],
                "note": entry["note"],
                "event": entry["event"],
            }
        )
    task_history.sort(key=lambda it: (it["issue"], it["round"], it["event"], it["result"], it["note"]))
    task_history.sort(key=lambda it: it["ts"], reverse=True)

    return {
        "repo": cfg.root.name,
        "repo_url": repo_url,
        "root": str(cfg.root),
        "name": agent_name,
        "role": roster["role"],
        "stage": stage,
        "description": profile["description"],
        "configured_model": cfg.stage_model(model_key),
        "default_model": profile["default_model"],
        "skills": profile["skills"],
        "instructions_md": profile["instructions_md"],
        "active_tasks": active_tasks,
        "task_history": task_history,
        "runs": runs_by_stage.get(model_key, 0),
        "total_tokens": tokens_by_stage.get(model_key, 0),
    }


def load_app_html() -> str:
    override = os.environ.get("FACTORY_APP_HTML")
    html_path = Path(override).expanduser() if override else (PLUGIN_ROOT / "mcp" / "ui" / "app.html")
    if not html_path.is_file():
        raise FactoryError(f"Factory UI bundle missing at {html_path}; run plugins/factory/mcp/ui-src/build.mjs")
    return html_path.read_text(encoding="utf-8")


class FactoryMcpServer:
    """Stateless JSON-RPC 2.0 MCP server handler (easy to test directly without stdio)."""

    def __init__(self, search_roots: list[Path] | None = None) -> None:
        self.search_roots = search_roots

    def tools_list(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "open_factory_board",
                "title": "Software Factory",
                "description": "Open the interactive Software Factory dashboard (Overview, Board, Members, DAG/Pipeline Graph) in the side pane or full-page sidebar.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "repo": {"type": "string", "description": "Optional repository path or name to focus."},
                        "issue": {"type": "integer", "description": "Optional issue number to inspect in the detail drawer."},
                        "tab": {"type": "string", "enum": ["overview", "board", "members", "graph"]},
                    },
                },
                "_meta": {
                    "ui": {"resourceUri": APP_URI},
                    "com.google.antigravity/ui": {
                        "entrypoints": [
                            {"type": "aux_pane", "title": "Factory", "hideFloatingComposer": True},
                            {"type": "global", "title": "Factory"},
                        ]
                    },
                },
            },
            {
                "name": "factory_get_snapshot",
                "title": "Get factory workspace snapshot",
                "description": "App-only polling endpoint returning live factory state, events, members, and cached DAG.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "repo": {"type": "string"},
                    },
                },
                "_meta": {"ui": {"visibility": ["app"]}},
            },
            {
                "name": "factory_get_job_detail",
                "title": "Get untruncated job detail",
                "description": "App-only tool returning complete untruncated spec, reviews, escalations, checks, and findings for one job.",
                "inputSchema": {
                    "type": "object",
                    "required": ["repo", "issue"],
                    "properties": {
                        "repo": {"type": "string"},
                        "issue": {"type": "integer"},
                    },
                },
                "_meta": {"ui": {"visibility": ["app"]}},
            },
            {
                "name": "factory_get_member_detail",
                "title": "Get factory member detail",
                "description": "App-only tool returning an agent's profile, active tasks, task history, and aggregate metrics.",
                "inputSchema": {
                    "type": "object",
                    "required": ["repo", "agent"],
                    "properties": {
                        "repo": {"type": "string"},
                        "agent": {"type": "string"},
                    },
                },
                "_meta": {"ui": {"visibility": ["app"]}},
            },
            {
                "name": "factory_refresh_dag",
                "title": "Refresh GitHub issue DAG",
                "description": "App-only tool querying GitHub for live factory issues and blockedBy edges.",
                "inputSchema": {
                    "type": "object",
                    "required": ["repo"],
                    "properties": {
                        "repo": {"type": "string"},
                    },
                },
                "_meta": {"ui": {"visibility": ["app"]}},
            },
            {
                "name": "factory_trigger_reap",
                "title": "Reap merged factory jobs",
                "description": "App-only tool running deterministic post-merge reaping for one repository.",
                "inputSchema": {
                    "type": "object",
                    "required": ["repo"],
                    "properties": {
                        "repo": {"type": "string"},
                    },
                },
                "_meta": {"ui": {"visibility": ["app"]}},
            },
        ]

    def resources_list(self) -> list[dict[str, Any]]:
        return [
            {
                "uri": APP_URI,
                "name": "Software Factory Dashboard",
                "description": "Swarm-style Overview, Board, Members, and Graph UI for the Software Factory.",
                "mimeType": APP_MIME,
                "_meta": {"ui": {"prefersBorder": False}},
            }
        ]

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any] | None:
        method = req.get("method", "")
        req_id = req.get("id")
        params = req.get("params") or {}

        # Notifications have no id and expect no response.
        if req_id is None and method.startswith("notifications/"):
            return None

        try:
            if method == "initialize":
                proto = params.get("protocolVersion") if isinstance(params.get("protocolVersion"), str) else "2025-03-26"
                result = {
                    "protocolVersion": proto,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                    },
                    "serverInfo": {"name": "factory-ui", "version": VERSION},
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self.tools_list()}
            elif method == "resources/list":
                result = {"resources": self.resources_list()}
            elif method == "resources/read":
                uri = params.get("uri")
                if uri != APP_URI:
                    raise ValueError(f"unknown resource URI: {uri}")
                html = load_app_html()
                result = {
                    "contents": [
                        {
                            "uri": APP_URI,
                            "mimeType": APP_MIME,
                            "text": html,
                            "_meta": {"ui": {"prefersBorder": False}},
                        }
                    ]
                }
            elif method == "tools/call":
                result = self._call_tool(str(params.get("name", "")), params.get("arguments") or {})
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": str(exc)},
            }

    def _call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "open_factory_board":
            snap = build_workspace_snapshot(args.get("repo"), search_roots=self.search_roots)
            snap["initial_tab"] = args.get("tab") or "overview"
            snap["initial_issue"] = args.get("issue")
            repo_count = len(snap["repos"])
            job_count = sum(len(r["jobs"]) for r in snap["repos"])
            return {
                "content": [
                    {
                        "type": "text",
                        "text": f"Opened Software Factory board ({repo_count} repo(s), {job_count} tracked job(s)).",
                    }
                ],
                "structuredContent": snap,
            }

        if name == "factory_get_snapshot":
            snap = build_workspace_snapshot(args.get("repo"), search_roots=self.search_roots)
            return {
                "content": [{"type": "text", "text": "snapshot refreshed"}],
                "structuredContent": snap,
            }

        if name == "factory_get_job_detail":
            detail = get_job_detail(str(args["repo"]), int(args["issue"]))
            return {
                "content": [{"type": "text", "text": f"loaded detail for #{args['issue']}"}],
                "structuredContent": detail,
            }

        if name == "factory_get_member_detail":
            raw_repo = args.get("repo")
            raw_agent = args.get("agent")
            if not isinstance(raw_repo, str) or not raw_repo.strip():
                raise FactoryError("repo must be a non-empty string")
            if not isinstance(raw_agent, str) or not raw_agent.strip():
                raise FactoryError("agent must be a non-empty string")
            if raw_agent not in _ROSTER_BY_NAME:
                raise FactoryError(f"unknown factory agent: {raw_agent!r}")
            target = Path(raw_repo).expanduser().resolve()
            if target not in discover_factory_repos(self.search_roots):
                raise FactoryError(f"repository is not in allowed factory workspace roots: {raw_repo}")
            detail = get_member_detail(str(target), raw_agent)
            return {
                "content": [{"type": "text", "text": f"loaded member detail for {raw_agent}"}],
                "structuredContent": detail,
            }

        if name == "factory_refresh_dag":
            snap = build_workspace_snapshot(args["repo"], search_roots=self.search_roots, refresh_dag=True)
            return {
                "content": [{"type": "text", "text": "refreshed GitHub DAG"}],
                "structuredContent": snap,
            }

        if name == "factory_trigger_reap":
            cfg = load_config(args["repo"])
            store = JobStore(cfg)
            gh = GitHubClient(cfg)
            rep = reap_workspace(cfg, store, gh)
            snap = build_workspace_snapshot(args["repo"], search_roots=self.search_roots)
            snap["last_reap"] = rep
            return {
                "content": [{"type": "text", "text": f"reaped {len(rep['reaped_jobs'])} job(s)"}],
                "structuredContent": snap,
            }

        raise ValueError(f"unknown tool: {name}")


def run_stdio_loop() -> int:
    server = FactoryMcpServer()
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
            continue

        try:
            resp = server.handle_request(req)
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            resp = {
                "jsonrpc": "2.0",
                "id": req.get("id"),
                "error": {"code": -32603, "message": str(exc)},
            }
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(run_stdio_loop())
