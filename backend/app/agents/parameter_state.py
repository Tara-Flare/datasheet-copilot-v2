"""LangGraph state for one parameter-level task."""

from __future__ import annotations

from typing import Any, TypedDict

from app.schemas.candidate import (
    AgentResult,
    ParameterCandidate,
    ToolCallTrace,
)
from app.schemas.parameter_workflow import (
    ParameterTask,
    ParameterVerdict,
    RepairRecord,
    TaskOutcome,
    TaskStatus,
)
from app.schemas.validation import ValidationReport


class ParameterState(TypedDict, total=False):
    """Serializable state shared by the parameter graph nodes."""

    task: ParameterTask
    mode: str
    context: dict[str, Any]
    agent_result: AgentResult
    candidates: list[ParameterCandidate]
    original_candidates: list[ParameterCandidate]
    validation_report: ValidationReport
    original_validation_report: ValidationReport
    repair_round: int
    repair_actions_used: int
    repair_history: list[RepairRecord]
    repair_budget: int
    repair_tool_budget: int
    max_repair_rounds: int
    repair_stop_reason: str | None
    repair_footnote_tables: list[int]
    repair_tool_trace: list[ToolCallTrace]
    route: str
    task_status: TaskStatus
    outcome: TaskOutcome
    review_required: bool
    reason_codes: list[str]
    budget_exhausted: bool
    system_failed: bool
    verdict: ParameterVerdict
    trace: list[str]
    errors: list[str]
