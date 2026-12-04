"""Public schemas for the unified Run Service."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.schemas.budget import BudgetSummary
from app.schemas.document_workflow import (
    DocumentSummary,
    DocumentVerdict,
    ReviewItem,
)


class RunStatus(BaseModel):
    """Snapshot of one persisted document run.

    ``exists=False`` is returned for an unknown run id; lifecycle methods such
    as ``resume_run`` raise a typed error instead of guessing.
    """

    run_id: str
    exists: bool
    document_id: str | None = None
    skill_id: str | None = None
    skill_version: str | None = None
    status: str = "not_found"
    outcome: str | None = None
    review_state: str = "none"
    review_required: bool = False
    review_batch: list[ReviewItem] = Field(default_factory=list)
    next_nodes: list[str] = Field(default_factory=list)
    reason_codes: list[str] = Field(default_factory=list)
    summary: DocumentSummary | None = None
    budget_summary: BudgetSummary | None = None
    verdict: DocumentVerdict | None = None
