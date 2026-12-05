# LDO Gold Dataset Audit

- 日期：2026-12-05
- V2 HEAD：`78af0ed`
- 审计对象：旧工程 `../Datasheet-Copilot` 的 LDO Gold、标注/冻结脚本、评测脚本，以及当前 V2 PRD / SCOPE / ARCHITECTURE
- 性质：只读审计 + 设计输入。本轮不修改旧工程、Gold、源码或运行现场；不调用真实 LLM。

> 本审计不把历史 Candidate、Validator 结果、V2 E0–E5 预测或离线参考 fixture 当作人工 Gold。
> 只有旧工程中 `review_status=confirmed` 的记录才进入本审计的“人工 Gold”统计。

## 1. 结论摘要

1. 旧工程存在一份可复用的人工冻结 Gold：
   - 4 份 LDO Datasheet
   - 4 个厂商
   - 76 条 `confirmed` 记录
   - schema：`b35b_gold_frozen/v1`
   - SHA256：`ed1088a165ef02afe6c84f76605e91cb3737e2feabf7e5c877c717b993015250`
2. 旧 Gold 的 76 条记录覆盖 12 个参数族，但**不是六参数数据集**。
3. 按 V2 六参数语义适配后：
   - `dropout_voltage`：8 条
   - `quiescent_current`：6 条（仅无负载 IQ）
   - `shutdown_current`：10 条（严格 shutdown 6 + standby 4）
   - `input_voltage`：0 条
   - `output_voltage`：0 条
   - `output_current`：0 条
   - MVP 可适配合计：**24 条 / 3 个参数 / 4 个文档**
4. 旧工程另有 TPS7A02 Table 9 的独立人工 Gold：
   - 51 条 confirmed 记录 / 36 个逻辑行
   - 14 条 dropout、3 条无负载 ground current、2 条 shutdown 可适配
   - 仍缺少 input/output voltage、output current
   - 只能作为 TPS7A02 的开发/回归资产，不是六参数独立测试集。
5. 旧 Gold 的冻结流程、确定性草稿、人工核验包、哈希/回执、覆盖率与 `not_evaluable` 原则可复用。
6. 旧评测器 `ab_scoring.py` 的指标思想可复用，但**不能直接复制**：
   - 含有 TPS7A02 Table 9 / `t9.p*` 硬编码；
   - 依赖 V1 production family 映射；
   - 只覆盖 V1 A/B 场景。
7. 当前 V2 E0–E5 真实运行结果、`tps7a02-e2e-compact.json` 和 E4/E5 Candidate 草稿都**不是 Gold**；它们只能作为回归参考/证据样例。

## 2. 审阅材料

### 2.1 旧工程 Gold 资产

| 类型 | 路径（相对 `../Datasheet-Copilot`） | 结论 |
|---|---|---|
| 冻结 Gold | `data/outputs/experiments/B3.5b/gold/gold.frozen.json` | 4 文档 / 76 confirmed / 只读复用 |
| Gold manifest | `data/outputs/experiments/B3.5b/manifest.json` | 厂商、型号、PDF hash、Gold 范围 |
| 冻结回执 | `.../gold.frozen.receipt.json` | Gold SHA、样本/记录数 |
| 同步回执 | `.../gold_sync_receipt.json` | XLSX/CSV 状态与哈希 |
| 人工核验 CSV | `.../gold_review.<sample>.csv` | 88 行审核，76 confirmed / 12 rejected |
| 核验状态汇总 | `.../repair/final_four_models/gold_review_status_summary.all_four.md` | 四型号状态统计 |
| TPS7A02 Table9 Gold | `data/outputs/experiments/B3.2b/preflight/gold_standard.table9.v2.json` | 51 confirmed，table-scoped |
| TPS7A02 条件补充 | `.../gold_standard.table9.supplemented.json` | 表级默认/脚注/条件补充概念 |

### 2.2 旧工程标注/评测逻辑

| 脚本 | 可复用点 | 限制 |
|---|---|---|
| `backend/scripts/b35b_build_gold_draft.py` | 确定性草稿、无 LLM、未核验状态、review 包生成 | 依赖 V1 Docling 表结构 |
| `backend/scripts/b35b_freeze_gold.py` | confirmed-only、reviewer 非自动值、单数值、split_resolved、layout_confirmed、PDF hash、冻结回执 | 旧 schema、旧 CSV |
| `backend/scripts/build_gold_review.py` | 人工核验包、PDF 区域截图、重点行 | 绑定 TPS7A02 Table9 |
| `backend/scripts/build_gold_supplement.py` | 表级默认条件、脚注、条件差异报告 | 绑定 TPS7A02 页/表 |
| `backend/scripts/build_gold_v2_eval.py` | 条件聚合、table default、footnote、evaluation rules | 硬编码 51/44 与 Table9 |
| `backend/app/evaluation/ab_scoring.py` | TP/FP/FN、strict/key、字段准确率、证据检查、duplicate/missing/FP 分类 | 硬编码 `t9.p*`、V1 family、旧业务身份 |

### 2.3 V2 设计依据

| 文档 | 复用的约束 |
|---|---|
| `docs/v2/PRD.md` | FR-14 评估与监控；Gold 是开发/回归资产；指标可复现 |
| `docs/v2/SCOPE.md` §8 / §14 | 单一 LDO Gold Dataset、适配规则、`not_evaluable`、开发/测试 split、指标定义 |
| `docs/v2/ARCHITECTURE.md` §10 | `GoldAdapter`、coverage、质量/运行指标分离、证据定位、错误入库率 |
| `docs/v2/evaluation/LIVE_LLM_EVALUATION.md` | V2 E0–E5 真实运行参考，不是 Gold |

## 3. 旧 Gold Schema 与标注流程

### 3.1 冻结记录字段

旧 `b35b_gold_frozen/v1` 记录包含：

```text
gold_id
sample_id / vendor / model / document_version / pdf_sha256
parameter_identity / parameter_symbol / parameter_name_source
value_type / value / unit / test_conditions / condition_source
source: table_id / page / row_index / row_text
review: status / reviewer / notes
```

### 3.2 冻结规则

`b35b_freeze_gold.py` 强制：

- `review_status=confirmed`
- `reviewer` 非空且不是自动 reviewer
- `gold_value` 是单一数字
- `split_resolved=true`（多值已拆分）
- `layout_confirmed=true`（列布局人工核对）
- `condition_source` ∈ `row / table_default / footnote / none`
- `condition_source=none` 必须有 review_notes
- `value_type` ∈ `min / typ / max`
- PDF 存在且 SHA256 与 manifest 一致
- 同一来源 + value_type + identity + condition 不得重复
- 任一错误则整体拒绝冻结，不产生正式 Gold

这套“宁缺毋滥”的冻结规则应保留到 V2 Gold 管线。

### 3.3 人工核验流程

旧流程是：

```text
Docling 确定性草稿
  -> gold_draft.<sample>.json
  -> gold_review.<sample>.csv / xlsx / html
  -> 人工逐条 confirmed / rejected / corrected
  -> gold_sync_receipt.json
  -> b35b_freeze_gold.py
  -> gold.frozen.json + SHA receipt
```

关键点：

- 草稿不使用 LLM 预测，不把 Candidate 当 Gold。
- 核验状态、reviewer、review_notes 与来源行都保留。
- 冻结后不覆盖，任何修改必须生成新版本。
- 88 个候选行中 76 confirmed、12 rejected、0 unreviewed。

## 4. 数据覆盖统计

### 4.1 文档与厂商

冻结 Gold 共 4 份文档 / 4 个厂商：

| 文档 | 厂商 | 型号 | Gold 记录 | MVP 可适配记录 |
|---|---|---|---:|---:|
| `adi_lt3045` | Analog Devices | LT3045 | 18 | 4 |
| `diodes_ap2112` | Diodes Incorporated | AP2112 | 21 | 10 |
| `onsemi_ncp170` | onsemi | NCP170 | 19 | 4 |
| `renesas_isl80510` | Renesas | ISL80510 | 18 | 6 |
| **合计** | **4 厂商** | **4 型号** | **76** | **24** |

另有 TPS7A02 Table 9 人工 Gold：

| 文档 | 厂商 | 范围 | 记录 | 六参数适配潜力 |
|---|---|---|---:|---:|
| `TPS7A02` | Texas Instruments | Table 9，table-scoped | 51 confirmed | 19 |

TPS7A02 的 Table 9 Gold 不在上述 4 文档冻结集合内，也不具备全文档六参数覆盖。
如果未来合并入统一 LDO Gold Dataset，必须生成新的 dataset version，而不是把两套文件拼在一起当作一个测试集。

### 4.2 旧 Gold identity 分布

| identity | 记录数 | 是否 MVP |
|---|---:|---|
| `shutdown_current` | 10 | 是，但含 standby 4 |
| `dropout` | 8 | 通过适配映射为 `dropout_voltage` |
| `ground_current` | 8 | 部分可适配；仅 6 条无负载 IQ |
| `load_regulation` | 8 | 否 |
| `internal_current_limit` | 7 | 否 |
| `accuracy` | 7 | 否；不能当 `output_voltage` |
| `line_regulation` | 7 | 否 |
| `programmable_current_limit` | 6 | 否 |
| `psrr` | 6 | 否 |
| `short_circuit_current` | 5 | 否 |
| `noise` | 3 | 否 |
| `current_limit_programming_scale_factor` | 1 | 否 |

### 4.3 六参数覆盖矩阵

| MVP 参数 | Legacy family 记录 | V2 适配后 | 覆盖判断 | 说明 |
|---|---:|---:|---|---|
| `input_voltage` | 0 | 0 | 未覆盖 | 需补标 |
| `output_voltage` | 0 | 0 | 未覆盖 | 7 条 `accuracy` 不能等同 |
| `output_current` | 0 | 0 | 未覆盖 | 19 条 current-limit 族不能等同 |
| `quiescent_current` | 8（`ground_current`） | 6 | 局部覆盖 | AP2112 2、NCP170 2、ISL80510 2；2 条带载记录排除 |
| `dropout_voltage` | 8（`dropout`） | 8 | 局部覆盖 | AP2112 6、ISL80510 2 |
| `shutdown_current` | 10（`shutdown_current`） | 10 | 局部覆盖 | 严格 shutdown 6 + standby 4；需分组 |
| **合计** | **26 legacy family 记录** | **24 适配** | **3/6 参数** | 2 条带载 ground current 排除；3 个参数完全未覆盖 |

补充：

- 旧 Gold 另有 2 条 ISL80510 `ground_current` 为带载 `ILOAD = 1A`，不能计入 `quiescent_current`。
- 旧 Gold 的 `shutdown_current` 中 4 条是 standby；在 D-04 未冻结前必须分组报告，不能直接计算单一“shutdown 准确率”。
- 当前 76 条 Gold 可支持的 MVP 回归是：
  - dropout 8
  - quiescent 6
  - shutdown 10
  - 其他 3 参数 `not_evaluable`。

### 4.4 TPS7A02 Table 9 Gold

`gold_standard.table9.v2.json`：

- schema：`ab_gold_standard/v2`
- 51 confirmed records / 36 logical rows
- 全部为 TPS7A02 Table 9 范围
- 六参数相关：
  - Dropout voltage：14
  - Ground current（无负载）：3
  - Ground current vs load current：3（带载，不能当 quiescent）
  - Ground current in dropout：1（不能当 quiescent）
  - Shutdown current：2
  - Input / output voltage / output current：0

该 Gold 适合作为 TPS7A02 的 **开发回归**，尤其是 dropout、quiescent、shutdown 的局部检查；不能作为六参数独立测试集。

## 5. 数据质量发现

### 5.1 条件 provenance 不足

冻结 76 条记录的 `condition_source` 全部是：

```text
row
```

没有 `table_default` 或 `footnote` 的冻结条件来源。

但旧工程的 review notes 和 supplement 资产已经显示：

- 表级默认温度条件；
- 脚注测量条件；
- 合并单元格的 VIN 结构性继承；
- 同一参数块内的单位继承。

这些信息没有进入统一 Gold 的结构化字段，只存在于 review notes / supplement / 人工核验 CSV。
V2 Gold Schema 必须把行级、表级、章节级、脚注级条件显式结构化，并保留 provenance。

### 5.2 合并单元格、多值和单位问题

旧 Gold 的 48 条 review notes 包含结构性/单位/拆分类关注（启发式扫描，不是官方缺陷计数），典型问题：

- 合并单元格导致 `MIN/TYP/MAX` 列语义混淆；
- 多值单元格需要人工拆分；
- 单位列出现 `µA µA µA`、`mA · kΩ` 等合并文本；
- VIN 条件来自同一参数块的结构性继承，而不是物理行逐字重复；
- 同一表不同子行的参数身份依赖父行；
- 公式型/推导型记录需要明确排除。

这些说明 Gold Schema 不能只存一个 `test_conditions` 字符串，必须保留：
- raw 条件；
- structured clauses；
- row/table/section/footnote provenance；
- review notes / adjudication。

### 5.3 单位不一致

旧 Gold 单位分布包含：

```text
mA, µA, mV, V, dB, %/V, %, %/A, A, µVRMS, µVrms, mA·kΩ
```

需要统一：

- `µ` / `μ` / `u` 归一化；
- `µVRMS` / `µVrms` 大小写归一化；
- 允许工程单位组合（`%/V`、`%/A`、`mA·kΩ`）；
- 保留原始单位，同时记录 canonical unit。

### 5.4 审核状态分布

| 文档 | confirmed | rejected | unreviewed | 审核行合计 |
|---|---:|---:|---:|---:|
| ADI LT3045 | 18 | 7 | 0 | 25 |
| Diodes AP2112 | 21 | 2 | 0 | 23 |
| onsemi NCP170 | 19 | 3 | 0 | 22 |
| Renesas ISL80510 | 18 | 0 | 0 | 18 |
| **合计** | **76** | **12** | **0** | **88** |

rejected 原因包括多值未拆分、列布局未确认、公式型记录等；rejected 不进入正式 Gold 指标。

### 5.5 审核强度不足

- 冻结 Gold 的 reviewer 全部为 `human`。
- 未发现第二位独立 reviewer、仲裁记录或 inter-annotator agreement。
- 88 个审核行中 12 条 rejected；rejected 有原因，但没有独立复核。
- G2 起统一采用“单人审核 + 自动 QC + 高风险记录二次复查”；不再要求全员双人独立标注。

### 5.6 缺失字段 / 覆盖缺口

- 1 条记录缺少 `parameter_symbol`。
- 冻结记录没有 `split` 字段。
- 冻结记录没有 structured condition clauses。
- 冻结记录只有 table/page/row/row_text 来源，没有 cell/bbox；review CSV 中有 bbox/cell 字段，可在 V2 适配时补充。
- 无 TPS7A02 在 4 文档冻结 Gold 中；TPS7A02 只有独立 Table 9 Gold。
- 无 input/output voltage、output current 的人工 Gold。

### 5.7 旧评测器的耦合

`ab_scoring.py` 直接绑定：

- `t9.p*` 逻辑行 ID；
- TPS7A02 Table 9 的 ground/dropout/UVLO 分组；
- V1 `logical_family` / `original_family`；
- V1 production source mapping。

因此只能复用指标定义和匹配思想，不能作为 V2 通用 Evaluator 直接复制。

## 6. 复用决策

| 资产/逻辑 | 决策 | 原因 |
|---|---|---|
| 76 条冻结 Gold | **只读复用为 legacy development** | 人工 confirmed、哈希可追踪；仅 24 条 MVP 适配 |
| TPS7A02 Table 9 Gold | **只读复用为 TPS7A02 dev regression** | 51 confirmed；table-scoped，缺 3 参数 |
| `b35b_freeze_gold.py` 冻结规则 | **复用规则，重写 V2 实现** | confirmed-only、单值、hash、rejected 原因 |
| `b35b_build_gold_draft.py` | **复用“无 LLM 确定性草稿”模式** | 不把 Candidate 当 Gold |
| `build_gold_review.py` / `build_gold_supplement.py` | **复用流程概念** | 人工核验包、条件/脚注补充；去掉 TPS7A02 硬编码 |
| `ab_scoring.py` 指标公式 | **复用概念，重写 V2 Evaluator** | TP/FP/FN、strict/key、字段准确率；去掉硬编码 |
| 旧 Gold 原始 identity | **适配，不覆盖** | `dropout`→`dropout_voltage`；no-load ground→quiescent；shutdown/standby 分组 |
| 旧 `condition_source=row` | **不直接复用为完整条件模型** | 需新增 table/section/footnote clause schema |
| 旧 `accuracy` / current-limit 族 | **排除，不映射到 MVP** | 语义不同 |
| 历史 Candidate / Validator 结果 / B3.9 预测 | **不复用为 Gold** | 不是人工 Gold |
| V2 E0–E5 运行结果 / `tps7a02-e2e-compact.json` | **只作回归参考** | 不是人工 Gold |

## 7. 对 V2 评估的直接结论

1. 现有 Gold 只能支持：
   - dropout 局部回归；
   - no-load quiescent 局部回归；
   - shutdown/standby 分组局部回归；
   - TPS7A02 Table 9 的开发回归。
2. 在补齐 input/output voltage、output current 之前：
   - 必须输出 `not_evaluable`；
   - 不得宣称六参数完整准确率；
   - 不得把 76 条或 24 条适配记录当作独立测试集。
3. 独立测试集必须来自**未参与 Prompt/规则开发的新文档**；
   旧 4 文档全部进入 development，不进入独立 test。
4. Gold 冻结必须继续保持：
   - 无 LLM 草稿；
   - confirmed-only；
   - 单元/条件/证据可追溯；
   - 版本和哈希不可覆盖。

## 8. 数据补标优先级

| 优先级 | 任务 | 目标 |
|---|---|---|
| P0 | 把 24 条 legacy MVP 适配记录纳入统一 Gold Adapter | 先建立可运行局部评估 |
| P0 | 为 input/output voltage、output current 补标 | 六参数可评估的最小前提 |
| P0 | 为 TPS7A02 建立人工六参数 Gold，而不是使用 E5 Candidate | 验证当前 V2 主样本 |
| P1 | 为旧 4 文档补齐六参数标注 | 扩大开发集与覆盖 |
| P1 | 为 quiescent/shutdown 增加条件 provenance 与分组 | 避免 ground/standby 混算 |
| P1 | 独立测试集 6–8 文档、至少 3–4 厂商 | 形成真正 holdout |
| P2 | 单人审核 + 自动 QC + 高风险复查 + 冻结签名 | 提高测试集可信度 |
| P2 | 建立 Gold 变更/版本/回归审计 | 防止评测漂移 |

## 9. 验收标准（Gold 资产层）

- [ ] 统一 Gold Dataset manifest 包含 dataset_version、adapter_version、schema_version、freeze_sha256。
- [ ] 每个记录有 canonical identity、raw symbol/name、value_type、numeric value、raw/canonical unit、structured conditions、primary evidence、review status。
- [ ] 每个六参数都有明确的 `evaluable / not_evaluable` coverage 状态。
- [ ] 旧 76 条 Gold 不被修改；适配结果有 source_gold_id 和 adapter_version。
- [ ] TPS7A02 Table 9 Gold 与全文档六参数 Gold 明确区分。
- [ ] 测试集文档与 development 文档无重叠，测试集冻结后不再调参。
- [ ] 任何未确认记录不得进入 frozen Gold；rejected 记录保留原因但不进入指标。
