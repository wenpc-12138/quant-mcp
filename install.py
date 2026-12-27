"""Quant MCP 一键安装器（纯标准库，Windows / macOS / Linux 均可运行）。

做的事：
  1. 把本项目复制到目标目录（默认 ~/.workbuddy/mcp-servers/quant-mcp）
  2. 在目标目录自动生成 quant_config.json（探测本机定量工作站安装位置）
  3. 把 quant 条目合并写入 ~/.workbuddy/mcp.json（保留其他 MCP 服务器，先备份 .bak）
  4. 运行自检 verify_install.py：initialize / tools/list / quant_health / quant_resolve_intent

用法：
  python install.py
  python install.py --python "C:/Python312/python.exe" --target "D:/tools/quant-mcp"
  python install.py --quant-bin "D:/Apps/Quant/bin" --quant-root "D:/QuantData"
  python install.py --dry-run          # 只打印将要做的事，不写任何文件
  python install.py --uninstall        # 仅从 mcp.json 移除注册项
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import register_mcp  # noqa: E402


def _abs(p: str | Path) -> Path:
    """展开 ~ 并转为绝对路径，但不解析符号链接/目录联接（保留用户看到的路径）。"""
    return Path(os.path.abspath(os.path.expanduser(str(p))))


PACKAGE_FILES = [
    "server.py", "bridge.py", "contract.py", "terminology.py",
    "verify_install.py", "register_mcp.py", "install.py", "install.bat",
    "install.ps1", "README.md", "LICENSE", "quant_config.example.json",
]
SCRIPT_FILES = ["quant_common.py", "quant_env.py", "quant_config.py"]


def _copy_package(target: Path, dry: bool) -> list[str]:
    copied: list[str] = []
    if not dry:
        target.mkdir(parents=True, exist_ok=True)
    for name in PACKAGE_FILES:
        s = SRC / name
        if not s.is_file():
            if name in ("install.ps1", "LICENSE"):
                continue  # 可选文件
            raise SystemExit(f"[FAIL] 安装包不完整，缺少文件：{s}")
        d = target / name
        if not dry:
            shutil.copy2(s, d)
        copied.append(f"{name} -> {d}")
    if not dry:
        (target / "scripts").mkdir(parents=True, exist_ok=True)
    for name in SCRIPT_FILES:
        s = SRC / "scripts" / name
        if not s.is_file():
            raise SystemExit(f"[FAIL] 安装包不完整，缺少文件：{s}")
        d = target / "scripts" / name
        if not dry:
            shutil.copy2(s, d)
        copied.append(f"scripts/{name} -> {d}")
    return copied


def _init_local_config(target: Path, quant_bin: str | None, quant_root: str | None, dry: bool) -> str:
    cfg_path = target / "quant_config.json"
    if dry:
        return f"[dry-run] 将运行 {target / 'scripts' / 'quant_config.py'} --init 生成 {cfg_path}"
    msg = ""
    if not cfg_path.is_file():
        try:
            proc = subprocess.run(
                [sys.executable, str(target / "scripts" / "quant_config.py"), "--init"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
            )
            msg = (proc.stdout or proc.stderr or "").strip()
        except Exception as exc:  # noqa: BLE001
            msg = f"自动探测失败（可稍后手动配置）：{exc}"
    else:
        msg = f"沿用已有 {cfg_path}"

    if quant_bin or quant_root:
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
            if quant_bin:
                cfg["quant_bin"] = str(_abs(quant_bin))
            if quant_root:
                cfg["quant_root"] = str(_abs(quant_root))
            cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            msg += "；已写入指定的 quant_bin / quant_root"
        except Exception as exc:  # noqa: BLE001
            msg += f"；写入指定路径失败：{exc}"
    return msg


def main() -> int:
    ap = argparse.ArgumentParser(description="Quant MCP 安装器")
    ap.add_argument("--python", default=sys.executable, help="写入 mcp.json 的 Python 解释器路径")
    ap.add_argument("--target", default=str(Path.home() / ".workbuddy" / "mcp-servers" / "quant-mcp"),
                    help="安装目录，默认 ~/.workbuddy/mcp-servers/quant-mcp")
    ap.add_argument("--config", default=str(register_mcp.default_config_path()),
                    help="mcp.json 路径，默认 ~/.workbuddy/mcp.json")
    ap.add_argument("--quant-bin", default=None, help="手工指定含 QuantConsole.exe 的 bin 目录")
    ap.add_argument("--quant-root", default=None, help="手工指定数据根（其下有 Scripts/Quant/Automation）")
    ap.add_argument("--skip-verify", action="store_true", help="安装后不跑自检")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划，不写文件")
    ap.add_argument("--uninstall", action="store_true", help="仅从 mcp.json 移除 quant 注册项")
    args = ap.parse_args()

    python_exe = str(_abs(args.python))
    target = _abs(args.target)
    config_path = _abs(args.config)

    if args.uninstall:
        if not args.dry_run:
            register_mcp.merge_mcp_config(config_path, None)
        print(f"已从 {config_path} 移除 mcpServers.{register_mcp.SERVER_NAME}（如有）")
        return 0

    if not Path(python_exe).is_file():
        raise SystemExit(f"[FAIL] Python 解释器不存在：{python_exe}")

    same_dir = target.exists() and os.path.samefile(str(target), str(SRC))
    print(f"项目目录   : {SRC}")
    print(f"目标目录   : {target}")
    print(f"  (与项目目录相同: {same_dir})")
    print(f"Python     : {python_exe}")
    print(f"MCP 配置   : {config_path}")
    print()

    if same_dir:
        print("[提示] 安装目录就是当前项目目录，跳过文件复制。")
    else:
        copied = _copy_package(target, args.dry_run)
        print(f"[1/4] 已复制 {len(copied)} 个文件" + ("（dry-run）" if args.dry_run else ""))
        for line in copied:
            print("      ", line)
    print()

    print("[2/4] 生成本机路径配置 quant_config.json")
    print("      ", _init_local_config(target, args.quant_bin, args.quant_root, args.dry_run))
    print()

    entry = register_mcp.build_entry(
        python_exe, str(target / "server.py"), {"PYTHONIOENCODING": "utf-8"}
    )
    print(f"[3/4] 写入 mcp.json（mcpServers.{register_mcp.SERVER_NAME}）")
    if args.dry_run:
        print("      ", json.dumps(entry, ensure_ascii=False))
    else:
        register_mcp.merge_mcp_config(config_path, entry)
        print(f"       已写入 {config_path}（原文件已备份为 {config_path.name}.bak）")
    print()

    if args.skip_verify or args.dry_run:
        print("[4/4] 跳过自检" + ("（dry-run）" if args.dry_run else ""))
        return 0
    print("[4/4] 运行安装自检 verify_install.py")
    verify_cmd = [sys.executable, str(target / "verify_install.py")]
    default_cfg = os.path.normcase(str(_abs(register_mcp.default_config_path())))
    if os.path.normcase(str(config_path)) != default_cfg:
        verify_cmd += ["--config", str(config_path)]
    proc = subprocess.run(
        verify_cmd,
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
    )
    print(proc.stdout.strip())
    if proc.returncode != 0:
        err = (proc.stderr or "").strip()
        if err:
            print(err[-1500:])
        print(f"[WARN] 自检未通过（退出码 {proc.returncode}）。配置已写入；请按上面提示修正后重跑 verify_install.py。")
        return proc.returncode
    print()
    print("安装完成。下一步：在 WorkBuddy 的「连接器管理 / 我的 MCP」里对 quant 点「信任」，并新开会话。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
