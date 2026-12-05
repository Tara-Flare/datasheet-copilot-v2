# Datasheet Copilot V2.0 — SCOPE

**版本：** v0.2\
**状态：** 功能边界评审稿，尚未冻结\
**阶段：** Phase 0.4 — 功能边界设计\
**上游文档：** `docs/v2/PRD.md` v0.5、`docs/v2/PHASE_0.2_DESIGN_DECISIONS.md`、`docs/PHASE_0.1_ARCHITECTURE_AUDIT.md`

> 本文件只定义 V2.0 MVP 的功能边界、验收深度和待确认决策，不定义 Graph、State、Tool Registry、数据库 Schema 等实现。
>
> 本文件不修改 PRD、Phase 0.1/0.2 报告、源码、测试或依赖。

> **G4 统一提参规范：** 本文件涉及参数身份、数值、单位、Min/Typ/Max、行级条件、表头公共条件、脚注、型号范围与证据的语义，统一以 `docs/v2/evaluation/EXTRACTION_SPEC.md` 为准。公共条件中的引用不强制展开为其他独立参数行的具体数值；项目定位是 Datasheet 结构化提参，不是硬件知识推理。

---

## 目录

1. [文档控制与结论摘要](#1-文档控制与结论摘要)
2. [MVP 目标与 In/Out 总表](#2-mvp-目标与-inout-总表)
3. [FR-01～FR-14 的 MVP 边界](#3-fr-01fr-14-的-mvp-边界)
4. [六类 LDO 参数语义定义](#4-六类-ldo-参数语义定义)
5. [PDF、多型号与多条件范围](#5-pdf多型号与多条件范围)
6. [Agent 最小可验收能力](#6-agent-最小可验收能力)
7. [Checkpoint、数据库、幂等与导出](#7-checkpoint数据库幂等与导出)
8. [统一 LDO Gold Dataset 与评估口径](#8-统一-ldo-gold-dataset-与评估口径)
9. [后续增强与优先级](#9-后续增强与优先级)
10. [明确排除项](#10-明确排除项)
11. [MVP 验收场景与 Definition of Done](#11-mvp-验收场景与-definition-of-done)
12. [待确认决策与技术风险](#12-待确认决策与技术风险)
13. [招聘 JD 覆盖关系](#13-招聘-jd-覆盖关系)
14. [附录：统一 LDO Gold Dataset 当前覆盖事实](#14-附录统一-ldo-gold-dataset-当前覆盖事实)

---

## 1. 文档控制与结论摘要

### 1.1 版本历史

| 版本 | 状态 | 说明 |
|---|---|---|
| v0.1 | 功能边界评审稿 | 基于 PRD v0.5 与现有 Gold 数据，定义 MVP 范围、六参数语义、FR 边界、Agent 最小能力、持久化/评估边界、验收场景与待确认决策 |
| v0.2 | 功能边界评审稿 | 统一为单一 LDO Gold Dataset；取消 Gold-A/B/C 数据集命名；修订标注完整性、评估匹配、两类 MVP 验收、合法来源、HITL 部分入库和真实招聘 JD 映射 |

### 1.2 结论摘要

1. **MVP 首期聚焦文本层 LDO Datasheet、单文档、六个参数。**
2. **六参数为暂定范围，不是已冻结定义**：`input_voltage`、`output_voltage`、`output_current`、`quiescent_current`、`dropout_voltage`、`shutdown_current`。
3. **V2.0 只维护一个统一的 LDO Gold Dataset。**
   - 现有 4 份 Datasheet、76 条冻结 Gold 作为历史人工标注资产，不修改、不重命名。
   - 通过版本化适配规则复用符合六参数定义的记录。
   - 缺失参数在后续数据准备阶段补充标注，与历史适配结果共同构成统一数据集。
   - 不再使用 Gold-A、Gold-B、Gold-C 作为数据集名称。
4. **现有 76 条冻结 Gold 不是六参数独立测试集。** 当前覆盖情况：
   - `dropout` 8 条；
   - 无负载 `ground_current` 6 条；
   - `shutdown_current` 10 条（其中严格 shutdown 6 条、standby 4 条，现有 Gold 统一标为 shutdown_current）；
   - `input_voltage`、`output_voltage`、`output_current` 直接 Gold 记录为 0；
   - 现有 `accuracy` 7 条是输出精度记录，不能未经定义直接当作 `output_voltage`。
5. **`quiescent_current` 必须仅限无负载、器件使能状态。**
   - V1 Gold 中 `ground_current` 同时包含无负载 IQ 与带载 ground current，不能直接全部映射为 quiescent。
6. **`output_current` 不得与 current limit / short-circuit current 合并。**
7. **`shutdown_current` 与 `standby_current` 不得仅凭名称相似合并。**
   - 保留原始名称、禁用状态和条件；推荐使用 canonical disabled-state + 条件模式，但该决策仍待确认。
8. **合法来源必须区分章节类型。**
   - Absolute Maximum Ratings 不得作为六参数推荐工作值来源。
   - Features 等章节只在规格声明明确、可回查、有适用型号信息时接受；模糊营销描述不构成可靠证据。
   - Current Limit / Short-circuit Current Limit / 测试条件中的 IOUT 不得当作 Output Current。
9. **Native Tool Calling、Repair、Workflow、HITL 均需有最小可验收能力，不以“代码中有函数”作为完成。**
10. **MVP 采用两个验收层次**：Agent 功能验收与 MVP 完整质量验收。
    - Agent 功能验收不要求当前已完成全部人工补标。
    - MVP 完整质量验收必须在统一 LDO Gold Dataset 覆盖六参数约定评估范围后才能进行。
11. **评估必须区分参数准确率、Agent 任务自动完成率、Repair 成功率、工作流成功率和错误入库率。**
    - 标注不完整的范围标记 `not_evaluable`，不计算正式指标，不把未标注预测计为 FP，不把缺失 Gold 表示为 0。
12. **存在若干待确认决策，不阻塞进入 ARCHITECTURE，但会阻塞参数定义冻结和正式评估口径冻结。**

---

## 2. MVP 目标与 In/Out 总表

### 2.1 MVP 目标

MVP 要证明：

- Agent 能对一份文本层 LDO Datasheet 进行任务规划；
- 模型能通过原生 Tool Calling 选择授权工具获取证据；
- 能生成多条件、多值型、可追溯的结构化参数候选；
- 能进行规则与证据校验；
- 能进行最多两轮局部 Repair；
- 能进行文档级集中人工复核，并保证人工操作不绕过 Quality Gate；
- 能进行记录级门禁、允许通过门禁的记录部分入库、查询和 CSV/JSON 导出；
- 能在统一 LDO Gold Dataset 的已完整标注范围内给出真实、可复现的局部指标；
- 不虚构六参数整体成绩，不把未完成标注的范围表示为 0 准确率或 F1。

### 2.2 In Scope / Out of Scope 总表

| 范围 | In Scope（MVP） | Out of Scope（MVP） |
|---|---|---|
| 器件 | LDO | 非 LDO、通用元器件知识库 |
| 文档 | 有文本层 PDF、单文档 | 扫描件、OCR/VLM、多文档批处理 |
| 语言 | 现有 4 份英文 LDO 样本作为验收样本 | 其他语言不承诺 |
| 参数 | 六个暂定参数 | PSRR、noise、line/load regulation、UVLO、accuracy、current limit、short-circuit 等作为正式 MVP 参数 |
| 结构 | 文本、表格、页码、行/单元格/脚注来源 | 复杂跨页续表全自动恢复、复杂合并单元格全自动重建 |
| 多型号 | 文档中有明确型号/变体列或分节时可保留适用范围 | 型号/变体无法可靠识别时自动猜测 |
| 多条件 | 支持同一参数多条件多记录 | 跨条件自动合并、平均或择优 |
| Agent | Planner、原生 Tool Calling、Repair、Workflow、HITL | 自主无限循环、无预算 Agent |
| 工具 | 章节、表格、原文、脚注、证据映射、单位转换等只读工具 | 写数据库、导出、任意代码/HTTP/SQL 工具 |
| 持久化 | 轻量本地持久化（SQLite 方向） | 分布式数据库、HA、队列集群 |
| Checkpoint | 文档级/任务级恢复，允许安全重放 | 所有外部调用绝对 exactly-once |
| HITL | 文档级集中复核；记录级独立 Quality Gate；通过门禁记录部分入库 | 完整前端复核工作台、复杂权限体系 |
| 导出 | CSV/JSON 最小字段集 | 大规模批量导出、第三方系统同步 |
| 评估 | 统一 LDO Gold Dataset 局部回归 + 标注覆盖缺口报告 | 宣称 76 条 Gold 是六参数独立测试集 |
| 数据标注 | 现有 76 条历史 Gold 适配 + 后续补充人工标注 | 当前阶段立即完成全部补标、修改冻结 Gold |
| 安全 | API Key 保护、日志脱敏、单用户本地运行 | 多租户、RBAC、企业级审计合规 |

> “SQLite 方向”是 MVP 推荐方案；最终存储方案待 ARCHITECTURE 设计确认。

---

## 3. FR-01～FR-14 的 MVP 边界

| FR | MVP 实现边界 | 验收深度 | MVP 不要求 |
|---|---|---|---|
| FR-01 PDF 解析 | 文本层 PDF；文本、表格、页码、表格/行/单元格来源；解析失败明确报错 | 至少 4 份现有 LDO PDF 可解析；参数可追溯到来源 | OCR/VLM、扫描件、复杂版面全自动恢复 |
| FR-02 Domain Skill | 版本化 LDO Skill；六参数定义、别名、单位、条件、范围、工具白名单 | Skill 版本进入运行记录；out-of-scope 显式标记 | 通用电子元器件 Skill |
| FR-03 Agent 任务规划 | 根据文档索引 + Skill + 目标参数生成任务；不要求用户指定页码/表 | 至少为一份 LDO 生成六参数任务；空计划/不支持参数有明确错误 | LLM 全自动规划所有文档结构、复杂依赖图 |
| FR-04 Tool Calling | 原生 Tool Calling；至少章节/表格/原文/脚注中的两类工具在验收中被模型实际选择 | 有真实 tool call 轨迹；未授权/非法参数被拦截；工具失败不猜测 | 任意工具生态、MCP 全量集成、工具市场 |
| FR-05 结构化提取 | 多条件、多值型、多型号适用性、原始名/标准名、原始/规范单位 | Schema 合法；每条记录有证据；多条件不合并 | 任意复杂公式自动求值、跨文档合并 |
| FR-06 参数校验 | 身份、数值、单位、条件、来源五类校验；稳定错误码 | 五类错误可分别识别；无证据不得 validated；歧义进入复核 | 全品类电气规则、所有厂商专有规则 |
| FR-07 自动纠错 | 只对失败参数；最多两轮；基于错误与证据缺口 | 至少一个成功修复场景；至少一个预算耗尽场景 | 无限重试、全文档重跑式纠错 |
| FR-08 Workflow 调度 | 受控并发；任务状态；技术 Retry / 业务 Repair / Replan 分开计数 | 状态可查询；并发上限生效；失败隔离；可恢复 | 分布式任务队列、多机调度 |
| FR-09 人工复核 | 文档级集中复核；approve/correct/reject；修改后重校验；复核不阻塞其他已通过记录 | 三种动作可用；approve 不等于 validated；修改后过 Quality Gate；部分记录可独立入库 | 完整复核 UI、复杂权限 |
| FR-10 质量门禁与入库 | 记录级独立 Quality Gate；部分入库；幂等写入；无效记录拒绝 | 无效记录不入库；人工操作不绕过 Gate；重复运行不重复；部分完成状态可表达 | 企业级多库同步、复杂审批流 |
| FR-11 查询与导出 | 按器件/型号/run/状态查询；CSV/JSON 最小字段 | 字段完整、可追溯、无密钥泄露 | 大规模报表、第三方系统推送 |
| FR-12 Memory / Checkpoint | 短期任务记忆；文档/任务检查点；安全重试/重放 | 恢复可继续；副作用幂等；正式记录不重复 | 长期领域 Memory、跨项目记忆 |
| FR-13 多模态增强 | 不在 MVP；扫描件明确提示不支持或待增强 | MVP 不以 OCR/VLM 为阻塞 | OCR/VLM 全量接入 |
| FR-14 评估与监控 | 统一 LDO Gold Dataset 局部回归 + 标注覆盖缺口 + 成本/耗时；指标按 §8 口径 | 指标可复现；不虚构成绩；未完整标注范围输出 `not_evaluable`；不把 76 条当六参数测试集 | 完整监控看板、在线 A/B、自动调参 |

---

## 4. 六类 LDO 参数语义定义

> 本章定义的是 **MVP 业务语义草案**，不是已冻结最终规范。凡标注“待确认”的条目，不得在实现中擅自冻结。

### 4.1 `input_voltage`

| 项目 | 定义 |
|---|---|
| 业务定义 | 器件推荐工作输入电压范围（Recommended Operating Input Voltage），不是绝对最大额定值，也不是 UVLO 阈值 |
| 包含项 | Recommended Operating Conditions / Electrical Characteristics 中 VIN 的 min/max；带温度、型号/变体条件 |
| 排除项 | Absolute Maximum Ratings 中的 VIN；UVLO rising/falling threshold；EN/UV 引脚阈值；Absolute Maximum 与 Recommended 混合 |
| 必需条件 | 数据表章节为推荐工作条件或电气特性；适用型号/变体；温度条件（若表头/脚注给出） |
| 来源要求 | 页码、表格、行、表头/脚注；来源章节类型必须可识别 |
| Gold 直接覆盖 | 0 条 |
| 决策状态 | 参数保留；语义待 D-01 确认；Absolute Max 排除规则待 D-11 确认 |

### 4.2 `output_voltage`

| 项目 | 定义 |
|---|---|
| 业务定义 | 稳压输出设定电压/输出电压范围，即在给定条件与型号变体下的 VOUT |
| 包含项 | Electrical Characteristics 中显式 VOUT 行；min/typ/max；VIN、IOUT、TA/TJ、variant 条件 |
| 排除项 | Output Voltage Accuracy 百分比/误差带（非 MVP 参数）；Line/Load Regulation；Absolute Maximum；仅由模型常识推断的标称值 |
| 必需条件 | 明确 VOUT 行；条件完整；型号/变体适用 |
| 来源要求 | 页码、表格、行、表头/脚注 |
| Gold 直接覆盖 | 0 条 |
| Gold 邻近记录 | 7 条 `accuracy`（AP2112 1 条、NCP170 6 条），但它们当前身份是 accuracy，不是 output_voltage；未经定义不得直接计入 |
| 决策状态 | 参数保留；VOUT 与 accuracy 的边界待 D-01 确认 |

### 4.3 `output_current`

| 项目 | 定义 |
|---|---|
| 业务定义 | 器件额定/最大连续输出电流能力，即器件可提供的输出电流规格 |
| 包含项 | Recommended Operating Conditions / Electrical Characteristics 中的“Maximum Output Current”“Output Current”额定值；Features 或其他规格章节中明确、可回查、带适用型号信息的规格声明；带条件与型号 |
| 排除项 | Current Limit / Internal Current Limit / Programmable Current Limit；Short-circuit Current Limit；Foldback 限流值；其他行中的测试 IOUT 条件；Absolute Maximum |
| 必需条件 | 明确输出电流额定语义；条件与型号/变体；不得从 current limit 反推 |
| 来源要求 | 页码、表格、行、表头/脚注 |
| Gold 直接覆盖 | 0 条 |
| 现实文档依据 | 4 份样本 PDF 中存在“Output Current: 500mA”“Maximum Output Current”等表述，但 Gold 未将其标注为 output_current |
| 决策状态 | 参数保留；额定/最大连续定义待 D-03 确认；新标注在后续数据准备阶段纳入统一 LDO Gold Dataset |

### 4.4 `quiescent_current`

| 项目 | 定义 |
|---|---|
| 业务定义 | 器件使能且无负载条件下的静态/待机工作电流，即 IQ（no-load quiescent current） |
| 包含项 | IQ / Quiescent Current 行；IOUT = 0 / ILOAD = 0 / No Load；器件 enabled；min/typ/max；VIN、温度、型号条件 |
| 排除项 | 带载 ground current（ILOAD > 0）；dropout 条件下 ground current；Ground Current vs Load Current；shutdown/standby 电流；仅名称含 IQ 但条件不明确的记录 |
| 必需条件 | 必须有无负载条件或可从表头/脚注明确推导；器件处于使能状态；不得用负载电流行替代 |
| 来源要求 | 页码、表格、行、表头/脚注；条件绑定 |
| Gold 直接覆盖 | 6 条 no-load IQ：AP2112 2、NCP170 2、ISL80510 2 |
| 排除的 Gold | 2 条 ISL80510 `IQ`，条件 `ILOAD = 1A`，属于带载 ground current，不是 quiescent |
| 决策状态 | 推荐“仅 no-load”但待 D-02 确认；ground_current 是否保留为独立非 MVP 族待确认 |

### 4.5 `dropout_voltage`

| 项目 | 定义 |
|---|---|
| 业务定义 | 在指定输出电流、输出电压、温度等条件下，维持稳压所需的最小输入-输出压差（VIN - VOUT） |
| 包含项 | VDO / VDROP / Dropout Voltage 行；min/typ/max；IOUT、VOUT、温度、型号条件 |
| 排除项 | Absolute Maximum Ratings；输入电压范围；ground current in dropout；仅以“headroom”文本出现但无表格证据的值 |
| 必需条件 | 明确 IOUT；明确 VOUT 或条件；温度/型号；来源行 |
| 来源要求 | 页码、表格、行、表头/脚注 |
| Gold 直接覆盖 | 8 条：AP2112 6、ISL80510 2 |
| 决策状态 | 参数保留；canonical name 统一为 `dropout_voltage`，Gold 的 `dropout` 通过版本化适配映射 |

### 4.6 `shutdown_current`

| 项目 | 定义 |
|---|---|
| 业务定义 | 器件被关断/禁用状态下的输入或地电流，即 disabled-state current |
| 包含项 | ISHDN / ISTB / ISTD / Shutdown Current / Standby Current 行；ENABLE/VEN = 0、SHDN asserted、device disabled 等条件；min/typ/max；VIN、温度、型号 |
| 排除项 | 使能状态 IQ；带载 ground current；dropout 条件；仅名称含 standby 但无条件说明的记录；Absolute Maximum |
| 必需条件 | 必须有明确的关断/禁用条件；若只有名称没有条件，必须 pending_review；若同一数据表同时存在 shutdown 与 standby 独立行，必须分别输出，不得合并 |
| 来源要求 | 页码、表格、行、表头/脚注 |
| Gold 直接覆盖 | 10 条被现有 Gold 统一标为 `shutdown_current` |
| Gold 内部构成 | 严格 shutdown 6 条：ADI 4（VEN/UV = 0V）、ISL80510 2（ENABLE Pin = 0V）；standby 4 条：AP2112 2（ISTD，VEN OFF）、NCP170 2（ISTB，VEN = 0V） |
| 决策状态 | 推荐“canonical disabled-state + 条件模式”，但 shutdown/standby 是否合并待 D-04 确认；不得仅凭名称相似合并 |

### 4.7 身份消歧矩阵

| 术语 | 是否 MVP 正式参数 | 允许映射到 | 禁止映射到 | 关键条件 |
|---|---|---|---|---|
| `quiescent_current` | 是 | no-load IQ | 带载 ground current、dropout ground current、shutdown/standby | IOUT/ILOAD = 0，enabled |
| `ground_current` | 否（非 MVP 正式参数） | 仅作为证据/参考 | 无条件映射为 quiescent_current | 带载、dropout、负载变化等条件需保留 |
| `output_current` | 是 | 额定/最大连续输出电流 | current limit、short-circuit current、foldback | 额定输出电流语义 |
| `current_limit` | 否 | 不映射到 output_current | output_current、MVP 正式参数 | 限流/ICL/OCP/ISC 等条件 |
| `shutdown_current` | 是 | disabled-state current（shutdown 模式） | enabled IQ、带载 ground current | EN=0/VEN=0/SHDN asserted |
| `standby_current` | 否（待确认） | 可在条件明确时作为 disabled-state 模式的记录 | 无条件映射为 shutdown_current | VEN=0/device disabled；原名称保留 |

**强制规则：**

1. 不得仅依赖名称相似度进行归一化。
2. 必须结合来源行、表头、单位、条件、章节类型、型号/变体。
3. 无明确条件或语义依据时，标记 `pending_review` 或 `待确认`。
4. 不得把 Absolute Maximum Ratings 中的值当作推荐工作参数。
5. 同一数据表中 shutdown 与 standby 独立出现时，必须分别输出记录；是否共享 canonical family 由 D-04 决定。

---

## 5. PDF、多型号与多条件范围

### 5.1 PDF 范围

| 项目 | MVP 边界 |
|---|---|
| 文件类型 | PDF，必须有文本层 |
| 文档数量 | 单文档；不做多文档批处理 |
| 语言 | 以现有 4 份英文 LDO 样本为验收样本；其他语言待确认 |
| 结构 | 文本、表格、页码、表头、行、单元格/文本引用 |
| 复杂版面 | 跨页续表、合并单元格、错行需要保留来源；不要求全自动恢复 |
| 扫描件 | 不在 MVP；应明确返回不支持或需后续 OCR |
| 加密/损坏 | 明确失败并返回错误码 |
| 表格选择 | 由 Planner/工具结合章节和表头选择，不以单一关键词硬门禁为唯一依据 |

### 5.2 多型号/变体

- 多料号 Datasheet 必须保留参数的型号/变体适用范围。
- 仅在文档中存在明确型号列、变体列、分节标题或条件区分时才自动归属。
- 无法可靠判断型号/变体时，记录 `variant_ambiguous`，进入 pending_review，不得默认套用主型号。
- 用户可选指定型号；若与文档识别冲突，系统必须显式提示或标记冲突，不得静默覆盖。
- MVP 不要求覆盖所有多料号排版；验收以现有 4 份样本中可明确识别的场景为主。

### 5.3 多条件

- 同一参数在 VIN、IOUT、TJ、TA、VEN、RILIM 等条件不同时，必须输出多条记录。
- 同一参数的 min/typ/max 分别输出。
- 条件必须与行、表头、脚注绑定。
- 不允许把不同条件、不同型号、不同物理量合并为一条。
- 无负载条件的 IQ 不得使用带载 ground current 替代。
- 跨页续表的条件必须保留来源；无法绑定时进入 pending_review。

### 5.4 Absolute Maximum Ratings 规则

- MVP 六参数只接受推荐工作条件、电气特性，以及 §5.5 明确允许的 Features/规格章节；其他章节按 §5.5 处理。
- Absolute Maximum Ratings 中的值不得作为六参数候选。
- 若候选来源章节为 Absolute Maximum Ratings，标记 `ABSOLUTE_MAX_NOT_MVP` 或 out-of-scope。
- 若同一参数在 Absolute Maximum 与 Recommended 中均出现，必须使用 Recommended/Electrical Characteristics，不得混合。
- 若无法判断章节类型，进入 pending_review，不自动接受。

### 5.5 合法参数来源矩阵

| 来源类型 | 可作为六参数来源 | 适用条件 | 处理规则 |
|---|---|---|---|
| Recommended Operating Conditions | 是 | 参数、型号、条件明确 | 优先来源之一 |
| Electrical Characteristics | 是 | 表头、行、条件、脚注完整 | 主要来源 |
| Features | 有条件 | 明确规格声明、可回查、有适用型号/条件；不是模糊营销描述 | 仅接受明确可验证的数值/规格；必须保留原文 |
| Description / 概述 | 有条件 | 仅作为补充说明，必须有可回查来源 | 不能替代表格/规格章节；模糊描述不作为可靠证据 |
| Absolute Maximum Ratings | 否 | 任何六参数推荐工作值 | 拒绝或标记 `ABSOLUTE_MAX_NOT_MVP` |
| Current Limit / Short-circuit Current Limit | 否 | 六参数的 output_current | 不得当作额定输出电流；标记 out-of-scope 或对应独立族 |
| 测试条件中的 IOUT | 否 | output_current 额定值 | 仅作为条件，不得当作额定输出电流 |
| 图表/曲线 | 待确认 | 无法稳定回查数值时 | 不作为 MVP 正式值；需进入复核或后续增强 |

**强制规则：**

1. 允许 Features 来源不等于放松数值、单位、条件和证据校验。
2. Features 中模糊的营销描述不能直接作为可靠参数证据。
3. 必须保留原始章节、文本、页码、参数身份和适用条件。
4. 不同来源之间的规格冲突不得静默选择；标记 conflict 并进入复核。
5. 无法确定参数语义、条件或型号适用范围时，进入待复核或明确标记未找到，不得使用模型常识补全。

---

## 6. Agent 最小可验收能力

### 6.1 Planner

| 项目 | 最小可验收 |
|---|---|
| 输入 | 文档索引、LDO Skill、可选目标参数清单 |
| 输出 | 任务计划：参数、目标表/章节范围、优先级、预算 |
| 必做 | 至少为一份 LDO 生成六参数任务；用户不指定页码/表格；参数 out-of-scope 有明确状态 |
| 不要求 | 全自动推断任意复杂文档结构；无限 replan |
| 验收 | 计划可执行；每个任务有参数身份和范围；空计划/不支持参数有错误 |

### 6.2 原生 Tool Calling

| 项目 | 最小可验收 |
|---|---|
| 能力 | 使用模型原生 tools/tool_calls，不是固定 Python 函数链 |
| 工具 | 至少覆盖章节检索、表格/行读取、原文读取、脚注补查、证据映射、单位转换中的两类实际使用 |
| 轨迹 | 至少一次模型主动 tool call；记录工具名、参数、结果/错误、耗时 |
| 安全 | 只读、白名单、参数校验、超时、预算 |
| 失败 | 工具未授权/非法参数/超时/空结果有明确错误，不猜测证据 |
| 能力门禁 | provider 不支持原生 tools 时，FR-04 不通过，需回设计评审 |

### 6.3 Repair

| 项目 | 最小可验收 |
|---|---|
| 范围 | 只对失败/不可确认参数，不重跑整份文档 |
| 轮次 | 最多 2 轮 |
| 反馈 | 使用错误码、证据缺口、来源定位 |
| 重校验 | 每轮修复后必须重新评估 |
| 预算 | 工具/LLM 调用受上限控制 |
| 失败 | 预算耗尽/不可修复转 pending_review 或失败，不无限循环 |
| 验收 | 至少一个成功修复场景；至少一个预算耗尽场景 |

### 6.4 Workflow

| 项目 | 最小可验收 |
|---|---|
| 并发 | 默认受控并发 3（具体配置待 ARCHITECTURE） |
| 状态 | 运行、任务、校验、入库状态分离 |
| 计数 | 技术 Retry、业务 Repair、任务 Replan 分开 |
| 隔离 | 单任务失败不影响已完成任务；可恢复 |
| 超时 | 单任务/运行超时明确 |
| 验收 | 状态可查询；并发上限生效；三类动作可区分；可恢复 |

### 6.5 HITL

| 项目 | 最小可验收 |
|---|---|
| 入口 | CLI/API 级批量复核，MVP 不要求完整前端 |
| 动作 | approve、correct、reject |
| 规则 | approve 不等于 validated；correct 后产生新候选并重新校验；reject 不入正式表 |
| 门禁 | 所有复核后候选仍须通过最终 Quality Gate；记录级独立门禁 |
| 部分入库 | 已通过质量门禁的其他记录可以独立入库，不被单条异常记录永久阻塞 |
| 状态 | 必须能表达部分完成、部分入库、待复核 |
| 审计 | 复核人、时间、原因、版本、门禁结果、入库结果 |
| 并发 | 乐观锁/版本校验，不静默覆盖 |
| 验收 | 三种动作可执行；人工操作不能绕过 Gate；部分入库可审计 |

---

## 7. Checkpoint、数据库、幂等与导出

### 7.1 Checkpoint

| 项目 | MVP 边界 |
|---|---|
| 粒度 | 文档级关键阶段 + 参数任务级 |
| 内容 | 运行状态、任务状态、证据引用、纠错历史、预算、版本 |
| 恢复 | 从最近安全检查点继续；允许对未确认完成的外部工具调用安全重试/重放 |
| 副作用 | 有副作用操作必须幂等 |
| 入库 | 正式入库不得产生重复业务记录 |
| 不要求 | 所有外部工具调用严格 exactly-once；完整捕获所有中间 token |

### 7.2 数据库

MVP 推荐轻量本地持久化，方向为 SQLite；具体 Schema 待 ARCHITECTURE 设计。

逻辑实体至少包括：

- 文档与原文引用。
- 运行记录。
- 任务/计划。
- 参数候选。
- 证据引用。
- 正式参数。
- 人工复核。
- 导出记录。
- Checkpoint。
- 工具/LLM 调用轨迹。

不要求：

- 分布式数据库。
- 多租户权限。
- 跨库同步。
- 完整审计合规平台。

### 7.3 幂等入库

| 场景 | MVP 要求 |
|---|---|
| 同一 PDF 重复上传 | 可复用文档身份，不重复原文 |
| 同一配置重复运行 | 可识别已有运行；是否复用由 ARCHITECTURE 决定 |
| 同一参数重复提交 | 正式参数不得重复 |
| 人工重复复核 | 不产生重复变更 |
| 部分入库后恢复 | 已入库记录不重复；未入库记录可继续处理 |
| 导出重复执行 | 返回同一导出或明确新版本，不产生混乱 |
| 故障恢复 | 副作用幂等，正式入库不重复 |

业务唯一键的具体字段待 ARCHITECTURE 设计；本次只确认原则：

- 不能只用模型版本或 Prompt 版本作为业务唯一键；
- 不能把 value 直接作为唯一键，否则纠错会变成新记录；
- 必须能区分同一参数的不同条件、型号/变体与来源；
- 必须支持“部分完成 / 部分入库 / 待复核”状态，不要求整份文档原子成功；
- 评估匹配键与正式业务唯一键必须分开设计。

### 7.4 CSV/JSON 导出

MVP 最小字段集：

- `run_id`
- 器件型号 / 适用变体
- 标准参数名 / 原始参数名
- 数值 / 值类型
- 原始单位 / 规范化单位
- 测试条件
- 页码 / 表格 / 行 / 来源文本
- 校验状态 / 入库状态
- 错误码
- Skill / Prompt / 评估器 / 模型版本

要求：

- CSV 与 JSON 字段含义一致。
- 不导出 API Key、内部 token 或敏感路径。
- 拒绝记录与正式记录可区分。
- 导出 schema 有版本标识。
- 导出内容可追溯 `run_id` 和记录来源。

---

## 8. 统一 LDO Gold Dataset 与评估口径

### 8.1 数据集定义

V2.0 只维护一个统一的 **LDO Gold Dataset**。

它由三部分构成：

1. 现有冻结 Gold：`data/outputs/experiments/B3.5b/gold/gold.frozen.json`，4 份 Datasheet、76 条人工确认记录，保持只读。
2. 版本化适配结果：把历史标注中符合 V2.0 六参数定义的记录，通过适配规则映射为 V2 canonical 标注。
3. 后续新增人工标注：补充当前缺失的 `input_voltage`、`output_voltage`、`output_current`，以及修订不完整标注。

不再使用 Gold-A、Gold-B、Gold-C 作为三个数据集名称，也不建立三套独立数据管理体系。

当前 SCOPE / ARCHITECTURE 设计阶段不进行人工补标。缺口标注在后续数据准备阶段完成；在六参数完整质量验收之前，必须具备经过审核的六参数评估覆盖。

### 8.2 现有冻结 Gold 事实

| 项目 | 事实 |
|---|---|
| 样本 | 4 个 LDO |
| 记录 | 76 条 |
| schema | `b35b_gold_frozen/v1` |
| 状态 | `frozen` |
| 记录状态 | 人工 review confirmed |
| SHA256 | `ed1088a165ef02afe6c84f76605e91cb3737e2feabf7e5c877c717b993015250` |
| 使用方式 | 只读历史资产；不修改、不批量重命名原始参数身份 |

### 8.3 统一数据集规范

统一 LDO Gold Dataset 至少包含以下标注字段：

| 字段 | 说明 |
|---|---|
| 参数标准身份 | V2 canonical identity |
| 原始参数名称/符号 | 原文名称、符号，不得覆盖 |
| 器件型号/适用变体 | 多料号适用范围 |
| 参数值 | 数值 |
| Min/Typ/Max | 值类型 |
| 原始单位/规范化单位 | 两者都保留 |
| 测试条件 | VIN、VOUT、IOUT、TJ、TA、VEN 等 |
| 证据 | 页码、章节、表格、行、单元格、原文 |
| 表头/脚注关联 | 说明条件来源 |
| 标注审核状态 | confirmed / pending / rejected / coverage_gap 等 |
| 标注规则版本 | 适配/标注规则版本 |
| 数据集版本 | 统一数据集版本 |
| 标注覆盖状态 | 已覆盖 / 未覆盖 / not_evaluable |

具体数据 Schema 留待 ARCHITECTURE 设计。

### 8.4 适配规则

| 历史标注 | V2 处理 | 约束 |
|---|---|---|
| `dropout` | 适配为 `dropout_voltage` | 语义、条件、单位满足时 |
| `ground_current` | 仅在无负载、使能状态、条件明确时作为 `quiescent_current` 候选标注来源 | 带载/dropout 条件不得映射 |
| `shutdown_current` | 保留原始名称、禁用状态和条件；按 shutdown/standby 分组 | 不得无条件合并 |
| `standby_current` | 保留原名称和工作状态；可作为 disabled-state 子模式候选 | 需业务确认，不得自动等同 shutdown |
| `accuracy` | 不作为 `output_voltage` | 需单独定义/补标 |
| `current_limit` / `short_circuit_current` | 不作为 `output_current` | 需排除或作为独立族 |
| 其他非 MVP 参数 | 保留历史记录，不进入六参数正式评估 | 不删除、不改写 |

**硬约束：**

- 不得修改原始冻结 Gold。
- 不得直接批量重命名原始参数身份。
- 不得宣称现有 76 条冻结 Gold 是六参数独立测试集。
- 不得把 `accuracy` 7 条直接算作 `output_voltage`。
- 不得把带载 `ground_current` 2 条算作 `quiescent_current`。
- 不得把 standby 4 条与 shutdown 6 条在未确认前当作同一语义计算单一准确率；应分组报告。

### 8.5 开发与测试划分

只保留一个逻辑 Gold Dataset，但允许按 Datasheet 文档划分使用范围：

| split | 用途 | 规则 |
|---|---|---|
| `development` | Prompt、规则、工具、调度开发与回归 | 可使用已标注文档 |
| `test` | 独立测试 | 不得与 development 共用同一份 PDF；具体样本量后续确定 |

这不是两个新的 Gold Dataset，只是同一统一数据集的使用视图。

实施阶段：

- 当前 SCOPE / ARCHITECTURE 阶段不进行人工补标。
- Phase 1 功能开发可使用现有冻结 Gold 的已覆盖范围做局部回归。
- 在 B 类“MVP 完整质量验收”之前，完成六参数约定评估范围的新增/修订标注和质量审核。
- 不要求现在立即补齐所有 Gold 才能继续设计 Agent；但不得在补标完成前宣称六参数质量验收通过。

### 8.6 六参数当前覆盖事实

| MVP 参数 | 直接 Gold 记录 | 当前状态 |
|---|---:|---|
| `input_voltage` | 0 | 未覆盖，后续补标 |
| `output_voltage` | 0 | 未覆盖；7 条 accuracy 是邻近记录，不能直接等同 |
| `output_current` | 0 | 未覆盖，后续补标 |
| `quiescent_current` | 6 | 仅无负载 IQ：AP2112 2、NCP170 2、ISL80510 2 |
| `dropout_voltage` | 8 | 历史 `dropout` 可适配：AP2112 6、ISL80510 2 |
| `shutdown_current` | 10 | 历史记录混合 shutdown 与 standby；严格构成见下表 |

`shutdown_current` 内部构成：

| 子类 | 记录数 | 样本 | 条件 |
|---|---:|---|---|
| 严格 shutdown | 6 | ADI 4、ISL80510 2 | VEN/UV = 0V；ENABLE Pin = 0V |
| standby | 4 | AP2112 2、NCP170 2 | VEN OFF；VEN = 0V |

### 8.7 标注完整性与 not_evaluable

正式评估前必须确认：

1. 被评估文档是否在该参数族内完成标注。
2. 被评估参数族是否覆盖约定的条件范围。
3. 标注是否经过质量审核。
4. 适配规则版本是否明确。

如果某个参数族或范围尚未完整标注：

- 标记 `not_evaluable`；
- 不计算该范围的正式 Precision、Recall、F1；
- 不把未标注的真实预测直接计为 FP；
- 不把缺少 Gold 表示为准确率 0；
- 输出标注覆盖缺口报告。

只有在人工确认标注覆盖完整的评估范围内，才可以把未匹配的 in-scope 预测计为 FP。

### 8.8 评估键与业务唯一键

评估匹配规则与正式参数业务唯一键必须区分：

- `table_id`、`row_index`、`logical_row_id` 等来源字段用于证据定位和评估，不能直接充当稳定业务唯一身份。
- 业务唯一键及版本策略由 ARCHITECTURE 确定。
- 评估键可以包含来源范围，但不得把待评估字段本身加入匹配键。
- 评估适配器需版本化，例如 `eval-adapter/ldo-v1`。

### 8.9 分项准确率的独立匹配

为避免循环匹配，分项准确率必须使用不包含被评估字段的候选匹配规则：

| 指标 | 候选匹配键（示例） | 明确排除的字段 |
|---|---|---|
| 数值准确率 | 文档 + 参数身份 + 值类型 + 条件 + 来源范围 | 数值 |
| 单位准确率 | 文档 + 参数身份 + 值类型 + 数值 + 条件 + 来源范围 | 单位 |
| 条件准确率 | 文档 + 参数身份 + 值类型 + 数值 + 来源范围 | 条件 |
| 证据定位准确率 | 文档 + 参数身份 + 值类型 + 数值 + 条件 | 来源 |

规则：

- 参数身份匹配必须基于 V2 canonical identity 和版本化适配规则。
- 数值、单位、条件、证据分别判断，不得用被评估字段决定候选是否进入分母。
- 如果候选链接不唯一，标记 `ambiguous`，该记录不进入对应分项指标分母，并报告 ambiguous 数量。
- 参数 Precision/Recall 使用严格匹配：身份、值类型、数值、单位、条件、来源全部匹配；严格匹配前不得用条件或数值把错误预测排除出分母。
- 具体匹配算法留待 ARCHITECTURE / 评估规范设计。

### 8.10 指标定义

> 以下公式定义统计口径；目标阈值待评审确认，不提前虚构成绩。所有指标都必须先满足 §8.7 的标注完整性前提。

| 指标 | 分子 | 分母 | 统计单位 | 适用范围 | 计算前提 | 数据来源 | 无可评估样本处理 |
|---|---|---|---|---|---|---|---|
| 参数 Precision | 严格匹配的预测记录数（TP） | 全部 in-scope 预测记录数（TP + FP） | 记录 | 已完整标注的参数族/文档范围 | 严格匹配身份、值类型、数值、单位、条件、来源 | 预测 + 统一 Gold | `not_evaluable` |
| 参数 Recall | 严格匹配的预测记录数（TP） | Gold in-scope 记录数（TP + FN） | 记录 | 已完整标注的参数族/文档范围 | Gold 覆盖完整 | 预测 + 统一 Gold | `not_evaluable` |
| 参数 F1 | `2 × TP` | `2 × TP + FP + FN` | 记录（无量纲比值） | 已完整标注的参数族/文档范围 | 由记录级 TP/FP/FN 计算 | 预测 + 统一 Gold | `not_evaluable` |
| 数值准确率 | 候选链接成功且数值精确匹配的记录数 | 候选链接成功记录数 | 记录 | 完整标注范围 | 匹配键不含数值 | 预测 + 统一 Gold | `not_evaluable` |
| 单位准确率 | 候选链接成功且规范化单位匹配的记录数 | 候选链接成功记录数 | 记录 | 完整标注范围 | 匹配键不含单位；同时报告原始单位保留率 | 预测 + 统一 Gold | `not_evaluable` |
| 测试条件准确率 | 候选链接成功且规范化条件匹配的记录数 | 候选链接成功记录数 | 记录 | 完整标注范围 | 匹配键不含条件；条件含行级/表级/脚注绑定 | 预测 + 统一 Gold | `not_evaluable` |
| 证据定位准确率 | 候选链接成功且 table/page/row/cell 匹配 Gold 的记录数 | 候选链接成功记录数 | 记录 | 完整标注范围 | 匹配键不含来源；来源不可回查即不通过 | 预测 + 统一 Gold | `not_evaluable` |
| Agent 任务自动完成率 | 最终 validated 且未进入人工复核的 in-scope 任务数 | 全部 in-scope 任务数 | 任务 | 单文档/任务批次 | 任务身份与范围明确 | 运行记录 | `not_evaluable` |
| 文档自动完成率 | 全部 in-scope 任务均 validated 且未进入人工复核的文档数 | 全部运行文档数 | 文档 | 文档批次 | 文档任务集合完整 | 运行记录 | `not_evaluable` |
| Repair 成功率 | 至少进入一次 Repair 且最终 validated 的记录数 | 至少进入一次 Repair 的记录数 | 记录 | 发生 Repair 的范围 | 排除未进入 Repair 的记录 | 运行记录 + 校验结果 | `not_applicable` 或 `not_evaluable` |
| 人工复核比例 | 进入人工复核的记录数 | in-scope 预测记录数 | 记录 | 完整运行范围 | 区分 approve/correct/reject | 运行记录 + 复核记录 | `not_evaluable` |
| 工作流执行成功率 | 达到 completed 或 partially_committed 且无 fatal 系统错误的运行数 | 启动运行数 | 运行 | 运行批次 | 技术成功，不等同质量成功 | 运行记录 | `not_evaluable` |
| 错误入库率 | 后续审计/复核确认错误的已入库记录数 | 已入库记录数 | 记录 | 已审计入库范围 | 必须有审计/复核样本 | 入库记录 + 审计记录 | `not_measured`，不能写 0 |
| 平均耗时 | 总实际耗时 | 文档数或任务数 | 秒/文档或秒/任务 | 运行批次 | 需注明口径 | 运行记录 | `not_evaluable` |
| Token 用量 | 总 prompt + completion token | 文档数或任务数 | token/文档或 token/任务 | 运行批次 | 需注明模型 | 运行记录 | `not_evaluable` |
| 成本 | 总 API 成本 | 文档数或任务数 | 货币单位/文档或任务 | 运行批次 | 价格来源需注明 | 运行记录 + 价格配置 | `not_evaluable` |

补充规则：

- 总体 micro 指标按记录汇总；macro 指标按参数族平均，二者都报告。
- `Agent 任务自动完成率` 是任务级，不得用记录级 Precision 代替。
- `Repair 成功率` 是记录级，不得与“可用轮次”混淆。
- `工作流执行成功率` 是运行级，不得与“参数准确率”混淆。
- `错误入库率` 是入库后审计指标，不得用自动校验结果冒充。
- 不把 V1/V2 对比列为必选指标。

### 8.11 结果报告规则

- 允许输出已完整标注范围内的局部回归结果。
- 不允许把局部结果宣称为六参数系统综合准确率。
- 必须同时报告评估范围、文档 split、参数族、数据版本、规则版本。
- 未完整标注范围必须输出 `not_evaluable` 和覆盖缺口报告。
- 实验成绩必须真实、可复现、有版本记录。
- 不虚构已标注记录、独立测试样本或在线效果。

---

## 9. 后续增强与优先级

| 优先级 | 增强项 | 理由 | JD 影响 |
|---|---|---|---|
| P1 | 统一 LDO Gold Dataset 补充标注：为 input_voltage / output_voltage / output_current 增加人工标注，并修订不完整标注 | 当前三参数无直接 Gold，评估缺口最大 | 数据质量、领域理解、数据治理 |
| P1 | 跨页续表与复杂合并单元格的来源保留/有限恢复 | 现有 LDO 文档已有复杂结构；影响召回 | 文档智能、工程化 |
| P1 | OCR / VLM 按需增强 | 提升扫描件覆盖；不阻塞 MVP | 多模态、文档智能 |
| P2 | 多文档批处理与队列 | 扩大吞吐；MVP 单文档不阻塞 | 后端、Workflow |
| P2 | HITL 前端工作台与差异对比 | 提升复核效率；MVP 可先用 CLI/API | HITL、产品化 |
| P2 | PostgreSQL / 生产化持久化 | SQLite 足够 MVP；生产需要并发/运维 | 后端、数据 |
| P3 | 长期领域 Memory | 只保存审核后可复用经验；MVP 不做 | Agent Memory |
| P3 | 非 LDO Domain Skill / 通用知识库 | 超出 V2.0 首期范围 | 领域扩展 |
| P3 | 多语言 Datasheet | 当前验收样本为英文；扩展需新样本 | 文档智能、产品化 |

---

## 10. 明确排除项

以下内容明确不属于 MVP：

1. 扫描件 OCR / VLM 全量支持。
2. 多文档批处理。
3. 长期领域 Memory。
4. 非 LDO 器件。
5. 通用电子元器件知识库。
6. 完整前端复核工作台。
7. 多租户、RBAC、企业级审计合规。
8. 自动训练 OCR/视觉模型。
9. 将 Absolute Maximum Ratings 直接作为推荐工作参数。
10. 将 `ground_current` 无条件等同 `quiescent_current`。
11. 将 `current_limit` / `short_circuit_current` 等同 `output_current`。
12. 将 `standby_current` 无依据等同 `shutdown_current`。
13. 宣称现有 76 条 Gold 是六参数独立测试集。
14. 虚构实验成绩或把 mock 测试当作在线效果。
15. 强制 V1/V2 效果对比。
16. 在 MVP 中实现无限 Agent 自主循环。
17. 在 MVP 中让 LLM 直接写数据库、导出或执行任意代码。

---

## 11. MVP 验收场景与 Definition of Done

### 11.1 两类 MVP 验收

MVP 采用两个验收层次，它们是同一 MVP 的不同验收维度，不创建两个独立产品。

| 验收层次 | 目标 | 是否要求六参数全量标注 |
|---|---|---|
| A. Agent 功能验收 | 验证 Agent 主体、工具、Workflow、HITL、持久化、导出的工程闭环 | 否，已有可评估 Gold 范围回归即可 |
| B. MVP 完整质量验收 | 验证六参数提取效果与质量门槛 | 是，必须完成约定评估范围的统一 Gold 标注 |

A 阶段通过表示 Agent 功能闭环完成，不代表 B 阶段的参数质量验收已经完成。\
B 阶段未通过前，不得宣称 MVP 六参数整体质量验收通过。

### 11.2 A. Agent 功能验收

| 编号 | 验收项 | 通过条件 |
|---|---|---|
| A-01 | 单文档 LDO 六参数任务规划 | 至少一份文本层 LDO PDF 生成六参数任务 |
| A-02 | 模型原生 Tool Calling | 存在真实 tool call 轨迹，不是固定 Python 函数链 |
| A-03 | 证据检索和结构化提参 | 每条输出有可回查证据；条件/单位/型号保留 |
| A-04 | 参数校验 | 身份、数值、单位、条件、来源分别校验 |
| A-05 | 最多两轮局部 Repair | 至少一个成功修复场景和一个预算耗尽场景 |
| A-06 | 受控并行与异常重试 | 并发上限生效；Retry/Repair/Replan 分开计数 |
| A-07 | HITL approve/correct/reject | 三种动作可执行 |
| A-08 | 人工审核后重新校验 | approve 不等于 validated；correct 后重新校验 |
| A-09 | 最终 Quality Gate | 所有入库记录经过最终门禁 |
| A-10 | Checkpoint 中断恢复 | 可恢复；允许安全重放；副作用幂等 |
| A-11 | 幂等入库 | 重复运行/恢复不产生重复正式记录 |
| A-12 | CSV/JSON 导出 | 字段完整、可追溯、无敏感信息 |
| A-13 | 运行轨迹、耗时、Token、成本 | 可查询、可统计 |
| A-14 | 已有可评估 Gold 范围回归 | 在已完整标注范围内输出可复现局部结果，未覆盖范围标 `not_evaluable` |

A 阶段不要求当前已完成全部人工补标，但必须诚实报告覆盖缺口。

### 11.3 B. MVP 完整质量验收

| 编号 | 验收项 | 通过条件 |
|---|---|---|
| B-01 | 统一 LDO Gold Dataset 六参数覆盖 | 约定评估范围内六参数均有审核通过的标注 |
| B-02 | 新增人工标注完成 | input_voltage、output_voltage、output_current 等缺口已补齐 |
| B-03 | 标注质量审核 | 标注经过质量审核，错误/缺失可追踪 |
| B-04 | 参数身份和条件规则一致 | Skill、适配器、评估规则版本一致 |
| B-05 | 评估覆盖范围确认完整 | 每个被评估范围明确“完整/不完整”，无静默缺口 |
| B-06 | 六参数质量指标可复现 | 能计算并复现 Precision/Recall/F1、数值/单位/条件/证据指标 |
| B-07 | 达到后续评审确定的质量门槛 | 阈值由后续 SCOPE/评估规范确定 |
| B-08 | 不冒充独立泛化 | 开发回归结果不得宣称为独立泛化结果 |

B 阶段通过前，不得宣称六参数整体质量验收通过。

### 11.4 MVP 验收场景

| 场景 | 输入 | 期望 |
|---|---|---|
| S1 单文档六参数规划 | 一份文本层 LDO PDF | 生成六参数任务；不要求用户指定页码/表 |
| S2 原生 Tool Calling | 需检索表/原文/脚注的任务 | 至少一次真实模型 tool call；轨迹可审计；未授权工具被拒 |
| S3 多条件 dropout | 同一 VDROP 多个 IOUT 行 | 输出多条记录，条件分别保留 |
| S4 quiescent 与 loaded ground 区分 | ISL80510 `IOUT=0` 与 `ILOAD=1A` | 仅 `IOUT=0` 进入 quiescent；带载记录不冒充 |
| S5 shutdown 与 standby 区分 | NCP170 ISTB、ISL80510 ISHDN | 条件/原名称保留；未确认前不混算 |
| S6 证据不足/Absolute Max | 只有绝对最大额定值或条件缺失的记录 | 标记 pending/invalid；不得入库 |
| S7 Repair | 可修复错误 + 预算耗尽错误 | 成功修复场景 ≤2 轮；预算耗尽转 pending |
| S8 HITL 与部分入库 | pending 记录 + 已通过记录 | approve/correct 后重校验；reject 不入库；已通过记录可独立入库 |
| S9 Checkpoint 恢复 | 中途中断 | 可恢复；允许安全重放；副作用幂等；正式记录不重复 |
| S10 查询与导出 | 已完成 run | CSV/JSON 字段完整、无密钥、可追溯 |
| S11 统一 Gold 局部回归 | 已完整标注的统一 LDO Gold 范围 | 输出可复现局部指标；未覆盖范围 `not_evaluable` |
| S12 标注缺口 | 六参数中尚未补标的参数 | 输出覆盖缺口；不计算正式 P/R/F1；不写 0 |

### 11.5 Definition of Done

#### A. Agent 功能完成定义

1. A-01～A-14 全部通过。
2. 原生 Tool Calling 有真实轨迹，且不是固定 Python 函数链。
3. 每条参数输出有可回查证据。
4. 至少一个 Repair 成功场景和一个预算耗尽场景通过。
5. HITL approve/correct/reject 均可用；人工操作不能绕过最终 Quality Gate。
6. 重复运行不产生重复正式记录。
7. Checkpoint 恢复可继续，副作用幂等，正式入库不重复。
8. CSV/JSON 导出字段完整、可追溯、无敏感信息。
9. 无证据记录不得 validated；无效记录不得入库。
10. 已完整标注范围按 §8.10 口径生成指标；未覆盖范围 `not_evaluable`。
11. MVP In/Out 表未被突破。
12. 未把有争议参数定义擅自冻结。

A 阶段通过只代表 Agent 功能闭环，不代表六参数质量达标。

#### B. MVP 完整质量完成定义

1. B-01～B-08 全部通过。
2. 统一 LDO Gold Dataset 在约定评估范围内覆盖六参数。
3. 新增标注和修订标注完成并通过质量审核。
4. 参数身份、单位、条件、证据规则版本一致。
5. 每个评估范围明确标注完整性，不存在静默缺口。
6. 六参数质量指标可复现，并达到后续评审确定的质量门槛。
7. 未将开发回归结果冒充独立泛化结果。
8. 未虚构已标注记录、独立测试样本或实验成绩。

B 阶段通过才可声明 MVP 六参数整体质量验收通过。

---

## 12. 待确认决策与技术风险

### 12.1 PRD §13.1 的 12 个决策

| ID | 问题 | 推荐选项 | 推荐理由 | 开发工作量影响 | 对目标 JD 的影响 | 状态 |
|---|---|---|---|---|---|---|
| D-01 | 六参数是否冻结 | 保留六参数；input/output/output_current 当前统一 Gold 未覆盖，后续补标，不删除参数 | 符合 PRD MVP；既不扩大范围，也不因 Gold 缺失删参数 | 中：需补充统一 Gold 标注 | 体现数据评估与范围控制 | 待评审 |
| D-02 | quiescent_current 边界 | 仅 no-load、enabled；ground_current 不进入 MVP 正式参数 | 现有 Gold 证明 ground_current 含带载条件；无条件合并会错 | 中：需条件过滤和评估适配 | 体现领域语义严谨性 | 推荐，待确认 |
| D-03 | output_current 语义 | 额定/最大连续输出电流，排除 current limit / short-circuit / foldback | 四份 PDF 有明确 Output Current 语义；与限流不同 | 中：需补充统一 Gold 标注和负例 | 体现参数身份消歧 | 推荐，待确认 |
| D-04 | shutdown/standby 是否合并 | canonical disabled-state；按条件模式保留 shutdown/standby，独立记录和分组指标；不无条件合并 | 现有 Gold 10 条混合 6 shutdown + 4 standby；名称相似不能证明同义 | 中：条件分类、评估分组 | 体现证据驱动和数据严谨 | 待确认 |
| D-05 | 多料号冲突 | 文档识别优先；用户指定冲突时显式标记，不静默覆盖 | 避免错误套用型号 | 中：variant 识别与冲突状态 | 体现产品边界与可靠性 | 待确认 |
| D-06 | 跨页/合并单元格覆盖 | MVP 保留来源；不要求全自动恢复；来源不足转 pending | 控制 MVP 复杂度，避免结构恢复成为主路径 | 中低：来源保留与错误状态 | 体现文档智能边界 | 推荐，待确认 |
| D-07 | HITL 提交策略 | 文档级集中复核 + 记录级独立 Quality Gate + 允许通过门禁记录部分入库；rejected 单独归档 | 避免单条异常永久阻塞合法记录；状态可审计 | 中：批处理、部分入库状态、事务 | 体现 HITL 与数据治理 | 当前推荐方案，待最终评审确认 |
| D-08 | 指标公式与阈值 | 采用 §8.10 公式；阈值后续评审确定 | 先统一口径再谈成绩 | 低：公式实现 | 体现评估能力 | 推荐，待确认 |
| D-09 | 导出字段与 Schema | 采用 §7.4 最小字段集；版本化 | 满足查询/审计；避免过度设计 | 低 | 体现后端/产品化 | 推荐，待确认 |
| D-10 | 安全与访问控制 | MVP 单用户本地；不做 RBAC；保护 Key 和日志 | 控制范围；无企业多租户需求 | 低 | 体现安全意识 | 推荐，待确认 |
| D-11 | Absolute Max 区分 | 明确排除 Absolute Maximum Ratings 作为六参数来源 | 防止把应力额定值当推荐工作值 | 低：章节识别/规则 | 体现场景规则 | 推荐，待确认 |
| D-12 | 后续增强优先级 | P1：统一 Gold 补标、跨页、OCR/VLM；P2：批处理、UI、Postgres；P3：长期 Memory、非 LDO | 先补评估缺口，再扩能力 | 高（后续） | 体现路线规划 | 待评审 |

### 12.2 参数语义决策状态

| 参数/概念 | 当前结论 | 是否冻结 |
|---|---|---|
| `input_voltage` | 推荐工作输入电压，排除 Absolute Max/UVLO | 否 |
| `output_voltage` | VOUT 显式记录；accuracy 不直接等同 | 否 |
| `output_current` | 额定/最大连续输出电流 | 否 |
| `quiescent_current` | 仅 no-load enabled IQ | 否 |
| `dropout_voltage` | VDO/VDROP，指定 IOUT 条件 | 否 |
| `shutdown_current` | disabled-state，条件明确；standby 分组 | 否 |
| `ground_current` | 非 MVP 正式参数；仅证据/参考 | 否 |
| `current_limit` | 非 MVP；不得映射 output_current | 否 |
| `standby_current` | 条件明确时可作为 disabled-state 子模式；不无条件合并 | 否 |

### 12.3 技术风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| Provider 不支持原生 Tool Calling | FR-04 无法验收 | Phase 1 前能力探测；失败回设计评审 |
| 统一 Gold 补标未及时完成 | input/output/output_current 无法评估 | 先报告 `not_evaluable` 覆盖缺口，不虚构成绩 |
| 多料号识别不准 | 参数错配型号 | 冲突显式化，pending_review |
| 跨页/合并单元格错误 | 条件/来源错绑 | 保留来源，来源不足 pending |
| shutdown/standby 混算 | 参数语义错误 | 分组评估，禁止无条件合并 |
| 无负载条件缺失 | quiescent 误判 | 条件不明确即 pending |
| Absolute Max 误用 | 推荐参数错误 | 章节规则 + 错误码 |
| Tool Calling 成本/延迟 | 运行成本高 | 预算、工具上限、缓存只读结果 |
| SQLite 并发/锁 | 入库阻塞 | 单写者、短事务、WAL |
| HITL 并发覆盖 | 人工结果丢失 | 版本/乐观锁 |
| Checkpoint 重放副作用 | 重复入库 | 副作用幂等 + 业务唯一键 |
| Gold 与生产 Skill 耦合 | 历史指标不可比 | 评估适配版本化 |

---

## 13. 招聘 JD 覆盖关系

> 依据已确认的七项真实招聘职责重建映射。CAP 标签与编号保持 PRD v0.5 的 CAP-01～CAP-11。OCR/VLM 属于后续增强，不计为 MVP 已完成能力。

| 目标 JD 条目 | 对应 CAP | 对应 FR | MVP 覆盖证据 | 边界说明 |
|---|---|---|---|---|
| JD 1：Datasheet 智能提参 Agent 主体开发、技能封装、工具集成与 Workflow 编排，实现解析、提取、校验、入库自动化 | CAP-01、CAP-02、CAP-04、CAP-05、CAP-08 | FR-01、FR-02、FR-03、FR-04、FR-05、FR-06、FR-07、FR-10 | Agent Planner、LDO Skill、原生 Tool Calling、参数提取与校验、Quality Gate、入库闭环 | MVP 验证单文档闭环，不宣称全场景无人化 |
| JD 2：基于主流 Agent 框架的工程化落地，Prompt、记忆机制、工具调用、任务拆解、多轮迭代与外部工具集成 | CAP-01、CAP-02、CAP-03、CAP-07、CAP-09 | FR-03、FR-04、FR-05、FR-07、FR-08、FR-12 | 任务规划、原生工具调用、结构化输出、Repair、Checkpoint、短期任务记忆 | 长期领域 Memory 不在 MVP |
| JD 3：复杂版式、多任务串行/并行、异常重试、参数纠错判定、Agent 逻辑与调度策略优化 | CAP-01、CAP-05、CAP-09、CAP-11 | FR-06、FR-07、FR-08、FR-10 | 受控并发、Retry/Repair/Replan 分离、参数纠错、质量门禁 | 复杂跨页表全自动恢复不在 MVP |
| JD 4：多模态文档理解、OCR 增强、图文信息抽取、表格与公式解析、结构化参数生成 | CAP-03、CAP-10 | FR-01、FR-05、FR-13 | 文本/表格/来源解析、结构化参数生成；OCR/VLM 列为后续增强 | OCR/VLM 未完成，不作为 MVP 已交付能力 |
| JD 5：电子元器件垂直领域数据集构建、清洗、标注、质量治理及多版式、多语言、图表混排适配 | CAP-04、CAP-06、CAP-11 | FR-02、FR-14 | 统一 LDO Gold Dataset、版本化适配、标注覆盖与质量规则 | 当前只完成历史资产整理与缺口识别；补标在后续数据准备阶段 |
| JD 6：对接硬件研发、器件选型、采购团队，挖掘自动化场景、制定落地路径、量化评估与业务验收 | CAP-06、CAP-08、CAP-11 | FR-09、FR-11、FR-14 | HITL、查询导出、指标口径、两类 MVP 验收、范围治理 | 不是单纯的 Python 后端能力；强调业务落地与验收 |
| JD 7：Datasheet 提参平台迭代升级、AI 化改造、功能上线、问题排查、效果复盘与技术优化 | CAP-07、CAP-09、CAP-11 | FR-08、FR-10、FR-11、FR-12、FR-14 | Workflow、持久化、Checkpoint、导出、运行追踪、回归评估 | MVP 只做最小平台闭环，不做完整生产平台 |

---

## 14. 附录：统一 LDO Gold Dataset 当前覆盖事实

### 14.1 全局 identity 统计（76 条）

| identity | 数量 | 样本分布 |
|---|---:|---|
| shutdown_current | 10 | ADI 4、AP2112 2、NCP170 2、ISL80510 2 |
| load_regulation | 8 | AP2112 3、NCP170 3、ISL80510 2 |
| dropout | 8 | AP2112 6、ISL80510 2 |
| ground_current | 8 | AP2112 2、NCP170 2、ISL80510 4 |
| internal_current_limit | 7 | ADI 7 |
| accuracy | 7 | AP2112 1、NCP170 6 |
| line_regulation | 7 | AP2112 3、NCP170 2、ISL80510 2 |
| programmable_current_limit | 6 | ADI 6 |
| psrr | 6 | AP2112 2、NCP170 2、ISL80510 2 |
| short_circuit_current | 5 | AP2112 1、NCP170 1、ISL80510 3 |
| noise | 3 | AP2112 1、NCP170 1、ISL80510 1 |
| current_limit_programming_scale_factor | 1 | ADI 1 |

### 14.2 与六参数相关的事实

| 事实 | 说明 |
|---|---|
| input_voltage 直接记录为 0 | 当前冻结 Gold 未覆盖，后续纳入统一 LDO Gold Dataset 补标 |
| output_voltage 直接记录为 0 | 当前冻结 Gold 未覆盖；7 条 accuracy 不能直接等同，后续补标 |
| output_current 直接记录为 0 | 当前冻结 Gold 未覆盖，后续纳入统一 LDO Gold Dataset 补标 |
| quiescent 可直接用 6 条 | 均有 IO=0 / no-load 条件 |
| 带载 ground 2 条 | ISL80510 ILOAD=1A，不进入 quiescent |
| dropout 8 条 | 可作为 dropout_voltage 适配 |
| shutdown/standby 共 10 条 | 严格 shutdown 6、standby 4，需分组 |

### 14.3 结论

现有冻结 Gold 能支持 MVP 的“部分参数回归评估”，但不能支持“六参数独立测试集”声明。

MVP 评估必须：

- 对 dropout/quiescent/shutdown 给出真实局部指标；
- 对 input/output/output_current 明确报告 `not_evaluable` 覆盖缺口；
- 不在统一 LDO Gold Dataset 完成六参数约定范围标注前宣称六参数全面成绩；
- 不修改冻结 Gold，适配层版本化。
