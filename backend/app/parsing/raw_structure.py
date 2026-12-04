"""V2-neutral raw Docling structure construction.

This module contains only the raw TableCell snapshot/build helpers used by the
V2 PDF ingestion path. It deliberately omits the V1 ``TableParseCache``-based
``RawStructureStore``; that V1 store remains in
``app.parsers.raw_structure``.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from importlib import metadata as importlib_metadata
from pathlib import Path


RAW_STRUCTURE_VERSION = 1
RAW_STRUCTURE_SCHEMA = "table_raw_structure/v1"

_OFFSET_SEMANTICS = {
    "row_interval": "[start, end)",
    "col_interval": "[start, end)",
    "end_offset": "exclusive",
    "row_span": "end_row_offset_idx - start_row_offset_idx",
    "col_span": "end_col_offset_idx - start_col_offset_idx",
    "verified_against": "docling-core 2.107.1 TableData.grid",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _package_version(name: str):
    try:
        return importlib_metadata.version(name)
    except Exception:
        return None


def _enum_value(value):
    if value is None:
        return None
    return getattr(value, "value", str(value))


def file_sha256(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(
            lambda: handle.read(1024 * 1024),
            b"",
        ):
            digest.update(chunk)
    return digest.hexdigest()


def bbox_to_dict(bbox):
    if bbox is None:
        return None
    return {
        "l": float(bbox.l),
        "t": float(bbox.t),
        "r": float(bbox.r),
        "b": float(bbox.b),
        "coord_origin": _enum_value(
            getattr(bbox, "coord_origin", None)
        ),
    }


def _charspan_to_list(charspan):
    if charspan is None:
        return None
    try:
        return [int(charspan[0]), int(charspan[1])]
    except (TypeError, ValueError, IndexError):
        return None


def provenance_to_dict(prov):
    if prov is None:
        return None
    return {
        "page_no": getattr(prov, "page_no", None),
        "bbox": bbox_to_dict(getattr(prov, "bbox", None)),
        "charspan": _charspan_to_list(
            getattr(prov, "charspan", None)
        ),
    }


def table_provenance(table) -> list[dict]:
    return [
        provenance_to_dict(prov)
        for prov in (getattr(table, "prov", None) or [])
        if prov is not None
    ]


def _table_page_numbers(table) -> list[int]:
    pages = []
    for prov in getattr(table, "prov", None) or []:
        page_no = getattr(prov, "page_no", None)
        if page_no is not None and page_no not in pages:
            pages.append(page_no)
    return sorted(pages)


def _table_bbox(table):
    provs = getattr(table, "prov", None) or []
    if not provs:
        return None
    return bbox_to_dict(getattr(provs[0], "bbox", None))


def _detect_header_row_count(data):
    try:
        grid = data.grid
        return int(data._count_column_header_rows(grid=grid))
    except Exception:
        return None


def _ref_value(cell):
    ref = getattr(cell, "ref", None)
    if ref is None:
        return None
    return getattr(ref, "cref", None) or str(ref)


def cell_to_dict(cell, cell_id, page_no=None):
    start_row = int(cell.start_row_offset_idx)
    end_row = int(cell.end_row_offset_idx)
    start_col = int(cell.start_col_offset_idx)
    end_col = int(cell.end_col_offset_idx)
    return {
        "cell_id": cell_id,
        "text": getattr(cell, "text", "") or "",
        "row_span": int(getattr(cell, "row_span", 1) or 1),
        "col_span": int(getattr(cell, "col_span", 1) or 1),
        "start_row_offset_idx": start_row,
        "end_row_offset_idx": end_row,
        "start_col_offset_idx": start_col,
        "end_col_offset_idx": end_col,
        "bbox": bbox_to_dict(getattr(cell, "bbox", None)),
        "page_no": page_no,
        "column_header": bool(
            getattr(cell, "column_header", False)
        ),
        "row_header": bool(
            getattr(cell, "row_header", False)
        ),
        "row_section": bool(
            getattr(cell, "row_section", False)
        ),
        "is_rich": hasattr(cell, "ref"),
        "ref": _ref_value(cell),
    }


def _flattened_span(cell, header_row_count):
    start = int(cell.start_row_offset_idx)
    end = int(cell.end_row_offset_idx)
    flat_start = start - header_row_count
    flat_end = end - header_row_count
    if flat_end <= 0:
        return None, None
    return max(flat_start, 0), flat_end


def _resolve_header_row_count(
    data,
    flattened_row_count,
    header_row_count,
):
    num_rows = int(data.num_rows)
    if header_row_count is not None:
        return int(header_row_count)
    if flattened_row_count is not None:
        return max(num_rows - int(flattened_row_count), 0)
    detected = _detect_header_row_count(data)
    return detected if detected is not None else 0


def table_to_raw_structure(
    table,
    table_id,
    *,
    columns=None,
    flattened_row_count=None,
    header_row_count=None,
):
    data = getattr(table, "data", None)
    if data is None:
        raise ValueError(
            f"table_id={table_id} missing Docling TableData"
        )

    num_rows = int(data.num_rows)
    num_cols = int(data.num_cols)
    resolved_header = _resolve_header_row_count(
        data,
        flattened_row_count,
        header_row_count,
    )
    detected_header = _detect_header_row_count(data)
    page_numbers = _table_page_numbers(table)
    cell_page_no = (
        page_numbers[0] if len(page_numbers) == 1 else None
    )

    cells = []
    for index, cell in enumerate(data.table_cells):
        cell_dict = cell_to_dict(
            cell,
            index,
            page_no=cell_page_no,
        )
        flat_start, flat_end = _flattened_span(
            cell,
            resolved_header,
        )
        cell_dict["flattened_row_start"] = flat_start
        cell_dict["flattened_row_end"] = flat_end
        cells.append(cell_dict)

    body_row_count = max(num_rows - resolved_header, 0)
    row_map = [
        {
            "row_index": row_index,
            "grid_row": row_index + resolved_header,
        }
        for row_index in range(body_row_count)
    ]

    return {
        "table_id": table_id,
        "page_numbers": page_numbers,
        "page_ambiguous": len(page_numbers) > 1,
        "num_rows": num_rows,
        "num_cols": num_cols,
        "header_row_count": resolved_header,
        "header_row_count_detected": detected_header,
        "mapping_consistent": (
            detected_header is None
            or detected_header == resolved_header
        ),
        "row_count": body_row_count,
        "columns": list(columns) if columns else [],
        "table_bbox": _table_bbox(table),
        "provenance": table_provenance(table),
        "row_map": row_map,
        "cells": cells,
    }


def parse_config_from_options(pipeline_options) -> dict:
    if pipeline_options is None:
        return {}
    accelerator_options = getattr(
        pipeline_options,
        "accelerator_options",
        None,
    )
    return {
        "do_ocr": getattr(pipeline_options, "do_ocr", None),
        "do_table_structure": getattr(
            pipeline_options,
            "do_table_structure",
            None,
        ),
        "accelerator_device": _enum_value(
            getattr(accelerator_options, "device", None)
        ),
    }


def build_raw_structure(
    raw_tables,
    *,
    pdf_path=None,
    pdf_sha256=None,
    parse_config=None,
    device=None,
    page_range=None,
):
    return {
        "schema": RAW_STRUCTURE_SCHEMA,
        "raw_structure_version": RAW_STRUCTURE_VERSION,
        "created_at": _utc_now(),
        "source": {
            "pdf_path": str(pdf_path) if pdf_path else None,
            "pdf_filename": (
                Path(pdf_path).name if pdf_path else None
            ),
            "pdf_sha256": pdf_sha256,
            "docling_version": _package_version("docling"),
            "docling_core_version": _package_version(
                "docling-core"
            ),
            "docling_ibm_models_version": _package_version(
                "docling-ibm-models"
            ),
            "parse_config": parse_config or {},
            "device": device,
            "page_range": (
                list(page_range)
                if page_range is not None
                else None
            ),
        },
        "offset_semantics": dict(_OFFSET_SEMANTICS),
        "table_count": len(raw_tables),
        "tables": list(raw_tables),
    }


def save_raw_structure(data, path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp.replace(path)
    return path


def load_raw_structure(path) -> dict:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(
            f"raw structure file not found: {path}"
        )
    return json.loads(path.read_text(encoding="utf-8"))
