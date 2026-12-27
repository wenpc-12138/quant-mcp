"""定量工作站（Quant）路径配置层：让项目在任意一台电脑上运行，不写死本机路径。

优先级（高 → 低）
-----------------
1. 环境变量：`QUANT_BIN`（含 QuantConsole.exe 的目录）、`QUANT_ROOT`（数据根）、
   `QUANT_CONFIG`（配置文件路径）
2. `quant_config.json`（项目根目录，可由 `quant_config.py --init` 自动生成）
3. **自动探测**：扫描本机盘符，按常见安装布局查找 QuantConsole.exe 与
   `Scripts\\Quant\\Automation`
4. 内置默认值（空）

用法
----
    python scripts/quant_config.py --show          # 显示生效配置及来源
    python scripts/quant_config.py --init          # 自动探测并写入 quant_config.json
    python scripts/quant_config.py --init --force  # 覆盖已有配置
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
PROJECT_DIR = SCRIPTS_DIR.parent
CONFIG_PATH = Path(os.environ.get("QUANT_CONFIG") or (PROJECT_DIR / "quant_config.json"))

# 内置默认值（兜底用，不依赖任何本机信息）
DEFAULTS: dict[str, Any] = {
    "quant_bin": None,
    "quant_root": None,
}

# 常见安装布局（%s = 盘符，如 "E:"）。仅用于自动探测，不针对某一台机器写死。
_BIN_TEMPLATES = [
    r"%s\Agilent\MassHunter\Workstation\Quant\bin",
    r"%s\Program Files\Agilent\MassHunter\Workstation\Quant\bin",
    r"%s\Program Files (x86)\Agilent\MassHunter\Workstation\Quant\bin",
]
_ROOT_TEMPLATES = [
    r"%s\MassHunter",
]

_cache: dict[str, Any] | None = None
_sources: dict[str, str] = {}


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if not k.startswith("_")}


def _drives() -> list[str]:
    """枚举本机存在的盘符（仅 Windows 有意义）。"""
    if os.name != "nt":
        return []
    out: list[str] = []
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        try:
            if Path(f"{letter}:\\").exists():
                out.append(f"{letter}:")
        except Exception:  # noqa: BLE001
            continue
    return out


def discover_quant_bin() -> str | None:
    """扫描本机盘符，找到含 QuantConsole.exe 的目录。"""
    for drive in _drives():
        for tpl in _BIN_TEMPLATES:
            p = Path(tpl % drive)
            try:
                if (p / "QuantConsole.exe").is_file():
                    return str(p)
            except Exception:  # noqa: BLE001
                continue
    return None


def discover_quant_root() -> str | None:
    """扫描本机盘符，找到数据根（其下有 Scripts\\Quant\\Automation）。"""
    for drive in _drives():
        for tpl in _ROOT_TEMPLATES:
            p = Path(tpl % drive)
            try:
                if (p / "Scripts" / "Quant" / "Automation").is_dir():
                    return str(p)
            except Exception:  # noqa: BLE001
                continue
    return None


def load(force: bool = False) -> tuple[dict[str, Any], dict[str, str]]:
    """加载生效配置，返回 (配置字典, 每项来源说明)。"""
    global _cache, _sources
    if _cache is not None and not force:
        return _cache, _sources

    cfg: dict[str, Any] = json.loads(json.dumps(DEFAULTS))  # 深拷贝
    src: dict[str, str] = {k: "builtin" for k in DEFAULTS}

    for k, v in _load_json(CONFIG_PATH).items():
        if k in DEFAULTS and v is not None:
            cfg[k] = v
            src[k] = "config_file"

    # 环境变量覆盖
    env_map = {
        "quant_bin": "QUANT_BIN",
        "quant_root": "QUANT_ROOT",
    }
    for key, env in env_map.items():
        val = os.environ.get(env)
        if val:
            cfg[key] = val
            src[key] = f"env:{env}"

    # 自动探测（仅前面都没给值时）
    if not cfg.get("quant_bin"):
        found = discover_quant_bin()
        if found:
            cfg["quant_bin"] = found
            src["quant_bin"] = "discovered"
    if not cfg.get("quant_root"):
        found = discover_quant_root()
        if found:
            cfg["quant_root"] = found
            src["quant_root"] = "discovered"

    _cache, _sources = cfg, src
    return cfg, src


def get(key: str, default: Any = None) -> Any:
    cfg, _ = load()
    value = cfg.get(key)
    return default if value is None else value


def quant_bin() -> Path | None:
    v = get("quant_bin")
    return Path(v) if v else None


def quant_root() -> Path | None:
    v = get("quant_root")
    return Path(v) if v else None


def reload() -> None:
    load(force=True)


# ---------------------------------------------------------------------------
def cmd_show() -> None:
    cfg, src = load()
    print("配置文件:", CONFIG_PATH, "(存在)" if CONFIG_PATH.is_file() else "(不存在，用自动探测/默认值)")
    print()
    for k in ("quant_bin", "quant_root"):
        print(f"  {k:<12} = {cfg.get(k)!r}   来源: {src.get(k)}")


def cmd_init(force: bool) -> None:
    if CONFIG_PATH.is_file() and not force:
        print(f"配置已存在：{CONFIG_PATH}")
        print("如需覆盖，加 --force。")
        return

    cfg: dict[str, Any] = {"quant_bin": None, "quant_root": None}
    detected: dict[str, Any] = {}

    qb = os.environ.get("QUANT_BIN") or discover_quant_bin()
    if qb:
        cfg["quant_bin"] = qb
        detected["quant_bin"] = qb
    qr = os.environ.get("QUANT_ROOT") or discover_quant_root()
    if qr:
        cfg["quant_root"] = qr
        detected["quant_root"] = qr

    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已写入配置：{CONFIG_PATH}")
    print()
    print("自动探测结果：")
    for k, v in detected.items():
        print(f"  {k} = {v}")
    if not detected.get("quant_bin"):
        print()
        print("⚠ 未能自动找到 Quant 安装目录。请手动填写 quant_bin，")
        print("  或设置环境变量 QUANT_BIN 指向含 QuantConsole.exe 的目录。")
    if not detected.get("quant_root"):
        print()
        print("⚠ 未能自动找到数据根目录。请手动填写 quant_root，")
        print("  或设置环境变量 QUANT_ROOT 指向含 Scripts\\Quant\\Automation 的目录。")


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser(description="Quant MCP 路径配置")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--show", action="store_true", help="显示生效配置及来源")
    g.add_argument("--init", action="store_true", help="自动探测并写入配置文件")
    ap.add_argument("--force", action="store_true", help="配合 --init，覆盖已有配置")
    args = ap.parse_args()

    if args.show:
        cmd_show()
    else:
        cmd_init(args.force)


if __name__ == "__main__":
    main()
