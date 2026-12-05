# Datasheet Extraction Specification (G4)

- 版本：`extraction-spec/v1`
- 状态：G4 统一规范；新版 Gold 候选按此规范生成，旧 G3 冻结 Gold 不变。
- 适用：LDO 六参数开发集、跨器件泛化审核包、Evaluator strict 口径、人工标注与 QC。

## 1. 项目定位

本项目是**面向电子元器件 Datasheet 的智能结构化提参 Agent**，不是硬件知识推理系统。

系统职责：

```text
PDF / 表格 / 章节 / 脚注
  -> 定位参数行
  -> 读取原始数值、单位、条件、型号范围
  -> 结构化输出
  -> 规则与证据校验
  -> Gate / Commit / Export
```

系统不负责：

- 用硬件常识补全 Datasheet 未披露的参数、条件或型号。
- 把公共条件中的引用强行展开成其他独立参数行的具体数值。
- 推导电路设计结论、替代料、性能优劣或应用建议。
- 在缺少证据时“推测一个合理值”。

## 2. 参数记录必需字段

每条正式参数记录必须包含：

| 字段 | 要求 |
|---|---|
| `document_id` | 文档稳定 ID |
| `part_number` / `variant_scope` | 料号与适用型号/变体范围；无法确定时显式标记，不猜 |
| `parameter_identity` | 规范化参数身份 |
| `raw_parameter_name` / `raw_parameter_symbol` | 原文名称/符号，不能只保留标准名 |
| `value_type` | `min` / `typ` / `max` |
| `value.raw` / `value.numeric` | 原始值与可解析数值；非数值显式标记 |
| `unit.raw` / `unit.canonical` | 原始单位与规范单位；单位可来自单元格、列继承或行内 |
| `conditions` | 明确适用的行级条件、表头公共条件、适用脚注条件 |
| `evidence.primary` | 页码、表号、行号、逻辑片段、cell ID、原文、source hash |
| `evidence.auxiliary` | 仅在实际引用时保留脚注/文本辅助证据 |
| `review` | 审核状态、审核人、二次复查/仲裁记录 |

缺任何关键字段，不得进入 `committed`。

## 3. 参数身份

- 以 Domain Skill 的 canonical name 为准。
- 必须保留原始参数名/符号，规范化不能覆盖原文。
- 同一物理量不同语义不得无条件合并：
  - `quiescent_current` ≠ 带载 `ground current`；
  - `quiescent_current` ≠ dropout ground current；
  - `shutdown_current` ≠ 使能状态 IQ；
  - `output_current` ≠ current limit / short-circuit current；
  - `dropout_voltage` ≠ ground current in dropout。
- 身份不确定时进入 `pending_review`，不得强行映射。

## 4. 数值、类型与单位

### 4.1 Min/Typ/Max

- 同一行的 MIN、TYP、MAX 分别输出为独立记录。
- 同一物理行的 Min/Typ/Max 可共享同一行证据或正式逻辑 fragment 证据。
- 不得把多个数值塞进一个 `value` 字段。
- 非数值（`Internally limited`、公式、范围文本）必须显式标记，不得硬转数字。

### 4.2 单位

- 必须保留 raw unit。
- canonical unit 只做单位归一化，不改变物理量。
- 单位可来自：
  - 行内 UNIT 单元格；
  - 合并单元格/列继承；
  - 表头单位；
  - 同组行的明确单位。
- 单位继承必须有来源；不能跨表、跨参数组继承。
- 同一值与单位必须能回查到来源单元格/逻辑行。

## 5. 条件模型

条件分三层：

```text
row-level explicit conditions
table-header common conditions
footnote conditions (only when marker applies)
```

### 5.1 行级条件

- 行内明确写出的 VIN、VOUT、IOUT、ILOAD、TJ、TA、VEN 等条件必须保留。
- 行级条件优先于表头公共条件和脚注条件。
- 多条件应按 clause 保留，不得合并成无法解析的字符串。

### 5.2 表头公共条件

- 表头/章节 preamble 的公共条件属于该表/章节记录。
- 公共条件按原文保留，例如：
  - `over operating junction temperature range (unless otherwise noted)`
  - `Specified at TJ = -40°C to +125°C, VIN = ..., IOUT = 1 mA, ...`
- **不强制把公共条件中的引用展开为其他独立参数行的具体数值。**
  - 例如表头写“over operating junction temperature range”，且同表另有一行 `TJ` 范围；`input_voltage` 记录可以保留表头公共条件本身，不要求把 TJ 行的 `-40..125` 数值复制进每条输入电压记录。
  - 如果行内明确写了数值条件，则保留行内数值。
  - 如果审核规范要求结构化引用，可保存引用来源（table/row/parameter），但不把引用值伪装成行级条件。
- 公共条件必须有 table/section provenance。

### 5.3 脚注

- 只绑定当前行/参数/条件中实际出现的 `(n)` marker。
- 未出现 marker 的脚注不得绑定到该行，也不得参与 effective conditions。
- 同一行出现多个 marker 时，可绑定多个相关脚注。
- 脚注条件覆盖表头默认值时，必须记录来源和覆盖关系。
- 脚注只做其原文声明的内容，不扩展为其他参数行数值。

### 5.4 型号/变体范围

- 多料号/多列/多分节文档必须保留 `variant_scope`。
- 无法可靠确定时显式标记 `pending_review`，不得默认套用到所有型号。
- 同一参数在不同 variant 下分别输出记录。

### 5.5 条件冲突

- 明确冲突（例如同一变量两个不同数值）不得静默合并。
- 冲突应进入 `pending_review`，并保留来源。
- 缺失条件与“条件不适用”必须区分。

## 6. 证据

每条记录必须有 primary evidence：

```text
page
table_id
row_index
fragment_index（若为逻辑片段）
cell_ids
text
source_hash
```

要求：

- 逻辑 fragment 必须有独立 evidence ID/hash，不能复用污染物理行。
- 原始物理行可以保留用于历史回放，但正式记录应引用修复后的逻辑 evidence。
- 脚注 evidence 必须包含 marker、页码、表绑定、原文和 hash。
- 证据不可回查时不得 `validated`。
- 不得用位置相近但 hash 不同的证据冒充同一证据。

## 7. 输出基数

- 同一参数不同条件：分别输出。
- 同一物理行不同 Min/Typ/Max：分别输出。
- 同一参数不同 variant：分别输出。
- 同一值在不同条件下重复出现：保留为不同记录，不按值去重。
- 同一物理行被拆成多个逻辑片段时，每条片段独立输出。

## 8. 排除项

不作为六参数正式记录：

- Absolute Maximum Ratings / ESD Ratings。
- Thermal Information（除明确六参数规格）。
- Pin Functions、Features 营销描述、Typical Application 示例。
- Line/Load Regulation、Accuracy、PSRR、Noise、UVLO。
- Current Limit、Short-Circuit Current Limit、Foldback Current。
- Ground current with load、ground current in dropout。
- Thermal shutdown temperature。
- 仅由常识推断的值或条件。

## 9. 与评估口径的关系

Evaluator strict 匹配字段：

```text
document_id
parameter_identity
evaluation_group
value_type
value
unit
conditions
evidence
```

- 条件匹配使用记录中保存的条件，不要求 Evaluator 自行展开公共条件引用。
- Table-header common condition 按原文参与匹配；不同文档可归一化空白/符号，但不改变语义。
- 不因公共条件引用未展开而判错。
- variant scope 必须一致或在允许范围内。
- 未标注覆盖范围仍输出 `not_evaluable`，不把未标注预测计 FP。
- 不对 TPS7A02 或任何单文档硬编码；不通过降低 strict 标准提高 F1。

## 10. TPS7A02 示例

### 10.1 Table 7 Recommended Operating Conditions

规范口径：

```text
input_voltage / output_voltage / output_current
  row: explicit MIN/MAX value
  common: over operating junction temperature range (unless otherwise noted)
  variant: *
```

不要求把同表 `TJ` 行的 `-40..125°C` 数值复制进上述记录。TJ 行是公共范围的来源，可记录为 table/row provenance 或引用，但不作为每一条输入/输出记录的行级条件。

### 10.2 Table 9 Ground Current

```text
IGND:
  IOUT = 0 mA; TJ = 25°C              TYP 25, MAX 46 nA
  IOUT = 0 mA; TJ = -40..+85°C                MAX 60 nA

IGND/IOUT:
  5 µA ≤ IOUT < 1 mA; TJ = 25°C       TYP 1 %
  1 mA ≤ IOUT < 100 mA; TJ = 25°C     TYP 0.25 %
  IOUT ≥ 100 mA; TJ = 25°C            TYP 0.15 %
```

- 60 nA 必须绑定正式逻辑 fragment。
- 1% / 0.25% / 0.15% 是带载 ground current，不是 quiescent。
- 脚注只按行内 marker 绑定。

## 11. 人工审核与 QC

- 默认单人审核。
- 自动 QC 检查字段完整性、重复键、数值/单位、条件、证据、scope。
- 高风险记录（多值单元格、缺单位/条件、脚注依赖、standby/UVLO/带载 ground current、多 variant）二次复查。
- 高风险二次复查允许同一审核人完成，但必须在 `adjudication` 如实记录；不得虚构独立审核人。
- 只有 `review_status=confirmed` 且 QC 通过的行可导入。
- 冻结必须显式确认，且 coverage 满足要求。

## 12. 与现有文档的一致性

| 文档 | 对齐内容 |
|---|---|
| `docs/v2/SCOPE.md` §4/§5/§8 | 六参数语义、多型号/多条件、not_evaluable、Gold 评估边界 |
| `docs/v2/PRD.md` FR-05/FR-06/§7 | 结构化字段、证据、条件、型号、禁止常识补全 |
| `docs/v2/evaluation/EVALUATION_DESIGN.md` | strict 字段、scope gate、coverage、条件 provenance、no-hardcode |
| `docs/v2/evaluation/G2_HUMAN_REVIEW_GUIDE.md` | 审核字段、QC、coverage、冻结流程 |
| `backend/app/evaluation/` | Gold/Prediction schema、matcher、metrics、coverage、review/freeze |

任何冲突以本规范为准；旧 G3 冻结 Gold 不覆盖，只生成新版候选和差异清单。
