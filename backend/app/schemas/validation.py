"""Unified V2 validation result schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


ValueType = Literal["min", "typ", "max", "nominal"]
ValidationStatus = Literal[
    "validated",
    "correctable",
    "invalid",
    "pending_review",
    "not_found",
    "not_disclosed",
    "out_of_scope",
]
IssueSeverity = Literal["error", "pending"]


class ValidationIssue(BaseModel):
    code: str
    message: str
    severity: IssueSeverity = "pending"


class ValidationResult(BaseModel):
    candidate_index: int
    candidate_id: str | None = None
    candidate_version: int | None = None
    source_document_id: str | None = None
    parameter_name: str
    value_type: ValueType | None = None
    variant: str | None = None
    status: ValidationStatus
    raw_value: str
    unit: str | None = None
    test_conditions: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    issues: list[ValidationIssue] = Field(default_factory=list)
    error_codes: list[str] = Field(default_factory=list)


class ValidationSummary(BaseModel):
    total: int = 0
    validated: int = 0
    correctable: int = 0
    pending_review: int = 0
    invalid: int = 0
    not_found: int = 0
    not_disclosed: int = 0
    out_of_scope: int = 0


class ValidationReport(BaseModel):
    parameter_name: str
    results: list[ValidationResult] = Field(default_factory=list)
    summary: ValidationSummary = Field(default_factory=ValidationSummary)
