"""Run-level budget schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class BudgetLimits(BaseModel):
    """Limits for one run. ``None`` means unlimited for that dimension."""

    model_requests: int | None = Field(default=None, ge=0)
    tool_calls: int | None = Field(default=None, ge=0)
    tokens: int | None = Field(default=None, ge=0)
    runtime_seconds: float | None = Field(default=None, ge=0)
    retries: int | None = Field(default=None, ge=0)
    model_token_reservation: int = Field(default=0, ge=0)


class BudgetReservation(BaseModel):
    reservation_id: str
    kind: Literal["model_request", "tool_call"]
    scope: str
    reserved_tokens: int = 0
    created_at: str


class BudgetSummary(BaseModel):
    run_id: str
    limits: BudgetLimits = Field(default_factory=BudgetLimits)
    model_requests: int = 0
    tool_calls: int = 0
    tokens: int = 0
    retries: int = 0
    reserved_tokens: int = 0
    overage_tokens: int = 0
    uncertain_model_requests: int = 0
    uncertain_tokens: int = 0
    elapsed_seconds: float = 0.0
    paused_seconds: float = 0.0
    pending_model_requests: int = 0
    exhausted: bool = False
    exhausted_scope: str | None = None
    reason_codes: list[str] = Field(default_factory=list)
    started_at: str
    updated_at: str
