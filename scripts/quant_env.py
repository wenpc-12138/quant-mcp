"""定量工作站（Quant）环境自检。

用途：在动手之前先跑一次，确认安装位置、版本、合规状态、
可用的报告模板与工作站自带的自动化脚本，避免拿着错误路径空跑。

用法：
    python scripts/quant_env.py
    python scripts/quant_env.py --list-templates
    python scripts/quant_env.py --list-scripts
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from quant_common import (  # noqa: E402
    AUTOMATION_SCRIPTS,
    QuantNotInstalledError,
    emit,
    fail,
    find_quant_root,
    find_quant_bin,
    run_tool,
)

# 不依赖界面语言，直接匹配 "QuantConsole ... 10.2 (10.2.733.8)" 这种形态。
VERSION_RE = re.compile(r"QuantConsole.*?(\d+\.\d+(?:\.\d+)*)\s*\(([\d.]+)\)", re.S)


def read_version(quant_bin: Path) -> dict[str, str]:
    """从 QuantConsole.exe 的横幅里抠出版本号。"""
    try:
        res = run_tool(quant_bin / "QuantConsole.exe", ["/?"], cwd=quant_bin, timeout=120)
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}
    text = res.stdout + res.stderr
    m = VERSION_RE.search(text)
    if m:
        return {"version": m.group(1), "build": m.group(2)}
    return {"raw": text.strip()[:300]}


def list_templates(quant_root: Path, limit: int = 200) -> list[str]:
    """列出可用的报告模板与报告方法。"""
    base = quant_root / "Report Templates" / "Quant"
    if not base.is_dir():
        return []
    found: list[str] = []
    for pattern in ("*.xltx", "*.quantreportmethod.xml", "*.report.xml"):
        for p in base.rglob(pattern):
            found.append(str(p))
            if len(found) >= limit:
                return sorted(found)
    return sorted(found)


def list_report_methods(quant_root: Path, limit: int = 100) -> list[str]:
    """列出报告方法目录（以 .M 结尾的文件夹）。"""
    base = quant_root / "Report Templates" / "Quant"
    if not base.is_dir():
        return []
    out = [str(p) for p in base.rglob("*.M") if p.is_dir()]
    return sorted(out)[:limit]


def detect_compliance(quant_bin: Path) -> dict[str, object]:
    """粗判是否启用了合规（审计追踪）模式。

    依据：bin 目录下存在合规相关组件。这里只做保守提示，
    最终以工作站界面里的合规状态为准。
    """
    markers = [
        quant_bin / "ComplianceConfiguration.exe",
        quant_bin / "InstallCompliance.exe",
    ]
    present = [str(m) for m in markers if m.is_file()]
    return {
        "tools_present": present,
        "note": (
            "Compliance 组件随安装存在，是否已启用需在 Quant 界面确认。"
            "若已启用，调用自动化脚本时必须提供 User/Password 与 Reason，"
            "否则会在用户验证环节失败。"
        ),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="定量工作站（Quant）环境自检")
    ap.add_argument("--list-templates", action="store_true", help="列出报告模板")
    ap.add_argument("--list-scripts", action="store_true", help="列出工作站自带的自动化脚本")
    args = ap.parse_args()

    try:
        quant_bin = find_quant_bin()
        quant_root = find_quant_root()
    except QuantNotInstalledError as exc:
        fail(str(exc))

    payload: dict[str, object] = {
        "ok": True,
        "quant_bin": str(quant_bin),
        "quant_root": str(quant_root),
        "quant_version": read_version(quant_bin),
        "compliance": detect_compliance(quant_bin),
        "cli_tools": sorted(
            p.name for p in quant_bin.glob("*.exe") if "Console" in p.name or "Report" in p.name
        ),
    }

    if args.list_scripts or not (args.list_templates):
        scripts: dict[str, object] = {}
        for kind, rel in AUTOMATION_SCRIPTS.items():
            p = quant_root / rel
            scripts[kind] = {"path": str(p), "exists": p.is_file()}
        payload["automation_scripts"] = scripts

    if args.list_templates:
        payload["report_templates"] = list_templates(quant_root)
        payload["report_methods"] = list_report_methods(quant_root)

    emit(payload)


if __name__ == "__main__":
    main()
