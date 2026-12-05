"""Offline replay of saved E2/E3 live-run Candidate drafts.

The fixture contains only Candidate drafts and evidence IDs copied from the
saved run verdicts. It is replay input, not Gold, and no model is called.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.agents.parameter_repair import repair_candidate
from app.schemas.candidate import ParameterCandidate
from app.validation.v2_validator import V2Validator


pytestmark = pytest.mark.requires_data

FIXTURE = Path(__file__).with_name("fixtures") / (
    "live_e2_e3_candidates.json"
)


def _candidate(store, entry: dict) -> ParameterCandidate:
    return ParameterCandidate(
        parameter_name=entry["parameter_name"],
        raw_name=entry.get("parameter_name"),
        raw_value=entry["raw_value"],
        value_type=entry.get("value_type"),
        unit=entry.get("unit"),
        test_conditions=entry.get("test_conditions"),
        evidence_refs=[
            store.get(evidence_id)
            for evidence_id in entry["evidence_ids"]
        ],
    )


def test_saved_e2_e3_candidates_all_validate_after_fixes(
    tps7a02_tools,
):
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    validator = V2Validator(
        tps7a02_tools.document_index,
        tps7a02_tools.evidence_store,
    )
    checked = 0

    for group in ("runs", "originals"):
        for run_name, entries in data[group].items():
            for entry in entries:
                candidate = _candidate(
                    tps7a02_tools.evidence_store,
                    entry,
                )
                result = validator.validate_candidate(
                    candidate,
                    expected_parameter_name=entry["parameter_name"],
                )
                if result.status != "validated":
                    evidence = next(
                        (
                            ref for ref in candidate.evidence_refs
                            if ref.kind == "table_row"
                        ),
                        None,
                    )
                    decision = repair_candidate(
                        candidate,
                        result,
                        evidence,
                        document_index=validator.document_index,
                    )
                    if decision.candidate is not None:
                        candidate = decision.candidate
                        result = validator.validate_candidate(
                            candidate,
                            expected_parameter_name=entry[
                                "parameter_name"
                            ],
                        )
                assert result.status == "validated", (
                    group,
                    run_name,
                    entry,
                    result.error_codes,
                )
                assert str(candidate.test_conditions or "").strip()
                checked += 1

    assert checked == 74


def test_saved_wrong_parameter_still_rejected(tps7a02_tools):
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    entry = next(
        item
        for item in data["runs"]["E2"]
        if item["parameter_name"] == "output_voltage"
        and item["raw_value"] == "0.8"
    )
    entry = dict(entry, parameter_name="input_voltage")
    validator = V2Validator(
        tps7a02_tools.document_index,
        tps7a02_tools.evidence_store,
    )

    result = validator.validate_candidate(
        _candidate(tps7a02_tools.evidence_store, entry),
        expected_parameter_name="input_voltage",
    )

    assert result.status == "invalid"
    assert "PARAMETER_ROW_MISMATCH" in result.error_codes


def test_saved_wrong_value_still_rejected(tps7a02_tools):
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    entry = next(
        item
        for item in data["runs"]["E3"]
        if item["parameter_name"] == "output_current"
        and item["raw_value"] == "200"
    )
    entry = dict(entry, raw_value="201")
    validator = V2Validator(
        tps7a02_tools.document_index,
        tps7a02_tools.evidence_store,
    )

    result = validator.validate_candidate(
        _candidate(tps7a02_tools.evidence_store, entry),
        expected_parameter_name="output_current",
    )

    assert result.status == "invalid"
    assert "VALUE_NOT_IN_EVIDENCE" in result.error_codes


def test_loaded_and_dropout_ground_current_still_rejected(
    tps7a02_tools,
):
    store = tps7a02_tools.evidence_store
    validator = V2Validator(
        tps7a02_tools.document_index,
        store,
    )
    cases = [
        ("ev-t9-r9", "1", "typ", "5 µA ≤ IOUT < 1 mA | TJ = -40°C to +85°C"),
        (
            "ev-t9-r13",
            "25",
            "typ",
            "IOUT = 0 mA, VIN = 95% x VOUT(NOM) | TJ = 25°C",
        ),
    ]

    for evidence_id, value, value_type, conditions in cases:
        candidate = ParameterCandidate(
            parameter_name="quiescent_current",
            raw_value=value,
            value_type=value_type,
            unit="nA",
            test_conditions=conditions,
            evidence_refs=[store.get(evidence_id)],
        )
        result = validator.validate_candidate(
            candidate,
            expected_parameter_name="quiescent_current",
        )
        assert result.status == "invalid"
        assert "ROW_IDENTITY_CONDITION_MISMATCH" in (
            result.error_codes
        )
