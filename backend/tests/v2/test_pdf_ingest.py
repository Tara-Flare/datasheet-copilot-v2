"""PDF ingest and PDF-backed Run Service tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest

from app.agents.datasheet_extraction_agent import AgentConfig
from app.parsing.pdf_ingest import (
    PdfIngestError,
    PdfIngestService,
)
from app.schemas.parameter_workflow import ParameterVerdict
from app.schemas.validation import ValidationSummary
from app.services.run_service import (
    RunConfig,
    RunResumeError,
    RunService,
)


PROJECT_ROOT = Path(__file__).resolve().parents[3]
FIXTURE_ROOT = Path(os.environ.get("V2_FIXTURE_ROOT", PROJECT_ROOT))
TPS7A02_PDF = FIXTURE_ROOT / "data/samples/TPS7A02.pdf"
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


def _valid_responses():
    candidate = {
        "raw_name": "VDO / Dropout voltage",
        "raw_value": "1050",
        "unit": "mV",
        "test_conditions": CONDITIONS,
        "evidence_ids": ["ev-t9-r18", "ev-fn-fn-p7-4"],
    }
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
        _response(
            content=json.dumps({
                "parameter_name": "dropout_voltage",
                "candidates": [candidate],
            }, ensure_ascii=False),
            finish_reason="stop",
        ),
    ]


class FakeParser:
    def __init__(self, *, fail=False, rows=None):
        self.fail = fail
        self.calls = 0
        self.rows = rows or [[
            "VDO | Dropout voltage",
            "TJ = 25°C",
            "",
            "",
            "10",
            "mV",
        ]]
        self.pipeline_options = SimpleNamespace(
            do_ocr=False,
            do_table_structure=True,
        )

    def parse(
        self,
        pdf_path,
        include_raw_structure=False,
        page_range=None,
    ):
        self.calls += 1
        if self.fail:
            raise RuntimeError("synthetic parser failure")
        return {
            "filename": Path(pdf_path).name,
            "table_count": 1,
            "tables": [
                {
                    "table_id": 1,
                    "page_numbers": [1],
                    "columns": [
                        "PARAMETER",
                        "TEST CONDITIONS",
                        "MIN",
                        "TYP",
                        "MAX",
                        "UNIT",
                    ],
                    "rows": self.rows,
                    "row_count": len(self.rows),
                    "column_count": 6,
                }
            ],
            "status": "parsed",
            "raw_structure": {
                "schema": "table_raw_structure/v1",
                "raw_structure_version": 1,
                "source": {
                    "pdf_filename": Path(pdf_path).name,
                },
                "table_count": 1,
                "tables": [
                    {
                        "table_id": 1,
                        "page_numbers": [1],
                        "cells": [],
                        "row_map": [],
                    }
                ],
            },
        }


def _write_pdf(path: Path, text: str) -> None:
    document = pymupdf.open()
    try:
        page = document.new_page()
        page.insert_text((72, 72), text)
        document.save(str(path))
    finally:
        document.close()


@pytest.fixture(scope="session")
def pdf_cache_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("pdf-ingest-cache")


def _config(tmp_path, cache_dir, **overrides):
    values = {
        "business_db_path": tmp_path / "business.sqlite",
        "checkpoint_db_path": tmp_path / "checkpoints.sqlite",
        "export_output_dir": tmp_path / "exports",
        "pdf_cache_dir": cache_dir,
        "model": "offline-fake",
        "agent_config": AgentConfig(
            max_model_requests=4,
            max_tool_calls=6,
        ),
    }
    values.update(overrides)
    return RunConfig(**values)


def _request(run_id: str, **overrides):
    from app.schemas.document_workflow import DocumentRequest

    return DocumentRequest(
        run_id=run_id,
        parameter_names=["dropout_voltage"],
        **overrides,
    )


@pytest.mark.requires_data
def test_pdf_ingest_real_tps7a02_cache_and_full_run(
    pdf_cache_dir,
    tmp_path,
):
    service = RunService.from_pdf(
        TPS7A02_PDF,
        _config(tmp_path, pdf_cache_dir),
        client=ScriptedClient(_valid_responses()),
    )
    assert service.pdf_ingest is not None
    assert service.pdf_ingest.cache_status == "miss"
    assert service.pdf_ingest.cache_hit is False
    assert service.pdf_ingest.parse_elapsed_ms > 0
    assert service.document_index.part_number == "TPS7A02"
    assert service.document_index.page_count == 48
    assert service.document_index.get_table(9) is not None
    assert service.document_index.pdf_ingest_version == "pdf-ingest/v1"

    status = service.start_run(_request("run-service-pdf-full"))
    assert status.status == "succeeded"
    assert status.verdict is not None
    assert status.verdict.commit_result is not None
    assert status.verdict.commit_result.committed_count == 1
    assert status.verdict.export_result is not None
    assert status.verdict.export_result.status == "exported"
    assert set(status.verdict.export_result.files) == {"csv", "json"}
    for path in status.verdict.export_result.files.values():
        assert Path(path).is_file()
    service.close()

    cached = RunService.from_pdf(
        TPS7A02_PDF,
        _config(tmp_path, pdf_cache_dir),
    )
    try:
        assert cached.pdf_ingest is not None
        assert cached.pdf_ingest.cache_status == "hit"
        assert cached.pdf_ingest.cache_hit is True
        assert cached.pdf_ingest.parse_elapsed_ms == 0.0
        assert cached.pdf_ingest.total_elapsed_ms > 0
        assert cached.document_index.document_id == (
            service.document_index.document_id
        )
        assert cached.document_index.source_hash == (
            service.document_index.source_hash
        )
    finally:
        cached.close()


def test_pdf_ingest_cache_hit_and_version_invalidation(tmp_path):
    pdf = tmp_path / "sample.pdf"
    _write_pdf(pdf, "synthetic datasheet")
    parser = FakeParser()
    service = PdfIngestService(
        cache_dir=tmp_path / "cache",
        parser_factory=lambda: parser,
    )

    first = service.ingest(pdf)
    assert first.cache_status == "miss"
    assert first.cache_hit is False
    assert parser.calls == 1

    second = service.ingest(pdf)
    assert second.cache_status == "hit"
    assert second.cache_hit is True
    assert second.parse_elapsed_ms == 0.0
    assert parser.calls == 1

    cache_path = Path(service.cache.cache_dir) / first.cache_key
    payload = json.loads(cache_path.read_text(encoding="utf-8"))
    payload["cache_version"] = "pdf-ingest/stale"
    cache_path.write_text(json.dumps(payload), encoding="utf-8")

    invalidated = service.ingest(pdf)
    assert invalidated.cache_status == "invalidated"
    assert invalidated.cache_invalidation_reason == (
        "CACHE_VERSION_MISMATCH"
    )
    assert invalidated.cache_hit is False
    assert parser.calls == 2


def test_pdf_ingest_corrupt_cache_is_not_used(tmp_path):
    pdf = tmp_path / "sample.pdf"
    _write_pdf(pdf, "synthetic datasheet")
    parser = FakeParser()
    service = PdfIngestService(
        cache_dir=tmp_path / "cache",
        parser_factory=lambda: parser,
    )

    first = service.ingest(pdf)
    cache_path = Path(service.cache.cache_dir) / first.cache_key
    cache_path.write_text("{this is not json", encoding="utf-8")

    second = service.ingest(pdf)
    assert second.cache_status == "invalidated"
    assert second.cache_invalidation_reason == "CACHE_CORRUPT"
    assert parser.calls == 2


def test_pdf_ingest_cache_is_content_based_not_filename(tmp_path):
    same_name_a = tmp_path / "a" / "datasheet.pdf"
    same_name_b = tmp_path / "b" / "datasheet.pdf"
    same_name_a.parent.mkdir()
    same_name_b.parent.mkdir()
    _write_pdf(same_name_a, "document A")
    _write_pdf(same_name_b, "document B")
    parser = FakeParser()
    service = PdfIngestService(
        cache_dir=tmp_path / "cache",
        parser_factory=lambda: parser,
    )

    first = service.ingest(same_name_a)
    second = service.ingest(same_name_b)
    again = service.ingest(same_name_a)

    assert first.cache_key != second.cache_key
    assert first.pdf_sha256 != second.pdf_sha256
    assert first.cache_status == "miss"
    assert second.cache_status == "miss"
    assert again.cache_status == "hit"
    assert parser.calls == 2


def test_pdf_ingest_rejects_invalid_pdf(tmp_path):
    missing = tmp_path / "missing.pdf"
    with pytest.raises(PdfIngestError) as exc:
        PdfIngestService().ingest(missing)
    assert exc.value.code == "PDF_NOT_FOUND"

    non_pdf = tmp_path / "not.pdf"
    non_pdf.write_text("hello", encoding="utf-8")
    with pytest.raises(PdfIngestError) as exc:
        PdfIngestService().ingest(non_pdf)
    assert exc.value.code == "PDF_INVALID"

    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"%PDF-1.4\nnot a real pdf")
    with pytest.raises(PdfIngestError) as exc:
        PdfIngestService().ingest(broken)
    assert exc.value.code == "PDF_INVALID"


def test_pdf_parse_failure_does_not_fall_back_to_stale_cache(tmp_path):
    pdf = tmp_path / "sample.pdf"
    _write_pdf(pdf, "synthetic datasheet")
    parser = FakeParser()
    service = PdfIngestService(
        cache_dir=tmp_path / "cache",
        parser_factory=lambda: parser,
    )
    first = service.ingest(pdf)

    cache_path = Path(service.cache.cache_dir) / first.cache_key
    payload = json.loads(cache_path.read_text(encoding="utf-8"))
    payload["cache_version"] = "pdf-ingest/stale"
    cache_path.write_text(json.dumps(payload), encoding="utf-8")

    failing = PdfIngestService(
        cache_dir=tmp_path / "cache",
        parser_factory=lambda: FakeParser(fail=True),
    )
    with pytest.raises(PdfIngestError) as exc:
        failing.ingest(pdf)
    assert exc.value.code == "PDF_PARSE_FAILED"


def test_pdf_run_shares_one_read_only_index_across_six_tasks(tmp_path):
    from app.schemas.document_workflow import DocumentRequest

    pdf = tmp_path / "sample.pdf"
    _write_pdf(pdf, "synthetic datasheet")
    captured: list[int] = []

    def runner(task):
        captured.append(id(service.document_index))
        return ParameterVerdict(
            task_id=task.task_id,
            parameter_name=task.parameter_name,
            task_status="failed",
            outcome="system_failed",
            summary=ValidationSummary(),
        )

    service = RunService.from_pdf(
        pdf,
        _config(tmp_path, tmp_path / "cache"),
        pdf_ingest_service=PdfIngestService(
            cache_dir=tmp_path / "cache",
            parser_factory=lambda: FakeParser(),
        ),
        parameter_runner=runner,
    )
    try:
        assert service.pdf_ingest is not None
        assert service.pdf_ingest.index is service.document_index
        status = service.start_run(DocumentRequest(
            run_id="run-service-pdf-six",
        ))
        assert len(captured) == 6
        assert set(captured) == {id(service.document_index)}
        assert status.verdict is not None
        assert len(status.verdict.verdicts) == 6
    finally:
        service.close()


def test_pdf_resume_rejects_parse_version_mismatch(tmp_path):
    from app.agents.document_graph import build_document_graph
    from app.validation.v2_validator import V2Validator

    pdf = tmp_path / "sample.pdf"
    _write_pdf(pdf, "synthetic datasheet")
    cache_dir = tmp_path / "cache"
    parser = FakeParser()
    config = _config(
        tmp_path,
        cache_dir,
        interrupt_before=("collect",),
    )

    def runner(task):
        return ParameterVerdict(
            task_id=task.task_id,
            parameter_name=task.parameter_name,
            task_status="failed",
            outcome="system_failed",
            summary=ValidationSummary(),
        )

    service = RunService.from_pdf(
        pdf,
        config,
        pdf_ingest_service=PdfIngestService(
            cache_dir=cache_dir,
            parser_factory=lambda: parser,
        ),
        parameter_runner=runner,
    )
    service.start_run(_request("run-service-pdf-version"))

    index = service.document_index
    validator = V2Validator(
        index,
        service.evidence_store,
        skill=service.skill,
    )
    graph = build_document_graph(
        None,
        validator,
        parameter_runner=runner,
        checkpointer=service.checkpointer,
    )
    thread = {"configurable": {"thread_id": "run-service-pdf-version"}}
    values = graph.get_state(thread).values
    graph.update_state(thread, {
        "context": {
            **values["context"],
            "pdf_ingest_version": "pdf-ingest/old",
        },
    })
    service.close()

    resume = RunService.from_pdf(
        pdf,
        _config(tmp_path, cache_dir),
        pdf_ingest_service=PdfIngestService(
            cache_dir=cache_dir,
            parser_factory=lambda: parser,
        ),
        client=SimpleNamespace(),
    )
    try:
        with pytest.raises(RunResumeError) as exc:
            resume.resume_run("run-service-pdf-version")
        assert exc.value.code == "RUN_PARSE_VERSION_MISMATCH"
    finally:
        resume.close()


@pytest.mark.requires_data
def test_pdf_cross_process_resume(pdf_cache_dir, tmp_path):
    service = RunService.from_pdf(
        TPS7A02_PDF,
        _config(
            tmp_path,
            pdf_cache_dir,
            interrupt_before=("collect",),
        ),
        client=ScriptedClient(_valid_responses()),
    )
    try:
        status = service.start_run(_request(RUN_ID))
        assert status.next_nodes == ["collect"]
        assert status.verdict is None
    finally:
        service.close()

    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([
        str(PROJECT_ROOT / "backend"),
        env.get("PYTHONPATH", ""),
    ])
    completed = subprocess.run(
        [
            sys.executable,
            str(PROBE),
            "pdf_resume",
            str(tmp_path),
            str(pdf_cache_dir),
        ],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=240,
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout.strip().splitlines()[-1])

    assert payload["run_id"] == RUN_ID
    assert payload["status"] == "succeeded"
    assert payload["cache_hit"] is True
    assert payload["cache_status"] == "hit"
    assert payload["parse_elapsed_ms"] == 0.0
    assert payload["committed_count"] == 1
    assert payload["records"] == 1
    assert payload["export_status"] == "exported"
    assert payload["export_files"] == ["csv", "json"]
    assert payload["budget_model_requests"] == 3
    assert payload["budget_tool_calls"] == 3
    assert payload["budget_tokens"] == 45
