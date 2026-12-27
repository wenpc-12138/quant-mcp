# quant-mcp

[![CI](https://github.com/wenpc-12138/quant-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/wenpc-12138/quant-mcp/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.9%2B-blue.svg)](#环境要求)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](./LICENSE)

**当前版本：1.00** · 仅支持 Windows 上的 MassHunter Quant（实测 10.2）；不驱动仪器、不启动采集。

把本机色谱/质谱**定量工作站**自带的自动化命令行封装成 [MCP](https://modelcontextprotocol.io/) 服务端。安装后，AI 助手可以通过对话在本地完成 **建批处理 → 导入 .d 数据 → 套方法定量 → 查状态 → 出正式报告** 的整条流程，所有操作都在你自己的电脑上执行。

- 纯 Python 标准库，零第三方依赖，单进程 stdio 通信
- 12 个工具，读操作只读、写操作默认 dry-run（`confirm=false` 仅预检，并返回与参数绑定的 `confirmation_token`）
- 内置中文术语消歧：把「气质跑定量并出报告」「液相 LC-MS/MS 排样」这类口语解析成规范工具与参数
- 一键安装到主流 Agent（WorkBuddy / 任何读取 `mcpServers` JSON 的 Agent）

> 本项目是独立开发的第三方开源工具，与任何仪器或软件厂商无关，详见文末[免责声明与商标说明](#免责声明与商标说明)。

## 目录

- [功能特性](#功能特性)
- [工作原理](#工作原理)
- [环境要求](#环境要求)
- [安装](#安装)
- [配置](#配置)
- [工具列表](#工具列表)
- [使用示例](#使用示例)
- [安全与合规](#安全与合规)
- [项目结构](#项目结构)
- [开发与测试](#开发与测试)
- [常见问题](#常见问题)
- [版本历史](#版本历史)
- [免责声明与商标说明](#免责声明与商标说明)
- [License](#license)

## 功能特性

- **环境自检**：自动探测本机定量工作站的安装目录、版本、自带的自动化脚本与数据根，不写死路径
- **术语与意图解析**：覆盖常见仪器别名（LC-MS/MS、GC-MS、Q-TOF、GC-TOF 等），识别不支持的类型（ICP-MS、HPLC、GC-FID、定性分析）并明确阻塞
- **进样表工具**：生成采集工作站可导入的 Worklist CSV（自动盘位、插空白/QC、可复现的随机化），并可校验已有 CSV
- **批处理定量**：调用工作站自带的自动化脚本完成新建批处理、导入 `.d`、套用方法、定量与保存
- **状态与产物**：读取 `AutomationStatus` XML 三阶段状态，汇总 `QuantResults / QuantReports` 等产物；执行后若状态 XML 未在本次运行中被更新（旧残留 `Success`），按 `stale_status` 失败处理
- **正式报告**：按报告模板生成报告，强调正式结果必须走报告流程而非直接导表
- **合规友好**：支持合规模式下的 `user / password / reason` 透传，密码设计上不回显、不写入日志或文件；写操作默认只预检

## 工作原理

```mermaid
flowchart LR
    A["MCP 客户端<br/>WorkBuddy / Claude Desktop / ..."] <-- "stdio JSON-RPC" --> B["server.py<br/>协议层"]
    B --> C["bridge.py<br/>12 个工具实现"]
    C --> D["scripts/quant_common.py<br/>环境定位与命令行封装"]
    D -- "QuantConsole.exe -script=..." --> E["本机定量工作站<br/>自带的自动化脚本"]
    E --> F[".d 数据 / 批处理 / 报告产物"]
```

- 服务端只做参数校验、命令组装与结果解析，真正的计算由本机已安装的定量工作站完成
- 路径解析顺序：环境变量 → `quant_config.json` → 自动扫盘探测，换电脑无需改代码
- 不会连接仪器或启动采集；只处理已有的 `.d` 数据与文本文件

## 环境要求

| 项目 | 要求 |
| --- | --- |
| 操作系统 | Windows 10/11（定量工作站为 Windows 软件；单元测试可在 Linux/macOS 运行） |
| Python | 3.9 及以上 |
| 工作站软件 | 本机已安装并授权可用的定量工作站（本项目仅在 MassHunter Quant 10.2 的 `QuantConsole.exe` 命令行接口上测试通过） |
| 自动化脚本 | 工作站安装目录下存在 `Scripts\Quant\Automation\*.automation.quant.script` |

> 本项目为独立第三方工具，**未获得任何厂商的认证、授权或支持**；仅在上述版本测试通过，其他版本及其他软件厂商的工作站未经验证。`quant_health` 会返回实际识别到的版本与脚本路径，便于核对。

## 安装

### 方式一：一键安装（Windows + WorkBuddy）

下载本仓库（`git clone` 或下载 ZIP 解压），双击 `install.bat`，或在终端执行：

```bat
python install.py
```

安装器会依次完成：

1. 复制程序文件到 `%USERPROFILE%\.workbuddy\mcp-servers\quant-mcp\`
2. 运行 `scripts\quant_config.py --init` 自动探测本机工作站路径，生成 `quant_config.json`
3. 将 `quant` 条目合并进 `%USERPROFILE%\.workbuddy\mcp.json`（先备份为 `mcp.json.bak`，其他 MCP 服务器原样保留）
4. 运行 `verify_install.py` 实测 `initialize / tools/list / quant_health / quant_resolve_intent`

看到 `ALL CHECKS PASSED` 后，到客户端的连接器管理页对 `quant` 点「信任」，新开会话即可使用。

常用参数：

```bat
python install.py --quant-bin "D:\Apps\Quant\bin" --quant-root "D:\QuantData"   :: 手工指定路径
python install.py --python "C:\Python312\python.exe"                            :: 指定写入配置的 Python
python install.py --target "D:\tools\quant-mcp"                                 :: 自定义安装目录
python install.py --dry-run                                                     :: 只预览，不写文件
python install.py --uninstall                                                   :: 从 mcp.json 移除注册项
```

PowerShell 用户可运行 `.\install.ps1`（参数相同，会自动寻找可用的 Python 3.9+）。

### 方式二：手动配置（任意 MCP 客户端）

```bash
git clone https://github.com/wenpc-12138/quant-mcp.git
cd quant-mcp
python scripts/quant_config.py --init
```

然后在客户端的 MCP 配置文件中加入（路径按实际修改）：

```json
{
  "mcpServers": {
    "quant": {
      "command": "C:\\Python312\\python.exe",
      "args": ["D:\\tools\\quant-mcp\\server.py"],
      "env": { "PYTHONIOENCODING": "utf-8" }
    }
  }
}
```

常见客户端配置位置：WorkBuddy `~/.workbuddy/mcp.json`；Claude Desktop `claude_desktop_config.json`；其他客户端见各自文档。

## 配置

### quant_config.json

位于项目根目录（安装后位于安装目录），由 `scripts/quant_config.py --init` 自动生成，**包含本机路径，不要提交到仓库**：

```json
{
  "quant_bin": "D:\\Apps\\Quant\\bin",
  "quant_root": "D:\\QuantData"
}
```

| 字段 | 含义 |
| --- | --- |
| `quant_bin` | 含 `QuantConsole.exe` 的目录 |
| `quant_root` | 数据根目录，其下应有 `Scripts\Quant\Automation`、`Methods`、`Data`、`Report Templates` 等 |

手动检查当前生效配置：`python scripts/quant_config.py --show`。

### 环境变量

| 变量 | 用途 |
| --- | --- |
| `QUANT_BIN` | 覆盖 `quant_bin`（优先级最高） |
| `QUANT_ROOT` | 覆盖 `quant_root` |
| `QUANT_CONFIG` | 指定其他 `quant_config.json` 路径 |
| `QUANT_SCRIPTS` | 指定 `scripts/` 目录（默认使用项目自带的） |
| `QUANT_PYTHON` | 仅 `install.ps1` 使用：强制指定可用的 Python 解释器 |
| `PYTHONIOENCODING=utf-8` | 保证中文 JSON 输出不乱码，建议写入客户端配置的 `env` |

## 工具列表

| 工具 | 类型 | 说明 |
| --- | --- | --- |
| `quant_resolve_intent` | 只读 | 解析口语化的仪器名、动作与质控术语，返回推荐工具、参数、仪器类型、歧义与阻塞项。写操作前建议先调用 |
| `quant_health` | 只读 | 返回工作站安装目录、版本、自动化脚本、数据根、可用命令行工具与合规提示 |
| `quant_list_samples` | 只读 | 列出目录下的 `.d` 样品（名称、大小、修改时间、是否含 `AcqData`） |
| `quant_list_methods` | 只读 | 列出定量方法（`.m` 目录与 `.quantmethod.xml`） |
| `quant_list_report_templates` | 只读 | 列出本机报告模板（`.report.xml`），可按关键字过滤 |
| `quant_batch_status` | 只读 | 读取批次 `AutomationStatus` 下三阶段状态 XML |
| `quant_collect_results` | 只读 | 汇总批次产物（`QuantResults` / `AutomationStatus` / `QuantReports` / 校验 CSV） |
| `quant_worklist_create` | 写入 | 生成进样表 CSV（盘位、空白/QC 插入、可复现随机化），`confirm=true` 且持有效 `confirmation_token` 才写文件 |
| `quant_worklist_validate` | 只读 | 校验已有进样表 CSV 的列名、盘位格式、进样体积与重复文件名 |
| `quant_analyze_batch` | 写入 | 新建批处理 → 导入全部 `.d` → 套用方法 → 定量 → 保存 |
| `quant_quantitate_batch` | 写入 | 对已有批处理重新定量 |
| `quant_generate_report` | 写入 | 按报告模板生成正式报告产物到 `QuantReports` |

所有工具统一返回如下结构：

```json
{
  "ok": true,
  "tool": "quant_health",
  "mode": "inspect",
  "status": "success",
  "error_code": null,
  "message": "定量工作站环境自检完成",
  "data": {},
  "artifacts": [],
  "warnings": [],
  "errors": []
}
```

写操作（`mode` 为 `write`）在 `confirm=false` 时返回 `mode: "preflight"`、命令行预览与 `data.confirmation_token`。确认后须**原样重传预检参数**，并同时传入 `confirm: true`（必须是 JSON 布尔值，字符串 `"false"` / `"true"` 均会被拒绝）与 `confirmation_token`。令牌由服务端用进程内随机密钥 HMAC 签名，绑定工具名与规范化后的参数摘要，默认 15 分钟过期；预检后参数变化、令牌过期或服务重启后令牌都会失效，此时返回 `CONFIRMATION_REQUIRED`。密码不参与令牌摘要，也不会出现在返回值、日志或错误消息中。

## 使用示例

在已接入的客户端里直接用自然语言描述任务：

```text
先用 quant_resolve_intent 解析一下："气质 GC-MS 跑定量并出正式报告"，然后按建议执行。

对 D:\data\batch_2026 下的样品做定量，方法用 D:\methods\HJ1048.m，仪器 GCMS。

看一下这个批处理跑完了吗：D:\data\batch_2026\batch_2026.batch.bin

帮我生成一份 20 针的进样表，每 10 针插一个空白，进样顺序用 seed 42 随机化。
```

直连服务端调试：

```bash
python server.py --list-tools          # 列出 12 个工具
python verify_install.py --local       # 不经 mcp.json，直接拉起本目录 server.py 自检
```

## 安全与合规

- **不驱动仪器**：项目只调用数据处理的自动化脚本与生成文本文件，不连接仪器、不启动采集
- **默认仅预检**：所有写入类工具在 `confirm=false` 时只返回将执行的命令预览与影响清单，并签发绑定参数的确认令牌；执行需同时提供严格布尔 `confirm=true` 与同一令牌，预检后参数变化会被拒绝
- **凭据不落盘**：设计上合规模式下的密码只透传给本机命令行，不写入日志、返回值或文件；命令行预览、异常消息、命令超时与进程输出中的密码均以 `***` 脱敏
- **管道隔离**：调用 QuantConsole 的子进程使用 `stdin=DEVNULL`，不会继承 MCP 服务端的 JSON-RPC 输入管道
- **删除类操作提示**：`delete_existing=true` 会覆盖同名批处理，合规模式下可能同时影响审计文件，工具会在 `warnings` 中明确提示
- **正式结果走报告**：工具描述与返回值中均提示正式报告必须通过报告流程生成，不得用批处理表导出替代
- 在审计追踪、电子签名、资质认定等受监管场景下使用时，请遵守所在机构的质量体系与授权范围；本工具不构成任何法规符合性、资质认定或数据完整性方面的符合性保证

## 项目结构

```text
quant-mcp/
├── server.py               # MCP 服务端入口（stdio JSON-RPC 2.0），版本号 SERVER_VERSION
├── bridge.py               # 12 个工具实现、确认令牌校验、密码脱敏、状态时效性检查
├── contract.py             # 工具定义、返回结构、错误码、确认令牌签发/验证
├── terminology.py          # 中文术语 / 仪器别名 → 工具参数映射
├── scripts/
│   ├── quant_common.py     # 环境定位、QuantConsole 调用、状态 XML 解析、stdin 隔离
│   ├── quant_env.py        # 版本 / 合规探测（也可独立运行自检）
│   └── quant_config.py     # 路径配置层（环境变量 > 配置文件 > 自动探测）
├── verify_install.py       # 安装后自检
├── install.py / install.bat / install.ps1
├── register_mcp.py         # 合并写入 mcp.json（保留其他服务器，先备份）
├── quant_config.example.json
├── tests/
│   ├── test_basic.py       # 契约、术语、配置合并、协议冒烟（不依赖工作站软件）
│   └── test_safety.py      # 确认令牌、严格布尔、密码脱敏、状态时效性安全回归
├── README.md
├── LICENSE
├── .gitignore / .gitattributes
└── .github/workflows/ci.yml
```

## 开发与测试

```bash
python -m unittest discover -s tests -v      # 25 个单元测试，覆盖契约、术语、配置合并、协议冒烟，以及确认令牌、严格布尔、密码脱敏、状态时效性等安全回归
python scripts/quant_env.py                  # 工作站环境自检（JSON 输出）
python scripts/quant_env.py --list-templates
```

CI 在 Python 3.9 / 3.12 / 3.13 上执行字节码编译检查与单元测试。

## 常见问题

**`quant_health` 报未找到环境？**
确认本机已安装工作站软件，或手工创建 `quant_config.json` / 设置 `QUANT_BIN`、`QUANT_ROOT` 后重试。

**为什么 `quant_health` 返回 `acquisition.available: false`？**
本工具只面向数据处理侧；未安装采集组件的机器上该字段为 `false`，不影响分析与报告工具，但无法驱动仪器采集。

**批处理状态为 `missing_status`？**
自动化脚本未写出状态 XML 即视为失败，可查看 `quant_batch_status` 返回的 `ErrorMessage` 或原始输出尾部。

**`mcp.json` 改坏了怎么办？**
同目录的 `mcp.json.bak` 是写入前的备份，覆盖恢复即可。

**会修改我的原始数据吗？**
只读工具不会；写工具作用于指定目录下的批处理、报告目录或你指定的 CSV 输出路径。建议先在测试目录验证。

## 版本历史

### v1.00（2026-12-27）

首个公开发布版本，聚焦写操作安全与可复现性：

- 写操作新增与工具名、参数摘要绑定的 HMAC 确认令牌（默认 15 分钟有效，服务重启后失效），`confirm=true` 不能绕过预检；预检后参数变化会被拒绝
- 布尔参数严格校验：`confirm`、`overwrite`、`insert_blanks`、`delete_existing`、`recursive` 只接受 JSON 布尔值
- 密码脱敏覆盖命令行预览、异常消息、超时信息与进程输出；调用 QuantConsole 的子进程使用 `stdin=DEVNULL`
- 执行后校验 `AutomationStatus` XML 是否在本次运行中被重写，残留的旧 `Success` 返回 `STATUS_STALE`
- 修复 Python 3.9 下 `Path.write_text(newline=...)` 的兼容问题
- 新增 `tests/test_safety.py`，单元测试共 25 个；已在 Python 3.9.13 与 3.12.14 本地实测通过
- 文档整理：补充版本标识、目录、安全说明与项目结构

## 免责声明与商标说明

- 本项目是**独立开发的第三方开源工具**，与 Agilent Technologies, Inc. 及其关联公司**没有任何关联、合作、赞助或背书关系**。
- 本项目**不包含、不分发、不修改**任何厂商的软件、脚本、文档、方法文件或数据。运行时调用的是使用者本机已合法安装并获授权的软件命令行接口；使用本工具前请确保你拥有相应软件的合法授权。
- 文中出现的公司名称、产品名称与商标（包括但不限于 Agilent、MassHunter、ChemStation、OpenLab 等）仅用于指明兼容对象或如实描述事实，归其各自权利人所有；该等使用属指示性使用，不构成商标许可或任何主张。**MIT 许可证仅授予版权层面的权利，不授予任何商标权。** 代码中的厂商名称仅用于自动探测常见安装路径与进程名，不构成任何主张。
- 本项目按「现状」提供，不附带任何明示或默示担保。因使用本工具产生的数据结果、合规责任与任何损失，由使用者自行承担。
- 如权利人认为本项目内容存在不妥，请通过 Issue 联系，我们会及时处理。

## License

[MIT](./LICENSE) © 2026 qiumaimai
