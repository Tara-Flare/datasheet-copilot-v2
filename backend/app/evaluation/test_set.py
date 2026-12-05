"""Build a document-isolated test-set annotation workspace."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.evaluation.annotation import write_annotation_package
from app.evaluation.coverage import MVP_PARAMETERS
from app.evaluation.report import write_gold_artifacts
from app.evaluation.schemas import (
    CoverageEntry,
    GoldDataset,
    GoldDocument,
)


def build_test_set(
    manifest_path: str | Path,
    *,
    output_dir: str | Path,
    cache_dir: str | Path | None = None,
    base_dir: str | Path | None = None,
) -> dict[str, Any]:
    manifest = json.loads(
        Path(manifest_path).read_text(encoding="utf-8")
    )
    development_ids = set(manifest.get("development_document_ids") or [])
    documents: list[GoldDocument] = []
    coverage: list[CoverageEntry] = []
    entries: list[dict[str, Any]] = []
    root = Path(base_dir) if base_dir is not None else Path.cwd()
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    for item in manifest.get("documents", []):
        document_id = str(item["document_id"])
        if document_id in development_ids:
            raise ValueError(
                f"test document overlaps development: {document_id}"
            )
        pdf_path = Path(item["pdf"])
        if not pdf_path.is_absolute():
            pdf_path = root / pdf_path
        annotation_dir = output / "annotation" / document_id.replace(":", "_")
        package = write_annotation_package(
            pdf_path,
            annotation_dir,
            cache_dir=cache_dir,
            stem=document_id.replace(":", "_"),
            document_id=document_id,
            split="test",
        )
        documents.append(
            GoldDocument(
                document_id=document_id,
                sample_id=document_id,
                vendor=item.get("vendor"),
                part_number=item.get("part_number"),
                model=item.get("part_number"),
                document_version=item.get("document_version"),
                pdf_sha256=package.get("pdf_sha256"),
                page_count=int(package.get("page_count") or 0),
                split="test",
                source_scope="document",
                coverage_status="unannotated",
            )
        )
        for parameter in MVP_PARAMETERS:
            coverage.append(
                CoverageEntry(
                    document_id=document_id,
                    parameter_identity=parameter,
                    source_scope="document",
                    status="unannotated",
                    reason="TEST_SET_REQUIRES_HUMAN_ANNOTATION",
                    gold_record_count=0,
                    expected_scope="document",
                    split="test",
                )
            )
        entries.append({
            "document_id": document_id,
            "vendor": item.get("vendor"),
            "part_number": item.get("part_number"),
            "pdf_path": str(pdf_path),
            "pdf_sha256": package.get("pdf_sha256"),
            "page_count": package.get("page_count"),
            "annotation_rows": package.get("row_count"),
            "annotation_draft_rows": package.get("draft_row_count"),
            "annotation_parameter_counts": package.get(
                "parameter_counts"
            ),
            "annotation_files": package.get("files"),
        })

    dataset = GoldDataset(
        dataset_version=str(
            manifest.get("dataset_version") or "ldo-test-unannotated"
        ),
        adapter_version="eval-test-set/v1",
        documents=documents,
        records=[],
        coverage=coverage,
        splits={"test": [doc.document_id for doc in documents]},
        source={
            "kind": "held_out_test_set",
            "manifest": str(manifest_path),
            "development_document_ids": sorted(development_ids),
            "annotation_only": True,
            "notes": (
                "No Gold records exist yet. Every scope is unannotated and "
                "formal metrics are not_evaluable."
            ),
        },
        freeze={"status": "not_frozen"},
    )
    coverage_report = {
        "dataset_version": dataset.dataset_version,
        "status_counts": {"unannotated": len(coverage)},
        "entries": [
            entry.model_dump(mode="json") for entry in coverage
        ],
        "not_evaluable": list(MVP_PARAMETERS),
    }
    files = write_gold_artifacts(output / "gold", dataset, coverage_report)
    test_manifest = {
        "schema": "ldo-test-set/v1",
        "dataset_version": dataset.dataset_version,
        "split": "test",
        "development_document_ids": sorted(development_ids),
        "documents": entries,
        "gold_manifest": files["gold_dataset"],
        "notes": [
            "These documents did not participate in development.",
            "Annotation packages are source-only and unreviewed.",
            "No formal metrics may be computed until human Gold is frozen.",
        ],
    }
    (output / "test_set_manifest.json").write_text(
        json.dumps(test_manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {
        "dataset_version": dataset.dataset_version,
        "documents": len(documents),
        "annotation_rows": sum(
            entry.get("annotation_rows") or 0 for entry in entries
        ),
        "draft_rows": sum(
            entry.get("annotation_draft_rows") or 0 for entry in entries
        ),
        "test_manifest": str(output / "test_set_manifest.json"),
        "gold_manifest": files["gold_dataset"],
        "entries": entries,
    }
