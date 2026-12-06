"""G7 offline regression on the historical G5 predictions and source PDFs.

Classifies each G5 candidate against the fixed parser/validator and compares
strict metrics under the frozen G5 Gold and the new G7 candidate Gold.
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

from app.evaluation.coverage import CoverageManager  # noqa: E402
from app.evaluation.evaluator import load_gold_dataset  # noqa: E402
from app.evaluation.metrics import compute_metrics  # noqa: E402
from app.evaluation.prediction_adapter import (  # noqa: E402
    load_e5_predictions,
)
from app.parsing.pdf_ingest import PdfIngestService  # noqa: E402
from app.schemas.candidate import ParameterCandidate  # noqa: E402
from app.schemas.document import EvidenceRef  # noqa: E402
from app.validation.v2_validator import V2Validator  # noqa: E402


SAMPLES = {
    "test:microchip_mcp1700": "mcp1700",
    "test:maxlinear_spx3819": "spx3819",
    "test:ti_tlv702": "tlv702",
}
CANDIDATE_DIRS = {
    "test:microchip_mcp1700": "test_microchip_mcp1700",
    "test:maxlinear_spx3819": "test_maxlinear_spx3819",
    "test:ti_tlv702": "test_ti_tlv702",
}


def _ref_payload(ref) -> dict[str, Any]:
    return ref.model_dump(mode="json")


def _resolve_refs(prediction, store) -> tuple[list[EvidenceRef], list[str]]:
    refs = []
    missing = []
    bundle = prediction.evidence
    for ref in ([bundle.primary] if bundle.primary else []) + list(
        bundle.auxiliary or []
    ):
        if ref is None or not ref.evidence_id:
            continue
        try:
            resolved = store.get(ref.evidence_id)
            refs.append(resolved)
        except Exception:  # noqa: BLE001 - regression boundary
            missing.append(ref.evidence_id)
    return refs, missing


def _status(value: str | None) -> str:
    return str(value or "unknown")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--g5-root", required=True)
    parser.add_argument("--holdout-root", required=True)
    parser.add_argument("--cache-dir", required=True)
    parser.add_argument("--candidate-root", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    g5 = Path(args.g5_root)
    holdout = Path(args.holdout_root)
    output = Path(args.out)
    output.mkdir(parents=True, exist_ok=True)

    manifest = json.loads(
        (g5 / "gold_build/g5_holdout_gold_manifest.json").read_text(
            encoding="utf-8"
        )
    )
    reports: dict[str, Any] = {}
    for sample, short in SAMPLES.items():
        frozen = load_gold_dataset(
            manifest["documents"][sample]["files"]["frozen_gold"]
        )
        candidate_path = (
            Path(args.candidate_root)
            / CANDIDATE_DIRS[sample]
            / "gold_candidate.json"
        )
        candidate = load_gold_dataset(candidate_path)
        # Offline evaluation only: the candidate file stays pending/not frozen,
        # but metrics need the same confirmed-record gate as a Gold dataset.
        for record in candidate.records:
            record.review.status = "confirmed"
        eval_dir = g5 / "eval/eval_inputs" / short
        batch = load_e5_predictions(
            eval_dir,
            stage="candidate",
            document_id=manifest["documents"][sample]["document_id"],
            source_label="g5_historical_candidate",
        )
        frozen_metrics = compute_metrics(
            frozen.records,
            batch.predictions,
            stage="candidate",
            coverage=CoverageManager(frozen),
        )
        candidate_metrics = compute_metrics(
            candidate.records,
            batch.predictions,
            stage="candidate",
            coverage=CoverageManager(candidate),
        )

        package_path = next(
            (holdout / "packages" / CANDIDATE_DIRS[sample]).glob(
                "*_annotation_package.json"
            )
        )
        package = json.loads(package_path.read_text(encoding="utf-8"))
        ingest = PdfIngestService(cache_dir=args.cache_dir).ingest(
            package["pdf_path"]
        )
        validator = V2Validator(ingest.index, ingest.evidence_store)
        transitions: Counter[str] = Counter()
        cases: list[dict[str, Any]] = []
        for prediction in batch.predictions:
            refs, missing = _resolve_refs(
                prediction,
                ingest.evidence_store,
            )
            if not refs:
                transitions["EVIDENCE_UNRESOLVED"] += 1
                continue
            candidate_record = ParameterCandidate(
                parameter_name=prediction.parameter_identity,
                raw_name=(
                    refs[0].parameter_name if refs else None
                ),
                raw_value=str(
                    prediction.value.numeric or prediction.value.raw
                ),
                value_type=prediction.value_type,
                unit=prediction.unit.raw,
                test_conditions="; ".join(
                    clause.raw_text for clause in prediction.conditions
                ) or None,
                evidence_refs=refs,
            )
            result = validator.validate_candidate(
                candidate_record,
                expected_parameter_name=prediction.parameter_identity,
            )
            old_status = _status(prediction.source_status)
            new_status = result.status
            key = f"{old_status}->{new_status}"
            transitions[key] += 1
            if old_status != new_status or new_status != "validated":
                cases.append({
                    "prediction_id": prediction.prediction_id,
                    "parameter_identity": prediction.parameter_identity,
                    "old_status": old_status,
                    "new_status": new_status,
                    "value": prediction.value.raw,
                    "value_type": prediction.value_type,
                    "conditions": [
                        clause.raw_text for clause in prediction.conditions
                    ],
                    "error_codes": result.error_codes,
                })

        reports[sample] = {
            "document_id": manifest["documents"][sample]["document_id"],
            "candidate_predictions": len(batch.predictions),
            "revalidation_transitions": dict(transitions),
            "revalidation_cases": cases,
            "g5_frozen_metrics": {
                "official": frozen_metrics["official"],
                "out_of_scope": len(
                    frozen_metrics["out_of_scope_predictions"]
                ),
            },
            "g7_candidate_metrics": {
                "official": candidate_metrics["official"],
                "out_of_scope": len(
                    candidate_metrics["out_of_scope_predictions"]
                ),
            },
        }

    summary = {
        "schema": "g7-g5-regression/v1",
        "documents": reports,
        "totals": {
            "candidate_predictions": sum(
                item["candidate_predictions"] for item in reports.values()
            ),
            "transitions": dict(Counter(
                key
                for item in reports.values()
                for key, value in item[
                    "revalidation_transitions"
                ].items()
                for _ in range(value)
            )),
        },
    }
    (output / "g7_g5_regression.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    lines = [
        "# G7 G5 Regression",
        "",
        "| Document | Predictions | Old->New validated | G5 frozen F1 | G7 candidate F1 | Out-of-scope |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for sample, item in reports.items():
        lines.append(
            f"| {sample} | {item['candidate_predictions']} | "
            f"{item['revalidation_transitions'].get('invalid->validated', 0)}"
            f"/{item['revalidation_transitions'].get('pending_review->validated', 0)}"
            f" | {item['g5_frozen_metrics']['official']['f1']} "
            f"| {item['g7_candidate_metrics']['official']['f1']} "
            f"| {item['g7_candidate_metrics']['out_of_scope']} |"
        )
    (output / "g7_g5_regression.md").write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2)[:6000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
