# G4 Implementation Report

- 日期：2026-12-05
- 范围：统一提参规范、TPS7A02 开发集验收、三份 held-out 审核包
- 约束：未调用真实 LLM API；未自动批准/冻结新版 Gold；未运行 held-out 提参实验；未修改历史运行现场；未操作 V1；未创建 Tag。

## 1. 统一提参规范

新增：

```text
docs/v2/evaluation/EXTRACTION_SPEC.md
```

规范定位：

- 项目是面向电子元器件 Datasheet 的智能结构化提参 Agent。
- 不是硬件知识推理系统。
- 不强制把公共条件中的引用展开为其他独立参数行的具体数值。
- 不用模型常识补全未披露信息。

规范覆盖：

- 参数身份、原始名/符号、canonical name。
- 数值、Min/Typ/Max、非数值显式标记。
- 单位 raw/canonical、单位继承来源。
- 行级条件、表头公共条件、适用脚注、型号范围。
- Evidence ID/hash、页码/表号/行号/片段、脚注证据。
- 输出基数：多条件、多值型、多 variant、多逻辑片段分别输出。
- 排除项：Absolute Maximum、accuracy、regulation、current limit、loaded/dropout ground current、thermal shutdown 等。
- strict 匹配口径：比较记录中保存的条件，不要求 Evaluator 展开公共条件引用。

已同步更新：

```text
docs/v2/SCOPE.md
docs/v2/PRD.md
docs/v2/evaluation/EVALUATION_DESIGN.md
docs/v2/evaluation/G2_HUMAN_REVIEW_GUIDE.md
backend/app/evaluation/matcher.py   # condition_matches 文档语义
```

## 2. 新版 Gold 审核候选

旧 G3 冻结 Gold 保持不变：

```text
dataset_version: tps7a02-sixparam-gold-g3-20261205
freeze sha256:   d622e926bd83ff07f630f48dd663c37a3c9906433f4945fb4c8d9f7d8004d1a0
```

新版候选：

```text
dataset_version: tps7a02-sixparam-gold-g4-candidate-20261205
records:         25
freeze:          not_frozen
review status:   pending
```

变更：

```text
changed records: 6
全部为 Table 7 input_voltage / output_voltage / output_current
```

差异口径：

- G3 Gold 条件：

```text
over operating junction temperature range (unless otherwise noted)
TJ = -40°C to 125°C
```

- G4 候选条件：

```text
over operating junction temperature range (unless otherwise noted)
```

原因：

- `TJ = -40..125` 来自同表 TJ 行，不是 input/output/output-current 行自己的行级条件。
- 按 `EXTRACTION_SPEC.md`，公共条件引用不强制展开为其他独立参数行的具体数值。
- 不降低 strict 标准；只修正 Gold 条件口径。
- 不针对 TPS7A02 硬编码；候选生成按“公共条件引用未在证据中出现”的通用规则执行。

产物：

```text
/data/data1/sys/jupyter-lab/v2-eval-runs/g4-20261205T154105Z/gold_candidate/
├── gold_candidate.json
├── gold_candidate_diff.csv
├── gold_candidate_diff.md
└── gold_candidate_summary.json
```

## 3. Provisional E5/E6 试评

新版候选未确认、未冻结，以下全部标记为 **provisional**，不是正式成绩。

### 3.1 E5

| 阶段 | Strict TP/FP/FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| candidate | 24 / 0 / 1 | 1.0 | 0.96 | 0.9796 |
| validated | 24 / 0 / 1 | 1.0 | 0.96 | 0.9796 |
| committed | 24 / 0 / 1 | 1.0 | 0.96 | 0.9796 |

唯一 missing：

```text
quiescent_current 60 nA max
```

E5 内容级与 strict 相同；字段准确率各阶段均为 1.0。

### 3.2 E6

| 阶段 | Strict TP/FP/FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| candidate | 25 / 0 / 0 | 1.0 | 1.0 | 1.0 |
| validated | 25 / 0 / 0 | 1.0 | 1.0 | 1.0 |
| committed | 25 / 0 / 0 | 1.0 | 1.0 | 1.0 |

E6 字段准确率：

```text
identity 1.0  value_type 1.0  value 1.0
unit 1.0      conditions 1.0  evidence 1.0
```

结论：

- 新版候选口径下，E6 在 Candidate/Validated/Committed 三阶段均为 25/25。
- E5 仍仅缺 60 nA，属于历史漏提，不是新版候选造成的。
- 这不是正式冻结 Gold 成绩；候选仍需人工确认。

产物：

```text
/data/data1/sys/jupyter-lab/v2-eval-runs/g4-20261205T154105Z/provisional_eval/
├── provisional_eval.json
└── provisional_eval.md
```

## 4. Committed 字段诊断异常

G3 阶段 Committed 字段诊断出现：

```text
value_type 0.68
evidence   0.36
```

诊断结果：

- 不是 PredictionAdapter 读取错误。
- Committed 导出记录的证据、值类型、条件本身正确。
- 问题在 `field_views`：同一 `(document, parameter, value_type)` 组内用 `zip` 顺序配对；Committed 导出顺序与 Gold 顺序不同，导致 evidence/value_type 字段诊断错配。
- strict 官方指标使用最大基数二分图匹配，不受该问题影响。

修复：

- `field_views` 在组内按“排除当前被诊断字段”的稳定 link signature 排序后再配对。
- 修复后 G3 Gold 上 E6 Committed 字段准确率恢复为 1.0。
- 新增顺序无关测试。

结论：PredictionAdapter 无问题；字段诊断匹配器有顺序敏感缺陷，已修复。

## 5. 三份 held-out 审核包

按统一规范批量更新：

| Document | Vendor | Part | Review rows | Draft rows | 主要参数 |
|---|---|---|---:|---:|---|
| `test:microchip_mcp1700` | Microchip | MCP1700 | 10 | 18 | 六参数候选 |
| `test:maxlinear_spx3819` | MaxLinear | SPX3819 | 42 | 61 | input/output/dropout/quiescent/shutdown |
| `test:ti_tlv702` | Texas Instruments | TLV702 | 30 | 45 | 六参数候选 |
| **合计** | | | **82** | **124** | |

每份包包含：

- PDF 页码、表号、行号、原始行文本。
- 原始证据 ID/hash。
- 行级条件、表头公共条件、适用脚注。
- `effective_conditions` 与 condition provenance。
- 预填建议值/类型/单位/条件。
- 排除理由和建议 reject/pending。
- QC flags：
  - `variant_scope_unverified`
  - `merged_cell_review`
  - `cross_page_continuation`
  - `unit_missing`
  - `row_conditions_missing`
  - `multiple_value_fields`
  - `footnote_condition_required`
  - 身份/排除类 flags

说明：

- 所有行 `review_status=unreviewed`。
- 无 Gold 字段、无 Candidate、无 E5/E6 答案。
- 未运行 held-out 提参实验。
- 未自动批准/冻结。
- 单人审核 + 自动 QC + 高风险二次复查；不虚构独立审核人。

下载 ZIP：

```text
/data/data1/sys/jupyter-lab/v2-eval-runs/g4-20261205T154105Z/g4_holdout_review_packages.zip
```

ZIP SHA256：

```text
837240f0450514625f3c3d536b59df561c431dbd0fba33d47241ac8316c9728f
```

## 6. 测试

```text
Full V2/P0:          360 passed
No private fixtures: 232 passed / 128 skipped
Original baseline:   352 passed, no regression
New G4 tests:          2
```

新增/更新测试：

- `field_views` 顺序无关。
- G3 formal logical row / row footnotes / 60 nA validation（沿用）。
- G3 Gold import fragment/coverage（沿用）。

## 7. 产物汇总

```text
/docs/v2/evaluation/EXTRACTION_SPEC.md
/docs/v2/evaluation/G4_IMPLEMENTATION_REPORT.md

g4-20261205T154105Z/
├── gold_candidate/
│   ├── gold_candidate.json
│   ├── gold_candidate_diff.csv
│   ├── gold_candidate_diff.md
│   └── gold_candidate_summary.json
├── provisional_eval/
│   ├── provisional_eval.json
│   └── provisional_eval.md
├── holdout/
│   ├── packages/
│   ├── holdout_manifest.json
│   └── README.md
└── g4_holdout_review_packages.zip
```

## 8. 待确认事项

1. 新版 Gold 候选 6 条 Table 7 条件变更需人工确认。
2. 确认后是否冻结 G4 Gold、是否替换 G3 作为 development Gold。
3. 三份 held-out 审核包仍需逐条 PDF 核对、补漏、声明 coverage。
4. Held-out 提参实验按本轮约束未运行。
5. 旧 G3 冻结 Gold、E5/E6 原始现场保持只读。

## 9. Git

```text
Full V2/P0:          360 passed
No private fixtures: 232 passed / 128 skipped
Original baseline:   352 passed, no regression
New G4 tests:          2
```

提交与 push 结果见最终回复；不提交 PDF、运行产物、密钥或私有数据。
