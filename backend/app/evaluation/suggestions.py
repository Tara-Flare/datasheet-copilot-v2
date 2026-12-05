"""Apply source-review suggestions to the TPS7A02 annotation package.

This module repairs logical evidence that the PDF table parser merged across
visual rows, binds footnotes only where their markers occur, separates table
default conditions from row overrides, and writes an updated review package.

It does not confirm, reject or freeze any Gold record.
"""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import fitz

from app.evaluation.annotation import (
    _html_table,
    _sanitize_stem,
    _write_csv,
    build_annotation_rows,
)
from app.evaluation.evidence_rules import (
    applicable_footnotes,
    footnote_condition_clauses,
    parse_ground_current_groups,
    parse_table_defaults,
    resolve_conditions,
    split_condition_text,
)
from app.evaluation.normalization import normalize_condition_text
from app.parsing.pdf_ingest import PdfIngestService
from app.schemas.document import EvidenceRef


INCLUDE_DECISIONS = {"RECOMMEND_INCLUDE", "BLOCK_EVIDENCE_REPAIR"}
MAX_FIELD_KEYS = {"max", "maximum"}
TYP_FIELD_KEYS = {"typ", "typical", "nom", "nominal"}
MIN_FIELD_KEYS = {"min", "minimum"}
UNIT_FIELD_KEYS = {"unit", "units", "unitofmeasure"}
EMPTY_VALUE_TOKENS = {"", "-", "--", "—", "–", "n/a", "na"}


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalized_key(value: Any) -> str:
    import re

    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def _clean_value(value: Any) -> str:
    text = str(value or "").strip()
    if text.casefold() in EMPTY_VALUE_TOKENS:
        return ""
    return text


def load_review_suggestions(path: str | Path) -> list[dict[str, Any]]:
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def read_pdf_page_lines(
    pdf_path: str | Path,
    page_no: int,
) -> list[str]:
    with fitz.open(str(pdf_path)) as document:
        if page_no < 1 or page_no > document.page_count:
            return []
        text = document[page_no - 1].get_text("text")
    return [line.strip() for line in text.splitlines() if line.strip()]


def _value_type_for(
    value: str,
    *,
    row_indices: set[int],
    store,
    table_id: int,
) -> tuple[int | None, str | None]:
    for row_index in sorted(row_indices):
        try:
            evidence = store.get(f"ev-t{table_id}-r{row_index}")
        except Exception:  # noqa: BLE001 - evidence boundary
            continue
        for key, raw_value in (evidence.raw_fields or {}).items():
            if _clean_value(raw_value) != value:
                continue
            normalized = _normalized_key(key)
            if normalized in MIN_FIELD_KEYS:
                return row_index, "min"
            if normalized in TYP_FIELD_KEYS:
                return row_index, "typ"
            if normalized in MAX_FIELD_KEYS:
                return row_index, "max"
    return None, None


def _repaired_ref(
    *,
    document_id: str,
    part_number: str | None,
    page: int,
    table_id: int,
    source_row: int,
    logical_index: int,
    symbol: str,
    description: str,
    conditions: list[str],
    value: str,
    value_type: str,
    unit: str,
    source_cell_ids: list[int],
) -> EvidenceRef:
    cells = [symbol, description, *conditions, "", "", "", unit]
    offset = {"min": 4, "typ": 5, "max": 6}.get(value_type, 5)
    cells[offset] = value
    text = " | ".join(cell for cell in cells if cell)
    logical_id = f"r{source_row}-logical-{logical_index}"
    source_hash = _sha256_text(
        "\x1f".join(cells) + f"|{table_id}|{logical_id}"
    )
    raw_fields = {
        "PARAMETER": symbol,
        "PARAMETER#1": description,
        "TEST CONDITIONS": conditions[0] if conditions else "",
        "TEST CONDITIONS#3": conditions[1] if len(conditions) > 1 else "",
        "MIN": value if value_type == "min" else "",
        "TYP": value if value_type == "typ" else "",
        "MAX": value if value_type == "max" else "",
        "UNIT": unit,
    }
    return EvidenceRef(
        evidence_id=f"ev-t{table_id}-{logical_id}",
        document_id=document_id,
        kind="table_row",
        page=page,
        page_numbers=[page],
        table_id=table_id,
        row_index=source_row,
        fragment_index=None,
        cell_ids=source_cell_ids,
        text=text,
        source_hash=source_hash,
        part_number=part_number,
        raw_fields=raw_fields,
        parameter_name=f"{symbol} | {description}",
        raw_value=f"{value_type.upper()}={value}",
        raw_unit=unit,
        test_conditions=" | ".join(conditions),
    )


def repair_ground_current_group(
    *,
    pdf_path: str | Path,
    page_no: int,
    table_id: int,
    document_id: str,
    part_number: str | None,
    store,
    page_lines: list[str],
) -> list[dict[str, Any]]:
    groups = parse_ground_current_groups(page_lines)
    records: list[dict[str, Any]] = []
    logical_counter: dict[int, int] = defaultdict(int)

    table = store.document_index.get_table(table_id)
    if table is None:
        return []
    ground_rows: set[int] = set()
    in_ground_group = False
    for row_index in range(len(table.rows)):
        try:
            evidence = store.get(f"ev-t{table_id}-r{row_index}")
        except Exception:  # noqa: BLE001 - evidence boundary
            continue
        parameter = str(evidence.parameter_name or "").upper()
        if parameter.startswith("IGND") and not parameter.startswith("IGND(DO)"):
            in_ground_group = True
        elif parameter.startswith("IGND(DO)"):
            break
        if in_ground_group:
            ground_rows.add(row_index)

    fragment_by_key: dict[tuple[int, str, str], Any] = {}
    for row_index in sorted(ground_rows):
        for fragment in table.fragments_for_row(row_index):
            try:
                fragment_evidence = store.get(
                    f"ev-t{table_id}-r{row_index}"
                    f"-f{fragment.fragment_index}"
                )
            except Exception:  # noqa: BLE001 - evidence boundary
                continue
            for key, raw_value in (
                fragment_evidence.raw_fields or {}
            ).items():
                value = _clean_value(raw_value)
                if not value:
                    continue
                normalized = _normalized_key(key)
                if normalized in MIN_FIELD_KEYS:
                    value_type = "min"
                elif normalized in TYP_FIELD_KEYS:
                    value_type = "typ"
                elif normalized in MAX_FIELD_KEYS:
                    value_type = "max"
                else:
                    continue
                fragment_by_key[
                    (row_index, value, value_type)
                ] = fragment_evidence

    for group in groups:
        symbol = group["symbol"]
        row_indices = ground_rows
        for block in group["blocks"]:
            for value in block["values"]:
                source_row, value_type = _value_type_for(
                    value,
                    row_indices=row_indices,
                    store=store,
                    table_id=table_id,
                )
                if source_row is None or value_type is None:
                    continue
                unit = block.get("unit") or ""
                conditions = list(block.get("conditions") or [])
                original = store.get(f"ev-t{table_id}-r{source_row}")
                formal = fragment_by_key.get(
                    (source_row, value, value_type)
                )
                if formal is not None:
                    evidence = formal
                    status = "logical_fragment"
                    supersedes = [original.evidence_id]
                else:
                    index = logical_counter[source_row]
                    logical_counter[source_row] += 1
                    evidence = _repaired_ref(
                        document_id=document_id,
                        part_number=part_number,
                        page=page_no,
                        table_id=table_id,
                        source_row=source_row,
                        logical_index=index,
                        symbol=symbol,
                        description=group["description"],
                        conditions=conditions,
                        value=value,
                        value_type=value_type,
                        unit=unit,
                        source_cell_ids=list(original.cell_ids),
                    )
                    status = "repaired"
                    supersedes = [original.evidence_id]
                records.append({
                    "symbol": symbol,
                    "description": group["description"],
                    "parameter_identity": (
                        "quiescent_current"
                        if symbol == "IGND"
                        else "loaded_ground_current"
                    ),
                    "evaluation_eligible": symbol == "IGND",
                    "source_row": source_row,
                    "value": value,
                    "value_type": value_type,
                    "unit": unit,
                    "conditions": conditions,
                    "evidence_id": evidence.evidence_id,
                    "source_hash": evidence.source_hash,
                    "evidence_status": status,
                    "text": evidence.text,
                    "supersedes": supersedes,
                })
    return records


def _suggestion_index(
    suggestions: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    index: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in suggestions:
        index[str(row.get("annotation_id") or "")].append(row)
    return index


def _conditions_for_record(
    *,
    proposed_conditions: str | None,
    original_conditions: str | None,
    table_defaults: list[str],
    source_text: str,
    footnotes: list[Any],
) -> dict[str, Any]:
    row_conditions = split_condition_text(proposed_conditions)
    raw_row_conditions = split_condition_text(original_conditions)
    applicable = applicable_footnotes(
        f"{source_text} {proposed_conditions or ''}",
        footnotes,
    )
    footnote_conditions: list[str] = []
    for note in applicable:
        footnote_conditions.extend(
            footnote_condition_clauses(getattr(note, "text", ""))
        )
    resolved = resolve_conditions(
        table_defaults,
        row_conditions,
        footnote_conditions,
    )
    return {
        "row_conditions": row_conditions,
        "raw_row_conditions": raw_row_conditions,
        "footnote_evidence_ids": [
            note.evidence_id for note in applicable
        ],
        "footnote_texts": [note.text for note in applicable],
        "footnote_conditions": footnote_conditions,
        **resolved,
    }


def build_suggestion_package(
    pdf_path: str | Path,
    suggestions_path: str | Path,
    output_dir: str | Path,
    *,
    cache_dir: str | Path | None = None,
    document_id: str | None = None,
    split: str = "development",
) -> dict[str, Any]:
    service = PdfIngestService(cache_dir=cache_dir)
    ingest = service.ingest(pdf_path)
    index = ingest.index
    store = ingest.evidence_store
    resolved_document_id = document_id or index.document_id
    suggestions = load_review_suggestions(suggestions_path)
    by_annotation = _suggestion_index(suggestions)

    table = None
    for candidate_table in index.tables:
        first_column = " ".join(
            str(row[0]).strip().upper()
            for row in candidate_table.rows
            if row and str(row[0]).strip()
        )
        if "IGND" in first_column and "IGND(DO)" in first_column:
            table = candidate_table
            break
    if table is None:
        raise ValueError("ground-current table not found")
    table_id = table.table_id
    section = index.get_section(table.section_id) if table.section_id else None
    if section is None:
        raise ValueError("ground-current table section not found")
    page_no = table.page_numbers[0] if table.page_numbers else 1
    lines = read_pdf_page_lines(pdf_path, page_no)
    defaults = parse_table_defaults(lines)["conditions"]
    defaults_cache: dict[tuple[int | None, int], list[str]] = {
        (9, page_no): defaults,
    }

    def _tj_default(table_id: int | None) -> str | None:
        if table_id is None:
            return None
        source_table = index.get_table(table_id)
        if source_table is None:
            return None
        for row_index in range(len(source_table.rows)):
            try:
                evidence = store.get(f"ev-t{table_id}-r{row_index}")
            except Exception:  # noqa: BLE001 - evidence boundary
                continue
            parameter = str(evidence.parameter_name or "")
            if not parameter.upper().startswith("TJ"):
                continue
            fields = {
                _normalized_key(key): _clean_value(value)
                for key, value in (evidence.raw_fields or {}).items()
            }
            minimum = fields.get("min") or fields.get("minimum")
            maximum = fields.get("max") or fields.get("maximum")
            unit = fields.get("unit") or fields.get("units") or ""
            if minimum and maximum:
                return f"TJ = {minimum}{unit} to {maximum}{unit}"
        return None

    def defaults_for_table(
        table_id: int | None,
        page: int | None,
    ) -> list[str]:
        key = (table_id, page or 0)
        if key not in defaults_cache:
            conditions = parse_table_defaults(
                read_pdf_page_lines(pdf_path, page or 0)
            )["conditions"] if page else []
            tj_default = _tj_default(table_id)
            if tj_default and not any(
                condition.upper().startswith("TJ")
                for condition in conditions
            ):
                conditions.append(tj_default)
            defaults_cache[key] = conditions
        return defaults_cache[key]

    footnotes = store.footnotes_for_table(table_id)

    repaired_records = repair_ground_current_group(
        pdf_path=pdf_path,
        page_no=page_no,
        table_id=table_id,
        document_id=resolved_document_id,
        part_number=index.part_number,
        store=store,
        page_lines=lines,
    )
    repaired_by_key = {
        (r["symbol"], r["source_row"], r["value"], r["value_type"]): r
        for r in repaired_records
    }

    base_metadata, base_rows = build_annotation_rows(
        pdf_path,
        cache_dir=cache_dir,
        document_id=resolved_document_id,
        split=split,
    )

    # Enrich the source worklist with suggestion decisions and applicable
    # footnotes/default conditions.
    for row in base_rows:
        annotation_id = row["annotation_id"]
        decisions = by_annotation.get(annotation_id, [])
        decision_values = [d.get("decision") for d in decisions]
        reasons = [
            d.get("reason") for d in decisions if d.get("reason")
        ]
        row["suggestion_decisions"] = decision_values
        row["suggestion_reason"] = "；".join(dict.fromkeys(reasons))
        row["proposed_record_count"] = sum(
            1 for d in decisions
            if d.get("decision") in INCLUDE_DECISIONS
            and str(d.get("proposed_value") or "").strip()
        )
        if any(d in INCLUDE_DECISIONS for d in decision_values):
            row["suggested_review_status"] = "pending"
        elif decision_values:
            row["suggested_review_status"] = "reject"
        if "BLOCK_EVIDENCE_REPAIR" in decision_values:
            row["suggested_review_status"] = "reject"
            row["repair_required"] = True
            row["requires_second_review"] = True
            row["repaired_evidence_ids"] = [
                r["evidence_id"] for r in repaired_records
                if r["source_row"] == row["row_index"]
            ]
        else:
            row["repair_required"] = False
            row["repaired_evidence_ids"] = []

        applicable = applicable_footnotes(
            f"{row.get('raw_row_text') or ''} "
            f"{row.get('raw_conditions') or ''}",
            footnotes,
        )
        row["all_table_footnote_ids"] = [
            note.evidence_id for note in footnotes
        ]
        row["footnote_evidence_ids"] = [
            note.evidence_id for note in applicable
        ]
        row["footnote_texts"] = [note.text for note in applicable]
        row_page = int(row.get("page") or 0)
        row_defaults = defaults_for_table(
            int(row.get("table_id") or 0) or None,
            row_page,
        )
        conditions = _conditions_for_record(
            proposed_conditions=row.get("raw_conditions"),
            original_conditions=row.get("raw_conditions"),
            table_defaults=row_defaults,
            source_text=row.get("raw_row_text") or "",
            footnotes=footnotes,
        )
        row.update({
            "table_default_conditions": row_defaults,
            "row_conditions": conditions["row_conditions"],
            "footnote_conditions": conditions["footnote_conditions"],
            "effective_conditions": conditions["effective_conditions"],
            "condition_sources": conditions["condition_sources"],
            "condition_overrides": conditions["overrides"],
        })

    # Build value-level draft rows from the human review suggestions.
    draft_rows: list[dict[str, Any]] = []
    for suggestion in suggestions:
        decision = suggestion.get("decision") or ""
        annotation_id = str(suggestion.get("annotation_id") or "")
        source_row = int(suggestion.get("row_index") or 0)
        source_text = suggestion.get("raw_row_text") or ""
        source_conditions = suggestion.get("proposed_row_and_specific_conditions") or ""
        base = next(
            (row for row in base_rows if row["annotation_id"] == annotation_id),
            {},
        )
        evidence_id = suggestion.get("original_evidence_id") or ""
        source_hash = suggestion.get("original_source_hash") or ""
        evidence_status = "original"
        repaired_record = None
        if decision in INCLUDE_DECISIONS:
            proposed_value = str(suggestion.get("proposed_value") or "").strip()
            proposed_type = str(suggestion.get("proposed_value_type") or "").strip()
            for symbol in ("IGND", "IGND/IOUT"):
                repaired_record = repaired_by_key.get(
                    (symbol, source_row, proposed_value, proposed_type)
                )
                if repaired_record is not None:
                    break
            if repaired_record:
                evidence_id = repaired_record["evidence_id"]
                source_hash = repaired_record["source_hash"]
                evidence_status = repaired_record["evidence_status"]

        suggestion_page = int(suggestion.get("page") or 0)
        suggestion_defaults = defaults_for_table(
            int(suggestion.get("table_id") or 0) or None,
            suggestion_page,
        )
        if decision in INCLUDE_DECISIONS:
            conditions = _conditions_for_record(
                proposed_conditions=source_conditions,
                original_conditions=base.get("raw_conditions"),
                table_defaults=suggestion_defaults,
                source_text=source_text,
                footnotes=footnotes,
            )
            draft_rows.append({
                "draft_id": (
                    f"draft:{annotation_id}:"
                    f"{suggestion.get('proposed_value_type') or 'none'}:"
                    f"{len(draft_rows)}"
                ),
                "source_annotation_id": annotation_id,
                "parameter_identity": suggestion.get("parameter_identity"),
                "document_id": resolved_document_id,
                "part_number": suggestion.get("part_number") or index.part_number,
                "page": int(suggestion.get("page") or 0) or None,
                "table_id": int(suggestion.get("table_id") or 0) or None,
                "row_index": source_row,
                "fragment_index": (
                    int(suggestion.get("fragment_index"))
                    if str(suggestion.get("fragment_index") or "").strip()
                    else None
                ),
                "section_title": base.get("section_title", ""),
                "scope_class": "specification",
                "raw_row_text": source_text,
                "primary_evidence_id": evidence_id,
                "primary_source_hash": source_hash,
                "evidence_status": evidence_status,
                "supersedes": (
                    repaired_record.get("supersedes", [])
                    if repaired_record else []
                ),
                "suggested_value": suggestion.get("proposed_value") or "",
                "suggested_value_type": suggestion.get("proposed_value_type") or "",
                "suggested_unit": suggestion.get("proposed_unit") or "",
                "suggested_conditions": source_conditions,
                "table_default_conditions": suggestion_defaults,
                "row_conditions": conditions["row_conditions"],
                "raw_row_conditions": conditions["raw_row_conditions"],
                "footnote_conditions": conditions["footnote_conditions"],
                "effective_conditions": conditions["effective_conditions"],
                "condition_sources": conditions["condition_sources"],
                "condition_overrides": conditions["overrides"],
                "applicable_footnote_ids": conditions["footnote_evidence_ids"],
                "applicable_footnote_texts": conditions["footnote_texts"],
                "suggested_review_status": "pending",
                "suggestion_confidence": "high",
                "suggestion_reason": suggestion.get("reason") or "",
                "decision": decision,
                "requires_second_review": (
                    bool(base.get("requires_second_review"))
                    or decision == "BLOCK_EVIDENCE_REPAIR"
                ),
                "auto_qc_flags": base.get("auto_qc_flags") or [],
                "draft_status": "unreviewed",
                "review_status": "unreviewed",
                "reviewer": "",
                "second_reviewer": "",
                "adjudication": "",
                "review_notes": "",
                "rejected_reason": "",
            })

            # The repaired block row also contains a leftover value that
            # belongs to the loaded-ground-current group. Record it as a
            # reject suggestion so it cannot be mistaken for quiescent current.
            if decision == "BLOCK_EVIDENCE_REPAIR":
                for residual in repaired_records:
                    if (
                        residual["symbol"] == "IGND/IOUT"
                        and residual["value_type"] == "typ"
                        and residual["source_row"] == source_row
                    ):
                        conditions_r = _conditions_for_record(
                            proposed_conditions="; ".join(
                                residual["conditions"]
                            ),
                            original_conditions=residual["text"],
                            table_defaults=defaults,
                            source_text=residual["text"],
                            footnotes=footnotes,
                        )
                        draft_rows.append({
                            "draft_id": (
                                f"draft:{annotation_id}:residual:"
                                f"{len(draft_rows)}"
                            ),
                            "source_annotation_id": annotation_id,
                            "parameter_identity": "quiescent_current",
                            "document_id": resolved_document_id,
                            "part_number": index.part_number,
                            "page": page_no,
                            "table_id": table_id,
                            "row_index": residual["source_row"],
                            "fragment_index": None,
                            "section_title": base.get("section_title", ""),
                            "scope_class": "specification",
                            "raw_row_text": residual["text"],
                            "primary_evidence_id": residual["evidence_id"],
                            "primary_source_hash": residual["source_hash"],
                            "evidence_status": residual["evidence_status"],
                            "supersedes": residual["supersedes"],
                            "suggested_value": residual["value"],
                            "suggested_value_type": residual["value_type"],
                            "suggested_unit": residual["unit"],
                            "suggested_conditions": "; ".join(
                                residual["conditions"]
                            ),
                            "table_default_conditions": defaults,
                            "row_conditions": conditions_r["row_conditions"],
                            "raw_row_conditions": conditions_r["raw_row_conditions"],
                            "footnote_conditions": conditions_r["footnote_conditions"],
                            "effective_conditions": conditions_r["effective_conditions"],
                            "condition_sources": conditions_r["condition_sources"],
                            "condition_overrides": conditions_r["overrides"],
                            "applicable_footnote_ids": conditions_r["footnote_evidence_ids"],
                            "applicable_footnote_texts": conditions_r["footnote_texts"],
                            "suggested_review_status": "reject",
                            "suggestion_confidence": "high",
                            "suggestion_reason": (
                                "残留 TYP 值属于带载 Ground current vs load current，"
                                "不是无负载 quiescent current"
                            ),
                            "decision": "BLOCK_EVIDENCE_REPAIR_RESIDUAL",
                            "requires_second_review": True,
                            "auto_qc_flags": ["loaded_ground_current"],
                            "draft_status": "unreviewed",
                            "review_status": "unreviewed",
                            "reviewer": "",
                            "second_reviewer": "",
                            "adjudication": "",
                            "review_notes": "",
                            "rejected_reason": "LOADED_GROUND_CURRENT",
                        })
        else:
            conditions = _conditions_for_record(
                proposed_conditions=source_conditions or base.get("raw_conditions"),
                original_conditions=base.get("raw_conditions"),
                table_defaults=suggestion_defaults,
                source_text=source_text,
                footnotes=footnotes,
            )
            draft_rows.append({
                "draft_id": (
                    f"draft:{annotation_id}:reject:{len(draft_rows)}"
                ),
                "source_annotation_id": annotation_id,
                "parameter_identity": suggestion.get("parameter_identity"),
                "document_id": resolved_document_id,
                "part_number": suggestion.get("part_number") or index.part_number,
                "page": int(suggestion.get("page") or 0) or None,
                "table_id": int(suggestion.get("table_id") or 0) or None,
                "row_index": source_row,
                "fragment_index": (
                    int(suggestion.get("fragment_index"))
                    if str(suggestion.get("fragment_index") or "").strip()
                    else None
                ),
                "section_title": base.get("section_title", ""),
                "scope_class": base.get("scope_class", ""),
                "raw_row_text": source_text,
                "primary_evidence_id": evidence_id,
                "primary_source_hash": source_hash,
                "evidence_status": evidence_status,
                "supersedes": [],
                "suggested_value": "",
                "suggested_value_type": "",
                "suggested_unit": "",
                "suggested_conditions": source_conditions,
                "table_default_conditions": suggestion_defaults,
                "row_conditions": conditions["row_conditions"],
                "raw_row_conditions": conditions["raw_row_conditions"],
                "footnote_conditions": conditions["footnote_conditions"],
                "effective_conditions": conditions["effective_conditions"],
                "condition_sources": conditions["condition_sources"],
                "condition_overrides": conditions["overrides"],
                "applicable_footnote_ids": conditions["footnote_evidence_ids"],
                "applicable_footnote_texts": conditions["footnote_texts"],
                "suggested_review_status": "reject",
                "suggestion_confidence": "high",
                "suggestion_reason": suggestion.get("reason") or "",
                "decision": decision,
                "requires_second_review": False,
                "auto_qc_flags": base.get("auto_qc_flags") or [],
                "draft_status": "unreviewed",
                "review_status": "unreviewed",
                "reviewer": "",
                "second_reviewer": "",
                "adjudication": "",
                "review_notes": "",
                "rejected_reason": suggestion.get("reason") or "",
            })

    existing_evidence_ids = {
        row["primary_evidence_id"] for row in draft_rows
    }
    for record in repaired_records:
        if record["evaluation_eligible"]:
            continue
        if (
            record["evidence_status"] not in {"repaired", "logical_fragment"}
            or record["evidence_id"] in existing_evidence_ids
        ):
            continue
        conditions_r = _conditions_for_record(
            proposed_conditions="; ".join(record["conditions"]),
            original_conditions=record["text"],
            table_defaults=defaults,
            source_text=record["text"],
            footnotes=footnotes,
        )
        draft_rows.append({
            "draft_id": f"draft:repaired:{record['evidence_id']}",
            "source_annotation_id": (
                f"{record['parameter_identity']}:t9:r{record['source_row']}"
                f":repair"
            ),
            "parameter_identity": "quiescent_current",
            "document_id": resolved_document_id,
            "part_number": index.part_number,
            "page": page_no,
            "table_id": table_id,
            "row_index": record["source_row"],
            "fragment_index": None,
            "section_title": base_rows[0].get("section_title", "") if base_rows else "",
            "scope_class": "specification",
            "raw_row_text": record["text"],
            "primary_evidence_id": record["evidence_id"],
            "primary_source_hash": record["source_hash"],
            "evidence_status": record["evidence_status"],
            "supersedes": record["supersedes"],
            "suggested_value": record["value"],
            "suggested_value_type": record["value_type"],
            "suggested_unit": record["unit"],
            "suggested_conditions": "; ".join(record["conditions"]),
            "table_default_conditions": defaults,
            "row_conditions": conditions_r["row_conditions"],
            "raw_row_conditions": conditions_r["raw_row_conditions"],
            "footnote_conditions": conditions_r["footnote_conditions"],
            "effective_conditions": conditions_r["effective_conditions"],
            "condition_sources": conditions_r["condition_sources"],
            "condition_overrides": conditions_r["overrides"],
            "applicable_footnote_ids": conditions_r["footnote_evidence_ids"],
            "applicable_footnote_texts": conditions_r["footnote_texts"],
            "suggested_review_status": "reject",
            "suggestion_confidence": "high",
            "suggestion_reason": (
                "带载 Ground current vs load current；不是无负载 "
                "quiescent current"
            ),
            "decision": "LOADED_GROUND_CURRENT_REPAIR",
            "requires_second_review": True,
            "auto_qc_flags": ["loaded_ground_current"],
            "draft_status": "unreviewed",
            "review_status": "unreviewed",
            "reviewer": "",
            "second_reviewer": "",
            "adjudication": "",
            "review_notes": "",
            "rejected_reason": "LOADED_GROUND_CURRENT",
        })

    pending_drafts = [
        row for row in draft_rows
        if row["suggested_review_status"] == "pending"
        and row["scope_class"] == "specification"
    ]
    metadata = {
        **base_metadata,
        "schema": "ldo-annotation-package/v2",
        "document_id": resolved_document_id,
        "split": split,
        "suggestions_path": str(suggestions_path),
        "suggestion_count": len(suggestions),
        "row_count": len(base_rows),
        "draft_row_count": len(draft_rows),
        "proposed_spec_records": len(pending_drafts),
        "proposed_spec_parameter_counts": dict(Counter(
            row["parameter_identity"] for row in pending_drafts
        )),
        "decision_counts": dict(Counter(
            row["decision"] for row in draft_rows
        )),
        "evidence_repair_count": len([
            r for r in repaired_records
            if r["evidence_status"] in {"repaired", "logical_fragment"}
        ]),
        "table_default_conditions": defaults,
        "notes": [
            "Source-only package; no Candidate or E5 answer is used.",
            "All source rows and draft suggestions remain unreviewed.",
            "Draft suggestions are not Gold and must not be auto-confirmed.",
            "Ground-current logical evidence is repaired from PDF text; "
            "original contaminated rows are retained as superseded evidence.",
            "Footnotes are bound only when their markers occur in the row.",
        ],
    }

    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    (output / "evidence").mkdir(exist_ok=True)
    (output / "mapping").mkdir(exist_ok=True)
    stem = _sanitize_stem(document_id or "tps7a02")

    # Evidence store snapshot: original evidence plus repaired logical rows.
    original_evidence = [
        ref.model_dump(mode="json")
        for ref in store._evidence.values()
    ]
    repaired_evidence = []
    for record in repaired_records:
        if record["evidence_status"] not in {
            "repaired",
            "logical_fragment",
        }:
            continue
        repaired_evidence.append({
            "evidence_id": record["evidence_id"],
            "source_hash": record["source_hash"],
            "text": record["text"],
            "symbol": record["symbol"],
            "source_row": record["source_row"],
            "supersedes": record["supersedes"],
            "value": record["value"],
            "value_type": record["value_type"],
            "unit": record["unit"],
            "conditions": record["conditions"],
        })
    evidence_payload = {
        "schema": "ldo-evidence-store-snapshot/v1",
        "document_id": resolved_document_id,
        "pdf_sha256": ingest.pdf_sha256,
        "table_id": table_id,
        "original_evidence": original_evidence,
        "repaired_evidence": repaired_evidence,
        "ground_current_group": repaired_records,
        "notes": [
            "Original EvidenceStore is retained for traceability.",
            "Repaired logical rows use deterministic source hashes and "
            "supersede the contaminated physical rows.",
        ],
    }
    (output / "evidence" / f"{stem}_evidence_store.repaired.json").write_text(
        json.dumps(evidence_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    mapping = {
        "schema": "ldo-evidence-map/v2",
        "document_id": resolved_document_id,
        "pdf_sha256": ingest.pdf_sha256,
        "split": split,
        "records": [
            {
                "draft_id": row["draft_id"],
                "source_annotation_id": row["source_annotation_id"],
                "evidence_id": row["primary_evidence_id"],
                "source_hash": row["primary_source_hash"],
                "evidence_status": row["evidence_status"],
                "decision": row["decision"],
                "parameter_identity": row["parameter_identity"],
                "value": row["suggested_value"],
                "value_type": row["suggested_value_type"],
                "unit": row["suggested_unit"],
                "conditions": row["suggested_conditions"],
                "supersedes": row.get("supersedes") or [],
            }
            for row in draft_rows
        ],
        "repaired_ground_current": repaired_records,
    }
    (output / "mapping" / f"{stem}_evidence_map.json").write_text(
        json.dumps(mapping, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    package = {
        **metadata,
        "rows": base_rows,
        "draft_rows": draft_rows,
        "ground_current_group": repaired_records,
    }
    (output / f"{stem}_annotation_package.json").write_text(
        json.dumps(package, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    review_fields = [
        "annotation_id", "parameter_identity", "document_id", "part_number",
        "page", "table_id", "row_index", "fragment_index", "section_title",
        "scope_class", "raw_row_text", "raw_unit", "raw_conditions",
        "primary_evidence_id", "primary_source_hash", "suggestion_decisions",
        "suggestion_reason", "proposed_record_count", "repair_required",
        "repaired_evidence_ids", "table_default_conditions", "row_conditions",
        "footnote_conditions", "effective_conditions", "condition_sources",
        "condition_overrides", "footnote_evidence_ids", "footnote_texts",
        "all_table_footnote_ids", "suggested_review_status",
        "suggestion_confidence", "auto_qc_flags", "requires_second_review",
        "review_status", "reviewer", "second_reviewer", "adjudication",
        "gold_value", "gold_value_type", "gold_unit", "gold_conditions",
        "review_notes", "rejected_reason",
    ]
    _write_csv(output / f"{stem}_annotation_review.csv", base_rows, review_fields)

    draft_fields = [
        "draft_id", "source_annotation_id", "parameter_identity", "document_id",
        "part_number", "page", "table_id", "row_index", "fragment_index",
        "section_title", "scope_class", "raw_row_text", "primary_evidence_id",
        "primary_source_hash", "evidence_status", "decision", "suggested_value",
        "suggested_value_type", "suggested_unit", "suggested_conditions",
        "table_default_conditions", "row_conditions", "raw_row_conditions",
        "footnote_conditions", "effective_conditions", "condition_sources",
        "condition_overrides", "applicable_footnote_ids",
        "applicable_footnote_texts", "suggested_review_status",
        "suggestion_confidence", "suggestion_reason",
        "requires_second_review", "auto_qc_flags", "draft_status",
        "review_status", "reviewer", "second_reviewer", "adjudication",
        "review_notes", "rejected_reason",
    ]
    _write_csv(output / f"{stem}_annotation_draft.csv", draft_rows, draft_fields)

    (output / f"{stem}_annotation_review.html").write_text(
        "<!doctype html><meta charset='utf-8'>"
        f"<h1>{stem} 人工审核工作包（G2 final）</h1>"
        "<p>所有行均为 unreviewed；Gold 字段为空。"
        "原始污染行保留为 superseded，修复行使用新 evidence ID/hash。</p>"
        + _html_table(base_rows, [
            ("annotation_id", "ID"),
            ("parameter_identity", "Parameter"),
            ("page", "Page"),
            ("table_id", "Table"),
            ("row_index", "Row"),
            ("scope_class", "Scope"),
            ("suggestion_decisions", "Decision"),
            ("suggested_review_status", "Suggestion"),
            ("repair_required", "Repair"),
            ("auto_qc_flags", "QC flags"),
        ]),
        encoding="utf-8",
    )
    (output / f"{stem}_annotation_draft.html").write_text(
        "<!doctype html><meta charset='utf-8'>"
        f"<h1>{stem} 预填建议草稿（G2 final）</h1>"
        "<p>建议值不是 Gold；所有行保持 unreviewed。"
        "effective_conditions 已按 table < footnote < row 合并。</p>"
        + _html_table(draft_rows, [
            ("source_annotation_id", "Source row"),
            ("parameter_identity", "Parameter"),
            ("page", "Page"),
            ("table_id", "Table"),
            ("row_index", "Row"),
            ("suggested_value", "Value"),
            ("suggested_value_type", "Type"),
            ("suggested_unit", "Unit"),
            ("suggested_conditions", "Suggested conditions"),
            ("effective_conditions", "Effective conditions"),
            ("applicable_footnote_ids", "Footnotes"),
            ("decision", "Decision"),
            ("suggested_review_status", "Suggestion"),
            ("evidence_status", "Evidence"),
            ("auto_qc_flags", "QC flags"),
        ]),
        encoding="utf-8",
    )

    # Coverage template, forced to the package split.
    coverage_rows = []
    table_classes: dict[str, str] = {}
    for row in base_rows:
        scope = f"table:{row['table_id']}"
        table_classes.setdefault(scope, row.get("scope_class") or "unclassified")
    for scope in sorted(table_classes):
        scope_class = table_classes[scope]
        status = "unannotated" if scope_class == "specification" else "out_of_scope"
        for parameter in [
            "input_voltage", "output_voltage", "output_current",
            "quiescent_current", "dropout_voltage", "shutdown_current",
        ]:
            coverage_rows.append({
                "document_id": resolved_document_id,
                "parameter_identity": parameter,
                "source_scope": scope,
                "status": status,
                "reason": "" if status == "unannotated" else "NON_SPECIFICATION_SOURCE_SCOPE",
                "gold_record_count": 0,
                "expected_scope": scope_class,
                "split": split,
            })
    with (output / "coverage_template.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as handle:
        writer = csv.DictWriter(handle, fieldnames=list(coverage_rows[0]))
        writer.writeheader()
        writer.writerows(coverage_rows)

    (output / "README.md").write_text(
        f"# {stem} G2 final Review Package\n\n"
        f"- split: `{split}`\n"
        f"- source worklist rows: {len(base_rows)}\n"
        f"- draft rows: {len(draft_rows)}\n"
        f"- proposed six-parameter records: {len(pending_drafts)}\n"
        f"- evidence repairs: {metadata['evidence_repair_count']}\n\n"
        "`tps7a02_annotation_review.csv` is the human review file; all "
        "`gold_*` fields are blank and every row is `unreviewed`.\n"
        "`tps7a02_annotation_draft.csv` contains deterministic suggestions, "
        "including repaired ground-current evidence.\n"
        "`evidence/` contains the original EvidenceStore plus repaired logical "
        "rows; `mapping/` maps suggestion records to evidence IDs/hashes.\n\n"
        "Do not auto-confirm or freeze.\n",
        encoding="utf-8",
    )

    files = [
        str(output / f"{stem}_annotation_package.json"),
        str(output / f"{stem}_annotation_review.csv"),
        str(output / f"{stem}_annotation_review.html"),
        str(output / f"{stem}_annotation_draft.csv"),
        str(output / f"{stem}_annotation_draft.html"),
        str(output / "coverage_template.csv"),
        str(output / "evidence" / f"{stem}_evidence_store.repaired.json"),
        str(output / "mapping" / f"{stem}_evidence_map.json"),
        str(output / "README.md"),
    ]
    return {
        **metadata,
        "row_count": len(base_rows),
        "draft_row_count": len(draft_rows),
        "proposed_spec_records": len(pending_drafts),
        "files": files,
        "output_dir": str(output),
    }
