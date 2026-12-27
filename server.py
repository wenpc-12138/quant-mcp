"""Quant MCP Server（纯标准库，stdio NDJSON / JSON-RPC 2.0）。

把本机定量工作站（Quant）自带的自动化命令行封装为 12 个 MCP 工具，
覆盖建批处理、导入 .d 数据、定量、状态查询与报告生成。

启动：
  python server.py            # 由 MCP 宿主按 mcp.json 拉起，一般无需手工运行
  python server.py --list-tools

协议：initialize / notifications/initialized / ping / tools/list / tools/call。
stdout 仅输出 JSON-RPC 消息；诊断日志写到 stderr。
"""

from __future__ import annotations

import json
import sys
import traceback

from contract import ERROR_CODES, QuantMCPError, TOOL_SPECS, make_result
from bridge import (
    handle_quant_analyze_batch,
    handle_quant_resolve_intent,
    handle_quant_batch_status,
    handle_quant_collect_results,
    handle_quant_generate_report,
    handle_quant_health,
    handle_quant_list_methods,
    handle_quant_list_report_templates,
    handle_quant_list_samples,
    handle_quant_quantitate_batch,
    handle_quant_worklist_create,
    handle_quant_worklist_validate,
)

SERVER_NAME = "quant-mcp"
SERVER_VERSION = "1.00"
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18"}

HANDLERS = {
    "quant_resolve_intent": handle_quant_resolve_intent,
    "quant_health": handle_quant_health,
    "quant_list_samples": handle_quant_list_samples,
    "quant_list_methods": handle_quant_list_methods,
    "quant_list_report_templates": handle_quant_list_report_templates,
    "quant_batch_status": handle_quant_batch_status,
    "quant_collect_results": handle_quant_collect_results,
    "quant_worklist_create": handle_quant_worklist_create,
    "quant_worklist_validate": handle_quant_worklist_validate,
    "quant_analyze_batch": handle_quant_analyze_batch,
    "quant_quantitate_batch": handle_quant_quantitate_batch,
    "quant_generate_report": handle_quant_generate_report,
}


def log(msg: str) -> None:
    print(f"[{SERVER_NAME}] {msg}", file=sys.stderr, flush=True)


def rpc_result(req_id, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def rpc_error(req_id, code: int, message: str, data: dict | None = None) -> dict:
    err = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


def dispatch(msg: dict) -> dict | None:
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in SUPPORTED_PROTOCOLS else "2024-11-05"
        return rpc_result(req_id, {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": (
                "本机定量工作站自带的自动化封装。调用任何写操作前，先用 quant_resolve_intent 解析用户意图与术语，"
                "再按返回的 canonical_tools / resolved_instrument / suggested_params 执行；"
                "若 blocked_reasons 非空则不得调用定量工具。写操作默认 dry-run（confirm=false 仅预检），"
                "预检会返回 confirmation_token；执行时必须原样重传预检参数，并同时提供严格布尔值 "
                "confirm=true 与同一 confirmation_token（绑定参数，15 分钟内有效，服务重启后失效）。"
                "confirm 必须是布尔 true，字符串 \"false\" 会被拒绝。术语映射：进样表/排样/序列→quant_worklist_create，"
                "建批处理/导入.d/跑定量→quant_analyze_batch，重新定量→quant_quantitate_batch，"
                "出报告→quant_generate_report（template 必需）；仪器参数 LC-MS/MS/QQQ→QQQ、"
                "GC-MS/气质→GCMS、Q-TOF→QTOF、GC-TOF→TOF；ICP-MS/HPLC/GC-FID/定性分析不受支持。"
                "本项目不连接仪器、不启动采集，只处理已采集的数据与进样表文件。"
            ),
        })

    if method == "notifications/initialized" or method.startswith("notifications/"):
        return None

    if method == "ping":
        return rpc_result(req_id, {})

    if method == "tools/list":
        tools = [
            {
                "name": s["name"],
                "description": s["description"],
                "inputSchema": s["inputSchema"],
            }
            for s in TOOL_SPECS
        ]
        return rpc_result(req_id, {"tools": tools})

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if name not in HANDLERS:
            return rpc_error(req_id, -32602, f"未知工具：{name}", {"available": sorted(HANDLERS)})
        if not isinstance(arguments, dict):
            return rpc_error(req_id, -32602, "arguments 必须为 JSON 对象")
        try:
            payload = HANDLERS[name](arguments)
            is_error = not payload.get("ok", False)
        except QuantMCPError as exc:
            payload = make_result(
                name, ok=False, mode="execute", status=exc.status,
                error_code=exc.code, message=str(exc), errors=[str(exc)],
            )
            log(f"{name} 校验失败 [{exc.code}]：{exc}")
            is_error = True
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "code", "EXECUTION_ERROR")
            err_status = getattr(exc, "status", "execution_error")
            payload = make_result(
                name, ok=False, mode="execute", status=err_status,
                error_code=code if code in ERROR_CODES else "INVALID_PARAM",
                message=str(exc),
                errors=[str(exc)],
            )
            log(f"{name} 异常：{type(exc).__name__}: {exc}\n{traceback.format_exc()}")
            is_error = True
        return rpc_result(req_id, {
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
            "isError": is_error,
        })

    return rpc_error(req_id, -32601, f"不支持的方法：{method}")


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    if "--list-tools" in sys.argv:
        for spec in TOOL_SPECS:
            print(f"{spec['name']}\t{spec['category']}\t{spec['description'][:60]}")
        return 0

    log(f"started, {len(HANDLERS)} tools registered")
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            out = rpc_error(None, -32700, f"JSON 解析失败：{exc}")
            print(json.dumps(out, ensure_ascii=False), flush=True)
            continue
        if isinstance(msg, list):
            for item in msg:
                resp = dispatch(item)
                if resp is not None:
                    print(json.dumps(resp, ensure_ascii=False), flush=True)
            continue
        resp = dispatch(msg)
        if resp is not None:
            print(json.dumps(resp, ensure_ascii=False), flush=True)
    log("stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
