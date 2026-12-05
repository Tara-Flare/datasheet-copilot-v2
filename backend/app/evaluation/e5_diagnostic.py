"""Diagnostic coverage check of historical E5 predictions.

The Gold-like records are built from unreviewed review suggestions. This is a
diagnostic only and must never be interpreted as official Gold metrics.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from app.evaluation.matcher import (
    condition_matches,
    evidence_matches,
    identity_matches,
    maximum_matching,
    unit_matches,
    value_matches,
    value_type_matches,
)
from app.evaluation.normalization import (
    canonical_unit,
    to_condition_clauses,
    unit_dimension,
    value_spec,
)
from app.evaluation.prediction_adapter import load_e5_predictions
from app.evaluation.schemas import (
    EvidenceBundle,
    EvidenceSpec,
    GoldRecord,
    ReviewSpec,
    UnitSpec,
)


def _gold_from_draft(row: dict[str, Any]) -> GoldRecord:
    return GoldRecord(
        gold_id=f"suggestion:{row['draft_id']}",
        document_id=str(row["document_id"]),
        parameter_identity=str(row["parameter_identity"]),
        identity_version="review-suggestion-diagnostic/v1",
        evaluation_eligible=True,
        part_number=row.get("part_number"),
        value_type=str(row["suggested_value_type"]),
        value=value_spec(str(row["suggested_value"])),
        unit=UnitSpec(
            raw=str(row["suggested_unit"]),
            canonical=canonical_unit(str(row["suggested_unit"])),
            dimension=unit_dimension(str(row["suggested_unit"])),
        ),
        conditions=to_condition_clauses(
            str(row.get("suggested_conditions") or ""),
            source_evidence_id=row.get("primary_evidence_id"),
            required=True,
        ),
        evidence=EvidenceBundle(
            primary=EvidenceSpec(
                kind="table_row",
                evidence_id=row.get("primary_evidence_id"),
                page=row.get("page"),
                table_id=row.get("table_id"),
                row_index=row.get("row_index"),
                fragment_index=row.get("fragment_index"),
                text=str(row.get("raw_row_text") or ""),
                source_hash=row.get("primary_source_hash"),
            )
        ),
        review=ReviewSpec(
            status="pending",
            notes="review suggestion diagnostic; not confirmed Gold",
        ),
        coverage_status="partial",
        split="development",
        source_scope=f"table:{row.get('table_id')}",
        provenance={
            "diagnostic_only": True,
            "not_confirmed": True,
            "draft_id": row.get("draft_id"),
            "decision": row.get("decision"),
        },
    )


def _metrics_for(
    gold: list[GoldRecord],
    predictions,
    compatible,
) -> dict[str, Any]:
    result = maximum_matching(gold, predictions, compatible=compatible)
    tp = len(result.pairs)
    fp = len(result.unmatched_predictions)
    fn = len(result.unmatched_gold)
    precision = (tp / (tp + fp)) if (tp + fp) else None
    recall = (tp / (tp + fn)) if (tp + fn) else None
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision is not None and recall is not None
        and (precision + recall)
        else None
    )
    gold_by_id = {record.gold_id: record for record in gold}
    pred_by_id = {
        prediction.prediction_id: prediction for prediction in predictions
    }
    return {
        "gold_count": len(gold),
        "prediction_count": len(predictions),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(precision, 4) if precision is not None else None,
        "recall": round(recall, 4) if recall is not None else None,
        "f1": round(f1, 4) if f1 is not None else None,
        "missing": [
            {
                "gold_id": gold_by_id[gold_id].gold_id,
                "parameter_identity": gold_by_id[gold_id].parameter_identity,
                "value": gold_by_id[gold_id].value.raw,
                "value_type": gold_by_id[gold_id].value_type,
                "unit": gold_by_id[gold_id].unit.raw,
                "conditions": [
                    clause.raw_text
                    for clause in gold_by_id[gold_id].conditions
                ],
                "table_id": gold_by_id[gold_id].evidence.primary.table_id
                if gold_by_id[gold_id].evidence.primary else None,
                "row_index": gold_by_id[gold_id].evidence.primary.row_index
                if gold_by_id[gold_id].evidence.primary else None,
            }
            for gold_id in result.unmatched_gold
        ],
        "extra": [
            {
                "prediction_id": pred_by_id[prediction_id].prediction_id,
                "parameter_identity": pred_by_id[
                    prediction_id
                ].parameter_identity,
                "value": pred_by_id[prediction_id].value.raw,
                "value_type": pred_by_id[prediction_id].value_type,
                "unit": pred_by_id[prediction_id].unit.raw,
            }
            for prediction_id in result.unmatched_predictions
        ],
        "by_parameter": {
            parameter: {
                "gold": sum(
                    1 for record in gold
                    if record.parameter_identity == parameter
                ),
                "missing": sum(
                    1 for item in result.unmatched_gold
                    if gold_by_id[item].parameter_identity == parameter
                ),
            }
            for parameter in sorted({
                record.parameter_identity for record in gold
            })
        },
    }


def build_e5_missed_report(
    package_json: str | Path,
    run_dir: str | Path,
    output_dir: str | Path,
) -> dict[str, Any]:
    package = json.loads(Path(package_json).read_text(encoding="utf-8"))
    draft_rows = [
        row for row in package.get("draft_rows", [])
        if row.get("suggested_review_status") == "pending"
        and row.get("scope_class") == "specification"
    ]
    gold = [_gold_from_draft(row) for row in draft_rows]
    predictions = load_e5_predictions(
        run_dir,
        stage="validated",
        document_id=package.get("document_id") or "tps7a02",
    )

    def content_compatible(g, p) -> bool:
        return (
            g.document_id == p.document_id
            and identity_matches(g, p)
            and value_type_matches(g, p)
            and value_matches(g, p)
            and unit_matches(g, p)
        )

    def condition_compatible(g, p) -> bool:
        return content_compatible(g, p) and condition_matches(g, p)

    def strict_compatible(g, p) -> bool:
        return condition_compatible(g, p) and evidence_matches(
            g.evidence.primary,
            p.evidence.primary,
        )

    reports = {
        "content": _metrics_for(gold, predictions.predictions, content_compatible),
        "content_and_conditions": _metrics_for(
            gold,
            predictions.predictions,
            condition_compatible,
        ),
        "strict_with_evidence": _metrics_for(
            gold,
            predictions.predictions,
            strict_compatible,
        ),
    }
    parameter_counts = Counter(
        record.parameter_identity for record in gold
    )
    report = {
        "schema": "ldo-e5-missed-diagnostic/v1",
        "diagnostic_only": True,
        "official": False,
        "not_frozen": True,
        "gold_status": "unreviewed_review_suggestions",
        "document_id": package.get("document_id"),
        "gold_record_count": len(gold),
        "gold_parameter_counts": dict(parameter_counts),
        "prediction_count": len(predictions.predictions),
        "prediction_source": predictions.source,
        "reports": reports,
        "notes": [
            "Gold-like records are unreviewed suggestions, not confirmed Gold.",
            "Formal P/R/F1 remains null; these are diagnostic coverage numbers.",
            "strict_with_evidence will miss repaired logical rows because E5 "
            "used original physical evidence IDs/hashes.",
            "content reports whether a value/type/unit was extracted at all.",
        ],
    }
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    (output / "e5_missed_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    lines = [
        "# E5 Historical Prediction Missed-Extraction Diagnostic",
        "",
        "- diagnostic_only: true",
        "- official: false",
        "- Gold status: unreviewed review suggestions",
        f"- Gold records: {len(gold)}",
        f"- E5 validated predictions: {len(predictions.predictions)}",
        "",
    ]
    for name, item in reports.items():
        lines.extend([
            f"## {name}",
            "",
            f"- TP: {item['tp']}",
            f"- FP: {item['fp']}",
            f"- FN: {item['fn']}",
            f"- Precision: {item['precision']}",
            f"- Recall: {item['recall']}",
            f"- F1: {item['f1']}",
            "",
            "### Missing",
            "",
        ])
        if not item["missing"]:
            lines.append("- none")
        for missing in item["missing"]:
            lines.append(
                f"- `{missing['parameter_identity']}` "
                f"{missing['value']} {missing['unit']} "
                f"({missing['value_type']}, table {missing['table_id']}, "
                f"row {missing['row_index']})"
            )
        lines.append("")
    (output / "e5_missed_report.md").write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )
    return {
        "diagnostic_only": True,
        "gold_record_count": len(gold),
        "prediction_count": len(predictions.predictions),
        "reports": {
            name: {
                key: item[key]
                for key in ("tp", "fp", "fn", "precision", "recall", "f1")
            }
            for name, item in reports.items()
        },
        "files": {
            "json": str(output / "e5_missed_report.json"),
            "markdown": str(output / "e5_missed_report.md"),
        },
    }
