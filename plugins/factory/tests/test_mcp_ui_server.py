"""Unit & stdio integration tests for the Software Factory MCP App server."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from factory_core.config import load_config
from factory_core.state import (
    ACTIVE_STAGES,
    JobStore,
    TERMINAL_STAGES,
    WAITING_STAGES,
    atomic_write_json,
    atomic_write_text,
)
from mcp.factory_ui_server import (
    APP_MIME,
    APP_URI,
    FactoryMcpServer,
    build_repo_snapshot,
    discover_factory_repos,
    get_job_detail,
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
            for app_tool in ("factory_get_snapshot", "factory_get_job_detail", "factory_refresh_dag", "factory_trigger_reap"):
                self.assertEqual(by_name[app_tool]["_meta"]["ui"]["visibility"], ["app"])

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

    def test_ui_bundle_routes_github_links_through_open_link(self) -> None:
        srv = FactoryMcpServer()
        html = srv.handle_request({"jsonrpc": "2.0", "id": 9, "method": "resources/read", "params": {"uri": APP_URI}})[
            "result"
        ]["contents"][0]["text"]
        self.assertIn("openLink", html)
        self.assertIn("stopPropagation", html)
        self.assertIn("gh-link", html)

    def test_ui_bundle_graph_pipeline_order_arrows_and_motion(self) -> None:
        srv = FactoryMcpServer()
        html = srv.handle_request({"jsonrpc": "2.0", "id": 10, "method": "resources/read", "params": {"uri": APP_URI}})[
            "result"
        ]["contents"][0]["text"]

        # AC 1: Stage Execution Pipeline renders above Issue Dependency DAG (once each),
        # with #queued-node-banner kept above both.
        self.assertEqual(html.count("Stage Execution Pipeline"), 1)
        self.assertEqual(html.count("Issue Dependency DAG"), 1)
        pipeline_pos = html.index("Stage Execution Pipeline")
        dag_pos = html.index("Issue Dependency DAG")
        self.assertLess(pipeline_pos, dag_pos)
        self.assertLess(html.index('id="queued-node-banner"'), pipeline_pos)

        # AC 2: Distinct pipeline SVG arrowhead markers separate from DAG's #arrow.
        self.assertIn('id="arrow"', html)
        self.assertIn('marker-end="url(#arrow)"', html)
        self.assertIn('id="pipeline-arrow"', html)
        self.assertIn('marker-end="url(#pipeline-arrow)"', html)
        self.assertIn('id="pipeline-arrow-active"', html)
        self.assertIn('marker-end="url(#pipeline-arrow-active)"', html)

        # AC 3: Scoped CSS keyframes inside <style> and active-stage parity in <script>.
        style_match = re.search(r"<style>(.*?)</style>", html, re.DOTALL)
        self.assertIsNotNone(style_match)
        style_css = style_match.group(1)

        flow_kf = re.search(r"@keyframes\s+pipeline-flow\s*\{(.*?)\n\}", style_css, re.DOTALL)
        self.assertIsNotNone(flow_kf)
        self.assertIn("stroke-dashoffset", flow_kf.group(1))

        pulse_kf = re.search(r"@keyframes\s+pipeline-pulse\s*\{(.*?)\n\}", style_css, re.DOTALL)
        self.assertIsNotNone(pulse_kf)

        conn_rule = re.search(r"\.pipeline-connector-active\s*\{([^}]*)\}", style_css)
        self.assertIsNotNone(conn_rule)
        self.assertIn("pipeline-flow", conn_rule.group(1))
        self.assertIn("stroke-dasharray", conn_rule.group(1))

        node_rule = re.search(r"\.pipeline-node-active\s*\{([^}]*)\}", style_css)
        self.assertIsNotNone(node_rule)
        self.assertIn("pipeline-pulse", node_rule.group(1))

        # Base svg.dag rules must not carry animations.
        for base_match in re.finditer(r"svg\.dag[^{]*\{([^}]*)\}", style_css):
            self.assertNotIn("animation:", base_match.group(1))

        # AC 4: prefers-reduced-motion disables active pipeline node & connector animations
        # and clears stroke-dasharray so static direction stays crisp.
        prm_match = re.search(
            r"@media\s*\(\s*prefers-reduced-motion:\s*reduce\s*\)\s*\{(.*?)\n\}",
            style_css,
            re.DOTALL,
        )
        self.assertIsNotNone(prm_match)
        prm_css = prm_match.group(1)
        prm_conn = re.search(r"\.pipeline-connector-active\s*\{([^}]*)\}", prm_css)
        self.assertIsNotNone(prm_conn)
        self.assertRegex(prm_conn.group(1), r"animation:\s*none\b")
        self.assertRegex(prm_conn.group(1), r"stroke-dasharray:\s*none\b")
        prm_node = re.search(r"\.pipeline-node-active\s*\{([^}]*)\}", prm_css)
        self.assertIsNotNone(prm_node)
        self.assertRegex(prm_node.group(1), r"animation:\s*none\b")

        # Verify active-stage class names and ACTIVE_STAGES parity inside <script>.
        script_match = re.search(r"<script>(.*)</script>", html, re.DOTALL)
        self.assertIsNotNone(script_match)
        script_js = script_match.group(1)
        self.assertIn("pipeline-node-active", script_js)
        self.assertIn("pipeline-connector-active", script_js)

        set_matches = re.findall(r"new Set\(\[([^\]]+)\]\)", script_js)
        stage_sets = [
            frozenset(re.findall(r'"([^"]+)"', body))
            for body in set_matches
        ]
        self.assertIn(ACTIVE_STAGES, stage_sets)
        for st in WAITING_STAGES | TERMINAL_STAGES:
            self.assertNotIn(st, ACTIVE_STAGES)

        # Verify source contract in main.ts (active gating, incoming-only connector, marker on every connector).
        main_ts = (
            Path(__file__).resolve().parent.parent / "mcp" / "ui-src" / "src" / "main.ts"
        ).read_text(encoding="utf-8")
        self.assertIn("ACTIVE_STAGES.has(stage)", main_ts)
        self.assertIn("i === idx - 1", main_ts)
        stage_order_match = re.search(r"const STAGE_ORDER = \[(.*?)\];", main_ts, re.DOTALL)
        self.assertIsNotNone(stage_order_match)
        self.assertEqual(len(re.findall(r'"([^"]+)"', stage_order_match.group(1))), 9)
        pipeline_fn = re.search(r"function renderPipelineSvg\(.*?\n\}", main_ts, re.DOTALL)
        self.assertIsNotNone(pipeline_fn)
        pipeline_body = pipeline_fn.group(0)
        self.assertIn("i < STAGE_ORDER.length - 1", pipeline_body)
        line_tags = re.findall(r"<line\b[^>]*>", pipeline_body)
        self.assertEqual(len(line_tags), 1)
        self.assertIn("${markerEnd}", line_tags[0])
        self.assertIn('marker-end="url(#pipeline-arrow)"', pipeline_body)
        self.assertIn('marker-end="url(#pipeline-arrow-active)"', pipeline_body)
        self.assertIn('marker-end="url(#pipeline-arrow-past)"', pipeline_body)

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
