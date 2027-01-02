"""Thin deterministic Python CLI (`plugins/factory/bin/factory`) over factory_core."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import FactoryError, RefusalError, VERSION, WaitingError
from .config import load_config, update_config_settings
from .engine import (
    STAGE_TO_LABEL,
    active_job_numbers,
    apply_review,
    apply_triage,
    attempt_merge,
    build_repo_dag,
    compute_queue,
    create_job_from_github,
    record_approver,
    record_intake,
    record_spec,
    summarize_repo,
    write_round_feedback,
)
from .gate import run_gate
from .github import GitHubClient, issue_url, pr_url, repo_web_url
from .reaper import reap_workspace
from .retro import open_retro_pr
from .state import ACTIVE_STAGES, TERMINAL_STAGES, JobStore, atomic_write_text, factory_lock


def _print(obj: Any, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(obj, indent=2, sort_keys=True))
    elif isinstance(obj, str):
        print(obj)
    else:
        print(json.dumps(obj, indent=2))


def _read_json_arg(path: str) -> Any:
    raw = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RefusalError(f"invalid JSON input: {exc}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="factory",
        description=f"Antigravity Software Factory v{VERSION} deterministic CLI",
    )
    parser.add_argument("--repo", default=None, help="Target repository path (defaults to CWD)")
    parser.add_argument("--json", dest="as_json", action="store_true", help="Emit structured JSON output")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("version", help="Print factory version")
    sub.add_parser("reap", help="Reconcile merged/closed PRs, orphaned worktrees, and stale labels")

    p_cfg = sub.add_parser("config", help="Update validated .factory/config settings")
    cfg_sub = p_cfg.add_subparsers(dest="config_cmd", required=True)
    p_cfg_set = cfg_sub.add_parser("set", help="Set auto_merge or concurrency in .factory/config")
    p_cfg_set.add_argument("key")
    p_cfg_set.add_argument("value")

    p_sum = sub.add_parser("summary", aliases=["status"], help="Show jobs, metrics, and config summary")
    p_sum.add_argument("--no-reap", action="store_true", help="Skip GitHub reaping pass")
    p_sum.add_argument("--offline", action="store_true", help="Do not query GitHub")

    p_hw = sub.add_parser("has-work", help="List jobs needing action (exit 0 if work exists, 1 if idle)")
    p_hw.add_argument("checkout", nargs="?", default=None)

    sub.add_parser("queue", help="Show dependency-ready issues fitting under concurrency")
    sub.add_parser("dag", help="Show issue dependency graph (nodes, edges, cycles)")

    p_create = sub.add_parser("create", help="Create a factory job for a GitHub issue")
    p_create.add_argument("issue", type=int)

    p_adv = sub.add_parser("advance", help="Move a job to the next valid stage")
    p_adv.add_argument("issue", type=int)
    p_adv.add_argument("stage")
    p_adv.add_argument("--note", default="")

    p_intake = sub.add_parser("intake", help="Record validated intake JSON for a job")
    p_intake.add_argument("issue", type=int)
    p_intake.add_argument("file", default="-", nargs="?")
    p_intake.add_argument("--model", default="")

    p_spec = sub.add_parser("spec", help="Record validated spec JSON for a job")
    p_spec.add_argument("issue", type=int)
    p_spec.add_argument("file", default="-", nargs="?")
    p_spec.add_argument("--model", default="")

    p_gate = sub.add_parser("gate", help="Run main-checkout .factory/checks.sh inside the job worktree")
    p_gate.add_argument("issue", type=int)

    p_rev = sub.add_parser("review", help="Record a review lens JSON verdict (code|security|ui)")
    p_rev.add_argument("issue", type=int)
    p_rev.add_argument("lens", choices=["code", "security", "ui"])
    p_rev.add_argument("file", default="-", nargs="?")
    p_rev.add_argument("--model", default="")

    p_tri = sub.add_parser("triage", help="Apply factory-triage JSON decisions on open bot threads")
    p_tri.add_argument("issue", type=int)
    p_tri.add_argument("file", default="-", nargs="?")
    p_tri.add_argument("--model", default="")

    p_dec = sub.add_parser("decide", help="Record approver JSON decision")
    p_dec.add_argument("issue", type=int)
    p_dec.add_argument("file", default="-", nargs="?")
    p_dec.add_argument("--model", default="")

    p_merge = sub.add_parser("merge", help="Run self-healing checks and auto-merge if eligible")
    p_merge.add_argument("issue", type=int)

    p_fb = sub.add_parser("feedback", help="Attach owner/coordinator feedback to a job")
    p_fb.add_argument("issue", type=int)
    p_fb.add_argument("source", choices=["owner", "coordinator"])
    p_fb.add_argument("text", nargs="?", default=None)

    p_retro = sub.add_parser("retro-pr", help="Open a human-review-required retro PR from validated JSON")
    p_retro.add_argument("issue", type=int)
    p_retro.add_argument("file", default="-", nargs="?")

    p_find = sub.add_parser("findings", help="List recorded review findings for a job")
    p_find.add_argument("issue", type=int)

    p_lbl = sub.add_parser("label", help="Label a recorded finding as upheld or overturned")
    p_lbl.add_argument("issue", type=int)
    p_lbl.add_argument("finding_id")
    p_lbl.add_argument("verdict", choices=["upheld", "overturned"])
    p_lbl.add_argument("source", choices=["owner", "commit", "review", "ci"])
    p_lbl.add_argument("evidence")

    p_out = sub.add_parser("outcome", help="Record a post-merge outcome (reverted|corrected|merged|closed)")
    p_out.add_argument("issue", type=int)
    p_out.add_argument("outcome", choices=["merged", "reverted", "corrected", "closed"])
    p_out.add_argument("ref")
    p_out.add_argument("why")

    p_rej = sub.add_parser("reject", help="Reject a job and record the reason")
    p_rej.add_argument("issue", type=int)
    p_rej.add_argument("reason", nargs="?", default="rejected by owner")

    p_ev = sub.add_parser("events", help="Show recent structured events from events.jsonl")
    p_ev.add_argument("--issue", type=int, default=None)
    p_ev.add_argument("--limit", type=int, default=50)

    args = parser.parse_args(argv)
    if args.cmd == "version":
        _print({"version": VERSION} if args.as_json else VERSION, as_json=args.as_json)
        return 0

    try:
        if args.cmd == "config":
            if args.config_cmd == "set":
                updated = update_config_settings(args.repo, {args.key: args.value})
                _print(updated.to_dict(), as_json=args.as_json)
                return 0
            raise RefusalError(f"unknown config command: {args.config_cmd}")

        repo_arg = getattr(args, "checkout", None) or args.repo
        cfg = load_config(repo_arg)
        store = JobStore(cfg)
        gh = GitHubClient(cfg)

        if args.cmd == "reap":
            with factory_lock(cfg.jobs_dir):
                rep = reap_workspace(cfg, store, gh)
            _print(rep, as_json=args.as_json)
            return 0

        if args.cmd in ("summary", "status"):
            if not args.offline and not args.no_reap:
                with factory_lock(cfg.jobs_dir, blocking=True):
                    reap_workspace(cfg, store, gh)
            data = summarize_repo(cfg, store, None if args.offline else gh)
            if args.as_json:
                _print(data, as_json=True)
            else:
                repo_suffix = f" — {data['repo_url']}" if data.get("repo_url") else ""
                print(f"Repository: {data['repo']}{repo_suffix} (base={cfg.base}, auto_merge={cfg.auto_merge}, concurrency={cfg.concurrency})")
                if not data["jobs"]:
                    print("No factory jobs recorded.")
                for j in data["jobs"]:
                    issue_ref = f"#{j['issue']} ({j['issue_url']})" if j.get("issue_url") else f"#{j['issue']}"
                    if j.get("pr"):
                        pr = f"PR #{j['pr']} ({j['pr_url']})" if j.get("pr_url") else f"PR #{j['pr']}"
                    else:
                        pr = "no PR"
                    toks = j["cost"].get("total_tokens", 0)
                    print(f"  {issue_ref} [{j['stage']}] r{j['round']} {pr} ({toks:,} tok) — {j['title']}")
            return 0

        if args.cmd == "has-work":
            repo_url = repo_web_url(cfg.root)
            with factory_lock(cfg.jobs_dir):
                reap_workspace(cfg, store, gh)
                active_jobs = [
                    st
                    for num in store.list_issue_numbers()
                    if (st := store.load_job(num))["stage"] in ACTIVE_STAGES
                ]
                q = compute_queue(cfg, store, gh)
            active = [int(st["issue"]) for st in active_jobs]
            work = {
                "active": active,
                "ready_queue": q["ready"],
                "blocked": q["blocked"],
                "repo_url": repo_url,
                "active_urls": {str(num): issue_url(repo_url, num) for num in active},
                "ready_urls": {str(num): issue_url(repo_url, num) for num in q["ready"]},
                "pr_urls": {
                    str(st["issue"]): pr_url(repo_url, int(st["pr"]))
                    for st in active_jobs
                    if st.get("pr")
                },
            }
            if args.as_json:
                _print(work, as_json=True)
            else:
                for st in active_jobs:
                    num = int(st["issue"])
                    i_url = issue_url(repo_url, num)
                    p_url = pr_url(repo_url, int(st["pr"])) if st.get("pr") else None
                    parts = [f"job #{num} ({st['stage']})"]
                    if i_url:
                        parts.append(i_url)
                    if p_url:
                        parts.append(p_url)
                    print(" ".join(parts))
                for num in q["ready"]:
                    i_url = issue_url(repo_url, num)
                    if i_url:
                        print(f"queue #{num} {i_url}")
                    else:
                        print(f"queue #{num}")
            return 0 if (active or q["ready"]) else 1

        if args.cmd == "queue":
            with factory_lock(cfg.jobs_dir):
                reap_workspace(cfg, store, gh)
                q = compute_queue(cfg, store, gh)
            _print(q, as_json=args.as_json)
            return 0

        if args.cmd == "dag":
            dag = build_repo_dag(cfg, store, gh).to_dict()
            _print(dag, as_json=args.as_json)
            return 0

        if args.cmd == "create":
            with factory_lock(cfg.jobs_dir):
                st = create_job_from_github(cfg, store, gh, args.issue)
            _print(st, as_json=args.as_json)
            return 0

        if args.cmd == "advance":
            with factory_lock(cfg.jobs_dir):
                st = store.move_stage(args.issue, args.stage, note=args.note)
                gh.set_stage_label(args.issue, STAGE_TO_LABEL.get(args.stage))
            _print(st, as_json=args.as_json)
            return 0

        if args.cmd == "intake":
            data = _read_json_arg(args.file)
            with factory_lock(cfg.jobs_dir):
                res = record_intake(cfg, store, gh, args.issue, data, model=args.model)
            _print(res, as_json=args.as_json)
            return 0

        if args.cmd == "spec":
            data = _read_json_arg(args.file)
            with factory_lock(cfg.jobs_dir):
                res = record_spec(cfg, store, gh, args.issue, data, model=args.model)
            _print(res, as_json=args.as_json)
            return 0

        if args.cmd == "gate":
            with factory_lock(cfg.jobs_dir):
                passed, rep = run_gate(cfg, store, args.issue)
            _print(rep, as_json=args.as_json)
            return 0 if passed else 1

        if args.cmd == "review":
            data = _read_json_arg(args.file)
            with factory_lock(cfg.jobs_dir):
                rec = apply_review(cfg, store, args.issue, args.lens, data, model=args.model)
            _print(rec, as_json=args.as_json)
            return 0 if rec["passed"] else 1

        if args.cmd == "triage":
            data = _read_json_arg(args.file)
            with factory_lock(cfg.jobs_dir):
                res = apply_triage(cfg, store, gh, args.issue, data, model=args.model)
            _print(res, as_json=args.as_json)
            return 0

        if args.cmd == "decide":
            data = _read_json_arg(args.file)
            with factory_lock(cfg.jobs_dir):
                res = record_approver(cfg, store, gh, args.issue, data, model=args.model)
            _print(res, as_json=args.as_json)
            return 0

        if args.cmd == "merge":
            with factory_lock(cfg.jobs_dir):
                res = attempt_merge(cfg, store, gh, args.issue)
            _print(res, as_json=args.as_json)
            return 0

        if args.cmd == "feedback":
            text = args.text if args.text is not None else sys.stdin.read()
            if not text.strip():
                raise RefusalError("feedback text must not be empty")
            with factory_lock(cfg.jobs_dir):
                st = store.load_job(args.issue)
                if st["stage"] in ("ready", "needs-human"):
                    next_r = int(st.get("round", 0)) + 1
                    write_round_feedback(store, args.issue, next_r, f"Feedback ({args.source})", text)
                else:
                    fb = store.job_dir(args.issue) / "feedback.md"
                    prev = fb.read_text(encoding="utf-8") if fb.is_file() else ""
                    atomic_write_text(fb, prev + f"### {args.source}\n\n{text.strip()}\n\n")
                store.emit_event(args.issue, "feedback_recorded", source=args.source)
            _print({"issue": args.issue, "source": args.source, "recorded": True}, as_json=args.as_json)
            return 0

        if args.cmd == "retro-pr":
            data = _read_json_arg(args.file)
            with factory_lock(cfg.jobs_dir):
                res = open_retro_pr(cfg, store, gh, args.issue, data)
            _print(res, as_json=args.as_json)
            return 0

        if args.cmd == "findings":
            items = store.list_findings(args.issue)
            _print(items, as_json=args.as_json)
            return 0

        if args.cmd == "label":
            with factory_lock(cfg.jobs_dir):
                store.label_finding(args.issue, args.finding_id, args.verdict, args.source, args.evidence)
            _print({"labeled": args.finding_id, "verdict": args.verdict}, as_json=args.as_json)
            return 0

        if args.cmd == "outcome":
            with factory_lock(cfg.jobs_dir):
                store.record_outcome(args.issue, args.outcome, args.ref, args.why)
            _print({"issue": args.issue, "outcome": args.outcome}, as_json=args.as_json)
            return 0

        if args.cmd == "reject":
            with factory_lock(cfg.jobs_dir):
                st = store.move_stage(args.issue, "rejected", source="owner", note=args.reason)
                gh.set_stage_label(args.issue, None)
            _print(st, as_json=args.as_json)
            return 0

        if args.cmd == "events":
            evs = store.read_events(issue=args.issue, limit=args.limit)
            _print(evs, as_json=args.as_json)
            return 0

        raise RefusalError(f"unknown command: {args.cmd}")
    except WaitingError as exc:
        print(f"factory: {exc}", file=sys.stderr)
        return 1
    except FactoryError as exc:
        print(f"factory: {exc}", file=sys.stderr)
        return exc.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
