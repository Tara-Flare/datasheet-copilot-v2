"""Prediction adapters for V2 run artifacts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from app.evaluation.normalization import (
    canonical_unit,
    to_condition_clauses,
    value_spec,
)
from app.evaluation.schemas import (
    EvidenceBundle,
    EvidenceSpec,
    PredictionBatch,
    PredictionRecord,
    UnitSpec,
)


class PredictionSourceError(ValueError):
    pass


def _evidence_spec(ref: dict[str, Any]) -> EvidenceSpec:
    return EvidenceSpec(
        kind=str(ref.get("kind") or ""),
        evidence_id=ref.get("evidence_id"),
        page=ref.get("page"),
        section_id=ref.get("section_id"),
        table_id=ref.get("table_id"),
        row_index=ref.get("row_index"),
        fragment_index=ref.get("fragment_index"),
        cell_ids=list(ref.get("cell_ids") or []),
        bbox=ref.get("bbox"),
        text=str(ref.get("text") or ""),
        source_hash=ref.get("source_hash"),
    )


def _evidence_bundle(refs: list[dict[str, Any]]) -> EvidenceBundle:
    specs = [_evidence_spec(ref) for ref in refs]
    primary = next(
        (spec for spec in specs if spec.kind == "table_row"),
        specs[0] if specs else None,
    )
    auxiliary = [
        spec for spec in specs if spec is not primary
    ]
    return EvidenceBundle(
        primary=primary,
        auxiliary=auxiliary,
        section_id=primary.section_id if primary else None,
    )


def _source_scope(evidence: EvidenceBundle) -> str:
    primary = evidence.primary
    if primary is not None and primary.table_id is not None:
        return f"table:{primary.table_id}"
    return "document"


def _prediction_from_candidate(
    candidate: dict[str, Any],
    *,
    document_id: str,
    stage: str,
    part_number: str | None,
    source: dict[str, Any],
) -> PredictionRecord:
    refs = candidate.get("evidence_refs") or []
    evidence = _evidence_bundle(refs)
    primary_id = evidence.primary.evidence_id if evidence.primary else None
    validation = candidate.get("validation") or {}
    return PredictionRecord(
        prediction_id=str(
            candidate.get("candidate_id")
            or f"{document_id}:{candidate.get('parameter_name')}:"
            f"{candidate.get('raw_value')}"
        ),
        document_id=document_id,
        parameter_identity=str(candidate.get("parameter_name") or ""),
        part_number=part_number,
        variant_scope=str(candidate.get("variant") or "*"),
        source_scope=_source_scope(evidence),
        value_type=str(candidate.get("value_type") or "typ"),
        value=value_spec(
            str(candidate.get("raw_value") or ""),
        ),
        unit=UnitSpec(
            raw=candidate.get("unit"),
            canonical=canonical_unit(candidate.get("unit")),
        ),
        conditions=to_condition_clauses(
            candidate.get("test_conditions"),
            scope="row",
            source_evidence_id=primary_id,
        ),
        evidence=evidence,
        stage=stage,  # type: ignore[arg-type]
        source_status=validation.get("status"),
        source_id=candidate.get("candidate_id"),
        provenance={
            "source": source,
            "candidate_status": candidate.get("status"),
            "validation_status": validation.get("status"),
        },
    )


def _prediction_from_committed(
    record: dict[str, Any],
    *,
    document_id: str,
    source: dict[str, Any],
) -> PredictionRecord:
    evidence = _evidence_bundle(record.get("evidence") or [])
    primary_id = evidence.primary.evidence_id if evidence.primary else None
    return PredictionRecord(
        prediction_id=str(
            record.get("record_id")
            or record.get("record_key")
            or f"{document_id}:{record.get('parameter_name')}"
        ),
        document_id=document_id,
        parameter_identity=str(record.get("parameter_name") or ""),
        part_number=record.get("part_number"),
        variant_scope=str(record.get("variant_scope") or "*"),
        source_scope=_source_scope(evidence),
        value_type=str(record.get("value_type") or "typ"),
        value=value_spec(str(record.get("raw_value") or "")),
        unit=UnitSpec(
            raw=record.get("original_unit"),
            canonical=record.get("normalized_unit"),
        ),
        conditions=to_condition_clauses(
            record.get("test_conditions"),
            scope="row",
            source_evidence_id=primary_id,
        ),
        evidence=evidence,
        stage="committed",
        source_status=record.get("validation_status"),
        source_id=record.get("record_id"),
        provenance={
            "source": source,
            "persistence_status": record.get("persistence_status"),
            "commit_id": record.get("commit_id"),
        },
    )


def _latest_export(run_dir: Path) -> Path | None:
    exports = sorted(
        (run_dir / "state" / "exports").glob("*.json"),
        key=lambda path: path.stat().st_mtime,
    )
    return exports[-1] if exports else None


def load_e5_predictions(
    run_dir: str | Path,
    *,
    stage: Literal["candidate", "validated", "committed"] = "validated",
    document_id: str | None = None,
    source_label: str = "e5_historical_run",
) -> PredictionBatch:
    root = Path(run_dir)
    verdict_path = root / "final_verdict.json"
    if not verdict_path.is_file():
        raise PredictionSourceError(
            f"PREDICTION_VERDICT_MISSING: {verdict_path}"
        )
    verdict = json.loads(verdict_path.read_text(encoding="utf-8"))
    resolved_document_id = (
        document_id
        or str(verdict.get("document_id") or root.name)
    )
    source = {
        "kind": "prediction_run",
        "label": source_label,
        "path": str(root),
        "run_id": verdict.get("run_id"),
        "stage": stage,
    }

    if stage in {"candidate", "validated"}:
        predictions: list[PredictionRecord] = []
        for verdict_item in verdict.get("verdicts", []):
            parameter = str(verdict_item.get("parameter_name") or "")
            for candidate in verdict_item.get("candidates", []):
                validation = candidate.get("validation") or {}
                if (
                    stage == "validated"
                    and validation.get("status") != "validated"
                ):
                    continue
                predictions.append(
                    _prediction_from_candidate(
                        {**candidate, "parameter_name": parameter},
                        document_id=resolved_document_id,
                        stage=stage,
                        part_number=verdict.get("part_number"),
                        source=source,
                    )
                )
        return PredictionBatch(
            stage=stage,
            source=source,
            predictions=predictions,
        )

    export_path = _latest_export(root)
    if export_path is None:
        raise PredictionSourceError(
            f"PREDICTION_EXPORT_MISSING: {root}"
        )
    payload = json.loads(export_path.read_text(encoding="utf-8"))
    source["export_path"] = str(export_path)
    predictions = [
        _prediction_from_committed(
            record,
            document_id=resolved_document_id,
            source=source,
        )
        for record in payload.get("records", [])
    ]
    return PredictionBatch(
        stage="committed",
        source=source,
        predictions=predictions,
    )


def load_predictions_json(path: str | Path) -> PredictionBatch:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return PredictionBatch.model_validate(payload)
