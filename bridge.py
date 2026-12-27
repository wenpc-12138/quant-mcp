"""Quant MCP 工具实现层。

复用同仓库 scripts/ 下的底层模块（quant_common / quant_env），
不重复实现 QuantConsole 参数组装与状态 XML 解析，避免行为漂移。

底层模块定位顺序（可移植，换电脑无需改代码）：
  1. 环境变量 QUANT_SCRIPTS 指向含 quant_common.py 的 scripts 目录
  2. 本仓库自带的 scripts/ 目录
"""

from __future__ import annotations

import csv
import io
import json
import os
import random
import re
import sys
from datetime import datetime
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent


def _resolve_scripts_dir() -> Path:
    """按优先级定位底层依赖模块所在目录。"""
    candidates: list[Path] = []
    env = os.environ.get("QUANT_SCRIPTS")
    if env:
        candidates.append(Path(env))
    candidates.append(_SCRIPT_DIR / "scripts")
    for cand in candidates:
        if (cand / "quant_common.py").is_file() and (cand / "quant_env.py").is_file():
            return cand
    raise RuntimeError(
        "未找到底层依赖模块（quant_common.py / quant_env.py）。"
        "请确认 scripts/ 目录完整，或设置环境变量 QUANT_SCRIPTS 指向 scripts 目录。"
        f"已尝试：{[str(c) for c in candidates]}"
    )


SCRIPTS_DIR = _resolve_scripts_dir()
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import quant_common  # noqa: E402
import quant_env  # noqa: E402
from terminology import resolve_intent  # noqa: E402
from contract import (  # noqa: E402
    CONFIRMATION_TTL_SECONDS,
    QuantMCPError,
    STATUS_EXEC_ERROR,
    STATUS_INSPECT,
    STATUS_MISSING,
    STATUS_NOSUCCESS,
    STATUS_PREFLIGHT,
    STATUS_STALE,
    STATUS_SUCCESS,
    STATUS_TIMEOUT,
    STATUS_VALIDATION,
    issue_confirmation_token,
    make_result,
    verify_confirmation_token,
)

WORKLIST_HEADERS = [
    "Sample Name",
    "Barcode",
    "Rack Code",
    "Sample Position",
    "Method",
    "Data File",
    "Sample Type",
    "Level Name",
    "Inj Vol (µL)",
    "Comment",
]
VALID_SAMPLE_TYPES = {"Sample", "Calibration", "Blank", "QC", "DoubleBlank"}
POSITION_RE = re.compile(r"^P\d+-[A-Z]\d{1,2}$")
MAX_INJ_VOL_UL = 100.0


def _artifact(kind: str, path: Path) -> dict:
    return {"kind": kind, "path": str(path), "exists": path.exists()}


def _require_dir(path_str: str, label: str = "目录") -> Path:
    p = Path(path_str)
    if not p.is_dir():
        raise QuantMCPError("PATH_NOT_FOUND", f"{label}不存在：{p}")
    return p


def _safe_abs_path(path_str: str) -> Path:
    p = Path(path_str)
    if not p.is_absolute() or ".." in p.parts:
        raise QuantMCPError("INVALID_PARAM", f"必须为绝对路径且不含 '..'：{path_str}")
    return p


def _bool_arg(args: dict, key: str, default: bool = False) -> bool:
    """严格读取布尔参数：只接受 JSON 布尔值，拒绝 "false"/1 之类的隐式真值。"""
    value = args.get(key, default)
    if not isinstance(value, bool):
        raise QuantMCPError("INVALID_PARAM", f"{key} 必须为布尔值 true/false，收到 {value!r}")
    return value


def _file_signature(path: Path) -> tuple[int, int] | None:
    """返回 (mtime_ns, size)，用于判断状态文件是否在本次执行中被重写。"""
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _detect_env() -> dict:
    try:
        quant_bin = quant_common.find_quant_bin()
        quant_root = quant_common.find_quant_root()
    except Exception as exc:  # noqa: BLE001
        raise QuantMCPError("ENV_NOT_FOUND", str(exc)) from exc

    version = quant_env.read_version(quant_bin)
    scripts = {}
    for kind, rel in quant_common.AUTOMATION_SCRIPTS.items():
        p = quant_root / rel
        scripts[kind] = {"path": str(p), "exists": p.is_file()}
        if not p.is_file():
            raise QuantMCPError("SCRIPT_NOT_FOUND", f"工作站自带的自动化脚本缺失：{p}")

    acq_dir = quant_bin.parent.parent / "Acquisition"
    return {
        "quant_bin": str(quant_bin),
        "quant_root": str(quant_root),
        "quant_version": version,
        "automation_scripts": scripts,
        "cli_tools": sorted(
            p.name for p in quant_bin.glob("*.exe")
        ),
        "acquisition": {
            "available": acq_dir.is_dir(),
            "path": str(acq_dir),
            "note": (
                "本机未安装 Acquisition 采集工作站，不能直接驱动仪器进样；"
                "可通过 quant_worklist_create 生成进样表供人工导入，"
                "或对已采集的 .d 数据调用 quant_analyze_batch 做样品处理。"
            ),
        },
        "compliance": quant_env.detect_compliance(quant_bin),
        "data_root": str(quant_root / "Data"),
    }


def handle_quant_resolve_intent(args: dict) -> dict:
    query = args.get("query")
    if not isinstance(query, str) or not query.strip():
        raise QuantMCPError("INVALID_PARAM", "query 必须为非空字符串")
    parsed = resolve_intent(query, args.get("context"))
    blocked = parsed["blocked_reasons"]
    msg = "术语与意图解析完成"
    if blocked:
        msg = "术语解析完成，但存在阻塞项：不应调用 Quant 定量工具"
    elif parsed["ambiguities"]:
        msg = "术语解析完成，存在歧义需先澄清"
    return make_result(
        "quant_resolve_intent", ok=True, mode="inspect", status=STATUS_INSPECT,
        message=msg,
        data=parsed,
        warnings=parsed["warnings"] + parsed["ambiguities"],
        errors=blocked,
    )


def handle_quant_health(args: dict) -> dict:
    env = _detect_env()
    data_dir = Path(env["data_root"])
    sample_count = len(list(data_dir.glob("*.d"))) if data_dir.is_dir() else 0
    env["data_sample_count"] = sample_count
    warnings = []
    if sample_count == 0:
        warnings.append("数据根目录下当前没有 *.d 样品，样品处理工具需先提供含 .d 的目录。")
    if not env["acquisition"]["available"]:
        warnings.append(env["acquisition"]["note"])
    return make_result(
        "quant_health", ok=True, mode="inspect", status=STATUS_INSPECT,
        message="定量工作站环境自检完成", data=env, warnings=warnings,
    )


def handle_quant_list_samples(args: dict) -> dict:
    env = _detect_env()
    base = Path(args.get("path") or env["data_root"])
    _require_dir(base, "数据目录")
    recursive = _bool_arg(args, "recursive", False)
    pattern = "**/*.d" if recursive else "*.d"
    items = []
    for p in sorted(base.glob(pattern)):
        if not p.is_dir():
            continue
        files = [f for f in p.rglob("*") if f.is_file()]
        items.append({
            "name": p.name,
            "path": str(p),
            "file_count": len(files),
            "size_bytes": sum(f.stat().st_size for f in files),
            "modified": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds"),
            "has_acqdata": (p / "AcqData").is_dir(),
        })
    return make_result(
        "quant_list_samples", ok=True, mode="inspect", status=STATUS_INSPECT,
        message=f"找到 {len(items)} 个 .d 样品",
        data={"path": str(base), "recursive": recursive, "count": len(items), "samples": items},
        warnings=[] if items else ["该目录下没有 *.d 样品目录"],
    )


def handle_quant_list_methods(args: dict) -> dict:
    env = _detect_env()
    base = Path(args.get("path") or (Path(env["quant_root"]) / "Methods"))
    _require_dir(base, "方法目录")
    items = []
    for p in sorted(base.rglob("*")):
        if p.name.endswith(".m") or p.name.endswith(".quantmethod.xml"):
            items.append({
                "name": p.name,
                "path": str(p),
                "kind": "directory" if p.is_dir() else "file",
            })
    return make_result(
        "quant_list_methods", ok=True, mode="inspect", status=STATUS_INSPECT,
        message=f"找到 {len(items)} 个定量方法",
        data={"path": str(base), "count": len(items), "methods": items},
    )


def handle_quant_list_report_templates(args: dict) -> dict:
    env = _detect_env()
    base = Path(env["quant_root"]) / "Report Templates"
    _require_dir(base, "报告模板目录")
    keyword = args.get("filter") or ""
    items = sorted(str(p) for p in base.rglob("*.report.xml") if keyword in p.name)
    return make_result(
        "quant_list_report_templates", ok=True, mode="inspect", status=STATUS_INSPECT,
        message=f"找到 {len(items)} 个报告模板",
        data={"filter": keyword, "count": len(items), "templates": items},
    )


def handle_quant_batch_status(args: dict) -> dict:
    batch_path = _require_dir(args["batch_path"], "批次目录")
    status_dir = batch_path / "AutomationStatus"
    phase = args.get("phase")
    if phase and phase not in ("analyze", "quantitate", "report"):
        raise QuantMCPError("INVALID_PARAM", f"phase 必为 analyze/quantitate/report，收到 {phase!r}")

    phases = {}
    artifacts = []
    if phase and args.get("batch_file"):
        candidates = [quant_common.status_file(batch_path, args["batch_file"], phase)]
    elif status_dir.is_dir():
        candidates = sorted(status_dir.glob("*.xml"))
        if phase:
            candidates = [p for p in candidates if p.name.endswith(f".{phase}.xml")]
    else:
        candidates = []

    missing = []
    for p in candidates:
        parsed = quant_common.parse_status_xml(p)
        phases[p.name] = parsed
        artifacts.append(_artifact("status_xml", p))
        if parsed.get("Status") in ("Missing", "Unparsable"):
            missing.append(str(p))

    ok = bool(phases) and not missing and all(
        v.get("Status") == "Success" for v in phases.values()
    )
    status = STATUS_MISSING if missing else (STATUS_SUCCESS if ok else STATUS_NOSUCCESS)
    msg = "状态文件缺失或不可解析" if missing else (
        "全部阶段 Success" if ok else ("无状态文件" if not phases else "存在 NoSuccess 阶段")
    )
    return make_result(
        "quant_batch_status", ok=ok, mode="inspect", status=status,
        message=msg,
        data={"batch_path": str(batch_path), "phases": phases},
        artifacts=artifacts,
        warnings=[f"状态文件异常：{p}" for p in missing],
    )


def handle_quant_collect_results(args: dict) -> dict:
    batch_path = _require_dir(args["batch_path"], "批次目录")
    groups = {
        "QuantResults": batch_path / "QuantResults",
        "AutomationStatus": batch_path / "AutomationStatus",
        "QuantReports": batch_path / "QuantReports",
    }
    found = {}
    artifacts = []
    for label, folder in groups.items():
        entries = []
        if folder.is_dir():
            for p in sorted(folder.rglob("*")):
                if p.is_file():
                    entries.append({
                        "path": str(p),
                        "size_bytes": p.stat().st_size,
                        "modified": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds"),
                    })
                    artifacts.append(_artifact(label.lower(), p))
        found[label] = entries
    checks = [str(p) for p in batch_path.glob("*.csv")]
    for c in checks:
        artifacts.append(_artifact("check_csv", Path(c)))
    total = sum(len(v) for v in found.values())
    return make_result(
        "quant_collect_results", ok=True, mode="inspect", status=STATUS_INSPECT,
        message=f"汇总 {total} 个结果文件",
        data={"batch_path": str(batch_path), "groups": found, "check_csv": checks},
        artifacts=artifacts,
        warnings=[] if total else ["该批次目录下尚无结果产物"],
    )


def _compliance_args(args: dict, warnings: list) -> dict:
    user = args.get("user")
    password = args.get("password")
    reason = args.get("reason")
    if user and not reason:
        warnings.append("提供了 user 但未给 reason：启用合规模式时审计理由可能不完整。")
    return {"user": user, "password": password, "reason": reason}


def _preview_command(script: Path, constants: dict, instrument: str, comp: dict) -> str:
    parts = ["QuantConsole.exe", "/nologo", f"-script={script}"]
    for k, v in constants.items():
        if v is not None:
            parts.append(f"-DefineConstant={k}={v}")
    parts.append(f"-Instrument={instrument}")
    if comp.get("user"):
        parts.append(f"-User={comp['user']}")
    if comp.get("password"):
        parts.append("-Password=***REDACTED***")
    if comp.get("reason"):
        parts.append(f"-DefineConstant=Reason={comp['reason']}")
    return " ".join(parts)


def _exec_quant_script(
    tool: str, args: dict, script_kind: str, constants: dict, phase: str,
    batch_path: Path, batch_file: str,
) -> dict:
    confirm = _bool_arg(args, "confirm", False)
    if confirm:
        verify_confirmation_token(tool, args, args.get("confirmation_token"))

    env = _detect_env()
    script = Path(env["automation_scripts"][script_kind]["path"])
    instrument = args.get("instrument") or "GCMS"
    if instrument not in quant_common.VALID_INSTRUMENTS:
        raise QuantMCPError("INVALID_PARAM", f"instrument 必为 {quant_common.VALID_INSTRUMENTS} 之一")
    timeout = args.get("timeout")
    if timeout is None:
        timeout = 3600
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
        raise QuantMCPError("INVALID_PARAM", f"timeout 必须为正整数秒，收到 {timeout!r}")
    warnings: list[str] = []
    comp = _compliance_args(args, warnings)
    warnings.append(env["compliance"]["note"])

    cmd_preview = _preview_command(script, constants, instrument, comp)
    target_status = quant_common.status_file(batch_path, batch_file, phase)
    status_before = _file_signature(target_status)
    preflight = {
        "script": str(script),
        "instrument": instrument,
        "constants": constants,
        "command_preview": cmd_preview,
        "expected_status_file": str(target_status),
        "compliance": {"user_provided": bool(comp["user"]), "reason_provided": bool(comp["reason"])},
    }
    if not confirm:
        preflight["confirmation_token"] = issue_confirmation_token(tool, args)
        preflight["confirmation_ttl_seconds"] = CONFIRMATION_TTL_SECONDS
        return make_result(
            tool, ok=True, mode="preflight", status=STATUS_PREFLIGHT,
            message="预检通过；请原样重传预检参数并携带 confirmation_token、confirm=true 再调用执行",
            data=preflight, warnings=warnings,
        )

    sensitive = (comp["password"], args.get("encrypted_password"))
    try:
        proc = quant_common.run_quant_console(
            script=script, constants=constants, instrument=instrument,
            timeout=timeout, user=comp["user"], password=comp["password"],
            reason=comp["reason"],
        )
    except Exception as exc:  # noqa: BLE001
        code = (
            "TIMEOUT"
            if type(exc).__name__ in ("TimeoutExpired", "QuantToolTimeout")
            else "QUANT_CONSOLE_FAILED"
        )
        safe_message = quant_common.redact(str(exc), sensitive)
        return make_result(
            tool, ok=False, mode="execute",
            status=STATUS_TIMEOUT if code == "TIMEOUT" else STATUS_EXEC_ERROR,
            error_code=code, message=safe_message,
            data={**preflight, "stdout_tail": []}, warnings=warnings, errors=[safe_message],
        )

    stdout_text = quant_common.redact(proc.stdout or "", sensitive)
    tail = stdout_text.splitlines()[-30:]
    parsed = quant_common.parse_status_xml(target_status)
    if parsed.get("ErrorMessage"):
        parsed["ErrorMessage"] = quant_common.redact(parsed["ErrorMessage"], sensitive)
    status_after = _file_signature(target_status)
    stale = status_before is not None and status_after == status_before
    artifacts = [_artifact("status_xml", target_status)]
    results_dir = batch_path / "QuantResults"
    if results_dir.is_dir():
        for p in sorted(results_dir.iterdir()):
            if p.is_file():
                artifacts.append(_artifact("batch_result", p))

    st = parsed.get("Status", "Missing")
    if stale:
        status, code, ok = STATUS_STALE, "STATUS_STALE", False
        message = "AutomationStatus 状态文件在本次执行后未更新，可能是上一次运行的残留，按失败处理"
    elif st == "Success" and proc.returncode == 0:
        status, code, ok = STATUS_SUCCESS, None, True
        message = "定量自动化执行成功（状态 XML = Success）"
    elif st in ("Missing", "Unparsable"):
        status, code, ok = STATUS_MISSING, "STATUS_MISSING", False
        message = "AutomationStatus 状态文件缺失或不可解析，按脚本约定行为视为失败"
    else:
        status, code, ok = STATUS_NOSUCCESS, "STATUS_NOSUCCESS", False
        message = parsed.get("ErrorMessage") or f"自动化返回 {st}，退出码 {proc.returncode}"

    errs = []
    if proc.returncode != 0:
        errs.append(f"QuantConsole 退出码 {proc.returncode}")
    if parsed.get("ErrorMessage"):
        errs.append(parsed["ErrorMessage"])
    if stale:
        errs.append("AutomationStatus 状态文件未被本次执行更新（疑似旧残留）")

    return make_result(
        tool, ok=ok, mode="execute", status=status, error_code=code,
        message=message,
        data={
            **preflight,
            "exit_code": proc.returncode,
            "automation_status": parsed,
            "stdout_tail": tail,
            "status_file_stale": stale,
        },
        artifacts=artifacts, warnings=warnings, errors=errs,
    )


def handle_quant_analyze_batch(args: dict) -> dict:
    data_path = _require_dir(args["data_path"], "数据目录")
    method_path = _require_dir(args["method_path"], "方法目录")
    method_file = args["method_file"]
    method_full = method_path / method_file
    if not method_full.exists():
        raise QuantMCPError("METHOD_NOT_FOUND", f"定量方法不存在：{method_full}")
    samples = sorted(p.name for p in data_path.glob("*.d") if p.is_dir())
    if not samples:
        raise QuantMCPError("NO_SAMPLES", f"{data_path} 下没有 *.d 样品目录")

    batch_path = Path(args.get("batch_path") or data_path)
    batch_file = args.get("batch_file") or f"{data_path.name}.batch.bin"
    constants = {
        "DataPathName": str(data_path),
        "DAMethodPathName": str(method_path),
        "DAMethodFileName": method_file,
        "DABatchPathName": str(batch_path),
        "DABatchFileName": batch_file,
    }
    delete_existing = _bool_arg(args, "delete_existing", False)
    if delete_existing:
        constants["DeleteExistingBatch"] = "true"
    warnings = []
    if delete_existing:
        warnings.append("DeleteExistingBatch=true 在合规模式下会同时删除 audit.xml 审计追踪文件，正式批次慎用。")

    result = _exec_quant_script(
        "quant_analyze_batch", args, "analyze", constants, "analyze", batch_path, batch_file
    )
    result["data"]["samples_to_import"] = samples
    result["data"]["sample_count"] = len(samples)
    result["warnings"] = warnings + result["warnings"]
    return result


def handle_quant_quantitate_batch(args: dict) -> dict:
    data_path = _require_dir(args["data_path"], "数据目录")
    method_path = _require_dir(args["method_path"], "方法目录")
    method_full = method_path / args["method_file"]
    if not method_full.exists():
        raise QuantMCPError("METHOD_NOT_FOUND", f"定量方法不存在：{method_full}")
    batch_path = Path(args.get("batch_path") or data_path)
    batch_file = args.get("batch_file") or f"{data_path.name}.batch.bin"
    constants = {
        "DataPathName": str(data_path),
        "DAMethodPathName": str(method_path),
        "DAMethodFileName": args["method_file"],
        "DABatchPathName": str(batch_path),
        "DABatchFileName": batch_file,
    }
    return _exec_quant_script(
        "quant_quantitate_batch", args, "quantitate", constants, "quantitate", batch_path, batch_file
    )


def handle_quant_generate_report(args: dict) -> dict:
    batch_path = _require_dir(args["batch_path"], "批次目录")
    batch_file = args["batch_file"]
    template = args.get("template")
    if not template:
        raise QuantMCPError("INVALID_PARAM", "ReportBatch 脚本要求 DAReportPathFileName（报告模板路径）")
    tpl = Path(template)
    if not tpl.is_file():
        raise QuantMCPError("PATH_NOT_FOUND", f"报告模板不存在：{tpl}")
    constants = {
        "DABatchPathName": str(batch_path),
        "DABatchFileName": batch_file,
        "DAReportPathFileName": str(tpl),
    }
    if args.get("output_path"):
        constants["OutputPath"] = str(_safe_abs_path(args["output_path"]))

    result = _exec_quant_script(
        "quant_generate_report", args, "report", constants, "report", batch_path, batch_file
    )
    reports = batch_path / "QuantReports"
    if reports.is_dir():
        for p in sorted(reports.rglob("*")):
            if p.is_file():
                result["artifacts"].append(_artifact("report", p))
    result["warnings"].append(
        "正式结果必须走报告生成流程；不要用批处理表直接导出替代。"
        "若合规模式已启用，ReportBatch 通过 User/Password 传用户验证，不接收 Reason 常量。"
    )
    return result


def _validate_worklist_rows(rows: list[dict]) -> list[str]:
    errors = []
    seen_files = set()
    if not rows:
        return ["样品列表为空"]
    for idx, row in enumerate(rows, 1):
        name = str(row.get("name") or "").strip()
        if not name:
            errors.append(f"第 {idx} 针缺少 name")
        pos = str(row.get("position") or "").strip()
        if pos and not POSITION_RE.match(pos):
            errors.append(f"第 {idx} 针盘位格式错误：{pos}（示例 P1-A1）")
        stype = str(row.get("sample_type") or "Sample")
        if stype not in VALID_SAMPLE_TYPES:
            errors.append(f"第 {idx} 针样品类型非法：{stype}")
        vol = row.get("inj_vol_ul")
        # -1 是工作站约定的 "As method" 语义，从 CSV 读回时为字符串 "-1"/"-1.0"
        as_method = str(vol).strip() in ("-1", "-1.0", "-1.00")
        if vol not in (None, "") and not as_method:
            try:
                v = float(vol)
                if v <= 0 or v > MAX_INJ_VOL_UL:
                    errors.append(f"第 {idx} 针进样体积超出范围：{v} µL")
            except (TypeError, ValueError):
                errors.append(f"第 {idx} 针进样体积非法：{vol}")
        data_file = str(row.get("data_file") or name).strip()
        if data_file in seen_files:
            errors.append(f"第 {idx} 针数据文件名重复：{data_file}")
        seen_files.add(data_file)
    return errors


def _rows_to_csv_text(rows: list[dict]) -> str:
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=WORKLIST_HEADERS, lineterminator="\r\n")
    writer.writeheader()
    for idx, row in enumerate(rows, 1):
        pos = row.get("position") or (
            f"P1-{chr(65 + ((idx - 1) // 12) % 26)}{(idx - 1) % 12 + 1}"
        )
        writer.writerow({
            "Sample Name": row.get("name"),
            "Barcode": row.get("barcode", ""),
            "Rack Code": row.get("rack_code", "P1"),
            "Sample Position": pos,
            "Method": row.get("method", ""),
            "Data File": row.get("data_file") or row.get("name"),
            "Sample Type": row.get("sample_type", "Sample"),
            "Level Name": row.get("level", ""),
            "Inj Vol (µL)": row.get("inj_vol_ul", -1),
            "Comment": row.get("comment", ""),
        })
    return buf.getvalue()


def handle_quant_worklist_create(args: dict) -> dict:
    confirm = _bool_arg(args, "confirm", False)
    if confirm:
        verify_confirmation_token("quant_worklist_create", args, args.get("confirmation_token"))
    samples = args["samples"]
    if not isinstance(samples, list):
        raise QuantMCPError("INVALID_PARAM", "samples 必须为数组")
    out = _safe_abs_path(args["output_path"])
    overwrite = _bool_arg(args, "overwrite", False)
    if out.exists() and not overwrite:
        raise QuantMCPError("IO_ERROR", f"目标文件已存在且未允许覆盖：{out}")
    if out.exists() and out.is_dir():
        raise QuantMCPError("INVALID_PARAM", f"输出路径是目录：{out}")

    rows = [dict(s) for s in samples]
    seed = args.get("randomize_seed")
    if seed is not None:
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise QuantMCPError("INVALID_PARAM", f"randomize_seed 必须为整数，收到 {seed!r}")
        random.Random(seed).shuffle(rows)

    insert_blanks = _bool_arg(args, "insert_blanks", False)
    if insert_blanks:
        every = args.get("blank_every")
        if every is None:
            every = 10
        if isinstance(every, bool) or not isinstance(every, int) or every < 1:
            raise QuantMCPError("INVALID_PARAM", f"blank_every 必须为正整数，收到 {every!r}")
        built = []
        for i, r in enumerate(rows, 1):
            built.append(r)
            if i % every == 0:
                built.append({"name": f"Blank_{i:03d}", "sample_type": "Blank", "inj_vol_ul": -1})
        rows = built

    errors = _validate_worklist_rows(rows)
    if errors:
        raise QuantMCPError("WORKLIST_INVALID", "进样表预检失败：" + "；".join(errors[:8]))

    csv_text = _rows_to_csv_text(rows)
    preview = csv_text.splitlines()[:6]
    payload = {
        "output_path": str(out),
        "injection_count": len(rows),
        "randomize_seed": seed,
        "insert_blanks": insert_blanks,
        "columns": WORKLIST_HEADERS,
        "preview": preview,
        "overwrite": overwrite,
        "import_note": "在采集工作站（Acquisition）的 Worklist 中右键 > Add/Append Samples from... 选择该 CSV；含 µ 字符请保持 UTF-8 编码。",
    }
    if not confirm:
        payload["confirmation_token"] = issue_confirmation_token("quant_worklist_create", args)
        payload["confirmation_ttl_seconds"] = CONFIRMATION_TTL_SECONDS
        return make_result(
            "quant_worklist_create", ok=True, mode="preflight", status=STATUS_PREFLIGHT,
            message="进样表预检通过；请原样重传预检参数并携带 confirmation_token、confirm=true 再调用写出 CSV",
            data=payload,
            warnings=["本工具只生成导入文件，不连接仪器、不启动采集。"],
        )
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "w", encoding="utf-8-sig", newline="") as f:
            f.write(csv_text)
    except OSError as exc:
        raise QuantMCPError("IO_ERROR", str(exc)) from exc
    return make_result(
        "quant_worklist_create", ok=True, mode="execute", status=STATUS_SUCCESS,
        message=f"已生成 {len(rows)} 针进样表",
        data=payload, artifacts=[_artifact("worklist_csv", out)],
        warnings=["本工具只生成导入文件，不连接仪器、不启动采集；需人工导入 Acquisition。"],
    )


def handle_quant_worklist_validate(args: dict) -> dict:
    p = Path(args["csv_path"])
    if not p.is_file():
        raise QuantMCPError("PATH_NOT_FOUND", f"进样表不存在：{p}")
    with open(p, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        headers = reader.fieldnames or []
        rows = list(reader)
    errors = []
    missing_cols = [h for h in WORKLIST_HEADERS[:9] if h not in headers]
    if missing_cols:
        errors.append("缺少列：" + ", ".join(missing_cols))
    errors.extend(_validate_worklist_rows([
        {
            "name": r.get("Sample Name"),
            "position": r.get("Sample Position"),
            "sample_type": r.get("Sample Type") or "Sample",
            "inj_vol_ul": r.get("Inj Vol (µL)"),
            "data_file": r.get("Data File"),
        }
        for r in rows
    ]))
    return make_result(
        "quant_worklist_validate", ok=not errors, mode="inspect",
        status=STATUS_SUCCESS if not errors else STATUS_VALIDATION,
        error_code=None if not errors else "WORKLIST_INVALID",
        message="进样表校验通过" if not errors else "进样表校验失败",
        data={"csv_path": str(p), "headers": headers, "row_count": len(rows), "errors": errors},
        artifacts=[_artifact("worklist_csv", p)],
    )
