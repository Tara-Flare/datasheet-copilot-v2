"""Independent stage metrics for LDO evaluation."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from app.evaluation.coverage import CoverageManager, EVALUABLE_STATUSES
from app.evaluation.matcher import field_views, maximum_matching
from app.evaluation.normalization import normalize_text
from app.evaluation.schemas import (
    EvalStage,
    EvaluationScope,
    GoldRecord,
    PredictionRecord,
)


SCOPE_WILDCARDS = {"document", "legacy_gold_scope", "all"}
EXPLICIT_SCOPE_SENTINELS = {"", "document", "all", None}


def _rate(numerator: int, denominator: int) -> float | None:
    if denominator == 0:
        return None
    return round(numerator / denominator, 4)


def _f1(precision: float | None, recall: float | None) -> float | None:
    if precision is None or recall is None:
        return None
    if precision + recall == 0:
        return 0.0
    return round(
        2 * precision * recall / (precision + recall),
        4,
    )


def _scope_gold(
    gold: list[GoldRecord],
    scope: EvaluationScope | None,
) -> list[GoldRecord]:
    records = [
        record
        for record in gold
        if record.review.status == "confirmed"
        and record.evaluation_eligible
    ]
    if scope is not None:
        if scope.document_ids:
            records = [
                record
                for record in records
                if record.document_id in scope.document_ids
            ]
        if scope.parameter_identities:
            records = [
                record
                for record in records
                if record.parameter_identity
                in scope.parameter_identities
            ]
        if scope.source_scope not in EXPLICIT_SCOPE_SENTINELS:
            records = [
                record
                for record in records
                if record.source_scope == scope.source_scope
            ]
    return records


def prediction_source_scope(record: PredictionRecord) -> str:
    """Derive the comparable source scope from prediction evidence."""

    if record.source_scope:
        return record.source_scope
    primary = record.evidence.primary
    if primary is not None and primary.table_id is not None:
        return f"table:{primary.table_id}"
    return "document"


def _scope_predictions(
    gold: list[GoldRecord],
    predictions: list[PredictionRecord],
    stage: EvalStage,
    scope: EvaluationScope | None,
    coverage: CoverageManager | None = None,
) -> tuple[list[PredictionRecord], list[dict[str, Any]]]:
    """Keep only predictions comparable with the annotated Gold scope.

    A prediction is comparable when its ``document × parameter`` exists in the
    Gold slice and its derived source scope matches a Gold record. Predictions
    outside an annotated scope are reported separately and are **not** counted
    as false positives.
    """

    records = [
        record
        for record in predictions
        if record.stage == stage
    ]
    if scope is not None:
        if scope.document_ids:
            records = [
                record
                for record in records
                if record.document_id in scope.document_ids
            ]
        if scope.parameter_identities:
            records = [
                record
                for record in records
                if record.parameter_identity
                in scope.parameter_identities
            ]

    gold_keys = {
        (
            record.document_id,
            normalize_text(record.parameter_identity),
        )
        for record in gold
    }
    allowed_scopes: dict[tuple[str, str], set[str]] = defaultdict(set)
    wildcard_keys: set[tuple[str, str]] = set()
    for record in gold:
        key = (
            record.document_id,
            normalize_text(record.parameter_identity),
        )
        record_scope = record.source_scope or "document"
        if record_scope in SCOPE_WILDCARDS:
            wildcard_keys.add(key)
        else:
            allowed_scopes[key].add(record_scope)

    explicit_scope = (
        scope.source_scope
        if scope is not None
        and scope.source_scope not in EXPLICIT_SCOPE_SENTINELS
        else None
    )
    confirmed_absent_scopes = {
        (
            entry.document_id,
            normalize_text(entry.parameter_identity),
            entry.source_scope,
        )
        for entry in (coverage.dataset.coverage if coverage else [])
        if entry.status == "confirmed_absent"
    }

    def is_confirmed_absent(record, record_scope: str) -> bool:
        return (
            record.document_id,
            normalize_text(record.parameter_identity),
            record_scope,
        ) in confirmed_absent_scopes

    included: list[PredictionRecord] = []
    excluded: list[dict[str, Any]] = []
    for record in records:
        key = (
            record.document_id,
            normalize_text(record.parameter_identity),
        )
        record_scope = prediction_source_scope(record)
        if is_confirmed_absent(record, record_scope):
            # A confirmed-absent scope is an annotated evaluable scope.
            # Predictions there are real false positives, even though there
            # is no positive Gold record for the parameter.
            included.append(record)
            continue
        if key not in gold_keys:
            excluded.append({
                "prediction_id": record.prediction_id,
                "reason": "DOCUMENT_OR_PARAMETER_NOT_IN_GOLD_SCOPE",
                "prediction_scope": record_scope,
                "document_id": record.document_id,
                "parameter_identity": record.parameter_identity,
            })
            continue
        if explicit_scope is not None:
            if record_scope == explicit_scope:
                included.append(record)
            else:
                excluded.append({
                    "prediction_id": record.prediction_id,
                    "reason": "SOURCE_SCOPE_NOT_IN_GOLD_SCOPE",
                    "prediction_scope": record_scope,
                    "allowed_scopes": [explicit_scope],
                    "document_id": record.document_id,
                    "parameter_identity": record.parameter_identity,
                })
            continue
        if key in wildcard_keys or record_scope in allowed_scopes.get(
            key, set()
        ):
            included.append(record)
            continue
        excluded.append({
            "prediction_id": record.prediction_id,
            "reason": "SOURCE_SCOPE_NOT_IN_GOLD_SCOPE",
            "prediction_scope": record_scope,
            "allowed_scopes": sorted(allowed_scopes.get(key, set())),
            "document_id": record.document_id,
            "parameter_identity": record.parameter_identity,
        })
    return included, excluded


def _coverage_for_records(
    records: list[GoldRecord],
    manager: CoverageManager | None,
) -> tuple[bool, list[dict[str, Any]]]:
    if manager is None:
        return False, [{
            "reason": "COVERAGE_NOT_DECLARED",
            "status": "unannotated",
        }]
    details = []
    complete = True
    for record in records:
        entry = manager.entry(
            record.document_id,
            record.parameter_identity,
            record.source_scope,
        )
        details.append(entry.model_dump(mode="json"))
        if entry.status not in EVALUABLE_STATUSES:
            complete = False
    # de-duplicate entries
    unique = {
        (
            item["document_id"],
            item["parameter_identity"],
            item["source_scope"],
        ): item
        for item in details
    }
    return complete, list(unique.values())


def _by_parameter(
    gold: list[GoldRecord],
    predictions: list[PredictionRecord],
) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    parameters = sorted({
        record.parameter_identity for record in gold
    } | {
        record.parameter_identity for record in predictions
    })
    for parameter in parameters:
        p_gold = [
            record for record in gold
            if record.parameter_identity == parameter
        ]
        p_pred = [
            record for record in predictions
            if record.parameter_identity == parameter
        ]
        match = maximum_matching(p_gold, p_pred)
        tp = len(match.pairs)
        fp = len(match.unmatched_predictions)
        fn = len(match.unmatched_gold)
        result[parameter] = {
            "gold": len(p_gold),
            "predictions": len(p_pred),
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "duplicates": len(match.duplicates),
            "precision_diagnostic": _rate(tp, tp + fp),
            "recall_diagnostic": _rate(tp, tp + fn),
        }
    return result


def compute_metrics(
    gold: list[GoldRecord],
    predictions: list[PredictionRecord],
    *,
    stage: EvalStage,
    coverage: CoverageManager | None = None,
    scope: EvaluationScope | None = None,
) -> dict[str, Any]:
    scoped_gold = _scope_gold(gold, scope)
    scoped_predictions, out_of_scope_predictions = _scope_predictions(
        scoped_gold,
        predictions,
        stage,
        scope,
        coverage,
    )
    formal_evaluable, coverage_details = _coverage_for_records(
        scoped_gold,
        coverage,
    )
    match = maximum_matching(scoped_gold, scoped_predictions)
    tp = len(match.pairs)
    fp = len(match.unmatched_predictions)
    fn = len(match.unmatched_gold)
    precision = _rate(tp, tp + fp)
    recall = _rate(tp, tp + fn)
    f1 = _f1(precision, recall)
    views = field_views(scoped_gold, scoped_predictions)

    official = {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": precision if formal_evaluable else None,
        "recall": recall if formal_evaluable else None,
        "f1": f1 if formal_evaluable else None,
        "formal_evaluable": formal_evaluable,
    }
    diagnostic = {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "note": (
            "diagnostic only; coverage is not complete"
            if not formal_evaluable
            else "formal coverage complete"
        ),
    }

    field_accuracy = {
        field: {
            "linked": item["linked"],
            "correct": item["correct"],
            "accuracy": item["accuracy"],
            "ambiguous_keys": item["ambiguous_keys"],
        }
        for field, item in views.items()
    }
    errors = {
        "missing": list(match.unmatched_gold),
        "extra": [
            prediction_id
            for prediction_id in match.unmatched_predictions
            if prediction_id not in set(match.duplicates)
        ],
        "duplicate": list(match.duplicates),
        "ambiguous": list(match.ambiguous),
        "field_incorrect": {
            field: max(0, item["linked"] - item["correct"])
            for field, item in views.items()
        },
    }
    ingestion_quality = {
        "committed_predictions": (
            len(scoped_predictions) if stage == "committed" else None
        ),
        "strict_correct": tp if stage == "committed" else None,
        "error_ingestion_rate": "not_measured",
        "audited": False,
        "missing_conditions": sum(
            1 for prediction in scoped_predictions
            if not prediction.conditions
        ),
        "missing_evidence": sum(
            1 for prediction in scoped_predictions
            if prediction.evidence.primary is None
        ),
    }

    return {
        "stage": stage,
        "gold_count": len(scoped_gold),
        "prediction_count": len(scoped_predictions),
        "excluded_prediction_count": len(out_of_scope_predictions),
        "out_of_scope_predictions": out_of_scope_predictions,
        "official": official,
        "diagnostic": diagnostic,
        "matched_pairs": [
            pair.model_dump(mode="json") for pair in match.pairs
        ],
        "field_accuracy": field_accuracy,
        "errors": errors,
        "ingestion_quality": ingestion_quality,
        "by_parameter": _by_parameter(
            scoped_gold,
            scoped_predictions,
        ),
        "coverage": coverage_details,
        "not_evaluable": not formal_evaluable,
        "not_evaluable_reason": (
            None
            if formal_evaluable
            else (
                "COVERAGE_NOT_DECLARED"
                if coverage is None
                else "COVERAGE_INCOMPLETE"
            )
        ),
    }
