"""Unit & stdio integration tests for the Software Factory MCP App server."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from factory_core.config import load_config
from factory_core.state import JobStore, atomic_write_text
from mcp.factory_ui_server import APP_MIME, APP_URI, FactoryMcpServer, discover_factory_repos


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
