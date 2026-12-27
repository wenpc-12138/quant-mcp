"""把 Quant MCP 服务端合并写入 WorkBuddy 的 mcp.json（保留其他服务器配置）。

既可作为模块被 install.py 调用，也可单独使用：
  python register_mcp.py --command <python.exe> --server <server.py> [--env K=V ...]
  python register_mcp.py --uninstall

其他 MCP 客户端（Claude Desktop、Cursor 等）的配置文件结构相同，
用 --config 指向对应文件即可。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
from pathlib import Path

SERVER_NAME = "quant"


def default_config_path() -> Path:
    return Path.home() / ".workbuddy" / "mcp.json"


def build_entry(command: str, server: str, env: dict | None = None) -> dict:
    entry: dict = {"command": command, "args": [server]}
    if env:
        entry["env"] = dict(env)
    return entry


def merge_mcp_config(
    config_path: Path | str,
    entry: dict | None,
    *,
    name: str = SERVER_NAME,
    backup: bool = True,
) -> dict:
    """把 entry 合并进 mcp.json 的 mcpServers[name]；entry=None 表示删除该项。

    写入前先备份为 mcp.json.bak；已有文件不是合法 JSON 时直接中止、不做任何修改。
    """
    config_path = Path(config_path).expanduser()
    if config_path.is_file():
        raw = config_path.read_text(encoding="utf-8-sig")
        try:
            cfg = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError as exc:
            raise SystemExit(f"[FAIL] {config_path} 不是合法 JSON，未做任何修改：{exc}")
        if not isinstance(cfg, dict):
            raise SystemExit(f"[FAIL] {config_path} 顶层不是 JSON 对象，未做任何修改")
        if backup:
            shutil.copy2(config_path, config_path.with_name(config_path.name + ".bak"))
    else:
        cfg = {}

    servers = cfg.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
    if entry is None:
        servers.pop(name, None)
    else:
        servers[name] = entry
    cfg["mcpServers"] = servers

    config_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"
    # Python 3.9 的 Path.write_text 不支持 newline 参数（3.10 才加入），这里用 open
    # 保持 Python 3.9+ 兼容，并固定写出 LF 换行。
    with open(config_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return cfg


def main() -> int:
    ap = argparse.ArgumentParser(description="注册 / 注销 Quant MCP 服务端")
    ap.add_argument("--config", default=str(default_config_path()), help="mcp.json 路径")
    ap.add_argument("--name", default=SERVER_NAME, help="mcpServers 中的键名，默认 quant")
    ap.add_argument("--command", help="Python 解释器绝对路径")
    ap.add_argument("--server", help="server.py 绝对路径")
    ap.add_argument("--env", action="append", default=[], metavar="K=V", help="追加环境变量，可重复")
    ap.add_argument("--uninstall", action="store_true", help="从 mcp.json 移除该项")
    args = ap.parse_args()

    config_path = Path(args.config).expanduser()
    if args.uninstall:
        cfg = merge_mcp_config(config_path, None, name=args.name)
        print(f"已从 {config_path} 移除 mcpServers.{args.name}")
        print(json.dumps(cfg, ensure_ascii=False, indent=2))
        return 0

    if not args.command or not args.server:
        ap.error("注册需要同时提供 --command 与 --server（或使用 --uninstall）")
    server = Path(os.path.abspath(os.path.expanduser(args.server)))
    if not server.is_file():
        raise SystemExit(f"[FAIL] 找不到 server.py：{server}")
    env: dict[str, str] = {}
    for item in args.env:
        if "=" not in item:
            ap.error(f"--env 需为 K=V 形式：{item!r}")
        k, v = item.split("=", 1)
        env[k] = v
    entry = build_entry(args.command, str(server), env)
    merge_mcp_config(config_path, entry, name=args.name)
    print(f"已写入 {config_path} 的 mcpServers.{args.name}：")
    print(json.dumps(entry, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
