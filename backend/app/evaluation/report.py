"""JSON/Markdown/CSV writers for G1 evaluation artifacts."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from app.evaluation.evaluator import gold_summary
from app.evaluation.schemas import GoldDataset


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def write_gold_artifacts(
    output_dir: str | Path,
    dataset: GoldDataset,
    coverage_report: dict[str, Any],
) -> dict[str, str]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    summary = gold_summary(dataset)
    _write_json(output / "gold_dataset.json", dataset.model_dump(mode="json"))
    _write_json(output / "gold_adaptation_stats.json", summary)
    _write_json(output / "coverage.json", coverage_report)

    lines = [
        "# Gold Adaptation Coverage",
        "",
        f"- dataset_version: `{dataset.dataset_version}`",
        f"- adapter_version: `{dataset.adapter_version}`",
        f"- documents: {summary['documents']}",
        f"- records: {summary['records']}",
        f"- eligible records: {summary['eligible_records']}",
        "",
        "## Status Counts",
        "",
    ]
    for status, count in sorted(
        coverage_report.get("status_counts", {}).items()
    ):
        lines.append(f"- `{status}`: {count}")
    lines.extend([
        "",
        "## Coverage Matrix",
        "",
        "| Document | Parameter | Scope | Status | Records | Reason |",
        "|---|---|---|---|---:|---|",
    ])
    for entry in coverage_report.get("entries", []):
        lines.append(
            "| {document_id} | {parameter_identity} | {source_scope} | "
            "{status} | {gold_record_count} | {reason} |".format(**entry)
        )
    lines.extend([
        "",
        "> `partial` / `unannotated` / `out_of_scope` scopes do not produce "
        "formal P/R/F1.",
    ])
    (output / "coverage.md").write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )
    return {
        "gold_dataset": str(output / "gold_dataset.json"),
        "gold_adaptation_stats": str(
            output / "gold_adaptation_stats.json"
        ),
        "coverage_json": str(output / "coverage.json"),
        "coverage_md": str(output / "coverage.md"),
    }


def _metric_lines(report: dict[str, Any]) -> list[str]:
    metrics = report["metrics"]
    official = metrics["official"]
    diagnostic = metrics["diagnostic"]
    lines = [
        f"## Stage: `{report['stage']}`",
        "",
        f"- Gold records: {metrics['gold_count']}",
        f"- Comparable predictions: {metrics['prediction_count']}",
        f"- Excluded out-of-scope predictions: "
        f"{metrics.get('excluded_prediction_count', 0)}",
        f"- Formal evaluable: {official['formal_evaluable']}",
        "",
        "| Metric | Official | Diagnostic |",
        "|---|---:|---:|",
        f"| TP | {official['tp']} | {diagnostic['tp']} |",
        f"| FP | {official['fp']} | {diagnostic['fp']} |",
        f"| FN | {official['fn']} | {diagnostic['fn']} |",
        f"| Precision | {official['precision']} | {diagnostic['precision']} |",
        f"| Recall | {official['recall']} | {diagnostic['recall']} |",
        f"| F1 | {official['f1']} | {diagnostic['f1']} |",
        "",
        "### Field Accuracy",
        "",
        "| Field | Linked | Correct | Accuracy | Ambiguous keys |",
        "|---|---:|---:|---:|---:|",
    ]
    for field, item in metrics["field_accuracy"].items():
        lines.append(
            f"| {field} | {item['linked']} | {item['correct']} | "
            f"{item['accuracy']} | {item['ambiguous_keys']} |"
        )
    lines.extend([
        "",
        "### Errors",
        "",
        f"- missing: {len(metrics['errors']['missing'])}",
        f"- extra: {len(metrics['errors']['extra'])}",
        f"- duplicate: {len(metrics['errors']['duplicate'])}",
        f"- ambiguous: {len(metrics['errors']['ambiguous'])}",
        f"- out_of_scope: "
        f"{metrics.get('excluded_prediction_count', 0)}",
        f"- not_evaluable: {metrics['not_evaluable']}",
        f"- reason: {metrics['not_evaluable_reason']}",
        "",
        "### Out-of-scope Predictions",
        "",
    ])
    for item in metrics.get("out_of_scope_predictions", []):
        lines.append(
            f"- `{item['prediction_id']}`: {item['reason']} "
            f"(scope={item.get('prediction_scope')})"
        )
    lines.extend([
        "",
        "### Ingestion Quality",
        "",
    ])
    for key, value in metrics["ingestion_quality"].items():
        lines.append(f"- `{key}`: {value}")
    return lines


def write_evaluation_artifacts(
    output_dir: str | Path,
    result: dict[str, Any],
) -> dict[str, str]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    _write_json(output / "evaluation.json", result)

    lines = [
        "# LDO Evaluation Report",
        "",
        f"- dataset_version: `{result['dataset']['dataset_version']}`",
        f"- adapter_version: `{result['dataset']['adapter_version']}`",
        f"- stage: `{result['stage']}`",
        "",
        "## Coverage",
        "",
    ]
    coverage = result["coverage"]
    for status, count in sorted(
        coverage.get("status_counts", {}).items()
    ):
        lines.append(f"- `{status}`: {count}")
    lines.append("")
    lines.extend(_metric_lines(result))
    lines.extend([
        "",
        "## Limitations",
        "",
    ])
    lines.extend(f"- {item}" for item in result.get("limitations", []))
    (output / "evaluation_report.md").write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )

    metrics = result["metrics"]
    with (output / "field_accuracy.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "field",
            "linked",
            "correct",
            "accuracy",
            "ambiguous_keys",
        ])
        for field, item in metrics["field_accuracy"].items():
            writer.writerow([
                field,
                item["linked"],
                item["correct"],
                item["accuracy"],
                item["ambiguous_keys"],
            ])
    with (output / "errors.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as handle:
        writer = csv.writer(handle)
        writer.writerow(["category", "id", "reason"])
        for category in ("missing", "extra", "duplicate", "ambiguous"):
            for item in metrics["errors"][category]:
                writer.writerow([category, item, ""])
        for item in metrics.get("out_of_scope_predictions", []):
            writer.writerow([
                "out_of_scope",
                item.get("prediction_id"),
                item.get("reason"),
            ])
    return {
        "evaluation_json": str(output / "evaluation.json"),
        "evaluation_md": str(output / "evaluation_report.md"),
        "field_accuracy_csv": str(output / "field_accuracy.csv"),
        "errors_csv": str(output / "errors.csv"),
    }
