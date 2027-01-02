"""Antigravity `run_workflow` coordinator for Software Factory v2.

Directly imports `factory_core` (zero bash-markdown regex round-trips), loads
agent instructions + preloaded rule skills from `plugins/factory/agents/` and
`plugins/factory/rules/`, and runs stages through Antigravity's native
`agent()`, `parallel()`, `phase()`, `with_budget()`, and `tokens_used()`.

Expected `args` (all optional):
  - mode: "run" (default), "issue", "retro", or "status"
  - issue: int or str issue number (required for mode="issue" or "retro")
  - repo: absolute path to the target repository (defaults to WORKSPACES[0])
"""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

# Locate plugin root so `factory_core` is importable from any working directory.
_THIS_FILE = Path(__file__).resolve() if "__file__" in globals() else Path.cwd()
PLUGIN_ROOT = _THIS_FILE.parent.parent
if not (PLUGIN_ROOT / "factory_core").is_dir():
    # Fallback to installed Antigravity plugin path.
    _installed = Path(os.environ.get("AGY_CONFIG_DIR", str(Path.home() / ".gemini" / "config"))) / "plugins" / "factory"
    if (_installed / "factory_core").is_dir():
        PLUGIN_ROOT = _installed
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from factory_core import FactoryError, WaitingError  # noqa: E402
from factory_core.config import FactoryConfig, load_config  # noqa: E402
from factory_core.engine import (  # noqa: E402
    STAGE_TO_LABEL,
    apply_review,
    apply_triage,
    attempt_merge,
    compute_queue,
    create_job_from_github,
    record_approver,
    record_intake,
    record_spec,
    required_lenses,
    summarize_repo,
    write_round_feedback,
)
from factory_core.gate import run_gate  # noqa: E402
from factory_core.github import GitHubClient  # noqa: E402
from factory_core.reaper import reap_workspace  # noqa: E402
from factory_core.retro import open_retro_pr  # noqa: E402
from factory_core.state import (  # noqa: E402
    ACTIVE_STAGES,
    JobStore,
    atomic_write_text,
    factory_lock,
)
from factory_core.verdicts import (  # noqa: E402
    APPROVER_SCHEMA,
    BUILD_SCHEMA,
    CODE_REVIEW_SCHEMA,
    DESIGN_SCHEMA,
    INTAKE_SCHEMA,
    RETRO_SCHEMA,
    SECURITY_REVIEW_SCHEMA,
    SPEC_SCHEMA,
    TRIAGE_SCHEMA,
    UI_REVIEW_SCHEMA,
)
from factory_core.workflow_helpers import (  # noqa: E402
    build_stage_prompt,
    commit_and_open_design_pr,
    ensure_worktree,
    escalate_budget_exceeded,
)


# ---------------------------------------------------------------------------
# Async Antigravity workflow orchestration (only executed under run_workflow)
# ---------------------------------------------------------------------------


async def run_job(cfg: FactoryConfig, store: JobStore, gh: GitHubClient, issue: int) -> dict[str, Any]:
    """Drive one job through active stages until it finishes or waits on CI/human."""
    builder_handle = None

    async def _call_stage_agent(
        agent_name: str,
        task_context: str,
        schema: dict[str, Any],
        *,
        stage_key: str,
        role: str,
        type_name: str = "self",
        stateful: bool = False,
    ) -> dict[str, Any]:
        nonlocal builder_handle
        model = cfg.stage_model(stage_key)
        store.set_active_agent(issue, agent_name, model=model, status="working", detail=role)
        t0 = time.monotonic()
        prompt = build_stage_prompt(PLUGIN_ROOT, agent_name, task_context)
        try:
            if stateful:
                if builder_handle is None:
                    builder_handle = agent(prompt, schema=schema, role=role, type_name=type_name, model=model)
                    res = await builder_handle(task_context, schema)
                else:
                    res = await builder_handle(task_context, schema)
                toks = tokens_used(builder_handle)
            else:
                handle = agent(prompt, schema=schema, role=role, type_name=type_name, model=model)
                res = await handle
                toks = tokens_used(handle)
            store.record_cost(issue, stage_key, toks, agents_delta=1, elapsed_delta=time.monotonic() - t0)
            store.set_active_agent(issue, agent_name, model=model, status="done", detail=role)
            return res
        except Exception as exc:
            store.set_active_agent(issue, agent_name, model=model, status="failed", detail=str(exc))
            raise

    async def _drive(scope: Any) -> dict[str, Any]:
        while True:
            state = store.load_job(issue)
            stage = state["stage"]
            jdir = store.job_dir(issue)
            if stage not in ACTIVE_STAGES:
                return {"issue": issue, "stage": stage, "pr": state.get("pr")}

            phase(f"Job #{issue} — {stage} (r{state['round']})")

            if stage == "intake":
                res = await _call_stage_agent(
                    "factory-intake",
                    f"Job folder: `{jdir}`\nMain checkout: `{cfg.root}`\nRead `{jdir}/issue.md` and triage issue #{issue}.",
                    INTAKE_SCHEMA,
                    stage_key="intake",
                    role=f"Intake #{issue}",
                )
                cleaned = record_intake(cfg, store, gh, issue, res, model=cfg.stage_model("intake"))
                dec = cleaned["decision"]
                if dec == "ACCEPT":
                    store.move_stage(issue, "spec", source="factory-intake", model=cfg.stage_model("intake"))
                    gh.set_stage_label(issue, STAGE_TO_LABEL["spec"])
                elif dec == "NEEDS-INFO":
                    store.move_stage(issue, "needs-info", source="factory-intake", model=cfg.stage_model("intake"))
                    gh.set_stage_label(issue, STAGE_TO_LABEL["needs-info"])
                elif dec == "REJECT":
                    store.move_stage(issue, "rejected", source="factory-intake", model=cfg.stage_model("intake"))
                    gh.set_stage_label(issue, None)
                elif dec == "NEEDS-DESIGN":
                    design_branch = f"factory/{issue}-design"
                    design_wt = cfg.root.parent / f"{cfg.root.name}-factory-{issue}-design"
                    ensure_worktree(cfg, design_branch, design_wt)
                    dres = await _call_stage_agent(
                        "factory-designer",
                        f"Job folder: `{jdir}`\nDesign worktree: `{design_wt}`\nBase: `{cfg.base}`",
                        DESIGN_SCHEMA,
                        stage_key="design",
                        role=f"Design #{issue}",
                    )
                    if dres["outcome"] == "adr":
                        pr_url = commit_and_open_design_pr(cfg, gh, issue, design_wt, design_branch, dres)
                        state = store.load_job(issue)
                        state["design_pr_url"] = pr_url
                        store.save_job(state)
                        store.move_stage(issue, "design", source="factory-designer", note=pr_url)
                        gh.set_stage_label(issue, STAGE_TO_LABEL["design"])
                    elif dres["outcome"] == "no-adr":
                        subprocess.run(["git", "-C", str(cfg.root), "worktree", "remove", "--force", str(design_wt)], capture_output=True)
                        subprocess.run(["git", "-C", str(cfg.root), "branch", "-D", design_branch], capture_output=True)
                        atomic_write_text(jdir / "design.md", dres["summary"] + "\n")
                        store.move_stage(issue, "spec", source="factory-designer", note="no ADR needed")
                        gh.set_stage_label(issue, STAGE_TO_LABEL["spec"])
                    else:
                        subprocess.run(["git", "-C", str(cfg.root), "worktree", "remove", "--force", str(design_wt)], capture_output=True)
                        subprocess.run(["git", "-C", str(cfg.root), "branch", "-D", design_branch], capture_output=True)
                        qs = "\n".join(f"- {q}" for q in (dres.get("open_questions") or [dres["summary"]]))
                        atomic_write_text(jdir / "design-question.md", qs + "\n")
                        store.move_stage(issue, "needs-info", source="factory-designer", note="design question")
                        gh.set_stage_label(issue, STAGE_TO_LABEL["needs-info"])

            elif stage == "spec":
                res = await _call_stage_agent(
                    "factory-spec",
                    f"Job folder: `{jdir}`\nMain checkout: `{cfg.root}`\nWrite acceptance criteria for issue #{issue}.",
                    SPEC_SCHEMA,
                    stage_key="spec",
                    role=f"Spec #{issue}",
                )
                record_spec(cfg, store, gh, issue, res, model=cfg.stage_model("spec"))
                store.move_stage(issue, "build", source="factory-spec", model=cfg.stage_model("spec"), increment_round=True)
                gh.set_stage_label(issue, STAGE_TO_LABEL["build"])

            elif stage == "build":
                wt = Path(state["worktree"])
                ensure_worktree(cfg, state["branch"], wt)
                rnum = int(state["round"]) or 1
                protected_str = " ".join(cfg.protected)
                fb_file = store.round_dir(issue, rnum) / "feedback.md"
                fb_note = f"Read `{fb_file}` and address every item." if fb_file.is_file() else "Initial implementation round."
                ctx = (
                    f"Issue #{issue}: {state['title']}\n"
                    f"Worktree: `{wt}` | Branch: `{state['branch']}` | Base: `{cfg.base}`\n"
                    f"Job folder: `{jdir}` | Round: {rnum}\n"
                    f"Protected paths (DO NOT MODIFY): `{protected_str}`\n"
                    f"{fb_note}"
                )
                res = await _call_stage_agent(
                    "factory-builder",
                    ctx,
                    BUILD_SCHEMA,
                    stage_key="build",
                    role=f"Build #{issue} r{rnum}",
                    stateful=True,
                )
                state = store.load_job(issue)
                if res.get("pr_number"):
                    state["pr"] = int(res["pr_number"])
                if res.get("head_sha"):
                    state["head_sha"] = str(res["head_sha"])
                store.save_job(state)
                if res["status"] == "blocked":
                    esc = (
                        f"# Builder Blocked (Round {rnum})\n\n"
                        f"**Question:** {res.get('blocker_question') or res['summary']}\n"
                        f"**Recommendation:** {res.get('blocker_recommendation') or 'none'}\n"
                    )
                    atomic_write_text(jdir / "escalation.md", esc)
                    store.move_stage(issue, "needs-human", source="factory-builder", note="builder blocked")
                    gh.set_stage_label(issue, STAGE_TO_LABEL["needs-human"])
                else:
                    store.move_stage(issue, "gate", source="factory-builder", model=cfg.stage_model("build"))
                    gh.set_stage_label(issue, STAGE_TO_LABEL["gate"])

            elif stage == "gate":
                passed, rep = run_gate(cfg, store, issue)
                if passed:
                    store.move_stage(issue, "review", source="gate", note=rep["reason"])
                    gh.set_stage_label(issue, STAGE_TO_LABEL["review"])
                else:
                    next_r = int(state["round"]) + 1
                    if next_r > cfg.max_rounds:
                        atomic_write_text(jdir / "escalation.md", f"# Gate Failed at max_rounds\n\n{rep['reason']}\n")
                        store.move_stage(issue, "needs-human", source="gate", note="max_rounds reached")
                        gh.set_stage_label(issue, STAGE_TO_LABEL["needs-human"])
                    else:
                        write_round_feedback(store, issue, next_r, "Gate Failure", f"{rep['reason']}\n\n```\n{rep['output'][-4000:]}\n```")
                        store.move_stage(issue, "build", source="gate", note=rep["reason"], increment_round=True)
                        gh.set_stage_label(issue, STAGE_TO_LABEL["build"])

            elif stage == "review":
                lenses = required_lenses(cfg, state)
                wt = Path(state["worktree"])
                rnum = int(state["round"]) or 1

                async def _run_lens(lens: str) -> dict[str, Any]:
                    try:
                        if lens == "code":
                            out = await _call_stage_agent(
                                "factory-code-reviewer",
                                f"Review PR #{state.get('pr')} for issue #{issue}.\nWorktree: `{wt}` | Base: `origin/{cfg.base}`\nSpec: `{jdir}/spec.md`",
                                CODE_REVIEW_SCHEMA,
                                stage_key="review",
                                role=f"Code review #{issue} r{rnum}",
                            )
                        elif lens == "security":
                            out = await _call_stage_agent(
                                "factory-security-reviewer",
                                f"Security review PR #{state.get('pr')} for issue #{issue}.\nWorktree: `{wt}` | Base: `origin/{cfg.base}`",
                                SECURITY_REVIEW_SCHEMA,
                                stage_key="review",
                                role=f"Security review #{issue} r{rnum}",
                            )
                        else:
                            out = await _call_stage_agent(
                                "factory-code-reviewer",
                                f"UI browser review PR #{state.get('pr')} for issue #{issue}.\nWorktree: `{wt}`",
                                UI_REVIEW_SCHEMA,
                                stage_key="ui",
                                role=f"UI review #{issue} r{rnum}",
                                type_name="browser",
                            )
                        return {"lens": lens, "ok": True, "record": apply_review(cfg, store, issue, lens, out, model=cfg.stage_model("review"))}
                    except BudgetExceeded:
                        raise
                    except Exception as exc:
                        return {"lens": lens, "ok": False, "error": str(exc)}

                results = await parallel(lenses, _run_lens)
                # Dynamic security escalation requested by code-reviewer!
                refreshed = store.load_job(issue)
                if refreshed.get("security_asked") and "security" not in lenses:
                    sec_res = await _run_lens("security")
                    results.append(sec_res)

                errors = [r for r in results if not r["ok"]]
                if errors:
                    msg = "; ".join(f"{e['lens']}: {e['error']}" for e in errors)
                    atomic_write_text(jdir / "escalation.md", f"# Review Lens Error\n\n{msg}\n")
                    store.move_stage(issue, "needs-human", source="review", note=msg)
                    gh.set_stage_label(issue, STAGE_TO_LABEL["needs-human"])
                    continue

                failed_lenses = [r for r in results if not r["record"]["passed"]]
                if not failed_lenses:
                    store.move_stage(issue, "decide", source="review", note="all lenses passed")
                    gh.set_stage_label(issue, STAGE_TO_LABEL["decide"])
                else:
                    next_r = int(refreshed["round"]) + 1
                    if next_r > cfg.max_rounds:
                        atomic_write_text(
                            jdir / "escalation.md",
                            f"# Review Failed at max_rounds ({cfg.max_rounds})\n\nLenses failing: {', '.join(r['lens'] for r in failed_lenses)}\n",
                        )
                        store.move_stage(issue, "needs-human", source="review", note="max_rounds reached")
                        gh.set_stage_label(issue, STAGE_TO_LABEL["needs-human"])
                    else:
                        fb_parts = []
                        for r in failed_lenses:
                            rec = r["record"]
                            for f in rec["blocking"]:
                                fb_parts.append(f"- **[{f['severity']}]** `{f.get('location') or f.get('surface')}`: {f['problem']} -> Fix: {f['fix']}")
                            for f in rec["advisory"]:
                                fb_parts.append(f"- _(advisory {f['severity']})_ `{f.get('location') or f.get('surface')}`: {f['problem']} -> Fix: {f['fix']}")
                        write_round_feedback(store, issue, next_r, "Review Findings", "\n".join(fb_parts))
                        store.move_stage(issue, "build", source="review", note="blocking review findings", increment_round=True)
                        gh.set_stage_label(issue, STAGE_TO_LABEL["build"])

            elif stage == "triage":
                rnum = int(state["round"]) or 1
                res = await _call_stage_agent(
                    "factory-triage",
                    f"Job folder: `{jdir}` | Round: {rnum}\nWorktree: `{state['worktree']}` | Base: `{cfg.base}`\n"
                    f"Read `{store.round_dir(issue, rnum)}/comments.json` and triage every open bot comment.",
                    TRIAGE_SCHEMA,
                    stage_key="triage",
                    role=f"Triage #{issue} r{rnum}",
                )
                apply_triage(cfg, store, gh, issue, res, model=cfg.stage_model("triage"))

            elif stage == "decide":
                res = await _call_stage_agent(
                    "factory-approver",
                    f"Job folder: `{jdir}` | PR #{state.get('pr')} | Head: `{state.get('head_sha')}`",
                    APPROVER_SCHEMA,
                    stage_key="approver",
                    role=f"Approve #{issue}",
                )
                rec = record_approver(cfg, store, gh, issue, res, model=cfg.stage_model("approver"))
                if rec["decision"] == "APPROVE":
                    store.move_stage(issue, "merge", source="factory-approver", model=cfg.stage_model("approver"))
                    gh.set_stage_label(issue, STAGE_TO_LABEL["merge"])
                else:
                    store.move_stage(issue, "needs-human", source="factory-approver", model=cfg.stage_model("approver"))
                    gh.set_stage_label(issue, STAGE_TO_LABEL["needs-human"])

            elif stage == "merge":
                try:
                    mres = attempt_merge(cfg, store, gh, issue)
                    log(f"Job #{issue} merge -> {mres}")
                    if mres.get("stage") == "done" and cfg.retro_pr and int(store.load_job(issue).get("round", 0)) > 1:
                        await run_retro(cfg, store, gh, issue)
                except WaitingError as w:
                    log(f"Job #{issue} waiting: {w}")
                    return {"issue": issue, "stage": "merge", "waiting": str(w)}

    try:
        return await with_budget(
            _drive,
            max_tokens=cfg.budget_tokens,
            max_agents=cfg.budget_agents,
            max_seconds=cfg.budget_seconds,
        )
    except BudgetExceeded as exc:
        spent = tokens_used()
        escalate_budget_exceeded(store, gh, issue, exc, tokens=spent)
        return {"issue": issue, "stage": "needs-human", "error": f"BudgetExceeded: {exc}", "tokens": spent}
    finally:
        if builder_handle is not None:
            del builder_handle


async def run_retro(cfg: FactoryConfig, store: JobStore, gh: GitHubClient, issue: int) -> dict[str, Any]:
    """Run read-only factory-retro and open a human-review-required PR if evidence-backed learnings exist."""
    phase(f"Retro #{issue}")
    jdir = store.job_dir(issue)
    model = cfg.stage_model("retro")
    store.set_active_agent(issue, "factory-retro", model=model, status="working", detail="retrospective")
    prompt = build_stage_prompt(
        PLUGIN_ROOT,
        "factory-retro",
        f"Job folder: `{jdir}`\nMain checkout: `{cfg.root}`\nAnalyze completed job #{issue} and propose at most 3 evidence-backed learnings (or empty list).",
    )
    res = await agent(prompt, schema=RETRO_SCHEMA, role=f"Retro #{issue}", type_name="self", model=model)
    store.set_active_agent(issue, "factory-retro", model=model, status="done", detail="retrospective")
    return open_retro_pr(cfg, store, gh, issue, res)


async def _run_isolated(cfg: FactoryConfig, store: JobStore, gh: GitHubClient, issue: int) -> dict[str, Any]:
    """Isolate per-job errors so parallel(concurrency=2) never cancels a healthy sibling job."""
    try:
        return await run_job(cfg, store, gh, issue)
    except BudgetExceeded:
        raise
    except Exception as exc:
        log(f"Job #{issue} failed: {exc}")
        return {"issue": issue, "error": str(exc)}


# Entrypoint when executed by Antigravity's `run_workflow` tool (which injects `args`, `WORKSPACES`, `log`, `phase`, `agent`, `parallel`, `with_budget`, `tokens_used`, `BudgetExceeded`).
if "agent" in globals():
    _args = globals().get("args") or {}
    _mode = str(_args.get("mode", "run"))
    _repo = _args.get("repo") or (WORKSPACES[0] if WORKSPACES else os.getcwd())
    _cfg = load_config(_repo)
    _store = JobStore(_cfg)
    _gh = GitHubClient(_cfg)

    with factory_lock(_cfg.jobs_dir):
        phase("Reap & Sync")
        _reaped = reap_workspace(_cfg, _store, _gh)
        if _reaped["reaped_jobs"] or _reaped["removed_worktrees"]:
            log("Reaped:", json.dumps(_reaped))

        if _mode == "status":
            print(json.dumps(summarize_repo(_cfg, _store, _gh), indent=2))
        elif _mode == "retro":
            _issue = int(_args["issue"])
            _out = await run_retro(_cfg, _store, _gh, _issue)
            print(json.dumps(_out, indent=2))
        elif _mode == "issue":
            _issue = int(_args["issue"])
            if not _store.exists(_issue):
                create_job_from_github(_cfg, _store, _gh, _issue)
            _out = await run_job(_cfg, _store, _gh, _issue)
            print(json.dumps(_out, indent=2))
        else:
            _active = [n for n in _store.list_issue_numbers() if _store.load_job(n)["stage"] in ACTIVE_STAGES]
            _q = compute_queue(_cfg, _store, _gh)
            for _num in _q["ready"]:
                create_job_from_github(_cfg, _store, _gh, _num)
                _active.append(_num)
            if not _active:
                log("Factory idle; blocked issues:", json.dumps(_q["blocked"]))
            else:
                _outcomes = await parallel(_active[: _cfg.concurrency], lambda n: _run_isolated(_cfg, _store, _gh, n))
                print(json.dumps(_outcomes, indent=2))
