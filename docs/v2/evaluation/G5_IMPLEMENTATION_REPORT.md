# G5 Implementation Report

- 日期：2026-12-06
- 范围：三份 held-out Datasheet Gold 收尾、冻结、跨器件泛化评测
- 状态：**Gold 已冻结；三份真实六参数实验已执行；未针对测试文档调优 Agent/Prompt/Skill/Validator/Repair/Gate。**
- 约束：未自动批准 HITL；未修改 G3/G4 历史 Gold 与 E0–E6 现场；未操作 V1；未创建 Tag。

## 1. 审核结论落地

以最终审核 CSV 为准：

| 文档 | 审核 CSV 行 | 纳入 Gold | 排除原始记录 | Gold 参数分布 |
|---|---:|---:|---:|---|
| MCP1700 | 10 | 10 | 5 | input 2、quiescent 2、output current 2、dropout 4 |
| SPX3819 | 12 | 12 | 46 | dropout 12 |
| TLV702 | 15 | 15 | 17 | input 4、output voltage 2、output current 2、quiescent 2、dropout 2、shutdown 3 |
| **合计** | **37** | **37** | **68** | |

说明：

- 最终审核结果：`confirmed=37`、`pending=0`。
- 早期中间日志曾出现 40 条候选、28 confirmed、12 pending；该中间态已被最终 CSV 取代，不再作为交付口径。
- SPX3819 的 3 条 Quiescent Current（`0.05 µA typ`、`3 µA max`、`8 µA max`）保留在 `excluded_rows.csv`，不纳入正式六参数 Gold，也未映射为 `shutdown_current`。
- 37 是最终审核 CSV 的纳入行数；Gold 记录数由实际记录生成，不写死在脚本中。
- MCP1700 输出电流的多值源行按 `VR ≥ 2.5V` / `VR < 2.5V` 拆分为 250 mA / 200 mA 两条记录。
- TLV702 shutdown current 保留原文公共条件 `IOUT = 10 mA`，未自行推导或删除。

## 2. Gold 数据质量收尾

### 2.1 MCP1700 脚注与行级条件

- 从 PDF 第 3 页真实文本提取并绑定：
  - `ev-fn-p3-note1`：Note 1 最小输入电压条件。
  - `ev-fn-p3-note5`：Note 5 Dropout 定义。
  - `ev-fn-p3-note6`：Note 6 热耗散说明，用于粗体温度规则 provenance。
- `input_voltage` 绑定 Note 1 / Note 6；`dropout_voltage` 绑定 Note 1 / Note 5 / Note 6；其余 MCP 记录绑定 Note 6。
- 保留表头公共条件原文：
  `VIN = VR + 1V; ILOAD = 100 µA; COUT = 1 µF (X7R); CIN = 1 µF (X7R); TA = +25°C`。
- 保留粗体温度规则原文：
  `Boldface type applies for junction temperatures, TJ (Note 6) of -40°C to +125°C`，不把 TJ 数值展开到每条记录。
- 补齐 Dropout 行标签中的 variant 条件：`VR > 2.5V` / `VR < 2.5V`。

### 2.2 TLV702 脚注与 shutdown 条件

- Dropout 记录绑定真实脚注 `ev-fn-fn-p5-1`：
  `VDO is measured for devices with VOUT(nom) ≥2.35 V.`
- Shutdown 记录保留 Table 8 公共条件 `IOUT = 10 mA`，并保留行级 `VEN ≤ 0.4 V`、`VIN = 2 V` / `2 V ≤ VIN ≤ 4.5 V`、`TJ = -40°C to +85°C`。
- Table 6 的 `(1)` 标记保留在原文公共条件中；该标记对应 Absolute Maximum 应力说明，不据此新增数值条件。

### 2.3 Coverage 核查

Coverage 按 `table × 六参数` 逐项审计，未批量标记：

```text
coverage scopes:        288
complete:                12
confirmed_absent:        24
out_of_scope:           252
partial:                  0
unannotated:              0
```

说明：

- `out_of_scope` 仅用于 Absolute Maximum、Thermal、Pin、Package、Ordering、Revision History、Mechanical、Package Addendum 等非电气规格表，以及 SPX3819 的 Operating Ratings 表；后者不属于本次已确认的 Electrical Characteristics Gold 范围，已在报告中明确记录。
- `confirmed_absent` 用于已逐表核查但不存在该六参数规格行的 specification 表，例如 MCP AC Characteristics、SPX Electrical Continuation、TLV Recommended Operating Conditions 中的缺失参数。
- 所有 37 条 Gold 记录所在 scope 均为 `complete`，正式指标可计算。

## 3. Gold 冻结

| sample | document_id | dataset_version | records | complete | confirmed_absent | out_of_scope | freeze SHA256 |
|---|---|---|---:|---:|---:|---:|---|
| `test:microchip_mcp1700` | `doc_44919ee695b5d6ef` | `mcp1700-sixparam-gold-g5-20261206` | 10 | 4 | 8 | 78 | `69d41952b79c5c48851d4fc766ae75de499b8e10bdc54bbd5b32cab5141c41d1` |
| `test:maxlinear_spx3819` | `doc_43b63129331150a2` | `spx3819-sixparam-gold-g5-20261206` | 12 | 1 | 11 | 48 | `1cd4f4dedcfd8ae007bcafb3268189acc24b7e1ff531d9fc5e2e96921c26f4c9` |
| `test:ti_tlv702` | `doc_99b2370e84344870` | `tlv702-sixparam-gold-g5-20261206` | 15 | 7 | 5 | 126 | `e775f344e2d2c06bcebb6902102f890a85f8460d489814b4ef7c23274fe07da7` |

Combined manifest SHA256：

```text
87df2efc3c205f0cd95d23e7537abb7c2249119e910b7736dbcf7b747ec48d26
```

### 3.1 Freeze 时间线与重冻结说明

- 初次 freeze 后，数据质量审计发现两处应补齐的 source-grounded 信息：
  MCP1700 Dropout 行标签中的 `VR > 2.5V` / `VR < 2.5V`，以及 TLV702
  Dropout 的真实脚注 evidence `ev-fn-fn-p5-1`。
- 两项均为 PDF 原文信息，不改变任何 Gold 数值、单位或参数身份；补齐后重新
  执行 QC 并重冻结，最终 freeze 为上表 SHA256。
- 三份 live run 的输入只有 PDF；Agent 不读取 Gold。运行在初次 freeze 后启动，
  未因评测结果或 Gold 修正而重跑，最终评测统一使用最终 freeze。
- 该重冻结不构成针对测试文档的 Agent/Prompt/Skill/Validator 调优。

Freeze receipt、每份 frozen dataset 与 manifest：

```text
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/gold_build/
├── g5_holdout_gold_manifest.json
├── test_microchip_mcp1700/frozen/gold_dataset.frozen.json
├── test_maxlinear_spx3819/frozen/gold_dataset.frozen.json
└── test_ti_tlv702/frozen/gold_dataset.frozen.json
```

## 4. G4 TPS7A02 状态核查

- G3 冻结 Gold 保持不变：

```text
dataset_version: tps7a02-sixparam-gold-g3-20261205
freeze sha256:   d622e926bd83ff07f630f48dd663c37a3c9906433f4945fb4c8d9f7d8004d1a0
```

- G4 candidate：25 条，6 条 Table 7 公共条件变更，`not_frozen`。
- 公共条件按原文保留，不强制展开独立 TJ 参数行；G3 冻结 Gold 未被覆盖。
- G4 candidate 仍保留 `g4_removed_conditions` provenance 和原 Table 7 公共条件；本轮未修改 G4 文件。
- G4 不是本轮 held-out 评测对象；官方开发集仍以 G3 冻结 Gold 为准。

## 5. 真实实验设置

| 项 | 值 |
|---|---|
| 模型 | `deepseek-v4-1-flash-261017` |
| Provider | `.env` 中的 OpenAI-compatible endpoint |
| 参数 | 六参数（input/output voltage、output current、quiescent、dropout、shutdown） |
| worker | 3 |
| 单请求上限 | 6 requests、10 tools、2048 tokens、2 repair rounds |
| 全局预算 | 30 requests、60 tools、200,000 tokens、1,200 s、3 retries |
| 独立现场 | 每份文档独立 run_id、state dir、checkpoint/business/budget DB、export dir |
| PDF cache | 从 G2 cache 复制的独立 cache，三份文档均 cache hit |
| 调优 | 未修改 Agent/Prompt/Skill/Validator/Repair/Gate/正式解析链路 |
| Gold 暴露 | 未向 Agent 暴露 Gold、审核答案或历史预测 |

Run IDs：

```text
MCP1700: g5-mcp1700-sixparam-live-20261206T065938Z
SPX3819: g5-spx3819-sixparam-live-20261206T070023Z
TLV702:  g5-tlv702-sixparam-live-20261206T070135Z
```

运行现场：

```text
/data/data1/sys/jupyter-lab/v2-live-runs/g5-holdout-sixparam-20261206T065935Z/
```

## 6. 运行结果

| 文档 | 状态 | HITL | 任务成功 | Candidates | Validated | Repair rounds/actions | Requests | Tools | Tokens | 耗时 |
|---|---|---|---:|---:|---:|---:|---|---:|---:|---:|---:|
| MCP1700 | `partially_succeeded` | 否 | 1/6 | 13 | 0 | 0/0 | 26 | 31 | 106,200 | 13.837 s |
| SPX3819 | `awaiting_review` | 是（1 条） | 0/6 | 20 | 0 | 0/0 | 27 | 36 | 125,824 | 15.734 s |
| TLV702 | `awaiting_review` | 是（6 条） | 2/6 | 13 | 5 | 3/0 | 19 | 20 | 62,517 | 10.072 s |

说明：

- MCP1700 的 `shutdown_current` 任务返回 `not_found`，任务状态 `succeeded`，未凭空补值。
- SPX3819 的 HITL 来自 `output_current` 从标题 `500mA Low-Noise LDO` 检出的 `500 mA`，无 table-row 证据，`VARIANT_SCOPE_UNCONFIRMED`。
- TLV702 的 HITL 来自 6 条 Table 6 input/output 候选缺少条件（`CONDITION_MISSING`），未自动批准。
- HITL 未提交任何 approve/correct/reject；因此 SPX3819/TLV702 未进入 commit/export。

## 7. 评测指标

### 7.1 聚合指标

| Stage | 到达文档 | TP | FP | FN | Micro P | Micro R | Micro F1 | Macro F1 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| candidate | 3/3 | 12 | 23 | 25 | 0.3429 | 0.3243 | 0.3333 | 0.3333 |
| validated | 3/3 | 0 | 5 | 37 | 0.0000 | 0.0000 | 0.0000 | 0.0000 |
| committed | 1/3 | 0 | 0 | 10 | — | 0.0000 | — | — |

`committed` 仅 MCP1700 到达 commit 阶段；SPX3819/TLV702 停在 HITL，未进入 commit。

内容级诊断（仅在 in-scope 预测上忽略 conditions，匹配 identity/value_type/value/unit；不作为正式成绩）：

| Stage | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| candidate | 35 | 0 | 2 | 1.0000 | 0.9459 | 0.9722 |
| validated | 5 | 0 | 32 | 1.0000 | 0.1351 | 0.2381 |
| committed | 0 | 0 | 10 | — | 0.0000 | — |

out-of-scope 预测单独统计，不计入 strict/content 指标：MCP1700 3 条、SPX3819 8 条、TLV702 0 条。

### 7.2 分文档分阶段

| 文档 | Stage | Strict TP/FP/FN | P | R | F1 | Content TP/FP/FN | Content F1 |
|---|---|---|---:|---:|---:|---:|---:|
| MCP1700 | candidate | 0/10/10 | 0.0000 | 0.0000 | 0.0000 | 10/0/0 | 1.0000 |
| MCP1700 | validated | 0/0/10 | — | 0.0000 | — | 0/0/10 | — |
| MCP1700 | committed | 0/0/10 | — | 0.0000 | — | 0/0/10 | — |
| SPX3819 | candidate | 12/0/0 | 1.0000 | 1.0000 | 1.0000 | 12/0/0 | 1.0000 |
| SPX3819 | validated | 0/0/12 | — | 0.0000 | — | 0/0/12 | — |
| SPX3819 | committed | not reached | — | — | — | — | — |
| TLV702 | candidate | 0/13/15 | 0.0000 | 0.0000 | 0.0000 | 13/0/2 | 0.9286 |
| TLV702 | validated | 0/5/15 | 0.0000 | 0.0000 | 0.0000 | 5/0/10 | 0.5000 |
| TLV702 | committed | not reached | — | — | — | — | — |

### 7.3 Candidate 阶段分参数

| 文档 | 参数 | Gold | Pred | TP | FP | FN | P | R | F1 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| MCP1700 | dropout_voltage | 4 | 4 | 0 | 4 | 4 | 0.0000 | 0.0000 | 0.0000 |
| MCP1700 | input_voltage | 2 | 2 | 0 | 2 | 2 | 0.0000 | 0.0000 | 0.0000 |
| MCP1700 | output_current | 2 | 2 | 0 | 2 | 2 | 0.0000 | 0.0000 | 0.0000 |
| MCP1700 | quiescent_current | 2 | 2 | 0 | 2 | 2 | 0.0000 | 0.0000 | 0.0000 |
| SPX3819 | dropout_voltage | 12 | 12 | 12 | 0 | 0 | 1.0000 | 1.0000 | 1.0000 |
| TLV702 | dropout_voltage | 2 | 2 | 0 | 2 | 2 | 0.0000 | 0.0000 | 0.0000 |
| TLV702 | input_voltage | 4 | 2 | 0 | 2 | 4 | 0.0000 | 0.0000 | 0.0000 |
| TLV702 | output_current | 2 | 2 | 0 | 2 | 2 | 0.0000 | 0.0000 | 0.0000 |
| TLV702 | output_voltage | 2 | 2 | 0 | 2 | 2 | 0.0000 | 0.0000 | 0.0000 |
| TLV702 | quiescent_current | 2 | 2 | 0 | 2 | 2 | 0.0000 | 0.0000 | 0.0000 |
| TLV702 | shutdown_current | 3 | 3 | 0 | 3 | 3 | 0.0000 | 0.0000 | 0.0000 |

### 7.4 Validated 阶段分参数

| 文档 | 参数 | Gold | Pred | TP | FP | FN | P | R | F1 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| MCP1700 | dropout_voltage | 4 | 0 | 0 | 0 | 4 | — | 0.0000 | 0.0000 |
| MCP1700 | input_voltage | 2 | 0 | 0 | 0 | 2 | — | 0.0000 | 0.0000 |
| MCP1700 | output_current | 2 | 0 | 0 | 0 | 2 | — | 0.0000 | 0.0000 |
| MCP1700 | quiescent_current | 2 | 0 | 0 | 0 | 2 | — | 0.0000 | 0.0000 |
| SPX3819 | dropout_voltage | 12 | 0 | 0 | 0 | 12 | — | 0.0000 | 0.0000 |
| TLV702 | dropout_voltage | 2 | 2 | 0 | 2 | 2 | 0.0000 | 0.0000 | 0.0000 |
| TLV702 | input_voltage | 4 | 0 | 0 | 0 | 4 | — | 0.0000 | 0.0000 |
| TLV702 | output_current | 2 | 0 | 0 | 0 | 2 | — | 0.0000 | 0.0000 |
| TLV702 | output_voltage | 2 | 0 | 0 | 0 | 2 | — | 0.0000 | 0.0000 |
| TLV702 | quiescent_current | 2 | 0 | 0 | 0 | 2 | — | 0.0000 | 0.0000 |
| TLV702 | shutdown_current | 3 | 3 | 0 | 3 | 3 | 0.0000 | 0.0000 | 0.0000 |

Committed 阶段仅 MCP1700 到达，且 4 个有 Gold 的参数均为 `TP=0, FP=0, FN=Gold`；SPX3819/TLV702 未到达 commit。

### 7.5 字段准确率

| 文档 | Stage | identity | value_type | value | unit | conditions | evidence |
|---|---|---:|---:|---:|---:|---:|---:|
| MCP1700 | candidate | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.0000 | 1.0000 |
| MCP1700 | validated/committed | — | — | — | — | — | — |
| SPX3819 | candidate | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| SPX3819 | validated | — | — | — | — | — | — |
| TLV702 | candidate | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.0000 | 0.8462 |
| TLV702 | validated | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.0000 | 1.0000 |

字段诊断结论：

- MCP1700 / TLV702 的 identity、value_type、value、unit 在 candidate 阶段全部正确；strict 失败主要集中在 conditions。
- SPX3819 candidate 的六个字段全部正确，12/12 严格匹配 Gold；验证阶段被 section exclusion 拦截。
- TLV702 validated 的 5 条 dropout/shutdown 记录 identity/value/unit/evidence 正确，但公共条件未继承，conditions 字段为 0。

## 8. 失败案例与根因

### 8.1 Validator / Gate 根因

| 代码 | 次数 | 文档 | 解释 |
|---|---:|---|---|
| `EXCLUDED_SOURCE_SECTION` | 13 + 19 | MCP1700 / SPX3819 | 表所在 section 标题是厂商名（如 `MCP1700` / `SPX3819`），Validator 未识别为 Electrical Characteristics，整表候选被判 invalid。 |
| `UNIT_NOT_IN_EVIDENCE` | 13 + 19 | MCP1700 / SPX3819 | 单位来自表头/合并单位列，候选 unit 与 cited row 的 unit evidence 解析不一致；Gold unit 本身正确。 |
| `CONDITION_NOT_IN_EVIDENCE` | 6 | MCP1700 | 候选引用行级条件，但表头公共条件/脚注不在 cited row 的 evidence 范围内，Validator 未把 table-default/footnote evidence 视为条件来源。 |
| `CONDITION_MISSING` | 6 | TLV702 | Table 6 Recommended Operating Conditions 的候选未带公共条件，Validator 要求条件，进入 HITL。 |
| `PARAMETER_ROW_MISMATCH` / `ROW_IDENTITY_CONDITION_MISMATCH` | 2 + 2 | TLV702 | `IGND Ground pin current` 被映射为 `quiescent_current`，Validator 认为行身份/条件不一致，判 invalid。 |
| `NO_TABLE_ROW_EVIDENCE` | 1 | SPX3819 | 从标题检出的 `500 mA` 没有 table-row evidence，触发 HITL，未自动批准。 |

### 8.2 评测匹配根因

- MCP1700 candidate：10 条 Gold 全部为 `CONDITION_MISMATCH`；Agent 未继承表头公共条件（`VIN = VR + 1V`、`ILOAD = 100 µA`、`COUT`、`CIN`、`TA = +25°C`）。
- TLV702 candidate：15 条 Gold 全部为 `CONDITION_MISMATCH`；Table 6 候选无公共条件，Table 8 dropout/shutdown 缺公共 `VEN`/`COUT`/`TJ` 等条件。
- SPX3819 candidate：12 条 dropout 严格匹配；8 条 out-of-scope 预测（input/output/quiescent/shutdown）未计入 FP。
- MCP1700 / TLV702 的数值、单位、身份和证据基本正确；问题主要在条件传播与 Validator/Gate 泛化，不是 Gold 值错误。

### 8.3 入库审计

```text
error_ingestion_rate: not_measured
audited: false
```

未进行人工入库正确性审计，因此不报告 error_ingestion_rate 数值。

## 9. 任务成功率、Repair、HITL

| 文档 | 任务成功 | Repair rounds/actions | HITL | 预算耗尽 |
|---|---:|---|---:|---:|
| MCP1700 | 1/6 | 0/0 | 否 | 否 |
| SPX3819 | 0/6 | 0/0 | 是（1 条） | 否（`output_voltage` 单任务 tool budget exhausted） |
| TLV702 | 2/6 | 3/0 | 是（6 条） | 否 |

- MCP1700 的 `shutdown_current` 为 `not_found`，不是失败；其余 5 个参数因 Validator/Gate 失败。
- TLV702 的 dropout/shutdown 通过 Validator；input/output 进入 HITL；quiescent invalid。
- 所有 HITL 均未自动 approve/correct/reject。

## 10. 产物

G5 运行根目录：

```text
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/
```

关键文件：

```text
review/formal_review_all.csv
review/excluded_rows.csv
review/coverage.csv
review/review_result.md
review/qc/qc_report.json
gold_build/g5_holdout_gold_manifest.json
gold_build/test_*/frozen/gold_dataset.frozen.json
eval/g5_eval_summary.json
eval/g5_eval_summary.md
eval/eval_inputs/*/final_verdict.json
```

Live 现场：

```text
/data/data1/sys/jupyter-lab/v2-live-runs/g5-holdout-sixparam-20261206T065935Z/
├── mcp1700/{run_result.json,final_verdict.json,exports,state/}
├── spx3819/{run_result.json,state/}
└── tlv702/{run_result.json,state/}
```

验收 ZIP 位于 G5 run root，SHA256 记录在同目录的
`g5_heldout_acceptance.zip.sha256`，避免 ZIP 自引用导致的哈希循环。

## 11. 测试

```text
Full V2/P0:           364 passed
No private fixtures:  236 passed / 128 skipped
G4 baseline:          360 passed
New G5 tests:           4
```

新增针对性测试：

```text
backend/tests/v2/test_evaluation_g5_review.py
- MCP1700 表头公共条件解析
- TLV702 表头公共条件解析
- auxiliary footnote evidence 反序列化
- review import 保留 footnote evidence / 条件 provenance
```

## 12. Git 与约束

```text
G3 冻结 Gold:        未修改
G4 candidate:        未修改
E0–E6 现场:          未修改
V1:                  未操作
Tag:                 未创建
HITL:               未自动批准
Agent/Prompt/Skill: 评测期间未修改
Validator/Repair/Gate: 评测期间未修改
```

本轮代码、测试和脱敏报告将在最终验收后提交并 push。

## 13. 结论

- 三份 held-out Gold 已完成人工确认、QC、全表 Coverage 审计并冻结，共 37 条记录，combined SHA256 `87df2efc3c205f0cd95d23e7537abb7c2249119e910b7736dbcf7b747ec48d26`。
- 三份真实六参数实验已执行并保留原始现场；未针对测试文档调优，未自动批准 HITL。
- SPX3819 的 Dropout candidate 阶段严格 12/12，说明结构化候选抽取可跨器件迁移。
- MCP1700/TLV702 的数值、单位、身份和证据基本正确，但条件继承、section 识别、unit evidence、row identity 和 HITL 策略导致 Validator/Gate 阶段大幅失败；这是当前 G4 Agent 基线的主要泛化缺口。
- 正式指标必须区分 candidate/validated/committed；当前不能把 candidate 内容级结果当作最终入库成绩。
- 后续应优先修复通用问题：Electrical Characteristics section 识别、表头公共条件/脚注 evidence 传播、单位继承、IGND/quiescent 行身份，以及 HITL 条件缺失处理；修复后必须重新跑独立 held-out，不得针对本轮测试文档硬编码。
