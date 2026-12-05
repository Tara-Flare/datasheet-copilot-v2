"""G1 evaluation CLI.

Run with:
    PYTHONPATH=backend python -m app.evaluation.cli --help
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.evaluation.annotation import write_annotation_package
from app.evaluation.coverage import CoverageManager
from app.evaluation.evaluator import (
    evaluate_all_stages,
    evaluate_batch,
    load_gold_dataset,
)
from app.evaluation.e5_diagnostic import build_e5_missed_report
from app.evaluation.evidence_mapper import (
    map_legacy_gold,
    map_tps7a02_table9,
)
from app.evaluation.gold_adapter import (
    adapt_legacy_gold,
    adapt_tps7a02_table9,
    merge_gold_datasets,
)
from app.evaluation.prediction_adapter import load_e5_predictions
from app.evaluation.report import (
    write_evaluation_artifacts,
    write_gold_artifacts,
)
from app.evaluation.review import (
    freeze_gold_dataset,
    import_review_rows,
    load_review_csv,
    qc_rows,
    write_coverage_template,
    write_qc_report,
)
from app.evaluation.schemas import EvaluationScope
from app.evaluation.suggestions import build_suggestion_package
from app.evaluation.test_set import build_test_set


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="app.evaluation.cli",
        description="LDO Gold adaptation and independent evaluation",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    adapt = sub.add_parser(
        "adapt-gold",
        help="read-only adapt legacy Gold sources",
    )
    adapt.add_argument("--legacy-gold")
    adapt.add_argument("--table9-gold")
    adapt.add_argument("--legacy-evidence-map")
    adapt.add_argument("--table9-evidence-map")
    adapt.add_argument(
        "--tps7a02-document-id",
        default="tps7a02",
    )
    adapt.add_argument(
        "--dataset-version",
        default="ldo-gold-g1-20261205",
    )
    adapt.add_argument("--out", required=True)

    map_evidence = sub.add_parser(
        "map-evidence",
        help="map legacy Gold rows to V2 EvidenceStore IDs",
    )
    map_evidence.add_argument("--legacy-gold")
    map_evidence.add_argument("--legacy-repo")
    map_evidence.add_argument("--draft-dir")
    map_evidence.add_argument("--cache-dir")
    map_evidence.add_argument("--table9-gold")
    map_evidence.add_argument("--tps7a02-pdf")
    map_evidence.add_argument("--tps7a02-cache-dir")
    map_evidence.add_argument("--out", required=True)

    coverage = sub.add_parser(
        "coverage",
        help="write coverage report for a Gold dataset",
    )
    coverage.add_argument("--gold-dataset", required=True)
    coverage.add_argument("--out", required=True)

    evaluate = sub.add_parser(
        "evaluate",
        help="evaluate a run against a Gold dataset",
    )
    evaluate.add_argument("--gold-dataset", required=True)
    evaluate.add_argument("--run-dir", required=True)
    evaluate.add_argument(
        "--stage",
        choices=["candidate", "validated", "committed", "all"],
        default="validated",
    )
    evaluate.add_argument("--document-id")
    evaluate.add_argument("--document", action="append", default=[])
    evaluate.add_argument("--parameter", action="append", default=[])
    evaluate.add_argument(
        "--source-scope",
        default="document",
        help=(
            "explicit Gold/Prediction scope; use 'document' to compare all "
            "annotated scopes and exclude unannotated prediction scopes"
        ),
    )
    evaluate.add_argument("--out", required=True)

    annotation = sub.add_parser(
        "annotation",
        help="build source-only annotation review package",
    )
    annotation.add_argument("--pdf", required=True)
    annotation.add_argument("--cache-dir")
    annotation.add_argument("--stem")
    annotation.add_argument("--document-id")
    annotation.add_argument(
        "--split",
        choices=["development", "test", "unassigned"],
        default="development",
    )
    annotation.add_argument("--out", required=True)

    suggestion = sub.add_parser(
        "suggestion-package",
        help="apply a review-suggestions CSV and rebuild evidence/annotation",
    )
    suggestion.add_argument("--pdf", required=True)
    suggestion.add_argument("--suggestions", required=True)
    suggestion.add_argument("--cache-dir")
    suggestion.add_argument("--document-id")
    suggestion.add_argument(
        "--split",
        choices=["development", "test", "unassigned"],
        default="development",
    )
    suggestion.add_argument("--out", required=True)

    missed = sub.add_parser(
        "e5-missed",
        help="diagnostic check of historical E5 missed extractions",
    )
    missed.add_argument("--package", required=True)
    missed.add_argument("--run-dir", required=True)
    missed.add_argument("--out", required=True)

    qc = sub.add_parser(
        "annotation-qc",
        help="quality-check a human review CSV",
    )
    qc.add_argument("--review-csv", required=True)
    qc.add_argument("--out", required=True)

    template = sub.add_parser(
        "annotation-coverage-template",
        help="write a document x parameter x source_scope coverage CSV",
    )
    template.add_argument("--package", required=True)
    template.add_argument("--document-id")
    template.add_argument("--out", required=True)

    review_import = sub.add_parser(
        "annotation-import",
        help="import only human-confirmed review rows as Gold",
    )
    review_import.add_argument("--review-csv", required=True)
    review_import.add_argument("--package", required=True)
    review_import.add_argument("--coverage-csv")
    review_import.add_argument("--document-id", required=True)
    review_import.add_argument("--dataset-version", required=True)
    review_import.add_argument(
        "--split",
        choices=["development", "test", "unassigned"],
        default="test",
    )
    review_import.add_argument("--out", required=True)

    freeze = sub.add_parser(
        "annotation-freeze",
        help="freeze a fully confirmed and fully covered Gold dataset",
    )
    freeze.add_argument("--gold-dataset", required=True)
    freeze.add_argument("--reviewer", required=True)
    freeze.add_argument("--out", required=True)
    freeze.add_argument("--confirm-freeze", action="store_true")

    test_set = sub.add_parser(
        "test-set",
        help="build document-isolated test-set annotation packages",
    )
    test_set.add_argument("--manifest", required=True)
    test_set.add_argument("--base-dir")
    test_set.add_argument("--cache-dir")
    test_set.add_argument("--out", required=True)

    return parser


def _run_adapt(args) -> dict:
    datasets = []
    if args.legacy_gold:
        datasets.append(
            adapt_legacy_gold(
                args.legacy_gold,
                evidence_map_path=args.legacy_evidence_map,
            )
        )
    if args.table9_gold:
        datasets.append(
            adapt_tps7a02_table9(
                args.table9_gold,
                document_id=args.tps7a02_document_id,
                evidence_map_path=args.table9_evidence_map,
            )
        )
    if not datasets:
        raise SystemExit("provide --legacy-gold and/or --table9-gold")
    if len(datasets) == 1:
        dataset = datasets[0].model_copy(update={
            "dataset_version": args.dataset_version,
        })
    else:
        dataset = merge_gold_datasets(
            datasets,
            dataset_version=args.dataset_version,
        )
    coverage = CoverageManager(dataset).report()
    files = write_gold_artifacts(args.out, dataset, coverage)
    return {
        "dataset_version": dataset.dataset_version,
        "documents": len(dataset.documents),
        "records": len(dataset.records),
        "eligible_records": sum(
            1 for record in dataset.records
            if record.evaluation_eligible
        ),
        "coverage_status_counts": coverage["status_counts"],
        "files": files,
    }


def _run_map_evidence(args) -> dict:
    output = Path(args.out)
    output.mkdir(parents=True, exist_ok=True)
    summary = {}
    if args.legacy_gold:
        if not args.legacy_repo or not args.draft_dir or not args.cache_dir:
            raise SystemExit(
                "legacy mapping requires --legacy-repo, "
                "--draft-dir and --cache-dir"
            )
        legacy = map_legacy_gold(
            legacy_repo=args.legacy_repo,
            legacy_gold_path=args.legacy_gold,
            draft_dir=args.draft_dir,
            cache_dir=args.cache_dir,
            output_path=output / "legacy_evidence_map.json",
        )
        summary["legacy"] = {
            sample: {
                "mapped": value.get("mapped", 0),
                "unmapped": value.get("unmapped", 0),
                "record_count": value.get("record_count", 0),
            }
            for sample, value in legacy.get("samples", {}).items()
        }
    if args.table9_gold:
        if not args.tps7a02_pdf or not args.tps7a02_cache_dir:
            raise SystemExit(
                "table9 mapping requires --tps7a02-pdf and "
                "--tps7a02-cache-dir"
            )
        table9 = map_tps7a02_table9(
            table9_gold_path=args.table9_gold,
            pdf_path=args.tps7a02_pdf,
            cache_dir=args.tps7a02_cache_dir,
            output_path=output / "table9_evidence_map.json",
        )
        summary["table9"] = table9.get("samples", {}).get(
            "tps7a02", {}
        )
    (output / "mapping_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {
        "summary": summary,
        "legacy_evidence_map": (
            str(output / "legacy_evidence_map.json")
            if args.legacy_gold else None
        ),
        "table9_evidence_map": (
            str(output / "table9_evidence_map.json")
            if args.table9_gold else None
        ),
        "mapping_summary": str(output / "mapping_summary.json"),
    }


def _run_coverage(args) -> dict:
    dataset = load_gold_dataset(args.gold_dataset)
    coverage = CoverageManager(dataset).report()
    files = write_gold_artifacts(args.out, dataset, coverage)
    return {
        "dataset_version": dataset.dataset_version,
        "coverage_status_counts": coverage["status_counts"],
        "files": files,
    }


def _scope(args) -> EvaluationScope:
    documents = list(args.document or [])
    if not documents and args.document_id:
        documents = [args.document_id]
    return EvaluationScope(
        document_ids=documents,
        parameter_identities=list(args.parameter or []),
        source_scope=getattr(args, "source_scope", "document"),
        stage=(
            "validated" if args.stage == "all" else args.stage
        ),
    )


def _run_evaluate(args) -> dict:
    dataset = load_gold_dataset(args.gold_dataset)
    scope = _scope(args)
    output = Path(args.out)
    output.mkdir(parents=True, exist_ok=True)

    if args.stage == "all":
        batches = [
            load_e5_predictions(
                args.run_dir,
                stage=stage,
                document_id=args.document_id,
            )
            for stage in ("candidate", "validated", "committed")
        ]
        combined = evaluate_all_stages(
            dataset,
            batches,
            scope=scope,
        )
        files = {}
        for report in combined["reports"]:
            stage_dir = output / report["stage"]
            stage_files = write_evaluation_artifacts(
                stage_dir,
                report,
            )
            files[report["stage"]] = stage_files
        (output / "evaluation_all_stages.json").write_text(
            json.dumps(combined, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return {
            "dataset_version": dataset.dataset_version,
            "stages": [report["stage"] for report in combined["reports"]],
            "files": files,
            "all_stages": str(output / "evaluation_all_stages.json"),
        }

    batch = load_e5_predictions(
        args.run_dir,
        stage=args.stage,
        document_id=args.document_id,
    )
    result = evaluate_batch(
        dataset,
        batch,
        stage=args.stage,
        scope=scope,
    )
    files = write_evaluation_artifacts(output, result)
    return {
        "dataset_version": dataset.dataset_version,
        "stage": result["stage"],
        "official": result["metrics"]["official"],
        "diagnostic": result["metrics"]["diagnostic"],
        "not_evaluable": result["metrics"]["not_evaluable"],
        "files": files,
    }


def _run_annotation(args) -> dict:
    return write_annotation_package(
        args.pdf,
        args.out,
        cache_dir=args.cache_dir,
        stem=args.stem,
        document_id=args.document_id,
        split=args.split,
    )


def _run_suggestion_package(args) -> dict:
    return build_suggestion_package(
        args.pdf,
        args.suggestions,
        args.out,
        cache_dir=args.cache_dir,
        document_id=args.document_id,
        split=args.split,
    )


def _run_e5_missed(args) -> dict:
    return build_e5_missed_report(
        args.package,
        args.run_dir,
        args.out,
    )


def _run_annotation_qc(args) -> dict:
    rows = load_review_csv(args.review_csv)
    summary = qc_rows(rows)
    files = write_qc_report(args.out, summary)
    return {
        "ok": summary["ok"],
        "row_count": summary["row_count"],
        "status_counts": summary["status_counts"],
        "errors": len(summary["errors"]),
        "warnings": len(summary["warnings"]),
        "high_risk": len(summary["high_risk"]),
        "files": files,
    }


def _run_coverage_template(args) -> dict:
    return write_coverage_template(
        args.package,
        args.out,
        document_id=args.document_id,
    )


def _run_annotation_import(args) -> dict:
    return import_review_rows(
        args.review_csv,
        args.package,
        document_id=args.document_id,
        dataset_version=args.dataset_version,
        split=args.split,
        coverage_csv=args.coverage_csv,
        out_dir=args.out,
    )


def _run_annotation_freeze(args) -> dict:
    return freeze_gold_dataset(
        args.gold_dataset,
        reviewer=args.reviewer,
        out_dir=args.out,
        confirm_freeze=args.confirm_freeze,
    )


def _run_test_set(args) -> dict:
    return build_test_set(
        args.manifest,
        output_dir=args.out,
        cache_dir=args.cache_dir,
        base_dir=args.base_dir,
    )


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "adapt-gold":
        payload = _run_adapt(args)
    elif args.command == "map-evidence":
        payload = _run_map_evidence(args)
    elif args.command == "coverage":
        payload = _run_coverage(args)
    elif args.command == "evaluate":
        payload = _run_evaluate(args)
    elif args.command == "annotation":
        payload = _run_annotation(args)
    elif args.command == "suggestion-package":
        payload = _run_suggestion_package(args)
    elif args.command == "e5-missed":
        payload = _run_e5_missed(args)
    elif args.command == "annotation-qc":
        payload = _run_annotation_qc(args)
    elif args.command == "annotation-coverage-template":
        payload = _run_coverage_template(args)
    elif args.command == "annotation-import":
        payload = _run_annotation_import(args)
    elif args.command == "annotation-freeze":
        payload = _run_annotation_freeze(args)
    elif args.command == "test-set":
        payload = _run_test_set(args)
    else:
        raise SystemExit(f"unknown command: {args.command}")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
