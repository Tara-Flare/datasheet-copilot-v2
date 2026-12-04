"""Schemas for the document-level LangGraph workflow."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, Field

from app.schemas.budget import BudgetSummary
from app.schemas.constants import LDO_PARAMETERS
from app.schemas.export import ExportResult
from app.schemas.gate import GateResult
from app.schemas.parameter_workflow import ParameterTask, ParameterVerdict
from app.schemas.repository import CommitResult

DocumentStatus = Literal[
    "succeeded",
    "partially_succeeded",
    "failed",
    "budget_exhausted",
]

DocumentOutcome = Literal[
    "records_found",
    "no_records",
    "mixed_results",
    "system_failed",
    "budget_exhausted",
]




ReviewAction = Literal["approve", "correct", "reject"]
ReviewState = Literal[
    "none",
    "awaiting_action",
    "in_progress",
    "revalidating",
    "settled",
]


class ReviewCorrection(BaseModel):
    raw_value: str | None = Field(
        default=None,
        validation_alias=AliasChoices("raw_value", "value"),
    )
    value_type: str | None = None
    unit: str | None = None
    test_conditions: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "test_conditions",
            "conditions",
        ),
    )
    variant: str | None = None


class ReviewSubmission(BaseModel):
    action_id: str = Field(min_length=1)
    candidate_id: str = Field(min_length=1)
    candidate_version: int = Field(
        ge=0,
        validation_alias=AliasChoices(
            "candidate_version",
            "base_candidate_version",
        ),
    )
    action: ReviewAction
    correction: ReviewCorrection | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "correction",
            "corrected",
            "corrected_record",
            "updates",
        ),
    )
    reason: str | None = None


class ReviewItem(BaseModel):
    task_id: str
    parameter_name: str
    candidate_id: str
    candidate_version: int
    validation_status: str
    error_codes: list[str] = Field(default_factory=list)


class ReviewRecord(BaseModel):
    action_id: str
    action: ReviewAction
    task_id: str | None = None
    candidate_id: str
    candidate_version: int
    status: str
    reason_codes: list[str] = Field(default_factory=list)
    revalidated: bool = False
    validation_status: str | None = None
    before: dict[str, Any] = Field(default_factory=dict)
    after: dict[str, Any] = Field(default_factory=dict)
    reason: str | None = None


class DocumentRequest(BaseModel):
    """Document-level input for one scheduling run."""

    run_id: str | None = None
    document_id: str | None = None
    parameter_names: list[str] | None = None
    task_budget: int = Field(default=len(LDO_PARAMETERS), ge=0)
    max_parallel_workers: int = Field(default=3, ge=1)
    max_repair_rounds: int = Field(default=2, ge=0, le=2)
    repair_budget: int = Field(default=20, ge=0)
    repair_tool_budget: int = Field(default=2, ge=0)

    def requested_parameters(self) -> list[str]:
        requested = (
            list(LDO_PARAMETERS)
            if self.parameter_names is None
            else list(self.parameter_names)
        )
        unique: list[str] = []
        for name in requested:
            if name and name not in unique:
                unique.append(name)
        return unique


class DocumentPlan(BaseModel):
    skill_id: str = "ldo"
    skill_version: str | None = None
    document_id: str
    requested_parameters: list[str] = Field(default_factory=list)
    out_of_scope_parameters: list[str] = Field(default_factory=list)
    ambiguous_parameters: list[str] = Field(default_factory=list)
    out_of_scope_reason_codes: dict[str, list[str]] = Field(
        default_factory=dict
    )
    tasks: list[ParameterTask] = Field(default_factory=list)
    skipped_parameters: list[str] = Field(default_factory=list)
    task_budget: int = 0
    max_parallel_workers: int = 3
    budget_exhausted: bool = False
    reason_codes: list[str] = Field(default_factory=list)


class DocumentSummary(BaseModel):
    requested_count: int = 0
    planned_count: int = 0
    completed_count: int = 0
    succeeded: int = 0
    partially_succeeded: int = 0
    awaiting_review: int = 0
    failed: int = 0
    budget_exhausted: int = 0
    conflicted: int = 0
    skipped_count: int = 0
    validated_records: int = 0
    pending_review_records: int = 0
    invalid_records: int = 0


class DocumentVerdict(BaseModel):
    run_id: str
    document_id: str
    part_number: str | None = None
    status: DocumentStatus
    outcome: DocumentOutcome
    verdicts: list[ParameterVerdict] = Field(default_factory=list)
    plan: DocumentPlan | None = None
    summary: DocumentSummary = Field(default_factory=DocumentSummary)
    reason_codes: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    trace: list[str] = Field(default_factory=list)
    worker_trace: list[str] = Field(default_factory=list)
    budget_summary: BudgetSummary | None = None
    review_state: ReviewState = "none"
    review_generation: int = 0
    review_history: list[ReviewRecord] = Field(default_factory=list)
    review_batch: list[ReviewItem] = Field(default_factory=list)
    gate_result: GateResult | None = None
    gate_history: list[GateResult] = Field(default_factory=list)
    commit_result: CommitResult | None = None
    commit_error: str | None = None
    export_result: ExportResult | None = None
    export_error: str | None = None
