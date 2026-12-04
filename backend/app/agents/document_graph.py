"""Document-level LangGraph workflow.

Topology:
    START -> initialize -> ingest -> plan -> dispatch
    dispatch --(Send ParameterTask)--> run_parameter (parallel)
    run_parameter -> collect -> gate
    gate --(review_required)--> await_review (interrupt) -> review
    review -> gate
    gate --(no review_required)--> commit -> export -> finalize
    ingest/plan --(blocked)--> finalize

HITL review is document-level. Approve/correct re-enter the Parameter Graph
with ``mode=revalidate`` and the shared V2Validator; reject is a separate
terminal review state. Each review round requires a new ReviewSubmission.
The record-level Quality Gate runs after collect and after every review round.
It only produces GateResult; no business data is written.
"""

from __future__ import annotations

import uuid
from typing import Any, Callable

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send, interrupt

from app.agents.document_state import DocumentState
from app.agents.parameter_graph import (
    run_parameter_revalidate,
    run_parameter_task,
)
from app.agents.review import (
    apply_review_submissions,
    build_review_batch,
    normalize_review_submissions,
)
from app.export.export_service import ExportError
from app.skills.loader import get_ldo_skill
from app.skills.versioning import (
    ensure_skill_matches,
    plan_skill_mismatch,
)
from app.repository.sqlite_repository import RepositoryError
from app.schemas.document_workflow import (
    DocumentPlan,
    DocumentRequest,
    DocumentSummary,
    DocumentVerdict,
    ReviewItem,
)
from app.schemas.parameter_workflow import ParameterTask, ParameterVerdict
from app.schemas.validation import ValidationSummary
from app.validation.gate import evaluate_quality_gate
from app.validation.v2_validator import V2Validator


ParameterRunner = Callable[[ParameterTask], ParameterVerdict]


def _request(state: DocumentState) -> DocumentRequest:
    request = state["request"]
    if isinstance(request, dict):
        return DocumentRequest.model_validate(request)
    return request


def _trace(state: DocumentState, node_name: str) -> list[str]:
    return [*(state.get("trace") or []), node_name]


def _combine_errors(*groups: Any) -> list[str]:
    result: list[str] = []
    for group in groups:
        if not group:
            continue
        for error in group:
            if error and error not in result:
                result.append(error)
    return result


def _failed_verdict(
    task: ParameterTask,
    reason_code: str,
) -> ParameterVerdict:
    return ParameterVerdict(
        task_id=task.task_id,
        parameter_name=task.parameter_name,
        task_status="failed",
        outcome="system_failed",
        reason_codes=_combine_errors(
            [reason_code],
            ["SYSTEM_FAILURE"],
        ),
        errors=[reason_code],
        summary=ValidationSummary(),
    )


def _summarize(
    verdicts: list[ParameterVerdict],
    plan: DocumentPlan | None,
) -> DocumentSummary:
    return DocumentSummary(
        requested_count=(
            len(plan.requested_parameters) if plan is not None else 0
        ),
        planned_count=len(plan.tasks) if plan is not None else 0,
        completed_count=len(verdicts),
        succeeded=sum(
            verdict.task_status == "succeeded"
            for verdict in verdicts
        ),
        partially_succeeded=sum(
            verdict.task_status == "partially_succeeded"
            for verdict in verdicts
        ),
        awaiting_review=sum(
            verdict.task_status == "awaiting_review"
            for verdict in verdicts
        ),
        failed=sum(
            verdict.task_status == "failed"
            for verdict in verdicts
        ),
        budget_exhausted=sum(
            verdict.task_status == "budget_exhausted"
            for verdict in verdicts
        ),
        conflicted=sum(
            verdict.conflict is not None
            for verdict in verdicts
        ),
        skipped_count=(
            len(plan.skipped_parameters)
            if plan is not None
            else 0
        ),
        validated_records=sum(
            verdict.summary.validated for verdict in verdicts
        ),
        pending_review_records=sum(
            verdict.summary.pending_review for verdict in verdicts
        ),
        invalid_records=sum(
            verdict.summary.invalid for verdict in verdicts
        ),
    )


def create_document_nodes(
    validator: V2Validator,
    parameter_runner: ParameterRunner,
    commit_service=None,
    export_service=None,
    budget=None,
):
    """Create document nodes with injected Validator and task runner."""

    def initialize(state: DocumentState) -> dict[str, Any]:
        request = _request(state)
        return {
            "request": request,
            "run_id": state.get("run_id") or uuid.uuid4().hex,
            "status": "running",
            "route": "ingest",
            "verdicts": {},
            "worker_trace": [],
            "trace": _trace(state, "initialize"),
        }

    def ingest(state: DocumentState) -> dict[str, Any]:
        request = _request(state)
        index = validator.document_index
        store = validator.evidence_store
        errors = list(state.get("errors") or [])

        if (
            request.document_id
            and request.document_id != index.document_id
        ):
            errors = _combine_errors(
                errors,
                ["DOCUMENT_ID_MISMATCH"],
            )

        store_index = getattr(store, "document_index", None)
        if (
            store_index is not None
            and store_index.document_id != index.document_id
        ):
            errors = _combine_errors(
                errors,
                ["EVIDENCE_STORE_DOCUMENT_MISMATCH"],
            )

        stats = (
            store.stats()
            if callable(getattr(store, "stats", None))
            else {}
        )
        context = {
            "document_id": index.document_id,
            "filename": index.filename,
            "pdf_sha256": index.pdf_sha256,
            "part_number": index.part_number,
            "page_count": index.page_count,
            "section_count": len(index.sections),
            "table_count": len(index.tables),
            "footnote_count": len(index.footnotes),
            "variant_count": len(index.variants),
            "source_hash": index.source_hash,
            "pdf_ingest_version": index.pdf_ingest_version,
            "pdf_parse_config": index.pdf_parse_config,
            "evidence_stats": stats,
        }

        return {
            "document_id": index.document_id,
            "context": context,
            "errors": errors,
            "route": "finalize" if errors else "plan",
            "status": "failed" if errors else "running",
            "trace": _trace(state, "ingest"),
        }

    def plan(state: DocumentState) -> dict[str, Any]:
        if state.get("errors") or state.get("route") != "plan":
            return {
                "route": "finalize",
                "trace": _trace(state, "plan"),
            }

        request = _request(state)
        document_id = state.get("document_id") or request.document_id
        if not document_id:
            return {
                "errors": _combine_errors(
                    state.get("errors"),
                    ["DOCUMENT_ID_MISSING"],
                ),
                "route": "finalize",
                "status": "failed",
                "trace": _trace(state, "plan"),
            }

        skill = get_ldo_skill()
        requested: list[str] = []
        out_of_scope: list[str] = []
        ambiguous: list[str] = []
        out_of_scope_reason_codes: dict[str, list[str]] = {}
        skipped_verdicts: dict[str, ParameterVerdict] = {}

        for name in request.requested_parameters():
            resolution = skill.resolve_identity(name)
            if (
                resolution.status in {"canonical", "alias"}
                and resolution.canonical_name
            ):
                if resolution.canonical_name not in requested:
                    requested.append(resolution.canonical_name)
                continue

            # Excluded / unsupported and ambiguous names never consume task
            # budget or an LLM dispatch. Ambiguous names are not silently
            # mapped; both cases are recorded as out_of_scope verdicts.
            if resolution.status == "ambiguous":
                ambiguous.append(name)
                reasons = _combine_errors(
                    resolution.reason_codes,
                    ["PARAMETER_IDENTITY_AMBIGUOUS"],
                )
            else:
                out_of_scope.append(name)
                reasons = _combine_errors(
                    resolution.reason_codes,
                    ["OUT_OF_SCOPE"],
                )
            out_of_scope_reason_codes[name] = reasons
            task_id = f"{document_id}:{name}"
            skipped_verdicts[task_id] = ParameterVerdict(
                task_id=task_id,
                parameter_name=name,
                task_status="succeeded",
                outcome="out_of_scope",
                reason_codes=reasons,
                summary=ValidationSummary(),
            )

        if not requested and not skipped_verdicts:
            return {
                "plan": DocumentPlan(
                    skill_id=skill.skill_id,
                    skill_version=skill.skill_version,
                    document_id=document_id,
                    task_budget=request.task_budget,
                    max_parallel_workers=request.max_parallel_workers,
                    reason_codes=["NO_PARAMETERS"],
                ),
                "tasks": {},
                "route": "finalize",
                "status": "failed",
                "reason_codes": ["NO_PARAMETERS"],
                "trace": _trace(state, "plan"),
            }

        budget = max(0, int(request.task_budget))
        selected = requested[:budget]
        skipped = requested[budget:]
        budget_exhausted = bool(skipped)
        reason_codes: list[str] = []
        if budget_exhausted:
            reason_codes.append("TASK_BUDGET_TRUNCATED")
        if out_of_scope:
            reason_codes.append("OUT_OF_SCOPE_PARAMETERS")
        if ambiguous:
            reason_codes.append("AMBIGUOUS_PARAMETERS")

        tasks = [
            ParameterTask(
                task_id=f"{document_id}:{parameter_name}",
                parameter_name=parameter_name,
                document_id=document_id,
                max_repair_rounds=request.max_repair_rounds,
                repair_budget=request.repair_budget,
                repair_tool_budget=request.repair_tool_budget,
            )
            for parameter_name in selected
        ]
        document_plan = DocumentPlan(
            skill_id=skill.skill_id,
            skill_version=skill.skill_version,
            document_id=document_id,
            requested_parameters=requested,
            out_of_scope_parameters=out_of_scope,
            ambiguous_parameters=ambiguous,
            out_of_scope_reason_codes=out_of_scope_reason_codes,
            tasks=tasks,
            skipped_parameters=skipped,
            task_budget=request.task_budget,
            max_parallel_workers=request.max_parallel_workers,
            budget_exhausted=budget_exhausted,
            reason_codes=reason_codes,
        )
        return {
            "plan": document_plan,
            "tasks": {task.task_id: task for task in tasks},
            "verdicts": skipped_verdicts,
            "route": "dispatch",
            "status": "running",
            "reason_codes": _combine_errors(
                state.get("reason_codes"),
                reason_codes,
            ),
            "trace": _trace(state, "plan"),
        }

    def dispatch(state: DocumentState) -> dict[str, Any]:
        return {
            "status": "running",
            "trace": _trace(state, "dispatch"),
        }

    def run_parameter(payload: dict[str, Any]) -> dict[str, Any]:
        task = payload["task"]
        if isinstance(task, dict):
            task = ParameterTask.model_validate(task)
        if not isinstance(task, ParameterTask):
            raise TypeError("run_parameter requires a ParameterTask")

        try:
            result = parameter_runner(task.model_copy(deep=True))
            if isinstance(result, dict):
                result = ParameterVerdict.model_validate(result)
            if not isinstance(result, ParameterVerdict):
                raise TypeError("parameter_runner must return a verdict")
            if (
                result.task_id != task.task_id
                or result.parameter_name != task.parameter_name
            ):
                result = _failed_verdict(
                    task,
                    "PARAMETER_RESULT_MISMATCH",
                )
                trace = f"{task.task_id}:result_mismatch"
            else:
                trace = f"{task.task_id}:{result.task_status}"
        except Exception as exc:  # noqa: BLE001 - worker boundary
            result = _failed_verdict(
                task,
                "PARAMETER_WORKER_ERROR",
            )
            trace = (
                f"{task.task_id}:worker_error:"
                f"{type(exc).__name__}"
            )

        return {
            "verdicts": {task.task_id: result},
            "worker_trace": [trace],
        }

    def collect(state: DocumentState) -> dict[str, Any]:
        plan = state.get("plan")
        verdicts = dict(state.get("verdicts") or {})
        reason_codes = list(state.get("reason_codes") or [])

        if plan is not None:
            for task in plan.tasks:
                if task.task_id in verdicts:
                    continue
                verdicts[task.task_id] = _failed_verdict(
                    task,
                    "WORKER_RESULT_MISSING",
                )
                reason_codes = _combine_errors(
                    reason_codes,
                    [
                        "WORKER_RESULT_MISSING",
                        f"WORKER_RESULT_MISSING:{task.task_id}",
                    ],
                )

        ordered = sorted(
            verdicts.values(),
            key=lambda verdict: verdict.task_id,
        )
        for verdict in ordered:
            if (
                verdict.conflict is not None
                or "CONFLICTING_VERDICT" in verdict.reason_codes
            ):
                reason_codes = _combine_errors(
                    reason_codes,
                    [
                        "CONFLICTING_VERDICT",
                        f"CONFLICTING_VERDICT:{verdict.task_id}",
                    ],
                )

        summary = _summarize(ordered, plan)
        if summary.conflicted:
            reason_codes = _combine_errors(
                reason_codes,
                ["CONFLICTS_UNRESOLVED"],
            )
        budget_summary = budget.summary() if budget is not None else None
        if budget_summary is not None:
            reason_codes = _combine_errors(
                reason_codes,
                budget_summary.reason_codes,
            )

        review_batch = build_review_batch(ordered)
        return {
            "verdicts": verdicts,
            "collected_verdicts": ordered,
            "summary": summary,
            "budget_summary": budget_summary,
            "review_batch": review_batch,
            "review_state": (
                "awaiting_action"
                if review_batch
                else state.get("review_state", "none")
            ),
            "reason_codes": reason_codes,
            "trace": _trace(state, "collect"),
        }

    def gate(state: DocumentState) -> dict[str, Any]:
        verdicts = list(
            state.get("collected_verdicts")
            or (state.get("verdicts") or {}).values()
        )
        context = dict(state.get("context") or {})
        result = evaluate_quality_gate(
            verdicts,
            validator,
            run_id=state.get("run_id") or "",
            document_id=state.get("document_id") or "",
            part_number=context.get("part_number"),
            review_state=state.get("review_state", "none"),
            skill=get_ldo_skill(),
        )
        review_batch = [
            ReviewItem(
                task_id=record.task_id,
                parameter_name=record.parameter_name,
                candidate_id=record.candidate_id,
                candidate_version=record.candidate_version,
                validation_status=(
                    record.validation_status or "unknown"
                ),
                error_codes=list(record.reason_codes),
            )
            for record in result.review_required
            if record.candidate_id is not None
            and record.candidate_version is not None
        ]
        if review_batch:
            review_state = "awaiting_action"
        elif state.get("review_generation", 0) > 0:
            review_state = "settled"
        else:
            review_state = "none"
        result = result.model_copy(update={
            "review_state": review_state,
        })
        history = list(state.get("gate_history") or [])
        history.append(result)
        budget_summary = (
            budget.summary()
            if budget is not None
            else state.get("budget_summary")
        )
        return {
            "gate_result": result,
            "gate_history": history,
            "budget_summary": budget_summary,
            "review_batch": review_batch,
            "review_state": review_state,
            "trace": _trace(state, "gate"),
        }

    def commit(state: DocumentState) -> dict[str, Any]:
        gate_result = state.get("gate_result")
        reasons = list(state.get("reason_codes") or [])
        if gate_result is None:
            return {
                "commit_result": None,
                "commit_error": "COMMIT_GATE_MISSING",
                "reason_codes": _combine_errors(
                    reasons,
                    ["COMMIT_GATE_MISSING"],
                ),
                "trace": _trace(state, "commit"),
            }
        if commit_service is None:
            return {
                "commit_result": None,
                "commit_error": None,
                "trace": _trace(state, "commit"),
            }

        verdicts = list(
            state.get("collected_verdicts")
            or (state.get("verdicts") or {}).values()
        )
        context = dict(state.get("context") or {})
        try:
            result = commit_service.commit(
                run_id=state.get("run_id") or "",
                document_id=state.get("document_id") or "",
                verdicts=verdicts,
                gate_result=gate_result,
                part_number=context.get("part_number"),
            )
        except RepositoryError as exc:
            return {
                "commit_result": None,
                "commit_error": exc.code,
                "reason_codes": _combine_errors(
                    reasons,
                    [exc.code],
                ),
                "trace": _trace(state, "commit"),
            }
        except Exception:  # noqa: BLE001 - commit boundary
            return {
                "commit_result": None,
                "commit_error": "COMMIT_SERVICE_ERROR",
                "reason_codes": _combine_errors(
                    reasons,
                    ["COMMIT_SERVICE_ERROR"],
                ),
                "trace": _trace(state, "commit"),
            }

        return {
            "commit_result": result,
            "commit_error": None,
            "trace": _trace(state, "commit"),
        }

    def export(state: DocumentState) -> dict[str, Any]:
        if export_service is None:
            return {
                "export_result": None,
                "export_error": None,
                "trace": _trace(state, "export"),
            }
        commit_result = state.get("commit_result")
        if commit_result is None:
            code = (
                "EXPORT_COMMIT_FAILED"
                if state.get("commit_error")
                else "EXPORT_COMMIT_REQUIRED"
            )
            return {
                "export_result": None,
                "export_error": code,
                "reason_codes": _combine_errors(
                    state.get("reason_codes"),
                    [code],
                ),
                "trace": _trace(state, "export"),
            }
        try:
            result = export_service.export(commit_result)
        except ExportError as exc:
            return {
                "export_result": None,
                "export_error": exc.code,
                "reason_codes": _combine_errors(
                    state.get("reason_codes"),
                    [exc.code],
                ),
                "trace": _trace(state, "export"),
            }
        except Exception:  # noqa: BLE001 - export boundary
            return {
                "export_result": None,
                "export_error": "EXPORT_SERVICE_ERROR",
                "reason_codes": _combine_errors(
                    state.get("reason_codes"),
                    ["EXPORT_SERVICE_ERROR"],
                ),
                "trace": _trace(state, "export"),
            }
        return {
            "export_result": result,
            "export_error": None,
            "trace": _trace(state, "export"),
        }

    def await_review(state: DocumentState) -> dict[str, Any]:
        batch = list(state.get("review_batch") or [])
        if not batch:
            return {
                "review_submissions": [],
                "route": "finalize",
                "trace": _trace(state, "await_review"),
            }

        if budget is not None:
            budget.pause_runtime()
        resume_value = interrupt({
            "type": "review_required",
            "run_id": state.get("run_id"),
            "review_generation": state.get("review_generation", 0),
            "review_batch": [
                item.model_dump(mode="json")
                for item in batch
            ],
        })
        try:
            submissions = normalize_review_submissions(resume_value)
        except Exception:  # noqa: BLE001 - review input boundary
            submissions = []
        return {
            "review_submissions": submissions,
            "review_state": "in_progress",
            "trace": _trace(state, "await_review"),
        }

    def review(state: DocumentState) -> dict[str, Any]:
        if budget is not None:
            budget.resume_runtime()
        batch = list(state.get("review_batch") or [])
        submissions = list(state.get("review_submissions") or [])
        reasons = list(state.get("reason_codes") or [])

        if not submissions:
            return {
                "review_submissions": [],
                "review_batch": batch,
                "review_state": "awaiting_action",
                "reason_codes": _combine_errors(
                    reasons,
                    ["REVIEW_SUBMISSION_INVALID"],
                ),
                "route": "await_review" if batch else "finalize",
                "trace": _trace(state, "review"),
            }

        verdicts = list(
            state.get("collected_verdicts")
            or (state.get("verdicts") or {}).values()
        )
        tasks = dict(state.get("tasks") or {})

        def revalidate(verdict, candidates, original_candidates):
            task = tasks.get(verdict.task_id)
            if task is None:
                return None
            return run_parameter_revalidate(
                validator,
                task,
                candidates,
                original_candidates=original_candidates,
                budget=budget,
            )

        updated, records, action_ids, remaining = (
            apply_review_submissions(
                verdicts,
                submissions,
                revalidate=revalidate,
                processed_action_ids=(
                    state.get("review_action_ids") or []
                ),
            )
        )
        summary = _summarize(updated, state.get("plan"))
        history = list(state.get("review_history") or [])
        history.extend(records)
        return {
            "verdicts": {
                verdict.task_id: verdict
                for verdict in updated
            },
            "collected_verdicts": updated,
            "summary": summary,
            "review_batch": remaining,
            "review_submissions": [],
            "review_history": history,
            "review_action_ids": action_ids,
            "review_generation": (
                state.get("review_generation", 0) + 1
            ),
            "review_state": (
                "awaiting_action" if remaining else "settled"
            ),
            "reason_codes": _combine_errors(
                reasons,
                [
                    code
                    for record in records
                    for code in record.reason_codes
                ],
            ),
            "route": "await_review" if remaining else "finalize",
            "trace": _trace(state, "review"),
        }

    def finalize(state: DocumentState) -> dict[str, Any]:
        plan = state.get("plan")
        verdicts = sorted(
            state.get("collected_verdicts")
            or list((state.get("verdicts") or {}).values()),
            key=lambda verdict: verdict.task_id,
        )
        summary = state.get("summary") or _summarize(
            verdicts,
            plan if isinstance(plan, DocumentPlan) else None,
        )
        status, outcome, reasons = _final_status(
            state,
            plan if isinstance(plan, DocumentPlan) else None,
            verdicts,
            summary,
        )
        trace = _trace(state, "finalize")
        payload = DocumentVerdict(
            run_id=state.get("run_id") or "",
            document_id=(
                state.get("document_id")
                or (plan.document_id if plan is not None else "")
            ),
            part_number=(state.get("context") or {}).get(
                "part_number"
            ),
            status=status,
            outcome=outcome,
            verdicts=verdicts,
            plan=plan,
            summary=summary,
            reason_codes=reasons,
            errors=list(state.get("errors") or []),
            trace=trace,
            worker_trace=sorted(state.get("worker_trace") or []),
            budget_summary=(
                budget.summary()
                if budget is not None
                else state.get("budget_summary")
            ),
            review_state=state.get("review_state", "none"),
            review_generation=state.get("review_generation", 0),
            review_history=list(
                state.get("review_history") or []
            ),
            review_batch=list(state.get("review_batch") or []),
            gate_result=state.get("gate_result"),
            gate_history=list(state.get("gate_history") or []),
            commit_result=state.get("commit_result"),
            commit_error=state.get("commit_error"),
            export_result=state.get("export_result"),
            export_error=state.get("export_error"),
        )
        return {
            "status": status,
            "outcome": outcome,
            "reason_codes": reasons,
            "final_verdict": payload,
            "trace": trace,
        }

    return {
        "initialize": initialize,
        "ingest": ingest,
        "plan": plan,
        "dispatch": dispatch,
        "run_parameter": run_parameter,
        "collect": collect,
        "gate": gate,
        "commit": commit,
        "export": export,
        "await_review": await_review,
        "review": review,
        "finalize": finalize,
    }


def _base_final_status(
    state: DocumentState,
    plan: DocumentPlan | None,
    verdicts: list[ParameterVerdict],
    summary: DocumentSummary,
) -> tuple[str, str, list[str]]:
    budget_summary = state.get("budget_summary")
    budget_reasons = (
        budget_summary.reason_codes
        if budget_summary is not None
        else []
    )
    reasons = _combine_errors(
        state.get("errors"),
        state.get("reason_codes"),
        plan.reason_codes if plan is not None else [],
        budget_reasons,
    )

    if plan is not None and plan.budget_exhausted:
        return (
            "budget_exhausted",
            "budget_exhausted",
            _combine_errors(reasons, ["TASK_BUDGET_EXHAUSTED"]),
        )

    if not verdicts:
        if budget_summary is not None and budget_summary.exhausted:
            return (
                "budget_exhausted",
                "budget_exhausted",
                _combine_errors(
                    reasons,
                    ["GLOBAL_BUDGET_EXHAUSTED"],
                ),
            )
        return (
            "failed",
            "system_failed",
            _combine_errors(reasons, ["SYSTEM_FAILURE"]),
        )

    if summary.conflicted:
        reasons = _combine_errors(
            reasons,
            ["CONFLICTS_UNRESOLVED"],
        )

    if (
        summary.conflicted == 0
        and all(
            verdict.task_status == "succeeded"
            for verdict in verdicts
        )
    ):
        outcome = (
            "records_found"
            if (
                summary.validated_records > 0
                or any(
                    verdict.outcome == "records_found"
                    for verdict in verdicts
                )
            )
            else "no_records"
        )
        return (
            "succeeded",
            outcome,
            _combine_errors(reasons, ["ALL_TASKS_SUCCEEDED"]),
        )

    if any(
        verdict.task_status
        in {"succeeded", "partially_succeeded", "awaiting_review"}
        for verdict in verdicts
    ):
        return (
            "partially_succeeded",
            "mixed_results",
            _combine_errors(reasons, ["MIXED_RESULTS"]),
        )

    if all(
        verdict.task_status == "budget_exhausted"
        for verdict in verdicts
    ):
        return (
            "budget_exhausted",
            "budget_exhausted",
            _combine_errors(reasons, ["TASK_BUDGET_EXHAUSTED"]),
        )

    return (
        "failed",
        "system_failed",
        _combine_errors(reasons, ["SYSTEM_FAILURE"]),
    )


def _final_status(
    state: DocumentState,
    plan: DocumentPlan | None,
    verdicts: list[ParameterVerdict],
    summary: DocumentSummary,
) -> tuple[str, str, list[str]]:
    status, outcome, reasons = _base_final_status(
        state,
        plan,
        verdicts,
        summary,
    )
    commit_result = state.get("commit_result")
    commit_error = state.get("commit_error")
    export_error = state.get("export_error")
    committed_total = 0
    if commit_result is not None:
        committed_total = (
            commit_result.committed_count
            + commit_result.version_updated_count
            + commit_result.reused_count
        )

    if commit_error:
        return (
            "failed",
            "system_failed",
            _combine_errors(
                reasons,
                ["COMMIT_FAILED", commit_error, "EXPORT_FAILED", export_error]
                if export_error
                else ["COMMIT_FAILED", commit_error],
            ),
        )

    if export_error:
        if committed_total > 0:
            return (
                "partially_succeeded",
                "mixed_results",
                _combine_errors(
                    reasons,
                    ["EXPORT_FAILED", export_error],
                ),
            )
        return (
            "failed",
            "system_failed",
            _combine_errors(
                reasons,
                ["EXPORT_FAILED", export_error],
            ),
        )

    if commit_result is not None:
        if commit_result.status in {"conflict", "failed"}:
            return (
                "failed",
                "system_failed",
                _combine_errors(reasons, ["COMMIT_FAILED"]),
            )
        if (
            commit_result.status == "no_eligible_records"
            and status == "succeeded"
        ):
            return (
                "failed",
                "system_failed",
                _combine_errors(reasons, ["NO_ELIGIBLE_RECORDS"]),
            )
        if (
            commit_result.status == "partially_committed"
            and status == "succeeded"
        ):
            return (
                "partially_succeeded",
                "mixed_results",
                _combine_errors(reasons, ["PARTIAL_COMMIT"]),
            )

    return status, outcome, reasons


def route_after_ingest(state: DocumentState) -> str:
    return "plan" if state.get("route") == "plan" else "finalize"


def route_after_gate(state: DocumentState) -> str:
    return (
        "await_review"
        if state.get("review_batch")
        else "commit"
    )


def route_after_plan(state: DocumentState) -> str:
    return (
        "dispatch"
        if state.get("route") == "dispatch"
        else "finalize"
    )


def fan_out_parameters(
    state: DocumentState,
) -> list[Send] | str:
    """Use LangGraph Send to run one isolated ParameterTask per branch."""

    tasks = list((state.get("tasks") or {}).values())
    if not tasks:
        return "collect"
    return [
        Send(
            "run_parameter",
            {"task": task.model_copy(deep=True)},
        )
        for task in tasks
    ]


def build_document_graph(
    agent,
    validator: V2Validator,
    *,
    tools=None,
    parameter_runner: ParameterRunner | None = None,
    commit_service=None,
    export_service=None,
    checkpointer=None,
    interrupt_before=None,
    interrupt_after=None,
    budget=None,
):
    if validator is None:
        raise ValueError("V2Validator is required")
    if budget is None:
        budget = getattr(agent, "budget", None)

    current_skill = get_ldo_skill()
    ensure_skill_matches(
        current_skill,
        getattr(validator, "skill", None),
        layer="validator",
    )
    agent_skill = getattr(agent, "skill", None)
    if agent is not None and agent_skill is not None:
        ensure_skill_matches(
            current_skill,
            agent_skill,
            layer="agent",
        )

    if tools is None:
        tools = getattr(agent, "tools", None)

    agent_index = getattr(tools, "document_index", None)
    if (
        agent_index is not None
        and agent_index.document_id
        != validator.document_index.document_id
    ):
        raise ValueError(
            "DatasheetExtractionAgent and V2Validator "
            "must share the same document"
        )

    if parameter_runner is None:
        if agent is None:
            raise ValueError(
                "agent is required when parameter_runner is not provided"
            )

        def parameter_runner(task: ParameterTask) -> ParameterVerdict:
            return run_parameter_task(
                agent,
                validator,
                task,
                tools=tools,
                budget=getattr(agent, "budget", None),
            )

    nodes = create_document_nodes(
        validator,
        parameter_runner,
        commit_service=commit_service,
        export_service=export_service,
        budget=budget,
    )
    builder = StateGraph(DocumentState)
    for name, node in nodes.items():
        builder.add_node(name, node)

    builder.add_edge(START, "initialize")
    builder.add_edge("initialize", "ingest")
    builder.add_conditional_edges(
        "ingest",
        route_after_ingest,
        {
            "plan": "plan",
            "finalize": "finalize",
        },
    )
    builder.add_conditional_edges(
        "plan",
        route_after_plan,
        {
            "dispatch": "dispatch",
            "finalize": "finalize",
        },
    )
    builder.add_conditional_edges(
        "dispatch",
        fan_out_parameters,
        {
            "collect": "collect",
        },
    )
    builder.add_edge("run_parameter", "collect")
    builder.add_edge("collect", "gate")
    builder.add_conditional_edges(
        "gate",
        route_after_gate,
        {
            "await_review": "await_review",
            "commit": "commit",
        },
    )
    builder.add_edge("await_review", "review")
    builder.add_edge("review", "gate")
    builder.add_edge("commit", "export")
    builder.add_edge("export", "finalize")
    builder.add_edge("finalize", END)

    return builder.compile(
        checkpointer=checkpointer,
        interrupt_before=interrupt_before,
        interrupt_after=interrupt_after,
    )


def initial_document_state(
    request: DocumentRequest,
    *,
    run_id: str | None = None,
) -> DocumentState:
    return {
        "request": request,
        "run_id": run_id or request.run_id or "",
        "document_id": request.document_id or "",
        "context": {},
        "plan": None,
        "tasks": {},
        "verdicts": {},
        "collected_verdicts": [],
        "summary": DocumentSummary(),
        "status": "pending",
        "outcome": "",
        "route": "pending",
        "reason_codes": [],
        "errors": [],
        "trace": [],
        "worker_trace": [],
        "budget_summary": None,
        "review_batch": [],
        "review_history": [],
        "review_action_ids": [],
        "review_submissions": [],
        "review_state": "none",
        "review_generation": 0,
        "gate_result": None,
        "gate_history": [],
        "commit_result": None,
        "commit_error": None,
        "export_result": None,
        "export_error": None,
    }


def run_document_state(
    agent,
    validator: V2Validator,
    request: DocumentRequest,
    *,
    tools=None,
    parameter_runner: ParameterRunner | None = None,
    commit_service=None,
    export_service=None,
    checkpointer=None,
    resume: bool = False,
    resume_value=None,
    run_id: str | None = None,
    interrupt_before=None,
    interrupt_after=None,
    budget=None,
) -> DocumentState:
    if (resume or resume_value is not None) and not (
        run_id or request.run_id
    ):
        raise ValueError("resume requires run_id")
    resolved_run_id = (
        run_id or request.run_id or uuid.uuid4().hex
    )
    graph = build_document_graph(
        agent,
        validator,
        tools=tools,
        parameter_runner=parameter_runner,
        commit_service=commit_service,
        export_service=export_service,
        checkpointer=checkpointer,
        interrupt_before=interrupt_before,
        interrupt_after=interrupt_after,
        budget=budget,
    )
    config = {
        "configurable": {"thread_id": resolved_run_id},
        "max_concurrency": max(
            1,
            int(request.max_parallel_workers),
        ),
    }
    if resume or resume_value is not None:
        if checkpointer is None:
            raise ValueError(
                "resume requires a checkpointer"
            )
        mismatch = plan_skill_mismatch(
            graph.get_state(config).values,
            get_ldo_skill(),
        )
        if mismatch is not None:
            raise mismatch
        if resume_value is not None:
            return graph.invoke(
                Command(resume=resume_value),
                config=config,
            )
        return graph.invoke(None, config=config)
    return graph.invoke(
        initial_document_state(request, run_id=resolved_run_id),
        config=config,
    )


def run_document_task(
    agent,
    validator: V2Validator,
    request: DocumentRequest,
    *,
    tools=None,
    parameter_runner: ParameterRunner | None = None,
    commit_service=None,
    export_service=None,
    checkpointer=None,
    resume: bool = False,
    resume_value=None,
    run_id: str | None = None,
    interrupt_before=None,
    interrupt_after=None,
    budget=None,
) -> DocumentVerdict:
    state = run_document_state(
        agent,
        validator,
        request,
        tools=tools,
        parameter_runner=parameter_runner,
        commit_service=commit_service,
        export_service=export_service,
        checkpointer=checkpointer,
        resume=resume,
        resume_value=resume_value,
        run_id=run_id,
        interrupt_before=interrupt_before,
        interrupt_after=interrupt_after,
        budget=budget,
    )
    return state["final_verdict"]
