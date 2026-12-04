"""Document-level HITL review application.

Approve/correct never assign validation status directly. They build a new
candidate version and call the injected Parameter Graph revalidation callback,
which uses the same V2Validator. Reject is a separate terminal review state.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable

from app.schemas.candidate import ParameterCandidate
from app.schemas.document_workflow import (
    ReviewCorrection,
    ReviewItem,
    ReviewRecord,
    ReviewSubmission,
)
from app.schemas.parameter_workflow import ParameterVerdict
from app.schemas.validation import ValidationSummary


REVIEW_PENDING_STATUSES = {"pending_review", "correctable"}
REVIEW_ACTIVE_STATUSES = REVIEW_PENDING_STATUSES | {"invalid"}

Revalidate = Callable[
    [
        ParameterVerdict,
        list[ParameterCandidate],
        list[ParameterCandidate],
    ],
    ParameterVerdict | None,
]


def _dedupe(values: Iterable[str]) -> list[str]:
    result: list[str] = []
    for value in values:
        if value and value not in result:
            result.append(value)
    return result


def _snapshot(candidate: ParameterCandidate | None) -> dict[str, Any]:
    if candidate is None:
        return {}
    return {
        "candidate_id": candidate.candidate_id,
        "candidate_version": candidate.candidate_version,
        "parameter_name": candidate.parameter_name,
        "raw_value": candidate.raw_value,
        "value_type": candidate.value_type,
        "unit": candidate.unit,
        "test_conditions": candidate.test_conditions,
        "variant": candidate.variant,
        "review_status": candidate.review_status,
        "validation_status": (
            candidate.validation.status
            if candidate.validation is not None
            else None
        ),
        "error_codes": (
            list(candidate.validation.error_codes)
            if candidate.validation is not None
            else []
        ),
    }


def _summary(candidates: list[ParameterCandidate]) -> ValidationSummary:
    summary = ValidationSummary(total=len(candidates))
    for candidate in candidates:
        result = candidate.validation
        if result is None:
            continue
        current = getattr(summary, result.status, None)
        if current is not None:
            setattr(summary, result.status, current + 1)
    return summary


def _recompute_verdict(verdict: ParameterVerdict) -> ParameterVerdict:
    candidates = list(verdict.candidates)
    active = [
        candidate
        for candidate in candidates
        if candidate.review_status != "rejected"
    ]
    summary = _summary(active)
    validations = [
        candidate.validation
        for candidate in candidates
        if candidate.validation is not None
    ]
    pending = any(
        candidate.validation is not None
        and candidate.validation.status in REVIEW_PENDING_STATUSES
        for candidate in active
    )
    awaiting_review = any(
        candidate.review_status == "pending"
        and candidate.validation is not None
        and candidate.validation.status in REVIEW_ACTIVE_STATUSES
        for candidate in active
    )

    if not active:
        task_status = "failed"
    elif summary.validated == len(active):
        task_status = "succeeded"
    elif summary.validated > 0:
        task_status = "partially_succeeded"
    elif pending or awaiting_review:
        task_status = "awaiting_review"
    else:
        task_status = "failed"

    outcome = "records_found" if candidates else "system_failed"
    return verdict.model_copy(update={
        "task_status": task_status,
        "outcome": outcome,
        "review_required": pending or awaiting_review,
        "validations": validations,
        "summary": summary,
    })


def build_review_batch(
    verdicts: list[ParameterVerdict],
) -> list[ReviewItem]:
    items: list[ReviewItem] = []
    for verdict in sorted(
        verdicts,
        key=lambda value: value.task_id,
    ):
        for candidate in verdict.candidates:
            if candidate.review_status == "rejected":
                continue
            result = candidate.validation
            if result is None:
                continue
            if (
                result.status in REVIEW_PENDING_STATUSES
                or (
                    result.status == "invalid"
                    and candidate.review_status == "pending"
                )
            ):
                if candidate.candidate_id is None:
                    continue
                items.append(ReviewItem(
                    task_id=verdict.task_id,
                    parameter_name=verdict.parameter_name,
                    candidate_id=candidate.candidate_id,
                    candidate_version=candidate.candidate_version,
                    validation_status=result.status,
                    error_codes=list(result.error_codes),
                ))
    return items


def _find_candidate(
    verdicts: list[ParameterVerdict],
    candidate_id: str,
) -> tuple[int, int, ParameterVerdict, ParameterCandidate] | None:
    for verdict_index, verdict in enumerate(verdicts):
        for candidate_index, candidate in enumerate(verdict.candidates):
            if candidate.candidate_id == candidate_id:
                return (
                    verdict_index,
                    candidate_index,
                    verdict,
                    candidate,
                )
    return None


def _remember_original(
    verdict: ParameterVerdict,
    candidate: ParameterCandidate,
) -> ParameterVerdict:
    if any(
        item.candidate_id == candidate.candidate_id
        and item.candidate_version == candidate.candidate_version
        for item in verdict.original_candidates
    ):
        return verdict
    return verdict.model_copy(update={
        "original_candidates": [
            *verdict.original_candidates,
            candidate,
        ],
    })


def _correction_updates(
    correction: ReviewCorrection | None,
) -> dict[str, Any]:
    if correction is None:
        return {}
    return correction.model_dump(exclude_none=True)


def _replace_candidate(
    verdict: ParameterVerdict,
    candidate_index: int,
    candidate: ParameterCandidate,
) -> ParameterVerdict:
    candidates = list(verdict.candidates)
    candidates[candidate_index] = candidate
    return verdict.model_copy(update={"candidates": candidates})


def _apply_one(
    verdicts: list[ParameterVerdict],
    submission: ReviewSubmission,
    *,
    revalidate: Revalidate,
    processed_action_ids: set[str],
) -> ReviewRecord:
    if submission.action_id in processed_action_ids:
        return ReviewRecord(
            action_id=submission.action_id,
            action=submission.action,
            candidate_id=submission.candidate_id,
            candidate_version=submission.candidate_version,
            status="duplicate_action",
            reason_codes=["REVIEW_DUPLICATE_ACTION"],
            reason=submission.reason,
        )

    processed_action_ids.add(submission.action_id)
    found = _find_candidate(verdicts, submission.candidate_id)
    if found is None:
        return ReviewRecord(
            action_id=submission.action_id,
            action=submission.action,
            candidate_id=submission.candidate_id,
            candidate_version=submission.candidate_version,
            status="not_found",
            reason_codes=["REVIEW_TARGET_NOT_FOUND"],
            reason=submission.reason,
        )

    verdict_index, candidate_index, verdict, candidate = found
    before = _snapshot(candidate)

    if candidate.candidate_version != submission.candidate_version:
        return ReviewRecord(
            action_id=submission.action_id,
            action=submission.action,
            task_id=verdict.task_id,
            candidate_id=submission.candidate_id,
            candidate_version=submission.candidate_version,
            status="stale_version",
            reason_codes=["REVIEW_VERSION_CONFLICT"],
            before=before,
            after=before,
            reason=submission.reason,
        )

    validation_status = (
        candidate.validation.status
        if candidate.validation is not None
        else None
    )
    if validation_status == "validated":
        return ReviewRecord(
            action_id=submission.action_id,
            action=submission.action,
            task_id=verdict.task_id,
            candidate_id=submission.candidate_id,
            candidate_version=submission.candidate_version,
            status="not_reviewable",
            reason_codes=["REVIEW_ALREADY_VALIDATED"],
            before=before,
            after=before,
            reason=submission.reason,
        )

    if submission.action == "approve":
        eligible = REVIEW_PENDING_STATUSES
    elif submission.action == "correct":
        eligible = REVIEW_ACTIVE_STATUSES
    else:
        eligible = None
    if eligible is not None and validation_status not in eligible:
        return ReviewRecord(
            action_id=submission.action_id,
            action=submission.action,
            task_id=verdict.task_id,
            candidate_id=submission.candidate_id,
            candidate_version=submission.candidate_version,
            status="not_reviewable",
            reason_codes=["REVIEW_NOT_ELIGIBLE"],
            before=before,
            after=before,
            reason=submission.reason,
        )

    if submission.action == "reject":
        verdict = _remember_original(verdict, candidate)
        updated = candidate.model_copy(update={
            "candidate_version": candidate.candidate_version + 1,
            "review_status": "rejected",
        })
        verdicts[verdict_index] = _replace_candidate(
            verdict,
            candidate_index,
            updated,
        )
        return ReviewRecord(
            action_id=submission.action_id,
            action=submission.action,
            task_id=verdict.task_id,
            candidate_id=submission.candidate_id,
            candidate_version=submission.candidate_version,
            status="applied",
            reason_codes=["REVIEW_REJECTED"],
            revalidated=False,
            validation_status=(
                updated.validation.status
                if updated.validation is not None
                else None
            ),
            before=before,
            after=_snapshot(updated),
            reason=submission.reason,
        )

    updates = _correction_updates(submission.correction)
    if submission.action == "correct" and not updates:
        return ReviewRecord(
            action_id=submission.action_id,
            action=submission.action,
            task_id=verdict.task_id,
            candidate_id=submission.candidate_id,
            candidate_version=submission.candidate_version,
            status="invalid_correction",
            reason_codes=["REVIEW_CORRECTION_EMPTY"],
            before=before,
            after=before,
            reason=submission.reason,
        )

    if submission.action == "approve":
        proposed = candidate.model_copy(update={
            "candidate_version": candidate.candidate_version + 1,
            "status": "pending_review",
            "review_status": "pending",
            "validation": None,
        })
    else:
        proposed = candidate.model_copy(update={
            **updates,
            "candidate_version": candidate.candidate_version + 1,
            "status": "pending_review",
            "review_status": "pending",
            "notes": [],
            "validation": None,
        })

    verdict = _remember_original(verdict, candidate)
    candidates = list(verdict.candidates)
    candidates[candidate_index] = proposed
    revalidated = revalidate(
        verdict,
        candidates,
        list(verdict.original_candidates),
    )
    if (
        revalidated is None
        or revalidated.task_id != verdict.task_id
        or revalidated.parameter_name != verdict.parameter_name
    ):
        return ReviewRecord(
            action_id=submission.action_id,
            action=submission.action,
            task_id=verdict.task_id,
            candidate_id=submission.candidate_id,
            candidate_version=submission.candidate_version,
            status="revalidation_unavailable",
            reason_codes=["REVALIDATION_UNAVAILABLE"],
            before=before,
            after=before,
            reason=submission.reason,
        )

    target = next(
        (
            item
            for item in revalidated.candidates
            if item.candidate_id == submission.candidate_id
        ),
        None,
    )
    if target is None:
        return ReviewRecord(
            action_id=submission.action_id,
            action=submission.action,
            task_id=verdict.task_id,
            candidate_id=submission.candidate_id,
            candidate_version=submission.candidate_version,
            status="revalidation_unavailable",
            reason_codes=["REVALIDATION_TARGET_MISSING"],
            before=before,
            after=before,
            reason=submission.reason,
        )

    target_status = (
        target.validation.status
        if target.validation is not None
        else None
    )
    if target_status == "validated":
        target = target.model_copy(update={
            "review_status": (
                "approved"
                if submission.action == "approve"
                else "corrected"
            ),
        })
        status = "applied"
        reason_codes = []
    else:
        # Failed manual revalidation remains reviewable, but only a new
        # ReviewSubmission can start the next round.
        target = target.model_copy(update={"review_status": "pending"})
        status = "revalidation_failed"
        reason_codes = list(
            target.validation.error_codes
            if target.validation is not None
            else []
        )

    target_index = next(
        index
        for index, item in enumerate(revalidated.candidates)
        if item.candidate_id == submission.candidate_id
    )
    revalidated = _replace_candidate(
        revalidated,
        target_index,
        target,
    )
    verdicts[verdict_index] = revalidated

    return ReviewRecord(
        action_id=submission.action_id,
        action=submission.action,
        task_id=verdict.task_id,
        candidate_id=submission.candidate_id,
        candidate_version=submission.candidate_version,
        status=status,
        reason_codes=_dedupe(reason_codes),
        revalidated=True,
        validation_status=target_status,
        before=before,
        after=_snapshot(target),
        reason=submission.reason,
    )


def apply_review_submissions(
    verdicts: list[ParameterVerdict],
    submissions: list[ReviewSubmission],
    *,
    revalidate: Revalidate,
    processed_action_ids: Iterable[str] | None = None,
) -> tuple[
    list[ParameterVerdict],
    list[ReviewRecord],
    list[str],
    list[ReviewItem],
]:
    updated = [
        verdict.model_copy(deep=True)
        for verdict in verdicts
    ]
    processed = set(processed_action_ids or [])
    history: list[ReviewRecord] = []

    for submission in submissions:
        history.append(_apply_one(
            updated,
            submission,
            revalidate=revalidate,
            processed_action_ids=processed,
        ))

    updated = [_recompute_verdict(verdict) for verdict in updated]
    return (
        updated,
        history,
        sorted(processed),
        build_review_batch(updated),
    )


def normalize_review_submissions(value: Any) -> list[ReviewSubmission]:
    """Accept one submission, a list, or a {'submissions': [...]} payload."""

    if value is None:
        return []
    if isinstance(value, ReviewSubmission):
        return [value]
    if isinstance(value, dict):
        if "submissions" in value:
            value = value["submissions"]
        else:
            value = [value]
    if isinstance(value, (list, tuple)):
        return [
            item
            if isinstance(item, ReviewSubmission)
            else ReviewSubmission.model_validate(item)
            for item in value
        ]
    raise ValueError("invalid review submission payload")
