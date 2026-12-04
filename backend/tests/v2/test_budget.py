"""Global budget ledger, retry policy and graph integration tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agents.datasheet_extraction_agent import (
    AgentConfig,
    DatasheetExtractionAgent,
)
from app.agents.document_graph import run_document_state
from app.agents.parameter_graph import run_parameter_state
from app.budget.manager import BudgetManager, SQLiteBudgetStore
from app.budget.retry import RetryPolicy
from app.budget.tokens import estimate_chat_tokens
from app.parsing.evidence_store import EvidenceStore
from app.schemas.budget import BudgetLimits
from app.schemas.candidate import AgentResult, ParameterCandidate
from app.schemas.document import DocumentIndex, TableEntry
from app.schemas.document_workflow import DocumentRequest
from app.schemas.parameter_workflow import ParameterVerdict
from app.schemas.validation import ValidationSummary
from app.tools.datasheet import DatasheetTools
from app.tools.registry import ToolExecutor, ToolRegistry
from app.validation.v2_validator import V2Validator


PROJECT_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = PROJECT_ROOT / "backend"


def _index() -> DocumentIndex:
    columns = [
        "PARAMETER",
        "TEST CONDITIONS",
        "MIN",
        "TYP",
        "MAX",
        "UNIT",
    ]
    return DocumentIndex(
        document_id="doc_budget",
        filename="budget.pdf",
        pdf_sha256="pdf-hash",
        part_number="TPS7A02",
        page_count=1,
        tables=[
            TableEntry(
                table_id=1,
                page_numbers=[1],
                section_id="sec-p1-1",
                columns=columns,
                rows=[[
                    "VDO | Dropout voltage (4)",
                    "TJ = 25°C",
                    "",
                    "",
                    "10",
                    "mV",
                ]],
                row_count=1,
                column_count=len(columns),
                source_hash="table-hash",
            )
        ],
        source_hash="index-hash",
    )


def _tools():
    index = _index()
    return DatasheetTools(index, EvidenceStore(index))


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
            prompt_tokens=10,
            completion_tokens=5,
        ),
    )


def _tool_call(call_id, name, arguments):
    return SimpleNamespace(
        id=call_id,
        type="function",
        function=SimpleNamespace(
            name=name,
            arguments=json.dumps(arguments),
        ),
    )


class ScriptedClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self.create)
        )

    def create(self, **kwargs):
        self.calls += 1
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class RetryableError(Exception):
    status_code = 503


def _successful_agent_responses():
    return [
        _response(
            tool_calls=[
                _tool_call(
                    "call-table",
                    "read_table",
                    {"table_id": 1, "row_indices": [0]},
                )
            ],
            finish_reason="tool_calls",
        ),
        _response(
            content=json.dumps({
                "parameter_name": "dropout_voltage",
                "candidates": [{
                    "raw_name": "VDO",
                    "raw_value": "10",
                    "unit": "mV",
                    "test_conditions": "TJ = 25°C",
                    "evidence_ids": ["ev-t1-r0"],
                }],
            }),
            finish_reason="stop",
        ),
    ]


def test_retry_policy_classifies_recoverable_errors():
    policy = RetryPolicy(
        max_retries=2,
        base_delay_seconds=0.1,
        max_delay_seconds=1.0,
        jitter_ratio=0.0,
    )

    class StatusError(Exception):
        def __init__(self, status):
            super().__init__(str(status))
            self.status_code = status

    assert policy.is_retryable(StatusError(429)) is True
    assert policy.is_retryable(StatusError(503)) is True
    assert policy.is_retryable(TimeoutError()) is True
    assert policy.is_retryable(ConnectionError()) is True
    assert policy.is_retryable(StatusError(400)) is False
    assert policy.is_retryable(StatusError(401)) is False
    assert policy.is_retryable(ValueError("bad")) is False
    assert policy.reason_code(StatusError(429)) == "RETRYABLE_RATE_LIMIT"
    assert policy.reason_code(StatusError(503)) == (
        "RETRYABLE_SERVER_ERROR"
    )
    assert policy.delay_for(1) == pytest.approx(0.1)
    assert policy.delay_for(2) == pytest.approx(0.2)
    assert policy.delay_for(10) == pytest.approx(1.0)


def test_token_estimate_includes_messages_tools_and_output():
    messages = [
        {"role": "system", "content": "datasheet extraction prompt"},
        {"role": "user", "content": "extract dropout voltage"},
    ]
    tools = [{
        "type": "function",
        "function": {
            "name": "read_table",
            "description": "read a table",
            "parameters": {"type": "object"},
        },
    }]
    without_tools = estimate_chat_tokens(messages)
    with_tools = estimate_chat_tokens(
        messages,
        tools,
        max_output_tokens=512,
    )
    assert with_tools > without_tools + 512
    assert estimate_chat_tokens([], [], max_output_tokens=10) == 10


def test_actual_usage_above_reservation_records_overage():
    manager = BudgetManager(
        "run-overage",
        limits=BudgetLimits(tokens=20),
    )
    reservation = manager.reserve_model_request(
        scope="extraction",
        requested_tokens=10,
    )
    manager.settle_model_request(
        reservation.reservation_id,
        prompt_tokens=8,
        completion_tokens=7,
    )

    summary = manager.summary()
    assert summary.tokens == 15
    assert summary.reserved_tokens == 0
    assert summary.overage_tokens == 5
    assert "BUDGET_TOKEN_OVERAGE" in summary.reason_codes
    assert summary.exhausted is False

    second = manager.reserve_model_request(
        scope="extraction",
        requested_tokens=6,
    )
    assert second.allowed is False
    assert second.reason_code == "BUDGET_TOKENS_EXHAUSTED"


def test_actual_usage_over_limit_marks_budget_exhausted():
    manager = BudgetManager(
        "run-over-limit",
        limits=BudgetLimits(tokens=10),
    )
    reservation = manager.reserve_model_request(
        scope="extraction",
        requested_tokens=5,
    )
    manager.settle_model_request(
        reservation.reservation_id,
        prompt_tokens=8,
        completion_tokens=7,
    )

    summary = manager.summary()
    assert summary.tokens == 15
    assert summary.overage_tokens == 10
    assert summary.exhausted is True
    assert "BUDGET_TOKEN_LIMIT_EXCEEDED" in summary.reason_codes


def test_runtime_pause_excludes_hitl_wait():
    current = [datetime(2026, 1, 1, tzinfo=timezone.utc)]
    manager = BudgetManager(
        "run-pause",
        limits=BudgetLimits(runtime_seconds=10),
        clock=lambda: current[0],
    )
    manager.pause_runtime()
    current[0] = current[0] + timedelta(seconds=30)
    paused = manager.summary()
    assert paused.elapsed_seconds == pytest.approx(0.0)
    assert paused.paused_seconds == pytest.approx(30.0)

    manager.resume_runtime()
    current[0] = current[0] + timedelta(seconds=5)
    resumed = manager.summary()
    assert resumed.elapsed_seconds == pytest.approx(5.0)
    assert resumed.paused_seconds == pytest.approx(30.0)
    assert manager.reserve_tool_call(scope="extraction").allowed is True


def test_parallel_reservations_are_atomic():
    manager = BudgetManager(
        "run-parallel",
        limits=BudgetLimits(
            model_requests=3,
            tool_calls=2,
        ),
    )
    barrier = threading.Barrier(6)
    results: list[tuple[bool, bool]] = []

    def worker(index: int):
        barrier.wait()
        model = manager.reserve_model_request(
            scope=f"task-{index}",
            requested_tokens=0,
        )
        tool = manager.reserve_tool_call(scope=f"task-{index}")
        return model.allowed, tool.allowed

    with ThreadPoolExecutor(max_workers=6) as pool:
        for result in pool.map(worker, range(6)):
            results.append(result)

    assert sum(model for model, _ in results) == 3
    assert sum(tool for _, tool in results) == 2
    summary = manager.summary()
    assert summary.model_requests == 3
    assert summary.tool_calls == 2
    assert summary.exhausted is True
    assert "GLOBAL_BUDGET_EXHAUSTED" in summary.reason_codes


def test_token_budget_reserve_and_settle_actual_usage():
    manager = BudgetManager(
        "run-token",
        limits=BudgetLimits(tokens=100),
    )

    first = manager.reserve_model_request(
        scope="extraction",
        requested_tokens=60,
    )
    assert first.allowed is True
    assert manager.summary().reserved_tokens == 60

    manager.settle_model_request(
        first.reservation_id,
        prompt_tokens=10,
        completion_tokens=20,
    )
    summary = manager.summary()
    assert summary.tokens == 30
    assert summary.reserved_tokens == 0

    second = manager.reserve_model_request(
        scope="extraction",
        requested_tokens=60,
    )
    assert second.allowed is True

    manager.settle_model_request(
        second.reservation_id,
        prompt_tokens=10,
        completion_tokens=20,
    )
    third = manager.reserve_model_request(
        scope="extraction",
        requested_tokens=60,
    )
    assert third.allowed is False
    assert third.reason_code == "BUDGET_TOKENS_EXHAUSTED"
    assert manager.summary().exhausted is True


def test_missing_usage_is_held_conservatively():
    manager = BudgetManager(
        "run-usage",
        limits=BudgetLimits(tokens=100),
    )
    reservation = manager.reserve_model_request(
        scope="extraction",
        requested_tokens=50,
    )
    manager.settle_model_request(
        reservation.reservation_id,
        usage_available=False,
    )

    summary = manager.summary()
    assert summary.tokens == 0
    assert summary.reserved_tokens == 50
    assert summary.uncertain_model_requests == 1
    assert summary.uncertain_tokens == 50
    assert "BUDGET_UNCERTAIN_TOKEN_USAGE" in summary.reason_codes

    denied = manager.reserve_model_request(
        scope="extraction",
        requested_tokens=60,
    )
    assert denied.allowed is False


def test_runtime_budget_exhaustion():
    current = [datetime(2026, 1, 1, tzinfo=timezone.utc)]
    manager = BudgetManager(
        "run-runtime",
        limits=BudgetLimits(runtime_seconds=10),
        clock=lambda: current[0],
    )
    assert manager.reserve_tool_call(scope="extraction").allowed is True

    current[0] = current[0] + timedelta(seconds=11)
    denied = manager.reserve_tool_call(scope="extraction")
    assert denied.allowed is False
    assert denied.reason_code == "BUDGET_RUNTIME_EXHAUSTED"


def test_resume_does_not_reset_consumed_budget(tmp_path):
    store_path = tmp_path / "budget.sqlite"
    store = SQLiteBudgetStore(store_path)
    first = BudgetManager(
        "run-resume",
        limits=BudgetLimits(model_requests=2, tokens=100),
        store=store,
    )
    first.reserve_model_request(scope="extraction", requested_tokens=40)
    first.reserve_tool_call(scope="extraction")

    resumed = BudgetManager(
        "run-resume",
        limits=BudgetLimits(model_requests=9, tokens=999),
        store=SQLiteBudgetStore(store_path),
        resume=True,
    )
    summary = resumed.summary()
    assert summary.model_requests == 1
    assert summary.tool_calls == 1
    assert summary.reserved_tokens == 40
    assert summary.uncertain_model_requests == 1
    assert summary.uncertain_tokens == 40
    assert "BUDGET_UNCERTAIN_MODEL_USAGE" in summary.reason_codes
    assert summary.limits.model_requests == 2


def test_cross_process_budget_restore(tmp_path):
    store_path = tmp_path / "budget.sqlite"
    manager = BudgetManager(
        "run-cross-budget",
        limits=BudgetLimits(model_requests=3, tokens=100),
        store=SQLiteBudgetStore(store_path),
    )
    manager.reserve_model_request(scope="extraction", requested_tokens=30)
    manager.reserve_tool_call(scope="extraction")

    code = (
        "import json,sys\n"
        "from app.budget.manager import BudgetManager, SQLiteBudgetStore\n"
        "m=BudgetManager(sys.argv[2], store=SQLiteBudgetStore(sys.argv[1]), resume=True)\n"
        "print(m.summary().model_dump_json())\n"
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([
        str(BACKEND_ROOT),
        env.get("PYTHONPATH", ""),
    ])
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            code,
            str(store_path),
            "run-cross-budget",
        ],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    summary = json.loads(completed.stdout.strip().splitlines()[-1])
    assert summary["model_requests"] == 1
    assert summary["tool_calls"] == 1
    assert summary["reserved_tokens"] == 30
    assert summary["uncertain_model_requests"] == 1
    assert summary["uncertain_tokens"] == 30

    # A second restore must not count the same uncertain reservation twice.
    again = subprocess.run(
        [
            sys.executable,
            "-c",
            code,
            str(store_path),
            "run-cross-budget",
        ],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert again.returncode == 0, again.stderr
    summary = json.loads(again.stdout.strip().splitlines()[-1])
    assert summary["reserved_tokens"] == 30
    assert summary["uncertain_model_requests"] == 1
    assert summary["uncertain_tokens"] == 30


def test_agent_retry_consumes_retry_and_model_budget():
    tools = _tools()
    responses = [
        RetryableError("temporary"),
        RetryableError("temporary"),
        *_successful_agent_responses(),
    ]
    client = ScriptedClient(responses)
    sleeps: list[float] = []
    manager = BudgetManager(
        "run-retry-agent",
        limits=BudgetLimits(
            model_requests=10,
            tool_calls=5,
            tokens=100000,
            retries=2,
        ),
    )
    policy = RetryPolicy(
        max_retries=2,
        base_delay_seconds=0.01,
        max_delay_seconds=1.0,
        jitter_ratio=0.0,
        sleep=sleeps.append,
    )
    agent = DatasheetExtractionAgent(
        client,
        tools,
        model="offline-budget",
        config=AgentConfig(
            max_model_requests=4,
            max_tool_calls=3,
            max_tokens=20,
        ),
        budget=manager,
        retry_policy=policy,
    )

    result = agent.run("dropout_voltage")

    assert result.status == "CANDIDATE_READY"
    assert result.model_requests == 4
    assert [trace.error_code for trace in result.model_trace[:2]] == [
        "RETRYABLE_SERVER_ERROR",
        "RETRYABLE_SERVER_ERROR",
    ]
    assert sleeps == [0.01, 0.02]
    summary = manager.summary()
    assert summary.model_requests == 4
    assert summary.retries == 2
    assert summary.tool_calls == 1
    assert summary.tokens == 30
    assert summary.reserved_tokens > 0
    assert summary.uncertain_model_requests == 2
    assert summary.uncertain_tokens == summary.reserved_tokens


def test_non_retryable_exception_is_not_retried():
    tools = _tools()
    client = ScriptedClient([ValueError("bad request")])
    manager = BudgetManager(
        "run-no-retry",
        limits=BudgetLimits(
            model_requests=5,
            tokens=100000,
            retries=2,
        ),
    )
    sleeps: list[float] = []
    agent = DatasheetExtractionAgent(
        client,
        tools,
        model="offline-budget",
        config=AgentConfig(
            max_model_requests=1,
            max_tokens=20,
        ),
        budget=manager,
        retry_policy=RetryPolicy(
            max_retries=2,
            sleep=sleeps.append,
        ),
    )

    result = agent.run("dropout_voltage")

    assert result.status == "API_ERROR"
    assert client.calls == 1
    assert sleeps == []
    summary = manager.summary()
    assert summary.retries == 0
    assert summary.model_requests == 1
    assert summary.uncertain_model_requests == 1


def test_retry_is_limited_by_local_model_request_budget():
    tools = _tools()
    client = ScriptedClient([
        RetryableError("temporary"),
        RetryableError("temporary"),
        RetryableError("temporary"),
    ])
    manager = BudgetManager(
        "run-local-retry",
        limits=BudgetLimits(
            model_requests=10,
            tokens=100000,
            retries=5,
        ),
    )
    sleeps: list[float] = []
    agent = DatasheetExtractionAgent(
        client,
        tools,
        model="offline-budget",
        config=AgentConfig(
            max_model_requests=2,
            max_tokens=20,
        ),
        budget=manager,
        retry_policy=RetryPolicy(
            max_retries=5,
            base_delay_seconds=0.01,
            max_delay_seconds=0.1,
            jitter_ratio=0.0,
            sleep=sleeps.append,
        ),
    )

    result = agent.run("dropout_voltage")

    assert result.status == "BUDGET_EXHAUSTED"
    assert client.calls == 2
    assert result.model_requests == 2
    assert len(sleeps) == 1
    summary = manager.summary()
    assert summary.model_requests == 2
    assert summary.retries == 1
    assert "MODEL_REQUEST_BUDGET_EXHAUSTED" in result.errors


def test_insufficient_token_budget_stops_before_request():
    tools = _tools()
    client = ScriptedClient([])
    manager = BudgetManager(
        "run-token-agent",
        limits=BudgetLimits(
            model_requests=5,
            tokens=1,
            retries=2,
        ),
    )
    agent = DatasheetExtractionAgent(
        client,
        tools,
        model="offline-budget",
        config=AgentConfig(max_model_requests=1, max_tokens=20),
        budget=manager,
        retry_policy=RetryPolicy(
            max_retries=2,
            sleep=lambda delay: None,
        ),
    )

    result = agent.run("dropout_voltage")

    assert result.status == "BUDGET_EXHAUSTED"
    assert client.calls == 0
    assert "BUDGET_TOKENS_EXHAUSTED" in result.errors
    assert manager.summary().model_requests == 0


def test_sdk_implicit_retries_are_disabled():
    class SDKClient:
        max_retries = 5

        def with_options(self, **kwargs):
            clone = SDKClient()
            clone.max_retries = kwargs.get("max_retries", self.max_retries)
            return clone

    tools = _tools()
    agent = DatasheetExtractionAgent(
        SDKClient(),
        tools,
        model="offline-budget",
    )
    assert agent.client.max_retries == 0


def test_global_tool_budget_blocks_executor():
    tools = _tools()
    manager = BudgetManager(
        "run-tool-budget",
        limits=BudgetLimits(tool_calls=1),
    )
    executor = ToolExecutor(
        ToolRegistry(tools),
        max_calls=5,
        budget=manager,
        budget_scope="extraction",
    )

    first = executor.execute(
        "read_table",
        {"table_id": 1, "row_indices": [0]},
    )
    second = executor.execute(
        "read_table",
        {"table_id": 1, "row_indices": [0]},
    )

    assert first.ok is True
    assert second.ok is False
    assert second.error_code == "BUDGET_TOOL_CALLS_EXHAUSTED"
    assert manager.summary().tool_calls == 1


def test_repair_uses_global_tool_budget():
    tools = _tools()
    index = tools.document_index
    store = tools.evidence_store
    validator = V2Validator(index, store)
    candidate = ParameterCandidate(
        parameter_name="dropout_voltage",
        raw_name="VDO (4)",
        raw_value="10",
        value_type="max",
        unit="mV",
        test_conditions="TJ = 25°C",
        evidence_refs=[store.get("ev-t1-r0")],
    )

    class StubAgent:
        def run(self, parameter_name):
            return AgentResult(
                status="CANDIDATE_READY",
                parameter_name=parameter_name,
                candidates=[candidate],
            )

    manager = BudgetManager(
        "run-repair-budget",
        limits=BudgetLimits(tool_calls=0),
    )
    state = run_parameter_state(
        StubAgent(),
        validator,
        task=SimpleNamespace(
            task_id="doc_budget:dropout_voltage",
            parameter_name="dropout_voltage",
            document_id="doc_budget",
            mode="extract",
            repair_budget=20,
            repair_tool_budget=2,
            max_repair_rounds=2,
        ),
        tools=tools,
        budget=manager,
    )
    verdict = state["verdict"]

    assert "REPAIR_TOOL_BUDGET_EXHAUSTED" in verdict.reason_codes
    assert "GLOBAL_BUDGET_EXHAUSTED" in verdict.reason_codes
    assert manager.summary().tool_calls == 0


def test_document_graph_partial_success_with_global_budget():
    tools = _tools()
    index = tools.document_index
    validator = V2Validator(index, tools.evidence_store)
    run_id = "run-partial-budget"
    manager = BudgetManager(
        run_id,
        limits=BudgetLimits(model_requests=2),
    )

    def runner(task):
        decision = manager.reserve_model_request(
            scope=task.parameter_name,
            requested_tokens=0,
        )
        if not decision.allowed:
            return ParameterVerdict(
                task_id=task.task_id,
                parameter_name=task.parameter_name,
                task_status="budget_exhausted",
                outcome="system_failed",
                reason_codes=[
                    decision.reason_code,
                    "GLOBAL_BUDGET_EXHAUSTED",
                ],
                summary=ValidationSummary(),
            )
        manager.settle_model_request(
            decision.reservation_id,
            prompt_tokens=1,
            completion_tokens=0,
        )
        return ParameterVerdict(
            task_id=task.task_id,
            parameter_name=task.parameter_name,
            task_status="succeeded",
            outcome="records_found",
            summary=ValidationSummary(total=1, validated=1),
        )

    state = run_document_state(
        None,
        validator,
        DocumentRequest(
            run_id=run_id,
            document_id=index.document_id,
        ),
        parameter_runner=runner,
        budget=manager,
    )
    final = state["final_verdict"]

    assert final.status == "partially_succeeded"
    assert final.outcome == "mixed_results"
    assert final.summary.succeeded == 2
    assert final.summary.budget_exhausted == 4
    assert final.budget_summary is not None
    assert final.budget_summary.model_requests == 2
    assert final.budget_summary.exhausted is True
    assert "GLOBAL_BUDGET_EXHAUSTED" in final.reason_codes
    assert state["budget_summary"].exhausted is True
