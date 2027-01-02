"""Unit tests for offline GitHub URL resolution, CLI/DAG URL fields, and linked Markdown artifacts."""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any
from unittest.mock import patch

from factory_core import cli
from factory_core.config import load_config
from factory_core.dag import build_dag
from factory_core.engine import (
    apply_review,
    attempt_merge,
    build_repo_dag,
    create_job_from_github,
    record_approver,
    summarize_repo,
)
from factory_core.gate import run_gate
from factory_core.github import (
    format_issue_link,
    format_issue_md,
    format_pr_link,
    issue_url,
    pr_url,
    repo_web_url,
)
from factory_core.retro import _format_learning_entry, open_retro_pr
from factory_core.state import JobStore
from factory_core.verdicts import render_retro_pr_body
from factory_core.workflow_helpers import (
    commit_and_open_design_pr,
    escalate_budget_exceeded,
)


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True)


def _init_repo(
    tmp: str,
    name: str = "app",
    *,
    remote_url: str | None = None,
    with_bare_origin: bool = False,
    cfg_text: str = "base=main\nauto_merge=off\nci=required\nmax_rounds=2\n",
) -> Path:
    repo = Path(tmp) / name
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / ".factory").mkdir()
    (repo / ".factory" / "config").write_text(cfg_text, encoding="utf-8")
    (repo / ".factory" / "checks.sh").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".factory/jobs/\n", encoding="utf-8")
    (repo / "src.txt").write_text("v1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    if with_bare_origin:
        origin = Path(tmp) / f"{name}-origin.git"
        subprocess.run(["git", "init", "--bare", "-q", str(origin)], check=True)
        _git(repo, "remote", "add", "origin", str(origin))
        _git(repo, "push", "-q", "-u", "origin", "main")
    elif remote_url is not None:
        _git(repo, "remote", "add", "origin", remote_url)
    return repo


class FakeGH:
    def __init__(
        self,
        *,
        issues: list[dict[str, Any]] | None = None,
        closed_issues: set[int] | None = None,
        issue_details: dict[int, dict[str, Any]] | None = None,
        pr_info: dict[str, Any] | None = None,
    ) -> None:
        self.issues = issues or []
        self.closed_issues = closed_issues or set()
        self.issue_details = issue_details or {}
        self.pr_info = pr_info or {}
        self.labels: list[tuple[int, str | None]] = []
        self.comments: list[tuple[int, str]] = []
        self.created_prs: list[dict[str, Any]] = []

    def list_factory_issues(self, *, state: str = "open") -> list[dict[str, Any]]:
        return self.issues

    def list_closed_issue_numbers(self) -> set[int]:
        return self.closed_issues

    def get_issue(self, number: int) -> dict[str, Any]:
        return self.issue_details.get(
            number,
            {"number": number, "title": f"Issue {number}", "author": {"login": "alice"}, "body": ""},
        )

    def trusted_authors(self) -> set[str]:
        return {"alice"}

    def get_pr(self, pr_number: int) -> dict[str, Any]:
        return self.pr_info

    def find_pr_for_branch(self, branch: str) -> dict[str, Any] | None:
        return self.pr_info or None

    def list_open_review_threads(self, pr_number: int) -> list[dict[str, Any]]:
        return []

    def set_stage_label(self, issue: int, active_label: str | None) -> None:
        self.labels.append((issue, active_label))

    def comment_issue(self, number: int, body: str) -> None:
        self.comments.append((number, body))

    def comment_pr(self, pr_number: int, body: str) -> None:
        self.comments.append((pr_number, body))

    def create_pr(self, **kwargs: Any) -> str:
        self.created_prs.append(kwargs)
        return "https://github.com/acme/widget/pull/99"


class GitHubUrlHelperTests(unittest.TestCase):
    def test_repo_web_url_accepts_valid_github_remotes_offline(self) -> None:
        cases = [
            ("https://github.com/acme/widget", "https://github.com/acme/widget"),
            ("https://github.com/acme/widget.git", "https://github.com/acme/widget"),
            ("https://github.com/acme/widget/", "https://github.com/acme/widget"),
            ("https://github.com/acme/widget.git/", "https://github.com/acme/widget"),
            ("https://GITHUB.COM/Acme/Widget.git", "https://github.com/Acme/Widget"),
            ("https://github.com/acme/my.repo.git", "https://github.com/acme/my.repo"),
            ("https://github.com/acme/my.repo", "https://github.com/acme/my.repo"),
            ("git@github.com:acme/widget", "https://github.com/acme/widget"),
            ("git@github.com:acme/widget.git", "https://github.com/acme/widget"),
            ("git@github.com:acme/my.repo.git", "https://github.com/acme/my.repo"),
            ("ssh://git@github.com/acme/widget", "https://github.com/acme/widget"),
            ("ssh://git@github.com/acme/widget.git", "https://github.com/acme/widget"),
            ("ssh://git@github.com/acme/my.repo.git/", "https://github.com/acme/my.repo"),
        ]
        real_run = subprocess.run
        commands: list[list[str]] = []

        def spy_run(cmd: Any, *args: Any, **kwargs: Any) -> Any:
            commands.append(list(cmd))
            return real_run(cmd, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            for idx, (remote, expected) in enumerate(cases):
                with self.subTest(remote=remote):
                    repo = _init_repo(tmp, f"ok-{idx}", remote_url=remote)
                    commands.clear()
                    with patch("factory_core.github.subprocess.run", side_effect=spy_run):
                        self.assertEqual(repo_web_url(repo), expected)
                    self.assertEqual(len(commands), 1)
                    self.assertEqual(commands[0][0], "git")
                    self.assertNotEqual(commands[0][0], "gh")

    def test_repo_web_url_rejects_invalid_and_missing_remotes(self) -> None:
        invalid_remotes = [
            "https://gitlab.com/acme/widget.git",
            "https://github.com.evil.com/acme/widget.git",
            "http://github.com/acme/widget.git",
            "https://user:pass@github.com/acme/widget.git",
            "https://token@github.com/acme/widget.git",
            "ssh://user:pass@github.com/acme/widget.git",
            "ssh://other@github.com/acme/widget.git",
            "https://github.com:acme/widget.git",
            "git@github.com/acme/widget.git",
            "file:///tmp/origin.git",
            "/tmp/origin.git",
            "https://github.com/./widget.git",
            "https://github.com/../widget.git",
            "https://github.com/acme/.",
            "https://github.com/acme/..",
            "https://github.com/acme/.git",
            "https://github.com/acme/..git",
            "https://github.com/acme/...git",
            "https://github.com/acme/widget/extra",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for idx, remote in enumerate(invalid_remotes):
                with self.subTest(remote=remote):
                    repo = _init_repo(tmp, f"bad-{idx}", remote_url=remote)
                    self.assertIsNone(repo_web_url(repo))

            no_origin = _init_repo(tmp, "no-origin")
            self.assertIsNone(repo_web_url(no_origin))

            not_git = Path(tmp) / "not-git"
            not_git.mkdir()
            self.assertIsNone(repo_web_url(not_git))

    def test_url_and_markdown_link_helpers(self) -> None:
        base = "https://github.com/acme/widget"
        self.assertEqual(issue_url(base, 42), "https://github.com/acme/widget/issues/42")
        self.assertEqual(pr_url(base, 18), "https://github.com/acme/widget/pull/18")
        self.assertEqual(format_issue_link(base, 42), "[#42](https://github.com/acme/widget/issues/42)")
        self.assertEqual(format_pr_link(base, 18), "[PR #18](https://github.com/acme/widget/pull/18)")

        for empty in (None, ""):
            self.assertIsNone(issue_url(empty, 42))
            self.assertIsNone(pr_url(empty, 18))
            self.assertEqual(format_issue_link(empty, 42), "#42")
            self.assertEqual(format_pr_link(empty, 18), "PR #18")


class SummaryDagAndCliTests(unittest.TestCase):
    def _seed_two_jobs(self, repo: Path) -> JobStore:
        cfg = load_config(repo)
        store = JobStore(cfg)
        st1 = store.create_job(10, "With PR", "alice", "> body")
        st1["stage"] = "review"
        st1["pr"] = 20
        store.save_job(st1)
        st2 = store.create_job(11, "No PR", "alice", "> body")
        st2["stage"] = "build"
        store.save_job(st2)
        return store

    def test_summarize_repo_and_dag_urls_and_backward_compat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gh_repo = _init_repo(tmp, "gh-repo", remote_url="git@github.com:acme/widget.git")
            gh_store = self._seed_two_jobs(gh_repo)
            gh_cfg = load_config(gh_repo)

            summary = summarize_repo(gh_cfg, gh_store, gh=None)
            self.assertEqual(summary["repo_url"], "https://github.com/acme/widget")
            by_issue = {j["issue"]: j for j in summary["jobs"]}
            self.assertEqual(by_issue[10]["issue_url"], "https://github.com/acme/widget/issues/10")
            self.assertEqual(by_issue[10]["pr_url"], "https://github.com/acme/widget/pull/20")
            self.assertEqual(by_issue[11]["issue_url"], "https://github.com/acme/widget/issues/11")
            self.assertIsNone(by_issue[11]["pr_url"])

            fake_gh = FakeGH(
                issues=[
                    {"number": 10, "title": "With PR", "state": "OPEN", "body": ""},
                    {"number": 11, "title": "No PR", "state": "OPEN", "body": "Depends on #10"},
                ]
            )
            dag_dict = build_repo_dag(gh_cfg, gh_store, fake_gh).to_dict()
            nodes = {n["issue"]: n for n in dag_dict["nodes"]}
            self.assertEqual(nodes[10]["issue_url"], "https://github.com/acme/widget/issues/10")
            self.assertEqual(nodes[10]["pr_url"], "https://github.com/acme/widget/pull/20")
            self.assertEqual(nodes[11]["issue_url"], "https://github.com/acme/widget/issues/11")
            self.assertIsNone(nodes[11]["pr_url"])

            # Local bare origin repo -> all URL fields are None.
            local_repo = _init_repo(tmp, "local-repo", with_bare_origin=True)
            local_store = self._seed_two_jobs(local_repo)
            local_cfg = load_config(local_repo)
            local_summary = summarize_repo(local_cfg, local_store, gh=None)
            self.assertIsNone(local_summary["repo_url"])
            for j in local_summary["jobs"]:
                self.assertIsNone(j["issue_url"])
                self.assertIsNone(j["pr_url"])

            local_dag = build_repo_dag(local_cfg, local_store, fake_gh).to_dict()
            for n in local_dag["nodes"]:
                self.assertIsNone(n["issue_url"])
                self.assertIsNone(n["pr_url"])

            # Backward compatibility: build_dag() works with optional args omitted.
            legacy_dag = build_dag([{"number": 5, "title": "Legacy", "state": "OPEN", "body": ""}]).to_dict()
            self.assertIsNone(legacy_dag["nodes"][0]["issue_url"])
            self.assertIsNone(legacy_dag["nodes"][0]["pr_url"])

    def _run_cli(self, args: list[str]) -> tuple[int, str]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main(args)
        return code, buf.getvalue()

    def test_cli_status_and_has_work_github_and_local(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gh_repo = _init_repo(
                tmp,
                "gh-cli",
                remote_url="https://github.com/acme/widget.git",
                cfg_text="base=main\nconcurrency=2\n",
            )
            self._seed_two_jobs(gh_repo)

            code, out = self._run_cli(["--repo", str(gh_repo), "status", "--offline"])
            self.assertEqual(code, 0)
            self.assertIn("https://github.com/acme/widget", out)
            self.assertIn("https://github.com/acme/widget/issues/10", out)
            self.assertIn("https://github.com/acme/widget/pull/20", out)
            self.assertIn("https://github.com/acme/widget/issues/11", out)
            self.assertNotIn("](#", out)

            code, out_json = self._run_cli(["--repo", str(gh_repo), "--json", "status", "--offline"])
            self.assertEqual(code, 0)
            payload = json.loads(out_json)
            self.assertEqual(payload["repo_url"], "https://github.com/acme/widget")
            by_issue = {j["issue"]: j for j in payload["jobs"]}
            self.assertEqual(by_issue[10]["issue_url"], "https://github.com/acme/widget/issues/10")
            self.assertEqual(by_issue[10]["pr_url"], "https://github.com/acme/widget/pull/20")
            self.assertIsNone(by_issue[11]["pr_url"])

            fake_gh = FakeGH(
                issues=[
                    {"number": 12, "title": "Queued", "state": "OPEN", "body": ""},
                    {"number": 13, "title": "Blocked", "state": "OPEN", "body": "Depends on #12"},
                ]
            )
            with (
                patch("factory_core.cli.reap_workspace"),
                patch("factory_core.cli.GitHubClient", return_value=fake_gh),
            ):
                # With both slots occupied (#10 with PR, #11 without PR), verify active URLs & pr_urls.
                code, hw_both_text = self._run_cli(["--repo", str(gh_repo), "has-work"])
                self.assertEqual(code, 0)
                self.assertIn("https://github.com/acme/widget/issues/10", hw_both_text)
                self.assertIn("https://github.com/acme/widget/pull/20", hw_both_text)
                self.assertIn("https://github.com/acme/widget/issues/11", hw_both_text)

                code, hw_both_json = self._run_cli(["--repo", str(gh_repo), "--json", "has-work"])
                self.assertEqual(code, 0)
                hw_both = json.loads(hw_both_json)
                self.assertEqual(hw_both["active"], [10, 11])
                self.assertEqual(hw_both["pr_urls"], {"10": "https://github.com/acme/widget/pull/20"})

                # Free one concurrency slot so queued issue #12 appears alongside active #10.
                gh_store = JobStore(load_config(gh_repo))
                st11 = gh_store.load_job(11)
                st11["stage"] = "done"
                gh_store.save_job(st11)

                code, hw_text = self._run_cli(["--repo", str(gh_repo), "has-work"])
                self.assertEqual(code, 0)
                self.assertIn("https://github.com/acme/widget/issues/10", hw_text)
                self.assertIn("https://github.com/acme/widget/pull/20", hw_text)
                self.assertIn("https://github.com/acme/widget/issues/12", hw_text)

                code, hw_json = self._run_cli(["--repo", str(gh_repo), "--json", "has-work"])
                self.assertEqual(code, 0)
                hw = json.loads(hw_json)
                self.assertEqual(hw["active"], [10])
                self.assertEqual(hw["ready_queue"], [12])
                self.assertEqual(hw["blocked"], {"13": [12]})
                self.assertEqual(hw["repo_url"], "https://github.com/acme/widget")
                self.assertEqual(hw["active_urls"], {"10": "https://github.com/acme/widget/issues/10"})
                self.assertEqual(hw["ready_urls"], {"12": "https://github.com/acme/widget/issues/12"})
                self.assertEqual(hw["pr_urls"], {"10": "https://github.com/acme/widget/pull/20"})

            # Local-only repo preserves plain output and emits None URLs in JSON.
            local_repo = _init_repo(
                tmp,
                "local-cli",
                with_bare_origin=True,
                cfg_text="base=main\nconcurrency=2\n",
            )
            local_store = self._seed_two_jobs(local_repo)
            code, local_status = self._run_cli(["--repo", str(local_repo), "status", "--offline"])
            self.assertEqual(code, 0)
            self.assertNotIn("https://github.com", local_status)
            self.assertIn("  #10 [review] r0 PR #20", local_status)
            self.assertIn("  #11 [build] r0 no PR", local_status)

            st11_local = local_store.load_job(11)
            st11_local["stage"] = "done"
            local_store.save_job(st11_local)

            with (
                patch("factory_core.cli.reap_workspace"),
                patch("factory_core.cli.GitHubClient", return_value=fake_gh),
            ):
                code, local_hw = self._run_cli(["--repo", str(local_repo), "has-work"])
                self.assertEqual(code, 0)
                self.assertEqual(local_hw.splitlines(), ["job #10 (review)", "queue #12"])

                code, local_hw_json = self._run_cli(["--repo", str(local_repo), "--json", "has-work"])
                self.assertEqual(code, 0)
                lhw = json.loads(local_hw_json)
                self.assertIsNone(lhw["repo_url"])
                self.assertEqual(lhw["active_urls"], {"10": None})
                self.assertEqual(lhw["ready_urls"], {"12": None})
                self.assertEqual(lhw["pr_urls"], {"10": None})


class MarkdownAndWorkflowTests(unittest.TestCase):
    def test_format_issue_md_and_create_job_preserve_untrusted_body(self) -> None:
        issue = {
            "number": 42,
            "title": "Add links",
            "author": {"login": "alice"},
            "body": "See #99 and Depends on #99\n",
            "comments": [
                {
                    "author": {"login": "alice"},
                    "createdAt": "2027-01-01T00:00:00Z",
                    "body": "Comment mentions #77",
                }
            ],
        }
        base = "https://github.com/acme/widget"
        linked = format_issue_md(issue, {"alice"}, repo_url=base)
        self.assertTrue(linked.startswith("# Issue [#42](https://github.com/acme/widget/issues/42): Add links\n"))
        self.assertIn("> See #99 and Depends on #99", linked)
        self.assertIn("> Comment mentions #77", linked)

        plain = format_issue_md(issue, {"alice"})
        self.assertTrue(plain.startswith("# Issue #42: Add links\n"))
        self.assertIn("> See #99 and Depends on #99", plain)

        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(tmp, "create-job", remote_url="https://github.com/acme/widget.git")
            cfg = load_config(repo)
            store = JobStore(cfg)
            fake_gh = FakeGH(issue_details={42: issue})
            create_job_from_github(cfg, store, fake_gh, 42)
            md = (store.job_dir(42) / "issue.md").read_text(encoding="utf-8")
            self.assertTrue(md.startswith("# Issue [#42](https://github.com/acme/widget/issues/42): Add links\n"))
            self.assertIn("> See #99 and Depends on #99", md)

    def test_retro_renderers_and_open_retro_pr(self) -> None:
        data = {
            "summary": "Captured check rule",
            "proposed_learnings": [
                {
                    "rule": "Run vet before commit",
                    "evidence_issue": 40,
                    "evidence_pr": 65,
                    "evidence_sha": "abcdef1234567",
                    "evidence_summary": "Caught unchecked error",
                    "target_file": ".factory/learnings.md",
                }
            ],
        }
        base = "https://github.com/acme/widget"
        body_linked = render_retro_pr_body(40, 65, data, repo_url=base)
        self.assertIn(
            "Source job: issue [#40](https://github.com/acme/widget/issues/40) "
            "([PR #65](https://github.com/acme/widget/pull/65))",
            body_linked,
        )
        self.assertIn(
            "| 1 | Run vet before commit | [#40](https://github.com/acme/widget/issues/40) | "
            "[PR #65](https://github.com/acme/widget/pull/65) | `abcdef1234` | Caught unchecked error |",
            body_linked,
        )
        self.assertTrue(body_linked.rstrip().endswith("\nRefs #40"))

        body_plain = render_retro_pr_body(40, 65, data)
        self.assertIn("Source job: issue #40 (PR #65)", body_plain)
        self.assertIn("| 1 | Run vet before commit | #40 | PR #65 | `abcdef1234` | Caught unchecked error |", body_plain)
        self.assertTrue(body_plain.rstrip().endswith("\nRefs #40"))

        entry_linked = _format_learning_entry(data["proposed_learnings"][0], repo_url=base)
        self.assertIn(
            "issue [#40](https://github.com/acme/widget/issues/40), "
            "[PR #65](https://github.com/acme/widget/pull/65)",
            entry_linked,
        )
        entry_plain = _format_learning_entry(data["proposed_learnings"][0])
        self.assertIn("issue #40, PR #65", entry_plain)

        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(tmp, "retro-repo", with_bare_origin=True)
            cfg = load_config(repo)
            store = JobStore(cfg)
            st = store.create_job(40, "Agent task", "alice", "> body")
            st["pr"] = 65
            store.save_job(st)
            fake_gh = FakeGH()
            with patch("factory_core.retro.repo_web_url", return_value=base):
                out = open_retro_pr(cfg, store, fake_gh, 40, data)
            self.assertTrue(out["created"])
            pr = fake_gh.created_prs[0]
            self.assertEqual(pr["title"], "[Human Review] Factory retro learnings from #40")
            self.assertIn("[#40](https://github.com/acme/widget/issues/40)", pr["body"])
            self.assertIn("[PR #65](https://github.com/acme/widget/pull/65)", pr["body"])
            self.assertTrue(pr["body"].rstrip().endswith("\nRefs #40"))

            commit_subj = _git(repo, "log", "-1", "--format=%s", "origin/factory/retro-40").stdout.strip()
            self.assertEqual(commit_subj, "docs(factory): propose retro learnings from #40")
            learnings_md = _git(repo, "show", "origin/factory/retro-40:.factory/learnings.md").stdout
            self.assertIn("[#40](https://github.com/acme/widget/issues/40)", learnings_md)
            self.assertIn("[PR #65](https://github.com/acme/widget/pull/65)", learnings_md)
            self.assertEqual(_git(repo, "status", "--porcelain").stdout.strip(), "")

    def _prepare_merge_job(self, repo: Path, issue: int = 7, pr_num: int = 21) -> tuple[JobStore, str]:
        cfg = load_config(repo)
        store = JobStore(cfg)
        st = store.create_job(issue, "Merge test", "alice", "> body")
        st["risk"] = "medium"
        st["pr"] = pr_num
        store.save_job(st)
        store.move_stage(issue, "spec")
        store.move_stage(issue, "build")
        wt = Path(st["worktree"])
        _git(repo, "worktree", "add", "-q", "-b", st["branch"], str(wt))
        (wt / "src.txt").write_text("v2\n", encoding="utf-8")
        _git(wt, "add", ".")
        _git(wt, "commit", "-q", "-m", "feat")
        _git(wt, "push", "-q", "-u", "origin", st["branch"])
        head = _git(wt, "rev-parse", "HEAD").stdout.strip()
        store.move_stage(issue, "gate")
        self.assertTrue(run_gate(cfg, store, issue)[0])
        store.move_stage(issue, "review")
        apply_review(
            cfg,
            store,
            issue,
            "code",
            {
                "verdict": "LGTM",
                "correctness_summary": "ok",
                "standards_summary": "ok",
                "spec_summary": "ok",
                "findings": [],
            },
        )
        store.move_stage(issue, "decide")
        fake_gh = FakeGH(pr_info={"number": pr_num, "state": "OPEN", "headRefOid": head})
        record_approver(cfg, store, fake_gh, issue, {"decision": "APPROVE", "triggers": [], "fit_summary": ["ok"]})
        store.move_stage(issue, "merge")
        return store, head

    def test_attempt_merge_links_pr_in_feedback_and_escalation(self) -> None:
        scenarios = [
            ("github", "https://github.com/acme/widget.git", "[PR #21](https://github.com/acme/widget/pull/21)"),
            ("local", None, "PR #21"),
        ]
        for label, remote_url, expected_ref in scenarios:
            with self.subTest(remote=label):
                with tempfile.TemporaryDirectory() as tmp:
                    repo = _init_repo(tmp, f"merge-{label}", with_bare_origin=True)
                    store, head = self._prepare_merge_job(repo)
                    if remote_url:
                        _git(repo, "remote", "set-url", "origin", remote_url)
                    cfg = load_config(repo)

                    # 1. CI failure self-heal feedback.md
                    gh_ci = FakeGH(
                        pr_info={
                            "number": 21,
                            "state": "OPEN",
                            "headRefOid": head,
                            "mergeable": "MERGEABLE",
                            "mergeStateStatus": "CLEAN",
                            "statusCheckRollup": [{"name": "ci/test", "status": "COMPLETED", "conclusion": "FAILURE"}],
                        }
                    )
                    res_ci = attempt_merge(cfg, store, gh_ci, 7)
                    self.assertEqual(res_ci["action"], "self-heal-ci")
                    fb_ci = (store.round_dir(7, 2) / "feedback.md").read_text(encoding="utf-8")
                    self.assertIn(f"GitHub CI failed on {expected_ref}:", fb_ci)

                    # 2. Base-branch conflict self-heal feedback.md
                    st = store.load_job(7)
                    st["stage"] = "merge"
                    st["round"] = 1
                    store.save_job(st)
                    gh_conf = FakeGH(
                        pr_info={
                            "number": 21,
                            "state": "OPEN",
                            "headRefOid": head,
                            "mergeable": "CONFLICTING",
                            "mergeStateStatus": "DIRTY",
                            "statusCheckRollup": [],
                        }
                    )
                    res_conf = attempt_merge(cfg, store, gh_conf, 7)
                    self.assertEqual(res_conf["action"], "self-heal-conflict")
                    fb_conf = (store.round_dir(7, 2) / "feedback.md").read_text(encoding="utf-8")
                    self.assertIn(f"{expected_ref} conflicts with `origin/main`.", fb_conf)

                    # 3. Max-rounds base-branch conflict escalation.md
                    st = store.load_job(7)
                    st["stage"] = "merge"
                    st["round"] = 2
                    store.save_job(st)
                    # Copy round 1 passing artifacts to round 2 so verify_round_passed succeeds.
                    for fname in ("checks.json", "review-code.json"):
                        (store.round_dir(7, 2) / fname).write_text(
                            (store.round_dir(7, 1) / fname).read_text(encoding="utf-8"),
                            encoding="utf-8",
                        )
                    res_esc = attempt_merge(cfg, store, gh_conf, 7)
                    self.assertEqual(res_esc["action"], "escalated")
                    esc = (store.job_dir(7) / "escalation.md").read_text(encoding="utf-8")
                    self.assertIn(f"{expected_ref} conflicts with `main`.", esc)

                    if label == "github":
                        self.assertNotIn(" on PR #21:", fb_ci)
                        self.assertNotIn("\nPR #21 conflicts", fb_conf)
                        self.assertNotIn("\nPR #21 conflicts", esc)

    def test_workflow_helpers_design_pr_and_budget_escalation_links(self) -> None:
        base = "https://github.com/acme/widget"
        for label, remote_url, expected_issue in [
            ("github", f"{base}.git", f"[#12]({base}/issues/12)"),
            ("local", None, "#12"),
        ]:
            with self.subTest(remote=label):
                with tempfile.TemporaryDirectory() as tmp:
                    repo = _init_repo(tmp, f"wf-{label}", with_bare_origin=True)
                    cfg = load_config(repo)
                    store = JobStore(cfg)
                    store.create_job(12, "Big design", "alice", "> body")
                    fake_gh = FakeGH()

                    dwt = repo.parent / f"wf-{label}-design"
                    _git(repo, "worktree", "add", "-q", "-b", "factory/12-design", str(dwt))
                    (dwt / "docs" / "adr").mkdir(parents=True)
                    (dwt / "docs" / "adr" / "0001-choice.md").write_text("# Choice\n", encoding="utf-8")

                    if remote_url:
                        with patch("factory_core.workflow_helpers.repo_web_url", return_value=base):
                            commit_and_open_design_pr(
                                cfg,
                                fake_gh,
                                12,
                                dwt,
                                "factory/12-design",
                                {
                                    "outcome": "adr",
                                    "adr_path": "docs/adr/0001-choice.md",
                                    "decision_title": "Use SQLite",
                                    "summary": "Simple.",
                                },
                            )
                        _git(repo, "remote", "set-url", "origin", remote_url)
                    else:
                        commit_and_open_design_pr(
                            cfg,
                            fake_gh,
                            12,
                            dwt,
                            "factory/12-design",
                            {
                                "outcome": "adr",
                                "adr_path": "docs/adr/0001-choice.md",
                                "decision_title": "Use SQLite",
                                "summary": "Simple.",
                            },
                        )

                    pr_body = fake_gh.created_prs[0]["body"]
                    self.assertIn(f"Issue: {expected_issue}", pr_body)
                    self.assertTrue(pr_body.rstrip().endswith("\nRefs #12"))

                    escalate_budget_exceeded(store, fake_gh, 12, RuntimeError("budget hit"))
                    esc = (store.job_dir(12) / "escalation.md").read_text(encoding="utf-8")
                    self.assertIn(f"Job {expected_issue} hit its workflow budget", esc)


if __name__ == "__main__":
    unittest.main()
