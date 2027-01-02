"""Unit & stdio integration tests for the Software Factory MCP App server."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from factory_core import FactoryError
from factory_core.config import load_config
from factory_core.state import JobStore, atomic_write_json, atomic_write_text
from mcp.factory_ui_server import (
    APP_MIME,
    APP_URI,
    FactoryMcpServer,
    build_repo_snapshot,
    discover_factory_repos,
    get_job_detail,
    get_member_detail,
)


def _init_repo(tmp: str, name: str = "sample") -> Path:
    repo = Path(tmp) / name
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "main"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
    (repo / ".factory").mkdir()
    (repo / ".factory" / "config").write_text("base=main\nauto_merge=medium\n", encoding="utf-8")
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
    return repo


class FactoryMcpServerTests(unittest.TestCase):
    def test_discovery_skips_linked_worktrees(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(tmp, "alpha")
            wt = Path(tmp) / "alpha-factory-1"
            subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "factory/1-x", str(wt)], check=True)
            found = discover_factory_repos([Path(tmp)])
            self.assertEqual(found, [repo.resolve()])

    def test_protocol_resources_tools_and_untruncated_detail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(tmp, "alpha")
            cfg = load_config(repo)
            store = JobStore(cfg)
            store.create_job(42, "Big feature", "brad", "> full issue text\n> line 2")
            store.move_stage(42, "needs-human", note="needs owner decision")
            long_esc = "FULL ESCALATION LINE\n" * 120
            atomic_write_text(store.job_dir(42) / "escalation.md", long_esc)

            srv = FactoryMcpServer(search_roots=[Path(tmp)])

            # 1. initialize
            init = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}})
            self.assertEqual(init["result"]["protocolVersion"], "2025-03-26")
            self.assertIn("resources", init["result"]["capabilities"])
            self.assertIn("tools", init["result"]["capabilities"])

            # 2. resources/list & resources/read
            rlist = srv.handle_request({"jsonrpc": "2.0", "id": 2, "method": "resources/list"})
            self.assertEqual(rlist["result"]["resources"][0]["uri"], APP_URI)
            self.assertEqual(rlist["result"]["resources"][0]["mimeType"], APP_MIME)

            rread = srv.handle_request({"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": APP_URI}})
            html = rread["result"]["contents"][0]["text"]
            self.assertIn("<!doctype html>", html.lower())
            self.assertLess(len(html.encode("utf-8")), 10 * 1024 * 1024)

            # 3. tools/list metadata checks
            tlist = srv.handle_request({"jsonrpc": "2.0", "id": 4, "method": "tools/list"})["result"]["tools"]
            by_name = {t["name"]: t for t in tlist}
            board_meta = by_name["open_factory_board"]["_meta"]
            self.assertEqual(board_meta["ui"]["resourceUri"], APP_URI)
            ep_types = {ep["type"] for ep in board_meta["com.google.antigravity/ui"]["entrypoints"]}
            self.assertEqual(ep_types, {"aux_pane", "global"})
            for app_tool in (
                "factory_get_snapshot",
                "factory_get_job_detail",
                "factory_get_member_detail",
                "factory_refresh_dag",
                "factory_trigger_reap",
            ):
                self.assertEqual(by_name[app_tool]["_meta"]["ui"]["visibility"], ["app"])
            member_schema = by_name["factory_get_member_detail"]["inputSchema"]
            self.assertEqual(member_schema["required"], ["repo", "agent"])
            self.assertEqual(member_schema["properties"]["repo"]["type"], "string")
            self.assertEqual(member_schema["properties"]["agent"]["type"], "string")

            # 4. open_factory_board with empty `{}` (entrypoint launch contract)
            opened = srv.handle_request(
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "open_factory_board", "arguments": {}}}
            )["result"]["structuredContent"]
            self.assertEqual(len(opened["repos"]), 1)
            self.assertEqual(len(opened["repos"][0]["needs_attention"]), 1)
            self.assertEqual(len(opened["repos"][0]["members"]), 9)

            # 5. factory_get_job_detail returns FULL untruncated escalation text!
            detail = srv.handle_request(
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {"name": "factory_get_job_detail", "arguments": {"repo": str(repo), "issue": 42}},
                }
            )["result"]["structuredContent"]
            self.assertEqual(detail["artifacts"]["escalation_md"], long_esc)

    def test_snapshot_and_job_detail_github_urls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(tmp, "gh-demo")
            subprocess.run(
                ["git", "-C", str(repo), "remote", "add", "origin", "https://github.com/octo/demo.git"],
                check=True,
            )
            cfg = load_config(repo)
            store = JobStore(cfg)

            st10 = store.create_job(10, "Escalated feature", "octocat", "> body")
            st10["stage"] = "needs-human"
            st10["pr"] = 77
            st10["active_agent"] = {
                "name": "factory-builder",
                "status": "working",
                "updated_at": "2027-01-01T00:00:00Z",
            }
            store.save_job(st10)

            st11 = store.create_job(11, "In progress without PR", "octocat", "> body")
            st11["stage"] = "build"
            store.save_job(st11)

            # Seed pre-existing dag-cache.json whose nodes omit URL fields (plus one pre-populated node).
            atomic_write_json(
                cfg.jobs_dir / "dag-cache.json",
                {
                    "nodes": [
                        {"issue": 10, "title": "Escalated feature", "status": "needs-human", "depends_on": [], "unmet": []},
                        {"issue": 11, "title": "In progress without PR", "status": "build", "depends_on": [], "unmet": []},
                        {"issue": 12, "title": "Queued with PR", "status": "ready", "depends_on": [], "unmet": [], "pr": 88},
                        {"issue": 13, "title": "Queued without PR", "status": "ready", "depends_on": [10], "unmet": [10]},
                        {
                            "issue": 14,
                            "title": "Already linked",
                            "status": "ready",
                            "depends_on": [],
                            "unmet": [],
                            "issue_url": "https://github.com/octo/demo/issues/14",
                            "pr_url": "https://github.com/octo/demo/pull/90",
                        },
                    ],
                    "edges": [{"from": 10, "to": 13}],
                    "cycles": [],
                },
            )

            snap = build_repo_snapshot(repo)
            base = "https://github.com/octo/demo"
            self.assertEqual(snap["repo_url"], base)

            jobs = {j["issue"]: j for j in snap["jobs"]}
            self.assertEqual(jobs[10]["issue_url"], f"{base}/issues/10")
            self.assertEqual(jobs[10]["pr_url"], f"{base}/pull/77")
            self.assertEqual(jobs[11]["issue_url"], f"{base}/issues/11")
            self.assertIsNone(jobs[11]["pr_url"])

            self.assertEqual(len(snap["needs_attention"]), 1)
            attn = snap["needs_attention"][0]
            self.assertEqual(attn["issue"], 10)
            self.assertEqual(attn["issue_url"], f"{base}/issues/10")
            self.assertEqual(attn["pr_url"], f"{base}/pull/77")

            members = {m["name"]: m for m in snap["members"]}
            active_job = members["factory-builder"]["active_job"]
            self.assertIsNotNone(active_job)
            self.assertEqual(active_job["issue_url"], f"{base}/issues/10")
            self.assertEqual(active_job["pr_url"], f"{base}/pull/77")
            self.assertIsNone(members["factory-intake"]["active_job"])

            nodes = {n["issue"]: n for n in snap["dag"]["nodes"]}
            self.assertEqual(nodes[10]["issue_url"], f"{base}/issues/10")
            self.assertEqual(nodes[10]["pr_url"], f"{base}/pull/77")
            self.assertEqual(nodes[11]["issue_url"], f"{base}/issues/11")
            self.assertIsNone(nodes[11]["pr_url"])
            self.assertEqual(nodes[12]["issue_url"], f"{base}/issues/12")
            self.assertEqual(nodes[12]["pr_url"], f"{base}/pull/88")
            self.assertEqual(nodes[13]["issue_url"], f"{base}/issues/13")
            self.assertIsNone(nodes[13]["pr_url"])
            self.assertEqual(nodes[14]["issue_url"], f"{base}/issues/14")
            self.assertEqual(nodes[14]["pr_url"], f"{base}/pull/90")

            detail10 = get_job_detail(str(repo), 10)
            self.assertEqual(detail10["repo_url"], base)
            self.assertEqual(detail10["issue_url"], f"{base}/issues/10")
            self.assertEqual(detail10["pr_url"], f"{base}/pull/77")

            detail11 = get_job_detail(str(repo), 11)
            self.assertEqual(detail11["repo_url"], base)
            self.assertEqual(detail11["issue_url"], f"{base}/issues/11")
            self.assertIsNone(detail11["pr_url"])

            srv = FactoryMcpServer(search_roots=[Path(tmp)])
            rpc_detail = srv.handle_request(
                {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "tools/call",
                    "params": {"name": "factory_get_job_detail", "arguments": {"repo": str(repo), "issue": 10}},
                }
            )["result"]["structuredContent"]
            self.assertEqual(rpc_detail["repo_url"], base)
            self.assertEqual(rpc_detail["issue_url"], f"{base}/issues/10")
            self.assertEqual(rpc_detail["pr_url"], f"{base}/pull/77")

    def test_snapshot_and_job_detail_local_repo_urls_are_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(tmp, "local-only")
            cfg = load_config(repo)
            store = JobStore(cfg)

            st20 = store.create_job(20, "Local job", "localdev", "> body")
            st20["stage"] = "needs-human"
            st20["pr"] = 55
            st20["active_agent"] = {
                "name": "factory-builder",
                "status": "working",
                "updated_at": "2027-01-01T00:00:00Z",
            }
            store.save_job(st20)

            # Even if dag-cache.json contains stale URLs, local-only repo exposes None.
            atomic_write_json(
                cfg.jobs_dir / "dag-cache.json",
                {
                    "nodes": [
                        {
                            "issue": 20,
                            "title": "Local job",
                            "status": "needs-human",
                            "depends_on": [],
                            "unmet": [],
                            "issue_url": "https://github.com/stale/repo/issues/20",
                            "pr_url": "https://github.com/stale/repo/pull/55",
                        }
                    ],
                    "edges": [],
                    "cycles": [],
                },
            )

            snap = build_repo_snapshot(repo)
            self.assertIsNone(snap["repo_url"])
            self.assertIsNone(snap["jobs"][0]["issue_url"])
            self.assertIsNone(snap["jobs"][0]["pr_url"])
            self.assertIsNone(snap["needs_attention"][0]["issue_url"])
            self.assertIsNone(snap["needs_attention"][0]["pr_url"])

            members = {m["name"]: m for m in snap["members"]}
            self.assertIsNone(members["factory-builder"]["active_job"]["issue_url"])
            self.assertIsNone(members["factory-builder"]["active_job"]["pr_url"])

            node = snap["dag"]["nodes"][0]
            self.assertIsNone(node["issue_url"])
            self.assertIsNone(node["pr_url"])

            detail = get_job_detail(str(repo), 20)
            self.assertIsNone(detail["repo_url"])
            self.assertIsNone(detail["issue_url"])
            self.assertIsNone(detail["pr_url"])

            srv = FactoryMcpServer(search_roots=[Path(tmp)])
            rpc_detail = srv.handle_request(
                {
                    "jsonrpc": "2.0",
                    "id": 8,
                    "method": "tools/call",
                    "params": {"name": "factory_get_job_detail", "arguments": {"repo": str(repo), "issue": 20}},
                }
            )["result"]["structuredContent"]
            self.assertIsNone(rpc_detail["repo_url"])
            self.assertIsNone(rpc_detail["issue_url"])
            self.assertIsNone(rpc_detail["pr_url"])

    def test_member_detail_profile_parsing_and_models(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(tmp, "profile-demo")
            (repo / ".factory" / "config").write_text(
                "base=main\nauto_merge=medium\nbuild_model=flash\napprover_model=flash\n",
                encoding="utf-8",
            )

            builder = get_member_detail(repo, "factory-builder")
            self.assertEqual(
                set(builder.keys()),
                {
                    "repo",
                    "repo_url",
                    "root",
                    "name",
                    "role",
                    "stage",
                    "description",
                    "configured_model",
                    "default_model",
                    "skills",
                    "instructions_md",
                    "active_tasks",
                    "task_history",
                    "runs",
                    "total_tokens",
                },
            )
            self.assertEqual(builder["repo"], "profile-demo")
            self.assertIsNone(builder["repo_url"])
            self.assertEqual(builder["root"], str(repo.resolve()))
            self.assertEqual(builder["name"], "factory-builder")
            self.assertEqual(builder["role"], "TDD Implementation")
            self.assertEqual(builder["stage"], "build")
            self.assertTrue(builder["description"])
            self.assertEqual(builder["configured_model"], "flash")
            self.assertEqual(builder["default_model"], "pro")
            self.assertEqual(
                builder["skills"],
                ["engineering-principles", "resiliency", "delegation-discipline"],
            )
            self.assertTrue(builder["instructions_md"])
            self.assertFalse(builder["instructions_md"].startswith("---"))
            self.assertNotIn("## Reference Rule:", builder["instructions_md"])

            approver = get_member_detail(repo, "factory-approver")
            self.assertEqual(approver["name"], "factory-approver")
            self.assertEqual(approver["role"], "Merge Approver")
            self.assertEqual(approver["stage"], "decide")
            self.assertTrue(approver["description"])
            self.assertEqual(approver["configured_model"], "flash")
            self.assertEqual(approver["default_model"], "pro")
            self.assertEqual(approver["skills"], ["delegation-discipline", "change-risk"])
            self.assertFalse(approver["instructions_md"].startswith("---"))
            self.assertNotIn("## Reference Rule:", approver["instructions_md"])

            retro = get_member_detail(repo, "factory-retro")
            self.assertEqual(retro["name"], "factory-retro")
            self.assertEqual(retro["role"], "Evidence Retro")
            self.assertEqual(retro["stage"], "retro")
            self.assertTrue(retro["description"])
            self.assertEqual(retro["configured_model"], "flash")
            self.assertEqual(retro["default_model"], "flash")
            self.assertEqual(retro["skills"], [])
            self.assertFalse(retro["instructions_md"].startswith("---"))
            self.assertNotIn("## Reference Rule:", retro["instructions_md"])

    def test_member_detail_active_tasks_ordering_detail_fallback_and_urls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(tmp, "active-demo")
            subprocess.run(
                ["git", "-C", str(repo), "remote", "add", "origin", "https://github.com/octo/demo.git"],
                check=True,
            )
            cfg = load_config(repo)
            store = JobStore(cfg)

            st10 = store.create_job(10, "Build with PR", "octocat", "> body")
            st10["stage"] = "build"
            st10["round"] = 1
            st10["pr"] = 77
            st10["active_agent"] = {
                "name": "factory-builder",
                "status": "working",
                "updated_at": "2027-01-02T00:00:00Z",
            }
            store.save_job(st10)

            st11 = store.create_job(11, "Build without PR", "octocat", "> body")
            st11["stage"] = "build"
            st11["round"] = 2
            st11["active_agent"] = {
                "name": "factory-builder",
                "status": "done",
                "detail": "explicit detail",
                "updated_at": "2027-01-02T00:00:00Z",
            }
            store.save_job(st11)

            st12 = store.create_job(12, "Newest build", "octocat", "> body")
            st12["stage"] = "build"
            st12["round"] = 1
            st12["active_agent"] = {
                "name": "factory-builder",
                "updated_at": "2027-01-03T00:00:00Z",
            }
            store.save_job(st12)

            st13 = store.create_job(13, "Other agent job", "octocat", "> body")
            st13["stage"] = "intake"
            st13["active_agent"] = {
                "name": "factory-intake",
                "status": "working",
                "updated_at": "2027-01-04T00:00:00Z",
            }
            store.save_job(st13)

            st14 = store.create_job(14, "Idle job", "octocat", "> body")
            st14["stage"] = "spec"
            store.save_job(st14)

            events_lines = [
                json.dumps(
                    {
                        "ts": "2027-01-01T10:00:00Z",
                        "repo": "active-demo",
                        "issue": 10,
                        "type": "agent_status",
                        "agent": "factory-builder",
                        "status": "working",
                        "stage": "build",
                        "round": 1,
                        "detail": "old step",
                    }
                ),
                json.dumps(
                    {
                        "ts": "2027-01-01T12:00:00Z",
                        "repo": "active-demo",
                        "issue": 10,
                        "type": "agent_status",
                        "agent": "factory-builder",
                        "status": "working",
                        "stage": "build",
                        "round": 1,
                        "detail": "running unit tests",
                    }
                ),
            ]
            atomic_write_text(store.repo_events_path, "\n".join(events_lines) + "\n")

            detail = get_member_detail(repo, "factory-builder")
            tasks = detail["active_tasks"]
            self.assertEqual([t["issue"] for t in tasks], [12, 10, 11])
            expected_keys = {
                "issue",
                "title",
                "stage",
                "round",
                "status",
                "detail",
                "updated_at",
                "issue_url",
                "pr",
                "pr_url",
            }
            for task in tasks:
                self.assertEqual(set(task.keys()), expected_keys)

            base = "https://github.com/octo/demo"
            self.assertEqual(tasks[0]["status"], "working")
            self.assertEqual(tasks[0]["detail"], "")
            self.assertIsNone(tasks[0]["pr"])
            self.assertIsNone(tasks[0]["pr_url"])
            self.assertEqual(tasks[0]["issue_url"], f"{base}/issues/12")

            self.assertEqual(tasks[1]["status"], "working")
            self.assertEqual(tasks[1]["detail"], "running unit tests")
            self.assertEqual(tasks[1]["pr"], 77)
            self.assertEqual(tasks[1]["pr_url"], f"{base}/pull/77")
            self.assertEqual(tasks[1]["issue_url"], f"{base}/issues/10")

            self.assertEqual(tasks[2]["status"], "done")
            self.assertEqual(tasks[2]["detail"], "explicit detail")
            self.assertIsNone(tasks[2]["pr"])
            self.assertIsNone(tasks[2]["pr_url"])
            self.assertEqual(tasks[2]["issue_url"], f"{base}/issues/11")

    def test_member_detail_task_history_untruncated_sources_and_missing_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(tmp, "history-demo")
            subprocess.run(
                ["git", "-C", str(repo), "remote", "add", "origin", "https://github.com/octo/demo.git"],
                check=True,
            )
            cfg = load_config(repo)
            store = JobStore(cfg)

            # Empty repo returns empty task_history cleanly.
            self.assertEqual(get_member_detail(repo, "factory-builder")["task_history"], [])

            st50 = store.create_job(50, "Primary job", "octocat", "> body")
            st50["pr"] = 99
            store.save_job(st50)
            store.create_job(51, "Secondary job", "octocat", "> body")
            store.create_job(52, "Vanished state job", "octocat", "> body")
            (store.job_dir(52) / "state.json").unlink()

            lines: list[str] = [
                # Line 1: older matching event that would be dropped if truncated to 100 lines.
                json.dumps(
                    {
                        "ts": "2026-12-01T00:00:00Z",
                        "repo": "history-demo",
                        "issue": 50,
                        "type": "agent_status",
                        "agent": "factory-builder",
                        "status": "done",
                        "stage": "build",
                        "round": 1,
                        "model": "pro",
                        "detail": "early build",
                    }
                ),
            ]
            for i in range(105):
                lines.append(
                    json.dumps(
                        {
                            "ts": f"2026-12-02T00:{i // 60:02d}:{i % 60:02d}Z",
                            "repo": "history-demo",
                            "issue": 51,
                            "type": "stage_moved",
                            "from_stage": "build",
                            "to_stage": "gate",
                            "round": 1,
                        }
                    )
                )
            lines.extend(
                [
                    "{not valid json",
                    json.dumps(
                        {
                            "ts": "2026-12-03T00:01:00Z",
                            "issue": 50,
                            "type": "job_created",
                            "stage": "intake",
                        }
                    ),
                    json.dumps(
                        {
                            "ts": "2026-12-03T00:02:00Z",
                            "issue": 50,
                            "type": "gate_completed",
                            "round": 1,
                            "passed": True,
                        }
                    ),
                    json.dumps(
                        {
                            "ts": "2026-12-03T00:03:00Z",
                            "issue": 50,
                            "type": "finding_labeled",
                            "finding_id": "r1-code-1",
                            "verdict": "upheld",
                        }
                    ),
                    json.dumps(
                        {
                            "ts": "2026-12-03T00:04:00Z",
                            "issue": 50,
                            "type": "job_outcome",
                            "outcome": "merged",
                        }
                    ),
                    json.dumps(
                        {
                            "ts": "2026-12-03T00:05:00Z",
                            "issue": 50,
                            "type": "agent_status",
                            "agent": "factory-builder",
                            "status": "working",
                            "stage": "build",
                            "round": 2,
                            "model": "pro",
                            "detail": "should be excluded",
                        }
                    ),
                    json.dumps(
                        {
                            "ts": "2026-12-03T00:06:00Z",
                            "issue": 52,
                            "type": "agent_status",
                            "agent": "factory-builder",
                            "status": "failed",
                            "stage": "build",
                            "round": 1,
                            "model": "flash",
                            "detail": "missing state failure",
                        }
                    ),
                    json.dumps(
                        {
                            "ts": "2026-12-03T00:07:00Z",
                            "issue": 50,
                            "type": "review_completed",
                            "lens": "code",
                            "round": 1,
                            "passed": True,
                            "blocking_count": 0,
                            "advisory_count": 2,
                        }
                    ),
                    json.dumps(
                        {
                            "ts": "2026-12-03T00:08:00Z",
                            "issue": 50,
                            "type": "review_completed",
                            "lens": "security",
                            "round": 1,
                            "passed": False,
                            "blocking_count": 1,
                            "advisory_count": 0,
                        }
                    ),
                    json.dumps(
                        {
                            "ts": "2026-12-03T00:09:00Z",
                            "issue": 50,
                            "type": "review_completed",
                            "lens": "ui",
                            "round": 1,
                            "passed": True,
                            "blocking_count": 0,
                            "advisory_count": 0,
                        }
                    ),
                    json.dumps(
                        {
                            "ts": "2026-12-03T00:10:00Z",
                            "issue": 50,
                            "type": "intake_recorded",
                            "decision": "ACCEPT",
                            "risk": "low",
                            "surfaces": ["mcp"],
                        }
                    ),
                    json.dumps(
                        {
                            "ts": "2026-12-03T00:11:00Z",
                            "issue": 50,
                            "type": "spec_recorded",
                            "criteria_count": 7,
                        }
                    ),
                    json.dumps(
                        {
                            "ts": "2026-12-03T00:12:00Z",
                            "issue": 50,
                            "type": "approver_recorded",
                            "decision": "APPROVE",
                            "triggers": [],
                            "risk_override": None,
                        }
                    ),
                    json.dumps(
                        {
                            "ts": "2026-12-03T00:13:00Z",
                            "issue": 50,
                            "type": "triage_completed",
                            "round": 1,
                            "resolved": 2,
                            "fixes": 1,
                            "asks": 0,
                        }
                    ),
                    json.dumps(
                        {
                            "ts": "2026-12-03T00:14:00Z",
                            "issue": 50,
                            "type": "retro_pr_opened",
                            "pr_url": "https://github.com/octo/demo/pull/120",
                            "count": 2,
                        }
                    ),
                ]
            )
            atomic_write_text(store.repo_events_path, "\n".join(lines) + "\n")

            ledger_lines = [
                "time\tjob\tround\tevent\tsubject\tresult\tsource\thead\tmodel\tversions\tnote",
                "2026-12-04T00:01:00Z\t50\t1\tmove\tbuild->gate\tgate\tfactory-builder\tabc\tpro\tfactory=2.0.0\tpushed",
                "2026-12-04T00:02:00Z\t50\t1\treview\tcode\tpass\tfactory-code-reviewer\tabc\tpro\tfactory=2.0.0\tblocking=0 advisory=1",
                "2026-12-04T00:03:00Z\t50\t1\treview\tsecurity\tpass\tfactory-security-reviewer\tabc\tpro\tfactory=2.0.0\tblocking=0 advisory=0",
                "2026-12-04T00:04:00Z\t50\t0\tintake\tACCEPT\tlow\tfactory-intake\t\tflash\tfactory=2.0.0\tnone",
                "2026-12-04T00:05:00Z\t50\t1\tdecide\tAPPROVE\ttriggers=0\tfactory-approver\tabc\tpro\tfactory=2.0.0\tclean",
                "2026-12-04T00:06:00Z\t50\t1\ttriage\tbot-comments\tfix=0,resolve=2,ask=0\tfactory-triage\tabc\tflash\tfactory=2.0.0\tdone",
                "2026-12-04T00:07:00Z\t50\t1\tretro\tlearnings.md\tpr-opened\tfactory-retro\tabc\tflash\tfactory=2.0.0\t2 learnings",
                "2026-12-04T00:08:00Z\t50\t1\tfinding\tr1-code-1\tnit\tfactory-code-reviewer\tabc\tpro\tfactory=2.0.0\tskip finding",
                "2026-12-04T00:09:00Z\t50\t1\tmove\tgate->review\treview\tfactory\tabc\t\tfactory=2.0.0\tskip factory",
                "2026-12-04T00:10:00Z\t50\t1\tgate\tchecks\tpass\tgate\tabc\t\tfactory=2.0.0\tskip gate",
                "2026-12-04T00:11:00Z\t50\t1\treview\tcode\tpass\treview\tabc\t\tfactory=2.0.0\tskip review",
                "2026-12-04T00:12:00Z\t50\t1\treap\tpr\tdone\treaper\tabc\t\tfactory=2.0.0\tskip reaper",
                "2026-12-04T00:13:00Z\t50\t1\toutcome\tPR#99\tmerged\towner\tabc\t\tfactory=2.0.0\tskip owner",
                "2026-12-04T00:14:00Z\tbad\tx\tmove\tbuild->gate\tgate\tfactory-builder\tabc\tpro\tfactory=2.0.0\tnon-digit",
            ]
            atomic_write_text(store.ledger_path, "\n".join(ledger_lines) + "\n")

            # Also create a per-job events.jsonl that must NOT be double-counted when repo events.jsonl exists.
            atomic_write_text(
                store.job_dir(50) / "events.jsonl",
                json.dumps(
                    {
                        "ts": "2026-12-05T00:00:00Z",
                        "issue": 50,
                        "type": "agent_status",
                        "agent": "factory-builder",
                        "status": "done",
                        "stage": "build",
                        "round": 1,
                        "detail": "per-job duplicate",
                    }
                )
                + "\n",
            )

            expected_keys = {
                "ts",
                "issue",
                "title",
                "issue_url",
                "pr",
                "pr_url",
                "round",
                "stage",
                "result",
                "model",
                "note",
                "event",
            }
            base = "https://github.com/octo/demo"

            builder_hist = get_member_detail(repo, "factory-builder")["task_history"]
            self.assertEqual([h["ts"] for h in builder_hist], [
                "2026-12-04T00:14:00Z",
                "2026-12-04T00:01:00Z",
                "2026-12-03T00:06:00Z",
                "2026-12-01T00:00:00Z",
            ])
            for item in builder_hist:
                self.assertEqual(set(item.keys()), expected_keys)
            # Non-digit job/round safely coerced to 0
            self.assertEqual(builder_hist[0]["issue"], 0)
            self.assertEqual(builder_hist[0]["round"], 0)
            self.assertIsNone(builder_hist[0]["issue_url"])
            # Ledger move for job 50
            self.assertEqual(builder_hist[1]["event"], "ledger:move")
            self.assertEqual(builder_hist[1]["title"], "Primary job")
            self.assertEqual(builder_hist[1]["pr"], 99)
            self.assertEqual(builder_hist[1]["pr_url"], f"{base}/pull/99")
            # Missing state.json for job 52
            self.assertEqual(builder_hist[2]["issue"], 52)
            self.assertEqual(builder_hist[2]["title"], "")
            self.assertIsNone(builder_hist[2]["pr"])
            self.assertIsNone(builder_hist[2]["pr_url"])
            self.assertEqual(builder_hist[2]["issue_url"], f"{base}/issues/52")
            self.assertEqual(builder_hist[2]["result"], "failed")
            # Older event past line 100 retained
            self.assertEqual(builder_hist[3]["note"], "early build")
            self.assertEqual(builder_hist[3]["result"], "done")

            code_hist = get_member_detail(repo, "factory-code-reviewer")["task_history"]
            self.assertEqual([h["event"] for h in code_hist], ["ledger:review", "review_completed"])
            self.assertEqual(code_hist[1]["result"], "pass")

            sec_hist = get_member_detail(repo, "factory-security-reviewer")["task_history"]
            self.assertEqual([h["event"] for h in sec_hist], ["ledger:review", "review_completed"])
            self.assertEqual(sec_hist[1]["result"], "fail")

            self.assertEqual(
                [h["event"] for h in get_member_detail(repo, "factory-intake")["task_history"]],
                ["ledger:intake", "intake_recorded"],
            )
            self.assertEqual(
                [h["event"] for h in get_member_detail(repo, "factory-spec")["task_history"]],
                ["spec_recorded"],
            )
            self.assertEqual(
                [h["event"] for h in get_member_detail(repo, "factory-approver")["task_history"]],
                ["ledger:decide", "approver_recorded"],
            )
            self.assertEqual(
                [h["event"] for h in get_member_detail(repo, "factory-triage")["task_history"]],
                ["ledger:triage", "triage_completed"],
            )
            self.assertEqual(
                [h["event"] for h in get_member_detail(repo, "factory-retro")["task_history"]],
                ["ledger:retro", "retro_pr_opened"],
            )

            # Removing repo-level events.jsonl triggers fallback to per-job events.jsonl.
            store.repo_events_path.unlink()
            fallback_hist = get_member_detail(repo, "factory-builder")["task_history"]
            self.assertEqual(fallback_hist[0]["note"], "per-job duplicate")
            self.assertEqual(fallback_hist[0]["ts"], "2026-12-05T00:00:00Z")

    def test_member_detail_costs_github_and_local_only_repos(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gh_repo = _init_repo(tmp, "gh-costs")
            subprocess.run(
                ["git", "-C", str(gh_repo), "remote", "add", "origin", "https://github.com/octo/demo.git"],
                check=True,
            )
            cfg = load_config(gh_repo)
            store = JobStore(cfg)

            st1 = store.create_job(1, "First", "octocat", "> body")
            st1["pr"] = 10
            st1["active_agent"] = {"name": "factory-builder", "status": "working", "updated_at": "2027-01-01T00:00:00Z"}
            store.save_job(st1)
            st2 = store.create_job(2, "Second", "octocat", "> body")
            store.save_job(st2)

            store.record_cost(1, "build", {"total_tokens": 1200})
            store.record_cost(1, "approver", {"total_tokens": 300})
            store.record_cost(1, "review", {"total_tokens": 500})
            store.record_cost(2, "build", {"total_tokens": 800})
            store.record_cost(2, "approver", {"total_tokens": 200})
            store.record_cost(2, "review", {"total_tokens": 400})

            snap_members = {m["name"]: m for m in build_repo_snapshot(gh_repo)["members"]}
            for agent, exp_runs, exp_tokens in (
                ("factory-builder", 2, 2000),
                ("factory-approver", 2, 500),
                ("factory-code-reviewer", 2, 900),
                ("factory-security-reviewer", 2, 900),
            ):
                d = get_member_detail(gh_repo, agent)
                self.assertEqual(d["runs"], exp_runs)
                self.assertEqual(d["total_tokens"], exp_tokens)
                self.assertEqual(d["runs"], snap_members[agent]["runs"])
                self.assertEqual(d["total_tokens"], snap_members[agent]["total_tokens"])

            builder = get_member_detail(gh_repo, "factory-builder")
            base = "https://github.com/octo/demo"
            self.assertEqual(builder["repo_url"], base)
            self.assertEqual(builder["active_tasks"][0]["issue_url"], f"{base}/issues/1")
            self.assertEqual(builder["active_tasks"][0]["pr_url"], f"{base}/pull/10")

            # Local-only repo (no origin): all URLs must be None.
            local_repo = _init_repo(tmp, "local-costs")
            lcfg = load_config(local_repo)
            lstore = JobStore(lcfg)
            lst = lstore.create_job(5, "Local task", "dev", "> body")
            lst["pr"] = 15
            lst["active_agent"] = {"name": "factory-builder", "status": "working", "updated_at": "2027-01-01T00:00:00Z"}
            lstore.save_job(lst)
            lstore.set_active_agent(5, "factory-builder", status="done", detail="finished locally")
            lstore.record_cost(5, "build", {"total_tokens": 250})

            local_detail = get_member_detail(local_repo, "factory-builder")
            self.assertIsNone(local_detail["repo_url"])
            self.assertEqual(local_detail["runs"], 1)
            self.assertEqual(local_detail["total_tokens"], 250)
            self.assertEqual(local_detail["active_tasks"][0]["pr"], 15)
            self.assertIsNone(local_detail["active_tasks"][0]["issue_url"])
            self.assertIsNone(local_detail["active_tasks"][0]["pr_url"])
            self.assertEqual(len(local_detail["task_history"]), 1)
            self.assertEqual(local_detail["task_history"][0]["pr"], 15)
            self.assertIsNone(local_detail["task_history"][0]["issue_url"])
            self.assertIsNone(local_detail["task_history"][0]["pr_url"])

    def test_member_detail_rejects_invalid_agents_and_repo_allowlist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            allowed_root = Path(tmp) / "allowed"
            allowed_root.mkdir()
            other_root = Path(tmp) / "other"
            other_root.mkdir()
            non_repo = Path(tmp) / "plain-dir"
            non_repo.mkdir()

            allowed_repo = _init_repo(str(allowed_root), "repo-a")
            outside_repo = _init_repo(str(other_root), "repo-b")

            for bad_agent in ("not-an-agent", "", 123):
                with self.assertRaises(FactoryError):
                    get_member_detail(allowed_repo, bad_agent)  # type: ignore[arg-type]

            srv = FactoryMcpServer(search_roots=[allowed_root])

            # Allowed repo & valid agent returns structuredContent matching get_member_detail().
            ok_resp = srv.handle_request(
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "tools/call",
                    "params": {
                        "name": "factory_get_member_detail",
                        "arguments": {"repo": str(allowed_repo), "agent": "factory-builder"},
                    },
                }
            )
            self.assertEqual(
                ok_resp["result"]["structuredContent"],
                get_member_detail(str(allowed_repo), "factory-builder"),
            )

            # Invalid agent values return -32000.
            for idx, bad_agent in enumerate(("not-an-agent", "   ", 123), start=20):
                err = srv.handle_request(
                    {
                        "jsonrpc": "2.0",
                        "id": idx,
                        "method": "tools/call",
                        "params": {
                            "name": "factory_get_member_detail",
                            "arguments": {"repo": str(allowed_repo), "agent": bad_agent},
                        },
                    }
                )
                self.assertEqual(err["error"]["code"], -32000)

            # Disallowed / invalid repo values return -32000 before calling get_member_detail().
            with mock.patch("mcp.factory_ui_server.get_member_detail") as patched_detail:
                for idx, bad_repo in enumerate((str(outside_repo), str(non_repo), "", "   ", 123), start=30):
                    err = srv.handle_request(
                        {
                            "jsonrpc": "2.0",
                            "id": idx,
                            "method": "tools/call",
                            "params": {
                                "name": "factory_get_member_detail",
                                "arguments": {"repo": bad_repo, "agent": "factory-builder"},
                            },
                        }
                    )
                    self.assertEqual(err["error"]["code"], -32000)
                patched_detail.assert_not_called()

    def test_ui_bundle_routes_github_links_through_open_link(self) -> None:
        srv = FactoryMcpServer()
        html = srv.handle_request({"jsonrpc": "2.0", "id": 9, "method": "resources/read", "params": {"uri": APP_URI}})[
            "result"
        ]["contents"][0]["text"]
        self.assertIn("openLink", html)
        self.assertIn("stopPropagation", html)
        self.assertIn("gh-link", html)

    def test_stdio_launcher_end_to_end(self) -> None:
        plugin_root = Path(__file__).resolve().parent.parent
        launcher = plugin_root / "bin" / "factory-ui-server"
        msgs = "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
                json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
            ]
        ) + "\n"
        proc = subprocess.run(
            ["bash", str(launcher)],
            input=msgs,
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        lines = [json.loads(ln) for ln in proc.stdout.splitlines() if ln.strip()]
        self.assertEqual([ln["id"] for ln in lines], [1, 2, 3])
        self.assertTrue(any(t["name"] == "open_factory_board" for t in lines[2]["result"]["tools"]))


if __name__ == "__main__":
    unittest.main()
