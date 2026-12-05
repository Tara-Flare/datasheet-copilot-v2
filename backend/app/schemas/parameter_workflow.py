"""Schemas for the parameter-level LangGraph workflow."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.candidate import ParameterCandidate, ToolCallTrace
from app.schemas.validation import (
    ValidationResult,
    ValidationSummary,
)


TaskStatus = Literal[
    "pending",
    "in_progress",
    "succeeded",
    "partially_succeeded",
    "awaiting_review",
    "failed",
    "budget_exhausted",
]

TaskOutcome = Literal[
    "records_found",
    "not_found",
    "not_disclosed",
    "out_of_scope",
    "system_failed",
]

TaskOutcomeHint = Literal[
    "not_found",
    "not_disclosed",
    "out_of_scope",
]


class ParameterTask(BaseModel):
    task_id: str
    parameter_name: str
    document_id: str | None = None
    mode: Literal["extract", "revalidate"] = "extract"
    # Upstream planner/Skill can declare a no-record business outcome.
    # The Agent is not rewritten to invent not_disclosed.
    outcome_hint: TaskOutcomeHint | None = None
    max_repair_rounds: int = Field(default=2, ge=0, le=2)
    repair_budget: int = Field(default=20, ge=0)
    repair_tool_budget: int = Field(default=2, ge=0)


class RepairRecord(BaseModel):
    round: int
    candidate_index: int
    candidate_id: str | None = None
    action: str
    status: str
    error_codes: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    before: dict[str, Any] = Field(default_factory=dict)
    after: dict[str, Any] = Field(default_factory=dict)
    tool_trace: list[ToolCallTrace] = Field(default_factory=list)


class VerdictConflict(BaseModel):
    """Deterministic marker for same-task, same-version conflict."""

    candidate_version: int = 0
    content_hashes: list[str] = Field(default_factory=list)


class ParameterVerdict(BaseModel):
    task_id: str
    parameter_name: str
    task_status: TaskStatus
    outcome: TaskOutcome
    review_required: bool = False
    reason_codes: list[str] = Field(default_factory=list)
    candidates: list[ParameterCandidate] = Field(default_factory=list)
    validations: list[ValidationResult] = Field(default_factory=list)
    original_candidates: list[ParameterCandidate] = Field(
        default_factory=list
    )
    original_validations: list[ValidationResult] = Field(
        default_factory=list
    )
    repair_history: list[RepairRecord] = Field(default_factory=list)
    repair_rounds: int = 0
    repair_actions_used: int = 0
    schema_repair_attempts: int = 0
    agent_tool_trace: list[ToolCallTrace] = Field(default_factory=list)
    repair_tool_trace: list[ToolCallTrace] = Field(default_factory=list)
    summary: ValidationSummary = Field(default_factory=ValidationSummary)
    errors: list[str] = Field(default_factory=list)
    conflict: VerdictConflict | None = None
