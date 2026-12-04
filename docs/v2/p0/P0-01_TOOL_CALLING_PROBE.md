# P0-01 — Native Tool Calling Probe Report

**版本：** v0.3\
**状态：** 离线探测与真实在线探测完成；P0-01 PASS\
**阶段：** P0-01 — 原生 Tool Calling 能力探测\
**分支：** `spike/v2-p0-01-tool-calling`

> 本轮先保留离线测试结果，并在用户明确授权后执行一次真实 DeepSeek/Provider 在线探测；未提交 Git，未修改 `.env`。

---

## 1. 目标

验证现有 OpenAI-compatible 客户端和消息层是否具备以下链路：

```text
发送原生 tools 定义
→ 接收 tool_calls
→ 解析 tool name / arguments / call_id
→ 校验白名单与参数 Schema
→ 执行本地只读工具
→ 用 tool_call_id 回填 tool message
→ 模型继续生成最终回答
```

本报告只证明离线消息解析、严格成功判定和本地执行链路，不证明真实 Provider 已支持原生 Tool Calling。

---

## 2. 环境

| 项目 | 实际值 |
|---|---|
| Python | 3.11.17 |
| openai SDK | 3.57.0 |
| langgraph | 1.2.24 |
| langgraph-checkpoint | 4.3.2 |
| pydantic | 2.14.4 |
| python-dotenv | 1.2.4 |
| Provider 类型 | OpenAI-compatible / Volcengine Ark Chat Completions |
| Model ID | `deepseek-v4-1-flash-261017` |
| Endpoint 脱敏 | `https://ark.cn-beijing.volces.com/***` |
| 环境变量名 | `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL` |
| API Key 状态 | 已配置（`api_key_present=true`）；未显示、未记录 |
| `.env` 路径 | 项目根目录 `.env` |
| `.env` Git 状态 | 被 `.gitignore` 忽略；未被 Git 跟踪 |
| 真实 API | **PASS**（2026-12-03，单次在线探测） |

### 2.1 模型兼容性依据

参考官方 Chat Completions 文档：

- `https://www.volcengine.com/docs/82379/1494384`
- 文档描述了原生 `tools` / `tool_calls`、`tool_choice`、`parallel_tool_calls`、`reasoning_effort`、`thinking`、`max_tokens` 与 `finish_reason`。

本轮采用的兼容性策略：

- 使用 `tool_choice="auto"`，不强制调用；
- 使用 `parallel_tool_calls=false`，限制单轮多工具；
- 默认设置 `thinking.type=disabled`，优先走非思考配置，降低无关思考 token；
- `reasoning_effort` 仅在显式配置 `P0_REASONING_EFFORT` 时传入；
- 使用 `max_tokens`，默认 512，可通过 `P0_MAX_TOKENS` 调整；
- `temperature=0.0`；如果模型在思考模式下不生效，以 `thinking.disabled` 保证简单协议探测；
- 明确处理 `finish_reason=stop`、`tool_calls`、`length`、`content_filter`。

**模型特定能力仍未验证。** 官方文档描述的是 API 协议；目标模型是否在真实调用中稳定返回原生 tool_calls，仍需 P0-01 online probe 验证。

---

## 3. 实现方式

### 3.1 工具定义

```json
{
  "type": "function",
  "function": {
    "name": "echo_readonly",
    "description": "返回固定的测试文本，用于验证模型原生 Tool Calling。",
    "parameters": {
      "type": "object",
      "properties": {
        "text": {"type": "string"}
      },
      "required": ["text"],
      "additionalProperties": false
    }
  }
}
```

`echo_readonly`：

- 只根据 Schema 校验后的 `text` 返回合成内容；
- 不访问 PDF、数据库、文件、Shell 或外部网络；
- 白名单只包含 `echo_readonly`。

### 3.2 原生 Tool Calling 流程

`backend/scripts/p0_probe_tool_calling.py` 实现：

1. 构造合成 system/user 消息；
2. 通过 SDK 的 `chat.completions.create(...)` 发送 `tools` 和 `tool_choice="auto"`；
3. 检查 `finish_reason`；
4. 解析原生 `tool_calls` 的 `id`、`function.name`、`function.arguments`；
5. 校验 call_id 非空、同轮唯一、跨轮不重复；
6. 校验 tool type 为 `function`；
7. 校验工具白名单；
8. 使用 Pydantic 校验参数；
9. 执行 `echo_readonly`；
10. 追加 assistant tool_calls 消息；
11. 使用对应 `tool_call_id` 追加 `role=tool` 消息；
12. 再次请求模型；
13. 仅在完整往返成功后返回 `PASS`。

### 3.3 严格 PASS 条件

以下条件必须同时满足：

1. 真实存在原生 `tool_calls`；
2. `tool_call_id` 非空；
3. 同轮 ID 不重复，跨轮不重复；
4. tool type 合法；
5. 工具名在白名单；
6. JSON arguments 解析成功；
7. Pydantic Schema 校验成功；
8. 本地工具执行成功；
9. 已构造正确的 tool message；
10. tool message 已回填，模型后续请求成功；
11. 最终响应非空；
12. 最终 `finish_reason=stop`；
13. 无未处理错误、无预算耗尽。

不满足上述条件时不会返回 PASS。

### 3.4 错误分类

新增/使用的稳定错误码包括：

```text
MALFORMED_RESPONSE
TOOL_CALL_TYPE_INVALID
TOOL_CALL_ID_INVALID
TOOL_CALL_DUPLICATE_ID
TOOL_CALL_INVALID
TOOL_CALL_FINISH_REASON_INVALID
TOOL_NOT_ALLOWED
TOOL_INPUT_INVALID
TOOL_EXECUTION_ERROR
OUTPUT_TRUNCATED
CONTENT_FILTERED
UNEXPECTED_FINISH_REASON
FINAL_RESPONSE_EMPTY
FINAL_RESPONSE_INVALID
NO_TOOL_CALL_OBSERVED
BUDGET_EXHAUSTED
API_ERROR
CONFIG_MISSING_API_KEY
CONFIG_MISSING_MODEL
CONFIG_MISSING_BASE_URL
CONFIG_INVALID_MAX_TOKENS
CONFIG_INVALID_TIMEOUT
```

### 3.5 预算与安全

| 模式 | 最大模型请求/尝试 | 最大工具调用 | API 自动重试 | 超时 |
|---|---:|---:|---:|---:|
| Online | 3 | 2 | 0 | 30 秒 |
| Offline 测试 | 可自定义（默认 15） | 可自定义（默认 12） | 可自定义（默认 2） | 明确设置 |

- API 预算按实际 API 请求尝试次数累计，不只统计成功逻辑轮次。
- 在线模式默认不自动重试。
- 参数 Schema、白名单、工具预算、超时、异常均有防护。
- 无无限循环。

### 3.6 Trace

Trace 分开记录：

- `model_request`：attempts、耗时、finish_reason、prompt/completion tokens；
- `tool_call`：工具名、调用状态、本地工具耗时。

顶层同时记录：

- `api_attempts`；
- `model_latency_ms`；
- `tool_latency_ms`；
- `online_status` / `online_completed`。

---

## 4. 离线测试

执行命令：

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend \
  .venv/bin/python -m pytest -q -p no:cacheprovider \
  backend/tests/p0/test_tool_calling_probe.py
```

实际结果：

```text
26 passed in 0.49s
```

- PASS：26
- FAIL：0
- 未运行真实在线集成测试。
- 未运行 V1 全量测试。
- 未修改既有测试。
- Mock 测试结果不等同于真实 DeepSeek API 结果。

覆盖场景包括：

1. 原生 tool_calls 解析（name / arguments / call_id）；
2. tool message 格式与结果回填；
3. 正常两轮离线 Tool Calling 闭环；
4. 未授权工具拒绝；
5. 非法参数拒绝；
6. 非法 JSON arguments 拒绝；
7. 无 tool_calls；
8. 工具执行异常；
9. 超时后的有限重试；
10. 工具调用预算耗尽；
11. 默认离线不创建网络客户端；
12. online 未确认不执行；
13. 报告脱敏；
14. 工具白名单与 Schema 检查；
15. 最终响应为空不得 PASS；
16. 空 tool_call_id 不得 PASS；
17. 重复 tool_call_id 不得 PASS；
18. 非法 tool type；
19. finish_reason=length 分类为 OUTPUT_TRUNCATED；
20. API 请求总预算按实际尝试次数生效；
21. 模型耗时与工具耗时独立；
22. 缺少在线配置不发送请求；
23. online 无 tool_calls 退出码非零；
24. 请求参数包含 tools/tool_choice/thinking/max_tokens 等兼容字段；
25. 完整往返成功才 PASS；
26. malformed response 明确报错。

### 4.1 离线脚本运行

执行命令：

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend \
  .venv/bin/python backend/scripts/p0_probe_tool_calling.py
```

实际摘要：

```text
mode=offline
status=PASS
online_status=NOT_RUN
finish_reasons=["tool_calls", "stop"]
api_attempts=2
tool_call_count=1
tool_call_id=call_offline_1
tool_name=echo_readonly
final_content=offline probe complete
```

离线结果只说明：

- tool_calls 消息结构可被解析；
- tool_call_id 可关联；
- 参数可通过 Schema；
- 本地工具可执行；
- tool message 可回填；
- 模型后续回合可生成最终回答。

**不说明真实 Provider 支持 Tool Calling。**

---

## 5. 真实 API 验证

### 5.1 执行信息

执行命令：

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend \
  .venv/bin/python \
  backend/scripts/p0_probe_tool_calling.py \
  --online --confirm-online
```

| 项目 | 实际结果 |
|---|---|
| 是否真实发送 API 请求 | 是 |
| 实际模型 | `deepseek-v4-1-flash-261017` |
| 脱敏 Endpoint | `https://ark.cn-beijing.volces.com/***` |
| 实际 API 请求尝试 | 2 |
| 允许最大请求尝试 | 3 |
| 实际工具调用 | 1 |
| 允许最大工具调用 | 2 |
| API 自动重试 | 0 |
| 请求超时 | 30 秒 |
| 在线状态 | `COMPLETED` |
| 最终状态 | `PASS` |

### 5.2 Tool Calling 结果

| 检查项 | 实际结果 |
|---|---|
| 原生 `tool_calls` | 已返回 |
| 工具名称 | `echo_readonly` |
| tool_call_id | `call_00_9axl9qygmcjuacn235qgw449` |
| arguments | `{"text": "p0-01 synthetic probe"}` |
| 参数 Schema | 通过 |
| Python 工具执行 | 成功 |
| Tool Message 构造 | 成功 |
| tool_call_id 回填 | 成功 |
| 模型续写 | 成功 |
| 最终 finish_reason | `stop` |
| 最终回答非空 | 是 |

最终回答（合成探测内容）：

```text
The tool returned:

{"ok": true, "tool": "echo_readonly", "text": "p0-01 synthetic probe"}

Exact returned text: `p0-01 synthetic probe`
```

### 5.3 性能与 Token

| 指标 | 实际值 |
|---|---:|
| Prompt Tokens | 733 |
| Completion Tokens | 88 |
| Total Tokens | 821 |
| 模型请求总耗时 | 2066.68 ms |
| 工具执行总耗时 | 0.02 ms |
| API 请求次数 | 2 |
| 估算费用 | `cost_not_calculated` |

Trace 明细：

| 步骤 | finish_reason | 耗时 | tokens |
|---|---|---:|---:|
| model_request 1 | `tool_calls` | 1121.61 ms | prompt 327 / completion 43 |
| tool_call `echo_readonly` | `ok` | 0.02 ms | — |
| model_request 2 | `stop` | 945.07 ms | prompt 406 / completion 45 |

未使用可核验价格表，因此不计算或虚构费用。

### 5.4 错误分析

本次在线探测：

- `errors` 为空；
- 未出现 `NO_TOOL_CALL_OBSERVED`；
- 未出现 `OUTPUT_TRUNCATED`；
- 未出现非法 tool_call_id、重复 ID、非法参数、未授权工具或工具执行异常；
- 未超出请求/工具预算。

### 5.5 验收判定

| 验收条件 | 结果 |
|---|---|
| Provider 接受原生 tools 请求 | PASS |
| 模型实际返回 tool_calls | PASS |
| tool_call_id、工具名、参数有效 | PASS |
| Python 成功执行 `echo_readonly` | PASS |
| 工具结果通过标准 tool message 回填 | PASS |
| 模型收到工具结果后继续生成 | PASS |
| 最终响应正常结束 | PASS |
| 未超出请求/工具预算 | PASS |

**P0-01 本次在线探测判定：PASS。**

说明：该结论仅说明当前模型端点通过了 P0-01 原生 Tool Calling 协议探测，不代表 Datasheet Agent E2E 已通过，也不代表六参数提参质量已通过。

---

## 6. 在线结果边界与后续限制

本次在线探测只使用：

- 合成字符串；
- `echo_readonly`；
- 合成 tool message；
- 最多 3 次实际 API 请求、最多 2 次工具调用的预算。

未使用：

- 真实 Datasheet；
- Gold；
- 客户数据；
- 业务数据库；
- 其他工具。

后续 P0-02+ 仍需验证：

- 实际文档索引与工具读取；
- 多记录提取；
- 统一 Validator / evaluate；
- HITL / Quality Gate；
- Checkpoint / 幂等；
- 六参数质量评估。

在线失败处理策略保持不变：

- 记录 `NO_TOOL_CALL_OBSERVED`、`OUTPUT_TRUNCATED` 或具体错误码；
- 不用固定 Python 链替代；
- 不声称 Provider 支持；
- 回到架构评审决定模型/端点或 AD-03 修订。

---

## 7. 技术结论

基于实际离线测试和一次真实在线探测：

1. 原生 tools/tool_calls 消息解析链路已通过离线测试；
2. 严格 PASS 条件、tool_call_id 唯一性、空 ID、重复 ID、tool type、异常响应分类已覆盖；
3. 工具白名单、Schema、本地执行、tool message 回填链路已通过离线测试；
4. 超时重试、实际 API 尝试预算、工具/模型耗时分离已覆盖；
5. 目标模型 `deepseek-v4-1-flash-261017` 本次实际返回了原生 tool_calls；
6. 工具结果按 `tool_call_id` 回填后，模型成功继续生成最终回答；
7. 本次在线请求未超出预算。

**当前可以下结论：**

> 当前模型端点通过了 P0-01 原生 Tool Calling 协议验证；离线消息解析、严格判定、本地执行和回填链路也已通过。

**仍不能下结论：**

- 不能据此宣称 Datasheet Agent E2E 已通过；
- 不能据此宣称六参数提参质量已通过；
- 不能据此宣称 HITL、Quality Gate、Checkpoint、幂等入库已完成。

---

## 8. 文件变更

修改：

- `backend/scripts/p0_probe_tool_calling.py`
- `backend/tests/p0/test_tool_calling_probe.py`
- `docs/v2/p0/P0-01_TOOL_CALLING_PROBE.md`

未修改：

- `.env`
- `.gitignore`
- `docs/v2/PRD.md`
- `docs/v2/SCOPE.md`
- `docs/v2/ARCHITECTURE.md`
- `docs/v2/ROADMAP.md`
- `docs/v2/PHASE_0.7_DESIGN_FREEZE_REVIEW.md`
- V1 生产代码、V1 测试、依赖、冻结 Gold

Git：

- 当前分支 `spike/v2-p0-01-tool-calling`；
- 未执行 `git add`、`commit`、`push`、`merge`、`rebase`、`reset`、`clean`、`stash`、`switch`、`checkout`。
