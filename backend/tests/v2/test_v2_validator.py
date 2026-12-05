"""Tests for the unified V2 validator."""

from __future__ import annotations

from app.agents.parameter_repair import repair_candidate
from app.parsing.evidence_store import EvidenceStore
from app.schemas.candidate import ParameterCandidate
from app.schemas.document import (
    DocumentIndex,
    FootnoteEntry,
    SectionEntry,
    TableEntry,
)
from app.validation.v2_validator import (
    V2Validator,
    resolve_condition_context,
)


def make_index(
    *,
    columns=None,
    rows=None,
    variants=None,
    footnotes=None,
    sections=None,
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
        sections=list(sections or []),
        tables=[table],
        footnotes=list(footnotes or []),
        source_hash="index-hash",
    )
    return index, EvidenceStore(index)


def make_candidate(
    evidence,
    *,
    parameter_name="dropout_voltage",
    raw_value="10",
    value_type="max",
    unit="mV",
    test_conditions="TJ = 25°C",
    variant=None,
    footnote=None,
    extra_evidence=None,
):
    refs = [evidence]
    if footnote is not None:
        refs.append(footnote)
    refs.extend(extra_evidence or [])
    return ParameterCandidate(
        parameter_name=parameter_name,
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


def _unlabeled_operating_index():
    columns = ["", "", "MIN", "NOM", "MAX", "UNIT"]
    rows = [
        ["VIN", "Input voltage", "1.5", "", "6.0", "V"],
        ["VOUT", "Output voltage", "0.8", "", "5.0", "V"],
        ["IOUT", "Output current", "0", "", "200", "mA"],
    ]
    section = SectionEntry(
        section_id="sec-p1-1",
        title="Recommended Operating Conditions",
        page=1,
        text=(
            "Recommended Operating Conditions\n"
            "over operating junction temperature range "
            "(unless otherwise noted)"
        ),
        source_hash="operating-section-hash",
    )
    return make_index(
        columns=columns,
        rows=rows,
        sections=[section],
    )


OPERATING_CONDITION = (
    "over operating junction temperature range "
    "(unless otherwise noted)"
)


def test_unlabeled_operating_rows_derive_parameter_identity():
    index, store = _unlabeled_operating_index()
    validator = V2Validator(index, store)

    assert store.get("ev-t1-r0").parameter_name == (
        "VIN | Input voltage"
    )
    assert store.get("ev-t1-r1").parameter_name == (
        "VOUT | Output voltage"
    )
    assert store.get("ev-t1-r2").parameter_name == (
        "IOUT | Output current"
    )

    cases = [
        ("input_voltage", "ev-t1-r0", "6.0", "max", "V"),
        ("output_voltage", "ev-t1-r1", "0.8", "min", "V"),
        ("output_current", "ev-t1-r2", "200", "max", "mA"),
    ]
    for parameter, evidence_id, value, value_type, unit in cases:
        candidate = make_candidate(
            store.get(evidence_id),
            parameter_name=parameter,
            raw_value=value,
            value_type=value_type,
            unit=unit,
            test_conditions=OPERATING_CONDITION,
        )
        result = validator.validate_candidate(
            candidate,
            expected_parameter_name=parameter,
        )
        assert result.status == "validated", (
            parameter,
            result.error_codes,
        )


def test_unlabeled_operating_row_still_rejects_wrong_parameter():
    index, store = _unlabeled_operating_index()
    validator = V2Validator(index, store)
    candidate = make_candidate(
        store.get("ev-t1-r1"),
        parameter_name="input_voltage",
        raw_value="0.8",
        value_type="min",
        unit="V",
        test_conditions=None,
    )

    result = validator.validate_candidate(
        candidate,
        expected_parameter_name="input_voltage",
    )

    assert result.status == "invalid"
    assert "PARAMETER_ROW_MISMATCH" in result.error_codes


def test_ground_current_requires_no_load_enabled_conditions():
    rows = [
        [
            "IGND | Ground current",
            "IOUT = 0 mA | TJ = 25°C",
            "",
            "25",
            "46",
            "nA",
        ],
        [
            "IGND | Ground current",
            "5 µA ≤ IOUT < 1 mA | TJ = -40°C to +85°C",
            "",
            "1",
            "60",
            "nA",
        ],
        [
            "IGND(DO) | Ground current in dropout",
            "IOUT = 0 mA, VIN = 95% x VOUT(NOM) | TJ = 25°C",
            "",
            "25",
            "",
            "nA",
        ],
    ]
    section = SectionEntry(
        section_id="sec-p1-1",
        title="6.5 Electrical Characteristics",
        page=1,
        text=(
            "Specified at VEN = VIN, IOUT = 1 mA unless otherwise noted. "
            "IGND Ground current IOUT = 0 mA TJ = 25°C"
        ),
        source_hash="ground-section-hash",
    )
    index, store = make_index(rows=rows, sections=[section])
    validator = V2Validator(index, store)

    valid = make_candidate(
        store.get("ev-t1-r0"),
        parameter_name="quiescent_current",
        raw_value="25",
        value_type="typ",
        unit="nA",
        test_conditions="IOUT = 0 mA; TJ = 25°C",
    )
    valid_result = validator.validate_candidate(
        valid,
        expected_parameter_name="quiescent_current",
    )
    assert valid_result.status == "validated", valid_result.error_codes

    loaded = make_candidate(
        store.get("ev-t1-r1"),
        parameter_name="quiescent_current",
        raw_value="1",
        value_type="typ",
        unit="nA",
        test_conditions=(
            "5 µA ≤ IOUT < 1 mA; TJ = -40°C to +85°C"
        ),
    )
    loaded_result = validator.validate_candidate(
        loaded,
        expected_parameter_name="quiescent_current",
    )
    assert loaded_result.status == "invalid"
    assert "PARAMETER_ROW_MISMATCH" in loaded_result.error_codes
    assert "ROW_IDENTITY_CONDITION_MISMATCH" in (
        loaded_result.error_codes
    )

    dropout = make_candidate(
        store.get("ev-t1-r2"),
        parameter_name="quiescent_current",
        raw_value="25",
        value_type="typ",
        unit="nA",
        test_conditions=(
            "IOUT = 0 mA; VIN = 95% x VOUT(NOM); TJ = 25°C"
        ),
    )
    dropout_result = validator.validate_candidate(
        dropout,
        expected_parameter_name="quiescent_current",
    )
    assert dropout_result.status == "invalid"
    assert "ROW_IDENTITY_CONDITION_MISMATCH" in (
        dropout_result.error_codes
    )

    no_section_index, no_section_store = make_index(rows=rows)
    no_section_validator = V2Validator(
        no_section_index,
        no_section_store,
    )
    no_enabled = make_candidate(
        no_section_store.get("ev-t1-r0"),
        parameter_name="quiescent_current",
        raw_value="25",
        value_type="typ",
        unit="nA",
        test_conditions="IOUT = 0 mA; TJ = 25°C",
    )
    no_enabled_result = no_section_validator.validate_candidate(
        no_enabled,
        expected_parameter_name="quiescent_current",
    )
    assert no_enabled_result.status == "invalid"
    assert "ROW_IDENTITY_CONDITION_MISMATCH" in (
        no_enabled_result.error_codes
    )


def test_auxiliary_section_can_support_conditions_but_not_replace_row():
    section = SectionEntry(
        section_id="sec-p1-1",
        title="Recommended Operating Conditions",
        page=1,
        text=(
            "Recommended Operating Conditions\n"
            "over operating junction temperature range "
            "(unless otherwise noted)\n"
            "VIN Input voltage 1.5 6.0 V"
        ),
        source_hash="sec-hash",
    )
    other = SectionEntry(
        section_id="sec-p2-1",
        title="Other section",
        page=2,
        text="Unrelated conditions IOUT = 1 A",
        source_hash="other-hash",
    )
    columns = ["", "", "MIN", "NOM", "MAX", "UNIT"]
    index, store = make_index(
        columns=columns,
        rows=[["VIN", "Input voltage", "1.5", "", "6.0", "V"]],
        sections=[section, other],
    )
    validator = V2Validator(index, store)
    row = store.get("ev-t1-r0")
    auxiliary = store.get("ev-sec-sec-p1-1")

    candidate = make_candidate(
        row,
        parameter_name="input_voltage",
        raw_value="6.0",
        value_type="max",
        unit="V",
        test_conditions=(
            "over operating junction temperature range "
            "(unless otherwise noted)"
        ),
        extra_evidence=[auxiliary],
    )
    result = validator.validate_candidate(
        candidate,
        expected_parameter_name="input_voltage",
    )
    assert result.status == "validated", result.error_codes

    wrong_section = make_candidate(
        row,
        parameter_name="input_voltage",
        raw_value="6.0",
        value_type="max",
        unit="V",
        test_conditions=(
            "over operating junction temperature range "
            "(unless otherwise noted)"
        ),
        extra_evidence=[store.get("ev-sec-sec-p2-1")],
    )
    wrong_result = validator.validate_candidate(
        wrong_section,
        expected_parameter_name="input_voltage",
    )
    assert wrong_result.status == "invalid"
    assert "AUXILIARY_EVIDENCE_SECTION_MISMATCH" in (
        wrong_result.error_codes
    )

    tampered = make_candidate(
        row,
        parameter_name="input_voltage",
        raw_value="6.0",
        value_type="max",
        unit="V",
        test_conditions=(
            "over operating junction temperature range "
            "(unless otherwise noted)"
        ),
        extra_evidence=[
            auxiliary.model_copy(
                update={"source_hash": "tampered"}
            )
        ],
    )
    tampered_result = validator.validate_candidate(
        tampered,
        expected_parameter_name="input_voltage",
    )
    assert tampered_result.status == "invalid"
    assert "AUXILIARY_EVIDENCE_HASH_MISMATCH" in (
        tampered_result.error_codes
    )

    only_section = make_candidate(
        auxiliary,
        parameter_name="input_voltage",
        raw_value="6.0",
        value_type="max",
        unit="V",
        test_conditions=None,
    )
    only_result = validator.validate_candidate(
        only_section,
        expected_parameter_name="input_voltage",
    )
    assert only_result.status == "pending_review"
    assert "NO_TABLE_ROW_EVIDENCE" in only_result.error_codes


def test_footnote_supported_condition_is_preserved():
    footnote = FootnoteEntry(
        footnote_id="fn-p1-4",
        marker="(4)",
        page=1,
        text="(4) Dropout is measured with IOUT = 200 mA.",
        source_hash="fn-hash",
        table_ids=[1],
    )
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
        ],
        footnotes=[footnote],
    )
    validator = V2Validator(index, store)
    row = store.get("ev-t1-r0")
    note = store.get("ev-fn-fn-p1-4")

    preserved = make_candidate(
        row,
        raw_value="10",
        value_type="max",
        unit="mV",
        test_conditions="TJ = 25°C; IOUT = 200 mA",
        footnote=note,
    )
    result = validator.validate_candidate(preserved)
    assert result.status == "validated", result.error_codes

    unsupported = make_candidate(
        row,
        raw_value="10",
        value_type="max",
        unit="mV",
        test_conditions="TJ = 25°C; IOUT = 500 mA",
        footnote=note,
    )
    unsupported_result = validator.validate_candidate(unsupported)
    assert unsupported_result.status == "pending_review"
    assert "CONDITION_NOT_IN_EVIDENCE" in (
        unsupported_result.error_codes
    )

    no_note = make_candidate(
        row,
        raw_value="10",
        value_type="max",
        unit="mV",
        test_conditions="TJ = 25°C; IOUT = 200 mA",
    )
    no_note_result = validator.validate_candidate(no_note)
    assert no_note_result.status == "pending_review"
    assert "CONDITION_NOT_IN_EVIDENCE" in (
        no_note_result.error_codes
    )


def test_condition_matching_rejects_numeric_prefix_and_wrong_inequality():
    footnote = FootnoteEntry(
        footnote_id="fn-p1-4",
        marker="(4)",
        page=1,
        text="(4) Dropout is measured with IOUT = 0.5 mA.",
        source_hash="fn-hash",
        table_ids=[1],
    )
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
        ],
        footnotes=[footnote],
    )
    validator = V2Validator(index, store)
    row = store.get("ev-t1-r0")
    note = store.get("ev-fn-fn-p1-4")

    prefix = make_candidate(
        row,
        raw_value="10",
        value_type="max",
        unit="mV",
        test_conditions="TJ = 25°C; IOUT = 0",
        footnote=note,
    )
    prefix_result = validator.validate_candidate(prefix)
    assert prefix_result.status == "pending_review"
    assert "CONDITION_NOT_IN_EVIDENCE" in prefix_result.error_codes

    wrong_inequality = make_candidate(
        row,
        raw_value="10",
        value_type="max",
        unit="mV",
        test_conditions="TJ = 25°C; IOUT <= 0.5 mA",
        footnote=note,
    )
    inequality_result = validator.validate_candidate(wrong_inequality)
    assert inequality_result.status == "pending_review"
    assert "CONDITION_NOT_IN_EVIDENCE" in (
        inequality_result.error_codes
    )

    exact = make_candidate(
        row,
        raw_value="10",
        value_type="max",
        unit="mV",
        test_conditions="TJ = 25°C; IOUT = 0.5 mA",
        footnote=note,
    )
    exact_result = validator.validate_candidate(exact)
    assert exact_result.status == "validated", exact_result.error_codes


def test_absolute_maximum_section_is_excluded():
    section = SectionEntry(
        section_id="sec-p1-1",
        title="6.1 Absolute Maximum Ratings",
        page=1,
        text="Absolute Maximum Ratings over operating free-air temperature",
        source_hash="abs-max-hash",
    )
    index, store = make_index(
        rows=[
            [
                "VIN | Input voltage",
                "TJ = 25°C",
                "",
                "",
                "6.5",
                "V",
            ]
        ],
        sections=[section],
    )
    validator = V2Validator(index, store)
    candidate = make_candidate(
        store.get("ev-t1-r0"),
        parameter_name="input_voltage",
        raw_value="6.5",
        value_type="max",
        unit="V",
        test_conditions="TJ = 25°C",
    )

    result = validator.validate_candidate(
        candidate,
        expected_parameter_name="input_voltage",
    )

    assert result.status == "invalid"
    assert "EXCLUDED_SOURCE_SECTION" in result.error_codes


def test_no_condition_evidence_is_pending():
    columns = ["", "", "MIN", "NOM", "MAX", "UNIT"]
    rows = [["VIN", "Input voltage", "1.5", "", "6.0", "V"]]
    index, store = make_index(columns=columns, rows=rows)
    validator = V2Validator(index, store)
    candidate = make_candidate(
        store.get("ev-t1-r0"),
        parameter_name="input_voltage",
        raw_value="6.0",
        value_type="max",
        unit="V",
        test_conditions=None,
    )

    result = validator.validate_candidate(
        candidate,
        expected_parameter_name="input_voltage",
    )

    assert result.status == "pending_review"
    assert "CONDITION_MISSING" in result.error_codes


def test_condition_context_inherits_table_section_and_footnote():
    section = SectionEntry(
        section_id="sec-p1-1",
        title="6.5 Electrical Characteristics",
        page=1,
        text=(
            "6.5 Electrical Characteristics\n"
            "Specified at TJ = 25°C, IOUT = 1 mA, VEN = VIN\n"
            "PARAMETER TEST CONDITIONS MIN TYP MAX UNIT"
        ),
        source_hash="electrical-hash",
    )
    footnote = FootnoteEntry(
        footnote_id="fn-p1-4",
        marker="(4)",
        page=1,
        text="(4) Dropout measured with IOUT = 200 mA.",
        source_hash="fn-hash",
        table_ids=[1],
    )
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
        ],
        sections=[section],
        footnotes=[footnote],
    )
    context = resolve_condition_context(
        index,
        store.get("ev-t1-r0"),
        [store.get("ev-fn-fn-p1-4")],
    )

    assert context.row_conditions == "TJ = 25°C"
    assert "Specified at" in (context.table_conditions or "")
    assert "IOUT = 200 mA" in context.footnote_atoms
    assert "IOUT = 200 mA" in (context.effective_conditions or "")
    assert "row" in context.sources
    assert any(
        source.startswith("footnote:")
        for source in context.sources
    )
    assert context.conflicts == []


def test_condition_context_inherits_roc_section_defaults():
    index, store = _unlabeled_operating_index()
    context = resolve_condition_context(
        index,
        store.get("ev-t1-r0"),
    )

    assert context.row_conditions is None
    assert "over operating junction temperature range" in (
        context.table_conditions or ""
    )
    assert context.effective_conditions == context.table_conditions
    assert context.conflicts == []


def test_condition_conflict_is_non_repairable():
    footnotes = [
        FootnoteEntry(
            footnote_id="fn-p1-4",
            marker="(4)",
            page=1,
            text="(4) Measured with IOUT = 200 mA.",
            source_hash="fn4-hash",
            table_ids=[1],
        ),
        FootnoteEntry(
            footnote_id="fn-p1-5",
            marker="(5)",
            page=1,
            text="(5) Measured with IOUT = 500 mA.",
            source_hash="fn5-hash",
            table_ids=[1],
        ),
    ]
    index, store = make_index(
        rows=[
            [
                "VDO (4) (5) | Dropout voltage",
                "TJ = 25°C",
                "",
                "",
                "10",
                "mV",
            ]
        ],
        footnotes=footnotes,
    )
    evidence = store.get("ev-t1-r0")
    candidate = make_candidate(
        evidence,
        raw_value="10",
        value_type="max",
        unit="mV",
        test_conditions="TJ = 25°C",
        extra_evidence=[
            store.get("ev-fn-fn-p1-4"),
            store.get("ev-fn-fn-p1-5"),
        ],
    )
    validator = V2Validator(index, store)

    result = validator.validate_candidate(candidate)

    assert result.status == "pending_review"
    assert "CONDITION_CONFLICT" in result.error_codes
    decision = repair_candidate(
        candidate,
        result,
        evidence,
        document_index=index,
    )
    assert decision.status == "not_repairable"


def test_condition_inheritance_rejects_mismatched_section():
    section = SectionEntry(
        section_id="sec-p1-1",
        title="Recommended Operating Conditions",
        page=1,
        text=(
            "Recommended Operating Conditions\n"
            "over operating junction temperature range "
            "(unless otherwise noted)"
        ),
        source_hash="roc-hash",
    )
    other = SectionEntry(
        section_id="sec-p2-1",
        title="Unrelated section",
        page=2,
        text="Unrelated conditions IOUT = 1 A",
        source_hash="other-hash",
    )
    columns = ["", "", "MIN", "NOM", "MAX", "UNIT"]
    index, store = make_index(
        columns=columns,
        rows=[["VIN", "Input voltage", "1.5", "", "6.0", "V"]],
        sections=[section, other],
    )
    validator = V2Validator(index, store)
    tampered = store.get("ev-t1-r0").model_copy(
        update={"section_id": "sec-p2-1"}
    )
    candidate = make_candidate(
        tampered,
        parameter_name="input_voltage",
        raw_value="6.0",
        value_type="max",
        unit="V",
        test_conditions=(
            "over operating junction temperature range "
            "(unless otherwise noted)"
        ),
    )

    result = validator.validate_candidate(
        candidate,
        expected_parameter_name="input_voltage",
    )

    assert result.status == "invalid"
    assert "SOURCE_SECTION_MISMATCH" in result.error_codes
