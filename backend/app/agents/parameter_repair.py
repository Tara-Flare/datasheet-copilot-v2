"""Repair Controller for the Parameter Graph.

Repair is deterministic and evidence-targeted:

- field repairs (conditions/unit/value) use the already-cited EvidenceRef;
- FOOTNOTE_MISSING repairs call read_footnotes through ToolExecutor once per
  table and verify marker, table binding, document identity and store hash.

No LLM or full-document re-extraction is used.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.parsing.normalization import parse_number
from app.schemas.candidate import ParameterCandidate, ToolCallTrace
from app.schemas.parameter_workflow import RepairRecord
from app.schemas.validation import ValidationReport, ValidationResult
from app.validation.v2_validator import (
    available_value_fields,
    normalize_comparison,
    normalize_value_type,
    resolve_condition_context,
)


CONDITION_CODES = {
    "CONDITION_MISSING",
    "CONDITION_PARTIAL",
    "CONDITION_NOT_IN_EVIDENCE",
}

UNIT_CODES = {
    "UNIT_MISSING",
    "UNIT_MISMATCH",
    "UNIT_NOT_IN_EVIDENCE",
}

VALUE_CODES = {
    "VALUE_TYPE_MISSING",
    "VALUE_TYPE_AMBIGUOUS",
    "VALUE_TYPE_MISMATCH",
    "VALUE_NOT_IN_EVIDENCE",
    "VALUE_NOT_NUMERIC",
    "VALUE_AMBIGUOUS",
}

REPAIRABLE_CODES = CONDITION_CODES | UNIT_CODES | VALUE_CODES

NON_REPAIRABLE_CODES = {
    "NO_TABLE_ROW_EVIDENCE",
    "MULTIPLE_ROW_EVIDENCE",
    "PARAMETER_NAME_MISSING",
    "PARAMETER_NAME_MISMATCH",
    "PARAMETER_ROW_MISMATCH",
    "ROW_IDENTITY_CONDITION_MISMATCH",
    "AUXILIARY_EVIDENCE_INVALID",
    "AUXILIARY_EVIDENCE_DOCUMENT_MISMATCH",
    "AUXILIARY_EVIDENCE_HASH_MISMATCH",
    "AUXILIARY_EVIDENCE_SECTION_MISMATCH",
    "AUXILIARY_EVIDENCE_PAGE_MISMATCH",
    "CONDITION_CONFLICT",
    "EXCLUDED_SOURCE_SECTION",
    "SOURCE_SECTION_MISMATCH",
    "SOURCE_LOCATION_MISSING",
    "SOURCE_TABLE_NOT_FOUND",
    "SOURCE_PAGE_MISMATCH",
    "SOURCE_ROW_INVALID",
    "SOURCE_EVIDENCE_MISSING",
    "EVIDENCE_MISMATCH",
    "EVIDENCE_DOCUMENT_MISMATCH",
    "EVIDENCE_ID_MISMATCH",
    "VARIANT_UNKNOWN",
    "VARIANT_MISMATCH",
    "VARIANT_AMBIGUOUS",
    "MIN_TYP_MAX_ORDER",
    "VALUE_FIELD_MISSING",
    "SOURCE_VALUE_NOT_SINGLE",
    "UNIT_UNSUPPORTED",
    "VALUE_TYPE_INVALID",
}

FOOTNOTE_MISSING_RE = re.compile(r"^FOOTNOTE_MISSING:\((\d+)\)$")


@dataclass(frozen=True)
class RepairDecision:
    status: str
    action: str
    candidate: ParameterCandidate | None = None
    before: dict[str, Any] = field(default_factory=dict)
    after: dict[str, Any] = field(default_factory=dict)
    error_codes: list[str] = field(default_factory=list)
    tool_trace: list[ToolCallTrace] = field(default_factory=list)


@dataclass
class RepairRoundResult:
    candidates: list[ParameterCandidate]
    history: list[RepairRecord]
    actions_used: int
    applied: int
    attempted: int
    budget_exhausted: bool = False
    tool_budget_exhausted: bool = False
    footnote_tables: set[int] = field(default_factory=set)


def _evidence_row(candidate: ParameterCandidate):
    rows = [
        ref
        for ref in candidate.evidence_refs
        if ref.kind == "table_row"
    ]
    return rows[0] if len(rows) == 1 else None


def _snapshot(candidate: ParameterCandidate) -> dict[str, Any]:
    return {
        "candidate_version": candidate.candidate_version,
        "value_type": candidate.value_type,
        "raw_value": candidate.raw_value,
        "unit": candidate.unit,
        "test_conditions": candidate.test_conditions,
        "evidence_ids": [
            ref.evidence_id for ref in candidate.evidence_refs
        ],
    }


def _has_non_repairable_code(codes: list[str]) -> bool:
    for code in codes:
        if code in NON_REPAIRABLE_CODES:
            return True
        if code.startswith("FOOTNOTE_") and not code.startswith(
            "FOOTNOTE_MISSING:"
        ):
            return True
    return False


def is_repairable(
    validation: ValidationResult,
    *,
    footnote_repair_available: bool = False,
) -> bool:
    codes = list(validation.error_codes)
    if not codes or _has_non_repairable_code(codes):
        return False
    if any(
        code.startswith("FOOTNOTE_MISSING:") for code in codes
    ):
        return footnote_repair_available
    return any(code in REPAIRABLE_CODES for code in codes)


def has_repairable_candidate(
    candidates: list[ParameterCandidate],
    report: ValidationReport,
    *,
    footnote_repair_available: bool = False,
) -> bool:
    for candidate, result in zip(candidates, report.results):
        if result.status == "validated":
            continue
        if (
            is_repairable(
                result,
                footnote_repair_available=footnote_repair_available,
            )
            and _evidence_row(candidate) is not None
        ):
            return True
    return False


def _markers_from_codes(codes: list[str]) -> list[str]:
    markers = set()
    for code in codes:
        match = FOOTNOTE_MISSING_RE.match(code)
        if match:
            markers.add(f"({match.group(1)})")
    return sorted(markers)


def _footnote_matches(
    ref,
    *,
    marker: str,
    table_id: int,
    document_id: str | None,
    store,
) -> bool:
    if ref.kind != "footnote":
        return False
    if table_id not in ref.table_ids:
        return False
    if document_id is not None and ref.document_id != document_id:
        return False
    if not normalize_comparison(ref.text).startswith(
        normalize_comparison(marker)
    ):
        return False

    try:
        expected = store.get(ref.evidence_id)
    except Exception:  # noqa: BLE001 - store boundary
        return False

    return (
        expected.kind == "footnote"
        and expected.document_id == ref.document_id
        and expected.source_hash == ref.source_hash
        and table_id in expected.table_ids
    )


def repair_missing_footnotes(
    candidate: ParameterCandidate,
    validation: ValidationResult,
    *,
    footnote_executor,
    validator,
    attempted_tables: set[int],
) -> RepairDecision:
    codes = list(validation.error_codes)
    markers = _markers_from_codes(codes)
    before = _snapshot(candidate)
    row = _evidence_row(candidate)

    if not markers or row is None or row.table_id is None:
        return RepairDecision(
            status="not_repairable",
            action="footnote",
            before=before,
            after=before,
            error_codes=codes,
        )

    table_id = row.table_id
    tool_trace: list[ToolCallTrace] = []
    already_queried = table_id in attempted_tables

    if already_queried:
        footnotes = list(
            validator.evidence_store.footnotes_for_table(table_id)
        )
    else:
        before_trace = len(footnote_executor.trace)
        tool_result = footnote_executor.execute(
            "read_footnotes",
            {"table_id": table_id},
        )
        tool_trace = list(footnote_executor.trace[before_trace:])
        attempted_tables.add(table_id)

        if not tool_result.ok:
            status = (
                "budget_exhausted"
                if (
                    tool_result.error_code == "TOOL_BUDGET_EXHAUSTED"
                    or (
                        tool_result.error_code is not None
                        and (
                            tool_result.error_code.endswith("_EXHAUSTED")
                            or tool_result.error_code
                            == "GLOBAL_BUDGET_EXHAUSTED"
                        )
                    )
                )
                else "tool_error"
            )
            return RepairDecision(
                status=status,
                action="footnote",
                before=before,
                after=before,
                error_codes=codes,
                tool_trace=tool_trace,
            )

        footnotes = [
            ref
            for ref in tool_result.evidence_refs
            if ref.kind == "footnote"
        ]

    matched = []
    for marker in markers:
        matches = [
            ref
            for ref in footnotes
            if _footnote_matches(
                ref,
                marker=marker,
                table_id=table_id,
                document_id=row.document_id,
                store=validator.evidence_store,
            )
        ]
        if matches:
            matched.append(
                sorted(matches, key=lambda ref: ref.evidence_id)[0]
            )

    if not matched:
        return RepairDecision(
            status="duplicate_query" if already_queried else "no_match",
            action="footnote",
            before=before,
            after=before,
            error_codes=codes,
            tool_trace=tool_trace,
        )

    existing = {
        ref.evidence_id for ref in candidate.evidence_refs
    }
    new_refs = [
        ref for ref in matched if ref.evidence_id not in existing
    ]
    if not new_refs:
        return RepairDecision(
            status="no_change",
            action="footnote",
            before=before,
            after=before,
            error_codes=codes,
            tool_trace=tool_trace,
        )

    repaired = candidate.model_copy(update={
        "evidence_refs": [
            *candidate.evidence_refs,
            *new_refs,
        ],
        "candidate_version": candidate.candidate_version + 1,
        "status": "pending_review",
        "notes": [],
        "validation": None,
    })
    return RepairDecision(
        status="applied",
        action="footnote",
        candidate=repaired,
        before=before,
        after=_snapshot(repaired),
        error_codes=codes,
        tool_trace=tool_trace,
    )


def repair_candidate(
    candidate: ParameterCandidate,
    validation: ValidationResult,
    evidence,
    *,
    document_index=None,
    validator=None,
) -> RepairDecision:
    codes = list(validation.error_codes)
    if (
        validation.status == "validated"
        or not codes
        or _has_non_repairable_code(codes)
        or any(
            code.startswith("FOOTNOTE_MISSING:") for code in codes
        )
    ):
        return RepairDecision(
            status="not_repairable",
            action="none",
            error_codes=codes,
        )

    before = _snapshot(candidate)
    updates: dict[str, Any] = {}
    action = "none"

    if any(code in CONDITION_CODES for code in codes):
        action = "conditions"
        new_conditions = evidence.test_conditions
        if validator is not None:
            assembled = validator.assemble_conditions(
                candidate.evidence_refs,
                candidate.value_type,
                candidate.raw_value,
            )
            if assembled:
                new_conditions = assembled
        elif document_index is not None:
            context = resolve_condition_context(
                document_index,
                evidence,
                candidate.evidence_refs,
            )
            if context.conflicts:
                return RepairDecision(
                    status="not_repairable",
                    action=action,
                    before=before,
                    after=before,
                    error_codes=codes,
                )
            new_conditions = context.effective_conditions
        if new_conditions == candidate.test_conditions:
            return RepairDecision(
                status="no_change",
                action=action,
                before=before,
                after=before,
                error_codes=codes,
            )
        updates["test_conditions"] = new_conditions
        updates["conditions_assembled"] = True

    elif any(code in UNIT_CODES for code in codes):
        action = "unit"
        new_unit = evidence.raw_unit
        if new_unit == candidate.unit:
            return RepairDecision(
                status="no_change",
                action=action,
                before=before,
                after=before,
                error_codes=codes,
            )
        updates["unit"] = new_unit

    elif any(code in VALUE_CODES for code in codes):
        action = "value"
        available, ambiguous = available_value_fields(evidence)
        value_type = normalize_value_type(candidate.value_type)
        if value_type is None:
            if len(available) == 1:
                value_type = next(iter(available))
            else:
                return RepairDecision(
                    status="not_repairable",
                    action=action,
                    before=before,
                    after=before,
                    error_codes=codes,
                )

        if value_type in ambiguous or value_type not in available:
            return RepairDecision(
                status="not_repairable",
                action=action,
                before=before,
                after=before,
                error_codes=codes,
            )

        source_value = available[value_type]
        if parse_number(source_value) is None:
            return RepairDecision(
                status="not_repairable",
                action=action,
                before=before,
                after=before,
                error_codes=codes,
            )

        if (
            candidate.value_type == value_type
            and candidate.raw_value == source_value
        ):
            return RepairDecision(
                status="no_change",
                action=action,
                before=before,
                after=before,
                error_codes=codes,
            )

        updates["value_type"] = value_type
        updates["raw_value"] = source_value
    else:
        return RepairDecision(
            status="not_repairable",
            action="none",
            before=before,
            after=before,
            error_codes=codes,
        )

    updates["candidate_version"] = candidate.candidate_version + 1
    updates["status"] = "pending_review"
    updates["notes"] = []
    updates["validation"] = None
    repaired = candidate.model_copy(update=updates)

    return RepairDecision(
        status="applied",
        action=action,
        candidate=repaired,
        before=before,
        after=_snapshot(repaired),
        error_codes=codes,
    )


def repair_round(
    candidates: list[ParameterCandidate],
    report: ValidationReport,
    *,
    round_number: int,
    budget: int,
    actions_used: int,
    footnote_executor=None,
    validator=None,
    footnote_tables: set[int] | None = None,
) -> RepairRoundResult:
    """Apply at most one repair category per failed Candidate."""

    updated = list(candidates)
    history: list[RepairRecord] = []
    applied = 0
    attempted = 0
    budget_exhausted = False
    tool_budget_exhausted = False
    attempted_tables = set(footnote_tables or [])
    footnote_available = (
        footnote_executor is not None and validator is not None
    )

    for index, (candidate, result) in enumerate(
        zip(candidates, report.results),
        start=1,
    ):
        if result.status == "validated":
            continue
        if not is_repairable(
            result,
            footnote_repair_available=footnote_available,
        ):
            continue

        if actions_used >= budget:
            budget_exhausted = True
            break

        evidence = _evidence_row(candidate)
        if evidence is None:
            continue

        attempted += 1
        if (
            footnote_available
            and any(
                code.startswith("FOOTNOTE_MISSING:")
                for code in result.error_codes
            )
        ):
            decision = repair_missing_footnotes(
                candidate,
                result,
                footnote_executor=footnote_executor,
                validator=validator,
                attempted_tables=attempted_tables,
            )
            if decision.status == "budget_exhausted":
                tool_budget_exhausted = True
        else:
            decision = repair_candidate(
                candidate,
                result,
                evidence,
                document_index=(
                    validator.document_index
                    if validator is not None
                    else None
                ),
                validator=validator,
            )

        history.append(
            RepairRecord(
                round=round_number,
                candidate_index=index,
                candidate_id=candidate.candidate_id,
                action=decision.action,
                status=decision.status,
                error_codes=decision.error_codes,
                evidence_ids=(
                    decision.after.get("evidence_ids")
                    or [
                        ref.evidence_id
                        for ref in candidate.evidence_refs
                    ]
                ),
                before=decision.before,
                after=decision.after,
                tool_trace=decision.tool_trace,
            )
        )

        if decision.status != "applied" or decision.candidate is None:
            if tool_budget_exhausted:
                break
            continue

        updated[index - 1] = decision.candidate
        actions_used += 1
        applied += 1

    return RepairRoundResult(
        candidates=updated,
        history=history,
        actions_used=actions_used,
        applied=applied,
        attempted=attempted,
        budget_exhausted=budget_exhausted,
        tool_budget_exhausted=tool_budget_exhausted,
        footnote_tables=attempted_tables,
    )
