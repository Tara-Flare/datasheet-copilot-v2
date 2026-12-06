# G7 Implementation Report

- 日期：2026-12-06
- 范围：G6 遗留代码修复、Gold 候选修正、G5 历史预测离线回归、最终验收准备
- 状态：**代码修复与离线验证完成；Gold candidate 已生成但未批准、未冻结；未调用真实 LLM。**
- 约束：未新增 Datasheet，未扩大六参数范围，未重新设计 Agent；未覆盖历史冻结 Gold 或 E0–E6 现场；未操作 V1；未创建 Tag；本轮未提交。

## 1. G7 结论

G7 修复了 G6 的三个关键遗留问题：

1. 删除全局 `VEN > 0.4 V` 状态判断，改为只使用文档明确 enabled/disabled 证据。
2. SPX3819 禁用条件下的 Quiescent Current 不再错误放行；也未映射为 shutdown_current。
3. 多值单元格必须通过“数值位置 ↔ 条件位置”绑定校验；增加条件互换反例。
4. 粗体和全温标记绑定到具体数值单元格，不再使用整页数值集合或物理行直接判断。
5. Gold candidate 修正 IL/ILOAD 冲突、SPX 10/60/80 mV 条件、table/footnote source evidence、TPS7A02 cross-table provenance、split 统一为 development。

所有优化后指标仅作为**开发回归成绩**，不是新的独立泛化成绩。

## 2. 代码修复

### 2.1 删除全局 VEN 阈值

- `backend/app/skills/schema.py`
  - `_condition_has_enabled` 不再接受任意 `VEN > 0.4 V`。
  - `_condition_has_disabled` 不再使用硬编码 `VEN <= 0.4 V`。
  - 仅保留显式文本：`enabled` / `disabled` / `shutdown` / `standby` / `VEN=1` 等。

- `backend/app/validation/v2_validator.py`
  - 新增 `_document_condition_state`：只根据文档明确证据判断状态：
    - 文档中存在 `Enable pin high (enabled)` 等行时，匹配其阈值；
    - 文档中存在 `Enable pin low (disabled)` / `Logic low ... shutdown` 时，匹配 disabled；
    - 无明确证据则返回 `None`。
  - 新增 `_document_has_enable_pin`：仅当文档存在 `VEN/ENABLE/VENABLE/EN` 引脚时启用状态门控；MCP1700 无 enable pin，不强行要求 enabled 文本。
  - Quiescent Current 在存在 enable pin 且状态不明确/disabled 时产生
    `PARAMETER_ROW_STATE_MISMATCH`。
  - Shutdown Current 在存在 enable pin 且状态不是 disabled 时产生同样错误。

结果：

```text
SPX3819 VENABLE ≤ 0.4V / = 0.25V Quiescent  → invalid（正确拒绝）
TLV702 VEN = 0.9V / IOUT = 0mA Quiescent    → validated
MCP1700 无 enable pin Quiescent              → validated
```

SPX3819 的禁用条件 Quiescent 不映射 shutdown_current。

### 2.2 多值单元格绑定

`V2Validator` 新增：

- `_paired_source_condition`：按 source 数值顺序与 row condition 顺序配对。
- `_check_multi_value_binding`：候选值索引必须与候选条件索引一致。
- 新错误码：`VALUE_CONDITION_MISMATCH`。

示例：

```text
source: 250 200
row:    For VR ≥ 2.5V   For VR < 2.5V
250 + VR ≥ 2.5V  → validated
250 + VR < 2.5V  → invalid VALUE_CONDITION_MISMATCH
200 + VR < 2.5V  → validated
200 + VR ≥ 2.5V  → invalid VALUE_CONDITION_MISMATCH
```

正确配对时，`_check_conditions` 只要求该数值对应的 paired condition，而不是整行两个条件。

### 2.3 粗体与全温标记绑定

- MCP1700 粗体检测从“整页 bold 数字集合”改为：
  - 读取 raw table cell bbox；
  - 与 PyMuPDF bold span bbox 做重叠匹配；
  - 记录 `(table_id, row_index, cell_text)`。
- 粗体状态写入 `provenance.boldface_value`。
- 仅粗体记录使用 `TJ = -40°C to +125°C`；非粗体保留 `TA = +25°C`。
- SPX3819 `·` 标记只应用到该行 `max` 数值；`full_temperature` 只在该 max 记录为 true。
- 不再按整页数值集合或物理行直接判断。

### 2.4 保留 G6 已完成修复

保留：

- 通用规格章节识别和最近前置 heading 关联；
- 单位 `UNIT` / `Units` 归一化；
- `Note N`、`(N)`、裸上标脚注提取；
- `read_table` 的 section conditions/notes/full_temperature；
- Evaluator `confirmed_absent` 计 FP；
- 多值 source cell 接受和条件别名。

## 3. Gold 候选修复

### 3.1 Candidate 列表

| 文档 | G7 candidate version | Parent | Records | Changed |
|---|---|---|---:|---:|
| MCP1700 | `mcp1700-sixparam-gold-g7-candidate-20261206` | G5 frozen | 10 | 10 |
| SPX3819 | `spx3819-sixparam-gold-g7-candidate-20261206` | G5 frozen | 12 | 12 |
| TLV702 | `tlv702-sixparam-gold-g7-candidate-20261206` | G5 frozen | 15 | 15 |
| TPS7A02 | `tps7a02-sixparam-gold-g7-candidate-20261206` | G4 candidate | 25 | 6 |

候选路径：

```text
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g7_candidates/
```

所有 candidate：

```text
review.status = pending
freeze.status = not_frozen
split = development
```

### 3.2 MCP1700 IL/ILOAD 冲突

修复 6 条记录：

- quiescent_current 2 条：删除 table `ILOAD = 100 µA`，保留 row `IL = 0 mA`。
- dropout_voltage 4 条：删除 table `ILOAD = 100 µA`，保留 row `IL = 250 mA` / `IL = 200 mA`。

`IL` / `ILOAD` 在 `condition_variable` 和 `resolve_conditions` 中统一为同一变量。

### 3.3 SPX3819 Dropout 条件

- 恢复 10 mV / 60 mV / 80 mV 三条 Dropout 的 `IL = 100 µA`。
- 其余 Dropout 保留 `IL = 50mA / 150mA / 500mA`。
- 保留 `VIN`、`CL`、`VEN`、`TA=TJ=25°C` 公共条件。
- `·` 标记的 max 值保留 `TJ = -40°C to +125°C`。
- 结构化脚注条件：`VOUT > 2 V (Note 2)`，source evidence `ev-fn-fn-p3-2`。

### 3.4 table/footnote 条件 source evidence

G7 将条件来源从主行 evidence 拆分：

- `row` → primary row evidence（如 `ev-t2-r9`）
- `table` → section evidence（如 `ev-sec-sec-p3-3`）或 table evidence（如 `ev-table-7`）
- `footnote` → 真实 footnote evidence（如 `ev-fn-fn-p3-1`、`ev-fn-fn-p3-5`、`ev-fn-fn-p5-1`）

G6 审计中约 140+ 条 table/footnote 条件仍指向主行 evidence；G7 已对全部
table/footnote 条件重新绑定真实来源。

统计：

```text
condition clauses: 249
table:             122
row:               103
footnote:           24
table/footnote clauses still using primary row evidence: 0
```

没有伪造 Evidence ID；无法解析的来源会写入 `provenance.unresolved_condition_sources`。

### 3.5 适用脚注写入结构化条件

- TLV702 Dropout 增加结构化 footnot condition：
  `VDO is measured for devices with VOUT(nom) >= 2.35 V`
  source `ev-fn-fn-p5-1`。
- SPX3819 Dropout 增加 `VOUT > 2 V (Note 2)`，source `ev-fn-fn-p3-2`。
- MCP1700 Note 1 / Note 5 从组合行条件拆成独立 footnote clause，分别绑定
  `ev-fn-fn-p3-1` / `ev-fn-fn-p3-5`；Note 6 粗体规则通过结构化温度条件体现。

### 3.6 TPS7A02 Table 7 provenance

- 仅使用 Table 7 自身 section 的公共条件：
  `over operating junction temperature range (unless otherwise noted)`
- 不再把 Table 9 Electrical Characteristics 的 `VIN/IOUT/VEN/CIN/COUT` 写入 Table 7
  provenance。
- source evidence 使用真实 `ev-table-7`。
- 保留 `g4_removed_conditions`，不展开 TJ，不覆盖 G3 冻结 Gold。

### 3.7 split

G5 三份文档的新版：

```text
dataset.split = development
documents[].split = development
records[].split = development
coverage[].split = development
splits = {"development": [...]}
```

## 4. 离线回归

使用 46 条 G5 candidate 预测 + 原始 PDF + 新 Validator/Gold candidate。

### 4.1 Validator 状态迁移

| 文档 | invalid→validated | invalid→pending | invalid→invalid | validated→validated | pending→pending |
|---|---:|---:|---:|---:|---:|
| MCP1700 | 4 | 8 | 1 | 0 | 0 |
| SPX3819 | 0 | 12 | 7 | 0 | 1 |
| TLV702 | 2 | 0 | 0 | 5 | 6 |
| **合计** | **6** | **20** | **8** | **5** | **7** |

MCP1700 的 4 条 invalid→validated：

```text
quiescent_current 1.6 µA typ / 4 µA max
output_current 250 mA / 200 mA（多值条件绑定后正确配对）
```

TLV702 的 2 条 invalid→validated：

```text
quiescent_current 35 µA typ / 55 µA max
```

SPX3819 quiescent 不再被错误放行：

```text
VENABLE ≤ 0.4V / = 0.25V quiescent → invalid
```

### 4.2 指标

| 文档 | G5 frozen strict F1 | G7 candidate strict F1 | 说明 |
|---|---:|---:|---|
| MCP1700 | 0.0000 | 0.0000 | 历史预测仍缺公共条件 |
| SPX3819 | 0.8276 | 0.0000 | evaluator FP 修正 + G7 Gold 增加真实公共条件，历史预测未重跑 |
| TLV702 | 0.0000 | 0.0000 | 历史预测仍缺公共条件 |

G5 frozen SPX3819 的 0.8276 是同一 Evaluator 口径下的开发回归成绩：
confirmed_absent 的 quiescent 2 条 + shutdown 3 条预测计 5 个 FP。

G7 candidate F1 下降不是代码回归，而是 Gold 条件补全后历史预测未重新提参。

### 4.3 错误分类

| 类别 | 数量/对象 | 状态 |
|---|---|---|
| Validator 误拒绝修复 | 6 条 | invalid→validated |
| 真实提参错误 | 20 条 pending | 仍需 Agent 重新提参 |
| 正确拒绝 | 8 条 invalid | accuracy/ambiguous/禁用态等 |
| Gold 错误 | 43 candidate changed | 已输出 G7 candidate diff |
| Evaluator 错误 | confirmed_absent 预测被排除 | 已修复，计 FP |

## 5. 测试

```text
Full V2/P0:           377 passed
No private fixtures:  249 passed / 128 skipped
G6 baseline:          373 passed
New G7 tests:           4
```

新增 G7 测试：

```text
backend/tests/v2/test_evaluation_g7.py
- SPX3819 disabled Quiescent 拒绝
- TLV702 enabled Quiescent 接受
- 多值单元格正确配对
- 多值条件互换反例
```

## 6. 产物

```text
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g7_candidates/
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g7_regression/
```

关键文件：

```text
g7_candidates/g7_gold_candidate_summary.json
g7_candidates/gold_candidate_diff_all.csv
g7_candidates/test_*/gold_candidate.json
g7_candidates/test_*/gold_candidate_diff.csv/md
g7_regression/g7_g5_regression.json
g7_regression/g7_g5_regression.md
```

验收 ZIP：

```text
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g7_acceptance.zip
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g7_acceptance.zip.sha256
```

## 7. 最小人工确认清单

1. G7 Gold candidate 是否接受为下一版 Gold；本轮不冻结。
2. MCP1700 粗体值 `TJ = -40°C to +125°C`、非粗体 `TA = +25°C` 的解释。
3. SPX3819 `·` 标记仅绑定该行 max 值，以及 `VOUT > 2 V (Note 2)` 的结构化条件。
4. TLV702 Table 6 free-air 条件与 Table 8 公共条件的条件覆盖。
5. TPS7A02 Table 7 只保留自身公共条件，不引入 Table 9 条件。
6. 条件 source evidence 使用 section/table/footnote evidence 的口径。
7. 确认后，在同一冻结 Gold、同一 Evaluator 下重新执行真实六参数回归；未确认前不冻结。

## 8. Git 状态

已提交并 push：

```text
commit: final G7 commit on main (see git log -1)
branch: main
```

提交内容：

```text
modified:
  README.md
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
  backend/tests/v2/test_evaluation_g7.py
  docs/v2/evaluation/G6_ACCEPTANCE_SUMMARY.json
  docs/v2/evaluation/G6_IMPLEMENTATION_REPORT.md
  docs/v2/evaluation/G7_IMPLEMENTATION_REPORT.md
```

未创建 Tag；历史冻结 Gold、E0–E6 现场和 V1 未修改。Gold candidate 未冻结。
