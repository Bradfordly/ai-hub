"""Unit tests for JobStore state machine, locking, ledger, DAG scheduler, and reaper."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from factory_core import RefusalError
from factory_core.config import load_config
from factory_core.dag import build_dag, parse_dependencies
from factory_core.reaper import reap_workspace
from factory_core.state import JobStore, factory_lock


class FakeGitHub:
    def __init__(self, prs: dict[int, dict[str, Any]] | None = None, issues: dict[int, dict[str, Any]] | None = None):
        self.prs = prs or {}
        self.issues = issues or {}
        self.label_calls: list[tuple[int, str | None]] = []

    def get_pr(self, pr_number: int) -> dict[str, Any]:
        return self.prs[pr_number]

    def find_pr_for_branch(self, branch: str) -> dict[str, Any] | None:
        return None

    def get_issue(self, number: int) -> dict[str, Any]:
        return self.issues.get(number, {"number": number, "state": "OPEN"})

    def set_stage_label(self, issue: int, active_label: str | None) -> None:
        self.label_calls.append((issue, active_label))


def _make_git_repo(tmp: str, name: str = "demo", cfg_text: str = "base=main\nmax_rounds=2\n") -> Path:
    repo = Path(tmp) / name
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "main"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    (repo / ".factory").mkdir()
    (repo / ".factory" / "config").write_text(cfg_text, encoding="utf-8")
    (repo / "README.md").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
    return repo


class StateAndLedgerTests(unittest.TestCase):
    def test_moves_locking_ledger_and_legacy_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_git_repo(tmp)
            cfg = load_config(repo)
            store = JobStore(cfg)

            # Exclusive lock blocks overlapping run.
            with factory_lock(cfg.jobs_dir):
                with self.assertRaises(RefusalError):
                    with factory_lock(cfg.jobs_dir, blocking=False):
                        pass

            st = store.create_job(10, "Add cache", "brad", "> body")
            self.assertEqual(st["stage"], "intake")

            # Illegal transition refused.
            with self.assertRaises(RefusalError):
                store.move_stage(10, "merge")

            # Legal path: intake -> spec -> build -> gate -> review -> build (r2) -> gate -> review (max_rounds=2 refuses r3).
            store.move_stage(10, "spec")
            store.move_stage(10, "build")
            self.assertEqual(store.load_job(10)["round"], 1)
            store.move_stage(10, "gate")
            store.move_stage(10, "review")
            fid = store.record_finding(10, 1, "code", 1, "should-fix", "a.py:1", "nil bug")
            store.label_finding(10, fid, "upheld", "owner", "confirmed bug")
            findings = store.list_findings(10)
            self.assertEqual(findings[0]["label"], "upheld")

            store.move_stage(10, "build")
            self.assertEqual(store.load_job(10)["round"], 2)
            store.move_stage(10, "gate")
            store.move_stage(10, "review")
            with self.assertRaises(RefusalError):
                store.move_stage(10, "build")

            # Legacy v1 plain-text job folder imports cleanly.
            legacy = cfg.jobs_dir / "5"
            legacy.mkdir(parents=True)
            (legacy / "stage").write_text("ready\n", encoding="utf-8")
            (legacy / "pr").write_text("9\n", encoding="utf-8")
            (legacy / "branch").write_text("factory/5-legacy\n", encoding="utf-8")
            imported = store.load_job(5)
            self.assertEqual(imported["stage"], "ready")
            self.assertEqual(imported["pr"], 9)


class DagTests(unittest.TestCase):
    def test_parses_dependencies_and_ignores_code_blocks(self) -> None:
        body = (
            "Depends on #43, #44 and #45\n"
            "Blocked by: #46\n"
            "```\nDepends on #999\n```\n"
            "Inline `Depends on #888` ignored.\n"
        )
        self.assertEqual(parse_dependencies(body, self_issue=45), [43, 44, 46])

    def test_ready_queue_respects_deps_closed_and_cycles(self) -> None:
        issues = [
            {"number": 1, "title": "Base", "state": "OPEN", "body": ""},
            {"number": 2, "title": "Needs 1", "state": "OPEN", "body": "Depends on #1"},
            {"number": 3, "title": "Needs closed 99", "state": "OPEN", "body": "Blocked by #99"},
            {"number": 4, "title": "Cycle A", "state": "OPEN", "body": "Depends on #5"},
            {"number": 5, "title": "Cycle B", "state": "OPEN", "body": "Depends on #4"},
            {"number": 6, "title": "GH blockedBy", "state": "OPEN", "body": "", "blocked_by": [1]},
        ]
        dag = build_dag(issues, closed_issues={99})
        self.assertEqual(dag.ready_queue(set(), slots=5), [1, 3])
        self.assertEqual(dag.blocked_map()[2], [1])
        self.assertEqual(dag.blocked_map()[6], [1])
        self.assertTrue(len(dag.detect_cycles()) >= 1)


class ReaperTests(unittest.TestCase):
    def test_reaps_merged_worktree_and_protects_dirty_worktree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_git_repo(tmp)
            cfg = load_config(repo)
            store = JobStore(cfg)

            # Job #5: merged PR with clean worktree -> reaped + removed + label cleared.
            st5 = store.create_job(5, "Clean feature", "brad", "> body")
            st5["pr"] = 9
            st5["stage"] = "ready"
            store.save_job(st5)
            wt5 = Path(st5["worktree"])
            subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", st5["branch"], str(wt5)], check=True)

            # Job #6: merged PR with DIRTY worktree -> marked done, label cleared, dirty worktree NOT destroyed!
            st6 = store.create_job(6, "Dirty feature", "brad", "> body")
            st6["pr"] = 10
            st6["stage"] = "ready"
            store.save_job(st6)
            wt6 = Path(st6["worktree"])
            subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", st6["branch"], str(wt6)], check=True)
            (wt6 / "uncommitted.txt").write_text("keep me\n", encoding="utf-8")

            gh = FakeGitHub(
                prs={
                    9: {"number": 9, "state": "MERGED", "mergedAt": "2027-01-01T00:00:00Z"},
                    10: {"number": 10, "state": "MERGED", "mergedAt": "2027-01-01T00:00:00Z"},
                }
            )
            rep = reap_workspace(cfg, store, gh)

            self.assertEqual(store.load_job(5)["stage"], "done")
            self.assertFalse(wt5.exists())
            self.assertEqual(store.load_job(6)["stage"], "done")
            self.assertTrue(wt6.exists())  # dirty worktree protected!
            self.assertEqual(len(rep["warnings"]), 1)
            self.assertIn((5, None), gh.label_calls)
            self.assertIn((6, None), gh.label_calls)


if __name__ == "__main__":
    unittest.main()
