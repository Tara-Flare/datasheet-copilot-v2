"""Offline tests for the record-level Quality Gate."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agents.datasheet_extraction_agent import (
    AgentConfig,
    DatasheetExtractionAgent,
)
from app.agents.parameter_graph import run_parameter_state
from app.parsing.evidence_store import EvidenceStore
from app.schemas.candidate import ParameterCandidate
from app.schemas.document import (
    DocumentIndex,
    SectionEntry,
    TableEntry,
)
from app.schemas.parameter_workflow import (
    ParameterTask,
    ParameterVerdict,
    VerdictConflict,
)
from app.schemas.validation import (
    ValidationResult,
    ValidationSummary,
)
from app.validation.gate import evaluate_quality_gate
from app.validation.v2_validator import V2Validator


PROJECT_ROOT = Path(__file__).resolve().parents[3]
FIXTURE_ROOT = Path(os.environ.get("V2_FIXTURE_ROOT", PROJECT_ROOT))
SAVED_REPORT = FIXTURE_ROOT / "data/fixtures/tps7a02-e2e-compact.json"


def _index():
    sections = [
        SectionEntry(
            section_id="sec-good",
            title="6.5 Electrical Characteristics",
            page=1,
            text="Recommended operating values.",
            source_hash="sec-good-hash",
        ),
        SectionEntry(
            section_id="sec-abs",
            title="6.1 Absolute Maximum Ratings",
            page=1,
            text="Stress ratings only.",
            source_hash="sec-abs-hash",
        ),
    ]
    table = TableEntry(
        table_id=1,
        page_numbers=[1],
        section_id="sec-good",
        columns=[
            "PARAMETER",
            "TEST CONDITIONS",
            "MIN",
            "MAX",
            "UNIT",
        ],
        rows=[["dropout_voltage", "TJ = 25°C", "", "1", "V"]],
        row_count=1,
        column_count=5,
        source_hash="table-good-hash",
    )
    absolute = TableEntry(
        table_id=2,
        page_numbers=[1],
        section_id="sec-abs",
        columns=[
            "PARAMETER",
            "TEST CONDITIONS",
            "MIN",
            "MAX",
            "UNIT",
        ],
        rows=[["dropout_voltage", "TJ = 25°C", "", "6", "V"]],
        row_count=1,
        column_count=5,
        source_hash="table-abs-hash",
    )
    index = DocumentIndex(
        document_id="doc_gate",
        filename="gate.pdf",
        pdf_sha256="pdf-hash",
        part_number="TPS7A02",
        page_count=1,
        sections=sections,
        tables=[table, absolute],
        source_hash="index-hash",
    )
    store = EvidenceStore(index)
    return index, store, V2Validator(index, store)


def _candidate(
    store,
    *,
    candidate_id="c1",
    version=0,
    value_type="max",
    raw_value="1",
    unit="V",
    conditions="TJ = 25°C",
    evidence_id="ev-t1-r0",
    status="validated",
    review_status=None,
):
    return ParameterCandidate(
        parameter_name="dropout_voltage",
        raw_value=raw_value,
        value_type=value_type,
        unit=unit,
        test_conditions=conditions,
        candidate_id=candidate_id,
        candidate_version=version,
        evidence_refs=[store.get(evidence_id)],
        review_status=review_status,
        validation=ValidationResult(
            candidate_index=1,
            candidate_id=candidate_id,
            candidate_version=version,
            source_document_id=store.document_index.document_id,
            parameter_name="dropout_voltage",
            value_type=value_type,
            status=status,
            raw_value=raw_value,
            unit=unit,
            test_conditions=conditions,
            evidence_ids=[evidence_id],
            error_codes=(
                [] if status == "validated"
                else [f"{str(status).upper()}_CODE"]
            ),
        ),
    )


def _verdict(candidates, *, conflict=None):
    validated = sum(
        candidate.validation is not None
        and candidate.validation.status == "validated"
        for candidate in candidates
    )
    invalid = sum(
        candidate.validation is not None
        and candidate.validation.status == "invalid"
        for candidate in candidates
    )
    pending = sum(
        candidate.validation is not None
        and candidate.validation.status in {
            "pending_review",
            "correctable",
        }
        for candidate in candidates
    )
    if conflict is not None:
        task_status = "failed"
    elif validated and validated == len(candidates):
        task_status = "succeeded"
    elif validated:
        task_status = "partially_succeeded"
    elif pending:
        task_status = "awaiting_review"
    else:
        task_status = "failed"
    return ParameterVerdict(
        task_id="doc_gate:dropout_voltage",
        parameter_name="dropout_voltage",
        task_status=task_status,
        outcome="records_found" if candidates else "system_failed",
        candidates=candidates,
        validations=[
            candidate.validation
            for candidate in candidates
            if candidate.validation is not None
        ],
        summary=ValidationSummary(
            total=len(candidates),
            validated=validated,
            pending_review=pending,
            invalid=invalid,
        ),
        conflict=conflict,
    )


def _gate(verdicts, validator, **kwargs):
    return evaluate_quality_gate(
        verdicts,
        validator,
        run_id="run-gate",
        document_id="doc_gate",
        part_number="TPS7A02",
        review_state=kwargs.pop("review_state", "none"),
        **kwargs,
    )


def test_gate_commits_validated_record():
    index, store, validator = _index()
    verdict = _verdict([_candidate(store)])
    result = _gate([verdict], validator)

    assert result.counts.total == 1
    assert result.counts.commit_eligible == 1
    assert result.counts.hard_fail == 0
    assert result.has_hard_fail is False
    assert result.commit_eligible[0].reason_codes == ["GATE_PASSED"]
    assert result.records[0].validation_status == "validated"
    assert result.records[0].evidence_ids == ["ev-t1-r0"]


def test_gate_keeps_eligible_records_in_mixed_task():
    index, store, validator = _index()
    candidates = [
        _candidate(store, candidate_id="c-max", value_type="max"),
        _candidate(
            store,
            candidate_id="c-typ",
            value_type="typ",
            status="pending_review",
        ),
        _candidate(
            store,
            candidate_id="c-min",
            value_type="min",
            status="invalid",
        ),
        _candidate(
            store,
            candidate_id="c-nom",
            value_type="nominal",
            review_status="rejected",
        ),
    ]
    result = _gate([_verdict(candidates)], validator)

    assert result.counts.total == 4
    assert result.counts.commit_eligible == 1
    assert result.counts.review_required == 1
    assert result.counts.rejected == 2
    assert result.counts.hard_fail == 0
    assert result.commit_eligible[0].candidate_id == "c-max"
    assert result.review_required[0].candidate_id == "c-typ"
    assert {
        record.candidate_id for record in result.rejected
    } == {"c-min", "c-nom"}
    by_id = {
        record.candidate_id: record for record in result.rejected
    }
    assert by_id["c-min"].rejection_source == "business_invalid"
    assert "VALIDATION_INVALID" in by_id["c-min"].reason_codes
    assert by_id["c-nom"].rejection_source == "human_review"
    assert by_id["c-nom"].reason_codes == ["REVIEW_REJECTED"]


def test_gate_rejects_absolute_maximum_source():
    index, store, validator = _index()
    candidate = _candidate(store, evidence_id="ev-t2-r0")
    candidate = candidate.model_copy(update={
        "validation": candidate.validation.model_copy(update={
            "evidence_ids": ["ev-t2-r0"],
        }),
    })
    result = _gate([_verdict([candidate])], validator)

    assert result.counts.rejected == 1
    assert result.rejected[0].reason_codes == ["ABSOLUTE_MAX_NOT_MVP"]


def test_gate_missing_evidence_is_hard_fail():
    index, store, validator = _index()
    candidate = _candidate(store).model_copy(update={
        "evidence_refs": [],
    })
    result = _gate([_verdict([candidate])], validator)

    assert result.counts.hard_fail == 1
    assert "EVIDENCE_MISSING" in result.hard_fail[0].reason_codes


def test_gate_wrong_evidence_source_is_hard_fail():
    index, store, validator = _index()
    candidate = _candidate(store)
    broken = candidate.evidence_refs[0].model_copy(update={
        "document_id": "other-doc",
    })
    candidate = candidate.model_copy(update={"evidence_refs": [broken]})
    result = _gate([_verdict([candidate])], validator)

    assert result.counts.hard_fail == 1
    assert "EVIDENCE_DOCUMENT_MISMATCH" in (
        result.hard_fail[0].reason_codes
    )
    assert result.hard_fail[0].rejection_source == "evidence_source"


def test_gate_same_chain_version_keeps_highest_version():
    index, store, validator = _index()
    older = _candidate(store, candidate_id="c1", version=0)
    newer = _candidate(store, candidate_id="c1", version=1)
    result = _gate([_verdict([older, newer])], validator)

    assert result.counts.commit_eligible == 1
    assert result.counts.rejected == 1
    assert result.commit_eligible[0].candidate_id == "c1"
    assert result.commit_eligible[0].candidate_version == 1
    assert result.rejected[0].candidate_version == 0
    assert "SUPERSEDED_CANDIDATE_VERSION" in (
        result.rejected[0].reason_codes
    )
    assert result.rejected[0].superseded_by == "c1"


def test_gate_independent_candidates_same_key_are_hard_fail():
    index, store, validator = _index()
    older = _candidate(store, candidate_id="c-old", version=0)
    newer = _candidate(store, candidate_id="c-new", version=1)
    result = _gate([_verdict([older, newer])], validator)

    assert result.counts.hard_fail == 2
    assert all(
        "INDEPENDENT_CANDIDATE_CONFLICT" in record.reason_codes
        for record in result.hard_fail
    )
    assert all(
        "DUPLICATE_BUSINESS_KEY" in record.reason_codes
        for record in result.hard_fail
    )


def test_gate_same_chain_same_version_duplicate_is_hard_fail():
    index, store, validator = _index()
    first = _candidate(store, candidate_id="c1", version=0)
    second = _candidate(store, candidate_id="c1", version=0)
    result = _gate([_verdict([first, second])], validator)

    assert result.counts.hard_fail == 2
    assert all(
        "DUPLICATE_BUSINESS_KEY" in record.reason_codes
        for record in result.hard_fail
    )
    assert all(
        "VERSION_CONFLICT" in record.reason_codes
        for record in result.hard_fail
    )


def test_gate_conflicting_verdict_is_hard_fail():
    index, store, validator = _index()
    verdict = _verdict([], conflict=VerdictConflict(
        candidate_version=1,
        content_hashes=["a", "b"],
    ))
    result = _gate([verdict], validator)

    assert result.counts.hard_fail == 1
    record = result.hard_fail[0]
    assert record.candidate_id is None
    assert "CONFLICTING_VERDICT" in record.reason_codes
    assert "VERSION_CONFLICT" in record.reason_codes


def test_gate_incomplete_conditions_is_hard_fail():
    index, store, validator = _index()
    candidate = _candidate(store)
    candidate = candidate.model_copy(update={
        "test_conditions": None,
        "validation": candidate.validation.model_copy(update={
            "test_conditions": None,
        }),
    })
    result = _gate([_verdict([candidate])], validator)

    assert result.counts.hard_fail == 1
    assert "CONDITIONS_MISSING" in result.hard_fail[0].reason_codes


def test_gate_part_number_mismatch_is_hard_fail():
    index, store, validator = _index()
    candidate = _candidate(store)
    foreign = candidate.evidence_refs[0].model_copy(update={
        "part_number": "OTHER-PART",
    })
    candidate = candidate.model_copy(update={"evidence_refs": [foreign]})
    result = _gate([_verdict([candidate])], validator)

    assert result.counts.hard_fail == 1
    assert "PART_NUMBER_MISMATCH" in result.hard_fail[0].reason_codes


class _ReplayCompletions:
    def __init__(self, responses):
        self.responses = list(responses)

    def create(self, **kwargs):
        return self.responses.pop(0)


class _ReplayClient:
    def __init__(self, responses):
        self.chat = SimpleNamespace(
            completions=_ReplayCompletions(responses)
        )


def _tool_call(call_id, name, arguments):
    return SimpleNamespace(
        id=call_id,
        type="function",
        function=SimpleNamespace(
            name=name,
            arguments=json.dumps(arguments, ensure_ascii=False),
        ),
    )


def _response(content=None, tool_calls=None, finish_reason="stop"):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content=content,
                    tool_calls=tool_calls or [],
                ),
                finish_reason=finish_reason,
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=100,
            completion_tokens=20,
        ),
    )


@pytest.mark.requires_data
def test_gate_tps7a02_14_candidates_are_commit_eligible(
    tps7a02_tools,
):
    if not SAVED_REPORT.is_file():
        pytest.skip("saved TPS7A02 E2E report is not available")

    report = json.loads(SAVED_REPORT.read_text(encoding="utf-8"))
    row_indices = next(
        (
            entry["arguments"]["row_indices"]
            for entry in report["tool_trace"]
            if entry.get("tool_name") == "read_table"
        ),
        [13, *range(18, 31), 32],
    )
    client = _ReplayClient([
        _response(
            tool_calls=[
                _tool_call(
                    "gate_search",
                    "search_tables",
                    {"query": "dropout voltage"},
                )
            ],
            finish_reason="tool_calls",
        ),
        _response(
            tool_calls=[
                _tool_call(
                    "gate_table",
                    "read_table",
                    {"table_id": 9, "row_indices": row_indices},
                )
            ],
            finish_reason="tool_calls",
        ),
        _response(
            content=report["final_response"],
            finish_reason="stop",
        ),
    ])
    agent = DatasheetExtractionAgent(
        client,
        tps7a02_tools,
        model="offline-gate-replay",
        config=AgentConfig(
            max_model_requests=4,
            max_tool_calls=6,
        ),
    )
    validator = V2Validator(
        tps7a02_tools.document_index,
        tps7a02_tools.evidence_store,
    )
    task = ParameterTask(
        task_id="tps7a02-dropout-gate",
        parameter_name="dropout_voltage",
        document_id=tps7a02_tools.document_index.document_id,
    )
    state = run_parameter_state(agent, validator, task)
    verdict = state["verdict"]
    assert len(verdict.candidates) == 14

    result = evaluate_quality_gate(
        [verdict],
        validator,
        run_id="tps7a02-gate",
        document_id=state["context"]["document_id"],
        part_number=state["context"]["part_number"],
    )

    assert result.counts.total == 14
    assert result.counts.commit_eligible == 14
    assert result.counts.review_required == 0
    assert result.counts.rejected == 0
    assert result.counts.hard_fail == 0
    assert result.has_hard_fail is False
    assert len(result.commit_eligible) == 14
    assert all(
        record.reason_codes == ["GATE_PASSED"]
        for record in result.commit_eligible
    )
    assert all(
        record.variant_scope == "*"
        and record.variant_scope_basis == "same_base_part_number"
        for record in result.commit_eligible
    )


def test_gate_missing_value_type_is_hard_fail():
    index, store, validator = _index()
    candidate = _candidate(store)
    candidate = candidate.model_copy(update={
        "value_type": None,
        "validation": candidate.validation.model_copy(update={
            "value_type": None,
        }),
    })
    result = _gate([_verdict([candidate])], validator)

    assert result.counts.hard_fail == 1
    assert "VALUE_TYPE_MISSING_OR_INVALID" in (
        result.hard_fail[0].reason_codes
    )


def test_gate_missing_unit_is_hard_fail():
    index, store, validator = _index()
    candidate = _candidate(store)
    candidate = candidate.model_copy(update={
        "unit": None,
        "validation": candidate.validation.model_copy(update={
            "unit": None,
        }),
    })
    result = _gate([_verdict([candidate])], validator)

    assert result.counts.hard_fail == 1
    assert "UNIT_MISSING" in result.hard_fail[0].reason_codes


def test_gate_parameter_identity_mismatch_is_hard_fail():
    index, store, validator = _index()
    candidate = _candidate(store).model_copy(update={
        "parameter_name": "line_regulation",
    })
    result = _gate([_verdict([candidate])], validator)

    assert result.counts.hard_fail == 1
    assert "PARAMETER_IDENTITY_MISMATCH" in (
        result.hard_fail[0].reason_codes
    )


def _no_candidate_verdict(parameter_name, outcome, task_status="succeeded"):
    return ParameterVerdict(
        task_id=f"doc_gate:{parameter_name}",
        parameter_name=parameter_name,
        task_status=task_status,
        outcome=outcome,
        candidates=[],
        validations=[],
        summary=ValidationSummary(),
    )


def test_gate_business_key_contract_fields():
    index, store, validator = _index()
    result = _gate([_verdict([_candidate(store)])], validator)
    record = result.records[0]

    assert record.business_key == "TPS7A02|*|dropout_voltage|max|tj=25°c"
    assert record.part_number == "TPS7A02"
    assert record.variant_scope == "*"
    assert record.variant_scope_basis == "document_no_variants"
    assert record.value_type == "max"
    assert record.normalized_conditions == "tj=25°c"
    assert record.source_document_id == "doc_gate"
    assert record.candidate_version == 0


def test_gate_rejects_stale_validation_version():
    index, store, validator = _index()
    candidate = _candidate(store, version=1)
    candidate = candidate.model_copy(update={
        "validation": candidate.validation.model_copy(update={
            "candidate_version": 0,
        }),
    })
    result = _gate([_verdict([candidate])], validator)

    assert result.counts.hard_fail == 1
    assert "STALE_VALIDATION_VERSION" in result.hard_fail[0].reason_codes


def test_gate_rejects_validation_for_modified_content():
    index, store, validator = _index()
    candidate = _candidate(store)
    changed = candidate.model_copy(update={"raw_value": "2"})
    result = _gate([_verdict([changed])], validator)

    assert result.counts.hard_fail == 1
    assert "VALIDATION_CONTENT_MISMATCH" in (
        result.hard_fail[0].reason_codes
    )


def test_gate_rejects_legacy_validation_without_binding():
    index, store, validator = _index()
    candidate = _candidate(store)
    candidate = candidate.model_copy(update={
        "validation": candidate.validation.model_copy(update={
            "candidate_id": None,
            "candidate_version": None,
            "source_document_id": None,
        }),
    })
    result = _gate([_verdict([candidate])], validator)

    assert result.counts.hard_fail == 1
    assert "VALIDATION_BINDING_MISSING" in (
        result.hard_fail[0].reason_codes
    )


def test_gate_different_conditions_same_value_are_distinct():
    index, store, validator = _index()
    first = _candidate(
        store,
        candidate_id="c1",
        conditions="TJ = 25°C",
    )
    second = _candidate(
        store,
        candidate_id="c2",
        conditions="TJ = 85°C",
    )
    result = _gate([_verdict([first, second])], validator)

    assert result.counts.commit_eligible == 2
    assert result.counts.hard_fail == 0
    keys = {
        record.business_key for record in result.commit_eligible
    }
    assert len(keys) == 2
    assert any("tj=85°c" in key for key in keys)


def test_gate_complex_conditions_require_review():
    index, store, validator = _index()
    candidate = _candidate(
        store,
        conditions="TJ = 25°C | VIN = 5V | IOUT = 1mA | CIN = 1uF",
    )
    result = _gate([_verdict([candidate])], validator)

    assert result.counts.review_required == 1
    assert result.counts.commit_eligible == 0
    assert result.review_required[0].reason_codes == [
        "CONDITIONS_COMPLEX_REVIEW"
    ]


def test_gate_unknown_variant_requires_review():
    index, store, validator = _index()
    candidate = _candidate(store)
    candidate = candidate.model_copy(update={
        "variant": "UNKNOWN-VARIANT",
        "validation": candidate.validation.model_copy(update={
            "variant": "UNKNOWN-VARIANT",
        }),
    })
    result = _gate([_verdict([candidate])], validator)

    assert result.counts.review_required == 1
    assert result.review_required[0].reason_codes == [
        "VARIANT_UNVERIFIABLE"
    ]
    assert result.review_required[0].rejection_source is None


def test_gate_no_candidate_outcomes_are_not_fabricated():
    index, store, validator = _index()
    verdicts = [
        _no_candidate_verdict("input_voltage", "not_found"),
        _no_candidate_verdict("output_voltage", "not_disclosed"),
        _no_candidate_verdict("output_current", "out_of_scope"),
        _no_candidate_verdict(
            "quiescent_current",
            "system_failed",
            task_status="failed",
        ),
    ]
    result = _gate(verdicts, validator)

    assert result.counts.total == 4
    assert result.counts.rejected == 3
    assert result.counts.hard_fail == 1
    assert all(record.candidate_id is None for record in result.records)
    by_name = {
        record.parameter_name: record for record in result.records
    }
    assert by_name["input_voltage"].rejection_source == "not_found"
    assert by_name["output_voltage"].rejection_source == "not_disclosed"
    assert by_name["output_current"].rejection_source == "out_of_scope"
    assert by_name["quiescent_current"].rejection_source == "integrity"
    assert "NO_CANDIDATE_NOT_FOUND" in (
        by_name["input_voltage"].reason_codes
    )


def test_gate_validation_document_mismatch_is_hard_fail():
    index, store, validator = _index()
    candidate = _candidate(store)
    candidate = candidate.model_copy(update={
        "validation": candidate.validation.model_copy(update={
            "source_document_id": "other-document",
        }),
    })
    result = _gate([_verdict([candidate])], validator)

    assert result.counts.hard_fail == 1
    assert "VALIDATION_DOCUMENT_MISMATCH" in (
        result.hard_fail[0].reason_codes
    )
    assert result.hard_fail[0].rejection_source == "validation_binding"


def test_gate_rejects_validation_after_condition_change():
    index, store, validator = _index()
    candidate = _candidate(store)
    changed = candidate.model_copy(update={
        "test_conditions": "TJ = 85°C",
    })
    result = _gate([_verdict([changed])], validator)

    assert result.counts.hard_fail == 1
    assert "VALIDATION_CONDITIONS_MISMATCH" in (
        result.hard_fail[0].reason_codes
    )


def test_gate_unconfirmed_document_variant_scope_requires_review():
    index, store, validator = _index()
    index = index.model_copy(update={
        "variants": [
            "TPS7A02 / DQN",
            "OTHERPART / SOT",
        ],
    })
    store = EvidenceStore(index)
    validator = V2Validator(index, store)
    candidate = _candidate(store)
    result = _gate([_verdict([candidate])], validator)

    assert result.counts.review_required == 1
    assert result.review_required[0].reason_codes == [
        "VARIANT_SCOPE_UNCONFIRMED"
    ]
    assert result.review_required[0].variant_scope_basis == (
        "unconfirmed_document_scope"
    )


def test_gate_unconfirmed_source_section_is_hard_fail():
    index, store, validator = _index()
    first = index.tables[0].model_copy(update={"section_id": None})
    index = index.model_copy(update={
        "sections": [],
        "tables": [first, index.tables[1]],
    })
    store = EvidenceStore(index)
    validator = V2Validator(index, store)
    candidate = _candidate(store)
    result = _gate([_verdict([candidate])], validator)

    assert result.counts.hard_fail == 1
    assert "SOURCE_SECTION_UNCONFIRMED" in (
        result.hard_fail[0].reason_codes
    )
    assert result.hard_fail[0].rejection_source == "source_section"


def test_gate_candidate_chain_cannot_change_business_identity():
    index, store, validator = _index()
    first = _candidate(store, candidate_id="c1", value_type="max")
    second = _candidate(store, candidate_id="c1", value_type="typ")
    result = _gate([_verdict([first, second])], validator)

    assert result.counts.hard_fail == 2
    assert all(
        "CANDIDATE_CHAIN_IDENTITY_CONFLICT" in record.reason_codes
        for record in result.hard_fail
    )
    assert all(
        record.rejection_source == "candidate_chain"
        for record in result.hard_fail
    )
