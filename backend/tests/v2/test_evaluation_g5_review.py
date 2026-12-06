"""Targeted G5 review/import tests.

These tests cover the table-default parser and the review import fields that
carry real footnote evidence and condition provenance into Gold.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from app.evaluation.evidence_rules import parse_table_defaults
from app.evaluation.review import _auxiliary_evidence, import_review_rows


def test_mcp_table_defaults_keep_common_conditions():
    lines = [
        "1.0 ELECTRICAL CHARACTERISTICS",
        (
            "Electrical Characteristics: Unless otherwise specified, all limits "
            "are established for VIN = VR + 1V, ILOAD = 100 µA, COUT = 1 µF "
            "(X7R), CIN = 1 µF (X7R), TA = +25°C."
        ),
        (
            "Boldface type applies for junction temperatures, TJ (Note 6) "
            "of -40°C to +125°C."
        ),
        "Parameters Min. Typ. Max. Units Conditions",
    ]
    parsed = parse_table_defaults(lines)
    assert parsed["conditions"] == [
        "VIN = VR + 1V",
        "ILOAD = 100 µA",
        "COUT = 1 µF (X7R)",
        "CIN = 1 µF (X7R)",
        "TA = +25°C",
    ]
    assert all("Boldface" not in item for item in parsed["conditions"])


def test_tlv_table_defaults_parse_common_conditions():
    lines = [
        "6.5 Electrical Characteristics",
        (
            "At VIN = VOUT(nom) + 0.5 V or 2 V (whichever is greater); "
            "IOUT = 10 mA, VEN = 0.9 V, COUT = 1 μF, and TJ = –40°C to "
            "+125°C,"
        ),
        "unless otherwise noted. Typical values are at TJ = 25°C.",
        "PARAMETER TEST CONDITIONS MIN TYP MAX UNIT",
    ]
    parsed = parse_table_defaults(lines)
    assert "VIN = VOUT(nom) + 0.5 V or 2 V (whichever is greater)" in (
        parsed["conditions"]
    )
    assert "IOUT = 10 mA" in parsed["conditions"]
    assert "VEN = 0.9 V" in parsed["conditions"]
    assert "COUT = 1 μF" in parsed["conditions"]
    assert "TJ = –40°C to +125°C" in parsed["conditions"]


def test_auxiliary_evidence_roundtrip():
    payload = json.dumps([{
        "kind": "footnote",
        "evidence_id": "ev-fn-p3-note1",
        "page": 3,
        "text": "Note 1: test footnote",
        "source_hash": "abc",
    }])
    specs = _auxiliary_evidence(payload)
    assert len(specs) == 1
    assert specs[0].kind == "footnote"
    assert specs[0].evidence_id == "ev-fn-p3-note1"
    assert specs[0].page == 3


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def test_import_review_rows_keeps_auxiliary_evidence_and_provenance(
    tmp_path: Path,
):
    package = {
        "document_id": "doc_test",
        "vendor": "test",
        "part_number": "PART",
        "pdf_sha256": "pdfhash",
        "page_count": 1,
        "rows": [{
            "annotation_id": "input_voltage:t2:r1:fNone",
            "primary_source_hash": "rowhash",
        }],
    }
    package_path = tmp_path / "package.json"
    package_path.write_text(json.dumps(package), encoding="utf-8")
    review_rows = [{
        "annotation_id": "input_voltage:t2:r1:fNone",
        "source_annotation_id": "input_voltage:t2:r1:fNone",
        "parameter_identity": "input_voltage",
        "document_id": "test:sample",
        "page": "1",
        "table_id": "2",
        "row_index": "1",
        "fragment_index": "",
        "primary_evidence_id": "ev-t2-r1",
        "primary_source_hash": "rowhash",
        "raw_row_text": "Input voltage | 2.3 | 6.0 | V | Note 1",
        "table_default_conditions": "VIN = VR + 1V; TA = +25°C",
        "row_conditions": "Note 1",
        "footnote_conditions": "Note 1",
        "condition_sources": json.dumps({"table": 2}),
        "auxiliary_evidence_json": json.dumps([{
            "kind": "footnote",
            "evidence_id": "ev-fn-p3-note1",
            "page": 3,
            "text": "Note 1: real text",
            "source_hash": "footnotehash",
        }]),
        "provenance_notes": "Boldface rule retained",
        "review_status": "confirmed",
        "reviewer": "tester",
        "gold_value": "2.3",
        "gold_value_type": "min",
        "gold_unit": "V",
        "gold_conditions": "VIN = VR + 1V; Note 1",
        "review_notes": "test",
    }]
    review_path = tmp_path / "review.csv"
    _write_csv(review_path, review_rows)
    coverage_rows = [{
        "document_id": "doc_test",
        "parameter_identity": parameter,
        "source_scope": "table:2",
        "status": "complete" if parameter == "input_voltage"
        else "confirmed_absent",
        "reason": "test",
        "gold_record_count": "1" if parameter == "input_voltage" else "0",
        "pending_record_count": "0",
        "expected_scope": "specification",
        "split": "test",
    } for parameter in (
        "input_voltage", "output_voltage", "output_current",
        "quiescent_current", "dropout_voltage", "shutdown_current",
    )]
    coverage_path = tmp_path / "coverage.csv"
    _write_csv(coverage_path, coverage_rows)
    report = import_review_rows(
        review_path,
        package_path,
        document_id="doc_test",
        dataset_version="test-gold",
        split="test",
        coverage_csv=coverage_path,
        out_dir=tmp_path / "import",
    )
    assert report["imported"] is True
    dataset = json.loads(
        (tmp_path / "import/gold_dataset.json").read_text(encoding="utf-8")
    )
    record = dataset["records"][0]
    assert record["evidence"]["auxiliary"][0]["evidence_id"] == (
        "ev-fn-p3-note1"
    )
    assert record["provenance"]["table_default_conditions"] == (
        "VIN = VR + 1V; TA = +25°C"
    )
    assert record["provenance"]["provenance_notes"] == (
        "Boldface rule retained"
    )
    assert record["provenance"]["auxiliary_evidence_ids"] == [
        "ev-fn-p3-note1"
    ]
