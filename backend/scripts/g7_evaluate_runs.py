"""Evaluate the G5 held-out live runs against the frozen held-out Gold.

The runs are read-only. When a run stopped at HITL, its per-parameter verdicts
are exported from the LangGraph checkpoint into an evaluation input folder; the
run state, checkpoints and exports are not modified.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections import Counter
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.cli.registry import RunRegistry  # noqa: E402
from app.evaluation.coverage import CoverageManager  # noqa: E402
from app.evaluation.evaluator import load_gold_dataset  # noqa: E402
from app.evaluation.matcher import (  # noqa: E402
    condition_matches,
    evidence_matches,
    identity_matches,
    maximum_matching,
    unit_matches,
    value_matches,
    value_type_matches,
)
from app.evaluation.metrics import compute_metrics  # noqa: E402
from app.evaluation.prediction_adapter import (  # noqa: E402
    load_e5_predictions,
)
from app.services.run_service import RunService  # noqa: E402


RUN_DIRS = {
    "test:tps7a02": "tps7a02",
    "test:microchip_mcp1700": "mcp1700",
    "test:maxlinear_spx3819": "spx3819",
    "test:ti_tlv702": "tlv702",
}


def _rate(a: int, b: int):
    return round(a / b, 4) if b else None


def _f1(p, r):
    if p is None or r is None:
        return None
    return round(2 * p * r / (p + r), 4) if p + r else 0.0


def _verdict_payload_from_snapshot(
    state_dir: Path,
    run_id: str,
) -> dict[str, Any]:
    registry = RunRegistry(state_dir / "runs.sqlite")
    record = registry.get(run_id)
    if record is None:
        raise SystemExit(f"run not found: {run_id}")
    service = RunService.from_pdf(
        record.pdf_path,
        record.to_run_config(),
        client=None,
    )
    try:
        graph = service._status_graph(service.checkpointer)
        snapshot = graph.get_state(service._thread_config(run_id))
        values = snapshot.values
        verdicts = values.get("collected_verdicts") or []
        items = (
            list(verdicts.values())
            if isinstance(verdicts, dict)
            else list(verdicts)
        )
        payload = {
            "run_id": values.get("run_id") or run_id,
            "document_id": values.get("document_id"),
            "part_number": (
                values.get("context", {}).get("part_number")
                if isinstance(values.get("context"), dict)
                else None
            ),
            "status": values.get("status"),
            "outcome": values.get("outcome"),
            "review_state": values.get("review_state"),
            "review_required": values.get("review_state") == "awaiting_action",
            "review_batch": [
                item.model_dump(mode="json")
                if hasattr(item, "model_dump")
                else item
                for item in (values.get("review_batch") or [])
            ],
            "verdicts": [
                item.model_dump(mode="json")
                if hasattr(item, "model_dump")
                else item
                for item in items
            ],
            "source": {
                "kind": "read_only_checkpoint_snapshot",
                "state_dir": str(state_dir),
                "run_id": run_id,
            },
        }
    finally:
        service.close()
    return payload


def _prepare_eval_dir(
    run_dir: Path,
    eval_root: Path,
    short_name: str,
) -> tuple[Path, dict[str, Any]]:
    eval_dir = eval_root / short_name
    eval_dir.mkdir(parents=True, exist_ok=True)
    final_path = run_dir / "final_verdict.json"
    if final_path.is_file():
        payload = json.loads(final_path.read_text(encoding="utf-8"))
        source = "final_verdict"
    else:
        run_id = (run_dir / "run_id.txt").read_text(encoding="utf-8").strip()
        payload = _verdict_payload_from_snapshot(
            run_dir / "state",
            run_id,
        )
        source = "checkpoint_snapshot"
    (eval_dir / "final_verdict.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    export_dir = eval_dir / "state" / "exports"
    export_dir.mkdir(parents=True, exist_ok=True)
    run_exports = run_dir / "exports"
    if run_exports.is_dir():
        for path in run_exports.glob("*.json"):
            target = export_dir / path.name
            if not target.exists():
                shutil.copy2(path, target)
    return eval_dir, {
        "verdict_source": source,
        "snapshot_status": payload.get("status"),
        "snapshot_review_state": payload.get("review_state"),
        "snapshot_review_batch": payload.get("review_batch") or [],
    }


def _content_compatible(gold, prediction) -> bool:
    return (
        gold.document_id == prediction.document_id
        and identity_matches(gold, prediction)
        and value_type_matches(gold, prediction)
        and value_matches(gold, prediction)
        and unit_matches(gold, prediction)
    )


def _content_metrics(gold, predictions) -> dict[str, Any]:
    match = maximum_matching(
        gold,
        predictions,
        compatible=_content_compatible,
    )
    tp = len(match.pairs)
    fp = len(match.unmatched_predictions)
    fn = len(match.unmatched_gold)
    precision = _rate(tp, tp + fp)
    recall = _rate(tp, tp + fn)
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "f1": _f1(precision, recall),
    }


def _weakest_mismatch(gold, prediction) -> str:
    if not identity_matches(gold, prediction):
        return "IDENTITY_MISMATCH"
    if not value_type_matches(gold, prediction):
        return "VALUE_TYPE_MISMATCH"
    if not value_matches(gold, prediction):
        return "VALUE_MISMATCH"
    if not unit_matches(gold, prediction):
        return "UNIT_MISMATCH"
    if not condition_matches(gold, prediction):
        return "CONDITION_MISMATCH"
    if not evidence_matches(gold.evidence.primary, prediction.evidence.primary):
        return "EVIDENCE_MISMATCH"
    return "OTHER"


def _match_reason(gold, predictions) -> str:
    same_identity = [
        pred for pred in predictions
        if identity_matches(gold, pred)
    ]
    if not same_identity:
        return "NO_PREDICTION_FOR_PARAMETER"
    same_type = [
        pred for pred in same_identity
        if value_type_matches(gold, pred)
    ]
    if not same_type:
        return "VALUE_TYPE_MISMATCH"
    same_value = [
        pred for pred in same_type
        if value_matches(gold, pred)
    ]
    if not same_value:
        return "VALUE_MISMATCH"
    same_unit = [
        pred for pred in same_value
        if unit_matches(gold, pred)
    ]
    if not same_unit:
        return "UNIT_MISMATCH"
    same_condition = [
        pred for pred in same_unit
        if condition_matches(gold, pred)
    ]
    if not same_condition:
        return "CONDITION_MISMATCH"
    same_evidence = [
        pred for pred in same_condition
        if evidence_matches(
            gold.evidence.primary,
            pred.evidence.primary,
        )
    ]
    if not same_evidence:
        return "EVIDENCE_MISMATCH"
    return "OTHER"


def _macro_f1(by_parameter: dict[str, dict[str, Any]]):
    values = []
    for item in by_parameter.values():
        tp, fp, fn = item["tp"], item["fp"], item["fn"]
        p = _rate(tp, tp + fp)
        r = _rate(tp, tp + fn)
        values.append(_f1(p, r))
    values = [value for value in values if value is not None]
    return round(sum(values) / len(values), 4) if values else None


def _run_metrics(run_dir: Path) -> dict[str, Any]:
    payload = json.loads(
        (run_dir / "run_result.json").read_text(encoding="utf-8")
    )
    budget = payload.get("budget") or {}
    parameters = payload.get("parameters") or []
    return {
        "run_id": payload.get("run_id"),
        "status": payload.get("status"),
        "outcome": payload.get("outcome"),
        "review_state": payload.get("review_state"),
        "review_required": payload.get("review_required"),
        "review_batch": payload.get("review_batch") or [],
        "task_count": len(parameters),
        "task_succeeded": sum(
            1 for item in parameters
            if item.get("task_status") == "succeeded"
        ),
        "task_failed": sum(
            1 for item in parameters
            if item.get("task_status") == "failed"
        ),
        "task_awaiting_review": sum(
            1 for item in parameters
            if item.get("task_status") == "awaiting_review"
        ),
        "task_budget_exhausted": sum(
            1 for item in parameters
            if item.get("task_status") == "budget_exhausted"
        ),
        "model_requests": budget.get("model_requests"),
        "tool_calls": budget.get("tool_calls"),
        "tokens": budget.get("tokens"),
        "retries": budget.get("retries"),
        "elapsed_seconds": budget.get("elapsed_seconds"),
        "budget_exhausted": budget.get("exhausted"),
    }


def _verdict_totals(eval_dir: Path) -> dict[str, Any]:
    payload = json.loads(
        (eval_dir / "final_verdict.json").read_text(encoding="utf-8")
    )
    verdicts = payload.get("verdicts") or []
    repair_rounds = 0
    repair_actions = 0
    candidate_total = 0
    validated_total = 0
    status_counts = Counter()
    for verdict in verdicts:
        repair_rounds += int(verdict.get("repair_rounds") or 0)
        repair_actions += int(verdict.get("repair_actions_used") or 0)
        status_counts[str(verdict.get("task_status") or "")] += 1
        for candidate in verdict.get("candidates") or []:
            candidate_total += 1
            validation = candidate.get("validation") or {}
            if validation.get("status") == "validated":
                validated_total += 1
    return {
        "candidates": candidate_total,
        "validated": validated_total,
        "repair_rounds": repair_rounds,
        "repair_actions": repair_actions,
        "task_status_counts": dict(status_counts),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--gold-manifest", required=True)
    parser.add_argument("--runs-root", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    manifest = json.loads(
        Path(args.gold_manifest).read_text(encoding="utf-8")
    )
    runs_root = Path(args.runs_root)
    output = Path(args.out)
    output.mkdir(parents=True, exist_ok=True)

    reports = {}
    for sample_id, run_name in RUN_DIRS.items():
        doc = manifest["documents"][sample_id]
        run_dir = runs_root / run_name
        eval_dir, eval_source = _prepare_eval_dir(
            run_dir,
            output / "eval_inputs",
            run_name,
        )
        dataset = load_gold_dataset(doc["files"]["frozen_gold"])
        coverage = CoverageManager(dataset)
        run_info = _run_metrics(run_dir)
        verdict_info = _verdict_totals(eval_dir)
        stages = {}
        for stage in ("candidate", "validated", "committed"):
            try:
                batch = load_e5_predictions(
                    eval_dir,
                    stage=stage,
                    document_id=doc["document_id"],
                    source_label=f"g7_live_{stage}",
                )
                predictions = batch.predictions
                reached = True
            except Exception as exc:  # noqa: BLE001 - report boundary
                predictions = []
                reached = False
                stages[stage] = {
                    "reached": False,
                    "reason": str(exc),
                    "metrics": None,
                }
                continue
            metrics = compute_metrics(
                dataset.records,
                predictions,
                stage=stage,
                coverage=coverage,
            )
            missing = []
            for gold_id in metrics["errors"]["missing"]:
                gold = next(
                    record for record in dataset.records
                    if record.gold_id == gold_id
                )
                missing.append({
                    "gold_id": gold.gold_id,
                    "parameter_identity": gold.parameter_identity,
                    "value": gold.value.raw,
                    "value_type": gold.value_type,
                    "unit": gold.unit.raw,
                    "conditions": [
                        clause.raw_text for clause in gold.conditions
                    ],
                    "evidence_id": (
                        gold.evidence.primary.evidence_id
                        if gold.evidence.primary else None
                    ),
                    "reason": _match_reason(gold, predictions),
                })
            extra = []
            for prediction_id in metrics["errors"]["extra"]:
                prediction = next(
                    item for item in predictions
                    if item.prediction_id == prediction_id
                )
                extra.append({
                    "prediction_id": prediction.prediction_id,
                    "parameter_identity": prediction.parameter_identity,
                    "value": prediction.value.raw,
                    "value_type": prediction.value_type,
                    "unit": prediction.unit.raw,
                    "conditions": [
                        clause.raw_text
                        for clause in prediction.conditions
                    ],
                    "evidence_id": (
                        prediction.evidence.primary.evidence_id
                        if prediction.evidence.primary else None
                    ),
                })
            stages[stage] = {
                "reached": reached,
                "prediction_count": len(predictions),
                "metrics": {
                    "official": metrics["official"],
                    "diagnostic": metrics["diagnostic"],
                    "by_parameter": metrics["by_parameter"],
                    "field_accuracy": metrics["field_accuracy"],
                    "coverage": metrics["coverage"],
                    "out_of_scope_predictions": (
                        metrics["out_of_scope_predictions"]
                    ),
                    "missing": missing,
                    "extra": extra,
                    "content_metrics": _content_metrics(
                        dataset.records,
                        [
                            prediction for prediction in predictions
                            if prediction.prediction_id not in {
                                item["prediction_id"]
                                for item in metrics[
                                    "out_of_scope_predictions"
                                ]
                            }
                        ],
                    ),
                    "micro_f1": metrics["official"]["f1"],
                    "macro_f1": _macro_f1(metrics["by_parameter"]),
                },
            }
        reports[sample_id] = {
            "sample_id": sample_id,
            "document_id": doc["document_id"],
            "dataset_version": doc["dataset_version"],
            "gold_records": doc["records"],
            "coverage_status_counts": doc["coverage_status_counts"],
            "run_dir": str(run_dir),
            "eval_input": str(eval_dir),
            "eval_input_source": eval_source,
            "run": run_info,
            "verdict": verdict_info,
            "stages": stages,
        }

    aggregate = {}
    for stage in ("candidate", "validated", "committed"):
        totals = {"tp": 0, "fp": 0, "fn": 0}
        macro_values = []
        documents_reached = 0
        for report in reports.values():
            stage_report = report["stages"][stage]
            if not stage_report.get("reached"):
                continue
            documents_reached += 1
            official = stage_report["metrics"]["official"]
            totals["tp"] += official["tp"]
            totals["fp"] += official["fp"]
            totals["fn"] += official["fn"]
            if stage_report["metrics"]["macro_f1"] is not None:
                macro_values.append(stage_report["metrics"]["macro_f1"])
        p = _rate(totals["tp"], totals["tp"] + totals["fp"])
        r = _rate(totals["tp"], totals["tp"] + totals["fn"])
        aggregate[stage] = {
            **totals,
            "documents_reached": documents_reached,
            "documents_total": len(reports),
            "micro_precision": p,
            "micro_recall": r,
            "micro_f1": _f1(p, r),
            "macro_f1": (
                round(sum(macro_values) / len(macro_values), 4)
                if macro_values else None
            ),
        }

    summary = {
        "schema": "g7-development-evaluation/v1",
        "gold_manifest": str(args.gold_manifest),
        "gold_combined_sha256": manifest["combined_sha256"],
        "documents": reports,
        "aggregate": aggregate,
        "constraints": {
            "agent_prompt_skill_validator_modified_during_run": False,
            "gold_exposed_to_agent": False,
            "run_state_modified_by_evaluation": False,
            "error_ingestion_rate": "not_measured",
        },
    }
    (output / "g7_eval_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    lines = [
        "# G7 Development Regression Evaluation",
        "",
        f"- Gold combined SHA256: `{manifest['combined_sha256']}`",
        "- Agent/Prompt/Skill/Validator/Repair/Gate were not modified.",
        "- Run state was read-only; HITL was not auto-approved.",
        "",
        "## Aggregate by stage",
        "",
        "| Stage | Docs | TP | FP | FN | Micro P | Micro R | Micro F1 | Macro F1 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for stage, item in aggregate.items():
        lines.append(
            f"| {stage} | {item['documents_reached']}/"
            f"{item['documents_total']} | {item['tp']} | {item['fp']} | "
            f"{item['fn']} | {item['micro_precision']} | "
            f"{item['micro_recall']} | {item['micro_f1']} | "
            f"{item['macro_f1']} |"
        )
    lines.extend(["", "## Documents", ""])
    for sample_id, report in reports.items():
        run = report["run"]
        lines.extend([
            f"### {sample_id}",
            "",
            f"- document_id: `{report['document_id']}`",
            f"- dataset_version: `{report['dataset_version']}`",
            f"- gold_records: {report['gold_records']}",
            f"- run_status: `{run['status']}`",
            f"- hitl_required: {run['review_required']}",
            f"- model_requests/tools/tokens: "
            f"{run['model_requests']}/{run['tool_calls']}/{run['tokens']}",
            f"- elapsed_seconds: {run['elapsed_seconds']}",
            f"- repair_rounds/actions: "
            f"{report['verdict']['repair_rounds']}/"
            f"{report['verdict']['repair_actions']}",
            "",
        ])
        for stage, stage_report in report["stages"].items():
            if not stage_report.get("reached"):
                lines.append(
                    f"- {stage}: not_reached ({stage_report['reason']})"
                )
                continue
            metrics = stage_report["metrics"]
            official = metrics["official"]
            content = metrics["content_metrics"]
            lines.append(
                f"- {stage}: strict TP/FP/FN "
                f"{official['tp']}/{official['fp']}/{official['fn']} "
                f"P={official['precision']} R={official['recall']} "
                f"F1={official['f1']} macro={metrics['macro_f1']} "
                f"predictions={stage_report['prediction_count']}; "
                f"content TP/FP/FN {content['tp']}/{content['fp']}/"
                f"{content['fn']} F1={content['f1']}"
            )
        lines.append("")
    (output / "g7_eval_summary.md").write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "gold_combined_sha256": manifest["combined_sha256"],
        "aggregate": aggregate,
        "documents": {
            sample_id: {
                "run_status": report["run"]["status"],
                "hitl_required": report["run"]["review_required"],
                "stages": {
                    stage: (
                        None if not stage_report.get("reached")
                        else stage_report["metrics"]["official"]
                    )
                    for stage, stage_report in report["stages"].items()
                },
            }
            for sample_id, report in reports.items()
        },
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
