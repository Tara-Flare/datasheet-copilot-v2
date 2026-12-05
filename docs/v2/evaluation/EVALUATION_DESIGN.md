# LDO Automated Evaluation Design

- 日期：2026-12-05
- V2 HEAD：`78af0ed`
- 上游：`GOLD_DATASET_AUDIT.md`、`docs/v2/SCOPE.md` §8、`docs/v2/ARCHITECTURE.md` §10、`docs/v2/PRD.md` FR-14
- 状态：G1/G2/G3 已实现；G4 统一提参规范已建立，等待新版 Gold 人工确认与 held-out 审核。
- 本轮未调用真实 LLM，未修改 Agent/Validator/Gate/Gold。

## 0. G1 实施状态

G1 已实现：

```text
backend/app/evaluation/
├── schemas.py              ldo-gold/v1 / Prediction / Coverage contracts
├── normalization.py        unit + condition normalizer
├── coverage.py             document × parameter × source_scope coverage
├── gold_adapter.py         legacy 76 + TPS7A02 Table9 51 read-only adapters
├── prediction_adapter.py   E5 Candidate / Validated / Committed adapters
├── matcher.py              maximum-cardinality one-to-one matching + field views
├── metrics.py              TP/FP/FN, field accuracy, ingestion quality
├── evaluator.py            stage evaluation + leakage guard
├── report.py               JSON / Markdown / CSV reports
├── evidence_mapper.py      PDF/page/table/row/cell → EvidenceStore hash mapping
├── review.py               human review QC / import / freeze workflow
├── test_set.py             document-isolated held-out test workspace
├── cli.py                  adapt-gold / map-evidence / coverage / evaluate /
│                           annotation / review / test-set
└── annotation.py           source-only worklist + deterministic draft
```

CLI：

```bash
PYTHONPATH=backend python -m app.evaluation.cli adapt-gold ...
PYTHONPATH=backend python -m app.evaluation.cli map-evidence ...
PYTHONPATH=backend python -m app.evaluation.cli coverage ...
PYTHONPATH=backend python -m app.evaluation.cli evaluate ...
PYTHONPATH=backend python -m app.evaluation.cli annotation ...
PYTHONPATH=backend python -m app.evaluation.cli annotation-qc ...
PYTHONPATH=backend python -m app.evaluation.cli annotation-coverage-template ...
PYTHONPATH=backend python -m app.evaluation.cli annotation-import ...
PYTHONPATH=backend python -m app.evaluation.cli annotation-freeze ...
PYTHONPATH=backend python -m app.evaluation.cli test-set ...
```

当前验证结果：

```text
Full V2/P0:          360 passed
Original 317:        no regression
No private fixtures: 232 passed / 128 skipped
New G1 tests:        15
New G2 tests:        12
```

G1 输出：

```text
<V2_EVAL_RUNS>/g1-20261205T055646Z/gold/
<V2_EVAL_RUNS>/g1-20261205T055646Z/e5/
<V2_EVAL_RUNS>/g1-20261205T055646Z/annotation/
```

现状：

- 旧 4 文档 76 条 + TPS7A02 Table9 51 条只读适配为 127 条源记录。
- 43 条为 MVP-adaptable；仍未完成六参数覆盖。
- 没有 `complete` coverage scope；因此没有正式全量 P/R/F1。
- E5 评测仅作为 Prediction-only 诊断，不是 Gold 成绩。
- G2 scope 比较已修正：Prediction 必须与 Gold 同 `document × parameter × source_scope`；未标注 scope 的预测单独报告，不计 FP。
- Legacy 证据映射已完成：76/76 legacy 记录、49/51 Table9 记录映射到真实 EvidenceStore ID/hash；未映射 2 条均为 UVLO out-of-scope。
- TPS7A02 生成 61 行 source-only worklist + 75 行 value-level 预填建议；全部 `unreviewed`。
- 已建立 3 份未参与开发的 held-out 文档 annotation workspace，按文档隔离 test split。

## 0.1 G2 实施状态

G2 新增/修改：

```text
schemas.py             PredictionRecord.source_scope
prediction_adapter.py  derive table:<id> from primary evidence
metrics.py             scope gate; out_of_scope_predictions not FP
matcher.py             strict source_hash equality; no location-only relaxation
evidence_mapper.py     PDF/table/row/cell -> EvidenceStore mapping
annotation.py          61-row worklist + 75-row deterministic draft
review.py              QC / import / coverage template / freeze guards
test_set.py            document-isolated held-out test workspace
cli.py                 map-evidence / annotation-qc / import / freeze / test-set
```

Scope 规则：

- Gold 与 Prediction 必须在 `document × parameter × source_scope` 一致时比较。
- `source_scope` 从 Prediction 主证据 `table_id` 推导；Gold 使用 `table:<id>`、`legacy_gold_scope` 或 `document`。
- 未标注 scope 的预测进入 `out_of_scope_predictions`，不计 FP。
- 正式 P/R/F1 仍要求 coverage 为 `complete/confirmed_absent`；当前仍为 `null`。

证据映射：

- Legacy 76/76 映射；Table9 49/51 映射。
- 未映射 2 条是 UVLO threshold/hysteresis，`out_of_scope`，不是 MVP Gold。
- 所有 mapped 行的 Gold value 都出现在映射后 EvidenceStore 文本中。
- 映射后 `source_hash` 是 V2 EvidenceStore hash，严格匹配会比较 hash。

人工审核：

- 默认单人审核。
- 自动 QC 检查字段、重复键、数值/单位、条件、证据、scope。
- 仅高风险记录要求 second reviewer + adjudication。
- 导入只接受 `review_status=confirmed` 且 QC 通过的行。
- 冻结必须显式 `--confirm-freeze`，且全部记录 confirmed、coverage 全部 evaluable。

## 0.2 G3 实施状态

- TPS7A02 六参数 development Gold 已冻结：25 条记录、126 个 coverage scope、SHA256 已记录。
- 60 nA quiescent current 绑定正式逻辑 fragment `ev-t9-r9-f0`。
- Ground Current 逻辑行修复已下沉到 DocumentIndex/EvidenceStore；原始物理行保留用于 E0–E5 回放。
- Agent Tools 的 `read_table` 返回逻辑行和逐行适用脚注；Validator/Repair 只使用行内 marker 实际适用的脚注。
- E5 重新按冻结 Gold 评测：strict 18/25；内容级 24/25，唯一值漏提是 60 nA。
- E6 真实六参数并行验收：25/25 validated/committed/exported；60 nA 已提取并入库；strict 19/25，剩余 6 条 Table 7 记录缺少 TJ 数值范围条件。
- 详细报告：`G3_IMPLEMENTATION_REPORT.md`；现场见 `LIVE_LLM_EVALUATION.md`。

## 0.3 G4 统一提参规范

统一规范：`EXTRACTION_SPEC.md`。

关键口径：

- 项目定位是 Datasheet 结构化提参 Agent，不是硬件知识推理系统。
- 记录必须包含身份、数值、单位、Min/Typ/Max、行级条件、表头公共条件、适用脚注、型号范围和证据。
- 公共条件按原文保留；**不强制把公共条件中的引用展开为其他独立参数行的具体数值**。
- 脚注只按行内 marker 绑定。
- Evaluator strict 条件匹配比较记录中保存的条件，不要求 Evaluator 自行展开引用。
- 不降低 strict 标准，不针对 TPS7A02 硬编码，不以提高 F1 为修改目标。

G3 的 Table 7 六条差异在新规范下属于 Gold 条件口径问题：旧 G3 Gold 把同表 TJ 行数值复制进 input/output/output_current 条件；新版候选应保留表头公共条件本身，不强制展开 TJ 数值。旧 G3 冻结 Gold 不覆盖。

---

## 1. 目标与原则

### 1.1 目标

建立一个**独立于 Validator**的真实提参质量评测体系：

```text
Gold Dataset（人工确认）
  -> GoldAdapter（版本化适配）
  -> Evaluator（独立匹配/指标）
  -> Coverage / Metrics / Error Report
```

评测对象是最终 Candidate / 已入库记录，不是 Validator 结果本身。

### 1.2 强制原则

1. **Gold 是唯一质量真值**。
   - 历史 Candidate、Validator 通过结果、V2 E0–E5 输出、`tps7a02-e2e-compact.json` 都不是 Gold。
2. **Validator 不参与评分决策**。
   - Evaluator 可以读取记录内容、证据和入库状态，但不能因为“Validator validated”就判为正确。
3. **未标注不等于错误**。
   - 未完整标注的参数族/文档/条件范围输出 `not_evaluable`。
   - 不把未标注的真实预测直接计 FP，不把缺失 Gold 表示为 0。
4. **匹配键不得使用被评估字段**。
   - 数值、单位、条件、证据各自使用不包含自身的匹配键；否则会循环证明。
5. **测试集独立**。
   - 测试文档不得参与 Prompt、规则、Skill、Repair 策略或历史 Candidate 调参。
6. **Gold 只读、版本化、可冻结**。
   - 任何修改生成新 dataset_version，不覆盖已冻结版本。
7. **指标必须可复现**。
   - 报告 dataset_version、adapter_version、evaluator_version、split、Gold hash、模型/Prompt/Skill 版本。

## 2. 复用与边界

### 2.1 可复用

- 旧 76 条人工 Gold（只读，作为 legacy development）。
- TPS7A02 Table 9 人工 Gold（只读，作为 TPS7A02 development regression）。
- 旧冻结规则：confirmed-only、单数值、reviewer、PDF hash、split_resolved、layout_confirmed。
- 旧确定性 Gold 草稿/人工核验包/条件补充流程。
- 旧指标思想：TP/FP/FN、strict/key、字段准确率、duplicate/missing、证据检查。
- V2 SCOPE §8 的 `not_evaluable`、coverage、开发/测试 split 原则。
- V2 ARCHITECTURE §10 的 `GoldAdapter`、质量/运行指标分离、证据定位设计。

### 2.2 不复用

- `ab_scoring.py` 的硬编码 `t9.p*`、TPS7A02 Table9 分组、V1 production family。
- 旧 Gold 的原始 identity 直接当 V2 canonical identity。
- 旧 `condition_source=row` 作为完整条件模型。
- 历史 Candidate / Validator 结果 / B3.9 预测 / E0–E5 输出作为 Gold。
- 用测试集结果反向调 Prompt/规则/Repair。

## 3. 统一 Gold Schema

### 3.1 数据集 Manifest

```json
{
  "schema_version": "ldo-gold/v1",
  "dataset_version": "ldo-gold-2026.12.0",
  "adapter_version": "eval-adapter/ldo-v1",
  "created_at": "2026-12-05T00:00:00Z",
  "source": {
    "legacy_gold_sha256": "<sha256>",
    "tps7a02_table9_gold_sha256": "<sha256>",
    "annotation_spec_version": "ldo-annotation/v1"
  },
  "splits": {
    "development": ["<document_id>"],
    "test": ["<document_id>"]
  },
  "coverage": {
    "parameters": {"input_voltage": "not_evaluable", "output_voltage": "not_evaluable"},
    "by_split": {"development": {}, "test": {}}
  },
  "freeze": {
    "status": "frozen",
    "sha256": "<dataset_sha256>",
    "frozen_by": "<reviewer>",
    "frozen_at": "<timestamp>"
  }
}
```

### 3.2 Document / Sample

| 字段 | 类型 | 说明 |
|---|---|---|
| `document_id` | string | 稳定文档 ID |
| `sample_id` | string | 数据集内样本 ID |
| `vendor` | string | 厂商 |
| `part_number` / `model` | string | 料号/型号 |
| `document_version` | string | Datasheet revision |
| `pdf_sha256` | string | PDF 内容哈希 |
| `page_count` | int | 页数 |
| `split` | enum | `development` / `test` |
| `source_scope` | object | 允许的来源章节/表范围 |
| `coverage_status` | enum | `evaluable` / `partial` / `not_evaluable` |

### 3.3 Gold Record

| 字段 | 类型 | 说明 |
|---|---|---|
| `gold_id` | string | 稳定 Gold ID |
| `document_id` | string | 所属文档 |
| `parameter_identity` | string | V2 canonical identity |
| `identity_version` | string | 适配/身份规则版本 |
| `raw_parameter_name` | string | 原文参数名 |
| `raw_parameter_symbol` | string | 原文符号 |
| `part_number` | string | 料号 |
| `variant_scope` | string | 适用变体/型号范围，默认 `*` |
| `value_type` | enum | `min` / `typ` / `max` |
| `value` | object | 见 3.3.1 |
| `unit` | object | 见 3.3.2 |
| `conditions` | array | 见 3.4 |
| `evidence` | object | 见 3.5 |
| `review` | object | 见 3.6 |
| `coverage_status` | enum | `evaluable` / `partial` / `not_evaluable` |
| `split` | enum | `development` / `test` |
| `provenance` | object | legacy_gold_id / adapter_version / source_gold_file |
| `notes` | string | 标注说明、排除原因、争议记录 |

#### 3.3.1 Value

```json
{
  "raw": "<source text>",
  "numeric": "<decimal string>",
  "tolerance": null,
  "tolerance_unit": null
}
```

- `numeric` 使用十进制字符串，避免浮点误差。
- 公式、区间、非数值记录必须显式标记 `value.kind=non_numeric` 并设置 coverage 状态，不能硬转数字。

#### 3.3.2 Unit

```json
{
  "raw": "µA",
  "canonical": "uA",
  "dimension": "current"
}
```

必须同时保留 raw unit 和 canonical unit。`µ/μ/u`、`µVRMS/µVrms` 等统一规则版本化。

### 3.4 ConditionClause

```json
{
  "clause_id": "cond-1",
  "raw_text": "IOUT = 200 mA",
  "normalized_text": "iout=200ma",
  "variable": "IOUT",
  "operator": "=",
  "value": "200",
  "value2": null,
  "unit": "mA",
  "scope": "row",
  "source_evidence_id": "<evidence_id>",
  "source_level": "row",
  "required": true
}
```

`scope` / `source_level` 枚举：

```text
row | table | section | footnote
```

要求：

- 每个条件 clause 有来源 evidence ID。
- 行条件优先；表/章节默认条件在无行条件时继承；脚注条件只在脚注被引用时加入。
- 条件适用范围必须与 primary table/row 的 section 一致。
- 条件冲突不得自动合并；标记 `condition_conflicts`。
- 不能仅凭“没有 shutdown 标记”推导 enabled；enabled 需要正向证据或明确的表头默认条件。

### 3.5 Evidence

```json
{
  "primary": {
    "kind": "table_row",
    "evidence_id": "<id>",
    "page": 6,
    "table_id": 9,
    "row_index": 18,
    "fragment_index": null,
    "cell_ids": [],
    "bbox": null,
    "text": "<source text>",
    "source_hash": "<sha256>"
  },
  "auxiliary": [
    {
      "kind": "footnote",
      "evidence_id": "<id>",
      "page": 7,
      "text": "<footnote text>",
      "source_hash": "<sha256>"
    }
  ],
  "section_id": "sec-p6-1"
}
```

证据匹配规则（G2 起严格执行）：

1. `evidence_id` 一致时，仍必须 `table_id + row_index + fragment_index` 一致；
2. 双方都有 `source_hash` 时，必须 hash 完全一致；hash 不同直接失败；
3. ID 不同时，只有 `table_id + row_index + fragment_index + source_hash` 全部一致才允许匹配；
4. table-row evidence 缺少 hash 时不得降级为“位置相同即匹配”；
5. text evidence 使用 `source_hash` / 原文 span；
6. 无法确认 → `evidence_unverified`，不得静默放宽。

Legacy/Table9 不再使用 adapter-level 合成 hash。G2 的 `evidence_mapper` 从原始 PDF、Docling table cache、页码、表号、逻辑行、cell_id 和单元格文本重建 V2 EvidenceStore 位置，并写入真实 EvidenceStore `source_hash`。未映射记录保持 synthetic/legacy evidence，严格匹配会自然失败并进入 FN/错误报告，而不是被位置匹配放行。

### 3.6 Review / Coverage

```json
{
  "status": "confirmed",
  "reviewer": "<id>",
  "reviewed_at": "<timestamp>",
  "second_reviewer": "<id|null>",
  "adjudication": "<id|null>",
  "notes": "<notes>",
  "rejected_reason": null
}
```

`status`：

```text
confirmed | pending | rejected | coverage_gap
```

规则：

- 只有 `confirmed` 进入正式质量指标分母。
- `pending` / `rejected` / `coverage_gap` 不进入指标；`rejected` 保留原因。
- 默认单人审核；自动 QC 检查字段完整性、重复键、单位/数值可解析性和高风险标记。
- `requires_second_review=TRUE` 的高风险记录才要求 `second_reviewer + adjudication`；不做全员强制双人。
- 未覆盖的参数族/文档/条件范围明确写 `not_evaluable`。

## 4. GoldAdapter 设计

### 4.1 接口

```text
GoldAdapter:
  load(dataset_version)
  adapt_legacy(record)
  coverage(document_id, parameter_family, split)
  match(prediction, split)
  report(scope)
```

### 4.2 身份适配

版本：`eval-adapter/ldo-v1`

| legacy identity | V2 canonical | 条件 |
|---|---|---|
| `dropout` | `dropout_voltage` | 数值/单位/条件满足 |
| `ground_current` | `quiescent_current` | 仅 IOUT/ILOAD=0 且 enabled；带载/dropout 排除 |
| `shutdown_current` | `shutdown_current` | 保留原名称；严格 shutdown 与 standby 分组 |
| `standby_current` | `shutdown_current` 子模式或独立 | 需业务确认；无条件下不合并 |
| `accuracy` | 不映射 | 不能当 output_voltage |
| `internal_current_limit` / `programmable_current_limit` / `short_circuit_current` | 不映射 | 不能当 output_current |
| 其他 | 不进入 MVP | 保留原始记录，不删除 |

### 4.3 单位归一化

必须版本化：

- `V / mV / uV` → voltage base
- `A / mA / uA / nA` → current base
- `µ` / `μ` / `u`
- `µVRMS` / `µVrms` / `uVrms`
- `%/V`、`%/A`、`dB`、`mA·kΩ` 等复合单位按维度/语义单独处理
- 保留 raw unit，不能只存 normalized

### 4.4 条件归一化

- 结构化 clause，不使用原始字符串子串作为唯一判断。
- 变量别名：`VIN/INPUT`, `VOUT/OUTPUT`, `IOUT/ILOAD`, `TJ/TA/TEMP`, `VEN/EN`, `SHDN`。
- 运算符：`=`, `<`, `<=`, `>`, `>=`, range。
- 数值比较使用 Decimal；默认严格相等；允许显式 tolerance。
- 范围条件必须保持上下界与单位。
- 脚注 prose 只提取可识别 clause，不整句复制。
- 条件来源必须保留 `row/table/section/footnote` 与 evidence ID。
- 表头公共条件按原文保留；不强制展开其引用的其他参数行数值。
- 冲突条件标记 `condition_conflicts`，不自动合并。

## 5. Evaluator 设计

### 5.1 输入

- 统一 Gold Dataset（冻结版本）
- 运行结果（Candidate / Verdict / Commit / Export）
- 运行记录（task/status/repair/budget/timing）
- 模型、Prompt、Skill、Evaluator、Adapter 版本

### 5.2 处理流程

```text
load frozen Gold
  -> check coverage(split, parameter, document)
  -> normalize predictions
  -> candidate linking
  -> field match
  -> record metrics
  -> coverage/error/cost report
```

### 5.3 Candidate Linking

必须避免“用被评估字段决定候选是否进入分母”。

采用多视图链接：

| 视图 | 匹配键 | 排除字段 | 用途 |
|---|---|---|---|
| value/unit view | doc + canonical identity + value_type + evidence scope（缺失时 condition fallback） | value, unit | 数值/单位准确率 |
| condition view | doc + canonical identity + value_type + value + evidence scope | conditions | 条件准确率 |
| evidence view | doc + canonical identity + value_type + value + condition | evidence | 证据定位准确率 |
| strict view | 全字段一致 + 唯一匹配 | 无 | 严格 P/R/F1 |

规则：

- 先做 scope gate：Prediction 必须与 Gold 在相同 `document × parameter × source_scope` 下才进入匹配。
- `source_scope` 从 Prediction 主证据的 `table_id` 推导为 `table:<id>`；Gold 使用 adapter 声明的 `table:<id>` / `legacy_gold_scope` / `document`。
- 未标注 scope 的预测写入 `out_of_scope_predictions`，不计 FP；正式/诊断 P/R/F1 的分母只包含 in-scope 预测。
- 一个预测只能匹配一个 Gold 记录；一个 Gold 记录只能被一个预测匹配。
- 多候选/多 Gold 候选链接不唯一时标记 `ambiguous`，从对应指标分母排除并单独报告。
- 重复预测使用 duplicate detection，不通过“选最好一条”静默掩盖。
- 空结果/未搜索/未找到与“错误值”分开分类。

### 5.4 字段匹配

- `identity`：canonical identity + adapter version。
- `value_type`：min/typ/max。
- `value`：Decimal 精确匹配；非数值记录单独处理。
- `unit`：canonical unit 匹配；同时报告 raw unit 保留率。
- `conditions`：
  - clause-level normalized match；
  - required clause 完整性；
  - 不要求模型逐字复制表级/脚注 prose，但要求 effective condition 完整且 evidence-backed；
  - 额外无证据条件 → `condition_unsupported`。
- `evidence`：
  - primary table/page/row/fragment/cell/source_hash；
  - footnote 绑定；
  - section/table provenance；
  - 文本证据用 source_hash/span；
  - 不可验证 → `evidence_unverified`。

### 5.5 指标

#### 5.5.1 记录级

```text
official strict Precision = TP_strict / (TP_strict + FP)
official strict Recall    = TP_strict / (TP_strict + FN)
official strict F1        = 2TP / (2TP + FP + FN)
```

- `TP_strict`：identity、value_type、value、unit、conditions、evidence 全部匹配。
- `FP`：in-scope 预测未匹配到 Gold 或字段错误。
- `FN`：Gold in-scope 未被严格匹配。
- 同时报告 `matched-key`（身份+值类型+数值）与 `strict` 两层。

#### 5.5.2 字段准确率

在候选链接成功的记录上报告：

- identity accuracy
- value_type accuracy
- value accuracy
- unit accuracy
- conditions exact / clause precision / clause recall / clause F1
- evidence accuracy
- footnote binding accuracy
- condition provenance accuracy (`row/table/section/footnote`)

匹配键不包含被评估字段。

#### 5.5.3 错误分类

| 类别 | 说明 |
|---|---|
| `missing` | Gold 有，预测无 |
| `extra` | 预测有，Gold 无 |
| `duplicate` | 同一 Gold 被多个预测重复命中 |
| `wrong_value` | 数值错误 |
| `wrong_unit` | 单位错误 |
| `wrong_value_type` | min/typ/max 错误 |
| `wrong_condition` | 条件缺失/错误/冲突 |
| `unsupported_condition` | 条件无证据支持 |
| `wrong_evidence` | 证据不匹配/不可回查 |
| `wrong_identity` | 参数身份错误 |
| `ambiguous` | 候选链接不唯一 |
| `not_evaluable` | Gold 覆盖不足 |

#### 5.5.4 口径

至少输出：

1. `official`：所有 in-scope 预测参与；invalid 也算 FP。
2. `validated_only`：只统计最终 validated 的预测（生产自动接受视角）。
3. `pending_inclusive`：pending_review 中内容匹配的候选也计入 TP（诊断上限，不作为自动接受）。
4. `strict`：条件与证据严格一致。
5. `micro` 与 `macro`（按参数/厂商/文档）。
6. 每个参数/厂商/文档的覆盖与 `not_evaluable`。

#### 5.5.5 入库质量

独立于 Validator：

- 已入库记录 strict correctness；
- 错误入库率：

```text
error_ingestion_rate =
  审计确认错误的已入库记录数 / 已审计的已入库记录数
```

没有审计时报告 `not_measured`，不能写 0。

- 缺失条件入库数；
- 缺失/不可验证证据入库数；
- 重复业务键入库数；
- 部分入库/拒绝/复核比例。

#### 5.5.6 运行指标

与 Gold 独立：

- Agent 任务完成率；
- 文档完成率；
- Repair 成功率；
- HITL 比例；
- 工作流成功率；
- token / 耗时 / 成本 / 模型调用数 / 工具调用数。

### 5.6 报告 Schema

```json
{
  "dataset_version": "<version>",
  "adapter_version": "<version>",
  "evaluator_version": "<version>",
  "split": "test",
  "scope": {"documents": [], "parameters": []},
  "coverage": {"evaluable": {}, "not_evaluable": {}},
  "metrics": {
    "official": {"tp": 0, "fp": 0, "fn": 0, "precision": null, "recall": null, "f1": null},
    "strict": {},
    "validated_only": {},
    "pending_inclusive": {}
  },
  "field_accuracy": {},
  "errors": {"missing": [], "extra": [], "duplicate": [], "by_code": {}},
  "ingestion_quality": {},
  "runtime_metrics": {},
  "limitations": []
}
```

## 6. 开发集与独立测试集

### 6.1 划分原则

- 只维护一个逻辑 Gold Dataset，用 `split` 视图区分 development/test。
- 按 **文档** 划分，不按记录随机划分；同一 PDF 不得跨 split。
- 测试集至少包含开发集未使用的厂商/型号；建议 vendor holdout。
- 测试集冻结后不得用于 Prompt、规则、Skill、Repair 或阈值调参。
- 旧 4 文档全部进入 development；它们已被历史评测/规则开发使用，不能作为独立 test。

### 6.2 当前可用 split

| split | 文档 | 参数覆盖 | 用途 |
|---|---|---|---|
| development | ADI LT3045、Diodes AP2112、onsemi NCP170、Renesas ISL80510 | dropout/quiescent/shutdown 局部 | 开发回归 |
| development | TPS7A02 Table 9 Gold（独立） | dropout/quiescent/shutdown 局部 | TPS7A02 dev regression |
| test | Microchip MCP1700、MaxLinear SPX3819、TI TLV702 | annotation-only，尚未人工标注 | 独立最终评估候选 |

G2 已为 3 份 test 文档生成 source-only annotation workspace，并按 document_id 与 development 隔离。当前仍**没有**可用的六参数独立 test Gold；必须完成人工审核、coverage 声明和冻结后才能声明测试集。

G2 test 文档选择：

- Microchip MCP1700：新厂商，传统表格式 datasheet。
- MaxLinear SPX3819：新厂商，不同章节/表格组织。
- TI TLV702：与 TPS7A02 同厂商但不同文档/版式，用于同厂商跨文档泛化检查。

三份文档均未参与 G1/G2 开发、Prompt、规则、Skill 或阈值调参；PDF 只保存在外部 run 目录，不进入仓库。

### 6.3 测试集建议规模

最小可用：

- 6 份 LDO Datasheet
- ≥3 家厂商，其中 ≥2 家未出现在 development
- 六个参数每个 ≥12 条 Gold records，且至少分布在 3 份文档
- 至少覆盖：多条件、min/typ/max、脚注条件、表头默认条件、变体/多料号、Absolute Maximum 排除、ground current 带载/无负载、standby/shutdown 区分

目标规模：

- 8–12 份文档
- 4–5 家厂商
- 每个参数 ≥20 条 Gold records
- 每个参数 ≥5 份文档
- 单人人工审核 + 自动 QC + 高风险记录二次复查

### 6.4 防泄漏控制

- Gold 文件不进入 Agent 工作区/Prompt/Tool 可访问目录。
- 测试集标签只在 Evaluator 离线进程加载。
- Prompt/Skill 示例必须完全虚构，不含真实 Gold 值、表号、行号、Evidence ID。
- 不允许把历史 Candidate、Validator 结果、E0–E5 输出作为 Prompt few-shot 或测试输入。
- 测试运行不得使用 candidate 缓存或历史运行结果作为模型输入。
- 每次测试记录 dataset_version、adapter_version、evaluator_version、model/prompt/skill 版本。
- 测试集只运行一次对应版本；失败后不得用测试结果反向调参再重跑同一 test 并声称独立。
- 代码仓库不提交测试 Gold/PDF；通过外部 fixture/manifest 引用。
- Gold 文件的哈希、reviewer、freeze receipt 进入审计。

## 7. 多器件、多厂商评测计划

### Wave 0：Legacy 适配

- 适配 76 条旧 Gold 中 24 条 MVP 记录。
- 标记 input/output voltage、output current 为 `not_evaluable`。
- 输出 coverage 报告和 source_gold_id 映射。

### Wave 1：TPS7A02 六参数 dev Gold

- 基于 PDF 人工补齐六参数 Gold，不从 E5 Candidate 复制。
- Table 9 Gold 作为 dropout/quiescent/shutdown 交叉检查。
- 用于 V2 当前 Skill/Prompt 的开发回归。

### Wave 2：旧 4 文档六参数补标

- ADI / AP2112 / NCP170 / ISL80510 补齐 input/output voltage、output current。
- 修正 quiescent/shutdown 条件 provenance 和 standby 分组。
- 全部进入 development。

### Wave 3：独立 test 数据采集

- 新增 6–8 份 LDO Datasheet，覆盖 3–5 家厂商。
- 优先包含困难结构：合并单元格、多值、多料号、脚注条件、ground current 条件、Absolute Maximum 干扰。
- 至少 2 家厂商未出现在 development。

### Wave 4：单人审核/自动 QC/高风险复查/冻结

- 一名人工 reviewer 对照 PDF 逐条审核。
- 自动 QC 检查字段完整性、重复键、数值/单位、条件、证据和 scope。
- 仅高风险记录（多值单元格、缺单位/条件、脚注依赖、standby/UVLO/带载 ground current 等）进入二次复查。
- 逐条检查 identity、value/type、unit、conditions、evidence、coverage。
- 冻结 dataset_version 与 SHA；冻结必须显式确认。

### Wave 5：正式独立评估

- 固定模型、Prompt、Skill、Evaluator。
- 冻结 test 后只运行一次。
- 输出 official/strict/validated-only/pending-inclusive、coverage、错误分类、成本。
- 不拿 test 指标反向调参。

## 8. 数据清洗、补标、审核、冻结流程

### 8.1 草稿

- 从 PDF 确定性解析生成草稿。
- 不使用 LLM 预测、历史 Candidate 或 Validator 结果。
- 草稿状态一律 `unreviewed`。
- 保留 raw table/page/row/cell/bbox 与 source hash。

### 8.2 标注

- 按 SCOPE 六参数语义。
- 每个数值/条件组合独立记录。
- 多值单元格人工拆分。
- 单位 raw + canonical。
- 条件 clause + scope + evidence。
- 不确定 → `pending` / `coverage_gap`，不强行确认。

### 8.3 审核

统一流程（development 与 test 相同）：

1. 单人审核：对照 PDF 填写 `gold_*`、`review_status`、`reviewer`。
2. 自动 QC：`annotation-qc` 检查必填字段、重复键、数值/单位、条件、证据和 scope。
3. 高风险复查：`requires_second_review=TRUE` 的记录必须填写 `second_reviewer` 和 `adjudication`。
4. 导入：`annotation-import` 只导入 `review_status=confirmed` 且通过 QC 的行；未审核/待复查行不会进入 Gold。
5. 冻结：`annotation-freeze --confirm-freeze` 仅在全部记录 confirmed 且 coverage 全部 evaluable 时允许；冻结后只读。

### 8.4 冻结

- 生成 manifest、coverage、SHA256、review receipt。
- confirmed-only；rejected 保留原因。
- `dataset_version`、`adapter_version`、`schema_version` 写入。
- 任何修改新版本，不覆盖。
- 冻结后运行 coverage gate；不完整范围 `not_evaluable`。

## 9. 后续实施任务与验收标准

| ID | 任务 | 优先级 | 依赖 | 验收标准 |
|---|---|---|---|---|
| T01 | `ldo-gold/v1` schema + validator | P0 | 本文档 | 每个记录字段完整；schema round-trip；版本字段齐全 |
| T02 | `GoldAdapter` legacy→V2 | P0 | T01 | 24 条 MVP 适配；原始 identity 保留；无覆盖冻结 Gold |
| T03 | Coverage CLI | P0 | T01/T02 | 按参数/文档/split 输出 `evaluable/not_evaluable`；不把缺失 Gold 当 0 |
| T04 | Unit/Condition normalizer | P0 | T01 | 单位/条件归一化版本化；条件 clause/scope/evidence 可追溯；无子串误匹配 |
| T05 | Candidate linker + metrics | P0 | T03/T04 | 多视图链接；TP/FP/FN、strict/key、字段准确率、duplicate/missing/extra 可复现 |
| T06 | Evaluator CLI/Report | P0 | T05 | official/strict/validated-only/pending-inclusive、coverage、错误分类、成本/耗时 |
| T07 | Dev/test split + leakage tests | P0 | T03 | 文档级 split；no same PDF；Gold 不被 Agent 读取；测试集冻结 |
| T08 | TPS7A02 six-param dev Gold | P1 | T01 | 人工六参数；不从 E5 Candidate 复制；与 Table9 Gold 一致 |
| T09 | Legacy 4 docs six-param supplement | P1 | T01/T02 | input/output voltage、output current 补齐；quiescent/shutdown 条件修正 |
| T10 | Independent test set 6–8 docs | P1 | T01/T07 | ≥3 厂商、≥2 unseen、每参数覆盖门槛；单人审核 + QC + 高风险复查；冻结哈希 |
| T11 | Ingestion quality metrics | P1 | T05/T06 | 错误入库率、缺条件/证据入库、重复键；审计覆盖注明 |
| T12 | CI regression integration | P2 | T06/T07 | dev regression 可重复；test 不进普通 CI；报告版本可追踪 |

### 里程碑验收

**M1 – Legacy 可评估**

- 24 条 legacy MVP 适配完成。
- 3 个参数局部 P/R/F1 可计算。
- 3 个参数明确 `not_evaluable`。

**M2 – TPS7A02 六参数 dev**

- 六参数人工 Gold 完整。
- Dropout 条件/证据完整。
- dev regression 与 E5 解耦，不把 E5 Candidate 当 Gold。

**M3 – 独立 test frozen**

- 6–8 文档、≥3 厂商、≥2 unseen。
- 每参数达到覆盖门槛。
- 单人审核 + 自动 QC + 高风险复查、dataset SHA、coverage report。

**M4 – 正式评测**

- 固定模型/Prompt/Skill/Evaluator。
- 输出 official/strict/validated-only/pending-inclusive 与 coverage。
- 无 Gold/Validator/Candidate 泄漏。
- 结论只覆盖 test 可评估范围。

## 10. 剩余风险

1. 旧 Gold 仅 3/6 参数；无法立即做六参数完整评估。
2. 旧 Gold 条件 provenance 以 row 为主；表级/脚注条件需重新结构化。
3. 旧 Gold 没有自动 QC/高风险复查记录；独立 test 需要按新的单人审核 + QC 流程重新建立。
4. TPS7A02 Table 9 Gold 是 table-scoped，不是全文档六参数 Gold。
5. 单位/条件语义存在工程复合单位与不等号/范围歧义，需要版本化 normalizer。
6. 独立 test 数据量、厂商覆盖和标注成本是本阶段最大不确定性。
7. 测试集泄漏风险高；必须从目录、Prompt、Tool、缓存、日志多层面隔离。
8. 历史 Candidate 与 Validator 结果不能作为 Gold；任何“回放即正确”的做法都必须禁止。
