# G6 Implementation Report

- 日期：2026-12-06
- 范围：跨器件通用提参能力、Evaluator 口径、Gold 候选整理、G5 历史预测离线回归
- 状态：**代码修复与离线验证完成；Gold 候选已生成但未批准、未冻结；未调用真实 LLM。**
- 约束：未覆盖 G3/G4/G5 历史冻结 Gold；未修改 E0–E6 现场；未操作 V1；未创建 Tag；本轮未提交。

## 1. 本轮结论

G6 完成了四类通用修复：

1. Datasheet 规格章节识别与表格关联，不再依赖厂商名/页码/表号。
2. 表头公共条件、全温标记、脚注和条件 provenance 向 Agent/Validator/Repair 传递。
3. Evaluator 对 `confirmed_absent` scope 中的错误预测计 FP，真正 `out_of_scope` 仍单独报告。
4. 使用 G5 历史预测和原始 PDF 建立离线回归，区分 Validator 误拒绝、真实提参错误、Gold 错误和 Evaluator 错误。

Gold 方面只生成 G6 candidate 和差异清单：

```text
candidate status: not_frozen
approval status:  pending human confirmation
real LLM calls:   none
```

### 1.1 数据集角色变更

自 G6 起，原 G5 三份文档（MCP1700 / SPX3819 / TLV702）作为**开发回归集**使用，不再作为新的独立 held-out 测试集。后续独立测试集必须重新选样，不能复用这三份文档。

## 2. Gold 候选与差异

### 2.1 候选版本

| 文档 | G6 candidate version | Parent | Records | Changed |
|---|---|---|---:|---:|
| MCP1700 | `mcp1700-sixparam-gold-g6-candidate-20261206` | `mcp1700-sixparam-gold-g5-20261206` | 10 | 10 |
| SPX3819 | `spx3819-sixparam-gold-g6-candidate-20261206` | `spx3819-sixparam-gold-g5-20261206` | 12 | 12 |
| TLV702 | `tlv702-sixparam-gold-g6-candidate-20261206` | `tlv702-sixparam-gold-g5-20261206` | 15 | 15 |
| TPS7A02 | `tps7a02-sixparam-gold-g6-candidate-20261206` | `tps7a02-sixparam-gold-g4-candidate-20261205` | 25 | 6 |

候选与差异：

```text
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g6_candidates/
├── test_microchip_mcp1700/gold_candidate.json + gold_candidate_diff.csv/md
├── test_maxlinear_spx3819/gold_candidate.json + gold_candidate_diff.csv/md
├── test_ti_tlv702/gold_candidate.json + gold_candidate_diff.csv/md
├── test_tps7a02/gold_candidate.json + gold_candidate_diff.csv/md
└── gold_candidate_diff_all.csv
```

所有 candidate 均为 `review.status=pending`、`freeze.status=not_frozen`。

### 2.2 TLV702 Table 6 公共条件

G5 错误地把 Table 6 关联到 `6 Specifications`，并继承了 Absolute Maximum Ratings 的 junction temperature 与脚注 `(1)`。

G6 修复后：

- Table 6 关联到 `6.3 Recommended Operating Conditions`。
- 公共条件来自原文：

```text
over operating free-air temperature range (unless otherwise noted)
```

- 不再继承 junction temperature 和 Absolute Maximum 脚注 `(1)`。
- Table 8 保持 `6.5 Electrical Characteristics` 的公共条件，并把 table/row scope 正确拆分。

### 2.3 SPX3819 Dropout 公共条件、全温标记、跨页 Note 2

G6 从 Electrical Specifications preamble 解析真实公共条件：

```text
VIN = VOUT + 1V (VIN = VOUT + 1.2V for 1.2V option)
IL = 100 µA
CL = 1 µF
VEN ≥ 2.5V
TA = TJ = 25°C
```

全温标记：

- 表格中的 `·` 标记对应 full operating junction temperature limits。
- 仅带标记的 max 值增加 `TJ = -40°C to +125°C`：
  - 60 mV、250 mV、450 mV、700 mV。
- 未带标记的值保持 `TA = TJ = 25°C`。

跨页脚注：

- 新增真实脚注 evidence `ev-fn-fn-p3-2`。
- 12 条 Dropout 均保留 `Note 2`：

```text
Note 2: Not applicable to output voltage 2V or less.
```

### 2.4 MCP1700 粗体温度规则、IL/ILOAD、Note 1/5/6

G6 使用 PDF 粗体 span 检测粗体数值，并按原文规则处理：

```text
Boldface type applies for junction temperatures, TJ (Note 6) of -40°C to +125°C.
```

- 粗体数值使用 `TJ = -40°C to +125°C`，不再同时保留 `TA = +25°C`。
- 非粗体数值保留 `TA = +25°C`。
- 检测到的粗体值包括：2.3、6.0、4、250、200、350。
- 保留 Table 2 公共条件中的 `ILOAD = 100 µA`，行条件中的 `IL = 250 mA` / `IL = 200 mA` 保持原文；Validator 通过变量别名 `IL`/`ILOAD` 统一比较。
- 保留 `VR > 2.5V` / `VR < 2.5V` 行级 variant 条件。
- 保留并绑定 Note 1/5/6 真实脚注 evidence。

### 2.5 条件 scope 与 provenance

G5 导入时所有条件都被标为 `row`。G6 按真实来源拆分：

- 表头公共条件：`table`
- 行级条件：`row`
- 脚注条件：`footnote`
- section 级条件：`section`

条件解析使用 row > footnote > table/section precedence：行级 `IOUT`、`VIN`、`VEN`、`IL` 会覆盖同变量的表头公共条件，不在 effective conditions 中同时保留冲突值。例如 TLV702 Dropout 不再同时保留 `IOUT = 10 mA` 和 `IOUT = 300 mA`。

每个 candidate 记录新增：

```text
provenance.table_default_conditions
provenance.table_notes
provenance.row_conditions
provenance.condition_sources
provenance.provenance_notes
```

G4 TPS7A02 的 6 条 Table 7 记录同步修正：

- `over operating junction temperature range (unless otherwise noted)` 从 `row` 改为 `table`。
- 保留 `g4_removed_conditions`，不把 TJ 数值展开到 Table 7 行。
- 新增 table default provenance，不覆盖 G3 冻结 Gold。

## 3. 正式 Agent 链路通用修复

### 3.1 规格章节识别与表格关联

`DocumentIndex` 新增通用 heading 识别：

- Numbered heading、Table title、通用规格关键词。
- 支持：
  - `DC CHARACTERISTICS`
  - `ELECTRICAL CHARACTERISTICS`
  - `ELECTRICAL SPECIFICATIONS`
  - `OPERATING RATINGS`
  - `RECOMMENDED OPERATING CONDITIONS`
  - `TEMPERATURE SPECIFICATIONS`
  - `PIN ASSIGNMENT` / `PIN DESCRIPTION`
  - `ORDERING INFORMATION`
  - `PACKAGE ...`
- 排除表头、数据行、part number、年份、带单位数值行。

表格关联改为按 `table_bbox + page height` 选择**最近的前置 heading**，并考虑水平重叠：

- MCP1700 Table 2 -> `DC CHARACTERISTICS`
- SPX3819 Table 2 -> `ELECTRICAL SPECIFICATIONS`
- TLV702 Table 6 -> `6.3 Recommended Operating Conditions`
- TLV702 Table 8 -> `6.5 Electrical Characteristics`

这直接修复了 G5 的 `EXCLUDED_SOURCE_SECTION`。

### 3.2 脚注识别

`FootnoteEntry` 提取支持：

- `(1) text`
- `Note 1: text`
- `1: text`
- 参数名后的裸上标数字，如 `Dropout Voltage (VIN-VOUT) 2`

表级脚注绑定同时识别 `(N)`、`Note N` 和参数名尾随数字，并保留跨页脚注。

### 3.3 单位列与单位继承

- `_apply_merged_cell_values` 的 unit column 识别统一为 `UNIT` / `UNITS` / `Unit` / `Units`。
- `EvidenceStore.raw_unit` 使用 `^units?$`。
- `_raw_value` 使用标准 header normalize，支持 `Min.` / `Typ.` / `Max.`。
- 合并单位单元格只在同一 parameter block 内传播，不跨参数借用。

### 3.4 多值单元格与逻辑行

Validator 允许 source field 中出现多个数值，例如 `250 200`：

- 候选值只要是 source field 中的数值之一即可。
- 条件仍必须由行/表/脚注 evidence 支持。
- 不再直接报 `SOURCE_VALUE_NOT_SINGLE`。
- 多值 variant 条件仍由 Gold/Agent 的条件区分，例如 `VR ≥ 2.5V` / `VR < 2.5V`。

### 3.5 表头条件、全温标记与 Agent/Validator/Repair

`read_table` 新增：

```text
section_title
section_conditions
section_notes
rows[].full_temperature
```

- `section_conditions`：真实表头公共条件。
- `section_notes`：boldface/full-temperature 规则。
- `full_temperature`：行内 `·` / `•` / `●` / `*` 标记。
- LDO Prompt 明确要求 Agent 把 section conditions 和 full-temperature 规则写入 `test_conditions`。

Validator / Repair 使用同一份 section preamble 解析，新增：

- `IL` ↔ `ILOAD` 变量别名。
- `VEN` / `VENABLE` / `EN` 别名。
- `≥` / `≤` / `×` / `µ` / en dash 归一化。
- `VEN = 0.9 V` 等正电压 enable 证据识别。
- `VEN ≤ 0.4 V` / `VEN = 0` 等 disabled 证据识别。
- 无负载 Ground Current 的 no-load + enabled 身份校验。
- `IGND` / `Ground pin current` 在 `IOUT = 0 mA` 且 enabled 时接受为 `quiescent_current`；loaded ground current 仍拒绝。

### 3.6 检索与工具预算

- `search_tables` 默认 limit 从 5 提升到 8。
- 通用查询别名：input/output voltage、output current、quiescent/ground、shutdown、dropout。
- 表格检索文本加入 section title + section preamble，减少“有效规格表检索不完整”。
- `read_table` 返回 section conditions/notes，减少 Agent 额外读取 preamble 的工具调用。

未放宽 Quality Gate 的证据要求；footnote、table-row、source hash 和 section 约束保持不变。

## 4. Evaluator：confirmed_absent 计 FP

修复前：

- `confirmed_absent` scope 没有 Gold 正例，预测被 `DOCUMENT_OR_PARAMETER_NOT_IN_GOLD_SCOPE` 排除。
- 结果是错误预测不计 FP。

修复后：

- `confirmed_absent` scope 被视为已标注 evaluable scope。
- 该 scope 内的预测进入正式匹配，未匹配即 FP。
- 真正 `out_of_scope` scope 仍单独进入 `out_of_scope_predictions`，不计 FP。

G5 SPX3819 的 quiescent 2 条 + shutdown 3 条预测因此从“被排除”变为 5 个 FP，SPX frozen strict F1 从 1.0 降为 0.8276。这是预期口径修正。

## 5. G5 历史预测离线回归

使用 46 条 G5 candidate 预测 + 原始 PDF + 新解析/Validator 重新验证。

### 5.1 Validator 状态迁移

| 文档 | invalid→validated | invalid→pending | invalid→invalid | validated→validated | pending→pending |
|---|---:|---:|---:|---:|---:|
| MCP1700 | 2 | 10 | 1 | 0 | 0 |
| SPX3819 | 2 | 12 | 5 | 0 | 1 |
| TLV702 | 2 | 0 | 0 | 5 | 6 |
| **合计** | **6** | **22** | **6** | **5** | **7** |

修复的 Validator 误拒绝：

```text
MCP1700 quiescent_current 1.6 µA typ / 4 µA max
SPX3819 quiescent_current 0.05 µA typ / 3 µA max
TLV702 quiescent_current 35 µA typ / 55 µA max
```

这些迁移来自：

- section/table 关联修复；
- Unit/Units 单位继承；
- no-load Ground Current 身份与 enable 电压识别。

仍为 pending 的 22 条主要是真实提参缺陷：

- MCP1700 Dropout/Input 未 cite Note 1/5；
- SPX3819 Dropout 未 cite cross-page Note 2；
- MCP1700 output current 条件不完整。

仍为 invalid 的 6 条是正确拒绝：

- output voltage accuracy / 非单值 / 无单位候选。

TLV702 的 5 条 validated 保持 validated，无回归。

### 5.2 G5 frozen vs G6 candidate 指标

| 文档 | G5 frozen strict F1 | G6 candidate strict F1 | 说明 |
|---|---:|---:|---|
| MCP1700 | 0.0000 | 0.0000 | 历史条件缺陷未变；G6 candidate 更完整 |
| SPX3819 | 0.8276 | 0.0000 | evaluator FP 修正 + G6 Gold 增加公共条件，历史预测未重跑 |
| TLV702 | 0.0000 | 0.0000 | 历史预测仍缺公共条件 |

SPX3819 G6 candidate F1 下降不是新代码回归，而是两个正确变化叠加：

1. Evaluator 把 confirmed_absent 的 5 条预测计 FP。
2. G6 Gold 增加真实公共条件，G5 历史预测只含 `IL`，没有重新调用 LLM。

因此 G5 历史预测不能作为 G6 Gold 的正式成绩，只能作为回归诊断。

### 5.3 错误分类

| 类别 | 数量/对象 | 处理 |
|---|---|---|
| Validator 误拒绝 | 6 条 quiescent | 已修复，invalid→validated |
| 真实提参错误 | 22 条 pending | 仍需 Agent 重新提参/Repair |
| Gold 错误 | 43 条 candidate changed | 已生成 G6 candidate diff，待人工确认 |
| Evaluator 错误 | confirmed_absent 预测被排除 | 已修复，计 FP |
| 正确拒绝 | 6 条 accuracy/ambiguous | 保持 invalid |

## 6. 测试

```text
Full V2/P0:           373 passed
No private fixtures:  245 passed / 128 skipped
G5 baseline:          364 passed
New G6 tests:           9
```

新增测试：

```text
backend/tests/v2/test_evaluation_g6.py
- confirmed_absent 预测计 FP
- out_of_scope 预测不计 FP
- table/row/footnote condition scope
- 通用章节 heading 识别
- 表格最近前置 heading 关联
- Units 列与 full-temperature 输出
- IL/ILOAD 别名与 enable/disable 门控
- Note N / 裸上标脚注 marker
```

## 7. 产物

```text
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g6_candidates/
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g6_regression/
```

关键文件：

```text
g6_candidates/g6_gold_candidate_summary.json
g6_candidates/gold_candidate_diff_all.csv
g6_candidates/test_*/gold_candidate.json
g6_candidates/test_*/gold_candidate_diff.csv/md
g6_regression/g6_g5_regression.json
g6_regression/g6_g5_regression.md
```

验收 ZIP：

```text
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g6_acceptance.zip
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g6_acceptance.zip.sha256
```

## 8. 最小人工确认清单

以下均为 candidate，未自动批准或冻结：

1. TLV702 Table 6 公共条件改为 `over operating free-air temperature range (unless otherwise noted)`，不再继承 junction temperature/脚注(1)。
2. SPX3819 12 条 Dropout 增加 Electrical Specifications 公共条件；`·` 标记的 max 值增加 `TJ = -40°C to +125°C`；全部增加跨页 `Note 2`。
3. MCP1700 粗体值使用 `TJ = -40°C to +125°C`、非粗体值保留 `TA = +25°C`；`IL`/`ILOAD` 按别名处理。
4. Gold 条件 scope 由 `row` 修正为 table/footnote；G4 TPS7A02 的 6 条 Table 7 公共条件改为 table scope，并补 provenance，不展开 TJ。
5. Evaluator 对 `confirmed_absent` 预测计 FP 的口径。
6. G6 candidate 是否接受为下一版 Gold；本轮不冻结。

## 9. Git 状态

本轮只完成代码修复、离线验证与 candidate 整理；未 commit、未 push。

```text
modified:
  backend/app/evaluation/evidence_rules.py
  backend/app/evaluation/metrics.py
  backend/app/evaluation/review.py
  backend/app/parsing/document_index.py
  backend/app/parsing/evidence_store.py
  backend/app/skills/ldo/prompts.py
  backend/app/skills/schema.py
  backend/app/tools/datasheet.py
  backend/app/validation/v2_validator.py
untracked:
  backend/scripts/g6_build_gold_candidates.py
  backend/scripts/g6_regression_g5.py
  backend/tests/v2/test_evaluation_g6.py
  docs/v2/evaluation/G6_IMPLEMENTATION_REPORT.md
```

## 10. 风险与后续

- 本轮未调用真实 LLM；G6 代码修复尚未在真实 Agent 上验证。
- G5 历史预测是修复前产物，不能替代 G6 重新提参。
- G6 Gold candidate 仍需人工确认，尤其 MCP 粗体温度规则和 SPX `·` 全温标记解释。
- 下一轮应在确认 candidate 后，使用独立 run 重新执行三份文档，验证 `EXCLUDED_SOURCE_SECTION`、`UNIT_NOT_IN_EVIDENCE`、`CONDITION_MISSING` 和 footnote citation 是否真实下降。
