"""G1 evaluation infrastructure tests."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from app.evaluation.annotation import write_annotation_package
from app.evaluation.coverage import CoverageManager
from app.evaluation.evaluator import (
    EvaluationLeakageError,
    assert_no_leakage,
    evaluate_batch,
)
from app.evaluation.gold_adapter import (
    adapt_legacy_gold,
    adapt_tps7a02_table9,
)
from app.evaluation.matcher import (
    conditions_equivalent,
    field_views,
    maximum_matching,
    strict_compatible,
)
from app.evaluation.metrics import compute_metrics
from app.evaluation.normalization import (
    canonical_unit,
    measurement_equivalent,
    to_condition_clauses,
    unit_equivalent,
    value_spec,
)
from app.evaluation.prediction_adapter import load_e5_predictions
from app.evaluation.schemas import (
    CoverageEntry,
    EvaluationScope,
    EvidenceBundle,
    EvidenceSpec,
    GoldDataset,
    GoldDocument,
    GoldRecord,
    PredictionBatch,
    PredictionRecord,
    ReviewSpec,
    UnitSpec,
)


def _evidence(
    evidence_id="ev-1",
    *,
    row_index=0,
    table_id=1,
    page=1,
    text="row text",
):
    return EvidenceBundle(
        primary=EvidenceSpec(
            kind="table_row",
            evidence_id=evidence_id,
            page=page,
            table_id=table_id,
            row_index=row_index,
            text=text,
            source_hash=f"hash-{evidence_id}",
        )
    )


def _gold_record(
    *,
    gold_id="gold-1",
    document_id="doc-1",
    parameter="dropout_voltage",
    value="1000",
    unit="mV",
    value_type="max",
    conditions="TJ = 25°C",
    evidence_id="ev-1",
    row_index=0,
    group=None,
):
    return GoldRecord(
        gold_id=gold_id,
        document_id=document_id,
        parameter_identity=parameter,
        evaluation_group=group,
        evaluation_eligible=True,
        value_type=value_type,
        value=value_spec(value),
        unit=UnitSpec(
            raw=unit,
            canonical=canonical_unit(unit),
        ),
        conditions=to_condition_clauses(
            conditions,
            source_evidence_id=evidence_id,
        ),
        evidence=_evidence(evidence_id, row_index=row_index),
        review=ReviewSpec(status="confirmed", reviewer="human"),
        coverage_status="complete",
        split="development",
        source_scope="document",
    )


def _prediction(
    *,
    prediction_id="pred-1",
    document_id="doc-1",
    parameter="dropout_voltage",
    value="1",
    unit="V",
    value_type="max",
    conditions="TJ = 25°C",
    evidence_id="ev-1",
    row_index=0,
    stage="validated",
    group=None,
):
    return PredictionRecord(
        prediction_id=prediction_id,
        document_id=document_id,
        parameter_identity=parameter,
        evaluation_group=group,
        value_type=value_type,
        value=value_spec(value),
        unit=UnitSpec(
            raw=unit,
            canonical=canonical_unit(unit),
        ),
        conditions=to_condition_clauses(
            conditions,
            source_evidence_id=evidence_id,
        ),
        evidence=_evidence(evidence_id, row_index=row_index),
        stage=stage,
        source_status=stage,
    )


def _dataset(records, *, coverage_status="complete", parameter=None):
    parameter = parameter or records[0].parameter_identity
    return GoldDataset(
        dataset_version="test-gold",
        documents=[
            GoldDocument(
                document_id=records[0].document_id,
                sample_id="sample-1",
                vendor="Test",
                part_number="TEST1",
                split="development",
                coverage_status=coverage_status,
            )
        ],
        records=records,
        coverage=[
            CoverageEntry(
                document_id=records[0].document_id,
                parameter_identity=parameter,
                source_scope="document",
                status=coverage_status,
                gold_record_count=len(records),
                split="development",
            )
        ],
        splits={"development": [records[0].document_id]},
        source={"kind": "synthetic_test_gold"},
    )


def test_strict_matching_units_and_formal_metrics():
    gold = [_gold_record()]
    predictions = [_prediction()]
    dataset = _dataset(gold)
    result = evaluate_batch(
        dataset,
        PredictionBatch(
            stage="validated",
            source={"kind": "synthetic_test"},
            predictions=predictions,
        ),
    )
    metrics = result["metrics"]

    assert strict_compatible(gold[0], predictions[0]) is True
    assert metrics["official"]["tp"] == 1
    assert metrics["official"]["precision"] == 1.0
    assert metrics["official"]["recall"] == 1.0
    assert metrics["official"]["f1"] == 1.0
    assert metrics["field_accuracy"]["value"]["accuracy"] == 1.0
    assert metrics["field_accuracy"]["unit"]["accuracy"] == 0.0
    assert metrics["not_evaluable"] is False


def test_duplicate_prediction_counts_as_fp():
    gold = [_gold_record()]
    predictions = [
        _prediction(prediction_id="pred-1"),
        _prediction(prediction_id="pred-2"),
    ]
    metrics = compute_metrics(
        gold,
        predictions,
        stage="validated",
        coverage=CoverageManager(_dataset(gold)),
    )

    assert metrics["official"]["tp"] == 1
    assert metrics["official"]["fp"] == 1
    assert metrics["errors"]["duplicate"] == ["pred-2"]


def test_condition_range_and_wrong_operator():
    gold = _gold_record(conditions="0.8 V <= VOUT < 1.0 V")
    same = _prediction(conditions="0.8V<=VOUT<1.0V")
    wrong = _prediction(conditions="0.8V<VOUT<1.0V")

    assert conditions_equivalent(gold.conditions, same.conditions) is True
    assert conditions_equivalent(gold.conditions, wrong.conditions) is False
    assert strict_compatible(gold, same) is True
    assert strict_compatible(gold, wrong) is False


def test_identity_and_evidence_mismatch_are_not_matched():
    gold = _gold_record()
    wrong_identity = _prediction(parameter="output_voltage")
    wrong_evidence = _prediction(row_index=99)

    assert strict_compatible(gold, wrong_identity) is False
    assert strict_compatible(gold, wrong_evidence) is False


def test_partial_coverage_suppresses_formal_f1():
    gold = [_gold_record()]
    predictions = [_prediction()]
    dataset = _dataset(gold, coverage_status="partial")
    result = evaluate_batch(
        dataset,
        PredictionBatch(
            stage="validated",
            source={"kind": "synthetic_test"},
            predictions=predictions,
        ),
    )
    metrics = result["metrics"]

    assert metrics["official"]["precision"] is None
    assert metrics["official"]["f1"] is None
    assert metrics["diagnostic"]["tp"] == 1
    assert metrics["not_evaluable"] is True
    assert metrics["not_evaluable_reason"] == "COVERAGE_INCOMPLETE"


def test_coverage_states_and_confirmed_absent():
    dataset = _dataset([_gold_record()])
    dataset.coverage.extend([
        CoverageEntry(
            document_id="doc-1",
            parameter_identity="input_voltage",
            source_scope="document",
            status="confirmed_absent",
            split="development",
        ),
        CoverageEntry(
            document_id="doc-1",
            parameter_identity="output_voltage",
            source_scope="document",
            status="unannotated",
            split="development",
        ),
        CoverageEntry(
            document_id="doc-1",
            parameter_identity="output_current",
            source_scope="document",
            status="out_of_scope",
            split="development",
        ),
    ])
    manager = CoverageManager(dataset)

    assert manager.is_evaluable("doc-1", "dropout_voltage") is True
    assert manager.is_evaluable("doc-1", "input_voltage") is True
    assert manager.is_evaluable("doc-1", "output_voltage") is False
    assert manager.is_evaluable("doc-1", "output_current") is False
    assert manager.report()["status_counts"]["confirmed_absent"] == 1


def test_field_diagnostics_report_ambiguous_keys():
    gold = [_gold_record()]
    predictions = [
        _prediction(prediction_id="pred-1", conditions="TJ = 25°C"),
        _prediction(prediction_id="pred-2", conditions="TJ = 50°C"),
    ]
    views = field_views(gold, predictions)

    assert views["conditions"]["linked"] >= 1
    assert views["conditions"]["ambiguous_keys"] >= 1


def test_leakage_guard_rejects_gold_source():
    batch = PredictionBatch(
        stage="validated",
        source={"kind": "gold_dataset"},
        predictions=[_prediction()],
    )
    with pytest.raises(EvaluationLeakageError):
        assert_no_leakage(batch)


def test_legacy_adapter_preserves_groups_and_does_not_merge_loaded_ground(
    tmp_path,
):
    legacy = {
        "samples": [
            {
                "sample_id": "sample",
                "vendor": "Test",
                "model": "LDO1",
                "pdf_sha256": "pdf-hash",
                "records": [
                    {
                        "gold_id": "g-dropout",
                        "parameter_identity": "dropout",
                        "parameter_symbol": "VDO",
                        "value_type": "max",
                        "value": "1",
                        "unit": "V",
                        "test_conditions": "IOUT = 1 mA",
                        "source": {
                            "table_id": 1,
                            "page": 1,
                            "row_index": 0,
                            "row_text": "VDO",
                        },
                        "review": {
                            "status": "confirmed",
                            "reviewer": "human",
                            "notes": "",
                        },
                    },
                    {
                        "gold_id": "g-iq",
                        "parameter_identity": "ground_current",
                        "parameter_symbol": "IGND",
                        "value_type": "typ",
                        "value": "1",
                        "unit": "uA",
                        "test_conditions": "IOUT = 0 mA",
                        "source": {
                            "table_id": 1,
                            "page": 1,
                            "row_index": 1,
                            "row_text": "IGND",
                        },
                        "review": {
                            "status": "confirmed",
                            "reviewer": "human",
                            "notes": "",
                        },
                    },
                    {
                        "gold_id": "g-loaded",
                        "parameter_identity": "ground_current",
                        "parameter_symbol": "IGND",
                        "value_type": "typ",
                        "value": "2",
                        "unit": "uA",
                        "test_conditions": "ILOAD = 1A",
                        "source": {
                            "table_id": 1,
                            "page": 1,
                            "row_index": 2,
                            "row_text": "IGND loaded",
                        },
                        "review": {
                            "status": "confirmed",
                            "reviewer": "human",
                            "notes": "",
                        },
                    },
                    {
                        "gold_id": "g-standby",
                        "parameter_identity": "shutdown_current",
                        "parameter_symbol": "ISTB",
                        "value_type": "max",
                        "value": "3",
                        "unit": "uA",
                        "test_conditions": "VEN = 0 V",
                        "source": {
                            "table_id": 1,
                            "page": 1,
                            "row_index": 3,
                            "row_text": "Standby current",
                        },
                        "review": {
                            "status": "confirmed",
                            "reviewer": "human",
                            "notes": "",
                        },
                    },
                ],
            }
        ]
    }
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps(legacy), encoding="utf-8")

    dataset = adapt_legacy_gold(path)
    records = {record.gold_id: record for record in dataset.records}

    assert records["g-dropout"].parameter_identity == "dropout_voltage"
    assert records["g-iq"].parameter_identity == "quiescent_current"
    assert records["g-iq"].evaluation_group == "no_load"
    assert records["g-loaded"].evaluation_eligible is False
    assert records["g-standby"].evaluation_group == "standby"
    assert dataset.source["record_count"] == 4
    assert dataset.source["eligible_count"] == 3


def test_table9_adapter_does_not_map_dropout_ground_to_dropout_voltage(
    tmp_path,
):
    payload = {
        "source": {"pdf_sha256": "pdf-hash"},
        "expected_parameters": [
            {
                "logical_row_id": "t9.p18",
                "parameter_name": "Dropout voltage(4)",
                "value": "1",
                "value_type": "max",
                "unit": "V",
                "test_conditions": "IOUT = 1 mA",
                "page": 6,
                "table_id": 9,
                "source_row_indices": [18],
                "review_status": "confirmed",
            },
            {
                "logical_row_id": "t9.p8",
                "parameter_name": "Ground current",
                "value": "1",
                "value_type": "typ",
                "unit": "uA",
                "test_conditions": "IOUT = 0 mA",
                "page": 6,
                "table_id": 9,
                "source_row_indices": [8],
                "review_status": "confirmed",
            },
            {
                "logical_row_id": "t9.p13",
                "parameter_name": "Ground current in dropout(3)",
                "value": "1",
                "value_type": "typ",
                "unit": "uA",
                "test_conditions": "IOUT = 0 mA",
                "page": 6,
                "table_id": 9,
                "source_row_indices": [13],
                "review_status": "confirmed",
            },
        ],
    }
    path = tmp_path / "table9.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    dataset = adapt_tps7a02_table9(path)
    mapped = {
        record.provenance["legacy_logical_row_id"]: record
        for record in dataset.records
    }

    assert mapped["t9.p18"].parameter_identity == "dropout_voltage"
    assert mapped["t9.p8"].parameter_identity == "quiescent_current"
    assert mapped["t9.p13"].evaluation_eligible is False


@pytest.mark.requires_data
def test_e5_prediction_adapter_stages():
    run_dir = os.getenv("V2_E5_RUN_ROOT", "")
    if not run_dir or not Path(run_dir).is_dir():
        pytest.skip("V2_E5_RUN_ROOT is not set")
    candidate = load_e5_predictions(
        run_dir,
        stage="candidate",
        document_id="tps7a02",
    )
    validated = load_e5_predictions(
        run_dir,
        stage="validated",
        document_id="tps7a02",
    )
    committed = load_e5_predictions(
        run_dir,
        stage="committed",
        document_id="tps7a02",
    )

    assert candidate.source["kind"] == "prediction_run"
    assert len(candidate.predictions) == 24
    assert len(validated.predictions) == 24
    assert len(committed.predictions) == 24
    assert all(
        prediction.stage == "committed"
        for prediction in committed.predictions
    )


@pytest.mark.requires_data
def test_annotation_package_is_source_only(tmp_path):
    pdf = Path("data/samples/TPS7A02.pdf")
    cache = Path("data/cache/docling")
    if not pdf.is_file() or not cache.is_dir():
        pytest.skip("TPS7A02 source fixture is not available")
    result = write_annotation_package(
        pdf,
        tmp_path / "annotation",
        cache_dir=cache,
    )
    payload = json.loads(
        (tmp_path / "annotation" / "tps7a02_annotation_package.json")
        .read_text(encoding="utf-8")
    )
    rows = payload["rows"]

    assert result["row_count"] > 0
    assert rows
    assert all(row["review_status"] == "unreviewed" for row in rows)
    assert all(not row["gold_value"] for row in rows)
    assert all(row["primary_evidence_id"] for row in rows)
    assert all(row["page"] is not None for row in rows)
    assert all("candidate" not in key for row in rows for key in row)
    assert "gold_id" not in payload


def test_committed_ingestion_quality_is_not_measured():
    gold = [_gold_record()]
    predictions = [
        _prediction(prediction_id="pred-1", stage="committed")
    ]
    metrics = compute_metrics(
        gold,
        predictions,
        stage="committed",
        coverage=CoverageManager(_dataset(gold)),
    )

    assert metrics["ingestion_quality"]["committed_predictions"] == 1
    assert metrics["ingestion_quality"]["strict_correct"] == 1
    assert metrics["ingestion_quality"]["error_ingestion_rate"] == (
        "not_measured"
    )
    assert metrics["ingestion_quality"]["audited"] is False


def test_gold_schema_roundtrip():
    dataset = _dataset([_gold_record()])
    payload = dataset.model_dump(mode="json")
    restored = GoldDataset.model_validate(payload)

    assert restored.dataset_version == dataset.dataset_version
    assert restored.records[0].gold_id == "gold-1"
    assert restored.coverage[0].status == "complete"


def test_cli_adapt_and_coverage(tmp_path):
    from app.evaluation.cli import main

    legacy = {
        "samples": [
            {
                "sample_id": "sample",
                "vendor": "Test",
                "model": "LDO1",
                "pdf_sha256": "pdf-hash",
                "records": [
                    {
                        "gold_id": "g1",
                        "parameter_identity": "dropout",
                        "parameter_symbol": "VDO",
                        "value_type": "max",
                        "value": "1",
                        "unit": "V",
                        "test_conditions": "IOUT = 1 mA",
                        "source": {
                            "table_id": 1,
                            "page": 1,
                            "row_index": 0,
                            "row_text": "VDO",
                        },
                        "review": {
                            "status": "confirmed",
                            "reviewer": "human",
                            "notes": "",
                        },
                    }
                ],
            }
        ]
    }
    source = tmp_path / "legacy.json"
    source.write_text(json.dumps(legacy), encoding="utf-8")
    adapt_dir = tmp_path / "adapt"
    coverage_dir = tmp_path / "coverage"

    assert main([
        "adapt-gold",
        "--legacy-gold", str(source),
        "--out", str(adapt_dir),
    ]) == 0
    assert (adapt_dir / "gold_dataset.json").is_file()
    assert (adapt_dir / "coverage.md").is_file()

    assert main([
        "coverage",
        "--gold-dataset", str(adapt_dir / "gold_dataset.json"),
        "--out", str(coverage_dir),
    ]) == 0
    assert (coverage_dir / "coverage.json").is_file()
    payload = json.loads(
        (coverage_dir / "coverage.json").read_text(encoding="utf-8")
    )
    assert payload["status_counts"]["partial"] >= 1
    assert payload["status_counts"]["unannotated"] >= 1
