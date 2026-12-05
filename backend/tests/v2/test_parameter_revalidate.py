"""Offline tests for Parameter Graph mode=revalidate."""

from __future__ import annotations

from app.agents.parameter_graph import (
    run_parameter_revalidate,
    run_parameter_state,
)
from app.parsing.evidence_store import EvidenceStore
from app.schemas.candidate import ParameterCandidate
from app.schemas.document import DocumentIndex, TableEntry
from app.schemas.parameter_workflow import ParameterTask
from app.validation.v2_validator import V2Validator


def _validator():
    index = DocumentIndex(
        document_id="doc_revalidate",
        filename="revalidate.pdf",
        pdf_sha256="pdf-hash",
        page_count=1,
        tables=[
            TableEntry(
                table_id=1,
                page_numbers=[1],
                columns=[
                    "PARAMETER",
                    "TEST CONDITIONS",
                    "MIN",
                    "MAX",
                    "UNIT",
                ],
                rows=[["dropout_voltage", "TJ = 25°C", "", "1", "V"]],
                row_count=1,
                column_count=5,
                source_hash="table-hash",
            )
        ],
        source_hash="index-hash",
    )
    store = EvidenceStore(index)
    return index, store, V2Validator(index, store)


def _candidate(store, *, raw_value="1", version=1, review_status=None):
    return ParameterCandidate(
        parameter_name="dropout_voltage",
        raw_value=raw_value,
        value_type="max",
        unit="V",
        test_conditions="TJ = 25°C",
        candidate_id="c1",
        candidate_version=version,
        evidence_refs=[store.get("ev-t1-r0")],
        status="pending_review",
        review_status=review_status,
    )


class _FailingAgent:
    def run(self, parameter_name):
        raise AssertionError(
            f"revalidate must not call the LLM: {parameter_name}"
        )


def _task(**updates):
    data = {
        "task_id": "doc_revalidate:dropout_voltage",
        "parameter_name": "dropout_voltage",
        "document_id": "doc_revalidate",
    }
    data.update(updates)
    return ParameterTask(**data)


def test_revalidate_skips_retrieve_extract_and_uses_evaluate():
    index, store, validator = _validator()
    candidate = _candidate(store, raw_value="1")
    state = run_parameter_state(
        _FailingAgent(),
        validator,
        _task(),
        mode="revalidate",
        candidates=[candidate],
        original_candidates=[],
    )

    assert state["mode"] == "revalidate"
    assert state["trace"] == [
        "load_context",
        "evaluate",
        "verdict_succeeded",
    ]
    assert "retrieve_extract" not in state["trace"]
    assert "repair" not in state["trace"]
    assert state["verdict"].task_status == "succeeded"
    assert state["verdict"].summary.validated == 1


def test_revalidate_does_not_repair_failed_candidate():
    index, store, validator = _validator()
    candidate = _candidate(store, raw_value="9")
    state = run_parameter_state(
        _FailingAgent(),
        validator,
        _task(),
        mode="revalidate",
        candidates=[candidate],
        original_candidates=[],
    )

    assert state["trace"] == [
        "load_context",
        "evaluate",
        "verdict_invalid",
    ]
    assert "retrieve_extract" not in state["trace"]
    assert "repair" not in state["trace"]
    assert state["verdict"].task_status == "failed"
    assert state["verdict"].summary.validated == 0
    assert state["verdict"].summary.invalid == 1


def test_revalidate_uses_task_mode_and_preserves_original_candidates():
    index, store, validator = _validator()
    candidate = _candidate(
        store,
        raw_value="1",
        version=2,
        review_status="pending",
    )
    original = _candidate(store, raw_value="2", version=1)
    task = _task(mode="revalidate")

    verdict = run_parameter_revalidate(
        validator,
        task,
        [candidate],
        original_candidates=[original],
    )

    assert verdict.task_status == "succeeded"
    assert verdict.candidates[0].candidate_version == 2
    assert verdict.candidates[0].review_status == "pending"
    assert [item.candidate_version for item in verdict.original_candidates] == [
        1
    ]
