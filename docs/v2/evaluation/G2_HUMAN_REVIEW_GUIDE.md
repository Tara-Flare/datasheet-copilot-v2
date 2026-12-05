# G2 人工审核、导入、质量检查与冻结操作说明

- 版本：G2 / 2026-12-05
- 适用：TPS7A02 61 行工作包 + 3 份 held-out test 文档
- 原则：**人工确认才进入 Gold；建议值不是 Gold；不得自动批准、不得自动冻结。**

> **G4 统一规范：** 参数、条件、脚注、型号和证据口径以 `EXTRACTION_SPEC.md` 为准。表头公共条件按原文记录；不强制把公共条件中的引用展开成其他独立参数行的具体数值。脚注只按行内 marker 绑定。

## 1. 文件在哪里

G2 产物在仓库外的运行目录：

```text
/data/data1/sys/jupyter-lab/v2-eval-runs/g2-20261205T061606Z/
├── sources/                          # 3 份公开 PDF，不提交仓库
├── annotation/                       # TPS7A02 审核包
│   ├── tps7a02_annotation_review.csv
│   ├── tps7a02_annotation_review.html
│   ├── tps7a02_annotation_draft.csv
│   ├── tps7a02_annotation_draft.html
│   └── tps7a02_annotation_package.json
├── test_set/
│   ├── annotation/<document_id>/     # 3 份 test 文档审核包
│   ├── test_set_manifest.json
│   └── gold/gold_dataset.json        # annotation-only，无 Gold records
├── mapping/                           # legacy/Table9 证据映射
└── ...                                # QC/import/freeze 输出
```

TPS7A02 审核包共 61 行 source worklist。G2 final 预填建议为 68 行 value-level draft，其中 25 行是建议六参数规格记录；另有 `tps7a02_proposed_spec_records.csv` 聚焦审核表。所有 source row 和 draft 都是 `unreviewed`。

## 2. 审核前先看哪些列

### 2.1 `*_annotation_review.csv`

| 列 | 说明 |
|---|---|
| `annotation_id` | 工作包行 ID；不要修改 |
| `parameter_identity` | 六参数之一 |
| `page / table_id / row_index / fragment_index` | 来源定位 |
| `raw_row_text` | EvidenceStore 原始行文本 |
| `raw_unit / raw_conditions` | 原始单位/条件 |
| `primary_evidence_id` | V2 EvidenceStore ID |
| `primary_source_hash` | 证据内容 hash |
| `scope_class` | `specification` / `non_specification` / `absolute_maximum` / `unclassified` |
| `suggested_review_status` | 自动建议：`pending` 或 `reject` |
| `suggestion_confidence` | `high` / `medium` / `low` |
| `suggestion_reason` | 建议理由 |
| `auto_qc_flags` | 自动 QC 标记 |
| `requires_second_review` | `True` 时必须二次复查 |
| `review_status` | 人工填写：`confirmed` / `rejected` / `needs_second_review` |
| `reviewer` | 人工审核人 |
| `second_reviewer / adjudication` | 高风险记录二次复查 |
| `gold_value / gold_value_type / gold_unit / gold_conditions` | 人工确认的 Gold |
| `review_notes / rejected_reason` | 说明 |

### 2.2 `*_annotation_draft.csv`

只用于参考，不直接导入。`suggested_*` 是确定性建议：

- `suggested_value`：对应 MIN/TYP/NOM/MAX 的原始值
- `suggested_value_type`：`min` / `typ` / `max`
- `suggested_unit`、`suggested_conditions`
- `suggested_condition_sources`：`row` / `section` / `footnote`
- `suggested_review_status`：`pending` 或 `reject`
- `auto_qc_flags`、`requires_second_review`

**不要把 draft 的 `suggested_*` 直接复制进 Gold 后不核对 PDF。** 正确做法是逐条对照 PDF，再把确认值填入 review CSV 的 `gold_*`。

## 3. 人工审核步骤

1. 打开 `*_annotation_review.csv` 和 `*_annotation_draft.csv`（或两个 HTML）。
2. 打开对应 PDF，定位 `page / table_id / row_index / raw_row_text`。
3. 对每个 source row：
   - `scope_class=non_specification` 或 `absolute_maximum`：通常应 `rejected`；除非有明确业务理由。
   - `suggested_review_status=reject`：先看 `suggestion_reason`，确认是否真的排除。
   - `scope_class=specification`：核对参数身份、数值类型、数值、单位、测试条件、脚注。
4. 确认后填写：
   - `gold_value`：只填数值或原始非数值表达式
   - `gold_value_type`：`min` / `typ` / `max`
   - `gold_unit`：原始单位（如 `mV`、`µA`、`%`）
   - `gold_conditions`：明确适用的行级条件 + 表头公共条件 + 适用脚注条件；多个条件用 `;` 或 `|` 分隔。公共条件引用按原文保留，不强制展开为其他参数行数值。
   - `review_status=confirmed`
   - `reviewer=<你的 ID>`
5. 排除行填写 `review_status=rejected` 和 `rejected_reason`。
6. `requires_second_review=TRUE` 的行：
   - 先填 `review_status=needs_second_review`
   - 二次复查人填写 `second_reviewer`、`adjudication`，再把 `review_status` 改为 `confirmed` 或 `rejected`。
7. 如发现工作包遗漏记录：在 review CSV 末尾新增一行，必须填写：
   - `annotation_id`（自定义唯一 ID，如 `manual:dropout_voltage:t9:r99:fNone`）
   - `parameter_identity`、`document_id`、`page`、`table_id`、`row_index`、`fragment_index`
   - `primary_evidence_id`、`primary_source_hash`（从 PDF/EvidenceStore 获取）
   - 所有 `gold_*`、`reviewer`、`review_status`
   - `review_notes` 写明“人工新增”
8. 保存为 UTF-8 CSV（可保留 BOM）。

## 4. 自动质量检查

```bash
cd /data/data1/sys/jupyter-lab/datasheet-copilot-v2
RUN=/data/data1/sys/jupyter-lab/v2-eval-runs/g2-20261205T061606Z

PYTHONPATH=backend .venv/bin/python -m app.evaluation.cli annotation-qc \
  --review-csv "$RUN/annotation/tps7a02_annotation_review.csv" \
  --out "$RUN/annotation/qc"
```

输出：

```text
annotation/qc/qc_report.json
annotation/qc/qc_report.md
```

QC 会检查：

- `review_status` 是否合法
- confirmed 行是否缺 reviewer / evidence / gold_value / gold_value_type / gold_unit
- `gold_value` 是否可解析为数值
- `gold_unit` 是否可识别
- `gold_conditions` 是否为空
- `requires_second_review` 行是否缺 `second_reviewer/adjudication`
- 重复 Gold 键（document + parameter + page + table + row + fragment + value_type）
- 对 `suggested_review_status=reject` 的行强行 confirmed 时是否写说明

**QC 有 error 时不要导入。** warning 可以人工判断，但需要在 notes 中说明。

## 5. 生成 coverage 模板

```bash
PYTHONPATH=backend .venv/bin/python -m app.evaluation.cli annotation-coverage-template \
  --package "$RUN/annotation/tps7a02_annotation_package.json" \
  --document-id tps7a02 \
  --out "$RUN/annotation/tps7a02_coverage.csv"
```

模板按 `table:<id> × 六参数` 生成。默认：

- `specification` 表：`unannotated`
- `non_specification` / `absolute_maximum` 表：`out_of_scope`

人工完成整张表后，把对应 `(document, parameter, source_scope)` 改为：

- `complete`：该 scope 六参数规范行已完整审核
- `confirmed_absent`：确认该 scope 不存在该参数
- `partial` / `unannotated` / `out_of_scope`：仍不可正式评估

**只有 `complete` / `confirmed_absent` 支持正式 P/R/F1。**

## 6. 导入 Gold

```bash
PYTHONPATH=backend .venv/bin/python -m app.evaluation.cli annotation-import \
  --review-csv "$RUN/annotation/tps7a02_annotation_review.csv" \
  --package "$RUN/annotation/tps7a02_annotation_package.json" \
  --coverage-csv "$RUN/annotation/tps7a02_coverage.csv" \
  --document-id tps7a02 \
  --dataset-version "ldo-gold-tps7a02-g2-20261205" \
  --split development \
  --out "$RUN/annotation/import"
```

规则：

- 只导入 `review_status=confirmed` 且 QC 无 error 的行。
- `unreviewed` / `pending` / `needs_second_review` 行跳过，不会变成 Gold。
- `rejected` 行保留在 import report 中，不进入 Gold。
- 导入后的 dataset `freeze.status=not_frozen`。
- 未提供 coverage CSV 时，有 confirmed 记录的 scope 只能得到 `partial`，不可能得到 `complete`。

## 7. 冻结

```bash
PYTHONPATH=backend .venv/bin/python -m app.evaluation.cli annotation-freeze \
  --gold-dataset "$RUN/annotation/import/gold_dataset.json" \
  --reviewer "<freezer-id>" \
  --out "$RUN/annotation/frozen" \
  --confirm-freeze
```

拒绝冻结的条件：

- 未提供 `--confirm-freeze`
- 任一 record 不是 `confirmed`
- 任一 coverage 不是 `complete` / `confirmed_absent`
- reviewer 为空

冻结输出 `gold_dataset.frozen.json`，包含 SHA256、freezer、时间。冻结后只读，任何修改生成新版本。

## 8. 3 份 held-out test 文档

```text
test:microchip_mcp1700   Microchip MCP1700
test:maxlinear_spx3819   MaxLinear SPX3819
test:ti_tlv702           Texas Instruments TLV702
```

每份文档在 `test_set/annotation/<document_id>/` 下有独立 review/draft/package。两份新厂商 + 一份 TI 跨文档，均未参与 development。

流程与 TPS7A02 相同：

1. 审核 review CSV；
2. QC；
3. 生成 coverage 模板并声明 scope；
4. 导入 `--split test`；
5. 全部 confirmed + coverage evaluable 后显式冻结。

**在冻结前，test Gold manifest 的 coverage 全是 `unannotated`，不能计算正式指标。**

## 9. 禁止事项

- 不调用真实 LLM API 生成 Gold。
- 不使用 E0–E5 Candidate / Validator 结果作为 Gold。
- 不把 draft `suggested_*` 直接当 Gold。
- 不自动批准、不自动冻结。
- 不修改 Agent / Validator / Gate / 旧冻结 Gold。
- 不把 PDF、运行产物、密钥提交到仓库。
