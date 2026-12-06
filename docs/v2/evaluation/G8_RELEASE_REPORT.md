# G8 Final Release Report — Datasheet Copilot V2.0.0

- 日期：2026-12-06
- 版本：`2.0.0`
- 状态：**已正式发布；annotated Git Tag `v2.0.0`。**
- 范围：发布与交付整理、README/评测口径统一、完整回归、仓库完整性与可复现性检查
- 约束：未新增 Datasheet；未重新标注或修改 Gold；未修改 Agent 主体功能；未覆盖历史实验；未追求 100% F1。

## 1. 发布结论

Datasheet Copilot V2.0.0 已完成主体功能开发并正式发布。当前版本具备：

- 六参数 LDO Datasheet 的端到端提取、证据校验、质量门禁、入库与导出；
- Document Graph / Parameter Graph 双层工作流；
- 确定性条件装配、测量定义分离、合法零值处理；
- HITL、checkpoint/resume、预算与重试边界；
- 冻结开发 Gold 上的四文档真实回归；
- 可重复的离线测试集与自包含测试集；
- 明确的开发回归口径和泛化局限。

最终验收结果：

| 指标 | 结果 |
|---|---:|
| 冻结 Gold | 62 records / 4 documents |
| 真实运行 Candidate | 71 |
| Validated / Committed | 60 |
| Invalid 隔离 | 11 |
| HITL paused | 0 |
| 文档级无 HITL | 4/4 |
| 自动完成率 | 60/71 = 84.5% |
| Validated/Committed Strict Micro F1 | **67.21%** |
| Validated/Committed Content Micro F1 | **98.36%** |
| Validated/Committed Strict Macro F1 | 86.11% |
| 入库并导出记录 | 60 |
| 全量模型请求 / 工具调用 / Tokens | 89 / 97 / 403,799 |
| 热缓存端到端总耗时 | 50.229 s |

**67.21% / 98.36% 是 Validated/Committed 阶段的 Micro F1，不是 Candidate 阶段，也不是独立泛化成绩。** Candidate 阶段为 Strict 62.60% / Content 91.60%。

## 2. 测试收集范围核对

历史 G7 验收摘要（`G7_ACCEPTANCE_SUMMARY.json`）记录 377 项 V2/P0 测试；本轮发布收集到 378 项。差异来自 G7 收尾新增的“合法零值回填”回归测试（V2 从 330 增至 331），P0 仍为 47 项。

| 范围 | Collected | 结果 |
|---|---:|---|
| V2 | 331 | 329 passed / 2 skipped |
| P0 | 47 | 47 passed |
| **V2 + P0** | **378** | **376 passed / 2 skipped** |
| No private fixtures | 262 selected | 262 passed / 116 deselected |

最终回归命令：

```bash
PYTHONPATH=backend python -m pytest -q
PYTHONPATH=backend python -m pytest -q -m "not requires_data"
```

结果记录：`docs/v2/evaluation/G8_TEST_RESULTS.md`；执行环境完整日志为
`/tmp/opencode/g8_full_tests.log`。

`329 passed / 2 skipped` 是 **V2 子集**结果，不是 V2+P0 总量；发布口径统一为：

```text
V2 subset:      331 collected = 329 passed + 2 skipped
P0 subset:       47 collected = 47 passed
Full V2 + P0:   378 collected = 376 passed + 2 skipped
No private:     262 passed / 116 deselected
```

## 3. 指标口径

### 3.1 Gold 与 Evaluator

- Gold：冻结 G7 development Gold，4 份文档、62 条记录。
- Gold schema：`ldo-gold/v1`；adapter：`eval-adapter/ldo-v1`。
- Gold combined manifest SHA256：
  `db49241e6aea77daaac20004ff765c45dcaa65729729eb4039f3d89afcaab6d5`。
- Evaluator：`backend/scripts/g7_evaluate_runs.py` + `app/evaluation`
  matcher/normalization/coverage/metrics。
- Evaluator 版本锚点：Evaluator 没有独立语义版本号；使用发布提交 SHA +
  `backend/scripts/g7_evaluate_runs.py` + schema/adapter 版本作为锚点。G8 未修改 Evaluator。
- 数据 split：`development`。这四份文档是开发回归集，不是当前代码的独立
  hold-out。

### 3.2 阶段定义

| 阶段 | 定义 |
|---|---|
| Candidate | Agent 输出、尚未经过 Validator/Gate |
| Validated | Validator 状态为 `validated` |
| Committed | 通过 Quality Gate、写入 SQLite 并导出 |

### 3.3 Strict / Content

- **Strict**：document/identity、evaluation group、value type、value、完整
  条件集合、primary evidence 全部匹配。
- **Content**：document/identity、value type、value、unit 匹配；不要求
  conditions 或 evidence。
- 二者都使用最大二分匹配；重复/额外候选计为 FP/FN。

### 3.4 Micro / Macro

- **Micro**：四份文档全部 TP/FP/FN 汇总后计算 P/R/F1。
- **Macro**：按参数分别计算 F1，再对参数做无权重平均；不是按文档平均。
- 发布标题中的 67.21% / 98.36% 为 **Validated/Committed Micro**。

### 3.5 Before / After

| 行 | 含义 |
|---|---|
| Before | 历史预测在同一冻结 G7 Gold / G7 Evaluator 下的 candidate-stage 复评，不是本轮运行 |
| After Candidate | 本轮真实运行 Candidate 阶段 |
| After Validated | 本轮真实运行 Validated 阶段 |
| After Committed | 本轮真实运行 Committed/exported 阶段 |

| 指标 | Before | After Candidate | After Validated | After Committed |
|---|---:|---:|---:|---:|
| Strict Micro F1 | 0.3846 | 0.6260 | **0.6721** | **0.6721** |
| Content Micro F1 | 0.9023 | 0.9160 | **0.9836** | **0.9836** |
| Strict Macro F1 | — | 0.8611 | 0.8611 | 0.8611 |
| HITL records | 40 | — | **0** | **0** |
| Committed documents | 0/4 | — | — | **4/4** |

## 4. 真实业务闭环结果

运行根目录：

```text
/data/data1/sys/jupyter-lab/v2-live-runs/g7-accept-sixparam-20261206T125349Z/
```

| 文档 | Status | HITL | Candidates | Validated | Invalid | Committed/Exported | Strict F1 | Content F1 |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| TPS7A02 | `succeeded` | 0 | 25 | 25 | 0 | 25 | 0.2400 | 1.0000 |
| MCP1700 | `partially_succeeded` | 0 | 13 | 10 | 3 | 10 | 1.0000 | 1.0000 |
| SPX3819 | `partially_succeeded` | 0 | 20 | 12 | 8 | 12 | 1.0000 | 1.0000 |
| TLV702 | `succeeded` | 0 | 13 | 13 | 0 | 13 | 0.9286 | 0.9286 |
| **合计** |  | **0** | **71** | **60** | **11** | **60** | **0.6721** | **0.9836** |

说明：

- MCP1700 的 3 条百分比精度候选不是数值型参数候选，Validator 判 invalid。
- SPX3819 的 disabled Quiescent / enabled Shutdown / 非数值 Input 候选被判
  invalid；Output Voltage 任务触发 tool budget exhausted。
- 11 条 invalid 不进入 Commit/Export，也不阻断同文档其他记录。
- 无 HITL paused task；人工决定列表为空；未自动 approve/correct/reject。

## 5. 已知差异与局限

### 5.1 TPS7A02 条件差异

- Strict 0.2400，Content 1.0000。
- 数值、单位、类型、身份、证据均正确。
- Strict 失败来自 conditions：当前确定性装配包含 TPS 6.5 节
  `Specified at ...` 表级公共条件，而冻结 Gold 对这些行只记录 row 条件。
- 未删除公共条件，也未修改 Gold；这是条件口径差异，不是数值错误。

### 5.2 TLV702 两条漏提

- 13/15。
- 缺失 2 条为 Electrical Characteristics 中第二组 Input Voltage（2 V /
  5.5 V）；Recommended Operating Conditions 的 2 V / 5.5 V 已提取。
- 后续应做通用表格分段/重复参数组去重，不针对具体文档硬编码。

### 5.3 热缓存耗时

- 四份文档 `cache_status = hit`，`parse_elapsed_ms = 0`。
- 端到端 elapsed：14.029 / 11.159 / 13.762 / 11.279 s，总计 50.229 s。
- 这些是热缓存开发回归耗时，不是冷解析或生产 SLA。

### 5.4 独立泛化局限

- 四份文档是 G7 development set；条件装配、零值和 HITL 修复均在
  同一开发集上验证。
- 因此 67.21% / 98.36% 不能作为独立泛化或生产泛化成绩。
- 早期 G5 hold-out 诊断仍是泛化风险证据；其指标不同且更低。
- Committed error ingestion rate 未做独立人工审计，保持 `not_measured`。

## 6. 仓库完整性、依赖与安全

### 6.1 仓库完整性

- 发布提交前工作区干净；仅包含文档/测试改动，无运行时数据。
- Git 对象库可读取；`git fsck` 仅报告历史 dangling blob，不是当前树损坏。
- 历史冻结 Gold、E0–E6 现场、G5/G6/G7 验收记录未覆盖。
- 已创建并推送 annotated Tag `v2.0.0`；发布状态为 released。

### 6.2 依赖

- Python：3.11.17 验证通过（要求 3.11+）。
- `uv lock --check`：通过。
- `uv pip check`：通过（157 packages compatible）。
- 关键固定版本：Docling 2.151.1、LangGraph 1.2.24、OpenAI 3.57.0、
  Pydantic 2.14.4、PyMuPDF 2.1、pandas 3.1.1、python-dotenv 1.2.4。
- Docling 模型权重外置（约 1.4 GB），由 `docling-models.sha256` 校验，
  不提交。

### 6.3 敏感信息

- 仅 `.env.example` 被跟踪；`.env` 被 `.gitignore` 排除。
- 跟踪文件未发现真实 API key、Bearer token 或 provider 凭据。
- 历史评测报告中存在本机验收绝对路径，属于环境信息，不是凭据；运行时
  不依赖这些路径。
- 私有 PDF、Docling cache、SQLite、exports 和模型权重均不提交。

### 6.4 可复现性

- 依赖由 `uv.lock` 固定。
- 自包含测试不依赖私有 fixture。
- 完整 V2/P0 回归需要按 `FIXTURE_MANIFEST.json` 提供私有 fixture。
- 真实 LLM 运行需要显式 `--confirm-live` 和外部凭据，不能从仓库内复现
  相同模型采样。
- 验收运行使用热缓存；冷缓存耗时不在本报告承诺范围内。
- 验收产物与报告在外部运行根和 `g7_business_loop_acceptance.zip` 中保留。

## 7. 发布检查清单

- [x] README 覆盖项目简介、架构图、目录结构、安装运行、六参数示例、
      真实业务闭环、评测结果和局限。
- [x] 指标口径统一：Before/After 阶段、Evaluator、Gold、Strict/Content、
      Micro/Macro。
- [x] V2/P0 收集范围核对：331 + 47 = 378。
- [x] 最终完整回归执行。
- [x] 无私有 fixture 回归执行。
- [x] Gold 未修改；Agent 主体功能未修改。
- [x] 历史实验未覆盖。
- [x] 创建并推送 annotated Tag `v2.0.0`。
- [x] 敏感信息扫描完成。
- [x] 依赖锁定与兼容性检查完成。
- [x] 最终发布确认。
- [x] 创建 annotated Tag `v2.0.0` 并推送。

## 8. 交付物

```text
README.md
docs/v2/evaluation/G8_RELEASE_REPORT.md
docs/v2/evaluation/G8_TEST_RESULTS.md
docs/v2/evaluation/G7_IMPLEMENTATION_REPORT.md
docs/v2/evaluation/G7_BUSINESS_LOOP_ACCEPTANCE.json
docs/v2/evaluation/G7_ACCEPTANCE_SUMMARY.json
docs/DATA_LAYOUT.md
FIXTURE_MANIFEST.json
pyproject.toml
uv.lock
```

外部验收产物：

```text
/data/data1/sys/jupyter-lab/v2-live-runs/g7-accept-sixparam-20261206T125349Z/
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g7_business_loop_acceptance.zip
```

## 9. 最终状态

```text
Version:          2.0.0
Release state:    released
Tag:              v2.0.0 (annotated)
Final approval:   completed
Subject code:     frozen at release
```
