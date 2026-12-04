"""Schemas for the SQLite business repository and commit service."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


PersistenceStatus = Literal[
    "candidate",
    "committed",
    "rejected",
    "superseded",
]

CommitStatus = Literal[
    "committed",
    "partially_committed",
    "already_committed",
    "conflict",
    "no_eligible_records",
    "failed",
]

CommitOutcome = Literal[
    "committed",
    "already_committed",
    "version_updated",
    "conflict",
    "skipped",
    "failed",
]


class ParameterRecord(BaseModel):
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
    normalized_conditions: str
    variant_scope: str
    evidence_ids: list[str] = Field(default_factory=list)
    source_fingerprint: str
    content_fingerprint: str
    record_idempotency_key: str
    candidate_id: str
    candidate_version: int
    validation_status: str
    persistence_status: PersistenceStatus
    record_version: int
    run_id: str
    committed_at: str


class CommitRecordResult(BaseModel):
    record_key: str | None = None
    business_key: str | None = None
    candidate_id: str | None = None
    candidate_version: int | None = None
    gate_classification: str
    outcome: CommitOutcome
    reason_codes: list[str] = Field(default_factory=list)
    record_id: str | None = None
    persistence_status: PersistenceStatus | None = None


class CommitResult(BaseModel):
    commit_id: str
    idempotency_key: str
    run_id: str
    document_id: str
    status: CommitStatus
    records: list[CommitRecordResult] = Field(default_factory=list)
    committed_count: int = 0
    version_updated_count: int = 0
    reused_count: int = 0
    conflict_count: int = 0
    skipped_count: int = 0
    reason_codes: list[str] = Field(default_factory=list)
    created_at: str
