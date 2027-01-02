"""Unit tests for factory_core.config and factory_core.verdicts."""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from factory_core import ConfigError, RefusalError, cli
from factory_core.config import find_protected_hits, load_config, update_config_settings, validate_config
from factory_core.state import atomic_write_text, factory_lock
from factory_core.verdicts import (
    evaluate_code_review,
    evaluate_security_review,
    evaluate_ui_review,
    validate_approver,
    validate_intake,
    validate_retro,
    validate_triage,
)


class ConfigTests(unittest.TestCase):
    def _init_repo(self, tmp: str, config_text: str) -> Path:
        repo = Path(tmp) / "repo"
        repo.mkdir()
        subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "main"], check=True)
        (repo / ".factory").mkdir()
        (repo / ".factory" / "config").write_text(config_text, encoding="utf-8")
        return repo

    def test_loads_auto_merge_medium_and_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._init_repo(tmp, "base=main\nauto_merge=medium\nconcurrency=2\n")
            cfg = load_config(repo)
            self.assertEqual(cfg.base, "main")
            self.assertEqual(cfg.auto_merge, "medium")
            self.assertEqual(cfg.concurrency, 2)
            self.assertEqual(cfg.ui_lens, "off")
            self.assertEqual(cfg.budget_tokens, 20_000_000)
            self.assertTrue(cfg.retro_pr)

    def test_rejects_invalid_auto_merge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._init_repo(tmp, "auto_merge=always\n")
            with self.assertRaises(ConfigError):
                load_config(repo)

    def test_protected_hits_catches_nested_agents_workflows_and_agents_md(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._init_repo(tmp, "protected=infra/prod/*\n")
            cfg = load_config(repo)
            changed = [
                "src/app.py",
                ".github/workflows/deploy.yml",
                "AGENTS.md",
                "GEMINI.md",
                "packages/web/.agents/hooks.json",
                ".factory/config",
                "infra/prod/main.tf",
            ]
            hits = find_protected_hits(changed, cfg.protected)
            self.assertEqual(
                hits,
                [
                    ".factory/config",
                    ".github/workflows/deploy.yml",
                    "AGENTS.md",
                    "GEMINI.md",
                    "infra/prod/main.tf",
                    "packages/web/.agents/hooks.json",
                ],
            )

    def _run_cli(self, args: list[str]) -> tuple[int, str, str]:
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(args)
        return code, out.getvalue(), err.getvalue()

    def test_update_config_in_place_preserves_comments_and_unrelated_keys(self) -> None:
        initial = (
            "# Factory config header\n"
            "# auto_merge=off\n"
            "base=main\n"
            "\n"
            "auto_merge=off  # keep auto-merge note\n"
            "concurrency = 1 # keep concurrency note\n"
            "ci=required\n"
            "reviewers=alice\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._init_repo(tmp, initial)
            updated = update_config_settings(repo, {"auto_merge": "medium", "concurrency": "2"})
            self.assertEqual(updated.auto_merge, "medium")
            self.assertEqual(updated.concurrency, 2)
            self.assertEqual(updated.base, "main")
            self.assertEqual(updated.ci, "required")
            self.assertEqual(updated.reviewers, ["alice"])

            expected = (
                "# Factory config header\n"
                "# auto_merge=off\n"
                "base=main\n"
                "\n"
                "auto_merge=medium  # keep auto-merge note\n"
                "concurrency = 2 # keep concurrency note\n"
                "ci=required\n"
                "reviewers=alice\n"
            )
            self.assertEqual((repo / ".factory" / "config").read_text(encoding="utf-8"), expected)

            # Updating concurrency with an int also works.
            updated_int = update_config_settings(repo, {"concurrency": 1})
            self.assertEqual(updated_int.concurrency, 1)
            self.assertIn("concurrency = 1 # keep concurrency note\n", (repo / ".factory" / "config").read_text(encoding="utf-8"))

    def test_update_config_appends_missing_keys_with_and_without_trailing_newline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with_nl = self._init_repo(tmp, "base=main\n# comment\n")
            updated = update_config_settings(with_nl, {"auto_merge": "low", "concurrency": 2})
            self.assertEqual(updated.auto_merge, "low")
            self.assertEqual(updated.concurrency, 2)
            self.assertEqual(
                (with_nl / ".factory" / "config").read_text(encoding="utf-8"),
                "base=main\n# comment\nauto_merge=low\nconcurrency=2\n",
            )

        with tempfile.TemporaryDirectory() as tmp:
            no_nl = self._init_repo(tmp, "base=main")
            updated = update_config_settings(no_nl, {"auto_merge": "medium"})
            self.assertEqual(updated.auto_merge, "medium")
            self.assertEqual(
                (no_nl / ".factory" / "config").read_text(encoding="utf-8"),
                "base=main\nauto_merge=medium\n",
            )

    def test_update_config_via_linked_worktree_writes_main_checkout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._init_repo(tmp, "base=main\nauto_merge=off\n")
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
            wt = Path(tmp) / "repo-factory-1"
            subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "factory/1-test", str(wt)], check=True)

            updated = update_config_settings(wt, {"auto_merge": "low", "concurrency": 2})
            self.assertEqual(updated.root, repo.resolve())
            self.assertEqual(load_config(repo).auto_merge, "low")
            self.assertEqual(load_config(repo).concurrency, 2)
            self.assertEqual(
                (repo / ".factory" / "config").read_text(encoding="utf-8"),
                "base=main\nauto_merge=low\nconcurrency=2\n",
            )

    def test_update_config_updates_all_duplicate_non_comment_keys(self) -> None:
        initial = (
            "base=main\n"
            "auto_merge=off\n"
            "# auto_merge=off\n"
            "auto_merge=low # duplicate\n"
            "concurrency=1\n"
            "concurrency=2\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._init_repo(tmp, initial)
            updated = update_config_settings(repo, {"auto_merge": "medium", "concurrency": 1})
            self.assertEqual(updated.auto_merge, "medium")
            self.assertEqual(updated.concurrency, 1)
            self.assertEqual(load_config(repo).auto_merge, "medium")
            self.assertEqual(load_config(repo).concurrency, 1)
            self.assertEqual(
                (repo / ".factory" / "config").read_text(encoding="utf-8"),
                (
                    "base=main\n"
                    "auto_merge=medium\n"
                    "# auto_merge=off\n"
                    "auto_merge=medium # duplicate\n"
                    "concurrency=1\n"
                    "concurrency=1\n"
                ),
            )

    def test_update_config_uses_atomic_write_and_factory_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._init_repo(tmp, "base=main\nauto_merge=off\n")
            cfg = load_config(repo)
            cfg_path = repo / ".factory" / "config"
            before = cfg_path.read_bytes()

            lock_args: list[Path] = []
            write_paths: list[Path] = []

            from contextlib import contextmanager

            @contextmanager
            def spy_lock(jobs_dir: Path, *, blocking: bool = False):
                lock_args.append(jobs_dir)
                self.assertFalse(blocking)
                with factory_lock(jobs_dir, blocking=blocking):
                    yield

            def spy_write(path: Path, text: str) -> None:
                write_paths.append(path)
                atomic_write_text(path, text)

            with (
                patch("factory_core.state.factory_lock", side_effect=spy_lock),
                patch("factory_core.state.atomic_write_text", side_effect=spy_write),
            ):
                update_config_settings(repo, {"auto_merge": "low"})

            self.assertEqual(lock_args, [cfg.jobs_dir])
            self.assertEqual(write_paths, [cfg_path.resolve()])

            # Pre-held lock raises RefusalError without modifying .factory/config.
            with_lock_before = cfg_path.read_bytes()
            with factory_lock(cfg.jobs_dir):
                with self.assertRaises(RefusalError):
                    update_config_settings(repo, {"auto_merge": "medium"})
            self.assertEqual(cfg_path.read_bytes(), with_lock_before)
            self.assertNotEqual(before, with_lock_before)

    def test_update_config_rejects_invalid_updates_and_preserves_bytes(self) -> None:
        initial = "base=main\nauto_merge=off\nconcurrency=1\n"
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._init_repo(tmp, initial)
            cfg_path = repo / ".factory" / "config"
            original_bytes = cfg_path.read_bytes()

            invalid_cases: list[dict] = [
                {},
                {"protected": "src/*"},
                {"auto_merge": "low", "ci": "none"},
                {"auto_merge": "always"},
                {"auto_merge": "OFF"},
                {"auto_merge": ""},
                {"auto_merge": None},
                {"auto_merge": 1},
                {"concurrency": 0},
                {"concurrency": 3},
                {"concurrency": "3"},
                {"concurrency": "1.5"},
                {"concurrency": 1.0},
                {"concurrency": True},
                {"concurrency": False},
                {"concurrency": None},
                {"concurrency": ""},
            ]
            for payload in invalid_cases:
                with self.subTest(payload=payload):
                    with self.assertRaises(ConfigError):
                        update_config_settings(repo, payload)
                    self.assertEqual(cfg_path.read_bytes(), original_bytes)

            # Forced validate_config() failure on candidate config leaves file unchanged.
            real_validate = validate_config

            def fail_on_medium(candidate) -> None:
                if candidate.auto_merge == "medium":
                    raise ConfigError("forced candidate failure")
                real_validate(candidate)

            with patch("factory_core.config.validate_config", side_effect=fail_on_medium):
                with self.assertRaises(ConfigError):
                    update_config_settings(repo, {"auto_merge": "medium"})
            self.assertEqual(cfg_path.read_bytes(), original_bytes)

            # Missing .factory/config raises ConfigError.
            missing_repo = Path(tmp) / "missing"
            missing_repo.mkdir()
            subprocess.run(["git", "-C", str(missing_repo), "init", "-q", "-b", "main"], check=True)
            with self.assertRaises(ConfigError):
                update_config_settings(missing_repo, {"auto_merge": "low"})

        # Already-invalid .factory/config raises ConfigError without rewriting bytes.
        with tempfile.TemporaryDirectory() as tmp:
            bad_repo = self._init_repo(tmp, "base=main\nauto_merge=invalid\n")
            bad_path = bad_repo / ".factory" / "config"
            bad_bytes = bad_path.read_bytes()
            with self.assertRaises(ConfigError):
                update_config_settings(bad_repo, {"auto_merge": "low"})
            self.assertEqual(bad_path.read_bytes(), bad_bytes)

    def test_update_config_rejects_symlinked_factory_dir_and_config_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target_repo = self._init_repo(tmp, "base=main\nauto_merge=off\n")
            target_cfg = target_repo / ".factory" / "config"
            target_bytes = target_cfg.read_bytes()

            # 1. Symlinked .factory directory pointing at another repo's .factory directory.
            sym_dir_repo = Path(tmp) / "sym-dir-repo"
            sym_dir_repo.mkdir()
            subprocess.run(["git", "-C", str(sym_dir_repo), "init", "-q", "-b", "main"], check=True)
            (sym_dir_repo / ".factory").symlink_to(target_repo / ".factory")
            with self.assertRaises(ConfigError):
                update_config_settings(sym_dir_repo, {"auto_merge": "medium"})
            self.assertEqual(target_cfg.read_bytes(), target_bytes)

            # 2. Symlinked .factory/config file pointing at another repo's .factory/config file.
            sym_file_repo = Path(tmp) / "sym-file-repo"
            sym_file_repo.mkdir()
            subprocess.run(["git", "-C", str(sym_file_repo), "init", "-q", "-b", "main"], check=True)
            (sym_file_repo / ".factory").mkdir()
            sym_cfg = sym_file_repo / ".factory" / "config"
            sym_cfg.symlink_to(target_cfg)
            with self.assertRaises(ConfigError):
                update_config_settings(sym_file_repo, {"auto_merge": "medium"})
            self.assertTrue(sym_cfg.is_symlink())
            self.assertEqual(target_cfg.read_bytes(), target_bytes)

    def test_update_config_and_lock_reject_symlinked_jobs_lock_and_git_escapes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            outside = self._init_repo(tmp, "base=main\nauto_merge=off\n")
            outside_cfg = outside / ".factory" / "config"
            outside_bytes = outside_cfg.read_bytes()
            victim = Path(tmp) / "victim.txt"
            victim.write_text("do-not-truncate\n", encoding="utf-8")
            victim_bytes = victim.read_bytes()

            # 1. Symlinked .factory/jobs directory.
            sym_jobs_repo = Path(tmp) / "sym-jobs-repo"
            sym_jobs_repo.mkdir()
            subprocess.run(["git", "-C", str(sym_jobs_repo), "init", "-q", "-b", "main"], check=True)
            (sym_jobs_repo / ".factory").mkdir()
            (sym_jobs_repo / ".factory" / "config").write_text("base=main\nauto_merge=off\n", encoding="utf-8")
            outside_jobs = Path(tmp) / "outside-jobs"
            outside_jobs.mkdir()
            (sym_jobs_repo / ".factory" / "jobs").symlink_to(outside_jobs)
            with self.assertRaises(ConfigError):
                update_config_settings(sym_jobs_repo, {"auto_merge": "low"})
            with self.assertRaises(RefusalError):
                with factory_lock(sym_jobs_repo / ".factory" / "jobs"):
                    pass
            self.assertFalse((outside_jobs / ".lock").exists())

            # 2. Symlinked .factory/jobs/.lock file.
            sym_lock_repo = Path(tmp) / "sym-lock-repo"
            sym_lock_repo.mkdir()
            subprocess.run(["git", "-C", str(sym_lock_repo), "init", "-q", "-b", "main"], check=True)
            (sym_lock_repo / ".factory" / "jobs").mkdir(parents=True)
            (sym_lock_repo / ".factory" / "config").write_text("base=main\nauto_merge=off\n", encoding="utf-8")
            (sym_lock_repo / ".factory" / "jobs" / ".lock").symlink_to(victim)
            with self.assertRaises(ConfigError):
                update_config_settings(sym_lock_repo, {"auto_merge": "low"})
            with self.assertRaises(RefusalError):
                with factory_lock(sym_lock_repo / ".factory" / "jobs"):
                    pass
            self.assertEqual(victim.read_bytes(), victim_bytes)

            # 3. Symlinked .git entry.
            sym_git_repo = Path(tmp) / "sym-git-repo"
            sym_git_repo.mkdir()
            (sym_git_repo / ".git").symlink_to(outside / ".git")
            (sym_git_repo / ".factory").mkdir()
            (sym_git_repo / ".factory" / "config").write_text("base=main\nauto_merge=off\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                update_config_settings(sym_git_repo, {"auto_merge": "low"})
            self.assertEqual(outside_cfg.read_bytes(), outside_bytes)

            # 4. .git/commondir redirection on a .git directory.
            commondir_repo = Path(tmp) / "commondir-repo"
            commondir_repo.mkdir()
            subprocess.run(["git", "-C", str(commondir_repo), "init", "-q", "-b", "main"], check=True)
            (commondir_repo / ".factory").mkdir()
            commondir_cfg = commondir_repo / ".factory" / "config"
            commondir_cfg.write_text("base=main\nauto_merge=off\n", encoding="utf-8")
            commondir_bytes = commondir_cfg.read_bytes()
            (commondir_repo / ".git" / "commondir").write_text(f"{outside.resolve() / '.git'}\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                update_config_settings(commondir_repo, {"auto_merge": "low"})
            self.assertEqual(outside_cfg.read_bytes(), outside_bytes)
            self.assertEqual(commondir_cfg.read_bytes(), commondir_bytes)

    def test_cli_config_set_valid_and_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._init_repo(tmp, "base=main\nauto_merge=off\nconcurrency=1\n")
            cfg_path = repo / ".factory" / "config"

            code, out, err = self._run_cli(["--repo", str(repo), "--json", "config", "set", "auto_merge", "low"])
            self.assertEqual(code, 0)
            self.assertEqual(err, "")
            self.assertEqual(json.loads(out), load_config(repo).to_dict())
            self.assertEqual(load_config(repo).auto_merge, "low")

            code, out, err = self._run_cli(["--repo", str(repo), "--json", "config", "set", "concurrency", "2"])
            self.assertEqual(code, 0)
            self.assertEqual(err, "")
            self.assertEqual(json.loads(out), load_config(repo).to_dict())
            self.assertEqual(load_config(repo).concurrency, 2)

            code, out, err = self._run_cli(["--repo", str(repo), "config", "set", "auto_merge", "off"])
            self.assertEqual(code, 0)
            self.assertEqual(err, "")
            self.assertEqual(json.loads(out), load_config(repo).to_dict())
            self.assertEqual(load_config(repo).auto_merge, "off")

            before_errors = cfg_path.read_bytes()
            for key, value in (
                ("protected", "infra/*"),
                ("auto_merge", "always"),
                ("concurrency", "3"),
                ("concurrency", "1.5"),
            ):
                with self.subTest(key=key, value=value):
                    code, _out, err = self._run_cli(["--repo", str(repo), "config", "set", key, value])
                    self.assertEqual(code, 2)
                    self.assertTrue(err.startswith("factory:"), f"unexpected stderr: {err!r}")
                    self.assertEqual(cfg_path.read_bytes(), before_errors)


class VerdictTests(unittest.TestCase):
    def test_code_review_advisory_nits_pass(self) -> None:
        data = {
            "verdict": "LGTM",
            "correctness_summary": "ok",
            "standards_summary": "ok",
            "spec_summary": "ok",
            "findings": [
                {
                    "severity": "nit",
                    "location": "src/a.py:10",
                    "problem": "variable name could be clearer",
                    "scenario": "readability",
                    "fix": "rename x to count",
                }
            ],
        }
        passed, blocking, advisory = evaluate_code_review(data)
        self.assertTrue(passed)
        self.assertEqual(len(blocking), 0)
        self.assertEqual(len(advisory), 1)

    def test_code_review_explicit_changes_requested_empty_findings_fails(self) -> None:
        """Regression test for P0 silent-PASS bug."""
        data = {
            "verdict": "CHANGES_REQUESTED",
            "correctness_summary": "broken",
            "standards_summary": "ok",
            "spec_summary": "ok",
            "findings": [],
        }
        passed, blocking, advisory = evaluate_code_review(data)
        self.assertFalse(passed)
        self.assertEqual(blocking, [])
        self.assertEqual(advisory, [])

    def test_code_review_lgtm_with_blocker_still_fails(self) -> None:
        data = {
            "verdict": "LGTM",
            "correctness_summary": "bug",
            "standards_summary": "ok",
            "spec_summary": "ok",
            "findings": [
                {
                    "severity": "should-fix",
                    "location": "src/a.py:5",
                    "problem": "nil deref",
                    "scenario": "empty list crashes",
                    "fix": "guard empty",
                }
            ],
        }
        passed, blocking, _ = evaluate_code_review(data)
        self.assertFalse(passed)
        self.assertEqual(len(blocking), 1)

    def test_security_review_low_is_advisory_medium_blocks_empty_findings_fails(self) -> None:
        low_only = {
            "verdict": "NO_FINDINGS",
            "scanners_ran": ["gitleaks"],
            "scanners_unavailable": [],
            "findings": [
                {
                    "severity": "low",
                    "cwe": "CWE-200",
                    "location": "docs/a.md:1",
                    "problem": "verbose example",
                    "exploit": "none",
                    "fix": "trim",
                }
            ],
        }
        passed, blocking, advisory = evaluate_security_review(low_only)
        self.assertTrue(passed)
        self.assertEqual(len(blocking), 0)
        self.assertEqual(len(advisory), 1)

        empty_fail = {**low_only, "verdict": "FINDINGS", "findings": []}
        self.assertFalse(evaluate_security_review(empty_fail)[0])

        med_fail = {
            **low_only,
            "verdict": "FINDINGS",
            "findings": [{**low_only["findings"][0], "severity": "medium"}],
        }
        self.assertFalse(evaluate_security_review(med_fail)[0])

    def test_ui_review_empty_fail_does_not_pass(self) -> None:
        data = {"verdict": "UI FAIL", "checked_flows": [], "console_errors": ["TypeError"], "findings": []}
        self.assertFalse(evaluate_ui_review(data)[0])

    def test_intake_and_approver_reject_hedged_strings(self) -> None:
        with self.assertRaises(RefusalError):
            validate_intake(
                {
                    "decision": "ACCEPT",
                    "risk": "low, maybe medium",
                    "surfaces": ["none"],
                    "request": "r",
                    "kind": "bug",
                    "scope": ["a"],
                    "out_of_scope": [],
                    "why": "w",
                }
            )
        with self.assertRaises(RefusalError):
            validate_approver({"decision": "APPROVE", "triggers": "none, except auth", "fit_summary": []})

    def test_triage_requires_exact_coverage(self) -> None:
        with self.assertRaises(RefusalError):
            validate_triage(
                {"decisions": [{"comment_id": "t1", "action": "RESOLVE", "message": "already fixed"}]},
                {"t1", "t2"},
            )
        ok = validate_triage(
            {
                "decisions": [
                    {"comment_id": "t1", "action": "RESOLVE", "message": "fixed in abc1234"},
                    {"comment_id": "t2", "action": "FIX", "message": "handle nil"},
                ]
            },
            {"t1", "t2"},
        )
        self.assertEqual(len(ok), 2)

    def test_retro_enforces_mandatory_evidence(self) -> None:
        valid = {
            "summary": "One convention",
            "proposed_learnings": [
                {
                    "rule": "Run go vet before pushing",
                    "evidence_issue": 40,
                    "evidence_pr": 65,
                    "evidence_sha": "22b3a71",
                    "evidence_summary": "Round 2 caught unused error via go vet",
                    "target_file": ".factory/learnings.md",
                }
            ],
        }
        self.assertEqual(len(validate_retro(valid)["proposed_learnings"]), 1)

        bad_sha = {**valid, "proposed_learnings": [{**valid["proposed_learnings"][0], "evidence_sha": "none"}]}
        with self.assertRaises(RefusalError):
            validate_retro(bad_sha)

        missing_pr = {**valid, "proposed_learnings": [{**valid["proposed_learnings"][0], "evidence_pr": 0}]}
        with self.assertRaises(RefusalError):
            validate_retro(missing_pr)


if __name__ == "__main__":
    unittest.main()
