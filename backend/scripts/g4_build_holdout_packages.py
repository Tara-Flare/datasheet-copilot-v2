"""Build G4 held-out source-only review packages with spec-aligned enrichment."""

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

from app.evaluation.annotation import (  # noqa: E402
    _html_table,
    _write_csv,
    write_annotation_package,
)
from app.evaluation.evidence_rules import (  # noqa: E402
    extract_footnote_markers,
    footnote_condition_clauses,
    parse_table_defaults,
    resolve_conditions,
    split_condition_text,
)
from app.parsing.logical_rows import read_pdf_page_lines  # noqa: E402
from app.parsing.pdf_ingest import PdfIngestService  # noqa: E402


def _enrich(
    row: dict[str, Any],
    *,
    store,
    index,
    page_lines_cache: dict[int, list[str]],
) -> dict[str, Any]:
    defaults: list[str] = row.get("_table_defaults") or []
    row_conditions = split_condition_text(row.get("raw_conditions"))
    table_id = row.get("table_id")
    table = index.get_table(table_id) if table_id is not None else None
    if not defaults and table is not None and table.section_id:
        section = index.get_section(table.section_id)
        if section is not None:
            defaults = parse_table_defaults(
                section.text.splitlines()
            )["conditions"]
    evidence = None
    evidence_id = row.get("primary_evidence_id")
    if evidence_id:
        try:
            evidence = store.get(evidence_id)
        except Exception:  # noqa: BLE001 - evidence boundary
            evidence = None
    table_footnotes = (
        store.footnotes_for_table(int(table_id))
        if table_id is not None else []
    )
    marker_text = " ".join([
        " ".join(defaults),
        row.get("raw_row_text") or "",
        row.get("raw_conditions") or "",
    ])
    markers = extract_footnote_markers(marker_text)
    footnotes = [
        note for note in table_footnotes
        if extract_footnote_markers(note.text) & markers
    ]
    footnote_conditions: list[str] = []
    for note in footnotes:
        footnote_conditions.extend(
            footnote_condition_clauses(note.text)
        )
    resolved = resolve_conditions(
        defaults,
        row_conditions,
        footnote_conditions,
    )
    flags = list(row.get("auto_qc_flags") or [])
    if markers and not footnotes:
        flags.append("footnote_marker_unbound")
    if table is not None:
        if table.fragments_for_row(int(row.get("row_index") or 0)):
            flags.append("merged_cell_review")
        if len(table.page_numbers) > 1:
            flags.append("cross_page_continuation")
        section = (
            index.get_section(table.section_id)
            if table.section_id else None
        )
        if section and "continued" in section.title.casefold():
            flags.append("cross_page_continuation")
        columns = " ".join(table.columns).casefold()
        if "part" in columns or "orderable" in columns:
            flags.append("variant_scope_unverified")
    if len(index.variants) > 1:
        flags.append("variant_scope_unverified")
    if not row.get("raw_unit"):
        flags.append("unit_missing")
    if not row.get("raw_conditions"):
        flags.append("row_conditions_missing")
    if resolved["effective_conditions"]:
        flags = [
            flag for flag in flags
            if flag not in {"no_conditions", "row_conditions_missing"}
        ]
        if defaults and not row.get("raw_conditions"):
            flags.append("table_conditions_inherited")
    if row.get("suggested_review_status") == "reject":
        flags.append("suggested_exclude")
    enriched = {
        **row,
        "spec_version": "extraction-spec/v1",
        "variant_scope": "*",
        "table_default_conditions": defaults,
        "row_conditions": row_conditions,
        "footnote_conditions": footnote_conditions,
        "effective_conditions": resolved["effective_conditions"],
        "condition_sources": resolved["condition_sources"],
        "condition_overrides": resolved["overrides"],
        "applicable_footnote_ids": [
            note.evidence_id for note in footnotes
        ],
        "applicable_footnote_texts": [note.text for note in footnotes],
        "exclusion_reason": (
            str(row.get("suggestion_reason") or row.get("review_hint") or "")
            if row.get("suggested_review_status") == "reject" else ""
        ),
        "auto_qc_flags": list(dict.fromkeys(flags)),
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
    }
    enriched.pop("_table_defaults", None)
    return enriched


def _enrich_draft(
    draft: dict[str, Any],
    rows_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    row = rows_by_id.get(str(draft.get("source_annotation_id") or ""), {})
    flags = list(draft.get("auto_qc_flags") or [])
    flags.extend(
        flag for flag in (row.get("auto_qc_flags") or [])
        if flag not in flags
    )
    return {
        **draft,
        "spec_version": "extraction-spec/v1",
        "variant_scope": row.get("variant_scope", "*"),
        "table_default_conditions": row.get("table_default_conditions", []),
        "row_conditions": row.get("row_conditions", []),
        "footnote_conditions": row.get("footnote_conditions", []),
        "effective_conditions": row.get("effective_conditions", []),
        "condition_sources": row.get("condition_sources", {}),
        "condition_overrides": row.get("condition_overrides", []),
        "applicable_footnote_ids": row.get("applicable_footnote_ids", []),
        "applicable_footnote_texts": row.get(
            "applicable_footnote_texts", []
        ),
        "exclusion_reason": (
            str(draft.get("suggestion_reason") or "")
            if draft.get("suggested_review_status") == "reject" else ""
        ),
        "auto_qc_flags": list(dict.fromkeys(flags)),
        "review_status": "unreviewed",
        "reviewer": "",
        "second_reviewer": "",
        "adjudication": "",
        "review_notes": "",
        "rejected_reason": "",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--cache-dir", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--zip", dest="zip_path")
    args = parser.parse_args(argv)

    manifest = json.loads(
        Path(args.manifest).read_text(encoding="utf-8")
    )
    output = Path(args.out)
    output.mkdir(parents=True, exist_ok=True)
    entries = []
    for item in manifest.get("documents", []):
        document_id = str(item["document_id"])
        pdf_path = Path(item["pdf"])
        stem = document_id.replace(":", "_")
        package_dir = output / "packages" / stem
        result = write_annotation_package(
            pdf_path,
            package_dir,
            cache_dir=args.cache_dir,
            stem=stem,
            document_id=document_id,
            split="test",
        )
        package_path = package_dir / f"{stem}_annotation_package.json"
        package = json.loads(package_path.read_text(encoding="utf-8"))
        ingest = PdfIngestService(cache_dir=args.cache_dir).ingest(pdf_path)
        index, store = ingest.index, ingest.evidence_store

        rows = []
        line_cache: dict[int, list[str]] = {}
        for row in package.get("rows", []):
            page = int(row.get("page") or 0)
            if page not in line_cache:
                line_cache[page] = read_pdf_page_lines(pdf_path, page)
            defaults = parse_table_defaults(
                line_cache[page]
            )["conditions"]
            row["_table_defaults"] = defaults
            rows.append(_enrich(
                row,
                store=store,
                index=index,
                page_lines_cache=line_cache,
            ))
        rows_by_id = {
            str(row.get("annotation_id")): row for row in rows
        }
        drafts = [
            _enrich_draft(draft, rows_by_id)
            for draft in package.get("draft_rows", [])
        ]
        package.update({
            "schema": "ldo-annotation-package/g4",
            "spec_version": "extraction-spec/v1",
            "split": "test",
            "holdout": True,
            "rows": rows,
            "draft_rows": drafts,
            "row_count": len(rows),
            "draft_row_count": len(drafts),
            "notes": [
                "Source-only held-out package; no Candidate or Gold answer.",
                "Common conditions are recorded as written and not expanded.",
                "Footnotes are bound only by row markers.",
                "Variant scope and missing-spec coverage require human review.",
            ],
        })
        package_path.write_text(
            json.dumps(package, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        review_fields = list(rows[0]) if rows else []
        _write_csv(
            package_dir / f"{stem}_annotation_review.csv",
            rows,
            review_fields,
        )
        draft_fields = list(drafts[0]) if drafts else []
        _write_csv(
            package_dir / f"{stem}_annotation_draft.csv",
            drafts,
            draft_fields,
        )
        (package_dir / f"{stem}_annotation_review.html").write_text(
            "<!doctype html><meta charset='utf-8'>"
            f"<h1>{stem} held-out review</h1>"
            "<p>Source-only; unreviewed; common conditions not expanded.</p>"
            + _html_table(rows, [
                ("annotation_id", "ID"),
                ("parameter_identity", "Parameter"),
                ("page", "Page"),
                ("table_id", "Table"),
                ("row_index", "Row"),
                ("scope_class", "Scope"),
                ("raw_row_text", "Raw row"),
                ("effective_conditions", "Effective conditions"),
                ("applicable_footnote_ids", "Footnotes"),
                ("suggested_review_status", "Suggestion"),
                ("exclusion_reason", "Exclusion / note"),
                ("auto_qc_flags", "QC flags"),
            ]),
            encoding="utf-8",
        )
        (package_dir / f"{stem}_annotation_draft.html").write_text(
            "<!doctype html><meta charset='utf-8'>"
            f"<h1>{stem} held-out draft</h1>"
            "<p>Suggestions only; unreviewed; not Gold.</p>"
            + _html_table(drafts, [
                ("source_annotation_id", "Source row"),
                ("parameter_identity", "Parameter"),
                ("page", "Page"),
                ("table_id", "Table"),
                ("row_index", "Row"),
                ("suggested_value", "Value"),
                ("suggested_value_type", "Type"),
                ("suggested_unit", "Unit"),
                ("effective_conditions", "Effective conditions"),
                ("applicable_footnote_ids", "Footnotes"),
                ("suggested_review_status", "Suggestion"),
                ("exclusion_reason", "Exclusion / note"),
                ("auto_qc_flags", "QC flags"),
            ]),
            encoding="utf-8",
        )
        (package_dir / "README.md").write_text(
            f"# {stem} G4 Held-out Review Package\n\n"
            "- split: `test`\n"
            "- source-only; all rows unreviewed\n"
            "- common conditions are not expanded into other rows\n"
            "- footnotes are bound by row marker only\n\n"
            "Use `tps7a02...`-style QC/import workflow after human review.\n"
            "Do not auto-confirm or freeze.\n",
            encoding="utf-8",
        )
        entries.append({
            "document_id": document_id,
            "vendor": item.get("vendor"),
            "part_number": item.get("part_number"),
            "pdf": str(pdf_path),
            "package_dir": str(package_dir),
            "review_rows": len(rows),
            "draft_rows": len(drafts),
            "parameter_counts": dict(Counter(
                row["parameter_identity"] for row in rows
            )),
            "qc_flags": dict(Counter(
                flag
                for row in rows
                for flag in (row.get("auto_qc_flags") or [])
            )),
        })

    result = {
        "schema": "g4-holdout-packages/v1",
        "spec_version": "extraction-spec/v1",
        "documents": entries,
        "total_review_rows": sum(e["review_rows"] for e in entries),
        "total_draft_rows": sum(e["draft_rows"] for e in entries),
    }
    (output / "holdout_manifest.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (output / "README.md").write_text(
        "# G4 Held-out Review Packages\n\n"
        "- MCP1700 / SPX3819 / TLV702\n"
        "- Source-only; no Gold answers; no Candidate.\n"
        "- Common conditions, row conditions, footnotes and exclusion reasons "
        "are included.\n"
        "- Human review is required; no automatic approval or freeze.\n",
        encoding="utf-8",
    )
    if args.zip_path:
        import zipfile

        zip_path = Path(args.zip_path)
        zip_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(output.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(output.parent))
        result["zip"] = str(zip_path)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
