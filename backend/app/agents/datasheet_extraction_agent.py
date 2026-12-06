"""Minimal native Tool Calling extraction agent for one Datasheet.

The agent is provider-agnostic: a model client is injected. It uses the
existing read-only DatasheetTools through ToolRegistry/ToolExecutor and never
sends the full PDF to the model.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any

from app.budget.retry import RetryPolicy
from app.budget.tokens import estimate_chat_tokens
from app.parsing.normalization import parse_number
from app.schemas.candidate import (
    AgentResult,
    CandidateDraft,
    CandidatePayload,
    ModelRequestTrace,
    ParameterCandidate,
)
from app.skills.loader import get_ldo_skill
from app.tools.datasheet import DatasheetTools
from app.tools.registry import ToolExecutor, ToolRegistry
from app.validation.v2_validator import (
    V2Validator,
    apply_validation_result,
    available_value_fields,
    fragment_matches_candidate,
)


SYSTEM_PROMPT = get_ldo_skill().domain_prompt

SCHEMA_REPAIR_PROMPT = (
    "Your previous answer did not satisfy the required CandidatePayload JSON "
    "schema. Return only one compact JSON object with the keys "
    '"parameter_name" and "candidates". Every candidate must contain '
    '"raw_value" and a non-empty "evidence_ids" list of real IDs obtained '
    "from the tools. Do not add Markdown, explanations, or new evidence."
)


@dataclass(frozen=True)
class AgentConfig:
    max_model_requests: int = 3
    max_tool_calls: int = 6
    max_tokens: int = 2048
    temperature: float = 0.0
    timeout_seconds: float = 60.0
    thinking_mode: str | None = "disabled"
    parallel_tool_calls: bool = False
    # At most one bounded JSON/schema repair request. It counts as a normal
    # model request and settles through the existing budget ledger.
    max_schema_repairs: int = 1


@dataclass
class ToolCallSpec:
    call_id: str
    name: str
    arguments: dict[str, Any]
    arguments_text: str


def _get(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def _validate_response(response: Any):
    choices = _get(response, "choices", None)
    if not isinstance(choices, (list, tuple)) or not choices:
        raise ValueError("MALFORMED_RESPONSE")
    choice = choices[0]
    message = _get(choice, "message", None)
    if message is None:
        raise ValueError("MALFORMED_RESPONSE")
    return choice, message


def _content(response: Any) -> str:
    _, message = _validate_response(response)
    return str(_get(message, "content", "") or "")


def _finish_reason(response: Any) -> str:
    choice, _ = _validate_response(response)
    return str(_get(choice, "finish_reason", "") or "")


def _usage(response: Any) -> tuple[dict[str, int], bool]:
    usage = _get(response, "usage", None)
    if usage is None:
        return {
            "prompt_tokens": 0,
            "completion_tokens": 0,
        }, False
    prompt = _get(usage, "prompt_tokens", None)
    completion = _get(usage, "completion_tokens", None)
    available = prompt is not None and completion is not None
    return {
        "prompt_tokens": int(prompt or 0),
        "completion_tokens": int(completion or 0),
    }, available


def _disable_implicit_retries(client: Any) -> Any:
    """Keep provider SDK retries from bypassing the run budget."""

    with_options = getattr(client, "with_options", None)
    if callable(with_options):
        try:
            candidate = with_options(max_retries=0)
            if candidate is not None:
                client = candidate
        except Exception:  # noqa: BLE001 - client boundary
            pass
    try:
        if getattr(client, "max_retries", None) not in (None, 0):
            client.max_retries = 0
    except Exception:  # noqa: BLE001 - client boundary
        pass
    return client


def _assistant_message(response: Any) -> dict[str, Any]:
    _, message = _validate_response(response)
    calls = []
    for raw in _get(message, "tool_calls", None) or []:
        function = _get(raw, "function", None)
        calls.append({
            "id": str(_get(raw, "id", "") or ""),
            "type": "function",
            "function": {
                "name": str(_get(function, "name", "") or ""),
                "arguments": str(
                    _get(function, "arguments", "{}")
                ),
            },
        })
    payload = {
        "role": "assistant",
        "content": _get(message, "content", None),
    }
    if calls:
        payload["tool_calls"] = calls
    return payload


def _parse_tool_calls(
    response: Any,
    seen_ids: set[str],
) -> list[ToolCallSpec]:
    _, message = _validate_response(response)
    result: list[ToolCallSpec] = []
    local_ids: set[str] = set()

    for raw in _get(message, "tool_calls", None) or []:
        call_id = str(_get(raw, "id", "") or "").strip()
        call_type = str(_get(raw, "type", "") or "")
        function = _get(raw, "function", None)
        name = str(_get(function, "name", "") or "")
        arguments_text = _get(function, "arguments", "{}")

        if call_type != "function":
            raise ValueError("TOOL_CALL_TYPE_INVALID")
        if not call_id:
            raise ValueError("TOOL_CALL_ID_INVALID")
        if call_id in local_ids or call_id in seen_ids:
            raise ValueError("TOOL_CALL_DUPLICATE_ID")
        if not name:
            raise ValueError("TOOL_CALL_INVALID")

        if not isinstance(arguments_text, str):
            arguments_text = json.dumps(arguments_text, ensure_ascii=False)

        try:
            arguments = json.loads(arguments_text)
        except (TypeError, ValueError) as exc:
            raise ValueError("TOOL_INPUT_INVALID") from exc

        if not isinstance(arguments, dict):
            raise ValueError("TOOL_INPUT_INVALID")

        local_ids.add(call_id)
        result.append(
            ToolCallSpec(
                call_id=call_id,
                name=name,
                arguments=arguments,
                arguments_text=arguments_text,
            )
        )

    seen_ids.update(local_ids)
    return result


def _tool_message(call_id: str, result) -> dict[str, Any]:
    payload = (
        {"ok": True, "data": result.model_data}
        if result.ok
        else {"ok": False, "error_code": result.error_code}
    )
    return {
        "role": "tool",
        "tool_call_id": call_id,
        "content": json.dumps(payload, ensure_ascii=False),
    }


def _parse_final_json(content: str) -> dict[str, Any]:
    text = str(content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        payload = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise ValueError("FINAL_JSON_INVALID") from exc
    if not isinstance(payload, dict):
        raise ValueError("FINAL_JSON_INVALID")
    return payload


class DatasheetExtractionAgent:
    """Minimal extraction agent using native tools and existing V2 tools."""

    def __init__(
        self,
        client: Any,
        tools: DatasheetTools,
        *,
        model: str,
        config: AgentConfig | None = None,
        skill=None,
        budget=None,
        retry_policy: RetryPolicy | None = None,
        budget_scope: str = "extraction",
    ):
        self.client = _disable_implicit_retries(client)
        self.tools = tools
        self.model = model
        self.config = config or AgentConfig()
        self.skill = skill or get_ldo_skill()
        self.budget = budget
        self.retry_policy = retry_policy
        self.budget_scope = budget_scope
        self.registry = ToolRegistry(tools, skill=self.skill)
        self.validator = V2Validator(
            tools.document_index,
            tools.evidence_store,
            skill=self.skill,
        )

    def _request(
        self,
        messages: list[dict[str, Any]],
        *,
        tool_choice: str = "auto",
    ) -> Any:
        extra_body: dict[str, Any] = {}
        if self.config.thinking_mode:
            extra_body["thinking"] = {"type": self.config.thinking_mode}

        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "tools": self.registry.openai_tools(),
            "tool_choice": tool_choice,
            "max_tokens": self.config.max_tokens,
            "temperature": self.config.temperature,
            "timeout": self.config.timeout_seconds,
            "parallel_tool_calls": self.config.parallel_tool_calls,
        }
        if extra_body:
            kwargs["extra_body"] = extra_body
        return self.client.chat.completions.create(**kwargs)

    def _executor_for_task(
        self,
        parameter_name: str,
    ) -> ToolExecutor:
        """Create task-local trace, evidence and tool-budget state."""

        scope = f"{self.budget_scope}:{parameter_name}"
        return ToolExecutor(
            self.registry,
            max_calls=self.config.max_tool_calls,
            budget=self.budget,
            budget_scope=scope,
        )

    def _resolve_logical_evidence(
        self,
        evidence_id: str,
        draft: CandidateDraft,
        executor: ToolExecutor,
    ):
        """Resolve a fetched legacy merged-row ID to one fragment.

        A merged row ID is accepted only for fragments already returned to
        the current task. It can never be used to reach an unfetched sibling
        fragment of the same physical row.
        """

        match = re.fullmatch(r"ev-t(\d+)-r(\d+)", evidence_id)
        if match is None:
            return None

        table_id = int(match.group(1))
        row_index = int(match.group(2))
        table = self.tools.document_index.get_table(table_id)
        if table is None:
            return None

        fragments = table.fragments_for_row(row_index)
        if not fragments:
            return None

        fetched = []
        for fragment in fragments:
            fragment_id = (
                f"ev-t{table_id}-r{row_index}"
                f"-f{fragment.fragment_index}"
            )
            if fragment_id in executor.evidence:
                fetched.append(
                    executor.evidence[fragment_id]
                )

        if not fetched:
            return None

        # A parent row ID may resolve only to a fragment that this task
        # already obtained. It cannot be used to reach an unfetched sibling.
        matched = [
            evidence
            for evidence in fetched
            if fragment_matches_candidate(
                evidence,
                raw_value=draft.raw_value,
                unit=draft.unit,
                test_conditions=draft.test_conditions,
            )
        ]
        if len(matched) == 1:
            return matched[0]

        # Fall back to the physical merged row only when the task fetched the
        # complete fragment set. Partial-row context must not be guessed.
        if len(fetched) != len(fragments):
            return None
        return self.tools.evidence_store.physical_row_evidence(
            table_id,
            row_index,
        )

    def run(self, parameter_name: str = "dropout_voltage") -> AgentResult:
        executor = self._executor_for_task(parameter_name)
        messages = [
            {
                "role": "system",
                "content": self.skill.render_prompt(parameter_name),
            },
            {
                "role": "user",
                "content": (
                    f"Extract {parameter_name} from this Datasheet. "
                    "Use search_tables and read_table; read_footnotes if a "
                    "row contains footnote markers. Return candidate JSON "
                    "with real evidence_ids only."
                ),
            },
        ]
        seen_call_ids: set[str] = set()
        model_requests = 0
        final_content = ""
        final_payload: CandidatePayload | None = None
        schema_repair_attempts = 0
        schema_repair_active = False
        max_schema_repairs = max(
            0,
            min(1, int(self.config.max_schema_repairs)),
        )
        errors: list[str] = []
        tool_call_count = 0
        prompt_tokens = 0
        completion_tokens = 0
        model_trace: list[ModelRequestTrace] = []
        run_started = time.perf_counter()

        def result(
            status: str,
            *,
            candidates: list[ParameterCandidate] | None = None,
        ) -> AgentResult:
            return AgentResult(
                status=status,
                parameter_name=parameter_name,
                model=self.model,
                candidates=candidates or [],
                model_requests=model_requests,
                tool_calls=tool_call_count,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
                latency_ms=round(
                    (time.perf_counter() - run_started) * 1000, 3
                ),
                final_response=final_content,
                errors=errors,
                schema_repair_attempts=schema_repair_attempts,
                tool_trace=list(executor.trace),
                model_trace=list(model_trace),
            )

        attempts = 0
        while True:
            if attempts >= self.config.max_model_requests:
                errors.extend([
                    "MODEL_REQUEST_BUDGET_EXHAUSTED",
                    "BUDGET_EXHAUSTED",
                ])
                return result("BUDGET_EXHAUSTED")

            reservation = None
            retry_number = 0
            response = None

            while True:
                if attempts >= self.config.max_model_requests:
                    errors.extend([
                        "MODEL_REQUEST_BUDGET_EXHAUSTED",
                        "BUDGET_EXHAUSTED",
                    ])
                    return result("BUDGET_EXHAUSTED")
                if self.budget is not None:
                    requested_tokens = estimate_chat_tokens(
                        messages,
                        self.registry.openai_tools(),
                        max_output_tokens=self.config.max_tokens,
                    )
                    reservation = self.budget.reserve_model_request(
                        scope=self.budget_scope,
                        requested_tokens=requested_tokens,
                    )
                    if not reservation.allowed:
                        code = (
                            reservation.reason_code
                            or "GLOBAL_BUDGET_EXHAUSTED"
                        )
                        errors.extend([code, "BUDGET_EXHAUSTED"])
                        return result("BUDGET_EXHAUSTED")

                attempts += 1
                model_requests += 1
                request_index = len(model_trace) + 1
                request_started = time.perf_counter()

                try:
                    response = self._request(
                        messages,
                        tool_choice=(
                            "none"
                            if schema_repair_active
                            else "auto"
                        ),
                    )
                except Exception as exc:  # noqa: BLE001 - model boundary
                    if self.budget is not None and reservation is not None:
                        self.budget.settle_model_request(
                            reservation.reservation_id,
                            usage_available=False,
                        )
                    retryable = (
                        self.retry_policy is not None
                        and retry_number < self.retry_policy.max_retries
                        and self.retry_policy.is_retryable(exc)
                    )
                    error_code = (
                        self.retry_policy.reason_code(exc)
                        if retryable
                        else "API_ERROR"
                    )
                    model_trace.append(
                        ModelRequestTrace(
                            index=request_index,
                            status="error",
                            error_code=error_code,
                            latency_ms=round(
                                (
                                    time.perf_counter()
                                    - request_started
                                ) * 1000,
                                3,
                            ),
                        )
                    )
                    if retryable:
                        if attempts >= self.config.max_model_requests:
                            errors.extend([
                                "MODEL_REQUEST_BUDGET_EXHAUSTED",
                                "BUDGET_EXHAUSTED",
                            ])
                            return result("BUDGET_EXHAUSTED")
                        if self.budget is not None:
                            decision = self.budget.consume_retry(
                                scope=self.budget_scope,
                            )
                            if not decision.allowed:
                                code = (
                                    decision.reason_code
                                    or "GLOBAL_BUDGET_EXHAUSTED"
                                )
                                errors.extend([
                                    code,
                                    "BUDGET_EXHAUSTED",
                                ])
                                return result("BUDGET_EXHAUSTED")
                        self.retry_policy.wait(retry_number + 1)
                        retry_number += 1
                        continue

                    errors.append("API_ERROR")
                    return result("API_ERROR")

                request_latency = round(
                    (time.perf_counter() - request_started) * 1000,
                    3,
                )

                usage, usage_available = _usage(response)
                prompt_tokens += usage["prompt_tokens"]
                completion_tokens += usage["completion_tokens"]
                if self.budget is not None and reservation is not None:
                    self.budget.settle_model_request(
                        reservation.reservation_id,
                        prompt_tokens=usage["prompt_tokens"],
                        completion_tokens=usage["completion_tokens"],
                        usage_available=usage_available,
                    )
                break

            try:
                finish_reason = _finish_reason(response)
            except ValueError:
                model_trace.append(
                    ModelRequestTrace(
                        index=request_index,
                        status="error",
                        error_code="MALFORMED_RESPONSE",
                        latency_ms=request_latency,
                    )
                )
                errors.append("MALFORMED_RESPONSE")
                return result("MALFORMED_RESPONSE")
            trace_entry = ModelRequestTrace(
                index=request_index,
                status="ok",
                finish_reason=finish_reason or None,
                latency_ms=request_latency,
                prompt_tokens=usage["prompt_tokens"],
                completion_tokens=usage["completion_tokens"],
            )
            model_trace.append(trace_entry)

            if finish_reason == "length":
                errors.append("OUTPUT_TRUNCATED")
                return result("OUTPUT_TRUNCATED")

            try:
                calls = _parse_tool_calls(response, seen_call_ids)
            except ValueError as exc:
                trace_entry.status = "error"
                trace_entry.error_code = str(exc)
                errors.append(str(exc))
                return result(str(exc))

            trace_entry.tool_names = [call.name for call in calls]

            if schema_repair_active and calls:
                errors.extend([
                    "CANDIDATE_INVALID",
                    "SCHEMA_REPAIR_FAILED",
                ])
                return result("CANDIDATE_INVALID")

            if not calls:
                if finish_reason != "stop":
                    errors.append("UNEXPECTED_FINISH_REASON")
                    return result("UNEXPECTED_FINISH_REASON")
                candidate_text = _content(response)
                try:
                    candidate_payload = CandidatePayload.model_validate(
                        _parse_final_json(candidate_text)
                    )
                except Exception:
                    can_repair = (
                        schema_repair_attempts < max_schema_repairs
                        and attempts
                        < self.config.max_model_requests
                    )
                    if not can_repair:
                        errors.append("CANDIDATE_INVALID")
                        if schema_repair_attempts:
                            errors.append("SCHEMA_REPAIR_FAILED")
                        return result("CANDIDATE_INVALID")
                    schema_repair_attempts += 1
                    schema_repair_active = True
                    messages.append({
                        "role": "assistant",
                        "content": candidate_text,
                    })
                    messages.append({
                        "role": "user",
                        "content": SCHEMA_REPAIR_PROMPT,
                    })
                    continue
                final_content = candidate_text
                final_payload = candidate_payload
                break

            if finish_reason != "tool_calls":
                errors.append("TOOL_CALL_FINISH_REASON_INVALID")
                return result("TOOL_CALL_FINISH_REASON_INVALID")

            messages.append(_assistant_message(response))

            for call in calls:
                tool_call_count += 1
                tool_result = executor.execute(
                    call.name,
                    call.arguments,
                )
                if (
                    tool_result.error_code == "TOOL_BUDGET_EXHAUSTED"
                    or (
                        tool_result.error_code
                        and tool_result.error_code.endswith("_EXHAUSTED")
                    )
                ):
                    errors.append(tool_result.error_code)
                    if tool_result.error_code not in {
                        "TOOL_BUDGET_EXHAUSTED",
                        "GLOBAL_BUDGET_EXHAUSTED",
                    }:
                        errors.append("GLOBAL_BUDGET_EXHAUSTED")
                    return result("BUDGET_EXHAUSTED")
                messages.append(
                    _tool_message(call.call_id, tool_result)
                )

        if not final_content:
            errors.append("BUDGET_EXHAUSTED")
            return result("BUDGET_EXHAUSTED")

        if final_payload is None:
            errors.append("CANDIDATE_INVALID")
            return result("CANDIDATE_INVALID")

        payload = final_payload

        if payload.parameter_name != parameter_name:
            errors.append("PARAMETER_MISMATCH")
            return result("PARAMETER_MISMATCH")

        if not payload.candidates:
            errors.append("NO_CANDIDATE")
            return result("NO_CANDIDATE")

        candidates: list[ParameterCandidate] = []
        missing_evidence: list[str] = []

        for draft in payload.candidates:
            refs_by_id = {}
            for evidence_id in draft.evidence_ids:
                evidence = executor.evidence.get(evidence_id)
                if evidence is None:
                    evidence = self._resolve_logical_evidence(
                        evidence_id,
                        draft,
                        executor,
                    )
                if evidence is None:
                    missing_evidence.append(evidence_id)
                else:
                    refs_by_id[evidence.evidence_id] = evidence
            refs = list(refs_by_id.values())

            if not refs:
                continue

            candidate = ParameterCandidate(
                parameter_name=parameter_name,
                raw_name=draft.raw_name,
                raw_value=draft.raw_value,
                value_type=draft.value_type,
                variant=draft.variant,
                unit=draft.unit,
                test_conditions=draft.test_conditions,
                evidence_refs=refs,
            )
            assembled = self.validator.assemble_conditions(
                refs,
                candidate.value_type,
                candidate.raw_value,
            )
            if assembled:
                extra_refs = self.validator.footnote_refs_for_conditions(
                    refs,
                    assembled,
                )
                candidate = candidate.model_copy(update={
                    "test_conditions": assembled,
                    "conditions_assembled": True,
                    "evidence_refs": [*refs, *extra_refs],
                })
            validation = self.validator.validate_candidate(
                candidate,
                candidate_index=len(candidates) + 1,
                expected_parameter_name=parameter_name,
            )
            candidates.append(
                apply_validation_result(candidate, validation)
            )

        existing_rows = {
            (ref.evidence_id, candidate.value_type)
            for candidate in candidates
            for ref in candidate.evidence_refs
            if getattr(ref, "kind", None) == "table_row"
        }
        seen_rows: set[str] = set()
        zero_candidates: list[ParameterCandidate] = []
        for candidate in list(candidates):
            for ref in candidate.evidence_refs:
                if getattr(ref, "kind", None) != "table_row":
                    continue
                if ref.evidence_id in seen_rows:
                    continue
                seen_rows.add(ref.evidence_id)
                available, _ = available_value_fields(ref)
                for value_type, text in available.items():
                    if parse_number(text) != 0:
                        continue
                    if (ref.evidence_id, value_type) in existing_rows:
                        continue
                    zero = ParameterCandidate(
                        parameter_name=parameter_name,
                        raw_name=ref.parameter_name,
                        raw_value="0",
                        value_type=value_type,
                        unit=ref.raw_unit,
                        evidence_refs=[ref],
                    )
                    assembled = self.validator.assemble_conditions(
                        [ref],
                        value_type,
                        "0",
                    )
                    if assembled:
                        extra_refs = (
                            self.validator.footnote_refs_for_conditions(
                                [ref],
                                assembled,
                            )
                        )
                        zero = zero.model_copy(update={
                            "test_conditions": assembled,
                            "conditions_assembled": True,
                            "evidence_refs": [ref, *extra_refs],
                        })
                    validation = self.validator.validate_candidate(
                        zero,
                        candidate_index=len(candidates) + len(
                            zero_candidates
                        ) + 1,
                        expected_parameter_name=parameter_name,
                    )
                    zero_candidates.append(
                        apply_validation_result(zero, validation)
                    )
        candidates.extend(zero_candidates)

        if missing_evidence:
            errors.append("EVIDENCE_NOT_FOUND")
            return result(
                "EVIDENCE_NOT_FOUND",
                candidates=candidates,
            )

        return result("CANDIDATE_READY", candidates=candidates)
