"""Offline tests for the parameter-level LangGraph workflow."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agents.datasheet_extraction_agent import (
    AgentConfig,
    DatasheetExtractionAgent,
)
from app.agents.parameter_graph import (
    run_parameter_state,
)
from app.parsing.evidence_store import EvidenceStore
from app.schemas.candidate import AgentResult, ParameterCandidate
from app.schemas.document import (
    DocumentIndex,
    EvidenceRef,
    FootnoteEntry,
    TableEntry,
)
from app.schemas.parameter_workflow import ParameterTask
from app.tools.datasheet import DatasheetTools
from app.validation.v2_validator import V2Validator


pytestmark = pytest.mark.requires_data

PROJECT_ROOT = Path(__file__).resolve().parents[3]
FIXTURE_ROOT = Path(os.environ.get("V2_FIXTURE_ROOT", PROJECT_ROOT))
SAVED_REPORT = FIXTURE_ROOT / "data/fixtures/tps7a02-e2e-compact.json"


class StubAgent:
    def __init__(self, result: AgentResult):
        self.result = result
        self.calls = 0

    def run(self, parameter_name: str) -> AgentResult:
        self.calls += 1
        return self.result


class ReplayCompletions:
    def __init__(self, responses):
        self.responses = list(responses)

    def create(self, **kwargs):
        return self.responses.pop(0)


class ReplayClient:
    def __init__(self, responses):
        self.chat = SimpleNamespace(
            completions=ReplayCompletions(responses)
        )


def _tool_call(call_id, name, arguments):
    return SimpleNamespace(
        id=call_id,
        type="function",
        function=SimpleNamespace(
            name=name,
            arguments=json.dumps(arguments, ensure_ascii=False),
        ),
    )


def _response(content=None, tool_calls=None, finish_reason="stop"):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content=content,
                    tool_calls=tool_calls or [],
                ),
                finish_reason=finish_reason,
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=100,
            completion_tokens=20,
        ),
    )


def _validator(tools):
    return V2Validator(
        tools.document_index,
        tools.evidence_store,
    )


def _candidate(
    tools,
    *,
    evidence_id="ev-t9-r18",
    raw_value="1050",
    value_type="max",
    unit="mV",
    conditions=(
        "TJ = -40°C to +85°C | 0.8 V ≤ VOUT < 1.0 V"
    ),
    with_footnote=True,
):
    evidence = tools.evidence_store.get(evidence_id)
    refs = [evidence]
    if with_footnote:
        refs.append(
            tools.evidence_store.get("ev-fn-fn-p7-4")
        )
    return ParameterCandidate(
        parameter_name="dropout_voltage",
        raw_name="VDO (MAX)",
        raw_value=raw_value,
        value_type=value_type,
        unit=unit,
        test_conditions=conditions,
        evidence_refs=refs,
    )


def _synthetic_tools(
    *,
    parameter_name="VDO | Dropout voltage (99)",
    footnotes=None,
    second_table=False,
):
    columns = [
        "PARAMETER",
        "TEST CONDITIONS",
        "MIN",
        "TYP",
        "MAX",
        "UNIT",
    ]
    table1 = TableEntry(
        table_id=1,
        page_numbers=[1],
        section_id="sec-p1-1",
        columns=columns,
        rows=[[parameter_name, "TJ = 25°C", "", "", "10", "mV"]],
        row_count=1,
        column_count=len(columns),
        source_hash="table1-hash",
    )
    tables = [table1]
    if second_table:
        tables.append(TableEntry(
            table_id=2,
            page_numbers=[1],
            section_id="sec-p1-1",
            columns=columns,
            rows=[],
            row_count=0,
            column_count=len(columns),
            source_hash="table2-hash",
        ))

    index = DocumentIndex(
        document_id="doc_synthetic",
        filename="synthetic.pdf",
        pdf_sha256="pdf-hash",
        part_number="TPS7A02",
        variants=[],
        page_count=1,
        sections=[],
        tables=tables,
        footnotes=list(footnotes or []),
        source_hash="index-hash",
    )
    return DatasheetTools(index, EvidenceStore(index))


def _synthetic_candidate(tools):
    return ParameterCandidate(
        parameter_name="dropout_voltage",
        raw_name="VDO (MAX)",
        raw_value="10",
        value_type="max",
        unit="mV",
        test_conditions="TJ = 25°C",
        evidence_refs=[tools.evidence_store.get("ev-t1-r0")],
    )


def _agent_result(
    candidates,
    *,
    errors=None,
    status="CANDIDATE_READY",
    tool_trace=None,
    schema_repair_attempts=0,
):
    return AgentResult(
        status=status,
        parameter_name="dropout_voltage",
        candidates=candidates,
        errors=list(errors or []),
        schema_repair_attempts=schema_repair_attempts,
        tool_trace=list(tool_trace or []),
    )


def _replay_agent_from_saved_report(tools):
    report = json.loads(SAVED_REPORT.read_text(encoding="utf-8"))
    row_indices = next(
        (
            entry["arguments"]["row_indices"]
            for entry in report["tool_trace"]
            if entry.get("tool_name") == "read_table"
        ),
        [13, *range(18, 31), 32],
    )
    client = ReplayClient([
        _response(
            tool_calls=[
                _tool_call(
                    "graph_search",
                    "search_tables",
                    {"query": "dropout voltage"},
                )
            ],
            finish_reason="tool_calls",
        ),
        _response(
            tool_calls=[
                _tool_call(
                    "graph_table",
                    "read_table",
                    {"table_id": 9, "row_indices": row_indices},
                )
            ],
            finish_reason="tool_calls",
        ),
        _response(
            content=report["final_response"],
            finish_reason="stop",
        ),
    ])
    return DatasheetExtractionAgent(
        client,
        tools,
        model="offline-graph-replay",
        config=AgentConfig(
            max_model_requests=4,
            max_tool_calls=6,
        ),
    )


def test_graph_validated_path_with_saved_real_e2e(tps7a02_tools):
    if not SAVED_REPORT.is_file():
        pytest.skip("saved TPS7A02 E2E report is not available")

    task = ParameterTask(
        task_id="tps7a02-dropout",
        parameter_name="dropout_voltage",
        document_id=tps7a02_tools.document_index.document_id,
    )
    agent = _replay_agent_from_saved_report(tps7a02_tools)

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        task,
    )
    verdict = state["verdict"]

    assert state["route"] == "succeeded"
    assert state["task_status"] == "succeeded"
    assert state["outcome"] == "records_found"
    assert state["review_required"] is False
    assert state["trace"] == [
        "load_context",
        "retrieve_extract",
        "evaluate",
        "verdict_succeeded",
    ]
    assert verdict.task_status == "succeeded"
    assert verdict.outcome == "records_found"
    assert verdict.review_required is False
    assert "ALL_VALIDATED" in verdict.reason_codes
    assert len(verdict.candidates) == 14
    assert len(verdict.validations) == 14
    assert verdict.summary.total == 14
    assert verdict.summary.validated == 14
    assert verdict.summary.pending_review == 0
    assert verdict.summary.invalid == 0
    assert verdict.repair_rounds == 0
    assert verdict.repair_history == []
    assert verdict.errors == []
    assert all(
        candidate.status == "candidate"
        and candidate.validation is not None
        and candidate.validation.status == "validated"
        and candidate.value_type == "max"
        for candidate in verdict.candidates
    )
    assert [
        result.evidence_ids[0] for result in verdict.validations[-2:]
    ] == ["ev-t9-r30-f0", "ev-t9-r30-f1"]


def test_schema_repair_attempts_are_recorded_in_verdict(
    tps7a02_tools,
):
    candidate = _candidate(tps7a02_tools)
    agent = StubAgent(_agent_result(
        [candidate],
        schema_repair_attempts=1,
    ))

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="schema-repair-telemetry",
            parameter_name="dropout_voltage",
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "succeeded"
    assert verdict.schema_repair_attempts == 1


def test_condition_missing_is_repaired(tps7a02_tools):
    candidate = _candidate(
        tps7a02_tools,
        conditions=None,
    )
    agent = StubAgent(_agent_result([candidate]))

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="missing-condition",
            parameter_name="dropout_voltage",
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "succeeded"
    assert state["task_status"] == "succeeded"
    assert state["outcome"] == "records_found"
    assert state["review_required"] is False
    assert state["trace"] == [
        "load_context",
        "retrieve_extract",
        "evaluate",
        "repair",
        "evaluate",
        "verdict_succeeded",
    ]
    assert verdict.task_status == "succeeded"
    assert verdict.outcome == "records_found"
    assert verdict.review_required is False
    assert verdict.summary.validated == 1
    assert verdict.repair_rounds == 1
    assert verdict.repair_actions_used == 1
    assert len(verdict.repair_history) == 1
    assert verdict.repair_history[0].action == "conditions"
    assert verdict.repair_history[0].status == "applied"

    current = verdict.candidates[0]
    original = verdict.original_candidates[0]
    assert current.test_conditions is not None
    assert "TJ = -40°C to +85°C" in current.test_conditions
    assert "0.8 V ≤ VOUT < 1.0 V" in current.test_conditions
    assert "IOUT = 200 mA" in current.test_conditions
    assert "VOUT = VOUT(nom) x 95%" not in current.test_conditions
    assert current.candidate_version == 1
    assert original.test_conditions is None
    assert original.candidate_version == 0
    assert verdict.original_validations[0].status == "pending_review"
    assert current.validation is not None
    assert current.validation.status == "validated"


def test_wrong_unit_is_repaired(tps7a02_tools):
    candidate = _candidate(tps7a02_tools, unit="V")
    agent = StubAgent(_agent_result([candidate]))

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="wrong-unit",
            parameter_name="dropout_voltage",
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "succeeded"
    assert state["task_status"] == "succeeded"
    assert state["trace"] == [
        "load_context",
        "retrieve_extract",
        "evaluate",
        "repair",
        "evaluate",
        "verdict_succeeded",
    ]
    assert verdict.summary.validated == 1
    assert verdict.repair_rounds == 1
    assert verdict.repair_history[0].action == "unit"
    assert verdict.repair_history[0].status == "applied"
    assert verdict.original_candidates[0].unit == "V"
    assert verdict.candidates[0].unit == "mV"
    assert verdict.candidates[0].candidate_version == 1
    assert verdict.candidates[0].validation is not None
    assert verdict.candidates[0].validation.status == "validated"


def test_historical_candidate_recovers_value_type(tps7a02_tools):
    candidate = _candidate(
        tps7a02_tools,
        value_type=None,
    )
    agent = StubAgent(_agent_result([candidate]))

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="value-type-recovery",
            parameter_name="dropout_voltage",
        ),
    )
    verdict = state["verdict"]

    assert verdict.task_status == "succeeded"
    assert verdict.outcome == "records_found"
    assert state["trace"] == [
        "load_context",
        "retrieve_extract",
        "evaluate",
        "verdict_succeeded",
    ]
    assert verdict.candidates[0].value_type == "max"
    assert verdict.candidates[0].validation is not None
    assert verdict.candidates[0].validation.value_type == "max"
    assert verdict.candidates[0].status == "candidate"


def test_agent_failure_routes_to_failed(tps7a02_tools):
    agent = StubAgent(
        _agent_result(
            [],
            errors=["OUTPUT_TRUNCATED"],
            status="OUTPUT_TRUNCATED",
        )
    )

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="agent-failure",
            parameter_name="dropout_voltage",
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "failed"
    assert state["task_status"] == "failed"
    assert state["outcome"] == "system_failed"
    assert state["review_required"] is False
    assert state["trace"] == [
        "load_context",
        "retrieve_extract",
        "verdict_failed",
    ]
    assert verdict.task_status == "failed"
    assert verdict.outcome == "system_failed"
    assert verdict.review_required is False
    assert verdict.candidates == []
    assert verdict.validations == []
    assert verdict.repair_rounds == 0
    assert verdict.repair_history == []
    assert "OUTPUT_TRUNCATED" in verdict.errors
    assert "OUTPUT_TRUNCATED" in verdict.reason_codes


def test_document_mismatch_skips_agent(tps7a02_tools):
    agent = StubAgent(_agent_result([]))

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="document-mismatch",
            parameter_name="dropout_voltage",
            document_id="other-document",
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "failed"
    assert state["task_status"] == "failed"
    assert state["outcome"] == "system_failed"
    assert state["review_required"] is False
    assert state["trace"] == [
        "load_context",
        "retrieve_extract",
        "verdict_failed",
    ]
    assert verdict.task_status == "failed"
    assert verdict.outcome == "system_failed"
    assert verdict.repair_rounds == 0
    assert "DOCUMENT_ID_MISMATCH" in verdict.errors
    assert "DOCUMENT_ID_MISMATCH" in verdict.reason_codes
    assert agent.calls == 0


def test_mixed_pending_and_invalid_preserves_all_records(
    tps7a02_tools,
):
    missing_condition = _candidate(
        tps7a02_tools,
        conditions=None,
    )
    wrong_unit = _candidate(
        tps7a02_tools,
        evidence_id="ev-t9-r25",
        raw_value="1100",
        unit="V",
        conditions=(
            "TJ = -40°C to +125°C | 0.8 V ≤ VOUT < 1.0 V"
        ),
    )
    agent = StubAgent(
        _agent_result([missing_condition, wrong_unit])
    )

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="mixed-pending-invalid",
            parameter_name="dropout_voltage",
            repair_budget=0,
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "review"
    assert state["task_status"] == "awaiting_review"
    assert state["outcome"] == "records_found"
    assert state["review_required"] is True
    assert state["trace"] == [
        "load_context",
        "retrieve_extract",
        "evaluate",
        "verdict_review",
    ]
    assert verdict.task_status == "awaiting_review"
    assert verdict.outcome == "records_found"
    assert verdict.repair_rounds == 0
    assert "REPAIR_BUDGET_EXHAUSTED" in verdict.reason_codes
    assert verdict.summary.total == 2
    assert verdict.summary.pending_review == 1
    assert verdict.summary.invalid == 1
    assert [
        result.status for result in verdict.validations
    ] == ["pending_review", "invalid"]
    assert all(
        candidate.status == "pending_review"
        for candidate in verdict.candidates
    )
    assert len(verdict.candidates) == 2
    assert len(verdict.validations) == 2


def test_partial_success_with_validated_and_invalid_records(
    tps7a02_tools,
):
    validated = _candidate(tps7a02_tools)
    invalid = _candidate(
        tps7a02_tools,
        evidence_id="ev-t9-r31",
        raw_value="1050",
        conditions=(
            "TJ = -40°C to +85°C | 0.8 V ≤ VOUT < 1.0 V"
        ),
    )
    agent = StubAgent(_agent_result([validated, invalid]))

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="partial-success",
            parameter_name="dropout_voltage",
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "partial"
    assert state["task_status"] == "partially_succeeded"
    assert state["outcome"] == "records_found"
    assert state["review_required"] is True
    assert state["trace"] == [
        "load_context",
        "retrieve_extract",
        "evaluate",
        "verdict_partial",
    ]
    assert verdict.task_status == "partially_succeeded"
    assert verdict.outcome == "records_found"
    assert "MIXED_RESULTS" in verdict.reason_codes
    assert verdict.repair_rounds == 0
    assert verdict.repair_history == []
    assert verdict.summary.validated == 1
    assert verdict.summary.invalid == 1
    assert [
        result.status for result in verdict.validations
    ] == ["validated", "invalid"]
    assert [
        candidate.status for candidate in verdict.candidates
    ] == ["candidate", "pending_review"]
    assert (
        verdict.candidates[1].evidence_refs[0].evidence_id
        == "ev-t9-r31"
    )


def test_budget_exhausted_without_candidates(tps7a02_tools):
    agent = StubAgent(
        _agent_result(
            [],
            errors=["BUDGET_EXHAUSTED"],
            status="BUDGET_EXHAUSTED",
        )
    )

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="budget-exhausted",
            parameter_name="dropout_voltage",
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "budget_exhausted"
    assert state["task_status"] == "budget_exhausted"
    assert state["outcome"] == "system_failed"
    assert state["review_required"] is False
    assert state["trace"] == [
        "load_context",
        "retrieve_extract",
        "verdict_budget_exhausted",
    ]
    assert verdict.task_status == "budget_exhausted"
    assert verdict.outcome == "system_failed"
    assert verdict.review_required is False
    assert verdict.candidates == []
    assert verdict.repair_rounds == 0
    assert "BUDGET_EXHAUSTED" in verdict.reason_codes


def test_budget_exhausted_preserves_validated_candidates(tps7a02_tools):
    candidate = _candidate(tps7a02_tools)
    agent = StubAgent(
        _agent_result(
            [candidate],
            errors=["BUDGET_EXHAUSTED"],
            status="BUDGET_EXHAUSTED",
        )
    )

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="budget-with-record",
            parameter_name="dropout_voltage",
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "budget_exhausted"
    assert state["task_status"] == "budget_exhausted"
    assert state["outcome"] == "records_found"
    assert state["review_required"] is False
    assert verdict.task_status == "budget_exhausted"
    assert verdict.outcome == "records_found"
    assert verdict.repair_rounds == 0
    assert len(verdict.candidates) == 1
    assert len(verdict.validations) == 1
    assert verdict.validations[0].status == "validated"


def test_no_candidate_defaults_to_not_found(tps7a02_tools):
    agent = StubAgent(
        _agent_result(
            [],
            errors=["NO_CANDIDATE"],
            status="NO_CANDIDATE",
            tool_trace=[
                {
                    "tool_name": "search_tables",
                    "arguments": {"query": "dropout voltage"},
                    "status": "ok",
                    "duration_ms": 0.1,
                }
            ],
        )
    )

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="not-found",
            parameter_name="dropout_voltage",
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "no_records"
    assert state["task_status"] == "succeeded"
    assert state["outcome"] == "not_found"
    assert state["review_required"] is False
    assert state["trace"] == [
        "load_context",
        "retrieve_extract",
        "verdict_no_records",
    ]
    assert verdict.task_status == "succeeded"
    assert verdict.outcome == "not_found"
    assert verdict.review_required is False
    assert verdict.candidates == []
    assert verdict.validations == []
    assert "NOT_FOUND" in verdict.reason_codes


def test_not_disclosed_hint_is_distinct_from_not_found(tps7a02_tools):
    agent = StubAgent(
        _agent_result(
            [],
            errors=["NO_CANDIDATE"],
            status="NO_CANDIDATE",
        )
    )

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="not-disclosed",
            parameter_name="dropout_voltage",
            outcome_hint="not_disclosed",
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "no_records"
    assert state["task_status"] == "succeeded"
    assert state["outcome"] == "not_disclosed"
    assert state["review_required"] is False
    assert verdict.task_status == "succeeded"
    assert verdict.outcome == "not_disclosed"
    assert "NOT_DISCLOSED" in verdict.reason_codes
    assert "NOT_FOUND" not in verdict.reason_codes


def test_abnormal_empty_candidate_ready_is_failed(tps7a02_tools):
    agent = StubAgent(
        _agent_result([], status="CANDIDATE_READY")
    )

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="abnormal-empty",
            parameter_name="dropout_voltage",
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "failed"
    assert state["task_status"] == "failed"
    assert state["outcome"] == "system_failed"
    assert state["review_required"] is False
    assert verdict.task_status == "failed"
    assert verdict.outcome == "system_failed"
    assert "ABNORMAL_EMPTY_RESULT" in verdict.reason_codes
    assert verdict.candidates == []


@pytest.mark.parametrize(
    "status",
    [
        "OUTPUT_TRUNCATED",
        "API_ERROR",
        "TOOL_CALL_FINISH_REASON_INVALID",
        "EVIDENCE_NOT_FOUND",
    ],
)
def test_system_failure_statuses_are_failed(tps7a02_tools, status):
    agent = StubAgent(
        _agent_result([], errors=[status], status=status)
    )

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id=f"failure-{status}",
            parameter_name="dropout_voltage",
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "failed"
    assert state["task_status"] == "failed"
    assert state["outcome"] == "system_failed"
    assert state["review_required"] is False
    assert verdict.task_status == "failed"
    assert verdict.outcome == "system_failed"
    assert status in verdict.errors
    assert status in verdict.reason_codes


def test_no_candidate_without_search_is_failed(tps7a02_tools):
    agent = StubAgent(
        _agent_result(
            [],
            errors=["NO_CANDIDATE"],
            status="NO_CANDIDATE",
        )
    )

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="no-candidate-no-search",
            parameter_name="dropout_voltage",
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "failed"
    assert state["task_status"] == "failed"
    assert state["outcome"] == "system_failed"
    assert state["review_required"] is False
    assert verdict.task_status == "failed"
    assert verdict.outcome == "system_failed"
    assert "NO_CANDIDATE_WITHOUT_SEARCH" in verdict.reason_codes


def test_unexpected_agent_status_is_failed(tps7a02_tools):
    agent = StubAgent(
        _agent_result(
            [],
            errors=[],
            status="UNEXPECTED_AGENT_STATUS",
        )
    )

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="unexpected-status",
            parameter_name="dropout_voltage",
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "failed"
    assert state["task_status"] == "failed"
    assert state["outcome"] == "system_failed"
    assert state["review_required"] is False
    assert verdict.task_status == "failed"
    assert verdict.outcome == "system_failed"
    assert any(
        code.startswith("UNEXPECTED_AGENT_STATUS")
        for code in verdict.reason_codes
    )


def test_partial_success_with_validated_and_pending_records(
    tps7a02_tools,
):
    validated = _candidate(tps7a02_tools)
    pending = _candidate(
        tps7a02_tools,
        evidence_id="ev-t9-r25",
        raw_value="1100",
        conditions=(
            "TJ = -40°C to +125°C | 0.8 V ≤ VOUT < 1.0 V"
        ),
        with_footnote=False,
    )
    agent = StubAgent(_agent_result([validated, pending]))

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="partial-validated-pending",
            parameter_name="dropout_voltage",
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "partial"
    assert state["task_status"] == "partially_succeeded"
    assert state["outcome"] == "records_found"
    assert state["review_required"] is True
    assert verdict.task_status == "partially_succeeded"
    assert verdict.outcome == "records_found"
    assert verdict.repair_rounds == 0
    assert [
        result.status for result in verdict.validations
    ] == ["validated", "pending_review"]
    assert len(verdict.candidates) == 2
    assert len(verdict.validations) == 2


def test_system_failure_with_validated_record_is_partial(
    tps7a02_tools,
):
    candidate = _candidate(tps7a02_tools)
    agent = StubAgent(
        _agent_result(
            [candidate],
            errors=["OUTPUT_TRUNCATED"],
            status="OUTPUT_TRUNCATED",
        )
    )

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="partial-system-failure",
            parameter_name="dropout_voltage",
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "partial"
    assert state["task_status"] == "partially_succeeded"
    assert state["outcome"] == "records_found"
    assert state["review_required"] is True
    assert verdict.task_status == "partially_succeeded"
    assert verdict.outcome == "records_found"
    assert verdict.validations[0].status == "validated"
    assert verdict.repair_rounds == 0
    assert "OUTPUT_TRUNCATED" in verdict.errors
    assert "OUTPUT_TRUNCATED" in verdict.reason_codes


def test_inconsistent_no_candidate_with_records_is_not_succeeded(
    tps7a02_tools,
):
    candidate = _candidate(tps7a02_tools)
    agent = StubAgent(
        _agent_result(
            [candidate],
            errors=["NO_CANDIDATE"],
            status="NO_CANDIDATE",
        )
    )

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="inconsistent-status",
            parameter_name="dropout_voltage",
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "partial"
    assert state["task_status"] == "partially_succeeded"
    assert state["outcome"] == "records_found"
    assert state["review_required"] is True
    assert verdict.task_status == "partially_succeeded"
    assert verdict.outcome == "records_found"
    assert len(verdict.candidates) == 1
    assert len(verdict.validations) == 1
    assert "INCONSISTENT_AGENT_STATUS" in verdict.reason_codes


def test_wrong_evidence_is_not_force_repaired(tps7a02_tools):
    candidate = _candidate(
        tps7a02_tools,
        evidence_id="ev-t9-r31",
        raw_value="1050",
        conditions=(
            "TJ = -40°C to +85°C | 0.8 V ≤ VOUT < 1.0 V"
        ),
    )
    agent = StubAgent(_agent_result([candidate]))

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="wrong-evidence",
            parameter_name="dropout_voltage",
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "invalid"
    assert state["task_status"] == "failed"
    assert state["outcome"] == "records_found"
    assert state["review_required"] is False
    assert state["trace"] == [
        "load_context",
        "retrieve_extract",
        "evaluate",
        "verdict_invalid",
    ]
    assert verdict.task_status == "failed"
    assert verdict.outcome == "records_found"
    assert verdict.summary.validated == 0
    assert verdict.summary.invalid == 1
    assert verdict.repair_rounds == 0
    assert verdict.repair_history == []
    assert "INVALID_RECORDS" in verdict.reason_codes
    assert (
        verdict.candidates[0].evidence_refs[0].evidence_id
        == "ev-t9-r31"
    )
    assert verdict.candidates[0].candidate_version == 0
    assert verdict.candidates[0].validation is not None
    assert verdict.candidates[0].validation.status == "invalid"
    assert "PARAMETER_ROW_MISMATCH" in verdict.candidates[0].notes


def test_two_repair_rounds_exhausted(tps7a02_tools):
    candidate = _candidate(
        tps7a02_tools,
        conditions=None,
        unit=None,
        raw_value="9999",
    )
    agent = StubAgent(_agent_result([candidate]))

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="repair-two-rounds",
            parameter_name="dropout_voltage",
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "invalid"
    assert state["task_status"] == "failed"
    assert state["outcome"] == "records_found"
    assert state["trace"] == [
        "load_context",
        "retrieve_extract",
        "evaluate",
        "repair",
        "evaluate",
        "repair",
        "evaluate",
        "verdict_invalid",
    ]
    assert verdict.task_status == "failed"
    assert verdict.outcome == "records_found"
    assert verdict.repair_rounds == 2
    assert verdict.repair_actions_used == 2
    assert [
        record.action for record in verdict.repair_history
    ] == ["conditions", "unit"]
    assert [
        record.status for record in verdict.repair_history
    ] == ["applied", "applied"]
    assert "REPAIR_ROUNDS_EXHAUSTED" in verdict.reason_codes
    assert "INVALID_RECORDS" in verdict.reason_codes
    assert verdict.summary.validated == 0
    assert verdict.summary.invalid == 1

    current = verdict.candidates[0]
    original = verdict.original_candidates[0]
    assert current.candidate_version == 2
    assert current.test_conditions is not None
    assert "TJ = -40°C to +85°C" in current.test_conditions
    assert "0.8 V ≤ VOUT < 1.0 V" in current.test_conditions
    assert "IOUT = 200 mA" in current.test_conditions
    assert "VOUT = VOUT(nom) x 95%" not in current.test_conditions
    assert current.unit == "mV"
    assert current.raw_value == "9999"
    assert original.candidate_version == 0
    assert original.test_conditions is None
    assert original.unit is None
    assert original.raw_value == "9999"


def test_mixed_local_repair_preserves_validated(tps7a02_tools):
    validated = _candidate(tps7a02_tools)
    pending = _candidate(
        tps7a02_tools,
        evidence_id="ev-t9-r25",
        raw_value="1100",
        conditions=None,
    )
    agent = StubAgent(_agent_result([validated, pending]))

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="mixed-local-repair",
            parameter_name="dropout_voltage",
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "succeeded"
    assert state["task_status"] == "succeeded"
    assert state["outcome"] == "records_found"
    assert state["trace"] == [
        "load_context",
        "retrieve_extract",
        "evaluate",
        "repair",
        "evaluate",
        "verdict_succeeded",
    ]
    assert verdict.summary.validated == 2
    assert verdict.repair_rounds == 1
    assert verdict.repair_actions_used == 1
    assert len(verdict.repair_history) == 1
    assert verdict.repair_history[0].candidate_index == 2
    assert verdict.repair_history[0].action == "conditions"

    untouched = verdict.candidates[0]
    repaired = verdict.candidates[1]
    assert untouched.candidate_version == 0
    assert untouched.evidence_refs[0].evidence_id == "ev-t9-r18"
    assert repaired.candidate_version == 1
    assert repaired.evidence_refs[0].evidence_id == "ev-t9-r25"
    assert verdict.original_candidates[0].test_conditions == (
        "TJ = -40°C to +85°C | 0.8 V ≤ VOUT < 1.0 V"
    )
    assert verdict.original_candidates[1].test_conditions is None


def test_repair_budget_limit(tps7a02_tools):
    first = _candidate(tps7a02_tools, conditions=None)
    second = _candidate(
        tps7a02_tools,
        evidence_id="ev-t9-r25",
        raw_value="1100",
        conditions=None,
    )
    agent = StubAgent(_agent_result([first, second]))

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="repair-budget",
            parameter_name="dropout_voltage",
            repair_budget=1,
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "partial"
    assert state["task_status"] == "partially_succeeded"
    assert state["outcome"] == "records_found"
    assert state["review_required"] is True
    assert state["trace"] == [
        "load_context",
        "retrieve_extract",
        "evaluate",
        "repair",
        "evaluate",
        "verdict_partial",
    ]
    assert verdict.task_status == "partially_succeeded"
    assert verdict.repair_rounds == 1
    assert verdict.repair_actions_used == 1
    assert len(verdict.repair_history) == 1
    assert "REPAIR_BUDGET_EXHAUSTED" in verdict.reason_codes
    assert verdict.summary.validated == 1
    assert verdict.summary.pending_review == 1
    assert verdict.candidates[0].candidate_version == 1
    assert verdict.candidates[1].candidate_version == 0


def test_insufficient_search_evidence_is_failed(tps7a02_tools):
    agent = StubAgent(
        _agent_result(
            [],
            errors=["NO_CANDIDATE"],
            status="NO_CANDIDATE",
            tool_trace=[
                {
                    "tool_name": "search_tables",
                    "arguments": {"query": "unrelated words"},
                    "status": "ok",
                    "duration_ms": 0.1,
                }
            ],
        )
    )

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="insufficient-search",
            parameter_name="dropout_voltage",
        ),
    )
    verdict = state["verdict"]

    assert state["route"] == "failed"
    assert state["task_status"] == "failed"
    assert state["outcome"] == "system_failed"
    assert state["review_required"] is False
    assert verdict.task_status == "failed"
    assert verdict.outcome == "system_failed"
    assert "INSUFFICIENT_SEARCH_EVIDENCE" in verdict.reason_codes


def test_footnote_missing_is_repaired_via_tool(tps7a02_tools):
    candidate = _candidate(
        tps7a02_tools,
        with_footnote=False,
    )
    agent = StubAgent(_agent_result([candidate]))

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="footnote-repair",
            parameter_name="dropout_voltage",
        ),
        tools=tps7a02_tools,
    )
    verdict = state["verdict"]

    assert state["route"] == "succeeded"
    assert state["task_status"] == "succeeded"
    assert state["trace"] == [
        "load_context",
        "retrieve_extract",
        "evaluate",
        "repair",
        "evaluate",
        "verdict_succeeded",
    ]
    assert verdict.task_status == "succeeded"
    assert verdict.summary.validated == 1
    assert verdict.repair_rounds == 1
    assert verdict.repair_actions_used == 1
    assert len(verdict.repair_history) == 1

    record = verdict.repair_history[0]
    assert record.action == "footnote"
    assert record.status == "applied"
    assert "ev-fn-fn-p7-4" in record.evidence_ids
    assert len(record.tool_trace) == 1
    assert record.tool_trace[0].tool_name == "read_footnotes"
    assert record.tool_trace[0].arguments == {"table_id": 9}
    assert record.tool_trace[0].status == "ok"
    assert "ev-fn-fn-p7-4" in record.tool_trace[0].evidence_ids

    assert len(verdict.repair_tool_trace) == 1
    assert verdict.repair_tool_trace[0].tool_name == "read_footnotes"
    assert verdict.agent_tool_trace == []

    current = verdict.candidates[0]
    original = verdict.original_candidates[0]
    assert current.candidate_version == 1
    assert original.candidate_version == 0
    assert "ev-fn-fn-p7-4" in [
        ref.evidence_id for ref in current.evidence_refs
    ]
    assert "ev-fn-fn-p7-4" not in [
        ref.evidence_id for ref in original.evidence_refs
    ]
    assert current.validation is not None
    assert current.validation.status == "validated"


def test_footnote_repair_preserves_supported_extra_condition(
    tps7a02_tools,
):
    conditions = (
        "TJ = -40°C to +85°C | 0.8 V ≤ VOUT < 1.0 V; "
        "IOUT = 200 mA"
    )
    candidate = _candidate(
        tps7a02_tools,
        conditions=conditions,
        with_footnote=False,
    )
    agent = StubAgent(_agent_result([candidate]))

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="footnote-preserve-condition",
            parameter_name="dropout_voltage",
        ),
        tools=tps7a02_tools,
    )
    verdict = state["verdict"]

    assert state["route"] == "succeeded"
    assert verdict.summary.validated == 1
    assert verdict.repair_rounds == 1
    assert verdict.repair_history[0].action == "footnote"
    repaired = verdict.candidates[0]
    assert repaired.test_conditions == conditions
    assert "ev-fn-fn-p7-4" in [
        ref.evidence_id for ref in repaired.evidence_refs
    ]


def test_footnote_repair_no_match_exits_safely():
    tools = _synthetic_tools(
        parameter_name="VDO | Dropout voltage (99)",
    )
    validator = V2Validator(tools.document_index, tools.evidence_store)
    candidate = _synthetic_candidate(tools)
    agent = StubAgent(_agent_result([candidate]))

    state = run_parameter_state(
        agent,
        validator,
        ParameterTask(
            task_id="footnote-no-match",
            parameter_name="dropout_voltage",
        ),
        tools=tools,
    )
    verdict = state["verdict"]

    assert state["route"] == "review"
    assert verdict.task_status == "awaiting_review"
    assert verdict.repair_rounds == 1
    assert len(verdict.repair_history) == 1
    record = verdict.repair_history[0]
    assert record.action == "footnote"
    assert record.status == "no_match"
    assert len(record.tool_trace) == 1
    assert record.tool_trace[0].tool_name == "read_footnotes"
    assert record.tool_trace[0].arguments == {"table_id": 1}
    assert record.tool_trace[0].status == "ok"
    assert "REPAIR_NO_PROGRESS" in verdict.reason_codes
    assert verdict.summary.pending_review == 1
    assert verdict.candidates[0].candidate_version == 0
    assert len(verdict.candidates[0].evidence_refs) == 1


def test_footnote_repair_rejects_wrong_table_binding():
    footnote = FootnoteEntry(
        footnote_id="fn-p1-4",
        marker="(4)",
        page=1,
        text="(4) Dropout note bound to another table.",
        source_hash="fn-hash",
        table_ids=[2],
    )
    tools = _synthetic_tools(
        parameter_name="VDO | Dropout voltage (4)",
        footnotes=[footnote],
        second_table=True,
    )
    validator = V2Validator(tools.document_index, tools.evidence_store)
    candidate = _synthetic_candidate(tools)
    agent = StubAgent(_agent_result([candidate]))

    state = run_parameter_state(
        agent,
        validator,
        ParameterTask(
            task_id="footnote-wrong-table",
            parameter_name="dropout_voltage",
        ),
        tools=tools,
    )
    verdict = state["verdict"]

    assert state["route"] == "review"
    assert verdict.task_status == "awaiting_review"
    assert verdict.repair_rounds == 1
    record = verdict.repair_history[0]
    assert record.action == "footnote"
    assert record.status == "no_match"
    assert record.tool_trace[0].arguments == {"table_id": 1}
    assert "ev-fn-fn-p1-4" not in record.evidence_ids
    assert verdict.candidates[0].candidate_version == 0
    assert "REPAIR_NO_PROGRESS" in verdict.reason_codes


def test_footnote_tool_queried_once_for_same_table(tps7a02_tools):
    first = _candidate(tps7a02_tools, with_footnote=False)
    second = _candidate(
        tps7a02_tools,
        evidence_id="ev-t9-r19",
        raw_value="790",
        value_type="max",
        unit="mV",
        conditions=(
            "TJ = -40°C to +85°C | 1.0 V ≤ VOUT < 1.2 V"
        ),
        with_footnote=False,
    )
    agent = StubAgent(_agent_result([first, second]))

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="footnote-cache",
            parameter_name="dropout_voltage",
        ),
        tools=tps7a02_tools,
    )
    verdict = state["verdict"]

    assert state["route"] == "succeeded"
    assert verdict.task_status == "succeeded"
    assert verdict.summary.validated == 2
    assert verdict.repair_rounds == 1
    assert verdict.repair_actions_used == 2
    assert len(verdict.repair_tool_trace) == 1
    assert verdict.repair_tool_trace[0].tool_name == "read_footnotes"
    assert verdict.repair_tool_trace[0].arguments == {"table_id": 9}

    records = verdict.repair_history
    assert len(records) == 2
    assert all(record.action == "footnote" for record in records)
    assert all(record.status == "applied" for record in records)
    assert "ev-fn-fn-p7-4" in records[0].evidence_ids
    assert "ev-fn-fn-p7-4" in records[1].evidence_ids

    assert all(
        candidate.candidate_version == 1
        for candidate in verdict.candidates
    )
    assert "ev-fn-fn-p7-4" in [
        ref.evidence_id
        for ref in verdict.candidates[0].evidence_refs
    ]
    assert "ev-fn-fn-p7-4" in [
        ref.evidence_id
        for ref in verdict.candidates[1].evidence_refs
    ]


def test_footnote_repair_tool_budget_exhausted(tps7a02_tools):
    candidate = _candidate(tps7a02_tools, with_footnote=False)
    agent = StubAgent(_agent_result([candidate]))

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="footnote-tool-budget",
            parameter_name="dropout_voltage",
            repair_tool_budget=0,
        ),
        tools=tps7a02_tools,
    )
    verdict = state["verdict"]

    assert state["route"] == "review"
    assert verdict.task_status == "awaiting_review"
    assert verdict.repair_rounds == 1
    record = verdict.repair_history[0]
    assert record.action == "footnote"
    assert record.status == "budget_exhausted"
    assert len(record.tool_trace) == 1
    assert record.tool_trace[0].tool_name == "read_footnotes"
    assert (
        record.tool_trace[0].error_code
        == "TOOL_BUDGET_EXHAUSTED"
    )
    assert len(verdict.repair_tool_trace) == 1
    assert "REPAIR_TOOL_BUDGET_EXHAUSTED" in verdict.reason_codes
    assert verdict.candidates[0].candidate_version == 0
    assert len(verdict.candidates[0].evidence_refs) == 1


def test_footnote_repair_preserves_validated_candidate(tps7a02_tools):
    validated = _candidate(tps7a02_tools)
    missing = _candidate(
        tps7a02_tools,
        evidence_id="ev-t9-r19",
        raw_value="790",
        value_type="max",
        unit="mV",
        conditions="TJ = -40°C to +85°C | 1.0 V ≤ VOUT < 1.2 V",
        with_footnote=False,
    )
    agent = StubAgent(_agent_result([validated, missing]))

    state = run_parameter_state(
        agent,
        _validator(tps7a02_tools),
        ParameterTask(
            task_id="footnote-preserve",
            parameter_name="dropout_voltage",
        ),
        tools=tps7a02_tools,
    )
    verdict = state["verdict"]

    assert state["route"] == "succeeded"
    assert verdict.summary.validated == 2
    assert verdict.repair_rounds == 1
    assert verdict.repair_actions_used == 1
    assert len(verdict.repair_history) == 1

    record = verdict.repair_history[0]
    assert record.candidate_index == 2
    assert record.action == "footnote"
    assert record.status == "applied"
    assert record.tool_trace[0].arguments == {"table_id": 9}

    original_validated = verdict.original_candidates[0]
    current_validated = verdict.candidates[0]
    assert current_validated.candidate_version == 0
    assert current_validated.evidence_refs == original_validated.evidence_refs
    assert current_validated.raw_value == original_validated.raw_value
    assert current_validated.test_conditions == (
        original_validated.test_conditions
    )

    repaired = verdict.candidates[1]
    assert repaired.candidate_version == 1
    assert "ev-fn-fn-p7-4" in [
        ref.evidence_id for ref in repaired.evidence_refs
    ]
    assert len(verdict.repair_tool_trace) == 1


def test_footnote_repair_rejects_wrong_document(monkeypatch):
    tools = _synthetic_tools(
        parameter_name="VDO | Dropout voltage (4)",
    )
    foreign = EvidenceRef(
        evidence_id="ev-fn-foreign",
        document_id="doc_other",
        kind="footnote",
        page=1,
        text="(4) Dropout note from another document.",
        source_hash="foreign-hash",
        table_ids=[1],
    )
    original_get = tools.evidence_store.get
    monkeypatch.setattr(
        tools.evidence_store,
        "footnotes_for_table",
        lambda table_id: [foreign] if table_id == 1 else [],
    )
    monkeypatch.setattr(
        tools.evidence_store,
        "get",
        lambda evidence_id: (
            foreign
            if evidence_id == foreign.evidence_id
            else original_get(evidence_id)
        ),
    )

    validator = V2Validator(tools.document_index, tools.evidence_store)
    candidate = _synthetic_candidate(tools)
    agent = StubAgent(_agent_result([candidate]))

    state = run_parameter_state(
        agent,
        validator,
        ParameterTask(
            task_id="footnote-wrong-document",
            parameter_name="dropout_voltage",
        ),
        tools=tools,
    )
    verdict = state["verdict"]

    assert state["route"] == "review"
    assert verdict.task_status == "awaiting_review"
    record = verdict.repair_history[0]
    assert record.action == "footnote"
    assert record.status == "no_match"
    assert record.tool_trace[0].arguments == {"table_id": 1}
    assert "ev-fn-foreign" not in record.evidence_ids
    assert verdict.candidates[0].candidate_version == 0
    assert "REPAIR_NO_PROGRESS" in verdict.reason_codes
