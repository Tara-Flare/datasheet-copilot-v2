"""Tests for the unified V2 Run Service."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agents.document_graph import build_document_graph
from app.parsing.evidence_store import EvidenceStore
from app.schemas.document_workflow import (
    DocumentRequest,
    ReviewCorrection,
    ReviewSubmission,
)
from app.services.run_service import (
    RunAlreadyExistsError,
    RunConfig,
    RunConfigurationError,
    RunResumeError,
    RunReviewError,
    RunService,
    RunServiceClosedError,
)
from app.validation.v2_validator import V2Validator


PROJECT_ROOT = Path(__file__).resolve().parents[3]
PROBE = Path(__file__).with_name("run_service_probe.py")
RUN_ID = "run-service-cross-process"
CONDITIONS = "TJ = -40°C to +85°C; 0.8 V ≤ VOUT < 1.0 V"


class ScriptedClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self.create)
        )

    def create(self, **kwargs):
        if not self.responses:
            raise AssertionError("unexpected model request")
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
            prompt_tokens=10,
            completion_tokens=5,
        ),
    )


def _tool_responses():
    return [
        _response(
            tool_calls=[
                _tool_call(
                    "call-search",
                    "search_tables",
                    {"query": "dropout voltage"},
                )
            ],
            finish_reason="tool_calls",
        ),
        _response(
            tool_calls=[
                _tool_call(
                    "call-table",
                    "read_table",
                    {"table_id": 9, "row_indices": [18]},
                ),
                _tool_call(
                    "call-notes",
                    "read_footnotes",
                    {"table_id": 9},
                ),
            ],
            finish_reason="tool_calls",
        ),
    ]


def _candidate_response(*, test_conditions=CONDITIONS):
    candidate = {
        "raw_name": "VDO / Dropout voltage",
        "raw_value": "1050",
        "unit": "mV",
        "evidence_ids": ["ev-t9-r18", "ev-fn-fn-p7-4"],
    }
    if test_conditions is not None:
        candidate["test_conditions"] = test_conditions
    return _response(
        content=json.dumps({
            "parameter_name": "dropout_voltage",
            "candidates": [candidate],
        }, ensure_ascii=False),
        finish_reason="stop",
    )


def _valid_responses():
    return [*_tool_responses(), _candidate_response()]


def _review_responses():
    return [
        *_tool_responses(),
        _candidate_response(test_conditions=None),
    ]


def _config(tmp_path, **overrides) -> RunConfig:
    values = {
        "business_db_path": tmp_path / "business.sqlite",
        "checkpoint_db_path": tmp_path / "checkpoints.sqlite",
        "export_output_dir": tmp_path / "exports",
        "model": "offline-fake",
        "agent_config": None,
    }
    values.update(overrides)
    from app.agents.datasheet_extraction_agent import AgentConfig

    values["agent_config"] = values["agent_config"] or AgentConfig(
        max_model_requests=4,
        max_tool_calls=6,
    )
    return RunConfig(**values)


def _service(tps7a02_tools, tmp_path, clients=None, **config_overrides):
    if clients is None:
        clients = _valid_responses()
    config = _config(tmp_path, **config_overrides)
    return RunService(
        tps7a02_tools.document_index,
        tps7a02_tools.evidence_store,
        config,
        client=ScriptedClient(clients),
        tools=tps7a02_tools,
    )


def _request(run_id: str, **overrides) -> DocumentRequest:
    return DocumentRequest(
        run_id=run_id,
        parameter_names=["dropout_voltage"],
        **overrides,
    )


def test_run_service_full_run_commits_exports_and_persists_status(
    tps7a02_tools,
    tmp_path,
):
    service = _service(tps7a02_tools, tmp_path)

    status = service.start_run(_request("run-service-full"))

    assert status.exists is True
    assert status.status == "succeeded"
    assert status.outcome == "records_found"
    assert status.review_state == "none"
    assert status.budget_summary is not None
    assert status.budget_summary.model_requests == 3
    assert status.budget_summary.tool_calls == 3
    assert status.budget_summary.tokens == 45
    final = status.verdict
    assert final is not None
    assert final.commit_result is not None
    assert final.commit_result.status == "committed"
    assert final.commit_result.committed_count == 1
    assert final.export_result is not None
    assert final.export_result.status == "exported"
    assert set(final.export_result.files) == {"csv", "json"}
    for path in final.export_result.files.values():
        assert Path(path).is_file()

    records = service.repository.list_records(
        tps7a02_tools.document_index.document_id
    )
    assert len(records) == 1
    assert records[0].parameter_name == "dropout_voltage"
    assert records[0].run_id == "run-service-full"

    service.close()

    # A fresh service can inspect persisted state without an LLM client.
    status_service = RunService(
        tps7a02_tools.document_index,
        tps7a02_tools.evidence_store,
        _config(tmp_path),
    )
    try:
        persisted = status_service.get_run_status("run-service-full")
    finally:
        status_service.close()

    assert persisted.exists is True
    assert persisted.status == "succeeded"
    assert persisted.verdict is not None
    assert persisted.verdict.commit_result.committed_count == 1


def test_run_service_review_round_and_terminal_guard(
    tps7a02_tools,
    tmp_path,
    monkeypatch,
):
    # Review mechanics are tested independently of deterministic condition
    # assembly: force the pre-assembly path so the draft stays incomplete.
    monkeypatch.setattr(
        V2Validator,
        "assemble_conditions",
        lambda self, refs, value_type, raw_value=None: None,
    )
    service = _service(
        tps7a02_tools,
        tmp_path,
        clients=_review_responses(),
    )

    status = service.start_run(
        _request("run-service-review", max_repair_rounds=0)
    )
    assert status.exists is True
    assert status.review_state == "awaiting_action"
    assert status.review_required is True
    assert len(status.review_batch) == 1
    item = status.review_batch[0]

    submission = ReviewSubmission(
        action_id="action-1",
        candidate_id=item.candidate_id,
        candidate_version=item.candidate_version,
        action="correct",
        correction=ReviewCorrection(test_conditions=CONDITIONS),
    )
    result = service.submit_review("run-service-review", submission)

    assert result.status == "succeeded"
    assert result.review_state == "settled"
    assert result.verdict is not None
    assert result.verdict.review_generation == 1
    assert result.verdict.review_history[0].action == "correct"
    assert result.verdict.review_history[0].status == "applied"
    assert result.verdict.commit_result is not None
    assert result.verdict.commit_result.committed_count == 1

    with pytest.raises(RunReviewError) as exc:
        service.submit_review("run-service-review", submission)
    assert exc.value.code == "RUN_NOT_AWAITING_REVIEW"
    service.close()


def test_run_service_duplicate_run_id_is_not_replayed(
    tps7a02_tools,
    tmp_path,
):
    service = _service(tps7a02_tools, tmp_path)
    service.start_run(_request("run-service-duplicate"))

    with pytest.raises(RunAlreadyExistsError) as exc:
        service.start_run(_request("run-service-duplicate"))
    assert exc.value.code == "RUN_ALREADY_EXISTS"
    service.close()

    # The guard is checkpoint-backed, so a fresh service sees it too.
    second = _service(tps7a02_tools, tmp_path)
    try:
        with pytest.raises(RunAlreadyExistsError):
            second.start_run(_request("run-service-duplicate"))
    finally:
        second.close()


def test_run_service_explicit_configuration_errors(
    tps7a02_tools,
    tmp_path,
):
    index = tps7a02_tools.document_index
    store = tps7a02_tools.evidence_store

    def expect(code, config, **kwargs):
        service = RunService(index, store, config, **kwargs)
        try:
            with pytest.raises(RunConfigurationError) as exc:
                service.start_run(_request("run-service-config"))
            assert exc.value.code == code
        finally:
            service.close()

    expect(
        "RUN_CLIENT_MISSING",
        _config(tmp_path, model="offline-fake"),
        tools=tps7a02_tools,
    )
    expect(
        "RUN_MODEL_MISSING",
        _config(tmp_path, model=None),
        client=SimpleNamespace(),
        tools=tps7a02_tools,
    )
    expect(
        "RUN_REPOSITORY_MISSING",
        _config(tmp_path, business_db_path=None),
        client=SimpleNamespace(),
        tools=tps7a02_tools,
    )
    expect(
        "RUN_EXPORT_DIR_MISSING",
        _config(tmp_path, export_output_dir=None),
        client=SimpleNamespace(),
        tools=tps7a02_tools,
    )
    expect(
        "RUN_CHECKPOINT_PATH_MISSING",
        _config(tmp_path, checkpoint_db_path=None),
        client=SimpleNamespace(),
        tools=tps7a02_tools,
    )


def test_run_service_closed_resource_guard(tps7a02_tools, tmp_path):
    service = _service(tps7a02_tools, tmp_path)
    service.close()
    service.close()

    with pytest.raises(RunServiceClosedError) as exc:
        service.get_run_status("missing")
    assert exc.value.code == "RUN_SERVICE_CLOSED"


def test_resume_rejects_document_and_source_mismatch(
    tps7a02_tools,
    tmp_path,
):
    service = _service(
        tps7a02_tools,
        tmp_path,
        interrupt_before=("collect",),
    )
    service.start_run(_request("run-service-mismatch"))

    index = tps7a02_tools.document_index
    store = tps7a02_tools.evidence_store
    config = _config(tmp_path)

    other_document = index.model_copy(update={"document_id": "other-doc"})
    other_service = RunService(
        other_document,
        EvidenceStore(other_document),
        config,
        client=SimpleNamespace(),
    )
    try:
        with pytest.raises(RunResumeError) as exc:
            other_service.resume_run("run-service-mismatch")
        assert exc.value.code == "RUN_DOCUMENT_MISMATCH"
    finally:
        other_service.close()

    other_source = index.model_copy(update={"source_hash": "other-source"})
    source_service = RunService(
        other_source,
        EvidenceStore(other_source),
        config,
        client=SimpleNamespace(),
    )
    try:
        with pytest.raises(RunResumeError) as exc:
            source_service.resume_run("run-service-mismatch")
        assert exc.value.code == "RUN_SOURCE_MISMATCH"
    finally:
        source_service.close()

    service.close()
    assert store.document_index.document_id == index.document_id


def test_resume_rejects_skill_version_mismatch(tps7a02_tools, tmp_path):
    service = _service(
        tps7a02_tools,
        tmp_path,
        interrupt_before=("collect",),
    )
    service.start_run(_request("run-service-skill"))

    validator = V2Validator(
        tps7a02_tools.document_index,
        tps7a02_tools.evidence_store,
    )
    graph = build_document_graph(
        None,
        validator,
        parameter_runner=lambda task: None,
        checkpointer=service.checkpointer,
    )
    config = {"configurable": {"thread_id": "run-service-skill"}}
    plan = graph.get_state(config).values["plan"]
    graph.update_state(
        config,
        {"plan": plan.model_copy(update={"skill_version": "0.0.9-stale"})},
    )

    with pytest.raises(RunResumeError) as exc:
        service.resume_run("run-service-skill")
    assert exc.value.code == "RUN_SKILL_VERSION_MISMATCH"
    service.close()


@pytest.mark.requires_data
def test_run_service_cross_process_resume(tps7a02_tools, tmp_path):
    service = _service(
        tps7a02_tools,
        tmp_path,
        interrupt_before=("collect",),
    )
    status = service.start_run(_request(RUN_ID))
    assert status.exists is True
    assert status.verdict is None
    assert status.next_nodes == ["collect"]
    service.close()

    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([
        str(PROJECT_ROOT / "backend"),
        env.get("PYTHONPATH", ""),
    ])
    completed = subprocess.run(
        [sys.executable, str(PROBE), "resume", str(tmp_path)],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout.strip().splitlines()[-1])

    assert payload["run_id"] == RUN_ID
    assert payload["exists"] is True
    assert payload["status"] == "succeeded"
    assert payload["committed_count"] == 1
    assert payload["records"] == 1
    assert payload["export_status"] == "exported"
    assert payload["export_files"] == ["csv", "json"]
    assert payload["budget_model_requests"] == 3
    assert payload["budget_tool_calls"] == 3
    assert payload["budget_tokens"] == 45
