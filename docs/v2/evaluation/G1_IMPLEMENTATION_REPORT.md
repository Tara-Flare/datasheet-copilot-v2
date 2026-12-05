# G1 Implementation Report

- 日期：2026-12-05
- V2 HEAD：`78af0ed`
- 阶段：G1 评测基础设施 + G2 标注工具准备
- 约束：未调用真实 LLM；未修改 Agent / Validator / Gate / Gold；未写入旧工程。
- 后续：G2 已修正 scope、证据映射、审核流程和 test workspace；以 `G2_IMPLEMENTATION_REPORT.md` 为准。本文件保留 G1 历史统计，并在相关章节标注 G2 更新。

## 1. 实现范围

| 任务 | 状态 | 实现 |
|---|---|---|
| T01 Gold Schema | DONE | `schemas.py`：GoldDataset / GoldRecord / ConditionClause / Evidence / Review |
| T02 GoldAdapter | DONE | `gold_adapter.py`：旧 76 条 + TPS7A02 Table9 51 条只读适配 |
| T03 Coverage | DONE | `coverage.py`：document × parameter × source_scope |
| T04 Unit/Condition normalizer | DONE | `normalization.py`：单位换算、条件 clause、范围/不等号归一化 |
| T05 Matcher/Metrics | DONE | `matcher.py`：最大基数一对一二分图匹配；`metrics.py`：TP/FP/FN、字段、证据、入库质量 |
| T06 Evaluator CLI/Report | DONE | `cli.py` / `report.py`：adapt-gold、coverage、evaluate、annotation；JSON/MD/CSV |
| T07 Dev/test split + leakage | DONE | split 字段、coverage gate、prediction source guard |
| T11 Ingestion quality | DONE | committed stage 入库质量；无审计 `not_measured` |
| G2 annotation package | DONE | `annotation.py`：source-only CSV/JSON/HTML review package |

新增 CLI：

```bash
PYTHONPATH=backend python -m app.evaluation.cli adapt-gold ...
PYTHONPATH=backend python -m app.evaluation.cli coverage ...
PYTHONPATH=backend python -m app.evaluation.cli evaluate ...
PYTHONPATH=backend python -m app.evaluation.cli annotation ...
```

## 2. 旧 Gold 适配统计

读取：

```text
../Datasheet-Copilot/data/outputs/experiments/B3.5b/gold/gold.frozen.json
../Datasheet-Copilot/data/outputs/experiments/B3.2b/preflight/gold_standard.table9.v2.json
```

结果：

```text
documents:        5
source records:   127
eligible MVP:     43
confirmed:        127
```

来源拆分：

| 来源 | 文档 | 源记录 | MVP eligible |
|---|---:|---:|---:|
| 旧冻结 Gold | 4 | 76 | 24 |
| TPS7A02 Table9 | 1 | 51 | 19 |
| **合计** | **5** | **127** | **43** |

参数分布：

```text
dropout_voltage:     22
quiescent_current:    9
shutdown_current:    12
input_voltage:        0
output_voltage:       0
output_current:       0
```

原始记录、`review.status=confirmed`、review notes、legacy identity 与 source hash 均保留在 `provenance`。

没有无条件合并：

- `ground_current` 仅 no-load 条件映射到 `quiescent_current`。
- 带载 / dropout ground current 保持 `evaluation_eligible=false`。
- `shutdown_current` 保留 `evaluation_group=shutdown|standby`。
- `accuracy`、current-limit 族不映射到 MVP 参数。

## 3. Coverage 统计

旧 Gold + TPS7A02 Table9 合并后：

```text
complete:          0
partial:          12
unannotated:      18
out_of_scope:     33
confirmed_absent:  0
```

含义：

- 没有 `complete` scope，因此**没有正式全量 P/R/F1**。
- 12 个 partial scope 覆盖 dropout/quiescent/shutdown 的局部回归。
- 18 个 unannotated scope 对应 input/output voltage、output current，以及未补标范围。
- 33 个 out_of_scope records 为非 MVP identity。

## 4. E5 离线评测

E5 只作为 Prediction，不作为 Gold。

```text
run:   tps7a02-sixparam-e5-par-live-20261205T051814Z
Gold:  TPS7A02 Table9 eligible scope（19 条）
stage: candidate / validated / committed
```

G1 原始诊断（未做 scope gate）：

| 阶段 | Gold | Prediction | TP | FP | FN | 正式 P/R/F1 | 诊断 P/R/F1 |
|---|---:|---:|---:|---:|---:|---|---|
| candidate | 19 | 24 | 4 | 20 | 15 | null | 0.1667 / 0.2105 / 0.1861 |
| validated | 19 | 24 | 4 | 20 | 15 | null | 0.1667 / 0.2105 / 0.1861 |
| committed | 19 | 24 | 4 | 20 | 15 | null | 0.1667 / 0.2105 / 0.1861 |

G2 修正 scope 后（Table 7 的 6 条预测不再计 FP）：

| 阶段 | Gold | Prediction | 排除 out-of-scope | TP | FP | FN | 正式 P/R/F1 | 诊断 P/R/F1 |
|---|---:|---:|---:|---:|---:|---:|---|---|
| candidate | 19 | 18 | 6 | 4 | 14 | 15 | null | 0.2222 / 0.2105 / 0.2162 |
| validated | 19 | 18 | 6 | 4 | 14 | 15 | null | 0.2222 / 0.2105 / 0.2162 |
| committed | 19 | 18 | 6 | 4 | 14 | 15 | null | 0.2222 / 0.2105 / 0.2162 |

**正式 P/R/F1 为 null**，因为 TPS7A02 Table9 scope 是 `partial`，不是完整六参数 Gold。

字段诊断（validated, G2）：

| 字段 | 准确率 |
|---|---:|
| identity | 1.0 |
| value_type | 1.0 |
| value | 1.0 |
| unit | 1.0 |
| conditions | 0.2222 |
| evidence | 1.0 |

G2 证据映射后，validated evidence 字段准确率为 1.0；conditions 偏低主要来自 E5 给 dropout 行额外加入了 `IOUT = 200 mA` 条件，而 Table9 Gold 只保留了行级条件。这是真实预测差异，不应通过放宽 strict 匹配掩盖。

错误分类（validated, G2）：

```text
missing:    15
extra:      14
duplicate:   0
ambiguous:   0
```

Committed ingestion quality：

```text
committed_predictions: 24
strict_correct:         4
error_ingestion_rate:  not_measured
audited:               false
missing_conditions:    0
missing_evidence:      0
```

没有人工审计，因此错误入库率不能写成 0。

## 5. G2 标注包

生成 TPS7A02 六参数 source-only 审核包：

```text
source worklist rows: 61
parameter_counts:
  input_voltage:      10
  output_voltage:     11
  output_current:     11
  quiescent_current:   6
  dropout_voltage:    17
  shutdown_current:    6
draft value rows:     75
suggested reject:     37
specification scope:  40
non-specification:    18
absolute maximum:      3
```

文件：

```text
annotation/
├── tps7a02_annotation_package.json
├── tps7a02_annotation_review.csv
├── tps7a02_annotation_review.html
├── tps7a02_annotation_draft.csv
├── tps7a02_annotation_draft.html
└── README.md
```

保证：

- 只使用 PDF / DocumentIndex / EvidenceStore。
- 不使用 E5 Candidate。
- 所有 source row 和 draft 都是 `review_status=unreviewed`。
- review CSV 的 `gold_value` / `gold_unit` / `gold_value_type` / `gold_conditions` 全部为空。
- draft 只写 `suggested_*`，不写 `gold_*`。
- 保留 page / table / row / fragment / raw fields / conditions / section / footnote evidence / primary evidence ID / source hash。
- 对 61 行做 deterministic triage：规格表候选 `pending`，Pin/Absolute Maximum/功能模式/典型应用/非目标身份建议 `reject`。
- `requires_second_review=TRUE` 的行必须二次复查。
- 不自动确认，不自动冻结。

审核 CSV 为 UTF-8 BOM，便于 Excel 打开。

## 6. 测试

```text
Full V2/P0:          344 passed
Original baseline:   317 passed, no regression
No private fixtures: 224 passed / 120 skipped
New G1 tests:        15
New G2 tests:        12
```

新增测试覆盖：

- Gold schema round-trip
- 单位换算（mV/V）
- 条件范围 / 错误不等号
- 参数身份错误
- 证据位置错误
- 重复预测计入 FP
- 最大基数一对一二分图匹配
- 字段诊断 ambiguous key 不被静默排除
- coverage complete/partial/confirmed_absent/unannotated/out_of_scope
- 无 complete coverage 时正式 F1 为 null
- committed 入库质量 `not_measured`
- legacy Gold 适配与 ground/shutdown 分组
- Table9 dropout-ground 不被错当 dropout voltage
- E5 Candidate/Validated/Committed PredictionAdapter
- source-only annotation package
- Gold/预测泄漏 guard

## 7. G1 产物

```text
<V2_EVAL_RUNS>/g1-20261205T055646Z/
├── adapt_gold.json
├── evaluate_e5.json
├── annotation.json
├── gold/
│   ├── gold_dataset.json
│   ├── gold_adaptation_stats.json
│   ├── coverage.json
│   └── coverage.md
├── e5/
│   ├── evaluation_all_stages.json
│   ├── candidate/
│   ├── validated/
│   └── committed/
└── annotation/
    ├── tps7a02_annotation_package.json
    ├── tps7a02_annotation_review.csv
    ├── tps7a02_annotation_review.html
    └── README.md
```

## 8. 需要人工审核 / 后续事项

1. **六参数 Gold 补标**
   - input/output voltage、output current 仍为 0。
   - 需要 G2 人工审核后新增 Gold；不能直接把 E5 Candidate 当答案。
2. **TPS7A02 全文档 Gold**
   - Table9 只是局部 scope。
   - 需要全文档六参数人工 Gold。
3. **条件 provenance**
   - 旧 Gold 仍以 row-level 为主；需要补 table/section/footnote 结构化条件。
4. **证据 hash**
   - G2 已通过 `evidence_mapper` 把 legacy 76/76、Table9 49/51 映射到真实 V2 EvidenceStore ID/hash；未映射 2 条为 UVLO out-of-scope。
   - 严格匹配会比较 source_hash，不再使用 location-only 放行。
5. **独立 test set**
   - G2 已新增 3 份未参与开发的文档（MCP1700 / SPX3819 / TLV702）annotation workspace，按文档隔离 test split。
   - 仍需人工审核、coverage 声明和冻结后才能作为正式 test Gold。
6. **G2 标注**
   - 61 行只是 source-only worklist，不等于 Gold；75 行 draft 只是建议。
   - 需要逐条 PDF 核对、填写 gold_value/type/unit/conditions、reviewer 与 notes；高风险行二次复查。
7. **E5 指标不是正式成绩**
   - E5 只作为 Prediction；coverage partial，正式 P/R/F1 必须保持 null。
8. **Gate / Validator**
   - 本轮未修改 Agent、Validator、Gate；G1/G2 只构建独立评测基础设施。
