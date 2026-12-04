"""Offline tests for the P0-01 native Tool Calling probe."""

import json
import sys
import time
from pathlib import Path

import pytest


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import p0_probe_tool_calling as probe  # noqa: E402


def test_tool_calls_parse_id_name_and_arguments():
    response = probe.make_response(
        tool_calls=[
            probe.make_tool_call(
                "call_1",
                arguments='{"text":"synthetic hello"}',
            )
        ],
        finish_reason="tool_calls",
    )

    calls = probe.normalize_tool_calls(response)

    assert len(calls) == 1
    assert calls[0].call_id == "call_1"
    assert calls[0].name == "echo_readonly"
    assert calls[0].arguments == {"text": "synthetic hello"}


def test_tool_call_message_round_trip():
    result = probe.run_offline_probe()

    assert result.status == "PASS"
    assert result.final_content == "offline probe complete"
    assert result.tool_calls[0]["call_id"] == "call_offline_1"
    assert result.tool_messages[0]["role"] == "tool"
    assert result.tool_messages[0]["tool_call_id"] == "call_offline_1"

    payload = json.loads(result.tool_messages[0]["content"])
    assert payload["ok"] is True
    assert payload["text"] == "p0-01 synthetic probe"
    assert result.checks["followup_response_observed"] is True
    assert result.checks["final_response_observed"] is True


def test_offline_probe_uses_two_llm_turns():
    client = probe.ScriptedClient([
        probe.make_response(
            tool_calls=[
                probe.make_tool_call(
                    "call_2",
                    arguments='{"text":"two-turn"}',
                )
            ],
            finish_reason="tool_calls",
        ),
        probe.make_response(content="done", finish_reason="stop"),
    ])

    result = probe.run_tool_calling_probe(
        client,
        probe.offline_config(),
    )

    assert result.status == "PASS"
    assert result.finish_reasons == ["tool_calls", "stop"]
    assert len(client.chat.completions.calls) == 2
    assert result.usage["prompt_tokens"] == 20
    assert result.api_attempts == 2


def test_unauthorized_tool_rejected():
    client = probe.ScriptedClient([
        probe.make_response(
            tool_calls=[
                probe.make_tool_call(
                    "call_evil",
                    name="execute_shell",
                    arguments='{"text":"synthetic"}',
                )
            ],
            finish_reason="tool_calls",
        ),
    ])

    result = probe.run_tool_calling_probe(
        client,
        probe.offline_config(),
    )

    assert result.status == "TOOL_NOT_ALLOWED"
    assert result.tool_messages == []
    assert "TOOL_NOT_ALLOWED" in result.errors


def test_invalid_arguments_rejected():
    client = probe.ScriptedClient([
        probe.make_response(
            tool_calls=[
                probe.make_tool_call(
                    "call_bad_args",
                    arguments="{}",
                )
            ],
            finish_reason="tool_calls",
        ),
    ])

    result = probe.run_tool_calling_probe(
        client,
        probe.offline_config(),
    )

    assert result.status == "TOOL_INPUT_INVALID"
    assert result.tool_messages == []


def test_invalid_json_arguments_rejected():
    client = probe.ScriptedClient([
        probe.make_response(
            tool_calls=[
                probe.make_tool_call(
                    "call_bad_json",
                    arguments="{not-json",
                )
            ],
            finish_reason="tool_calls",
        ),
    ])

    result = probe.run_tool_calling_probe(
        client,
        probe.offline_config(),
    )

    assert result.status == "TOOL_INPUT_INVALID"
    assert result.tool_messages == []


def test_no_tool_call_observed():
    client = probe.ScriptedClient([
        probe.make_response(content="no tools needed", finish_reason="stop"),
    ])

    result = probe.run_tool_calling_probe(
        client,
        probe.offline_config(),
    )

    assert result.status == "NO_TOOL_CALL_OBSERVED"
    assert result.tool_calls == []
    assert result.final_content == "no tools needed"
    assert result.checks["tool_calls_observed"] is False


def test_tool_execution_exception_is_reported(monkeypatch):
    def broken_execute(*args, **kwargs):
        raise RuntimeError("synthetic tool failure")

    monkeypatch.setattr(probe, "execute_tool", broken_execute)

    client = probe.ScriptedClient([
        probe.make_response(
            tool_calls=[
                probe.make_tool_call(
                    "call_broken",
                    arguments='{"text":"synthetic"}',
                )
            ],
            finish_reason="tool_calls",
        ),
    ])

    result = probe.run_tool_calling_probe(
        client,
        probe.offline_config(),
    )

    assert result.status == "TOOL_EXECUTION_ERROR"
    assert result.tool_messages == []
    assert "TOOL_EXECUTION_ERROR" in result.errors


def test_timeout_is_retried_with_bounded_attempts():
    client = probe.ScriptedClient([
        TimeoutError("synthetic timeout"),
        probe.make_response(
            tool_calls=[
                probe.make_tool_call(
                    "call_after_timeout",
                    arguments='{"text":"retry"}',
                )
            ],
            finish_reason="tool_calls",
        ),
        probe.make_response(content="recovered", finish_reason="stop"),
    ])
    config = probe.ProbeConfig(
        mode="offline",
        endpoint="offline://synthetic",
        model="offline-synthetic",
        api_key_present=False,
        max_api_attempts=2,
    )

    result = probe.run_tool_calling_probe(client, config)

    assert result.status == "PASS"
    assert result.final_content == "recovered"
    assert result.finish_reasons == ["tool_calls", "stop"]
    assert result.api_attempts == 3


def test_tool_call_budget_exhausted():
    client = probe.ScriptedClient([
        probe.make_response(
            tool_calls=[
                probe.make_tool_call(
                    "call_budget",
                    arguments='{"text":"budget"}',
                )
            ],
            finish_reason="tool_calls",
        ),
    ])
    config = probe.ProbeConfig(
        mode="offline",
        endpoint="offline://synthetic",
        model="offline-synthetic",
        api_key_present=False,
        max_llm_requests=1,
        max_tool_calls=1,
    )

    result = probe.run_tool_calling_probe(client, config)

    assert result.status == "BUDGET_EXHAUSTED"
    assert "BUDGET_EXHAUSTED" in result.errors
    assert result.final_content == ""
    assert result.api_attempts == 1


def test_default_mode_is_offline_without_network(monkeypatch, capsys):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("OpenAI client must not be created offline")

    monkeypatch.setattr(probe, "OpenAI", fail_if_called)

    code = probe.main([])
    output = capsys.readouterr().out
    payload = json.loads(output)

    assert code == 0
    assert payload["mode"] == "offline"
    assert payload["online_status"] == "NOT_RUN"
    assert payload["status"] == "PASS"


def test_online_requires_explicit_confirmation(monkeypatch, capsys):
    called = {"value": False}

    def fail_if_called(*args, **kwargs):
        called["value"] = True
        raise AssertionError("must not create client without confirmation")

    monkeypatch.setattr(probe, "OpenAI", fail_if_called)

    code = probe.main(["--online"])
    output = capsys.readouterr().out
    payload = json.loads(output)

    assert code == 2
    assert called["value"] is False
    assert payload["status"] == "ONLINE_NOT_CONFIRMED"


def test_report_redacts_endpoint_credentials():
    masked = probe.mask_endpoint(
        "https://user:pass@example.com/v1?token=secret"
    )
    result = probe.run_offline_probe().to_dict()
    serialized = json.dumps(result, ensure_ascii=False)

    assert "user" not in masked
    assert "pass" not in masked
    assert "secret" not in masked
    assert "sk-" not in serialized
    assert "LLM_API_KEY" not in serialized


def test_tool_schema_is_read_only_and_whitelisted():
    function = probe.ECHO_TOOL_SCHEMA["function"]
    params = function["parameters"]

    assert function["name"] == "echo_readonly"
    assert params["required"] == ["text"]
    assert params["additionalProperties"] is False
    assert probe.TOOL_WHITELIST == {"echo_readonly"}
    assert "execute_shell" not in probe.TOOL_WHITELIST


# ---------------------------------------------------------------------------
# Added coverage for rejected/strict happy-path cases
# ---------------------------------------------------------------------------


def test_final_empty_after_tool_call_is_not_pass():
    client = probe.ScriptedClient([
        probe.make_response(
            tool_calls=[
                probe.make_tool_call(
                    "call_empty_final",
                    arguments='{"text":"still-running"}',
                )
            ],
            finish_reason="tool_calls",
        ),
        probe.make_response(content="   ", finish_reason="stop"),
    ])

    result = probe.run_tool_calling_probe(
        client,
        probe.offline_config(),
    )

    assert result.status == "FINAL_RESPONSE_EMPTY"
    assert result.checks["followup_response_observed"] is True
    assert result.checks["final_response_observed"] is False


def test_empty_tool_call_id_is_rejected():
    client = probe.ScriptedClient([
        probe.make_response(
            tool_calls=[
                probe.make_tool_call(
                    "",
                    arguments='{"text":"empty-id"}',
                )
            ],
            finish_reason="tool_calls",
        ),
    ])

    result = probe.run_tool_calling_probe(
        client,
        probe.offline_config(),
    )

    assert result.status == "TOOL_CALL_ID_INVALID"
    assert result.tool_messages == []


def test_duplicate_tool_call_id_is_rejected():
    client = probe.ScriptedClient([
        probe.make_response(
            tool_calls=[
                probe.make_tool_call(
                    "same_id",
                    arguments='{"text":"one"}',
                ),
                probe.make_tool_call(
                    "same_id",
                    arguments='{"text":"two"}',
                ),
            ],
            finish_reason="tool_calls",
        ),
    ])

    result = probe.run_tool_calling_probe(
        client,
        probe.offline_config(),
    )

    assert result.status == "TOOL_CALL_DUPLICATE_ID"
    assert result.tool_messages == []


def test_tool_call_type_must_be_function():
    call = probe.make_tool_call(
        "call_bad_type",
        arguments='{"text":"bad-type"}',
    )
    call.type = "not_function"

    client = probe.ScriptedClient([
        probe.make_response(
            tool_calls=[call],
            finish_reason="tool_calls",
        ),
    ])

    result = probe.run_tool_calling_probe(
        client,
        probe.offline_config(),
    )

    assert result.status == "TOOL_CALL_TYPE_INVALID"


def test_finish_reason_length_is_output_truncated():
    client = probe.ScriptedClient([
        probe.make_response(
            content="truncated",
            finish_reason="length",
        ),
    ])

    result = probe.run_tool_calling_probe(
        client,
        probe.offline_config(),
    )

    assert result.status == "OUTPUT_TRUNCATED"
    assert "OUTPUT_TRUNCATED" in result.errors


def test_malformed_response_is_reported():
    client = probe.ScriptedClient([probe.malformed_response()])

    result = probe.run_tool_calling_probe(
        client,
        probe.offline_config(),
    )

    assert result.status == "MALFORMED_RESPONSE"
    assert "MALFORMED_RESPONSE" in result.errors


def test_api_attempt_budget_counts_retries():
    client = probe.ScriptedClient([
        TimeoutError("first attempt timeout"),
        probe.make_response(
            tool_calls=[
                probe.make_tool_call(
                    "call_budget_retry",
                    arguments='{"text":"budget-retry"}',
                )
            ],
            finish_reason="tool_calls",
        ),
    ])
    config = probe.ProbeConfig(
        mode="offline",
        endpoint="offline://synthetic",
        model="offline-synthetic",
        api_key_present=False,
        max_api_attempts=2,
        max_llm_requests=2,
        max_tool_calls=2,
    )

    result = probe.run_tool_calling_probe(client, config)

    assert result.status == "BUDGET_EXHAUSTED"
    assert result.api_attempts == 2
    assert "BUDGET_EXHAUSTED" in result.errors


def test_model_and_tool_latency_are_independent():
    def slow_tool(arguments):
        time.sleep(0.005)
        return {"ok": True, "text": arguments["text"]}

    client = probe.ScriptedClient([
        probe.make_response(
            tool_calls=[
                probe.make_tool_call(
                    "call_latency",
                    arguments='{"text":"latency"}',
                )
            ],
            finish_reason="tool_calls",
        ),
        probe.make_response(content="latency done", finish_reason="stop"),
    ])

    result = probe.run_tool_calling_probe(
        client,
        probe.offline_config(),
        tool_handlers={"echo_readonly": slow_tool},
    )

    model_entries = [
        item for item in result.trace if item["kind"] == "model_request"
    ]
    tool_entries = [
        item for item in result.trace if item["kind"] == "tool_call"
    ]

    assert result.status == "PASS"
    assert len(model_entries) == 2
    assert len(tool_entries) == 1
    assert result.tool_latency_ms > 0
    assert result.model_latency_ms >= 0
    assert tool_entries[0]["duration_ms"] == result.tool_latency_ms


def test_online_no_tool_call_exits_nonzero(monkeypatch, capsys):
    def fake_load():
        return probe.ProbeConfig(
            mode="online",
            endpoint="https://example.com/v1",
            model="synthetic-model",
            api_key_present=True,
            max_llm_requests=1,
            max_tool_calls=1,
            max_api_attempts=1,
        )

    def fake_create(config):
        return probe.ScriptedClient([
            probe.make_response(content="no tools", finish_reason="stop"),
        ])

    monkeypatch.setattr(probe, "load_online_config", fake_load)
    monkeypatch.setattr(probe, "create_online_client", fake_create)
    monkeypatch.setattr(probe, "OpenAI", lambda *a, **k: None)

    code = probe.main(["--online", "--confirm-online"])
    payload = json.loads(capsys.readouterr().out)

    assert code == 1
    assert payload["status"] == "NO_TOOL_CALL_OBSERVED"
    assert payload["online_status"] == "FAILED"
    assert payload["online_completed"] is False


def test_missing_online_config_does_not_send_request(monkeypatch):
    monkeypatch.setattr(probe, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("LLM_API_KEY", "test-key-not-a-real-key")
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)

    with pytest.raises(probe.ProbeError) as exc:
        probe.load_online_config()

    assert exc.value.code == "CONFIG_MISSING_MODEL"


def test_online_request_kwargs_follow_model_protocol():
    client = probe.ScriptedClient([
        probe.make_response(content="no tool", finish_reason="stop"),
    ])
    config = probe.ProbeConfig(
        mode="offline",
        endpoint="offline://synthetic",
        model="offline-synthetic",
        api_key_present=False,
        max_tokens=123,
        thinking_mode="disabled",
        parallel_tool_calls=False,
    )

    probe.run_tool_calling_probe(client, config)
    kwargs = client.chat.completions.calls[0]

    assert kwargs["model"] == "offline-synthetic"
    assert kwargs["tools"][0]["function"]["name"] == "echo_readonly"
    assert kwargs["tool_choice"] == "auto"
    assert kwargs["max_tokens"] == 123
    assert kwargs["parallel_tool_calls"] is False
    assert kwargs["extra_body"]["thinking"]["type"] == "disabled"


def test_complete_roundtrip_required_for_pass():
    result = probe.run_offline_probe()

    assert result.status == "PASS"
    assert all(result.checks.values())
    assert result.api_attempts == 2
    assert result.finish_reasons == ["tool_calls", "stop"]
