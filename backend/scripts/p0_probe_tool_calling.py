"""P0-01 native Tool Calling probe.

Default mode is fully offline and must not create a network client.
Online mode is opt-in only and requires both --online and --confirm-online.

The probe validates the native tools/tool_calls protocol with one read-only
synthetic tool. It does not read Datasheets, databases, or business files.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable
from urllib.parse import urlparse

from dotenv import load_dotenv
from openai import OpenAI
from pydantic import BaseModel, ConfigDict, ValidationError


PROJECT_ROOT = Path(__file__).resolve().parents[2]

TOOL_NAME = "echo_readonly"

ECHO_TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": TOOL_NAME,
        "description": (
            "返回固定的测试文本，用于验证模型原生 Tool Calling。"
            "不访问文件、数据库、网络或业务系统。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
            },
            "required": ["text"],
            "additionalProperties": False,
        },
    },
}

TOOL_WHITELIST = {TOOL_NAME}


class EchoReadonlyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


class ProbeError(RuntimeError):
    """Sanitized probe error with a stable code."""

    def __init__(
        self,
        code: str,
        detail: str = "",
        *,
        attempts: int = 0,
        duration_ms: float = 0.0,
    ):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail or code
        self.attempts = attempts
        self.duration_ms = duration_ms


@dataclass(frozen=True)
class ProbeConfig:
    mode: str
    endpoint: str
    model: str
    api_key_present: bool
    timeout_seconds: float = 30.0
    max_api_attempts: int = 1
    max_llm_requests: int = 3
    max_tool_calls: int = 2
    max_tokens: int = 512
    temperature: float = 0.0
    thinking_mode: str | None = "disabled"
    reasoning_effort: str | None = None
    parallel_tool_calls: bool | None = False

    @property
    def endpoint_display(self) -> str:
        return mask_endpoint(self.endpoint)


@dataclass
class ToolCall:
    call_id: str
    name: str
    arguments: dict[str, Any]
    arguments_text: str


@dataclass
class ProbeResult:
    mode: str
    status: str
    endpoint_display: str
    model: str
    api_key_present: bool
    finish_reasons: list[str] = field(default_factory=list)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    tool_messages: list[dict[str, Any]] = field(default_factory=list)
    final_content: str = ""
    usage: dict[str, int] = field(default_factory=dict)
    trace: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    checks: dict[str, bool] = field(default_factory=dict)
    online_status: str = "NOT_RUN"
    online_completed: bool = False
    api_attempts: int = 0
    model_latency_ms: float = 0.0
    tool_latency_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "status": self.status,
            "online_status": self.online_status,
            "online_completed": self.online_completed,
            "endpoint_display": self.endpoint_display,
            "model": self.model,
            "api_key_present": self.api_key_present,
            "api_attempts": self.api_attempts,
            "model_latency_ms": self.model_latency_ms,
            "tool_latency_ms": self.tool_latency_ms,
            "finish_reasons": list(self.finish_reasons),
            "tool_calls": list(self.tool_calls),
            "tool_messages": list(self.tool_messages),
            "final_content": self.final_content,
            "usage": dict(self.usage),
            "trace": list(self.trace),
            "errors": list(self.errors),
            "checks": dict(self.checks),
        }


def mask_endpoint(endpoint: str) -> str:
    """Return a safe endpoint display without path/query/credentials."""

    parsed = urlparse(str(endpoint or ""))
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return f"{parsed.scheme}://{parsed.hostname or '***'}/***"
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}/***"
    return "offline://synthetic"


def _get(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def _validate_response(response: Any) -> tuple[Any, Any]:
    choices = _get(response, "choices", None)

    if not isinstance(choices, (list, tuple)) or not choices:
        raise ProbeError("MALFORMED_RESPONSE", "response has no choices")

    choice = choices[0]
    message = _get(choice, "message", None)

    if message is None:
        raise ProbeError("MALFORMED_RESPONSE", "choice has no message")

    return choice, message


def _usage_dict(response: Any) -> dict[str, int]:
    usage = _get(response, "usage", None)
    return {
        "prompt_tokens": int(_get(usage, "prompt_tokens", 0) or 0),
        "completion_tokens": int(_get(usage, "completion_tokens", 0) or 0),
    }


def _message_content(response: Any) -> str:
    _, message = _validate_response(response)
    return str(_get(message, "content", "") or "")


def _finish_reason(response: Any) -> str:
    choice, _ = _validate_response(response)
    return str(_get(choice, "finish_reason", "") or "")


def _raw_tool_calls(response: Any) -> list[Any]:
    _, message = _validate_response(response)
    calls = _get(message, "tool_calls", None) or []
    if not isinstance(calls, (list, tuple)):
        raise ProbeError("MALFORMED_RESPONSE", "tool_calls is not a list")
    return list(calls)


def _serialize_tool_call(call: Any) -> dict[str, Any]:
    function = _get(call, "function", None)
    arguments = _get(function, "arguments", "{}")
    if not isinstance(arguments, str):
        arguments = json.dumps(arguments, ensure_ascii=False)
    return {
        "id": str(_get(call, "id", "") or ""),
        "type": "function",
        "function": {
            "name": str(_get(function, "name", "") or ""),
            "arguments": arguments,
        },
    }


def normalize_tool_calls(
    response: Any,
    *,
    seen_ids: set[str] | None = None,
) -> list[ToolCall]:
    """Parse native tool calls and validate IDs, type and JSON arguments."""

    result: list[ToolCall] = []
    seen_ids = set() if seen_ids is None else seen_ids
    local_ids: set[str] = set()

    for raw in _raw_tool_calls(response):
        call_id = str(_get(raw, "id", "") or "").strip()
        call_type = str(_get(raw, "type", "") or "")
        function = _get(raw, "function", None)
        name = str(_get(function, "name", "") or "")
        arguments_text = _get(function, "arguments", "{}")

        if call_type != "function":
            raise ProbeError(
                "TOOL_CALL_TYPE_INVALID",
                f"tool call {call_id or '<empty>'} has unsupported type",
            )

        if not call_id:
            raise ProbeError("TOOL_CALL_ID_INVALID", "tool call id is empty")

        if call_id in local_ids or call_id in seen_ids:
            raise ProbeError(
                "TOOL_CALL_DUPLICATE_ID",
                f"duplicate tool call id: {call_id}",
            )

        if not name:
            raise ProbeError(
                "TOOL_CALL_INVALID",
                f"tool call {call_id} has no function name",
            )

        if not isinstance(arguments_text, str):
            arguments_text = json.dumps(arguments_text, ensure_ascii=False)

        try:
            arguments = json.loads(arguments_text)
        except (TypeError, ValueError) as exc:
            raise ProbeError(
                "TOOL_INPUT_INVALID",
                f"tool call {call_id} arguments are not valid JSON: "
                f"{type(exc).__name__}",
            ) from exc

        if not isinstance(arguments, dict):
            raise ProbeError(
                "TOOL_INPUT_INVALID",
                f"tool call {call_id} arguments must be an object",
            )

        local_ids.add(call_id)
        result.append(
            ToolCall(
                call_id=call_id,
                name=name,
                arguments=arguments,
                arguments_text=arguments_text,
            )
        )

    seen_ids.update(local_ids)
    return result


def execute_tool(
    name: str,
    arguments: dict[str, Any],
    *,
    handlers: dict[str, Callable[[dict[str, Any]], Any]] | None = None,
) -> Any:
    """Validate and execute a whitelisted read-only tool."""

    if name not in TOOL_WHITELIST:
        raise ProbeError("TOOL_NOT_ALLOWED", f"tool {name!r} is not allowed")

    try:
        parsed = EchoReadonlyArgs.model_validate(arguments)
    except ValidationError as exc:
        raise ProbeError(
            "TOOL_INPUT_INVALID",
            f"tool {name!r} arguments failed schema validation: "
            f"{exc.error_count()} error(s)",
        ) from exc

    if handlers and name in handlers:
        return handlers[name](parsed.model_dump())

    return {
        "ok": True,
        "tool": name,
        "text": parsed.text,
    }


def build_assistant_message(response: Any) -> dict[str, Any]:
    """Build the assistant message that must precede tool messages."""

    _, message = _validate_response(response)
    payload: dict[str, Any] = {
        "role": "assistant",
        "content": _get(message, "content", None),
    }
    calls = [_serialize_tool_call(call) for call in _raw_tool_calls(response)]
    if calls:
        payload["tool_calls"] = calls
    return payload


def build_tool_message(call_id: str, result: Any) -> dict[str, Any]:
    """Build a native OpenAI-compatible tool message."""

    return {
        "role": "tool",
        "tool_call_id": call_id,
        "content": json.dumps(result, ensure_ascii=False),
    }


def _retryable(exc: Exception) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    return type(exc).__name__ in {
        "APITimeoutError",
        "APIConnectionError",
        "RateLimitError",
        "InternalServerError",
    }


def _request_with_retry(
    client: Any,
    config: ProbeConfig,
    *,
    messages: list[dict[str, Any]],
    remaining_attempts: int,
) -> tuple[Any, int, float]:
    """Make a model request, counting every actual API attempt."""

    last_exc: Exception | None = None
    max_attempts = max(1, min(config.max_api_attempts, remaining_attempts))
    started = time.perf_counter()
    attempts = 0

    extra_body: dict[str, Any] = {}
    if config.thinking_mode:
        extra_body["thinking"] = {"type": config.thinking_mode}
    if config.reasoning_effort:
        extra_body["reasoning_effort"] = config.reasoning_effort

    for attempt in range(1, max_attempts + 1):
        attempts = attempt
        try:
            kwargs: dict[str, Any] = {
                "model": config.model,
                "messages": messages,
                "tools": [ECHO_TOOL_SCHEMA],
                "tool_choice": "auto",
                "max_tokens": config.max_tokens,
                "temperature": config.temperature,
                "timeout": config.timeout_seconds,
            }
            if config.parallel_tool_calls is not None:
                kwargs["parallel_tool_calls"] = config.parallel_tool_calls
            if extra_body:
                kwargs["extra_body"] = dict(extra_body)

            response = client.chat.completions.create(**kwargs)
            elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
            return response, attempts, elapsed_ms
        except Exception as exc:  # noqa: BLE001 - probe boundary
            last_exc = exc
            if attempt >= max_attempts or not _retryable(exc):
                break

    elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
    name = type(last_exc).__name__ if last_exc else "UnknownError"
    raise ProbeError(
        "API_ERROR",
        f"model request failed: {name}",
        attempts=attempts,
        duration_ms=elapsed_ms,
    )


def _checks(
    *,
    tools_request_accepted: bool,
    tool_calls_observed: bool,
    tool_call_ids_valid: bool,
    arguments_parsed: bool,
    local_tool_executed: bool,
    tool_messages_constructed: bool,
    followup_response_observed: bool,
    final_response_observed: bool,
    final_finish_reason_stop: bool,
    no_errors: bool,
) -> dict[str, bool]:
    return {
        "tools_request_accepted": tools_request_accepted,
        "tool_calls_observed": tool_calls_observed,
        "tool_call_ids_valid": tool_call_ids_valid,
        "arguments_parsed": arguments_parsed,
        "local_tool_executed": local_tool_executed,
        "tool_messages_constructed": tool_messages_constructed,
        "followup_response_observed": followup_response_observed,
        "final_response_observed": final_response_observed,
        "final_finish_reason_stop": final_finish_reason_stop,
        "no_errors": no_errors,
    }


def _result(
    config: ProbeConfig,
    status: str,
    *,
    finish_reasons: list[str],
    tool_calls: list[dict[str, Any]],
    tool_messages: list[dict[str, Any]],
    final_content: str = "",
    usage: dict[str, int] | None = None,
    trace: list[dict[str, Any]] | None = None,
    errors: list[str] | None = None,
    checks: dict[str, bool] | None = None,
    api_attempts: int = 0,
    model_latency_ms: float = 0.0,
    tool_latency_ms: float = 0.0,
) -> ProbeResult:
    online = config.mode == "online"
    passed = status == "PASS"
    return ProbeResult(
        mode=config.mode,
        status=status,
        endpoint_display=config.endpoint_display,
        model=config.model,
        api_key_present=config.api_key_present,
        finish_reasons=finish_reasons,
        tool_calls=tool_calls,
        tool_messages=tool_messages,
        final_content=final_content,
        usage=usage or {"prompt_tokens": 0, "completion_tokens": 0},
        trace=trace or [],
        errors=errors or [],
        checks=checks or {},
        online_status=(
            "NOT_RUN"
            if not online
            else ("COMPLETED" if passed else "FAILED")
        ),
        online_completed=bool(online and passed),
        api_attempts=api_attempts,
        model_latency_ms=model_latency_ms,
        tool_latency_ms=tool_latency_ms,
    )


def _base_checks(
    *,
    tools_request_accepted: bool = False,
    tool_calls_observed: bool = False,
    tool_call_ids_valid: bool = False,
    arguments_parsed: bool = False,
    local_tool_executed: bool = False,
    tool_messages_constructed: bool = False,
    followup_response_observed: bool = False,
    final_response_observed: bool = False,
    final_finish_reason_stop: bool = False,
    no_errors: bool = False,
) -> dict[str, bool]:
    return _checks(
        tools_request_accepted=tools_request_accepted,
        tool_calls_observed=tool_calls_observed,
        tool_call_ids_valid=tool_call_ids_valid,
        arguments_parsed=arguments_parsed,
        local_tool_executed=local_tool_executed,
        tool_messages_constructed=tool_messages_constructed,
        followup_response_observed=followup_response_observed,
        final_response_observed=final_response_observed,
        final_finish_reason_stop=final_finish_reason_stop,
        no_errors=no_errors,
    )


def run_tool_calling_probe(
    client: Any,
    config: ProbeConfig,
    *,
    messages: list[dict[str, Any]] | None = None,
    tool_handlers: dict[str, Callable[[dict[str, Any]], Any]] | None = None,
) -> ProbeResult:
    """Run one bounded native Tool Calling loop."""

    messages = list(messages or [
        {
            "role": "system",
            "content": (
                "You are a tool-calling protocol probe. "
                "Use echo_readonly when asked to verify native tools."
            ),
        },
        {
            "role": "user",
            "content": (
                "Call echo_readonly with text='p0-01 synthetic probe', "
                "then report the exact returned text."
            ),
        },
    ])

    finish_reasons: list[str] = []
    tool_calls_log: list[dict[str, Any]] = []
    tool_messages: list[dict[str, Any]] = []
    trace: list[dict[str, Any]] = []
    errors: list[str] = []
    usage_total = {"prompt_tokens": 0, "completion_tokens": 0}
    seen_call_ids: set[str] = set()
    api_attempts = 0
    model_latency_ms = 0.0
    tool_latency_ms = 0.0
    tool_call_ids_valid = True

    while api_attempts < config.max_llm_requests:
        remaining = config.max_llm_requests - api_attempts

        try:
            response, attempts, request_duration = _request_with_retry(
                client,
                config,
                messages=messages,
                remaining_attempts=remaining,
            )
        except ProbeError as exc:
            api_attempts += exc.attempts or remaining
            model_latency_ms += exc.duration_ms
            errors.append(exc.code)
            trace.append({
                "kind": "model_request",
                "status": exc.code,
                "attempts": exc.attempts,
                "duration_ms": exc.duration_ms,
            })
            return _result(
                config,
                exc.code,
                finish_reasons=finish_reasons,
                tool_calls=tool_calls_log,
                tool_messages=tool_messages,
                usage=usage_total,
                trace=trace,
                errors=errors,
                checks=_base_checks(
                    tools_request_accepted=api_attempts > 0,
                    tool_calls_observed=bool(tool_calls_log),
                    tool_call_ids_valid=tool_call_ids_valid,
                    arguments_parsed=bool(tool_calls_log),
                    local_tool_executed=bool(tool_messages),
                    tool_messages_constructed=bool(tool_messages),
                    followup_response_observed=False,
                    final_response_observed=False,
                    final_finish_reason_stop=False,
                    no_errors=False,
                ),
                api_attempts=api_attempts,
                model_latency_ms=model_latency_ms,
                tool_latency_ms=tool_latency_ms,
            )

        api_attempts += attempts
        model_latency_ms += request_duration

        try:
            _validate_response(response)
            finish_reason = _finish_reason(response)
        except ProbeError as exc:
            errors.append(exc.code)
            trace.append({
                "kind": "model_request",
                "status": exc.code,
                "attempts": attempts,
                "duration_ms": request_duration,
            })
            return _result(
                config,
                exc.code,
                finish_reasons=finish_reasons,
                tool_calls=tool_calls_log,
                tool_messages=tool_messages,
                usage=usage_total,
                trace=trace,
                errors=errors,
                checks=_base_checks(
                    tools_request_accepted=True,
                    no_errors=False,
                ),
                api_attempts=api_attempts,
                model_latency_ms=model_latency_ms,
                tool_latency_ms=tool_latency_ms,
            )

        finish_reasons.append(finish_reason)
        request_usage = _usage_dict(response)
        usage_total["prompt_tokens"] += request_usage["prompt_tokens"]
        usage_total["completion_tokens"] += request_usage["completion_tokens"]
        trace.append({
            "kind": "model_request",
            "status": "ok",
            "attempts": attempts,
            "duration_ms": request_duration,
            "finish_reason": finish_reason,
            "prompt_tokens": request_usage["prompt_tokens"],
            "completion_tokens": request_usage["completion_tokens"],
        })

        if finish_reason == "length":
            errors.append("OUTPUT_TRUNCATED")
            return _result(
                config,
                "OUTPUT_TRUNCATED",
                finish_reasons=finish_reasons,
                tool_calls=tool_calls_log,
                tool_messages=tool_messages,
                usage=usage_total,
                trace=trace,
                errors=errors,
                checks=_base_checks(
                    tools_request_accepted=True,
                    tool_calls_observed=bool(tool_calls_log),
                    tool_call_ids_valid=tool_call_ids_valid,
                    arguments_parsed=bool(tool_calls_log),
                    local_tool_executed=bool(tool_messages),
                    tool_messages_constructed=bool(tool_messages),
                    followup_response_observed=False,
                    final_response_observed=False,
                    final_finish_reason_stop=False,
                    no_errors=False,
                ),
                api_attempts=api_attempts,
                model_latency_ms=model_latency_ms,
                tool_latency_ms=tool_latency_ms,
            )

        if finish_reason == "content_filter":
            errors.append("CONTENT_FILTERED")
            return _result(
                config,
                "CONTENT_FILTERED",
                finish_reasons=finish_reasons,
                tool_calls=tool_calls_log,
                tool_messages=tool_messages,
                usage=usage_total,
                trace=trace,
                errors=errors,
                checks=_base_checks(
                    tools_request_accepted=True,
                    tool_calls_observed=bool(tool_calls_log),
                    tool_call_ids_valid=tool_call_ids_valid,
                    arguments_parsed=bool(tool_calls_log),
                    local_tool_executed=bool(tool_messages),
                    tool_messages_constructed=bool(tool_messages),
                    followup_response_observed=False,
                    final_response_observed=False,
                    final_finish_reason_stop=False,
                    no_errors=False,
                ),
                api_attempts=api_attempts,
                model_latency_ms=model_latency_ms,
                tool_latency_ms=tool_latency_ms,
            )

        try:
            calls = normalize_tool_calls(
                response,
                seen_ids=seen_call_ids,
            )
        except ProbeError as exc:
            errors.append(exc.code)
            tool_call_ids_valid = False
            return _result(
                config,
                exc.code,
                finish_reasons=finish_reasons,
                tool_calls=tool_calls_log,
                tool_messages=tool_messages,
                usage=usage_total,
                trace=trace,
                errors=errors,
                checks=_base_checks(
                    tools_request_accepted=True,
                    tool_calls_observed=True,
                    tool_call_ids_valid=False,
                    arguments_parsed=False,
                    local_tool_executed=bool(tool_messages),
                    tool_messages_constructed=bool(tool_messages),
                    followup_response_observed=False,
                    final_response_observed=False,
                    final_finish_reason_stop=False,
                    no_errors=False,
                ),
                api_attempts=api_attempts,
                model_latency_ms=model_latency_ms,
                tool_latency_ms=tool_latency_ms,
            )

        if not calls:
            final = _message_content(response)

            if finish_reason != "stop":
                errors.append("UNEXPECTED_FINISH_REASON")
                return _result(
                    config,
                    "UNEXPECTED_FINISH_REASON",
                    finish_reasons=finish_reasons,
                    tool_calls=tool_calls_log,
                    tool_messages=tool_messages,
                    final_content=final,
                    usage=usage_total,
                    trace=trace,
                    errors=errors,
                    checks=_base_checks(
                        tools_request_accepted=True,
                        tool_calls_observed=bool(tool_calls_log),
                        tool_call_ids_valid=tool_call_ids_valid,
                        arguments_parsed=bool(tool_calls_log),
                        local_tool_executed=bool(tool_messages),
                        tool_messages_constructed=bool(tool_messages),
                        followup_response_observed=False,
                        final_response_observed=bool(final.strip()),
                        final_finish_reason_stop=False,
                        no_errors=False,
                    ),
                    api_attempts=api_attempts,
                    model_latency_ms=model_latency_ms,
                    tool_latency_ms=tool_latency_ms,
                )

            if not tool_calls_log:
                return _result(
                    config,
                    "NO_TOOL_CALL_OBSERVED",
                    finish_reasons=finish_reasons,
                    tool_calls=tool_calls_log,
                    tool_messages=tool_messages,
                    final_content=final,
                    usage=usage_total,
                    trace=trace,
                    errors=errors,
                    checks=_base_checks(
                        tools_request_accepted=True,
                        tool_calls_observed=False,
                        tool_call_ids_valid=True,
                        arguments_parsed=False,
                        local_tool_executed=False,
                        tool_messages_constructed=False,
                        followup_response_observed=False,
                        final_response_observed=bool(final.strip()),
                        final_finish_reason_stop=True,
                        no_errors=True,
                    ),
                    api_attempts=api_attempts,
                    model_latency_ms=model_latency_ms,
                    tool_latency_ms=tool_latency_ms,
                )

            if not final.strip():
                errors.append("FINAL_RESPONSE_EMPTY")
                return _result(
                    config,
                    "FINAL_RESPONSE_EMPTY",
                    finish_reasons=finish_reasons,
                    tool_calls=tool_calls_log,
                    tool_messages=tool_messages,
                    final_content=final,
                    usage=usage_total,
                    trace=trace,
                    errors=errors,
                    checks=_base_checks(
                        tools_request_accepted=True,
                        tool_calls_observed=True,
                        tool_call_ids_valid=tool_call_ids_valid,
                        arguments_parsed=True,
                        local_tool_executed=bool(tool_messages),
                        tool_messages_constructed=bool(tool_messages),
                        followup_response_observed=True,
                        final_response_observed=False,
                        final_finish_reason_stop=True,
                        no_errors=False,
                    ),
                    api_attempts=api_attempts,
                    model_latency_ms=model_latency_ms,
                    tool_latency_ms=tool_latency_ms,
                )

            complete_roundtrip = bool(
                tool_calls_log
                and tool_messages
                and tool_call_ids_valid
                and final.strip()
                and finish_reason == "stop"
                and not errors
            )
            return _result(
                config,
                "PASS" if complete_roundtrip else "FINAL_RESPONSE_INVALID",
                finish_reasons=finish_reasons,
                tool_calls=tool_calls_log,
                tool_messages=tool_messages,
                final_content=final,
                usage=usage_total,
                trace=trace,
                errors=errors if complete_roundtrip else [*errors, "FINAL_RESPONSE_INVALID"],
                checks=_base_checks(
                    tools_request_accepted=True,
                    tool_calls_observed=True,
                    tool_call_ids_valid=tool_call_ids_valid,
                    arguments_parsed=True,
                    local_tool_executed=bool(tool_messages),
                    tool_messages_constructed=bool(tool_messages),
                    followup_response_observed=True,
                    final_response_observed=bool(final.strip()),
                    final_finish_reason_stop=True,
                    no_errors=complete_roundtrip,
                ),
                api_attempts=api_attempts,
                model_latency_ms=model_latency_ms,
                tool_latency_ms=tool_latency_ms,
            )

        if finish_reason != "tool_calls":
            errors.append("TOOL_CALL_FINISH_REASON_INVALID")
            return _result(
                config,
                "TOOL_CALL_FINISH_REASON_INVALID",
                finish_reasons=finish_reasons,
                tool_calls=tool_calls_log,
                tool_messages=tool_messages,
                usage=usage_total,
                trace=trace,
                errors=errors,
                checks=_base_checks(
                    tools_request_accepted=True,
                    tool_calls_observed=True,
                    tool_call_ids_valid=tool_call_ids_valid,
                    arguments_parsed=True,
                    local_tool_executed=False,
                    tool_messages_constructed=False,
                    followup_response_observed=False,
                    final_response_observed=False,
                    final_finish_reason_stop=False,
                    no_errors=False,
                ),
                api_attempts=api_attempts,
                model_latency_ms=model_latency_ms,
                tool_latency_ms=tool_latency_ms,
            )

        messages.append(build_assistant_message(response))

        for call in calls:
            if len(tool_calls_log) >= config.max_tool_calls:
                errors.append("BUDGET_EXHAUSTED")
                return _result(
                    config,
                    "BUDGET_EXHAUSTED",
                    finish_reasons=finish_reasons,
                    tool_calls=tool_calls_log,
                    tool_messages=tool_messages,
                    usage=usage_total,
                    trace=trace,
                    errors=errors,
                    checks=_base_checks(
                        tools_request_accepted=True,
                        tool_calls_observed=True,
                        tool_call_ids_valid=tool_call_ids_valid,
                        arguments_parsed=True,
                        local_tool_executed=bool(tool_messages),
                        tool_messages_constructed=bool(tool_messages),
                        followup_response_observed=False,
                        final_response_observed=False,
                        final_finish_reason_stop=False,
                        no_errors=False,
                    ),
                    api_attempts=api_attempts,
                    model_latency_ms=model_latency_ms,
                    tool_latency_ms=tool_latency_ms,
                )

            call_record = {
                "call_id": call.call_id,
                "name": call.name,
                "arguments": call.arguments,
            }
            tool_calls_log.append(call_record)

            tool_started = time.perf_counter()
            try:
                tool_result = execute_tool(
                    call.name,
                    call.arguments,
                    handlers=tool_handlers,
                )
            except ProbeError as exc:
                duration = round((time.perf_counter() - tool_started) * 1000, 2)
                tool_latency_ms += duration
                trace.append({
                    "kind": "tool_call",
                    "call_id": call.call_id,
                    "name": call.name,
                    "status": exc.code,
                    "duration_ms": duration,
                })
                errors.append(exc.code)
                return _result(
                    config,
                    exc.code,
                    finish_reasons=finish_reasons,
                    tool_calls=tool_calls_log,
                    tool_messages=tool_messages,
                    usage=usage_total,
                    trace=trace,
                    errors=errors,
                    checks=_base_checks(
                        tools_request_accepted=True,
                        tool_calls_observed=True,
                        tool_call_ids_valid=tool_call_ids_valid,
                        arguments_parsed=True,
                        local_tool_executed=False,
                        tool_messages_constructed=False,
                        followup_response_observed=False,
                        final_response_observed=False,
                        final_finish_reason_stop=False,
                        no_errors=False,
                    ),
                    api_attempts=api_attempts,
                    model_latency_ms=model_latency_ms,
                    tool_latency_ms=tool_latency_ms,
                )
            except Exception:  # noqa: BLE001 - probe boundary
                duration = round((time.perf_counter() - tool_started) * 1000, 2)
                tool_latency_ms += duration
                trace.append({
                    "kind": "tool_call",
                    "call_id": call.call_id,
                    "name": call.name,
                    "status": "TOOL_EXECUTION_ERROR",
                    "duration_ms": duration,
                })
                errors.append("TOOL_EXECUTION_ERROR")
                return _result(
                    config,
                    "TOOL_EXECUTION_ERROR",
                    finish_reasons=finish_reasons,
                    tool_calls=tool_calls_log,
                    tool_messages=tool_messages,
                    usage=usage_total,
                    trace=trace,
                    errors=errors,
                    checks=_base_checks(
                        tools_request_accepted=True,
                        tool_calls_observed=True,
                        tool_call_ids_valid=tool_call_ids_valid,
                        arguments_parsed=True,
                        local_tool_executed=False,
                        tool_messages_constructed=False,
                        followup_response_observed=False,
                        final_response_observed=False,
                        final_finish_reason_stop=False,
                        no_errors=False,
                    ),
                    api_attempts=api_attempts,
                    model_latency_ms=model_latency_ms,
                    tool_latency_ms=tool_latency_ms,
                )

            duration = round((time.perf_counter() - tool_started) * 1000, 2)
            tool_latency_ms += duration
            tool_message = build_tool_message(call.call_id, tool_result)
            tool_messages.append(tool_message)
            messages.append(tool_message)
            trace.append({
                "kind": "tool_call",
                "call_id": call.call_id,
                "name": call.name,
                "status": "ok",
                "duration_ms": duration,
            })

    errors.append("BUDGET_EXHAUSTED")
    return _result(
        config,
        "BUDGET_EXHAUSTED",
        finish_reasons=finish_reasons,
        tool_calls=tool_calls_log,
        tool_messages=tool_messages,
        usage=usage_total,
        trace=trace,
        errors=errors,
        checks=_base_checks(
            tools_request_accepted=bool(api_attempts),
            tool_calls_observed=bool(tool_calls_log),
            tool_call_ids_valid=tool_call_ids_valid,
            arguments_parsed=bool(tool_calls_log),
            local_tool_executed=bool(tool_messages),
            tool_messages_constructed=bool(tool_messages),
            followup_response_observed=False,
            final_response_observed=False,
            final_finish_reason_stop=False,
            no_errors=False,
        ),
        api_attempts=api_attempts,
        model_latency_ms=model_latency_ms,
        tool_latency_ms=tool_latency_ms,
    )


# ---------------------------------------------------------------------------
# Offline synthetic client
# ---------------------------------------------------------------------------


class ScriptedCompletions:
    """Minimal offline stand-in for chat.completions.create."""

    def __init__(self, responses: list[Any]):
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if not self.responses:
            raise RuntimeError("no scripted response left")
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class ScriptedClient:
    def __init__(self, responses: list[Any]):
        completions = ScriptedCompletions(responses)
        self.chat = SimpleNamespace(completions=completions)


def make_tool_call(
    call_id: str,
    name: str = TOOL_NAME,
    arguments: str = '{"text":"probe"}',
) -> SimpleNamespace:
    return SimpleNamespace(
        id=call_id,
        type="function",
        function=SimpleNamespace(name=name, arguments=arguments),
    )


def make_response(
    *,
    content: str | None = None,
    tool_calls: list[Any] | None = None,
    finish_reason: str = "stop",
    prompt_tokens: int = 10,
    completion_tokens: int = 5,
) -> SimpleNamespace:
    message = SimpleNamespace(content=content, tool_calls=tool_calls or [])
    choice = SimpleNamespace(message=message, finish_reason=finish_reason)
    usage = SimpleNamespace(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
    )
    return SimpleNamespace(choices=[choice], usage=usage)


def malformed_response() -> SimpleNamespace:
    return SimpleNamespace(choices=[])


def offline_config() -> ProbeConfig:
    return ProbeConfig(
        mode="offline",
        endpoint="offline://synthetic",
        model="offline-synthetic",
        api_key_present=False,
        max_api_attempts=2,
        max_llm_requests=15,
        max_tool_calls=12,
        max_tokens=600,
        thinking_mode=None,
        parallel_tool_calls=False,
    )


def run_offline_probe() -> ProbeResult:
    """Run the synthetic two-turn tool-call scenario without network."""

    client = ScriptedClient([
        make_response(
            tool_calls=[
                make_tool_call(
                    "call_offline_1",
                    arguments='{"text":"p0-01 synthetic probe"}',
                )
            ],
            finish_reason="tool_calls",
        ),
        make_response(
            content="offline probe complete",
            finish_reason="stop",
        ),
    ])
    return run_tool_calling_probe(client, offline_config())


# ---------------------------------------------------------------------------
# Online mode
# ---------------------------------------------------------------------------


def load_online_config() -> ProbeConfig:
    """Load explicit project env names; never prints values or uses defaults."""

    load_dotenv(PROJECT_ROOT / ".env", override=False)

    api_key = os.getenv("LLM_API_KEY")
    model = os.getenv("LLM_MODEL")
    endpoint = os.getenv("LLM_BASE_URL")

    if not api_key:
        raise ProbeError(
            "CONFIG_MISSING_API_KEY",
            "LLM_API_KEY is not configured",
        )

    if not model:
        raise ProbeError(
            "CONFIG_MISSING_MODEL",
            "LLM_MODEL is not configured",
        )

    if not endpoint:
        raise ProbeError(
            "CONFIG_MISSING_BASE_URL",
            "LLM_BASE_URL is not configured",
        )

    try:
        max_tokens = int(os.getenv("P0_MAX_TOKENS", "512"))
    except (TypeError, ValueError):
        raise ProbeError("CONFIG_INVALID_MAX_TOKENS", "P0_MAX_TOKENS is invalid")

    try:
        timeout_seconds = float(os.getenv("P0_TIMEOUT_SECONDS", "30"))
    except (TypeError, ValueError):
        raise ProbeError("CONFIG_INVALID_TIMEOUT", "P0_TIMEOUT_SECONDS is invalid")

    if max_tokens < 1:
        raise ProbeError("CONFIG_INVALID_MAX_TOKENS", "P0_MAX_TOKENS must be positive")

    if timeout_seconds <= 0:
        raise ProbeError("CONFIG_INVALID_TIMEOUT", "P0_TIMEOUT_SECONDS must be positive")

    thinking = os.getenv("P0_THINKING_MODE", "disabled").strip().lower()
    if thinking in {"", "none", "off"}:
        thinking_mode = None
    else:
        thinking_mode = thinking

    return ProbeConfig(
        mode="online",
        endpoint=endpoint,
        model=model,
        api_key_present=True,
        timeout_seconds=timeout_seconds,
        max_api_attempts=1,
        max_llm_requests=3,
        max_tool_calls=2,
        max_tokens=max_tokens,
        temperature=0.0,
        thinking_mode=thinking_mode,
        reasoning_effort=os.getenv("P0_REASONING_EFFORT") or None,
        parallel_tool_calls=False,
    )


def create_online_client(config: ProbeConfig) -> OpenAI:
    """Create a client only after both online flags are provided."""

    return OpenAI(
        api_key=os.getenv("LLM_API_KEY"),
        base_url=os.getenv("LLM_BASE_URL"),
        timeout=config.timeout_seconds,
        max_retries=0,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="P0-01 native Tool Calling probe; offline by default."
    )
    parser.add_argument(
        "--online",
        action="store_true",
        help="enable real provider request; requires --confirm-online",
    )
    parser.add_argument(
        "--confirm-online",
        action="store_true",
        help="second explicit confirmation for online mode",
    )
    args = parser.parse_args(argv)

    if args.online and not args.confirm_online:
        print(json.dumps({
            "mode": "online",
            "status": "ONLINE_NOT_CONFIRMED",
            "online_status": "NOT_RUN",
            "message": "online mode requires both --online and --confirm-online",
        }, ensure_ascii=False, indent=2))
        return 2

    if args.online:
        try:
            config = load_online_config()
            client = create_online_client(config)
            result = run_tool_calling_probe(client, config)
        except ProbeError as exc:
            print(json.dumps({
                "mode": "online",
                "status": exc.code,
                "online_status": "NOT_RUN",
                "errors": [exc.code],
            }, ensure_ascii=False, indent=2))
            return 1
        except Exception as exc:  # noqa: BLE001 - probe boundary
            print(json.dumps({
                "mode": "online",
                "status": "API_ERROR",
                "online_status": "NOT_RUN",
                "errors": [type(exc).__name__],
            }, ensure_ascii=False, indent=2))
            return 1
    else:
        result = run_offline_probe()

    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    return 0 if result.status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
