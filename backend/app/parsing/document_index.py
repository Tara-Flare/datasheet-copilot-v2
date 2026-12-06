"""Build a traceable V2 DocumentIndex from V1 parsing artifacts."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from statistics import median
from typing import Any

from app.parsing.logical_rows import repair_ground_current_fragments
from app.schemas.document import (
    DocumentIndex,
    FootnoteEntry,
    SectionEntry,
    TableEntry,
    TableRowFragment,
)


SECTION_RE = re.compile(
    r"^(?:\d+(?:\.\d+){0,4})\s+[A-Z][a-z]{2,}[A-Za-z0-9 /&().,'’\-]*$"
)
TABLE_TITLE_RE = re.compile(r"^Table\s+\d+-\d+\.\s*\S.*$")
FOOTNOTE_RE = re.compile(
    r"^(?:Note\s*(\d+)\s*:\s*(.+)|\((\d+)\)\s+(.+)|(\d+)\s*:\s*(.+))$",
    re.IGNORECASE,
)
PART_NUMBER_HEADER_RE = re.compile(r"part\s*number", re.IGNORECASE)
SECTION_KEYWORD_RE = re.compile(
    r"\b(?:"
    r"ABSOLUTE\s+MAXIMUM|"
    r"ELECTRICAL\s+(?:CHARACTERISTICS|SPECIFICATIONS)|"
    r"(?:DC|AC)\s+CHARACTERISTICS|"
    r"OPERATING\s+(?:RATINGS|CONDITIONS)|"
    r"RECOMMENDED\s+OPERATING\s+CONDITIONS|"
    r"TEMPERATURE\s+SPECIFICATIONS|"
    r"THERMAL\s+(?:INFORMATION|RESISTANCE)|"
    r"PIN\s+(?:ASSIGNMENT|DESCRIPTION|CONFIGURATION|FUNCTIONS)|"
    r"ORDERING\s+INFORMATION|"
    r"TYPICAL\s+(?:PERFORMANCE|APPLICATION)|"
    r"FUNCTIONAL\s+BLOCK|"
    r"GENERAL\s+DESCRIPTION|"
    r"PACKAGE\s+(?:MARKING|OUTLINE|INFORMATION|OPTION|MATERIALS)|"
    r"PRODUCT\s+IDENTIFICATION|"
    r"REVISION\s+HISTORY|"
    r"SPECIFICATIONS"
    r")\b",
    re.IGNORECASE,
)
TABLE_HEADER_RE = re.compile(
    r"(?:\bPARAMETER\b.*\b(?:MIN|MAX|UNIT)\b|"
    r"\bTEST\s+CONDITIONS\b.*\b(?:MIN|MAX|UNIT)\b|"
    r"\bMIN\b.*\b(?:TYP|NOM)\b.*\bMAX\b.*\bUNIT\b|"
    r"^VALUE\s+UNIT$)",
    re.IGNORECASE,
)
UNIT_TEXT_RE = re.compile(
    r"^(?:[pnumkKMGTµu]?(?:V|A|Ω|F|H|Hz|s|S|W|C)"
    r"|%|°C|dB(?:m)?|µVRMS|V\s*RMS|mV\s*RMS)$"
)
TJ_LINE_RE = re.compile(r"^T[JA]\s*=", re.IGNORECASE)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _cell(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _table_text(table: TableEntry) -> str:
    parts: list[str] = []
    parts.extend(table.columns)
    for row in table.rows:
        parts.extend(row)
    return " ".join(part for part in parts if part)


def _bbox_for_text(page: dict, text: str) -> list[float] | None:
    needle = text.strip().lower()
    if not needle:
        return None
    for block in page.get("blocks", []):
        block_text = str(block.get("text", "")).strip().lower()
        if needle in block_text:
            bbox = block.get("bbox")
            if isinstance(bbox, list) and len(bbox) == 4:
                return [float(value) for value in bbox]
    return None


def _page_lines(page: dict) -> list[str]:
    return [line.strip() for line in str(page.get("text", "")).splitlines() if line.strip()]


def _heading_text(value: str) -> str:
    return " ".join(str(value or "").split()).strip(" .")


def _is_heading(value: str) -> bool:
    """Recognize generic datasheet section headings, without vendor rules."""

    text = _heading_text(value)
    if not text or len(text) > 90:
        return False
    if "...." in text:
        return False
    if text.casefold().startswith(("note", "table ", "figure ")):
        return False
    if TABLE_HEADER_RE.search(text):
        return False
    if re.search(
        r"\b(?:PART\s*NUMBER|BODY\s*SIZE|PIN\s*#|I/O|VALUE\s*UNIT)\b",
        text,
        flags=re.IGNORECASE,
    ):
        return False
    if re.search(r"\b(?:19|20)\d{2}\b", text):
        return False
    if re.search(r"[•≤≥±]", text):
        return False
    if re.search(
        r"\d+(?:\.\d+)?\s*(?:mV|V|mA|µA|uA|nA|°C|%|Ω|dB|µs|ms)\b",
        text,
        flags=re.IGNORECASE,
    ):
        return False
    if re.search(r"\bRθ|Junction-to-", text):
        return False
    if SECTION_RE.match(text) or TABLE_TITLE_RE.match(text):
        return True
    words = [
        word for word in re.findall(r"[A-Za-z][A-Za-z0-9]+", text)
    ]
    if SECTION_KEYWORD_RE.search(text) and len(words) <= 6:
        return True
    if re.search(r"\b[A-Z]{2,}\d+[A-Z0-9./-]*\b", text):
        return False
    if (
        text == text.upper()
        and 2 <= len(words) <= 12
        and not all(len(word) <= 4 for word in words)
    ):
        return True
    return False


def _block_headings(page: dict) -> list[tuple[int, str, list[float] | None]]:
    headings: list[tuple[int, str, list[float] | None]] = []
    for index, block in enumerate(page.get("blocks", [])):
        block_text = str(block.get("text", ""))
        if not block_text.strip():
            continue
        lines = [line.strip() for line in block_text.splitlines() if line.strip()]
        if not lines:
            continue
        joined = _heading_text(" ".join(lines))
        if _is_heading(joined):
            bbox = block.get("bbox")
            headings.append((
                index,
                joined,
                [float(value) for value in bbox]
                if isinstance(bbox, (list, tuple)) and len(bbox) == 4
                else None,
            ))
    return headings


def _build_sections(pages: list[dict]) -> list[SectionEntry]:
    sections: list[SectionEntry] = []

    for page in pages:
        page_no = int(page["page"])
        blocks = page.get("blocks", [])
        lines = _page_lines(page)
        headings = _block_headings(page) if blocks else []

        if not headings:
            # Fallback for synthetic/plain pages without usable blocks.
            headings = [
                (index, line, None)
                for index, line in enumerate(lines)
                if _is_heading(line)
            ]
        if not headings:
            text = "\n".join(lines)
            if "table of contents" in text.lower():
                continue
            title = lines[0] if lines else f"Page {page_no}"
            sections.append(
                SectionEntry(
                    section_id=f"sec-p{page_no}-1",
                    title=title,
                    page=page_no,
                    text=text,
                    bbox=None,
                    source_hash=_sha256_text(text),
                )
            )
            continue

        for position, (start, title, bbox) in enumerate(headings, start=1):
            next_start = (
                headings[position][0]
                if position < len(headings)
                else len(blocks) if blocks else len(lines)
            )
            if blocks:
                body = [
                    str(block.get("text", ""))
                    for block in blocks[start:next_start]
                    if str(block.get("text", "")).strip()
                ]
            else:
                body = lines[start:next_start]
            text = "\n".join(body)
            sections.append(
                SectionEntry(
                    section_id=f"sec-p{page_no}-{position}",
                    title=title,
                    page=page_no,
                    text=text,
                    bbox=bbox,
                    source_hash=_sha256_text(text),
                )
            )

    return sections


def _section_for_page(sections: list[SectionEntry], page_no: int) -> str | None:
    for section in sections:
        if section.page == page_no:
            return section.section_id
    return None


def _table_top_left_bbox(
    raw_table: dict | None,
    page_height: float,
) -> list[float] | None:
    if not isinstance(raw_table, dict):
        return None
    bbox = raw_table.get("table_bbox")
    if not isinstance(bbox, dict):
        return None
    try:
        left = float(bbox["l"])
        right = float(bbox["r"])
        top = float(bbox["t"])
        bottom = float(bbox["b"])
    except (KeyError, TypeError, ValueError):
        return None
    if str(bbox.get("coord_origin", "")).upper() == "BOTTOMLEFT":
        top = page_height - top
        bottom = page_height - bottom
    return [left, min(top, bottom), right, max(top, bottom)]


def _section_for_table(
    sections: list[SectionEntry],
    table: dict,
    raw_table: dict | None,
    page_heights: dict[int, float],
) -> str | None:
    page_numbers = [
        int(page)
        for page in table.get("page_numbers", [])
        if isinstance(page, int) or str(page).isdigit()
    ]
    if not page_numbers:
        return None
    page_no = page_numbers[0]
    candidates = [
        section
        for section in sections
        if section.page == page_no and section.bbox
    ]
    table_bbox = _table_top_left_bbox(
        raw_table,
        page_heights.get(page_no, 0.0),
    )
    if table_bbox and candidates:
        table_top = table_bbox[1]
        table_left = table_bbox[0]
        table_right = table_bbox[2]
        preceding = [
            section for section in candidates
            if float(section.bbox[1]) <= table_top + 5.0
        ]
        overlapping = [
            section for section in preceding
            if float(section.bbox[2]) > table_left
            and float(section.bbox[0]) < table_right
        ]
        pool = overlapping or preceding
        if pool:
            chosen = max(
                pool,
                key=lambda section: (
                    float(section.bbox[1]),
                    -abs(
                        (
                            float(section.bbox[0])
                            + float(section.bbox[2])
                        )
                        / 2.0
                        - (table_left + table_right) / 2.0
                    ),
                ),
            )
            return chosen.section_id
    return _section_for_page(sections, page_no)


def _extract_variants(tables: list[dict]) -> tuple[str | None, list[str]]:
    for table in tables:
        columns = [_cell(value) for value in table.get("columns", [])]
        part_index = None
        package_index = None

        for index, column in enumerate(columns):
            if PART_NUMBER_HEADER_RE.search(column):
                part_index = index
            if column.upper().strip() == "PACKAGE":
                package_index = index

        if part_index is None:
            continue

        variants: list[str] = []
        for row in table.get("rows", []):
            part = _cell(row[part_index]) if part_index < len(row) else ""
            package = (
                _cell(row[package_index])
                if package_index is not None and package_index < len(row)
                else ""
            )
            if part:
                variants.append(
                    f"{part} / {package}" if package else part
                )

        if variants:
            part_number = variants[0].split(" / ", 1)[0]
            return part_number, variants

    return None, []


def _normalize_text(text: Any) -> str:
    value = str(text or "")
    for source, target in (("–", "-"), ("−", "-"), ("µ", "u"), ("μ", "u")):
        value = value.replace(source, target)
    return re.sub(r"\s+", " ", value).strip()


def _x_clusters(cells: list[dict]) -> list[list[float]]:
    """Cluster left edges so small text offsets stay in one column."""

    positions = sorted({
        float(cell["bbox"]["l"])
        for cell in cells
        if isinstance(cell.get("bbox"), dict)
        and isinstance(cell.get("flattened_row_start"), int)
    })
    clusters: list[list[float]] = []
    for position in positions:
        if not clusters or position - clusters[-1][-1] > 5.0:
            clusters.append([position])
        else:
            clusters[-1].append(position)
    return clusters


def _apply_merged_cell_values(
    columns: list[str],
    rows: list[list[str]],
    raw_table: dict | None,
    page_blocks: dict[int, list[dict]],
    unit_cell_ids: dict[int, int] | None = None,
) -> None:
    """Recover values that V1 flattened onto a single row of a merged cell.

    Docling reports a merged UNIT cell and a vertically centered TJ condition
    once, but the flattened rows leave most of the block blank. The raw PDF
    structure still carries the row spans and page geometry, so a value is
    propagated only inside the same parameter block and only when it is
    unambiguous. This prevents inventing a unit across unrelated parameters.
    """

    if not isinstance(raw_table, dict) or not rows:
        return

    cells = [
        cell
        for cell in raw_table.get("cells", [])
        if isinstance(cell, dict) and isinstance(cell.get("bbox"), dict)
    ]
    if not cells:
        return

    parameter_columns = [
        index
        for index, name in enumerate(columns)
        if "PARAMETER" in name.upper() or "SYMBOL" in name.upper()
    ]
    if not parameter_columns:
        return

    clusters = _x_clusters(cells)
    if len(clusters) < len(parameter_columns):
        return
    parameter_cutoff = max(clusters[len(parameter_columns) - 1]) + 2.0

    spans: list[tuple[int, int]] = []
    for cell in cells:
        start = cell.get("flattened_row_start")
        end = cell.get("flattened_row_end")
        if not isinstance(start, int) or not isinstance(end, int):
            continue
        if float(cell["bbox"]["l"]) <= parameter_cutoff:
            spans.append((start, end))
    if not spans:
        return

    spans.sort()
    blocks: list[list[int]] = []
    for start, end in spans:
        # Adjacent but non-overlapping spans are different parameters.
        if not blocks or start >= blocks[-1][1]:
            blocks.append([start, end])
        else:
            blocks[-1][1] = max(blocks[-1][1], end)

    unit_column = next(
        (
            index
            for index, name in enumerate(columns)
            if re.sub(r"[^A-Z]", "", name.upper()) in {"UNIT", "UNITS"}
        ),
        None,
    )
    condition_columns = [
        index
        for index, name in enumerate(columns)
        if "CONDITION" in name.upper()
    ]

    min_x = min(float(cell["bbox"]["l"]) for cell in cells)
    max_x = max(float(cell["bbox"]["r"]) for cell in cells)
    unit_x_cutoff = min_x + 0.75 * (max_x - min_x)

    unit_cells: list[tuple[int, int, str, str, int | None]] = []
    for cell in cells:
        text = _cell(cell.get("text"))
        if not text or not UNIT_TEXT_RE.match(text):
            continue
        if float(cell["bbox"]["l"]) < unit_x_cutoff:
            continue
        start = cell.get("flattened_row_start")
        end = cell.get("flattened_row_end")
        if isinstance(start, int) and isinstance(end, int):
            unit_cells.append(
                (
                    start,
                    end,
                    text,
                    _normalize_text(text),
                    cell.get("cell_id"),
                )
            )

    annotations: list[tuple[str, float]] = []
    for page_no in raw_table.get("page_numbers", []):
        for block in page_blocks.get(int(page_no), []):
            text = str(block.get("text", "")).strip()
            if "\n" in text or not TJ_LINE_RE.match(text):
                continue
            bbox = block.get("bbox")
            if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
                continue
            annotations.append(
                (
                    _normalize_text(text),
                    (float(bbox[1]) + float(bbox[3])) / 2.0,
                )
            )

    for block_start, block_end in blocks:
        block_rows = range(max(0, block_start), min(len(rows), block_end))
        if not block_rows:
            continue

        row_y: dict[int, float] = {}
        for row_index in block_rows:
            centers = []
            for cell in cells:
                start = cell.get("flattened_row_start")
                end = cell.get("flattened_row_end")
                if not isinstance(start, int) or not isinstance(end, int):
                    continue
                if not (start <= row_index < end) or end - start != 1:
                    continue
                if float(cell["bbox"]["l"]) <= parameter_cutoff:
                    continue
                centers.append(
                    (float(cell["bbox"]["t"]) + float(cell["bbox"]["b"]))
                    / 2.0
                )
            if centers:
                row_y[row_index] = median(centers)

        block_units = [
            (start, end, display, normalized, cell_id)
            for start, end, display, normalized, cell_id in unit_cells
            if not (end <= block_start or start >= block_end)
        ]
        normalized_units = {
            normalized for _, _, _, normalized, _ in block_units
        }
        if unit_column is not None and len(normalized_units) == 1:
            unit = block_units[0][2]
            unit_cell_id = block_units[0][4]
            for row_index in block_rows:
                if (
                    unit_cell_ids is not None
                    and isinstance(unit_cell_id, int)
                ):
                    unit_cell_ids[row_index] = unit_cell_id
                row = rows[row_index]
                if unit_column < len(row) and not row[unit_column]:
                    row[unit_column] = unit

        if not condition_columns or not row_y or not annotations:
            continue

        y_min = min(row_y.values()) - 10.0
        y_max = max(row_y.values()) + 10.0
        block_annotations = [
            (text, y)
            for text, y in annotations
            if y_min <= y <= y_max
        ]
        if not block_annotations:
            continue

        for row_index, y in row_y.items():
            annotation = min(
                block_annotations,
                key=lambda item: abs(y - item[1]),
            )[0]
            row = rows[row_index]
            existing_conditions = " ".join(
                row[index]
                for index in condition_columns
                if index < len(row)
            )
            if _normalize_text(annotation) in _normalize_text(
                existing_conditions
            ):
                continue

            target = next(
                (
                    index
                    for index in condition_columns
                    if index < len(row) and not row[index]
                ),
                None,
            )
            if target is not None:
                row[target] = annotation
            elif condition_columns:
                row[condition_columns[0]] = (
                    annotation + "; " + row[condition_columns[0]]
                )


NUMERIC_VALUE_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")


def _load_page_words(
    pdf_path: Path,
    raw_structure: dict | None,
) -> dict[int, list[tuple[float, float, float, float, str]]]:
    """Load PyMuPDF word boxes for pages that have raw table cells."""

    if not isinstance(raw_structure, dict):
        return {}

    page_numbers = set()
    for table in raw_structure.get("tables", []):
        for page in table.get("page_numbers", []):
            try:
                page_numbers.add(int(page))
            except (TypeError, ValueError):
                continue

    if not page_numbers:
        return {}

    try:
        import fitz
    except Exception:  # noqa: BLE001 - optional extraction aid
        return {}

    words: dict[int, list[tuple[float, float, float, float, str]]] = {}
    try:
        with fitz.open(str(pdf_path)) as document:
            for page_no in sorted(page_numbers):
                if page_no < 1 or page_no > document.page_count:
                    continue
                page = document[page_no - 1]
                words[page_no] = [
                    (
                        float(x0),
                        float(y0),
                        float(x1),
                        float(y1),
                        str(text),
                    )
                    for x0, y0, x1, y1, text, *_ in page.get_text("words")
                ]
    except Exception:  # noqa: BLE001 - optional extraction aid
        return {}

    return words


def _words_to_lines(
    words: list[tuple[float, float, float, float, str]],
    bbox: dict | None,
    *,
    padding: float = 1.0,
    tolerance: float = 3.0,
) -> list[tuple[str, float]]:
    """Group page words inside one cell bbox into visual lines."""

    if not isinstance(bbox, dict):
        return []

    left = float(bbox["l"]) - padding
    right = float(bbox["r"]) + padding
    top = float(bbox["t"]) - padding
    bottom = float(bbox["b"]) + padding

    selected = []
    for x0, y0, x1, y1, text in words:
        center_x = (x0 + x1) / 2.0
        center_y = (y0 + y1) / 2.0
        if left <= center_x <= right and top <= center_y <= bottom:
            selected.append((x0, center_y, text))

    if not selected:
        return []

    selected.sort(key=lambda item: (item[1], item[0]))
    grouped: list[dict] = []
    for x0, center_y, text in selected:
        if not grouped or abs(center_y - grouped[-1]["y"]) > tolerance:
            grouped.append({
                "y": center_y,
                "words": [(x0, text)],
            })
        else:
            grouped[-1]["words"].append((x0, text))
            grouped[-1]["y"] = (
                grouped[-1]["y"] + center_y
            ) / 2.0

    return [
        (
            " ".join(word for _, word in sorted(group["words"])),
            group["y"],
        )
        for group in grouped
    ]


def _raw_cell_for_row_text(
    cells: list[dict],
    row_index: int,
    text: str,
) -> dict | None:
    """Find the one raw cell that owns this row cell's exact text."""

    wanted = _cell(text)
    if not wanted:
        return None

    matches = []
    for cell in cells:
        start = cell.get("flattened_row_start")
        end = cell.get("flattened_row_end")
        if not isinstance(start, int) or not isinstance(end, int):
            continue
        if not (start <= row_index < end):
            continue
        if _cell(cell.get("text")) != wanted:
            continue
        if not isinstance(cell.get("bbox"), dict):
            continue
        matches.append(cell)

    return matches[0] if len(matches) == 1 else None


def _is_condition_fragment(text: str) -> bool:
    upper = text.upper()
    return "VOUT" in upper and any(
        operator in text for operator in ("≤", "<", ">", "=")
    )


def _build_row_fragments(
    columns: list[str],
    rows: list[list[str]],
    raw_table: dict | None,
    page_words: dict[int, list[tuple[float, float, float, float, str]]],
    unit_cell_ids: dict[int, int] | None = None,
) -> list[TableRowFragment]:
    """Split a flattened row only when PDF word geometry is unambiguous.

    The trigger is generic: one condition cell and one value cell each contain
    multiple visual lines, the value lines are all numeric, the line counts
    match, and each condition/value line has a unique vertical partner.
    Otherwise the physical row is left untouched.
    """

    if not isinstance(raw_table, dict) or not rows or not page_words:
        return []

    cells = [
        cell
        for cell in raw_table.get("cells", [])
        if isinstance(cell, dict) and isinstance(cell.get("bbox"), dict)
    ]
    if not cells:
        return []

    words: list[tuple[float, float, float, float, str]] = []
    for page_no in raw_table.get("page_numbers", []):
        try:
            words = page_words.get(int(page_no), [])
        except (TypeError, ValueError):
            words = []
        if words:
            break
    if not words:
        return []

    condition_columns = [
        index
        for index, name in enumerate(columns)
        if "CONDITION" in name.upper()
    ]
    value_columns = [
        index
        for index, name in enumerate(columns)
        if re.search(
            r"\b(min|typ|max|nom|minimum|maximum|typical|nominal)\b",
            name,
            re.IGNORECASE,
        )
    ]
    if not condition_columns or not value_columns:
        return []

    fragments: list[TableRowFragment] = []

    for row_index, row in enumerate(rows):
        multi_conditions = []
        for index in condition_columns:
            if index >= len(row) or not row[index].strip():
                continue
            cell = _raw_cell_for_row_text(
                cells,
                row_index,
                row[index],
            )
            if cell is None:
                continue
            lines = _words_to_lines(words, cell.get("bbox"))
            if len(lines) > 1 and all(
                _is_condition_fragment(text) for text, _ in lines
            ):
                multi_conditions.append(
                    (index, lines, cell.get("cell_id"))
                )

        multi_values = []
        for index in value_columns:
            if index >= len(row) or not row[index].strip():
                continue
            cell = _raw_cell_for_row_text(
                cells,
                row_index,
                row[index],
            )
            if cell is None:
                continue
            lines = _words_to_lines(words, cell.get("bbox"))
            if len(lines) > 1 and all(
                NUMERIC_VALUE_RE.match(text) for text, _ in lines
            ):
                multi_values.append(
                    (index, lines, cell.get("cell_id"))
                )

        # More than one multi-line condition/value cell is ambiguous.
        if len(multi_conditions) != 1 or len(multi_values) != 1:
            continue

        condition_index, condition_lines, condition_cell_id = (
            multi_conditions[0]
        )
        value_index, value_lines, value_cell_id = multi_values[0]

        if (
            len(condition_lines) != len(value_lines)
            or len(condition_lines) < 2
        ):
            continue

        pairs: list[tuple[str, str]] = []
        used_values: set[int] = set()
        for condition_text, condition_y in condition_lines:
            matches = [
                (index, value_text)
                for index, (value_text, value_y) in enumerate(value_lines)
                if index not in used_values
                and abs(condition_y - value_y) <= 4.0
            ]
            if len(matches) != 1:
                break
            value_position, value_text = matches[0]
            used_values.add(value_position)
            pairs.append((condition_text, value_text))

        if len(pairs) != len(condition_lines):
            continue

        source_cell_ids = sorted({
            cell_id
            for cell_id in (
                condition_cell_id,
                value_cell_id,
                (unit_cell_ids or {}).get(row_index),
            )
            if isinstance(cell_id, int)
        })
        if not source_cell_ids:
            continue

        for fragment_index, (condition_text, value_text) in enumerate(
            pairs
        ):
            fragment_cells = list(row)
            fragment_cells[condition_index] = condition_text
            fragment_cells[value_index] = value_text
            fragments.append(
                TableRowFragment(
                    row_index=row_index,
                    fragment_index=fragment_index,
                    cells=fragment_cells,
                    source_cell_ids=source_cell_ids,
                )
            )

    return fragments


def _table_entries(
    tables: list[dict],
    sections: list[SectionEntry],
    raw_structure: dict | None,
    pages: list[dict] | None = None,
    page_words: dict[int, list[tuple[float, float, float, float, str]]] | None = None,
) -> list[TableEntry]:
    raw_ids = set()
    raw_by_id: dict[int, dict] = {}
    if isinstance(raw_structure, dict):
        for table in raw_structure.get("tables", []):
            table_id = table.get("table_id")
            if isinstance(table_id, int):
                raw_ids.add(table_id)
                raw_by_id[table_id] = table

    page_blocks = {
        int(page["page"]): page.get("blocks", [])
        for page in (pages or [])
        if str(page.get("page", "")).isdigit()
    }
    page_heights = {
        int(page["page"]): float(page.get("height") or 0.0)
        for page in (pages or [])
        if str(page.get("page", "")).isdigit()
    }

    entries: list[TableEntry] = []

    for table in tables:
        table_id = table.get("table_id")
        if not isinstance(table_id, int):
            continue

        page_numbers = [
            int(page)
            for page in table.get("page_numbers", [])
            if isinstance(page, int) or str(page).isdigit()
        ]
        columns = [_cell(value) for value in table.get("columns", [])]
        rows = [
            [_cell(value) for value in row]
            for row in table.get("rows", [])
            if isinstance(row, list)
        ]
        unit_cell_ids: dict[int, int] = {}
        _apply_merged_cell_values(
            columns,
            rows,
            raw_by_id.get(table_id),
            page_blocks,
            unit_cell_ids,
        )
        fragments = _build_row_fragments(
            columns,
            rows,
            raw_by_id.get(table_id),
            page_words or {},
            unit_cell_ids,
        )
        payload = json.dumps(
            {
                "columns": columns,
                "rows": rows,
                "fragments": [
                    fragment.model_dump() for fragment in fragments
                ],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        section_id = _section_for_table(
            sections,
            table,
            raw_by_id.get(table_id),
            page_heights,
        )
        entries.append(
            TableEntry(
                table_id=table_id,
                page_numbers=page_numbers,
                section_id=section_id,
                columns=columns,
                rows=rows,
                fragments=fragments,
                row_count=len(rows),
                column_count=len(columns),
                source_hash=_sha256_text(payload),
                raw_table_available=table_id in raw_ids,
            )
        )

    return sorted(entries, key=lambda item: item.table_id)


def _is_footer_line(text: str) -> bool:
    lowered = str(text or "").casefold()
    return any(
        marker in lowered
        for marker in (
            "submit documentation",
            "product folder links",
            "copyright",
            "rev.",
            "www.",
            "ds2000",
        )
    ) or bool(re.search(r"\bpage\s*\d+\b", lowered))


def _is_footnote_boundary(text: str) -> bool:
    line = str(text or "").strip()
    if not line:
        return True
    if SECTION_RE.match(line) or TABLE_TITLE_RE.match(line):
        return True
    words = re.findall(r"[A-Za-z][A-Za-z0-9]+", line)
    if SECTION_KEYWORD_RE.search(line) and len(words) <= 8:
        return True
    if line == line.upper() and 1 <= len(words) <= 8:
        return True
    if re.match(
        r"^(?:PARAMETER|SYMBOL|MIN|MAX|TYP|UNIT|PIN\b)",
        line,
        flags=re.IGNORECASE,
    ):
        return True
    return False


def _extract_footnotes(pages: list[dict]) -> list[FootnoteEntry]:
    footnotes: list[FootnoteEntry] = []

    for page in pages:
        page_no = int(page["page"])
        lines = _page_lines(page)
        index = 0
        while index < len(lines):
            match = FOOTNOTE_RE.match(lines[index])
            if not match:
                index += 1
                continue
            number = (
                match.group(1)
                or match.group(3)
                or match.group(5)
            )
            marker = f"({number})"
            parts = [lines[index].strip()]
            index += 1
            while index < len(lines):
                next_line = lines[index].strip()
                if (
                    FOOTNOTE_RE.match(next_line)
                    or _is_footer_line(next_line)
                    or _is_footnote_boundary(next_line)
                ):
                    break
                parts.append(next_line)
                index += 1
            text = " ".join(parts)
            footnotes.append(
                FootnoteEntry(
                    footnote_id=f"fn-p{page_no}-{number}",
                    marker=marker,
                    page=page_no,
                    text=text,
                    source_hash=_sha256_text(text),
                )
            )

    return footnotes


def _assign_footnotes_to_tables(
    footnotes: list[FootnoteEntry],
    tables: list[TableEntry],
) -> None:
    by_marker: dict[str, list[FootnoteEntry]] = {}
    for footnote in footnotes:
        by_marker.setdefault(footnote.marker, []).append(footnote)

    known_markers = set(by_marker)
    for table in tables:
        text = _table_text(table)
        marker_numbers = {
            match.group(1)
            for match in re.finditer(r"\((\d+)\)", text)
        }
        marker_numbers |= {
            match.group(1)
            for match in re.finditer(
                r"\bNote\s*(\d+)\b",
                text,
                flags=re.IGNORECASE,
            )
        }
        parameter_columns = [
            index
            for index, column in enumerate(table.columns)
            if any(
                token in column.upper()
                for token in ("PARAMETER", "SYMBOL", "DESCRIPTION")
            )
        ]
        for row in table.rows:
            for index in parameter_columns:
                if index >= len(row):
                    continue
                match = re.search(r"\s+(\d{1,2})$", row[index])
                if match:
                    marker_numbers.add(match.group(1))
        markers = {
            f"({number})"
            for number in marker_numbers
            if f"({number})" in known_markers
        }
        table_page = min(table.page_numbers) if table.page_numbers else 0

        for marker in markers:
            candidates = [
                footnote
                for footnote in by_marker.get(marker, [])
                if footnote.page >= table_page
            ]
            if not candidates:
                continue

            # Prefer the nearest note page at or after the table page,
            # not a same-marker note from another section later in the PDF.
            footnote = min(
                candidates,
                key=lambda item: (item.page, item.footnote_id),
            )
            footnote.table_ids.append(table.table_id)

        table.footnote_markers = sorted(markers)


def _load_tables_from_docling(pdf_path: Path) -> list[dict]:
    # Lazy import keeps cached-artifact tests free of Docling initialization.
    from app.parsers.table_parser import TableParser

    return TableParser().parse(str(pdf_path))["tables"]


def build_document_index(
    pdf_path: str | Path,
    *,
    tables: list[dict] | None = None,
    raw_structure: dict | None = None,
    pdf_parser=None,
) -> DocumentIndex:
    """Build an index from a real PDF and optional existing V1 artifacts."""

    path = Path(pdf_path)

    if not path.is_file():
        raise FileNotFoundError(f"PDF not found: {path}")

    if pdf_parser is None:
        from app.parsers.pdf_parser import PDFParser

        pdf_parser = PDFParser()

    pdf_document = pdf_parser.parse(str(path))

    if tables is None:
        from app.parsing.docling_env import (
            configure_docling_environment,
        )

        configure_docling_environment()
        tables = _load_tables_from_docling(path)

    pages = pdf_document.get("pages", [])
    sections = _build_sections(pages)
    page_words = _load_page_words(path, raw_structure)
    table_entries = _table_entries(
        tables,
        sections,
        raw_structure,
        pages,
        page_words,
    )
    footnotes = _extract_footnotes(pdf_document.get("pages", []))
    _assign_footnotes_to_tables(footnotes, table_entries)
    repair_ground_current_fragments(path, table_entries)

    # Populate table ids on sections after tables are known.
    table_ids_by_section: dict[str, list[int]] = {}
    for table in table_entries:
        if table.section_id:
            table_ids_by_section.setdefault(table.section_id, []).append(
                table.table_id
            )
    for section in sections:
        section.table_ids = sorted(
            table_ids_by_section.get(section.section_id, [])
        )

    part_number, variants = _extract_variants(tables)
    if not part_number:
        part_number = path.stem

    pdf_sha256 = _sha256_file(path)
    document_id = f"doc_{pdf_sha256[:16]}"
    raw_source = (
        raw_structure.get("source", {})
        if isinstance(raw_structure, dict)
        else {}
    )
    pdf_ingest_version = raw_source.get("ingest_version")
    pdf_parse_config = raw_source.get("parse_config") or {}
    source_hash = _sha256_text(
        json.dumps(
            {
                "document_id": document_id,
                "pdf_sha256": pdf_sha256,
                "sections": [section.model_dump() for section in sections],
                "tables": [table.model_dump() for table in table_entries],
                "footnotes": [note.model_dump() for note in footnotes],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )

    return DocumentIndex(
        document_id=document_id,
        filename=path.name,
        pdf_sha256=pdf_sha256,
        part_number=part_number,
        variants=variants,
        page_count=int(pdf_document.get("page_count", 0)),
        sections=sections,
        tables=table_entries,
        footnotes=footnotes,
        source_hash=source_hash,
        pdf_ingest_version=pdf_ingest_version,
        pdf_parse_config=pdf_parse_config,
    )


def load_json_artifact(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def build_index_and_evidence(
    pdf_path: str | Path,
    *,
    tables: list[dict] | None = None,
    raw_structure: dict | None = None,
    pdf_parser=None,
):
    from app.parsing.evidence_store import EvidenceStore

    index = build_document_index(
        pdf_path,
        tables=tables,
        raw_structure=raw_structure,
        pdf_parser=pdf_parser,
    )
    return index, EvidenceStore(index, raw_structure=raw_structure)
