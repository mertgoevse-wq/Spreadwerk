import gzip
import io
import json
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest import TestCase
from unittest.mock import patch

import openclaw_mcp

ENTRYPOINT = Path(__file__).resolve().parents[1] / "openclaw_mcp.py"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        self.server.paths.append(self.path)
        if self.server.redirect:
            self.send_response(302)
            self.send_header("Location", "/external-callback")
            self.end_headers()
            return
        self.send_response(200)
        encoded = json.dumps(self.server.state).encode("utf-8")
        if self.headers.get("Accept-Encoding") == "gzip":
            encoded = gzip.compress(encoded)
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_POST(self):
        self.server.posts.append((self.path, self.headers.get("X-Bot-Request"), self.headers.get("Content-Type"),
                                  self.rfile.read(int(self.headers.get("Content-Length", 0)))))
        self.send_response(202)
        self.end_headers()
        self.wfile.write(b'{"ok":true}')


class MCPTest(TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.redirect = False
        self.server.paths = []
        self.server.posts = []
        self.server.state = {
            "app": "spreadwerk", "mode": "PAPER_ONLY", "running": False,
            "coverage": {"Binance": {"fresh": 5, "eligible": 5}, "Coinbase": {"fresh": "SENSITIVE_PROMPT"},
                         "SENSITIVE_PROMPT": {"fresh": 1}},
            "account": {"trade_count": 2, "equity_eur": 888.1243, "history": ["PRIVATE_TRADE"]},
            "research": {"status": "complete", "message": "SENSITIVE_PROMPT", "report": {
                "holdout_ready": True, "holdout_rows": 150, "holdout_signals": 9,
                "holdout_positive_after_delay": 1, "paper_positive_after_delay": 0,
                "report_path": "PRIVATE_PATH",
            }},
            "qualification": {"running": True, "aligned": True, "account": {"trade_count": 3},
                              "stats": {"started_at": 100, "aligned_frames": 500,
                                        "closed_cycles": 1, "closed_cycle_net_eur": 1e-4}},
            "strategy": {"history": {"status": "running", "message": "SENSITIVE_PROMPT"}},
        }
        self.worker = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.worker.start()
        self.addCleanup(self.worker.join, 2)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def rpc(self, *calls, paper_control=False):
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
        ]
        requests.extend({"jsonrpc": "2.0", "id": i, "method": method, "params": params}
                        for i, (method, params) in enumerate(calls, 2))
        command = [sys.executable, str(ENTRYPOINT), "--port", str(self.server.server_port)]
        if paper_control:
            command.append("--allow-paper-control")
        proc = subprocess.run(command,
                              input="\n".join(map(json.dumps, requests)) + "\n", encoding="utf-8",
                              capture_output=True, timeout=8, check=True)
        return [json.loads(line) for line in proc.stdout.splitlines()]

    def test_initialization_and_exact_read_only_tool_catalog(self):
        init, catalog = self.rpc(("tools/list", {}))
        self.assertEqual(init["result"]["protocolVersion"], "2025-11-25")
        tools = catalog["result"]["tools"]
        self.assertEqual([tool["name"] for tool in tools], ["status", "research", "qualification", "swarm_status"])
        self.assertTrue(all(tool["annotations"]["readOnlyHint"] for tool in tools))
        self.assertEqual(self.server.paths, [])

    def test_only_selected_aggregate_fields_leave_the_adapter(self):
        _, *replies = self.rpc(*(("tools/call", {"name": name}) for name in ("status", "research", "qualification")))
        status, research, qualification = (reply["result"]["structuredContent"] for reply in replies)
        self.assertEqual(status["mode"], "PAPER_ONLY")
        self.assertEqual(status["venues"]["Binance"], {"fresh": 5, "eligible": 5})
        self.assertEqual(research["paper_positive_after_delay"], 0)
        self.assertEqual(research["model_study_status"], "running")
        self.assertEqual(qualification["aligned_frames"], 500)
        self.assertEqual(qualification["closed_cycles"], 1)
        self.assertEqual(self.server.paths, ["/api/state"] * 3)
        content = json.dumps(replies)
        for secret in ("SENSITIVE_PROMPT", "PRIVATE_TRADE", "PRIVATE_PATH", "888.1243", "net_eur"):
            self.assertNotIn(secret, content)

    def test_tool_rejects_commands_and_arguments_without_http(self):
        _, unknown, unexpected = self.rpc(("tools/call", {"name": "exec"}),
                                          ("tools/call", {"name": "status", "arguments": {"path": "/api/run"}}))
        self.assertEqual(unknown["error"]["code"], -32602)
        self.assertEqual(unexpected["error"]["code"], -32602)
        self.assertEqual(self.server.paths, [])

    def test_redirect_and_foreign_app_return_tool_errors(self):
        self.server.redirect = True
        _, redirect = self.rpc(("tools/call", {"name": "status"}))
        self.assertTrue(redirect["result"]["isError"])
        self.assertEqual(self.server.paths, ["/api/state"])
        self.server.redirect = False
        self.server.state["mode"] = "LIVE"
        _, foreign = self.rpc(("tools/call", {"name": "status"}))
        self.assertTrue(foreign["result"]["isError"])

    def test_start_model_study_requires_opt_in_and_validates_paper_mode_before_post(self):
        call = ("tools/call", {"name": "start_model_study", "arguments": {}})
        _, disabled = self.rpc(call)
        self.assertEqual(disabled["error"]["code"], -32602)
        self.assertEqual(self.server.paths, [])
        self.server.state["mode"] = "LIVE"
        _, rejected = self.rpc(call, paper_control=True)
        self.assertTrue(rejected["result"]["isError"])
        self.assertEqual(self.server.posts, [])
        self.server.state["mode"] = "PAPER_ONLY"
        _, catalog, started = self.rpc(("tools/list", {}), call, paper_control=True)
        study_tool = catalog["result"]["tools"][-1]
        self.assertEqual(study_tool["name"], "start_model_study")
        self.assertFalse(study_tool["annotations"]["readOnlyHint"])
        self.assertEqual(started["result"]["structuredContent"], {"accepted": True})
        self.assertEqual(self.server.paths, ["/api/state", "/api/state"])
        self.assertEqual(self.server.posts, [("/api/strategy", "1", "application/json", b"{}")])

    def test_research_enriches_safe_integer_strategy_and_cleanup_counts_without_leaks(self):
        self.server.state["strategy"] = {
            "history": {
                "status": "complete",
                "cleanup": {"deleted": 7, "remaining": 0, "verified": True},
                "report": {
                    "scope": "SENSITIVE_PROMPT",
                    "markets": [{"symbol": "SENSITIVE_PROMPT", "ending": 888.1243}, {"symbol": "ETH"}],
                    "venues_covered": ["Binance", "SENSITIVE_PROMPT", "Bitvavo"],
                    "models_trained": ["LightGBM", "PyTorch LSTM", "FinRL PPO", "SENSITIVE_PROMPT"],
                    "cleanup": {"deleted": 5, "remaining": 2},
                },
            }
        }
        _, reply = self.rpc(("tools/call", {"name": "research"}))
        research = reply["result"]["structuredContent"]
        self.assertEqual(research["model_study_status"], "complete")
        self.assertEqual(research["cleanup_deleted"], 7)
        self.assertEqual(research["cleanup_remaining"], 0)
        self.assertEqual(research["strategy_markets"], 2)
        self.assertEqual(research["strategy_venues"], 3)
        self.assertEqual(research["strategy_models"], 4)
        serialized = json.dumps(reply)
        for secret in ("SENSITIVE_PROMPT", "888.1243"):
            self.assertNotIn(secret, serialized)

    def test_swarm_tools_limit_output_and_require_control_for_start(self):
        self.server.state["swarm"] = {"status": "RUNNING", "totals": {"screened": 50, "failed": 0}, "error": "PRIVATE"}
        call = ("tools/call", {"name": "start_strategy_swarm"})
        _, status, denied = self.rpc(("tools/call", {"name": "swarm_status"}), call)
        self.assertEqual(status["result"]["structuredContent"],
                         {"status": "RUNNING", "mode": "PAPER_ONLY", "screened": 50, "failed": 0})
        self.assertEqual(denied["error"]["code"], -32602)
        _, accepted = self.rpc(call, paper_control=True)
        self.assertTrue(accepted["result"]["structuredContent"]["accepted"])
        self.assertEqual(self.server.posts, [("/api/swarm", "1", "application/json", b'{"action":"start"}')])

    def test_default_port_is_8766(self):
        seen_ports = []
        raw_stdin = io.BytesIO(
            (json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "status"}}) + "\n").encode()
        )
        fake_stdin = type("FakeStdin", (), {"buffer": raw_stdin})()
        fake_stdout = io.StringIO()

        def fake_tool_result(port, name):
            seen_ports.append((port, name))
            return {"content": [{"type": "text", "text": "{}"}], "structuredContent": {}, "isError": False}

        with (
            patch.object(sys, "argv", ["openclaw_mcp.py"]),
            patch.object(sys, "stdin", fake_stdin),
            patch.object(sys, "stdout", fake_stdout),
            patch.object(openclaw_mcp, "tool_result", side_effect=fake_tool_result),
        ):
            openclaw_mcp.main()
        self.assertEqual(seen_ports, [(8766, "status")])
