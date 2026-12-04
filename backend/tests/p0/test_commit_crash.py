"""Crash recovery test: DB commit succeeds before checkpoint save."""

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
import os
import sqlite3
import sys
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver

from app.agents.document_graph import (
    build_document_graph,
    initial_document_state,
    run_document_state,
)
from app.checkpoint.serde import document_graph_serde
from app.parsing.evidence_store import EvidenceStore
from app.repository.commit_service import CommitService
from app.repository.sqlite_repository import SQLiteRepository
from app.schemas.candidate import ParameterCandidate
from app.schemas.document import (
    DocumentIndex,
    SectionEntry,
    TableEntry,
)
from app.schemas.document_workflow import DocumentRequest
from app.schemas.parameter_workflow import ParameterVerdict
from app.schemas.validation import (
    ValidationResult,
    ValidationSummary,
)
from app.validation.v2_validator import V2Validator


RUN_ID = "run-crash-commit"
DOCUMENT_ID = "doc_crash_commit"


def artifacts():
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
        rows=[["dropout_voltage", "TJ = 25°C", "", "1", "V"]],
        row_count=1,
        column_count=5,
        source_hash="table-hash",
    )
    index = DocumentIndex(
        document_id=DOCUMENT_ID,
        filename="crash.pdf",
        pdf_sha256="pdf-hash",
        part_number="TPS7A02",
        page_count=1,
        sections=[section],
        tables=[table],
        source_hash="index-hash",
    )
    store = EvidenceStore(index)
    return store, V2Validator(index, store)


def runner(task, store):
    candidate = ParameterCandidate(
        parameter_name="dropout_voltage",
        raw_value="1",
        value_type="max",
        unit="V",
        test_conditions="TJ = 25°C",
        candidate_id="c1",
        candidate_version=0,
        evidence_refs=[store.get("ev-t1-r0")],
        validation=ValidationResult(
            candidate_index=1,
            candidate_id="c1",
            candidate_version=0,
            source_document_id=DOCUMENT_ID,
            parameter_name="dropout_voltage",
            value_type="max",
            status="validated",
            raw_value="1",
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


class CrashAfterCommit:
    def __init__(self, service, marker_path):
        self.service = service
        self.marker_path = marker_path

    def commit(self, **kwargs):
        result = self.service.commit(**kwargs)
        Path(self.marker_path).write_text(result.commit_id)
        os._exit(23)


def config():
    return {"configurable": {"thread_id": RUN_ID}}


def request():
    return DocumentRequest(
        run_id=RUN_ID,
        document_id=DOCUMENT_ID,
        parameter_names=["dropout_voltage"],
    )


def main():
    mode = sys.argv[1]
    business_db = sys.argv[2]
    checkpoint_db = sys.argv[3]
    marker = sys.argv[4] if len(sys.argv) > 4 else None
    store, validator = artifacts()
    repo = SQLiteRepository(business_db)
    repo.initialize()
    service = CommitService(repo)
    cp_conn = sqlite3.connect(
        checkpoint_db,
        check_same_thread=False,
    )
    cp = SqliteSaver(cp_conn, serde=document_graph_serde())

    def task_runner(task):
        return runner(task, store)

    if mode == "crash":
        graph = build_document_graph(
            None,
            validator,
            parameter_runner=task_runner,
            commit_service=CrashAfterCommit(service, marker),
            checkpointer=cp,
        )
        graph.invoke(
            initial_document_state(request(), run_id=RUN_ID),
            config=config(),
        )
        payload = {"unexpected": True}
    elif mode == "resume":
        graph = build_document_graph(
            None,
            validator,
            parameter_runner=task_runner,
            commit_service=service,
            checkpointer=cp,
        )
        state = run_document_state(
            None,
            validator,
            request(),
            parameter_runner=task_runner,
            commit_service=service,
            checkpointer=cp,
            resume=True,
            run_id=RUN_ID,
        )
        final = state["final_verdict"]
        result = final.commit_result
        payload = {
            "trace": state["trace"],
            "commit_error": final.commit_error,
            "status": result.status if result else None,
            "commit_id": result.commit_id if result else None,
            "committed_count": (
                result.committed_count if result else 0
            ),
            "record_count": repo.count_records(DOCUMENT_ID),
            "versions": repo.list_versions(
                repo.list_records(DOCUMENT_ID)[0].record_id
            ) if repo.count_records(DOCUMENT_ID) else [],
        }
    else:
        raise SystemExit(f"unknown mode: {mode}")

    print(json.dumps(payload))
    cp_conn.close()


main()
'''


def _run_probe(mode, business_db, checkpoint_db, marker=None):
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
    args = [
        sys.executable,
        "-c",
        _PROBE,
        mode,
        str(business_db),
        str(checkpoint_db),
    ]
    if marker is not None:
        args.append(str(marker))
    return subprocess.run(
        args,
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


def test_commit_survives_crash_before_checkpoint_save(tmp_path):
    business_db = tmp_path / "business.sqlite"
    checkpoint_db = tmp_path / "checkpoint.sqlite"
    marker = tmp_path / "commit-id.txt"

    crashed = _run_probe(
        "crash",
        business_db,
        checkpoint_db,
        marker,
    )
    assert crashed.returncode == 23, crashed.stderr
    first_commit_id = marker.read_text()
    assert first_commit_id.startswith("cmt_")

    import sqlite3
    conn = sqlite3.connect(business_db)
    try:
        assert conn.execute(
            "SELECT COUNT(*) FROM parameter_records"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM commit_attempts"
        ).fetchone()[0] == 1
    finally:
        conn.close()

    resumed = _run_probe(
        "resume",
        business_db,
        checkpoint_db,
    )
    assert resumed.returncode == 0, resumed.stderr
    payload = _payload(resumed)
    assert payload["commit_error"] is None
    assert payload["commit_id"] == first_commit_id
    assert payload["status"] == "committed"
    assert payload["committed_count"] == 1
    assert payload["record_count"] == 1
    assert len(payload["versions"]) == 1
    assert payload["trace"] == [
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
