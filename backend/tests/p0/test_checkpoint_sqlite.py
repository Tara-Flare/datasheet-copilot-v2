"""SQLite Checkpointer technical validation for the Document Graph.

These tests require the official ``langgraph-checkpoint-sqlite`` package.
They are skipped when the package is not installed in the active environment.
"""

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

from langgraph.checkpoint.sqlite import SqliteSaver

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


RUN_ID = "run-sqlite-restart"


def artifacts():
    index = DocumentIndex(
        document_id="doc_cp",
        filename="checkpoint.pdf",
        pdf_sha256="pdf-hash",
        page_count=1,
        tables=[TableEntry(
            table_id=1,
            page_numbers=[1],
            columns=["PARAMETER", "MIN", "MAX", "UNIT"],
            rows=[["VDO", "", "1", "V"]],
            row_count=1,
            column_count=4,
            source_hash="table-hash",
        )],
        source_hash="index-hash",
    )
    store = EvidenceStore(index)
    return index, store, V2Validator(index, store)


def verdict(task, store):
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


def make_saver(db_path):
    conn = sqlite3.connect(db_path, check_same_thread=False)
    return conn, SqliteSaver(conn, serde=document_graph_serde())


def config():
    return {
        "configurable": {"thread_id": RUN_ID},
        "max_concurrency": 6,
    }


def make_runner(store, marker=None):
    calls = []

    def runner(task):
        calls.append(task.task_id)
        if marker is not None:
            with open(marker, "a", encoding="utf-8") as handle:
                handle.write(task.task_id + "\n")
            os._exit(23)
        return verdict(task, store)

    return runner, calls


def request():
    return DocumentRequest(
        run_id=RUN_ID,
        document_id="doc_cp",
    )


def main():
    mode = sys.argv[1]
    db_path = sys.argv[2]
    marker = sys.argv[3] if len(sys.argv) > 3 else None
    index, store, validator = artifacts()
    conn, saver = make_saver(db_path)

    if mode == "first":
        runner, calls = make_runner(store)
        graph = build_document_graph(
            None,
            validator,
            parameter_runner=runner,
            checkpointer=saver,
            interrupt_before=["collect"],
        )
        graph.invoke(
            initial_document_state(request(), run_id=RUN_ID),
            config=config(),
        )
        snapshot = graph.get_state(config())
        payload = {
            "calls": calls,
            "next": list(snapshot.next),
            "verdicts": len(snapshot.values.get("verdicts") or {}),
            "checkpoint_ns": (
                snapshot.config["configurable"].get(
                    "checkpoint_ns", ""
                )
            ),
        }
    elif mode == "second":
        runner, calls = make_runner(store)
        graph = build_document_graph(
            None,
            validator,
            parameter_runner=runner,
            checkpointer=saver,
        )
        state = run_document_state(
            None,
            validator,
            request(),
            parameter_runner=runner,
            checkpointer=saver,
            resume=True,
        )
        final = state["final_verdict"]
        evidence = final.verdicts[0].candidates[0].evidence_refs[0]
        payload = {
            "calls": calls,
            "status": final.status,
            "run_id": final.run_id,
            "verdicts": len(final.verdicts),
            "evidence_id": evidence.evidence_id,
            "source_hash": evidence.source_hash,
            "store_hash_matches": (
                store.get(evidence.evidence_id).source_hash
                == evidence.source_hash
            ),
        }
    elif mode == "crash":
        runner, calls = make_runner(store, marker=marker)
        graph = build_document_graph(
            None,
            validator,
            parameter_runner=runner,
            checkpointer=saver,
        )
        graph.invoke(
            initial_document_state(request(), run_id=RUN_ID),
            config=config(),
        )
        payload = {"unexpected": True}
    elif mode == "resume_after_crash":
        runner, calls = make_runner(store)
        graph = build_document_graph(
            None,
            validator,
            parameter_runner=runner,
            checkpointer=saver,
        )
        state = run_document_state(
            None,
            validator,
            request(),
            parameter_runner=runner,
            checkpointer=saver,
            resume=True,
        )
        final = state["final_verdict"]
        payload = {
            "calls": calls,
            "status": final.status,
            "verdicts": len(final.verdicts),
        }
    else:
        raise SystemExit(f"unknown mode: {mode}")

    print(json.dumps(payload))
    conn.close()


main()
'''


def _run_probe(mode: str, db_path: Path, marker: Path | None = None):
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
        str(db_path),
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


def test_sqlite_checkpoint_survives_process_restart(tmp_path):
    db_path = tmp_path / "checkpoints.sqlite"

    first = _run_probe("first", db_path)
    assert first.returncode == 0, first.stderr
    first_payload = _payload(first)
    assert first_payload["next"] == ["collect"]
    assert first_payload["verdicts"] == 6
    assert len(first_payload["calls"]) == 6
    assert first_payload["checkpoint_ns"] == ""
    assert db_path.is_file()
    assert db_path.stat().st_size > 0

    second = _run_probe("second", db_path)
    assert second.returncode == 0, second.stderr
    second_payload = _payload(second)

    assert second_payload["calls"] == []
    assert second_payload["status"] == "succeeded"
    assert second_payload["run_id"] == "run-sqlite-restart"
    assert second_payload["verdicts"] == 6
    assert second_payload["evidence_id"] == "ev-t1-r0"
    assert second_payload["store_hash_matches"] is True


def test_sqlite_crash_during_worker_replays_parameter_tasks(tmp_path):
    db_path = tmp_path / "crash.sqlite"
    marker = tmp_path / "crash-marker.txt"

    first = _run_probe("crash", db_path, marker)
    assert first.returncode == 23, first.stderr
    markers = marker.read_text(encoding="utf-8").splitlines()
    assert 1 <= len(markers) <= 6
    assert set(markers).issubset({
        f"doc_cp:{name}" for name in (
            "input_voltage",
            "output_voltage",
            "output_current",
            "quiescent_current",
            "dropout_voltage",
            "shutdown_current",
        )
    })

    second = _run_probe("resume_after_crash", db_path)
    assert second.returncode == 0, second.stderr
    payload = _payload(second)

    # No Parameter Graph internal checkpoint exists. The crashed
    # run_parameter branch is replayed together with the remaining branches.
    assert len(payload["calls"]) == 6
    assert len(set(payload["calls"])) == 6
    assert payload["status"] == "succeeded"
    assert payload["verdicts"] == 6
