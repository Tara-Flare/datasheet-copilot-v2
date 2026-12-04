"""Task-level status classification for the Parameter Graph.

ValidationStatus belongs to each record. TaskStatus/TaskOutcome belong to the
task and are intentionally separate.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.schemas.parameter_workflow import (
    ParameterTask,
    TaskOutcome,
    TaskStatus,
)


BUDGET_ERROR_CODES = {
    "BUDGET_EXHAUSTED",
    "TOOL_BUDGET_EXHAUSTED",
}

SYSTEM_FAILURE_STATUSES = {
    "API_ERROR",
    "MALFORMED_RESPONSE",
    "OUTPUT_TRUNCATED",
    "CANDIDATE_INVALID",
    "PARAMETER_MISMATCH",
    "EVIDENCE_NOT_FOUND",
    "TOOL_CALL_FINISH_REASON_INVALID",
    "TOOL_CALL_TYPE_INVALID",
    "TOOL_CALL_ID_INVALID",
    "TOOL_CALL_DUPLICATE_ID",
    "TOOL_CALL_INVALID",
    "TOOL_INPUT_INVALID",
    "TOOL_EXECUTION_ERROR",
    "UNEXPECTED_FINISH_REASON",
    "AGENT_ERROR",
}

SYSTEM_FAILURE_ERROR_CODES = set(SYSTEM_FAILURE_STATUSES)


@dataclass(frozen=True)
class RetrievalClassification:
    route: str
    outcome: TaskOutcome
    budget_exhausted: bool = False
    system_failed: bool = False
    reason_codes: list[str] = field(default_factory=list)


def _dedupe(values) -> list[str]:
    result: list[str] = []
    for value in values:
        if value and value not in result:
            result.append(value)
    return result


def _tokens(value) -> set[str]:
    return set(
        re.findall(r"[a-z0-9]+", str(value or "").lower())
    )


def search_is_sufficient(agent_result, task: ParameterTask) -> bool:
    """not_found requires a successful search query for this parameter."""

    task_tokens = _tokens(task.parameter_name)
    for entry in (agent_result.tool_trace or []):
        if getattr(entry, "status", None) != "ok":
            continue
        if getattr(entry, "tool_name", None) not in {
            "search_tables",
            "search_sections",
        }:
            continue
        arguments = getattr(entry, "arguments", {}) or {}
        query_tokens = _tokens(arguments.get("query", ""))
        if task_tokens and task_tokens.intersection(query_tokens):
            return True
    return False


def classify_retrieval(
    agent_result,
    task: ParameterTask,
) -> RetrievalClassification:
    """Classify Agent completion into a routing decision."""

    status = str(agent_result.status or "")
    errors = list(agent_result.errors or [])
    candidates = list(agent_result.candidates or [])

    budget_exhausted = (
        status == "BUDGET_EXHAUSTED"
        or any(code in BUDGET_ERROR_CODES for code in errors)
    )
    system_failed = (
        status in SYSTEM_FAILURE_STATUSES
        or any(
            code in SYSTEM_FAILURE_ERROR_CODES
            for code in errors
        )
    )

    reasons = list(errors)
    if budget_exhausted:
        reasons.append("BUDGET_EXHAUSTED")
    if status == "NO_CANDIDATE" and candidates:
        system_failed = True
        reasons.append("INCONSISTENT_AGENT_STATUS")
    if system_failed:
        reasons.append("SYSTEM_FAILURE")

    if candidates:
        return RetrievalClassification(
            route="evaluate",
            outcome="records_found",
            budget_exhausted=budget_exhausted,
            system_failed=system_failed,
            reason_codes=_dedupe(reasons),
        )

    if budget_exhausted:
        return RetrievalClassification(
            route="budget_exhausted",
            outcome="system_failed",
            budget_exhausted=True,
            system_failed=system_failed,
            reason_codes=_dedupe(reasons),
        )

    if system_failed:
        return RetrievalClassification(
            route="failed",
            outcome="system_failed",
            budget_exhausted=False,
            system_failed=True,
            reason_codes=_dedupe(reasons),
        )

    if task.outcome_hint is not None:
        hint = task.outcome_hint
        return RetrievalClassification(
            route="no_records",
            outcome=hint,
            reason_codes=_dedupe([
                *reasons,
                hint.upper(),
            ]),
        )

    if status == "NO_CANDIDATE":
        if search_is_sufficient(agent_result, task):
            return RetrievalClassification(
                route="no_records",
                outcome="not_found",
                reason_codes=_dedupe([
                    *reasons,
                    "NOT_FOUND",
                ]),
            )

        has_search = any(
            getattr(entry, "status", None) == "ok"
            and getattr(entry, "tool_name", None)
            in {"search_tables", "search_sections"}
            for entry in (agent_result.tool_trace or [])
        )
        reason = (
            "INSUFFICIENT_SEARCH_EVIDENCE"
            if has_search
            else "NO_CANDIDATE_WITHOUT_SEARCH"
        )
        return RetrievalClassification(
            route="failed",
            outcome="system_failed",
            system_failed=True,
            reason_codes=_dedupe([
                *reasons,
                reason,
                "SYSTEM_FAILURE",
            ]),
        )

    if status == "CANDIDATE_READY":
        return RetrievalClassification(
            route="failed",
            outcome="system_failed",
            system_failed=True,
            reason_codes=_dedupe([
                *reasons,
                "ABNORMAL_EMPTY_RESULT",
                "SYSTEM_FAILURE",
            ]),
        )

    return RetrievalClassification(
        route="failed",
        outcome="system_failed",
        system_failed=True,
        reason_codes=_dedupe([
            *reasons,
            f"UNEXPECTED_AGENT_STATUS:{status or '<empty>'}",
            "SYSTEM_FAILURE",
        ]),
    )


def evaluate_route(state, summary) -> str:
    """Choose the post-evaluate route from record-level validation summary."""

    if state.get("budget_exhausted"):
        return "budget_exhausted"

    if state.get("system_failed"):
        return "partial" if summary.validated > 0 else "failed"

    if summary.total > 0 and summary.validated == summary.total:
        return "succeeded"

    if summary.validated > 0:
        return "partial"

    if summary.pending_review > 0 or summary.correctable > 0:
        return "review"

    if summary.invalid > 0:
        return "invalid"

    return "failed"


def resolve_verdict_status(
    route: str,
    state,
) -> tuple[TaskStatus, TaskOutcome, bool, list[str]]:
    """Map a route to task-level status while preserving record statuses."""

    candidates = list(state.get("candidates") or [])
    summary = (
        state.get("validation_report").summary
        if state.get("validation_report") is not None
        else None
    )
    reasons = list(state.get("reason_codes") or [])

    if route == "succeeded":
        return (
            "succeeded",
            "records_found",
            False,
            _dedupe([*reasons, "ALL_VALIDATED"]),
        )

    if route == "partial":
        return (
            "partially_succeeded",
            "records_found",
            True,
            _dedupe([*reasons, "MIXED_RESULTS"]),
        )

    if route == "review":
        return (
            "awaiting_review",
            "records_found",
            True,
            _dedupe([*reasons, "PENDING_REVIEW"]),
        )

    if route == "invalid":
        # All records invalid means no valid results. This is a business
        # failure, not partially_succeeded and not a technical failure:
        # outcome stays records_found while task_status is failed.
        return (
            "failed",
            "records_found",
            False,
            _dedupe([*reasons, "INVALID_RECORDS"]),
        )

    if route == "budget_exhausted":
        return (
            "budget_exhausted",
            "records_found" if candidates else "system_failed",
            False,
            _dedupe([*reasons, "BUDGET_EXHAUSTED"]),
        )

    if route == "no_records":
        outcome = state.get("outcome") or "not_found"
        return (
            "succeeded",
            outcome,
            False,
            _dedupe([*reasons, str(outcome).upper()]),
        )

    # failed and any unknown route
    return (
        "failed",
        "system_failed",
        False,
        _dedupe([*reasons, "SYSTEM_FAILURE"]),
    )
