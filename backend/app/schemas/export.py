"""Schemas for CSV/JSON exports of committed parameter records."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.document import EvidenceRef


ExportStatus = Literal[
    "exported",
    "empty",
    "dry_run",
    "failed",
    "skipped",
]


class ExportRecord(BaseModel):
    record_id: str
    record_key: str
    business_key: str
    document_id: str
    part_number: str
    parameter_name: str
    raw_value: str
    value_type: str
    original_unit: str
    normalized_unit: str
    condition_hash: str
    test_conditions: str
    variant_scope: str
    evidence: list[EvidenceRef] = Field(default_factory=list)
    source_fingerprint: str
    content_fingerprint: str
    record_idempotency_key: str
    candidate_id: str
    candidate_version: int
    record_version: int
    validation_status: str
    persistence_status: str
    run_id: str
    committed_at: str


class ExportResult(BaseModel):
    status: ExportStatus
    dry_run: bool = False
    run_id: str
    commit_id: str
    document_id: str
    part_number: str | None = None
    record_count: int = 0
    records: list[ExportRecord] = Field(default_factory=list)
    files: dict[str, str] = Field(default_factory=dict)
    reason_codes: list[str] = Field(default_factory=list)
    error: str | None = None
    created_at: str
