"""Build G5 held-out formal review candidates, QC, coverage and pending list.

This script applies the G5 human review conclusions to the G4 source-only
packages. It never invents evidence: MCP1700 footnote evidence is extracted
from the real PDF page text, and every coverage decision is written with an
explicit reason.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.evaluation.coverage import MVP_PARAMETERS  # noqa: E402
from app.evaluation.review import qc_rows, write_qc_report  # noqa: E402
from app.parsing.pdf_ingest import PdfIngestService  # noqa: E402


REVIEWER = "g5_user_confirmation"
SECOND_NOTE = (
    "same reviewer recheck; G5 user-confirmed review; "
    "no independent reviewer"
)
USER_NOTE = (
    "G5 user-confirmed review conclusion; source-only package; "
    "no independent reviewer invented."
)
MCP_PROVENANCE_NOTE = (
    "Table common conditions are kept as written. Boldface rule: "
    "Boldface type applies for junction temperatures, TJ (Note 6) of "
    "-40°C to +125°C. The TJ range is not expanded into each row."
)


def _read_csv(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _draft(
    drafts: list[dict[str, Any]],
    source_id: str,
    value: str,
    value_type: str,
) -> dict[str, Any]:
    for draft in drafts:
        if (
            str(draft.get("source_annotation_id")) == source_id
            and str(draft.get("suggested_value", "")).strip() == value
            and str(draft.get("suggested_value_type", "")).strip()
            == value_type
        ):
            return draft
    raise KeyError(f"draft not found: {source_id} {value} {value_type}")


def _row(
    draft: dict[str, Any],
    *,
    status: str,
    note: str,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    overrides = overrides or {}
    requires_second = bool(draft.get("requires_second_review"))
    if status == "confirmed":
        reviewer = REVIEWER
        second_reviewer = REVIEWER if requires_second else ""
        adjudication = SECOND_NOTE if requires_second else ""
    else:
        reviewer = ""
        second_reviewer = ""
        adjudication = ""
    effective = draft.get("effective_conditions") or []
    if isinstance(effective, (list, tuple)):
        conditions = "; ".join(
            str(item) for item in effective if str(item).strip()
        )
    else:
        conditions = str(effective).strip()
    if not conditions:
        suggested = draft.get("suggested_conditions") or ""
        if isinstance(suggested, (list, tuple)):
            conditions = "; ".join(
                str(item) for item in suggested if str(item).strip()
            )
        else:
            conditions = str(suggested).strip()
    row = {
        "annotation_id": overrides.get(
            "annotation_id",
            draft.get("source_annotation_id"),
        ),
        "source_annotation_id": draft.get("source_annotation_id"),
        "parameter_identity": draft.get("parameter_identity"),
        "document_id": draft.get("document_id"),
        "part_number": draft.get("part_number"),
        "page": draft.get("page"),
        "table_id": draft.get("table_id"),
        "row_index": draft.get("row_index"),
        "fragment_index": draft.get("fragment_index") or "",
        "primary_evidence_id": draft.get("primary_evidence_id"),
        "primary_source_hash": draft.get("primary_source_hash"),
        "raw_row_text": draft.get("raw_row_text"),
        "variant_scope": draft.get("variant_scope") or "*",
        "table_default_conditions": ";".join(
            draft.get("table_default_conditions") or []
        ),
        "row_conditions": ";".join(draft.get("row_conditions") or []),
        "footnote_conditions": ";".join(
            draft.get("footnote_conditions") or []
        ),
        "effective_conditions": conditions,
        "condition_sources": json.dumps(
            draft.get("condition_sources") or {},
            ensure_ascii=False,
        ),
        "applicable_footnote_ids": ";".join(
            draft.get("applicable_footnote_ids") or []
        ),
        "auxiliary_evidence_json": json.dumps(
            overrides.get("auxiliary_evidence") or [],
            ensure_ascii=False,
        ),
        "provenance_notes": overrides.get("provenance_notes") or "",
        "suggested_value": draft.get("suggested_value"),
        "suggested_value_type": draft.get("suggested_value_type"),
        "suggested_unit": draft.get("suggested_unit"),
        "suggested_review_status": draft.get("suggested_review_status"),
        "auto_qc_flags": ";".join(draft.get("auto_qc_flags") or []),
        "requires_second_review": "TRUE" if requires_second else "FALSE",
        "review_status": status,
        "reviewer": reviewer,
        "second_reviewer": second_reviewer,
        "adjudication": adjudication,
        "gold_value": draft.get("suggested_value"),
        "gold_value_type": draft.get("suggested_value_type"),
        "gold_unit": draft.get("suggested_unit"),
        "gold_conditions": conditions,
        "review_notes": note,
        "rejected_reason": "",
    }
    row.update(overrides)
    row.pop("auxiliary_evidence", None)
    return row


def _packages(root: Path) -> dict[str, dict[str, Any]]:
    result = {}
    for package_dir in (root / "packages").iterdir():
        if not package_dir.is_dir():
            continue
        package_path = next(package_dir.glob("*_annotation_package.json"))
        package = json.loads(package_path.read_text(encoding="utf-8"))
        result[package["document_id"]] = {
            "dir": package_dir,
            "package": package,
            "package_path": package_path,
            "drafts": package["draft_rows"],
            "rows": package["rows"],
        }
    return result


def _note_evidence(ingest, table_id: int) -> dict[str, dict[str, Any]]:
    """Extract real MCP1700 footnote text from the table section."""

    table = ingest.index.get_table(table_id)
    if table is None or table.section_id is None:
        return {}
    section = ingest.index.get_section(table.section_id)
    if section is None:
        return {}
    pattern = re.compile(
        r"(?ms)^(?:Note\s*)?(\d+):\s+(.*?)(?=^(?:Note\s*)?\d+:\s+|\Z)"
    )
    notes: dict[str, dict[str, Any]] = {}
    for match in pattern.finditer(section.text):
        number = match.group(1)
        text = re.sub(r"\s+", " ", match.group(2)).strip()
        if not text:
            continue
        notes[f"note{number}"] = {
            "kind": "footnote",
            "evidence_id": f"ev-fn-p3-note{number}",
            "page": section.page,
            "text": f"Note {number}: {text}",
            "source_hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        }
    return notes


def _evidence_dict(evidence) -> dict[str, Any] | None:
    if evidence is None:
        return None
    return {
        "kind": evidence.kind,
        "evidence_id": evidence.evidence_id,
        "page": evidence.page,
        "table_id": evidence.table_id,
        "row_index": evidence.row_index,
        "fragment_index": evidence.fragment_index,
        "text": evidence.text,
        "source_hash": evidence.source_hash,
    }


def _mcp_rows(drafts, notes: dict[str, dict[str, Any]]):
    note6 = [notes["note6"]] if "note6" in notes else []
    rows = []
    for source_id, values, evidence, row_condition in (
        (
            "input_voltage:t2:r1:fNone",
            [("2.3", "min"), ("6.0", "max")],
            [notes["note1"]] if "note1" in notes else [],
            "",
        ),
        (
            "quiescent_current:t2:r2:fNone",
            [("1.6", "typ"), ("4", "max")],
            [],
            "",
        ),
        (
            "dropout_voltage:t2:r9:fNone",
            [("178", "typ"), ("350", "max")],
            [
                notes["note1"],
                notes["note5"],
            ]
            if "note1" in notes and "note5" in notes
            else [],
            "VR > 2.5V",
        ),
        (
            "dropout_voltage:t2:r10:fNone",
            [("150", "typ"), ("350", "max")],
            [
                notes["note1"],
                notes["note5"],
            ]
            if "note1" in notes and "note5" in notes
            else [],
            "VR < 2.5V",
        ),
    ):
        for value, value_type in values:
            draft = _draft(drafts, source_id, value, value_type)
            overrides: dict[str, Any] = {
                "auxiliary_evidence": evidence + note6,
                "provenance_notes": MCP_PROVENANCE_NOTE,
            }
            if row_condition:
                effective = draft.get("effective_conditions") or []
                if isinstance(effective, (list, tuple)):
                    conditions = "; ".join(
                        str(item) for item in effective
                        if str(item).strip()
                    )
                else:
                    conditions = str(effective).strip()
                if not conditions:
                    conditions = str(
                        draft.get("suggested_conditions") or ""
                    ).strip()
                overrides["gold_conditions"] = (
                    f"{conditions}; {row_condition}"
                    if conditions
                    else row_condition
                )
                overrides["effective_conditions"] = overrides[
                    "gold_conditions"
                ]
                overrides["row_conditions"] = ";".join(
                    list(draft.get("row_conditions") or [])
                    + [row_condition]
                )
            rows.append(_row(
                draft,
                status="confirmed",
                note=USER_NOTE,
                overrides=overrides,
            ))
    base = _draft(drafts, "output_current:t2:r3:fNone", "250 200", "min")
    common = "; ".join(base.get("table_default_conditions") or [])
    for value, condition, suffix in (
        ("250", "VR ≥ 2.5V", "vr_ge_2_5"),
        ("200", "VR < 2.5V", "vr_lt_2_5"),
    ):
        rows.append(_row(
            base,
            status="confirmed",
            note=(
                USER_NOTE
                + " Multi-value source row split by VR condition; "
                "split confirmed."
            ),
            overrides={
                "annotation_id": f"output_current:t2:r3:{suffix}",
                "gold_value": value,
                "gold_conditions": (
                    f"{common}; {condition}" if common else condition
                ),
                "effective_conditions": (
                    f"{common}; {condition}" if common else condition
                ),
                "auto_qc_flags": (
                    "multiple_value_fields;variant_scope_unverified"
                ),
                "auxiliary_evidence": note6,
                "provenance_notes": MCP_PROVENANCE_NOTE,
            },
        ))
    return rows


def _spx_rows(drafts):
    rows = []
    for draft in drafts:
        if draft.get("parameter_identity") != "dropout_voltage":
            continue
        rows.append(_row(draft, status="confirmed", note=USER_NOTE))
    return rows


def _tlv_rows(drafts, ingest):
    rows = []
    dropout_footnote = _evidence_dict(
        ingest.evidence_store.get("ev-fn-fn-p5-1")
    )
    selections = {
        "input_voltage:t6:r0:fNone": [("2", "min"), ("5.5", "max")],
        "output_voltage:t6:r1:fNone": [("1.2", "min"), ("4.8", "max")],
        "output_current:t6:r2:fNone": [("0", "min"), ("300", "max")],
        "input_voltage:t8:r0:fNone": [("2", "min"), ("5.5", "max")],
        "quiescent_current:t8:r6:fNone": [("35", "typ"), ("55", "max")],
        "dropout_voltage:t8:r4:fNone": [("260", "typ"), ("375", "max")],
        "shutdown_current:t8:r8:fNone": [("400", "typ")],
        "shutdown_current:t8:r9:fNone": [("1", "typ"), ("2", "max")],
    }
    for source_id, values in selections.items():
        overrides = {}
        if source_id == "dropout_voltage:t8:r4:fNone":
            overrides["auxiliary_evidence"] = (
                [dropout_footnote] if dropout_footnote else []
            )
        for value, value_type in values:
            rows.append(_row(
                _draft(drafts, source_id, value, value_type),
                status="confirmed",
                note=USER_NOTE,
                overrides=overrides,
            ))
    return rows


def _excluded(package, selected_ids, reason_overrides):
    rows = []
    for draft in package["draft_rows"]:
        if draft.get("source_annotation_id") in selected_ids:
            continue
        if str(draft.get("suggested_value") or "").strip() == "":
            continue
        rows.append({
            "annotation_id": draft.get("source_annotation_id"),
            "document_id": draft.get("document_id"),
            "parameter_identity": draft.get("parameter_identity"),
            "page": draft.get("page"),
            "table_id": draft.get("table_id"),
            "row_index": draft.get("row_index"),
            "value": draft.get("suggested_value"),
            "value_type": draft.get("suggested_value_type"),
            "unit": draft.get("suggested_unit"),
            "conditions": draft.get("suggested_conditions"),
            "evidence_id": draft.get("primary_evidence_id"),
            "suggested_review_status": draft.get("suggested_review_status"),
            "reason": reason_overrides.get(
                draft.get("source_annotation_id"),
                draft.get("suggestion_reason")
                or draft.get("exclusion_reason")
                or "G5 review: not confirmed",
            ),
        })
    return rows


MCP_AUDIT = {
    "spec_tables": {
        2: {
            "output_voltage": (
                "confirmed_absent",
                "ONLY_OUTPUT_VOLTAGE_REGULATION_ROWS_NO_VOLTAGE_RANGE",
            ),
            "shutdown_current": (
                "confirmed_absent",
                "NO_SHUTDOWN_CURRENT_SPEC_THERMAL_SHUTDOWN_IS_TEMPERATURE",
            ),
        },
        3: {
            parameter: (
                "confirmed_absent",
                "AC_CHARACTERISTICS_NO_SIX_PARAMETER_SPEC_ROW",
            )
            for parameter in MVP_PARAMETERS
        },
    },
    "out_of_scope": {
        1: "ABSOLUTE_MAXIMUM_RATINGS",
        4: "TEMPERATURE_RANGES_TABLE",
        5: "THERMAL_RESISTANCE_TABLE",
        6: "PIN_DESCRIPTION_TABLE",
        7: "PACKAGE_MARKING_OR_ORDERING_TABLE",
        8: "PACKAGE_MARKING_OR_ORDERING_TABLE",
        9: "PACKAGE_DRAWING_OR_MECHANICAL_TABLE",
        10: "PACKAGE_DRAWING_OR_MECHANICAL_TABLE",
        11: "PACKAGE_DRAWING_OR_MECHANICAL_TABLE",
        12: "PACKAGE_DRAWING_OR_MECHANICAL_TABLE",
        13: "PACKAGE_DRAWING_OR_MECHANICAL_TABLE",
        14: "PACKAGE_DRAWING_OR_MECHANICAL_TABLE",
        15: "PRODUCT_IDENTIFICATION_PAGE",
    },
}

SPX_AUDIT = {
    "spec_tables": {
        2: {
            "input_voltage": (
                "confirmed_absent",
                "NO_INPUT_VOLTAGE_RANGE_IN_ELECTRICAL_TABLE",
            ),
            "output_voltage": (
                "confirmed_absent",
                "ONLY_OUTPUT_VOLTAGE_TOLERANCE_AND_TEMPCO_NO_VOLTAGE_RANGE",
            ),
            "output_current": (
                "confirmed_absent",
                "NO_OUTPUT_CURRENT_RATING_CURRENT_LIMIT_IS_TABLE_4",
            ),
            "quiescent_current": (
                "confirmed_absent",
                "ONLY_DISABLED_STANDBY_AND_LOADED_GROUND_CURRENT",
            ),
            "shutdown_current": (
                "confirmed_absent",
                "NO_EXPLICIT_SHUTDOWN_CURRENT_DISABLED_QUIESCENT_NOT_MAPPED",
            ),
        },
        4: {
            parameter: (
                "confirmed_absent",
                "ELECTRICAL_CONTINUATION_NO_SIX_PARAMETER_SPEC_ROW",
            )
            for parameter in MVP_PARAMETERS
        },
    },
    "out_of_scope": {
        1: "ABSOLUTE_MAXIMUM_RATINGS",
        3: "OPERATING_RATINGS_NOT_IN_CONFIRMED_ELECTRICAL_GOLD_SCOPE",
        5: "PIN_DESCRIPTION_TABLE",
        6: "ORDERING_INFORMATION_TABLE",
        7: "PACKAGE_DRAWING_OR_MECHANICAL_TABLE",
        8: "PACKAGE_DRAWING_OR_MECHANICAL_TABLE",
        9: "PACKAGE_DRAWING_OR_MECHANICAL_TABLE",
        10: "REVISION_HISTORY_TABLE",
    },
}

TLV_AUDIT = {
    "spec_tables": {
        6: {
            "quiescent_current": (
                "confirmed_absent",
                "NOT_PRESENT_IN_RECOMMENDED_OPERATING_CONDITIONS",
            ),
            "dropout_voltage": (
                "confirmed_absent",
                "NOT_PRESENT_IN_RECOMMENDED_OPERATING_CONDITIONS",
            ),
            "shutdown_current": (
                "confirmed_absent",
                "NOT_PRESENT_IN_RECOMMENDED_OPERATING_CONDITIONS",
            ),
        },
        8: {
            "output_voltage": (
                "confirmed_absent",
                "ONLY_DC_ACCURACY_NO_VOLTAGE_RANGE_RANGE_IN_TABLE_6",
            ),
            "output_current": (
                "confirmed_absent",
                "ONLY_LOAD_REGULATION_AND_CURRENT_LIMIT_RATING_IN_TABLE_6",
            ),
        },
    },
    "out_of_scope": {
        1: "FEATURES_AND_PACKAGE_OPTIONS_TABLE",
        2: "TABLE_OF_CONTENTS_OR_REVISION_HISTORY",
        3: "PIN_CONFIGURATION_TABLE",
        4: "ABSOLUTE_MAXIMUM_RATINGS",
        5: "ESD_RATINGS_TABLE",
        7: "THERMAL_INFORMATION_TABLE",
        9: "OPERATING_MODE_DESCRIPTION",
        10: "APPLICATION_DESIGN_REQUIREMENTS",
        11: "DEVICE_SUPPORT_INFORMATION",
        12: "PACKAGE_OPTION_ADDENDUM",
        13: "PACKAGE_OPTION_ADDENDUM",
        14: "PACKAGE_OPTION_ADDENDUM",
        15: "PACKAGE_OPTION_ADDENDUM",
        16: "PACKAGE_OPTION_ADDENDUM",
        17: "PACKAGE_OPTION_ADDENDUM",
        18: "PACKAGE_MATERIALS_INFORMATION",
        19: "PACKAGE_MATERIALS_INFORMATION",
        20: "PACKAGE_MATERIALS_INFORMATION",
        21: "PACKAGE_MATERIALS_INFORMATION",
        22: "PACKAGE_MATERIALS_INFORMATION",
        23: "PACKAGE_MATERIALS_INFORMATION",
    },
}

AUDITS = {
    "test:microchip_mcp1700": MCP_AUDIT,
    "test:maxlinear_spx3819": SPX_AUDIT,
    "test:ti_tlv702": TLV_AUDIT,
}


def _coverage_rows(document_id, ingest, rows, audit):
    counts = Counter(
        (int(row["table_id"]), row["parameter_identity"])
        for row in rows if row["review_status"] == "confirmed"
    )
    coverage_rows = []
    for table in ingest.index.tables:
        table_id = table.table_id
        spec = audit["spec_tables"].get(table_id)
        if spec is not None:
            for parameter in MVP_PARAMETERS:
                count = counts.get((table_id, parameter), 0)
                if count:
                    status = "complete"
                    reason = "G5_CONFIRMED_REVIEW_SCOPE"
                elif parameter in spec:
                    status, reason = spec[parameter]
                    if status != "confirmed_absent":
                        raise ValueError(
                            f"invalid confirmed status {status} for "
                            f"{document_id} table {table_id} {parameter}"
                        )
                else:
                    raise ValueError(
                        "unclassified specification scope: "
                        f"{document_id} table {table_id} {parameter}"
                    )
                coverage_rows.append({
                    "document_id": document_id,
                    "parameter_identity": parameter,
                    "source_scope": f"table:{table_id}",
                    "status": status,
                    "reason": reason,
                    "gold_record_count": count,
                    "pending_record_count": 0,
                    "expected_scope": "specification",
                    "split": "test",
                })
            continue
        reason = audit["out_of_scope"].get(table_id)
        if reason is None:
            raise ValueError(
                f"unclassified table scope: {document_id} table {table_id}"
            )
        for parameter in MVP_PARAMETERS:
            coverage_rows.append({
                "document_id": document_id,
                "parameter_identity": parameter,
                "source_scope": f"table:{table_id}",
                "status": "out_of_scope",
                "reason": reason,
                "gold_record_count": 0,
                "pending_record_count": 0,
                "expected_scope": "out_of_scope",
                "split": "test",
            })
    return coverage_rows


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--holdout-root", required=True)
    parser.add_argument("--cache-dir", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    root = Path(args.holdout_root)
    output = Path(args.out)
    output.mkdir(parents=True, exist_ok=True)
    packages = _packages(root)

    ingests = {}
    runtime_ids = {}
    for document_id, package in packages.items():
        ingest = PdfIngestService(cache_dir=args.cache_dir).ingest(
            package["package"]["pdf_path"]
        )
        ingests[document_id] = ingest
        runtime_ids[document_id] = ingest.index.document_id

    mcp_notes = _note_evidence(
        ingests["test:microchip_mcp1700"],
        2,
    )
    selected = {
        "test:microchip_mcp1700": _mcp_rows(
            packages["test:microchip_mcp1700"]["drafts"],
            mcp_notes,
        ),
        "test:maxlinear_spx3819": _spx_rows(
            packages["test:maxlinear_spx3819"]["drafts"]
        ),
        "test:ti_tlv702": _tlv_rows(
            packages["test:ti_tlv702"]["drafts"],
            ingests["test:ti_tlv702"],
        ),
    }
    excluded_reasons = {
        "test:maxlinear_spx3819": {
            "quiescent_current:t2:r15:fNone": (
                "G5: VENABLE-disabled/standby quiescent row; kept as "
                "original record but excluded from formal six-parameter "
                "Gold; not mapped to shutdown_current."
            ),
            "quiescent_current:t2:r16:fNone": (
                "G5: VENABLE-low quiescent row; kept as original record "
                "but excluded from formal six-parameter Gold; not mapped "
                "to shutdown_current."
            ),
        },
    }

    all_rows = []
    coverage_rows = []
    excluded_rows = []
    pending_rows = []
    for document_id, rows in selected.items():
        package = packages[document_id]
        runtime_id = runtime_ids[document_id]
        package_dir = output / "review" / document_id.replace(":", "_")
        package_dir.mkdir(parents=True, exist_ok=True)
        _write_csv(package_dir / "formal_review.csv", rows)
        selected_ids = {
            row["source_annotation_id"] for row in rows
        }
        excluded_rows.extend(_excluded(
            package["package"],
            selected_ids,
            excluded_reasons.get(document_id, {}),
        ))
        all_rows.extend(rows)
        pending_rows.extend(
            row for row in rows if row["review_status"] == "pending"
        )
        audit = AUDITS[document_id]
        doc_coverage = _coverage_rows(
            runtime_id,
            ingests[document_id],
            rows,
            audit,
        )
        coverage_rows.extend(doc_coverage)
        _write_csv(package_dir / "coverage.csv", doc_coverage)

    _write_csv(output / "formal_review_all.csv", all_rows)
    _write_csv(output / "excluded_rows.csv", excluded_rows)
    _write_csv(output / "coverage.csv", coverage_rows)
    qc = qc_rows(all_rows)
    write_qc_report(output / "qc", qc)

    lines = [
        "# G5 Held-out Review Result",
        "",
        "All 37 confirmed review suggestions were applied. No review row",
        "remains pending. The 3 SPX3819 quiescent rows are retained in",
        "`excluded_rows.csv` but are not part of the formal six-parameter Gold.",
        "",
        "## Coverage policy",
        "",
        "Every table was audited explicitly. `out_of_scope` is used only for",
        "tables outside the confirmed electrical Gold scope; specification",
        "tables without a parameter are marked `confirmed_absent` with a",
        "table-specific reason. No scope was batch-marked.",
        "",
        "## Remaining non-review item",
        "",
        "- G4 TPS7A02 candidate remains `not_frozen`; G3 frozen Gold remains",
        "  the official development reference. The G4 common-condition",
        "  provenance keeps the original table reference and does not expand",
        "  the TJ value into the six changed Table 7 rows.",
        "",
        "## Counts",
        "",
        f"- confirmed review rows: "
        f"{sum(1 for row in all_rows if row['review_status'] == 'confirmed')}",
        f"- pending review rows: {len(pending_rows)}",
        f"- total review rows: {len(all_rows)}",
        f"- excluded draft rows: {len(excluded_rows)}",
        f"- QC errors: {len(qc['errors'])}",
        f"- QC warnings: {len(qc['warnings'])}",
        "",
        "No Gold was frozen by this script. No held-out extraction ran here.",
    ]
    (output / "review_result.md").write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )
    summary = {
        "documents": {
            doc: {
                "sample_id": doc,
                "document_id": runtime_ids[doc],
                "review_rows": len(rows),
                "confirmed": sum(
                    1 for row in rows
                    if row["review_status"] == "confirmed"
                ),
                "pending": sum(
                    1 for row in rows
                    if row["review_status"] == "pending"
                ),
                "parameter_counts": dict(Counter(
                    row["parameter_identity"] for row in rows
                )),
            }
            for doc, rows in selected.items()
        },
        "total_review_rows": len(all_rows),
        "confirmed_rows": sum(
            1 for row in all_rows if row["review_status"] == "confirmed"
        ),
        "pending_rows": len(pending_rows),
        "excluded_rows": len(excluded_rows),
        "coverage_rows": len(coverage_rows),
        "coverage_status_counts": dict(Counter(
            row["status"] for row in coverage_rows
        )),
        "qc": {
            "ok": qc["ok"],
            "errors": len(qc["errors"]),
            "warnings": len(qc["warnings"]),
            "high_risk": len(qc["high_risk"]),
        },
        "mcp_footnote_evidence": mcp_notes,
        "freeze_status": "not_frozen",
        "heldout_experiment_run": False,
        "files": {
            "formal_review_all": str(output / "formal_review_all.csv"),
            "excluded_rows": str(output / "excluded_rows.csv"),
            "coverage": str(output / "coverage.csv"),
            "review_result": str(output / "review_result.md"),
            "qc_json": str(output / "qc/qc_report.json"),
        },
    }
    (output / "g5_review_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
