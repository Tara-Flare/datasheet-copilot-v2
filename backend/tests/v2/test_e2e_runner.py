"""Offline tests for the real-provider E2E runner entry point."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agents.datasheet_extraction_agent import AgentConfig
from app.schemas.candidate import (
    AgentResult,
    ParameterCandidate,
    ToolCallTrace,
)
from app.schemas.document import EvidenceRef


PROJECT_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT_ROOT / "backend/scripts"))

import v2_run_tps7a02_e2e as runner  # noqa: E402


pytestmark = pytest.mark.requires_data


def _row_evidence(
    row_index: int,
    max_value: str,
    conditions: str,
) -> EvidenceRef:
    return EvidenceRef(
        evidence_id=f"ev-t9-r{row_index}",
        document_id="doc_test",
        kind="table_row",
        page=6,
        page_numbers=[6],
        section_id="sec-p6-1",
        table_id=9,
        row_index=row_index,
        text=f"VDO | Dropout voltage (4) | {conditions} | {max_value} | mV",
        source_hash="row-hash",
        raw_fields={
            "PARAMETER": "VDO",
            "PARAMETER#1": "Dropout voltage (4)",
            "MAX": max_value,
            "UNIT": "mV",
        },
        parameter_name="VDO | Dropout voltage (4)",
        raw_value=f"MAX={max_value}",
        raw_unit="mV",
        test_conditions=conditions,
    )


def _footnote() -> EvidenceRef:
    return EvidenceRef(
        evidence_id="ev-fn-fn-p7-4",
        document_id="doc_test",
        kind="footnote",
        page=7,
        page_numbers=[7],
        table_ids=[9],
        text=(
            "(4) Dropout is measured by ramping VIN down until "
            "VOUT = VOUT (nom) x 95%, with IOUT = 200 mA."
        ),
        source_hash="footnote-hash",
    )


def _candidate(
    row_index: int,
    max_value: str,
    temperature: str,
) -> ParameterCandidate:
    conditions = f"{temperature}; 0.8 V ≤ VOUT < 1.0 V"
    return ParameterCandidate(
        parameter_name="dropout_voltage",
        raw_name="VDO / Dropout voltage",
        raw_value=max_value,
        unit="mV",
        test_conditions=conditions,
        evidence_refs=[
            _row_evidence(row_index, max_value, conditions),
            _footnote(),
        ],
        status="candidate",
    )


def test_agent_config_default_max_tokens_is_2048():
    assert AgentConfig().max_tokens == 2048


def test_runner_max_tokens_default_and_cli_override():
    parser = runner.build_parser()

    assert parser.parse_args(["--check"]).max_tokens == 2048
    assert parser.parse_args([
        "--check",
        "--max-tokens",
        "4096",
    ]).max_tokens == 4096


def test_runner_check_mode_is_offline_and_passes(capsys):
    code = runner.main([
        "--check",
        "--pdf",
        str(runner.DEFAULT_PDF),
        "--raw-structure",
        str(runner.DEFAULT_RAW),
        "--cache-file",
        str(runner.resolve_cache_file(runner.DEFAULT_CACHE_DIR)),
    ])

    output = capsys.readouterr().out
    report = json.loads(output)

    assert code == 0
    assert report["mode"] == "check"
    assert report["status"] == "CHECK_OK"
    assert report["checks"]["passed"] is True
    assert report["checks"]["row18_unit_mV"] is True
    assert report["checks"]["row18_tj85"] is True
    assert report["checks"]["row25_unit_mV"] is True
    assert report["checks"]["row25_tj125"] is True
    assert report["checks"]["row30_two_fragments"] is True
    assert report["checks"]["row30_values_360_310"] is True
    assert report["checks"]["row30_conditions_split"] is True
    assert report["checks"]["row30_source_cells"] is True
    assert report["checks"]["row30_evidence_ids"] is True
    assert report["document"]["part_number"] == "TPS7A02"
    assert report["document"]["page_count"] == 48

    api_key = os.getenv("LLM_API_KEY")
    if api_key:
        assert api_key not in output


def test_runner_live_mode_requires_confirmation(capsys):
    code = runner.main(["--live"])

    report = json.loads(capsys.readouterr().out)
    assert code == 2
    assert report["status"] == "LIVE_NOT_CONFIRMED"


def test_runner_acceptance_accepts_two_bound_rows():
    result = AgentResult(
        status="CANDIDATE_READY",
        parameter_name="dropout_voltage",
        model="offline-synthetic",
        candidates=[
            _candidate(18, "1050", "TJ = -40°C to +85°C"),
            _candidate(25, "1100", "TJ = -40°C to +125°C"),
        ],
        model_requests=3,
        tool_calls=3,
        prompt_tokens=10,
        completion_tokens=5,
        total_tokens=15,
        latency_ms=1.0,
        tool_trace=[
            ToolCallTrace(
                tool_name="read_table",
                status="ok",
                duration_ms=0.1,
            )
        ],
    )

    checks = runner.evaluate_live_acceptance(result, AgentConfig())

    assert checks["passed"] is True
    assert checks["row18_candidate"] is True
    assert checks["row25_candidate"] is True
    assert checks["two_candidates"] is True
    assert checks["all_candidates_bound"] is True


def test_runner_acceptance_rejects_unbound_candidate():
    candidate = _candidate(18, "1050", "TJ = -40°C to +85°C")
    candidate.evidence_refs = [candidate.evidence_refs[0]]
    candidate.status = "pending_review"
    candidate.notes = ["FOOTNOTE_MISSING:(4)"]

    result = AgentResult(
        status="CANDIDATE_READY",
        parameter_name="dropout_voltage",
        candidates=[candidate],
        model_requests=1,
        tool_calls=1,
        total_tokens=10,
        latency_ms=1.0,
        tool_trace=[
            ToolCallTrace(
                tool_name="read_table",
                status="ok",
                duration_ms=0.1,
            )
        ],
    )

    checks = runner.evaluate_live_acceptance(result, AgentConfig())

    assert checks["passed"] is False
    assert checks["row18_candidate"] is False
    assert checks["two_candidates"] is False
    assert checks["all_candidates_bound"] is False


class ScriptedClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self.create)
        )

    def create(self, **kwargs):
        return self.responses.pop(0)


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


def test_runner_live_path_with_injected_offline_client(monkeypatch):
    index, tools = runner.load_artifacts(
        runner.DEFAULT_PDF,
        runner.DEFAULT_RAW,
        runner.resolve_cache_file(runner.DEFAULT_CACHE_DIR),
    )
    provider = runner.ProviderConfig(
        model="offline-synthetic",
        base_url="https://example.invalid/v1",
        api_key="offline-test-key",
        api_key_present=True,
    )
    client = ScriptedClient([
        _response(
            tool_calls=[
                _tool_call(
                    "call_search",
                    "search_tables",
                    {"query": "dropout voltage"},
                )
            ],
            finish_reason="tool_calls",
        ),
        _response(
            tool_calls=[
                _tool_call(
                    "call_table",
                    "read_table",
                    {"table_id": 9, "row_indices": [18, 25]},
                ),
                _tool_call(
                    "call_notes",
                    "read_footnotes",
                    {"table_id": 9},
                ),
            ],
            finish_reason="tool_calls",
        ),
        _response(
            content=json.dumps({
                "parameter_name": "dropout_voltage",
                "candidates": [
                    {
                        "raw_name": "VDO / Dropout voltage",
                        "raw_value": "1050",
                        "unit": "mV",
                        "test_conditions": (
                            "TJ = -40°C to +85°C; "
                            "0.8 V <= VOUT < 1.0 V"
                        ),
                        "evidence_ids": [
                            "ev-t9-r18",
                            "ev-fn-fn-p7-4",
                        ],
                    },
                    {
                        "raw_name": "VDO / Dropout voltage",
                        "raw_value": "1100",
                        "unit": "mV",
                        "test_conditions": (
                            "TJ = -40°C to +125°C; "
                            "0.8 V <= VOUT < 1.0 V"
                        ),
                        "evidence_ids": [
                            "ev-t9-r25",
                            "ev-fn-fn-p7-4",
                        ],
                    },
                ],
            }, ensure_ascii=False),
            finish_reason="stop",
        ),
    ])
    monkeypatch.setattr(
        runner,
        "create_live_client",
        lambda provider: client,
    )

    config = AgentConfig(
        max_model_requests=4,
        max_tool_calls=6,
    )
    result = runner.run_live(tools, provider, config)
    checks = runner.evaluate_live_acceptance(result, config)
    report = runner.build_report(
        mode="live",
        provider=provider,
        index=index,
        result=result,
        checks=checks,
        config=config,
    )

    assert result.status == "CANDIDATE_READY"
    assert checks["passed"] is True
    assert report["metrics"]["total_tokens"] == 360
    assert report["metrics"]["model_requests"] == 3
    assert report["metrics"]["tool_calls"] == 3
    assert report["model_trace"][0]["tool_names"] == ["search_tables"]
    assert report["provider"]["endpoint_display"] == (
        "https://example.invalid/***"
    )
    assert "offline-test-key" not in json.dumps(report)


def test_runner_sanitizes_secret_values():
    report = runner.sanitize_report(
        {
            "api_key": "should-not-leak",
            "nested": {
                "prompt_tokens": 10,
                "text": "value should-not-leak here",
            },
        },
        secrets=("should-not-leak",),
    )

    assert report["api_key"] == "***"
    assert report["nested"]["prompt_tokens"] == 10
    assert "should-not-leak" not in json.dumps(report)
