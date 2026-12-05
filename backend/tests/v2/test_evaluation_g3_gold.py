"""G3 Gold review/import edge-case tests."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from app.evaluation.review import (
    import_review_rows,
    qc_rows,
)


def _package(path: Path) -> Path:
    payload = {
        "document_id": "doc",
        "part_number": "TPS7A02",
        "page_count": 48,
        "rows": [],
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _write_csv(path: Path, rows: list[dict]) -> Path:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def _row(**overrides):
    row = {
        "annotation_id": "quiescent_current:t9:r9:fNone",
        "parameter_identity": "quiescent_current",
        "document_id": "doc",
        "page": "6",
        "table_id": "9",
        "row_index": "9",
        "fragment_index": "",
        "primary_evidence_id": "ev-t9-r9-f0",
        "primary_source_hash": "hash",
        "review_status": "confirmed",
        "reviewer": "human",
        "second_reviewer": "",
        "adjudication": "",
        "gold_value": "60",
        "gold_value_type": "max",
        "gold_unit": "nA",
        "gold_conditions": "IOUT = 0 mA; TJ = -40°C to +85°C",
        "review_notes": "",
        "rejected_reason": "",
        "requires_second_review": "FALSE",
        "auto_qc_flags": "",
        "suggested_review_status": "pending",
    }
    row.update(overrides)
    return row


def test_qc_accepts_zero_row_index(tmp_path):
    summary = qc_rows([
        _row(
            annotation_id="input_voltage:t7:r0:fNone",
            parameter_identity="input_voltage",
            table_id="7",
            row_index="0",
            primary_evidence_id="ev-t7-r0",
            gold_value="1.5",
            gold_value_type="min",
            gold_unit="V",
            gold_conditions="over operating junction temperature range",
        )
    ])

    assert summary["ok"] is True
    assert summary["errors"] == []


def test_import_derives_fragment_index_and_record_coverage(tmp_path):
    package = _package(tmp_path / "package.json")
    review = _write_csv(tmp_path / "review.csv", [_row()])
    coverage = _write_csv(tmp_path / "coverage.csv", [
        {
            "document_id": "doc",
            "parameter_identity": "quiescent_current",
            "source_scope": "table:9",
            "status": "complete",
            "reason": "reviewed",
            "gold_record_count": 1,
            "expected_scope": "specification",
            "split": "development",
        }
    ])
    result = import_review_rows(
        review,
        package,
        document_id="doc",
        dataset_version="g3-test",
        split="development",
        coverage_csv=coverage,
        out_dir=tmp_path / "out",
    )

    assert result["imported"] is True
    dataset = json.loads(
        (tmp_path / "out" / "gold_dataset.json").read_text()
    )
    record = dataset["records"][0]
    assert record["evidence"]["primary"]["evidence_id"] == "ev-t9-r9-f0"
    assert record["evidence"]["primary"]["fragment_index"] == 0
    assert record["coverage_status"] == "complete"
    assert dataset["documents"][0]["coverage_status"] == "complete"
