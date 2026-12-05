# G3 Implementation Report

- 日期：2026-12-05
- 范围：TPS7A02 六参数 development Gold、正式提参链路修复、E5 离线复评、E6 真实 LLM 验收
- 约束：未操作 V1；未修改旧 Gold；未覆盖 E0–E5 现场；未运行 held-out test；未 force push；未创建 Tag。

## 1. Gold 冻结

新版本：

```text
dataset_version: tps7a02-sixparam-gold-g3-20261205
document_id:     doc_ed213c153f1db847
split:           development
records:         25
coverage rows:   126
freeze sha256:   d622e926bd83ff07f630f48dd663c37a3c9906433f4945fb4c8d9f7d8004d1a0
```

记录分布：

```text
input_voltage       2
output_voltage      2
output_current      2
quiescent_current   3
dropout_voltage    14
shutdown_current    2
```

Coverage：

```text
complete:          6
confirmed_absent: 24
out_of_scope:     96
```

审核来源：

```text
reviewer:        g3_user_confirmation
second_review:   23 条高风险记录由同一审核人复查
independent:     未虚构独立审核人
```

Gold 关键证据：

- `60 nA max` → `ev-t9-r9-f0`，条件 `IOUT = 0 mA; TJ = -40°C to +85°C`。
- `25 nA typ` → `ev-t9-r8-f0`；`46 nA max` → `ev-t9-r8-f1`。
- Dropout 14 条 Max → 物理行 `ev-t9-r18..r29` + 逻辑片段 `ev-t9-r30-f0/f1`。
- Shutdown 2 条 → `ev-t9-r14`。
- Input/Output/Output Current → Table 7 行证据，条件包含章节默认与 TJ 范围。

旧 Gold 未修改。冻结文件：

```text
/data/data1/sys/jupyter-lab/v2-eval-runs/g3-20261205T141109Z/gold_build/frozen/gold_dataset.frozen.json
```

## 2. 正式链路修复

### 2.1 DocumentIndex / EvidenceStore

新增 `backend/app/parsing/logical_rows.py`：

- 从 PDF 页面文本解析 `IGND` / `IGND/IOUT` 视觉分组。
- 只使用源表中实际存在的 MIN/TYP/MAX 值，不生成新值。
- 为跨行合并的 Ground Current 行生成逻辑 `TableRowFragment`。
- 不硬编码 TPS7A02 表号、行号、Evidence ID 或预期数量。

`build_document_index` 在计算 source hash 前调用逻辑行修复；`EvidenceStore`：

- 保留原始物理行 evidence（E0–E5 历史回放仍可解析）。
- 同时生成正式逻辑 fragment evidence。
- 新增 `footnotes_for_evidence` / `footnotes_for_row`，只按行内 marker 绑定。

正式 fragment：

```text
ev-t9-r8-f0  25 typ nA
ev-t9-r8-f1  46 max nA
ev-t9-r9-f0  60 max nA
ev-t9-r9-f1  1 typ %
ev-t9-r10-f0 0.25 typ %
ev-t9-r11-f0 0.15 typ %
```

### 2.2 Agent Tools

`read_table`：

- Ground Current 行返回逻辑 fragment，而不是污染物理行。
- `TableRowResult` 增加逐行 `footnotes`。
- 表级 footnotes 只返回本次返回行实际适用的并集。

### 2.3 Validator / Repair

- 脚注 marker 从 row text、parameter、conditions、raw fields 统一提取。
- 只有 marker 实际出现在行上的脚注才参与条件继承。
- 无关脚注不再被附加到 effective conditions。
- Repair 继续使用 `resolve_condition_context`，因此自动继承同一套过滤规则。
- Gate 未放宽。

### 2.4 Gold 导入

- 修复 `fragment_index` 从证据 ID `-fN` 推导，避免逻辑 fragment Gold 的 fragment_index 为空。
- 修复 `row_index=0` 被 QC 误判缺失的问题。
- 导入后按 coverage 将 record `coverage_status` 回填为 `complete`。

## 3. E5 历史离线评测

Gold 冻结后，对 E5 Candidate / Validated / Committed 三个阶段离线评测：

- 旧 E5 物理行证据按 table/row/value/value_type 映射到正式逻辑 fragment。
- 每个阶段映射 4 条预测。
- 其他预测保持原证据。

正式 strict：

| 阶段 | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| candidate | 18 | 6 | 7 | 0.75 | 0.72 | 0.7347 |
| validated | 18 | 6 | 7 | 0.75 | 0.72 | 0.7347 |
| committed | 18 | 6 | 7 | 0.75 | 0.72 | 0.7347 |

内容级诊断（identity + value_type + value + unit）：

```text
TP 24, FP 0, FN 1
missing: quiescent_current 60 nA max
```

说明：

- E5 已提取 25/25 中的 24 个值。
- 唯一值级漏提是修复后的 60 nA Ground Current。
- 6 条 Table 7 记录因 E5 条件只有 `over operating junction temperature range`，缺少 Gold 中的 TJ 数值范围，strict 失败。
- 这是历史条件语义差异，不是 Gold 改动。

## 4. E6 真实六参数并行验收

Run：

```text
run_id: tps7a02-sixparam-e6-par-live-20261205T141609Z
dir:    /data/data1/sys/jupyter-lab/v2-live-runs/tps7a02-sixparam-e6-par-live-20261205T141609Z
```

配置：

```text
worker: 3
local limits: 6 model requests / 10 tool calls / 2048 tokens / 2 repair rounds
budget: 30 model requests / 60 tool calls / 200,000 tokens / 1,200 s / 3 retries
```

结果：

```text
status:      succeeded
outcome:     records_found
review:      none (no HITL auto-approval)
candidates:  25
validated:   25
committed:   25
exported:    25
```

资源：

```text
model requests: 18 / 30
tool calls:     17 / 60
tokens:         65,320 / 200,000
retries:        0 / 3
elapsed:        10.236 s
```

Per-parameter：

| Parameter | Task | Candidates | Validated | Committed | Repair rounds/actions | Tool calls |
|---|---|---|---:|---:|---:|---:|
| dropout_voltage | succeeded | 14 | 14 | 14 | 0 / 0 | 2 |
| input_voltage | succeeded | 2 | 2 | 2 | 1 / 2 | 3 |
| output_current | succeeded | 2 | 2 | 2 | 1 / 2 | 3 |
| output_voltage | succeeded | 2 | 2 | 2 | 1 / 2 | 3 |
| quiescent_current | succeeded | 3 | 3 | 3 | 0 / 0 | 3 |
| shutdown_current | succeeded | 2 | 2 | 2 | 0 / 0 | 3 |

60 nA 验收：

```text
parameter: quiescent_current
value:     60
type:      max
unit:      nA
conditions: IOUT = 0 mA; TJ = -40°C to +85°C
evidence:  ev-t9-r9-f0
fragment:  0
```

该记录在 Candidate、Validated、Committed、Export 四个阶段均存在，且 source_hash 与 Gold 一致。

Gate / Commit / Export：

```text
gate eligible: 25
review:        0
rejected:      0
hard-fail:     0
committed:     25
skipped:       0
conflicts:     0
export CSV/JSON: 25 / 25
```

任务隔离：

- 6 个 worker 全部 succeeded。
- 每个参数的候选证据只引用自身预期行；未发现跨任务证据。
- 无 HITL；无自动批准。

## 5. E6 正式评测

冻结 Gold 上的正式 strict：

| 阶段 | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| candidate | 19 | 6 | 6 | 0.76 | 0.76 | 0.76 |
| validated | 19 | 6 | 6 | 0.76 | 0.76 | 0.76 |
| committed | 19 | 6 | 6 | 0.76 | 0.76 | 0.76 |

字段准确率（Validated）：

```text
identity    1.0
value_type  1.0
value       1.0
unit        1.0
conditions  0.76
evidence    1.0
```

内容级诊断：

```text
TP 25, FP 0, FN 0
```

结论：

- E6 已解决 60 nA 漏提。
- 25/25 值、类型、单位、证据全部正确。
- 6 条 Table 7 记录仍缺 TJ 数值范围条件，导致 strict FP/FN。
- 这不是值提取错误，而是 Validator/Repair 对 Recommended Operating Conditions 的 TJ 行继承仍不完整。

## 6. E5 / E6 对比

| 指标 | E5 | E6 |
|---|---:|---:|
| 值级覆盖 | 24 / 25 | 25 / 25 |
| 60 nA | 漏提 | 已提取并入库 |
| strict TP | 18 | 19 |
| strict FP | 6 | 6 |
| strict FN | 7 | 6 |
| strict F1 | 0.7347 | 0.76 |
| Validated | 24 | 25 |
| Committed | 24 | 25 |
| 条件完整 | Table 7 缺 TJ；60 nA 缺失 | Table 7 缺 TJ；60 nA 已修复 |

## 7. 剩余问题

1. **Table 7 TJ 数值范围未进入 effective conditions**
   - Validator/Repair 只继承章节默认 `over operating junction temperature range`，未把同表 TJ 行范围写入候选条件。
   - 影响 6 条 input/output/output_current 的 strict 条件匹配。
   - 值、类型、单位、证据均正确。
2. **E5 历史条件语义**
   - E5 的 Table 7 条件同样缺少 TJ 范围；60 nA 缺失。
   - 已用内容级诊断区分“值漏提”和“条件不完整”。
3. **Committed 字段诊断**
   - Committed 阶段字段诊断中的 value_type/evidence 准确率低于 Validated，原因是导出记录的字段链接视图，不影响 strict P/R/F1；后续可单独修正诊断口径。
4. **Coverage 分类**
   - Thermal Information / Switching Characteristics 等表被保守标记为 `confirmed_absent` 或 `out_of_scope`；已核验无六参数规格行，不影响本次指标。
5. **独立审核**
   - 高风险记录由同一审核人二次复查；未虚构第二位独立审核人。
6. **Held-out test**
   - 按本轮要求未运行三份 held-out test 文档。

## 8. 测试

```text
Full V2/P0:          358 passed
No private fixtures: 230 passed / 128 skipped
Original baseline:   352 passed, no regression
New G3 tests:         6
```

新增/更新测试：

- 正式 Ground Current 逻辑片段与物理行并存。
- `read_table` 返回逻辑行和逐行脚注。
- Validator 接受 60 nA 逻辑行，忽略无关脚注。
- Validator 拒绝 loaded ground current 1%。
- Gold 导入 fragment_index、row_index=0、coverage status。
- 原有 352 项回归保持通过。

## 9. 产物路径

```text
G3 run:
/data/data1/sys/jupyter-lab/v2-eval-runs/g3-20261205T141109Z/

Gold:
.../gold_build/frozen/gold_dataset.frozen.json
.../gold_build/g3_review_confirmed.csv
.../gold_build/g3_coverage.csv
.../gold_build/qc/qc_report.json

E5:
.../e5_eval/evaluation_all_stages.json
.../e5_eval/e5_summary.json

E6:
/data/data1/sys/jupyter-lab/v2-live-runs/tps7a02-sixparam-e6-par-live-20261205T141609Z/
.../final_verdict.json
.../run_result.json
.../eval_g3/evaluation_all_stages.json
.../exports/*.csv
.../exports/*.json
```
