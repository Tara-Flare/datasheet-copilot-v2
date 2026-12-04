"""Tests for the unified V2 validator."""

from __future__ import annotations

from app.parsing.evidence_store import EvidenceStore
from app.schemas.candidate import ParameterCandidate
from app.schemas.document import (
    DocumentIndex,
    FootnoteEntry,
    TableEntry,
)
from app.validation.v2_validator import V2Validator


def make_index(
    *,
    columns=None,
    rows=None,
    variants=None,
    footnotes=None,
    page=1,
):
    columns = columns or [
        "PARAMETER",
        "TEST CONDITIONS",
        "MIN",
        "TYP",
        "MAX",
        "UNIT",
    ]
    rows = rows or [
        [
            "VDO | Dropout voltage (4)",
            "TJ = 25°C",
            "",
            "",
            "10",
            "mV",
        ]
    ]

    table = TableEntry(
        table_id=1,
        page_numbers=[page],
        section_id="sec-p1-1",
        columns=columns,
        rows=rows,
        row_count=len(rows),
        column_count=len(columns),
        source_hash="table-hash",
    )
    index = DocumentIndex(
        document_id="doc_test",
        filename="test.pdf",
        pdf_sha256="pdf-hash",
        part_number="TPS7A02",
        variants=list(variants or []),
        page_count=1,
        sections=[],
        tables=[table],
        footnotes=list(footnotes or []),
        source_hash="index-hash",
    )
    return index, EvidenceStore(index)


def make_candidate(
    evidence,
    *,
    raw_value="10",
    value_type="max",
    unit="mV",
    test_conditions="TJ = 25°C",
    variant=None,
    footnote=None,
):
    refs = [evidence]
    if footnote is not None:
        refs.append(footnote)
    return ParameterCandidate(
        parameter_name="dropout_voltage",
        raw_name="VDO (MAX)",
        raw_value=raw_value,
        value_type=value_type,
        variant=variant,
        unit=unit,
        test_conditions=test_conditions,
        evidence_refs=refs,
    )


def validate(index, store, candidate):
    return V2Validator(index, store).validate_candidate(candidate)


def test_valid_candidate_is_validated():
    index, store = make_index()
    footnote = FootnoteEntry(
        footnote_id="fn-p1-4",
        marker="(4)",
        page=1,
        text="(4) Dropout is measured with IOUT = 200 mA.",
        source_hash="fn-hash",
        table_ids=[1],
    )
    index, store = make_index(footnotes=[footnote])
    evidence = store.get("ev-t1-r0")
    note = store.get("ev-fn-fn-p1-4")
    candidate = make_candidate(evidence, footnote=note)

    result = validate(index, store, candidate)

    assert result.status == "validated"
    assert result.value_type == "max"
    assert result.error_codes == []
    assert result.issues == []


def test_condition_missing_is_pending():
    index, store = make_index()
    evidence = store.get("ev-t1-r0")
    candidate = make_candidate(
        evidence,
        test_conditions=None,
    )

    result = validate(index, store, candidate)

    assert result.status == "pending_review"
    assert "CONDITION_MISSING" in result.error_codes


def test_wrong_unit_is_invalid():
    index, store = make_index()
    evidence = store.get("ev-t1-r0")
    candidate = make_candidate(evidence, unit="V")

    result = validate(index, store, candidate)

    assert result.status == "invalid"
    assert "UNIT_MISMATCH" in result.error_codes


def test_wrong_source_parameter_is_invalid():
    index, store = make_index(
        rows=[
            [
                "VDO | Dropout voltage",
                "TJ = 25°C",
                "",
                "",
                "10",
                "mV",
            ],
            [
                "VIN | Input voltage",
                "TJ = 25°C",
                "",
                "",
                "5",
                "V",
            ],
        ]
    )
    evidence = store.get("ev-t1-r1")
    candidate = make_candidate(
        evidence,
        raw_value="5",
        unit="V",
    )

    result = validate(index, store, candidate)

    assert result.status == "invalid"
    assert "PARAMETER_ROW_MISMATCH" in result.error_codes


def test_wrong_evidence_id_is_invalid():
    index, store = make_index()
    evidence = store.get("ev-t1-r0").model_copy(
        update={"evidence_id": "ev-t1-r999"}
    )
    candidate = make_candidate(evidence)

    result = validate(index, store, candidate)

    assert result.status == "invalid"
    assert "EVIDENCE_ID_MISMATCH" in result.error_codes


def test_wrong_document_source_is_invalid():
    index, store = make_index()
    evidence = store.get("ev-t1-r0").model_copy(
        update={"document_id": "other-document"}
    )
    candidate = make_candidate(evidence)

    result = validate(index, store, candidate)

    assert result.status == "invalid"
    assert "EVIDENCE_DOCUMENT_MISMATCH" in result.error_codes


def test_tampered_evidence_is_invalid():
    index, store = make_index()
    evidence = store.get("ev-t1-r0").model_copy(
        update={"source_hash": "tampered"}
    )
    candidate = make_candidate(evidence)

    result = validate(index, store, candidate)

    assert result.status == "invalid"
    assert "EVIDENCE_MISMATCH" in result.error_codes


def test_min_typ_max_order_is_invalid():
    index, store = make_index(
        rows=[
            [
                "VDO | Dropout voltage",
                "TJ = 25°C",
                "5",
                "1",
                "10",
                "mA",
            ]
        ]
    )
    evidence = store.get("ev-t1-r0")
    candidate = make_candidate(
        evidence,
        raw_value="10",
        unit="mA",
    )

    result = validate(index, store, candidate)

    assert result.status == "invalid"
    assert "MIN_TYP_MAX_ORDER" in result.error_codes


def test_footnote_missing_is_pending():
    index, store = make_index(
        rows=[
            [
                "VDO | Dropout voltage (4)",
                "TJ = 25°C",
                "",
                "",
                "10",
                "mV",
            ]
        ]
    )
    evidence = store.get("ev-t1-r0")
    candidate = make_candidate(evidence)

    result = validate(index, store, candidate)

    assert result.status == "pending_review"
    assert "FOOTNOTE_MISSING:(4)" in result.error_codes


def test_value_type_ambiguous_without_field_is_pending():
    index, store = make_index(
        rows=[
            [
                "VDO | Dropout voltage",
                "TJ = 25°C",
                "1",
                "2",
                "3",
                "mV",
            ]
        ]
    )
    evidence = store.get("ev-t1-r0")
    candidate = make_candidate(
        evidence,
        raw_value="3",
        value_type=None,
    )

    result = validate(index, store, candidate)

    assert result.status == "pending_review"
    assert "VALUE_TYPE_AMBIGUOUS" in result.error_codes


def test_legacy_max_prefix_infers_value_type():
    index, store = make_index(
        rows=[
            [
                "VDO | Dropout voltage",
                "TJ = 25°C",
                "1",
                "2",
                "3",
                "mV",
            ]
        ]
    )
    evidence = store.get("ev-t1-r0")
    candidate = make_candidate(
        evidence,
        raw_value="MAX=3",
        value_type=None,
    )

    result = validate(index, store, candidate)

    assert result.status == "validated"
    assert result.value_type == "max"
    assert result.error_codes == []


def test_value_type_mismatch_is_invalid():
    index, store = make_index(
        rows=[
            [
                "VDO | Dropout voltage",
                "TJ = 25°C",
                "1",
                "2",
                "3",
                "mV",
            ]
        ]
    )
    evidence = store.get("ev-t1-r0")
    candidate = make_candidate(
        evidence,
        raw_value="1",
        value_type="max",
    )

    result = validate(index, store, candidate)

    assert result.status == "invalid"
    assert "VALUE_TYPE_MISMATCH" in result.error_codes


def test_variant_ambiguity_is_pending():
    index, store = make_index(
        columns=[
            "PARAMETER",
            "PART NUMBER",
            "TEST CONDITIONS",
            "MIN",
            "TYP",
            "MAX",
            "UNIT",
        ],
        rows=[
            [
                "VDO | Dropout voltage",
                "TPS7A02 / DQN; TPS7A02 / DBV",
                "TJ = 25°C",
                "",
                "",
                "10",
                "mV",
            ]
        ],
        variants=[
            "TPS7A02 / DQN (X2SON, 4)",
            "TPS7A02 / DBV (SOT-23, 5)",
        ],
    )
    evidence = store.get("ev-t1-r0")
    candidate = make_candidate(evidence, variant=None)

    result = validate(index, store, candidate)

    assert result.status == "pending_review"
    assert "VARIANT_AMBIGUOUS" in result.error_codes


def test_row30_fragments_are_validated(tps7a02_tools):
    validator = V2Validator(
        tps7a02_tools.document_index,
        tps7a02_tools.evidence_store,
    )
    footnote = tps7a02_tools.evidence_store.get(
        "ev-fn-fn-p7-4"
    )

    first = tps7a02_tools.evidence_store.get("ev-t9-r30-f0")
    second = tps7a02_tools.evidence_store.get("ev-t9-r30-f1")

    first_candidate = ParameterCandidate(
        parameter_name="dropout_voltage",
        raw_name="VDO (MAX)",
        raw_value="360",
        value_type="max",
        unit="mV",
        test_conditions=(
            "TJ = -40°C to +125°C | 2.5 V ≤ VOUT < 3.3 V"
        ),
        evidence_refs=[first, footnote],
    )
    second_candidate = ParameterCandidate(
        parameter_name="dropout_voltage",
        raw_name="VDO (MAX)",
        raw_value="310",
        value_type="max",
        unit="mV",
        test_conditions=(
            "TJ = -40°C to +125°C | 3.3 V ≤ VOUT ≤ 5.0 V"
        ),
        evidence_refs=[second, footnote],
    )

    report = validator.validate_candidates(
        [first_candidate, second_candidate],
        expected_parameter_name="dropout_voltage",
    )

    assert report.summary.total == 2
    assert report.summary.validated == 2
    assert report.summary.pending_review == 0
    assert report.summary.invalid == 0
    assert [result.value_type for result in report.results] == [
        "max",
        "max",
    ]
    assert [
        result.evidence_ids[0] for result in report.results
    ] == ["ev-t9-r30-f0", "ev-t9-r30-f1"]
