# G7 Final Implementation Report

- 日期：2026-12-06
- 范围：G7 条件装配、测量定义、零值、HITL 分级与四份文档真实六参数最终回归
- 状态：**G7 业务闭环修复完成；四份文档在同一冻结 Gold / Evaluator 下完成真实回归；无 HITL 阻断；未自动批准，未绕过 Quality Gate。**
- 约束：未新增 Datasheet、参数或阶段；未扩大六参数范围；未修改冻结 Gold；未覆盖历史 G3/G4/G5/E0–E6 现场；未创建 Tag。
- 发布整理：G8 发布报告见 `docs/v2/evaluation/G8_RELEASE_REPORT.md`。

## 1. 最终结论

本轮只修复 G7 业务闭环，不新增架构：

1. 正式 Agent / Repair 链改为**确定性条件装配**：从 EvidenceStore、表级公共条件、行条件、全温标记和适用脚注组装，不再依赖 LLM 自由填写条件。
2. 统一“测试条件”和“测量定义”：测量定义不再作为测试条件输出；TPS7A02 Note 4、SPX3819 Note 2、TLV702 section title 污染均已处理。
3. 修复合法零值被当作空值的问题：TLV702 Output Current 现在同时产出 `0 min` 与 `300 max`。
4. 区分有效 pending 与确定无效：公共规格表不再误报 `VARIANT_SCOPE_UNCONFIRMED`；非法记录被隔离，不阻断整篇文档；仍保留 Gate。
5. 四份文档真实回归全部无 HITL 暂停；2/4 文档完全成功，2/4 部分成功但已提交有效记录。

所有成绩均为**开发回归成绩**，不是新的独立泛化成绩。

## 2. 代码修复

### 2.1 确定性条件装配

- `V2Validator.assemble_conditions()` 成为唯一条件装配入口：
  - 表级 `Specified at ...` / `over operating ...` 公共条件；
  - 行级条件；
  - 全温标记（bullet / boldface）对应的 `TJ = -40°C to +125°C`；
  - 行或表绑定的脚注；
  - 数值范围、`For ...` / `At ...` 前缀、Note 标记规范化。
- Agent 与 Repair 在验证前调用装配；`ParameterCandidate.conditions_assembled` 记录“条件来自源证据装配”。
- Validator 的 allowed evidence 文本同步包含装配后的脚注派生条件，检查的是**完整性与证据一致性**，而不是让 LLM 自证。
- 装配引用 `Note N` 时自动补齐对应 footnote evidence ref，避免“条件文本有 Note、证据没有 footnote”的假 pending。

### 2.2 测量定义与测试条件分离

- TPS7A02 Note 4：
  - `dropout measured ... VOUT = VOUT(nom) x 95% ... with IOUT = 200 mA` 中的测量定义不再作为条件；
  - 保留 `IOUT = 200 mA` 等真实测试条件。
- SPX3819 Note 2：
  - `Not applicable to output voltage 2 V or less` 归一为可验证的 `VOUT > 2 V (Note 2)`；
  - Validator 使用同一派生文本校验，不再误报 `CONDITION_NOT_IN_EVIDENCE`。
- TLV702：
  - `_container_condition_text()` 去除 section 编号和标题，修复 `6.3 Recommended Operating Conditions ...` 污染；
  - Recommended Operating Conditions 行的公共条件恢复为 `over operating free-air temperature range (unless otherwise noted)`。

### 2.3 合法零值

- 修复零值回填中 `evidence_refs=[*ref, ...]` 把 Pydantic 对象错误展开为 tuple 的问题。
- Agent 在候选解析后扫描同一行的合法零值字段；若 LLM 未产出 `0 min`，自动回填并走正常 Validator/Gate。
- TLV702 Output Current 最终为 `0 min` + `300 max`，不再因 truthiness 丢失零值。

### 2.4 HITL 与 invalid 分级

- `VARIANT_SCOPE_UNCONFIRMED`：
  - 仅当引用的表包含 part-number/variant 列，或文档变体族无法确认时进入 review；
  - 引用公共规格表且变体属于同一 family 时，记录为 document scope；
  - MCP1700 / SPX3819 的 24 条 variant HITL 全部消除。
- `CONDITIONS_COMPLEX_REVIEW`：
  - 确定性装配的条件不再按 LLM 文本复杂度触发；
  - 仍由 Validator 检查条件完整性和证据一致性。
- `PARAMETER_ROW_STATE_MISMATCH`：
  - 明确 disabled 的 Quiescent / 明确 enabled 的 Shutdown 直接 `invalid`；
  - 不再用“状态不明确”阻塞整篇文档。
- 确定无效记录不进入 review batch，不阻断其他记录提交；Gate/Validator 未放宽。

### 2.5 条件规范化补充

- 条件 clause 结尾句点、`(Note N)` 标记不再造成 strict mismatch。
- 数值范围按 `, 2 V ≤ VIN ≤ 4.5 V` 正确切分，避免把 `VEN` 条件与 `VIN` 范围合并。
- 多值单元格按候选值在 source cell 中的位置选择对应条件：
  - MCP1700 `250 min / 200 min` 分别绑定 `VR ≥ 2.5 V / VR < 2.5 V`。
- 表级 boldface 全温策略用于 MCP1700 min/max；SPX3819 继续只按 bullet 标记切换全温。

## 3. G7 Gold 冻结（未修改）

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

冻结状态：`confirmed` / `g7_user_confirmation` / `development` / `frozen` / 62 records。历史冻结 Gold 和 E0–E6 现场未修改。

## 4. 最终真实回归

### 4.1 运行设置

同一份冻结 Gold、同一 Evaluator、同一参数范围；四份文档独立 run/state/cache/export。PDF 使用热缓存，确保比较的是抽取与业务链，而不是重新解析差异。

运行根目录：

```text
/data/data1/sys/jupyter-lab/v2-live-runs/g7-accept-sixparam-20261206T125349Z/
```

| 文档 | Status | HITL | Candidates | Validated | Invalid | Requests | Tools | Tokens | Time |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| TPS7A02 | `succeeded` | 0 | 25 | 25 | 0 | 21 | 21 | 92,696 | 14.029 s |
| MCP1700 | `partially_succeeded` | 0 | 13 | 10 | 3 | 20 | 21 | 87,780 | 11.159 s |
| SPX3819 | `partially_succeeded` | 0 | 20 | 12 | 8 | 27 | 35 | 141,644 | 13.762 s |
| TLV702 | `succeeded` | 0 | 13 | 13 | 0 | 21 | 20 | 81,679 | 11.279 s |
| **合计** |  | **0** | **71** | **60** | **11** | **89** | **97** | **403,799** | **50.229 s** |

Commit/Export 实际记录数：TPS7A02 `25`、MCP1700 `10`、SPX3819 `12`、TLV702 `13`，合计 `60`，与 Validated 数量一致。

自动完成率：

- Candidate → Validated：`60 / 71 = 84.5%`。
- 文档级无 HITL：`4 / 4 = 100%`。
- HITL 暂停记录：`0 / 71 = 0%`。
- Invalid 隔离：`11 / 71 = 15.5%`，不进入 Commit/Export，也不阻断同文档其他记录。

### 4.2 指标口径

- Gold：冻结 G7 development Gold，62 条记录，4 份文档；schema `ldo-gold/v1`，adapter `eval-adapter/ldo-v1`。
- Evaluator：`backend/scripts/g7_evaluate_runs.py` + `app/evaluation`（matcher / normalization / coverage / metrics）。G8 发布不修改 Evaluator。
- Gold manifest SHA256：`db49241e6aea77daaac20004ff765c45dcaa65729729eb4039f3d89afcaab6d5`。
- 阶段：
  - Candidate：Agent 输出、未经 Validator/Gate 的候选；
  - Validated：Validator 状态为 `validated`；
  - Committed：通过 Quality Gate、写入 SQLite 并导出。
- Strict：文档/身份、evaluation group、value type、value、完整条件集合、primary evidence 全部匹配。
- Content：仅要求文档/身份、value type、value、unit 匹配；**不要求 conditions/evidence**。
- Micro：四份文档全部 TP/FP/FN 汇总后计算 P/R/F1。
- Macro：按参数分别计算 F1，再对参数做无权重平均；不是按文档平均。
- 本文 “Strict F1 67.21% / Content F1 98.36%” 均指 **Validated/Committed Micro**。
- Before：历史预测在同一 G7 Gold / G7 Evaluator 下的 **candidate stage** 复评，不是本次运行。
- After：本轮真实运行的 Candidate / Validated / Committed 阶段。

### 4.3 Strict F1

| 文档 | Candidate Strict F1 | Validated Strict F1 | Committed Strict F1 |
|---|---:|---:|---:|
| TPS7A02 | 0.2400 | 0.2400 | 0.2400 |
| MCP1700 | 0.8695 | 1.0000 | 1.0000 |
| SPX3819 | 0.8000 | 1.0000 | 1.0000 |
| TLV702 | 0.9286 | 0.9286 | 0.9286 |
| **Micro** | **0.6260** | **0.6721** | **0.6721** |
| **Macro** | **0.8611** | **0.8611** | **0.8611** |

### 4.4 Content F1

| 文档 | Candidate Content F1 | Validated Content F1 | Committed Content F1 |
|---|---:|---:|---:|
| TPS7A02 | 1.0000 | 1.0000 | 1.0000 |
| MCP1700 | 0.8695 | 1.0000 | 1.0000 |
| SPX3819 | 0.8000 | 1.0000 | 1.0000 |
| TLV702 | 0.9286 | 0.9286 | 0.9286 |
| **Micro** | **0.9160** | **0.9836** | **0.9836** |

汇总：

```text
candidate:  strict 41/28/21 → P 0.5942 / R 0.6613 / F1 0.6260; content F1 0.9160
validated:  strict 41/19/21 → P 0.6833 / R 0.6613 / F1 0.6721; content F1 0.9836
committed:  strict 41/19/21 → P 0.6833 / R 0.6613 / F1 0.6721; content F1 0.9836
```

与 G7 修复前基线相比（Before = 历史预测 candidate stage；After = 本轮 Validated）：

| 指标 | Before | After (Validated) |
|---|---:|---:|
| Strict Micro F1 | 0.3846 | **0.6721** |
| Content Micro F1 | 0.9023 | **0.9836** |
| HITL records | 40 | **0** |
| Committed documents | 0/4 | **4/4** |

未通过修改 Gold、Evaluator、Gate 阈值或自动批准提高分数。

### 4.5 字段准确率（Validated）

| 文档 | identity | value_type | value | unit | conditions | evidence |
|---|---:|---:|---:|---:|---:|---:|
| TPS7A02 | 1.000 | 1.000 | 1.000 | 1.000 | 0.240 | 1.000 |
| MCP1700 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| SPX3819 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| TLV702 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.846 |

### 4.6 失败与差异说明

- TPS7A02 Strict 0.2400、Content 1.0000：
  - 数值、单位、类型、身份、证据全部正确；
  - strict 失败集中在 conditions：装配结果包含 TPS 6.5 节 `Specified at ...` 的表级公共条件，而冻结 Gold 对这些行只记录了 row 条件；
  - 未删除表级公共条件，也未修改 Gold。Content 仍为 1.0。
- MCP1700：
  - Candidate 阶段 3 条 `VR ± 0.4%` 非数值候选被 Validator 判 invalid；
  - Validated/Committed 10/10 strict 1.0。
- SPX3819：
  - Quiescent/Shutdown 的 disabled/enabled 明确状态记录被判 invalid，不进入 review；
  - Output voltage 任务触发 tool budget exhausted；
  - Dropout 12/12 strict 1.0。
- TLV702：
  - 13/15；缺失 2 条为 Electrical Characteristics 中的第二组 Input Voltage；
  - Output Current `0 min` / `300 max` 已恢复；
  - Shutdown Current 条件与证据已对齐。
- 无 HITL pending，因此人工决定列表为空；未自动 approve/correct/reject。

## 5. Ingestion 审计

- 四份 PDF 均命中热缓存：`cache_status = hit`，`parse_elapsed_ms = 0`。
- 冷 PDF 解析路径已在测试中覆盖；本轮真实回归只使用已审计缓存。
- 注入/索引总量：
  - 4 documents；
  - 6 参数/文档；
  - 71 candidates；
  - 60 validated；
  - 11 invalid。
- Gold combined SHA256 与冻结清单一致，未发生 Gold 漂移。
- Evidence ID、footnote binding、section/table provenance 均通过本轮回归与全量测试。

## 6. 测试

```text
V2 collected:          331 (329 passed / 2 skipped)
P0 collected:           47 (47 passed)
Full V2 + P0:          378 (376 passed / 2 skipped)
No private fixtures:   262 passed / 116 deselected
Historical baseline:   377 V2+P0 before the legal-zero regression test
```

本轮新增/更新的关键测试：

```text
backend/tests/v2/test_agent_offline.py
- 条件缺失/部分条件由确定性装配补齐
- 合法零值自动回填（0 min + 200 max）
- footnote 条件自动绑定证据

backend/tests/v2/test_parameter_graph.py
- Repair 使用装配条件，不输出测量定义

backend/tests/v2/test_quality_gate.py
- 公共规格表不再误报 VARIANT_SCOPE_UNCONFIRMED
- 真正无法确认的 document scope 仍进入 review

backend/tests/v2/test_run_service.py
- review/resume/terminal guard 仍覆盖，装配逻辑单独隔离测试

backend/tests/v2/test_cli.py
- 无条件下候选由业务链自动完成并提交/导出
```

## 7. 产物

```text
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g7_gold/
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g7_accept_eval/
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g7_accept_eval_summary.json
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g7_accept_human_decisions.json
/data/data1/sys/jupyter-lab/v2-live-runs/g7-accept-sixparam-20261206T125349Z/

docs/v2/evaluation/G7_BUSINESS_LOOP_ACCEPTANCE.json
```

验收 ZIP：

```text
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g7_business_loop_acceptance.zip
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g7_business_loop_acceptance.zip.sha256
```

ZIP SHA256 见同名 `.sha256` 文件。

## 8. 项目局限与后续

- TPS7A02 strict 仍受“Gold 未包含表级公共条件”影响；这是条件口径差异，不是数值/单位/证据错误。
- TLV702 第二组 Input Voltage 未召回；属于表格覆盖问题，后续应做通用表格分段，而不是文档硬编码。
- MCP1700 Output Voltage 的非数值百分比、SPX3819 的状态明确无效记录已正确隔离，不再伪装成 HITL。
- 本轮没有通过放宽 Gate 或修改审核口径提高分数。
- 后续若继续，应只处理通用条件口径、表格分段和 HITL 流程，不扩大参数范围，不针对具体文档硬编码。

## 9. Git 状态

- 代码、测试、报告、README 将一并提交到 `main`。
- 未创建 Tag。
- 未提交私有数据；历史冻结 Gold、E0–E6 现场和 V1 未修改。
- 最终提交哈希见 `git log -1`。
