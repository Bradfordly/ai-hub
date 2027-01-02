"""High-level factory engine: stage checks, reviews, triage, dark-factory merge, and queue/DAG."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import RefusalError, WaitingError
from .config import FactoryConfig
from .dag import DependencyGraph, build_dag
from .gate import run_gate
from .github import (
    GitHubClient,
    format_issue_md,
    format_pr_link,
    issue_url,
    pr_url,
    quote_untrusted,
    repo_web_url,
)
from .reaper import reap_workspace
from .state import (
    ACTIVE_STAGES,
    TERMINAL_STAGES,
    JobStore,
    atomic_write_json,
    atomic_write_text,
    utc_now,
)
from .verdicts import (
    evaluate_code_review,
    evaluate_security_review,
    evaluate_ui_review,
    render_approver_md,
    render_code_review_md,
    render_intake_md,
    render_security_review_md,
    render_spec_md,
    validate_approver,
    validate_intake,
    validate_spec,
    validate_triage,
)

RISK_RANK = {"low": 1, "medium": 2, "high": 3}

STAGE_TO_LABEL: dict[str, str | None] = {
    "intake": "factory:in-progress",
    "spec": "factory:in-progress",
    "build": "factory:in-progress",
    "gate": "factory:in-progress",
    "review": "factory:in-progress",
    "triage": "factory:in-progress",
    "decide": "factory:in-progress",
    "merge": "factory:in-progress",
    "needs-info": "factory:needs-info",
    "design": "factory:needs-design",
    "ready": "factory:ready",
    "needs-human": "factory:needs-human",
    "done": None,
    "rejected": None,
}


def required_lenses(cfg: FactoryConfig, state: dict[str, Any]) -> list[str]:
    lenses = ["code"]
    surfaces = state.get("surfaces") or []
    if "security" in surfaces or state.get("security_asked"):
        lenses.append("security")
    if cfg.ui_lens == "always" or (cfg.ui_lens == "auto" and "ui" in surfaces):
        lenses.append("ui")
    return lenses


def effective_risk(intake_risk: str | None, risk_override: str | None) -> str:
    r1 = intake_risk if intake_risk in RISK_RANK else "high"
    r2 = risk_override if risk_override in RISK_RANK else r1
    return r1 if RISK_RANK[r1] >= RISK_RANK[r2] else r2


def summarize_ci(pr_info: dict[str, Any]) -> tuple[str, list[str]]:
    """Summarize GitHub statusCheckRollup into ('pass'|'fail'|'pending'|'none', failing_names)."""
    rollup = pr_info.get("statusCheckRollup") or []
    if not rollup:
        return "none", []
    failing: list[str] = []
    pending = False
    for chk in rollup:
        name = str(chk.get("name") or chk.get("context") or "check")
        status = str(chk.get("status") or "").upper()
        conclusion = str(chk.get("conclusion") or chk.get("state") or "").upper()
        if conclusion in ("FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "ERROR", "STARTUP_FAILURE"):
            failing.append(name)
        elif status in ("QUEUED", "IN_PROGRESS", "PENDING", "WAITING", "REQUESTED") or conclusion in ("PENDING", ""):
            if conclusion not in ("SUCCESS", "NEUTRAL", "SKIPPED"):
                pending = True
    if failing:
        return "fail", sorted(set(failing))
    if pending:
        return "pending", []
    return "pass", []


def partition_threads(
    threads: list[dict[str, Any]], triage_bots: list[str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split open PR review threads into (bot_only_threads, human_threads).

    Any thread started by a human, or where a human later replied, belongs to the owner.
    """
    bot_set = {b.lower() for b in triage_bots}
    bot_threads: list[dict[str, Any]] = []
    human_threads: list[dict[str, Any]] = []
    for t in threads:
        authors = [str(c.get("author", "")).lower() for c in (t.get("comments") or [])]
        if authors and all(a in bot_set for a in authors):
            bot_threads.append(t)
        else:
            human_threads.append(t)
    return bot_threads, human_threads


def can_auto_merge(
    cfg: FactoryConfig,
    state: dict[str, Any],
    approver_data: dict[str, Any],
    *,
    ci_status: str,
    has_open_threads: bool,
    has_new_feedback: bool,
) -> tuple[bool, str]:
    """Pure dark-factory eligibility evaluator (exact-match, zero hedged strings)."""
    if state.get("is_retro"):
        return False, "retro PR always requires human review"
    if has_new_feedback:
        return False, "pending feedback requires a build round"
    if has_open_threads:
        return False, "unresolved review threads remain"
    if cfg.ci == "required" and ci_status != "pass":
        return False, f"CI status is {ci_status}"
    if approver_data.get("decision") != "APPROVE":
        return False, "approver did not approve"
    triggers = approver_data.get("triggers") or []
    if triggers:
        areas = ", ".join(t["area"] for t in triggers)
        return False, f"approver flagged merge trigger(s): {areas}"

    if cfg.auto_merge == "off":
        return False, "auto_merge=off"

    risk = effective_risk(state.get("risk"), approver_data.get("risk_override"))
    surfaces = set(state.get("surfaces") or [])
    if risk == "high":
        return False, "high risk requires human merge"
    if "security" in surfaces or state.get("security_asked"):
        return False, "security surface requires human merge"

    if cfg.auto_merge == "low":
        if risk != "low":
            return False, f"risk={risk} exceeds auto_merge=low"
        if "ui" in surfaces:
            return False, "ui surface exceeds auto_merge=low"
        return True, "auto_merge=low satisfied (risk=low, no sensitive surfaces)"

    if cfg.auto_merge == "medium":
        if risk in ("low", "medium"):
            return True, f"auto_merge=medium satisfied (risk={risk})"
        return False, f"risk={risk} exceeds auto_merge=medium"

    return False, f"unsupported auto_merge={cfg.auto_merge}"


def build_repo_dag(cfg: FactoryConfig, store: JobStore, gh: GitHubClient) -> DependencyGraph:
    issues = gh.list_factory_issues(state="open")
    closed = gh.list_closed_issue_numbers()
    job_stages: dict[int, str] = {}
    job_prs: dict[int, int | None] = {}
    for num in store.list_issue_numbers():
        st = store.load_job(num)
        job_stages[num] = st["stage"]
        pr = st.get("pr")
        job_prs[num] = int(pr) if pr else None
    return build_dag(
        issues,
        closed_issues=closed,
        job_stages=job_stages,
        job_prs=job_prs,
        repo_url=repo_web_url(cfg.root),
    )


def active_job_numbers(store: JobStore) -> list[int]:
    out: list[int] = []
    for num in store.list_issue_numbers():
        st = store.load_job(num)
        if st["stage"] not in TERMINAL_STAGES:
            out.append(num)
    return out


def compute_queue(cfg: FactoryConfig, store: JobStore, gh: GitHubClient) -> dict[str, Any]:
    """Return dependency-ready issues fitting under concurrency plus blocked issues."""
    dag = build_repo_dag(cfg, store, gh)
    existing_non_terminal = set(active_job_numbers(store))
    existing_all = set(store.list_issue_numbers())
    slots = max(0, cfg.concurrency - len(existing_non_terminal))
    ready = dag.ready_queue(existing_all, slots)
    return {
        "slots": slots,
        "concurrency": cfg.concurrency,
        "active": sorted(existing_non_terminal),
        "ready": ready,
        "blocked": {str(k): v for k, v in dag.blocked_map().items()},
        "cycles": dag.detect_cycles(),
    }


def create_job_from_github(cfg: FactoryConfig, store: JobStore, gh: GitHubClient, issue: int) -> dict[str, Any]:
    info = gh.get_issue(issue)
    trusted = gh.trusted_authors()
    author = str((info.get("author") or {}).get("login", "unknown"))
    title = str(info.get("title", f"Issue #{issue}"))
    issue_md = format_issue_md(info, trusted, repo_url=repo_web_url(cfg.root))
    state = store.create_job(issue, title, author, issue_md)
    gh.set_stage_label(issue, STAGE_TO_LABEL["intake"])
    return state


def record_intake(
    cfg: FactoryConfig, store: JobStore, gh: GitHubClient, issue: int, data: dict[str, Any], *, model: str = ""
) -> dict[str, Any]:
    cleaned = validate_intake(data)
    state = store.load_job(issue)
    if state["stage"] != "intake":
        raise RefusalError(f"job #{issue} is in stage {state['stage']!r}, expected 'intake'")
    jdir = store.job_dir(issue)
    atomic_write_json(jdir / "intake.json", cleaned)
    md = render_intake_md(cleaned)
    atomic_write_text(jdir / "intake.md", md)

    state["risk"] = cleaned["risk"]
    state["surfaces"] = cleaned["surfaces"]
    state["kind"] = cleaned["kind"]
    store.save_job(state)
    store.emit_event(
        issue,
        "intake_recorded",
        decision=cleaned["decision"],
        risk=cleaned["risk"],
        surfaces=cleaned["surfaces"],
    )
    store.append_ledger(
        issue,
        int(state["round"]),
        "intake",
        cleaned["decision"],
        cleaned["risk"],
        "factory-intake",
        model=model,
        note=",".join(cleaned["surfaces"]) or "none",
    )
    gh.comment_issue(issue, f"<!-- factory:intake -->\n{md}")
    return cleaned


def record_spec(
    cfg: FactoryConfig, store: JobStore, gh: GitHubClient, issue: int, data: dict[str, Any], *, model: str = ""
) -> dict[str, Any]:
    cleaned = validate_spec(data)
    state = store.load_job(issue)
    if state["stage"] != "spec":
        raise RefusalError(f"job #{issue} is in stage {state['stage']!r}, expected 'spec'")
    jdir = store.job_dir(issue)
    atomic_write_json(jdir / "spec.json", cleaned)
    md = render_spec_md(cleaned)
    atomic_write_text(jdir / "spec.md", md)
    store.emit_event(issue, "spec_recorded", criteria_count=len(cleaned["criteria"]))
    gh.comment_issue(issue, f"<!-- factory:spec -->\n{md}")
    return cleaned


def apply_review(
    cfg: FactoryConfig,
    store: JobStore,
    issue: int,
    lens: str,
    data: dict[str, Any],
    *,
    model: str = "",
) -> dict[str, Any]:
    """Validate, score (advisory nits!), persist, and ledger a review lens verdict."""
    if lens not in ("code", "security", "ui"):
        raise RefusalError(f"unknown review lens: {lens!r}")
    state = store.load_job(issue)
    if state["stage"] != "review":
        raise RefusalError(f"job #{issue} is in stage {state['stage']!r}, expected 'review'")

    round_num = int(state.get("round", 1)) or 1
    head_sha = state.get("head_sha") or ""
    rdir = store.round_dir(issue, round_num)
    rdir.mkdir(parents=True, exist_ok=True)

    security_escalated = False
    if lens == "code":
        passed, blocking, advisory = evaluate_code_review(data)
        md = render_code_review_md(data)
        if data.get("security_review_needed"):
            security_escalated = True
            if not state.get("security_asked"):
                state["security_asked"] = True
                store.save_job(state)
    elif lens == "security":
        passed, blocking, advisory = evaluate_security_review(data)
        md = render_security_review_md(data)
    else:
        passed, blocking, advisory = evaluate_ui_review(data)
        md = f"## UI Review — {'PASS' if passed else 'FAIL'}\n\n```json\n{json.dumps(data, indent=2)}\n```\n"

    record = {
        "lens": lens,
        "round": round_num,
        "head_sha": head_sha,
        "passed": passed,
        "blocking_count": len(blocking),
        "advisory_count": len(advisory),
        "blocking": blocking,
        "advisory": advisory,
        "security_escalated": security_escalated,
        "raw": data,
        "recorded_at": utc_now(),
    }
    atomic_write_json(rdir / f"review-{lens}.json", record)
    atomic_write_text(rdir / f"review-{lens}.md", md)

    # Record every finding in ledger.tsv for outcome evaluation.
    for idx, f in enumerate(blocking + advisory, start=1):
        loc = f.get("location") or f.get("surface") or "unknown"
        store.record_finding(
            issue,
            round_num,
            lens,
            idx,
            f["severity"],
            loc,
            f["problem"],
            head=head_sha,
            model=model,
        )

    store.append_ledger(
        issue,
        round_num,
        "review",
        lens,
        "pass" if passed else "fail",
        f"factory-{lens}-reviewer",
        head=head_sha,
        model=model,
        note=f"blocking={len(blocking)} advisory={len(advisory)}",
    )
    store.emit_event(
        issue,
        "review_completed",
        lens=lens,
        round=round_num,
        passed=passed,
        blocking_count=len(blocking),
        advisory_count=len(advisory),
        security_escalated=security_escalated,
    )
    return record


def verify_round_passed(cfg: FactoryConfig, store: JobStore, issue: int) -> tuple[bool, str]:
    """Verify gate AND all required lenses passed on the job's current head_sha."""
    state = store.load_job(issue)
    round_num = int(state.get("round", 0))
    head = state.get("head_sha") or ""
    if round_num < 1 or not head:
        return False, "missing round or head_sha"
    rdir = store.round_dir(issue, round_num)
    checks_file = rdir / "checks.json"
    if not checks_file.is_file():
        return False, "missing gate checks.json"
    checks = json.loads(checks_file.read_text(encoding="utf-8"))
    if not checks.get("passed") or checks.get("head_sha") != head:
        return False, "gate did not pass on current head_sha"

    for lens in required_lenses(cfg, state):
        rf = rdir / f"review-{lens}.json"
        if not rf.is_file():
            return False, f"missing required review lens: {lens}"
        rev = json.loads(rf.read_text(encoding="utf-8"))
        if not rev.get("passed") or rev.get("head_sha") != head:
            return False, f"review lens {lens!r} did not pass on current head_sha"
    return True, "gate and all required lenses passed"


def record_approver(
    cfg: FactoryConfig, store: JobStore, gh: GitHubClient, issue: int, data: dict[str, Any], *, model: str = ""
) -> dict[str, Any]:
    cleaned = validate_approver(data)
    state = store.load_job(issue)
    if state["stage"] != "decide":
        raise RefusalError(f"job #{issue} is in stage {state['stage']!r}, expected 'decide'")
    ok, why = verify_round_passed(cfg, store, issue)
    if not ok:
        raise RefusalError(f"cannot record approver decision for job #{issue}: {why}")

    jdir = store.job_dir(issue)
    record = {
        **cleaned,
        "head_sha": state.get("head_sha") or "",
        "recorded_at": utc_now(),
    }
    atomic_write_json(jdir / "decision.json", record)
    md = render_approver_md(cleaned)
    atomic_write_text(jdir / "decision.md", md)
    store.append_ledger(
        issue,
        int(state["round"]),
        "decide",
        cleaned["decision"],
        "triggers=" + str(len(cleaned["triggers"])),
        "factory-approver",
        head=state.get("head_sha") or "",
        model=model,
    )
    store.emit_event(
        issue,
        "approver_recorded",
        decision=cleaned["decision"],
        triggers=cleaned["triggers"],
        risk_override=cleaned.get("risk_override"),
    )
    if cleaned["decision"] == "ESCALATE" and state.get("pr"):
        gh.comment_pr(int(state["pr"]), f"<!-- factory:escalate -->\n{md}")
    return record


def write_round_feedback(store: JobStore, issue: int, target_round: int, heading: str, body: str) -> Path:
    rdir = store.round_dir(issue, target_round)
    rdir.mkdir(parents=True, exist_ok=True)
    fb_path = rdir / "feedback.md"
    existing = fb_path.read_text(encoding="utf-8") if fb_path.is_file() else ""
    chunk = f"## {heading}\n\n{body.strip()}\n\n"
    atomic_write_text(fb_path, existing + chunk)
    return fb_path


def apply_triage(
    cfg: FactoryConfig,
    store: JobStore,
    gh: GitHubClient,
    issue: int,
    triage_data: dict[str, Any],
    *,
    model: str = "",
) -> dict[str, Any]:
    """Apply validated factory-triage decisions on open CI bot review threads."""
    state = store.load_job(issue)
    if state["stage"] != "triage":
        raise RefusalError(f"job #{issue} is in stage {state['stage']!r}, expected 'triage'")
    round_num = int(state.get("round", 1)) or 1
    rdir = store.round_dir(issue, round_num)
    comments_file = rdir / "comments.json"
    if not comments_file.is_file():
        raise RefusalError(f"missing {comments_file} for triage")
    threads = json.loads(comments_file.read_text(encoding="utf-8"))
    expected_ids = {t["id"] for t in threads}
    decisions = validate_triage(triage_data, expected_ids)

    atomic_write_json(rdir / "triage.json", {"decisions": decisions, "recorded_at": utc_now()})

    fixes: list[dict[str, Any]] = []
    asks: list[dict[str, Any]] = []
    resolved = 0
    for d in decisions:
        if d["action"] == "RESOLVE":
            gh.reply_and_resolve_thread(d["comment_id"], d["message"])
            resolved += 1
        elif d["action"] == "FIX":
            fixes.append(d)
        elif d["action"] == "ASK":
            asks.append(d)

    store.append_ledger(
        issue,
        round_num,
        "triage",
        "bot-comments",
        f"fix={len(fixes)},resolve={resolved},ask={len(asks)}",
        "factory-triage",
        head=state.get("head_sha") or "",
        model=model,
    )
    store.emit_event(
        issue,
        "triage_completed",
        round=round_num,
        resolved=resolved,
        fixes=len(fixes),
        asks=len(asks),
    )

    if asks:
        esc = "\n".join(f"- Thread `{a['comment_id']}`: {a['message']}" for a in asks)
        atomic_write_text(store.job_dir(issue) / "escalation.md", f"# Triage Questions\n\n{esc}\n")
        if state.get("pr"):
            gh.comment_pr(int(state["pr"]), f"<!-- factory:triage-ask -->\n### Questions from CI review triage\n\n{esc}")
        store.move_stage(issue, "needs-human", source="factory-triage", note="triage has owner questions")
        gh.set_stage_label(issue, STAGE_TO_LABEL["needs-human"])
        return {"next_stage": "needs-human", "resolved": resolved, "fixes": len(fixes), "asks": len(asks)}

    if fixes:
        next_round = round_num + 1
        if next_round > cfg.max_rounds:
            esc = "\n".join(f"- Thread `{f['comment_id']}`: {f['message']}" for f in fixes)
            atomic_write_text(
                store.job_dir(issue) / "escalation.md",
                f"# Max Rounds Reached During Triage\n\n{esc}\n",
            )
            store.move_stage(issue, "needs-human", source="factory-triage", note="max_rounds reached")
            gh.set_stage_label(issue, STAGE_TO_LABEL["needs-human"])
            return {"next_stage": "needs-human", "resolved": resolved, "fixes": len(fixes), "asks": 0}
        fb = "\n".join(f"- **To do ({f['comment_id']}):** {f['message']}" for f in fixes)
        write_round_feedback(store, issue, next_round, "CI Review Triage Fixes", fb)
        store.move_stage(issue, "build", source="factory-triage", note=f"{len(fixes)} triage fix(es)")
        gh.set_stage_label(issue, STAGE_TO_LABEL["build"])
        return {"next_stage": "build", "resolved": resolved, "fixes": len(fixes), "asks": 0}

    # All bot threads resolved cleanly -> return to merge!
    store.move_stage(issue, "merge", source="factory-triage", note=f"resolved {resolved} bot thread(s)")
    gh.set_stage_label(issue, STAGE_TO_LABEL["merge"])
    return {"next_stage": "merge", "resolved": resolved, "fixes": 0, "asks": 0}


def attempt_merge(cfg: FactoryConfig, store: JobStore, gh: GitHubClient, issue: int) -> dict[str, Any]:
    """Run self-healing (bot triage, conflicts, CI) BEFORE evaluating dark-factory auto-merge."""
    state = store.load_job(issue)
    if state["stage"] != "merge":
        raise RefusalError(f"job #{issue} is in stage {state['stage']!r}, expected 'merge'")
    pr_num = state.get("pr")
    if not pr_num:
        raise RefusalError(f"job #{issue} has no PR number recorded")

    ok, why = verify_round_passed(cfg, store, issue)
    if not ok:
        raise RefusalError(f"cannot merge job #{issue}: {why}")

    dec_file = store.job_dir(issue) / "decision.json"
    if not dec_file.is_file():
        raise RefusalError(f"job #{issue} missing decision.json")
    approver_data = json.loads(dec_file.read_text(encoding="utf-8"))
    if approver_data.get("head_sha") != state.get("head_sha"):
        raise RefusalError(f"decision.json is stale for job #{issue}; re-run approver on current head")

    pr_info = gh.get_pr(int(pr_num))
    if str(pr_info.get("state", "")).upper() == "MERGED":
        reap_workspace(cfg, store, gh)
        return {"action": "reaped", "stage": "done"}

    head_sha = state.get("head_sha") or ""
    if pr_info.get("headRefOid") and pr_info["headRefOid"] != head_sha:
        raise RefusalError(
            f"PR #{pr_num} head ({pr_info['headRefOid'][:10]}) does not match verified head ({head_sha[:10]})"
        )

    # 1. Pending local owner feedback?
    pending_fb = store.job_dir(issue) / "feedback.md"
    if pending_fb.is_file() and pending_fb.read_text(encoding="utf-8").strip():
        next_round = int(state["round"]) + 1
        write_round_feedback(store, issue, next_round, "Owner Feedback", pending_fb.read_text(encoding="utf-8"))
        pending_fb.unlink()
        store.move_stage(issue, "build", source="factory", note="owner feedback queued")
        gh.set_stage_label(issue, STAGE_TO_LABEL["build"])
        return {"action": "feedback-round", "stage": "build"}

    # 2. Unresolved review threads: bot threads go to triage; human threads wait on owner.
    open_threads = gh.list_open_review_threads(int(pr_num))
    bot_threads, human_threads = partition_threads(open_threads, cfg.triage_bots)
    if bot_threads:
        rdir = store.round_dir(issue, int(state["round"]) or 1)
        rdir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(rdir / "comments.json", bot_threads)
        lines = []
        for t in bot_threads:
            lines.append(f"## {t['id']}")
            lines.append(f"File: `{t['path']}` line `{t.get('line')}`")
            lines.append("")
            for c in t["comments"]:
                lines.append(f"Author: `{c['author']}`")
                lines.append(quote_untrusted(c["body"]))
                lines.append("")
        atomic_write_text(rdir / "comments.md", "\n".join(lines).rstrip() + "\n")
        store.move_stage(issue, "triage", source="factory", note=f"{len(bot_threads)} bot thread(s)")
        gh.set_stage_label(issue, STAGE_TO_LABEL["triage"])
        return {"action": "triage", "stage": "triage", "bot_threads": len(bot_threads)}

    # 3. SELF-HEALING BEFORE auto_merge check (runs even when auto_merge=off!):
    #    3a. Merge conflicts with base branch -> send to builder to rebase/resolve.
    repo_url = repo_web_url(cfg.root)
    pr_link = format_pr_link(repo_url, int(pr_num))
    mergeable = str(pr_info.get("mergeable", "")).upper()
    merge_state = str(pr_info.get("mergeStateStatus", "")).upper()
    if mergeable == "CONFLICTING" or merge_state == "DIRTY":
        next_round = int(state["round"]) + 1
        if next_round > cfg.max_rounds:
            atomic_write_text(
                store.job_dir(issue) / "escalation.md",
                f"# Merge Conflict (Max Rounds Reached)\n\n{pr_link} conflicts with `{cfg.base}`.\n",
            )
            store.move_stage(issue, "needs-human", source="factory", note="merge conflict at max_rounds")
            gh.set_stage_label(issue, STAGE_TO_LABEL["needs-human"])
            return {"action": "escalated", "stage": "needs-human", "reason": "merge conflict"}
        write_round_feedback(
            store,
            issue,
            next_round,
            "Base Branch Conflict",
            f"{pr_link} conflicts with `origin/{cfg.base}`. Merge or rebase onto `origin/{cfg.base}`, re-run checks, and push.",
        )
        store.move_stage(issue, "build", source="factory", note="self-heal base conflict")
        gh.set_stage_label(issue, STAGE_TO_LABEL["build"])
        return {"action": "self-heal-conflict", "stage": "build"}

    #    3b. Failing CI -> send to builder to fix CI.
    ci_status, failing_checks = summarize_ci(pr_info)
    if cfg.ci == "required":
        if ci_status == "fail":
            next_round = int(state["round"]) + 1
            if next_round > cfg.max_rounds:
                atomic_write_text(
                    store.job_dir(issue) / "escalation.md",
                    f"# CI Failure (Max Rounds Reached)\n\nFailing checks: {', '.join(failing_checks)}\n",
                )
                store.move_stage(issue, "needs-human", source="factory", note="CI failed at max_rounds")
                gh.set_stage_label(issue, STAGE_TO_LABEL["needs-human"])
                return {"action": "escalated", "stage": "needs-human", "reason": "CI failure"}
            write_round_feedback(
                store,
                issue,
                next_round,
                "CI Failure",
                f"GitHub CI failed on {pr_link}: {', '.join(failing_checks)}. Inspect the failing check logs, fix the cause, run checks, and push.",
            )
            store.move_stage(issue, "build", source="factory", note=f"self-heal CI ({', '.join(failing_checks)})")
            gh.set_stage_label(issue, STAGE_TO_LABEL["build"])
            return {"action": "self-heal-ci", "stage": "build", "failing_checks": failing_checks}
        if ci_status in ("pending", "none"):
            raise WaitingError(f"PR #{pr_num} waiting on CI ({ci_status})")

    # 4. Evaluate dark-factory auto-merge eligibility.
    eligible, reason = can_auto_merge(
        cfg,
        state,
        approver_data,
        ci_status=ci_status,
        has_open_threads=bool(human_threads),
        has_new_feedback=False,
    )

    if pr_info.get("isDraft"):
        gh.mark_pr_ready(int(pr_num))

    if eligible:
        gh.merge_pr(int(pr_num), head_sha, cfg.merge_method)
        store.move_stage(issue, "done", source="factory", note=f"auto-merged PR #{pr_num} ({reason})")
        store.record_outcome(issue, "merged", f"PR#{pr_num}", reason)
        gh.set_stage_label(issue, None)
        reap_workspace(cfg, store, gh)
        return {"action": "merged", "stage": "done", "reason": reason}

    # Ready for owner merge on GitHub.
    gh.comment_pr(
        int(pr_num),
        f"<!-- factory:ready -->\nFactory checks and reviews passed on `{head_sha[:10]}`. Ready for owner merge ({reason}).",
    )
    store.move_stage(issue, "ready", source="factory", note=reason)
    gh.set_stage_label(issue, STAGE_TO_LABEL["ready"])
    return {"action": "ready", "stage": "ready", "reason": reason}


def summarize_repo(cfg: FactoryConfig, store: JobStore, gh: GitHubClient | None = None) -> dict[str, Any]:
    """Build complete structured repository summary for CLI and Phase 4 MCP App UI."""
    repo_url = repo_web_url(cfg.root)
    jobs = []
    for num in store.list_issue_numbers():
        st = store.load_job(num)
        cost = store.load_cost(num)
        pr = st.get("pr")
        jobs.append(
            {
                **st,
                "issue_url": issue_url(repo_url, int(st["issue"])),
                "pr_url": pr_url(repo_url, int(pr)) if pr else None,
                "cost": cost,
                "findings_count": len(store.list_findings(num)),
            }
        )
    ledger = store.read_ledger()
    merged_count = sum(1 for r in ledger if r.get("event") == "outcome" and r.get("result") == "merged")
    upheld = sum(1 for r in ledger if r.get("event") == "label" and r.get("result") == "upheld")
    overturned = sum(1 for r in ledger if r.get("event") == "label" and r.get("result") == "overturned")
    dag_data = None
    if gh is not None:
        try:
            dag_data = build_repo_dag(cfg, store, gh).to_dict()
        except Exception:
            dag_data = None
    return {
        "repo": cfg.root.name,
        "repo_url": repo_url,
        "root": str(cfg.root),
        "config": cfg.to_dict(),
        "jobs": jobs,
        "events": store.read_events(limit=80),
        "metrics": {
            "total_jobs": len(jobs),
            "active_jobs": sum(1 for j in jobs if j["stage"] in ACTIVE_STAGES),
            "merged_outcomes": merged_count,
            "findings_upheld": upheld,
            "findings_overturned": overturned,
        },
        "dag": dag_data,
    }
