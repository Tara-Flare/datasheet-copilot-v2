"""Human review QC, import and freeze workflow for annotation packages.

The module never confirms or freezes annotations by itself. A confirmed row
must be filled by a human reviewer; a freeze requires an explicit flag and a
fully evaluable coverage declaration.
"""

from __future__ import annotations

import csv
import hashlib
import re
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.evaluation.coverage import EVALUABLE_STATUSES, MVP_PARAMETERS
from app.evaluation.normalization import (
    canonical_unit,
    normalize_condition_text,
    parse_decimal,
    to_condition_clauses,
    unit_dimension,
    value_spec,
)
from app.evaluation.report import write_gold_artifacts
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


REVIEW_STATUSES = {
    "unreviewed",
    "pending",
    "confirmed",
    "rejected",
    "needs_second_review",
}
COVERAGE_STATUSES = {
    "complete",
    "partial",
    "confirmed_absent",
    "unannotated",
    "out_of_scope",
}
FREEZE_ALLOWED_STATUSES = EVALUABLE_STATUSES | {"out_of_scope"}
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


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().casefold() in {
        "1",
        "true",
        "yes",
        "y",
    }


def _flags(value: Any) -> set[str]:
    if isinstance(value, (list, tuple, set)):
        return {str(item).strip() for item in value if str(item).strip()}
    return {
        item.strip()
        for item in str(value or "").replace(",", ";").split(";")
        if item.strip()
    }


def load_review_csv(path: str | Path) -> list[dict[str, Any]]:
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def qc_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    high_risk: list[dict[str, Any]] = []
    status_counts: Counter[str] = Counter()
    duplicate_keys: dict[tuple, list[int]] = defaultdict(list)

    for line_no, row in enumerate(rows, start=2):
        row_id = (
            row.get("annotation_id")
            or row.get("source_annotation_id")
            or row.get("draft_id")
            or f"line-{line_no}"
        )
        status = str(row.get("review_status") or "unreviewed").strip()
        status_counts[status] += 1
        parameter = str(row.get("parameter_identity") or "").strip()
        flags = _flags(row.get("auto_qc_flags"))
        suggested_status = str(
            row.get("suggested_review_status") or ""
        ).strip()
        high_risk_flags = bool(flags & SECOND_REVIEW_FLAGS)
        second_required = _as_bool(row.get("requires_second_review")) or (
            high_risk_flags
            and (suggested_status != "reject" or status == "confirmed")
        )

        if status not in REVIEW_STATUSES:
            errors.append({
                "row": row_id,
                "line": line_no,
                "code": "INVALID_REVIEW_STATUS",
                "detail": status,
            })
        if parameter and parameter not in MVP_PARAMETERS:
            errors.append({
                "row": row_id,
                "line": line_no,
                "code": "UNKNOWN_PARAMETER",
                "detail": parameter,
            })

        duplicate_key = (
            str(row.get("document_id") or ""),
            parameter,
            str(row.get("page") or ""),
            str(row.get("table_id") or ""),
            str(row.get("row_index") or ""),
            str(row.get("fragment_index") or ""),
            str(row.get("gold_value_type") or ""),
            normalize_condition_text(
                row.get("gold_conditions") or ""
            ),
        )
        duplicate_keys[duplicate_key].append(line_no)

        if second_required:
            high_risk.append({
                "row": row_id,
                "line": line_no,
                "flags": sorted(flags),
            })

        if status == "confirmed":
            for column in (
                "document_id",
                "parameter_identity",
                "page",
                "table_id",
                "row_index",
                "reviewer",
                "primary_evidence_id",
                "gold_value",
                "gold_value_type",
                "gold_unit",
            ):
                value = row.get(column)
                if value is None or str(value).strip() == "":
                    errors.append({
                        "row": row_id,
                        "line": line_no,
                        "code": "CONFIRMED_MISSING_FIELD",
                        "detail": column,
                    })
            value_type = str(row.get("gold_value_type") or "").strip()
            if value_type and value_type not in {"min", "typ", "max"}:
                errors.append({
                    "row": row_id,
                    "line": line_no,
                    "code": "INVALID_VALUE_TYPE",
                    "detail": value_type,
                })
            value = str(row.get("gold_value") or "").strip()
            if value and parse_decimal(value) is None:
                warnings.append({
                    "row": row_id,
                    "line": line_no,
                    "code": "NON_NUMERIC_GOLD_VALUE",
                    "detail": value,
                })
            unit = str(row.get("gold_unit") or "").strip()
            if unit and canonical_unit(unit) is None:
                warnings.append({
                    "row": row_id,
                    "line": line_no,
                    "code": "UNKNOWN_UNIT",
                    "detail": unit,
                })
            if not str(row.get("gold_conditions") or "").strip():
                warnings.append({
                    "row": row_id,
                    "line": line_no,
                    "code": "MISSING_CONDITIONS",
                })
            if second_required:
                for column in ("second_reviewer", "adjudication"):
                    if not str(row.get(column) or "").strip():
                        errors.append({
                            "row": row_id,
                            "line": line_no,
                            "code": "SECOND_REVIEW_REQUIRED",
                            "detail": column,
                        })
            if (
                str(row.get("suggested_review_status") or "")
                == "reject"
                and not str(row.get("review_notes") or "").strip()
            ):
                warnings.append({
                    "row": row_id,
                    "line": line_no,
                    "code": "CONFIRMED_AGAINST_REJECT_SUGGESTION",
                })
        elif status == "rejected":
            if not str(row.get("rejected_reason") or "").strip():
                warnings.append({
                    "row": row_id,
                    "line": line_no,
                    "code": "REJECTED_WITHOUT_REASON",
                })
        elif status == "needs_second_review":
            if not str(row.get("reviewer") or "").strip():
                errors.append({
                    "row": row_id,
                    "line": line_no,
                    "code": "SECOND_REVIEW_NEEDS_REVIEWER",
                })

    for key, lines in duplicate_keys.items():
        if len(lines) > 1 and key[6]:
            errors.append({
                "row": key[1],
                "lines": lines,
                "code": "DUPLICATE_GOLD_KEY",
                "detail": list(key),
            })

    return {
        "schema": "ldo-review-qc/v1",
        "generated_at": _now(),
        "row_count": len(rows),
        "status_counts": dict(status_counts),
        "errors": errors,
        "warnings": warnings,
        "high_risk": high_risk,
        "ok": not errors,
    }


def write_qc_report(
    output_dir: str | Path,
    summary: dict[str, Any],
) -> dict[str, str]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    (output / "qc_report.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    lines = [
        "# Annotation Review QC",
        "",
        f"- rows: {summary['row_count']}",
        f"- ok: {summary['ok']}",
        f"- errors: {len(summary['errors'])}",
        f"- warnings: {len(summary['warnings'])}",
        f"- high_risk: {len(summary['high_risk'])}",
        "",
        "## Status Counts",
        "",
    ]
    for status, count in sorted(summary["status_counts"].items()):
        lines.append(f"- `{status}`: {count}")
    for title, key in (
        ("Errors", "errors"),
        ("Warnings", "warnings"),
        ("High Risk", "high_risk"),
    ):
        lines.extend(["", f"## {title}", ""])
        if not summary[key]:
            lines.append("- none")
        for item in summary[key]:
            lines.append(f"- `{item}`")
    (output / "qc_report.md").write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )
    return {
        "qc_json": str(output / "qc_report.json"),
        "qc_md": str(output / "qc_report.md"),
    }


def _load_package(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _coverage_template(
    package: dict[str, Any],
    *,
    document_id: str,
) -> list[dict[str, Any]]:
    table_classes: dict[str, str] = {}
    for row in package.get("rows", []):
        table_id = row.get("table_id")
        if table_id in (None, ""):
            continue
        scope = f"table:{table_id}"
        table_classes.setdefault(
            scope,
            str(row.get("scope_class") or "unclassified"),
        )
    scopes = sorted(table_classes) or ["document"]
    rows = []
    for source_scope in scopes:
        scope_class = table_classes.get(source_scope, "unclassified")
        default_status = (
            "unannotated"
            if scope_class == "specification"
            else "out_of_scope"
        )
        for parameter in MVP_PARAMETERS:
            rows.append({
                "document_id": document_id,
                "parameter_identity": parameter,
                "source_scope": source_scope,
                "status": default_status,
                "reason": (
                    ""
                    if default_status == "unannotated"
                    else "NON_SPECIFICATION_SOURCE_SCOPE"
                ),
                "gold_record_count": 0,
                "expected_scope": scope_class,
                "split": package.get("split") or "development",
            })
    return rows


def write_coverage_template(
    package_path: str | Path,
    output_path: str | Path,
    *,
    document_id: str | None = None,
) -> dict[str, Any]:
    package = _load_package(package_path)
    resolved_document_id = document_id or package["document_id"]
    rows = _coverage_template(package, document_id=resolved_document_id)
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return {
        "document_id": resolved_document_id,
        "rows": len(rows),
        "coverage_template": str(output),
    }


def _json_value(value: Any) -> Any:
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except ValueError:
        return value


def _auxiliary_evidence(value: Any) -> list[EvidenceSpec]:
    if not value:
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        try:
            result.append(EvidenceSpec.model_validate(item))
        except Exception:  # noqa: BLE001 - review boundary
            continue
    return result


def _read_coverage(path: str | Path | None) -> list[dict[str, Any]]:
    if path is None:
        return []
    rows = load_review_csv(path)
    for row in rows:
        status = str(row.get("status") or "").strip()
        if status and status not in COVERAGE_STATUSES:
            raise ValueError(
                f"invalid coverage status: {status}"
            )
    return rows


def _scoped_condition_clauses(
    clauses: list[ConditionClause],
    *,
    row: dict[str, Any],
) -> list[ConditionClause]:
    """Attach the real source scope to each imported condition clause."""

    sources = _json_value(row.get("condition_sources")) or {}
    if not isinstance(sources, dict):
        sources = {}
    normalized_sources = {
        normalize_condition_text(key): str(value)
        for key, value in sources.items()
    }
    table_text = normalize_condition_text(
        row.get("table_default_conditions") or ""
    )
    row_text = normalize_condition_text(row.get("row_conditions") or "")
    footnote_text = normalize_condition_text(
        row.get("footnote_conditions") or ""
    )
    result = []
    for clause in clauses:
        raw = normalize_condition_text(clause.raw_text)
        source = None
        if raw and raw in row_text:
            source = "row"
        elif raw and raw in footnote_text:
            source = "footnote"
        elif raw and raw in table_text:
            source = "table"
        if source is None:
            source = normalized_sources.get(raw)
        if source is None:
            variable = str(clause.variable or "").upper()
            source = normalized_sources.get(variable.lower())
        if source is None and raw and raw in footnote_text:
            source = "footnote"
        if source is None and re.search(
            r"\bnote\s*\d+\b|\bnotes?\b",
            raw,
        ):
            source = "footnote"
        normalized_scope = str(source or "row").strip().lower()
        if normalized_scope not in {"row", "table", "section", "footnote"}:
            normalized_scope = "row"
        result.append(clause.model_copy(update={"scope": normalized_scope}))
    return result


def import_review_rows(
    review_csv: str | Path,
    package_json: str | Path,
    *,
    document_id: str,
    dataset_version: str,
    split: str = "test",
    coverage_csv: str | Path | None = None,
    out_dir: str | Path,
) -> dict[str, Any]:
    package = _load_package(package_json)
    rows = load_review_csv(review_csv)
    qc = qc_rows(rows)
    if qc["errors"]:
        return {
            "imported": False,
            "reason": "QC_ERRORS",
            "qc": qc,
        }

    package_rows = {
        str(row.get("annotation_id")): row
        for row in package.get("rows", [])
    }
    records: list[GoldRecord] = []
    excluded: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for row in rows:
        status = str(row.get("review_status") or "unreviewed").strip()
        row_id = (
            row.get("annotation_id")
            or row.get("source_annotation_id")
            or row.get("draft_id")
            or ""
        )
        if status != "confirmed":
            if status == "rejected":
                excluded.append({
                    "annotation_id": row_id,
                    "reason": row.get("rejected_reason") or "",
                })
            else:
                skipped.append({
                    "annotation_id": row_id,
                    "status": status,
                })
            continue
        source = package_rows.get(str(row_id), {})
        parameter = str(row.get("parameter_identity") or "").strip()
        page = row.get("page")
        table_id = row.get("table_id")
        row_index = row.get("row_index")
        fragment_index = row.get("fragment_index")
        evidence_id = str(row.get("primary_evidence_id") or "").strip()
        if (
            (fragment_index is None or str(fragment_index).strip() == "")
            and evidence_id
        ):
            match = re.search(r"-f(\d+)$", evidence_id)
            if match:
                fragment_index = match.group(1)
        source_hash = str(
            row.get("primary_source_hash")
            or source.get("primary_source_hash")
            or ""
        ).strip()
        value_type = str(row.get("gold_value_type") or "").strip()
        value = str(row.get("gold_value") or "").strip()
        unit_raw = str(row.get("gold_unit") or "").strip()
        conditions_raw = str(row.get("gold_conditions") or "").strip()
        source_scope = (
            f"table:{table_id}" if table_id not in (None, "") else "document"
        )
        gold_id = f"{document_id}:{row_id}:{value_type}"
        auxiliary = _auxiliary_evidence(
            row.get("auxiliary_evidence_json")
        )
        condition_clauses = _scoped_condition_clauses(
            to_condition_clauses(
                conditions_raw,
                source_evidence_id=evidence_id,
            ),
            row=row,
        )
        records.append(
            GoldRecord(
                gold_id=gold_id,
                document_id=document_id,
                parameter_identity=parameter,
                identity_version="eval-adapter/ldo-v1",
                evaluation_group=str(row.get("evaluation_group") or "") or None,
                evaluation_eligible=True,
                raw_parameter_name=str(
                    row.get("raw_parameter_name") or parameter
                ),
                raw_parameter_symbol=str(
                    row.get("raw_parameter_symbol") or ""
                ) or None,
                part_number=str(
                    row.get("part_number") or package.get("part_number") or ""
                ) or None,
                variant_scope="*",
                value_type=value_type,  # type: ignore[arg-type]
                value=value_spec(value),
                unit=UnitSpec(
                    raw=unit_raw,
                    canonical=canonical_unit(unit_raw),
                    dimension=unit_dimension(unit_raw),
                ),
                conditions=condition_clauses,
                evidence=EvidenceBundle(
                    primary=EvidenceSpec(
                        kind="table_row",
                        evidence_id=evidence_id,
                        page=int(page) if page not in (None, "") else None,
                        table_id=(
                            int(table_id)
                            if table_id not in (None, "")
                            else None
                        ),
                        row_index=(
                            int(row_index)
                            if row_index not in (None, "")
                            else None
                        ),
                        fragment_index=(
                            int(fragment_index)
                            if fragment_index not in (None, "")
                            else None
                        ),
                        text=str(row.get("raw_row_text") or ""),
                        source_hash=source_hash or None,
                    ),
                    auxiliary=auxiliary,
                ),
                review=ReviewSpec(
                    status="confirmed",
                    reviewer=str(row.get("reviewer") or ""),
                    reviewed_at=_now(),
                    second_reviewer=str(
                        row.get("second_reviewer") or ""
                    ) or None,
                    adjudication=str(row.get("adjudication") or "") or None,
                    notes=str(row.get("review_notes") or ""),
                ),
                coverage_status="partial",
                split=split,  # type: ignore[arg-type]
                source_scope=source_scope,
                provenance={
                    "annotation_id": row_id,
                    "package": str(package_json),
                    "scope_class": row.get("scope_class"),
                    "suggested_review_status": row.get(
                        "suggested_review_status"
                    ),
                    "auto_qc_flags": sorted(
                        _flags(row.get("auto_qc_flags"))
                    ),
                    "table_default_conditions": str(
                        row.get("table_default_conditions") or ""
                    ),
                    "row_conditions": str(
                        row.get("row_conditions") or ""
                    ),
                    "footnote_conditions": str(
                        row.get("footnote_conditions") or ""
                    ),
                    "condition_sources": _json_value(
                        row.get("condition_sources")
                    ),
                    "provenance_notes": str(
                        row.get("provenance_notes") or ""
                    ),
                    "auxiliary_evidence_ids": [
                        spec.evidence_id
                        for spec in _auxiliary_evidence(
                            row.get("auxiliary_evidence_json")
                        )
                        if spec.evidence_id
                    ],
                },
            )
        )

    coverage_rows = _read_coverage(coverage_csv)
    if coverage_rows:
        coverage = [
            CoverageEntry(
                document_id=str(row["document_id"]),
                parameter_identity=str(row["parameter_identity"]),
                source_scope=str(row.get("source_scope") or "document"),
                status=str(row["status"]),  # type: ignore[arg-type]
                reason=str(row.get("reason") or ""),
                gold_record_count=int(row.get("gold_record_count") or 0),
                expected_scope=str(row.get("expected_scope") or ""),
                split=str(row.get("split") or split),  # type: ignore[arg-type]
            )
            for row in coverage_rows
        ]
    else:
        counts = Counter(
            (
                record.parameter_identity,
                record.source_scope,
            )
            for record in records
        )
        scopes = sorted({record.source_scope for record in records})
        if not scopes:
            scopes = ["document"]
        coverage = []
        for scope in scopes:
            for parameter in MVP_PARAMETERS:
                count = counts.get((parameter, scope), 0)
                coverage.append(CoverageEntry(
                    document_id=document_id,
                    parameter_identity=parameter,
                    source_scope=scope,
                    status="partial" if count else "unannotated",
                    reason=(
                        "REVIEWED_ROWS_PARTIAL"
                        if count
                        else "NO_REVIEWED_RECORDS"
                    ),
                    gold_record_count=count,
                    expected_scope=scope,
                    split=split,  # type: ignore[arg-type]
                ))

    coverage_map = {
        (
            entry.parameter_identity,
            entry.source_scope,
        ): entry.status
        for entry in coverage
    }
    for record in records:
        status = coverage_map.get(
            (record.parameter_identity, record.source_scope)
        )
        record.coverage_status = (
            "complete"
            if status in EVALUABLE_STATUSES
            else "partial"
        )

    document = GoldDocument(
        document_id=document_id,
        sample_id=document_id,
        vendor=str(package.get("vendor") or "") or None,
        part_number=str(
            package.get("part_number") or ""
        ) or None,
        model=str(package.get("part_number") or "") or None,
        document_version=str(
            package.get("document_version") or ""
        ) or None,
        pdf_sha256=package.get("pdf_sha256"),
        page_count=int(package.get("page_count") or 0),
        split=split,  # type: ignore[arg-type]
        source_scope=records[0].source_scope if records else "document",
        coverage_status=(
            "complete"
            if coverage and all(
                entry.status in FREEZE_ALLOWED_STATUSES
                for entry in coverage
            )
            else "partial"
        ),
    )
    dataset = GoldDataset(
        dataset_version=dataset_version,
        adapter_version="eval-review-import/v1",
        documents=[document],
        records=records,
        coverage=coverage,
        splits={split: [document_id]},
        source={
            "kind": "human_review_import",
            "review_csv": str(review_csv),
            "package": str(package_json),
            "reviewed_rows": len(records),
            "excluded_rows": len(excluded),
            "skipped_rows": len(skipped),
        },
        freeze={"status": "not_frozen"},
    )
    output = Path(out_dir)
    coverage_report = {
        "dataset_version": dataset.dataset_version,
        "status_counts": dict(Counter(
            entry.status for entry in dataset.coverage
        )),
        "entries": [
            entry.model_dump(mode="json")
            for entry in dataset.coverage
        ],
        "not_evaluable": sorted(
            parameter
            for parameter in MVP_PARAMETERS
            if not any(
                entry.parameter_identity == parameter
                and entry.status in EVALUABLE_STATUSES
                for entry in dataset.coverage
            )
        ),
    }
    files = write_gold_artifacts(output, dataset, coverage_report)
    report = {
        "imported": True,
        "dataset_version": dataset_version,
        "document_id": document_id,
        "split": split,
        "records": len(records),
        "excluded": excluded,
        "skipped": skipped,
        "qc": qc,
        "files": files,
    }
    (output / "review_import_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return report


def freeze_gold_dataset(
    gold_dataset: str | Path,
    *,
    reviewer: str,
    out_dir: str | Path,
    confirm_freeze: bool = False,
) -> dict[str, Any]:
    if not confirm_freeze:
        return {
            "frozen": False,
            "reason": "CONFIRM_FREEZE_FLAG_REQUIRED",
        }
    if not str(reviewer or "").strip():
        return {
            "frozen": False,
            "reason": "REVIEWER_REQUIRED",
        }
    payload = json.loads(Path(gold_dataset).read_text(encoding="utf-8"))
    dataset = GoldDataset.model_validate(payload)
    if any(
        record.review.status != "confirmed"
        for record in dataset.records
    ):
        return {
            "frozen": False,
            "reason": "UNCONFIRMED_RECORDS",
        }
    if any(
        entry.status not in FREEZE_ALLOWED_STATUSES
        for entry in dataset.coverage
    ):
        return {
            "frozen": False,
            "reason": "COVERAGE_INCOMPLETE",
        }
    raw = json.dumps(
        dataset.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
    ).encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    dataset.freeze = {
        "status": "frozen",
        "sha256": digest,
        "frozen_by": reviewer,
        "frozen_at": _now(),
    }
    output = Path(out_dir)
    output.mkdir(parents=True, exist_ok=True)
    frozen = dataset.model_dump(mode="json")
    (output / "gold_dataset.frozen.json").write_text(
        json.dumps(frozen, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {
        "frozen": True,
        "sha256": digest,
        "output": str(output / "gold_dataset.frozen.json"),
    }
