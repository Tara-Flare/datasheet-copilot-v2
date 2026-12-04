"""Unified CLI entry point for V2 RunService."""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

from app.agents.datasheet_extraction_agent import AgentConfig
from app.budget.retry import RetryPolicy
from app.cli.fake_client import FakeClientError, ScriptedFakeClient
from app.cli.registry import RegistryError, RunRecord, RunRegistry
from app.schemas.budget import BudgetLimits
from app.schemas.document_workflow import DocumentRequest
from app.services.run_service import (
    RunConfig,
    RunService,
    RunServiceError,
)


PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_STATE_DIR = PROJECT_ROOT / "data/outputs/v2_cli"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_PARTIAL = 2
EXIT_REVIEW = 3
EXIT_RUNNING = 4


class CLIError(RuntimeError):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail or code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="datasheet-copilot-v2",
        description="Datasheet Copilot V2 unified run CLI",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run = subparsers.add_parser("run", help="start a new run")
    run.add_argument("pdf", nargs="?", help="PDF path")
    run.add_argument("--pdf", dest="pdf_option")
    run.add_argument(
        "--parameters",
        help="comma-separated parameters; default all six",
    )
    run.add_argument(
        "--parameter",
        action="append",
        default=[],
        help="parameter name; repeatable",
    )
    _add_run_config_args(run)
    run.add_argument("--json", action="store_true")

    status = subparsers.add_parser("status", help="show run status")
    _add_record_args(status)
    status.add_argument("--json", action="store_true")

    resume = subparsers.add_parser("resume", help="resume a run")
    _add_record_args(resume)
    _add_live_args(resume)
    resume.add_argument("--json", action="store_true")

    review = subparsers.add_parser("review", help="submit a review action")
    _add_record_args(review)
    _add_live_args(review)
    review.add_argument("--submission-file")
    review.add_argument(
        "--action",
        choices=["approve", "correct", "reject"],
    )
    review.add_argument("--candidate-id")
    review.add_argument("--candidate-version", type=int)
    review.add_argument("--raw-value")
    review.add_argument("--value-type")
    review.add_argument("--unit")
    review.add_argument("--conditions")
    review.add_argument("--variant")
    review.add_argument("--reason")
    review.add_argument("--json", action="store_true")

    return parser


def _add_common_paths(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--state-dir",
        default=str(DEFAULT_STATE_DIR),
        help="run registry and default data directory",
    )


def _add_run_config_args(parser: argparse.ArgumentParser) -> None:
    _add_common_paths(parser)
    parser.add_argument("--run-id")
    parser.add_argument("--max-parallel-workers", type=int, default=3)
    parser.add_argument("--model")
    parser.add_argument("--fake-client", action="store_true")
    parser.add_argument("--fake-client-script")
    parser.add_argument("--confirm-live", action="store_true")
    parser.add_argument("--cache-dir")
    parser.add_argument("--checkpoint-db")
    parser.add_argument("--business-db")
    parser.add_argument("--export-dir")
    parser.add_argument("--budget-db")
    parser.add_argument(
        "--export-format",
        action="append",
        default=[],
        help="csv and/or json; repeatable",
    )
    parser.add_argument("--max-model-requests", type=int, default=3)
    parser.add_argument("--max-tool-calls", type=int, default=6)
    parser.add_argument("--max-tokens", type=int, default=2048)
    parser.add_argument("--max-repair-rounds", type=int, default=2)
    parser.add_argument("--repair-budget", type=int, default=20)
    parser.add_argument("--repair-tool-budget", type=int, default=2)
    parser.add_argument("--budget-model-requests", type=int)
    parser.add_argument("--budget-tool-calls", type=int)
    parser.add_argument("--budget-tokens", type=int)
    parser.add_argument("--budget-runtime-seconds", type=float)
    parser.add_argument("--budget-retries", type=int)
    parser.add_argument("--model-token-reservation", type=int, default=0)
    parser.add_argument("--retry-max", type=int, default=2)
    parser.add_argument("--retry-base-delay", type=float, default=0.25)
    parser.add_argument("--retry-max-delay", type=float, default=2.0)
    parser.add_argument("--retry-jitter", type=float, default=0.2)
    parser.add_argument(
        "--interrupt-before",
        action="append",
        default=[],
        help=argparse.SUPPRESS,
    )


def _add_record_args(parser: argparse.ArgumentParser) -> None:
    _add_common_paths(parser)
    parser.add_argument("--run-id", required=True)


def _add_live_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--fake-client-script")
    parser.add_argument("--confirm-live", action="store_true")
    parser.add_argument("--model")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            payload, status = _command_run(args)
        elif args.command == "status":
            payload, status = _command_status(args)
        elif args.command == "resume":
            payload, status = _command_resume(args)
        elif args.command == "review":
            payload, status = _command_review(args)
        else:
            raise CLIError("CLI_COMMAND_INVALID", args.command)
    except (
        CLIError,
        RegistryError,
        RunServiceError,
        FakeClientError,
        FileNotFoundError,
        ValueError,
    ) as exc:
        _print_error(exc, as_json=getattr(args, "json", False))
        return EXIT_FAILED
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        _print_error(exc, as_json=getattr(args, "json", False))
        return EXIT_FAILED

    if getattr(args, "json", False):
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        _print_human(payload)
    return _exit_code(status)


# ----------------------------------------------------------------------
# Commands
# ----------------------------------------------------------------------


def _command_run(args):
    pdf = _resolve_pdf(args)
    parameters = _resolve_parameters(args)
    mode, model = _resolve_model_config(args)
    if mode == "fake" and not args.fake_client_script:
        raise CLIError(
            "FAKE_CLIENT_SCRIPT_REQUIRED",
            "--fake-client requires --fake-client-script",
        )
    state_dir = Path(args.state_dir).resolve()
    registry = RunRegistry(state_dir / "runs.sqlite")
    run_id = (args.run_id or uuid.uuid4().hex).strip()
    if not run_id:
        raise CLIError("RUN_ID_MISSING", "run_id is empty")
    if registry.get(run_id) is not None:
        raise CLIError("RUN_ALREADY_EXISTS", run_id)

    record = _build_record(
        args,
        state_dir=state_dir,
        run_id=run_id,
        pdf=pdf,
        parameters=parameters,
        mode=mode,
        model=model,
    )
    client = _build_client(
        mode,
        model=model,
        script=record.fake_client_script,
    )
    service = RunService.from_pdf(
        record.pdf_path,
        record.to_run_config(),
        client=client,
    )
    try:
        if service.pdf_ingest is not None:
            record.document_id = service.document_index.document_id
            record.pdf_sha256 = service.pdf_ingest.pdf_sha256
        registry.save(record, create_only=True)
        status = service.start_run(DocumentRequest(
            run_id=run_id,
            document_id=record.document_id,
            parameter_names=(
                list(record.parameter_names)
                if record.parameter_names
                else None
            ),
            max_parallel_workers=record.max_parallel_workers,
            max_repair_rounds=record.max_repair_rounds,
            repair_budget=record.repair_budget,
            repair_tool_budget=record.repair_tool_budget,
        ))
        return _status_payload(status, record, service), status
    finally:
        service.close()


def _command_status(args):
    record, registry = _load_record(args)
    service = _service_from_record(record, client=None)
    try:
        status = service.get_run_status(record.run_id)
        return _status_payload(status, record, service), status
    finally:
        service.close()


def _command_resume(args):
    record, registry = _load_record(args)
    client = _client_for_record(record, args)
    service = _service_from_record(record, client=client)
    try:
        status = service.resume_run(record.run_id)
        return _status_payload(status, record, service), status
    finally:
        service.close()


def _command_review(args):
    record, registry = _load_record(args)
    status_service = _service_from_record(record, client=None)
    try:
        current = status_service.get_run_status(record.run_id)
    finally:
        status_service.close()
    submission = _review_submission(args, current)
    client = _client_for_record(record, args)
    service = _service_from_record(record, client=client)
    try:
        status = service.submit_review(record.run_id, submission)
        return _status_payload(status, record, service), status
    finally:
        service.close()


# ----------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------


def _resolve_pdf(args) -> Path:
    raw = getattr(args, "pdf_option", None) or args.pdf
    if not raw:
        raise CLIError("PDF_REQUIRED", "provide a PDF path")
    path = Path(raw).resolve()
    if not path.is_file():
        raise CLIError("PDF_NOT_FOUND", str(path))
    return path


def _resolve_parameters(args) -> list[str]:
    values: list[str] = []
    if getattr(args, "parameters", None):
        values.extend(str(args.parameters).split(","))
    values.extend(getattr(args, "parameter", []) or [])
    result: list[str] = []
    for value in values:
        name = str(value).strip()
        if not name:
            continue
        if name in {"all", "*"}:
            return []
        if name not in result:
            result.append(name)
    return result


def _resolve_model_config(args) -> tuple[str, str]:
    if getattr(args, "fake_client", False):
        return "fake", str(args.model or "offline-fake")
    if not getattr(args, "confirm_live", False):
        raise CLIError(
            "MODEL_CONFIG_MISSING",
            "use --fake-client explicitly or --confirm-live with --model",
        )
    model = args.model or os.getenv("LLM_MODEL")
    if not model:
        raise CLIError("MODEL_CONFIG_MISSING", "model is required")
    if not os.getenv("LLM_API_KEY"):
        raise CLIError(
            "MODEL_CREDENTIALS_MISSING",
            "LLM_API_KEY is not set",
        )
    return "real", model


def _build_record(
    args,
    *,
    state_dir: Path,
    run_id: str,
    pdf: Path,
    parameters: list[str],
    mode: str,
    model: str,
) -> RunRecord:
    checkpoint = _path_or_default(
        args.checkpoint_db,
        state_dir / "checkpoints.sqlite",
    )
    business = _path_or_default(
        args.business_db,
        state_dir / "business.sqlite",
    )
    export_dir = _path_or_default(
        args.export_dir,
        state_dir / "exports",
    )
    cache_dir = _path_or_default(
        args.cache_dir,
        state_dir / "pdf_cache",
    )
    budget_db = (
        Path(args.budget_db).resolve()
        if args.budget_db
        else state_dir / "budgets.sqlite"
    )
    formats = _resolve_formats(args.export_format)
    script = (
        str(Path(args.fake_client_script).resolve())
        if args.fake_client_script
        else None
    )
    limits = BudgetLimits(
        model_requests=args.budget_model_requests,
        tool_calls=args.budget_tool_calls,
        tokens=args.budget_tokens,
        runtime_seconds=args.budget_runtime_seconds,
        retries=args.budget_retries,
        model_token_reservation=args.model_token_reservation,
    )
    return RunRecord(
        run_id=run_id,
        pdf_path=str(pdf),
        parameter_names=parameters,
        max_parallel_workers=args.max_parallel_workers,
        model_mode=mode,
        model=model,
        max_model_requests=args.max_model_requests,
        max_tool_calls=args.max_tool_calls,
        max_tokens=args.max_tokens,
        max_repair_rounds=args.max_repair_rounds,
        repair_budget=args.repair_budget,
        repair_tool_budget=args.repair_tool_budget,
        budget_limits=limits.model_dump(),
        retry={
            "max_retries": args.retry_max,
            "base_delay_seconds": args.retry_base_delay,
            "max_delay_seconds": args.retry_max_delay,
            "jitter_ratio": args.retry_jitter,
        },
        cache_dir=str(cache_dir),
        checkpoint_db=str(checkpoint),
        business_db=str(business),
        export_dir=str(export_dir),
        budget_db=str(budget_db),
        export_formats=formats,
        interrupt_before=list(args.interrupt_before or []),
        fake_client_script=script,
    )


def _load_record(args):
    state_dir = Path(args.state_dir).resolve()
    registry = RunRegistry(state_dir / "runs.sqlite")
    record = registry.get(args.run_id)
    if record is None:
        raise CLIError(
            "RUN_CONFIG_NOT_FOUND",
            f"run_id={args.run_id}",
        )
    return record, registry


def _service_from_record(
    record: RunRecord,
    *,
    client,
) -> RunService:
    return RunService.from_pdf(
        record.pdf_path,
        record.to_run_config(),
        client=client,
    )


def _client_for_record(record: RunRecord, args):
    mode = record.model_mode
    if mode == "fake":
        script = (
            getattr(args, "fake_client_script", None)
            or record.fake_client_script
        )
        return ScriptedFakeClient(script)
    if not getattr(args, "confirm_live", False):
        raise CLIError(
            "LIVE_CONFIRMATION_REQUIRED",
            "real-model resume/review needs --confirm-live",
        )
    model = getattr(args, "model", None) or record.model
    return _build_client("real", model=model, script=None)


def _build_client(
    mode: str,
    *,
    model: str | None,
    script: str | None,
):
    if mode == "fake":
        return ScriptedFakeClient(script)
    if not model:
        raise CLIError("MODEL_CONFIG_MISSING", "model is required")
    api_key = os.getenv("LLM_API_KEY")
    if not api_key:
        raise CLIError(
            "MODEL_CREDENTIALS_MISSING",
            "LLM_API_KEY is not set",
        )
    from openai import OpenAI

    kwargs: dict[str, Any] = {
        "api_key": api_key,
        "max_retries": 0,
    }
    base_url = os.getenv("LLM_BASE_URL")
    if base_url:
        kwargs["base_url"] = base_url
    return OpenAI(**kwargs)


def _review_submission(args, status):
    if args.submission_file:
        path = Path(args.submission_file)
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CLIError(
                "REVIEW_SUBMISSION_INVALID",
                str(exc),
            ) from exc
    item = None
    if len(status.review_batch) == 1:
        item = status.review_batch[0]
    candidate_id = args.candidate_id or (
        item.candidate_id if item is not None else None
    )
    candidate_version = (
        args.candidate_version
        if args.candidate_version is not None
        else (item.candidate_version if item is not None else None)
    )
    if not args.action or not candidate_id or candidate_version is None:
        raise CLIError(
            "REVIEW_SUBMISSION_INVALID",
            "provide --submission-file or action/candidate details",
        )
    submission: dict[str, Any] = {
        "action_id": f"cli-{uuid.uuid4().hex}",
        "candidate_id": candidate_id,
        "candidate_version": candidate_version,
        "action": args.action,
    }
    if args.reason:
        submission["reason"] = args.reason
    if args.action == "correct":
        correction = {
            key: value
            for key, value in {
                "raw_value": args.raw_value,
                "value_type": args.value_type,
                "unit": args.unit,
                "test_conditions": args.conditions,
                "variant": args.variant,
            }.items()
            if value is not None
        }
        submission["correction"] = correction
    return submission


def _path_or_default(value, default: Path) -> Path:
    return Path(value).resolve() if value else default.resolve()


def _resolve_formats(values) -> list[str]:
    formats: list[str] = []
    for value in values or []:
        for item in str(value).split(","):
            name = item.strip().lower()
            if name and name not in formats:
                formats.append(name)
    return formats or ["csv", "json"]


# ----------------------------------------------------------------------
# Output
# ----------------------------------------------------------------------


def _status_payload(status, record: RunRecord, service: RunService):
    display_status = status.status
    if (
        status.review_required
        and status.review_state == "awaiting_action"
    ):
        display_status = "awaiting_review"
    final = status.verdict
    parameters = []
    commit = None
    export = None
    if final is not None:
        for verdict in final.verdicts:
            parameters.append({
                "parameter_name": verdict.parameter_name,
                "task_status": verdict.task_status,
                "outcome": verdict.outcome,
                "candidate_count": len(verdict.candidates),
                "validated": verdict.summary.validated,
                "pending_review": verdict.summary.pending_review,
                "invalid": verdict.summary.invalid,
                "reason_codes": list(verdict.reason_codes),
            })
        if final.commit_result is not None:
            result = final.commit_result
            commit = {
                "status": result.status,
                "commit_id": result.commit_id,
                "committed_count": result.committed_count,
                "version_updated_count": result.version_updated_count,
                "reused_count": result.reused_count,
                "conflict_count": result.conflict_count,
                "skipped_count": result.skipped_count,
            }
        if final.export_result is not None:
            export = {
                "status": final.export_result.status,
                "record_count": final.export_result.record_count,
                "files": dict(final.export_result.files),
            }
    ingest = service.pdf_ingest
    payload = {
        "run_id": status.run_id,
        "document_id": status.document_id or record.document_id,
        "status": display_status,
        "outcome": status.outcome,
        "review_state": status.review_state,
        "review_required": status.review_required,
        "review_batch": [
            item.model_dump(mode="json")
            for item in status.review_batch
        ],
        "parameters": parameters,
        "budget": (
            status.budget_summary.model_dump(mode="json")
            if status.budget_summary is not None
            else None
        ),
        "commit": commit,
        "export": export,
        "pdf_ingest": (
            {
                "cache_status": ingest.cache_status,
                "cache_hit": ingest.cache_hit,
                "parse_elapsed_ms": ingest.parse_elapsed_ms,
                "total_elapsed_ms": ingest.total_elapsed_ms,
            }
            if ingest is not None
            else None
        ),
        "reason_codes": list(status.reason_codes),
        "exists": status.exists,
    }
    return payload


def _exit_code(status) -> int:
    if status.review_required and status.review_state == "awaiting_action":
        return EXIT_REVIEW
    if status.status == "succeeded":
        return EXIT_OK
    if status.status == "partially_succeeded":
        return EXIT_PARTIAL
    if status.status in {
        "running",
        "pending",
        "in_progress",
        "revalidating",
    }:
        return EXIT_RUNNING
    return EXIT_FAILED


def _print_human(payload: dict[str, Any]) -> None:
    print(f"Run: {payload.get('run_id')}")
    print(f"Document: {payload.get('document_id')}")
    print(f"Status: {payload.get('status')}")
    print(f"Outcome: {payload.get('outcome')}")
    print(f"Review state: {payload.get('review_state')}")
    print(
        "Review required: "
        f"{'yes' if payload.get('review_required') else 'no'}"
    )
    budget = payload.get("budget")
    if budget:
        print(
            "Budget: "
            f"model_requests={budget.get('model_requests')} "
            f"tool_calls={budget.get('tool_calls')} "
            f"tokens={budget.get('tokens')} "
            f"retries={budget.get('retries')}"
        )
    for item in payload.get("parameters") or []:
        print(
            f"- {item['parameter_name']}: {item['task_status']} "
            f"candidates={item['candidate_count']} "
            f"validated={item['validated']} "
            f"pending={item['pending_review']} "
            f"invalid={item['invalid']}"
        )
    for item in payload.get("review_batch") or []:
        print(
            f"Review: {item.get('parameter_name')} "
            f"candidate={item.get('candidate_id')} "
            f"version={item.get('candidate_version')} "
            f"status={item.get('validation_status')}"
        )
    commit = payload.get("commit")
    if commit:
        print(
            f"Commit: {commit.get('status')} "
            f"committed={commit.get('committed_count')}"
        )
    export = payload.get("export")
    if export:
        print(f"Export: {export.get('status')}")
        for fmt, path in (export.get("files") or {}).items():
            print(f"  {fmt}: {path}")
    if payload.get("reason_codes"):
        print("Reasons: " + ", ".join(payload["reason_codes"]))


def _print_error(exc: BaseException, *, as_json: bool) -> None:
    code = getattr(exc, "code", None) or type(exc).__name__
    detail = getattr(exc, "detail", None) or str(exc)
    if as_json:
        print(json.dumps({
            "status": "error",
            "error": {
                "code": code,
                "message": detail,
            },
        }, ensure_ascii=False, indent=2))
    else:
        print(f"ERROR {code}: {detail}", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
