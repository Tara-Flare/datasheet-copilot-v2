"""Offline tests for native Tool Calling Agent extraction on TPS7A02."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.agents.datasheet_extraction_agent import (
    AgentConfig,
    DatasheetExtractionAgent,
)


pytestmark = pytest.mark.requires_data


class FakeCompletions:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class FakeClient:
    def __init__(self, responses):
        self.chat = SimpleNamespace(
            completions=FakeCompletions(responses)
        )


def make_tool_call(call_id, name, arguments):
    return SimpleNamespace(
        id=call_id,
        type="function",
        function=SimpleNamespace(
            name=name,
            arguments=json.dumps(arguments, ensure_ascii=False),
        ),
    )


def make_response(content=None, tool_calls=None, finish_reason="stop"):
    message = SimpleNamespace(
        content=content,
        tool_calls=tool_calls or [],
    )
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=message,
                finish_reason=finish_reason,
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=10,
            completion_tokens=5,
        ),
    )


def candidate_draft(
    evidence_ids,
    *,
    raw_value="1050",
    unit="mV",
    test_conditions=(
        "TJ = -40°C to +85°C; 0.8 V <= VOUT < 1.0 V"
    ),
    raw_name="VDO / Dropout voltage",
    value_type=None,
):
    draft = {
        "raw_name": raw_name,
        "raw_value": raw_value,
        "unit": unit,
        "test_conditions": test_conditions,
        "evidence_ids": evidence_ids,
    }
    if value_type is not None:
        draft["value_type"] = value_type
    return draft


def candidate_json(evidence_ids, **kwargs):
    return json.dumps({
        "parameter_name": "dropout_voltage",
        "candidates": [candidate_draft(evidence_ids, **kwargs)],
    })


def make_agent(tools, responses, **constraints):
    client = FakeClient(responses)
    agent = DatasheetExtractionAgent(
        client,
        tools,
        model="offline-synthetic",
        config=AgentConfig(**constraints),
    )
    return agent, client


def test_tool_registry_exposes_four_native_tools(tps7a02_tools):
    from app.tools.registry import ToolRegistry

    registry = ToolRegistry(tps7a02_tools)
    schemas = registry.openai_tools()
    names = {schema["function"]["name"] for schema in schemas}

    assert names == {
        "search_sections",
        "search_tables",
        "read_table",
        "read_footnotes",
    }
    for schema in schemas:
        assert schema["type"] == "function"
        assert schema["function"]["parameters"]["type"] == "object"


def test_agent_calls_real_tools_and_returns_evidence(tps7a02_tools):
    responses = [
        make_response(
            tool_calls=[
                make_tool_call(
                    "call_search",
                    "search_tables",
                    {"query": "dropout voltage"},
                )
            ],
            finish_reason="tool_calls",
        ),
        make_response(
            tool_calls=[
                make_tool_call(
                    "call_table",
                    "read_table",
                    {"table_id": 9, "row_indices": [18, 25]},
                ),
                make_tool_call(
                    "call_notes",
                    "read_footnotes",
                    {"table_id": 9},
                ),
            ],
            finish_reason="tool_calls",
        ),
        make_response(
            content=candidate_json(
                ["ev-t9-r18", "ev-fn-fn-p7-4"]
            ),
            finish_reason="stop",
        ),
    ]
    agent, client = make_agent(tps7a02_tools, responses)

    result = agent.run("dropout_voltage")

    assert result.status == "CANDIDATE_READY"
    assert result.model_requests == 3
    assert result.tool_calls == 3
    assert len(result.candidates) == 1

    candidate = result.candidates[0]
    assert candidate.parameter_name == "dropout_voltage"
    assert candidate.raw_value == "1050"
    assert candidate.unit == "mV"
    assert candidate.test_conditions is not None
    assert "TJ = -40°C to +85°C" in candidate.test_conditions
    assert "0.8 V ≤ VOUT < 1.0 V" in candidate.test_conditions
    assert "IOUT = 200 mA" in candidate.test_conditions
    assert "VOUT = VOUT(nom) x 95%" not in candidate.test_conditions
    assert candidate.status == "candidate"
    assert candidate.notes == []
    assert [ref.evidence_id for ref in candidate.evidence_refs] == [
        "ev-t9-r18",
        "ev-fn-fn-p7-4",
    ]
    assert candidate.evidence_refs[0].page == 6
    assert candidate.evidence_refs[0].raw_unit == "mV"
    assert candidate.evidence_refs[1].page == 7
    assert candidate.evidence_refs[1].table_ids == [9]

    assert {entry.tool_name for entry in result.tool_trace} == {
        "search_tables",
        "read_table",
        "read_footnotes",
    }
    assert all(entry.status == "ok" for entry in result.tool_trace)

    assert result.model == "offline-synthetic"
    assert result.prompt_tokens == 30
    assert result.completion_tokens == 15
    assert result.total_tokens == 45
    assert result.latency_ms >= 0
    assert len(result.model_trace) == 3
    assert [entry.finish_reason for entry in result.model_trace] == [
        "tool_calls",
        "tool_calls",
        "stop",
    ]
    assert result.model_trace[1].tool_names == [
        "read_table",
        "read_footnotes",
    ]
    assert all(entry.latency_ms >= 0 for entry in result.model_trace)
    assert all(entry.prompt_tokens == 10 for entry in result.model_trace)

    first_request = client.chat.completions.calls[0]
    assert first_request["tool_choice"] == "auto"
    assert first_request["parallel_tool_calls"] is False
    assert first_request["extra_body"]["thinking"]["type"] == "disabled"
    assert "TPS7A02.pdf" not in json.dumps(
        first_request["messages"],
        ensure_ascii=False,
    )

    # The model must receive the compact projection, not full raw rows or
    # server-side hashes.
    third_request = client.chat.completions.calls[2]
    tool_messages = [
        message
        for message in third_request["messages"]
        if message.get("role") == "tool"
    ]
    tool_payload = json.dumps(tool_messages, ensure_ascii=False)
    assert "values" in tool_payload
    assert "raw_fields" not in tool_payload
    assert "cells" not in tool_payload
    assert "source_hash" not in tool_payload
    assert "ev-t9-r18" in tool_payload
    assert "ev-fn-fn-p7-4" in tool_payload
    assert "Dropout is measured" in tool_payload


def run_candidates(
    tps7a02_tools,
    candidates,
    *,
    row_indices=(18, 25),
    parameter_name="dropout_voltage",
    table_id=9,
):
    responses = [
        make_response(
            tool_calls=[
                make_tool_call(
                    "call_search",
                    "search_tables",
                    {"query": "dropout voltage"},
                )
            ],
            finish_reason="tool_calls",
        ),
        make_response(
            tool_calls=[
                make_tool_call(
                    "call_table",
                    "read_table",
                    {
                        "table_id": table_id,
                        "row_indices": list(row_indices),
                    },
                ),
                make_tool_call(
                    "call_notes",
                    "read_footnotes",
                    {"table_id": 9},
                ),
            ],
            finish_reason="tool_calls",
        ),
        make_response(
            content=json.dumps({
                "parameter_name": parameter_name,
                "candidates": candidates,
            }, ensure_ascii=False),
            finish_reason="stop",
        ),
    ]
    agent, _ = make_agent(tps7a02_tools, responses)
    return agent.run(parameter_name)


def test_agent_backfills_legal_zero_value(tps7a02_tools):
    result = run_candidates(
        tps7a02_tools,
        [
            candidate_draft(
                ["ev-t7-r3"],
                raw_value="200",
                unit="mA",
                test_conditions=None,
                raw_name="IOUT / Output current",
                value_type="max",
            )
        ],
        row_indices=(3,),
        parameter_name="output_current",
        table_id=7,
    )

    assert result.status == "CANDIDATE_READY"
    by_type = {
        candidate.value_type: candidate
        for candidate in result.candidates
    }
    assert by_type["min"].raw_value == "0"
    assert by_type["max"].raw_value == "200"
    assert by_type["min"].validation is not None
    assert by_type["min"].validation.status == "validated"


def test_agent_returns_both_dropout_rows_with_bound_footnote(tps7a02_tools):
    result = run_candidates(tps7a02_tools, [
        candidate_draft(["ev-t9-r18", "ev-fn-fn-p7-4"]),
        candidate_draft(
            ["ev-t9-r25", "ev-fn-fn-p7-4"],
            raw_value="1100",
            test_conditions=(
                "TJ = -40°C to +125°C; 0.8 V <= VOUT < 1.0 V"
            ),
        ),
    ])

    assert result.status == "CANDIDATE_READY"
    assert len(result.candidates) == 2
    assert all(
        candidate.status == "candidate"
        and candidate.notes == []
        for candidate in result.candidates
    )

    first, second = result.candidates
    assert first.evidence_refs[0].row_index == 18
    assert first.evidence_refs[0].raw_unit == "mV"
    assert first.evidence_refs[0].test_conditions == (
        "TJ = -40°C to +85°C | 0.8 V ≤ VOUT < 1.0 V"
    )
    assert second.evidence_refs[0].row_index == 25
    assert second.evidence_refs[0].raw_unit == "mV"
    assert second.evidence_refs[0].test_conditions == (
        "TJ = -40°C to +125°C | 0.8 V ≤ VOUT < 1.0 V"
    )


def test_agent_preserves_multiple_rows_and_conditions(tps7a02_tools):
    result = run_candidates(
        tps7a02_tools,
        [
            candidate_draft(
                ["ev-t9-r18", "ev-fn-fn-p7-4"],
                raw_value="1050",
                test_conditions=(
                    "TJ = -40°C to +85°C; 0.8 V <= VOUT < 1.0 V"
                ),
            ),
            candidate_draft(
                ["ev-t9-r19", "ev-fn-fn-p7-4"],
                raw_value="790",
                test_conditions=(
                    "TJ = -40°C to +85°C; 1.0 V <= VOUT < 1.2 V"
                ),
            ),
            candidate_draft(
                ["ev-t9-r25", "ev-fn-fn-p7-4"],
                raw_value="1100",
                test_conditions=(
                    "TJ = -40°C to +125°C; 0.8 V <= VOUT < 1.0 V"
                ),
            ),
            candidate_draft(
                ["ev-t9-r26", "ev-fn-fn-p7-4"],
                raw_value="850",
                test_conditions=(
                    "TJ = -40°C to +125°C; 1.0 V <= VOUT < 1.2 V"
                ),
            ),
        ],
        row_indices=[18, 19, 25, 26],
    )

    assert result.status == "CANDIDATE_READY"
    assert len(result.candidates) == 4
    assert all(
        candidate.status == "candidate" and not candidate.notes
        for candidate in result.candidates
    )

    expected = {
        18: ("1050", "TJ = -40°C to +85°C", "0.8 V ≤ VOUT < 1.0 V"),
        19: ("790", "TJ = -40°C to +85°C", "1.0 V ≤ VOUT < 1.2 V"),
        25: ("1100", "TJ = -40°C to +125°C", "0.8 V ≤ VOUT < 1.0 V"),
        26: ("850", "TJ = -40°C to +125°C", "1.0 V ≤ VOUT < 1.2 V"),
    }
    for candidate in result.candidates:
        row = candidate.evidence_refs[0]
        value, temperature, condition = expected[row.row_index]
        assert row.raw_fields["MAX"] == value
        assert row.raw_unit == "mV"
        assert temperature in (row.test_conditions or "")
        assert condition in (row.test_conditions or "")
        assert row.source_hash
        assert candidate.evidence_refs[1].evidence_id == "ev-fn-fn-p7-4"
        assert candidate.evidence_refs[1].table_ids == [9]


def test_agent_extracts_row30_fragments_with_source_binding(tps7a02_tools):
    result = run_candidates(
        tps7a02_tools,
        [
            candidate_draft(
                ["ev-t9-r30-f0", "ev-fn-fn-p7-4"],
                raw_value="360",
                raw_name="VDO MAX",
                test_conditions=(
                    "TJ = -40°C to +125°C; "
                    "2.5 V <= VOUT < 3.3 V"
                ),
            ),
            candidate_draft(
                ["ev-t9-r30-f1", "ev-fn-fn-p7-4"],
                raw_value="310",
                raw_name="VDO MAX",
                test_conditions=(
                    "TJ = -40°C to +125°C; "
                    "3.3 V <= VOUT <= 5.0 V"
                ),
            ),
        ],
        row_indices=[30],
    )

    assert result.status == "CANDIDATE_READY"
    assert len(result.candidates) == 2
    assert all(
        candidate.status == "candidate"
        and not candidate.notes
        and candidate.validation is not None
        and candidate.validation.status == "validated"
        and candidate.validation.value_type == "max"
        and candidate.validation.error_codes == []
        for candidate in result.candidates
    )

    first, second = result.candidates
    assert first.evidence_refs[0].evidence_id == "ev-t9-r30-f0"
    assert first.evidence_refs[0].row_index == 30
    assert first.evidence_refs[0].fragment_index == 0
    assert first.evidence_refs[0].raw_value == "MAX=360"
    assert first.evidence_refs[0].cell_ids == [
        91, 92, 96, 109, 120, 121
    ]
    assert first.evidence_refs[0].source_hash

    assert second.evidence_refs[0].evidence_id == "ev-t9-r30-f1"
    assert second.evidence_refs[0].row_index == 30
    assert second.evidence_refs[0].fragment_index == 1
    assert second.evidence_refs[0].raw_value == "MAX=310"
    assert second.evidence_refs[0].cell_ids == [
        91, 92, 96, 109, 120, 121
    ]
    assert second.evidence_refs[0].source_hash


def test_agent_resolves_legacy_row30_and_preserves_other_12(
    tps7a02_tools,
):
    row_specs = [
        (18, "1050", "TJ = -40°C to +85°C", "0.8 V <= VOUT < 1.0 V"),
        (19, "790", "TJ = -40°C to +85°C", "1.0 V <= VOUT < 1.2 V"),
        (20, "650", "TJ = -40°C to +85°C", "1.2 V <= VOUT < 1.5 V"),
        (21, "490", "TJ = -40°C to +85°C", "1.5 V <= VOUT < 1.8 V"),
        (22, "400", "TJ = -40°C to +85°C", "1.8 V <= VOUT < 2.5 V"),
        (23, "310", "TJ = -40°C to +85°C", "2.5 V <= VOUT < 3.3 V"),
        (24, "270", "TJ = -40°C to +85°C", "3.3 V <= VOUT <= 5.0 V"),
        (25, "1100", "TJ = -40°C to +125°C", "0.8 V <= VOUT < 1.0 V"),
        (26, "850", "TJ = -40°C to +125°C", "1.0 V <= VOUT < 1.2 V"),
        (27, "700", "TJ = -40°C to +125°C", "1.2 V <= VOUT < 1.5 V"),
        (28, "560", "TJ = -40°C to +125°C", "1.5 V <= VOUT < 1.8 V"),
        (29, "450", "TJ = -40°C to +125°C", "1.8 V <= VOUT < 2.5 V"),
    ]
    candidates = [
        candidate_draft(
            [f"ev-t9-r{row}", "ev-fn-fn-p7-4"],
            raw_value=value,
            raw_name="VDO MAX",
            test_conditions=f"{temperature}; {condition}",
        )
        for row, value, temperature, condition in row_specs
    ]
    # These two candidates come from the real run before the row-30
    # fragments were exposed; both still cite the merged physical row ID.
    candidates.extend([
        candidate_draft(
            ["ev-t9-r30", "ev-fn-fn-p7-4"],
            raw_value="360",
            raw_name="VDO MAX",
            test_conditions=(
                "TJ = -40°C to +125°C; "
                "2.5 V <= VOUT < 3.3 V"
            ),
        ),
        candidate_draft(
            ["ev-t9-r30", "ev-fn-fn-p7-4"],
            raw_value="310",
            raw_name="VDO MAX",
            test_conditions=(
                "TJ = -40°C to +125°C; "
                "3.3 V <= VOUT <= 5.0 V"
            ),
        ),
    ])

    result = run_candidates(
        tps7a02_tools,
        candidates,
        row_indices=[
            13, 18, 19, 20, 21, 22, 23, 24,
            25, 26, 27, 28, 29, 30, 32,
        ],
    )

    assert result.status == "CANDIDATE_READY"
    assert len(result.candidates) == 14
    assert all(
        candidate.status == "candidate"
        and not candidate.notes
        and candidate.value_type == "max"
        and candidate.validation is not None
        and candidate.validation.status == "validated"
        and candidate.validation.error_codes == []
        for candidate in result.candidates
    )

    for candidate, (row, value, _, _) in zip(
        result.candidates[:12],
        row_specs,
    ):
        evidence = candidate.evidence_refs[0]
        assert evidence.evidence_id == f"ev-t9-r{row}"
        assert evidence.row_index == row
        assert evidence.fragment_index is None
        assert evidence.raw_fields["MAX"] == value
        assert candidate.raw_value == value

    first = result.candidates[12].evidence_refs[0]
    second = result.candidates[13].evidence_refs[0]

    assert first.evidence_id == "ev-t9-r30-f0"
    assert first.row_index == 30
    assert first.fragment_index == 0
    assert first.raw_value == "MAX=360"
    assert first.cell_ids == [91, 92, 96, 109, 120, 121]

    assert second.evidence_id == "ev-t9-r30-f1"
    assert second.row_index == 30
    assert second.fragment_index == 1
    assert second.raw_value == "MAX=310"
    assert second.cell_ids == [91, 92, 96, 109, 120, 121]

    from app.validation.v2_validator import V2Validator

    report = V2Validator(
        tps7a02_tools.document_index,
        tps7a02_tools.evidence_store,
    ).validate_candidates(
        result.candidates,
        expected_parameter_name="dropout_voltage",
    )

    assert report.summary.total == 14
    assert report.summary.validated == 14
    assert report.summary.pending_review == 0
    assert report.summary.invalid == 0
    assert [item.value_type for item in report.results] == ["max"] * 14
    assert [item.error_codes for item in report.results] == [
        [] for _ in range(14)
    ]


def test_agent_keeps_unresolved_row30_as_pending(tps7a02_tools):
    result = run_candidates(
        tps7a02_tools,
        [
            candidate_draft(
                ["ev-t9-r30", "ev-fn-fn-p7-4"],
                raw_value="360 310",
                raw_name="VDO MAX",
                test_conditions=(
                    "TJ = -40°C to +125°C; "
                    "2.5 V ≤ VOUT < 3.3 V "
                    "3.3 V ≤ VOUT ≤ 5.0 V"
                ),
            )
        ],
        row_indices=[30],
    )

    assert result.status == "CANDIDATE_READY"
    assert len(result.candidates) == 1

    candidate = result.candidates[0]
    assert candidate.status == "pending_review"
    assert "VALUE_AMBIGUOUS" in candidate.notes
    assert candidate.validation is not None
    assert candidate.validation.status == "pending_review"
    assert "VALUE_AMBIGUOUS" in candidate.validation.error_codes
    assert candidate.evidence_refs[0].evidence_id == "ev-t9-r30"
    assert candidate.evidence_refs[0].fragment_index is None


def test_agent_accepts_whitespace_variant_conditions(tps7a02_tools):
    result = run_candidates(tps7a02_tools, [
        candidate_draft(
            ["ev-t9-r18", "ev-fn-fn-p7-4"],
            test_conditions="TJ=-40°Cto+85°C;0.8V<=VOUT<1.0V",
        )
    ])

    candidate = result.candidates[0]
    assert candidate.status == "candidate"
    assert candidate.notes == []


def test_agent_rejects_value_from_other_row(tps7a02_tools):
    result = run_candidates(tps7a02_tools, [
        candidate_draft(
            ["ev-t9-r18", "ev-fn-fn-p7-4"],
            raw_value="1100",
        )
    ])

    candidate = result.candidates[0]
    assert candidate.status == "pending_review"
    assert "VALUE_NOT_IN_EVIDENCE" in candidate.notes


def test_agent_rejects_unit_mismatch(tps7a02_tools):
    result = run_candidates(tps7a02_tools, [
        candidate_draft(
            ["ev-t9-r18", "ev-fn-fn-p7-4"],
            unit="V",
        )
    ])

    candidate = result.candidates[0]
    assert candidate.status == "pending_review"
    assert "UNIT_MISMATCH" in candidate.notes


def test_agent_assembles_partial_conditions(tps7a02_tools):
    result = run_candidates(tps7a02_tools, [
        candidate_draft(
            ["ev-t9-r18", "ev-fn-fn-p7-4"],
            test_conditions="0.8 V <= VOUT < 1.0 V",
        )
    ])

    candidate = result.candidates[0]
    assert candidate.status == "candidate"
    assert candidate.notes == []
    assert candidate.conditions_assembled is True
    assert "TJ = -40°C to +85°C" in (candidate.test_conditions or "")
    assert "IOUT = 200 mA" in (candidate.test_conditions or "")


def test_agent_requires_footnote_binding(tps7a02_tools):
    result = run_candidates(tps7a02_tools, [
        candidate_draft(["ev-t9-r18"])
    ])

    candidate = result.candidates[0]
    assert candidate.status == "pending_review"
    assert "FOOTNOTE_MISSING:(4)" in candidate.notes


def test_agent_requires_table_row_evidence(tps7a02_tools):
    result = run_candidates(tps7a02_tools, [
        candidate_draft(["ev-table-9"])
    ])

    candidate = result.candidates[0]
    assert candidate.status == "pending_review"
    assert candidate.notes == ["NO_TABLE_ROW_EVIDENCE"]


def test_agent_rejects_multiple_row_evidence(tps7a02_tools):
    result = run_candidates(tps7a02_tools, [
        candidate_draft([
            "ev-t9-r18",
            "ev-t9-r25",
            "ev-fn-fn-p7-4",
        ])
    ])

    candidate = result.candidates[0]
    assert candidate.status == "pending_review"
    assert "MULTIPLE_ROW_EVIDENCE" in candidate.notes


def test_agent_rejects_unknown_evidence_ids(tps7a02_tools):
    responses = [
        make_response(
            tool_calls=[
                make_tool_call(
                    "call_search",
                    "search_tables",
                    {"query": "dropout voltage"},
                )
            ],
            finish_reason="tool_calls",
        ),
        make_response(
            content=candidate_json(["ev-fake-999"]),
            finish_reason="stop",
        ),
    ]
    agent, _ = make_agent(tps7a02_tools, responses)

    result = agent.run("dropout_voltage")

    assert result.status == "EVIDENCE_NOT_FOUND"
    assert "EVIDENCE_NOT_FOUND" in result.errors
    assert result.candidates == []


def test_agent_budget_exhaustion(tps7a02_tools):
    responses = [
        make_response(
            tool_calls=[
                make_tool_call(
                    "call_search",
                    "search_tables",
                    {"query": "dropout voltage"},
                )
            ],
            finish_reason="tool_calls",
        ),
    ]
    agent, _ = make_agent(
        tps7a02_tools,
        responses,
        max_model_requests=1,
    )

    result = agent.run("dropout_voltage")

    assert result.status == "BUDGET_EXHAUSTED"
    assert result.model_requests == 1
    assert "BUDGET_EXHAUSTED" in result.errors


def test_agent_output_truncated(tps7a02_tools):
    responses = [
        make_response(
            content="truncated",
            finish_reason="length",
        ),
    ]
    agent, _ = make_agent(tps7a02_tools, responses)

    result = agent.run("dropout_voltage")

    assert result.status == "OUTPUT_TRUNCATED"
    assert "OUTPUT_TRUNCATED" in result.errors


def test_agent_marks_unsupported_value_pending(tps7a02_tools):
    responses = [
        make_response(
            tool_calls=[
                make_tool_call(
                    "call_search",
                    "search_tables",
                    {"query": "dropout voltage"},
                )
            ],
            finish_reason="tool_calls",
        ),
        make_response(
            tool_calls=[
                make_tool_call(
                    "call_table",
                    "read_table",
                    {"table_id": 9, "row_indices": [18]},
                )
            ],
            finish_reason="tool_calls",
        ),
        make_response(
            content=candidate_json(["ev-t9-r18"]).replace(
                '"raw_value": "1050"',
                '"raw_value": "9999"',
            ),
            finish_reason="stop",
        ),
    ]
    agent, _ = make_agent(tps7a02_tools, responses)

    result = agent.run("dropout_voltage")

    assert result.status == "CANDIDATE_READY"
    assert result.candidates
    assert result.candidates[0].status == "pending_review"
    assert "VALUE_NOT_IN_EVIDENCE" in result.candidates[0].notes


def test_agent_invalid_tool_arguments_are_visible_to_model(tps7a02_tools):
    responses = [
        make_response(
            tool_calls=[
                make_tool_call(
                    "call_search",
                    "search_tables",
                    {"query": "dropout voltage"},
                )
            ],
            finish_reason="tool_calls",
        ),
        make_response(
            tool_calls=[
                make_tool_call(
                    "call_bad",
                    "read_table",
                    {"table_id": 9999},
                )
            ],
            finish_reason="tool_calls",
        ),
        make_response(
            content=candidate_json(["ev-t9-r18"]),
            finish_reason="stop",
        ),
    ]
    agent, _ = make_agent(tps7a02_tools, responses)

    result = agent.run("dropout_voltage")

    # Tool failure is fed back to the model, which then returns a final
    # candidate. The trace must retain the failed tool call.
    assert result.status == "CANDIDATE_READY"
    assert any(entry.status == "error" for entry in result.tool_trace)
    assert any(
        entry.error_code == "TABLE_NOT_FOUND"
        for entry in result.tool_trace
    )


def test_schema_repair_succeeds_once_and_counts_budget(
    tps7a02_tools,
):
    from app.budget.manager import BudgetManager
    from app.schemas.budget import BudgetLimits

    manager = BudgetManager(
        "run-schema-repair-ok",
        limits=BudgetLimits(model_requests=10, tokens=100000),
    )
    responses = [
        make_response(
            tool_calls=[
                make_tool_call(
                    "call_table",
                    "read_table",
                    {"table_id": 9, "row_indices": [18]},
                )
            ],
            finish_reason="tool_calls",
        ),
        make_response(content="not valid json", finish_reason="stop"),
        make_response(
            content=candidate_json([
                "ev-t9-r18",
                "ev-fn-fn-p7-4",
            ]),
            finish_reason="stop",
        ),
    ]
    client = FakeClient(responses)
    agent = DatasheetExtractionAgent(
        client,
        tps7a02_tools,
        model="offline-schema-repair",
        config=AgentConfig(
            max_model_requests=3,
            max_tool_calls=2,
        ),
        budget=manager,
    )

    result = agent.run("dropout_voltage")

    assert result.status == "CANDIDATE_READY"
    assert result.model_requests == 3
    assert result.schema_repair_attempts == 1
    assert result.total_tokens == 45
    assert result.errors == []
    assert result.candidates[0].validation.status == "validated"
    assert len(client.chat.completions.calls) == 3
    repair_request = client.chat.completions.calls[-1]
    assert repair_request["tool_choice"] == "none"
    repair_messages = repair_request["messages"]
    assert "required CandidatePayload JSON schema" in (
        repair_messages[-1]["content"]
    )
    summary = manager.summary()
    assert summary.model_requests == 3
    assert summary.tokens == 45


def test_schema_repair_is_bounded_to_one_attempt(tps7a02_tools):
    responses = [
        make_response(
            tool_calls=[
                make_tool_call(
                    "call_table",
                    "read_table",
                    {"table_id": 9, "row_indices": [18]},
                )
            ],
            finish_reason="tool_calls",
        ),
        make_response(content="still not json", finish_reason="stop"),
        make_response(content="again not json", finish_reason="stop"),
    ]
    agent, client = make_agent(
        tps7a02_tools,
        responses,
        max_model_requests=4,
        max_tool_calls=2,
    )

    result = agent.run("dropout_voltage")

    assert result.status == "CANDIDATE_INVALID"
    assert result.model_requests == 3
    assert result.schema_repair_attempts == 1
    assert "CANDIDATE_INVALID" in result.errors
    assert "SCHEMA_REPAIR_FAILED" in result.errors
    assert len(client.chat.completions.calls) == 3


def test_schema_repair_does_not_exceed_model_request_budget(
    tps7a02_tools,
):
    responses = [
        make_response(
            tool_calls=[
                make_tool_call(
                    "call_table",
                    "read_table",
                    {"table_id": 9, "row_indices": [18]},
                )
            ],
            finish_reason="tool_calls",
        ),
        make_response(content="not valid json", finish_reason="stop"),
    ]
    agent, client = make_agent(
        tps7a02_tools,
        responses,
        max_model_requests=2,
        max_tool_calls=2,
    )

    result = agent.run("dropout_voltage")

    assert result.status == "CANDIDATE_INVALID"
    assert result.model_requests == 2
    assert result.schema_repair_attempts == 0
    assert result.errors == ["CANDIDATE_INVALID"]
    assert len(client.chat.completions.calls) == 2


def test_schema_repair_cannot_cross_task_evidence_boundary(
    tps7a02_tools,
):
    responses = [
        make_response(
            tool_calls=[
                make_tool_call(
                    "call_table",
                    "read_table",
                    {"table_id": 9, "row_indices": [18]},
                )
            ],
            finish_reason="tool_calls",
        ),
        make_response(content="not valid json", finish_reason="stop"),
        make_response(
            content=candidate_json([
                "ev-t9-r25",
                "ev-fn-fn-p7-4",
            ]),
            finish_reason="stop",
        ),
    ]
    agent, _ = make_agent(
        tps7a02_tools,
        responses,
        max_model_requests=3,
        max_tool_calls=2,
    )

    result = agent.run("dropout_voltage")

    assert result.status == "EVIDENCE_NOT_FOUND"
    assert result.schema_repair_attempts == 1
    assert result.tool_calls == 1
    assert result.errors == ["EVIDENCE_NOT_FOUND"]
    assert all(
        ref.evidence_id != "ev-t9-r25"
        for candidate in result.candidates
        for ref in candidate.evidence_refs
    )


def test_schema_repair_cannot_request_tools(tps7a02_tools):
    responses = [
        make_response(
            tool_calls=[
                make_tool_call(
                    "call_table",
                    "read_table",
                    {"table_id": 9, "row_indices": [18]},
                )
            ],
            finish_reason="tool_calls",
        ),
        make_response(content="not valid json", finish_reason="stop"),
        make_response(
            tool_calls=[
                make_tool_call(
                    "repair_tool",
                    "search_tables",
                    {"query": "dropout voltage"},
                )
            ],
            finish_reason="tool_calls",
        ),
    ]
    agent, _ = make_agent(
        tps7a02_tools,
        responses,
        max_model_requests=3,
        max_tool_calls=2,
    )

    result = agent.run("dropout_voltage")

    assert result.status == "CANDIDATE_INVALID"
    assert result.schema_repair_attempts == 1
    assert result.tool_calls == 1
    assert [item.tool_name for item in result.tool_trace] == [
        "read_table"
    ]
    assert result.errors == [
        "CANDIDATE_INVALID",
        "SCHEMA_REPAIR_FAILED",
    ]
