"""Tests for the SQLite business repository and commit service."""

from __future__ import annotations

import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agents.datasheet_extraction_agent import (
    AgentConfig,
    DatasheetExtractionAgent,
)
from app.agents.parameter_graph import run_parameter_state
from app.parsing.evidence_store import EvidenceStore
from app.repository.commit_service import CommitService
from app.repository.sqlite_repository import (
    RepositoryError,
    SQLiteRepository,
)
from app.schemas.candidate import ParameterCandidate
from app.schemas.document import (
    DocumentIndex,
    SectionEntry,
    TableEntry,
)
from app.schemas.gate import (
    GateCounts,
    GateRecord,
    GateResult,
)
from app.schemas.parameter_workflow import (
    ParameterTask,
    ParameterVerdict,
)
from app.schemas.validation import ValidationSummary
from app.validation.gate import evaluate_quality_gate
from app.validation.v2_validator import (
    V2Validator,
    apply_validation_result,
)


PROJECT_ROOT = Path(__file__).resolve().parents[3]
FIXTURE_ROOT = Path(os.environ.get("V2_FIXTURE_ROOT", PROJECT_ROOT))
SAVED_REPORT = FIXTURE_ROOT / "data/fixtures/tps7a02-e2e-compact.json"


def _artifact(
    document_id: str,
    *,
    value: str = "1",
    candidate_id: str = "c1",
    candidate_version: int = 0,
    run_id: str = "run-1",
    part_number: str = "TPS7A02",
    series: str = "TPS7A02",
):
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
        rows=[["dropout_voltage", "TJ = 25°C", "", value, "V"]],
        row_count=1,
        column_count=5,
        source_hash=f"table-{value}",
    )
    index = DocumentIndex(
        document_id=document_id,
        filename=f"{document_id}.pdf",
        pdf_sha256=f"pdf-{document_id}",
        part_number=part_number,
        page_count=1,
        sections=[section],
        tables=[table],
        source_hash=f"index-{document_id}",
    )
    store = EvidenceStore(index)
    validator = V2Validator(index, store)
    ref = store.get("ev-t1-r0")
    candidate = ParameterCandidate(
        parameter_name="dropout_voltage",
        raw_value=value,
        value_type="max",
        unit="V",
        test_conditions="TJ = 25°C",
        candidate_id=candidate_id,
        candidate_version=candidate_version,
        evidence_refs=[ref],
    )
    validation = validator.validate_candidate(
        candidate,
        candidate_index=1,
        expected_parameter_name="dropout_voltage",
    )
    candidate = apply_validation_result(candidate, validation)
    verdict = ParameterVerdict(
        task_id=f"{document_id}:dropout_voltage",
        parameter_name="dropout_voltage",
        task_status="succeeded",
        outcome="records_found",
        candidates=[candidate],
        validations=[validation],
        summary=ValidationSummary(total=1, validated=1),
    )
    gate = evaluate_quality_gate(
        [verdict],
        validator,
        run_id=run_id,
        document_id=document_id,
        part_number=part_number,
    )
    assert gate.counts.commit_eligible == 1
    return verdict, gate, validator


def _count(repo: SQLiteRepository, table: str) -> int:
    conn = repo.connect()
    try:
        return int(conn.execute(
            f"SELECT COUNT(*) FROM {table}"
        ).fetchone()[0])
    finally:
        conn.close()


def _mixed_gate(eligible_gate: GateResult) -> GateResult:
    eligible = eligible_gate.commit_eligible[0]
    review = GateRecord(
        task_id="doc-mixed:input_voltage",
        parameter_name="input_voltage",
        candidate_id="c2",
        candidate_version=0,
        classification="review_required",
        reason_codes=["VALIDATION_PENDING_REVIEW"],
        validation_status="pending_review",
    )
    rejected = GateRecord(
        task_id="doc-mixed:output_voltage",
        parameter_name="output_voltage",
        candidate_id="c3",
        candidate_version=0,
        classification="rejected",
        reason_codes=["VALIDATION_INVALID"],
        validation_status="invalid",
    )
    hard = GateRecord(
        task_id="doc-mixed:output_current",
        parameter_name="output_current",
        classification="hard_fail",
        reason_codes=["EVIDENCE_MISSING"],
    )
    return GateResult(
        run_id=eligible_gate.run_id,
        document_id=eligible_gate.document_id,
        part_number=eligible_gate.part_number,
        records=[eligible, review, rejected, hard],
        commit_eligible=[eligible],
        review_required=[review],
        rejected=[rejected],
        hard_fail=[hard],
        counts=GateCounts(
            total=4,
            commit_eligible=1,
            review_required=1,
            rejected=1,
            hard_fail=1,
        ),
        reason_codes=[
            "GATE_PASSED",
            "VALIDATION_PENDING_REVIEW",
            "VALIDATION_INVALID",
            "EVIDENCE_MISSING",
        ],
        has_hard_fail=True,
    )


def test_partial_commit_keeps_uncommitted_reasons(tmp_path):
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    service = CommitService(repo)
    verdict, gate, _ = _artifact("doc-mixed")
    mixed = _mixed_gate(gate)

    result = service.commit(
        run_id=gate.run_id,
        document_id="doc-mixed",
        verdicts=[verdict],
        gate_result=mixed,
    )

    assert result.status == "partially_committed"
    assert result.committed_count == 1
    assert result.skipped_count == 3
    assert repo.count_records("doc-mixed") == 1
    outcomes = {
        record.gate_classification: record
        for record in result.records
    }
    assert outcomes["commit_eligible"].outcome == "committed"
    assert outcomes["review_required"].reason_codes[0] == (
        "GATE_REVIEW_REQUIRED"
    )
    assert outcomes["rejected"].reason_codes[0] == "GATE_REJECTED"
    assert outcomes["hard_fail"].reason_codes[0] == "GATE_HARD_FAIL"
    assert _count(repo, "commit_records") == 4


def test_old_gate_result_is_not_reused(tmp_path):
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    service = CommitService(repo)
    old_verdict, old_gate, _ = _artifact("doc-old", value="1")
    service.commit(
        run_id=old_gate.run_id,
        document_id="doc-old",
        verdicts=[old_verdict],
        gate_result=old_gate,
    )

    new_verdict, new_gate, _ = _artifact(
        "doc-old",
        value="2",
        candidate_version=1,
    )
    assert new_gate.counts.commit_eligible == 1
    result = service.commit(
        run_id=old_gate.run_id,
        document_id="doc-old",
        verdicts=[new_verdict],
        gate_result=old_gate,
    )

    assert result.status == "conflict"
    assert result.records[0].outcome == "conflict"
    assert "STALE_GATE_RESULT" in result.records[0].reason_codes
    record = repo.get_record_by_business_key(
        "doc-old",
        old_gate.commit_eligible[0].business_key,
    )
    assert record is not None
    assert record.raw_value == "1"


def test_same_candidate_chain_updates_legal_version(tmp_path):
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    service = CommitService(repo)
    first_verdict, first_gate, _ = _artifact("doc-update", value="1")
    first = service.commit(
        run_id=first_gate.run_id,
        document_id="doc-update",
        verdicts=[first_verdict],
        gate_result=first_gate,
    )
    assert first.committed_count == 1

    second_verdict, second_gate, _ = _artifact(
        "doc-update",
        value="2",
        candidate_version=1,
        run_id="run-2",
    )
    second = service.commit(
        run_id=second_gate.run_id,
        document_id="doc-update",
        verdicts=[second_verdict],
        gate_result=second_gate,
    )

    assert second.status == "committed"
    assert second.version_updated_count == 1
    record = repo.get_record_by_business_key(
        "doc-update",
        second_gate.commit_eligible[0].business_key,
    )
    assert record is not None
    assert record.raw_value == "2"
    assert record.candidate_version == 1
    versions = repo.list_versions(record.record_id)
    assert [version["candidate_version"] for version in versions] == [0, 1]
    assert versions[0]["persistence_status"] == "superseded"
    assert versions[1]["persistence_status"] == "committed"
    current_evidence = repo.list_evidence(versions[1]["version_id"])
    assert len(current_evidence) == 1
    assert repo.count_records("doc-update") == 1


def test_independent_candidate_conflicts_without_overwrite(tmp_path):
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    service = CommitService(repo)
    first_verdict, first_gate, _ = _artifact("doc-conflict", value="1")
    service.commit(
        run_id=first_gate.run_id,
        document_id="doc-conflict",
        verdicts=[first_verdict],
        gate_result=first_gate,
    )

    second_verdict, second_gate, _ = _artifact(
        "doc-conflict",
        value="2",
        candidate_id="c2",
        candidate_version=1,
        run_id="run-2",
    )
    result = service.commit(
        run_id=second_gate.run_id,
        document_id="doc-conflict",
        verdicts=[second_verdict],
        gate_result=second_gate,
    )

    assert result.status == "conflict"
    assert "INDEPENDENT_CANDIDATE_CONFLICT" in (
        result.records[0].reason_codes
    )
    record = repo.get_record_by_business_key(
        "doc-conflict",
        second_gate.commit_eligible[0].business_key,
    )
    assert record is not None
    assert record.raw_value == "1"
    assert record.candidate_id == "c1"


def test_same_candidate_stale_content_conflicts(tmp_path):
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    service = CommitService(repo)
    first_verdict, first_gate, _ = _artifact(
        "doc-stale",
        value="2",
        candidate_version=1,
    )
    service.commit(
        run_id=first_gate.run_id,
        document_id="doc-stale",
        verdicts=[first_verdict],
        gate_result=first_gate,
    )

    second_verdict, second_gate, _ = _artifact(
        "doc-stale",
        value="3",
        candidate_version=1,
        run_id="run-2",
    )
    result = service.commit(
        run_id=second_gate.run_id,
        document_id="doc-stale",
        verdicts=[second_verdict],
        gate_result=second_gate,
    )

    assert result.status == "conflict"
    assert "STALE_CANDIDATE_VERSION" in result.records[0].reason_codes
    record = repo.get_record_by_business_key(
        "doc-stale",
        second_gate.commit_eligible[0].business_key,
    )
    assert record is not None
    assert record.raw_value == "2"


def test_duplicate_commit_and_restart_are_idempotent(tmp_path):
    db_path = tmp_path / "business.sqlite"
    repo = SQLiteRepository(db_path)
    repo.initialize()
    service = CommitService(repo)
    verdict, gate, _ = _artifact("doc-idem", value="1")

    first = service.commit(
        run_id=gate.run_id,
        document_id="doc-idem",
        verdicts=[verdict],
        gate_result=gate,
    )
    second = service.commit(
        run_id=gate.run_id,
        document_id="doc-idem",
        verdicts=[verdict],
        gate_result=gate,
    )

    assert first.commit_id == second.commit_id
    assert repo.count_records("doc-idem") == 1
    assert _count(repo, "commit_attempts") == 1
    assert _count(repo, "commit_records") == 1

    reopened = SQLiteRepository(db_path)
    reopened.initialize()
    third = CommitService(reopened).commit(
        run_id=gate.run_id,
        document_id="doc-idem",
        verdicts=[verdict],
        gate_result=gate,
    )
    assert third.commit_id == first.commit_id
    assert reopened.count_records("doc-idem") == 1
    assert _count(reopened, "commit_attempts") == 1


def test_different_run_same_record_is_reused(tmp_path):
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    service = CommitService(repo)
    verdict, gate, _ = _artifact("doc-run", value="1", run_id="run-1")
    first = service.commit(
        run_id="run-1",
        document_id="doc-run",
        verdicts=[verdict],
        gate_result=gate,
    )
    assert first.committed_count == 1

    second_gate = gate.model_copy(update={"run_id": "run-2"})
    second = service.commit(
        run_id="run-2",
        document_id="doc-run",
        verdicts=[verdict],
        gate_result=second_gate,
    )

    assert second.status == "already_committed"
    assert second.reused_count == 1
    assert repo.count_records("doc-run") == 1
    assert _count(repo, "commit_attempts") == 2
    assert _count(repo, "commit_records") == 2


def test_transaction_rollback_on_audit_failure(tmp_path):
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    service = CommitService(repo)
    verdict, gate, _ = _artifact("doc-rollback", value="1")

    conn = repo.connect()
    try:
        conn.execute(
            "CREATE TRIGGER block_audit BEFORE INSERT ON commit_records "
            "BEGIN SELECT RAISE(ABORT, 'blocked'); END;"
        )
    finally:
        conn.close()

    with pytest.raises(RepositoryError):
        service.commit(
            run_id=gate.run_id,
            document_id="doc-rollback",
            verdicts=[verdict],
            gate_result=gate,
        )

    assert repo.count_records("doc-rollback") == 0
    for table in (
        "parameter_record_versions",
        "parameter_record_evidence",
        "commit_attempts",
        "commit_records",
    ):
        assert _count(repo, table) == 0


def test_sqlite_concurrent_writes(tmp_path):
    db_path = tmp_path / "business.sqlite"
    repo = SQLiteRepository(db_path, busy_timeout_ms=10000)
    repo.initialize()

    def commit_one(index: int) -> str:
        document_id = f"doc-concurrent-{index}"
        verdict, gate, _ = _artifact(
            document_id,
            value="1",
            run_id=f"run-concurrent-{index}",
        )
        service = CommitService(
            SQLiteRepository(db_path, busy_timeout_ms=10000)
        )
        result = service.commit(
            run_id=gate.run_id,
            document_id=document_id,
            verdicts=[verdict],
            gate_result=gate,
        )
        return result.status

    with ThreadPoolExecutor(max_workers=4) as pool:
        statuses = list(pool.map(commit_one, range(4)))

    assert statuses == ["committed"] * 4
    assert repo.count_records() == 4
    assert _count(repo, "commit_attempts") == 4
    assert _count(repo, "commit_records") == 4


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
def test_tps7a02_14_records_commit_and_replay(tmp_path, tps7a02_tools):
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
                    "repo_search",
                    "search_tables",
                    {"query": "dropout voltage"},
                )
            ],
            finish_reason="tool_calls",
        ),
        _response(
            tool_calls=[
                _tool_call(
                    "repo_table",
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
        model="offline-repository-replay",
        config=AgentConfig(
            max_model_requests=4,
            max_tool_calls=6,
        ),
    )
    validator = V2Validator(
        tps7a02_tools.document_index,
        tps7a02_tools.evidence_store,
    )
    task = ParameterTask(
        task_id="tps7a02-dropout-repository",
        parameter_name="dropout_voltage",
        document_id=tps7a02_tools.document_index.document_id,
    )
    state = run_parameter_state(agent, validator, task)
    verdict = state["verdict"]
    document_id = state["context"]["document_id"]
    gate = evaluate_quality_gate(
        [verdict],
        validator,
        run_id="tps7a02-repository",
        document_id=document_id,
        part_number=state["context"]["part_number"],
    )
    assert gate.counts.commit_eligible == 14

    db_path = tmp_path / "business.sqlite"
    repo = SQLiteRepository(db_path)
    repo.initialize()
    service = CommitService(repo)
    first = service.commit(
        run_id=gate.run_id,
        document_id=document_id,
        verdicts=[verdict],
        gate_result=gate,
    )
    assert first.status == "committed"
    assert first.committed_count == 14
    assert first.records[0].outcome == "committed"
    assert repo.count_records(document_id) == 14
    assert _count(repo, "commit_attempts") == 1
    assert _count(repo, "commit_records") == 14

    for record in repo.list_records(document_id):
        versions = repo.list_versions(record.record_id)
        assert len(versions) == 1
        assert versions[0]["persistence_status"] == "committed"
        evidence = repo.list_evidence(versions[0]["version_id"])
        assert evidence
        assert record.business_key
        assert record.source_fingerprint
        assert record.content_fingerprint
        assert record.record_idempotency_key

    replay = service.commit(
        run_id=gate.run_id,
        document_id=document_id,
        verdicts=[verdict],
        gate_result=gate,
    )
    assert replay.commit_id == first.commit_id
    assert repo.count_records(document_id) == 14
    assert _count(repo, "commit_attempts") == 1

    second_run_gate = gate.model_copy(update={"run_id": "run-2"})
    second_run = service.commit(
        run_id="run-2",
        document_id=document_id,
        verdicts=[verdict],
        gate_result=second_run_gate,
    )
    assert second_run.status == "already_committed"
    assert second_run.reused_count == 14
    assert repo.count_records(document_id) == 14
    assert _count(repo, "commit_attempts") == 2


def test_schema_is_independent_from_checkpoint_database(tmp_path):
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    conn = repo.connect()
    try:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
    finally:
        conn.close()
    assert {
        "documents",
        "parameter_records",
        "parameter_record_versions",
        "parameter_record_evidence",
        "commit_attempts",
        "commit_records",
    }.issubset(tables)
    assert "checkpoints" not in tables
    assert "writes" not in tables


def test_document_mismatch_blocks_commit(tmp_path):
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    service = CommitService(repo)
    verdict, gate, _ = _artifact("doc-doc", value="1")

    with pytest.raises(RepositoryError) as exc:
        service.commit(
            run_id=gate.run_id,
            document_id="other-document",
            verdicts=[verdict],
            gate_result=gate,
        )
    assert exc.value.code == "COMMIT_DOCUMENT_MISMATCH"
    assert repo.count_records() == 0
    assert _count(repo, "commit_attempts") == 0


def test_incompatible_old_schema_is_explicitly_rejected(tmp_path):
    db_path = tmp_path / "old.sqlite"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "CREATE TABLE parameter_records ("
            "record_id TEXT PRIMARY KEY)"
        )
        conn.commit()
    finally:
        conn.close()

    with pytest.raises(RepositoryError) as exc:
        SQLiteRepository(db_path).initialize()
    assert exc.value.code == "REPOSITORY_SCHEMA_INCOMPATIBLE"
    assert "parameter_records" in exc.value.detail


def test_old_schema_version_is_explicitly_rejected(tmp_path):
    db_path = tmp_path / "old-version.sqlite"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "CREATE TABLE schema_metadata ("
            "key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO schema_metadata VALUES"
            "('schema_version', '0')"
        )
        conn.commit()
    finally:
        conn.close()

    with pytest.raises(RepositoryError) as exc:
        SQLiteRepository(db_path).initialize()
    assert exc.value.code == "REPOSITORY_SCHEMA_INCOMPATIBLE"
    assert "schema_version" in exc.value.detail
