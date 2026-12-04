"""State and reducers for the document-level LangGraph workflow."""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Any, TypedDict

from app.schemas.document_workflow import (
    DocumentPlan,
    DocumentRequest,
    DocumentSummary,
    DocumentVerdict,
    ReviewItem,
    ReviewRecord,
    ReviewSubmission,
)
from app.schemas.budget import BudgetSummary
from app.schemas.export import ExportResult
from app.schemas.gate import GateResult
from app.schemas.repository import CommitResult
from app.schemas.parameter_workflow import (
    ParameterTask,
    ParameterVerdict,
    VerdictConflict,
)
from app.schemas.validation import ValidationSummary


def _dedupe(values) -> list[str]:
    result: list[str] = []
    for value in values:
        if value and value not in result:
            result.append(value)
    return result


def _verdict_version(verdict: ParameterVerdict) -> int:
    if verdict.conflict is not None:
        return verdict.conflict.candidate_version
    versions = [
        candidate.candidate_version
        for candidate in verdict.candidates
    ]
    return max(versions, default=0)


def _verdict_content(verdict: ParameterVerdict) -> dict[str, Any]:
    return verdict.model_dump(
        mode="json",
        exclude={"reason_codes"},
    )


def _content_hash(verdict: ParameterVerdict) -> str:
    canonical = json.dumps(
        _verdict_content(verdict),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _conflict_hashes(verdict: ParameterVerdict) -> list[str]:
    if verdict.conflict is not None:
        return list(verdict.conflict.content_hashes)
    return [_content_hash(verdict)]


def _make_conflict(
    task_id: str,
    current: ParameterVerdict,
    incoming: ParameterVerdict,
) -> ParameterVerdict:
    """Build a canonical conflict verdict independent of merge order.

    Neither side is selected as trusted: candidates/validations are cleared,
    task status is failed, and both content hashes are retained for audit.
    """

    version = max(
        _verdict_version(current),
        _verdict_version(incoming),
    )
    parameter_name = current.parameter_name
    if current.parameter_name != incoming.parameter_name:
        parameter_name = min(
            current.parameter_name,
            incoming.parameter_name,
        )
    hashes = sorted(set(
        [*_conflict_hashes(current), *_conflict_hashes(incoming)]
    ))
    return ParameterVerdict(
        task_id=task_id,
        parameter_name=parameter_name,
        task_status="failed",
        outcome="system_failed",
        reason_codes=[
            "CONFLICTING_VERDICT",
            "SYSTEM_FAILURE",
        ],
        errors=["CONFLICTING_VERDICT"],
        conflict=VerdictConflict(
            candidate_version=version,
            content_hashes=hashes,
        ),
        summary=ValidationSummary(),
    )


def merge_verdicts(
    left: dict[str, ParameterVerdict] | None,
    right: dict[str, ParameterVerdict] | None,
) -> dict[str, ParameterVerdict]:
    """Merge parameter verdicts by task_id.

    Reducer is order-independent for different task ids. The same task is
    idempotent when content matches; a newer candidate_version wins. A
    same-version content conflict produces a canonical failed verdict with
    neither side trusted, so merge order cannot choose the winner.
    """

    result = dict(left or {})
    for task_id, incoming in (right or {}).items():
        current = result.get(task_id)
        if current is None:
            result[task_id] = incoming
            continue

        current_version = _verdict_version(current)
        incoming_version = _verdict_version(incoming)

        if incoming_version > current_version:
            result[task_id] = incoming
            continue
        if incoming_version < current_version:
            continue

        if _verdict_content(current) == _verdict_content(incoming):
            continue

        result[task_id] = _make_conflict(
            task_id,
            current,
            incoming,
        )
    return result


def merge_worker_trace(
    left: list[str] | None,
    right: list[str] | None,
) -> list[str]:
    """Merge parallel worker traces into a stable, idempotent set."""

    return sorted(set(left or []) | set(right or []))


class DocumentState(TypedDict, total=False):
    request: DocumentRequest
    run_id: str
    document_id: str
    context: dict[str, Any]
    plan: DocumentPlan | None
    tasks: dict[str, ParameterTask]
    verdicts: Annotated[
        dict[str, ParameterVerdict],
        merge_verdicts,
    ]
    collected_verdicts: list[ParameterVerdict]
    summary: DocumentSummary
    status: str
    outcome: str
    route: str
    reason_codes: list[str]
    errors: list[str]
    trace: list[str]
    worker_trace: Annotated[list[str], merge_worker_trace]
    budget_summary: BudgetSummary | None
    review_batch: list[ReviewItem]
    review_history: list[ReviewRecord]
    review_action_ids: list[str]
    review_submissions: list[ReviewSubmission]
    review_state: str
    review_generation: int
    gate_result: GateResult | None
    gate_history: list[GateResult]
    commit_result: CommitResult | None
    commit_error: str | None
    export_result: ExportResult | None
    export_error: str | None
    final_verdict: DocumentVerdict
