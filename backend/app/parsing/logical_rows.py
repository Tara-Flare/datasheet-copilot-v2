"""Deterministic logical-row repair for merged PDF table rows.

This module repairs only visual sub-rows that Docling flattened across
conditions. It does not invent values: every fragment is built from a value
that is present in the source table row.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import fitz

from app.schemas.document import TableEntry, TableRowFragment


FOOTNOTE_MARKER_RE = re.compile(r"\((\d+)\)")
NUMERIC_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")
UNIT_TOKEN_RE = re.compile(
    r"^(?:[pnumkKMGTµu]?(?:V|A|Ω|F|H|Hz|s|S|W|C)|%|°C|dB(?:m)?|mV|mA|nA|µA|uA)$"
)
MIN_KEYS = {"min", "minimum"}
TYP_KEYS = {"typ", "typical", "nom", "nominal"}
MAX_KEYS = {"max", "maximum"}


def read_pdf_page_lines(
    pdf_path: str | Path,
    page_no: int,
) -> list[str]:
    with fitz.open(str(pdf_path)) as document:
        if page_no < 1 or page_no > document.page_count:
            return []
        text = document[page_no - 1].get_text("text")
    return [line.strip() for line in text.splitlines() if line.strip()]


def parse_ground_current_groups(lines: list[str]) -> list[dict[str, Any]]:
    """Parse the IGND / IGND-IOUT visual groups from clean PDF page lines."""

    def find(predicate) -> int | None:
        for index, line in enumerate(lines):
            if predicate(line):
                return index
        return None

    ignd_index = find(lambda line: line.strip().upper() == "IGND")
    iout_index = find(lambda line: line.strip().upper() == "IGND/IOUT")
    dropout_index = find(lambda line: line.strip().upper() == "IGND(DO)")
    if None in (ignd_index, iout_index, dropout_index):
        return []
    assert ignd_index is not None
    assert iout_index is not None
    assert dropout_index is not None

    ignd_lines = lines[ignd_index + 2 : iout_index]
    iout_lines = lines[iout_index + 2 : dropout_index]
    groups: list[dict[str, Any]] = []

    base_condition = next(
        (
            line.strip()
            for line in ignd_lines
            if "IOUT" in line.upper() and "=" in line
        ),
        "",
    )
    unit = next(
        (line.strip() for line in ignd_lines if UNIT_TOKEN_RE.fullmatch(line.strip())),
        "",
    )
    blocks: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in ignd_lines:
        text = line.strip()
        if not text:
            continue
        if text.upper().startswith("TJ") and "=" in text:
            current = {"conditions": [base_condition, text], "values": []}
            blocks.append(current)
        elif NUMERIC_RE.fullmatch(text) and current is not None:
            current["values"].append(text)
    for block in blocks:
        if block["values"]:
            block["unit"] = unit
    groups.append({
        "symbol": "IGND",
        "description": "Ground current",
        "blocks": blocks,
    })

    conditions = [
        line.strip()
        for line in iout_lines
        if "IOUT" in line.upper()
        and any(operator in line for operator in ("=", "≤", "≥", "<", ">"))
    ]
    values = [
        line.strip() for line in iout_lines if NUMERIC_RE.fullmatch(line.strip())
    ]
    shared_tj = next(
        (
            line.strip()
            for line in iout_lines
            if line.strip().upper().startswith("TJ") and "=" in line
        ),
        "",
    )
    iout_unit = next(
        (line.strip() for line in iout_lines if UNIT_TOKEN_RE.fullmatch(line.strip())),
        "",
    )
    iout_blocks = []
    for index, condition in enumerate(conditions):
        if index >= len(values):
            break
        block_conditions = [condition]
        if shared_tj:
            block_conditions.append(shared_tj)
        iout_blocks.append({
            "conditions": block_conditions,
            "values": [values[index]],
            "unit": iout_unit,
        })
    groups.append({
        "symbol": "IGND/IOUT",
        "description": "Ground current vs load current",
        "blocks": iout_blocks,
    })
    return groups


def _normalized_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def _clean(value: Any) -> str:
    text = str(value or "").strip()
    return "" if text in {"", "-", "--", "—", "–"} else text


def _value_lookup(
    table: TableEntry,
    ground_rows: set[int],
) -> dict[str, list[tuple[int, str]]]:
    lookup: dict[str, list[tuple[int, str]]] = {}
    for row_index in sorted(ground_rows):
        row = table.rows[row_index]
        for column_index, column in enumerate(table.columns):
            if column_index >= len(row):
                continue
            value = _clean(row[column_index])
            if not value:
                continue
            key = _normalized_key(column)
            if key in MIN_KEYS:
                value_type = "min"
            elif key in TYP_KEYS:
                value_type = "typ"
            elif key in MAX_KEYS:
                value_type = "max"
            else:
                continue
            lookup.setdefault(value, []).append((row_index, value_type))
    return lookup


def _ground_rows(table: TableEntry) -> set[int]:
    rows: set[int] = set()
    active = False
    for row_index, row in enumerate(table.rows):
        first = _clean(row[0]) if row else ""
        upper = first.upper()
        if upper == "IGND":
            active = True
        elif upper == "IGND(DO)":
            break
        if active:
            rows.add(row_index)
    return rows


def _column_indices(table: TableEntry) -> tuple[int | None, int | None, list[int], dict[str, int], int | None]:
    symbol_index = 0 if table.columns else None
    description_index = 1 if len(table.columns) > 1 else None
    condition_indices = [
        index for index, column in enumerate(table.columns)
        if "CONDITION" in column.upper()
    ]
    value_indices: dict[str, int] = {}
    unit_index = None
    for index, column in enumerate(table.columns):
        key = _normalized_key(column)
        if key in MIN_KEYS:
            value_indices["min"] = index
        elif key in TYP_KEYS:
            value_indices["typ"] = index
        elif key in MAX_KEYS:
            value_indices["max"] = index
        elif key in {"unit", "units", "unitofmeasure"}:
            unit_index = index
    return (
        symbol_index,
        description_index,
        condition_indices,
        value_indices,
        unit_index,
    )


def repair_ground_current_fragments(
    pdf_path: str | Path,
    tables: list[TableEntry],
) -> dict[int, int]:
    """Add logical fragments for merged ground-current rows.

    Returns ``{table_id: fragment_count}`` for repaired tables.
    """

    repaired: dict[int, int] = {}
    for table in tables:
        if not table.page_numbers:
            continue
        try:
            lines = read_pdf_page_lines(pdf_path, table.page_numbers[0])
        except Exception:  # noqa: BLE001 - synthetic/injected indexes
            continue
        groups = parse_ground_current_groups(lines)
        if not groups:
            continue
        ground_rows = _ground_rows(table)
        if not ground_rows:
            continue
        lookup = _value_lookup(table, ground_rows)
        (
            symbol_index,
            description_index,
            condition_indices,
            value_indices,
            unit_index,
        ) = _column_indices(table)
        if symbol_index is None or not value_indices:
            continue

        existing = [
            fragment for fragment in table.fragments
            if fragment.row_index not in ground_rows
        ]
        fragments: list[TableRowFragment] = []
        next_index: dict[int, int] = {}
        for group in groups:
            for block in group["blocks"]:
                for value in block["values"]:
                    matches = lookup.get(value) or []
                    if not matches:
                        continue
                    # Prefer a row whose symbol matches the parsed group when
                    # a value appears more than once.
                    source_row, value_type = matches[0]
                    if group["symbol"] == "IGND":
                        preferred = [
                            match for match in matches
                            if _clean(table.rows[match[0]][0]).upper() == "IGND"
                        ]
                        if preferred:
                            source_row, value_type = preferred[0]
                    elif group["symbol"] == "IGND/IOUT":
                        preferred = [
                            match for match in matches
                            if "IOUT" in _clean(table.rows[match[0]][0]).upper()
                        ]
                        if preferred:
                            source_row, value_type = preferred[0]

                    cells = list(table.rows[source_row])
                    if symbol_index is not None and symbol_index < len(cells):
                        cells[symbol_index] = group["symbol"]
                    if (
                        description_index is not None
                        and description_index < len(cells)
                    ):
                        cells[description_index] = group["description"]
                    conditions = block.get("conditions") or []
                    for index, condition in zip(
                        condition_indices,
                        conditions,
                    ):
                        if index < len(cells):
                            cells[index] = condition
                    for condition_index in condition_indices[len(conditions):]:
                        if condition_index < len(cells):
                            cells[condition_index] = ""
                    for value_index in value_indices.values():
                        if value_index < len(cells):
                            cells[value_index] = ""
                    target_index = value_indices.get(value_type)
                    if target_index is not None and target_index < len(cells):
                        cells[target_index] = value
                    if unit_index is not None and unit_index < len(cells):
                        cells[unit_index] = block.get("unit") or ""

                    fragment_index = next_index.get(source_row, 0)
                    next_index[source_row] = fragment_index + 1
                    fragments.append(
                        TableRowFragment(
                            row_index=source_row,
                            fragment_index=fragment_index,
                            cells=cells,
                            source_cell_ids=[],
                        )
                    )
        if not fragments:
            continue
        table.fragments = existing + fragments
        repaired[table.table_id] = len(fragments)
    return repaired
