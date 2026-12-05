"""Read-only adapters for legacy LDO Gold assets."""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from app.evaluation.coverage import MVP_PARAMETERS
from app.evaluation.normalization import (
    canonical_unit,
    normalize_condition_text,
    to_condition_clauses,
    unit_dimension,
    value_spec,
)
from app.evaluation.schemas import (
    ConditionClause,
    CoverageEntry,
    EvidenceBundle,
    EvidenceSpec,
    GoldDataset,
    GoldDocument,
    GoldRecord,
    ReviewSpec,
    UnitSpec,
)


ADAPTER_VERSION = "eval-adapter/ldo-v1"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_no_load(conditions: str | None) -> bool:
    text = normalize_condition_text(conditions)
    return (
        "iout=0" in text
        or "iload=0" in text
        or "noload" in text
        or "no-load" in text
    )


def _is_loaded(conditions: str | None) -> bool:
    text = normalize_condition_text(conditions)
    return (
        "iout=1a" in text
        or "iload=1a" in text
        or "1ma<=iout" in text
        or "5ua<=iout" in text
        or "iout>=100" in text
    )


def _is_dropout_ground(raw_name: str | None) -> bool:
    return "dropout" in normalize_condition_text(raw_name)


def _mapping(
    legacy_identity: str | None,
    raw_name: str | None,
    raw_symbol: str | None,
    conditions: str | None,
    notes: str | None,
) -> tuple[str | None, str | None]:
    identity = str(legacy_identity or "").strip()
    text = " ".join(
        str(value or "")
        for value in (raw_name, raw_symbol, notes)
    ).casefold()

    if identity == "dropout":
        return "dropout_voltage", "dropout"
    if identity == "ground_current":
        if _is_dropout_ground(raw_name):
            return None, "ground_current_dropout_excluded"
        if _is_no_load(conditions) and not _is_loaded(conditions):
            return "quiescent_current", "no_load"
        return None, "ground_current_loaded_excluded"
    if identity == "shutdown_current":
        if "standby" in text or "istb" in text:
            return "shutdown_current", "standby"
        return "shutdown_current", "shutdown"
    return None, "non_mvp_identity"


def _mapped_evidence(mapping: dict[str, Any] | None) -> EvidenceBundle | None:
    if not mapping or mapping.get("status") != "mapped":
        return None
    return EvidenceBundle(
        primary=EvidenceSpec(
            kind="table_row",
            evidence_id=mapping.get("evidence_id"),
            page=mapping.get("page"),
            table_id=mapping.get("table_id"),
            row_index=mapping.get("row_index"),
            fragment_index=mapping.get("fragment_index"),
            cell_ids=list(mapping.get("cell_ids") or []),
            text=str(mapping.get("text") or ""),
            source_hash=mapping.get("source_hash"),
        )
    )


def _legacy_evidence(
    record: dict[str, Any],
) -> EvidenceBundle:
    source = record.get("source") or {}
    row_text = str(source.get("row_text") or "")
    primary = EvidenceSpec(
        kind="table_row",
        evidence_id=f"legacy:{record['gold_id']}:primary",
        page=source.get("page"),
        table_id=source.get("table_id"),
        row_index=source.get("row_index"),
        text=row_text,
        source_hash=sha256_text(row_text),
    )
    return EvidenceBundle(primary=primary)


def _legacy_conditions(
    record: dict[str, Any],
    evidence_id: str,
) -> list[ConditionClause]:
    return to_condition_clauses(
        record.get("test_conditions"),
        scope="row",
        source_evidence_id=evidence_id,
        required=True,
    )


def _record_from_legacy(
    record: dict[str, Any],
    document_id: str,
    *,
    model: str,
    source_file: str,
    evidence_mapping: dict[str, Any] | None = None,
) -> GoldRecord:
    mapped, group = _mapping(
        record.get("parameter_identity"),
        record.get("parameter_symbol"),
        record.get("parameter_name_source"),
        record.get("test_conditions"),
        (record.get("review") or {}).get("notes"),
    )
    eligible = mapped is not None
    identity = mapped or str(record.get("parameter_identity") or "")
    evidence = _mapped_evidence(evidence_mapping) or _legacy_evidence(record)
    primary_id = evidence.primary.evidence_id if evidence.primary else None
    unit_raw = record.get("unit")
    unit = UnitSpec(
        raw=unit_raw,
        canonical=canonical_unit(unit_raw),
        dimension=unit_dimension(unit_raw),
    )
    review = record.get("review") or {}
    notes = str(review.get("notes") or "")
    return GoldRecord(
        gold_id=str(record["gold_id"]),
        document_id=document_id,
        parameter_identity=identity,
        identity_version=ADAPTER_VERSION,
        evaluation_group=group if eligible else None,
        evaluation_eligible=eligible,
        raw_parameter_name=record.get("parameter_name_source"),
        raw_parameter_symbol=record.get("parameter_symbol"),
        part_number=model,
        variant_scope="*",
        value_type=str(record.get("value_type") or "typ"),
        value=value_spec(str(record.get("value") or "")),
        unit=unit,
        conditions=_legacy_conditions(record, primary_id or ""),
        evidence=evidence,
        review=ReviewSpec(
            status="confirmed",
            reviewer=str(review.get("reviewer") or ""),
            notes=notes,
        ),
        coverage_status="partial" if eligible else "out_of_scope",
        split="development",
        source_scope="legacy_gold_scope",
        provenance={
            "legacy_gold_id": record.get("gold_id"),
            "legacy_identity": record.get("parameter_identity"),
            "adapter_version": ADAPTER_VERSION,
            "source_file": source_file,
            "evidence_mapping_status": (
                evidence_mapping.get("status")
                if evidence_mapping
                else "not_provided"
            ),
            "evidence_mapping_score": (
                evidence_mapping.get("score")
                if evidence_mapping
                else None
            ),
        },
        notes=notes,
    )


def _coverage_for_document(
    document_id: str,
    records: list[GoldRecord],
    split: str,
    source_scope: str,
) -> list[CoverageEntry]:
    entries: list[CoverageEntry] = []
    counts = Counter(
        record.parameter_identity
        for record in records
        if record.evaluation_eligible
    )
    for parameter in MVP_PARAMETERS:
        count = counts.get(parameter, 0)
        entries.append(
            CoverageEntry(
                document_id=document_id,
                parameter_identity=parameter,
                source_scope=source_scope,
                status="partial" if count else "unannotated",
                reason=(
                    "LEGACY_GOLD_PARTIAL_SCOPE"
                    if count
                    else "NO_GOLD_RECORDS"
                ),
                gold_record_count=count,
                expected_scope=source_scope,
                split=split,
            )
        )
    out_of_scope = sorted({
        record.parameter_identity
        for record in records
        if not record.evaluation_eligible
    })
    for identity in out_of_scope:
        entries.append(
            CoverageEntry(
                document_id=document_id,
                parameter_identity=identity,
                source_scope=source_scope,
                status="out_of_scope",
                reason="LEGACY_IDENTITY_OUT_OF_SCOPE",
                gold_record_count=sum(
                    1 for record in records
                    if record.parameter_identity == identity
                ),
                expected_scope=source_scope,
                split=split,
            )
        )
    return entries


def adapt_legacy_gold(
    path: str | Path,
    *,
    dataset_version: str = "ldo-gold-legacy-g1",
    split: str = "development",
    evidence_map_path: str | Path | None = None,
) -> GoldDataset:
    source_path = Path(path)
    payload = json.loads(source_path.read_text(encoding="utf-8"))
    evidence_map = {}
    if evidence_map_path is not None:
        evidence_map = json.loads(
            Path(evidence_map_path).read_text(encoding="utf-8")
        ).get("records", {})
    documents: list[GoldDocument] = []
    records: list[GoldRecord] = []
    coverage: list[CoverageEntry] = []

    for sample in payload.get("samples", []):
        sample_id = str(sample.get("sample_id") or "")
        document_id = f"legacy:{sample_id}"
        documents.append(
            GoldDocument(
                document_id=document_id,
                sample_id=sample_id,
                vendor=sample.get("vendor"),
                part_number=sample.get("model"),
                model=sample.get("model"),
                document_version=sample.get("document_version"),
                pdf_sha256=sample.get("pdf_sha256"),
                page_count=0,
                split=split,
                source_scope="legacy_gold_scope",
                coverage_status="partial",
            )
        )
        sample_records = [
            _record_from_legacy(
                record,
                document_id,
                model=str(sample.get("model") or ""),
                source_file=str(source_path),
                evidence_mapping=evidence_map.get(
                    str(record.get("gold_id"))
                ),
            )
            for record in sample.get("records", [])
        ]
        records.extend(sample_records)
        coverage.extend(
            _coverage_for_document(
                document_id,
                sample_records,
                split,
                "legacy_gold_scope",
            )
        )

    return GoldDataset(
        dataset_version=dataset_version,
        adapter_version=ADAPTER_VERSION,
        documents=documents,
        records=records,
        coverage=coverage,
        splits={split: [doc.document_id for doc in documents]},
        source={
            "kind": "legacy_frozen_gold",
            "path": str(source_path),
            "sha256": sha256_file(source_path),
            "declared_sha256": payload.get("manifest_sha256"),
            "record_count": len(records),
            "eligible_count": sum(
                1 for record in records if record.evaluation_eligible
            ),
        },
        freeze={
            "status": "read_only_source",
            "source": "b35b_gold_frozen/v1",
        },
    )


def _table9_mapping(
    parameter_name: str | None,
    conditions: str | None,
) -> tuple[str | None, str | None]:
    name = str(parameter_name or "").casefold()
    if "ground current" in name:
        if "dropout" in name:
            return None, "ground_current_dropout_excluded"
        if "vs load" in name:
            return None, "ground_current_loaded_excluded"
        if _is_no_load(conditions):
            return "quiescent_current", "no_load"
        return None, "ground_current_loaded_excluded"
    if "dropout" in name:
        return "dropout_voltage", "dropout"
    if "shutdown" in name:
        return "shutdown_current", "shutdown"
    return None, "non_mvp_identity"


def _table9_evidence(
    record: dict[str, Any],
    evidence_id: str,
) -> EvidenceBundle:
    source_rows = record.get("source_row_indices") or []
    row_index = (
        record.get("primary_row_index")
        if record.get("primary_row_index") is not None
        else (source_rows[0] if source_rows else None)
    )
    text = " | ".join(
        str(value)
        for value in (
            record.get("parameter_name"),
            record.get("test_conditions"),
            record.get("value"),
            record.get("unit"),
        )
        if value is not None
    )
    primary = EvidenceSpec(
        kind="table_row",
        evidence_id=evidence_id,
        page=record.get("page"),
        table_id=record.get("table_id"),
        row_index=row_index,
        text=text,
        source_hash=sha256_text(text),
    )
    return EvidenceBundle(primary=primary)


def adapt_tps7a02_table9(
    path: str | Path,
    *,
    dataset_version: str = "ldo-gold-legacy-g1",
    document_id: str = "tps7a02",
    split: str = "development",
    evidence_map_path: str | Path | None = None,
) -> GoldDataset:
    source_path = Path(path)
    payload = json.loads(source_path.read_text(encoding="utf-8"))
    evidence_map = {}
    if evidence_map_path is not None:
        evidence_map = json.loads(
            Path(evidence_map_path).read_text(encoding="utf-8")
        ).get("records", {})
    records: list[GoldRecord] = []
    for index, record in enumerate(
        payload.get("expected_parameters", [])
    ):
        mapped, group = _table9_mapping(
            record.get("parameter_name"),
            record.get("test_conditions"),
        )
        eligible = mapped is not None
        identity = mapped or str(record.get("parameter_name") or "")
        evidence_id = (
            f"table9:{record.get('logical_row_id')}:"
            f"{record.get('value_type')}:{index}"
        )
        evidence = (
            _mapped_evidence(evidence_map.get(evidence_id))
            or _table9_evidence(record, evidence_id)
        )
        unit_raw = record.get("unit")
        conditions = to_condition_clauses(
            record.get("test_conditions"),
            scope="row",
            source_evidence_id=evidence_id,
            required=True,
        )
        records.append(
            GoldRecord(
                gold_id=f"{document_id}:{evidence_id}",
                document_id=document_id,
                parameter_identity=identity,
                identity_version=ADAPTER_VERSION,
                evaluation_group=group if eligible else None,
                evaluation_eligible=eligible,
                raw_parameter_name=record.get("parameter_name"),
                raw_parameter_symbol=record.get("parameter_symbol"),
                part_number=record.get("model") or "TPS7A02",
                variant_scope="*",
                value_type=str(record.get("value_type") or "typ"),
                value=value_spec(str(record.get("value") or "")),
                unit=UnitSpec(
                    raw=unit_raw,
                    canonical=canonical_unit(unit_raw),
                    dimension=unit_dimension(unit_raw),
                ),
                conditions=conditions,
                evidence=evidence,
                review=ReviewSpec(
                    status="confirmed",
                    reviewer=str(
                        record.get("reviewer")
                        or record.get("review_status")
                        or "human"
                    ),
                    notes=str(record.get("notes") or ""),
                ),
                coverage_status="partial" if eligible else "out_of_scope",
                split=split,
                source_scope="table:9",
                provenance={
                    "legacy_logical_row_id": record.get(
                        "logical_row_id"
                    ),
                    "legacy_identity": record.get("parameter_name"),
                    "adapter_version": ADAPTER_VERSION,
                    "source_file": str(source_path),
                    "evidence_mapping_status": (
                        evidence_map.get(evidence_id, {}).get("status")
                        if evidence_id in evidence_map
                        else "not_provided"
                    ),
                    "evidence_mapping_score": (
                        evidence_map.get(evidence_id, {}).get("score")
                        if evidence_id in evidence_map
                        else None
                    ),
                },
            )
        )

    documents = [
        GoldDocument(
            document_id=document_id,
            sample_id=document_id,
            vendor="Texas Instruments",
            part_number="TPS7A02",
            model="TPS7A02",
            document_version="TPS7A02",
            pdf_sha256=(payload.get("source") or {}).get(
                "pdf_sha256"
            ),
            page_count=0,
            split=split,
            source_scope="table:9",
            coverage_status="partial",
        )
    ]
    return GoldDataset(
        dataset_version=dataset_version,
        adapter_version=ADAPTER_VERSION,
        documents=documents,
        records=records,
        coverage=_coverage_for_document(
            document_id,
            records,
            split,
            "table:9",
        ),
        splits={split: [document_id]},
        source={
            "kind": "tps7a02_table9_gold",
            "path": str(source_path),
            "sha256": sha256_file(source_path),
            "record_count": len(records),
            "eligible_count": sum(
                1 for record in records if record.evaluation_eligible
            ),
        },
        freeze={
            "status": "read_only_source",
            "source": payload.get("schema"),
        },
    )


def merge_gold_datasets(
    datasets: list[GoldDataset],
    *,
    dataset_version: str,
) -> GoldDataset:
    documents = []
    records = []
    coverage = []
    splits: dict[str, list[str]] = defaultdict(list)
    source: dict[str, Any] = {"sources": []}
    for dataset in datasets:
        documents.extend(dataset.documents)
        records.extend(dataset.records)
        coverage.extend(dataset.coverage)
        source["sources"].append(dataset.source)
        for split, ids in dataset.splits.items():
            for document_id in ids:
                if document_id not in splits[split]:
                    splits[split].append(document_id)
    return GoldDataset(
        dataset_version=dataset_version,
        documents=documents,
        records=records,
        coverage=coverage,
        splits=dict(splits),
        source=source,
        freeze={"status": "derived_read_only", "sources": len(datasets)},
    )
