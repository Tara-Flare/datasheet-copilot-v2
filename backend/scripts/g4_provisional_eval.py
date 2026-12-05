"""Provisional offline evaluation of E5/E6 against the G4 Gold candidate.

The candidate is NOT confirmed or frozen. Results are explicitly provisional.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.evaluation.evaluator import load_gold_dataset  # noqa: E402
from app.evaluation.matcher import (  # noqa: E402
    field_views,
    identity_matches,
    maximum_matching,
    strict_compatible,
    unit_matches,
    value_matches,
    value_type_matches,
)
from app.evaluation.prediction_adapter import load_e5_predictions  # noqa: E402
from app.parsing.pdf_ingest import PdfIngestService  # noqa: E402

from g3_evaluate_e5 import _map_batch  # noqa: E402


def _rate(a: int, b: int):
    return round(a / b, 4) if b else None


def _f1(p, r):
    if p is None or r is None:
        return None
    return round(2 * p * r / (p + r), 4) if p + r else 0.0


def _content_compatible(g, p) -> bool:
    return (
        g.document_id == p.document_id
        and identity_matches(g, p)
        and value_type_matches(g, p)
        and value_matches(g, p)
        and unit_matches(g, p)
    )


def _metrics(gold, predictions, compatible) -> dict[str, Any]:
    match = maximum_matching(
        gold,
        predictions,
        compatible=compatible or strict_compatible,
    )
    tp = len(match.pairs)
    fp = len(match.unmatched_predictions)
    fn = len(match.unmatched_gold)
    precision = _rate(tp, tp + fp)
    recall = _rate(tp, tp + fn)
    gold_by_id = {record.gold_id: record for record in gold}
    pred_by_id = {
        prediction.prediction_id: prediction for prediction in predictions
    }
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "f1": _f1(precision, recall),
        "missing": [
            {
                "gold_id": gold_id,
                "parameter_identity": gold_by_id[gold_id].parameter_identity,
                "value": gold_by_id[gold_id].value.raw,
                "value_type": gold_by_id[gold_id].value_type,
                "unit": gold_by_id[gold_id].unit.raw,
                "conditions": [
                    clause.raw_text
                    for clause in gold_by_id[gold_id].conditions
                ],
                "evidence_id": (
                    gold_by_id[gold_id].evidence.primary.evidence_id
                    if gold_by_id[gold_id].evidence.primary else None
                ),
            }
            for gold_id in match.unmatched_gold
        ],
        "extra": [
            {
                "prediction_id": prediction_id,
                "parameter_identity": pred_by_id[
                    prediction_id
                ].parameter_identity,
                "value": pred_by_id[prediction_id].value.raw,
                "value_type": pred_by_id[prediction_id].value_type,
                "unit": pred_by_id[prediction_id].unit.raw,
            }
            for prediction_id in match.unmatched_predictions
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--cache-dir")
    parser.add_argument("--e5-run-dir", required=True)
    parser.add_argument("--e6-run-dir", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    output = Path(args.out)
    output.mkdir(parents=True, exist_ok=True)
    dataset = load_gold_dataset(args.candidate)
    gold = dataset.records
    ingest = PdfIngestService(cache_dir=args.cache_dir).ingest(args.pdf)
    document_id = dataset.documents[0].document_id
    reports: dict[str, Any] = {
        "schema": "g4-provisional-eval/v1",
        "provisional": True,
        "official": False,
        "gold_status": "pending_candidate",
        "candidate_dataset_version": dataset.dataset_version,
        "parent_freeze": dataset.source.get("parent_freeze"),
        "gold_records": len(gold),
        "runs": {},
    }

    for label, run_dir, map_legacy in (
        ("e5", args.e5_run_dir, True),
        ("e6", args.e6_run_dir, False),
    ):
        run_reports = {}
        for stage in ("candidate", "validated", "committed"):
            batch = load_e5_predictions(
                run_dir,
                stage=stage,
                document_id=document_id,
                source_label=f"{label}_historical_run",
            )
            mappings = []
            if map_legacy:
                batch, mappings = _map_batch(
                    batch,
                    ingest.evidence_store,
                )
            strict = _metrics(
                gold,
                batch.predictions,
                None,
            )
            content = _metrics(
                gold,
                batch.predictions,
                _content_compatible,
            )
            views = field_views(gold, batch.predictions)
            run_reports[stage] = {
                "prediction_count": len(batch.predictions),
                "mapped_predictions": mappings,
                "strict": strict,
                "content": content,
                "field_accuracy": {
                    field: {
                        "linked": item["linked"],
                        "correct": item["correct"],
                        "accuracy": item["accuracy"],
                        "ambiguous_keys": item["ambiguous_keys"],
                    }
                    for field, item in views.items()
                },
            }
        reports["runs"][label] = run_reports

    (output / "provisional_eval.json").write_text(
        json.dumps(reports, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    lines = [
        "# G4 Provisional Offline Evaluation",
        "",
        "- provisional: true",
        "- official: false",
        f"- candidate: `{dataset.dataset_version}`",
        f"- parent freeze: `{dataset.source.get('parent_freeze', {}).get('sha256')}`",
        "",
    ]
    for label, stages in reports["runs"].items():
        lines.extend([f"## {label.upper()}", ""])
        for stage, item in stages.items():
            lines.extend([
                f"### {stage}",
                "",
                f"- strict TP/FP/FN: {item['strict']['tp']} / "
                f"{item['strict']['fp']} / {item['strict']['fn']}",
                f"- strict P/R/F1: {item['strict']['precision']} / "
                f"{item['strict']['recall']} / {item['strict']['f1']}",
                f"- content TP/FP/FN: {item['content']['tp']} / "
                f"{item['content']['fp']} / {item['content']['fn']}",
                f"- content missing: {len(item['content']['missing'])}",
                f"- content extra: {len(item['content']['extra'])}",
                "",
            ])
    (output / "provisional_eval.md").write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "provisional": True,
        "runs": {
            label: {
                stage: {
                    "strict": item["strict"]["f1"],
                    "content": item["content"]["f1"],
                    "missing": len(item["content"]["missing"]),
                    "extra": len(item["content"]["extra"]),
                }
                for stage, item in stages.items()
            }
            for label, stages in reports["runs"].items()
        },
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
