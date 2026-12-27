"""实测启动 Quant MCP 并验证调用。

用法：
  python verify_install.py                 # 按 ~/.workbuddy/mcp.json 的 quant 配置实测
  python verify_install.py --config <path> # 按指定的 mcp.json 实测
  python verify_install.py --local         # 不读 mcp.json，直接用当前解释器拉起同目录 server.py

验证项：initialize、tools/list（12 个工具）、quant_health（工作站版本 10.x）、quant_resolve_intent。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser(description="Quant MCP 安装验证")
    ap.add_argument("--config", default=None, help="mcp.json 路径，默认 ~/.workbuddy/mcp.json")
    ap.add_argument("--local", action="store_true", help="不读 mcp.json，直接本地拉起 server.py")
    ap.add_argument("--name", default="quant", help="mcpServers 中的键名，默认 quant")
    args = ap.parse_args()

    if args.local:
        cmd = [sys.executable, str(Path(__file__).resolve().parent / "server.py")]
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    else:
        mcp_json = Path(args.config).expanduser() if args.config else (
            Path.home() / ".workbuddy" / "mcp.json"
        )
        if not mcp_json.is_file():
            print(f"[FAIL] 未找到 MCP 配置文件：{mcp_json}")
            print("       请先运行 install.bat / install.ps1，或加 --local 只验证本项目。")
            return 2
        cfg = json.loads(mcp_json.read_text(encoding="utf-8"))["mcpServers"][args.name]
        cmd = [cfg["command"], *cfg.get("args", [])]
        env = {**os.environ, **cfg.get("env", {})}
        print("配置文件:", mcp_json)
        print("启动命令:", " ".join(cmd))

    proc = subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", env=env,
    )

    def send(msg: dict) -> dict:
        proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        proc.stdin.flush()
        line = proc.stdout.readline()
        if not line:
            raise RuntimeError("MCP 进程提前退出：" + (proc.stderr.read()[-800:] if proc.stderr else ""))
        return json.loads(line)

    try:
        init = send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                     "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "verify_install", "version": "1"}}})
        info = init["result"]["serverInfo"]
        assert info["name"] == "quant-mcp", info
        print("initialize OK:", info)

        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        proc.stdin.flush()

        tl = send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = [t["name"] for t in tl["result"]["tools"]]
        assert len(tools) == 12 and "quant_resolve_intent" in tools, tools
        print("tools/list OK:", len(tools), "tools")

        call = send({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                     "params": {"name": "quant_health", "arguments": {}}})
        payload = json.loads(call["result"]["content"][0]["text"])
        if not (payload.get("ok") and payload["data"]["quant_version"].get("version") == "10.2"):
            print("[FAIL] quant_health 未通过：")
            print(json.dumps(payload, ensure_ascii=False, indent=2)[:1500])
            print("提示：确认本机已安装兼容的定量工作站（如 MassHunter Quant），或设置环境变量 QUANT_BIN / QUANT_ROOT 后重试。")
            return 1
        print("quant_health OK:", payload["data"]["quant_version"],
              "| quant_bin:", payload["data"]["quant_bin"],
              "| quant_root:", payload["data"]["quant_root"],
              "| Acquisition available:", payload["data"]["acquisition"]["available"])

        intent = send({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                       "params": {"name": "quant_resolve_intent",
                                  "arguments": {"query": "气质 GC-MS 跑定量并出正式报告"}}})
        ip = json.loads(intent["result"]["content"][0]["text"])
        assert ip["data"]["resolved_instrument"] == "GCMS", ip
        print("quant_resolve_intent OK:", ip["data"]["canonical_tools"])
        print("ALL CHECKS PASSED")
        return 0
    finally:
        try:
            # communicate() 会自行关闭 stdin 并读取剩余输出；先手动 close() 再
            # communicate() 在部分 Python 版本（如 3.9/3.12.16）会抛 ValueError。
            proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()


if __name__ == "__main__":
    raise SystemExit(main())
