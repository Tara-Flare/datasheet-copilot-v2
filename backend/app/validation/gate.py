"""Record-level Quality Gate for the Document Graph.

This module does not write to a database and does not create a second set of
parameter-validation rules. It consumes the existing ParameterVerdict /
ValidationResult / EvidenceStore state and applies record-level commit
eligibility checks.
"""

from __future__ import annotations

from collections import defaultdict
from app.schemas.document import EvidenceRef
from app.schemas.gate import (
    GateCounts,
    GateRecord,
    GateResult,
)
from app.schemas.parameter_workflow import (
    ParameterCandidate,
    ParameterVerdict,
)
from app.skills.loader import get_ldo_skill
from app.skills.schema import SkillManifest
from app.skills.versioning import ensure_skill_matches
from app.validation.v2_validator import (
    V2Validator,
    normalize_comparison,
    normalize_value_type,
)


VALIDATED = "validated"
REVIEW_STATUSES = {"pending_review", "correctable"}
REJECTED_STATUSES = {
    "invalid",
    "not_found",
    "not_disclosed",
    "out_of_scope",
}
REVIEW_STATES = {"pending", "approved", "corrected"}


def _dedupe(values) -> list[str]:
    result: list[str] = []
    for value in values:
        if value and value not in result:
            result.append(value)
    return result


def _citations_are_document_common(
    candidate: ParameterCandidate,
    validator: V2Validator,
) -> bool:
    """Return True when cited tables are not split by part/variant.

    A no-variant candidate is document scope when every cited table is a
    common specification table. Tables with a part-number/variant column are
    variant-specific and still require an explicit selection.
    """

    index = validator.document_index
    table_ids = {
        ref.table_id
        for ref in candidate.evidence_refs
        if ref.table_id is not None
    }
    if not table_ids:
        return False
    for table_id in table_ids:
        table = index.get_table(table_id)
        if table is None:
            return False
        for column in table.columns:
            header = str(column or "").casefold()
            if "part number" in header or "variant" in header:
                return False
    return True


def _variant_scope(
    candidate: ParameterCandidate,
    validator: V2Validator,
) -> tuple[str, str]:
    index = validator.document_index
    if candidate.variant:
        if index.variants and candidate.variant in index.variants:
            return candidate.variant, "explicit_variant"
        if not index.variants:
            return candidate.variant, "unconfirmed_no_variant_list"
        return candidate.variant, "unconfirmed_variant"

    if not index.variants:
        return "*", "document_no_variants"

    base_parts = {
        variant.split("/", 1)[0].strip()
        for variant in index.variants
        if variant.split("/", 1)[0].strip()
    }
    part_base = (
        index.part_number.split("/", 1)[0].strip()
        if index.part_number
        else ""
    )
    if part_base and base_parts == {part_base}:
        return "*", "same_base_part_number"
    prefix = _common_prefix(sorted(base_parts))
    if (
        part_base
        and len(prefix) >= 4
        and part_base.startswith(prefix)
        and _citations_are_document_common(candidate, validator)
    ):
        return "*", "document_common_table"
    return "*", "unconfirmed_document_scope"


def _common_prefix(values: list[str]) -> str:
    if not values:
        return ""
    prefix = values[0]
    for value in values[1:]:
        while not value.startswith(prefix):
            prefix = prefix[:-1]
            if not prefix:
                return ""
    return prefix.rstrip("-_ /")


def _business_identity(
    verdict: ParameterVerdict,
    candidate: ParameterCandidate,
    validator: V2Validator,
) -> dict[str, str | None]:
    part_number = validator.document_index.part_number or ""
    variant_scope, variant_basis = _variant_scope(
        candidate,
        validator,
    )
    value_type = (
        normalize_value_type(candidate.value_type)
        or candidate.value_type
        or ""
    )
    conditions = normalize_comparison(candidate.test_conditions or "")
    business_key = "|".join([
        part_number,
        variant_scope,
        verdict.parameter_name,
        value_type,
        conditions,
    ])
    return {
        "business_key": business_key,
        "part_number": part_number or None,
        "variant_scope": variant_scope,
        "variant_scope_basis": variant_basis,
        "value_type": value_type or None,
        "normalized_conditions": conditions or None,
        "source_document_id": validator.document_index.document_id,
    }


def _rejection_source(
    classification: str,
    reason_codes: list[str],
) -> str | None:
    if classification not in {"rejected", "hard_fail"}:
        return None
    reasons = set(reason_codes)
    if "REVIEW_REJECTED" in reasons:
        return "human_review"
    if "ABSOLUTE_MAX_NOT_MVP" in reasons:
        return "absolute_maximum"
    if {
        "VALIDATION_NOT_FOUND",
        "NO_CANDIDATE_NOT_FOUND",
    } & reasons:
        return "not_found"
    if {
        "VALIDATION_NOT_DISCLOSED",
        "NO_CANDIDATE_NOT_DISCLOSED",
    } & reasons:
        return "not_disclosed"
    if {
        "VALIDATION_OUT_OF_SCOPE",
        "NO_CANDIDATE_OUT_OF_SCOPE",
    } & reasons:
        return "out_of_scope"
    if "VALIDATION_INVALID" in reasons:
        return "business_invalid"
    if "PARAMETER_NOT_IN_SCOPE" in reasons:
        return "parameter_scope"
    if "SUPERSEDED_CANDIDATE_VERSION" in reasons:
        return "business_key_version"
    if any(reason.startswith("EVIDENCE_") for reason in reasons):
        return "evidence_source"
    if "SOURCE_SECTION_UNCONFIRMED" in reasons:
        return "source_section"
    if any(reason.startswith("VARIANT_") for reason in reasons):
        return "variant"
    if {
        "DUPLICATE_BUSINESS_KEY",
        "VERSION_CONFLICT",
        "CONFLICTING_VERDICT",
        "INDEPENDENT_CANDIDATE_CONFLICT",
    } & reasons:
        return "business_key_conflict"
    if "CANDIDATE_CHAIN_IDENTITY_CONFLICT" in reasons:
        return "candidate_chain"
    if any(reason.startswith("VALIDATION_") for reason in reasons):
        return "validation_binding"
    return "integrity"


def _record(
    verdict: ParameterVerdict,
    candidate: ParameterCandidate | None,
    *,
    classification: str,
    reason_codes: list[str],
    identity: dict[str, str | None] | None = None,
    superseded_by: str | None = None,
) -> GateRecord:
    identity = identity or {}
    reasons = _dedupe(reason_codes)
    return GateRecord(
        task_id=verdict.task_id,
        parameter_name=verdict.parameter_name,
        candidate_id=(
            candidate.candidate_id if candidate is not None else None
        ),
        candidate_version=(
            candidate.candidate_version if candidate is not None else None
        ),
        classification=classification,
        reason_codes=reasons,
        validation_status=(
            candidate.validation.status
            if candidate is not None
            and candidate.validation is not None
            else None
        ),
        review_status=(
            candidate.review_status if candidate is not None else None
        ),
        evidence_ids=(
            [
                ref.evidence_id
                for ref in candidate.evidence_refs
            ]
            if candidate is not None
            else []
        ),
        business_key=identity.get("business_key"),
        part_number=identity.get("part_number"),
        variant_scope=identity.get("variant_scope"),
        variant_scope_basis=identity.get("variant_scope_basis"),
        value_type=identity.get("value_type"),
        normalized_conditions=identity.get("normalized_conditions"),
        source_document_id=identity.get("source_document_id"),
        rejection_source=_rejection_source(
            classification,
            reasons,
        ),
        superseded_by=superseded_by,
    )


def _source_text(
    evidence: EvidenceRef,
    validator: V2Validator,
) -> str:
    index = validator.document_index
    texts = [evidence.text, evidence.parameter_name or ""]

    section_id = evidence.section_id
    if evidence.table_id is not None:
        table = index.get_table(evidence.table_id)
        if table is not None and table.section_id:
            section_id = table.section_id
    if section_id:
        section = index.get_section(section_id)
        if section is not None:
            texts.extend([section.title, section.text])

    return " ".join(texts).casefold()


def _is_absolute_maximum(
    evidence: EvidenceRef,
    validator: V2Validator,
) -> bool:
    text = _source_text(evidence, validator)
    return validator.skill.is_excluded_source(text)


def _evidence_issues(
    candidate: ParameterCandidate,
    validator: V2Validator,
) -> list[str]:
    if not candidate.evidence_refs:
        return ["EVIDENCE_MISSING"]

    index = validator.document_index
    store = validator.evidence_store
    issues: list[str] = []

    for ref in candidate.evidence_refs:
        if ref.document_id != index.document_id:
            issues.append("EVIDENCE_DOCUMENT_MISMATCH")
            continue

        try:
            expected = store.get(ref.evidence_id)
        except Exception:  # noqa: BLE001 - store boundary
            issues.append("EVIDENCE_NOT_FOUND")
            continue

        if expected.document_id != ref.document_id:
            issues.append("EVIDENCE_DOCUMENT_MISMATCH")
        if expected.source_hash != ref.source_hash:
            issues.append("EVIDENCE_SOURCE_MISMATCH")
        if expected.kind != ref.kind:
            issues.append("EVIDENCE_KIND_MISMATCH")

        if ref.table_id is not None:
            table = index.get_table(ref.table_id)
            if table is None:
                issues.append("EVIDENCE_TABLE_NOT_FOUND")
            elif (
                ref.row_index is not None
                and not 0 <= ref.row_index < len(table.rows)
            ):
                issues.append("EVIDENCE_ROW_INVALID")

    return _dedupe(issues)


def _part_issues(
    candidate: ParameterCandidate,
    validator: V2Validator,
) -> list[str]:
    index = validator.document_index
    issues: list[str] = []

    if not index.part_number:
        issues.append("PART_NUMBER_MISSING")

    if candidate.variant and index.variants:
        if candidate.variant not in index.variants:
            issues.append("VARIANT_UNKNOWN")

    for ref in candidate.evidence_refs:
        if (
            ref.part_number
            and index.part_number
            and ref.part_number != index.part_number
        ):
            issues.append("PART_NUMBER_MISMATCH")
        if (
            ref.variant
            and index.variants
            and ref.variant not in index.variants
        ):
            issues.append("VARIANT_UNKNOWN")

    return _dedupe(issues)


def _variant_review_issues(
    candidate: ParameterCandidate,
    validator: V2Validator,
) -> list[str]:
    _, basis = _variant_scope(candidate, validator)
    issues: list[str] = []
    if basis == "unconfirmed_no_variant_list":
        issues.append("VARIANT_UNVERIFIABLE")
    elif basis.startswith("unconfirmed"):
        issues.append("VARIANT_SCOPE_UNCONFIRMED")

    index = validator.document_index
    for ref in candidate.evidence_refs:
        if ref.variant and not index.variants:
            issues.append("VARIANT_UNVERIFIABLE")
    return _dedupe(issues)


def _section_id_for_ref(
    ref: EvidenceRef,
    validator: V2Validator,
) -> str | None:
    index = validator.document_index
    section_id = ref.section_id
    if ref.table_id is not None:
        table = index.get_table(ref.table_id)
        if table is not None and table.section_id:
            section_id = table.section_id
    if not section_id:
        for table_id in ref.table_ids:
            table = index.get_table(table_id)
            if table is not None and table.section_id:
                section_id = table.section_id
                break
    return section_id


def _source_section_issues(
    candidate: ParameterCandidate,
    validator: V2Validator,
) -> list[str]:
    issues: list[str] = []
    index = validator.document_index
    for ref in candidate.evidence_refs:
        section_id = _section_id_for_ref(ref, validator)
        if not section_id or index.get_section(section_id) is None:
            issues.append("SOURCE_SECTION_UNCONFIRMED")
    return _dedupe(issues)


def _conditions_review_issues(
    verdict: ParameterVerdict,
    candidate: ParameterCandidate,
    skill,
) -> list[str]:
    if getattr(candidate, "conditions_assembled", False):
        return []
    text = str(candidate.test_conditions or "").strip()
    if not text:
        return []
    definition = skill.get_parameter(verdict.parameter_name)
    rule = (
        definition.conditions
        if definition is not None
        else None
    )
    max_clauses = rule.max_clauses if rule is not None else 3
    connectors = (
        rule.ambiguous_connectors
        if rule is not None
        else [" and ", " or "]
    )
    normalized = normalize_comparison(text)
    clauses = [
        clause for clause in normalized.split(";") if clause
    ]
    lowered = text.casefold()
    if len(clauses) > max_clauses or any(
        connector in lowered for connector in connectors
    ):
        return ["CONDITIONS_COMPLEX_REVIEW"]
    return []


def _validation_binding_issues(
    verdict: ParameterVerdict,
    candidate: ParameterCandidate,
    validator: V2Validator,
) -> list[str]:
    validation = candidate.validation
    if validation is None:
        return ["VALIDATION_MISSING"]

    issues: list[str] = []
    if (
        validation.candidate_id is None
        or validation.candidate_version is None
        or validation.source_document_id is None
    ):
        issues.append("VALIDATION_BINDING_MISSING")
    if validation.candidate_id != candidate.candidate_id:
        issues.append("VALIDATION_CANDIDATE_MISMATCH")
    if validation.candidate_version != candidate.candidate_version:
        issues.append("STALE_VALIDATION_VERSION")
    if (
        validation.source_document_id
        != validator.document_index.document_id
    ):
        issues.append("VALIDATION_DOCUMENT_MISMATCH")
    if validation.parameter_name != candidate.parameter_name:
        issues.append("VALIDATION_PARAMETER_MISMATCH")
    if normalize_value_type(validation.value_type) != normalize_value_type(
        candidate.value_type
    ):
        issues.append("VALIDATION_VALUE_TYPE_MISMATCH")
    if str(validation.raw_value) != str(candidate.raw_value):
        issues.append("VALIDATION_CONTENT_MISMATCH")
    if normalize_comparison(validation.unit) != normalize_comparison(
        candidate.unit
    ):
        issues.append("VALIDATION_UNIT_MISMATCH")
    if normalize_comparison(
        validation.test_conditions
    ) != normalize_comparison(candidate.test_conditions):
        issues.append("VALIDATION_CONDITIONS_MISMATCH")
    if validation.variant != candidate.variant:
        issues.append("VALIDATION_VARIANT_MISMATCH")
    expected_evidence = {
        ref.evidence_id for ref in candidate.evidence_refs
    }
    if set(validation.evidence_ids) != expected_evidence:
        issues.append("VALIDATION_EVIDENCE_MISMATCH")
    if (
        validation.parameter_name
        != verdict.parameter_name
        or candidate.parameter_name != verdict.parameter_name
    ):
        issues.append("PARAMETER_IDENTITY_MISMATCH")

    return _dedupe(issues)


def _validated_field_issues(
    verdict: ParameterVerdict,
    candidate: ParameterCandidate,
) -> list[str]:
    issues: list[str] = []
    validation = candidate.validation

    if candidate.parameter_name != verdict.parameter_name:
        issues.append("PARAMETER_IDENTITY_MISMATCH")
    if (
        validation is not None
        and validation.parameter_name != verdict.parameter_name
    ):
        issues.append("PARAMETER_IDENTITY_MISMATCH")

    if not str(candidate.raw_value or "").strip():
        issues.append("VALUE_MISSING")

    normalized_type = normalize_value_type(candidate.value_type)
    validation_type = (
        validation.value_type if validation is not None else None
    )
    if normalized_type is None:
        issues.append("VALUE_TYPE_MISSING_OR_INVALID")
    elif validation_type is not None and normalized_type != validation_type:
        issues.append("VALUE_TYPE_MISMATCH")

    if not str(candidate.unit or "").strip():
        issues.append("UNIT_MISSING")
    elif (
        validation is not None
        and validation.unit
        and normalize_comparison(candidate.unit)
        != normalize_comparison(validation.unit)
    ):
        issues.append("UNIT_MISMATCH")

    if not str(candidate.test_conditions or "").strip():
        issues.append("CONDITIONS_MISSING")

    if candidate.candidate_version < 0:
        issues.append("VERSION_INVALID")

    return _dedupe(issues)


def _classify_candidate(
    verdict: ParameterVerdict,
    candidate: ParameterCandidate,
    *,
    validator: V2Validator,
) -> tuple[str, list[str]]:
    if candidate.review_status == "rejected":
        return "rejected", ["REVIEW_REJECTED"]

    if candidate.candidate_version < 0:
        return "hard_fail", ["VERSION_INVALID"]
    if candidate.candidate_id is None:
        return "hard_fail", ["CANDIDATE_ID_MISSING"]

    if candidate.parameter_name != verdict.parameter_name:
        return "hard_fail", ["PARAMETER_IDENTITY_MISMATCH"]

    if verdict.parameter_name not in validator.skill.parameters:
        return "rejected", ["PARAMETER_NOT_IN_SCOPE"]

    if any(
        _is_absolute_maximum(ref, validator)
        for ref in candidate.evidence_refs
    ):
        return "rejected", ["ABSOLUTE_MAX_NOT_MVP"]

    evidence_issues = _evidence_issues(candidate, validator)
    if evidence_issues:
        return "hard_fail", evidence_issues

    source_issues = _source_section_issues(candidate, validator)
    if source_issues:
        return "hard_fail", source_issues

    part_issues = _part_issues(candidate, validator)
    if part_issues:
        return "hard_fail", part_issues

    variant_review = _variant_review_issues(candidate, validator)
    if variant_review:
        return "review_required", variant_review

    binding_issues = _validation_binding_issues(
        verdict,
        candidate,
        validator,
    )
    if binding_issues:
        return "hard_fail", binding_issues

    validation = candidate.validation
    status = validation.status
    if status == VALIDATED:
        conditions_review = _conditions_review_issues(
            verdict,
            candidate,
            validator.skill,
        )
        if conditions_review:
            return "review_required", conditions_review

    if status != VALIDATED:
        status_code = {
            "invalid": "VALIDATION_INVALID",
            "not_found": "VALIDATION_NOT_FOUND",
            "not_disclosed": "VALIDATION_NOT_DISCLOSED",
            "out_of_scope": "VALIDATION_OUT_OF_SCOPE",
            "pending_review": "VALIDATION_PENDING_REVIEW",
            "correctable": "VALIDATION_CORRECTABLE",
        }.get(status, f"VALIDATION_{str(status).upper()}")
        reasons = _dedupe([status_code, *validation.error_codes])
        if status in REVIEW_STATUSES:
            return "review_required", reasons
        if status == "invalid":
            if candidate.review_status in REVIEW_STATES:
                return "review_required", reasons
            return "rejected", reasons
        if status in REJECTED_STATUSES:
            return "rejected", reasons
        return "review_required", reasons

    field_issues = _validated_field_issues(verdict, candidate)
    if field_issues:
        return "hard_fail", field_issues

    return "commit_eligible", ["GATE_PASSED"]


def evaluate_quality_gate(
    verdicts: list[ParameterVerdict],
    validator: V2Validator,
    *,
    run_id: str = "",
    document_id: str = "",
    part_number: str | None = None,
    review_state: str = "none",
    skill: SkillManifest | None = None,
) -> GateResult:
    """Classify every current candidate; never writes business data."""

    active_skill = skill or get_ldo_skill()
    ensure_skill_matches(
        active_skill,
        getattr(validator, "skill", None),
        layer="gate",
    )

    records: list[GateRecord] = []
    entries: list[
        tuple[
            int,
            ParameterVerdict,
            ParameterCandidate,
            dict[str, str | None],
        ]
    ] = []

    for verdict in sorted(verdicts, key=lambda item: item.task_id):
        if (
            verdict.conflict is not None
            or "CONFLICTING_VERDICT" in verdict.reason_codes
        ):
            records.append(_record(
                verdict,
                None,
                classification="hard_fail",
                reason_codes=[
                    "CONFLICTING_VERDICT",
                    "VERSION_CONFLICT",
                ],
            ))
            continue

        if not verdict.candidates:
            outcome = str(verdict.outcome or "")
            if outcome == "not_found":
                classification = "rejected"
                reasons = [
                    "NO_CANDIDATE",
                    "NO_CANDIDATE_NOT_FOUND",
                ]
            elif outcome == "not_disclosed":
                classification = "rejected"
                reasons = [
                    "NO_CANDIDATE",
                    "NO_CANDIDATE_NOT_DISCLOSED",
                ]
            elif outcome == "out_of_scope":
                classification = "rejected"
                reasons = [
                    "NO_CANDIDATE",
                    "NO_CANDIDATE_OUT_OF_SCOPE",
                ]
            elif verdict.task_status == "budget_exhausted":
                classification = "hard_fail"
                reasons = [
                    "NO_CANDIDATE",
                    "NO_CANDIDATE_BUDGET_EXHAUSTED",
                ]
            elif verdict.task_status == "succeeded":
                classification = "hard_fail"
                reasons = [
                    "NO_CANDIDATE",
                    "NO_CANDIDATE_INCONSISTENT",
                ]
            else:
                classification = "hard_fail"
                reasons = [
                    "NO_CANDIDATE",
                    "NO_CANDIDATE_SYSTEM_FAILURE",
                ]
            records.append(_record(
                verdict,
                None,
                classification=classification,
                reason_codes=reasons,
            ))
            continue

        for candidate in verdict.candidates:
            identity = _business_identity(
                verdict,
                candidate,
                validator,
            )
            entries.append((
                len(entries),
                verdict,
                candidate,
                identity,
            ))

    groups: dict[str, list[int]] = defaultdict(list)
    chain_keys: dict[str, set[str]] = defaultdict(set)
    for index, _, candidate, identity in entries:
        key = str(identity["business_key"])
        groups[key].append(index)
        if candidate.candidate_id is not None:
            chain_keys[candidate.candidate_id].add(key)

    superseded: dict[int, str | None] = {}
    conflicting: dict[int, list[str]] = {}

    for indices in groups.values():
        if len(indices) < 2:
            continue
        chains: dict[str, list[int]] = defaultdict(list)
        for index in indices:
            candidate = entries[index][2]
            chains[candidate.candidate_id or f"__missing_{index}"].append(
                index
            )

        active: list[int] = []
        for chain_id, chain_indices in chains.items():
            versions = {
                entries[index][2].candidate_version: []
                for index in chain_indices
            }
            for index in chain_indices:
                versions[entries[index][2].candidate_version].append(index)
            highest = max(versions)
            top = versions[highest]
            if len(top) > 1:
                for index in top:
                    conflicting.setdefault(index, []).extend([
                        "DUPLICATE_BUSINESS_KEY",
                        "VERSION_CONFLICT",
                    ])
                for index in chain_indices:
                    if index not in top:
                        superseded[index] = None
            else:
                winner = top[0]
                active.append(winner)
                winner_id = entries[winner][2].candidate_id
                for index in chain_indices:
                    if index != winner:
                        superseded[index] = winner_id

        if len(chains) > 1:
            for index in active:
                conflicting.setdefault(index, []).extend([
                    "DUPLICATE_BUSINESS_KEY",
                    "INDEPENDENT_CANDIDATE_CONFLICT",
                ])

    for chain_id, keys in chain_keys.items():
        if len(keys) <= 1:
            continue
        for index, _, candidate, _ in entries:
            if candidate.candidate_id == chain_id:
                conflicting.setdefault(index, []).append(
                    "CANDIDATE_CHAIN_IDENTITY_CONFLICT"
                )

    for index, verdict, candidate, identity in entries:
        classification, reasons = _classify_candidate(
            verdict,
            candidate,
            validator=validator,
        )
        if index in conflicting:
            classification = "hard_fail"
            reasons = _dedupe([
                *reasons,
                *conflicting[index],
            ])
        elif index in superseded:
            classification = "rejected"
            reasons = _dedupe([
                *reasons,
                "SUPERSEDED_CANDIDATE_VERSION",
            ])
        records.append(_record(
            verdict,
            candidate,
            classification=classification,
            reason_codes=reasons,
            identity=identity,
            superseded_by=superseded.get(index),
        ))

    commit_eligible = [
        record
        for record in records
        if record.classification == "commit_eligible"
    ]
    review_required = [
        record
        for record in records
        if record.classification == "review_required"
    ]
    rejected = [
        record
        for record in records
        if record.classification == "rejected"
    ]
    hard_fail = [
        record
        for record in records
        if record.classification == "hard_fail"
    ]
    counts = GateCounts(
        total=len(records),
        commit_eligible=len(commit_eligible),
        review_required=len(review_required),
        rejected=len(rejected),
        hard_fail=len(hard_fail),
    )
    return GateResult(
        run_id=run_id,
        document_id=document_id,
        part_number=part_number,
        review_state=review_state,
        records=records,
        commit_eligible=commit_eligible,
        review_required=review_required,
        rejected=rejected,
        hard_fail=hard_fail,
        counts=counts,
        reason_codes=_dedupe(
            code
            for record in records
            for code in record.reason_codes
        ),
        has_hard_fail=bool(hard_fail),
    )
