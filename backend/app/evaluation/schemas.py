"""Pydantic contracts for LDO Gold evaluation."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


ConditionScope = Literal["row", "table", "section", "footnote"]
CoverageStatus = Literal[
    "complete",
    "partial",
    "confirmed_absent",
    "unannotated",
    "out_of_scope",
]
ReviewStatus = Literal["confirmed", "pending", "rejected", "coverage_gap"]
SplitName = Literal["development", "test", "unassigned"]
EvalStage = Literal["candidate", "validated", "committed"]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ValueSpec(BaseModel):
    raw: str
    numeric: str | None = None
    kind: Literal["numeric", "non_numeric"] = "numeric"
    tolerance: str | None = None
    tolerance_unit: str | None = None


class UnitSpec(BaseModel):
    raw: str | None = None
    canonical: str | None = None
    dimension: str | None = None


class ConditionClause(BaseModel):
    clause_id: str
    raw_text: str
    normalized_text: str
    variable: str | None = None
    operator: str | None = None
    value: str | None = None
    value2: str | None = None
    unit: str | None = None
    scope: ConditionScope = "row"
    source_evidence_id: str | None = None
    required: bool = True


class EvidenceSpec(BaseModel):
    kind: str
    evidence_id: str | None = None
    page: int | None = None
    section_id: str | None = None
    table_id: int | None = None
    row_index: int | None = None
    fragment_index: int | None = None
    cell_ids: list[int] = Field(default_factory=list)
    bbox: list[float] | None = None
    text: str = ""
    source_hash: str | None = None


class EvidenceBundle(BaseModel):
    primary: EvidenceSpec | None = None
    auxiliary: list[EvidenceSpec] = Field(default_factory=list)
    section_id: str | None = None


class ReviewSpec(BaseModel):
    status: ReviewStatus = "pending"
    reviewer: str | None = None
    reviewed_at: str | None = None
    second_reviewer: str | None = None
    adjudication: str | None = None
    notes: str = ""
    rejected_reason: str | None = None


class GoldRecord(BaseModel):
    gold_id: str
    document_id: str
    parameter_identity: str
    identity_version: str = "eval-adapter/ldo-v1"
    evaluation_group: str | None = None
    evaluation_eligible: bool = True
    raw_parameter_name: str | None = None
    raw_parameter_symbol: str | None = None
    part_number: str | None = None
    variant_scope: str = "*"
    value_type: Literal["min", "typ", "max"]
    value: ValueSpec
    unit: UnitSpec = Field(default_factory=UnitSpec)
    conditions: list[ConditionClause] = Field(default_factory=list)
    evidence: EvidenceBundle = Field(default_factory=EvidenceBundle)
    review: ReviewSpec = Field(default_factory=ReviewSpec)
    coverage_status: CoverageStatus = "partial"
    split: SplitName = "development"
    source_scope: str = "document"
    provenance: dict[str, Any] = Field(default_factory=dict)
    notes: str = ""


class GoldDocument(BaseModel):
    document_id: str
    sample_id: str
    vendor: str | None = None
    part_number: str | None = None
    model: str | None = None
    document_version: str | None = None
    pdf_sha256: str | None = None
    page_count: int = 0
    split: SplitName = "development"
    source_scope: str = "document"
    coverage_status: CoverageStatus = "partial"


class CoverageEntry(BaseModel):
    document_id: str
    parameter_identity: str
    source_scope: str = "document"
    status: CoverageStatus
    reason: str = ""
    gold_record_count: int = 0
    expected_scope: str = ""
    split: SplitName = "development"


class GoldDataset(BaseModel):
    schema_version: str = "ldo-gold/v1"
    dataset_version: str
    adapter_version: str = "eval-adapter/ldo-v1"
    created_at: str = Field(default_factory=_now)
    documents: list[GoldDocument] = Field(default_factory=list)
    records: list[GoldRecord] = Field(default_factory=list)
    coverage: list[CoverageEntry] = Field(default_factory=list)
    splits: dict[str, list[str]] = Field(default_factory=dict)
    source: dict[str, Any] = Field(default_factory=dict)
    freeze: dict[str, Any] = Field(default_factory=dict)


class PredictionRecord(BaseModel):
    prediction_id: str
    document_id: str
    parameter_identity: str
    evaluation_group: str | None = None
    part_number: str | None = None
    variant_scope: str = "*"
    source_scope: str | None = None
    value_type: Literal["min", "typ", "max"]
    value: ValueSpec
    unit: UnitSpec = Field(default_factory=UnitSpec)
    conditions: list[ConditionClause] = Field(default_factory=list)
    evidence: EvidenceBundle = Field(default_factory=EvidenceBundle)
    stage: EvalStage = "candidate"
    source_status: str | None = None
    source_id: str | None = None
    provenance: dict[str, Any] = Field(default_factory=dict)


class PredictionBatch(BaseModel):
    stage: EvalStage
    source: dict[str, Any] = Field(default_factory=dict)
    predictions: list[PredictionRecord] = Field(default_factory=list)


class MatchPair(BaseModel):
    gold_id: str
    prediction_id: str
    fields: dict[str, bool] = Field(default_factory=dict)


class MatchResult(BaseModel):
    pairs: list[MatchPair] = Field(default_factory=list)
    unmatched_gold: list[str] = Field(default_factory=list)
    unmatched_predictions: list[str] = Field(default_factory=list)
    duplicates: list[str] = Field(default_factory=list)
    ambiguous: list[str] = Field(default_factory=list)


class EvaluationScope(BaseModel):
    document_ids: list[str] = Field(default_factory=list)
    parameter_identities: list[str] = Field(default_factory=list)
    source_scope: str = "document"
    split: SplitName = "development"
    stage: EvalStage = "validated"
