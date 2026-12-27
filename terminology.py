"""分析化学术语、仪器、检测方法与 MCP 工具/参数的规范化映射与意图消歧。

供 Agent 在调用写操作前先做术语解析，避免以下典型歧义：
  1.「进样」三义：生成进样表 / 导入 .d 到定量批处理 / 真机启动采集
  2.「定量」与「定性/未知物」混淆
  3. ICP-MS、HPLC、GC-FID 等非定量工作站（Quant）仪器误路由
  4.「导出结果」与「正式报告」混淆
"""

from __future__ import annotations

import re

# ---------------------------------------------------------------------------
# 仪器与平台：规范名 / 类别 / 别名与缩写 / QuantConsole -Instrument 参数
# ---------------------------------------------------------------------------
INSTRUMENTS: list[dict] = [
    {
        "canonical": "三重四极杆液相色谱-质谱联用仪（LC-QQQ / LC-MS/MS）",
        "category": "质谱联用仪-液相",
        "aliases": [
            "三重四极杆", "液相色谱质谱", "液质联用", "液质", "lc-ms/ms", "lc-msms",
            "lcmsms", "lc/tq", "lc-tq", "qqq", "tq", "triple quad", "triple quadrupole",
            "6460", "6470", "6490", "6495", "6420", "6430",
        ],
        "mcp_instrument": "QQQ",
        "supported": True,
        "note": "对应 QuantConsole -Instrument=QQQ；采集工作站（LC/TQ）进样表格式适用。",
    },
    {
        "canonical": "四极杆飞行时间液相色谱-质谱联用仪（LC-Q-TOF）",
        "category": "质谱联用仪-液相高分辨",
        "aliases": [
            "四极杆飞行时间", "飞行时间液质", "高分辨液质", "高分辨质谱", "q-tof", "qtof",
            "lc-qtof", "lc/q-tof", "lc-q-tof", "6540", "6550", "6560",
        ],
        "mcp_instrument": "QTOF",
        "supported": True,
        "note": "对应 -Instrument=QTOF；定性/未知物分析功能不在本 MCP 覆盖范围内。",
    },
    {
        "canonical": "气相色谱-质谱联用仪（GC-MS / GCMS）",
        "category": "质谱联用仪-气相",
        "aliases": [
            "气相色谱质谱", "气相色谱-质谱", "气质联用", "气质", "单四极杆气质",
            "gc-ms", "gcms", "gc/ms", "5977", "5975", "5973",
        ],
        "mcp_instrument": "GCMS",
        "supported": True,
        "note": "对应 -Instrument=GCMS；本机「环境定量(MS)」flavor 亦使用 GCMS。",
    },
    {
        "canonical": "气相色谱-飞行时间质谱联用仪（GC-TOF）",
        "category": "质谱联用仪-气相高分辨",
        "aliases": ["气相飞行时间", "gc-tof", "gctof", "gc/tof", "7200"],
        "mcp_instrument": "TOF",
        "supported": True,
        "note": "对应 -Instrument=TOF。",
    },
    {
        "canonical": "电感耦合等离子体质谱仪（ICP-MS）",
        "category": "无机质谱",
        "aliases": ["电感耦合等离子体质谱", "等离子体质谱", "icp-ms", "icpms", "7800", "7900", "7700"],
        "mcp_instrument": None,
        "supported": False,
        "note": "ICP-MS 为独立工作站，不适用 LC/GC 定量工作站的 -Instrument 参数，不得路由到本 MCP 定量工具。",
    },
    {
        "canonical": "液相色谱仪（HPLC / UPLC，无质谱检测器）",
        "category": "色谱仪-液相",
        "aliases": ["高效液相色谱", "超高效液相色谱", "液相色谱", "hplc", "uplc", "液相"],
        "mcp_instrument": None,
        "supported": False,
        "note": "无质谱检测器，其数据不属于定量工作站（Quant）处理范畴。",
    },
    {
        "canonical": "气相色谱仪（GC-FID / GC-ECD 等，无质谱检测器）",
        "category": "色谱仪-气相",
        "aliases": ["气相色谱", "fid", "ecd", "fpd", "gc"],
        "mcp_instrument": None,
        "supported": False,
        "note": "属常规色谱数据系统处理范畴，不适用本定量工作站（Quant）。",
    },
    {
        "canonical": "定性/未知物分析（Qual / Unknowns Analysis）",
        "category": "软件模块-定性",
        "aliases": ["定性分析", "未知物分析", "谱库检索", "qual", "unknowns", "unknowns analysis"],
        "mcp_instrument": None,
        "supported": False,
        "note": "本 MCP 仅封装 Quant 定量链，未封装 Qual / Unknowns 自动化脚本。",
    },
    {
        "canonical": "采集工作站（Acquisition）",
        "category": "软件模块-采集",
        "aliases": ["acquisition", "采集工作站", "进样工作站", "序列采集"],
        "mcp_instrument": None,
        "supported": False,
        "note": "本机未安装 Acquisition 组件；只能生成进样表 CSV 供人工导入，不能驱动仪器采集。",
    },
]

# ---------------------------------------------------------------------------
# 动作/任务：规范术语 → 工具与参数建议
# ---------------------------------------------------------------------------
ACTIONS: list[dict] = [
    {
        "canonical": "进样表编制与校验（Worklist）",
        "category": "进样准备",
        "aliases": [
            "进样表", "worklist", "排样", "编序列", "建序列", "样品序列", "样品队列",
            "盘位", "进样顺序", "进样清单", "上机表", "空白插入", "插入空白",
            "随机化", "加qc", "插入qc", "进样体积", "样品盘",
        ],
        "tools": ["quant_worklist_create", "quant_worklist_validate"],
        "params": ["samples", "output_path", "insert_blanks", "blank_every", "randomize_seed", "confirm"],
        "boundary": "仅生成/校验 Acquisition 可导入的 CSV；不连接仪器、不启动采集。",
    },
    {
        "canonical": "批处理定量分析（Analyze Batch）",
        "category": "样品处理",
        "aliases": [
            "分析批处理", "新建批处理", "建批处理", "批处理分析", "批处理定量",
            "定量分析", "跑定量", "套方法", "导入样品", "导入.d", "样品导入",
            "导入数据", "处理样品", "样品处理", "算浓度", "定量", "批处理",
            "数据还原", "数据处理", "出结果",
        ],
        "tools": ["quant_analyze_batch"],
        "params": ["data_path", "method_path", "method_file", "instrument", "confirm"],
        "boundary": "导入已有 .d 数据、套方法并定量；不驱动仪器采集。",
    },
    {
        "canonical": "批处理重新定量（Quantitate Batch）",
        "category": "样品处理",
        "aliases": ["重新定量", "重算", "换方法重跑", "重新套方法", "重新处理", "重跑定量"],
        "tools": ["quant_quantitate_batch"],
        "params": ["data_path", "batch_file", "method_path", "method_file", "instrument", "confirm"],
        "boundary": "对已保存批处理重新计算，不重新导入样品、不新建批处理。",
    },
    {
        "canonical": "正式报告生成（Report Batch）",
        "category": "报告交付",
        "aliases": [
            "生成报告", "出报告", "正式报告", "报告输出", "报结果", "打印报告",
            "pdf报告", "excel报告", "报告生成", "出具报告",
        ],
        "tools": ["quant_generate_report"],
        "params": ["batch_path", "batch_file", "template", "output_path", "confirm"],
        "boundary": "template（DAReportPathFileName）为必需；正式结果不得用批处理表直接导出替代。",
    },
    {
        "canonical": "执行状态查询（AutomationStatus）",
        "category": "状态反馈",
        "aliases": [
            "查状态", "状态文件", "跑完了吗", "成功了吗", "有没有报错",
            "自动化状态", "status xml", "执行状态", "失败原因",
        ],
        "tools": ["quant_batch_status"],
        "params": ["batch_path", "batch_file", "phase"],
        "boundary": "状态文件缺失视为失败；phase 取 analyze/quantitate/report。",
    },
    {
        "canonical": "结果产物收集（Results Collection）",
        "category": "状态反馈",
        "aliases": [
            "结果文件", "产物", "收集结果", "quantresults", "quantreports",
            "结果汇总", "产物清单", "导出目录",
        ],
        "tools": ["quant_collect_results"],
        "params": ["batch_path"],
        "boundary": "仅汇总文件路径与元信息，不解析浓度数值。",
    },
    {
        "canonical": "样品数据枚举（List Samples）",
        "category": "探测",
        "aliases": ["有哪些样品", "样品列表", "数据目录", ".d文件", ".d目录", "找数据", "列出样品"],
        "tools": ["quant_list_samples"],
        "params": ["path", "recursive"],
        "boundary": "只枚举 *.d 目录，不读取浓度结果。",
    },
    {
        "canonical": "定量方法枚举（List Methods）",
        "category": "探测",
        "aliases": ["方法列表", "定量方法", ".m方法", "quantmethod", "有哪些方法", "查方法"],
        "tools": ["quant_list_methods"],
        "params": ["path"],
        "boundary": ".m 是目录而非单文件；也支持 .quantmethod.xml。",
    },
    {
        "canonical": "报告模板枚举（List Report Templates）",
        "category": "探测",
        "aliases": ["报告模板", "模板列表", "env模板", "有哪些模板", "查模板"],
        "tools": ["quant_list_report_templates"],
        "params": ["filter"],
        "boundary": "含 Env_* 环境监测专用模板。",
    },
    {
        "canonical": "环境自检与能力边界确认（Health）",
        "category": "探测",
        "aliases": ["环境自检", "装没装", "版本", "能不能跑", "合规模式", "合规状态", "自检", "检查环境"],
        "tools": ["quant_health"],
        "params": [],
        "boundary": "只读；返回 Acquisition 是否可用与合规提示。",
    },
]

# ---------------------------------------------------------------------------
# 方法学 / 质控术语：不直接对应单一工具，指示结果复核环节
# ---------------------------------------------------------------------------
METHODOLOGY_TERMS: list[dict] = [
    {"canonical": "校准曲线 / 标准曲线", "aliases": ["校准曲线", "标准曲线", "r²", "r2", "线性范围", "曲线拟合"], "stage": "定量结果复核"},
    {"canonical": "加标回收率", "aliases": ["加标回收", "回收率", "基质加标", "lcsspike", "msd"], "stage": "定量结果复核"},
    {"canonical": "平行样相对标准偏差", "aliases": ["平行样", "rsd", "精密度", "重复样"], "stage": "定量结果复核"},
    {"canonical": "方法空白 / 实验室空白", "aliases": ["方法空白", "实验室空白", "空白样", "方法检出限", "mdl"], "stage": "定量结果复核"},
    {"canonical": "离子丰度比 / 定性离子比", "aliases": ["离子丰度比", "定性离子", "离子比", "qualifier ratio"], "stage": "方法合规复核"},
    {"canonical": "保留时间 / 保留时间漂移", "aliases": ["保留时间", "rt漂移", "rtdiff", "出峰时间"], "stage": "方法合规复核"},
    {"canonical": "CMA 资质认定 / 审计追踪", "aliases": ["cma", "审计追踪", "21 cfr part 11", "电子签名", "合规模式", "audit.xml"], "stage": "合规控制"},
]

# ---------------------------------------------------------------------------
# 消歧规则
# ---------------------------------------------------------------------------
WORKLIST_CUES = ("序列", "盘位", "进样体积", "空白", "qc", "worklist", "csv", "随机化", "排样", "上机表", "队列")
BATCH_CUES = (".d", "批处理", "定量", "方法", "浓度", "quantresults", "导入")
LIVE_ACQ_CUES = ("启动采集", "开始进样", "仪器进样", "真机进样", "上机跑样", "启动仪器", "驱动仪器", "直接进样")


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _match_entries(text: str, entries: list[dict], key: str = "aliases") -> list[tuple[dict, list[str]]]:
    """贪心最大匹配：长别名优先，命中后从剩余文本移除，避免「进样表」被拆成「进样」+「表」。"""
    rest = text
    hits: list[tuple[dict, list[str]]] = []
    all_aliases = sorted(
        ((alias, entry) for entry in entries for alias in entry[key]),
        key=lambda x: len(x[0]), reverse=True,
    )
    for alias, entry in all_aliases:
        norm_alias = alias.lower()
        if norm_alias and norm_alias in rest:
            matched = [x for e, a in hits if e is entry for x in a]
            matched.append(alias)
            hits = [(e, a) for e, a in hits if e is not entry] + [(entry, matched)]
            rest = rest.replace(norm_alias, " ")
    return hits


def resolve_intent(query: str, context: dict | None = None) -> dict:
    """把用户自然语言/术语解析为规范术语、仪器参数、推荐工具与歧义提示。"""
    text = _norm(query or "")
    ctx = context or {}
    action_hits = _match_entries(text, ACTIONS)
    inst_hits = _match_entries(text, INSTRUMENTS)
    meth_hits = _match_entries(text, METHODOLOGY_TERMS)

    warnings: list[str] = []
    ambiguities: list[str] = []
    blocked_reasons: list[str] = []

    # 1) 真机进样请求 → 明确阻塞
    if any(cue in text for cue in LIVE_ACQ_CUES):
        blocked_reasons.append(
            "本机未安装采集工作站（Acquisition）组件，无法驱动仪器执行真实进样；"
            "可使用 quant_worklist_create 生成进样表 CSV 供人工导入，"
            "或对已采集的 .d 数据调用 quant_analyze_batch 做样品处理。"
        )

    # 2)「进样」三义消歧
    if "进样" in text and not any(a["canonical"].startswith("进样表编制") for a, _ in action_hits):
        has_wl = any(c in text for c in WORKLIST_CUES)
        has_batch = any(c in text for c in BATCH_CUES)
        if has_wl and not has_batch:
            action_hits.append((next(a for a in ACTIONS if a["canonical"].startswith("进样表编制")), ["进样(上下文:排样)"]))
        elif has_batch and not has_wl:
            action_hits.append((next(a for a in ACTIONS if a["canonical"].startswith("批处理定量分析")), ["进样(上下文:导入.d)"]))
        else:
            ambiguities.append(
                "「进样」存在三种含义：①生成 Acquisition 进样表 → quant_worklist_create；"
                "②把 .d 样品导入定量批处理 → quant_analyze_batch；③驱动仪器真实进样 → 本机不可执行。"
                "请补充「序列/盘位」或「.d/批处理/定量」以消歧。"
            )

    # 3) 仪器决议：以显式命中 > context > 默认 GCMS
    resolved_instrument = None
    instrument_evidence = ""
    flat_inst_aliases = [a for _, als in inst_hits for a in als]
    for inst, _ in inst_hits:
        if inst["supported"] and inst["mcp_instrument"]:
            resolved_instrument = inst["mcp_instrument"]
            instrument_evidence = f"命中仪器规范名「{inst['canonical']}」及别名 {', '.join(flat_inst_aliases)}"
            break
    unsupported = [inst for inst, _ in inst_hits if not inst["supported"]]
    if unsupported:
        for u in unsupported:
            warnings.append(f"{u['canonical']}：{u['note']}")
        if resolved_instrument is None:
            blocked_reasons.append("识别到不受本 MCP 支持的仪器或软件模块，不应调用 Quant 定量工具。")

    if resolved_instrument is None and not blocked_reasons:
        ctx_inst = ctx.get("instrument")
        if ctx_inst in ("QQQ", "QTOF", "GCMS", "TOF"):
            resolved_instrument = ctx_inst
            instrument_evidence = "来自上下文 instrument"
        else:
            resolved_instrument = "GCMS"
            instrument_evidence = "未指定仪器，按本机常用「环境定量(MS)/GC-MS」默认 GCMS"
            warnings.append("未能从输入识别仪器类型，已默认 instrument=GCMS；如为液质或高分辨，请显式指定 QQQ/QTOF/TOF。")

    # 4) 正式结果与直接导出消歧
    if ("直接导出" in text or "导出批处理表" in text) and ("报告" in text or "申报" in text or "正式" in text):
        if not any(a["canonical"].startswith("正式报告生成") for a, _ in action_hits):
            action_hits.append((next(a for a in ACTIONS if a["canonical"].startswith("正式报告生成")), ["正式结果口径"]))
        warnings.append("批处理表直接导出不代表完整结果集，正式申报数据必须走 quant_generate_report 生成报告。")

    # 5) 组装推荐工具
    tools = []
    for action, aliases in sorted(action_hits, key=lambda x: len(x[0]["aliases"]), reverse=True):
        tools.append({
            "action": action["canonical"],
            "category": action["category"],
            "matched_aliases": aliases,
            "recommended_tools": action["tools"],
            "suggested_params": action["params"],
            "boundary": action["boundary"],
            "instrument_param": resolved_instrument if "instrument" in action["params"] else None,
        })

    # 去重工具名并保留顺序
    seen, ordered = set(), []
    for t in tools:
        for name in t["recommended_tools"]:
            if name not in seen:
                seen.add(name)
                ordered.append(name)

    return {
        "query": query,
        "canonical_instruments": [
            {"name": i["canonical"], "category": i["category"], "aliases": a,
             "mcp_instrument": i["mcp_instrument"], "supported": i["supported"], "note": i["note"]}
            for i, a in inst_hits
        ],
        "resolved_instrument": resolved_instrument,
        "instrument_evidence": instrument_evidence,
        "canonical_actions": tools,
        "canonical_tools": ordered,
        "methodology_terms": [
            {"canonical": m["canonical"], "stage": m["stage"], "aliases": a}
            for m, a in meth_hits
        ],
        "ambiguities": ambiguities,
        "warnings": warnings,
        "blocked_reasons": blocked_reasons,
        "suggested_call_sequence": (
            ["quant_health"] + ordered if ordered else ["quant_health"]
        ),
        "needs_clarification": bool(ambiguities or blocked_reasons),
    }
