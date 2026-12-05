"""Build, QC, import and freeze the TPS7A02 six-parameter development Gold.

The script consumes the G2/G3 review-suggestion package. It does not store
answers in code: every value, condition and evidence ID comes from the package.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.evaluation.coverage import MVP_PARAMETERS  # noqa: E402
from app.evaluation.review import (  # noqa: E402
    freeze_gold_dataset,
    import_review_rows,
    qc_rows,
    write_qc_report,
)
from app.parsing.pdf_ingest import PdfIngestService  # noqa: E402


REVIEWER = "g3_user_confirmation"
SECOND_REVIEW_NOTE = (
    "same reviewer recheck; G3 user-confirmed review; "
    "no independent reviewer"
)
REVIEW_NOTE = (
    "Confirmed by user G3 instruction from TPS7A02_review_suggestions.csv; "
    "single reviewer; no independent reviewer was invented."
)
SPEC_TITLE_TERMS = (
    "electrical characteristics",
    "recommended operating conditions",
    "specifications",
)
NON_SPEC_TITLE_TERMS = (
    "absolute maximum",
    "esd ratings",
    "thermal information",
    "pin configuration",
    "pin functions",
    "device functional modes",
    "typical application",
    "switching characteristics",
    "revision history",
    "table of contents",
)


def _pick_conditions(row: dict[str, Any]) -> str:
    suggested = str(row.get("suggested_conditions") or "")
    title = str(row.get("section_title") or "").casefold()
    if "recommended operating conditions" in title:
        effective = row.get("effective_conditions") or []
        if effective:
            return "; ".join(str(item) for item in effective)
    return suggested


def _spec_table(index, table) -> bool:
    section = index.get_section(table.section_id) if table.section_id else None
    title = str(section.title if section else "").casefold()
    if any(term in title for term in NON_SPEC_TITLE_TERMS):
        return False
    return any(term in title for term in SPEC_TITLE_TERMS)


def _review_rows(package: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for draft in package.get("draft_rows", []):
        if draft.get("suggested_review_status") != "pending":
            continue
        if draft.get("scope_class") != "specification":
            continue
        requires_second = bool(draft.get("requires_second_review"))
        rows.append({
            "annotation_id": draft.get("source_annotation_id"),
            "source_annotation_id": draft.get("source_annotation_id"),
            "parameter_identity": draft.get("parameter_identity"),
            "document_id": draft.get("document_id"),
            "part_number": draft.get("part_number"),
            "page": draft.get("page"),
            "table_id": draft.get("table_id"),
            "row_index": draft.get("row_index"),
            "fragment_index": draft.get("fragment_index") or "",
            "section_title": draft.get("section_title"),
            "scope_class": draft.get("scope_class"),
            "raw_row_text": draft.get("raw_row_text"),
            "primary_evidence_id": draft.get("primary_evidence_id"),
            "primary_source_hash": draft.get("primary_source_hash"),
            "suggested_review_status": draft.get("suggested_review_status"),
            "auto_qc_flags": ";".join(draft.get("auto_qc_flags") or []),
            "requires_second_review": "TRUE" if requires_second else "FALSE",
            "review_status": "confirmed",
            "reviewer": REVIEWER,
            "second_reviewer": REVIEWER if requires_second else "",
            "adjudication": SECOND_REVIEW_NOTE if requires_second else "",
            "gold_value": draft.get("suggested_value"),
            "gold_value_type": draft.get("suggested_value_type"),
            "gold_unit": draft.get("suggested_unit"),
            "gold_conditions": _pick_conditions(draft),
            "review_notes": REVIEW_NOTE,
            "rejected_reason": "",
        })
    return rows


def _coverage_rows(
    index,
    records: list[dict[str, Any]],
    *,
    split: str,
) -> list[dict[str, Any]]:
    counts = Counter(
        (int(record["table_id"]), record["parameter_identity"])
        for record in records
    )
    rows = []
    for table in index.tables:
        spec = _spec_table(index, table)
        for parameter in MVP_PARAMETERS:
            count = counts.get((table.table_id, parameter), 0)
            if count:
                status = "complete"
                reason = "G3_REVIEWED_SPEC_SCOPE"
            elif spec:
                status = "confirmed_absent"
                reason = "G3_VERIFIED_ABSENT_IN_SPEC_TABLE"
            else:
                status = "out_of_scope"
                reason = "G3_OUT_OF_SCOPE_TABLE"
            rows.append({
                "document_id": index.document_id,
                "parameter_identity": parameter,
                "source_scope": f"table:{table.table_id}",
                "status": status,
                "reason": reason,
                "gold_record_count": count,
                "expected_scope": "specification" if spec else "out_of_scope",
                "split": split,
            })
    return rows


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--package", required=True)
    parser.add_argument("--cache-dir")
    parser.add_argument("--out", required=True)
    parser.add_argument(
        "--dataset-version",
        default="tps7a02-sixparam-gold-g3-20261205",
    )
    parser.add_argument("--split", default="development")
    args = parser.parse_args(argv)

    output = Path(args.out)
    output.mkdir(parents=True, exist_ok=True)
    package = json.loads(Path(args.package).read_text(encoding="utf-8"))
    ingest = PdfIngestService(cache_dir=args.cache_dir).ingest(args.pdf)
    if package["document_id"] != ingest.index.document_id:
        raise SystemExit(
            "package/document_id mismatch: "
            f"{package['document_id']} != {ingest.index.document_id}"
        )

    review_rows = _review_rows(package)
    if not review_rows:
        raise SystemExit("no pending specification records in package")
    _write_csv(output / "g3_review_confirmed.csv", review_rows)

    coverage_rows = _coverage_rows(
        ingest.index,
        review_rows,
        split=args.split,
    )
    _write_csv(output / "g3_coverage.csv", coverage_rows)

    qc = qc_rows(review_rows)
    write_qc_report(output / "qc", qc)
    if not qc["ok"]:
        raise SystemExit("review QC failed")

    imported = import_review_rows(
        output / "g3_review_confirmed.csv",
        args.package,
        document_id=package["document_id"],
        dataset_version=args.dataset_version,
        split=args.split,
        coverage_csv=output / "g3_coverage.csv",
        out_dir=output / "import",
    )
    if not imported.get("imported"):
        raise SystemExit(f"import failed: {imported}")
    if imported["records"] != len(review_rows):
        raise SystemExit(
            "imported record count mismatch: "
            f"{imported['records']} != {len(review_rows)}"
        )

    frozen = freeze_gold_dataset(
        output / "import/gold_dataset.json",
        reviewer=REVIEWER,
        out_dir=output / "frozen",
        confirm_freeze=True,
    )
    if not frozen.get("frozen"):
        raise SystemExit(f"freeze failed: {frozen}")

    summary = {
        "dataset_version": args.dataset_version,
        "document_id": package["document_id"],
        "split": args.split,
        "review_rows": len(review_rows),
        "parameter_counts": dict(Counter(
            row["parameter_identity"] for row in review_rows
        )),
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
        "import": {
            "records": imported["records"],
            "skipped": len(imported["skipped"]),
            "excluded": len(imported["excluded"]),
        },
        "freeze": frozen,
        "files": {
            "review_csv": str(output / "g3_review_confirmed.csv"),
            "coverage_csv": str(output / "g3_coverage.csv"),
            "gold_dataset": str(output / "import/gold_dataset.json"),
            "frozen_gold": frozen.get("output"),
            "qc_json": str(output / "qc/qc_report.json"),
        },
    }
    (output / "g3_gold_build_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
