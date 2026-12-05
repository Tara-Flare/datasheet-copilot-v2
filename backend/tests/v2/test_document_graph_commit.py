"""Document Graph commit integration tests."""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.agents.datasheet_extraction_agent import (
    AgentConfig,
    DatasheetExtractionAgent,
)
from app.agents.document_graph import (
    build_document_graph,
    create_document_nodes,
    initial_document_state,
    run_document_task,
)
from app.agents.parameter_graph import run_parameter_state
from app.checkpoint.serde import document_graph_serde
from app.export.export_service import ExportService
from app.parsing.evidence_store import EvidenceStore
from app.repository.commit_service import CommitService
from app.repository.sqlite_repository import SQLiteRepository
from app.schemas.candidate import ParameterCandidate
from app.schemas.document import (
    DocumentIndex,
    SectionEntry,
    TableEntry,
)
from app.schemas.document_workflow import (
    DocumentRequest,
    ReviewCorrection,
    ReviewSubmission,
)
from app.schemas.parameter_workflow import (
    ParameterTask,
    ParameterVerdict,
)
from app.schemas.validation import (
    ValidationResult,
    ValidationSummary,
)
from app.validation.gate import evaluate_quality_gate
from app.validation.v2_validator import (
    V2Validator,
    apply_validation_result,
)


PROJECT_ROOT = Path(__file__).resolve().parents[3]
FIXTURE_ROOT = Path(os.environ.get("V2_FIXTURE_ROOT", PROJECT_ROOT))
SAVED_REPORT = FIXTURE_ROOT / "data/fixtures/tps7a02-e2e-compact.json"


def _synthetic_artifacts(document_id="doc_graph_commit"):
    section = SectionEntry(
        section_id="sec-char",
        title="6.5 Electrical Characteristics",
        page=1,
        text="Recommended operating values.",
        source_hash="section-hash",
    )
    table = TableEntry(
        table_id=1,
        page_numbers=[1],
        section_id="sec-char",
        columns=[
            "PARAMETER",
            "TEST CONDITIONS",
            "MIN",
            "MAX",
            "UNIT",
        ],
        rows=[
            ["dropout_voltage", "TJ = 25°C", "", "1", "V"],
            ["input_voltage", "TJ = 25°C", "", "5", "V"],
        ],
        row_count=2,
        column_count=5,
        source_hash="table-hash",
    )
    index = DocumentIndex(
        document_id=document_id,
        filename="commit.pdf",
        pdf_sha256="pdf-hash",
        part_number="TPS7A02",
        page_count=1,
        sections=[section],
        tables=[table],
        source_hash="index-hash",
    )
    store = EvidenceStore(index)
    return store, V2Validator(index, store)


def _validated_verdict(
    task,
    store,
    *,
    parameter_name="dropout_voltage",
    evidence_id="ev-t1-r0",
    raw_value="1",
    candidate_id="c1",
):
    candidate = ParameterCandidate(
        parameter_name=parameter_name,
        raw_value=raw_value,
        value_type="max",
        unit="V",
        test_conditions="TJ = 25°C",
        candidate_id=candidate_id,
        candidate_version=0,
        evidence_refs=[store.get(evidence_id)],
        validation=ValidationResult(
            candidate_index=1,
            candidate_id=candidate_id,
            candidate_version=0,
            source_document_id=store.document_index.document_id,
            parameter_name=parameter_name,
            value_type="max",
            status="validated",
            raw_value=raw_value,
            unit="V",
            test_conditions="TJ = 25°C",
            evidence_ids=[evidence_id],
        ),
    )
    return ParameterVerdict(
        task_id=task.task_id,
        parameter_name=task.parameter_name,
        task_status="succeeded",
        outcome="records_found",
        candidates=[candidate],
        validations=[candidate.validation],
        summary=ValidationSummary(total=1, validated=1),
    )


def _pending_verdict(
    task,
    store,
    *,
    parameter_name="input_voltage",
    evidence_id="ev-t1-r1",
    raw_value="4",
    candidate_id="c2",
):
    candidate = ParameterCandidate(
        parameter_name=parameter_name,
        raw_value=raw_value,
        value_type="max",
        unit="V",
        test_conditions="TJ = 25°C",
        candidate_id=candidate_id,
        candidate_version=0,
        evidence_refs=[store.get(evidence_id)],
        status="pending_review",
        validation=ValidationResult(
            candidate_index=1,
            candidate_id=candidate_id,
            candidate_version=0,
            source_document_id=store.document_index.document_id,
            parameter_name=parameter_name,
            value_type="max",
            status="pending_review",
            raw_value=raw_value,
            unit="V",
            test_conditions="TJ = 25°C",
            evidence_ids=[evidence_id],
            error_codes=["VALUE_NOT_IN_EVIDENCE"],
        ),
    )
    return ParameterVerdict(
        task_id=task.task_id,
        parameter_name=task.parameter_name,
        task_status="awaiting_review",
        outcome="records_found",
        review_required=True,
        candidates=[candidate],
        validations=[candidate.validation],
        summary=ValidationSummary(total=1, pending_review=1),
    )


def _runner(store, *, mixed=False):
    def run(task):
        if task.parameter_name == "dropout_voltage":
            return _validated_verdict(task, store)
        if mixed:
            return _pending_verdict(task, store)
        return _validated_verdict(
            task,
            store,
            parameter_name="input_voltage",
            evidence_id="ev-t1-r1",
            raw_value="5",
            candidate_id="c2",
        )

    return run


def _commit_graph(
    tmp_path,
    *,
    mixed=False,
    document_id="doc_graph_commit",
):
    store, validator = _synthetic_artifacts(document_id)
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    service = CommitService(repo)
    saver = InMemorySaver(serde=document_graph_serde())
    graph = build_document_graph(
        None,
        validator,
        parameter_runner=_runner(store, mixed=mixed),
        commit_service=service,
        checkpointer=saver,
    )
    request = DocumentRequest(
        run_id="run-graph-commit",
        document_id=document_id,
        parameter_names=(
            ["dropout_voltage", "input_voltage"]
            if mixed
            else ["dropout_voltage"]
        ),
    )
    graph.invoke(
        initial_document_state(request, run_id=request.run_id),
        config={"configurable": {"thread_id": request.run_id}},
    )
    return graph, repo, request


def _submission(action, candidate_id, version=0, correction=None):
    return ReviewSubmission(
        action_id=f"action-{action}-{candidate_id}",
        candidate_id=candidate_id,
        candidate_version=version,
        action=action,
        correction=correction,
    )


def test_mixed_results_commit_eligible_after_reject(tmp_path):
    graph, repo, request = _commit_graph(tmp_path, mixed=True)
    snapshot = graph.get_state({
        "configurable": {"thread_id": request.run_id}
    })
    assert snapshot.next == ("await_review",)
    assert repo.count_records(request.document_id) == 0

    resumed = graph.invoke(
        Command(resume=_submission("reject", "c2")),
        config={"configurable": {"thread_id": request.run_id}},
    )
    final = resumed["final_verdict"]
    assert final.commit_error is None
    assert final.commit_result is not None
    assert final.commit_result.status == "partially_committed"
    assert final.commit_result.committed_count == 1
    assert final.commit_result.skipped_count == 1
    assert repo.count_records(request.document_id) == 1
    assert final.trace == [
        "initialize",
        "ingest",
        "plan",
        "dispatch",
        "collect",
        "gate",
        "await_review",
        "review",
        "gate",
        "commit",
        "export",
        "finalize",
    ]


def test_correct_then_commit_two_records(tmp_path):
    graph, repo, request = _commit_graph(tmp_path, mixed=True)
    resumed = graph.invoke(
        Command(resume=_submission(
            "correct",
            "c2",
            correction=ReviewCorrection(raw_value="5"),
        )),
        config={"configurable": {"thread_id": request.run_id}},
    )
    final = resumed["final_verdict"]
    assert final.commit_error is None
    assert final.commit_result is not None
    assert final.commit_result.status == "committed"
    assert final.commit_result.committed_count == 2
    assert repo.count_records(request.document_id) == 2
    assert final.gate_result.counts.commit_eligible == 2


def test_commit_transaction_failure_is_caught_by_graph(tmp_path):
    store, validator = _synthetic_artifacts("doc_graph_rollback")
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    conn = repo.connect()
    try:
        conn.execute(
            "CREATE TRIGGER block_audit BEFORE INSERT ON commit_records "
            "BEGIN SELECT RAISE(ABORT, 'blocked'); END;"
        )
    finally:
        conn.close()
    service = CommitService(repo)
    final = run_document_task(
        None,
        validator,
        DocumentRequest(
            run_id="run-graph-rollback",
            document_id="doc_graph_rollback",
            parameter_names=["dropout_voltage"],
        ),
        parameter_runner=_runner(store),
        commit_service=service,
    )

    assert final.commit_result is None
    assert final.commit_error == "COMMIT_TRANSACTION_FAILED"
    assert final.status == "failed"
    assert repo.count_records("doc_graph_rollback") == 0
    assert "COMMIT_TRANSACTION_FAILED" in final.reason_codes


def test_stale_gate_result_is_rejected_by_commit_node(tmp_path):
    store, validator = _synthetic_artifacts("doc_graph_stale")
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    service = CommitService(repo)
    old_task = ParameterTask(
        task_id="doc_graph_stale:dropout_voltage",
        parameter_name="dropout_voltage",
        document_id="doc_graph_stale",
    )
    old_verdict = _validated_verdict(old_task, store, raw_value="1")
    old_gate = evaluate_quality_gate(
        [old_verdict],
        validator,
        run_id="run-graph-stale",
        document_id="doc_graph_stale",
        part_number="TPS7A02",
    )
    service.commit(
        run_id="run-graph-stale",
        document_id="doc_graph_stale",
        verdicts=[old_verdict],
        gate_result=old_gate,
    )

    new_task = old_task.model_copy(update={
        "task_id": "doc_graph_stale:dropout_voltage",
    })
    new_verdict = _validated_verdict(
        new_task,
        store,
        raw_value="2",
    ).model_copy(update={
        "candidates": [
            _validated_verdict(
                new_task,
                store,
                raw_value="2",
            ).candidates[0].model_copy(update={"candidate_version": 1})
        ],
    })
    # Rebuild a version-1 validation binding for the stale-gate probe.
    candidate = new_verdict.candidates[0]
    validation = candidate.validation.model_copy(update={
        "candidate_version": 1,
    })
    new_verdict = new_verdict.model_copy(update={
        "candidates": [
            candidate.model_copy(update={
                "candidate_version": 1,
                "validation": validation,
            })
        ],
        "validations": [validation],
    })

    nodes = create_document_nodes(
        validator,
        _runner(store),
        commit_service=service,
    )
    result = nodes["commit"]({
        "run_id": "run-graph-stale",
        "document_id": "doc_graph_stale",
        "context": {"part_number": "TPS7A02"},
        "collected_verdicts": [new_verdict],
        "gate_result": old_gate,
        "reason_codes": [],
        "trace": [],
    })
    assert result["commit_error"] is None
    assert result["commit_result"].status == "conflict"
    assert "STALE_GATE_RESULT" in (
        result["commit_result"].records[0].reason_codes
    )
    assert repo.count_records("doc_graph_stale") == 1


class _ReplayCompletions:
    def __init__(self, responses):
        self.responses = list(responses)

    def create(self, **kwargs):
        return self.responses.pop(0)


class _ReplayClient:
    def __init__(self, responses):
        self.chat = SimpleNamespace(
            completions=_ReplayCompletions(responses)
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


@pytest.mark.requires_data
def test_footnote_condition_survives_commit_and_export(
    tmp_path,
    tps7a02_tools,
):
    store = tps7a02_tools.evidence_store
    validator = V2Validator(
        tps7a02_tools.document_index,
        store,
    )
    conditions = (
        "TJ = -40°C to +85°C | 0.8 V ≤ VOUT < 1.0 V; "
        "IOUT = 200 mA"
    )
    candidate = ParameterCandidate(
        parameter_name="dropout_voltage",
        raw_name="VDO (MAX)",
        raw_value="1050",
        value_type="max",
        unit="mV",
        test_conditions=conditions,
        candidate_id="footnote-condition-c1",
        candidate_version=0,
        evidence_refs=[
            store.get("ev-t9-r18"),
            store.get("ev-fn-fn-p7-4"),
        ],
    )
    validation = validator.validate_candidate(
        candidate,
        expected_parameter_name="dropout_voltage",
    )
    assert validation.status == "validated", validation.error_codes
    candidate = apply_validation_result(candidate, validation)

    document_id = tps7a02_tools.document_index.document_id
    task = ParameterTask(
        task_id=f"{document_id}:dropout_voltage",
        parameter_name="dropout_voltage",
        document_id=document_id,
    )
    verdict = ParameterVerdict(
        task_id=task.task_id,
        parameter_name=task.parameter_name,
        task_status="succeeded",
        outcome="records_found",
        candidates=[candidate],
        validations=[validation],
        summary=ValidationSummary(total=1, validated=1),
    )
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    service = CommitService(repo)
    export_service = ExportService(repo, tmp_path / "exports")

    def runner(parameter_task):
        return verdict.model_copy(update={
            "task_id": parameter_task.task_id,
            "parameter_name": parameter_task.parameter_name,
        })

    final = run_document_task(
        None,
        validator,
        DocumentRequest(
            run_id="footnote-condition-commit",
            document_id=document_id,
            parameter_names=["dropout_voltage"],
        ),
        parameter_runner=runner,
        commit_service=service,
        export_service=export_service,
    )

    assert final.commit_result is not None
    assert final.commit_result.committed_count == 1
    records = repo.list_records(document_id)
    assert len(records) == 1
    record = records[0]
    assert record.test_conditions == conditions
    versions = repo.list_versions(record.record_id)
    assert len(versions) == 1
    evidence_ids = {
        row["evidence_id"]
        for row in repo.list_evidence(versions[0]["version_id"])
    }
    assert {"ev-t9-r18", "ev-fn-fn-p7-4"} <= evidence_ids

    json_payload = json.loads(
        Path(final.export_result.files["json"]).read_text(
            encoding="utf-8"
        )
    )
    exported = json_payload["records"][0]
    assert exported["test_conditions"] == conditions
    assert "ev-fn-fn-p7-4" in {
        item["evidence_id"] for item in exported["evidence"]
    }


def test_tps7a02_14_records_commit_through_document_graph(
    tmp_path,
    tps7a02_tools,
):
    if not SAVED_REPORT.is_file():
        pytest.skip("saved TPS7A02 E2E report is not available")

    report = json.loads(SAVED_REPORT.read_text(encoding="utf-8"))
    row_indices = next(
        (
            entry["arguments"]["row_indices"]
            for entry in report["tool_trace"]
            if entry.get("tool_name") == "read_table"
        ),
        [13, *range(18, 31), 32],
    )
    client = _ReplayClient([
        _response(
            tool_calls=[
                _tool_call(
                    "graph_repo_search",
                    "search_tables",
                    {"query": "dropout voltage"},
                )
            ],
            finish_reason="tool_calls",
        ),
        _response(
            tool_calls=[
                _tool_call(
                    "graph_repo_table",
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
    agent = DatasheetExtractionAgent(
        client,
        tps7a02_tools,
        model="offline-graph-commit-replay",
        config=AgentConfig(
            max_model_requests=4,
            max_tool_calls=6,
        ),
    )
    validator = V2Validator(
        tps7a02_tools.document_index,
        tps7a02_tools.evidence_store,
    )
    document_id = tps7a02_tools.document_index.document_id
    task = ParameterTask(
        task_id=f"{document_id}:dropout_voltage",
        parameter_name="dropout_voltage",
        document_id=document_id,
    )
    state = run_parameter_state(agent, validator, task)
    verdict = state["verdict"]
    assert len(verdict.candidates) == 14

    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    service = CommitService(repo)
    export_service = ExportService(repo, tmp_path / "exports")

    def runner(parameter_task):
        return verdict.model_copy(update={
            "task_id": parameter_task.task_id,
            "parameter_name": parameter_task.parameter_name,
        })

    final = run_document_task(
        None,
        validator,
        DocumentRequest(
            run_id="tps7a02-graph-commit",
            document_id=document_id,
            parameter_names=["dropout_voltage"],
        ),
        parameter_runner=runner,
        commit_service=service,
        export_service=export_service,
    )

    assert final.status == "succeeded"
    assert final.commit_error is None
    assert final.commit_result is not None
    assert final.commit_result.status == "committed"
    assert final.commit_result.committed_count == 14
    assert repo.count_records(document_id) == 14
    assert final.export_error is None
    assert final.export_result is not None
    assert final.export_result.status == "exported"
    assert final.export_result.record_count == 14
    assert set(final.export_result.files) == {"csv", "json"}
    for path in final.export_result.files.values():
        assert Path(path).is_file()
    csv_rows = list(csv.DictReader(
        Path(final.export_result.files["csv"]).open(
            encoding="utf-8"
        )
    ))
    json_payload = json.loads(
        Path(final.export_result.files["json"]).read_text(
            encoding="utf-8"
        )
    )
    assert final.export_result.record_count == 14
    assert len(csv_rows) == 14
    assert json_payload["record_count"] == 14
    assert len(json_payload["records"]) == 14
    assert final.trace == [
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


def test_zero_eligible_after_reject_commits_nothing(tmp_path):
    store, validator = _synthetic_artifacts("doc_zero_commit")
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    service = CommitService(repo)
    saver = InMemorySaver(serde=document_graph_serde())

    def runner(task):
        return _pending_verdict(
            task,
            store,
            parameter_name="input_voltage",
            evidence_id="ev-t1-r1",
            raw_value="4",
            candidate_id="c2",
        )

    request = DocumentRequest(
        run_id="run-zero-commit",
        document_id="doc_zero_commit",
        parameter_names=["input_voltage"],
    )
    graph = build_document_graph(
        None,
        validator,
        parameter_runner=runner,
        commit_service=service,
        checkpointer=saver,
    )
    graph.invoke(
        initial_document_state(request, run_id=request.run_id),
        config={"configurable": {"thread_id": request.run_id}},
    )
    resumed = graph.invoke(
        Command(resume=_submission("reject", "c2")),
        config={"configurable": {"thread_id": request.run_id}},
    )
    final = resumed["final_verdict"]
    assert final.commit_error is None
    assert final.commit_result is not None
    assert final.commit_result.status == "no_eligible_records"
    assert final.commit_result.committed_count == 0
    assert final.commit_result.skipped_count == 1
    assert repo.count_records("doc_zero_commit") == 0


def test_document_level_commit_block_is_reported(tmp_path):
    class BlockingService:
        def commit(self, **kwargs):
            from app.repository.sqlite_repository import RepositoryError

            raise RepositoryError("COMMIT_DOCUMENT_MISMATCH")

    store, validator = _synthetic_artifacts("doc_block")
    final = run_document_task(
        None,
        validator,
        DocumentRequest(
            run_id="run-doc-block",
            document_id="doc_block",
            parameter_names=["dropout_voltage"],
        ),
        parameter_runner=_runner(store),
        commit_service=BlockingService(),
    )
    assert final.commit_result is None
    assert final.commit_error == "COMMIT_DOCUMENT_MISMATCH"
    assert final.status == "failed"
    assert "COMMIT_DOCUMENT_MISMATCH" in final.reason_codes
