"""G7 regression tests for explicit state evidence and value-condition binding."""

from __future__ import annotations

from app.parsing.evidence_store import EvidenceStore
from app.schemas.candidate import ParameterCandidate
from app.schemas.document import DocumentIndex, SectionEntry, TableEntry
from app.validation.v2_validator import V2Validator


def _index(text: str, rows: list[list[str]]):
    index = DocumentIndex(
        document_id="doc",
        filename="synthetic.pdf",
        pdf_sha256="pdf",
        page_count=1,
        source_hash="source",
        sections=[SectionEntry(
            section_id="sec-1",
            title="DC CHARACTERISTICS",
            page=1,
            text=text,
            source_hash="section",
        )],
        tables=[TableEntry(
            table_id=1,
            page_numbers=[1],
            section_id="sec-1",
            columns=[
                "Parameter", "Min.", "Typ.", "Max.", "Units", "Conditions",
            ],
            rows=rows,
            row_count=len(rows),
            column_count=6,
            source_hash="table",
        )],
    )
    return index, EvidenceStore(index)


def _candidate(evidence, **updates):
    payload = {
        "parameter_name": "quiescent_current",
        "raw_name": evidence.parameter_name,
        "raw_value": "35",
        "value_type": "typ",
        "unit": evidence.raw_unit,
        "test_conditions": evidence.test_conditions,
        "evidence_refs": [evidence],
    }
    payload.update(updates)
    return ParameterCandidate(**payload)


def test_spx_disabled_quiescent_is_rejected():
    index, store = _index(
        "DC CHARACTERISTICS\nLogic high - enable; logic low or open = shutdown",
        [[
            "Quiescent Current (IGND)", "", "0.05", "3", "µA",
            "VENABLE ≤ 0.4V",
        ]],
    )
    evidence = store.get("ev-t1-r0")
    result = V2Validator(index, store).validate_candidate(
        _candidate(
            evidence,
            parameter_name="quiescent_current",
            raw_value="0.05",
            value_type="typ",
            unit="uA",
            test_conditions="VENABLE ≤ 0.4V",
        ),
        expected_parameter_name="quiescent_current",
    )
    assert result.status == "invalid"
    assert "PARAMETER_ROW_STATE_MISMATCH" in result.error_codes


def test_tlv_enabled_quiescent_is_accepted():
    index, store = _index(
        "DC CHARACTERISTICS\nAt VEN = 0.9 V",
        [
            ["Enable pin high (enabled)", "", "0.9", "", "V", ""],
            ["Ground pin current", "", "35", "55", "µA", "IOUT = 0 mA"],
        ],
    )
    evidence = store.get("ev-t1-r1")
    result = V2Validator(index, store).validate_candidate(
        _candidate(
            evidence,
            parameter_name="quiescent_current",
            raw_value="35",
            value_type="typ",
            unit="uA",
            test_conditions="IOUT = 0 mA",
        ),
        expected_parameter_name="quiescent_current",
    )
    assert result.status == "validated"
    assert result.error_codes == []


def test_multi_value_condition_binding_accepts_correct_pair():
    index, store = _index(
        "DC CHARACTERISTICS\n",
        [[
            "Maximum Output Current", "250 200", "-", "-", "mA",
            "For VR ≥ 2.5V For VR < 2.5V",
        ]],
    )
    evidence = store.get("ev-t1-r0")
    result = V2Validator(index, store).validate_candidate(
        ParameterCandidate(
            parameter_name="output_current",
            raw_name=evidence.parameter_name,
            raw_value="250",
            value_type="min",
            unit="mA",
            test_conditions="For VR ≥ 2.5V",
            evidence_refs=[evidence],
        ),
        expected_parameter_name="output_current",
    )
    assert result.status == "validated"
    assert "VALUE_CONDITION_MISMATCH" not in result.error_codes


def test_multi_value_condition_binding_rejects_swapped_pair():
    index, store = _index(
        "DC CHARACTERISTICS\n",
        [[
            "Maximum Output Current", "250 200", "-", "-", "mA",
            "For VR ≥ 2.5V For VR < 2.5V",
        ]],
    )
    evidence = store.get("ev-t1-r0")
    result = V2Validator(index, store).validate_candidate(
        ParameterCandidate(
            parameter_name="output_current",
            raw_name=evidence.parameter_name,
            raw_value="250",
            value_type="min",
            unit="mA",
            test_conditions="For VR < 2.5V",
            evidence_refs=[evidence],
        ),
        expected_parameter_name="output_current",
    )
    assert result.status == "invalid"
    assert "VALUE_CONDITION_MISMATCH" in result.error_codes
