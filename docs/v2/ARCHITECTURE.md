# Datasheet Copilot V2.0 — Agent 架构设计

**版本：** v0.2\
**状态：** 架构设计评审稿，尚未冻结\
**阶段：** Phase 0.5 — 正式 Agent 架构设计\
**上游依据：** `docs/v2/PRD.md` v0.5、`docs/v2/SCOPE.md` v0.2、`docs/v2/PHASE_0.2_DESIGN_DECISIONS.md`、`docs/PHASE_0.1_ARCHITECTURE_AUDIT.md`

> 本文件只定义架构、接口边界、状态和数据契约，不包含 Graph、Skill、Tool、数据库的实现代码。
>
> 本文件不修改 PRD、SCOPE、Phase 0.1/0.2 报告、业务源码、测试、依赖或冻结 Gold。

---

## 目录

1. [文档控制与设计范围](#1-文档控制与设计范围)
2. [总体架构](#2-总体架构)
3. [LangGraph 工作流设计](#3-langgraph-工作流设计)
4. [原生 Tool Calling 架构](#4-原生-tool-calling-架构)
5. [Domain Skill 设计](#5-domain-skill-设计)
6. [数据契约与状态模型](#6-数据契约与状态模型)
7. [统一 Validator 与 Repair](#7-统一-validator-与-repair)
8. [HITL、Quality Gate 与部分入库](#8-hitlquality-gate-与部分入库)
9. [SQLite、Checkpoint 与幂等](#9-sqlitecheckpoint-与幂等)
10. [评估与可观测性](#10-评估与可观测性)
11. [V1 模块复用分析](#11-v1-模块复用分析)
12. [工程目录设计](#12-工程目录设计)
13. [风险、决策与验收追踪](#13-风险决策与验收追踪)
14. [附录](#14-附录)

---

## 1. 文档控制与设计范围

### 1.1 修订记录

| 版本 | 状态 | 说明 |
|---|---|---|
| v0.1 | 架构设计评审稿 | 建立双 Graph、Tool Calling、Skill、数据契约、V1 复用等初版架构 |
| v0.2 | 架构设计评审稿 | 统一 V2 Validator/evaluate 设计；修正 HITL 重校验与防循环；支持记录级部分入库；拆分多记录状态；明确子图 Checkpoint/Reducer 待验证；统一状态语义与 Quality Gate 边界 |

### 1.2 设计目标

把 V1.0 的“固定解析/提取流水线”升级为：

```text
LDO Domain Skill
+ Document Graph
+ Parameter Graph
+ 原生 Tool Calling
+ 参数级多记录提取
+ 一个统一 V2 Validator / evaluate 节点
+ 受控 Repair
+ 文档级 HITL
+ 记录级 Quality Gate
+ 幂等持久化
+ 统一 Gold 评估与运行追踪
```

首期范围遵守 SCOPE v0.2：

- LDO；
- 单份有文本层 PDF；
- 六个暂定参数；
- SQLite 方向持久化；
- CSV/JSON 导出；
- 统一 LDO Gold Dataset 的已标注范围评估。

### 1.3 实现状态边界

**必须区分“现有 V1 实现”和“未来 V2 设计”。**

| 组件 | 当前状态 | 说明 |
|---|---|---|
| V1 PDFParser / TableParser / RawStructure | 已实现 | `backend/app/parsers/` |
| V1 StructureRecovery | 已实现 | 确定性几何恢复，可选复用 |
| V1 LogicalTableAdapter / input_mode / logical_source | 已实现 | 现有 Logical 输入链 |
| V1 DeepSeekExtractor | 已实现 | JSON 模式，无原生 tools |
| V1 Evidence / ParameterValidator / Units | 已实现 | Flat 证据与规则校验 |
| V1 RecoveredEvidenceValidator / Integration | 已实现 | Logical/Recovered 校验 |
| V1 LangGraph / Pipeline / API | 已实现 | 固定流水线，非 V2 双图 |
| 统一 V2 Validator | **未实现** | 本文设计目标 |
| V2 `evaluate` Graph 节点 | **未实现** | 未来由正常提取、Repair、复核共同调用 |
| V2 Document Graph | **未实现** | 本文设计目标 |
| V2 Parameter Graph | **未实现** | 本文设计目标 |
| V2 原生 Tool Calling 链 | **未实现** | 端点能力也未验证 |
| V2 Quality Gate | **未实现** | 本文设计目标 |
| V2 SQLite Repository / Checkpointer | **未实现** | 方案待 Phase 1 技术验证 |
| V2 HITL 服务 | **未实现** | 本文设计目标 |

V1 `ParameterValidator`、`EvidenceValidator`、`RecoveredEvidenceValidator` 只是未来统一 V2 Validator 的**候选复用来源**，不是已实现的 V2 Validator。

### 1.4 设计假设

1. 六参数保留：`input_voltage`、`output_voltage`、`output_current`、`quiescent_current`、`dropout_voltage`、`shutdown_current`。
2. 六参数语义仍按 SCOPE D-01～D-04 评审，不在本文件中冻结。
3. 采用 Document Graph + Parameter Graph 双层结构。
4. 采用模型原生 Tool Calling；实际能力需先 probe，未验证前不宣称通过。
5. HITL 采用 SCOPE v0.2 推荐方案：文档级集中复核 + 记录级独立 Quality Gate + 合格记录部分入库；D-07 仍待最终确认。
6. 统一 LDO Gold Dataset 只读使用现有冻结 Gold；缺失参数后续补标。
7. SQLite Checkpointer 依赖与实现待技术核验；自定义 JSON 快照不等价于 LangGraph Checkpointer。
8. 大证据放 artifact/evidence store，Checkpoint 只存状态与引用。
9. 未来只实现一套 V2 校验规则，不建立第二套 Revalidator 或第二套业务规则。

### 1.5 PRD 与 SCOPE 差异记录

| ID | 差异/待对齐点 | PRD v0.5 | SCOPE v0.2 | 架构处理 |
|---|---|---|---|---|
| X-01 | 人工提交策略 | PRD §13.1 将“统一提交 vs 部分提交”列为待确认 | SCOPE D-07 推荐记录级门禁 + 部分入库 | 架构按 SCOPE 推荐设计，D-07 未冻结 |
| X-02 | 未标注范围指标 | PRD 只要求阈值后续确定 | SCOPE 明确 `not_evaluable`、不把未标注预测计 FP | 架构采用 SCOPE；质量/运行指标分离 |
| X-03 | Features 证据 | PRD 允许“行或文本引用” | SCOPE 允许明确 Features 规格声明 | V2 Evidence 允许 text-only，不强制 row_index |
| X-04 | approve 语义 | PRD 已明确 approve ≠ validated | SCOPE 进一步要求记录级门禁 | 无冲突；架构统一 |
| X-05 | 目标 JD | PRD 使用七条映射摘要 | 已提供真实七项职责 | 架构按真实 JD；PRD 后续对齐 |
| X-06 | Gold 数据集 | 统一 Gold 概念 | 单一 LDO Gold Dataset | 架构采用单一数据集 |

### 1.6 不做什么

- 不把固定 Python 函数链称为 Tool Calling。
- 不把 V2 设计组件描述为已经实现。
- 不让 Parameter Graph 直接写数据库。
- 不让 Parameter Graph 独立执行 HITL interrupt。
- 不让 LLM 决定质量门禁或入库。
- 不建立第二套 Validator 或 Revalidator。
- 不把 Checkpoint 当业务数据库。
- 不把 Evaluation 结果写回生产参数表。
- 不在本阶段补标 Gold 或修改冻结资产。

---

## 2. 总体架构

### 2.1 总体架构图

```mermaid
flowchart TB
    UI[API / CLI] --> APP[Run Service]
    APP --> DG[Document Graph]
    DG --> PARSE[Document Parsing]
    PARSE --> IDX[(Document Index / Evidence Store)]
    DG --> PLAN[Agent Planner]
    DG --> PG[Parameter Graph]
    PG --> TOOL[Tool Registry / Executor]
    TOOL --> IDX
    PG --> EXT[Structured Extractor]
    PG --> VAL[Unified V2 Validator]
    VAL --> PG
    PG --ParameterVerdict--> DG
    DG --> QG[Quality Gate]
    QG --> REPO[(SQLite Repository)]
    DG --> HITL[Human-in-the-loop]
    DG --> CP[(Checkpointer)]
    APP --> OBS[Evaluation / Observability]
    SKILL[LDO Domain Skill] --> DG
    SKILL --> PG
    SKILL --> VAL
    EXT --> LLM[LLM Provider / Native Tools]
    TOOL --> LLM
    REPO --> EXP[CSV / JSON Export]
```

> 图中 `Unified V2 Validator`、`Quality Gate`、`Document Graph`、`Parameter Graph` 等均为设计目标，当前未实现。

### 2.2 层次职责与调用方向

| 层次 | 职责 | 调用方向 | 不承担 |
|---|---|---|---|
| API / CLI | 上传、查询、复核、导出、运行状态 | 调用 Run Service | 不直接解析、不直接校验 |
| Run Service | 创建 run、预算、调用 Document Graph、汇总结果 | 调用 Graph/Repository | 不实现参数规则 |
| Document Parsing | PyMuPDF 文本 + Docling 表格 + raw_structure | 被 Document Graph 调用 | 不做参数提取 |
| Document Index / Evidence Store | 章节、表格、文本、脚注、cell/bbox、内容哈希 | 被 Tool 读取 | 不做业务判断 |
| LDO Domain Skill | 六参数定义、别名、单位、条件、合法来源、工具白名单、Prompt、校验规范 | 被 Graph/Validator/Tool 读取 | 不执行工具、不写数据库 |
| Agent Planner | 根据 Skill + 文档索引生成 ExtractionPlan | 被 Document Graph 调用 | 不做参数级证据检索 |
| Parameter Graph | 单任务证据检索、提取、校验、Repair、Verdict | 被 Document Graph 分发 | 不写数据库、不直接 interrupt |
| Tool Registry / Executor | 工具定义、schema 校验、白名单、执行、trace | 被 Parameter Graph 调用 | 不绕过预算、不允许任意代码 |
| Structured Extractor | 基于证据生成候选 | 被 Parameter Graph 调用 | 不生成最终来源 |
| Unified V2 Validator | 身份/数值/单位/条件/来源校验 | 被 evaluate 节点调用 | 不决定正式入库 |
| Quality Gate | 记录级最终入库门禁 | Document Graph 提交路径调用 | 不调用 LLM、不被 Parameter Graph 直接调用 |
| Repair Controller | 失败参数局部补查/重提取 | Parameter Graph 内部 | 不做文档级 Replan |
| HITL | 文档级集中复核 | Document Graph | 不绕过 Quality Gate |
| Persistence / Repository | 业务数据、运行数据、审计 | 仅 Document Graph / Run Service 写 | 不被 Parameter Graph 直接写 |
| Checkpoint | Graph 状态恢复 | Run Service / Graph | 不存正式业务记录 |
| Evaluation / Observability | Gold 评估、Trace、Run Report、成本 | 旁路读取 | 不改变生产结果 |

### 2.3 关键依赖规则

1. Domain Skill 不依赖数据库、不依赖具体 LLM。
2. Tool 只读，不能写数据库、导出、修改 Gold。
3. Parameter Graph 不直接调用 Repository，不直接 `interrupt`。
4. Parameter Graph 只调用统一 Validator；不能调用 Quality Gate。
5. 只有 Document Graph 的 `commit` 路径可以调用 Quality Gate 并写正式参数。
6. Quality Gate 是唯一正式入库入口；LLM、Parameter Graph、HITL 都不能绕过。
7. Checkpoint 和业务数据库分离。
8. Evaluation 不参与生产路由。
9. V1 兼容层只通过 Adapter 调用，不让 V2 反向依赖 V1 内部状态。
10. 人工 approve 不直接产生正式记录；必须重新走统一 evaluate 和 Quality Gate。

---

## 3. LangGraph 工作流设计

### 3.1 双 Graph vs 单 Graph 取舍

| 维度 | 单 Graph | 双 Graph（Document + Parameter） |
|---|---|---|
| 状态隔离 | 文档与参数状态混在一起 | 参数状态独立，边界清晰 |
| 并行 | 需要在一个大图里手工管理 Send | 参数任务天然 fan-out |
| 重试 | 容易触发整图重跑 | 只重跑参数子图 |
| Checkpoint | 单一大状态，恢复粒度粗 | 文档级 + 任务级设计 |
| HITL | 容易与参数逻辑耦合 | HITL 固定在 Document Graph |
| 测试 | 大图测试成本高 | Parameter Graph 可独立测试 |
| 复杂度 | 初期简单，后期膨胀 | 初期复杂，边界更稳 |
| 复用 | 难以复用参数流程 | Parameter Graph 可被不同文档复用 |
| 推荐 | 仅适合一次性原型 | **推荐用于 V2.0** |

**架构决策 A-01：采用双 Graph。**

理由：

- 参数是 V2 的一等业务对象，必须支持单任务重跑、并行、预算和独立 Verdict。
- HITL、入库、导出是文档级职责，不能放进 Parameter Graph。
- Checkpoint 需要区分文档阶段和参数任务阶段。

不推荐的替代方案：

- 单 Graph + 参数循环：实现快，但状态膨胀、并发和恢复难以维护。
- 多 Agent 自由对话：不可审计，不适合强证据业务。

### 3.2 Document Graph

#### 3.2.1 节点

| 节点 | 职责 | 输入 | 输出 |
|---|---|---|---|
| `initialize` | 创建 run、加载 Skill、校验配置、初始化预算 | document、skill_id、config | RunState、run_id |
| `ingest` | 解析 PDF、建立 DocumentIndex、写入 evidence artifact | document_path | DocumentContext、DocumentIndexRef |
| `plan` | Planner 生成 ExtractionPlan | index、Skill、目标参数 | ExtractionPlan |
| `replan` | 文档级重规划，最多 1 次 | 失败原因、剩余预算 | 新 plan |
| `dispatch` | 任务化并 `Send` 参数子图 | plan、budget、mode | ParameterTask 批次 |
| `collect` | 合并 ParameterVerdict，按 task_id reducer | verdicts | DocumentState.verdicts |
| `gate` | 记录级分类 + 生成 GateOutcome；不写库 | verdicts、Skill | commit_eligible / review_required / hard_fail |
| `review` | 文档级 HITL；由新的用户 ReviewSubmission 触发 | review submission | ReviewDecision[] |
| `commit` | 调用 Quality Gate、提交合格记录、部分入库 | commit_eligible records | committed/rejected |
| `await_review` | Checkpoint 暂停点，等待新的用户动作 | run state | awaiting_review |
| `export` | CSV/JSON 快照 | committed + audit | export artifact |
| `finalize` | 终态、审计、资源释放 | state | RunStatus / CommitState |

#### 3.2.2 边

```text
START -> initialize -> ingest -> plan

plan --(valid plan)--> dispatch
plan --(replan needed && replan_rounds < 1)--> replan -> plan
plan --(blocked)--> finalize

dispatch --(Send parameter tasks)--> Parameter Graph
Parameter Graph --(ParameterVerdict)--> collect
collect -> gate

gate --(has commit_eligible)--> commit
gate --(no commit_eligible && review_required)--> await_review
gate --(no commit_eligible && no review_required)--> finalize
gate --(hard failure)--> finalize

commit --(review_required)--> await_review
commit --(no review_required)--> export -> finalize -> END

await_review --(new user ReviewSubmission)--> review
review --(approve/correct decisions)--> dispatch(mode=revalidate)
review --(all reject)--> gate
dispatch(mode=revalidate) -> collect -> gate
```

关键点：

- `gate` 不再使用“all resolved vs unresolved”的二元阻塞。
- 先分类，再提交 `commit_eligible` 记录；待复核记录进入 `await_review`。
- `await_review` 不是自动循环点；必须有新的用户 ReviewSubmission 才进入 `review`。
- `commit` 可以多次执行（初次提交、复核后追加提交），由幂等键保证不重复。
- `review` 不再直接 `gate` 通过 approve；approve/correct 必须走 Parameter Graph 的 `evaluate`。

#### 3.2.3 运行状态与提交状态

`awaiting_review` 和“已部分入库”可以同时成立，因此不在单一枚举中强行合并：

| 字段 | 值 |
|---|---|
| `RunStatus` | created / running / awaiting_review / completed / failed / cancelled |
| `CommitState` | none / partial / full |
| `ReviewState` | none / awaiting_action / in_progress / revalidating / settled |
| `pending_review_count` | 待复核记录数 |
| `committed_count` | 已提交记录数 |
| `rejected_count` | 已拒绝记录数 |
| `failed_count` | 失败记录/任务数 |

`partially_committed` 作为报告标签，表示 `CommitState=partial`；它不是与 `awaiting_review` 互斥的单一运行状态。

### 3.3 Parameter Graph

#### 3.3.1 节点

| 节点 | 职责 | 输入 | 输出 |
|---|---|---|---|
| `load_context` | 加载 ParameterTask、Skill、候选版本、预算 | task、skill、mode | ParameterState |
| `retrieve` | 原生 Tool Calling 选择证据工具 | task、gaps、tools | EvidenceBundle、ToolCallRecords |
| `extract` | 基于证据生成候选 | EvidenceBundle、schema | ParameterCandidate[] |
| `evaluate` | **未来唯一 V2 校验节点** | candidates、evidence | ValidationResult[] |
| `repair` | 局部补查/更新候选，最多 2 轮 | failed candidates、RepairContext | 新候选或证据缺口 |
| `verdict` | 生成强类型 ParameterVerdict | evaluations、candidate history | ParameterVerdict |

#### 3.3.2 入口与边

```text
START -> load_context

load_context --(mode=extract)--> retrieve -> extract -> evaluate
load_context --(mode=revalidate)--> evaluate

evaluate --(all records validated)--> verdict -> END
evaluate --(correctable/invalid && repair_rounds < 2)--> repair -> evaluate
evaluate --(evidence gap && repair_rounds < 2)--> repair -> retrieve(mode=repair) -> extract -> evaluate
evaluate --(invalid && repair exhausted / not repairable)--> verdict(invalid) -> END
evaluate --(correctable && repair exhausted)--> verdict(pending_review) -> END
evaluate --(pending_review/not_found/not_disclosed/out_of_scope)--> verdict -> END
evaluate --(system failure)--> verdict(failed) -> END

repair --(candidate update only)--> evaluate
```

说明：

- `mode=extract|revalidate` 只用于 Graph 路由，**不代表存在两个 Validator**。
- `mode=revalidate` 跳过 `retrieve` / `extract`，保留人工 approve 的原候选，或使用人工 correct 生成的新候选。
- `evaluate` 是未来实现的同一个校验节点，供正常提取、自动 Repair、人工复核后重新校验共同调用。
- `repair` 不得覆盖已验证的其他记录；只处理失败的 candidate_id。
- 人工 correct 后的候选必须带 `candidate_version`，原候选保留为历史。

### 3.4 状态范围

| 状态 | 范围 | 主要内容 | 不包含 |
|---|---|---|---|
| `DocumentState` | 整个 run | run/document/skill/plan/tasks/verdicts/budget/review/status/counts/artifacts | 单任务大证据正文 |
| `ParameterState` | 单个任务/调用 | task/evidence refs/candidates/evaluation/repair context/budget/verdict | 数据库连接、事务、HITL |
| `ParameterTask` | 任务定义 | 参数身份、范围、型号、条件、值类型、预算 | 候选结果 |
| `ParameterVerdict` | 任务结果 | task_status、outcome、records[]、evaluations[]、reason codes、evidence refs | 完整 PDF |
| `ReviewCycle` | 复核周期 | generation、action_id、submission、decisions、revalidation | 生产路由 |
| `RunReport` | 运行汇总 | 状态、提交状态、耗时、token、成本、错误、review、commit | 生产决策 |

`DocumentState.verdicts` 使用 `dict[task_id, ParameterVerdict]` 或等价 reducer，避免并行 list 顺序问题。

### 3.5 两个 Graph 的数据传递与 Reducer

父图 → 子图：

- `ParameterTask`
- `DocumentContextRef`
- `SkillRef` / `skill_version`
- `EvidenceBundleRef`（可选初始证据）
- `BudgetSlice`
- `mode: extract | revalidate`
- `review_cycle`（revalidate）

子图 → 父图：

- `ParameterVerdict`
  - `task_status`
  - `outcome`
  - `records: list[ParameterRecord]`
  - `evaluations: list[ValidationResult]`
  - `review_required`
  - `reason_codes`
  - `evidence_ids`
  - `tool_trace_ids`
  - `budget_used`
  - `candidate_versions`

Reducer 规则：

- 按 `task_id` 汇总，不依赖并行完成顺序。
- 每个 `ParameterVerdict.records` 按 `candidate_id` / `record_key` 合并。
- 同一 task 重复返回时按 `candidate_version` 幂等合并；同版本不同内容标记 `CONFLICTING_VERDICT`，不静默覆盖。
- 不同 task_id 的结果保持隔离。
- 已验证记录不因其他记录 Repair 被覆盖。

### 3.6 正常、Repair、复核、失败分支

| 分支 | 触发 | 去向 |
|---|---|---|
| 正常 | 任务记录 validated | verdict → collect → gate |
| 局部 Repair | correctable/invalid 且有可操作错误 | repair → evaluate |
| 证据补查 | 证据缺口且业务允许 | repair → retrieve → extract → evaluate |
| 待复核 | pending_review / 混合结果 | verdict → collect → gate → await_review |
| 未找到 | not_found / not_disclosed | verdict（无正式记录）→ gate |
| 不支持 | out_of_scope | verdict（out_of_scope）→ gate |
| 系统失败 | parse/tool/model/system failure | verdict(failed) / finalize failed |
| 人工 approve | 新 ReviewSubmission | dispatch(revalidate) → evaluate → gate |
| 人工 correct | 新候选版本 | dispatch(revalidate) → evaluate → gate |
| 人工 reject | rejected | 记录 rejected；其他记录继续 |
| 部分入库 | 部分记录通过门禁 | commit 通过记录 → await_review 或 export |

### 3.7 中断与恢复边界

- **唯一 HITL interrupt 点**：Document Graph 的 `review`。
- `await_review` 是 Checkpoint 暂停点，不是自动重新进入 review。
- Parameter Graph 不直接 `interrupt`，只返回 unresolved。
- Checkpoint 边界：
  - Document Graph 每个节点后；
  - Parameter Graph 的 `load_context/retrieve/extract/evaluate/verdict` 后（具体子图持久化能力待验证）；
  - `review` 提交前/后；
  - `commit` 事务前/后；
  - `await_review`。
- 恢复时：
  - `thread_id = run_id`；
  - 校验 artifact 哈希；
  - 恢复预算计数；
  - 允许只读工具安全重放；
  - 有副作用操作必须幂等；
  - 不得重复正式记录。
- 新的用户复核动作必须来自新的 `ReviewSubmission`，不能由 `evaluate` 自动再次触发 review。

---

## 4. 原生 Tool Calling 架构

### 4.1 能力前提

当前 V1 的 `DeepSeekExtractor` 只使用 `chat.completions.create(..., response_format={"type":"json_object"})`，没有 `tools` / `tool_choice`，见 `backend/app/extraction/deepseek_extractor.py:238-260`。

当前环境：

- `langgraph 1.2.24`
- `langgraph-checkpoint 4.3.2`
- `openai 3.57.0`
- `docling 2.151.1`

本阶段**未验证**目标模型端点是否支持原生 tools/tool_calls。禁止声称已验证成功。

### 4.2 最小能力探测方案

Phase 1 编码前执行只读探测：

1. 向目标端点发送一个无副作用工具定义，例如 `read_text` 的空实现。
2. 断言返回包含 `finish_reason=tool_calls` 或可解析的 tool call。
3. 校验 tool name、arguments、调用 ID。
4. 记录 provider、model、响应结构、耗时、token。
5. 若失败：
   - 不启用“固定 Python 调用链”作为替代；
   - 回到架构评审，决定更换端点/模型或修订 AD-03。

### 4.3 工具清单

| Tool | 输入 | 输出 | 只读 | 用途 |
|---|---|---|---|---|
| `search_sections` | query、page_range? | 章节片段 + EvidenceRef[] | 是 | 定位电气特性/推荐工作条件 |
| `search_tables` | query、page_range? | 表格目录 + 表头摘要 | 是 | 找候选表，不直接读全表 |
| `read_table` | table_id、row_range?、columns? | 行列 + cell refs + 表头/脚注 | 是 | 精确读取 |
| `read_text` | page_no、bbox? | 原文片段 + EvidenceRef | 是 | Features、跨页说明、脚注 |
| `read_footnotes` | page_no?、table_id? | 脚注 + 引用关系 | 是 | 条件/单位补充 |
| `get_evidence` | evidence_id/ref | 完整证据对象 | 是 | 回查 |
| `normalize_unit` | value、unit | 规范化值 + 维度 | 是 | 复用 `validation/units.py` |
| `get_logical_rows` | table_id | logical rows | 是 | 可选，复用 StructureRecovery |

### 4.4 Tool Schema 字段

每个工具定义：

```text
ToolDefinition:
  name
  version
  description
  input_schema（Pydantic / JSON Schema）
  output_schema
  read_only=true
  idempotent
  timeout_ms
  allowed_skills
  max_calls_per_round
```

工具结果统一：

```text
ToolResult:
  ok
  data
  evidence_refs[]
  error_code
  duration_ms
  cached
```

### 4.5 模型如何选择工具

`retrieve` 节点向模型提供：

- 当前参数任务；
- 六参数 Skill 定义；
- 当前已获得证据；
- 缺失证据/错误码；
- 允许工具列表和 schema；
- 剩余工具/LLM 预算。

模型通过原生 `tools` 选择工具和参数。执行器只执行模型返回的 tool call，不自动按固定顺序调用。

禁止做法：

- 在代码中写死 `search_tables -> read_table -> get_evidence` 再称为 Agent。
- 模型未调用工具时，由代码默认补齐一条固定工具链。
- 工具失败后由代码猜测答案。

### 4.6 执行流程

```text
1. 构造 task context + tools schema
2. 调用模型
3. 若返回 tool_calls：
   a. 校验工具名白名单
   b. 校验 arguments schema
   c. 校验 read_only / timeout / budget
   d. 执行工具
   e. 记录 ToolCallRecord
   f. 将结果作为 tool message 回填
   g. 回到 2，直到模型给出最终结构化输出或预算耗尽
4. 解析最终 JSON / schema
5. 交给统一 Validator；来源字段由确定性 mapper 重写
```

### 4.7 预算、超时、异常

设计默认值（来自 AD-06，可配置，尚未冻结）：

| 预算 | 默认值 |
|---|---|
| `max_parallel_workers` | 3 |
| `max_repair_rounds` | 2 |
| `max_tool_calls_per_round` | 6 |
| `max_total_tool_calls_per_task` | 18 |
| `max_llm_calls_per_task` | 12 |
| `max_api_attempts` | 3 |
| `max_replan_rounds` | 1 |
| 任务/运行超时 | 待配置 |

异常：

- 未授权工具：`TOOL_NOT_ALLOWED`；
- 参数非法：`TOOL_INPUT_INVALID`；
- 超时：`TOOL_TIMEOUT`；
- 执行失败：`TOOL_EXECUTION_ERROR`；
- 预算耗尽：`TOOL_BUDGET_EXHAUSTED`；
- 证据为空：`EVIDENCE_NOT_FOUND`；
- 歧义：`EVIDENCE_AMBIGUOUS`。

### 4.8 Trace

`ToolCallRecord` 至少包含：

- call_id、run_id、task_id；
- tool_name/version；
- arguments（脱敏）；
- status、error_code；
- evidence_refs；
- duration_ms；
- cached；
- 时间戳。

Trace 不得包含 API Key、完整敏感 PDF 内容或未脱敏凭证。

---

## 5. Domain Skill 设计

### 5.1 Skill 内容

LDO Skill 是版本化、声明式的领域包：

```text
skill_id: ldo
skill_version: x.y.z
parameter_schema_version
identity_version
unit_version
condition_version
prompt_version
evaluator_version
tool_policy_version
```

包含：

1. 六参数语义定义；
2. 参数别名与身份消歧；
3. 原始单位/标准单位/维度；
4. 测试条件要求；
5. 合法来源章节（ROC、EC、Features 条件）；
6. 表格/脚注证据要求；
7. 工具白名单；
8. 提取 Prompt；
9. 校验规范；
10. 版本和状态（`provisional` / `approved`）。

### 5.2 职责分工

| 组件 | 负责 | 不负责 |
|---|---|---|
| Skill | 参数定义、别名、条件、单位、来源策略、工具策略、Prompt 版本 | 执行工具、写数据库、调用 LLM |
| Agent Prompt | 任务指令、工具选择提示、输出格式提醒 | 定义参数语义、决定入库 |
| Tool Registry | 工具白名单/schema/执行 | 解释参数语义 |
| Unified Validator | 可执行规则、证据检查、错误码 | 生成参数、修改来源、决定入库 |
| Quality Gate | 入库条件 | 生成候选 |

### 5.3 未冻结语义

Skill 中的以下条目应带 `provisional` 标记，直到 SCOPE 决策冻结：

- `quiescent_current` 与 `ground_current`；
- `output_current` 与 `current_limit`；
- `shutdown_current` 与 `standby_current`；
- `input_voltage` 与 Absolute Maximum/UVLO；
- `output_voltage` 与 `accuracy`；
- 多料号冲突策略；
- 跨页/合并单元格覆盖；
- Features 来源的接受级别。

---

## 6. 数据契约与状态模型

### 6.1 状态枚举

#### RunStatus

`created / running / awaiting_review / completed / failed / cancelled`

#### CommitState

`none / partial / full`

#### ReviewState

`none / awaiting_action / in_progress / revalidating / settled`

#### TaskStatus

`pending / in_progress / succeeded / partially_succeeded / awaiting_review / failed / budget_exhausted`

#### TaskOutcome

`records_found / not_found / not_disclosed / out_of_scope / system_failed`

#### ValidationStatus

`validated / correctable / invalid / pending_review / not_found / not_disclosed / out_of_scope`

#### PersistenceStatus

`candidate / committed / rejected / superseded`

#### ReviewAction

`approve / correct / reject`

> `partially_committed` 是 `CommitState=partial` 的报告标签，不是与 `awaiting_review` 互斥的单一运行状态。

### 6.2 核心对象

#### DocumentContext

| 字段 | 类型/说明 |
|---|---|
| document_id | UUID |
| sha256 | 原始 PDF 哈希 |
| filename | 文件名 |
| page_count | 页数 |
| language | 可选，MVP 以英文样本为主 |
| variants | 型号/变体目录 |
| storage_uri | 不可变文档存储 |
| parse_status | parsed / partial / failed |
| parser_versions | PyMuPDF/Docling/模型版本 |
| created_at | UTC |

#### DocumentIndex

| 字段 | 说明 |
|---|---|
| index_id | 索引 ID |
| document_id | 文档 |
| sections | 章节、页码、标题、bbox |
| tables | table_id、页码、表头、行/cell 引用、脚注 |
| text_blocks | 文本块、页码、bbox |
| footnotes | 脚注、引用关系 |
| unit_hints | 单位继承线索 |
| evidence_store_ref | 证据存储引用 |
| index_version | 索引版本 |

#### ParameterTask

| 字段 | 说明 |
|---|---|
| task_id | 稳定任务 ID |
| run_id | 运行 |
| parameter_name | V2 canonical name |
| parameter_family/identity | Skill 身份 |
| scope | table_ids/pages/sections |
| variant_scope | 型号/变体 |
| value_types | min/typ/max |
| required_conditions | 条件要求 |
| legal_sources | 允许章节 |
| tool_allowlist | 工具白名单 |
| budget | 任务预算 |
| status | TaskStatus |
| outcome | TaskOutcome |

#### Evidence

| 字段 | 说明 |
|---|---|
| evidence_id | 证据 ID |
| document_id | 文档 |
| kind | table_row / table_cell / text / footnote / logical_row |
| page | 页码 |
| section | 章节 |
| table_id | 可选；Features/text 可为空 |
| row_index | 可选；Features/text 可为空 |
| cell_ids | 可选 |
| logical_row_id | 可选 |
| bbox | 可选 |
| text | 原文 |
| header_refs | 表头引用 |
| footnote_refs | 脚注引用 |
| source_hash | 内容哈希 |

> `row_index` 必须可选，否则 Features/正文来源无法表达。V1 `ParameterEvidence` 的必填 `table_id/row_index` 不能直接作为 V2 Evidence。

#### ParameterCandidate

| 字段 | 说明 |
|---|---|
| candidate_id | 候选 ID |
| task_id | 任务 |
| canonical_name | 标准参数名 |
| raw_name/raw_symbol | 原文名/符号 |
| value | Decimal |
| value_type | min/typ/max |
| original_unit | 原始单位 |
| normalized_unit | 规范化单位 |
| conditions | 结构化条件 |
| condition_hash | 条件哈希 |
| variant | 适用型号/变体 |
| evidence_ids | 证据引用 |
| source_kind | table/text/features |
| extraction_meta | 模型/Prompt/工具轨迹 |
| candidate_version | 候选版本 |
| validation_status | ValidationStatus |

#### ParameterRecord

| 字段 | 说明 |
|---|---|
| record_id | 记录 ID |
| business_key | 业务唯一键（见 §9） |
| document_id | 文档 |
| parameter_name/identity | 参数身份 |
| value/type | 数值/类型 |
| original_unit/normalized_unit | 单位 |
| condition_hash | 条件 |
| variant | 型号/变体 |
| evidence_ids | 证据 |
| source_fingerprint | 来源指纹，用于审计，不等于业务键 |
| validation_status | ValidationStatus |
| persistence_status | PersistenceStatus |
| record_version | 版本 |

#### ValidationResult

| 字段 | 说明 |
|---|---|
| result_id | 结果 ID |
| candidate_id/record_id | 目标 |
| status | ValidationStatus |
| checks | identity/value/unit/conditions/source 分项 |
| errors | 稳定错误码 + 说明 |
| missing_fields | 缺失项 |
| evidence_ids | 证据 |
| evaluator_version | 评估器版本 |

#### RepairContext

| 字段 | 说明 |
|---|---|
| task_id | 任务 |
| round | 0..2 |
| failed_candidate_ids | 失败候选 |
| error_codes | 失败原因 |
| evidence_gaps | 证据缺口 |
| previous_attempts | 已尝试动作 |
| tool_calls_used / llm_calls_used | 预算 |
| stop_reason | 停止原因 |

#### ReviewDecision

| 字段 | 说明 |
|---|---|
| review_id | 复核 ID |
| run_id/task_id | 归属 |
| record_id/candidate_id | 目标记录/候选 |
| action | approve/correct/reject |
| base_candidate_version | 乐观锁 |
| corrected_record | 修正记录（correct） |
| reason | 理由 |
| reviewer | 审核人 |
| decided_at | UTC |
| revalidation_required | 是否重校验 |
| gate_result | 最终门禁结果 |

#### ReviewCycle

| 字段 | 说明 |
|---|---|
| review_generation | 第几轮人工提交 |
| action_id | 本次提交 ID |
| submitted_by/at | 提交人/时间 |
| decisions | ReviewDecision[] |
| status | ReviewState |
| revalidation_count | 人工复核后的重校验次数，独立于 Repair 轮次 |

#### ParameterVerdict

| 字段 | 说明 |
|---|---|
| task_id | 任务 |
| task_status | TaskStatus |
| outcome | TaskOutcome |
| records | **list[ParameterRecord]**，支持多记录 |
| evaluations | list[ValidationResult] |
| review_required | 是否需要复核 |
| review_generation | 当前复核轮次 |
| reason_codes | 路由理由 |
| evidence_ids | 证据 |
| tool_trace_ids | 工具调用 |
| budget_used | 预算 |
| candidate_versions | 版本 |

#### RunState

| 字段 | 说明 |
|---|---|
| run_id | 运行 |
| document | DocumentContext |
| skill/version | Skill |
| plan | ExtractionPlan |
| tasks | dict[task_id, ParameterTask] |
| verdicts | dict[task_id, ParameterVerdict] |
| review_cycle | ReviewCycle |
| budget | RunBudget |
| run_status | RunStatus |
| commit_state | CommitState |
| review_state | ReviewState |
| pending_review_count | 待复核记录数 |
| committed_count | 已提交记录数 |
| rejected_count | 已拒绝记录数 |
| failed_count | 失败记录/任务数 |
| versions | parser/skill/prompt/evaluator/tool/model |
| artifacts | checkpoint/evidence/export refs |

### 6.3 多记录与混合结果

- 一个 `ParameterTask` 可以返回多个 `ParameterRecord`。
- 每条 `ParameterCandidate` 独立 `ValidationResult`。
- 每条 `ParameterRecord` 独立 `validation_status` 和 `persistence_status`。
- `ParameterVerdict.task_status` 是任务级聚合，不等于单条记录的 ValidationStatus。
- 同一 task 内可以同时存在 validated / pending_review / invalid / rejected 记录。
- 已验证记录不得因为其他记录 Repair 或复核被覆盖。
- 汇总阶段不得丢失同任务内的多条记录。
- 同一参数的不同型号、条件、Min/Typ/Max 必须独立保存。
- Min/Typ/Max 的物理合理性比较只在同一参数身份、同一型号、可比条件下进行。
- 使用 `task_id`、`candidate_id`、`candidate_version` 追踪历史。

任务级聚合示例：

| task_status | 含义 |
|---|---|
| succeeded | 全部记录成功或有明确 not_found/not_disclosed 结论 |
| partially_succeeded | 部分记录 validated，部分 pending/invalid |
| awaiting_review | 存在 pending_review，等待人工动作 |
| failed | 系统性失败，无有效结果 |
| budget_exhausted | 预算耗尽，未完成全部候选 |

### 6.4 未找到与证据不足的状态语义

| 状态 | 含义 | 是否有候选 | 是否 Repair | 是否 HITL | 是否正式入库 |
|---|---|---|---|---|---|
| `out_of_scope` | 参数不属于当前 Skill/MVP | 否 | 否 | 否 | 否 |
| `not_found` | 已搜索合法来源，但未找到证据 | 否 | 可重试搜索 | 可选，取决于搜索失败原因 | 否 |
| `not_disclosed` | 文档已覆盖，但明确未披露该参数 | 否 | 否 | 否 | 否 |
| `pending_review` | 有候选/证据线索，但不能自动确认 | 是 | 可选 | 是 | 否，直到审核+门禁 |
| `invalid` | 候选存在明确规则/证据错误 | 是 | 可修复时 | 视严重性 | 否 |
| `failed` | 解析、工具、模型或工作流系统性失败 | 可能无 | 技术 Retry/Replan | 可选 | 否 |
| `validated` | 通过统一 Validator 必要校验 | 是 | 否 | 否 | 需再通过 Quality Gate |

规则：

- 文档未披露不等于 LLM 提取失败。
- 搜索失败不得自动写成“参数不存在”；应区分 `not_found` 与 `not_disclosed`。
- 无证据不得编造数值。
- `not_found`/`not_disclosed` 可以只记录结果，不进入正式参数表。
- `invalid` 可进入 Repair；`failed` 进入技术 Retry/Replan，不进入业务 Repair。
- `pending_review` 进入 HITL；approve 后仍需 evaluate + Quality Gate。

V1 `not_covered` 不作为 V2 最终业务状态直接使用：

| V1 情况 | V2 映射 |
|---|---|
| 逻辑行未覆盖，但已搜索合法来源 | `not_found` 或 `pending_review`（取决于是否有线索） |
| 文档已覆盖但明确未披露 | `not_disclosed` |
| 证据索引/解析失败导致无法覆盖 | `failed` |
| 参数不属于 Skill/MVP | `out_of_scope` |

---

## 7. 统一 Validator 与 Repair

### 7.1 一个 Validator、一个 evaluate、多个入口

未来 V2 只实现：

- 一个统一 V2 Validator；
- 一个 `evaluate` Graph 节点；
- 多种合法调用入口。

| 入口 | 路径 |
|---|---|
| 正常提取 | `retrieve → extract → evaluate → verdict` |
| 自动 Repair | `repair → 必要的定向补查/更新候选 → evaluate → verdict` |
| 人工 approve | `review → dispatch(revalidate) → 保留原候选 → evaluate → verdict` |
| 人工 correct | `review → dispatch(revalidate) → 新候选版本 → evaluate → verdict` |

约束：

1. 不新建独立 `Revalidator` 类或第二套业务规则。
2. approve 后复用同一 V2 Validator 校验原候选。
3. correct 后生成新候选版本，再由同一 V2 Validator 校验。
4. 人工复核入口必须能够跳过默认 retrieve/extract。
5. 只有证据不足且业务允许补查时，才使用受控、定向证据读取。
6. 不默认重新调用 LLM 提取并覆盖人工修改值。
7. 所有校验返回统一 ValidationResult。
8. 校验不通过不得因为 approve 变成 validated。
9. 正式入库必须再经过统一 Quality Gate。

`mode=extract|revalidate` 只用于 Graph 路由，不代表两个 Validator。

### 7.2 五类校验

| 校验 | 输入 | 输出 | 说明 |
|---|---|---|---|
| 参数身份 | canonical/raw name、symbol、来源行 | match/conflict/ambiguous | 不得仅名称相似 |
| 数值 | candidate value、来源单元格/文本 | match/conflict | 精确值/容差由规范定义 |
| 单位 | 原始/规范化单位、来源单位、维度 | match/missing/unsupported | 保留原始单位 |
| 测试条件 | 行级/表头/脚注条件 | match/missing/conflict/ambiguous | 条件绑定 |
| 来源证据 | table/page/row/cell/text | match/missing/conflict | Features 可无 row_index |

### 7.3 高风险边界

| 风险 | 架构处理 |
|---|---|
| `quiescent_current` vs `ground_current` | 仅 no-load、enabled 可将 ground_current 作为 quiescent 候选；否则 out-of-scope/pending |
| `output_current` vs `current_limit` | 按来源章节/符号/条件；current limit 不得映射 output_current |
| `shutdown` vs `standby` | 保留原名称和禁用状态；按 mode 分组；无依据不合并 |
| Absolute Maximum vs Recommended | 来源章节门禁；Absolute Max 拒绝/out-of-scope |
| Min/Typ/Max 条件不同 | 按条件/型号分组；不跨组比较 |
| 多料号混淆 | 必须绑定 variant；无 variant 进入 pending |
| 跨页/脚注丢失 | 要求页/表/行/脚注引用；缺失则 pending |
| 单位跨行继承/数值错位 | 使用 cell/row/bbox 证据；无法核对则 pending |

### 7.4 Validator 组件

未来可拆：

- `IdentityResolver`：canonical name / alias / symbol / source row；
- `ValueComparator`：数值/范围/精度；
- `UnitNormalizer`：复用 `validation/units.py` 的思路；
- `ConditionMatcher`：参考 `recovered_evidence.parse_conditions/evaluate_conditions`；
- `SourceLocator`：table/page/row/cell/text；
- `EvidenceCoverage`：证据完整性；
- `ValidationResultBuilder`：统一错误码。

说明：

- 这些是 V2 设计组件，当前未实现。
- V1 `ParameterValidator`、`verify_evidence`、`RecoveredEvidenceValidator` 是候选复用来源，不是 V2 统一 Validator。
- V2 Validator 不决定正式入库；Quality Gate 才决定。

### 7.5 Repair 控制器

规则：

1. 只对 `correctable` / 可操作 `invalid` / 证据不足记录。
2. 不重跑整份文档。
3. 最多 2 轮。
4. 每轮必须重新 `evaluate`。
5. 每轮工具/LLM 调用受预算。
6. 相同错误连续出现且无新证据时停止。
7. 预算耗尽/不可修复 → `pending_review` 或 `failed`。
8. 任何 Repair 结果不得绕过 Quality Gate。
9. Repair 不覆盖已验证记录。

### 7.6 Retry / Repair / Replan / 复核重校验

| 动作 | 触发 | 所有权 | 计数 | 上限 | 停止条件 |
|---|---|---|---|---|---|
| Retry | 网络、429、5xx、超时 | Tool/LLM transport | `api_attempts` | 3 | 成功或耗尽 |
| Repair | 校验失败、证据缺口 | Parameter Graph | `repair_rounds` | 2 | validated / 无新证据 / 预算耗尽 |
| Replan | 文档级计划不可行 | Document Graph | `replan_rounds` | 1 | 新计划或失败 |
| 复核重校验 | 人工 approve/correct | Document Graph + Parameter Graph | `review_revalidation_count` | 不自动循环 | 通过 / 返回 pending |

复核重校验不计入自动 Repair 轮次，也不得重置 Repair 预算。

---

## 8. HITL、Quality Gate 与部分入库

### 8.1 流程

```text
gate
  -> commit_eligible -> commit -> maybe export/finalize
  -> pending_review -> await_review
  -> invalid/not_found/not_disclosed/out_of_scope -> no formal insert
  -> hard failure -> finalize failed

await_review
  -> 新的 ReviewSubmission
     -> review
        -> approve  -> 保留原候选 -> dispatch(revalidate) -> evaluate -> gate
        -> correct  -> 新候选版本 -> dispatch(revalidate) -> evaluate -> gate
        -> reject   -> rejected
     -> collect -> gate
```

### 8.2 approve / correct / reject

| 动作 | 处理 | 终止 |
|---|---|---|
| approve | 保留原候选值和证据；记录审核决定；重新调用统一 Validator；通过 → Quality Gate；不通过 → pending/错误 | 不通过不自动再次 review |
| correct | 保留原候选历史；创建新 candidate_version；重新调用统一 Validator；通过 → Quality Gate；不通过 → pending/错误 | 不通过不自动再次 review |
| reject | 记录 rejected；不执行自动提取/入库；不影响其他记录 | 终态 |

### 8.3 防循环

必须满足：

1. 不允许 `review → evaluate → review` 自动无限循环。
2. 无新候选、无新证据、无新人工动作时，不能自动再次发起相同复核。
3. 重新校验仍不合格时，保持 `ReviewState=awaiting_action`；由新的用户输入触发下一轮。
4. 新的 ReviewSubmission 才增加 `review_generation`。
5. 自动 Repair 的 2 轮预算不得因人工审核隐式重置。
6. 复核重校验与自动 Repair 分别记录。
7. `review` 不是由 `gate` 自动调用；必须由新的用户动作触发。

### 8.4 运行/提交/复核状态

| 场景 | run_status | commit_state | review_state |
|---|---|---|---|
| 初始运行 | running | none | none |
| 部分合格提交，仍有 pending | awaiting_review | partial | awaiting_action |
| 全部提交且无 pending | completed | full | settled |
| 等待复核但未提交 | awaiting_review | none | awaiting_action |
| 复核重校验中 | running | partial/none | revalidating |
| 所有记录拒绝 | completed | none/partial | settled |
| 硬失败 | failed | none/partial | settled |

`partially_committed` 是报告标签，不替代上述字段。

#### ReviewState 转移

| 当前 | 事件 | 下一状态 | 说明 |
|---|---|---|---|
| none | gate 发现 pending_review | awaiting_action | 有记录待复核 |
| awaiting_action | 新的 ReviewSubmission | in_progress | 必须有新用户动作 |
| in_progress | approve/correct | revalidating | 进入 dispatch(revalidate) + evaluate |
| in_progress | 全部 reject | settled | 无待复核 |
| revalidating | evaluate 通过并过 Gate | settled | 记录可提交 |
| revalidating | evaluate 未通过 | awaiting_action | 保留错误，等待下一次新动作 |
| revalidating | 部分通过、部分待复核 | awaiting_action | 通过记录可提交，其余继续等待 |
| awaiting_action | 无新用户动作 | awaiting_action | 不自动再次 review |

禁止：

- `awaiting_action` 自动转 `in_progress`。
- `revalidating` 未通过时自动回到 `in_progress`。
- 复核动作隐式重置自动 Repair 轮次。

### 8.5 并发与审计

- 使用 `base_candidate_version` 乐观锁。
- 版本冲突 `REVIEW_VERSION_CONFLICT`。
- 同一记录不允许静默覆盖。
- 复核人、时间、原因、前后版本必须记录。
- 批量提交可逐条返回结果；事务策略待 ARCHITECTURE 细化。
- 已提交记录不得因恢复或重复复核重复入库。

### 8.6 Quality Gate

Quality Gate 属于 Document Graph 提交路径，不属于 Parameter Graph。

记录级检查：

1. 有统一 ValidationResult，状态为 validated 或人工复核后重新校验通过。
2. 身份、数值、单位、条件、来源完整。
3. 证据可回查。
4. 来源不是 Absolute Maximum（六参数）。
5. 参数身份在 Skill 范围内。
6. 业务键唯一。
7. 版本一致。
8. 未处理 fatal 错误。

规则：

- 人工 approve 不是放宽参数校验的依据。
- approve 后必须重新 evaluate；未通过不得入库。
- `pending_review`、`invalid`、`not_found`、`not_disclosed`、`out_of_scope` 不进入正式表。
- 合格记录可以独立提交，不被其他记录阻塞。
- 所有正式提交必须通过同一个 Quality Gate。

---

## 9. SQLite、Checkpoint 与幂等

### 9.1 逻辑数据实体

| 实体 | 说明 |
|---|---|
| Document | PDF 身份、SHA、路径/存储 |
| ParseArtifact | text/tables/raw_structure/logical_rows |
| Run | 运行、状态、预算、版本 |
| Plan | ExtractionPlan |
| ParameterTask | 任务与范围 |
| ParameterCandidate | 候选与版本 |
| Evidence | 证据引用 |
| ParameterRecord | 正式/拒绝记录 |
| Review | 复核决定与 ReviewCycle |
| Export | 导出快照 |
| ToolCall / LLMCall | 调用轨迹 |
| Checkpoint | Graph 状态/引用 |

### 9.2 业务数据与运行状态分离

- 业务数据：Document、ParameterRecord、ReviewDecision、Export。
- 运行数据：Run、Task、Candidate、ToolCall、LLMCall、Checkpoint。
- Candidate 不是正式记录；只有门禁通过才成为 committed。
- Checkpoint 不是业务数据库。
- Evaluation 只读运行数据，不参与生产路由。

### 9.3 Graph 组合与并行

Document Graph 调用 Parameter Graph 的方式：

1. `dispatch` 使用 `Send` fan-out 参数任务。
2. 每个参数任务是独立的 Parameter Graph invocation。
3. Parameter Graph 返回 `ParameterVerdict`，通过 reducer 汇总到父图。
4. 子图状态与父图隔离；父图只保留 Verdict 和引用。
5. 并行完成顺序不影响结果；按 `task_id` 汇总。
6. 不同任务不共享可写状态字段。

待验证：

- LangGraph 子图是否与父图共享同一 Checkpointer；
- 子图是否有独立 checkpoint_ns/完整恢复能力；
- 并行任务 checkpoint 的交错行为；
- 当前版本下 subgraph resume 的语义。

不得假设 `checkpoint_ns` 手工命名即等于可靠隔离。

### 9.4 Checkpoint 所有权与恢复

当前环境：

- `langgraph 1.2.24`
- `langgraph-checkpoint 4.3.2`
- 没有可导入的 `langgraph.checkpoint.sqlite` / `langgraph.checkpoint.postgres`。

设计建议：

| 项目 | 设计 |
|---|---|
| Document Graph Checkpoint | 根 Checkpoint，run_id 为 thread_id |
| Parameter Graph Checkpoint | 待技术验证；MVP 以父图结果和 task_id 为准 |
| per-thread vs per-invocation | 根图 per-thread；参数任务可 per-invocation；需验证 |
| 并行 namespace | 必须包含 task_id；不能只用固定字符串 |
| 失败任务定位 | `ParameterVerdict.task_id` + candidate/evidence refs |
| 恢复粒度 | 至少文档级；参数级独立恢复待验证 |
| 副作用 | 只读工具可重放；副作用幂等；正式入库不重复 |

**不要假设：**

- 每个 Parameter Graph 子图都有独立于父图的完整恢复能力。
- 手工指定 `checkpoint_ns` 就足以实现可靠隔离。
- 自定义 JSON 快照等价于 LangGraph Checkpointer。

自定义 JSON 快照只能作为开发态备份，除非实现 Checkpointer 协议并通过恢复测试。

### 9.5 事务边界

- 解析、raw_structure、artifact：独立写入。
- 参数候选：按 task 短事务写入；不持有 LLM 调用事务。
- `commit`：短事务、记录级门禁、唯一约束、部分提交。
- `export`：读取已提交记录，生成快照。
- `review`：短事务 + 乐观锁。
- SQLite：WAL、外键、busy_timeout；单写者/短事务。
- 业务数据库与 Checkpoint 分离；不能以 checkpoint 代替提交记录。

### 9.6 幂等键与业务键

#### execution_fingerprint

```text
sha256(
  document_sha256
  + parser_config
  + skill_id + skill_version
  + plan_version
  + model_id
  + prompt_version
  + tool_registry_version
  + evaluator_version
)
```

用于判断同文档/同配置是否可复用运行；不是业务唯一键。

#### parameter_record_key

```text
sha256(
  document_sha256
  + skill_id
  + parameter_identity
  + variant_scope
  + value_type
  + condition_hash
)
```

原则：

- 不使用 `table_id`/`row_index`/`logical_row_id` 直接充当业务身份。
- 不把 value 直接放入 key，否则纠错会变成新记录。
- `source_fingerprint` 单独保存，用于证据审计。
- 模型/Prompt 版本进入运行版本，不进入业务身份。
- 业务键与评估键分离。

### 9.7 幂等场景

| 场景 | 要求 |
|---|---|
| 同一 PDF 重复上传 | 复用 document_id，不重复原文 |
| 同一配置重复运行 | 可识别已有 run；是否复用待设计 |
| 同一参数重复提交 | 正式记录唯一 |
| 人工重复复核 | 不重复变更 |
| 部分入库后恢复 | 已入库不重复，未入库可继续 |
| 导出重复执行 | 同一版本或明确新版本 |
| 工具/LLM 调用 | 只读可重放；副作用幂等 |

---

## 10. 评估与可观测性

### 10.1 统一 LDO Gold Dataset

V2.0 只维护一个统一数据集：

- 现有冻结 76 条 Gold（只读）；
- 版本化适配结果；
- 后续新增/修订人工标注。

现有冻结 Gold 当前覆盖：

| 参数 | 当前直接覆盖 |
|---|---:|
| dropout → dropout_voltage | 8 |
| no-load ground_current → quiescent_current 候选 | 6 |
| shutdown_current（含 standby） | 10（严格 shutdown 6 + standby 4） |
| input_voltage | 0 |
| output_voltage | 0 |
| output_current | 0 |

不得宣称 76 条是六参数独立测试集。

### 10.2 Gold 适配接口

设计接口（V2 未实现）：

```text
GoldAdapter:
  load(version)
  adapt_legacy(record)
  coverage(document_id, parameter_family)
  match(prediction, split)
  report(scope)
```

字段：

- dataset_version；
- adapter_version；
- parameter_identity；
- raw name/symbol；
- model/variant；
- value/type；
- original/normalized unit；
- conditions；
- evidence（页/章节/表/行/cell/text）；
- header/footnote refs；
- review status；
- coverage status；
- split（development/test，按文档划分）。

### 10.3 标注完整性

- 正式质量指标前先检查 `coverage`。
- 未完整标注范围：`not_evaluable`。
- 不把未标注真实预测计 FP。
- 不把缺失 Gold 表示为 0。
- 只有完整标注范围才可计 FP。
- 评估匹配键不包括被评估字段本身。
- 具体公式见 SCOPE §8.10。

### 10.4 两类指标

| 类别 | 是否依赖 Gold 完整标注 | 例子 |
|---|---|---|
| 质量指标 | 是 | Precision/Recall/F1、数值/单位/条件/证据准确率 |
| 运行指标 | 否 | 工作流成功率、Agent 任务自动完成率、Repair 成功率、耗时、Token、成本 |

运行指标不能被 Gold 完整性阻塞。

### 10.5 Features 证据

Features/正文证据必须支持：

- `kind=text`；
- `page/bbox/text`；
- `table_id/row_index` 可选；
- 表头/脚注可为空；
- source_hash 必须存在。

评价证据定位时：

- 表格来源比较 table/page/row/cell；
- 文本来源比较 page/bbox/text/source_hash；
- 不得强制 Features 证据具有 row_index。

### 10.6 错误入库率与审计

`error_ingestion_rate`：

```text
分子：审计后确认错误的已入库记录数
分母：已审计的已入库记录数
统计单位：记录
```

必须注明审计覆盖范围；没有审计时报告 `not_measured`，不能写 0。

### 10.7 Trace / Error Code / Run Report

Trace 字段：

- run_id、task_id、node、span；
- tool calls、LLM calls；
- prompt/completion tokens；
- latency；
- error code；
- budget usage；
- checkpoint/commit/export 版本。

Error Code 类别：

`DOC_*`、`SKILL_*`、`PLAN_*`、`TOOL_*`、`LLM_*`、`EVIDENCE_*`、`VALIDATION_*`、`REPAIR_*`、`REVIEW_*`、`COMMIT_*`、`EXPORT_*`、`CHECKPOINT_*`。

Run Report：

- run_status、commit_state、review_state；
- task 状态/outcome 分布；
- validated/pending/invalid/rejected/not_found/not_disclosed/out_of_scope；
- partial commit；
- token/成本/耗时；
- review 统计；
- 评估范围与 not_evaluable。

### 10.8 待回写 SCOPE 的一致性事项

本架构只记录，不修改 SCOPE：

| 编号 | 事项 | 架构处理 |
|---|---|---|
| W-01 | 质量指标依赖完整 Gold；运行指标不依赖 | 两类指标分开；质量 `not_evaluable`，运行指标正常统计 |
| W-02 | 抽样审计错误率的分母应是已审计记录 | 错误入库率分母 = 已审计入库记录；注明覆盖率 |
| W-03 | Features 证据无 row_index | Evidence 支持 text-only；不强制 row_index |

---

## 11. V1 模块复用分析

> §11 只分析现有 V1 实现。本文中的 V2 Graph、evaluate、统一 Validator、Quality Gate、Tool Calling 均为未来设计，不是现有代码。

### 11.1 复用表

| V1 模块 | 当前职责 | 复用价值 | 建议 | V2 接口边界 | 风险 |
|---|---|---|---|---|---|
| `parsers/pdf_parser.PDFParser` | PyMuPDF 文本/block | 高 | 保留/适配 | `ParsingService.parse_text` | PDF 加密/无文本层 |
| `parsers/table_parser.TableParser` | Docling 表格 + raw_structure | 高 | 保留/适配 | `ParsingService.parse_tables` | Docling 版本/表格漂移 |
| `parsers/raw_structure.py` | cell/bbox/provenance/row_map | 高 | 保留 | `EvidenceStore` 输入 | 大文件存储 |
| `parsers/table_selector.TableSelector` | 关键词选表 | 中 | 降级为可选 ranker | `search_tables` 辅助 | 关键词漏选 |
| `parsers/structure_recovery.py` | 几何恢复 logical rows | 中高 | 保留为可选证据工具 | `get_logical_rows` | 多页表只取首 page |
| `extraction/logical_table_adapter.py` | logical rows → 输入 | 中高 | 适配 | `LogicalInputAdapter` | 排除 needs_review |
| `extraction/input_mode.py` | Flat/Logical 合并 | 中 | 适配 | `InputModeResolver` | dict 契约 |
| `extraction/logical_source.py` | 来源 canonicalization | 高 | 保留/适配 | `SourceCanonicalizer` | 不能无证据重写 |
| `extraction/deepseek_extractor.py` | JSON 提取/分块/重试 | 高 | 适配后重构 | `StructuredExtractor` / `LLMClient` | 当前无 tools；单体过大 |
| `extraction/extractor.py` | 旧版 LLM 提取 | 低 | 保留 legacy/废弃候选 | 不进入 V2 | 生产未引用 |
| `extraction/evidence.py` | Flat 证据校验 | 高 | 复用/适配 | Flat Evidence Evaluator 候选 | 行中心、缺文本证据 |
| `validation/validator.py` | 数值/单位/min-typ-max | 高 | 复用/适配 | V2 Validator 候选来源 | 错误码/多记录 |
| `validation/units.py` | 单位换算 | 高 | 复用 | `UnitNormalizer` | 覆盖有限 |
| `validation/recovered_evidence.py` | logical 身份/证据 | 高 | 适配 | V2 Identity/Evidence Evaluator 候选 | `quiescent→ground` 旧映射 |
| `validation/recovered_integration.py` | legacy+recovered 合并 | 中 | 适配 | `EvaluationMerger` | dict merge/顺序 |
| `agents/graph.py` | V1 6 节点 | 中 | 保留 legacy | `LegacyGraphAdapter` | 状态混用/InMemorySaver |
| `agents/nodes.py` | V1 节点 | 中 | 保留 legacy | 不直接进 V2 | 闭包/职责混合 |
| `agents/state.py` | V1 单一状态 | 低中 | 不用于 V2 | 新 RunState | 状态混用 |
| `pipeline.py` | 解析/恢复/建图/执行 | 中高 | 保留 V1 入口，拆 ingestion | `LegacyPipelineAdapter` | 单体装配 |
| `main.py` | V1 API | 中 | 保留 v1；新增 v2 | `/api/v1` 冻结 | 同步/临时文件 |
| `extraction/artifact_store.py` | JSON artifact | 中高 | 适配为 Repository | `ArtifactRepository` | 文件无并发 |
| `validation/offline.py` | 离线重校验 | 高 | 复用 | `OfflineEvaluation` | 文件路径耦合 |
| `evaluation/ab_scoring.py` | Gold 评分 | 高 | 适配/解耦 | `GoldAdapter` | 依赖生产 family |
| 冻结 Gold | 76 条历史资产 | 高 | 保留只读 | `GoldDataset` | 非六参数完整覆盖 |

### 11.2 关键事实

- V1 `ParameterEvidence` 要求 `table_id/row_index`，见 `backend/app/schemas/parameter.py:7-48`；V2 必须新增可选字段或独立 Evidence schema。
- V1 `DeepSeekExtractor` 没有 tools 参数，见 `deepseek_extractor.py:238-260`。
- V1 `RecoveredEvidenceValidator` 有 `quiescent_current → ground_current` 旧映射，见 `recovered_evidence.py:20`、`:65`。
- V1 `ab_scoring` 直接 import 生产身份函数，见 `ab_scoring.py:19-21`。
- V1 `StructureRecovery` 是确定性几何恢复，不调用 LLM，见 `structure_recovery.py:1-22`。
- V1 `ParameterValidator`、`EvidenceValidator`、`RecoveredEvidenceValidator` 只是 V2 统一 Validator 的候选复用来源。
- V2 `evaluate` 节点、统一 Validator、Quality Gate、双 Graph 尚未实现。

---

## 12. 工程目录设计

> 只设计，不创建目录或源码。

```text
backend/
├── app/
│   ├── api/
│   │   ├── app.py
│   │   ├── deps.py
│   │   └── routes/
│   │       ├── documents.py
│   │       ├── runs.py
│   │       ├── reviews.py
│   │       └── exports.py
│   ├── cli/
│   │   └── main.py
│   ├── graphs/
│   │   ├── document_graph.py
│   │   ├── parameter_graph.py
│   │   ├── state.py
│   │   ├── reducers.py
│   │   └── routing.py
│   ├── agent/
│   │   ├── planner.py
│   │   ├── workers.py
│   │   ├── budget.py
│   │   └── contracts.py
│   ├── skills/
│   │   ├── loader.py
│   │   └── ldo/
│   │       ├── manifest.yaml
│   │       ├── schema.py
│   │       ├── identity.py
│   │       ├── units.py
│   │       ├── conditions.py
│   │       ├── validators.py
│   │       └── prompts/
│   ├── tools/
│   │   ├── registry.py
│   │   ├── executor.py
│   │   ├── schemas.py
│   │   └── handlers/
│   ├── parsing/
│   │   ├── pdf.py
│   │   ├── tables.py
│   │   ├── raw_structure.py
│   │   ├── structure_recovery.py
│   │   └── index.py
│   ├── schemas/
│   │   ├── document.py
│   │   ├── task.py
│   │   ├── evidence.py
│   │   ├── parameter.py
│   │   ├── evaluation.py
│   │   └── review.py
│   ├── validation/
│   │   ├── evaluator.py
│   │   ├── rules.py
│   │   ├── units.py
│   │   ├── evidence.py
│   │   └── gate.py
│   ├── persistence/
│   │   ├── db.py
│   │   ├── models.py
│   │   ├── repositories/
│   │   └── migrations/
│   ├── checkpoint/
│   │   ├── store.py
│   │   └── adapter.py
│   ├── hitl/
│   │   ├── service.py
│   │   ├── schemas.py
│   │   └── audit.py
│   ├── evaluation/
│   │   ├── gold_adapter.py
│   │   ├── metrics.py
│   │   ├── coverage.py
│   │   └── report.py
│   ├── observability/
│   │   ├── trace.py
│   │   ├── errors.py
│   │   └── run_report.py
│   ├── export/
│   │   ├── csv.py
│   │   └── json.py
│   ├── legacy/
│   │   ├── graph_adapter.py
│   │   ├── pipeline_adapter.py
│   │   ├── extractor_adapter.py
│   │   └── validation_adapter.py
│   ├── services/
│   │   └── run_service.py
│   └── main.py
└── tests/
    ├── unit/
    ├── contract/
    ├── integration/
    ├── regression/
    └── e2e/
```

原则：

- 现有 `backend/app/parsers/`、`validation/`、`extraction/` 不立即移动。
- V2 新模块与 V1 旧模块并存。
- 通过 `legacy/` Adapter 接入 V1。
- `graphs/` 只编排，不实现解析/校验细节。
- `skills/` 只声明领域规则，不执行工具。
- `tools/` 只读、白名单。
- `persistence/` 不含业务规则。

---

## 13. 风险、决策与验收追踪

### 13.1 关键架构决策

| ID | 决策 | 备选 | 结论 | 理由 |
|---|---|---|---|---|
| A-01 | 双 Graph | 单 Graph / 自由 Agent | 采用双 Graph | 隔离、并行、恢复、HITL 边界 |
| A-02 | 原生 Tool Calling | 固定函数链 / JSON 意图 | 采用原生，前提是 probe 通过 | 满足 Agent 自主工具选择；不可伪装 |
| A-03 | 参数任务粒度 | 叶值 / 参数族+范围 | 参数族+表/条件范围 | 降低调用量，复用证据 |
| A-04 | HITL 位置 | 参数子图 / 文档图 | 文档图集中复核 | 避免子图 interrupt，集中审计 |
| A-05 | 入库方式 | 全文档原子 / 记录级部分 | 记录级门禁+部分入库 | 符合 SCOPE D-07 推荐 |
| A-06 | Checkpointer | 官方 SQLite / 自定义 / 内存 | 待 Phase 1 预研 | 当前环境无 sqlite saver；不能用 JSON 快照冒充 |
| A-07 | Evidence 模型 | V1 行中心 / 新模型 | 新 Evidence，支持 table 与 text | 兼容 Features 和跨页 |
| A-08 | 评估 | 生产指标合一 / 分离 | 质量指标与运行指标分离 | 未标注 Gold 不应阻塞运行指标 |
| A-09 | V1 复用 | 重写 / Adapter | Adapter 渐进迁移 | 降低回归风险 |
| A-10 | V2 校验 | 正常/复核两套 / 统一 | 一个 Validator + 一个 evaluate | 避免规则分叉和审核绕过 |
| A-11 | 运行状态 | 单一枚举 / 多维字段 | run_status + commit_state + review_state | 支持部分入库与待复核并存 |

### 13.2 待技术预研

1. 目标模型端点是否支持原生 tools/tool_calls。
2. `langgraph-checkpoint-sqlite`/Postgres saver 兼容性与依赖审批。
3. LangGraph 子图 checkpoint/replay 语义。
4. SQLite 并发、事务、checkpoint 大小。
5. Features/text evidence 的 validator 与 evaluation 匹配。
6. 多记录 reducer 的冲突策略。
7. 工具输出截断与 token 预算。
8. 真实 LLM 成本/延迟。

### 13.3 仍待确认的 SCOPE 决策

- D-01 六参数冻结/补标；
- D-02 quiescent/ground；
- D-03 output_current/current limit；
- D-04 shutdown/standby；
- D-05 多料号冲突；
- D-06 跨页/合并单元格；
- D-07 HITL 部分入库（当前推荐，未冻结）；
- D-08 指标阈值；
- D-09 导出 Schema；
- D-10 安全/访问控制；
- D-11 Absolute Max；
- D-12 后续增强优先级。

### 13.4 设计风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 模型不支持原生 tools | FR-04 失败 | Phase 1 probe；失败回评审 |
| Checkpoint 方案不成立 | 无法恢复 | Phase 1 验证官方/自定义 saver |
| 子图 checkpoint 膨胀 | 恢复慢/存储大 | 只存引用，证据外置 |
| 部分入库状态复杂 | 数据不一致 | run_status/commit_state/review_state 分离 |
| 多记录 reducer 冲突 | 结果丢失 | 按 task_id + candidate_version，冲突显式 |
| 审核循环 | 无法终止 | await_review + 新用户动作触发 |
| Features 证据无 row_index | 校验失败 | V2 Evidence 可选 table/row |
| Gold 未补标 | 质量指标不可评估 | `not_evaluable`，运行指标独立 |
| V1 family 旧映射 | 语义错误 | Skill 版本化，评估适配 |
| Prompt Injection | 工具越权 | 只读白名单、schema、预算、来源回查 |
| SQLite 写锁 | 吞吐/超时 | 单写者、WAL、短事务 |
| 成本/延迟 | 不可控 | 并发 3、预算、缓存只读结果 |

### 13.5 FR-01～FR-14 架构映射

| FR | 架构组件 |
|---|---|
| FR-01 PDF 解析 | Parsing、DocumentIndex、EvidenceStore |
| FR-02 Domain Skill | skills/ldo、Skill loader |
| FR-03 Agent 规划 | Agent Planner、ExtractionPlan |
| FR-04 Tool Calling | ToolRegistry/Executor、Native Tool Loop |
| FR-05 结构化提取 | Parameter Graph、Structured Extractor、ParameterCandidate[] |
| FR-06 参数校验 | Unified V2 Validator、evaluate、ValidationResult |
| FR-07 自动纠错 | Repair Controller、RepairContext、预算 |
| FR-08 Workflow 调度 | Document Graph、Send、BudgetLedger、Checkpoint |
| FR-09 人工复核 | Document Graph review、ReviewDecision、ReviewCycle、evaluate |
| FR-10 质量门禁与入库 | Document Graph commit、Quality Gate、Repository |
| FR-11 查询与导出 | API/CLI、Export、RunReport |
| FR-12 Memory/Checkpoint | RunState、Checkpoint、TaskMemory |
| FR-13 多模态增强 | Parsing/Evidence 扩展点（后续） |
| FR-14 评估与监控 | GoldAdapter、Metrics、Trace、RunReport |

### 13.6 真实招聘 JD 七项能力映射

| JD | 架构能力 |
|---|---|
| JD 1 | Document/Parameter Graph、Skill、ToolRegistry、Quality Gate、Repository |
| JD 2 | LangGraph、Planner、State、Repair、短期 TaskMemory |
| JD 3 | Send/并发、Retry/Repair/Replan、Budget、Validator |
| JD 4 | Parsing、DocumentIndex、Evidence；OCR/VLM 后续 |
| JD 5 | GoldAdapter、Coverage、统一 LDO Gold Dataset、Evaluation Report |
| JD 6 | HITL、RunReport、Metrics、两类验收、Export/Query |
| JD 7 | API/CLI、Repository、Checkpoint、Trace、ErrorCode、Regression |

### 13.7 验收追踪

| 验收层 | 架构证据 |
|---|---|
| A. Agent 功能验收 | Graph 双图、ToolCallRecord、RepairContext、ReviewDecision、Checkpoint、Commit 幂等、Export、RunReport |
| B. MVP 完整质量验收 | 统一 Gold Adapter、六参数覆盖、`not_evaluable`、质量指标、审计覆盖 |

---

## 14. 附录

### 14.1 实际源码依据

| 结论 | 依据 |
|---|---|
| V1 Graph 只有 6 节点 | `backend/app/agents/graph.py:45-85` |
| V1 state 混用状态 | `backend/app/agents/state.py:29-40` |
| V1 Graph 默认 InMemorySaver | `backend/app/agents/graph.py:80-85` |
| V1 提取器无 tools | `backend/app/extraction/deepseek_extractor.py:238-260` |
| V1 提取器接口 | `extract()` / `retry_parameters()`，见 `deepseek_extractor.py:684`、`:1171` |
| V1 证据校验接口 | `verify_evidence(extraction, tables)`，见 `backend/app/extraction/evidence.py:471` |
| V1 ParameterEvidence 要求 table/row | `backend/app/schemas/parameter.py:7-48` |
| V1 参数校验接口 | `ParameterValidator.validate(extraction)`，见 `backend/app/validation/validator.py:12` |
| V1 recovered 校验接口 | `RecoveredEvidenceValidator.validate(extraction, baseline=None)`，见 `recovered_evidence.py:1258` |
| V1 quiescent→ground 映射 | `recovered_evidence.py:20`、`:65` |
| V1 评估耦合生产身份 | `backend/app/evaluation/ab_scoring.py:19-21` |
| V1 StructureRecovery 确定性 | `backend/app/parsers/structure_recovery.py:1-22` |
| V1 TableSelector 启发式 | `backend/app/parsers/table_selector.py:5-84` |
| V1 多页恢复首 page | `backend/app/pipeline.py:185-201` |
| 当前无 SQLite checkpointer 模块 | 本地 import 检查；`langgraph-checkpoint 4.3.2`，无 `langgraph.checkpoint.sqlite/postgres` |
| 现有冻结 Gold | `data/outputs/experiments/B3.5b/gold/gold.frozen.json`，4 样本/76 记录 |

### 14.2 实现状态

| 类别 | 内容 |
|---|---|
| 已有 V1 实现 | PDFParser、TableParser、raw_structure、StructureRecovery、LogicalTableAdapter、DeepSeekExtractor、Evidence、ParameterValidator、RecoveredEvidenceValidator、V1 Graph、Pipeline、API、Gold |
| V2 设计但未实现 | Document Graph、Parameter Graph、evaluate、统一 Validator、Quality Gate、Tool Calling、Skill loader、Repository、Checkpoint、HITL |
| V2 待技术验证 | 原生 Tool Calling、SQLite Saver、子图 Checkpoint、Features text evidence、多记录 reducer |
| V2 不在 MVP | OCR/VLM、多文档批处理、长期 Memory、非 LDO |

### 14.3 本阶段只读边界

- 只修改 `docs/v2/ARCHITECTURE.md`（v0.1 → v0.2）。
- 未修改 PRD、SCOPE、Phase 0.1/0.2 报告。
- 未修改业务源码、测试、依赖。
- 未修改冻结 Gold。
- 未调用真实 LLM API。
- 未创建 Graph/Skill/Tool/数据库实现。
- 未创建 ROADMAP。
- 未执行 `git add`、`commit`、`push`。
- 未开始 Phase 1。
