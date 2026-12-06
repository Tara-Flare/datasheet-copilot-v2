"""Import, QC and freeze the three G5 held-out six-parameter Gold datasets."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.evaluation.review import (  # noqa: E402
    freeze_gold_dataset,
    import_review_rows,
    qc_rows,
    write_qc_report,
)
from app.parsing.pdf_ingest import PdfIngestService  # noqa: E402


DOCUMENTS = {
    "test:microchip_mcp1700": "mcp1700-sixparam-gold-g5-20261206",
    "test:maxlinear_spx3819": "spx3819-sixparam-gold-g5-20261206",
    "test:ti_tlv702": "tlv702-sixparam-gold-g5-20261206",
}
REVIEWER = "g5_user_confirmation"


def _read_csv(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _package_path(holdout_root: Path, sample_id: str) -> Path:
    folder = holdout_root / "packages" / sample_id.replace(":", "_")
    return next(folder.glob("*_annotation_package.json"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--review-root", required=True)
    parser.add_argument("--holdout-root", required=True)
    parser.add_argument("--cache-dir", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    review_root = Path(args.review_root)
    holdout_root = Path(args.holdout_root)
    output = Path(args.out)
    output.mkdir(parents=True, exist_ok=True)

    summaries = {}
    combined_hashes = {}
    total_records = 0
    for sample_id, dataset_version in DOCUMENTS.items():
        folder = review_root / "review" / sample_id.replace(":", "_")
        review_csv = folder / "formal_review.csv"
        coverage_csv = folder / "coverage.csv"
        package_path = _package_path(holdout_root, sample_id)
        package = json.loads(package_path.read_text(encoding="utf-8"))
        ingest = PdfIngestService(cache_dir=args.cache_dir).ingest(
            package["pdf_path"]
        )
        document_id = ingest.index.document_id
        rows = _read_csv(review_csv)
        qc = qc_rows(rows)
        doc_out = output / sample_id.replace(":", "_")
        write_qc_report(doc_out / "qc", qc)
        if not qc["ok"]:
            raise SystemExit(f"QC failed for {sample_id}")
        if any(
            str(row.get("review_status")) != "confirmed" for row in rows
        ):
            raise SystemExit(f"unconfirmed rows remain for {sample_id}")
        imported = import_review_rows(
            review_csv,
            package_path,
            document_id=document_id,
            dataset_version=dataset_version,
            split="test",
            coverage_csv=coverage_csv,
            out_dir=doc_out / "import",
        )
        if not imported.get("imported"):
            raise SystemExit(f"import failed for {sample_id}: {imported}")
        if imported["records"] != len(rows):
            raise SystemExit(
                f"record count mismatch for {sample_id}: "
                f"{imported['records']} != {len(rows)}"
            )
        frozen = freeze_gold_dataset(
            doc_out / "import/gold_dataset.json",
            reviewer=REVIEWER,
            out_dir=doc_out / "frozen",
            confirm_freeze=True,
        )
        if not frozen.get("frozen"):
            raise SystemExit(f"freeze failed for {sample_id}: {frozen}")
        frozen_path = Path(frozen["output"])
        frozen_payload = json.loads(frozen_path.read_text(encoding="utf-8"))
        coverage_counts = Counter(
            entry["status"] for entry in frozen_payload["coverage"]
        )
        parameter_counts = Counter(
            record["parameter_identity"]
            for record in frozen_payload["records"]
        )
        combined_hashes[sample_id] = frozen["sha256"]
        total_records += len(frozen_payload["records"])
        summaries[sample_id] = {
            "sample_id": sample_id,
            "document_id": document_id,
            "dataset_version": dataset_version,
            "split": "test",
            "review_rows": len(rows),
            "records": len(frozen_payload["records"]),
            "parameter_counts": dict(parameter_counts),
            "coverage_status_counts": dict(coverage_counts),
            "qc": {
                "ok": qc["ok"],
                "errors": len(qc["errors"]),
                "warnings": len(qc["warnings"]),
                "high_risk": len(qc["high_risk"]),
            },
            "freeze": frozen,
            "files": {
                "review_csv": str(review_csv),
                "coverage_csv": str(coverage_csv),
                "package_json": str(package_path),
                "gold_dataset": str(doc_out / "import/gold_dataset.json"),
                "frozen_gold": str(frozen_path),
                "qc_json": str(doc_out / "qc/qc_report.json"),
            },
        }

    combined = hashlib.sha256(
        json.dumps(
            combined_hashes,
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    manifest = {
        "schema": "g5-heldout-gold-manifest/v1",
        "created_date": "2026-12-06",
        "reviewer": REVIEWER,
        "documents": summaries,
        "total_records": total_records,
        "per_document_sha256": combined_hashes,
        "combined_sha256": combined,
        "constraints": {
            "g3_frozen_gold_modified": False,
            "g4_candidate_modified": False,
            "e5_e6_scenes_modified": False,
        },
    }
    (output / "g5_holdout_gold_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
