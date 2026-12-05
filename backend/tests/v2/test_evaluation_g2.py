"""G2 scope, evidence, review and test-set isolation tests."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from app.evaluation.annotation import (
    UNIT_FIELD_KEYS,
    _field_value,
    _value_fields,
    write_annotation_package,
)
from app.evaluation.coverage import CoverageManager
from app.evaluation.matcher import (
    evidence_matches,
    field_views,
    strict_compatible,
)
from app.evaluation.metrics import compute_metrics
from app.evaluation.normalization import (
    canonical_unit,
    to_condition_clauses,
    value_spec,
)
from app.evaluation.review import (
    freeze_gold_dataset,
    import_review_rows,
    qc_rows,
)
from app.evaluation.schemas import (
    CoverageEntry,
    EvaluationScope,
    EvidenceBundle,
    EvidenceSpec,
    GoldDataset,
    GoldDocument,
    GoldRecord,
    PredictionRecord,
    ReviewSpec,
    UnitSpec,
)
from app.evaluation.test_set import build_test_set


def _evidence(
    evidence_id="ev-t9-r1",
    *,
    table_id=9,
    row_index=1,
    source_hash="hash-1",
):
    return EvidenceBundle(
        primary=EvidenceSpec(
            kind="table_row",
            evidence_id=evidence_id,
            page=6,
            table_id=table_id,
            row_index=row_index,
            text="VDO | Dropout voltage | 1050 | mV",
            source_hash=source_hash,
        )
    )


def _gold(
    *,
    gold_id="gold-1",
    document_id="doc-1",
    parameter="dropout_voltage",
    source_scope="table:9",
    evidence=None,
    value="1050",
):
    return GoldRecord(
        gold_id=gold_id,
        document_id=document_id,
        parameter_identity=parameter,
        evaluation_eligible=True,
        value_type="max",
        value=value_spec(value),
        unit=UnitSpec(raw="mV", canonical=canonical_unit("mV")),
        conditions=to_condition_clauses(
            "TJ = 25°C",
            source_evidence_id="ev-t9-r1",
        ),
        evidence=evidence or _evidence(),
        review=ReviewSpec(status="confirmed", reviewer="human"),
        coverage_status="complete",
        split="development",
        source_scope=source_scope,
    )


def _prediction(
    *,
    prediction_id="pred-1",
    document_id="doc-1",
    parameter="dropout_voltage",
    table_id=9,
    row_index=1,
    source_hash="hash-1",
    source_scope=None,
    value="1050",
):
    return PredictionRecord(
        prediction_id=prediction_id,
        document_id=document_id,
        parameter_identity=parameter,
        source_scope=source_scope,
        value_type="max",
        value=value_spec(value),
        unit=UnitSpec(raw="mV", canonical=canonical_unit("mV")),
        conditions=to_condition_clauses(
            "TJ = 25°C",
            source_evidence_id="ev-t9-r1",
        ),
        evidence=_evidence(
            table_id=table_id,
            row_index=row_index,
            evidence_id=f"ev-t{table_id}-r{row_index}",
            source_hash=source_hash,
        ),
        stage="validated",
    )


def _dataset(records, coverage=None):
    return GoldDataset(
        dataset_version="test-g2",
        documents=[
            GoldDocument(
                document_id=records[0].document_id,
                sample_id="sample",
                split="development",
                source_scope=records[0].source_scope,
                coverage_status="complete",
            )
        ],
        records=records,
        coverage=coverage or [
            CoverageEntry(
                document_id=records[0].document_id,
                parameter_identity=records[0].parameter_identity,
                source_scope=records[0].source_scope,
                status="complete",
                gold_record_count=len(records),
                split="development",
            )
        ],
        splits={"development": [records[0].document_id]},
        source={"kind": "synthetic_test_gold"},
    )


def test_out_of_scope_prediction_is_not_fp_and_scope_matched_is_tp():
    gold = [_gold()]
    dataset = _dataset(gold)
    out_of_scope = _prediction(
        prediction_id="pred-table7",
        table_id=7,
        row_index=0,
    )
    matched = _prediction(prediction_id="pred-table9")
    metrics = compute_metrics(
        gold,
        [out_of_scope, matched],
        stage="validated",
        coverage=CoverageManager(dataset),
    )

    assert metrics["prediction_count"] == 1
    assert metrics["excluded_prediction_count"] == 1
    assert metrics["out_of_scope_predictions"][0]["prediction_id"] == (
        "pred-table7"
    )
    assert metrics["out_of_scope_predictions"][0]["reason"] == (
        "SOURCE_SCOPE_NOT_IN_GOLD_SCOPE"
    )
    assert metrics["official"]["tp"] == 1
    assert metrics["official"]["fp"] == 0


def test_unannotated_parameter_prediction_is_not_fp():
    gold = [_gold()]
    dataset = _dataset(gold)
    metrics = compute_metrics(
        gold,
        [
            _prediction(
                prediction_id="pred-output",
                parameter="output_voltage",
            )
        ],
        stage="validated",
        coverage=CoverageManager(dataset),
    )

    assert metrics["prediction_count"] == 0
    assert metrics["excluded_prediction_count"] == 1
    assert metrics["out_of_scope_predictions"][0]["reason"] == (
        "DOCUMENT_OR_PARAMETER_NOT_IN_GOLD_SCOPE"
    )
    assert metrics["official"]["fp"] == 0


def test_explicit_source_scope_filters_both_sides():
    gold = [
        _gold(gold_id="gold-t9", source_scope="table:9"),
        _gold(
            gold_id="gold-t7",
            source_scope="table:7",
            evidence=_evidence(
                evidence_id="ev-t7-r0",
                table_id=7,
                row_index=0,
            ),
        ),
    ]
    dataset = _dataset(gold, coverage=[
        CoverageEntry(
            document_id="doc-1",
            parameter_identity="dropout_voltage",
            source_scope="table:9",
            status="complete",
            gold_record_count=1,
            split="development",
        ),
        CoverageEntry(
            document_id="doc-1",
            parameter_identity="dropout_voltage",
            source_scope="table:7",
            status="complete",
            gold_record_count=1,
            split="development",
        ),
    ])
    metrics = compute_metrics(
        gold,
        [
            _prediction(prediction_id="pred-t9"),
            _prediction(
                prediction_id="pred-t7",
                table_id=7,
                row_index=0,
                source_hash="hash-t7",
            ),
        ],
        stage="validated",
        coverage=CoverageManager(dataset),
        scope=EvaluationScope(source_scope="table:9"),
    )

    assert metrics["gold_count"] == 1
    assert metrics["prediction_count"] == 1
    assert metrics["official"]["tp"] == 1
    assert metrics["official"]["fp"] == 0


def test_evidence_hash_mismatch_breaks_strict_match():
    gold = _gold()
    wrong_hash = _prediction(source_hash="different")
    correct_hash = _prediction(prediction_id="pred-ok")

    assert evidence_matches(
        gold.evidence.primary,
        wrong_hash.evidence.primary,
    ) is False
    assert strict_compatible(gold, wrong_hash) is False
    assert strict_compatible(gold, correct_hash) is True


def test_raw_field_aliases_cover_vendor_column_names():
    raw_fields = {
        "Parameters": "Input Quiescent Current",
        "Sym.": "Iq",
        "Min.": "-",
        "Typ.": "1.6",
        "Max.": "4",
        "Units": "µA",
        "Conditions": "IL = 0 mA",
    }

    assert _value_fields(raw_fields) == [("typ", "1.6"), ("max", "4")]
    assert _field_value(raw_fields, UNIT_FIELD_KEYS) == "µA"


def test_review_qc_requires_reviewer_and_second_review():
    rows = [
        {
            "annotation_id": "row-1",
            "parameter_identity": "dropout_voltage",
            "document_id": "doc",
            "page": "6",
            "table_id": "9",
            "row_index": "18",
            "fragment_index": "",
            "primary_evidence_id": "ev-t9-r18",
            "primary_source_hash": "hash",
            "requires_second_review": "TRUE",
            "auto_qc_flags": "multiple_value_fields",
            "review_status": "confirmed",
            "reviewer": "",
            "gold_value": "1050",
            "gold_value_type": "max",
            "gold_unit": "mV",
            "gold_conditions": "TJ = 25°C",
            "second_reviewer": "",
            "adjudication": "",
        }
    ]
    summary = qc_rows(rows)
    codes = {error["code"] for error in summary["errors"]}

    assert summary["ok"] is False
    assert "CONFIRMED_MISSING_FIELD" in codes
    assert "SECOND_REVIEW_REQUIRED" in codes
    assert summary["high_risk"]


def test_review_qc_detects_duplicate_gold_key():
    base = {
        "parameter_identity": "dropout_voltage",
        "document_id": "doc",
        "page": "6",
        "table_id": "9",
        "row_index": "18",
        "fragment_index": "",
        "review_status": "unreviewed",
        "gold_value_type": "max",
    }
    summary = qc_rows([
        {**base, "annotation_id": "a"},
        {**base, "annotation_id": "b"},
    ])

    assert any(
        item["code"] == "DUPLICATE_GOLD_KEY"
        for item in summary["errors"]
    )


def _write_package(tmp_path: Path) -> Path:
    package = {
        "schema": "ldo-annotation-package/v1",
        "document_id": "doc",
        "part_number": "TEST",
        "page_count": 10,
        "rows": [
            {
                "annotation_id": "row-1",
                "parameter_identity": "dropout_voltage",
                "scope_class": "specification",
                "primary_source_hash": "hash",
            }
        ],
    }
    path = tmp_path / "package.json"
    path.write_text(json.dumps(package), encoding="utf-8")
    return path


def _write_review(tmp_path: Path, rows: list[dict]) -> Path:
    path = tmp_path / "review.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def test_review_import_does_not_auto_confirm_unreviewed_rows(tmp_path):
    package = _write_package(tmp_path)
    review = _write_review(tmp_path, [
        {
            "annotation_id": "row-1",
            "parameter_identity": "dropout_voltage",
            "document_id": "doc",
            "page": "6",
            "table_id": "9",
            "row_index": "18",
            "fragment_index": "",
            "primary_evidence_id": "ev-t9-r18",
            "primary_source_hash": "hash",
            "review_status": "unreviewed",
            "reviewer": "",
            "gold_value": "",
            "gold_value_type": "",
            "gold_unit": "",
            "gold_conditions": "",
        }
    ])
    result = import_review_rows(
        review,
        package,
        document_id="doc",
        dataset_version="test-import",
        split="test",
        out_dir=tmp_path / "out",
    )

    assert result["imported"] is True
    assert result["records"] == 0
    dataset = json.loads(
        (tmp_path / "out" / "gold_dataset.json").read_text()
    )
    assert dataset["records"] == []
    assert all(
        entry["status"] != "complete"
        for entry in dataset["coverage"]
    )


def test_review_import_accepts_only_human_confirmed_row(tmp_path):
    package = _write_package(tmp_path)
    review = _write_review(tmp_path, [
        {
            "annotation_id": "row-1",
            "parameter_identity": "dropout_voltage",
            "document_id": "doc",
            "page": "6",
            "table_id": "9",
            "row_index": "18",
            "fragment_index": "",
            "primary_evidence_id": "ev-t9-r18",
            "primary_source_hash": "hash",
            "review_status": "confirmed",
            "reviewer": "human-a",
            "gold_value": "1050",
            "gold_value_type": "max",
            "gold_unit": "mV",
            "gold_conditions": "TJ = 25°C",
        }
    ])
    result = import_review_rows(
        review,
        package,
        document_id="doc",
        dataset_version="test-import",
        split="test",
        out_dir=tmp_path / "out",
    )

    assert result["imported"] is True
    assert result["records"] == 1
    dataset = json.loads(
        (tmp_path / "out" / "gold_dataset.json").read_text()
    )
    record = dataset["records"][0]
    assert record["review"]["status"] == "confirmed"
    assert record["review"]["reviewer"] == "human-a"
    assert dataset["freeze"]["status"] == "not_frozen"
    assert all(
        entry["status"] != "complete"
        for entry in dataset["coverage"]
    )


def test_freeze_requires_explicit_flag_and_complete_coverage(tmp_path):
    dataset = _dataset([_gold()])
    path = tmp_path / "gold.json"
    path.write_text(
        dataset.model_dump_json(indent=2),
        encoding="utf-8",
    )

    refused = freeze_gold_dataset(
        path,
        reviewer="human",
        out_dir=tmp_path / "frozen",
        confirm_freeze=False,
    )
    assert refused["frozen"] is False
    assert refused["reason"] == "CONFIRM_FREEZE_FLAG_REQUIRED"

    dataset.coverage[0].status = "partial"
    path.write_text(
        dataset.model_dump_json(indent=2),
        encoding="utf-8",
    )
    incomplete = freeze_gold_dataset(
        path,
        reviewer="human",
        out_dir=tmp_path / "frozen",
        confirm_freeze=True,
    )
    assert incomplete["frozen"] is False
    assert incomplete["reason"] == "COVERAGE_INCOMPLETE"


def test_test_set_rejects_development_document_overlap(tmp_path):
    manifest = {
        "development_document_ids": ["tps7a02"],
        "documents": [
            {
                "document_id": "tps7a02",
                "pdf": str(tmp_path / "missing.pdf"),
                "part_number": "TPS7A02",
            }
        ],
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ValueError, match="overlaps development"):
        build_test_set(
            path,
            output_dir=tmp_path / "out",
            base_dir=tmp_path,
        )


@pytest.mark.requires_data
def test_tps7a02_annotation_worklist_and_draft_are_unreviewed(tmp_path):
    pdf = Path("data/samples/TPS7A02.pdf")
    cache = Path("data/cache/docling")
    if not pdf.is_file() or not cache.is_dir():
        pytest.skip("TPS7A02 source fixture is not available")
    result = write_annotation_package(
        pdf,
        tmp_path / "annotation",
        cache_dir=cache,
        document_id="tps7a02",
    )
    package = json.loads(
        (tmp_path / "annotation" / "tps7a02_annotation_package.json")
        .read_text(encoding="utf-8")
    )
    rows = package["rows"]
    drafts = package["draft_rows"]

    assert result["row_count"] == len(rows)
    assert rows
    assert all(row["review_status"] == "unreviewed" for row in rows)
    assert all(not row["gold_value"] for row in rows)
    assert all(
        draft["draft_status"] == "unreviewed"
        and draft["review_status"] == "unreviewed"
        for draft in drafts
    )
    assert any(
        "absolute_maximum_rating" in row["auto_qc_flags"]
        for row in rows
    )
    assert any(
        row["suggested_review_status"] == "reject"
        for row in rows
    )
    assert any(
        row["suggested_review_status"] == "pending"
        and row["scope_class"] == "specification"
        for row in rows
    )
    assert "gold_id" not in package


def test_field_views_are_order_independent_for_committed_records():
    gold = [
        _gold(
            gold_id="g1",
            value="1",
            evidence=_evidence("ev-t9-r1", row_index=1, source_hash="h1"),
        ),
        _gold(
            gold_id="g2",
            value="2",
            evidence=_evidence("ev-t9-r2", row_index=2, source_hash="h2"),
        ),
    ]
    predictions = [
        _prediction(
            prediction_id="p2",
            value="2",
            table_id=9,
            row_index=2,
            source_hash="h2",
        ),
        _prediction(
            prediction_id="p1",
            value="1",
            table_id=9,
            row_index=1,
            source_hash="h1",
        ),
    ]
    views = field_views(gold, predictions)

    assert views["evidence"]["accuracy"] == 1.0
    assert views["value_type"]["accuracy"] == 1.0
