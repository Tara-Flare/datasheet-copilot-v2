"""Record-level Quality Gate schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


GateClassification = Literal[
    "commit_eligible",
    "review_required",
    "rejected",
    "hard_fail",
]


class GateRecord(BaseModel):
    task_id: str
    parameter_name: str
    candidate_id: str | None = None
    candidate_version: int | None = None
    classification: GateClassification
    reason_codes: list[str] = Field(default_factory=list)
    validation_status: str | None = None
    review_status: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    business_key: str | None = None
    part_number: str | None = None
    variant_scope: str | None = None
    variant_scope_basis: str | None = None
    value_type: str | None = None
    normalized_conditions: str | None = None
    source_document_id: str | None = None
    rejection_source: str | None = None
    superseded_by: str | None = None


class GateCounts(BaseModel):
    total: int = 0
    commit_eligible: int = 0
    review_required: int = 0
    rejected: int = 0
    hard_fail: int = 0


class GateResult(BaseModel):
    run_id: str = ""
    document_id: str = ""
    part_number: str | None = None
    review_state: str = "none"
    records: list[GateRecord] = Field(default_factory=list)
    commit_eligible: list[GateRecord] = Field(default_factory=list)
    review_required: list[GateRecord] = Field(default_factory=list)
    rejected: list[GateRecord] = Field(default_factory=list)
    hard_fail: list[GateRecord] = Field(default_factory=list)
    counts: GateCounts = Field(default_factory=GateCounts)
    reason_codes: list[str] = Field(default_factory=list)
    has_hard_fail: bool = False
