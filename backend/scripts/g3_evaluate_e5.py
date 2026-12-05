"""Evaluate historical E5 against the frozen G3 TPS7A02 Gold.

E5 cited physical merged rows. When the formal store has logical fragments for
that row, map the prediction to the fragment whose MIN/TYP/MAX value matches.
This mapping is reported explicitly; no prediction content is changed.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.evaluation.evaluator import (  # noqa: E402
    evaluate_batch,
    load_gold_dataset,
)
from app.evaluation.prediction_adapter import (  # noqa: E402
    load_e5_predictions,
)
from app.evaluation.report import write_evaluation_artifacts  # noqa: E402
from app.evaluation.schemas import (  # noqa: E402
    EvaluationScope,
    EvidenceBundle,
    EvidenceSpec,
)
from app.parsing.pdf_ingest import PdfIngestService  # noqa: E402


def _fragment_for_value(store, prediction):
    primary = prediction.evidence.primary
    if primary is None or primary.table_id is None or primary.row_index is None:
        return None
    table = store.document_index.get_table(primary.table_id)
    if table is None:
        return None
    fragments = table.fragments_for_row(primary.row_index)
    if not fragments:
        return None
    value = str(prediction.value.numeric or prediction.value.raw or "").strip()
    value_type = str(prediction.value_type or "").lower()
    for fragment in fragments:
        evidence = store.get(
            f"ev-t{primary.table_id}-r{primary.row_index}"
            f"-f{fragment.fragment_index}"
        )
        fields = {
            str(key).upper(): str(raw or "").strip()
            for key, raw in (evidence.raw_fields or {}).items()
        }
        candidates = {
            "min": fields.get("MIN") or fields.get("MINIMUM"),
            "typ": (
                fields.get("TYP")
                or fields.get("TYPICAL")
                or fields.get("NOM")
                or fields.get("NOMINAL")
            ),
            "max": fields.get("MAX") or fields.get("MAXIMUM"),
        }
        if candidates.get(value_type) == value:
            return evidence
    return None


def _map_batch(batch, store) -> tuple[Any, list[dict[str, Any]]]:
    mapped = []
    predictions = []
    for prediction in batch.predictions:
        primary = prediction.evidence.primary
        fragment = _fragment_for_value(store, prediction)
        if fragment is None:
            predictions.append(prediction)
            continue
        mapped.append({
            "prediction_id": prediction.prediction_id,
            "from_evidence_id": primary.evidence_id,
            "to_evidence_id": fragment.evidence_id,
            "value": prediction.value.raw,
            "value_type": prediction.value_type,
        })
        spec = EvidenceSpec(
            kind="table_row",
            evidence_id=fragment.evidence_id,
            page=fragment.page,
            section_id=fragment.section_id,
            table_id=fragment.table_id,
            row_index=fragment.row_index,
            fragment_index=fragment.fragment_index,
            cell_ids=list(fragment.cell_ids),
            text=fragment.text,
            source_hash=fragment.source_hash,
        )
        predictions.append(prediction.model_copy(update={
            "evidence": EvidenceBundle(
                primary=spec,
                auxiliary=[],
                section_id=fragment.section_id,
            )
        }))
    return batch.model_copy(update={"predictions": predictions}), mapped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--gold", required=True)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--cache-dir")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    output = Path(args.out)
    output.mkdir(parents=True, exist_ok=True)
    dataset = load_gold_dataset(args.gold)
    ingest = PdfIngestService(cache_dir=args.cache_dir).ingest(args.pdf)
    document_id = dataset.documents[0].document_id
    scope = EvaluationScope(
        document_ids=[document_id],
        source_scope="document",
    )
    reports = []
    mappings = {}
    for stage in ("candidate", "validated", "committed"):
        batch = load_e5_predictions(
            args.run_dir,
            stage=stage,
            document_id=document_id,
            source_label="e5_historical_run",
        )
        mapped_batch, mapped = _map_batch(batch, ingest.evidence_store)
        mappings[stage] = mapped
        result = evaluate_batch(
            dataset,
            mapped_batch,
            stage=stage,
            scope=scope,
        )
        stage_dir = output / stage
        write_evaluation_artifacts(stage_dir, result)
        reports.append(result)

    combined = {
        "dataset": reports[0]["dataset"],
        "reports": reports,
        "e5_evidence_mapping": mappings,
        "notes": [
            "Historical E5 physical evidence was mapped to formal logical "
            "fragments only when table/row/value/value_type matched.",
            "Gold is the frozen G3 development Gold; coverage is complete.",
        ],
    }
    (output / "evaluation_all_stages.json").write_text(
        json.dumps(combined, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    summary = {
        stage: {
            key: report["metrics"]["official"][key]
            for key in (
                "tp", "fp", "fn", "precision", "recall", "f1",
                "formal_evaluable",
            )
        }
        for stage, report in zip(
            ("candidate", "validated", "committed"),
            reports,
        )
    }
    (output / "e5_summary.json").write_text(
        json.dumps({
            "mapped_predictions": {
                key: len(value) for key, value in mappings.items()
            },
            "official": summary,
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps({
        "mapped_predictions": {
            key: len(value) for key, value in mappings.items()
        },
        "official": summary,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
