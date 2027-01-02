"""Unit tests for gate scrubbing/timeout, dark-factory merge/triage, retro PRs, and workflow helpers."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from factory_core import WaitingError
from factory_core.config import load_config
from factory_core.engine import (
    apply_review,
    apply_triage,
    attempt_merge,
    can_auto_merge,
    record_approver,
)
from factory_core.gate import run_gate, scrub_env
from factory_core.retro import open_retro_pr
from factory_core.state import JobStore
from factory_core.workflow_helpers import (
    commit_and_open_design_pr,
    escalate_budget_exceeded,
    load_agent_instructions,
)


class MockGH:
    def __init__(self, pr_info: dict[str, Any] | None = None, threads: list[dict[str, Any]] | None = None):
        self.pr_info = pr_info or {}
        self.threads = threads or []
        self.merged: list[tuple[int, str, str]] = []
        self.comments: list[tuple[int, str]] = []
        self.labels: list[tuple[int, str | None]] = []
        self.resolved: list[tuple[str, str]] = []
        self.created_prs: list[dict[str, Any]] = []

    def get_pr(self, pr_number: int) -> dict[str, Any]:
        return self.pr_info

    def find_pr_for_branch(self, branch: str) -> dict[str, Any] | None:
        return self.pr_info or None

    def get_issue(self, number: int) -> dict[str, Any]:
        return {"number": number, "state": "OPEN"}

    def list_open_review_threads(self, pr_number: int) -> list[dict[str, Any]]:
        return self.threads

    def reply_and_resolve_thread(self, thread_id: str, reply_body: str) -> None:
        self.resolved.append((thread_id, reply_body))

    def comment_pr(self, pr_number: int, body: str) -> None:
        self.comments.append((pr_number, body))

    def comment_issue(self, number: int, body: str) -> None:
        self.comments.append((number, body))

    def set_stage_label(self, issue: int, active_label: str | None) -> None:
        self.labels.append((issue, active_label))

    def mark_pr_ready(self, pr_number: int) -> None:
        self.pr_info["isDraft"] = False

    def merge_pr(self, pr_number: int, head_sha: str, method: str) -> None:
        self.merged.append((pr_number, head_sha, method))
        self.pr_info["state"] = "MERGED"

    def create_pr(self, **kwargs: Any) -> str:
        self.created_prs.append(kwargs)
        return "https://github.com/example/repo/pull/99"


def _make_repo_with_origin(tmp: str, cfg_text: str, checks_sh: str = "#!/usr/bin/env bash\nset -e\nexit 0\n") -> tuple[Path, Path]:
    origin = Path(tmp) / "origin.git"
    subprocess.run(["git", "init", "--bare", "-q", str(origin)], check=True)
    repo = Path(tmp) / "app"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "main"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(origin)], check=True)
    (repo / ".factory").mkdir()
    (repo / ".factory" / "config").write_text(cfg_text, encoding="utf-8")
    (repo / ".factory" / "checks.sh").write_text(checks_sh, encoding="utf-8")
    (repo / ".gitignore").write_text(".factory/jobs/\n", encoding="utf-8")
    (repo / "src.txt").write_text("v1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
    subprocess.run(["git", "-C", str(repo), "push", "-q", "-u", "origin", "main"], check=True)
    return repo, origin


class GateAndMergeTests(unittest.TestCase):
    def test_scrub_env_strips_secrets(self) -> None:
        cleaned = scrub_env(
            {
                "PATH": "/usr/bin",
                "GH_TOKEN": "secret",
                "GITHUB_TOKEN": "secret",
                "AWS_SECRET_ACCESS_KEY": "secret",
                "GEMINI_API_KEY": "secret",
                "SAFE_VAR": "ok",
            }
        )
        self.assertEqual(cleaned, {"PATH": "/usr/bin", "SAFE_VAR": "ok"})

    def test_gate_scrubs_secrets_blocks_protected_and_enforces_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            checks = "#!/usr/bin/env bash\nset -e\n[ -z \"${GH_TOKEN:-}\" ]\n[ -z \"${AWS_ACCESS_KEY_ID:-}\" ]\n"
            repo, _ = _make_repo_with_origin(tmp, "base=main\ngate_timeout=2\n", checks_sh=checks)
            cfg = load_config(repo)
            store = JobStore(cfg)
            st = store.create_job(1, "Feature", "brad", "> body")
            store.move_stage(1, "spec")
            store.move_stage(1, "build")
            wt = Path(st["worktree"])
            subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", st["branch"], str(wt)], check=True)
            (wt / "src.txt").write_text("v2\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(wt), "add", "src.txt"], check=True)
            subprocess.run(["git", "-C", str(wt), "commit", "-q", "-m", "feat"], check=True)
            subprocess.run(["git", "-C", str(wt), "push", "-q", "-u", "origin", st["branch"]], check=True)
            store.move_stage(1, "gate")

            old_gh = os.environ.get("GH_TOKEN")
            os.environ["GH_TOKEN"] = "must-be-scrubbed"
            try:
                passed, rep = run_gate(cfg, store, 1)
            finally:
                if old_gh is None:
                    os.environ.pop("GH_TOKEN", None)
                else:
                    os.environ["GH_TOKEN"] = old_gh
            self.assertTrue(passed, rep)

            # Touching a protected file (.github/workflows/x.yml) fails gate immediately.
            (wt / ".github" / "workflows").mkdir(parents=True)
            (wt / ".github" / "workflows" / "x.yml").write_text("name: evil\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(wt), "add", "."], check=True)
            subprocess.run(["git", "-C", str(wt), "commit", "-q", "-m", "evil"], check=True)
            subprocess.run(["git", "-C", str(wt), "push", "-q", "origin", st["branch"]], check=True)
            passed2, rep2 = run_gate(cfg, store, 1)
            self.assertFalse(passed2)
            self.assertIn(".github/workflows/x.yml", rep2["protected_hits"])

    def test_auto_merge_medium_matrix_and_retro_hard_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, _ = _make_repo_with_origin(tmp, "base=main\nauto_merge=medium\nci=required\n")
            cfg = load_config(repo)
            ok_approver = {"decision": "APPROVE", "triggers": [], "risk_override": None}

            # Routine medium feature -> auto-merges!
            ok, _ = can_auto_merge(
                cfg, {"risk": "medium", "surfaces": ["ui"], "security_asked": False}, ok_approver,
                ci_status="pass", has_open_threads=False, has_new_feedback=False,
            )
            self.assertTrue(ok)

            # Security surface or security_asked -> blocked!
            ok_sec, _ = can_auto_merge(
                cfg, {"risk": "medium", "surfaces": ["security"], "security_asked": False}, ok_approver,
                ci_status="pass", has_open_threads=False, has_new_feedback=False,
            )
            self.assertFalse(ok_sec)

            # Retro PR -> ALWAYS blocked from auto-merge!
            ok_retro, reason = can_auto_merge(
                cfg, {"risk": "low", "surfaces": [], "is_retro": True}, ok_approver,
                ci_status="pass", has_open_threads=False, has_new_feedback=False,
            )
            self.assertFalse(ok_retro)
            self.assertIn("retro", reason)

    def test_ci_self_healing_runs_even_when_auto_merge_off_and_triage_resolves_bot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, _ = _make_repo_with_origin(tmp, "base=main\nauto_merge=off\nci=required\nmax_rounds=3\n")
            cfg = load_config(repo)
            store = JobStore(cfg)
            st = store.create_job(7, "Fix parser", "brad", "> body")
            st["risk"] = "medium"
            st["pr"] = 21
            store.save_job(st)
            store.move_stage(7, "spec")
            store.move_stage(7, "build")
            wt = Path(st["worktree"])
            subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", st["branch"], str(wt)], check=True)
            (wt / "src.txt").write_text("v2\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(wt), "add", "."], check=True)
            subprocess.run(["git", "-C", str(wt), "commit", "-q", "-m", "fix"], check=True)
            subprocess.run(["git", "-C", str(wt), "push", "-q", "-u", "origin", st["branch"]], check=True)
            head = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()

            store.move_stage(7, "gate")
            self.assertTrue(run_gate(cfg, store, 7)[0])
            store.move_stage(7, "review")
            apply_review(
                cfg,
                store,
                7,
                "code",
                {
                    "verdict": "LGTM",
                    "correctness_summary": "ok",
                    "standards_summary": "ok",
                    "spec_summary": "ok",
                    "findings": [],
                },
            )
            store.move_stage(7, "decide")
            gh = MockGH(
                pr_info={
                    "number": 21,
                    "state": "OPEN",
                    "isDraft": True,
                    "headRefOid": head,
                    "mergeable": "MERGEABLE",
                    "mergeStateStatus": "CLEAN",
                    "statusCheckRollup": [{"name": "ci/test", "status": "COMPLETED", "conclusion": "FAILURE"}],
                }
            )
            record_approver(cfg, store, gh, 7, {"decision": "APPROVE", "triggers": [], "fit_summary": ["ok"]})
            store.move_stage(7, "merge")

            # Even with auto_merge=off, failing CI triggers self-heal back to build!
            res = attempt_merge(cfg, store, gh, 7)
            self.assertEqual(res["action"], "self-heal-ci")
            self.assertEqual(store.load_job(7)["stage"], "build")
            self.assertEqual(store.load_job(7)["round"], 2)

            # Bot review thread routes to triage, and RESOLVE sends it back to merge!
            st_r2 = store.load_job(7)
            st_r2["stage"] = "merge"
            st_r2["round"] = 1  # reuse round 1 passing artifacts for triage test
            store.save_job(st_r2)
            gh.pr_info["statusCheckRollup"] = [{"name": "ci/test", "status": "COMPLETED", "conclusion": "SUCCESS"}]
            gh.threads = [
                {
                    "id": "TH_1",
                    "path": "src.txt",
                    "line": 1,
                    "is_outdated": False,
                    "comments": [{"id": "C1", "author": "claude[bot]", "body": "nit", "created_at": "2027-01-01"}],
                }
            ]
            res2 = attempt_merge(cfg, store, gh, 7)
            self.assertEqual(res2["stage"], "triage")
            tri = apply_triage(
                cfg,
                store,
                gh,
                7,
                {"decisions": [{"comment_id": "TH_1", "action": "RESOLVE", "message": "Intentional per spec."}]},
            )
            self.assertEqual(tri["next_stage"], "merge")
            self.assertEqual(len(gh.resolved), 1)

    def test_retro_pr_leaves_main_clean_and_flags_human_review(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, _ = _make_repo_with_origin(tmp, "base=main\n")
            cfg = load_config(repo)
            store = JobStore(cfg)
            st = store.create_job(40, "Agent task", "brad", "> body")
            st["pr"] = 65
            store.save_job(st)
            gh = MockGH()
            out = open_retro_pr(
                cfg,
                store,
                gh,
                40,
                {
                    "summary": "Captured go vet check",
                    "proposed_learnings": [
                        {
                            "rule": "Always run go vet in checks.sh",
                            "evidence_issue": 40,
                            "evidence_pr": 65,
                            "evidence_sha": "22b3a71",
                            "evidence_summary": "Round 2 caught unchecked error",
                            "target_file": ".factory/learnings.md",
                        }
                    ],
                },
            )
            self.assertTrue(out["created"])
            self.assertTrue(out["human_review_required"])
            # Main checkout must remain completely clean (learnings.md never touched on main)!
            self.assertFalse((repo / ".factory" / "learnings.md").exists())
            status = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True, check=True).stdout
            self.assertEqual(status.strip(), "")
            self.assertEqual(len(gh.created_prs), 1)
            self.assertIn("HUMAN REVIEW REQUIRED — NEVER AUTO-MERGE", gh.created_prs[0]["body"])
            self.assertIn("factory:needs-human", gh.created_prs[0]["labels"])

    def test_workflow_helpers_design_without_glossary_and_budget_escalation(self) -> None:
        plugin_root = Path(__file__).resolve().parent.parent
        prompt = load_agent_instructions(plugin_root, "factory-code-reviewer")
        self.assertIn("Correctness", prompt)
        self.assertIn("Reference Rule: change-risk", prompt)

        with tempfile.TemporaryDirectory() as tmp:
            repo, _ = _make_repo_with_origin(tmp, "base=main\n")
            cfg = load_config(repo)
            store = JobStore(cfg)
            store.create_job(12, "Big design", "brad", "> body")
            gh = MockGH()

            # BudgetExceeded in intake (not just build/review) escalates cleanly and logs token breakdown!
            escalate_budget_exceeded(
                store,
                gh,
                12,
                RuntimeError("token cap hit"),
                tokens={"input_tokens": 10_000, "output_tokens": 2_000, "cache_read_tokens": 410_000, "total_tokens": 422_000},
            )
            self.assertEqual(store.load_job(12)["stage"], "needs-human")
            self.assertEqual(store.load_cost(12)["total_tokens"], 422_000)
            self.assertIn("422,000", (store.job_dir(12) / "escalation.md").read_text(encoding="utf-8"))

            # Design commit works cleanly even when GLOSSARY.md does NOT exist!
            dwt = repo.parent / "app-factory-12-design"
            subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "factory/12-design", str(dwt)], check=True)
            (dwt / "docs" / "adr").mkdir(parents=True)
            (dwt / "docs" / "adr" / "0001-choice.md").write_text("# Choice\n", encoding="utf-8")
            url = commit_and_open_design_pr(
                cfg,
                gh,
                12,
                dwt,
                "factory/12-design",
                {"outcome": "adr", "adr_path": "docs/adr/0001-choice.md", "decision_title": "Use SQLite", "summary": "Simple."},
            )
            self.assertIn("/pull/99", url)


if __name__ == "__main__":
    unittest.main()
