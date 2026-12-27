"""Quant MCP 工具契约：边界、参数、返回结构、错误码与状态反馈。

所有工具统一返回 JSON 文本，结构固定：
{
  "ok": bool,
  "tool": str,
  "mode": "preflight" | "execute" | "inspect",
  "status": str,          # success | preflight_ok | no_success | missing_status |
                          # stale_status | validation_error | path_not_found |
                          # execution_error | timeout
  "error_code": str|null,
  "message": str,
  "data": dict,
  "artifacts": [{"kind": str, "path": str, "exists": bool}],
  "warnings": [str],
  "errors": [str]
}
写操作默认 dry-run：confirm=false 只做预检并返回将执行的操作与影响清单，同时在
data.confirmation_token 中签发一次性确认令牌。令牌绑定工具名与规范化后的参数摘要，
执行时必须原样重传参数并同时提供 confirm=true（严格布尔值）与 confirmation_token；
密码不参与摘要、永不回显。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time

ERROR_CODES = {
    "ENV_NOT_FOUND": "未探测到可用的定量工作站（Quant）环境",
    "INVALID_PARAM": "输入参数不合法",
    "PATH_NOT_FOUND": "指定目录或文件不存在",
    "METHOD_NOT_FOUND": "定量方法不存在",
    "NO_SAMPLES": "数据目录下没有 .d 样品",
    "SCRIPT_NOT_FOUND": "工作站自带的自动化脚本不存在",
    "QUANT_CONSOLE_FAILED": "QuantConsole 进程返回非零或调用失败",
    "TIMEOUT": "QuantConsole 执行超时",
    "STATUS_MISSING": "AutomationStatus XML 缺失（脚本未捕获异常）",
    "STATUS_NOSUCCESS": "AutomationStatus XML 报告 NoSuccess",
    "COMPLIANCE_REQUIRED": "合规模式所需参数不完整",
    "REPORT_FAILED": "报告生成失败",
    "WORKLIST_INVALID": "进样表内容校验未通过",
    "IO_ERROR": "文件读写失败",
    "CONFIRMATION_REQUIRED": "写操作缺少、失效或与预检参数不匹配的确认令牌",
    "STATUS_STALE": "AutomationStatus XML 未被本次执行更新（可能是旧结果残留）",
}

STATUS_SUCCESS = "success"
STATUS_PREFLIGHT = "preflight_ok"
STATUS_STALE = "stale_status"
STATUS_NOSUCCESS = "no_success"
STATUS_MISSING = "missing_status"
STATUS_VALIDATION = "validation_error"
STATUS_EXEC_ERROR = "execution_error"
STATUS_TIMEOUT = "timeout"
STATUS_INSPECT = "success"


class QuantMCPError(Exception):
    """工具执行期可归因异常，映射到统一返回结构。"""

    def __init__(self, code: str, message: str, *, status: str | None = None):
        super().__init__(message)
        self.code = code if code in ERROR_CODES else "INVALID_PARAM"
        self.message = message
        self.status = status or {
            "PATH_NOT_FOUND": "path_not_found",
            "NO_SAMPLES": "validation_error",
            "METHOD_NOT_FOUND": "validation_error",
            "WORKLIST_INVALID": "validation_error",
            "INVALID_PARAM": "validation_error",
            "COMPLIANCE_REQUIRED": "validation_error",
            "CONFIRMATION_REQUIRED": "validation_error",
            "ENV_NOT_FOUND": "execution_error",
            "SCRIPT_NOT_FOUND": "execution_error",
            "TIMEOUT": "timeout",
        }.get(self.code, "execution_error")


# ---------------------------------------------------------------------------
# 写操作确认令牌
#
# 由预检签发、执行时校验。令牌是 HMAC 签名的无状态令牌，绑定「工具名 + 规范化
# 参数摘要 + 过期时间」，因此：
#   - 预检之后修改任何影响操作的参数都会校验失败；
#   - 令牌过期（默认 15 分钟）或服务进程重启后失效；
#   - 密码不进入摘要，避免令牌本身成为密码的哈希旁路。
# ---------------------------------------------------------------------------
CONFIRMATION_TTL_SECONDS = 15 * 60
_CONFIRM_SECRET = os.urandom(32)
_TOKEN_EXCLUDED_KEYS = frozenset({
    "confirm", "confirmation_token", "password", "encrypted_password",
})
_WRITE_DEFAULTS: dict[str, dict] = {
    "quant_analyze_batch": {"instrument": "GCMS", "timeout": 3600, "delete_existing": False},
    "quant_quantitate_batch": {"instrument": "GCMS", "timeout": 3600},
    "quant_generate_report": {"instrument": "GCMS", "timeout": 3600},
    "quant_worklist_create": {"insert_blanks": False, "blank_every": 10, "overwrite": False},
}


def _b64_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _normalized_for_digest(tool: str, args: dict) -> dict:
    defaults = _WRITE_DEFAULTS.get(tool)
    if defaults is None:
        raise ValueError(f"不是需要确认令牌的写工具：{tool}")
    normalized = {
        k: v for k, v in args.items()
        if k not in _TOKEN_EXCLUDED_KEYS and v is not None
    }
    for key, value in defaults.items():
        normalized.setdefault(key, value)
    if tool == "quant_worklist_create" and not normalized.get("insert_blanks"):
        # 不插空白时 blank_every 不影响最终文件，剔除后避免默认值差异造成误判。
        normalized.pop("blank_every", None)
    return normalized


def confirmation_digest(tool: str, args: dict) -> str:
    canonical = json.dumps(
        _normalized_for_digest(tool, args),
        sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def issue_confirmation_token(tool: str, args: dict, ttl: int = CONFIRMATION_TTL_SECONDS) -> str:
    payload = {
        "v": 1,
        "tool": tool,
        "digest": confirmation_digest(tool, args),
        "exp": int(time.time()) + int(ttl),
        "nonce": secrets.token_hex(8),
    }
    payload_b64 = _b64_encode(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )
    sig = hmac.new(
        _CONFIRM_SECRET, f"{tool}.{payload_b64}".encode("utf-8"), hashlib.sha256
    ).digest()
    return f"{payload_b64}.{_b64_encode(sig)}"


def verify_confirmation_token(tool: str, args: dict, token: object) -> None:
    """校验确认令牌；无效时抛出 CONFIRMATION_REQUIRED。"""

    def fail(reason: str) -> None:
        raise QuantMCPError(
            "CONFIRMATION_REQUIRED",
            f"确认令牌无效：{reason}。请重新以 confirm=false 预检，"
            "并在执行时原样重传参数与返回的 confirmation_token。",
        )

    if not isinstance(token, str) or "." not in token:
        fail("缺少 confirmation_token")
    payload_b64, _, sig_text = token.partition(".")
    try:
        sig = _b64_decode(sig_text)
        expected = hmac.new(
            _CONFIRM_SECRET, f"{tool}.{payload_b64}".encode("utf-8"), hashlib.sha256
        ).digest()
        if not hmac.compare_digest(sig, expected):
            fail("签名不匹配（可能来自其他进程或已被篡改）")
        payload = json.loads(_b64_decode(payload_b64).decode("utf-8"))
    except QuantMCPError:
        raise
    except Exception:  # noqa: BLE001
        fail("令牌格式无法解析")
        return
    if not isinstance(payload, dict) or payload.get("tool") != tool:
        fail("令牌与当前工具不匹配")
    if int(payload.get("exp", 0)) <= int(time.time()):
        fail("令牌已过期")
    try:
        current = confirmation_digest(tool, args)
    except Exception:  # noqa: BLE001
        fail("参数无法规范化")
        return
    if not hmac.compare_digest(str(payload.get("digest", "")), current):
        fail("预检之后参数发生了变化")


def make_result(
    tool: str,
    *,
    ok: bool,
    mode: str,
    status: str,
    message: str = "",
    error_code: str | None = None,
    data: dict | None = None,
    artifacts: list | None = None,
    warnings: list | None = None,
    errors: list | None = None,
) -> dict:
    return {
        "ok": ok,
        "tool": tool,
        "mode": mode,
        "status": status,
        "error_code": error_code,
        "message": message,
        "data": data or {},
        "artifacts": artifacts or [],
        "warnings": warnings or [],
        "errors": errors or [],
    }


STR = {"type": "string"}
BOOL = {"type": "boolean"}
INT = {"type": "integer"}
ARR = {"type": "array"}

COMMON_EXEC_PROPS = {
    "user": {**STR, "description": "合规模式用户名；启用合规时必填"},
    "password": {**STR, "description": "合规模式密码；不会写入日志或返回"},
    "reason": {**STR, "description": "合规模式操作理由；提供 user 时建议必填"},
    "confirm": {**BOOL, "description": "默认 false，仅预检；仅当严格为布尔 true 时才真正执行"},
    "confirmation_token": {**STR, "description": "预检返回的确认令牌；confirm=true 时必填，且需原样重传预检参数"},
    "timeout": {**INT, "description": "QuantConsole 超时秒数，默认 3600"},
}

TOOL_SPECS: list[dict] = [
    {
        "name": "quant_resolve_intent",
        "category": "inspect",
        "description": (
            "术语与意图消歧（建议在所有写操作前先调用）。把用户自然语言、分析仪器名称/缩写/别名、"
            "检测方法与质控术语解析为规范命名，输出「术语 → 仪器 → 方法 → MCP 工具/参数」映射、"
            "推荐调用顺序、歧义项与阻塞原因。覆盖「进样」三义、LC-MS/MS→QQQ、GC-MS→GCMS、"
            "Q-TOF→QTOF、GC-TOF→TOF，并识别 ICP-MS/HPLC/GC-FID/Qual/Unknowns 等不支持项。"
            "只读。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {**STR, "description": "用户输入文本或待解析术语"},
                "context": {
                    "type": "object",
                    "description": "可选上下文，如 {\"instrument\": \"QQQ\"}",
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "quant_health",
        "category": "inspect",
        "description": (
            "环境自检。返回 Quant 安装目录、版本、工作站自带的自动化脚本可用性、数据根、"
            "可用命令行工具、Acquisition 采集组件是否存在以及合规提示。"
            "只读，不修改任何文件。"
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "quant_list_samples",
        "category": "inspect",
        "description": (
            "列出指定目录下可与 Quant 批处理导入的 *.d 样品目录，返回名称、大小、"
            "修改时间与是否含 AcqData 子目录。只读。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {**STR, "description": "数据目录，默认 <数据根>\\Data"},
                "recursive": {**BOOL, "description": "是否递归查找，默认 false"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "quant_list_methods",
        "category": "inspect",
        "description": (
            "列出方法目录下的 *.m 方法目录与 *.quantmethod.xml 方法文件。"
            "注意 .m 是目录而非单文件。只读。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {**STR, "description": "方法目录，默认 <数据根>\\Methods"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "quant_list_report_templates",
        "category": "inspect",
        "description": "列出本机报告模板（含 Env_* 环境监测专用模板）。只读。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "filter": {**STR, "description": "文件名包含的关键字，如 Env_、Gen_"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "quant_batch_status",
        "category": "inspect",
        "description": (
            "读取指定批次 AutomationStatus 目录下三阶段（analyze/quantitate/report）"
            "状态 XML，返回 Status、ErrorMessage、文件与修改时间。状态文件缺失会作为"
            " missing_status 反馈而非静默忽略。只读。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "batch_path": {**STR, "description": "批次所在目录"},
                "batch_file": {**STR, "description": "批处理文件名，用于推导状态文件名"},
                "phase": {**STR, "description": "analyze|quantitate|report；省略则扫描全部"},
            },
            "required": ["batch_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "quant_collect_results",
        "category": "inspect",
        "description": (
            "汇总批次目录下的结果产物：QuantResults、AutomationStatus、QuantReports、"
            "batch_check.csv。只读，不解析浓度数值。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "batch_path": {**STR, "description": "批次所在目录"},
            },
            "required": ["batch_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "quant_worklist_create",
        "category": "write",
        "description": (
            "生成采集工作站（Acquisition）可导入的进样表 CSV（工作站约定列头："
            "Sample Name,Barcode,Rack Code,Sample Position,Method,Data File,Sample Type,"
            "Level Name,Inj Vol (µL),Comment），支持自动盘位、空白/QC 插入与可记录 seed 的"
            "随机化。边界：只生成供人工通过 Worklist > Add/Append Samples from... 导入的"
            "文件，不连接仪器、不启动采集。confirm=false 只预检并返回 confirmation_token；"
            "执行时需 confirm=true 且原样重传参数并携带该令牌。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "samples": {
                    **ARR,
                    "description": "样品数组，每项含 name(必填)、method、position、sample_type、level、inj_vol_ul、comment",
                    "items": {"type": "object"},
                },
                "output_path": {**STR, "description": "输出 CSV 绝对路径"},
                "insert_blanks": {**BOOL, "description": "按间隔插入 Blank，默认 false"},
                "blank_every": {**INT, "description": "每隔多少针插入空白，默认 10"},
                "randomize_seed": {**INT, "description": "提供则以该 seed 打乱进样顺序并记录"},
                "overwrite": {**BOOL, "description": "允许覆盖同名文件，默认 false"},
                "confirm": {**BOOL, "description": "默认 false 仅预检；仅严格布尔 true 且持有效 confirmation_token 时才写出 CSV"},
                "confirmation_token": {**STR, "description": "预检返回的确认令牌；执行时必填"},
            },
            "required": ["samples", "output_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "quant_worklist_validate",
        "category": "inspect",
        "description": (
            "校验已有进样表 CSV 的列名、必填列、盘位格式（如 P1-A1）、进样体积与"
            "重复数据文件名。只读。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "csv_path": {**STR, "description": "进样表 CSV 路径"},
            },
            "required": ["csv_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "quant_analyze_batch",
        "category": "write",
        "description": (
            "样品处理主入口：调用工作站自带的 AnalyzeBatch.automation.quant.script，在单条命令内"
            "完成新建批处理 → 导入 data_path 下全部 *.d 样品 → 导入方法 → 套用到所有样品 →"
            "定量分析 → 保存批处理，并回写 AutomationStatus XML。"
            "边界：处理已有的 .d 采集数据，不驱动仪器采集；正式报告需另调 quant_generate_report。"
            "confirm=false 只预检并列出将导入的样品与命令预览，同时返回 confirmation_token；"
            "执行时需 confirm=true、原样重传参数并携带该令牌。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "data_path": {**STR, "description": "存放 *.d 样品目录的路径"},
                "method_path": {**STR, "description": "定量方法所在目录"},
                "method_file": {**STR, "description": "方法名，如 HJ1048.m 或 xxx.quantmethod.xml"},
                "instrument": {**STR, "enum": ["QQQ", "QTOF", "GCMS", "TOF"], "description": "仪器类型，默认 GCMS"},
                "batch_path": {**STR, "description": "批处理目录，默认同 data_path"},
                "batch_file": {**STR, "description": "批处理文件名，默认 <目录名>.batch.bin"},
                "delete_existing": {**BOOL, "description": "先删同名旧批处理；合规模式下会同时删 audit.xml，慎用"},
                **COMMON_EXEC_PROPS,
            },
            "required": ["data_path", "method_path", "method_file"],
            "additionalProperties": False,
        },
    },
    {
        "name": "quant_quantitate_batch",
        "category": "write",
        "description": (
            "对已有批处理重新定量，调用工作站自带的 QuantitateBatch.automation.quant.script。"
            "不重新导入样品、不新建批处理，只重算已保存批处理中的结果。"
            "confirm=false 只预检并返回 confirmation_token；执行时需 confirm=true 且原样重传参数并携带该令牌。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "data_path": {**STR, "description": "样品数据目录"},
                "batch_path": {**STR, "description": "批处理目录，默认同 data_path"},
                "batch_file": {**STR, "description": "已存在的批处理文件名"},
                "method_path": {**STR, "description": "方法目录"},
                "method_file": {**STR, "description": "方法名"},
                "instrument": {**STR, "enum": ["QQQ", "QTOF", "GCMS", "TOF"], "description": "默认 GCMS"},
                **COMMON_EXEC_PROPS,
            },
            "required": ["data_path", "method_path", "method_file"],
            "additionalProperties": False,
        },
    },
    {
        "name": "quant_generate_report",
        "category": "write",
        "description": (
            "调用工作站自带的 ReportBatch.automation.quant.script 或 QuantReportGenerator.exe "
            "生成正式报告产物到 QuantReports。template 对应脚本必需常量 "
            "DAReportPathFileName，不可省略。边界：正式结果只有走本流程才完整，"
            "不得用批处理表直接导出替代；合规模式下 ReportBatch 通过 User/Password 验证、"
            "不接收 Reason 常量。confirm=false 只预检并返回 confirmation_token；"
            "执行时需 confirm=true 且原样重传参数并携带该令牌。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "batch_path": {**STR, "description": "批次目录"},
                "batch_file": {**STR, "description": "批处理文件名"},
                "template": {**STR, "description": "报告模板 .report.xml 绝对路径（必需，DAReportPathFileName）"},
                "output_path": {**STR, "description": "报告输出目录，对应 OutputPath 常量"},
                "instrument": {**STR, "enum": ["QQQ", "QTOF", "GCMS", "TOF"], "description": "默认 GCMS"},
                **COMMON_EXEC_PROPS,
            },
            "required": ["batch_path", "batch_file", "template"],
            "additionalProperties": False,
        },
    },
]

TOOL_MAP = {spec["name"]: spec for spec in TOOL_SPECS}
