"""V2-neutral PDF glyph restoration for Docling flat tables.

Only the glyph-recovery subset used by V2 TableParser is copied here. The V1
structure recovery / logical row reconstruction remains untouched in
``app.parsers.structure_recovery``.
"""

from __future__ import annotations

from copy import deepcopy


GLYPH_REPLACEMENTS = {
    "IntDutch801G-Roman": {"\x02": "µ"},
}


def _bbox_center(bbox):
    return (
        (bbox[0] + bbox[2]) / 2.0,
        (bbox[1] + bbox[3]) / 2.0,
    )


def to_topleft(bbox, page_height):
    """Docling bbox -> TOPLEFT page coordinates."""

    if bbox is None:
        return None
    if bbox.get("coord_origin") == "BOTTOMLEFT":
        return (
            float(bbox["l"]),
            page_height - float(bbox["t"]),
            float(bbox["r"]),
            page_height - float(bbox["b"]),
        )
    return (
        float(bbox["l"]),
        float(bbox["t"]),
        float(bbox["r"]),
        float(bbox["b"]),
    )


def line_aware_text(words) -> str:
    """Recover reading order from word boxes by grouping y rows."""

    if not words:
        return ""

    ordered = sorted(
        words,
        key=lambda word: (
            _bbox_center(word["bbox"])[1],
            word["bbox"][0],
        ),
    )
    lines = []
    for word in ordered:
        cy = _bbox_center(word["bbox"])[1]
        if not lines or abs(cy - lines[-1]["cy"]) > 3.0:
            lines.append({"cy": cy, "words": [word]})
        else:
            lines[-1]["words"].append(word)
            lines[-1]["cy"] = sum(
                _bbox_center(item["bbox"])[1]
                for item in lines[-1]["words"]
            ) / len(lines[-1]["words"])

    texts = []
    for line in lines:
        line["words"].sort(key=lambda item: item["bbox"][0])
        texts.append(
            " ".join(item["text"] for item in line["words"])
        )
    return " ".join(texts)


def _restore_encoded_glyphs(page, words):
    """Append private-font glyphs that PyMuPDF word mode drops."""

    try:
        raw = page.get_text("rawdict")
    except Exception:  # pragma: no cover - defensive PDF boundary
        return words

    glyphs = []
    for block in raw.get("blocks", []):
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                mapping = GLYPH_REPLACEMENTS.get(
                    span.get("font") or ""
                )
                if not mapping:
                    continue
                for char in span.get("chars", []):
                    replacement = mapping.get(char.get("c"))
                    if replacement is None:
                        continue
                    bbox = char.get("bbox")
                    if not bbox or len(bbox) != 4:
                        continue
                    glyphs.append((
                        replacement,
                        tuple(float(value) for value in bbox),
                    ))

    for replacement, bbox in glyphs:
        gx0, _, gx1, _ = bbox
        center_y = (bbox[1] + bbox[3]) / 2.0
        best_index = None
        best_dx = None
        for index, word in enumerate(words):
            wx0, wy0, _, wy1 = word["bbox"]
            word_center_y = (wy0 + wy1) / 2.0
            if abs(word_center_y - center_y) > 3.0:
                continue
            dx = wx0 - gx1
            if dx < -2.5 or dx > 3.0:
                continue
            if best_index is None or abs(dx) < abs(best_dx):
                best_index = index
                best_dx = dx

        if best_index is None:
            continue
        word = words[best_index]
        if word["text"].startswith(replacement):
            continue
        words[best_index] = {
            **word,
            "text": replacement + word["text"],
            "glyph_restored": replacement,
            "glyph_bbox": list(bbox),
        }
    return words


def extract_page_words(page):
    """Extract words and restore known private-encoded glyphs."""

    words = [
        {
            "text": word[4],
            "bbox": (
                float(word[0]),
                float(word[1]),
                float(word[2]),
                float(word[3]),
            ),
        }
        for word in page.get_text("words")
    ]
    return _restore_encoded_glyphs(page, words)


_RESTORABLE_GLYPHS = {
    replacement
    for mapping in GLYPH_REPLACEMENTS.values()
    for replacement in mapping.values()
}


def _glyph_only_change(pdf_text, docling_text) -> bool:
    """Accept only same-length token changes explained by restored glyphs."""

    pdf = str(pdf_text or "").strip()
    docling = str(docling_text or "").strip()
    if not pdf or not docling or pdf == docling:
        return False

    pdf_tokens = pdf.split()
    docling_tokens = docling.split()
    if len(pdf_tokens) != len(docling_tokens):
        return False

    changed = False
    for pdf_token, docling_token in zip(
        pdf_tokens,
        docling_tokens,
    ):
        if pdf_token == docling_token:
            continue
        if len(pdf_token) != len(docling_token):
            return False
        differences = [
            (pdf_char, docling_char)
            for pdf_char, docling_char in zip(
                pdf_token,
                docling_token,
            )
            if pdf_char != docling_char
        ]
        if not differences:
            continue
        if any(
            pdf_char not in _RESTORABLE_GLYPHS
            for pdf_char, _ in differences
        ):
            return False
        changed = True
    return changed


def restore_flat_table_glyphs(
    table,
    raw_table,
    *,
    words_by_page,
    page_heights,
):
    """Apply confirmed PDF glyph evidence to copied flat table rows."""

    restored = deepcopy(table)
    rows = restored.get("rows") or []
    header_row_count = int(
        raw_table.get("header_row_count") or 0
    )
    evidence = []

    for cell in raw_table.get("cells", []):
        page_no = cell.get("page_no")
        page_words = words_by_page.get(page_no)
        if page_words is None:
            continue
        bbox = to_topleft(
            cell.get("bbox"),
            page_heights.get(page_no),
        )
        if bbox is None:
            continue

        cell_words = []
        for word in page_words:
            cx, cy = _bbox_center(word["bbox"])
            if (
                bbox[0] - 1.0 <= cx <= bbox[2] + 1.0
                and bbox[1] - 1.0 <= cy <= bbox[3] + 1.0
            ):
                cell_words.append(word)

        if not any(
            word.get("glyph_restored")
            for word in cell_words
        ):
            continue

        pdf_text = line_aware_text(cell_words).strip()
        docling_text = str(cell.get("text") or "").strip()
        if not _glyph_only_change(pdf_text, docling_text):
            continue

        start_row = int(
            cell.get("start_row_offset_idx", 0)
        ) - header_row_count
        end_row = int(
            cell.get("end_row_offset_idx", 0)
        ) - header_row_count
        start_col = int(cell.get("start_col_offset_idx", 0))
        end_col = int(cell.get("end_col_offset_idx", 0))
        updated = []

        for row_index in range(
            max(start_row, 0),
            min(end_row, len(rows)),
        ):
            row = rows[row_index]
            for column_index in range(
                start_col,
                min(end_col, len(row)),
            ):
                current = row[column_index]
                if current is None:
                    continue
                if str(current).strip() != docling_text:
                    continue
                row[column_index] = pdf_text
                updated.append({
                    "row_index": row_index,
                    "column_index": column_index,
                })

        if not updated:
            continue
        evidence.append({
            "cell_id": cell.get("cell_id"),
            "page": page_no,
            "docling_text": docling_text,
            "pdf_text": pdf_text,
            "bbox": [round(value, 2) for value in bbox],
            "updated_cells": updated,
            "glyph_evidence": [
                {
                    "char": word["glyph_restored"],
                    "word": word["text"],
                    "bbox": list(word["glyph_bbox"]),
                }
                for word in cell_words
                if word.get("glyph_restored")
            ],
        })

    return restored, evidence
