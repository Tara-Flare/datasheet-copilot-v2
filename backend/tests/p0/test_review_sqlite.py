"""SQLite restart test for Document Graph HITL review resume."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


sqlite_saver = pytest.importorskip("langgraph.checkpoint.sqlite")
PROJECT_ROOT = Path(__file__).resolve().parents[3]
sqlite_root = str(PROJECT_ROOT / "backend")


_PROBE = r'''
import json
import sqlite3
import sys

from langgraph.checkpoint.sqlite import SqliteSaver

from app.agents.document_graph import (
    build_document_graph,
    initial_document_state,
    run_document_state,
)
from app.checkpoint.serde import document_graph_serde
from app.parsing.evidence_store import EvidenceStore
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
from app.schemas.parameter_workflow import ParameterVerdict
from app.schemas.validation import (
    ValidationResult,
    ValidationSummary,
)
from app.validation.v2_validator import V2Validator


RUN_ID = "run-review-restart"


def artifacts():
    index = DocumentIndex(
        document_id="doc_hitl",
        filename="hitl.pdf",
        pdf_sha256="pdf-hash",
        part_number="TPS7A02",
        page_count=1,
        sections=[SectionEntry(
            section_id="sec-char",
            title="6.5 Electrical Characteristics",
            page=1,
            text="Recommended operating values.",
            source_hash="section-hash",
        )],
        tables=[TableEntry(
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
            rows=[["dropout_voltage", "TJ = 25°C", "", "1", "V"]],
            row_count=1,
            column_count=5,
            source_hash="table-hash",
        )],
        source_hash="index-hash",
    )
    store = EvidenceStore(index)
    return store, V2Validator(index, store)


def pending(task, store):
    candidate = ParameterCandidate(
        parameter_name="dropout_voltage",
        raw_value="2",
        value_type="max",
        unit="V",
        test_conditions="TJ = 25°C",
        candidate_id="c1",
        candidate_version=0,
        evidence_refs=[store.get("ev-t1-r0")],
        status="pending_review",
        validation=ValidationResult(
            candidate_index=1,
            candidate_id="c1",
            candidate_version=0,
            source_document_id=store.document_index.document_id,
            parameter_name="dropout_voltage",
            value_type="max",
            status="pending_review",
            raw_value="2",
            unit="V",
            test_conditions="TJ = 25°C",
            evidence_ids=["ev-t1-r0"],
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


def validated(task, store):
    candidate = ParameterCandidate(
        parameter_name="input_voltage",
        raw_value="5",
        value_type="max",
        unit="V",
        test_conditions="TJ = 25°C",
        candidate_id="c2",
        candidate_version=0,
        evidence_refs=[store.get("ev-t1-r0")],
        validation=ValidationResult(
            candidate_index=1,
            candidate_id="c2",
            candidate_version=0,
            source_document_id=store.document_index.document_id,
            parameter_name="input_voltage",
            value_type="max",
            status="validated",
            raw_value="5",
            unit="V",
            test_conditions="TJ = 25°C",
            evidence_ids=["ev-t1-r0"],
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


def make_runner(store, calls):
    def runner(task):
        calls.append(task.task_id)
        if task.parameter_name == "dropout_voltage":
            return pending(task, store)
        return validated(task, store)

    return runner


def saver(db_path):
    conn = sqlite3.connect(db_path, check_same_thread=False)
    return conn, SqliteSaver(conn, serde=document_graph_serde())


def config():
    return {"configurable": {"thread_id": RUN_ID}}


def request():
    return DocumentRequest(
        run_id=RUN_ID,
        document_id="doc_hitl",
        parameter_names=["dropout_voltage", "input_voltage"],
    )


def main():
    mode = sys.argv[1]
    db_path = sys.argv[2]
    store, validator = artifacts()
    calls = []
    runner = make_runner(store, calls)
    conn, cp = saver(db_path)
    graph = build_document_graph(
        None,
        validator,
        parameter_runner=runner,
        checkpointer=cp,
    )

    if mode == "first":
        graph.invoke(
            initial_document_state(request(), run_id=RUN_ID),
            config=config(),
        )
        snapshot = graph.get_state(config())
        payload = {
            "calls": calls,
            "next": list(snapshot.next),
            "review_batch": len(
                snapshot.values.get("review_batch") or []
            ),
            "review_generation": snapshot.values.get(
                "review_generation", 0
            ),
            "gate_commit_eligible": (
                snapshot.values["gate_result"].counts.commit_eligible
            ),
            "gate_review_required": (
                snapshot.values["gate_result"].counts.review_required
            ),
            "checkpoint_ns": (
                snapshot.config["configurable"].get(
                    "checkpoint_ns", ""
                )
            ),
        }
    elif mode in {"second", "finish"}:
        submission = ReviewSubmission(
            action_id=(
                "action-restart"
                if mode == "second"
                else "round-2"
            ),
            candidate_id="c1",
            candidate_version=(
                0 if mode == "second" else 1
            ),
            action="correct",
            correction=ReviewCorrection(raw_value="1"),
        )
        state = run_document_state(
            None,
            validator,
            request(),
            parameter_runner=runner,
            checkpointer=cp,
            resume_value=submission,
        )
        final = state["final_verdict"]
        dropout = next(
            verdict for verdict in final.verdicts
            if verdict.parameter_name == "dropout_voltage"
        )
        input_verdict = next(
            verdict for verdict in final.verdicts
            if verdict.parameter_name == "input_voltage"
        )
        candidate = dropout.candidates[0]
        evidence = candidate.evidence_refs[0]
        payload = {
            "calls": calls,
            "trace": state["trace"],
            "status": final.status,
            "review_state": final.review_state,
            "review_generation": final.review_generation,
            "gate_commit_eligible": (
                final.gate_result.counts.commit_eligible
            ),
            "gate_review_required": (
                final.gate_result.counts.review_required
            ),
            "history": [
                (
                    record.action_id,
                    record.action,
                    record.status,
                    record.validation_status,
                )
                for record in final.review_history
            ],
            "dropout_version": candidate.candidate_version,
            "dropout_review_status": candidate.review_status,
            "dropout_validation": candidate.validation.status,
            "input_version": (
                input_verdict.candidates[0].candidate_version
            ),
            "input_validation": (
                input_verdict.candidates[0].validation.status
            ),
            "evidence_id": evidence.evidence_id,
            "store_hash_matches": (
                store.get(evidence.evidence_id).source_hash
                == evidence.source_hash
            ),
        }
    elif mode == "fail":
        submission = ReviewSubmission(
            action_id="round-1",
            candidate_id="c1",
            candidate_version=0,
            action="correct",
            correction=ReviewCorrection(raw_value="9"),
        )
        state = run_document_state(
            None,
            validator,
            request(),
            parameter_runner=runner,
            checkpointer=cp,
            resume_value=submission,
        )
        dropout = next(
            verdict for verdict in state["collected_verdicts"]
            if verdict.parameter_name == "dropout_voltage"
        )
        candidate = dropout.candidates[0]
        payload = {
            "calls": calls,
            "trace": state["trace"],
            "has_final": "final_verdict" in state,
            "review_state": state.get("review_state"),
            "review_batch": len(state.get("review_batch") or []),
            "gate_commit_eligible": (
                state["gate_result"].counts.commit_eligible
            ),
            "gate_review_required": (
                state["gate_result"].counts.review_required
            ),
            "history": [
                (
                    record.action_id,
                    record.action,
                    record.status,
                    record.validation_status,
                )
                for record in state.get("review_history", [])
            ],
            "dropout_version": candidate.candidate_version,
            "dropout_review_status": candidate.review_status,
            "dropout_validation": candidate.validation.status,
        }
    else:
        raise SystemExit(f"unknown mode: {mode}")

    print(json.dumps(payload))
    conn.close()


main()
'''


def _run_probe(mode: str, db_path: Path):
    env = os.environ.copy()
    env["LANGGRAPH_STRICT_MSGPACK"] = "true"
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join(
        part
        for part in (
            sqlite_root,
            str(PROJECT_ROOT / "backend"),
            existing,
        )
        if part
    )
    return subprocess.run(
        [sys.executable, "-c", _PROBE, mode, str(db_path)],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def _payload(result):
    lines = [
        line for line in result.stdout.splitlines()
        if line.startswith("{")
    ]
    assert lines, result.stdout + result.stderr
    return json.loads(lines[-1])


def test_review_interrupt_survives_process_restart_and_resumes(tmp_path):
    db_path = tmp_path / "review.sqlite"

    first = _run_probe("first", db_path)
    assert first.returncode == 0, first.stderr
    first_payload = _payload(first)
    assert first_payload["next"] == ["await_review"]
    assert first_payload["review_batch"] == 1
    assert first_payload["review_generation"] == 0
    assert first_payload["gate_commit_eligible"] == 1
    assert first_payload["gate_review_required"] == 1
    assert len(first_payload["calls"]) == 2
    assert first_payload["checkpoint_ns"] == ""
    assert db_path.is_file() and db_path.stat().st_size > 0

    second = _run_probe("second", db_path)
    assert second.returncode == 0, second.stderr
    second_payload = _payload(second)

    assert second_payload["calls"] == []
    assert second_payload["trace"] == [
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
    assert second_payload["status"] == "succeeded"
    assert second_payload["review_state"] == "settled"
    assert second_payload["review_generation"] == 1
    assert second_payload["gate_commit_eligible"] == 2
    assert second_payload["gate_review_required"] == 0
    assert second_payload["history"] == [[
        "action-restart",
        "correct",
        "applied",
        "validated",
    ]]
    assert second_payload["dropout_version"] == 1
    assert second_payload["dropout_review_status"] == "corrected"
    assert second_payload["dropout_validation"] == "validated"
    assert second_payload["input_version"] == 0
    assert second_payload["input_validation"] == "validated"
    assert second_payload["evidence_id"] == "ev-t1-r0"
    assert second_payload["store_hash_matches"] is True


def test_failed_correction_survives_restart_and_waits_for_new_round(tmp_path):
    db_path = tmp_path / "review-failed.sqlite"

    first = _run_probe("first", db_path)
    assert first.returncode == 0, first.stderr
    assert _payload(first)["next"] == ["await_review"]

    failed = _run_probe("fail", db_path)
    assert failed.returncode == 0, failed.stderr
    failed_payload = _payload(failed)
    assert failed_payload["calls"] == []
    assert failed_payload["has_final"] is False
    assert failed_payload["review_state"] == "awaiting_action"
    assert failed_payload["review_batch"] == 1
    assert failed_payload["gate_commit_eligible"] == 1
    assert failed_payload["gate_review_required"] == 1
    assert failed_payload["history"] == [[
        "round-1",
        "correct",
        "revalidation_failed",
        "invalid",
    ]]
    assert failed_payload["dropout_version"] == 1
    assert failed_payload["dropout_review_status"] == "pending"
    assert failed_payload["dropout_validation"] == "invalid"

    finished = _run_probe("finish", db_path)
    assert finished.returncode == 0, finished.stderr
    finished_payload = _payload(finished)
    assert finished_payload["calls"] == []
    assert finished_payload["status"] == "succeeded"
    assert finished_payload["review_state"] == "settled"
    assert finished_payload["review_generation"] == 2
    assert finished_payload["gate_commit_eligible"] == 2
    assert finished_payload["gate_review_required"] == 0
    assert finished_payload["history"] == [
        ["round-1", "correct", "revalidation_failed", "invalid"],
        ["round-2", "correct", "applied", "validated"],
    ]
    assert finished_payload["dropout_version"] == 2
    assert finished_payload["dropout_review_status"] == "corrected"
    assert finished_payload["dropout_validation"] == "validated"
    assert finished_payload["input_version"] == 0
    assert finished_payload["input_validation"] == "validated"
