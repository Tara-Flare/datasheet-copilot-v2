"""Tests for CSV/JSON export of committed records."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from app.agents.document_graph import run_document_task
from app.export import export_service as export_module
from app.export.export_service import ExportError, ExportService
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
from app.schemas.gate import (
    GateCounts,
    GateRecord,
    GateResult,
)
from app.schemas.parameter_workflow import ParameterVerdict
from app.schemas.repository import CommitResult
from app.schemas.validation import ValidationSummary
from app.validation.gate import evaluate_quality_gate
from app.validation.v2_validator import (
    V2Validator,
    apply_validation_result,
)


def _artifact(
    document_id="doc_export",
    *,
    value="1",
    candidate_id="c1",
    candidate_version=0,
    run_id="run-export",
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
        part_number="TPS7A02",
        page_count=1,
        sections=[section],
        tables=[table],
        source_hash=f"index-{document_id}",
    )
    store = EvidenceStore(index)
    validator = V2Validator(index, store)
    candidate = ParameterCandidate(
        parameter_name="dropout_voltage",
        raw_value=value,
        value_type="max",
        unit="V",
        test_conditions="TJ = 25°C",
        candidate_id=candidate_id,
        candidate_version=candidate_version,
        evidence_refs=[store.get("ev-t1-r0")],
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
        part_number="TPS7A02",
    )
    return verdict, gate, validator, store


def _commit(repo, verdict, gate):
    return CommitService(repo).commit(
        run_id=gate.run_id,
        document_id=gate.document_id,
        verdicts=[verdict],
        gate_result=gate,
    )


def _mixed_gate(gate):
    eligible = gate.commit_eligible[0]
    review = GateRecord(
        task_id="doc_export:input_voltage",
        parameter_name="input_voltage",
        candidate_id="c2",
        candidate_version=0,
        classification="review_required",
        reason_codes=["VALIDATION_PENDING_REVIEW"],
        validation_status="pending_review",
    )
    rejected = GateRecord(
        task_id="doc_export:output_voltage",
        parameter_name="output_voltage",
        candidate_id="c3",
        candidate_version=0,
        classification="rejected",
        reason_codes=["VALIDATION_INVALID"],
        validation_status="invalid",
    )
    return GateResult(
        run_id=gate.run_id,
        document_id=gate.document_id,
        part_number=gate.part_number,
        records=[eligible, review, rejected],
        commit_eligible=[eligible],
        review_required=[review],
        rejected=[rejected],
        counts=GateCounts(
            total=3,
            commit_eligible=1,
            review_required=1,
            rejected=1,
        ),
        reason_codes=[
            "GATE_PASSED",
            "VALIDATION_PENDING_REVIEW",
            "VALIDATION_INVALID",
        ],
    )


def test_csv_json_export_consistency_and_content(tmp_path):
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    verdict, gate, _, _ = _artifact()
    commit = _commit(repo, verdict, gate)
    service = ExportService(repo, tmp_path / "exports")
    result = service.export(commit)

    assert result.status == "exported"
    assert result.record_count == 1
    assert set(result.files) == {"csv", "json"}
    csv_path = Path(result.files["csv"])
    json_path = Path(result.files["json"])
    assert csv_path.is_file() and json_path.is_file()

    rows = list(csv.DictReader(csv_path.open(encoding="utf-8")))
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert len(rows) == 1
    assert payload["schema_version"] == "1"
    assert payload["record_count"] == 1
    assert len(payload["records"]) == 1

    row = rows[0]
    record = payload["records"][0]
    for field in (
        "record_id",
        "record_key",
        "business_key",
        "document_id",
        "part_number",
        "parameter_name",
        "raw_value",
        "value_type",
        "original_unit",
        "normalized_unit",
        "condition_hash",
        "test_conditions",
        "variant_scope",
        "source_fingerprint",
        "content_fingerprint",
        "candidate_id",
        "candidate_version",
        "record_version",
        "validation_status",
        "persistence_status",
        "run_id",
        "committed_at",
    ):
        if field in {"candidate_version", "record_version"}:
            assert int(row[field]) == record[field]
        else:
            assert row[field] == record[field]
    assert record["test_conditions"] == "TJ = 25°C"
    assert record["variant_scope"] == "*"
    assert record["record_version"] == 0
    assert record["evidence"]
    assert json.loads(row["evidence_json"]) == record["evidence"]
    assert json.loads(row["evidence_ids_json"]) == [
        item["evidence_id"] for item in record["evidence"]
    ]


def test_dry_run_writes_no_files(tmp_path):
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    verdict, gate, _, _ = _artifact()
    commit = _commit(repo, verdict, gate)
    output_dir = tmp_path / "dry"
    service = ExportService(repo, output_dir, dry_run=True)
    result = service.export(commit)

    assert result.status == "dry_run"
    assert result.dry_run is True
    assert result.record_count == 1
    assert result.files == {}
    assert not output_dir.exists()


def test_empty_export_writes_valid_empty_files(tmp_path):
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    commit = CommitResult(
        commit_id="cmt_empty",
        idempotency_key="empty",
        run_id="run-empty",
        document_id="doc_empty",
        status="no_eligible_records",
        created_at="2026-01-01T00:00:00Z",
    )
    result = ExportService(
        repo,
        tmp_path / "exports",
    ).export(commit)

    assert result.status == "empty"
    assert result.record_count == 0
    csv_rows = list(csv.DictReader(
        Path(result.files["csv"]).open(encoding="utf-8")
    ))
    payload = json.loads(
        Path(result.files["json"]).read_text(encoding="utf-8")
    )
    assert csv_rows == []
    assert payload["records"] == []
    assert payload["record_count"] == 0


def test_export_excludes_uncommitted_records(tmp_path):
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    verdict, gate, _, _ = _artifact(document_id="doc_export")
    commit = CommitService(repo).commit(
        run_id=gate.run_id,
        document_id=gate.document_id,
        verdicts=[verdict],
        gate_result=_mixed_gate(gate),
    )
    assert commit.status == "partially_committed"
    result = ExportService(repo, tmp_path / "exports").export(commit)

    assert result.record_count == 1
    assert result.records[0].parameter_name == "dropout_voltage"
    payload = json.loads(
        Path(result.files["json"]).read_text(encoding="utf-8")
    )
    assert len(payload["records"]) == 1


def test_export_uses_current_committed_version(tmp_path):
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    first_verdict, first_gate, _, _ = _artifact(value="1")
    _commit(repo, first_verdict, first_gate)

    second_verdict, second_gate, _, _ = _artifact(
        value="2",
        candidate_version=1,
        run_id="run-export-2",
    )
    second_commit = _commit(repo, second_verdict, second_gate)
    result = ExportService(repo, tmp_path / "exports").export(second_commit)

    assert result.record_count == 1
    record = result.records[0]
    assert record.raw_value == "2"
    assert record.candidate_version == 1
    assert record.record_version == 1
    assert record.persistence_status == "committed"
    assert record.evidence


def test_repeated_export_is_stable(tmp_path):
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    verdict, gate, _, _ = _artifact()
    commit = _commit(repo, verdict, gate)
    service = ExportService(repo, tmp_path / "exports")

    first = service.export(commit)
    first_csv = Path(first.files["csv"]).read_bytes()
    first_json = Path(first.files["json"]).read_bytes()
    second = service.export(commit)

    assert second.files == first.files
    assert Path(second.files["csv"]).read_bytes() == first_csv
    assert Path(second.files["json"]).read_bytes() == first_json
    assert second.record_count == first.record_count


def test_export_failure_leaves_no_partial_files_and_recovers(
    tmp_path,
    monkeypatch,
):
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    verdict, gate, _, _ = _artifact()
    commit = _commit(repo, verdict, gate)
    output_dir = tmp_path / "exports"
    service = ExportService(repo, output_dir)
    real_replace = export_module.os.replace
    fail = {"enabled": True}

    def flaky_replace(src, dst):
        if fail["enabled"]:
            raise OSError("synthetic replace failure")
        return real_replace(src, dst)

    monkeypatch.setattr(export_module.os, "replace", flaky_replace)
    with pytest.raises(ExportError) as exc:
        service.export(commit)
    assert exc.value.code == "EXPORT_WRITE_FAILED"
    assert list(output_dir.glob("*.tmp")) == []
    assert list(output_dir.glob("*.csv")) == []
    assert list(output_dir.glob("*.json")) == []

    fail["enabled"] = False
    recovered = service.export(commit)
    assert recovered.status == "exported"
    assert recovered.record_count == 1
    assert Path(recovered.files["csv"]).is_file()
    assert Path(recovered.files["json"]).is_file()


def test_formal_export_without_commit_service_is_not_success(tmp_path):
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    output_dir = tmp_path / "exports"
    export_service = ExportService(repo, output_dir)
    verdict, gate, validator, _ = _artifact(document_id="doc_no_commit")

    def runner(task):
        return verdict.model_copy(update={
            "task_id": task.task_id,
            "parameter_name": task.parameter_name,
        })

    final = run_document_task(
        None,
        validator,
        DocumentRequest(
            run_id="run-no-commit",
            document_id="doc_no_commit",
            parameter_names=["dropout_voltage"],
        ),
        parameter_runner=runner,
        export_service=export_service,
    )

    assert final.commit_result is None
    assert final.export_result is None
    assert final.export_error == "EXPORT_COMMIT_REQUIRED"
    assert final.status == "failed"
    assert "EXPORT_COMMIT_REQUIRED" in final.reason_codes
    assert not output_dir.exists()


def test_graph_keeps_commit_success_when_export_fails(tmp_path):
    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    commit_service = CommitService(repo)
    blocked = tmp_path / "blocked-export"
    blocked.write_text("not a directory", encoding="utf-8")
    export_service = ExportService(repo, blocked)
    verdict, gate, validator, _ = _artifact(document_id="doc_export_fail")

    def runner(task):
        return verdict.model_copy(update={
            "task_id": task.task_id,
            "parameter_name": task.parameter_name,
        })

    final = run_document_task(
        None,
        validator,
        DocumentRequest(
            run_id="run-export-fail",
            document_id="doc_export_fail",
            parameter_names=["dropout_voltage"],
        ),
        parameter_runner=runner,
        commit_service=commit_service,
        export_service=export_service,
    )

    assert final.commit_error is None
    assert final.commit_result is not None
    assert final.commit_result.committed_count == 1
    assert repo.count_records("doc_export_fail") == 1
    assert final.export_result is None
    assert final.export_error == "EXPORT_WRITE_FAILED"
    assert final.status == "partially_succeeded"
    assert "EXPORT_WRITE_FAILED" in final.reason_codes
