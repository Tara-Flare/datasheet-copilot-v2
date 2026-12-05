"""Map legacy Gold source records to V2 EvidenceStore evidence IDs.

The mapper reads the original PDF, the legacy Docling table cache and the
legacy Gold draft/review cell metadata. It never writes to the legacy project.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from app.evaluation.normalization import normalize_text, parse_decimal
from app.parsing.document_index import build_index_and_evidence
from app.parsing.pdf_ingest import PdfIngestService
from app.parsing.normalization import parse_number
from app.validation.v2_validator import available_value_fields


def _ratio(first: str, second: str) -> float:
    return SequenceMatcher(
        None,
        normalize_text(first),
        normalize_text(second),
    ).ratio()


def _record_value_match(
    evidence,
    value: str | None,
    value_type: str | None,
) -> float:
    if not value or not value_type:
        return 0.0
    available, _ = available_value_fields(evidence)
    source = available.get(str(value_type).lower())
    if source is None:
        return 0.0
    left = parse_decimal(value)
    right = parse_number(source)
    if left is not None and right is not None:
        return 1.0 if left == right else 0.0
    return 1.0 if normalize_text(source) == normalize_text(value) else 0.0


def _candidate_ids(table, row_index: int) -> list[str]:
    fragments = table.fragments_for_row(row_index)
    if fragments:
        return [
            f"ev-t{table.table_id}-r{row_index}-f{fragment.fragment_index}"
            for fragment in fragments
        ]
    return [f"ev-t{table.table_id}-r{row_index}"]


def _score_candidate(
    evidence,
    *,
    source_text: str,
    source_cells: list[str] | None,
    value: str | None,
    value_type: str | None,
) -> tuple[float, str]:
    evidence_text = str(evidence.text or "")
    text_score = _ratio(source_text, evidence_text)
    cells_score = 0.0
    if source_cells:
        cells_score = _ratio(" | ".join(source_cells), evidence_text)
    value_score = _record_value_match(
        evidence,
        value,
        value_type,
    )
    containment = 0.0
    normalized_source = normalize_text(source_text)
    normalized_evidence = normalize_text(evidence_text)
    if (
        normalized_source
        and normalized_evidence
        and (
            normalized_source in normalized_evidence
            or normalized_evidence in normalized_source
        )
    ):
        containment = 1.0
    score = (
        max(text_score, cells_score) * 0.6
        + value_score * 0.3
        + containment * 0.1
    )
    method = "row_index_text"
    if value_score:
        method = "value_field"
    elif cells_score > text_score:
        method = "cells_text"
    elif containment:
        method = "containment"
    return score, method


def _map_one(
    store,
    index,
    *,
    table_id: int,
    page: int | None,
    row_index: int,
    source_text: str,
    source_cells: list[str] | None,
    value: str | None,
    value_type: str | None,
) -> dict[str, Any]:
    table = index.get_table(table_id)
    if table is None:
        return {"status": "unmapped", "reason": "TABLE_NOT_FOUND"}
    if row_index < 0 or row_index >= len(table.rows):
        return {"status": "unmapped", "reason": "ROW_OUT_OF_RANGE"}
    candidates = []
    for evidence_id in _candidate_ids(table, row_index):
        try:
            evidence = store.get(evidence_id)
        except Exception:  # noqa: BLE001 - store boundary
            continue
        score, method = _score_candidate(
            evidence,
            source_text=source_text,
            source_cells=source_cells,
            value=value,
            value_type=value_type,
        )
        candidates.append((score, method, evidence))
    if not candidates:
        return {"status": "unmapped", "reason": "EVIDENCE_NOT_FOUND"}
    score, method, evidence = max(
        candidates,
        key=lambda item: (item[0], item[2].evidence_id),
    )
    threshold = 0.50 if method == "value_field" else 0.55
    if score < threshold:
        return {
            "status": "unmapped",
            "reason": "LOW_SIMILARITY",
            "score": round(score, 4),
            "best_evidence_id": evidence.evidence_id,
        }
    return {
        "status": "mapped",
        "reason": "OK",
        "score": round(score, 4),
        "method": method,
        "evidence_id": evidence.evidence_id,
        "page": evidence.page,
        "table_id": evidence.table_id,
        "row_index": evidence.row_index,
        "fragment_index": evidence.fragment_index,
        "cell_ids": list(evidence.cell_ids),
        "text": evidence.text,
        "source_hash": evidence.source_hash,
        "raw_unit": evidence.raw_unit,
        "test_conditions": evidence.test_conditions,
    }


def _load_draft_index(path: Path) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    return {
        record["gold_id"]: record
        for record in payload.get("records", [])
        if record.get("gold_id")
    }


def map_legacy_gold(
    *,
    legacy_repo: str | Path,
    legacy_gold_path: str | Path,
    draft_dir: str | Path,
    cache_dir: str | Path,
    output_path: str | Path,
) -> dict[str, Any]:
    root = Path(legacy_repo)
    gold = json.loads(
        Path(legacy_gold_path).read_text(encoding="utf-8")
    )
    cache_root = Path(cache_dir)
    draft_root = Path(draft_dir)
    result: dict[str, Any] = {
        "schema": "legacy_evidence_mapping/v1",
        "sources": {
            "legacy_gold": str(legacy_gold_path),
            "legacy_repo": str(root),
        },
        "samples": {},
        "records": {},
    }
    for sample in gold.get("samples", []):
        sample_id = sample["sample_id"]
        pdf_path = root / "data/samples/b35b" / f"{sample_id}.pdf"
        cache_candidates = sorted(
            cache_root.glob(f"{sample['pdf_sha256']}_*.json")
        )
        draft_index = _load_draft_index(
            draft_root / f"gold_draft.{sample_id}.json"
        )
        if not pdf_path.is_file() or not cache_candidates:
            result["samples"][sample_id] = {
                "status": "unmapped",
                "reason": "PDF_OR_CACHE_MISSING",
                "pdf_path": str(pdf_path),
            }
            continue
        cache = json.loads(
            cache_candidates[-1].read_text(encoding="utf-8")
        )
        index, store = build_index_and_evidence(
            pdf_path,
            tables=cache.get("tables", []),
        )
        mapped = 0
        unmapped = 0
        for record in sample.get("records", []):
            gold_id = record["gold_id"]
            source = record.get("source") or {}
            draft = draft_index.get(gold_id) or {}
            source_text = (
                draft.get("source_row_text")
                or source.get("row_text")
                or ""
            )
            source_cells = draft.get("source_row_cells")
            mapping = _map_one(
                store,
                index,
                table_id=int(source["table_id"]),
                page=source.get("page"),
                row_index=int(source["row_index"]),
                source_text=source_text,
                source_cells=source_cells,
                value=str(record.get("value") or ""),
                value_type=str(record.get("value_type") or ""),
            )
            mapping.update({
                "sample_id": sample_id,
                "gold_id": gold_id,
                "legacy_identity": record.get("parameter_identity"),
                "legacy_source": source,
            })
            result["records"][gold_id] = mapping
            if mapping["status"] == "mapped":
                mapped += 1
            else:
                unmapped += 1
        result["samples"][sample_id] = {
            "status": "mapped",
            "pdf_path": str(pdf_path),
            "pdf_sha256": sample.get("pdf_sha256"),
            "docling_cache": str(cache_candidates[-1]),
            "table_count": len(index.tables),
            "record_count": len(sample.get("records", [])),
            "mapped": mapped,
            "unmapped": unmapped,
        }
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return result


def map_tps7a02_table9(
    *,
    table9_gold_path: str | Path,
    pdf_path: str | Path,
    cache_dir: str | Path,
    output_path: str | Path,
) -> dict[str, Any]:
    gold = json.loads(
        Path(table9_gold_path).read_text(encoding="utf-8")
    )
    service = PdfIngestService(cache_dir=cache_dir)
    ingest = service.ingest(pdf_path)
    index = ingest.index
    store = ingest.evidence_store
    raw_structure = {}
    if ingest.cache_key:
        cache_payload = json.loads(
            (Path(cache_dir) / ingest.cache_key).read_text(
                encoding="utf-8"
            )
        )
        raw_structure = cache_payload.get("raw_structure") or {}
    cell_rows: dict[int, int] = {}
    cell_texts: dict[int, str] = {}
    cell_spans: dict[int, int] = {}
    for table in raw_structure.get("tables", []):
        if table.get("table_id") not in {9, None}:
            continue
        for cell in table.get("cells", []):
            cell_id = cell.get("cell_id")
            row_start = cell.get("flattened_row_start")
            row_end = cell.get("flattened_row_end")
            if isinstance(cell_id, int) and isinstance(row_start, int):
                cell_rows[cell_id] = row_start
                cell_texts[cell_id] = str(cell.get("text") or "")
                cell_spans[cell_id] = (
                    int(row_end) - int(row_start)
                    if isinstance(row_end, int)
                    else 1
                )
    result: dict[str, Any] = {
        "schema": "legacy_evidence_mapping/v1",
        "samples": {
            "tps7a02": {
                "status": "mapped",
                "pdf_path": str(pdf_path),
                "pdf_sha256": ingest.pdf_sha256,
                "docling_cache": ingest.cache_key,
            }
        },
        "records": {},
    }
    mapped = 0
    unmapped = 0
    for index_pos, record in enumerate(
        gold.get("expected_parameters", [])
    ):
        record_value = str(record.get("value") or "")
        source_cell_ids = record.get("source_cell_ids") or []
        value_rows = [
            cell_rows[cell_id]
            for cell_id in source_cell_ids
            if cell_id in cell_rows
            and record_value
            and normalize_text(record_value)
            in normalize_text(cell_texts.get(cell_id, ""))
        ]
        specific_rows = [
            cell_rows[cell_id]
            for cell_id in source_cell_ids
            if cell_id in cell_rows and cell_spans.get(cell_id, 1) <= 1
        ]
        row_indices = record.get("source_row_indices") or []
        if value_rows:
            row_index = Counter(value_rows).most_common(1)[0][0]
        elif specific_rows:
            row_index = Counter(specific_rows).most_common(1)[0][0]
        elif source_cell_ids:
            rows = [
                cell_rows[cell_id]
                for cell_id in source_cell_ids
                if cell_id in cell_rows
            ]
            row_index = Counter(rows).most_common(1)[0][0] if rows else (
                row_indices[-1] if row_indices else 0
            )
        else:
            row_index = row_indices[-1] if row_indices else 0
        source_text = " | ".join(
            str(value)
            for value in (
                record.get("parameter_name"),
                record.get("test_conditions"),
                record.get("value"),
                record.get("unit"),
            )
            if value is not None
        )
        mapping = _map_one(
            store,
            index,
            table_id=int(record.get("table_id") or 9),
            page=record.get("page"),
            row_index=int(row_index),
            source_text=source_text,
            source_cells=[
                str(value)
                for value in (
                    record.get("parameter_name"),
                    record.get("test_conditions"),
                    record.get("value"),
                    record.get("unit"),
                )
                if value is not None
            ],
            value=str(record.get("value") or ""),
            value_type=str(record.get("value_type") or ""),
        )
        key = (
            f"table9:{record.get('logical_row_id')}:"
            f"{record.get('value_type')}:{index_pos}"
        )
        mapping.update({
            "sample_id": "tps7a02",
            "legacy_logical_row_id": record.get("logical_row_id"),
            "legacy_identity": record.get("parameter_name"),
        })
        result["records"][key] = mapping
        if mapping["status"] == "mapped":
            mapped += 1
        else:
            unmapped += 1
    result["samples"]["tps7a02"].update({
        "record_count": len(gold.get("expected_parameters", [])),
        "mapped": mapped,
        "unmapped": unmapped,
    })
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return result
