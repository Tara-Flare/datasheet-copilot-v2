# Datasheet Copilot V2.0.0

[English](README.md) | [中文](README.zh-CN.md)

Datasheet Copilot V2.0.0 是一个基于 CLI 的 LDO Datasheet 提取系统。它把领域
Skill、带证据的工具调用、Document/Parameter 双层 Graph、统一 Validator、记录级
Quality Gate、SQLite 持久化、Checkpoint 恢复、HITL 人工复核以及 CSV/JSON 导出
组合在一起。

本仓库是 **Datasheet Copilot V2.0.0 正式发布版本**。发布内容已冻结、打 Tag 并
推送；项目定位为个人求职展示项目。

> 本文是 `README.md` 的中文版本。代码、命令、版本和评测数据与英文版一致；若中英文
> 表述有差异，以英文版为准。

## 发布快照

| 项目 | 内容 |
|---|---|
| 版本 | `2.0.0`（`pyproject.toml`） |
| 发布状态 | 已发布（Released） |
| Git Tag | `v2.0.0`（annotated） |
| 许可证 | 未声明开源许可证（个人求职展示项目） |
| Python | 3.11+（已在 3.11.17 验证） |
| 参数范围 | 六个 LDO 参数，一次处理一份 PDF |
| 冻结开发 Gold | 4 份文档，62 条记录 |
| Gold manifest SHA256 | `db49241e6aea77daaac20004ff765c45dcaa65729729eb4039f3d89afcaab6d5` |
| 验收运行 | `g7-accept-sixparam-20261206T125349Z` |
| Validated / Committed | 60 条记录 |
| 自动完成率 | 60/71 候选 = 84.5% |
| HITL 暂停记录 | 0 |
| 拦截的 invalid 记录 | 11 |
| Validated Strict Micro F1 | 67.21% |
| Validated Content Micro F1 | 98.36% |
| V2 + P0 测试 | 收集 378 项；376 passed / 2 skipped |
| 无私有 fixture 测试 | 262 passed / 116 deselected |

标题中的 F1 是**冻结 G7 开发 Gold、G7 Evaluator 下 Validated/Committed 阶段的
Micro F1**。这是开发回归结果，不是独立泛化结论。阶段和聚合定义见
[评测方法](#评测方法)。

## 已实现内容

- V2 CLI：`run`、`status`、`resume`、`review`。
- PDF 解析：PyMuPDF 文本、Docling 表格、章节/表格/脚注索引、逻辑行和
  Evidence ID。
- 六参数范围的 LDO 领域 Skill。
- 原生 Tool Calling Agent，使用真实 Evidence ID，并记录工具/预算轨迹。
- Document Graph：规划、任务分发、结果收集、复核、Gate、提交和导出。
- Parameter Graph：单参数提取、确定性条件装配、校验、有界 Repair 和 Verdict。
- 统一的 V2 Validator：身份、value type、数值、单位、条件、证据、行状态、
  脚注绑定和多值绑定。
- 记录级 Quality Gate；无效记录被隔离，绝不写入正式业务库。
- SQLite 业务库、运行注册表、预算账本和 LangGraph Checkpoint。
- 跨进程 `status` / `resume`，以及幂等复核/恢复。
- 从已提交记录生成 CSV/JSON 导出。
- 分阶段评测：Strict/Content 指标和 coverage 保护。
- 离线回归测试，以及依赖私有 fixture 的真实链路测试。

本仓库不包含 V1 Pipeline。

## 架构

```mermaid
flowchart TB
    CLI[CLI<br/>run / status / resume / review] --> SVC[Run Service]
    SVC --> BUDGET[Budget Manager<br/>model / tool / token / time / retry]
    SVC --> CP[(LangGraph Checkpointer<br/>SQLite)]
    SVC --> DG[Document Graph]

    DG --> INGEST[PDF Ingest<br/>PyMuPDF + Docling]
    INGEST --> IDX[(Document Index<br/>sections / tables / rows)]
    INGEST --> EVID[(Evidence Store<br/>Evidence IDs / footnotes / hashes)]
    DG --> PLAN[Dispatch Six Parameter Tasks]

    PLAN --> PG[Parameter Graph]
    PG --> AGENT[Datasheet Extraction Agent<br/>native tool calling]
    AGENT --> TOOLS[Read-only Tool Registry<br/>search / read table / read footnotes]
    TOOLS --> IDX
    TOOLS --> EVID

    PG --> ASSEMBLE[Deterministic Condition Assembly<br/>table + row + full-temp + footnotes]
    ASSEMBLE --> VAL[Unified V2 Validator]
    VAL --> REPAIR[Bounded Repair]
    REPAIR --> VAL
    REPAIR --> TOOLS
    VAL --> PG

    PG -->|ParameterVerdict| DG
    DG --> GATE[Record-level Quality Gate]
    GATE -->|commit eligible| REPO[(SQLite Business Repository)]
    GATE -->|review required| HITL[HITL Review Batch]
    HITL --> SVC
    REPO --> EXP[CSV / JSON Export]
    DG --> STATUS[Run Status / Verdicts]
    VAL --> OBS[Evaluation / Field Diagnostics]
```

### 执行流程

1. `run` 创建运行、初始化预算并打开 SQLite Checkpointer。
2. PDF 解析构建 `DocumentIndex` 和 `EvidenceStore`；章节、表格、脚注、逻辑行
   和内容哈希都可以通过 Evidence ID 定位。
3. Document Graph 分发六个独立的参数任务。
4. 每个 Parameter Graph 任务调用 Agent；Agent 可以使用只读工具。
5. 候选条件由被引用的行、表/章节默认条件、全温标记和适用脚注确定性装配。
6. 统一 Validator 检查证据、身份、数值、单位、条件、脚注绑定、行状态和多值
   绑定。
7. 有界 Repair 可以重新读取证据或重新装配条件，但不能绕过 Validator。
8. Document Graph 应用记录级 Quality Gate：有效记录进入提交；待复核记录进入
   HITL；无效记录被隔离。
9. 已提交记录导出为 JSON/CSV，并通过 `status` 展示。

### 职责边界

- Agent 只提出候选；不写数据库，也不批准记录。
- Parameter Graph 不写业务数据，也不直接调用 Gate。
- Quality Gate 是正式提交的唯一入口。
- HITL 复核不能绕过重新校验和 Gate。
- Checkpoint 是工作流恢复状态，不是业务数据库。
- 评测是只读旁路，不参与生产路由。

## 仓库结构

```text
datasheet-copilot-v2/
├── backend/
│   ├── app/
│   │   ├── agents/          Document Graph、Parameter Graph、Agent、Repair
│   │   ├── budget/          模型/工具/Token/时间/重试预算
│   │   ├── checkpoint/      LangGraph SQLite 序列化辅助
│   │   ├── cli/             run/status/resume/review 命令
│   │   ├── evaluation/      Gold、coverage、matcher、metrics、报告
│   │   ├── export/          CSV/JSON 导出服务
│   │   ├── parsers/         PDF/表格解析基础能力
│   │   ├── parsing/         DocumentIndex、EvidenceStore、逻辑行
│   │   ├── repository/      业务 SQLite 仓库和提交服务
│   │   ├── schemas/         Pydantic 契约和工作流状态
│   │   ├── services/        Run Service 编排
│   │   ├── skills/          LDO Skill（六参数 manifest 和 prompt）
│   │   ├── tools/           只读 Datasheet 工具和注册表
│   │   └── validation/      统一 Validator、规则、单位、Quality Gate
│   ├── scripts/             P0/G3–G7 评测和 Gold 构建脚本
│   └── tests/
│       ├── v2/              V2 单元/集成/回归测试
│       └── p0/              P0 Checkpoint/工具/HITL/状态测试
├── docs/
│   ├── DATA_LAYOUT.md
│   └── v2/
│       ├── PRD.md、SCOPE.md、ARCHITECTURE.md、ROADMAP.md
│       ├── p0/              P0 技术验证报告
│       └── evaluation/      G1–G8 报告、Gold 摘要、发布报告
├── data/                    私有 fixture/PDF/缓存（git-ignored）
├── docling-models/          外部模型权重（git-ignored）
├── docling-models.sha256    模型文件来源/哈希清单
├── FIXTURE_MANIFEST.json    私有 fixture 哈希
├── MIGRATION_MANIFEST.json  V1→V2 迁移记录
├── pyproject.toml           包元数据和固定依赖
├── uv.lock                  可复现依赖锁
├── README.md                英文 README
└── README.zh-CN.md          中文 README
```

## 环境要求

- Python 3.11+
- `uv`（推荐）或标准 `venv` + pip
- PDF 解析所需的 Docling 模型文件
- 只有真实提取时才需要 OpenAI 兼容模型端点

固定运行时依赖声明在 `pyproject.toml`，并锁定在 `uv.lock`（Docling 2.151.1、
LangGraph 1.2.24、OpenAI 3.57.0、Pydantic 2.14.4、PyMuPDF 2.1、
pandas 3.1.1、python-dotenv 1.2.4）。

## 安装

推荐：

```bash
uv sync --extra dev
source .venv/bin/activate
```

或者：

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
```

Docling 模型权重外置，不提交到仓库：

```bash
export DOCLING_ARTIFACTS_PATH=/path/to/docling-models
export CUDA_VISIBLE_DEVICES=""
```

`docling-models.sha256` 记录模型文件的预期哈希。也可以使用 Docling 默认缓存，
不一定需要显式目录。

## 配置

本地使用时复制 `.env.example` 为 `.env`。`.env` 已被 git 忽略。

| 变量 | 是否必需 | 用途 |
|---|---|---|
| `LLM_API_KEY` | 仅真实模式 | OpenAI 兼容 API Key |
| `LLM_BASE_URL` | 仅真实模式 | OpenAI 兼容端点 |
| `LLM_MODEL` | 仅真实模式 | 模型标识 |
| `DOCLING_ARTIFACTS_PATH` | 可选 | 外部 Docling 模型目录 |
| `CUDA_VISIBLE_DEVICES` | 可选 | 设为空以仅使用 CPU 解析 |
| `V2_FIXTURE_ROOT` | 可选 | 外部私有 fixture 根目录 |
| `V2_DOCLING_CACHE_PATH` | 可选 | 显式 Docling 缓存文件 |

真实模型调用必须同时具备凭据和 `--confirm-live`。CLI 不会打印 API Key，也不会
把 API Key 写入运行注册表。

## 快速开始：离线 Fake Client

```bash
PYTHONPATH=backend python -m app.cli run \
  --pdf /path/to/TPS7A02.pdf \
  --parameter dropout_voltage \
  --fake-client \
  --fake-client-script /path/to/fake-responses.json \
  --state-dir /tmp/v2-state \
  --cache-dir /tmp/v2-cache \
  --run-id demo-run \
  --json
```

Fake Client 脚本是一个 JSON 列表，包含模型响应、工具调用和最终的 Candidate
payload。Fake 模式不会调用真实 Provider。

## 六参数提取

冻结的 V2.0.0 范围严格包含六个参数：

| 参数 | 含义 | 典型来源 | 主要边界 |
|---|---|---|---|
| `input_voltage` | 工作输入电压范围 | Recommended Operating Conditions / Electrical Characteristics | 排除 Absolute Maximum 和 UVLO 阈值 |
| `output_voltage` | 稳压输出电压 | Electrical Characteristics / Recommended Operating Conditions | 排除输出电压精度 |
| `output_current` | 额定/最大连续输出电流 | Electrical Characteristics / Recommended Operating Conditions | 排除限流、折返和短路电流 |
| `quiescent_current` | 空载、使能状态下的地电流 | Electrical Characteristics | 排除带载/压差状态下的地电流 |
| `dropout_voltage` | 失去稳压时的输入输出压差 | Electrical Characteristics | 测量定义不是测试条件 |
| `shutdown_current` | 关断状态下的电源/地电流 | Electrical Characteristics | 必须有明确 disabled 状态证据 |

### 真实提取命令

```bash
export LLM_API_KEY=...
export LLM_BASE_URL=...
export LLM_MODEL=...

PYTHONPATH=backend python -m app.cli run \
  --pdf /path/to/device.pdf \
  --parameters input_voltage,output_voltage,output_current,quiescent_current,dropout_voltage,shutdown_current \
  --confirm-live \
  --model "$LLM_MODEL" \
  --state-dir /tmp/v2-live-state \
  --cache-dir /tmp/v2-docling-cache \
  --export-dir /tmp/v2-live-state/exports \
  --export-format json --export-format csv \
  --run-id live-sixparam \
  --json
```

### 已接受示例（TLV702，G7 验收运行）

| 参数 | 已接受值 | 代表性条件来源 |
|---|---|---|
| `input_voltage` | 2 min，5.5 max | Recommended Operating Conditions 公共条件 |
| `output_voltage` | 1.2 min，4.8 max | Recommended Operating Conditions 公共条件 |
| `output_current` | 0 min，300 max | Recommended Operating Conditions 公共条件 |
| `quiescent_current` | 35 typ，55 max | Electrical Characteristics 表 + 行 |
| `dropout_voltage` | 260 typ，375 max | 行 + VEN/COUT/TJ + Note 1 |
| `shutdown_current` | 400 typ，1 typ，2 max | disabled 状态行 + 表/脚注条件 |

导出的记录不是裸数值，而是可追溯到证据的结构：

```json
{
  "record_id": "rec_...",
  "document_id": "doc_99b2370e84344870",
  "part_number": "TLV702",
  "parameter_name": "dropout_voltage",
  "raw_value": "375",
  "value_type": "max",
  "original_unit": "mV",
  "normalized_unit": "mv",
  "test_conditions": "VIN = 0.98 × VOUT(nom); IOUT = 300 mA; VEN = 0.9 V; COUT = 1 μF; TJ = –40°C to +125°C; VDO is measured for devices with VOUT(nom) ≥2.35 V",
  "variant_scope": "*",
  "evidence": [
    {"evidence_id": "ev-t8-r4", "kind": "table_row", "table_id": 8, "row_index": 4},
    {"evidence_id": "ev-fn-fn-p5-1", "kind": "footnote", "table_ids": [8]}
  ]
}
```

## 真实业务闭环演示

最终 G7 验收在四份开发文档上跑通了完整链路：

```bash
# 1. 运行并持久化候选/Verdict
PYTHONPATH=backend python -m app.cli run ...

# 2. 查看运行状态和复核批次
PYTHONPATH=backend python -m app.cli status --run-id ... --state-dir ... --json

# 3. 如有暂停任务则恢复
PYTHONPATH=backend python -m app.cli resume --run-id ... --state-dir ... --json

# 4. 如有需要则提交人工复核动作
PYTHONPATH=backend python -m app.cli review --run-id ... --state-dir ... \
  --submission-file review.json --json

# 5. 读取已提交的 JSON/CSV 导出
ls /tmp/v2-live-state/exports
```

TLV702 验收运行的 `status --json` 示例：

```json
{
  "status": "succeeded",
  "review_state": "none",
  "review_required": false,
  "review_batch": [],
  "commit": {
    "status": "committed",
    "committed_count": 13
  },
  "export": {
    "status": "exported",
    "record_count": 13
  }
}
```

最终验收结果：

| 文档 | 状态 | HITL | Candidates | Validated | Invalid | Committed/Exported |
|---|---|---:|---:|---:|---:|---:|
| TPS7A02 | `succeeded` | 0 | 25 | 25 | 0 | 25 |
| MCP1700 | `partially_succeeded` | 0 | 13 | 10 | 3 | 10 |
| SPX3819 | `partially_succeeded` | 0 | 20 | 12 | 8 | 12 |
| TLV702 | `succeeded` | 0 | 13 | 13 | 0 | 13 |
| **合计** |  | **0** | **71** | **60** | **11** | **60** |

无效记录被隔离，不会阻断同文档其他记录。没有任何记录被自动批准。本次验收没有
暂停的 HITL 任务，因此人工决定列表为空。

## 评测方法

### Gold 与 Evaluator

- Gold：冻结 G7 开发 Gold，62 条记录，四份文档。
- Gold schema：`ldo-gold/v1`；adapter：`eval-adapter/ldo-v1`。
- Evaluator：`backend/scripts/g7_evaluate_runs.py`，使用 `app/evaluation` 的
  matching、normalization、coverage 和 metrics。
- Evaluator 版本锚点：Evaluator 没有独立语义版本号；使用发布 commit SHA +
  Evaluator 脚本路径 + schema/adapter 版本作为锚点。G8 未修改 Evaluator。
- Gold manifest SHA256：
  `db49241e6aea77daaac20004ff765c45dcaa65729729eb4039f3d89afcaab6d5`。
- 仅 development split。这是回归集，不是当前代码的独立 hold-out。

### 阶段

- **Candidate**：Agent 返回、尚未经过 Validator/Gate 的全部候选。
- **Validated**：Validator 状态为 `validated` 的候选。
- **Committed**：通过 Quality Gate、写入 SQLite 并导出的记录。

### Strict 与 Content

- **Strict**：文档/身份、evaluation group、value type、数值、完整条件集合和
  primary evidence 全部匹配。
- **Content**：文档/身份、value type、数值和单位匹配；**不要求 conditions 或
  evidence**，因此衡量的是数值正确性，而不是来源条件保真度。
- 两者都使用最大二分匹配，因此重复和额外预测会计入 FP/FN，而不是被忽略。

### Micro 与 Macro

- **Micro**：把四份文档、全部参数的 TP/FP/FN 汇总后计算 precision、recall 和
  F1。
- **Macro**：先按参数分别计算 F1，再对参数做无权重平均；不是按文档平均。
- 下文的 `Strict F1 67.21%` 和 `Content F1 98.36%` 是
  **Validated/Committed Micro** 结果。

### Before / After

| 行 | 含义 |
|---|---|
| Before | 历史预测在冻结 G7 Gold 和 G7 Evaluator 下的 candidate 阶段复评，不是本轮运行 |
| After (Candidate) | 本轮真实运行的 Candidate 阶段 |
| After (Validated) | 本轮真实运行的 Validated 阶段 |
| After (Committed) | 本轮真实运行的 Committed/exported 阶段 |

| 指标 | Before（历史 candidate） | After Candidate | After Validated | After Committed |
|---|---:|---:|---:|---:|
| Strict Micro F1 | 0.3846 | 0.6260 | **0.6721** | **0.6721** |
| Content Micro F1 | 0.9023 | 0.9160 | **0.9836** | **0.9836** |
| Strict Macro F1 | — | 0.8611 | 0.8611 | 0.8611 |
| HITL 记录 | 40 | — | **0** | **0** |
| 已提交文档 | 0/4 | — | — | **4/4** |

### 各文档结果（Validated）

| 文档 | Strict F1 | Content F1 | Strict TP/FP/FN | 说明 |
|---|---:|---:|---:|---|
| TPS7A02 | 0.2400 | 1.0000 | 6/19/19 | Strict 条件集合差异；数值/单位/证据正确 |
| MCP1700 | 1.0000 | 1.0000 | 10/0/0 | Strict 完全匹配 |
| SPX3819 | 1.0000 | 1.0000 | 12/0/0 | Strict 完全匹配 |
| TLV702 | 0.9286 | 0.9286 | 13/0/2 | 缺失两条 Electrical Characteristics 输入电压记录 |
| **Micro** | **0.6721** | **0.9836** | **41/19/21** |  |

### 成本与耗时（PDF 热缓存）

| 文档 | 模型请求 | 工具调用 | Tokens | 端到端耗时 |
|---|---:|---:|---:|---:|
| TPS7A02 | 21 | 21 | 92,696 | 14.029 s |
| MCP1700 | 20 | 21 | 87,780 | 11.159 s |
| SPX3819 | 27 | 35 | 141,644 | 13.762 s |
| TLV702 | 21 | 20 | 81,679 | 11.279 s |
| **合计** | **89** | **97** | **403,799** | **50.229 s** |

四份文档均为 `pdf_ingest.cache_status = hit`、`parse_elapsed_ms = 0`。这些是热缓存
开发回归耗时，不是冷解析耗时或生产延迟保证。

## 已知局限

- **TPS7A02 Strict 条件差异**：装配包含 TPS 6.5 节 `Specified at ...` 表级公共
  条件，而冻结 Gold 对这些行只记录 row 条件。数值、单位、类型、身份和证据都
  正确；Content F1 为 1.0。未修改 Gold。
- **TLV702 两条漏提**：Electrical Characteristics 中第二组输入电压行
  （`2 V / 5.5 V`）没有召回；Recommended Operating Conditions 的对应记录已
  提取。
- **SPX3819 预算耗尽**：一个 Output Voltage 任务耗尽工具预算；该失败被如实记录，
  没有转换为通过。
- **非数值与状态无效候选**：MCP1700 的百分比精度值和 SPX3819 的
  disabled/enabled 状态不匹配候选被隔离为 invalid，不计入 Validated/Committed。
- **评测范围**：四份文档是 G7 development set。G7/G8 的修改是在这个集合上
  开发和验证的，因此结果不能表述为独立泛化精度。早期 G5 hold-out 结果仍是
  泛化诊断，且指标不同、更低。
- **未做生产审计**：没有对已提交记录做独立人工审计，因此
  `error_ingestion_rate` 保持 `not_measured`。
- **许可证**：本仓库当前不包含 `LICENSE` 文件，也未声明开源许可证。公开发布
  条款需要在对外分发前确认。

## 测试

```bash
# 完整 V2 + P0 测试（requires_data 测试需要私有 fixture）
PYTHONPATH=backend python -m pytest -q

# 不依赖私有 fixture 的自包含测试
PYTHONPATH=backend python -m pytest -q -m "not requires_data"
```

已验证的收集范围和结果：

| 范围 | 收集数 | 结果 |
|---|---:|---|
| V2 | 331 | 329 passed / 2 skipped |
| P0 | 47 | 47 passed |
| **V2 + P0** | **378** | **376 passed / 2 skipped** |
| 无私有 fixture | 262 selected / 378 | 262 passed / 116 deselected |

历史 G7 验收摘要记录的是 377 项 V2+P0 测试；加入最终的合法零值回归测试后，
当前收集数为 378：V2 从 330 增至 331，P0 仍为 47。

私有 fixture 的说明见 `FIXTURE_MANIFEST.json`，这些文件不提交到仓库。可以用
`V2_FIXTURE_ROOT` 指向外部 fixture 根目录。

## 安全与数据策略

- `.env` 被 git 忽略；仓库只跟踪 `.env.example`。
- 不提交 API Key、Bearer Token 或 Provider 凭据。
- 私有 PDF、Docling 缓存、SQLite 数据库、导出文件和模型权重都被 git 忽略。
- `.env.example` 只包含空占位符。
- 历史评测文档中的本机绝对路径属于环境信息，不是运行时依赖。
- 没有 `--confirm-live` 和显式凭据时，不会发起真实模型调用。

## 产物与文档

关键文档：

- `docs/v2/evaluation/G8_RELEASE_REPORT.md` — 最终发布报告。
- `docs/v2/evaluation/G8_TEST_RESULTS.md` — 最终 V2/P0 和无私有 fixture 测试结果。
- `docs/v2/evaluation/G7_IMPLEMENTATION_REPORT.md` — G7 业务闭环修复和四文档
  最终回归。
- `docs/v2/evaluation/G7_BUSINESS_LOOP_ACCEPTANCE.json` — 机器可读验收结果。
- `docs/v2/evaluation/LIVE_LLM_EVALUATION.md` — E0–E6 真实链路评测历史。
- `docs/v2/ARCHITECTURE.md` — 设计期架构契约。
- `docs/DATA_LAYOUT.md` — fixture 与数据策略。
- `FIXTURE_MANIFEST.json` — 私有 fixture 哈希。

外部验收产物（未提交）：

```text
/data/data1/sys/jupyter-lab/v2-live-runs/g7-accept-sixparam-20261206T125349Z/
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g7_business_loop_acceptance.zip
```

发布状态：**已发布 `v2.0.0`；未声明开源许可证。**
