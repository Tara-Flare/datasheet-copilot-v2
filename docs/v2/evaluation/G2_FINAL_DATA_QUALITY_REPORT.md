# G2 Final Data Quality Fix Report

- 日期：2026-12-05
- 输入：`TPS7A02_review_suggestions.csv` + `TPS7A02.pdf`
- 约束：未调用真实 LLM API；未修改旧 Gold；未覆盖 E0–E5 现场；未自动确认；未冻结 Gold；未提交 Git。

## 1. 结论

- 修复 Table 9 Ground Current 的跨行污染。
- Table 9 脚注改为按行内 marker 绑定，不再把整表脚注挂到每一行。
- 表级默认条件与行级覆盖分开保存，并生成 effective conditions。
- TPS7A02 coverage split 全部为 `development`。
- 重新生成 EvidenceStore 快照、证据映射和审核包。
- 建议六参数规格记录：**25 条**（从建议 CSV 推导，不在代码中硬编码数量）。
- E5 validated 预测：24/25 内容命中；唯一漏提是修复后的 `60 nA max` Ground Current。

## 2. Ground Current 修复

原文 Table 9 的视觉结构：

```text
IGND
  IOUT = 0 mA, TJ = 25°C          TYP 25   MAX 46  nA
  IOUT = 0 mA, TJ = -40..+85°C             MAX 60  nA

IGND/IOUT
  5 µA ≤ IOUT < 1 mA, TJ = 25°C   TYP 1 %
  1 mA ≤ IOUT < 100 mA            TYP 0.25 %
  IOUT ≥ 100 mA                   TYP 0.15 %
```

修复后逻辑证据：

| symbol | value | type | unit | conditions | evidence | status |
|---|---:|---|---|---|---|---|
| IGND | 25 | typ | nA | IOUT = 0 mA; TJ = 25°C | `ev-t9-r8` | original |
| IGND | 46 | max | nA | IOUT = 0 mA; TJ = 25°C | `ev-t9-r8` | original |
| IGND | 60 | max | nA | IOUT = 0 mA; TJ = -40..+85°C | `ev-t9-r9-logical-0` | repaired |
| IGND/IOUT | 1 | typ | % | 5 µA ≤ IOUT < 1 mA; TJ = 25°C | `ev-t9-r9-logical-1` | repaired |
| IGND/IOUT | 0.25 | typ | % | 1 mA ≤ IOUT < 100 mA; TJ = 25°C | `ev-t9-r10` | original |
| IGND/IOUT | 0.15 | typ | % | IOUT ≥ 100 mA; TJ = 25°C | `ev-t9-r11-logical-0` | repaired |

处理：

- 原 `ev-t9-r9` 保留在 EvidenceStore 快照中，但标记为被修复行 supersede。
- 原 `ev-t9-r11` 条件 `mA` 错误，保留原证据并新增修复证据。
- `60 nA` 不再和 `5 µA ≤ IOUT < 1 mA` / `TYP=1%` 混在同一条记录。
- `1%` 明确归入带载 `IGND/IOUT`，并作为 `loaded_ground_current` 建议 reject，不会进入 quiescent Gold。

## 3. 脚注与条件继承

脚注绑定规则：

- 只绑定 row text / parameter / conditions 中实际出现的 `(n)` marker。
- 不再把 Table 9 全部 4 个脚注绑定到每一行。
- 示例：
  - Ground current：无脚注。
  - Dropout：仅脚注 (4)。
  - Load regulation：脚注 (2)；若条件中出现 `(1)`，同时保留脚注 (1)。
  - Ground current in dropout：脚注 (3)。
  - Line regulation：脚注 (1)。

条件分层：

```text
table defaults < footnote conditions < row conditions
```

修复示例：

- Table 9 默认 `IOUT = 1 mA`。
- Dropout 脚注 (4) 覆盖为 `IOUT = 200 mA`，并加入 `VIN` 扫描说明。
- Ground current 行 `IOUT = 0 mA` 覆盖默认 `IOUT = 1 mA`。
- Table 7 Recommended Operating Conditions 使用自己的默认：
  - `over operating junction temperature range (unless otherwise noted)`
  - `TJ = -40°C to 125°C`（同表 TJ 行）
  - 不再错误继承 Table 9 的 `IOUT = 1 mA` 等默认条件。

## 4. Coverage split

TPS7A02 审核包与 coverage template：

```text
split = development
```

`coverage_template.csv`：

```text
rows: 48
development: 48
unannotated: 18
out_of_scope: 30
```

`unannotated` 对应 3 个 specification table × 6 参数；`out_of_scope` 对应 5 个非规格 table × 6 参数。只有人工把 scope 改为 `complete` / `confirmed_absent` 后才支持正式指标。

## 5. 重新生成的产物

审核包：

```text
g2_final/
├── tps7a02_annotation_review.csv
├── tps7a02_annotation_review.html
├── tps7a02_annotation_draft.csv
├── tps7a02_annotation_draft.html
├── tps7a02_annotation_package.json
├── tps7a02_proposed_spec_records.csv      # 25 条待审规格记录
├── coverage_template.csv
├── evidence/tps7a02_evidence_store.repaired.json
├── mapping/tps7a02_evidence_map.json
├── reports/e5_missed_report.json
├── reports/e5_missed_report.md
└── README.md
```

EvidenceStore 快照包含：

- 原始 EvidenceStore 全部 evidence。
- 3 条修复逻辑 evidence。
- Ground current group 的 source row / supersedes / conditions / hashes。

## 6. 建议六参数记录

从建议 CSV 的 `RECOMMEND_INCLUDE` + `BLOCK_EVIDENCE_REPAIR` 推导：

```text
input_voltage      2
output_voltage     2
output_current     2
quiescent_current  3
dropout_voltage   14
shutdown_current   2
----------------------
total             25
```

代码不硬编码 `25`，也不硬编码具体 value/ID；数量由建议 CSV 和 PDF 修复结果计算。

## 7. E5 历史预测漏提检查

使用未审核建议构造 diagnostic Gold-like records，不标记 confirmed，不写官方指标。

E5 validated：

```text
Gold-like records: 25
E5 predictions:     24
```

内容级（identity + value_type + value + unit）：

```text
TP 24, FP 0, FN 1
Precision 1.0
Recall    0.96
F1        0.9796
```

唯一漏提：

```text
quiescent_current
value: 60
type:  max
unit:  nA
conditions: IOUT = 0 mA; TJ = -40°C to +85°C
table 9, row 9
```

条件级与 strict-with-evidence 结果同样为：

```text
TP 24, FP 0, FN 1
```

说明：

- E5 已覆盖 Recommended Operating Conditions 的 6 条、Dropout 14 条、Ground current 25/46、Shutdown 2 条。
- E5 未提取修复后的 `60 nA max`。
- 该诊断不是正式 P/R/F1，Gold 仍未确认、未冻结。

## 8. 代码修改

```text
backend/app/evaluation/evidence_rules.py     新增：脚注/默认条件/Ground current PDF 解析
backend/app/evaluation/suggestions.py        新增：建议 CSV → 修复证据 + 审核包
backend/app/evaluation/e5_diagnostic.py      新增：E5 漏提诊断（未确认 Gold）
backend/app/evaluation/annotation.py         脚注按行绑定；split 元数据
backend/app/evaluation/review.py             coverage 默认 split=development
backend/app/evaluation/test_set.py           test 包显式 split=test
backend/app/evaluation/normalization.py      逗号分隔条件 clause 归一化
backend/app/evaluation/cli.py                suggestion-package / e5-missed
backend/tests/v2/test_evaluation_g2_final.py 新增 8 个正反例测试
```

## 9. 测试

```text
Full V2/P0:          352 passed
No private fixtures: 228 passed / 124 skipped
New G2 final tests:   8
```

新增测试覆盖：

- Ground current 60 nA 与 1% 不再混行。
- 1% 只进入 loaded ground current，不作为 quiescent。
- 脚注只按 row marker 绑定。
- 表级默认条件 < 脚注 < 行级覆盖。
- Table 7 不继承 Table 9 默认条件。
- TPS7A02 coverage split=development。
- 建议包 include/exclude/repair 决策与数量由数据推导。
- E5 漏提诊断只使用未审核建议，不产生官方指标。

## 10. 待人工确认

1. 25 条建议记录逐条对照 PDF 确认。
2. Ground current 60 nA 修复证据是否符合人工口径。
3. 1% / 0.25% / 0.15% loaded ground current 继续排除。
4. Dropout 脚注 (4) 的 `IOUT = 200 mA` 与 VIN 扫描条件是否进入最终 Gold。
5. Shutdown 的 `VEN = 0 V` 与 `1.5 V ≤ VIN ≤ 5.0 V` 条件是否完整。
6. 人工确认后再声明 coverage `complete/confirmed_absent`。
7. 当前未提交 Git、未冻结 Gold。
