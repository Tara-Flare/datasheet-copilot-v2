"""In-memory checkpoint tests for the Document Graph."""

from __future__ import annotations

from langgraph.checkpoint.memory import InMemorySaver

from app.agents.document_graph import (
    build_document_graph,
    initial_document_state,
    run_document_state,
)
from app.checkpoint.serde import document_graph_serde
from app.parsing.evidence_store import EvidenceStore
from app.schemas.candidate import ParameterCandidate
from app.schemas.document import DocumentIndex, TableEntry
from app.schemas.document_workflow import DocumentRequest
from app.schemas.parameter_workflow import ParameterVerdict
from app.schemas.validation import ValidationSummary
from app.validation.v2_validator import V2Validator


RUN_ID = "run-checkpoint"


def _artifacts():
    index = DocumentIndex(
        document_id="doc_cp",
        filename="checkpoint.pdf",
        pdf_sha256="pdf-hash",
        part_number="TPS7A02",
        page_count=1,
        tables=[
            TableEntry(
                table_id=1,
                page_numbers=[1],
                columns=["PARAMETER", "MIN", "MAX", "UNIT"],
                rows=[["VDO", "", "1", "V"]],
                row_count=1,
                column_count=4,
                source_hash="table-hash",
            )
        ],
        source_hash="index-hash",
    )
    store = EvidenceStore(index)
    return index, store, V2Validator(index, store)


def _verdict(task, store) -> ParameterVerdict:
    candidate = ParameterCandidate(
        parameter_name=task.parameter_name,
        raw_name="VDO",
        raw_value="1",
        value_type="max",
        unit="V",
        evidence_refs=[store.get("ev-t1-r0")],
    )
    return ParameterVerdict(
        task_id=task.task_id,
        parameter_name=task.parameter_name,
        task_status="succeeded",
        outcome="records_found",
        candidates=[candidate],
        summary=ValidationSummary(total=1, validated=1),
    )


def _request() -> DocumentRequest:
    return DocumentRequest(
        run_id=RUN_ID,
        document_id="doc_cp",
    )


def _config(run_id: str = RUN_ID) -> dict:
    return {
        "configurable": {"thread_id": run_id},
        "max_concurrency": 6,
    }


def _unexpected_runner(task):
    raise AssertionError(f"worker re-executed: {task.task_id}")


def test_checkpoint_saves_state_and_new_graph_instance_resumes():
    index, store, validator = _artifacts()
    saver = InMemorySaver(serde=document_graph_serde())
    calls: list[str] = []

    def runner(task):
        calls.append(task.task_id)
        return _verdict(task, store)

    final = run_document_state(
        None,
        validator,
        _request(),
        parameter_runner=runner,
        checkpointer=saver,
    )["final_verdict"]

    assert len(calls) == 6
    assert final.run_id == RUN_ID
    assert final.status == "succeeded"
    assert len(final.verdicts) == 6

    new_graph = build_document_graph(
        None,
        validator,
        parameter_runner=_unexpected_runner,
        checkpointer=saver,
    )
    snapshot = new_graph.get_state(_config())
    assert snapshot.next == ()
    assert snapshot.values["final_verdict"].status == "succeeded"
    assert snapshot.values["final_verdict"].run_id == RUN_ID
    assert len(snapshot.values["verdicts"]) == 6
    assert "validator" not in snapshot.values
    assert "evidence_store" not in snapshot.values

    resumed = run_document_state(
        None,
        validator,
        _request(),
        parameter_runner=_unexpected_runner,
        checkpointer=saver,
        resume=True,
    )
    assert resumed["final_verdict"].run_id == RUN_ID
    assert resumed["final_verdict"].status == "succeeded"
    assert len(resumed["final_verdict"].verdicts) == 6


def test_interrupt_before_collect_does_not_rerun_send_workers():
    index, store, validator = _artifacts()
    saver = InMemorySaver(serde=document_graph_serde())
    calls: list[str] = []

    def runner(task):
        calls.append(task.task_id)
        return _verdict(task, store)

    graph = build_document_graph(
        None,
        validator,
        parameter_runner=runner,
        checkpointer=saver,
        interrupt_before=["collect"],
    )
    graph.invoke(
        initial_document_state(_request(), run_id=RUN_ID),
        config=_config(),
    )

    snapshot = graph.get_state(_config())
    assert snapshot.next == ("collect",)
    assert len(calls) == 6
    assert len(snapshot.values["verdicts"]) == 6
    assert len(snapshot.values["worker_trace"]) == 6

    history = list(graph.get_state_history(_config()))
    assert history
    assert all(
        item.config["configurable"].get("checkpoint_ns", "") == ""
        for item in history
    )
    assert not any(
        "load_context" in item.next
        or "retrieve_extract" in item.next
        or "evaluate" in item.next
        or "repair" in item.next
        for item in history
    )

    resumed = run_document_state(
        None,
        validator,
        _request(),
        parameter_runner=_unexpected_runner,
        checkpointer=saver,
        resume=True,
    )
    assert len(calls) == 6
    assert set(calls) == {
        f"doc_cp:{name}" for name in (
            "input_voltage",
            "output_voltage",
            "output_current",
            "quiescent_current",
            "dropout_voltage",
            "shutdown_current",
        )
    }
    assert resumed["final_verdict"].status == "succeeded"
    assert len(resumed["final_verdict"].verdicts) == 6
    assert len(resumed["worker_trace"]) == 6


def test_checkpoint_restores_evidence_refs_without_evidence_store():
    index, store, validator = _artifacts()
    saver = InMemorySaver(serde=document_graph_serde())

    def runner(task):
        return _verdict(task, store)

    run_document_state(
        None,
        validator,
        _request(),
        parameter_runner=runner,
        checkpointer=saver,
    )

    graph = build_document_graph(
        None,
        validator,
        parameter_runner=_unexpected_runner,
        checkpointer=saver,
    )
    values = graph.get_state(_config()).values
    verdict = values["final_verdict"].verdicts[0]
    candidate = verdict.candidates[0]
    evidence = candidate.evidence_refs[0]

    assert evidence.evidence_id == "ev-t1-r0"
    assert evidence.document_id == "doc_cp"
    assert evidence.source_hash == store.get("ev-t1-r0").source_hash
    assert EvidenceStore(index).get(evidence.evidence_id).source_hash == (
        evidence.source_hash
    )
    assert "validator" not in values
    assert "evidence_store" not in values


def test_reusing_run_id_without_resume_replays_parameter_workers():
    index, store, validator = _artifacts()
    saver = InMemorySaver(serde=document_graph_serde())
    calls: list[str] = []

    def runner(task):
        calls.append(task.task_id)
        return _verdict(task, store)

    run_document_state(
        None,
        validator,
        _request(),
        parameter_runner=runner,
        checkpointer=saver,
    )
    assert len(calls) == 6

    # Explicitly starting a fresh run on an existing thread_id is not a
    # resume. It replays the graph and therefore re-executes the workers.
    run_document_state(
        None,
        validator,
        _request(),
        parameter_runner=runner,
        checkpointer=saver,
        resume=False,
    )
    assert len(calls) == 12
