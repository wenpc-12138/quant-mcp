"""写操作安全回归测试：确认令牌、严格布尔、密码脱敏与状态文件时效性。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bridge  # noqa: E402
import contract  # noqa: E402
import quant_common  # noqa: E402

FAKE_ENV = {
    "automation_scripts": {"analyze": {"path": "C:/fake/AnalyzeBatch.automation.quant.script"}},
    "compliance": {"note": "compliance note"},
}


class WorklistConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.out = self.dir / "worklist.csv"

    def tearDown(self):
        self.tmp.cleanup()

    def _request(self, **overrides):
        req = {
            "samples": [{"name": "S01"}, {"name": "S02"}],
            "output_path": str(self.out),
        }
        req.update(overrides)
        return req

    def test_preflight_issues_token_and_execute_requires_it(self):
        pre = bridge.handle_quant_worklist_create(self._request())
        self.assertEqual(pre["mode"], "preflight")
        token = pre["data"]["confirmation_token"]
        self.assertTrue(token)
        self.assertEqual(pre["data"]["confirmation_ttl_seconds"], contract.CONFIRMATION_TTL_SECONDS)
        self.assertFalse(self.out.exists())

        with self.assertRaises(contract.QuantMCPError) as ctx:
            bridge.handle_quant_worklist_create(self._request(confirm=True))
        self.assertEqual(ctx.exception.code, "CONFIRMATION_REQUIRED")
        self.assertFalse(self.out.exists())

        done = bridge.handle_quant_worklist_create(
            self._request(confirm=True, confirmation_token=token)
        )
        self.assertEqual(done["mode"], "execute")
        self.assertTrue(done["ok"])
        self.assertTrue(self.out.is_file())

    def test_confirm_must_be_strict_bool(self):
        with self.assertRaises(contract.QuantMCPError) as ctx:
            bridge.handle_quant_worklist_create(self._request(confirm="false"))
        self.assertEqual(ctx.exception.code, "INVALID_PARAM")
        self.assertFalse(self.out.exists())

    def test_token_is_bound_to_parameters(self):
        pre = bridge.handle_quant_worklist_create(self._request())
        token = pre["data"]["confirmation_token"]
        other = self.dir / "other.csv"
        with self.assertRaises(contract.QuantMCPError) as ctx:
            bridge.handle_quant_worklist_create(
                self._request(output_path=str(other), confirm=True, confirmation_token=token)
            )
        self.assertEqual(ctx.exception.code, "CONFIRMATION_REQUIRED")
        self.assertIn("参数", str(ctx.exception))
        self.assertFalse(other.exists())

    def test_token_rejects_tampering_and_wrong_tool(self):
        pre = bridge.handle_quant_worklist_create(self._request())
        token = pre["data"]["confirmation_token"]
        tampered = token[:-2] + ("AA" if not token.endswith("AA") else "BB")
        with self.assertRaises(contract.QuantMCPError) as ctx:
            bridge.handle_quant_worklist_create(
                self._request(confirm=True, confirmation_token=tampered)
            )
        self.assertEqual(ctx.exception.code, "CONFIRMATION_REQUIRED")
        with self.assertRaises(contract.QuantMCPError) as ctx:
            contract.verify_confirmation_token("quant_analyze_batch", self._request(), token)
        self.assertEqual(ctx.exception.code, "CONFIRMATION_REQUIRED")

    def test_defaults_equivalent_between_preflight_and_execute(self):
        pre = bridge.handle_quant_worklist_create(self._request())
        done = bridge.handle_quant_worklist_create(self._request(
            confirm=True, insert_blanks=False, overwrite=False,
            confirmation_token=pre["data"]["confirmation_token"],
        ))
        self.assertTrue(done["ok"])


class ExecSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.batch_file = "demo.batch.bin"
        self.status_path = quant_common.status_file(self.dir, self.batch_file, "analyze")
        self.constants = {"DABatchPathName": str(self.dir), "DABatchFileName": self.batch_file}
        self.password = "S3cret!-pw"

    def tearDown(self):
        self.tmp.cleanup()

    def _preflight(self, args):
        with mock.patch.object(bridge, "_detect_env", return_value=FAKE_ENV):
            return bridge._exec_quant_script(
                "quant_analyze_batch", args, "analyze", self.constants, "analyze",
                self.dir, self.batch_file,
            )

    def _args(self, **extra):
        args = {"confirm": False, "password": self.password, "timeout": 30}
        args.update(extra)
        return args

    def _execute(self, args, pre, **patches):
        exec_args = dict(args, confirm=True, confirmation_token=pre["data"]["confirmation_token"])
        with mock.patch.object(bridge, "_detect_env", return_value=FAKE_ENV), \
                mock.patch.object(quant_common, "run_quant_console", **patches):
            return bridge._exec_quant_script(
                "quant_analyze_batch", exec_args, "analyze", self.constants, "analyze",
                self.dir, self.batch_file,
            )

    def _write_status(self, status="Success"):
        self.status_path.parent.mkdir(parents=True, exist_ok=True)
        body = (
            "<SequenceAutomationStatus>"
            f"<Status>{status}</Status><ErrorMessage />"
            "</SequenceAutomationStatus>"
        )
        self.status_path.write_text(body, encoding="utf-8")

    def test_timeout_message_does_not_leak_password(self):
        args = self._args()
        pre = self._preflight(args)
        error = subprocess.TimeoutExpired(
            ["QuantConsole.exe", f"-Password={self.password}"], 30
        )
        result = self._execute(args, pre, side_effect=error)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "TIMEOUT")
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn(self.password, serialized)

    def test_stale_success_status_is_rejected(self):
        self._write_status()
        before = self.status_path.stat().st_mtime_ns
        args = self._args()
        pre = self._preflight(args)
        fake = quant_common.ToolResult(returncode=0, stdout="ok", stderr="", command=[])
        result = self._execute(args, pre, return_value=fake)
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], contract.STATUS_STALE)
        self.assertEqual(result["error_code"], "STATUS_STALE")
        self.assertTrue(result["data"]["status_file_stale"])
        self.assertEqual(self.status_path.stat().st_mtime_ns, before)

    def test_fresh_success_status_is_accepted(self):
        self._write_status()  # 旧文件存在，但本次执行会改写它
        args = self._args()
        pre = self._preflight(args)

        def rewrite(*_args, **_kwargs):
            import os
            import time as _time
            self._write_status()
            new = _time.time() + 5
            os.utime(self.status_path, (new, new))
            return quant_common.ToolResult(returncode=0, stdout="ok", stderr="", command=[])

        result = self._execute(args, pre, side_effect=rewrite)
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], contract.STATUS_SUCCESS)
        self.assertFalse(result["data"]["status_file_stale"])


class RunToolTests(unittest.TestCase):
    def test_run_tool_detaches_stdin(self):
        class FakeProc:
            returncode = 0
            stdout = b"ok"
            stderr = b""

        with mock.patch.object(quant_common.subprocess, "run", return_value=FakeProc()) as run:
            result = quant_common.run_tool("C:/fake/tool.exe", ["--flag"], timeout=5)
        kwargs = run.call_args.kwargs
        self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "ok")

    def test_run_tool_timeout_has_no_command_text(self):
        with mock.patch.object(
            quant_common.subprocess, "run",
            side_effect=subprocess.TimeoutExpired(["tool.exe", "-Password=hunter2"], 5),
        ):
            with self.assertRaises(quant_common.QuantToolTimeout) as ctx:
                quant_common.run_tool("tool.exe", ["-Password=hunter2"], timeout=5)
        self.assertNotIn("hunter2", str(ctx.exception))

    def test_returned_command_redacts_password(self):
        fake = quant_common.ToolResult(
            returncode=0, stdout="ok", stderr="", command=["QuantConsole.exe", "-Password=hunter2"]
        )
        with mock.patch.object(quant_common, "find_quant_bin", return_value=Path("C:/fake")), \
                mock.patch.object(quant_common, "run_tool", return_value=fake):
            result = quant_common.run_quant_console(Path("C:/fake/s.script"), password="hunter2")
        self.assertNotIn("hunter2", " ".join(result.command))
        self.assertIn("***", " ".join(result.command))


if __name__ == "__main__":
    unittest.main()
