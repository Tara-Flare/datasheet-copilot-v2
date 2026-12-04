# Datasheet Copilot V2.0 — ROADMAP

**版本：** v0.1\
**状态：** 开发计划评审稿，尚未冻结\
**阶段：** Phase 0.6 — 开发路线图设计\
**上游依据：** `docs/v2/PRD.md` v0.5、`docs/v2/SCOPE.md` v0.2、`docs/v2/ARCHITECTURE.md` v0.2、`docs/v2/PHASE_0.2_DESIGN_DECISIONS.md`、`docs/PHASE_0.1_ARCHITECTURE_AUDIT.md`

> 本文件只制定开发路线图，不包含实现代码，不创建 Graph、Tool、Validator 或数据库。
>
> **当前状态：V2 Document Graph、Parameter Graph、统一 Validator、evaluate、Quality Gate、原生 Tool Calling、Repository 均尚未实现。**
>
> 本文件中的技术能力、测试结果和指标均为待验证目标，不得视为已经完成。

---

## 1. 版本、目标与假设

### 1.1 目标

将 V2.0 MVP 拆解为可执行、可测试、可验收的工程任务，使后续 Codex / 开发者能够按阶段实现：

```text
LDO Skill
+ Document Graph / Parameter Graph
+ 原生 Tool Calling
+ 六参数多记录提取
+ 一个统一 V2 Validator / evaluate
+ 两轮局部 Repair
+ 文档级 HITL
+ 记录级 Quality Gate
+ 部分入库
+ SQLite / Checkpoint / 幂等
+ 单一 LDO Gold Dataset 评估
```

### 1.2 强制边界

- 首期 LDO、单份文本层 PDF、六参数。
- 不扩展 MVP 参数范围。
- 不修改冻结 Gold。
- 不建立第二套 Validator / Revalidator。
- 不把固定 Python 调用链称为 Tool Calling。
- 不让人工 approve 绕过 Validator / Quality Gate。
- 不承诺未验证的 provider tools 或 SQLite Checkpointer 能力。
- 不要求 V1/V2 效果对比。
- OCR/VLM、多文档批处理、长期领域 Memory 属于后续增强。

### 1.3 工期估算假设

工期仅作粗估，不是承诺：

- 1 名熟悉 Python/LangGraph 的工程师；
- 设计决策在 Phase 0.7 基本冻结；
- Provider 原生 Tool Calling 可用，或可及时决策替代方案；
- SQLite Checkpointer 有可行方案；
- 不包含大规模数据补标、复杂 UI、生产部署；
- 不使用真实执行耗时数据推断。

| 阶段 | 粗估（理想人日） |
|---|---:|
| Phase 0.7 设计冻结 | 2–3 |
| P0 技术验证 | 4–6 |
| P1 基础数据与文档 | 6–8 |
| P2 最小真实 Agent 闭环 | 8–12 |
| P3 统一校验与 Repair | 5–7 |
| P4 完整工作流与持久化 | 10–14 |
| P5 评估与交付 | 6–9 |
| **合计** | **41–59 人日** |

> 真实日历工期受 Provider、Checkpointer、Gold 补标和返工影响，以上仅为范围估算。

---

## 2. 前置决策与开发原则

### 2.1 前置设计状态

| 文档 | 版本 | 状态 |
|---|---|---|
| PRD | v0.5 | 需求评审稿，尚未冻结 |
| SCOPE | v0.2 | 功能边界评审稿，尚未冻结 |
| ARCHITECTURE | v0.2 | 架构设计评审稿，尚未冻结 |

Phase 1 开始前必须完成 Phase 0.7 设计冻结检查；SCOPE D-01～D-12 中未确认项不得被写成已冻结。

### 2.2 开发原则

1. 先验证 Provider Tool Calling 和 LangGraph 恢复机制，再做完整业务。
2. 先完成最小真实 Agent 闭环，再扩展 HITL、部分入库和评估。
3. 每个阶段必须有 Unit/Contract/Integration 测试，不集中到最后补测试。
4. 先保证来源可追溯，再扩展提参能力。
5. 禁止整本 PDF 直接丢给 LLM。
6. 禁止无证据参数正式入库。
7. 禁止无预算的无限 Retry / Repair。
8. 人工 approve 必须重新 evaluate，并通过 Quality Gate。
9. 不要求当前立即补齐 Gold，但 B 类质量验收前必须完成标注。
10. 不虚构测试通过数、指标或性能提升。

### 2.3 任务类型标记

- `[BLOCKER]`：阻塞后续关键路径，失败需回到设计评审。
- `[CRITICAL]`：关键路径任务，必须按顺序完成。
- `[PARALLEL]`：可与同阶段其他任务并行。
- `[LATER]`：后续增强，不进入 MVP 关键路径。

---

## 3. 阶段总览

```text
Phase 0.6 ROADMAP
  → Phase 0.7 设计冻结
  → P0 技术验证
  → P1 基础数据与文档能力
  → P2 最小真实 Agent 闭环
  → P3 统一校验与局部纠错
  → P4 完整工作流与持久化
  → P5 评估与交付
```

| 阶段 | 核心目标 | 关键出口 |
|---|---|---|
| Phase 0.7 | 冻结设计边界与决策 | 设计冻结记录 |
| P0 | 验证Provider tools、Send/Reducer、Checkpoint、HITL | 技术验证报告 + 决策 |
| P1 | 契约、Skill、解析、Index、Evidence | 可构造文档索引与证据 |
| P2 | 真实原生 Tool Calling + 最小 Agent | PDF→任务→工具→候选 |
| P3 | 统一 Validator + evaluate + Repair | 正常/Repair/复核共用一套校验 |
| P4 | Document Graph + HITL + QG + SQLite | 部分入库、恢复、幂等 |
| P5 | Gold Adapter、指标、E2E、交付 | A 功能验收；B 质量验收材料 |

---

## 4. P0：关键技术验证

> P0 是技术验证阶段，不实现完整业务。所有结论必须来自实际 probe / 测试；未执行前不得写成通过。

### P0-01 [BLOCKER] 原生 Tool Calling 能力探测

- **目标与价值**：验证目标 DeepSeek/兼容端点是否支持模型原生 `tools` / `tool_calls`，决定 FR-04 是否成立。
- **对应 FR**：FR-04。
- **对应 ARCHITECTURE**：§4.1、§4.2。
- **前置依赖**：Phase 0.7 允许执行 probe；有可用端点与测试 Key；不接生产数据。
- **输入**：端点、模型 ID、一个无副作用只读工具 schema。
- **输出**：原始响应记录、`finish_reason`、tool name/arguments、通过/失败报告、技术决策。
- **预计文件**：`backend/scripts/p0_probe_tool_calling.py`、`docs/v2/p0/P0-01_TOOL_CALLING_PROBE.md`、测试 fixture。
- **V1 复用**：可复用现有 OpenAI client 配置方式；不复用 `DeepSeekExtractor` 的 JSON-only 调用。
- **测试**：Probe 集成测试；不支持 tools 时的负例；tool arguments 校验。
- **验收**：真实观察到 `tool_calls` 或明确失败；失败不得用固定 Python 调用替代，必须回到评审。
- **风险**：端点不支持、模型不调用工具、响应结构不兼容、成本/限流。
- **指标**：tool_calls 成功/失败、响应耗时、token。
- **估算**：1–2 人日。

### P0-02 [CRITICAL] Send 并行与 Reducer 行为验证

- **目标与价值**：验证 LangGraph `Send` fan-out、并行完成顺序、按 task_id 合并。
- **对应 FR**：FR-08。
- **对应 ARCHITECTURE**：§3.5、§9.3。
- **前置依赖**：无业务依赖；LangGraph 1.2.24。
- **输入**：3 个假任务，随机完成顺序，重复返回同一 task。
- **输出**：最小 probe Graph、Reducer 结果、冲突处理报告。
- **预计文件**：`backend/tests/p0/test_send_reducer.py`、`docs/v2/p0/P0-02_SEND_REDUCER.md`。
- **V1 复用**：无；V1 Graph 是线性流程，不提供并行 reducer。
- **测试**：Unit/Integration；顺序打乱、重复 task、冲突版本。
- **验收**：结果按 task_id 汇总，不依赖完成顺序；重复幂等；冲突显式。
- **风险**：LangGraph reducer API 限制、状态合并冲突。
- **指标**：并行任务数、合并冲突数、完成顺序无关性。
- **估算**：1 人日。

### P0-03 [BLOCKER] 子图调用与 Checkpoint 语义验证

- **目标与价值**：验证 Document Graph 调用 Parameter Graph 的方式，以及子图共享/独立 Checkpointer 的真实行为。
- **对应 FR**：FR-08、FR-12。
- **对应 ARCHITECTURE**：§9.3、§9.4。
- **前置依赖**：P0-02。
- **输入**：父图 + 子图 + mock 参数任务；中断/恢复场景。
- **输出**：共享 vs 独立 checkpointer 报告；namespace 建议；已知限制。
- **预计文件**：`backend/tests/p0/test_subgraph_checkpoint.py`、`docs/v2/p0/P0-03_SUBGRAPH_CHECKPOINT.md`。
- **V1 复用**：可参考 V1 `InMemorySaver` 使用方式；不假设其可靠生产恢复。
- **测试**：子图调用、父图恢复、并行任务 checkpoint、失败任务定位。
- **验收**：明确哪些恢复能力可用；不得把“手工 checkpoint_ns”写成可靠隔离；不可用项标记为待预研。
- **风险**：子图状态共享、checkpoint 交错、版本兼容。
- **指标**：恢复成功/失败、checkpoint 大小、任务定位时间。
- **估算**：1–2 人日。

### P0-04 [BLOCKER] 持久化 Checkpointer 兼容性验证

- **目标与价值**：验证 SQLite/Postgres Checkpointer 的依赖、API、重启恢复能力。
- **对应 FR**：FR-12。
- **对应 ARCHITECTURE**：§9.4。
- **前置依赖**：P0-03；依赖变更审批。
- **输入**：候选官方 saver 或自定义 adapter；临时 SQLite 库。
- **输出**：依赖/兼容报告、重启恢复测试、推荐方案。
- **预计文件**：`backend/tests/p0/test_checkpoint_sqlite.py`、`docs/v2/p0/P0-04_CHECKPOINTER.md`。
- **V1 复用**：V1 `InMemorySaver` 仅作对照；不能当持久化。
- **测试**：进程重启、checkpoint 读写、恢复后状态一致、并发边界。
- **验收**：给出可用方案或明确不可用；自定义 JSON 快照不得称为等价 Checkpointer。
- **风险**：当前环境无 `langgraph.checkpoint.sqlite/postgres` 模块；依赖冲突；SQLite 锁。
- **指标**：重启恢复成功、state 大小、恢复耗时。
- **估算**：1–2 人日。

### P0-05 [BLOCKER] interrupt / Command(resume) 与 HITL 幂等边界

- **目标与价值**：验证原生 interrupt/resume 的真实机制，特别是恢复后副作用不重复。
- **对应 FR**：FR-09、FR-12。
- **对应 ARCHITECTURE**：§3.7、§8。
- **前置依赖**：P0-03、P0-04。
- **输入**：模拟 review 节点、approve/correct/reject、进程重启。
- **输出**：interrupt/resume 报告、恢复幂等边界、HITL 状态机验证结果。
- **预计文件**：`backend/tests/p0/test_interrupt_resume.py`、`docs/v2/p0/P0-05_HITL_RESUME.md`。
- **V1 复用**：可参考 V1 `nodes.review` 的 `interrupt()` 概念；不假设生产可用。
- **测试**：resume 一次、重复 resume、恢复后重复提交、reject。
- **验收**：resume 输入只处理一次；副作用幂等；不自动循环；失败有明确状态。
- **风险**：Command/resume 语义、checkpoint 版本、重复执行。
- **指标**：resume 成功、重复副作用次数、循环次数。
- **估算**：1–2 人日。

### P0-06 [CRITICAL] `await_review` 与 `review` 职责决策

- **目标与价值**：明确等待节点是否负责原生 interrupt/resume，review 逻辑是否只处理人工决定。
- **对应 FR**：FR-09。
- **对应 ARCHITECTURE**：§3.2、§8。
- **前置依赖**：P0-05。
- **输入**：P0-05 结果、ARCHITECTURE v0.2 状态机。
- **输出**：ADR：等待节点/Review 节点职责、状态转换、API 入口、恢复语义。
- **预计文件**：`docs/v2/p0/P0-06_REVIEW_SEMANTICS.md`。
- **V1 复用**：V1 review 节点只作行为参考。
- **测试**：设计审查；状态转移表检查；无自动化循环。
- **验收**：明确“谁 interrupt、谁处理决定、谁触发下一次”；不得存在自动 re-review 路径。
- **风险**：职责错置导致 checkpoint 恢复困难。
- **指标**：决策项关闭数、未决项数。
- **估算**：0.5–1 人日。

### P0 出口条件

- P0-01～P0-06 均有真实结果记录；
- Provider 能力、Checkpointer、HITL 语义有明确结论；
- 失败项有替代方案或回退评审；
- 未执行的项目不得声称通过；
- 形成 `P0_TECH_VALIDATION.md` 汇总。

---

## 5. P1：基础数据与文档能力

### P1-01 [CRITICAL] V2 数据契约与状态模型

- **目标与价值**：实现 RunState、ParameterTask、Evidence、Candidate、Record、ValidationResult、Verdict、ReviewDecision 等契约。
- **对应 FR**：FR-05、FR-06、FR-09、FR-10、FR-12。
- **对应 ARCHITECTURE**：§6。
- **前置依赖**：Phase 0.7 契约确认；P0-06。
- **输入**：ARCHITECTURE §6 字段表、SCOPE 状态定义。
- **输出**：Pydantic v2 models、JSON schema、状态枚举、序列化测试。
- **预计文件**：`backend/app/schemas/v2/*.py`、`backend/tests/contract/test_v2_contracts.py`。
- **V1 复用**：参考 `schemas/parameter.py`；不直接沿用单记录/强制 row_index 结构。
- **测试**：Unit/Contract；多记录、状态分离、JSON round-trip。
- **验收**：多记录可表达；Evidence 支持 text/table；状态不混用。
- **风险**：契约过重、后续字段漂移。
- **指标**：Schema 覆盖、round-trip 通过率。
- **估算**：2 人日。

### P1-02 [CRITICAL] LDO Domain Skill 骨架

- **目标与价值**：建立版本化六参数定义、别名、单位、条件、合法来源、工具白名单、Prompt/校验声明。
- **对应 FR**：FR-02、FR-05、FR-06。
- **对应 ARCHITECTURE**：§5。
- **前置依赖**：P1-01；SCOPE D-01～D-04 至少形成 provisional 结论。
- **输入**：SCOPE §4、PRD、Gold 参数事实。
- **输出**：`manifest.yaml`、identity/units/conditions schema、provisional 标记、契约测试。
- **预计文件**：`backend/app/skills/ldo/*`、`backend/tests/contract/test_ldo_skill.py`。
- **V1 复用**：参考 `prompts.py`、`recovered_evidence.py` 的 family/units；不直接复制旧合并规则。
- **测试**：Unit/Contract；六参数、别名、单位、out-of-scope、pending 语义。
- **验收**：六参数存在；争议项有 provisional；无未经确认的冻结。
- **风险**：业务语义未冻结、别名冲突。
- **指标**：参数覆盖、provisional 数量、别名冲突数。
- **估算**：2 人日。

### P1-03 [PARALLEL] Parsing Adapter

- **目标与价值**：把 V1 PyMuPDF/Docling 能力适配为 V2 解析服务。
- **对应 FR**：FR-01。
- **对应 ARCHITECTURE**：§2、§11。
- **前置依赖**：P1-01。
- **输入**：文本层 PDF。
- **输出**：文本、表格、页码、cell/bbox、raw_structure 引用、错误状态。
- **预计文件**：`backend/app/parsing/pdf.py`、`tables.py`、`raw_structure.py`、测试。
- **V1 复用**：`PDFParser`、`TableParser`、`raw_structure.py`。
- **测试**：Integration；4 份现有 PDF；损坏/无文本层负例。
- **验收**：解析结果可追溯；不要求 OCR；错误明确。
- **风险**：Docling 版本漂移、table_id 变化。
- **指标**：解析成功率、页/表覆盖、耗时。
- **估算**：1–2 人日。

### P1-04 [CRITICAL] DocumentIndex 与 Evidence Store

- **目标与价值**：构建章节、表格、文本、脚注、单位提示的可追溯索引。
- **对应 FR**：FR-01、FR-05、FR-06。
- **对应 ARCHITECTURE**：§2、§6、§10。
- **前置依赖**：P1-03。
- **输入**：Parsing 输出、raw_structure。
- **输出**：DocumentIndex、EvidenceRef、EvidenceStore、内容哈希。
- **预计文件**：`backend/app/parsing/index.py`、`backend/app/schemas/evidence.py`、测试。
- **V1 复用**：raw_structure、PDFParser text blocks。
- **测试**：Contract/Integration；表格/文本/脚注/Features、无 row_index。
- **验收**：表格与文本证据都可表达；来源可回查；不强制 row_index。
- **风险**：大文件、跨页、索引字段设计。
- **指标**：索引覆盖、证据可回查率。
- **估算**：2 人日。

### P1-05 [PARALLEL] V1 Adapter 边界

- **目标与价值**：以 Adapter 形式接入 V1 解析、Logical、Validator 候选能力，避免重写。
- **对应 FR**：FR-01、FR-05、FR-06。
- **对应 ARCHITECTURE**：§11。
- **前置依赖**：P1-03、P1-04。
- **输入**：V1 模块、V2 契约。
- **输出**：Legacy adapters、兼容测试。
- **预计文件**：`backend/app/legacy/*.py`、`backend/tests/integration/test_legacy_adapters.py`。
- **V1 复用**：`PDFParser`、`TableParser`、`StructureRecovery`、`LogicalTableAdapter`、`DeepSeekExtractor`、`ParameterValidator`、`verify_evidence`。
- **测试**：Contract/Integration；V1 API 签名不变。
- **验收**：Adapter 不复制业务规则；V2 不直接依赖 V1 内部状态。
- **风险**：dict/状态契约不兼容。
- **指标**：Adapter 覆盖数、回归失败数。
- **估算**：1–2 人日。

### P1-06 [PARALLEL] P1 边界用例测试

- **目标与价值**：验证多料号、Min/Typ/Max、单位归一化、脚注/条件、Features 文本。
- **对应 FR**：FR-01、FR-05、FR-06。
- **对应 ARCHITECTURE**：§6、§7、§10。
- **前置依赖**：P1-04、P1-05。
- **输入**：合成/现有样本、Gold 事实。
- **输出**：回归测试集、fixture、测试报告。
- **预计文件**：`backend/tests/contract/test_p1_boundaries.py`。
- **V1 复用**：现有 units/evidence 测试作为起点。
- **测试**：Unit/Contract/Integration。
- **验收**：关键边界均有测试；不存在的覆盖明确标记。
- **风险**：样本不足、边界遗漏。
- **指标**：边界用例数、覆盖参数数。
- **估算**：1 人日。

### P1 出口条件

- V2 契约通过 contract tests；
- LDO Skill 六参数可加载；
- 文档可解析为 Index/Evidence；
- Features/table 两类证据可表达；
- 未修改 V1 旧接口。

---

## 6. P2：最小真实 Agent 闭环

### P2-01 [CRITICAL] Agent Planner

- **目标与价值**：根据 Skill + 文档索引生成 ExtractionPlan / ParameterTask。
- **对应 FR**：FR-03。
- **对应 ARCHITECTURE**：§3.2、§5。
- **前置依赖**：P1-02、P1-04。
- **输入**：Index、Skill、目标参数。
- **输出**：ExtractionPlan、任务范围、预算。
- **预计文件**：`backend/app/agent/planner.py`、测试。
- **V1 复用**：`TableSelector` 仅可作可选 ranker，不作硬门禁。
- **测试**：Unit/Contract；六参数、空计划、out-of-scope。
- **验收**：计划可执行；不需要用户指定页码/表。
- **风险**：LLM planner 不可控、空计划。
- **指标**：计划覆盖率、任务数、耗时。
- **估算**：2 人日。

### P2-02 [PARALLEL] Tool Registry 与 Schema

- **目标与价值**：定义只读工具、参数 schema、Skill 白名单。
- **对应 FR**：FR-04。
- **对应 ARCHITECTURE**：§4.3～§4.4。
- **前置依赖**：P0-01、P1-04。
- **输入**：工具清单、Evidence 契约。
- **输出**：ToolDefinition、JSON schema、注册表测试。
- **预计文件**：`backend/app/tools/registry.py`、`schemas.py`、测试。
- **V1 复用**：`validation/units.py` 作为 `normalize_unit` 基础。
- **测试**：Contract；工具输入/输出、非法 schema。
- **验收**：工具只读、白名单、schema 可校验。
- **风险**：工具粒度过细/过粗。
- **指标**：工具数、schema 校验通过率。
- **估算**：1–2 人日。

### P2-03 [PARALLEL] Tool Executor、预算与 Trace

- **目标与价值**：执行工具并记录调用、错误、耗时、证据。
- **对应 FR**：FR-04、FR-08。
- **对应 ARCHITECTURE**：§4.6～§4.8。
- **前置依赖**：P2-02。
- **输入**：ToolCall、白名单、预算。
- **输出**：ToolResult、ToolCallRecord、Trace。
- **预计文件**：`backend/app/tools/executor.py`、`observability/trace.py`、测试。
- **V1 复用**：units/normalization；不直接复用旧提取器。
- **测试**：Unit/Failure Injection；未授权、超时、预算、非法参数。
- **验收**：工具失败不猜测；调用可审计；预算生效。
- **风险**：Prompt Injection、超时、成本。
- **指标**：工具成功率、错误码分布、耗时。
- **估算**：2 人日。

### P2-04 [BLOCKER] 原生 Tool Calling Loop

- **目标与价值**：让模型通过原生 tools 自主选择工具并回填结果。
- **对应 FR**：FR-04。
- **对应 ARCHITECTURE**：§4.5～§4.6。
- **前置依赖**：P0-01、P2-02、P2-03。
- **输入**：任务上下文、工具 schema、模型响应。
- **输出**：tool-call loop、tool message 回填、最终结构化输出。
- **预计文件**：`backend/app/extraction/llm_client.py`、`tools/loop.py`、测试。
- **V1 复用**：仅参考 `DeepSeekExtractor` 的 JSON 校验/重试；不复用固定提取链。
- **测试**：Integration with recorded responses；真实 provider probe；无 tool 调用负例。
- **验收**：真实 tool_calls；不是固定 Python 链；失败可观察；预算生效。
- **风险**：Provider 不支持、模型不调用、token 爆炸。
- **指标**：tool_calls 数/轮、成功/失败、token。
- **估算**：2–3 人日。

### P2-05 [CRITICAL] Parameter Graph 骨架

- **目标与价值**：建立 load_context / retrieve / extract / evaluate / repair / verdict 路由骨架。
- **对应 FR**：FR-05、FR-08。
- **对应 ARCHITECTURE**：§3.3。
- **前置依赖**：P1-01、P2-04。
- **输入**：ParameterTask、mode。
- **输出**：ParameterState、mode 路由、Verdict 结构。
- **预计文件**：`backend/app/graphs/parameter_graph.py`、state.py、测试。
- **V1 复用**：无直接 Graph；可参考 V1 节点思路。
- **测试**：Contract/Integration；extract/revalidate 路由、无 DB、无 interrupt。
- **验收**：Parameter Graph 不写 DB、不 interrupt；Verdict 多记录。
- **风险**：Checkpoint/子图语义未定。
- **指标**：任务完成率、状态正确性。
- **估算**：2 人日。

### P2-06 [CRITICAL] Structured Extractor

- **目标与价值**：基于证据生成多条件、多值型候选，不编造来源。
- **对应 FR**：FR-05。
- **对应 ARCHITECTURE**：§3.3、§6。
- **前置依赖**：P1-01、P2-04。
- **输入**：EvidenceBundle、参数 schema。
- **输出**：ParameterCandidate[]。
- **预计文件**：`backend/app/extraction/structured.py`、测试。
- **V1 复用**：`DeepSeekExtractor` 的 JSON 校验、分块、来源恢复作为参考。
- **测试**：Unit/Contract；多记录、条件、证据、截断负例。
- **验收**：每条候选有证据；不编造；多记录不合并。
- **风险**：截断、多记录丢失、来源漂移。
- **指标**：schema 通过率、记录数、截断率、token。
- **估算**：2 人日。

### P2-07 [CRITICAL] 最小真实 Agent E2E

- **目标与价值**：跑通 PDF → Index → Task → tool_calls → 候选（不含 QG/DB）。
- **对应 FR**：FR-01、FR-03、FR-04、FR-05。
- **对应 ARCHITECTURE**：§3。
- **前置依赖**：P1、P2-01～P2-06。
- **输入**：一份文本层 LDO PDF。
- **输出**：真实 E2E 轨迹、候选、证据、失败记录。
- **预计文件**：`backend/tests/e2e/test_min_agent_loop.py`、demo。
- **V1 复用**：Parsing/Index/V1 adapters。
- **测试**：Integration；mock 回放 + 一次受控 provider probe。
- **验收**：真实 tool_calls 证据；候选有来源；无固定链。
- **风险**：Provider、成本、样本差异。
- **指标**：E2E 成功率、tool_calls、候选数、耗时/token。
- **估算**：2 人日。

### P2 出口条件

- 真实 provider-native tool_calls 有记录；
- 最小 Agent 闭环可跑；
- 候选有 EvidenceRef；
- 没有把固定 Python 链称为工具调用。

---

## 7. P3：统一校验与局部纠错

### P3-01 [CRITICAL] 统一 Validator 核心

- **目标与价值**：实现身份、数值、单位校验，建立唯一 V2 Validator。
- **对应 FR**：FR-06。
- **对应 ARCHITECTURE**：§7.1～§7.4。
- **前置依赖**：P1-01、P1-02、P2-06。
- **输入**：Candidate、Skill、Evidence。
- **输出**：ValidationResult、错误码。
- **预计文件**：`backend/app/validation/evaluator.py`、rules.py、测试。
- **V1 复用**：`ParameterValidator`、`rules.py`、`units.py` 作为候选逻辑来源。
- **测试**：Unit/Contract；五类校验中的身份/数值/单位。
- **验收**：唯一 Validator；无 Revalidator；错误码稳定。
- **风险**：V1 规则与 V2 多记录契约不兼容。
- **指标**：规则覆盖、错误分类准确率。
- **估算**：2 人日。

### P3-02 [PARALLEL] 条件、来源与证据校验

- **目标与价值**：实现条件、脚注、text/table 证据、Absolute Max 排除。
- **对应 FR**：FR-06。
- **对应 ARCHITECTURE**：§7.2～§7.3、§10.5。
- **前置依赖**：P1-04、P3-01。
- **输入**：Evidence、条件、来源章节。
- **输出**：条件/来源 ValidationResult。
- **预计文件**：`backend/app/validation/evidence.py`、conditions.py、测试。
- **V1 复用**：`verify_evidence`、`RecoveredEvidenceValidator` 作为候选。
- **测试**：Unit/Contract；Features 无 row_index、跨页、脚注、Abs Max。
- **验收**：高风险边界有测试；文本证据不强制 row。
- **风险**：条件解析误判、跨页来源丢失。
- **指标**：条件/来源错误率、边界用例通过。
- **估算**：2 人日。

### P3-03 [CRITICAL] evaluate 节点统一接入

- **目标与价值**：正常提取、Repair、人工复核共用同一个 evaluate 节点。
- **对应 FR**：FR-06、FR-09。
- **对应 ARCHITECTURE**：§3.3、§7.1。
- **前置依赖**：P2-05、P3-01、P3-02。
- **输入**：Candidate、mode。
- **输出**：ValidationResult[]、同一 Validator 调用。
- **预计文件**：`backend/app/graphs/parameter_graph.py`、测试。
- **V1 复用**：无直接节点；调用 V1 规则候选。
- **测试**：Integration；normal/repair/review 三入口。
- **验收**：三入口均调用同一 Validator；无第二套规则。
- **风险**：路径分叉、人工覆盖。
- **指标**：路径覆盖、调用一致性。
- **估算**：1–2 人日。

### P3-04 [CRITICAL] Repair Controller 与预算

- **目标与价值**：两轮局部 Repair、独立预算、停止条件。
- **对应 FR**：FR-07。
- **对应 ARCHITECTURE**：§7.5～§7.6。
- **前置依赖**：P3-03。
- **输入**：失败候选、RepairContext、预算。
- **输出**：新候选、Repair 记录、停止原因。
- **预计文件**：`backend/app/agent/repair.py`、budget.py、测试。
- **V1 复用**：`DeepSeekExtractor.retry_parameters` 作为参考；不直接复用整段逻辑。
- **测试**：Unit/Integration；成功、耗尽、重复失败、无新证据。
- **验收**：≤2 轮；不覆盖 validated；预算独立；不无限循环。
- **风险**：重复相同失败、成本。
- **指标**：Repair 成功率、轮次、预算耗尽数。
- **估算**：2 人日。

### P3-05 [PARALLEL] 状态语义与 Contract 测试

- **目标与价值**：落实 not_found/not_disclosed/pending/invalid/failed/out_of_scope/validated 及多记录聚合。
- **对应 FR**：FR-06、FR-08。
- **对应 ARCHITECTURE**：§6.3～§6.4。
- **前置依赖**：P1-01、P3-03。
- **输入**：状态契约、任务/记录样本。
- **输出**：状态契约测试、聚合测试。
- **预计文件**：`backend/tests/contract/test_status_semantics.py`。
- **V1 复用**：V1 `not_covered` 映射规则。
- **测试**：Unit/Contract。
- **验收**：状态不混用；task/record 分离；无记录状态可表达。
- **风险**：状态命名漂移。
- **指标**：状态覆盖、歧义数。
- **估算**：1 人日。

### P3 出口条件

- 正常提取、Repair、复核都走同一 evaluate；
- 五类校验和高风险边界通过测试；
- Repair 不超过 2 轮，预算独立；
- 多记录状态契约稳定。

---

## 8. P4：完整工作流与持久化

### P4-01 [CRITICAL] Document Graph 骨架

- **目标与价值**：实现 initialize/ingest/plan/dispatch/collect/gate/commit/export/finalize。
- **对应 FR**：FR-08、FR-10。
- **对应 ARCHITECTURE**：§3.2。
- **前置依赖**：P2、P3。
- **输入**：run 请求、runtime。
- **输出**：Document Graph、状态、路由。
- **预计文件**：`backend/app/graphs/document_graph.py`、state.py、routing.py、测试。
- **V1 复用**：V1 Pipeline 作为 adapter/参考，不沿用固定拓扑。
- **测试**：Integration；正常、失败、无记录。
- **验收**：节点/路由符合 ARCHITECTURE；Parameter Graph 是子图。
- **风险**：状态过大、节点耦合。
- **指标**：Graph 节点覆盖、运行成功率。
- **估算**：2–3 人日。

### P4-02 [PARALLEL] 并行 Dispatch 与 Reducer

- **目标与价值**：多参数任务并行、结果按 task_id 合并。
- **对应 FR**：FR-08。
- **对应 ARCHITECTURE**：§3.5、§9.3。
- **前置依赖**：P4-01、P0-02。
- **输入**：ParameterTask 批次。
- **输出**：并行执行、Reducer、冲突记录。
- **预计文件**：`backend/app/graphs/reducers.py`、测试。
- **V1 复用**：无。
- **测试**：Integration；乱序、重复、冲突。
- **验收**：顺序无关、任务隔离、不静默覆盖。
- **风险**：Checkpoint 交错、状态竞争。
- **指标**：并行任务数、冲突数。
- **估算**：1–2 人日。

### P4-03 [CRITICAL] HITL Review 与 await_review

- **目标与价值**：文档级复核、approve/correct/reject、统一 evaluate、防循环。
- **对应 FR**：FR-09。
- **对应 ARCHITECTURE**：§8.1～§8.4、P0-06。
- **前置依赖**：P4-01、P3-03、P0-05/06。
- **输入**：ReviewSubmission、pending records。
- **输出**：ReviewCycle、ReviewDecision、重校验、await_review。
- **预计文件**：`backend/app/hitl/service.py`、`graphs/document_graph.py`、测试。
- **V1 复用**：V1 `nodes.review` 的 interrupt 概念。
- **测试**：Integration；approve/correct/reject、重复提交、恢复。
- **验收**：approve/correct 必须重校验；不自动循环；新动作触发。
- **风险**：Checkpoint resume、并发覆盖。
- **指标**：复核动作数、重校验成功率、循环次数。
- **估算**：2–3 人日。

### P4-04 [CRITICAL] Quality Gate 与部分入库

- **目标与价值**：记录级门禁、合格记录先行提交、pending 不阻塞。
- **对应 FR**：FR-10。
- **对应 ARCHITECTURE**：§8.4～§8.6。
- **前置依赖**：P4-03、P3。
- **输入**：ValidationResult、候选、证据。
- **输出**：GateOutcome、committed/rejected、部分提交。
- **预计文件**：`backend/app/validation/gate.py`、`graphs/document_graph.py`、测试。
- **V1 复用**：无直接 QG；参考 V1 summary 状态。
- **测试**：Integration；无效/通过/人工 approve/部分提交。
- **验收**：approve 不绕过；无效不入库；部分提交正确。
- **风险**：状态并存、事务边界。
- **指标**：Gate 通过/拒绝、部分提交数。
- **估算**：2 人日。

### P4-05 [CRITICAL] SQLite Repository

- **目标与价值**：持久化文档/运行/任务/候选/证据/正式记录/复核/导出。
- **对应 FR**：FR-10、FR-11。
- **对应 ARCHITECTURE**：§9.1～§9.2、§9.5。
- **前置依赖**：P1-01、P4-04。
- **输入**：Gate 通过记录、运行元数据。
- **输出**：Repository、迁移、事务、唯一约束。
- **预计文件**：`backend/app/persistence/*`、`migrations/*`、测试。
- **V1 复用**：`artifact_store` 仅作参考；不把 JSON artifact 当 DB。
- **测试**：Integration；提交/回滚/唯一键/事务。
- **验收**：业务与运行分离；失败回滚；唯一约束生效。
- **风险**：SQLite 锁、schema 漂移。
- **指标**：提交成功率、冲突数、事务耗时。
- **估算**：2–3 人日。

### P4-06 [CRITICAL] Checkpoint 集成

- **目标与价值**：接入 P0 选定的 Checkpointer，支持 document/await_review 恢复。
- **对应 FR**：FR-12。
- **对应 ARCHITECTURE**：§9.4。
- **前置依赖**：P0-03/04、P4-01、P4-05。
- **输入**：RunState、artifact refs。
- **输出**：可用 checkpoint、恢复、失败任务定位。
- **预计文件**：`backend/app/checkpoint/*`、`tests/integration/test_checkpoint.py`。
- **V1 复用**：V1 InMemorySaver 仅作对照。
- **测试**：Integration；进程重启、await_review 恢复、任务失败恢复。
- **验收**：至少文档级恢复；不重复副作用；参数级能力按 P0 结论。
- **风险**：依赖兼容、checkpoint 大小、子图语义。
- **指标**：恢复成功率、checkpoint 大小、恢复耗时。
- **估算**：2 人日。

### P4-07 [CRITICAL] 幂等入库与恢复

- **目标与价值**：重复运行/重复提交/恢复不产生重复正式记录。
- **对应 FR**：FR-10、FR-12。
- **对应 ARCHITECTURE**：§9.6～§9.7。
- **前置依赖**：P4-05、P4-06。
- **输入**：execution_fingerprint、parameter_record_key。
- **输出**：幂等策略、重复提交测试。
- **预计文件**：`backend/app/persistence/idempotency.py`、测试。
- **V1 复用**：无；V1 file artifact 无法满足。
- **测试**：Integration/Failure Injection；重复 run、重复 review、部分恢复。
- **验收**：正式记录不重复；未提交可继续。
- **风险**：业务键错误、部分提交。
- **指标**：重复记录数、幂等命中率。
- **估算**：1–2 人日。

### P4-08 [PARALLEL] 导出与 Run Report

- **目标与价值**：CSV/JSON 导出、Trace、Token/成本/耗时。
- **对应 FR**：FR-11、FR-14。
- **对应 ARCHITECTURE**：§10.7。
- **前置依赖**：P4-04、P4-05。
- **输入**：正式记录、运行数据。
- **输出**：CSV/JSON、RunReport、错误码、敏感信息过滤。
- **预计文件**：`backend/app/export/*`、`observability/run_report.py`、测试。
- **V1 复用**：`mvp_demo` 的 CSV 字段作为参考，不直接作为生产。
- **测试**：Contract/Integration；字段完整、无密钥、版本。
- **验收**：CSV/JSON 一致；可追溯；无敏感信息。
- **风险**：字段漂移、数据量。
- **指标**：导出完整率、耗时。
- **估算**：1–2 人日。

### P4-09 [CRITICAL] Failure Injection 与恢复 E2E

- **目标与价值**：验证工具超时、模型失败、DB 冲突、进程中断等。
- **对应 FR**：FR-04、FR-07、FR-08、FR-09、FR-10、FR-12。
- **对应 ARCHITECTURE**：§13.4。
- **前置依赖**：P4-01～P4-08。
- **输入**：故障注入场景。
- **输出**：测试报告、修复清单。
- **预计文件**：`backend/tests/failure/*`、`tests/e2e/*`。
- **V1 复用**：现有 mock/failure 测试思路。
- **测试**：Failure Injection/E2E。
- **验收**：不重复入库、不无限循环、状态明确。
- **风险**：测试复杂度。
- **指标**：故障恢复率、重复记录数、平均恢复耗时。
- **估算**：2 人日。

### P4 出口条件

- Document Graph 可编排真实 Parameter Graph；
- HITL approve/correct/reject 可执行；
- 合格记录可部分入库；
- SQLite/Checkpoint/幂等可用；
- 故障恢复不重复正式记录。

---

## 9. P5：评估与项目交付

### P5-01 [CRITICAL] 统一 Gold Adapter 与 Coverage

- **目标与价值**：适配现有冻结 76 条 Gold，支持六参数 coverage、not_evaluable。
- **对应 FR**：FR-14。
- **对应 ARCHITECTURE**：§10.1～§10.4。
- **前置依赖**：P1-01、P3、P4-04。
- **输入**：冻结 Gold、适配规则、预测记录。
- **输出**：GoldAdapter、coverage、match、report。
- **预计文件**：`backend/app/evaluation/gold_adapter.py`、coverage.py、测试。
- **V1 复用**：`ab_scoring`、Gold 现有字段。
- **测试**：Contract/Regression；dropout/quiescent/shutdown、accuracy 不误映射。
- **验收**：不修改 Gold；覆盖缺口 `not_evaluable`；局部结果不冒充六参数。
- **风险**：旧 identity 映射错误。
- **指标**：覆盖记录数、not_evaluable 范围、匹配率。
- **估算**：2 人日。

### P5-02 [HUMAN] 缺失参数标注补充

- **目标与价值**：补充 input_voltage、output_voltage、output_current；修订不完整标注。
- **对应 FR**：FR-02、FR-14。
- **对应 ARCHITECTURE**：§10。
- **前置依赖**：P5-01、标注规范。
- **输入**：Datasheet、现有 Gold、标注规范。
- **输出**：统一 LDO Gold Dataset 新版本（不修改冻结原文件）。
- **预计文件**：数据目录（不提交原始 PDF/Gold 到公开仓库）、标注记录。
- **V1 复用**：现有 Gold 审核流程。
- **测试**：标注 QA、覆盖率、抽样复核。
- **验收**：六参数约定范围有审核通过标注；不虚构记录。
- **风险**：人工成本、语义争议、时间。
- **指标**：新增标注数、覆盖率、审核通过率。
- **估算**：数据工作，不计入 41–59 人日软件估算。

### P5-03 [CRITICAL] Metrics / Evaluation Runner

- **目标与价值**：生成质量指标和运行指标，区分 not_evaluable。
- **对应 FR**：FR-14。
- **对应 ARCHITECTURE**：§10.3～§10.7。
- **前置依赖**：P5-01、P4-08。
- **输入**：预测、Gold、run trace。
- **输出**：指标报告、覆盖报告、成本/耗时。
- **预计文件**：`backend/app/evaluation/metrics.py`、report.py、测试。
- **V1 复用**：`ab_scoring` 指标思路。
- **测试**：Unit/Regression；分母、not_evaluable、无审计、Features 证据。
- **验收**：指标可复现；不虚构；运行指标不被 Gold 阻塞。
- **风险**：匹配循环、分母错误。
- **指标**：P/R/F1、分项准确率、自动完成率、Repair/Workflow 成功率、token/成本。
- **估算**：2 人日。

### P5-04 [CRITICAL] E2E 与回归

- **目标与价值**：覆盖 A 功能验收、B 质量验收材料、V1 回归。
- **对应 FR**：FR-01～FR-14。
- **对应 ARCHITECTURE**：§13.5。
- **前置依赖**：P1～P4、P5-01/03。
- **输入**：4 份现有样本、统一 Gold、测试场景。
- **输出**：E2E 报告、回归报告、质量覆盖报告。
- **预计文件**：`backend/tests/e2e/*`、`regression/*`、报告。
- **V1 复用**：现有 528 测试基线。
- **测试**：E2E/Regression/Failure Injection。
- **验收**：A 功能验收通过；B 质量验收在标注完成后评估；不冒充泛化。
- **风险**：样本不足、Provider 波动、成本。
- **指标**：E2E 成功、回归通过、覆盖范围、成本。
- **估算**：2 人日。

### P5-05 [CRITICAL] 文档、演示与交付

- **目标与价值**：README、架构图、运行演示、面试材料；不虚构结果。
- **对应 FR**：全部；JD 全部。
- **对应 ARCHITECTURE**：§2、§13。
- **前置依赖**：P5-04。
- **输入**：代码、测试、指标、运行记录。
- **输出**：README、架构图、Demo、指标表、限制说明。
- **预计文件**：`README.md`、`docs/`、demo 脚本/视频说明。
- **V1 复用**：现有 README/MVP 报告格式。
- **测试**：文档命令可复现；无密钥。
- **验收**：不虚假宣传；已知限制清楚；可复现命令。
- **风险**：过度宣传、不可复现。
- **指标**：演示成功、文档命令通过、限制条目。
- **估算**：2–3 人日。

### P5 出口条件

- 统一 Gold Adapter/coverage 可用；
- A 功能验收完成；
- B 质量验收材料完整（需补标）；
- E2E/回归通过；
- 文档和演示真实。

---

## 10. 任务依赖与关键路径

### 10.1 关键路径

```text
Phase 0.7
→ P0-01 (Provider tools)
→ P0-05/P0-06 (HITL semantics)
→ P1-01 (contracts)
→ P1-02 (Skill)
→ P1-04 (Index/Evidence)
→ P2-04 (tool loop)
→ P2-05/P2-06 (Parameter Graph + extractor)
→ P3-01/P3-03 (unified Validator/evaluate)
→ P3-04 (Repair)
→ P4-01 (Document Graph)
→ P4-03 (HITL)
→ P4-04 (Quality Gate)
→ P4-05/P4-06/P4-07 (DB/Checkpoint/idempotency)
→ P5-01/P5-03/P5-04
```

### 10.2 可并行任务

- P0-02 / P0-03 / P0-04（在 P0-01 之外可并行）。
- P1-03 / P1-05 / P1-06。
- P2-02 / P2-03。
- P3-02 / P3-05。
- P4-02 / P4-08。
- P5-01 / P5-02（数据准备与适配可并行）。
- P5-05（在 P5-04 后）。

### 10.3 阻塞任务

- P0-01：Provider 原生 tools 不成立则 FR-04 不成立。
- P0-05/P0-06：HITL 恢复语义不明确则 P4-03 不能可靠实现。
- P1-01：契约不冻结则 P2/P3 会返工。
- P2-04：真实 Tool Calling 不成立则 Agent 主体不成立。
- P3-03：evaluate 不统一会产生两套校验。
- P4-04：Quality Gate 不统一会导致非法入库。
- P4-06/P4-07：恢复/幂等不成立则不能声称生产可用。

### 10.4 后续增强任务

- OCR/VLM。
- 多文档批处理。
- 长期领域 Memory。
- 非 LDO Skill。
- 完整 HITL UI。
- 生产 PostgreSQL/队列。

---

## 11. 测试计划

| 层级 | 覆盖 | 执行阶段 |
|---|---|---|
| Unit | 契约、状态、单位、身份、Repair 策略 | P1～P3 |
| Contract | Tool schema、Graph state、ReviewDecision、QG | P1～P4 |
| Integration | parse→index→tool→extract、review→evaluate→gate→commit | P2～P4 |
| Regression | V1 528/392/254 基线、Gold 现状 | P1～P5 |
| E2E | 4 份样本、六参数任务、部分入库、导出 | P5 |
| Failure Injection | 工具超时、模型失败、DB 冲突、checkpoint 崩溃 | P0、P4、P5 |

原则：

- 不真实调用 LLM 的 CI 测试使用记录回放/mock。
- P0 Provider probe 单独执行，需要明确授权。
- 不虚构测试通过数。
- 不把 mock 通过等同于在线效果。
- 质量指标只在完整标注范围计算；运行指标不依赖 Gold。
- 错误入库率使用已审计记录为分母，注明审计覆盖。

---

## 12. 每阶段 Definition of Done

### Phase 0.7

- D-01～D-12 有明确状态；
- PRD/SCOPE/ARCHITECTURE 一致性检查完成；
- HITL 语义、指标口径、Features 证据字段有结论；
- P0 技术验证计划获批。

### P0

- 6 个 probe 有真实结果；
- 失败项有决策/回退；
- 没有把推测写成验证成功。

### P1

- 契约、Skill、Index、Evidence 通过测试；
- 六参数可加载；
- V1 接口未破坏；
- Features 文本证据可表达。

### P2

- 真实原生 tool_calls 闭环；
- 候选有证据；
- 无固定 Python 伪工具链。

### P3

- 一个统一 Validator/evaluate；
- 正常、Repair、复核共用同一校验；
- 2 轮 Repair 和独立预算。

### P4

- Document Graph、HITL、QG、SQLite、Checkpoint 可用；
- 部分入库、恢复、幂等通过；
- 无 approve 绕过 Gate。

### P5

- Gold Adapter、指标、E2E、回归、文档完成；
- A 功能验收完成；
- B 质量验收材料完成（需补标）；
- 不虚构成绩。

---

## 13. 关键风险与应对

| 风险 | 阶段 | 应对 |
|---|---|---|
| Provider 不支持 tools | P0 | 停止/回评审；不伪装 |
| Send/Reducer 行为不符 | P0 | 调整 reducer 或状态设计 |
| 子图 Checkpoint 不可靠 | P0 | 文档级恢复 + 任务重派；不宣称参数级 |
| SQLite Saver 依赖冲突 | P0 | 选官方/自定义；不把 JSON 快照当等价 |
| HITL interrupt/resume 语义不清 | P0 | P0-05/06 决策，固定 await_review |
| 业务语义未冻结 | P1 | provisional Skill；不冻结争议项 |
| Features 证据无 row_index | P1 | Evidence 支持 text-only |
| Gold 缺 input/output/output_current | P5 | 补标；not_evaluable |
| 多记录 reducer 冲突 | P2/P4 | task_id + candidate_version；显式冲突 |
| 部分入库状态复杂 | P4 | run_status/commit_state/review_state |
| SQLite 写锁 | P4 | 单写者、短事务、WAL |
| 成本/延迟 | P2～P5 | 并发 3、预算、缓存只读结果 |
| Prompt Injection | P2 | 只读白名单、schema、证据回查 |
| V1 适配漂移 | P1 | Adapter contract tests |

---

## 14. FR-01～FR-14 覆盖追踪

| FR | 主要任务 | 阶段 |
|---|---|---|
| FR-01 | P1-03、P1-04 | P1 |
| FR-02 | P1-02 | P1 |
| FR-03 | P2-01 | P2 |
| FR-04 | P0-01、P2-02/03/04 | P0/P2 |
| FR-05 | P1-01、P2-05/06 | P1/P2 |
| FR-06 | P3-01/02/03/05 | P3 |
| FR-07 | P3-04 | P3 |
| FR-08 | P0-02、P4-01/02 | P0/P4 |
| FR-09 | P0-05/06、P4-03 | P0/P4 |
| FR-10 | P4-04/05/07 | P4 |
| FR-11 | P4-08 | P4 |
| FR-12 | P0-03/04、P4-06/07 | P0/P4 |
| FR-13 | 后续增强，不在 MVP | 后续 |
| FR-14 | P5-01/03/04 | P5 |

---

## 15. 招聘 JD 七项能力覆盖

| JD | 主要任务 | 交付证据 |
|---|---|---|
| JD 1 Agent 主体/Skill/工具/Workflow/自动化 | P1-02、P2、P4 | 双 Graph、Skill、Tool loop、QG |
| JD 2 Agent 框架/Prompt/Memory/Tool/任务拆解/多轮 | P2-01/04/05、P3-04、P4-06 | Planner、tool calls、Repair、Checkpoint |
| JD 3 复杂版式/并行/重试/纠错/调度 | P0-02、P3-04、P4-02/09 | 并行、预算、Repair、故障恢复 |
| JD 4 多模态/OCR/图文/表格公式/结构化 | P1-03/04、P5 后续 | 文本/表格证据；OCR/VLM 后续 |
| JD 5 数据集/清洗/标注/质量治理 | P5-01/02/03 | 统一 Gold Adapter、补标、覆盖 |
| JD 6 业务协作/场景/落地/指标/验收 | P4-08、P5-04/05 | RunReport、A/B 验收、文档 |
| JD 7 平台迭代/AI 化/上线/排障/复盘 | P4、P5-04/05 | API/CLI、Trace、回归、Demo |

---

## 16. 技术面试与简历指标沉淀

可沉淀的真实材料：

1. Provider-native `tool_calls` 轨迹与失败记录。
2. 双 Graph 架构图与 Reducer/Checkpoint 说明。
3. 统一 Validator 的五类检查和错误码。
4. 两轮 Repair 的成功/耗尽案例。
5. HITL approve/correct/reject 与防循环状态机。
6. 记录级 Quality Gate + 部分入库 + 幂等证据。
7. 统一 Gold Adapter、coverage、`not_evaluable` 报告。
8. E2E 运行报告、Token、耗时、成本。
9. V1 复用边界与 Adapter 迁移记录。
10. 真实限制与未验证项，不包装为成功。

禁止：

- 编造测试通过数；
- 编造质量提升百分比；
- 把 mock 结果写成在线效果；
- 把设计组件写成已实现。

---

## 17. Phase 0.7 设计冻结检查点

### 17.1 必须检查

| 编号 | 检查项 | 通过条件 |
|---|---|---|
| DF-01 | SCOPE D-01～D-12 状态 | 每项有明确状态；未确认项不标冻结 |
| DF-02 | PRD 与 SCOPE 一致性 | 无未记录冲突 |
| DF-03 | ARCHITECTURE 与 SCOPE 一致性 | 无未记录冲突 |
| DF-04 | HITL interrupt/resume 语义 | await_review/review 职责确定 |
| DF-05 | 质量指标 vs 运行指标 | 分开定义；not_evaluable 明确 |
| DF-06 | 错误入库率分母 | 已审计记录为分母；覆盖范围注明 |
| DF-07 | Features 文本证据字段 | 不强制 table_id/row_index |
| DF-08 | 六参数语义与业务边界 | D-01～D-04 有结论或明确 provisional |
| DF-09 | P0 技术假设 | Provider、Send、Checkpoint、interrupt 已验证或标记待验证 |
| DF-10 | 测试与验收口径 | A/B 验收分层明确 |

### 17.2 未冻结项

以下必须保持“待确认”，不得在 Phase 0.7 擅自写入已冻结：

- D-01 六参数最终清单/补标范围；
- D-02 quiescent/ground 语义；
- D-03 output_current 语义；
- D-04 shutdown/standby 合并策略；
- D-05 多料号冲突处理；
- D-06 跨页/合并单元格覆盖；
- D-07 HITL 部分入库细节；
- D-08 指标阈值；
- D-09 导出 Schema；
- D-10 安全/访问控制；
- D-11 Absolute Max 规则细节；
- D-12 后续增强优先级。

---

## 18. Phase 1 启动条件

Phase 1 正式开发前必须满足：

1. Phase 0.7 冻结检查通过；
2. P0-01 Provider tools 有明确结论；
3. P0-03/04 Checkpointer 有可行方案或明确降级；
4. P0-05/06 HITL interrupt/resume 语义确定；
5. P1 契约、Skill、Index/Evidence 设计已确认；
6. SCOPE 未决项不会阻塞 P1；
7. 测试基线明确（528/392/254/138 口径）；
8. 不修改冻结 Gold；
9. 未冻结决策有负责人和时间点；
10. 未验证能力不写入 README/简历结论。

---

## 附录 A：任务索引

| 阶段 | 任务 |
|---|---|
| P0 | P0-01 原生 Tool Calling；P0-02 Send/Reducer；P0-03 子图 Checkpoint；P0-04 持久化 Checkpointer；P0-05 interrupt/resume；P0-06 await_review/review |
| P1 | P1-01 契约；P1-02 Skill；P1-03 Parsing；P1-04 Index/Evidence；P1-05 V1 Adapter；P1-06 边界测试 |
| P2 | P2-01 Planner；P2-02 Registry；P2-03 Executor；P2-04 Tool Loop；P2-05 Parameter Graph；P2-06 Extractor；P2-07 最小 E2E |
| P3 | P3-01 Validator；P3-02 Evidence/Condition；P3-03 evaluate；P3-04 Repair；P3-05 状态测试 |
| P4 | P4-01 Document Graph；P4-02 并行；P4-03 HITL；P4-04 QG；P4-05 SQLite；P4-06 Checkpoint；P4-07 幂等；P4-08 导出；P4-09 故障注入 |
| P5 | P5-01 Gold Adapter；P5-02 补标；P5-03 Metrics；P5-04 E2E；P5-05 文档交付 |

## 附录 B：本阶段只读边界

- 只新增 `docs/v2/ROADMAP.md`。
- 未修改 PRD、SCOPE、ARCHITECTURE、Phase 0.1/0.2 文档。
- 未修改业务源码、测试、依赖。
- 未修改冻结 Gold。
- 未调用真实 LLM API。
- 未实现 Graph、Tool、Validator 或数据库。
- 未创建 ROADMAP 之外的业务文件。
- 未执行 `git add`、`commit`、`push`。
- 未开始 Phase 1。
