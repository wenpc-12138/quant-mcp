"""定量工作站（Quant）环境定位与命令行封装的公共模块。

本模块只依赖标准库，负责：
  1. 定位定量工作站的安装目录（bin 目录里放着 QuantConsole.exe 等）
  2. 定位数据根目录（Scripts / Methods / Data / Report Templates）
  3. 统一封装 QuantConsole.exe 的调用与返回码处理
  4. 解析自动化脚本写回的 AutomationStatus XML

所有路径均不写死：解析顺序为 环境变量 > quant_config.json > 自动扫盘探测。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

# 控制台程序输出的是本地代码页（简中环境为 GBK/cp936），
# 不是 UTF-8，这里按顺序尝试解码。
_DECODE_ORDER: tuple[str, ...] = ("utf-8", "gbk", "cp936", "big5", "latin-1")


def decode_console(data: bytes | None) -> str:
    """把控制台原始字节解码成文本，兼容 GBK 与 UTF-8。"""
    if not data:
        return ""
    for enc in _DECODE_ORDER:
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


@dataclass
class ToolResult:
    """命令行程序的执行结果。"""

    returncode: int
    stdout: str
    stderr: str
    command: list[str]


def run_tool(
    exe: str | Path,
    args: Sequence[str] = (),
    cwd: str | Path | None = None,
    timeout: int = 3600,
) -> ToolResult:
    """执行任意定量工作站控制台程序，自动处理 GBK 输出。"""
    exe_path = Path(exe)
    command = [str(exe_path), *args]
    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            # MCP 服务端的 stdin 是 JSON-RPC 管道，子进程绝不能继承：厂商程序若读取
            # 标准输入，会吞掉 MCP 报文导致协议流损坏。
            stdin=subprocess.DEVNULL,
            cwd=str(cwd) if cwd else str(exe_path.parent),
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        # 不带命令行原文，避免 -Password=... 随异常文本泄露。
        raise QuantToolTimeout(f"命令执行超时（{timeout} 秒）") from None
    return ToolResult(
        returncode=proc.returncode,
        stdout=decode_console(proc.stdout),
        stderr=decode_console(proc.stderr),
        command=command,
    )

# ---------------------------------------------------------------------------
# 路径探测
#
# 这里**不写死任何本机路径**。解析顺序由 quant_config 统一负责：
#   环境变量 > quant_config.json > 自动扫盘探测
# 这样换一台电脑也能直接跑。
# ---------------------------------------------------------------------------
_HINT_QUANT_BIN = (
    "未找到 Quant 的 bin 目录（需含 QuantConsole.exe）。请任选一种方式指定：\n"
    "  1) 设置环境变量 QUANT_BIN\n"
    "  2) 跑 `python scripts/quant_config.py --init` 自动探测并写入配置\n"
    "  3) 手工填写 quant_config.json 里的 quant_bin"
)
_HINT_QUANT_ROOT = (
    "未找到数据根目录（其下应有 Scripts\\Quant\\Automation）。请任选一种方式指定：\n"
    "  1) 设置环境变量 QUANT_ROOT\n"
    "  2) 跑 `python scripts/quant_config.py --init` 自动探测并写入配置\n"
    "  3) 手工填写 quant_config.json 里的 quant_root"
)

# 仪器类型开关，对应 QuantConsole 的 /Instrument 参数。
VALID_INSTRUMENTS: tuple[str, ...] = ("QQQ", "QTOF", "GCMS", "TOF")

# 工作站自带自动化脚本的相对路径。
AUTOMATION_SCRIPTS: dict[str, str] = {
    "analyze": r"Scripts\Quant\Automation\AnalyzeBatch.automation.quant.script",
    "quantitate": r"Scripts\Quant\Automation\QuantitateBatch.automation.quant.script",
    "report": r"Scripts\Quant\Automation\ReportBatch.automation.quant.script",
}


class QuantNotInstalledError(RuntimeError):
    """找不到定量工作站（Quant）安装目录。"""


class QuantCommandError(RuntimeError):
    """底层命令行程序返回非零退出码。"""


class QuantToolTimeout(RuntimeError):
    """命令行程序执行超时。

    不直接抛出 subprocess.TimeoutExpired：它的 str() 包含完整命令行，
    可能泄露通过 -Password= 传入的凭据。
    """


def redact(text: str, secrets_values: Iterable[str | None]) -> str:
    """把文本中出现的敏感值替换为 ***，用于异常消息与进程输出的脱敏。"""
    out = text or ""
    for secret in secrets_values:
        if secret:
            out = out.replace(str(secret), "***")
    return out


def find_quant_bin() -> Path:
    """返回包含 QuantConsole.exe 的目录。

    走 quant_config 的统一解析（环境变量 > 配置文件 > 自动探测）。
    """
    import quant_config

    p = quant_config.quant_bin()
    if p and (p / "QuantConsole.exe").is_file():
        return p
    # 配置里的路径可能已失效，强制重新探测一次
    quant_config.reload()
    p = quant_config.quant_bin()
    if p and (p / "QuantConsole.exe").is_file():
        return p
    raise QuantNotInstalledError(_HINT_QUANT_BIN)


def find_quant_root() -> Path:
    """返回数据根目录（其下应有 Scripts\\Quant\\Automation）。"""
    import quant_config

    p = quant_config.quant_root()
    if p and (p / "Scripts" / "Quant" / "Automation").is_dir():
        return p
    quant_config.reload()
    p = quant_config.quant_root()
    if p and (p / "Scripts" / "Quant" / "Automation").is_dir():
        return p
    raise QuantNotInstalledError(_HINT_QUANT_ROOT)


def automation_script(kind: str) -> Path:
    """按类型返回工作站自带自动化脚本的完整路径。kind 取 analyze/quantitate/report。"""
    if kind not in AUTOMATION_SCRIPTS:
        raise ValueError(f"未知脚本类型 {kind!r}，可选：{sorted(AUTOMATION_SCRIPTS)}")
    script = find_quant_root() / AUTOMATION_SCRIPTS[kind]
    if not script.is_file():
        raise QuantNotInstalledError(f"工作站自带的自动化脚本不存在：{script}")
    return script


def run_quant_console(
    script: Path,
    constants: dict[str, str] | None = None,
    instrument: str | None = None,
    extra_switches: Sequence[str] = (),
    timeout: int = 3600,
    user: str | None = None,
    password: str | None = None,
    encrypted_password: str | None = None,
    reason: str | None = None,
) -> ToolResult:
    """调用 QuantConsole.exe 执行一个自动化脚本。

    constants 里的键值会以 -DefineConstant="Key=Value" 的形式传入，
    脚本内部通过 UIState.Constants 字典读取。
    """
    quant_bin = find_quant_bin()
    console = quant_bin / "QuantConsole.exe"

    args: list[str] = ["/nologo", f"-script={script}"]
    # 关键：不要把引号写进参数值里。subprocess 在 Windows 下会自行给含空格的
    # 参数加引号；若这里再写一层引号，QuantConsole 收到的键名会带上引号字符，
    # 导致 UIState.Constants 里找不到对应的键，脚本静默拿到空值。
    for key, value in (constants or {}).items():
        if value is None:
            continue
        args.append(f"-DefineConstant={key}={value}")
    if instrument:
        if instrument not in VALID_INSTRUMENTS:
            raise ValueError(
                f"instrument 必须为 {VALID_INSTRUMENTS} 之一，收到 {instrument!r}"
            )
        args.append(f"-Instrument={instrument}")
    if user:
        args.append(f"-User={user}")
    if password:
        args.append(f"-Password={password}")
    if encrypted_password:
        args.append(f"-EncryptedPassword={encrypted_password}")
    if reason:
        args.append(f"-DefineConstant=Reason={reason}")
    args.extend(extra_switches)

    result = run_tool(console, args, cwd=quant_bin, timeout=timeout)
    if password or encrypted_password:
        # 返回值里的 command 也做脱敏，避免调用方误记日志时泄露凭据。
        result.command = [
            redact(arg, (password, encrypted_password)) for arg in result.command
        ]
    return result


def parse_status_xml(path: str | Path) -> dict[str, str]:
    """解析自动化脚本写回的 AutomationStatus XML。

    结构为 <SequenceAutomationStatus><Status/><ErrorMessage/></SequenceAutomationStatus>
    """
    p = Path(path)
    if not p.is_file():
        return {"Status": "Missing", "ErrorMessage": f"未找到状态文件：{p}"}
    try:
        root = ET.parse(p).getroot()
    except ET.ParseError as exc:
        return {"Status": "Unparsable", "ErrorMessage": f"XML 解析失败：{exc}"}
    result: dict[str, str] = {"StatusFilePath": str(p)}
    for child in root:
        result[child.tag] = (child.text or "").strip()
    return result


def status_file(batch_path: str | Path, batch_file: str, phase: str) -> Path:
    """推导 AutomationStatus XML 的路径。

    phase 取 analyze / quantitate / report；脚本把 'xxx.batch.bin' 归约为 'xxx'。
    """
    name = Path(batch_file).name
    for _ in range(2):  # 依次剥掉 .bin 和 .batch
        name = Path(name).stem
    return Path(batch_path) / "AutomationStatus" / f"{name}.{phase}.xml"


def emit(payload: dict) -> None:
    """把结果以 JSON 输出到 stdout，供上层 Agent 解析。"""
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def fail(message: str, code: int = 1) -> None:
    emit({"ok": False, "error": message})
    sys.exit(code)
