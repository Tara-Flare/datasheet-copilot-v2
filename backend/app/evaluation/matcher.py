"""Maximum-cardinality matching and field diagnostics."""

from __future__ import annotations

from collections import defaultdict
from typing import Callable

from app.evaluation.normalization import (
    canonical_condition_set,
    conditions_equivalent,
    measurement_equivalent,
    normalize_text,
    unit_equivalent,
)
from app.evaluation.schemas import (
    EvidenceSpec,
    GoldRecord,
    MatchPair,
    MatchResult,
    PredictionRecord,
)


def _location_key(evidence: EvidenceSpec | None) -> tuple:
    if evidence is None:
        return ("missing",)
    if evidence.kind == "text":
        return (
            "text",
            evidence.page,
            evidence.source_hash or normalize_text(evidence.text),
        )
    return (
        evidence.kind,
        evidence.page,
        evidence.table_id,
        evidence.row_index,
        evidence.fragment_index,
    )


def evidence_matches(
    gold: EvidenceSpec | None,
    pred: EvidenceSpec | None,
) -> bool:
    """Strict evidence match.

    A shared evidence ID still requires the same table/row/fragment and, when
    both sides carry a source hash, the same content hash. Different IDs are
    accepted only when the full location and content hash agree. A missing hash
    is never treated as a wildcard for a table row.
    """

    if gold is None or pred is None:
        return False
    same_id = bool(
        gold.evidence_id
        and pred.evidence_id
        and gold.evidence_id == pred.evidence_id
    )
    if same_id:
        if (
            gold.table_id is not None
            and pred.table_id is not None
            and gold.table_id != pred.table_id
        ):
            return False
        if (
            gold.row_index is not None
            and pred.row_index is not None
            and gold.row_index != pred.row_index
        ):
            return False
        if gold.fragment_index != pred.fragment_index:
            return False
        if gold.source_hash and pred.source_hash:
            return gold.source_hash == pred.source_hash
        if gold.table_id is not None or pred.table_id is not None:
            return False
        return True
    if gold.kind != pred.kind:
        return False
    if gold.kind == "text":
        if gold.source_hash and pred.source_hash:
            return gold.source_hash == pred.source_hash
        return bool(
            normalize_text(gold.text)
            and normalize_text(gold.text) == normalize_text(pred.text)
        )
    if (
        gold.table_id is not None
        and pred.table_id is not None
        and gold.table_id == pred.table_id
        and gold.row_index is not None
        and pred.row_index is not None
        and gold.row_index == pred.row_index
        and gold.fragment_index == pred.fragment_index
    ):
        if gold.source_hash and pred.source_hash:
            return gold.source_hash == pred.source_hash
        return False
    return False


def identity_matches(gold: GoldRecord, pred: PredictionRecord) -> bool:
    return normalize_text(gold.parameter_identity) == normalize_text(
        pred.parameter_identity
    )


def value_type_matches(gold: GoldRecord, pred: PredictionRecord) -> bool:
    return normalize_text(gold.value_type) == normalize_text(pred.value_type)


def value_matches(gold: GoldRecord, pred: PredictionRecord) -> bool:
    return measurement_equivalent(
        gold.value,
        gold.unit.raw or gold.unit.canonical,
        pred.value,
        pred.unit.raw or pred.unit.canonical,
    )


def unit_matches(gold: GoldRecord, pred: PredictionRecord) -> bool:
    return unit_equivalent(
        gold.unit.raw or gold.unit.canonical,
        pred.unit.raw or pred.unit.canonical,
    )


def condition_matches(gold: GoldRecord, pred: PredictionRecord) -> bool:
    """Compare stored condition clauses without expanding references.

    Table-header common conditions are compared as recorded. The Evaluator
    does not expand a reference such as "over operating junction temperature
    range" into another parameter row's numeric value.
    """

    return conditions_equivalent(
        gold.conditions,
        pred.conditions,
    )


def group_matches(gold: GoldRecord, pred: PredictionRecord) -> bool:
    if gold.evaluation_group and pred.evaluation_group:
        return (
            normalize_text(gold.evaluation_group)
            == normalize_text(pred.evaluation_group)
        )
    return True


def strict_compatible(gold: GoldRecord, pred: PredictionRecord) -> bool:
    return (
        gold.document_id == pred.document_id
        and identity_matches(gold, pred)
        and group_matches(gold, pred)
        and value_type_matches(gold, pred)
        and value_matches(gold, pred)
        and condition_matches(gold, pred)
        and evidence_matches(
            gold.evidence.primary,
            pred.evidence.primary,
        )
    )


def maximum_matching(
    gold: list[GoldRecord],
    predictions: list[PredictionRecord],
    compatible: Callable[[GoldRecord, PredictionRecord], bool] = strict_compatible,
) -> MatchResult:
    """Kuhn augmenting-path maximum-cardinality bipartite matching."""

    adjacency: dict[int, list[int]] = {}
    for g_index, g in enumerate(gold):
        adjacency[g_index] = [
            p_index
            for p_index, p in enumerate(predictions)
            if compatible(g, p)
        ]

    match_pred: dict[int, int] = {}

    def augment(g_index: int, seen: set[int]) -> bool:
        for p_index in adjacency[g_index]:
            if p_index in seen:
                continue
            seen.add(p_index)
            current = match_pred.get(p_index)
            if current is None or augment(current, seen):
                match_pred[p_index] = g_index
                return True
        return False

    for g_index in sorted(
        range(len(gold)),
        key=lambda index: str(gold[index].gold_id),
    ):
        augment(g_index, set())

    pairs: list[MatchPair] = []
    matched_gold: set[int] = set()
    for p_index, g_index in sorted(match_pred.items()):
        matched_gold.add(g_index)
        pairs.append(
            MatchPair(
                gold_id=gold[g_index].gold_id,
                prediction_id=predictions[p_index].prediction_id,
                fields={
                    "identity": identity_matches(
                        gold[g_index], predictions[p_index]
                    ),
                    "value_type": value_type_matches(
                        gold[g_index], predictions[p_index]
                    ),
                    "value": value_matches(
                        gold[g_index], predictions[p_index]
                    ),
                    "unit": unit_matches(
                        gold[g_index], predictions[p_index]
                    ),
                    "conditions": condition_matches(
                        gold[g_index], predictions[p_index]
                    ),
                    "evidence": evidence_matches(
                        gold[g_index].evidence.primary,
                        predictions[p_index].evidence.primary,
                    ),
                },
            )
        )

    unmatched_gold = [
        gold[index].gold_id
        for index in range(len(gold))
        if index not in matched_gold
    ]
    unmatched_predictions = [
        predictions[index].prediction_id
        for index in range(len(predictions))
        if index not in match_pred
    ]

    matched_gold_ids = {gold[i].gold_id for i in matched_gold}
    duplicates = []
    for p_index in range(len(predictions)):
        if p_index in match_pred:
            continue
        if any(
            compatible(gold[g_index], predictions[p_index])
            and gold[g_index].gold_id in matched_gold_ids
            for g_index in range(len(gold))
        ):
            duplicates.append(predictions[p_index].prediction_id)

    ambiguous: list[str] = []
    for g_index, p_indices in adjacency.items():
        if len(p_indices) > 1:
            ambiguous.append(gold[g_index].gold_id)
    pred_adjacency: dict[int, int] = defaultdict(int)
    for p_indices in adjacency.values():
        for p_index in p_indices:
            pred_adjacency[p_index] += 1
    for p_index, count in pred_adjacency.items():
        if count > 1:
            ambiguous.append(predictions[p_index].prediction_id)

    return MatchResult(
        pairs=pairs,
        unmatched_gold=unmatched_gold,
        unmatched_predictions=unmatched_predictions,
        duplicates=duplicates,
        ambiguous=list(dict.fromkeys(ambiguous)),
    )


def _base_key(gold: GoldRecord) -> tuple:
    return (
        gold.document_id,
        normalize_text(gold.parameter_identity),
        normalize_text(gold.value_type),
        _location_key(gold.evidence.primary),
    )


def _pred_base_key(pred: PredictionRecord) -> tuple:
    return (
        pred.document_id,
        normalize_text(pred.parameter_identity),
        normalize_text(pred.value_type),
        _location_key(pred.evidence.primary),
    )


def _link_signature(record, field: str) -> tuple:
    """Stable secondary key that excludes the field being diagnosed.

    Field accuracy must not depend on the order in which Candidate,
    Validated or Committed records happen to be emitted.
    """

    parts: list[object] = []
    if field != "value_type":
        parts.append(normalize_text(record.value_type))
    if field != "value":
        parts.append(normalize_text(record.value.numeric or record.value.raw))
    if field != "unit":
        parts.append(
            normalize_text(record.unit.canonical or record.unit.raw)
        )
    if field != "conditions":
        parts.append(canonical_condition_set(record.conditions))
    if field != "evidence":
        parts.append(_location_key(record.evidence.primary))
    return tuple(parts)


def field_views(
    gold: list[GoldRecord],
    predictions: list[PredictionRecord],
) -> dict[str, dict]:
    """Independent matching views for field diagnostics.

    The view keys exclude the field being diagnosed. Ambiguous key groups are
    reported, not silently removed.
    """

    views: dict[str, dict] = {}
    definitions = {
        "identity": (
            lambda g: (
                g.document_id,
                normalize_text(g.value_type),
                _location_key(g.evidence.primary),
            ),
            lambda p: (
                p.document_id,
                normalize_text(p.value_type),
                _location_key(p.evidence.primary),
            ),
            identity_matches,
        ),
        "value_type": (
            lambda g: (
                g.document_id,
                normalize_text(g.parameter_identity),
                _location_key(g.evidence.primary),
            ),
            lambda p: (
                p.document_id,
                normalize_text(p.parameter_identity),
                _location_key(p.evidence.primary),
            ),
            value_type_matches,
        ),
        "value": (
            _base_key,
            _pred_base_key,
            value_matches,
        ),
        "unit": (
            _base_key,
            _pred_base_key,
            unit_matches,
        ),
        "conditions": (
            _base_key,
            _pred_base_key,
            condition_matches,
        ),
        "evidence": (
            lambda g: (
                g.document_id,
                normalize_text(g.parameter_identity),
                normalize_text(g.value_type),
            ),
            lambda p: (
                p.document_id,
                normalize_text(p.parameter_identity),
                normalize_text(p.value_type),
            ),
            lambda g, p: evidence_matches(
                g.evidence.primary,
                p.evidence.primary,
            ),
        ),
    }

    for field, (g_key, p_key, comparator) in definitions.items():
        gold_groups: dict[tuple, list[int]] = defaultdict(list)
        pred_groups: dict[tuple, list[int]] = defaultdict(list)
        for index, g in enumerate(gold):
            gold_groups[g_key(g)].append(index)
        for index, p in enumerate(predictions):
            pred_groups[p_key(p)].append(index)
        linked = 0
        correct = 0
        ambiguous_keys = 0
        for key, g_indices in gold_groups.items():
            p_indices = pred_groups.get(key, [])
            if len(g_indices) > 1 or len(p_indices) > 1:
                ambiguous_keys += 1
            g_indices = sorted(
                g_indices,
                key=lambda index: _link_signature(gold[index], field),
            )
            p_indices = sorted(
                p_indices,
                key=lambda index: _link_signature(
                    predictions[index],
                    field,
                ),
            )
            for g_index, p_index in zip(g_indices, p_indices):
                linked += 1
                if comparator(gold[g_index], predictions[p_index]):
                    correct += 1
        views[field] = {
            "linked": linked,
            "correct": correct,
            "accuracy": (correct / linked) if linked else None,
            "ambiguous_keys": ambiguous_keys,
        }
    return views
