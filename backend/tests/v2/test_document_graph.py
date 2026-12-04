"""Offline tests for the document-level LangGraph workflow."""

from __future__ import annotations

import threading
import time

import pytest

from app.agents.document_graph import (
    create_document_nodes,
    initial_document_state,
    run_document_state,
    run_document_task,
)
from app.agents.document_state import (
    merge_verdicts,
    merge_worker_trace,
)
from app.parsing.evidence_store import EvidenceStore
from app.schemas.candidate import AgentResult, ParameterCandidate
from app.schemas.document import DocumentIndex
from app.schemas.document_workflow import (
    LDO_PARAMETERS,
    DocumentPlan,
    DocumentRequest,
)
from app.schemas.parameter_workflow import (
    ParameterTask,
    ParameterVerdict,
)
from app.schemas.validation import ValidationSummary
from app.validation.v2_validator import V2Validator


def _validator(document_id: str = "doc_test") -> V2Validator:
    index = DocumentIndex(
        document_id=document_id,
        filename="synthetic.pdf",
        pdf_sha256="pdf-hash",
        part_number="TPS7A02",
        page_count=1,
        source_hash="index-hash",
    )
    return V2Validator(index, EvidenceStore(index))


def _verdict(
    task: ParameterTask,
    status: str = "succeeded",
    *,
    validated: int = 1,
    pending_review: int = 0,
    invalid: int = 0,
    outcome: str | None = None,
    reason_codes: list[str] | None = None,
    candidates: list[ParameterCandidate] | None = None,
) -> ParameterVerdict:
    if outcome is None:
        if status == "succeeded":
            outcome = "records_found" if validated else "no_records"
        elif status in {"partially_succeeded", "awaiting_review"}:
            outcome = "records_found"
        elif status == "budget_exhausted":
            outcome = "system_failed"
        else:
            outcome = "system_failed"

    return ParameterVerdict(
        task_id=task.task_id,
        parameter_name=task.parameter_name,
        task_status=status,
        outcome=outcome,
        review_required=status in {
            "partially_succeeded",
            "awaiting_review",
        },
        reason_codes=list(reason_codes or []),
        candidates=list(candidates or []),
        summary=ValidationSummary(
            total=validated + pending_review + invalid,
            validated=validated,
            pending_review=pending_review,
            invalid=invalid,
        ),
    )


def _status_runner(statuses: dict[str, str]):
    def run(task: ParameterTask) -> ParameterVerdict:
        status = statuses.get(task.parameter_name, "succeeded")
        if status == "succeeded":
            return _verdict(task, status, validated=1)
        if status == "partially_succeeded":
            return _verdict(
                task,
                status,
                validated=1,
                pending_review=1,
            )
        if status == "awaiting_review":
            return _verdict(
                task,
                status,
                validated=0,
                pending_review=1,
            )
        return _verdict(task, status, validated=0)

    return run


def test_single_task_success_path():
    state = run_document_state(
        None,
        _validator(),
        DocumentRequest(
            document_id="doc_test",
            parameter_names=["dropout_voltage"],
            max_parallel_workers=2,
        ),
        parameter_runner=_status_runner({}),
    )
    final = state["final_verdict"]

    assert state["trace"] == [
        "initialize",
        "ingest",
        "plan",
        "dispatch",
        "collect",
        "gate",
        "commit",
        "export",
        "finalize",
    ]
    assert final.status == "succeeded"
    assert final.outcome == "records_found"
    assert final.gate_result is not None
    assert final.gate_result.counts.total == 1
    assert final.gate_result.counts.hard_fail == 1
    assert "NO_CANDIDATE_INCONSISTENT" in (
        final.gate_result.reason_codes
    )
    assert len(final.gate_history) == 1
    assert final.plan is not None
    assert len(final.plan.tasks) == 1
    assert final.plan.tasks[0].task_id == (
        "doc_test:dropout_voltage"
    )
    assert len(final.verdicts) == 1
    assert final.verdicts[0].task_id == "doc_test:dropout_voltage"
    assert final.summary.requested_count == 1
    assert final.summary.planned_count == 1
    assert final.summary.completed_count == 1
    assert final.summary.succeeded == 1
    assert final.summary.validated_records == 1
    assert final.summary.conflicted == 0
    assert final.summary.skipped_count == 0
    assert final.worker_trace == [
        "doc_test:dropout_voltage:succeeded"
    ]
    assert "ALL_TASKS_SUCCEEDED" in final.reason_codes


def test_mixed_parallel_results_are_all_preserved():
    statuses = {
        "input_voltage": "succeeded",
        "output_voltage": "partially_succeeded",
        "output_current": "awaiting_review",
        "quiescent_current": "failed",
        "dropout_voltage": "succeeded",
        "shutdown_current": "budget_exhausted",
    }
    final = run_document_task(
        None,
        _validator(),
        DocumentRequest(
            document_id="doc_test",
            max_parallel_workers=6,
        ),
        parameter_runner=_status_runner(statuses),
    )

    assert final.status == "partially_succeeded"
    assert final.outcome == "mixed_results"
    assert len(final.verdicts) == len(LDO_PARAMETERS) == 6
    assert [verdict.task_id for verdict in final.verdicts] == sorted(
        f"doc_test:{name}" for name in LDO_PARAMETERS
    )
    assert final.summary.requested_count == 6
    assert final.summary.planned_count == 6
    assert final.summary.completed_count == 6
    assert final.summary.succeeded == 2
    assert final.summary.partially_succeeded == 1
    assert final.summary.awaiting_review == 1
    assert final.summary.failed == 1
    assert final.summary.budget_exhausted == 1
    assert final.summary.validated_records == 3
    assert final.summary.pending_review_records == 2
    assert final.summary.conflicted == 0
    assert "MIXED_RESULTS" in final.reason_codes


def test_worker_failure_does_not_drop_other_results():
    def run(task: ParameterTask) -> ParameterVerdict:
        if task.parameter_name == "quiescent_current":
            raise RuntimeError("synthetic worker failure")
        return _verdict(task, "succeeded", validated=1)

    final = run_document_task(
        None,
        _validator(),
        DocumentRequest(document_id="doc_test"),
        parameter_runner=run,
    )

    assert final.status == "partially_succeeded"
    assert final.outcome == "mixed_results"
    assert len(final.verdicts) == 6
    assert final.summary.succeeded == 5
    assert final.summary.failed == 1

    failed = [
        verdict
        for verdict in final.verdicts
        if verdict.parameter_name == "quiescent_current"
    ]
    assert len(failed) == 1
    assert failed[0].task_status == "failed"
    assert failed[0].errors == ["PARAMETER_WORKER_ERROR"]
    assert "PARAMETER_WORKER_ERROR" in failed[0].reason_codes
    assert (
        "doc_test:quiescent_current:worker_error:RuntimeError"
        in final.worker_trace
    )


def test_all_tasks_failed_is_document_failure():
    final = run_document_task(
        None,
        _validator(),
        DocumentRequest(document_id="doc_test"),
        parameter_runner=_status_runner({
            name: "failed" for name in LDO_PARAMETERS
        }),
    )

    assert final.status == "failed"
    assert final.outcome == "system_failed"
    assert len(final.verdicts) == 6
    assert final.summary.failed == 6
    assert "SYSTEM_FAILURE" in final.reason_codes


def test_duplicate_parameter_names_create_one_task_per_task_id():
    calls: list[str] = []

    def run(task: ParameterTask) -> ParameterVerdict:
        calls.append(task.task_id)
        return _verdict(task, "succeeded", validated=1)

    final = run_document_task(
        None,
        _validator(),
        DocumentRequest(
            document_id="doc_test",
            parameter_names=[
                "dropout_voltage",
                "dropout_voltage",
                "input_voltage",
                "dropout_voltage",
            ],
        ),
        parameter_runner=run,
    )

    assert final.plan is not None
    assert len(final.plan.tasks) == 2
    assert len(calls) == 2
    assert len(set(calls)) == 2
    assert [task.task_id for task in final.plan.tasks] == [
        "doc_test:dropout_voltage",
        "doc_test:input_voltage",
    ]
    assert len(final.verdicts) == 2
    assert len({
        verdict.task_id for verdict in final.verdicts
    }) == 2


def _candidate_verdict(
    task: ParameterTask,
    version: int,
    raw_value: str,
) -> ParameterVerdict:
    return _verdict(
        task,
        "succeeded",
        validated=1,
        candidates=[
            ParameterCandidate(
                parameter_name=task.parameter_name,
                raw_value=raw_value,
                candidate_version=version,
            )
        ],
    )


def test_merge_verdicts_duplicate_merge_is_idempotent():
    task = ParameterTask(
        task_id="doc_test:dropout_voltage",
        parameter_name="dropout_voltage",
    )
    verdict = _candidate_verdict(task, 0, "100")

    merged = merge_verdicts({}, {task.task_id: verdict})
    for _ in range(3):
        merged = merge_verdicts(merged, {task.task_id: verdict})

    assert merged[task.task_id] == verdict
    assert merge_verdicts(
        {task.task_id: verdict},
        {task.task_id: verdict},
    )[task.task_id] == verdict


def test_merge_verdicts_higher_version_wins_in_any_order():
    task = ParameterTask(
        task_id="doc_test:dropout_voltage",
        parameter_name="dropout_voltage",
    )
    older = _candidate_verdict(task, 0, "100")
    newer = _candidate_verdict(task, 1, "200")

    assert merge_verdicts(
        {task.task_id: older},
        {task.task_id: newer},
    )[task.task_id] == newer
    assert merge_verdicts(
        {task.task_id: newer},
        {task.task_id: older},
    )[task.task_id] == newer


def test_merge_verdicts_same_version_conflict_is_order_independent():
    task = ParameterTask(
        task_id="doc_test:dropout_voltage",
        parameter_name="dropout_voltage",
    )
    first = _candidate_verdict(task, 0, "100")
    second = _candidate_verdict(task, 0, "200")

    forward = merge_verdicts(
        {task.task_id: first},
        {task.task_id: second},
    )[task.task_id]
    reverse = merge_verdicts(
        {task.task_id: second},
        {task.task_id: first},
    )[task.task_id]

    assert forward == reverse
    assert forward.conflict is not None
    assert forward.conflict.candidate_version == 0
    assert len(forward.conflict.content_hashes) == 2
    assert len(set(forward.conflict.content_hashes)) == 2
    assert forward.task_status == "failed"
    assert forward.outcome == "system_failed"
    assert forward.review_required is False
    assert forward.candidates == []
    assert forward.validations == []
    assert forward.summary.validated == 0
    assert "CONFLICTING_VERDICT" in forward.reason_codes
    assert "SYSTEM_FAILURE" in forward.reason_codes


def test_merge_verdicts_three_way_conflict_is_associative():
    task = ParameterTask(
        task_id="doc_test:dropout_voltage",
        parameter_name="dropout_voltage",
    )
    first = _candidate_verdict(task, 0, "100")
    second = _candidate_verdict(task, 0, "200")
    third = _candidate_verdict(task, 0, "300")

    left = merge_verdicts(
        merge_verdicts(
            {task.task_id: first},
            {task.task_id: second},
        ),
        {task.task_id: third},
    )[task.task_id]
    right = merge_verdicts(
        {task.task_id: first},
        merge_verdicts(
            {task.task_id: second},
            {task.task_id: third},
        ),
    )[task.task_id]
    shuffled = merge_verdicts(
        merge_verdicts(
            {task.task_id: third},
            {task.task_id: first},
        ),
        {task.task_id: second},
    )[task.task_id]

    assert left == right == shuffled
    assert left.conflict is not None
    assert len(left.conflict.content_hashes) == 3
    assert left.candidates == []
    assert left.summary.validated == 0


def test_merge_verdicts_newer_version_resolves_conflict_in_any_order():
    task = ParameterTask(
        task_id="doc_test:dropout_voltage",
        parameter_name="dropout_voltage",
    )
    first = _candidate_verdict(task, 0, "100")
    second = _candidate_verdict(task, 0, "200")
    resolved = _candidate_verdict(task, 1, "300")

    conflict = merge_verdicts(
        {task.task_id: first},
        {task.task_id: second},
    )
    left = merge_verdicts(
        conflict,
        {task.task_id: resolved},
    )[task.task_id]
    right = merge_verdicts(
        merge_verdicts(
            {task.task_id: resolved},
            {task.task_id: first},
        ),
        {task.task_id: second},
    )[task.task_id]

    assert left == right == resolved
    assert left.conflict is None


def test_merge_worker_trace_is_order_independent_and_idempotent():
    first = ["a:ok", "b:ok"]
    second = ["c:ok"]

    forward = merge_worker_trace(first, second)
    reverse = merge_worker_trace(second, first)
    repeated = merge_worker_trace(forward, first)

    assert forward == reverse == repeated
    assert forward == ["a:ok", "b:ok", "c:ok"]


def test_conflict_is_not_qualified_in_collect_and_finalize():
    validator = _validator()
    task = ParameterTask(
        task_id="doc_test:dropout_voltage",
        parameter_name="dropout_voltage",
    )
    first = _candidate_verdict(task, 0, "100")
    second = _candidate_verdict(task, 0, "200")
    conflict = merge_verdicts(
        {task.task_id: first},
        {task.task_id: second},
    )[task.task_id]

    plan = DocumentPlan(
        document_id="doc_test",
        requested_parameters=["dropout_voltage"],
        tasks=[task],
        task_budget=6,
    )
    state = initial_document_state(DocumentRequest(
        document_id="doc_test",
        parameter_names=["dropout_voltage"],
    ))
    state.update({
        "run_id": "run_conflict",
        "document_id": "doc_test",
        "context": {"part_number": "TPS7A02"},
        "plan": plan,
        "tasks": {task.task_id: task},
        "verdicts": {task.task_id: conflict},
    })

    nodes = create_document_nodes(validator, lambda item: first)
    collected = nodes["collect"](state)
    assert collected["summary"].conflicted == 1
    assert collected["summary"].succeeded == 0
    assert collected["summary"].failed == 1
    assert collected["summary"].validated_records == 0
    assert "CONFLICTS_UNRESOLVED" in collected["reason_codes"]

    finalized = nodes["finalize"]({
        **state,
        **collected,
    })["final_verdict"]

    assert finalized.status == "failed"
    assert finalized.outcome == "system_failed"
    assert finalized.summary.conflicted == 1
    assert finalized.summary.succeeded == 0
    assert finalized.summary.validated_records == 0
    assert "CONFLICTING_VERDICT" in finalized.reason_codes
    assert "CONFLICTS_UNRESOLVED" in finalized.reason_codes
    assert "ALL_TASKS_SUCCEEDED" not in finalized.reason_codes
    assert finalized.verdicts[0].candidates == []
    assert finalized.verdicts[0].summary.validated == 0


def test_parallel_workers_do_not_share_mutable_task_state():
    seen_tasks: list[ParameterTask] = []
    lock = threading.Lock()

    def run(task: ParameterTask) -> ParameterVerdict:
        with lock:
            seen_tasks.append(task)
        original_name = task.parameter_name
        task.max_repair_rounds = 0
        task.repair_budget = 999
        task.repair_tool_budget = 999
        return _verdict(task, "succeeded", validated=1).model_copy(
            update={"parameter_name": original_name}
        )

    state = run_document_state(
        None,
        _validator(),
        DocumentRequest(
            document_id="doc_test",
            max_parallel_workers=6,
            max_repair_rounds=2,
            repair_budget=20,
            repair_tool_budget=2,
        ),
        parameter_runner=run,
    )
    final = state["final_verdict"]

    assert len(seen_tasks) == 6
    assert len({id(task) for task in seen_tasks}) == 6
    assert len({task.task_id for task in seen_tasks}) == 6
    assert final.plan is not None
    assert all(
        task.max_repair_rounds == 2
        and task.repair_budget == 20
        and task.repair_tool_budget == 2
        for task in final.plan.tasks
    )
    assert all(
        verdict.task_id == f"doc_test:{verdict.parameter_name}"
        for verdict in final.verdicts
    )


def test_document_graph_runs_parallel_branches_offline():
    lock = threading.Lock()
    active = 0
    max_active = 0
    calls: list[str] = []

    def run(task: ParameterTask) -> ParameterVerdict:
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
            calls.append(task.parameter_name)
        time.sleep(0.02)
        with lock:
            active -= 1
        return _verdict(task, "succeeded", validated=1)

    final = run_document_task(
        None,
        _validator(),
        DocumentRequest(
            document_id="doc_test",
            max_parallel_workers=6,
        ),
        parameter_runner=run,
    )

    assert len(calls) == 6
    assert len(set(calls)) == 6
    assert max_active >= 2
    assert final.status == "succeeded"
    assert len(final.verdicts) == 6
    assert [verdict.task_id for verdict in final.verdicts] == sorted(
        f"doc_test:{name}" for name in LDO_PARAMETERS
    )
    assert final.worker_trace == sorted(final.worker_trace)


def test_parallel_completion_order_does_not_change_document_verdict():
    def delayed_runner(delays: dict[str, float]):
        def run(task: ParameterTask) -> ParameterVerdict:
            time.sleep(delays.get(task.parameter_name, 0.0))
            return _verdict(task, "succeeded", validated=1)

        return run

    first = run_document_task(
        None,
        _validator(),
        DocumentRequest(
            run_id="run-order",
            document_id="doc_test",
            max_parallel_workers=6,
        ),
        parameter_runner=delayed_runner({
            LDO_PARAMETERS[0]: 0.05,
        }),
    )
    second = run_document_task(
        None,
        _validator(),
        DocumentRequest(
            run_id="run-order",
            document_id="doc_test",
            max_parallel_workers=6,
        ),
        parameter_runner=delayed_runner({
            LDO_PARAMETERS[-1]: 0.05,
        }),
    )

    assert first.worker_trace == sorted(first.worker_trace)
    assert second.worker_trace == sorted(second.worker_trace)
    assert first.model_dump(exclude={"run_id"}) == (
        second.model_dump(exclude={"run_id"})
    )


def test_task_budget_truncates_plan_without_dropping_results():
    calls: list[str] = []

    def run(task: ParameterTask) -> ParameterVerdict:
        calls.append(task.parameter_name)
        return _verdict(task, "succeeded", validated=1)

    final = run_document_task(
        None,
        _validator(),
        DocumentRequest(
            document_id="doc_test",
            task_budget=4,
            max_parallel_workers=4,
        ),
        parameter_runner=run,
    )

    assert final.plan is not None
    assert final.plan.task_budget == 4
    assert len(final.plan.tasks) == 4
    assert len(calls) == 4
    assert final.plan.skipped_parameters == list(
        LDO_PARAMETERS[4:]
    )
    assert final.plan.budget_exhausted is True
    assert "TASK_BUDGET_TRUNCATED" in final.plan.reason_codes
    assert final.status == "budget_exhausted"
    assert final.outcome == "budget_exhausted"
    assert final.summary.requested_count == 6
    assert final.summary.planned_count == 4
    assert final.summary.completed_count == 4
    assert final.summary.succeeded == 4
    assert final.summary.skipped_count == 2
    assert final.summary.validated_records == 4
    assert len(final.verdicts) == 4
    assert {
        verdict.parameter_name for verdict in final.verdicts
    } == set(LDO_PARAMETERS[:4])
    assert "TASK_BUDGET_TRUNCATED" in final.reason_codes
    assert "TASK_BUDGET_EXHAUSTED" in final.reason_codes


def test_zero_task_budget_skips_dispatch_but_still_finalizes():
    calls: list[str] = []

    def run(task: ParameterTask) -> ParameterVerdict:
        calls.append(task.parameter_name)
        return _verdict(task, "succeeded", validated=1)

    state = run_document_state(
        None,
        _validator(),
        DocumentRequest(
            document_id="doc_test",
            task_budget=0,
            max_parallel_workers=3,
        ),
        parameter_runner=run,
    )
    final = state["final_verdict"]

    assert calls == []
    assert final.plan is not None
    assert final.plan.tasks == []
    assert final.plan.skipped_parameters == list(LDO_PARAMETERS)
    assert final.plan.budget_exhausted is True
    assert final.verdicts == []
    assert final.status == "budget_exhausted"
    assert final.outcome == "budget_exhausted"
    assert final.summary.planned_count == 0
    assert final.summary.completed_count == 0
    assert final.summary.succeeded == 0
    assert final.summary.skipped_count == 6
    assert final.gate_result is not None
    assert final.gate_result.counts.total == 0
    assert state["trace"] == [
        "initialize",
        "ingest",
        "plan",
        "dispatch",
        "collect",
        "gate",
        "commit",
        "export",
        "finalize",
    ]


def test_document_id_mismatch_fails_before_dispatch():
    calls: list[str] = []

    def run(task: ParameterTask) -> ParameterVerdict:
        calls.append(task.parameter_name)
        return _verdict(task, "succeeded", validated=1)

    state = run_document_state(
        None,
        _validator("doc_actual"),
        DocumentRequest(
            document_id="doc_requested",
            parameter_names=["dropout_voltage"],
        ),
        parameter_runner=run,
    )
    final = state["final_verdict"]

    assert calls == []
    assert final.status == "failed"
    assert final.outcome == "system_failed"
    assert final.plan is None
    assert final.verdicts == []
    assert "DOCUMENT_ID_MISMATCH" in final.errors
    assert state["trace"] == [
        "initialize",
        "ingest",
        "finalize",
    ]


@pytest.mark.requires_data
def test_document_graph_reuses_real_parameter_graph(tps7a02_tools):
    index = tps7a02_tools.document_index
    validator = V2Validator(
        index,
        tps7a02_tools.evidence_store,
    )
    candidate = ParameterCandidate(
        parameter_name="dropout_voltage",
        raw_name="VDO (MAX)",
        raw_value="1050",
        value_type="max",
        unit="mV",
        test_conditions=(
            "TJ = -40°C to +85°C | 0.8 V ≤ VOUT < 1.0 V"
        ),
        evidence_refs=[
            tps7a02_tools.evidence_store.get("ev-t9-r18"),
            tps7a02_tools.evidence_store.get("ev-fn-fn-p7-4"),
        ],
    )

    class StubAgent:
        def run(self, parameter_name: str) -> AgentResult:
            return AgentResult(
                status="CANDIDATE_READY",
                parameter_name=parameter_name,
                candidates=[candidate],
            )

    final = run_document_task(
        StubAgent(),
        validator,
        DocumentRequest(
            document_id=index.document_id,
            parameter_names=["dropout_voltage"],
        ),
        tools=tps7a02_tools,
    )

    assert final.status == "succeeded"
    assert final.outcome == "records_found"
    assert final.plan is not None
    assert len(final.plan.tasks) == 1
    assert len(final.verdicts) == 1
    verdict = final.verdicts[0]
    assert verdict.task_id == (
        f"{index.document_id}:dropout_voltage"
    )
    assert verdict.task_status == "succeeded"
    assert verdict.summary.validated == 1
    assert verdict.candidates[0].validation.status == "validated"
    assert final.worker_trace == [
        f"{index.document_id}:dropout_voltage:succeeded"
    ]
