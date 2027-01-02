"""Unit tests for factory_core.config and factory_core.verdicts."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from factory_core import ConfigError, RefusalError
from factory_core.config import find_protected_hits, load_config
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
