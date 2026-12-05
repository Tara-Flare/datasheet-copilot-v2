# G2 Implementation Report

- 日期：2026-12-05
- V2 HEAD：`78af0ed`（本轮提交前）
- 阶段：G1 收尾 + G2 标注辅助 + G3 独立 test 准备
- 约束：未调用真实 LLM；未修改 Agent / Validator / Gate / 旧冻结 Gold；未使用 E0–E5 输出生成 Gold；未自动批准/冻结。

## 1. 本轮修改

| 文件 | 修改 |
|---|---|
| `backend/app/evaluation/schemas.py` | `PredictionRecord.source_scope` |
| `backend/app/evaluation/prediction_adapter.py` | 从主证据 `table_id` 推导 `table:<id>` |
| `backend/app/evaluation/metrics.py` | scope gate；out-of-scope prediction 不计 FP；输出排除原因 |
| `backend/app/evaluation/matcher.py` | strict `source_hash` 一致；删除 location-only 证据放行 |
| `backend/app/evaluation/evidence_mapper.py` | 新增：PDF/page/table/row/cell → EvidenceStore ID/hash 映射 |
| `backend/app/evaluation/annotation.py` | 61 行 worklist + deterministic draft；vendor 列名兼容；自动 triage |
| `backend/app/evaluation/review.py` | 新增：QC / coverage template / import / freeze guard |
| `backend/app/evaluation/test_set.py` | 新增：按文档隔离的 held-out test workspace |
| `backend/app/evaluation/cli.py` | 新增 `map-evidence`、`annotation-qc`、`annotation-coverage-template`、`annotation-import`、`annotation-freeze`、`test-set`；`evaluate --source-scope` |
| `backend/tests/v2/test_evaluation_g2.py` | 新增 G2 scope/evidence/QC/import/freeze/test-set 测试 |
| `docs/v2/evaluation/EVALUATION_DESIGN.md` | 同步 scope、证据、单人审核、test split 设计 |
| `docs/v2/evaluation/G2_HUMAN_REVIEW_GUIDE.md` | 新增中文人工审核操作说明 |
| `docs/v2/evaluation/G1_IMPLEMENTATION_REPORT.md` | 修正 G1 诊断口径，标注 G2 更新 |

未修改：

- Agent 主体、Validator、Gate。
- 旧冻结 Gold / 旧工程运行现场。
- E0–E5 原始运行产物。

## 2. Scope 修正

规则：

```text
Prediction 只有与 Gold 在
document × parameter × source_scope
一致时才进入匹配。
```

实现：

- Prediction `source_scope` 从主证据 `table_id` 推导为 `table:<id>`。
- Gold 使用 `table:<id>`、`legacy_gold_scope` 或 `document`。
- `legacy_gold_scope` / `document` 视为 wildcard；`table:<id>` 必须精确一致。
- 未标注 document/parameter/scope 的预测进入 `out_of_scope_predictions`。
- `out_of_scope_predictions` 单独报告，不进入 FP。
- 显式 `--source-scope table:9` 同时过滤 Gold 和 Prediction。

E5 重算（TPS7A02 Table9 scope）：

| 阶段 | Gold | 可比较 Prediction | 排除 out-of-scope | TP | FP | FN | 正式 P/R/F1 | 诊断 P/R/F1 |
|---|---:|---:|---:|---:|---:|---:|---|---|
| candidate | 19 | 18 | 6 | 4 | 14 | 15 | null | 0.2222 / 0.2105 / 0.2162 |
| validated | 19 | 18 | 6 | 4 | 14 | 15 | null | 0.2222 / 0.2105 / 0.2162 |
| committed | 19 | 18 | 6 | 4 | 14 | 15 | null | 0.2222 / 0.2105 / 0.2162 |

排除的 6 条 Prediction 均来自 `table:7`（Recommended Operating Conditions），不是 Table 9 Gold scope。正式 P/R/F1 仍为 `null`，因为 Table 9 coverage 是 `partial`。

字段诊断（validated）：

| 字段 | 准确率 |
|---|---:|
| identity | 1.0 |
| value_type | 1.0 |
| value | 1.0 |
| unit | 1.0 |
| conditions | 0.2222 |
| evidence | 1.0 |

conditions 偏低是因为 E5 给 dropout 行额外加入 `IOUT = 200 mA`，而 Table9 Gold 只保留行级条件。这是真实预测差异，未通过放宽 strict 匹配掩盖。

## 3. Legacy / Table9 证据映射

方法：

1. 读取原始 PDF、旧 Docling table cache、旧 Gold draft/review 的 page/table/row/cell 元数据。
2. 用 V2 `PdfIngestService` 重建 DocumentIndex / EvidenceStore。
3. 在对应 table/row 的候选 evidence 中，用 source row text、cell text、Gold value/value_type 打分。
4. 要求 Gold value 出现在映射后 EvidenceStore 文本中。
5. 写入真实 `evidence_id`、`source_hash`、page/table/row/fragment/cell_ids。
6. 严格匹配比较 `source_hash`；table-row 缺 hash 不放行。

结果：

```text
legacy:   76/76 mapped
table9:   49/51 mapped
legacy value verified: 76/76
table9 value verified: 49/49
```

未映射 2 条：

```text
t9.p35 UVLO threshold
t9.p36 UVLO hysteresis
```

两者均为 `out_of_scope`，不是 MVP Gold。

产物：

```text
mapping/legacy_evidence_map.json
mapping/table9_evidence_map.json
mapping/mapping_summary.json
mapping/mapping_quality.json
mapping/mapping_quality.md
```

## 4. TPS7A02 标注包

```text
source worklist rows: 61
draft value rows:     75
```

参数分布：

```text
input_voltage:      10
output_voltage:     11
output_current:     11
quiescent_current:   6
dropout_voltage:    17
shutdown_current:    6
```

自动 triage：

```text
specification:      40
non_specification:  18
absolute_maximum:    3
suggested reject:   37
suggested pending:  24
requires 2nd review: 24
```

文件：

```text
annotation/tps7a02_annotation_review.csv
annotation/tps7a02_annotation_review.html
annotation/tps7a02_annotation_draft.csv
annotation/tps7a02_annotation_draft.html
annotation/tps7a02_annotation_package.json
annotation/README.md
```

保证：

- 只来自 PDF / DocumentIndex / EvidenceStore。
- 不使用 E5 Candidate 或历史预测。
- source row / draft 全部 `unreviewed`。
- review CSV 的 `gold_*` 全为空。
- draft 只写 `suggested_*`。
- 支持新增遗漏行。
- 不自动确认、不自动冻结。

## 5. 单人审核 + 自动 QC + 高风险复查

CLI：

```bash
annotation-qc
annotation-coverage-template
annotation-import
annotation-freeze
```

QC 检查：

- review status 合法。
- confirmed 行缺 reviewer / evidence / value / type / unit。
- 数值可解析性、单位可识别性。
- 条件为空。
- `requires_second_review` 行缺 second reviewer / adjudication。
- 重复 Gold 键。
- 对 `suggested_review_status=reject` 强行 confirmed 时缺说明。

导入规则：

- 只导入 `review_status=confirmed` 且 QC 无 error 的行。
- `unreviewed` / `pending` / `needs_second_review` 跳过。
- `rejected` 保留原因，不进入 Gold。
- 未提供 coverage CSV 时，有记录的 scope 只能是 `partial`。

冻结规则：

- 必须显式 `--confirm-freeze`。
- 必须 reviewer 非空。
- 所有 records 必须 `confirmed`。
- 所有 coverage 必须 `complete` / `confirmed_absent`。
- 冻结输出 SHA256 与 freeze receipt。

详细中文操作见 `G2_HUMAN_REVIEW_GUIDE.md`。

## 6. Held-out test set

已准备 3 份未参与开发的 LDO Datasheet：

| document_id | 厂商 | 型号 | 页数 | worklist rows | draft rows |
|---|---|---|---:|---:|---:|
| `test:microchip_mcp1700` | Microchip | MCP1700 | 32 | 10 | 18 |
| `test:maxlinear_spx3819` | MaxLinear | SPX3819 | 13 | 42 | 61 |
| `test:ti_tlv702` | Texas Instruments | TLV702 | 37 | 30 | 45 |

说明：

- 2 家厂商未出现在 development（Microchip / MaxLinear）。
- TI TLV702 与 TPS7A02 同厂商但不同文档/版式，用于跨文档泛化。
- PDF 只保存在外部 run 目录，不进入仓库。
- 按 document_id 隔离 development/test；构建时显式拒绝重叠。
- test Gold manifest 当前 `records=0`，18 个 coverage 全部 `unannotated`。
- 冻结前不能计算正式指标。

产物：

```text
test_set/test_set_manifest.json
test_set/gold/gold_dataset.json
test_set/gold/coverage.md
test_set/annotation/<document_id>/
```

## 7. 测试结果

```text
Full V2/P0: 344 passed
No private fixtures: 224 passed / 120 skipped
New G2 tests: 12
```

覆盖：

- scope：out-of-scope prediction 不计 FP。
- 未标注 parameter prediction 不计 FP。
- 显式 source_scope 同时过滤 Gold/Prediction。
- evidence hash mismatch 破坏 strict match。
- 重复预测计 FP（G1）。
- 重复 Gold 键 QC。
- confirmed 缺 reviewer / second review。
- unreviewed 导入不自动确认。
- 仅 confirmed 行导入 Gold。
- freeze 拒绝未显式确认 / coverage 不完整。
- test set 拒绝 development 文档重叠。
- 61 行 worklist / 75 行 draft 全 unreviewed。
- vendor 列名 `Min./Typ./Max./Units` 兼容。

## 8. 人工审核文件路径

```text
/data/data1/sys/jupyter-lab/v2-eval-runs/g2-20261205T061606Z/annotation/
/data/data1/sys/jupyter-lab/v2-eval-runs/g2-20261205T061606Z/test_set/annotation/
/data/data1/sys/jupyter-lab/v2-eval-runs/g2-20261205T061606Z/mapping/
```

具体操作见 `docs/v2/evaluation/G2_HUMAN_REVIEW_GUIDE.md`。

## 9. 待确认事项

1. TPS7A02 61 行中 37 行被自动建议 reject；需人工确认是否全部排除，尤其是 Pin Functions / Absolute Maximum / Functional Modes。
2. 24 行 `requires_second_review=TRUE` 需要二次复查人。
3. `output_voltage` 是否包含 “Output Voltage Regulation” 行，需要业务确认；当前自动建议 reject。
4. `output_current` 是否只取 rated continuous current；current limit / short circuit 当前建议 reject。
5. 3 份 test 文档的 worklist 可能遗漏人工新增行；MCP1700 的 “Input Operating Voltage”、SPX3819 的 rated output current 需要重点核对。
6. coverage 的 `complete` / `confirmed_absent` 必须人工声明；当前全部未声明。
7. 证据映射的 2 条 UVLO 未映射记录已确认 out-of-scope；如未来纳入 MVP 需重新映射。
8. E5 诊断仍不是正式成绩。

## 10. Git 状态

本轮只提交评测代码与脱敏文档；不提交 PDF、运行产物、私有数据或密钥。提交与 push 结果见最终回复。
