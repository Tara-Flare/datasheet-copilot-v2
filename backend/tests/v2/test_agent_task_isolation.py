"""Task isolation, evidence boundary and prompt leakage tests."""

from __future__ import annotations

import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from app.agents.datasheet_extraction_agent import (
    AgentConfig,
    DatasheetExtractionAgent,
)
from app.budget.manager import BudgetManager
from app.schemas.budget import BudgetLimits
from app.schemas.candidate import CandidateDraft
from app.skills.ldo.prompts import DOMAIN_PROMPT
from app.skills.loader import get_ldo_skill
from app.skills.versioning import plan_skill_mismatch
from app.tools.datasheet import ToolCallLog
from app.tools.registry import ToolExecutor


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
            arguments=json.dumps(arguments, ensure_ascii=False),
        ),
    )


def _final(parameter_name, candidate):
    return _response(
        content=json.dumps({
            "parameter_name": parameter_name,
            "candidates": [candidate],
        }, ensure_ascii=False),
        finish_reason="stop",
    )


def _dropout_responses():
    return [
        _response(
            tool_calls=[
                _tool_call(
                    "dropout-table",
                    "read_table",
                    {"table_id": 9, "row_indices": [18]},
                )
            ],
            finish_reason="tool_calls",
        ),
        _final("dropout_voltage", {
            "raw_name": "VDO / Dropout voltage",
            "raw_value": "1050",
            "value_type": "max",
            "unit": "mV",
            "test_conditions": (
                "TJ = -40°C to +85°C; 0.8 V <= VOUT < 1.0 V"
            ),
            "evidence_ids": ["ev-t9-r18"],
        }),
    ]


def _input_responses(*, evidence_ids=None):
    return [
        _response(
            tool_calls=[
                _tool_call(
                    "input-table",
                    "read_table",
                    {"table_id": 7, "row_indices": [0]},
                )
            ],
            finish_reason="tool_calls",
        ),
        _final("input_voltage", {
            "raw_name": "VIN / Input voltage",
            "raw_value": "6.0",
            "value_type": "max",
            "unit": "V",
            "test_conditions": None,
            "evidence_ids": evidence_ids or ["ev-t7-r0"],
        }),
    ]


class ParameterScriptedClient:
    """Thread-safe fake client with per-parameter response queues."""

    def __init__(self, scripts):
        self.scripts = {
            name: list(responses)
            for name, responses in scripts.items()
        }
        self.lock = threading.Lock()
        self.calls = []
        self.requests = []
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self.create)
        )

    def create(self, **kwargs):
        parameter_name = _parameter_from_messages(kwargs["messages"])
        with self.lock:
            self.calls.append(parameter_name)
            self.requests.append(kwargs)
            responses = self.scripts[parameter_name]
            if not responses:
                raise AssertionError(
                    f"unexpected model request for {parameter_name}"
                )
            return responses.pop(0)


def _parameter_from_messages(messages):
    for message in reversed(messages):
        if message.get("role") != "user":
            continue
        match = re.search(
            r"Extract\s+([a-z_]+)\s+from this Datasheet",
            str(message.get("content") or ""),
        )
        if match:
            return match.group(1)
    raise AssertionError("parameter name not found in messages")


def _agent(
    tools,
    scripts,
    *,
    budget=None,
    budget_scope="extraction",
    **config_overrides,
):
    client = ParameterScriptedClient(scripts)
    agent = DatasheetExtractionAgent(
        client,
        tools,
        model="offline-task-isolation",
        config=AgentConfig(**config_overrides),
        budget=budget,
        budget_scope=budget_scope,
    )
    return agent, client


@pytest.mark.requires_data
def test_serial_multi_parameter_trace_and_evidence_isolated(tps7a02_tools):
    agent, _ = _agent(
        tps7a02_tools,
        {
            "dropout_voltage": _dropout_responses(),
            "input_voltage": _input_responses(),
        },
    )

    first = agent.run("dropout_voltage")
    second = agent.run("input_voltage")

    assert first.status == "CANDIDATE_READY"
    assert second.status == "CANDIDATE_READY"
    assert [
        (item.tool_name, item.arguments)
        for item in first.tool_trace
    ] == [("read_table", {"table_id": 9, "row_indices": [18]})]
    assert [
        (item.tool_name, item.arguments)
        for item in second.tool_trace
    ] == [("read_table", {"table_id": 7, "row_indices": [0]})]

    assert {
        ref.evidence_id
        for ref in first.candidates[0].evidence_refs
    } == {"ev-t9-r18"}
    assert {
        ref.evidence_id
        for ref in second.candidates[0].evidence_refs
    } == {"ev-t7-r0"}


@pytest.mark.requires_data
def test_parallel_multi_parameter_trace_and_evidence_isolated(
    tps7a02_tools,
):
    agent, _ = _agent(
        tps7a02_tools,
        {
            "dropout_voltage": _dropout_responses(),
            "input_voltage": _input_responses(),
        },
    )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {
            name: pool.submit(agent.run, name)
            for name in ("dropout_voltage", "input_voltage")
        }
        results = {
            name: future.result()
            for name, future in futures.items()
        }

    dropout = results["dropout_voltage"]
    input_voltage = results["input_voltage"]
    assert dropout.status == "CANDIDATE_READY"
    assert input_voltage.status == "CANDIDATE_READY"

    assert [
        (item.tool_name, item.arguments)
        for item in dropout.tool_trace
    ] == [("read_table", {"table_id": 9, "row_indices": [18]})]
    assert [
        (item.tool_name, item.arguments)
        for item in input_voltage.tool_trace
    ] == [("read_table", {"table_id": 7, "row_indices": [0]})]

    assert {
        ref.evidence_id
        for ref in dropout.candidates[0].evidence_refs
    } == {"ev-t9-r18"}
    assert {
        ref.evidence_id
        for ref in input_voltage.candidates[0].evidence_refs
    } == {"ev-t7-r0"}


@pytest.mark.requires_data
def test_tool_budget_is_isolated_per_task(tps7a02_tools):
    agent, _ = _agent(
        tps7a02_tools,
        {
            "dropout_voltage": _dropout_responses(),
            "input_voltage": _input_responses(),
        },
        max_model_requests=3,
        max_tool_calls=1,
    )

    first = agent.run("dropout_voltage")
    second = agent.run("input_voltage")

    assert first.status == "CANDIDATE_READY"
    assert second.status == "CANDIDATE_READY"
    assert len(first.tool_trace) == 1
    assert len(second.tool_trace) == 1
    assert "TOOL_BUDGET_EXHAUSTED" not in first.errors
    assert "TOOL_BUDGET_EXHAUSTED" not in second.errors


@pytest.mark.requires_data
def test_cannot_cite_evidence_fetched_by_another_task(tps7a02_tools):
    agent, _ = _agent(
        tps7a02_tools,
        {
            "dropout_voltage": _dropout_responses(),
            "input_voltage": _input_responses(
                evidence_ids=["ev-t7-r0", "ev-t9-r18"],
            ),
        },
    )

    first = agent.run("dropout_voltage")
    second = agent.run("input_voltage")

    assert first.status == "CANDIDATE_READY"
    assert second.status == "EVIDENCE_NOT_FOUND"
    assert "EVIDENCE_NOT_FOUND" in second.errors
    assert all(
        ref.evidence_id != "ev-t9-r18"
        for candidate in second.candidates
        for ref in candidate.evidence_refs
    )
    assert {
        ref.evidence_id
        for candidate in second.candidates
        for ref in candidate.evidence_refs
    } == {"ev-t7-r0"}


@pytest.mark.requires_data
def test_legacy_merged_row_resolves_only_when_row_was_fetched(
    tps7a02_tools,
):
    responses = [
        _response(
            tool_calls=[
                _tool_call(
                    "fragment-table",
                    "read_table",
                    {"table_id": 9, "row_indices": [30]},
                )
            ],
            finish_reason="tool_calls",
        ),
        _final("dropout_voltage", {
            "raw_name": "VDO / Dropout voltage",
            "raw_value": "360",
            "value_type": "max",
            "unit": "mV",
            "test_conditions": (
                "TJ = -40°C to +125°C; "
                "2.5 V <= VOUT < 3.3 V"
            ),
            "evidence_ids": ["ev-t9-r30"],
        }),
    ]
    agent, _ = _agent(
        tps7a02_tools,
        {"dropout_voltage": responses},
    )

    result = agent.run("dropout_voltage")

    assert result.status == "CANDIDATE_READY"
    assert result.candidates[0].evidence_refs[0].evidence_id == (
        "ev-t9-r30-f0"
    )
    assert result.candidates[0].evidence_refs[0].fragment_index == 0


@pytest.mark.requires_data
def test_merged_row_cannot_reach_unfetched_sibling_fragment(
    tps7a02_tools,
):
    agent, _ = _agent(tps7a02_tools, {})
    store = tps7a02_tools.evidence_store
    fetched_draft = CandidateDraft(
        raw_name="VDO",
        raw_value="360",
        value_type="max",
        unit="mV",
        test_conditions=(
            "TJ = -40°C to +125°C; 2.5 V <= VOUT < 3.3 V"
        ),
        evidence_ids=["ev-t9-r30"],
    )
    sibling_draft = CandidateDraft(
        raw_name="VDO",
        raw_value="310",
        value_type="max",
        unit="mV",
        test_conditions=(
            "TJ = -40°C to +125°C; 3.3 V <= VOUT <= 5.0 V"
        ),
        evidence_ids=["ev-t9-r30"],
    )

    empty = ToolExecutor(agent.registry)
    assert (
        agent._resolve_logical_evidence(
            "ev-t9-r30",
            fetched_draft,
            empty,
        )
        is None
    )

    partial = ToolExecutor(agent.registry)
    partial.evidence["ev-t9-r30-f0"] = store.get("ev-t9-r30-f0")
    resolved = agent._resolve_logical_evidence(
        "ev-t9-r30",
        fetched_draft,
        partial,
    )
    assert resolved is not None
    assert resolved.evidence_id == "ev-t9-r30-f0"
    assert (
        agent._resolve_logical_evidence(
            "ev-t9-r30",
            sibling_draft,
            partial,
        )
        is None
    )

    complete = ToolExecutor(agent.registry)
    complete.evidence["ev-t9-r30-f0"] = store.get("ev-t9-r30-f0")
    complete.evidence["ev-t9-r30-f1"] = store.get("ev-t9-r30-f1")
    sibling = agent._resolve_logical_evidence(
        "ev-t9-r30",
        sibling_draft,
        complete,
    )
    assert sibling is not None
    assert sibling.evidence_id == "ev-t9-r30-f1"


@pytest.mark.requires_data
def test_search_tables_evidence_is_exposed_to_model_context(
    tps7a02_tools,
):
    responses = [
        _response(
            tool_calls=[
                _tool_call(
                    "search-dropout",
                    "search_tables",
                    {"query": "dropout voltage"},
                )
            ],
            finish_reason="tool_calls",
        ),
        _final("dropout_voltage", {
            "raw_name": "VDO / Dropout voltage",
            "raw_value": "1050",
            "value_type": "max",
            "unit": "mV",
            "test_conditions": (
                "TJ = -40°C to +85°C; 0.8 V <= VOUT < 1.0 V"
            ),
            "evidence_ids": ["ev-t9-r18"],
        }),
    ]
    agent, client = _agent(
        tps7a02_tools,
        {"dropout_voltage": responses},
    )

    result = agent.run("dropout_voltage")

    assert result.status == "CANDIDATE_READY"
    assert {
        ref.evidence_id
        for ref in result.candidates[0].evidence_refs
    } == {"ev-t9-r18"}

    tool_messages = [
        json.loads(message["content"])
        for message in client.requests[-1]["messages"]
        if message.get("role") == "tool"
    ]
    search_payload = next(
        payload["data"]
        for payload in tool_messages
        if "results" in payload.get("data", {})
    )
    exposed_ids = {
        item["evidence_ref"]["evidence_id"]
        for item in search_payload["results"]
    }
    assert "ev-t9-r18" in exposed_ids


@pytest.mark.requires_data
def test_shared_datasheet_tools_trace_not_used_for_task_state(
    tps7a02_tools,
):
    tps7a02_tools.trace.append(
        ToolCallLog(
            tool_name="search_sections",
            status="ok",
            duration_ms=999.0,
            arguments={"query": "stale-task"},
        )
    )
    budget = BudgetManager(
        "run-tools-trace-isolation",
        limits=BudgetLimits(model_requests=5, tool_calls=5),
    )
    responses = [
        _response(
            tool_calls=[
                _tool_call(
                    "dropout-table",
                    "read_table",
                    {"table_id": 9, "row_indices": [18]},
                )
            ],
            finish_reason="tool_calls",
        ),
        _final("dropout_voltage", {
            "raw_name": "VDO / Dropout voltage",
            "raw_value": "1050",
            "value_type": "max",
            "unit": "mV",
            "test_conditions": (
                "TJ = -40°C to +85°C; 0.8 V <= VOUT < 1.0 V"
            ),
            "evidence_ids": ["ev-t9-r18", "ev-fn-fn-p7-4"],
        }),
    ]
    agent, _ = _agent(
        tps7a02_tools,
        {"dropout_voltage": responses},
        budget=budget,
    )

    result = agent.run("dropout_voltage")

    assert result.status == "CANDIDATE_READY"
    assert result.tool_calls == 1
    assert [
        (item.tool_name, item.arguments)
        for item in result.tool_trace
    ] == [("read_table", {"table_id": 9, "row_indices": [18]})]
    assert {
        ref.evidence_id
        for ref in result.candidates[0].evidence_refs
    } == {"ev-t9-r18", "ev-fn-fn-p7-4"}
    assert result.candidates[0].validation is not None
    assert result.candidates[0].validation.status == "validated"

    summary = budget.summary()
    assert summary.model_requests == 2
    assert summary.tool_calls == 1


def test_prompt_and_skill_versions_stay_consistent():
    skill = get_ldo_skill()

    assert skill.skill_version == "0.3.0"
    assert skill.prompt_version == "4"

    rendered = skill.render_prompt("dropout_voltage")
    assert "LDO Skill ldo@0.3.0" in rendered
    assert "(prompt 4)" in rendered
    assert "completely fictional" in rendered
    assert "ev-t99-r0" in rendered
    assert "ev-t9-r18" not in rendered

    stale = plan_skill_mismatch(
        {"plan": {"skill_id": "ldo", "skill_version": "0.1.0"}},
        skill,
    )
    assert stale is not None
    assert stale.layer == "checkpoint"
    assert stale.code == "SKILL_VERSION_MISMATCH"

    current = plan_skill_mismatch(
        {"plan": {"skill_id": "ldo", "skill_version": "0.3.0"}},
        skill,
    )
    assert current is None


def test_domain_prompt_contains_no_real_tps7a02_answer():
    assert "TPS7A02" not in DOMAIN_PROMPT
    assert "1050" not in DOMAIN_PROMPT
    assert "ev-t9-r18" not in DOMAIN_PROMPT
    assert "ev-fn-fn-p7-4" not in DOMAIN_PROMPT
    assert "0.8 V ≤ VOUT < 1.0 V" not in DOMAIN_PROMPT
    assert "ev-t99-r0" in DOMAIN_PROMPT
    assert "completely fictional" in DOMAIN_PROMPT
