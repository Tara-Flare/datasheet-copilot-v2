"""Evaluator orchestration and leakage guards."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.evaluation.coverage import CoverageManager
from app.evaluation.metrics import compute_metrics
from app.evaluation.schemas import (
    EvalStage,
    EvaluationScope,
    GoldDataset,
    PredictionBatch,
)


class EvaluationLeakageError(ValueError):
    pass


def assert_no_leakage(batch: PredictionBatch) -> None:
    kind = str((batch.source or {}).get("kind") or "")
    if kind in {"gold", "gold_dataset", "reference_answer"}:
        raise EvaluationLeakageError(
            f"prediction batch source is not independent: {kind}"
        )
    for prediction in batch.predictions:
        provenance = prediction.provenance or {}
        if provenance.get("gold_id") or provenance.get("gold_record"):
            raise EvaluationLeakageError(
                "prediction carries a Gold identity"
            )


def gold_summary(dataset: GoldDataset) -> dict[str, Any]:
    return {
        "dataset_version": dataset.dataset_version,
        "adapter_version": dataset.adapter_version,
        "documents": len(dataset.documents),
        "records": len(dataset.records),
        "eligible_records": sum(
            1 for record in dataset.records
            if record.evaluation_eligible
        ),
        "confirmed_records": sum(
            1 for record in dataset.records
            if record.review.status == "confirmed"
        ),
        "record_counts_by_parameter": {
            parameter: sum(
                1
                for record in dataset.records
                if record.evaluation_eligible
                and record.parameter_identity == parameter
            )
            for parameter in sorted({
                record.parameter_identity
                for record in dataset.records
                if record.evaluation_eligible
            })
        },
        "splits": dataset.splits,
        "source": dataset.source,
        "freeze": dataset.freeze,
    }


def evaluate_batch(
    dataset: GoldDataset,
    batch: PredictionBatch,
    *,
    stage: EvalStage | None = None,
    scope: EvaluationScope | None = None,
) -> dict[str, Any]:
    assert_no_leakage(batch)
    effective_stage = stage or batch.stage
    coverage = CoverageManager(dataset)
    metrics = compute_metrics(
        dataset.records,
        batch.predictions,
        stage=effective_stage,
        coverage=coverage,
        scope=scope,
    )
    return {
        "dataset": gold_summary(dataset),
        "prediction_source": batch.source,
        "stage": effective_stage,
        "coverage": coverage.report(),
        "metrics": metrics,
        "limitations": [
            "Formal metrics are null unless coverage is complete.",
            "Validator status is not used as Gold truth.",
            "Committed-stage error ingestion rate is not_measured without audit.",
        ],
    }


def evaluate_all_stages(
    dataset: GoldDataset,
    batches: list[PredictionBatch],
    *,
    scope: EvaluationScope | None = None,
) -> dict[str, Any]:
    reports = []
    for batch in batches:
        reports.append(
            evaluate_batch(
                dataset,
                batch,
                stage=batch.stage,
                scope=scope,
            )
        )
    return {
        "dataset": gold_summary(dataset),
        "reports": reports,
    }


def load_gold_dataset(path: str | Path) -> GoldDataset:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return GoldDataset.model_validate(payload)
