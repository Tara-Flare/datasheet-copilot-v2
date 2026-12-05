"""G2 annotation package builder.

Builds a source-only review worklist and a deterministic suggestion draft
from the PDF index/evidence store. It never reads Candidate, E5 run output,
or Gold answers. Suggestions are never auto-confirmed.
"""

from __future__ import annotations

import csv
import html
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.evaluation.evidence_rules import applicable_footnotes
from app.evaluation.normalization import normalize_condition_text
from app.parsing.pdf_ingest import PdfIngestService


MVP_PARAMETERS = [
    "input_voltage",
    "output_voltage",
    "output_current",
    "quiescent_current",
    "dropout_voltage",
    "shutdown_current",
]

TERMS = {
    "input_voltage": [
        "vin",
        "input voltage",
        "input operating voltage",
        "operating input voltage",
        "input supply",
        "enable voltage",
    ],
    "output_voltage": [
        "vout",
        "output voltage",
        "regulated output",
    ],
    "output_current": [
        "iout",
        "output current",
        "rated output",
        "maximum output",
    ],
    "quiescent_current": ["iq", "ignd", "ground current", "quiescent"],
    "dropout_voltage": ["vdo", "dropout"],
    "shutdown_current": ["ishdn", "standby", "shutdown"],
}

SPEC_SECTION_TERMS = (
    "electrical characteristics",
    "recommended operating conditions",
    "switching characteristics",
    "specifications",
)

NON_SPEC_SECTION_TERMS = (
    "pin configuration",
    "pin functions",
    "absolute maximum",
    "esd ratings",
    "thermal information",
    "device functional modes",
    "typical application",
    "revision history",
    "table of contents",
    "detailed description",
    "feature description",
    "overview",
    "application information",
)

REJECT_FLAGS = {
    "non_specification_section",
    "absolute_maximum_rating",
    "not_input_voltage_identity",
    "not_output_voltage_identity",
    "not_output_current_identity",
    "ground_current_not_dropout",
    "thermal_shutdown_not_electrical_shutdown",
    "no_value_field",
    "unclassified_section",
}

SECOND_REVIEW_FLAGS = {
    "multiple_value_fields",
    "no_unit",
    "no_conditions",
    "footnote_condition_required",
    "enable_voltage_review",
    "shutdown_standby_subtype",
    "loaded_ground_current",
    "uvlo_review",
    "identity_scope_review",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _matches(parameter: str, text: str) -> bool:
    lowered = normalize_condition_text(text)
    return any(
        normalize_condition_text(term) in lowered
        for term in TERMS[parameter]
    )


def _is_absolute_max(section_title: str, section_text: str) -> bool:
    title = str(section_title or "").casefold()
    if "absolute maximum" in title or "absolute max" in title:
        return True
    first_line = str(section_text or "").splitlines()[:1]
    heading = first_line[0].casefold() if first_line else ""
    return "absolute maximum" in heading or "absolute max" in heading


def _is_absolute_max_table(table: Any) -> bool:
    joined = " ".join(
        str(cell)
        for row in getattr(table, "rows", [])
        for cell in row
    ).casefold()
    columns = " ".join(
        str(column) for column in getattr(table, "columns", [])
    ).casefold()
    # A table with TYP/NOM columns is a specification table, even if a
    # condition cell happens to contain a negative limit.
    if "typ" in columns or "nom" in columns:
        return False
    if "internally limited" in joined and "-0.3" in joined:
        return True
    return (
        "min" in columns
        and "max" in columns
        and "-0.3" in joined
        and ("vin" in joined or "vout" in joined)
    )


def _looks_like_spec_table(table: Any) -> bool:
    columns = " ".join(
        str(column) for column in getattr(table, "columns", [])
    ).casefold()
    has_parameter = "param" in columns
    has_limits = any(
        token in columns for token in ("min", "typ", "max", "nom")
    )
    return has_parameter and has_limits


def _scope_class(
    section_title: str,
    section_text: str,
    table: Any,
) -> str:
    # Section text can span a whole page or document when the parser fails to
    # detect a heading. Use the title for section semantics and fall back to
    # table columns for documents with generic section titles.
    lowered = str(section_title or "").casefold()
    if _is_absolute_max(section_title, section_text):
        return "absolute_maximum"
    if _is_absolute_max_table(table):
        return "absolute_maximum"
    if any(term in lowered for term in NON_SPEC_SECTION_TERMS):
        return "non_specification"
    if any(term in lowered for term in SPEC_SECTION_TERMS):
        return "specification"
    if _looks_like_spec_table(table):
        return "specification"
    return "unclassified"


def _section_condition(section_header: str) -> str:
    for line in str(section_header or "").splitlines():
        lowered = line.casefold()
        if (
            "over operating" in lowered
            or "specified at" in lowered
            or "unless otherwise noted" in lowered
        ):
            return line.strip()
    return ""


def _normalized_field_key(key: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(key or "").casefold())


MIN_FIELD_KEYS = {"min", "minimum"}
TYP_FIELD_KEYS = {"typ", "typical", "nom", "nominal"}
MAX_FIELD_KEYS = {"max", "maximum"}
UNIT_FIELD_KEYS = {"unit", "units", "unitofmeasure"}
CONDITION_FIELD_KEYS = {
    "condition",
    "conditions",
    "testcondition",
    "testconditions",
}
EMPTY_VALUE_TOKENS = {"", "-", "--", "—", "–", "n/a", "na"}


def _field_value(
    raw_fields: dict[str, Any],
    aliases: set[str],
) -> str:
    for key, value in raw_fields.items():
        if _normalized_field_key(key) in aliases:
            text = str(value or "").strip()
            if text:
                return text
    return ""


def _clean_value(value: Any) -> str:
    text = str(value or "").strip()
    if text.casefold() in EMPTY_VALUE_TOKENS:
        return ""
    return text


def _value_fields(raw_fields: dict[str, Any]) -> list[tuple[str, str]]:
    values: dict[str, str] = {}
    for key, raw_value in raw_fields.items():
        normalized = _normalized_field_key(key)
        value = _clean_value(raw_value)
        if not value:
            continue
        if normalized in MIN_FIELD_KEYS:
            values.setdefault("min", value)
        elif normalized in TYP_FIELD_KEYS:
            values.setdefault("typ", value)
        elif normalized in MAX_FIELD_KEYS:
            values.setdefault("max", value)
    return [
        (value_type, values[value_type])
        for value_type in ("min", "typ", "max")
        if value_type in values
    ]


def _identity_flags(parameter: str, identity_text: str) -> list[str]:
    lowered = normalize_condition_text(identity_text)
    flags: list[str] = []
    if parameter == "input_voltage":
        if (
            "lineregulation" in lowered
            or "δvout" in lowered
            or "dropoutoperation" in lowered
            or "normaloperation" in lowered
            or "disabled" in lowered
        ):
            flags.append("not_input_voltage_identity")
        if "uvlo" in lowered:
            flags.append("uvlo_review")
        if "enable" in lowered or lowered.startswith("ven"):
            flags.append("enable_voltage_review")
    elif parameter == "output_voltage":
        if any(
            token in lowered
            for token in (
                "regulation",
                "noise",
                "psrr",
                "accuracy",
                "tolerance",
                "δvout",
            )
        ):
            flags.append("not_output_voltage_identity")
    elif parameter == "output_current":
        if any(
            token in lowered
            for token in (
                "limit",
                "short",
                "groundcurrent",
                "regulation",
                "tolerance",
                "δvout",
            )
        ):
            flags.append("not_output_current_identity")
    elif parameter == "quiescent_current":
        if "dropout" in lowered or "vsload" in lowered:
            flags.append("loaded_ground_current")
    elif parameter == "dropout_voltage":
        if "groundcurrent" in lowered:
            flags.append("ground_current_not_dropout")
    elif parameter == "shutdown_current":
        if "thermal" in lowered:
            flags.append("thermal_shutdown_not_electrical_shutdown")
        if "standby" in lowered or "istb" in lowered:
            flags.append("shutdown_standby_subtype")
    return flags


def _classify_row(
    *,
    parameter: str,
    identity_text: str,
    section_title: str,
    section_text: str,
    table: Any,
    raw_fields: dict[str, Any],
    raw_unit: str | None,
    conditions: str | None,
    footnote_ids: list[str],
) -> dict[str, Any]:
    scope_class = _scope_class(section_title, section_text, table)
    flags: list[str] = []
    reasons: list[str] = []
    if scope_class == "non_specification":
        flags.append("non_specification_section")
        reasons.append("非规格表章节（Pin/功能模式/典型应用等）")
    elif scope_class == "absolute_maximum":
        flags.append("absolute_maximum_rating")
        reasons.append("Absolute Maximum Ratings 不是推荐工作条件")
    elif scope_class == "unclassified":
        flags.append("unclassified_section")
        reasons.append("无法确认章节属于规格表")

    flags.extend(_identity_flags(parameter, identity_text))
    if "not_input_voltage_identity" in flags:
        reasons.append("参数身份不是 input voltage")
    if "not_output_voltage_identity" in flags:
        reasons.append("参数身份不是 output voltage")
    if "not_output_current_identity" in flags:
        reasons.append("参数身份不是 output current")
    if "ground_current_not_dropout" in flags:
        reasons.append("ground current 不是 dropout voltage")
    if "thermal_shutdown_not_electrical_shutdown" in flags:
        reasons.append("thermal shutdown 不是 shutdown current")

    present = _value_fields(raw_fields)
    if not present:
        flags.append("no_value_field")
        reasons.append("没有 MIN/TYP/NOM/MAX 数值字段")
    if not raw_unit:
        flags.append("no_unit")
        reasons.append("缺少单位")
    if not conditions:
        flags.append("no_conditions")
        reasons.append("缺少测试条件")
    if len(present) > 1:
        flags.append("multiple_value_fields")
    if footnote_ids:
        flags.append("footnote_condition_required")

    if "enable_voltage_review" in flags:
        reasons.append("VEN 是使能电压，通常不映射到 input_voltage")
    if "loaded_ground_current" in flags:
        reasons.append("带载/压差 ground current 不是 quiescent current")
    if "shutdown_standby_subtype" in flags:
        reasons.append("standby 与 shutdown 需分组复核")
    if "uvlo_review" in flags:
        reasons.append("UVLO 阈值不是推荐输入电压")

    reject = any(flag in REJECT_FLAGS for flag in flags)
    second_review = (not reject) and any(
        flag in SECOND_REVIEW_FLAGS for flag in flags
    )
    suggested_status = "reject" if reject else "pending"
    if reject:
        confidence = "high"
    elif second_review:
        confidence = "medium"
    elif len(present) == 1 and raw_unit and conditions:
        confidence = "high"
    else:
        confidence = "medium"
    if not reasons:
        reasons.append("规格表候选；请对照 PDF 核实数值、条件和脚注")
    return {
        "scope_class": scope_class,
        "suggested_review_status": suggested_status,
        "suggestion_confidence": confidence,
        "suggestion_reason": "；".join(dict.fromkeys(reasons)),
        "auto_qc_flags": list(dict.fromkeys(flags)),
        "requires_second_review": second_review,
    }


def _review_hint(parameter: str, text: str) -> str:
    lowered = normalize_condition_text(text)
    if parameter == "quiescent_current":
        if "dropout" in lowered:
            return "ground current in dropout; normally not quiescent"
        if "vsload" in lowered:
            return "ground current vs load; normally not quiescent"
        if "iout=0" in lowered or "iload=0" in lowered or "noload" in lowered:
            return "no-load ground current; verify enabled state"
        return "loaded ground current; normally not quiescent"
    if parameter == "shutdown_current":
        if "thermal" in lowered:
            return "thermal shutdown temperature; not shutdown current"
        if "standby" in lowered or "istb" in lowered:
            return "standby subtype; keep separate from strict shutdown"
        return "verify disabled-state condition"
    if parameter == "output_current":
        if "limit" in lowered or "short" in lowered:
            return "current-limit family; normally out of scope"
        return "verify rated continuous output current"
    if parameter == "output_voltage":
        if "accuracy" in lowered or "regulation" in lowered:
            return "accuracy/regulation row; normally not output_voltage"
        return "verify regulated VOUT semantics"
    if parameter == "input_voltage":
        if "uvlo" in lowered:
            return "UVLO threshold; normally not input_voltage"
        return "verify recommended operating input voltage"
    return "verify source semantics and complete conditions"


def _sanitize_stem(value: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "")).strip("_")
    return stem.lower() or "annotation"


def build_annotation_rows(
    pdf_path: str | Path,
    *,
    cache_dir: str | Path | None = None,
    document_id: str | None = None,
    split: str = "development",
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    service = PdfIngestService(cache_dir=cache_dir)
    result = service.ingest(pdf_path)
    index = result.index
    store = result.evidence_store
    resolved_document_id = document_id or index.document_id
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, int, int, int | None]] = set()

    for table in index.tables:
        section = (
            index.get_section(table.section_id)
            if table.section_id
            else None
        )
        section_title = section.title if section else ""
        section_text = section.text if section else ""
        if any(
            token in section_title.casefold()
            for token in ("revision history", "table of contents")
        ):
            continue
        section_header = (
            "\n".join(section_text.splitlines()[:6])
            if section_text
            else ""
        )
        table_footnotes = store.footnotes_for_table(table.table_id)
        table_footnote_ids = [
            note.evidence_id for note in table_footnotes
        ]

        for row_index, row in enumerate(table.rows):
            fragments = table.fragments_for_row(row_index)
            evidence_items = []
            if fragments:
                for fragment in fragments:
                    evidence_items.append((
                        fragment.fragment_index,
                        store.get(
                            f"ev-t{table.table_id}-r{row_index}"
                            f"-f{fragment.fragment_index}"
                        ),
                    ))
            else:
                evidence_items.append((
                    None,
                    store.get(f"ev-t{table.table_id}-r{row_index}"),
                ))

            for fragment_index, evidence in evidence_items:
                identity_text = evidence.parameter_name or ""
                if not identity_text:
                    continue
                for parameter in MVP_PARAMETERS:
                    if not _matches(parameter, identity_text):
                        continue
                    key = (
                        parameter,
                        table.table_id,
                        row_index,
                        fragment_index,
                    )
                    if key in seen:
                        continue
                    seen.add(key)
                    raw_fields = evidence.raw_fields or {}
                    raw_unit = (
                        evidence.raw_unit
                        or _field_value(raw_fields, UNIT_FIELD_KEYS)
                    )
                    conditions = (
                        evidence.test_conditions
                        or _field_value(raw_fields, CONDITION_FIELD_KEYS)
                    )
                    row_footnotes = applicable_footnotes(
                        f"{evidence.text} {identity_text} "
                        f"{conditions or ''}",
                        table_footnotes,
                    )
                    footnote_ids = [
                        note.evidence_id for note in row_footnotes
                    ]
                    classification = _classify_row(
                        parameter=parameter,
                        identity_text=identity_text,
                        section_title=section_title,
                        section_text=section_text,
                        table=table,
                        raw_fields=raw_fields,
                        raw_unit=raw_unit,
                        conditions=conditions,
                        footnote_ids=footnote_ids,
                    )
                    condition_sources = []
                    if conditions:
                        condition_sources.append("row")
                    if _section_condition(section_header):
                        condition_sources.append("section")
                    if footnote_ids:
                        condition_sources.append("footnote")
                    rows.append({
                        "annotation_id": (
                            f"{parameter}:t{table.table_id}:r{row_index}"
                            f":f{fragment_index}"
                        ),
                        "parameter_identity": parameter,
                        "document_id": resolved_document_id,
                        "part_number": index.part_number,
                        "page": evidence.page,
                        "table_id": table.table_id,
                        "row_index": row_index,
                        "fragment_index": fragment_index,
                        "section_id": table.section_id,
                        "section_title": section_title,
                        "section_header": section_header,
                        "scope_class": classification["scope_class"],
                        "raw_row_text": evidence.text,
                        "raw_fields": raw_fields,
                        "raw_unit": raw_unit,
                        "raw_conditions": conditions,
                        "condition_sources": condition_sources,
                        "primary_evidence_id": evidence.evidence_id,
                        "primary_source_hash": evidence.source_hash,
                        "footnote_evidence_ids": footnote_ids,
                        "footnote_texts": [
                            note.text for note in row_footnotes
                        ],
                        "all_table_footnote_ids": table_footnote_ids,
                        "review_hint": _review_hint(
                            parameter,
                            identity_text,
                        ),
                        "suggested_review_status": classification[
                            "suggested_review_status"
                        ],
                        "suggestion_confidence": classification[
                            "suggestion_confidence"
                        ],
                        "suggestion_reason": classification[
                            "suggestion_reason"
                        ],
                        "auto_qc_flags": classification["auto_qc_flags"],
                        "requires_second_review": classification[
                            "requires_second_review"
                        ],
                        "review_status": "unreviewed",
                        "reviewer": "",
                        "second_reviewer": "",
                        "adjudication": "",
                        "gold_value": "",
                        "gold_value_type": "",
                        "gold_unit": "",
                        "gold_conditions": "",
                        "review_notes": "",
                        "rejected_reason": "",
                    })

    metadata = {
        "schema": "ldo-annotation-package/v1",
        "generated_at": _now(),
        "pdf_path": str(pdf_path),
        "pdf_sha256": result.pdf_sha256,
        "document_id": resolved_document_id,
        "part_number": index.part_number,
        "split": split,
        "page_count": index.page_count,
        "table_count": len(index.tables),
        "row_count": len(rows),
        "parameter_counts": dict(Counter(
            row["parameter_identity"] for row in rows
        )),
        "scope_class_counts": dict(Counter(
            row["scope_class"] for row in rows
        )),
        "suggested_status_counts": dict(Counter(
            row["suggested_review_status"] for row in rows
        )),
        "notes": [
            "Source-only package; no Candidate or E5 answer is used.",
            "All source rows remain unreviewed.",
            "Draft suggestions are not Gold and must not be auto-confirmed.",
            "Do not auto-confirm or auto-freeze.",
        ],
    }
    return metadata, rows


def _draft_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    drafts: list[dict[str, Any]] = []
    for row in rows:
        raw_fields = row.get("raw_fields") or {}
        present = _value_fields(raw_fields)
        if not present:
            present = [(None, "")]
        for value_type, value in present:
            flags = list(row.get("auto_qc_flags") or [])
            if not value:
                flags.append("no_value_field")
            if not row.get("raw_unit"):
                flags.append("no_unit")
            conditions = row.get("raw_conditions") or _section_condition(
                row.get("section_header") or ""
            )
            if not conditions:
                flags.append("no_conditions")
            if len(present) > 1:
                flags.append("multiple_value_fields")
            suggestion_status = row.get("suggested_review_status") or (
                "pending"
            )
            if suggestion_status == "reject":
                flags.append("suggested_reject")
            drafts.append({
                "draft_id": (
                    f"draft:{row['annotation_id']}:{value_type or 'none'}"
                ),
                "source_annotation_id": row["annotation_id"],
                "parameter_identity": row["parameter_identity"],
                "document_id": row["document_id"],
                "part_number": row["part_number"],
                "page": row["page"],
                "table_id": row["table_id"],
                "row_index": row["row_index"],
                "fragment_index": row["fragment_index"],
                "section_title": row["section_title"],
                "scope_class": row["scope_class"],
                "raw_row_text": row["raw_row_text"],
                "primary_evidence_id": row["primary_evidence_id"],
                "primary_source_hash": row["primary_source_hash"],
                "suggested_value": value,
                "suggested_value_type": value_type or "",
                "suggested_unit": row.get("raw_unit") or "",
                "suggested_conditions": conditions,
                "suggested_condition_sources": (
                    row.get("condition_sources") or []
                ),
                "suggested_footnote_evidence_ids": (
                    row.get("footnote_evidence_ids") or []
                ),
                "suggested_review_status": suggestion_status,
                "suggestion_confidence": row.get("suggestion_confidence")
                or "medium",
                "suggestion_reason": row.get("suggestion_reason") or "",
                "requires_second_review": (
                    row.get("requires_second_review") or False
                ),
                "auto_qc_flags": list(dict.fromkeys(flags)),
                "draft_status": "unreviewed",
                "review_status": "unreviewed",
                "reviewer": "",
                "second_reviewer": "",
                "adjudication": "",
                "review_notes": "",
                "rejected_reason": "",
            })
    return drafts


def _write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            item = dict(row)
            for key, value in list(item.items()):
                if isinstance(value, (list, tuple)):
                    item[key] = ";".join(str(part) for part in value)
                elif isinstance(value, dict):
                    item[key] = json.dumps(value, ensure_ascii=False)
            writer.writerow(item)


def _html_table(rows: list[dict[str, Any]], columns: list[tuple[str, str]]) -> str:
    header = "".join(f"<th>{html.escape(label)}</th>" for _, label in columns)
    body = []
    for row in rows:
        cells = []
        for key, _ in columns:
            value = row.get(key, "")
            if isinstance(value, (list, tuple)):
                value = ";".join(str(part) for part in value)
            cells.append(f"<td>{html.escape(str(value))}</td>")
        body.append("<tr>" + "".join(cells) + "</tr>")
    return (
        "<table border=1 cellpadding=4><thead><tr>"
        + header
        + "</tr></thead><tbody>"
        + "".join(body)
        + "</tbody></table>"
    )


def write_annotation_package(
    pdf_path: str | Path,
    output_dir: str | Path,
    *,
    cache_dir: str | Path | None = None,
    stem: str | None = None,
    document_id: str | None = None,
    split: str = "development",
) -> dict[str, Any]:
    metadata, rows = build_annotation_rows(
        pdf_path,
        cache_dir=cache_dir,
        document_id=document_id,
        split=split,
    )
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    resolved_stem = _sanitize_stem(
        stem or metadata.get("part_number") or metadata["document_id"]
    )

    draft_rows = _draft_rows(rows)
    metadata["stem"] = resolved_stem
    payload = {
        **metadata,
        "rows": rows,
        "draft_shape": "suggestion_only_unreviewed",
        "draft_rows": draft_rows,
    }
    (output / f"{resolved_stem}_annotation_package.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    review_fields = [
        "annotation_id",
        "parameter_identity",
        "document_id",
        "part_number",
        "page",
        "table_id",
        "row_index",
        "fragment_index",
        "section_title",
        "scope_class",
        "raw_row_text",
        "raw_unit",
        "raw_conditions",
        "primary_evidence_id",
        "primary_source_hash",
        "review_hint",
        "suggested_review_status",
        "suggestion_confidence",
        "suggestion_reason",
        "auto_qc_flags",
        "requires_second_review",
        "review_status",
        "reviewer",
        "second_reviewer",
        "adjudication",
        "gold_value",
        "gold_value_type",
        "gold_unit",
        "gold_conditions",
        "review_notes",
        "rejected_reason",
    ]
    _write_csv(
        output / f"{resolved_stem}_annotation_review.csv",
        rows,
        review_fields,
    )
    (output / f"{resolved_stem}_annotation_review.html").write_text(
        "<!doctype html><meta charset='utf-8'>"
        f"<h1>{html.escape(resolved_stem)} 人工审核工作包</h1>"
        "<p>所有行均为 unreviewed；Gold 字段为空。"
        "请对照 PDF 填写 gold_* 字段后再导入。</p>"
        + _html_table(rows, [
            ("annotation_id", "ID"),
            ("parameter_identity", "Parameter"),
            ("page", "Page"),
            ("table_id", "Table"),
            ("row_index", "Row"),
            ("scope_class", "Scope"),
            ("raw_row_text", "Raw row"),
            ("suggested_review_status", "Suggestion"),
            ("auto_qc_flags", "QC flags"),
        ]),
        encoding="utf-8",
    )

    draft_fields = [
        "draft_id",
        "source_annotation_id",
        "parameter_identity",
        "document_id",
        "part_number",
        "page",
        "table_id",
        "row_index",
        "fragment_index",
        "section_title",
        "scope_class",
        "raw_row_text",
        "primary_evidence_id",
        "primary_source_hash",
        "suggested_value",
        "suggested_value_type",
        "suggested_unit",
        "suggested_conditions",
        "suggested_condition_sources",
        "suggested_footnote_evidence_ids",
        "suggested_review_status",
        "suggestion_confidence",
        "suggestion_reason",
        "requires_second_review",
        "auto_qc_flags",
        "draft_status",
        "review_status",
        "reviewer",
        "second_reviewer",
        "adjudication",
        "review_notes",
        "rejected_reason",
    ]
    _write_csv(
        output / f"{resolved_stem}_annotation_draft.csv",
        draft_rows,
        draft_fields,
    )
    (output / f"{resolved_stem}_annotation_draft.html").write_text(
        "<!doctype html><meta charset='utf-8'>"
        f"<h1>{html.escape(resolved_stem)} 预填建议草稿（仅建议，未审核）</h1>"
        "<p>建议值不是 Gold；所有行保持 unreviewed。"
        "suggested_review_status=reject 表示自动 QC 认为该行通常应排除。</p>"
        + _html_table(draft_rows, [
            ("source_annotation_id", "Source row"),
            ("parameter_identity", "Parameter"),
            ("page", "Page"),
            ("table_id", "Table"),
            ("row_index", "Row"),
            ("scope_class", "Scope"),
            ("suggested_value", "Value"),
            ("suggested_value_type", "Type"),
            ("suggested_unit", "Unit"),
            ("suggested_conditions", "Conditions"),
            ("suggested_review_status", "Suggestion"),
            ("suggestion_confidence", "Confidence"),
            ("auto_qc_flags", "QC flags"),
            ("requires_second_review", "2nd review"),
        ]),
        encoding="utf-8",
    )

    (output / "README.md").write_text(
        f"# {resolved_stem} G2 Annotation Package\n\n"
        "## 文件\n\n"
        f"- `{resolved_stem}_annotation_review.csv` — 人工审核主文件；`gold_*` 全为空。\n"
        f"- `{resolved_stem}_annotation_review.html` — 浏览器查看工作包。\n"
        f"- `{resolved_stem}_annotation_draft.csv` — 确定性预填建议；仅建议。\n"
        f"- `{resolved_stem}_annotation_draft.html` — 建议草稿浏览器视图。\n"
        f"- `{resolved_stem}_annotation_package.json` — 机器可读包。\n\n"
        "## 人工操作\n\n"
        "1. 打开 review CSV 与 draft CSV（或 HTML），并对照原始 PDF。\n"
        "2. 只把确认后的值填入 `gold_value / gold_value_type / gold_unit / "
        "gold_conditions`。\n"
        "3. 将 `review_status` 设为 `confirmed`、`rejected` 或 "
        "`needs_second_review`，并填写 `reviewer`。\n"
        "4. `requires_second_review=TRUE` 的行必须填写 `second_reviewer` 和 "
        "`adjudication`。\n"
        "5. 可新增遗漏行；新增行必须填写来源证据 ID、页码、表号、行号和所有 "
        "Gold 字段。\n"
        "6. 运行 `annotation-qc` 检查，再运行 `annotation-import` 导入。\n\n"
        "## 约束\n\n"
        "- 所有 source rows 和 draft suggestions 都是 `unreviewed`。\n"
        "- 不得自动确认、自动冻结或把建议值直接当作 Gold。\n"
        "- `suggested_review_status=reject` 只是 QC 建议，最终由人工决定。\n",
        encoding="utf-8",
    )

    files = [
        str(output / f"{resolved_stem}_annotation_package.json"),
        str(output / f"{resolved_stem}_annotation_review.csv"),
        str(output / f"{resolved_stem}_annotation_review.html"),
        str(output / f"{resolved_stem}_annotation_draft.csv"),
        str(output / f"{resolved_stem}_annotation_draft.html"),
        str(output / "README.md"),
    ]
    return {
        **metadata,
        "draft_row_count": len(draft_rows),
        "draft_parameter_counts": dict(Counter(
            row["parameter_identity"] for row in draft_rows
        )),
        "output_dir": str(output),
        "files": files,
    }
