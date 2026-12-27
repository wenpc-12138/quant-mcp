"""基础单元测试：契约、术语解析、mcp.json 合并逻辑与 MCP 协议冒烟（不依赖任何厂商软件）。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import contract  # noqa: E402
import register_mcp  # noqa: E402
import terminology  # noqa: E402


class ContractTests(unittest.TestCase):
    def test_tool_count_and_prefix(self):
        names = [spec["name"] for spec in contract.TOOL_SPECS]
        self.assertEqual(len(names), 12)
        self.assertEqual(len(set(names)), 12)
        for name in names:
            self.assertTrue(name.startswith("quant_"), name)
        self.assertEqual(set(names), set(contract.TOOL_MAP))

    def test_input_schema_shape(self):
        for spec in contract.TOOL_SPECS:
            self.assertEqual(spec["inputSchema"]["type"], "object")
            self.assertIn(spec["category"], ("inspect", "write"))
            self.assertTrue(spec["description"])

    def test_worklist_headers(self):
        self.assertEqual(len(contract.COMMON_EXEC_PROPS), 6)
        self.assertIn("confirm", contract.COMMON_EXEC_PROPS)
        self.assertIn("confirmation_token", contract.COMMON_EXEC_PROPS)


class TerminologyTests(unittest.TestCase):
    def test_gcms_quant_and_report(self):
        result = terminology.resolve_intent("气质 GC-MS 跑定量并出正式报告")
        self.assertEqual(result["resolved_instrument"], "GCMS")
        self.assertIn("quant_analyze_batch", result["canonical_tools"])
        self.assertIn("quant_generate_report", result["canonical_tools"])
        self.assertEqual(result["suggested_call_sequence"][0], "quant_health")

    def test_lc_msms_maps_to_qqq(self):
        result = terminology.resolve_intent("液质 LC-MS/MS 新建批处理导入 .d 定量")
        self.assertEqual(result["resolved_instrument"], "QQQ")

    def test_unsupported_instrument_is_blocked(self):
        result = terminology.resolve_intent("ICP-MS 跑定量")
        self.assertIsNone(result["resolved_instrument"])
        self.assertTrue(result["blocked_reasons"])

    def test_worklist_intent(self):
        result = terminology.resolve_intent("帮我排样生成进样表，加空白和随机化")
        self.assertIn("quant_worklist_create", result["canonical_tools"])

    def test_live_acquisition_is_blocked(self):
        result = terminology.resolve_intent("启动采集，让仪器直接进样")
        self.assertTrue(result["blocked_reasons"])
        self.assertIn("quant_worklist_create", result["blocked_reasons"][0])


class RegisterMcpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cfg = self.dir / "mcp.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_new_config(self):
        entry = register_mcp.build_entry("C:/py/python.exe", "C:/x/server.py", {"PYTHONIOENCODING": "utf-8"})
        register_mcp.merge_mcp_config(self.cfg, entry)
        data = json.loads(self.cfg.read_text(encoding="utf-8"))
        self.assertEqual(data["mcpServers"]["quant"], entry)

    def test_merge_preserves_other_servers_and_creates_backup(self):
        self.cfg.write_text(
            json.dumps({"mcpServers": {"other": {"command": "npx", "args": ["-y", "x"]},
                                       "quant": {"command": "old"}}}),
            encoding="utf-8",
        )
        entry = register_mcp.build_entry("py", "srv")
        register_mcp.merge_mcp_config(self.cfg, entry)
        data = json.loads(self.cfg.read_text(encoding="utf-8"))
        self.assertEqual(data["mcpServers"]["other"], {"command": "npx", "args": ["-y", "x"]})
        self.assertEqual(data["mcpServers"]["quant"], entry)
        self.assertTrue((self.dir / "mcp.json.bak").is_file())

    def test_invalid_json_aborts_without_changes(self):
        self.cfg.write_text("{ bad json", encoding="utf-8")
        with self.assertRaises(SystemExit):
            register_mcp.merge_mcp_config(self.cfg, register_mcp.build_entry("py", "srv"))
        self.assertEqual(self.cfg.read_text(encoding="utf-8"), "{ bad json")

    def test_uninstall_removes_only_target(self):
        self.cfg.write_text(
            json.dumps({"mcpServers": {"other": {"command": "a"}, "quant": {"command": "b"}}}),
            encoding="utf-8",
        )
        register_mcp.merge_mcp_config(self.cfg, None)
        data = json.loads(self.cfg.read_text(encoding="utf-8"))
        self.assertNotIn("quant", data["mcpServers"])
        self.assertIn("other", data["mcpServers"])


class ServerProtocolTests(unittest.TestCase):
    def test_list_tools_cli(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "server.py"), "--list-tools"],
            capture_output=True, text=True, encoding="utf-8", timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(len(lines), 12)
        self.assertTrue(lines[0].startswith("quant_resolve_intent\t"))

    def test_initialize_tools_list_ping_and_unknown_tool(self):
        proc = subprocess.Popen(
            [sys.executable, str(ROOT / "server.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )

        def send(msg: dict) -> dict:
            proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            proc.stdin.flush()
            line = proc.stdout.readline()
            if not line:
                self.fail("server exited early: " + (proc.stderr.read() if proc.stderr else ""))
            return json.loads(line)

        try:
            init = send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                         "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "ci", "version": "1"}}})
            self.assertEqual(init["result"]["serverInfo"]["name"], "quant-mcp")
            self.assertEqual(init["result"]["protocolVersion"], "2025-06-18")

            proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
            proc.stdin.flush()

            tools = send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            names = [tool["name"] for tool in tools["result"]["tools"]]
            self.assertEqual(len(names), 12)
            self.assertIn("quant_health", names)

            self.assertEqual(send({"jsonrpc": "2.0", "id": 3, "method": "ping"})["result"], {})

            unknown = send({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                            "params": {"name": "no_such_tool", "arguments": {}}})
            self.assertEqual(unknown["error"]["code"], -32602)
        finally:
            try:
                # 由 communicate() 自行关闭 stdin；先 close 再 communicate 在
                # Python 3.9/3.12.16 会报 ValueError: I/O operation on closed file。
                proc.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()


if __name__ == "__main__":
    unittest.main()
