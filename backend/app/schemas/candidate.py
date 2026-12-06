"""Candidate and tool-trace schemas for the V2 extraction agent."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.document import EvidenceRef
from app.schemas.validation import ValidationResult


CandidateStatus = Literal["candidate", "pending_review"]

ReviewStatus = Literal[
    "pending",
    "approved",
    "corrected",
    "rejected",
    "revalidation_failed",
]


class ParameterCandidate(BaseModel):
    parameter_name: str
    raw_name: str | None = None
    raw_value: str
    value_type: str | None = None
    variant: str | None = None
    candidate_id: str | None = None
    candidate_version: int = 0
    unit: str | None = None
    test_conditions: str | None = None
    conditions_assembled: bool = False
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    status: CandidateStatus = "candidate"
    review_status: ReviewStatus | None = None
    notes: list[str] = Field(default_factory=list)
    validation: ValidationResult | None = None


class CandidateDraft(BaseModel):
    """Model-facing candidate; evidence is referenced by tool-issued IDs."""

    raw_name: str | None = None
    raw_value: str
    value_type: str | None = None
    variant: str | None = None
    unit: str | None = None
    test_conditions: str | None = None
    evidence_ids: list[str] = Field(min_length=1)


class CandidatePayload(BaseModel):
    parameter_name: str
    candidates: list[CandidateDraft] = Field(default_factory=list)


class ToolCallTrace(BaseModel):
    tool_name: str
    arguments: dict = Field(default_factory=dict)
    status: str
    error_code: str | None = None
    duration_ms: float = 0.0
    evidence_ids: list[str] = Field(default_factory=list)


class ModelRequestTrace(BaseModel):
    index: int
    status: str = "ok"
    finish_reason: str | None = None
    latency_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    tool_names: list[str] = Field(default_factory=list)
    error_code: str | None = None


class AgentResult(BaseModel):
    status: str
    parameter_name: str
    model: str | None = None
    candidates: list[ParameterCandidate] = Field(default_factory=list)
    model_requests: int = 0
    tool_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    latency_ms: float = 0.0
    final_response: str = ""
    errors: list[str] = Field(default_factory=list)
    schema_repair_attempts: int = 0
    tool_trace: list[ToolCallTrace] = Field(default_factory=list)
    model_trace: list[ModelRequestTrace] = Field(default_factory=list)
