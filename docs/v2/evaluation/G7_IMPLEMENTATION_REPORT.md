# G7 Final Implementation Report

- 日期：2026-12-06
- 范围：G6 遗留修复、G7 Gold 统一与冻结、历史预测复评、四份文档真实六参数回归
- 状态：**G7 Gold 已冻结；四份真实六参数回归已执行；全部停在 HITL，未自动批准。**
- 约束：未新增 Datasheet、未扩大六参数范围、未重新设计 Agent；未覆盖历史 G3/G4/G5 冻结 Gold 或 E0–E6 现场；未修改 V1；未创建 Tag。

## 1. 最终结论

G7 完成：

1. MCP1700 两条 Quiescent Current 恢复 `VIN = VR + 1 V`。
2. 修复 MCP1700 Note 5 脚注证据截断，并刷新所有辅助 footnote 证据。
3. 多值单元格无法可靠配对时进入 `pending_review`；使能状态不明确时进入 `pending_review`，不再猜测或错误放行。
4. 统一 G7 dataset version，并检查全部 table/footnote 条件 Evidence ID 的真实性、完整性和适用范围。
5. 冻结 G7 Gold（4 份文档，62 条记录）。
6. 在同一冻结 Gold、同一 Evaluator 下复评历史预测，并执行 TPS7A02 / MCP1700 / SPX3819 / TLV702 真实六参数回归。
7. 完成全量测试、报告、验收 ZIP、README 更新与 Git 提交推送。

所有成绩均标记为**开发回归成绩**，不是新的独立泛化成绩。

## 2. 代码最终修复

### 2.1 MCP1700 Quiescent Current 与 Note 5

- 修复条件解析中 table `VIN = VR + 1 V` 被 row 同名条件误删的问题；两条 Quiescent Current 现在保留：
  - `VIN = VR + 1 V`
  - `IL = 0 mA`
  - `COUT`、`CIN`、`TA` / `TJ` 条件。
- 脚注提取支持多行 continuation：
  - Note 5 现在完整为
    `Dropout voltage is defined as the input to output differential at which the output voltage drops 2% below its measured value with a VR + 1V differential applied.`
  - Note 6 多行热耗散说明完整保留。
- G7 候选刷新所有 auxiliary footnote evidence；旧 G5 自定义 footnote ID 不再保留，统一使用正式 EvidenceStore ID：
  - `ev-fn-fn-p3-1`
  - `ev-fn-fn-p3-5`
  - `ev-fn-fn-p3-6`

### 2.2 保守 pending_review

- 多值 source cell 无法建立“数值位置 ↔ 条件位置”唯一配对时：
  - 新错误码 `MULTI_VALUE_BINDING_AMBIGUOUS`，severity `pending`；
  - 不进入 validated。
- 多值配对错误时：
  - `VALUE_CONDITION_MISMATCH`，severity `error`。
- 使能状态：
  - 明确 disabled 的 Quiescent → `invalid`；
  - 明确 enabled 的 Shutdown → `invalid`；
  - 状态不明确 → `pending_review`；
  - 不再使用全局 `VEN > 0.4 V` 猜测。

### 2.3 删除全局 VEN 阈值

- `VEN > 0.4 V` 全局判断已删除。
- 状态只来自文档明确证据：
  - `Enable pin high (enabled)`；
  - `Enable pin low (disabled)`；
  - `Logic high ... enable` / `Logic low ... shutdown`；
  - `VEN = VIN`、`VEN = 0` 等显式条件。
- 文档无 enable pin 时不强制要求 enabled 文本。

### 2.4 保留 G6 修复

保留章节识别、单位归一化、`Note N` / 裸上标脚注、section conditions 传递、Evaluator `confirmed_absent` 计 FP 等。

## 3. G7 Gold 冻结

| 文档 | dataset_version | document_id | Records | Freeze SHA256 |
|---|---|---|---:|---|
| TPS7A02 | `tps7a02-sixparam-gold-g7-20261206` | `doc_ed213c153f1db847` | 25 | `545bce6b57a678703a6635d01204034389a01ae8efcd561600678c9048304609` |
| MCP1700 | `mcp1700-sixparam-gold-g7-20261206` | `doc_44919ee695b5d6ef` | 10 | `2bb8b71633f5891d4585053c1364c06a0805bfb24ecbaf5b1d78eb254a67e973` |
| SPX3819 | `spx3819-sixparam-gold-g7-20261206` | `doc_43b63129331150a2` | 12 | `0566606e8e7289cfde3fe540138c18a8ab100f172da899d25e5852301eb9156e` |
| TLV702 | `tlv702-sixparam-gold-g7-20261206` | `doc_99b2370e84344870` | 15 | `b5480b61f9741842885a61ee3dfd0e574dd13b7dbbf088b48091fe9c9801fe21` |

Combined manifest SHA256：

```text
db49241e6aea77daaac20004ff765c45dcaa65729729eb4039f3d89afcaab6d5
```

冻结状态：

```text
review.status = confirmed
reviewer = g7_user_confirmation
split = development
freeze.status = frozen
total records = 62
```

历史 G3 冻结 Gold、G4 candidate、G5 frozen Gold 未修改。

### 3.1 split 与版本统一

- 四份文档的 dataset/document/record/coverage split 全部为 `development`。
- 版本号统一为 `*-sixparam-gold-g7-20261206`。
- 仅对 MCP1700 VIN/Note 5 修复、source Evidence ID、版本/split 做最终落地；未重复审核无变更记录。

### 3.2 Evidence ID QC

- 全部 table 条件绑定 section 或 table evidence。
- 全部 footnote 条件绑定真实 footnote evidence。
- G7 Gold 条件 clause：
  - total 251；
  - table 122；
  - row 105；
  - footnote 24。
- table/footnote 条件仍指向主行 evidence：0。
- 缺失或伪造 Evidence ID：0。
- 每条 footnote 的 marker/table/page 适用范围通过 QC。
- MCP Note 5/6 文本完整性通过 QC。

## 4. 历史预测复评与真实回归

### 4.1 运行设置

四份文档分别执行一次真实六参数运行，独立 run_id、state/DB/export/cache；未针对测试文档调优。

| 文档 | Status | HITL batch | Tasks | Candidates | Validated | Repair R/A | Requests | Tools | Tokens | Time |
|---|---|---:|---|---:|---:|---|---:|---:|---:|---:|
| TPS7A02 | `awaiting_review` | 14 | succeeded 6 | 25 | 25 | 2/4 | 19 | 19 | 83,722 | 11.591 s |
| MCP1700 | `awaiting_review` | 13 | succeeded 4 / awaiting 1 / failed 1 | 13 | 6 | 4/4 | 21 | 24 | 91,697 | 10.368 s |
| SPX3819 | `awaiting_review` | 11 | succeeded 2 / failed 3 / awaiting 1 | 21 | 12 | 0/0 | 26 | 33 | 123,269 | 12.421 s |
| TLV702 | `awaiting_review` | 2 | succeeded 6 | 14 | 14 | 3/7 | 18 | 19 | 66,815 | 9.580 s |

HITL 原因：

- TPS7A02：14 条 `CONDITIONS_COMPLEX_REVIEW`。
- MCP1700：13 条 `VARIANT_SCOPE_UNCONFIRMED`。
- SPX3819：11 条 `VARIANT_SCOPE_UNCONFIRMED`。
- TLV702：2 条 `CONDITIONS_COMPLEX_REVIEW`。

未提交 approve/correct/reject；四份文档均未进入 Commit/Export。

### 4.2 优化前后 Strict / Content F1

“Before” = 历史预测在同一 G7 冻结 Gold、同一 Evaluator 下复评。
“After” = G7 真实运行 Candidate 阶段。

| 文档 | Before Strict F1 | Before Content F1 | After Strict F1 | After Content F1 |
|---|---:|---:|---:|---:|
| TPS7A02 | 1.0000 | 1.0000 | 0.4400 | 1.0000 |
| MCP1700 | 0.0000 | 0.8696 | 0.0000 | 0.8695 |
| SPX3819 | 0.0000 | 0.7500 | 0.0000 | 0.7742 |
| TLV702 | 0.0000 | 0.9286 | 0.0000 | 0.9655 |
| **Micro** | **0.3846** | **0.9023** | **0.1654** | **0.9173** |

After Validated Content F1：

| 文档 | Validated Strict F1 | Validated Content F1 |
|---|---:|---:|
| TPS7A02 | 0.4400 | 1.0000 |
| MCP1700 | 0.0000 | 0.7500 |
| SPX3819 | 0.0000 | 1.0000 |
| TLV702 | 0.0000 | 0.9655 |
| **Micro** | **0.1849** | **0.9580** |

说明：

- TPS7A02 Before strict 1.0 是 E6 历史预测；After 0.44 的主要原因是 Dropout 候选新增了 Gold 未包含的条件
  `VOUT = VOUT(nom) x 95%`，content 仍为 1.0。
- MCP1700 / SPX3819 / TLV702 的 identity/value/unit/evidence 基本正确；strict 失败集中在 conditions。
- Strict 指标没有为了分数调整 Gold/Evaluator/Gate。

### 4.3 Candidate / Validated / Committed

| 文档 | Stage | Strict TP/FP/FN | P | R | F1 | Content TP/FP/FN | Content F1 | Macro F1 |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| TPS7A02 | candidate | 11/14/14 | 0.4400 | 0.4400 | 0.4400 | 25/0/0 | 1.0000 | 0.8333 |
| TPS7A02 | validated | 11/14/14 | 0.4400 | 0.4400 | 0.4400 | 25/0/0 | 1.0000 | 0.8333 |
| TPS7A02 | committed | not reached | — | — | — | — | — | — |
| MCP1700 | candidate | 0/13/10 | 0.0000 | 0.0000 | 0.0000 | 10/3/0 | 0.8695 | 0.0000 |
| MCP1700 | validated | 0/6/10 | 0.0000 | 0.0000 | 0.0000 | 6/0/4 | 0.7500 | 0.0000 |
| MCP1700 | committed | not reached | — | — | — | — | — | — |
| SPX3819 | candidate | 0/19/12 | 0.0000 | 0.0000 | 0.0000 | 12/7/0 | 0.7742 | 0.0000 |
| SPX3819 | validated | 0/12/12 | 0.0000 | 0.0000 | 0.0000 | 12/0/0 | 1.0000 | 0.0000 |
| SPX3819 | committed | not reached | — | — | — | — | — | — |
| TLV702 | candidate | 0/14/15 | 0.0000 | 0.0000 | 0.0000 | 14/0/1 | 0.9655 | 0.0000 |
| TLV702 | validated | 0/14/15 | 0.0000 | 0.0000 | 0.0000 | 14/0/1 | 0.9655 | 0.0000 |
| TLV702 | committed | not reached | — | — | — | — | — | — |

汇总：

```text
candidate:  TP/FP/FN 11/60/51, micro P/R/F1 0.1549/0.1774/0.1654, content F1 0.9173
validated:  TP/FP/FN 11/46/51, micro P/R/F1 0.1930/0.1774/0.1849, content F1 0.9580
committed:  0/4 documents reached（全部 HITL）
```

### 4.4 错误分类

Candidate missing 51：

```text
CONDITION_MISMATCH:      50
VALUE_TYPE_MISMATCH:      1
```

Validated missing 51：

```text
CONDITION_MISMATCH:      46
NO_PREDICTION_FOR_PARAMETER: 4
VALUE_TYPE_MISMATCH:      1
```

额外预测 60/46 主要为 conditions 不一致，而不是数值或单位错误。

字段准确率（Candidate）：

| 文档 | identity | value_type | value | unit | conditions | evidence |
|---|---:|---:|---:|---:|---:|---:|
| TPS7A02 | 1.000 | 1.000 | 1.000 | 1.000 | 0.440 | 1.000 |
| MCP1700 | 1.000 | 1.000 | 1.000 | 1.000 | 0.000 | 1.000 |
| SPX3819 | 1.000 | 1.000 | 1.000 | 1.000 | 0.000 | 1.000 |
| TLV702 | 1.000 | 0.929 | 1.000 | 1.000 | 0.000 | 0.714 |

### 4.5 HITL 与入库质量

- HITL：Tps 14 + MCP 13 + SPX 11 + TLV 2 = 40 条待人工复核。
- 未自动批准，未进入 Commit/Export。
- Committed 指标：0/4 文档到达。
- `error_ingestion_rate`：`not_measured`。
- 未进行人工入库正确性审计。
- 保留失败案例作为项目局限，不继续扩大开发范围。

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
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g7_gold/
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g7_regression/
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g7_eval/
/data/data1/sys/jupyter-lab/v2-live-runs/g7-final-sixparam-20261206T110249Z/
```

验收 ZIP：

```text
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g7_final_acceptance.zip
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g7_final_acceptance.zip.sha256
```

## 7. 项目局限与后续

- 四份真实运行全部停在 HITL；未产生 Committed 成绩。
- Strict F1 低的主要原因是 conditions，而不是数值/单位/身份。
- TPS7A02 Dropout 出现 Gold 未包含的额外条件，造成 strict 失败；可作为条件口径/Agent 条件生成问题保留。
- 本轮未通过放宽 Gate 或修改审核口径提高分数。
- 后续若继续，应只处理通用条件生成/变体 scope/HITL 流程，不扩大参数范围，不针对具体文档硬编码。

## 8. Git 状态

已提交并 push：

```text
commit: final G7 commit on main (see git log -1)
branch: main
```

工作区最终应保持干净；未创建 Tag；未提交私有数据；历史冻结 Gold、E0–E6 现场和 V1 未修改。
