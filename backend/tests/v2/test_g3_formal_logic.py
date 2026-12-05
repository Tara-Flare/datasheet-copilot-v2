"""G3 formal EvidenceStore/Agent Tools/Validator integration tests."""

from __future__ import annotations

import pytest

from app.schemas.candidate import ParameterCandidate
from app.validation.v2_validator import V2Validator


pytestmark = pytest.mark.requires_data


def test_formal_ground_current_fragments_and_physical_replay(tps7a02_index):
    index, store = tps7a02_index
    table = index.get_table(9)

    assert len(table.fragments_for_row(8)) == 2
    assert len(table.fragments_for_row(9)) == 2
    assert len(table.fragments_for_row(10)) == 1
    assert len(table.fragments_for_row(11)) == 1

    sixty = store.get("ev-t9-r9-f0")
    loaded_one = store.get("ev-t9-r9-f1")
    assert sixty.raw_fields["MAX"] == "60"
    assert sixty.raw_unit == "nA"
    assert "IOUT = 0 mA" in (sixty.test_conditions or "")
    assert loaded_one.raw_fields["TYP"] == "1"
    assert loaded_one.raw_unit == "%"
    assert "5 µA ≤ IOUT < 1 mA" in (loaded_one.test_conditions or "")

    # Historical physical evidence remains resolvable for E0–E5 replay.
    physical = store.get("ev-t9-r9")
    assert physical.raw_fields["MAX"] == "60"
    assert physical.raw_fields["TYP"] == "1"


def test_read_table_returns_logical_rows_and_row_footnotes(tps7a02_tools):
    ground = tps7a02_tools.read_table({
        "table_id": 9,
        "row_indices": [9],
    })
    assert [row.evidence_ref.evidence_id for row in ground.rows] == [
        "ev-t9-r9-f0",
        "ev-t9-r9-f1",
    ]
    assert ground.footnotes == []
    assert all(row.footnotes == [] for row in ground.rows)

    dropout = tps7a02_tools.read_table({
        "table_id": 9,
        "row_indices": [18],
    })
    assert dropout.rows[0].evidence_ref.evidence_id == "ev-t9-r18"
    assert [
        note.evidence_id for note in dropout.rows[0].footnotes
    ] == ["ev-fn-fn-p7-4"]
    assert [
        note.evidence_id for note in dropout.footnotes
    ] == ["ev-fn-fn-p7-4"]


def test_validator_accepts_repared_60na_and_ignores_irrelevant_footnote(
    tps7a02_index,
):
    index, store = tps7a02_index
    validator = V2Validator(index, store)
    row = store.get("ev-t9-r9-f0")
    footnote = store.get("ev-fn-fn-p7-4")

    candidate = ParameterCandidate(
        parameter_name="quiescent_current",
        raw_value="60",
        value_type="max",
        unit="nA",
        test_conditions="IOUT = 0 mA | TJ = -40°C to +85°C",
        evidence_refs=[row, footnote],
    )
    result = validator.validate_candidate(candidate)

    assert result.status == "validated"
    assert result.error_codes == []


def test_validator_rejects_loaded_ground_current_fragment(tps7a02_index):
    index, store = tps7a02_index
    validator = V2Validator(index, store)
    loaded = store.get("ev-t9-r9-f1")

    candidate = ParameterCandidate(
        parameter_name="quiescent_current",
        raw_value="1",
        value_type="typ",
        unit="%",
        test_conditions="5 µA ≤ IOUT < 1 mA | TJ = 25°C",
        evidence_refs=[loaded],
    )
    result = validator.validate_candidate(candidate)

    assert result.status == "invalid"
    assert "PARAMETER_ROW_MISMATCH" in result.error_codes
    assert "UNIT_NOT_ALLOWED" in result.error_codes
