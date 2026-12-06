"""Parameter-level LangGraph workflow.

Topology:
    load_context --(mode=extract)--> retrieve/extract -> evaluate
    load_context --(mode=revalidate)--> evaluate
    retrieve/extract -> evaluate
                     -> verdict_failed
                     -> verdict_budget_exhausted
                     -> verdict_no_records
    evaluate -> verdict_succeeded
             -> verdict_partial
             -> verdict_review
             -> verdict_invalid
             -> verdict_failed
             -> verdict_budget_exhausted

mode=revalidate skips LLM extraction and automatic Repair. It only applies
the existing V2Validator to supplied candidates.

TaskStatus/TaskOutcome are task-level. ValidationStatus stays per Candidate.
"""

from __future__ import annotations

import logging
from typing import Any

from langgraph.graph import END, START, StateGraph

from app.agents.parameter_repair import (
    has_repairable_candidate,
    repair_round,
)
from app.agents.parameter_state import ParameterState
from app.agents.parameter_status import (
    classify_retrieval,
    evaluate_route,
    resolve_verdict_status,
)
from app.schemas.parameter_workflow import (
    ParameterTask,
    ParameterVerdict,
)
from app.schemas.validation import (
    ValidationReport,
    ValidationSummary,
)
from app.tools.registry import ToolExecutor, ToolRegistry
from app.validation.v2_validator import (
    V2Validator,
    apply_validation_result,
)


def _task(state: ParameterState) -> ParameterTask:
    task = state["task"]
    if isinstance(task, dict):
        return ParameterTask.model_validate(task)
    return task


def _trace(state: ParameterState, node_name: str) -> list[str]:
    return [*state.get("trace", []), node_name]


def _combine_errors(*groups: Any) -> list[str]:
    result: list[str] = []
    for group in groups:
        if not group:
            continue
        for error in group:
            if error not in result:
                result.append(error)
    return result


def create_parameter_nodes(
    agent,
    validator: V2Validator,
    repair_executor: ToolExecutor | None = None,
    budget=None,
):
    """Create nodes with injected Agent/Validator/repair-tool dependencies."""

    def load_context(state: ParameterState) -> dict[str, Any]:
        task = _task(state)
        index = validator.document_index
        errors = list(state.get("errors") or [])
        mode = state.get("mode") or task.mode or "extract"

        if task.document_id and task.document_id != index.document_id:
            errors = _combine_errors(
                errors,
                ["DOCUMENT_ID_MISMATCH"],
            )

        return {
            "task": task,
            "mode": mode,
            "context": {
                "document_id": index.document_id,
                "part_number": index.part_number,
                "page_count": index.page_count,
                "table_count": len(index.tables),
                "variant_count": len(index.variants),
            },
            "errors": errors,
            "route": (
                "evaluate"
                if mode == "revalidate" and not errors
                else "pending"
            ),
            "task_status": "in_progress",
            "max_repair_rounds": min(task.max_repair_rounds, 2),
            "repair_budget": task.repair_budget,
            "repair_tool_budget": task.repair_tool_budget,
            "trace": _trace(state, "load_context"),
        }

    def retrieve_extract(state: ParameterState) -> dict[str, Any]:
        task = _task(state)
        errors = list(state.get("errors") or [])

        # A context error (for example document mismatch) is a system
        # failure, not a business pending review. Do not call the model.
        if errors:
            return {
                "candidates": [],
                "errors": errors,
                "route": "failed",
                "outcome": "system_failed",
                "system_failed": True,
                "reason_codes": errors,
                "trace": _trace(state, "retrieve_extract"),
            }

        try:
            agent_result = agent.run(task.parameter_name)
        except Exception:  # noqa: BLE001 - graph boundary
            logging.getLogger(__name__).exception(
                "parameter extraction failed: %s",
                task.parameter_name,
            )
            return {
                "candidates": [],
                "errors": ["AGENT_ERROR"],
                "route": "failed",
                "outcome": "system_failed",
                "system_failed": True,
                "reason_codes": ["AGENT_ERROR", "SYSTEM_FAILURE"],
                "trace": _trace(state, "retrieve_extract"),
            }

        classification = classify_retrieval(agent_result, task)
        candidates = []
        for index, candidate in enumerate(
            agent_result.candidates,
            start=1,
        ):
            if candidate.candidate_id is None:
                candidate = candidate.model_copy(
                    update={
                        "candidate_id": (
                            f"{task.task_id}-c{index}"
                        )
                    }
                )
            candidates.append(candidate)

        return {
            "agent_result": agent_result,
            "candidates": candidates,
            "original_candidates": list(candidates),
            "errors": _combine_errors(errors, agent_result.errors),
            "route": classification.route,
            "outcome": classification.outcome,
            "budget_exhausted": classification.budget_exhausted,
            "system_failed": classification.system_failed,
            "reason_codes": classification.reason_codes,
            "trace": _trace(state, "retrieve_extract"),
        }

    def evaluate(state: ParameterState) -> dict[str, Any]:
        task = _task(state)
        candidates = list(state.get("candidates") or [])

        if not candidates:
            report = ValidationReport(
                parameter_name=task.parameter_name,
                results=[],
                summary=ValidationSummary(),
            )
            return {
                "validation_report": report,
                "route": "failed",
                "outcome": "system_failed",
                "system_failed": True,
                "reason_codes": _combine_errors(
                    state.get("reason_codes"),
                    ["SYSTEM_FAILURE"],
                ),
                "trace": _trace(state, "evaluate"),
            }

        report = validator.validate_candidates(
            candidates,
            expected_parameter_name=task.parameter_name,
        )
        updated = [
            apply_validation_result(candidate, result)
            for candidate, result in zip(
                candidates,
                report.results,
            )
        ]

        route = evaluate_route(state, report.summary)
        repairable = has_repairable_candidate(
            candidates,
            report,
            footnote_repair_available=repair_executor is not None,
        )
        reasons = list(state.get("reason_codes") or [])
        max_rounds = state.get(
            "max_repair_rounds",
            min(task.max_repair_rounds, 2),
        )
        repair_budget = state.get(
            "repair_budget",
            task.repair_budget,
        )
        round_number = state.get("repair_round", 0)
        actions_used = state.get("repair_actions_used", 0)
        stop_reason = state.get("repair_stop_reason")

        repair_allowed = (
            state.get("mode") != "revalidate"
            and route in {"partial", "review", "invalid"}
            and not state.get("system_failed")
            and not state.get("budget_exhausted")
            and repairable
        )

        if repair_allowed:
            if round_number >= max_rounds:
                reasons = _combine_errors(
                    reasons,
                    ["REPAIR_ROUNDS_EXHAUSTED"],
                )
            elif actions_used >= repair_budget:
                reasons = _combine_errors(
                    reasons,
                    ["REPAIR_BUDGET_EXHAUSTED"],
                )
            elif stop_reason:
                reasons = _combine_errors(
                    reasons,
                    [stop_reason],
                )
            else:
                route = "repair"

        return {
            "candidates": updated,
            "original_candidates": (
                state.get("original_candidates") or candidates
            ),
            "validation_report": report,
            "original_validation_report": (
                state.get("original_validation_report") or report
            ),
            "route": route,
            "reason_codes": reasons,
            "trace": _trace(state, "evaluate"),
        }

    def repair(state: ParameterState) -> dict[str, Any]:
        task = _task(state)
        candidates = list(state.get("candidates") or [])
        report = state.get("validation_report")

        if report is None:
            return {
                "candidates": candidates,
                "route": "evaluate",
                "reason_codes": _combine_errors(
                    state.get("reason_codes"),
                    ["REPAIR_CONTEXT_MISSING"],
                ),
                "trace": _trace(state, "repair"),
            }

        round_number = state.get("repair_round", 0) + 1
        repair_action_budget = state.get(
            "repair_budget",
            task.repair_budget,
        )
        actions_used = state.get("repair_actions_used", 0)
        result = repair_round(
            candidates,
            report,
            round_number=round_number,
            budget=repair_action_budget,
            actions_used=actions_used,
            footnote_executor=repair_executor,
            validator=validator,
            footnote_tables=set(
                state.get("repair_footnote_tables") or []
            ),
        )

        reasons = list(state.get("reason_codes") or [])
        stop_reason = state.get("repair_stop_reason")

        if result.tool_budget_exhausted:
            stop_reason = "REPAIR_TOOL_BUDGET_EXHAUSTED"
        elif result.budget_exhausted:
            stop_reason = "REPAIR_BUDGET_EXHAUSTED"
        elif result.applied == 0:
            stop_reason = "REPAIR_NO_PROGRESS"

        if stop_reason:
            reasons = _combine_errors(reasons, [stop_reason])
        if budget is not None and budget.is_exhausted():
            reasons = _combine_errors(
                reasons,
                ["GLOBAL_BUDGET_EXHAUSTED"],
            )

        history = list(state.get("repair_history") or [])
        history.extend(result.history)

        return {
            "candidates": result.candidates,
            "original_candidates": (
                state.get("original_candidates") or candidates
            ),
            "original_validation_report": (
                state.get("original_validation_report") or report
            ),
            "repair_round": round_number,
            "repair_actions_used": result.actions_used,
            "repair_history": history,
            "repair_stop_reason": stop_reason,
            "repair_footnote_tables": sorted(
                result.footnote_tables
            ),
            "repair_tool_trace": (
                list(repair_executor.trace)
                if repair_executor is not None
                else list(state.get("repair_tool_trace") or [])
            ),
            "reason_codes": reasons,
            "route": "evaluate",
            "trace": _trace(state, "repair"),
        }

    def make_verdict(route: str):
        def verdict(state: ParameterState) -> dict[str, Any]:
            task = _task(state)
            report = state.get("validation_report")
            summary = (
                report.summary
                if report is not None
                else ValidationSummary()
            )
            validations = (
                list(report.results)
                if report is not None
                else []
            )
            task_status, outcome, review_required, reasons = (
                resolve_verdict_status(route, state)
            )
            errors = _combine_errors(
                state.get("errors"),
                (
                    state.get("agent_result").errors
                    if state.get("agent_result") is not None
                    else []
                ),
            )
            original_report = state.get(
                "original_validation_report"
            )
            payload = ParameterVerdict(
                task_id=task.task_id,
                parameter_name=task.parameter_name,
                task_status=task_status,
                outcome=outcome,
                review_required=review_required,
                reason_codes=reasons,
                candidates=list(state.get("candidates") or []),
                validations=validations,
                original_candidates=list(
                    state.get("original_candidates") or []
                ),
                original_validations=(
                    list(original_report.results)
                    if original_report is not None
                    else []
                ),
                repair_history=list(
                    state.get("repair_history") or []
                ),
                repair_rounds=state.get("repair_round", 0),
                repair_actions_used=state.get(
                    "repair_actions_used",
                    0,
                ),
                schema_repair_attempts=(
                    state.get("agent_result").schema_repair_attempts
                    if state.get("agent_result") is not None
                    else 0
                ),
                agent_tool_trace=(
                    list(state.get("agent_result").tool_trace)
                    if state.get("agent_result") is not None
                    else []
                ),
                repair_tool_trace=list(
                    state.get("repair_tool_trace") or []
                ),
                summary=summary,
                errors=errors,
            )
            return {
                "verdict": payload,
                "route": route,
                "task_status": task_status,
                "outcome": outcome,
                "review_required": review_required,
                "reason_codes": reasons,
                "trace": _trace(state, f"verdict_{route}"),
            }
        return verdict

    return {
        "load_context": load_context,
        "retrieve_extract": retrieve_extract,
        "evaluate": evaluate,
        "repair": repair,
        "verdict_succeeded": make_verdict("succeeded"),
        "verdict_partial": make_verdict("partial"),
        "verdict_review": make_verdict("review"),
        "verdict_invalid": make_verdict("invalid"),
        "verdict_failed": make_verdict("failed"),
        "verdict_budget_exhausted": make_verdict(
            "budget_exhausted"
        ),
        "verdict_no_records": make_verdict("no_records"),
    }


def route_after_load_context(state: ParameterState) -> str:
    if state.get("errors"):
        return "retrieve_extract"
    return (
        "evaluate"
        if state.get("mode") == "revalidate"
        else "retrieve_extract"
    )


def route_after_extract(state: ParameterState) -> str:
    route = state.get("route", "failed")
    if route in {
        "evaluate",
        "failed",
        "budget_exhausted",
        "no_records",
    }:
        return route
    return "failed"


def route_after_evaluate(state: ParameterState) -> str:
    route = state.get("route", "failed")
    if route in {
        "succeeded",
        "partial",
        "review",
        "invalid",
        "failed",
        "budget_exhausted",
        "repair",
    }:
        return route
    return "failed"


def build_parameter_graph(
    agent,
    validator: V2Validator,
    *,
    tools=None,
    repair_tool_budget: int = 2,
    budget=None,
):
    if tools is None:
        tools = getattr(agent, "tools", None)
    if budget is None:
        budget = getattr(agent, "budget", None)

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

    repair_executor = None
    if tools is not None:
        repair_executor = ToolExecutor(
            ToolRegistry(tools, skill=validator.skill),
            max_calls=max(0, int(repair_tool_budget)),
            budget=budget,
            budget_scope="repair",
        )

    nodes = create_parameter_nodes(
        agent,
        validator,
        repair_executor=repair_executor,
        budget=budget,
    )
    builder = StateGraph(ParameterState)

    for name, node in nodes.items():
        builder.add_node(name, node)

    builder.add_edge(START, "load_context")
    builder.add_conditional_edges(
        "load_context",
        route_after_load_context,
        {
            "retrieve_extract": "retrieve_extract",
            "evaluate": "evaluate",
        },
    )
    builder.add_conditional_edges(
        "retrieve_extract",
        route_after_extract,
        {
            "evaluate": "evaluate",
            "failed": "verdict_failed",
            "budget_exhausted": "verdict_budget_exhausted",
            "no_records": "verdict_no_records",
        },
    )
    builder.add_conditional_edges(
        "evaluate",
        route_after_evaluate,
        {
            "succeeded": "verdict_succeeded",
            "partial": "verdict_partial",
            "review": "verdict_review",
            "invalid": "verdict_invalid",
            "failed": "verdict_failed",
            "budget_exhausted": "verdict_budget_exhausted",
            "repair": "repair",
        },
    )
    builder.add_edge("repair", "evaluate")
    for node in (
        "verdict_succeeded",
        "verdict_partial",
        "verdict_review",
        "verdict_invalid",
        "verdict_failed",
        "verdict_budget_exhausted",
        "verdict_no_records",
    ):
        builder.add_edge(node, END)

    return builder.compile()


def run_parameter_state(
    agent,
    validator: V2Validator,
    task: ParameterTask,
    *,
    tools=None,
    mode: str | None = None,
    candidates=None,
    original_candidates=None,
    budget=None,
) -> ParameterState:
    graph = build_parameter_graph(
        agent,
        validator,
        tools=tools,
        repair_tool_budget=task.repair_tool_budget,
        budget=budget,
    )
    initial: ParameterState = {
        "task": task,
        "mode": mode or task.mode,
        "errors": [],
        "trace": [],
        "route": "pending",
        "task_status": "pending",
        "repair_round": 0,
        "repair_actions_used": 0,
        "repair_history": [],
        "repair_stop_reason": None,
        "repair_footnote_tables": [],
        "repair_tool_trace": [],
        "repair_tool_budget": task.repair_tool_budget,
    }
    if candidates is not None:
        initial["candidates"] = list(candidates)
        initial["original_candidates"] = list(
            original_candidates
            if original_candidates is not None
            else candidates
        )
    return graph.invoke(initial)


def run_parameter_revalidate(
    validator: V2Validator,
    task: ParameterTask,
    candidates,
    *,
    original_candidates=None,
    tools=None,
    budget=None,
) -> ParameterVerdict:
    """Evaluate existing candidates without any LLM extraction/repair."""

    state = run_parameter_state(
        None,
        validator,
        task,
        tools=tools,
        mode="revalidate",
        candidates=candidates,
        original_candidates=original_candidates,
        budget=budget,
    )
    return state["verdict"]


def run_parameter_task(
    agent,
    validator: V2Validator,
    task: ParameterTask,
    *,
    tools=None,
    budget=None,
) -> ParameterVerdict:
    state = run_parameter_state(
        agent,
        validator,
        task,
        tools=tools,
        budget=budget,
    )
    return state["verdict"]
