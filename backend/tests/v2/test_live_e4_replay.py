"""Offline E4 replay through Repair, Gate, Commit and Export.

The fixture is derived from the saved E4 live-run Candidate drafts. Dropout
uses the pre-repair original drafts so condition fidelity is exercised.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from app.agents.parameter_graph import run_parameter_state
from app.export.export_service import ExportService
from app.repository.commit_service import CommitService
from app.repository.sqlite_repository import SQLiteRepository
from app.schemas.candidate import AgentResult, ParameterCandidate
from app.schemas.document_workflow import DocumentRequest
from app.schemas.parameter_workflow import ParameterTask
from app.validation.v2_validator import V2Validator
from app.agents.document_graph import run_document_task


pytestmark = pytest.mark.requires_data

FIXTURE = Path(__file__).with_name("fixtures") / "live_e4_candidates.json"
PARAMETERS = [
    "input_voltage",
    "output_voltage",
    "output_current",
    "quiescent_current",
    "dropout_voltage",
    "shutdown_current",
]


class MultiStubAgent:
    def __init__(self, results):
        self.results = results

    def run(self, parameter_name):
        return self.results[parameter_name]


def _candidate(store, entry):
    return ParameterCandidate(
        parameter_name=entry["parameter_name"],
        raw_value=entry["raw_value"],
        value_type=entry.get("value_type"),
        unit=entry.get("unit"),
        test_conditions=entry.get("test_conditions"),
        evidence_refs=[
            store.get(evidence_id)
            for evidence_id in entry["evidence_ids"]
        ],
    )


def _agent_result(parameter_name, candidates):
    return AgentResult(
        status="CANDIDATE_READY",
        parameter_name=parameter_name,
        candidates=candidates,
    )


def test_e4_offline_replay_repairs_commits_and_exports(
    tmp_path,
    tps7a02_tools,
):
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    store = tps7a02_tools.evidence_store
    index = tps7a02_tools.document_index
    validator = V2Validator(index, store)

    entries_by_parameter = {
        parameter: [
            entry
            for entry in data["final"]
            if entry["parameter_name"] == parameter
        ]
        for parameter in PARAMETERS
    }
    entries_by_parameter["dropout_voltage"] = data["originals"][
        "dropout_voltage"
    ]
    assert sum(
        len(entries) for entries in entries_by_parameter.values()
    ) == 24

    results = {}
    verdicts = {}
    for parameter in PARAMETERS:
        candidates = [
            _candidate(store, entry)
            for entry in entries_by_parameter[parameter]
        ]
        results[parameter] = _agent_result(parameter, candidates)
        task = ParameterTask(
            task_id=f"{index.document_id}:{parameter}",
            parameter_name=parameter,
            document_id=index.document_id,
        )
        state = run_parameter_state(
            MultiStubAgent(results),
            validator,
            task,
            tools=tps7a02_tools,
        )
        verdict = state["verdict"]
        verdicts[parameter] = verdict
        assert verdict.summary.total == len(candidates)
        assert verdict.summary.validated == len(candidates), (
            parameter,
            verdict.summary,
            verdict.reason_codes,
        )
        assert all(
            str(candidate.test_conditions or "").strip()
            for candidate in verdict.candidates
        )

    dropout = verdicts["dropout_voltage"]
    assert dropout.repair_rounds == 1
    assert dropout.repair_actions_used == 14
    assert all(
        "IOUT = 200 mA" in (candidate.test_conditions or "")
        for candidate in dropout.candidates
    )
    assert all(
        "ev-fn-fn-p7-4" in {
            ref.evidence_id for ref in candidate.evidence_refs
        }
        for candidate in dropout.candidates
    )

    for parameter in (
        "input_voltage",
        "output_voltage",
        "output_current",
    ):
        verdict = verdicts[parameter]
        assert verdict.repair_rounds == 1
        assert verdict.repair_actions_used == len(
            entries_by_parameter[parameter]
        )
        assert all(
            "over operating junction temperature range"
            in (candidate.test_conditions or "")
            for candidate in verdict.candidates
        )

    repo = SQLiteRepository(tmp_path / "business.sqlite")
    repo.initialize()
    commit_service = CommitService(repo)
    export_service = ExportService(repo, tmp_path / "exports")

    def runner(parameter_task):
        verdict = verdicts[parameter_task.parameter_name]
        return verdict.model_copy(update={
            "task_id": parameter_task.task_id,
            "parameter_name": parameter_task.parameter_name,
        })

    final = run_document_task(
        None,
        validator,
        DocumentRequest(
            run_id="e4-offline-replay",
            document_id=index.document_id,
            parameter_names=PARAMETERS,
        ),
        parameter_runner=runner,
        commit_service=commit_service,
        export_service=export_service,
    )

    assert final.commit_result is not None
    assert final.commit_result.status == "committed"
    assert final.commit_result.committed_count == 24
    assert final.commit_result.skipped_count == 0
    assert final.export_result is not None
    assert final.export_result.record_count == 24

    records = repo.list_records(index.document_id)
    assert len(records) == 24
    assert all(record.test_conditions.strip() for record in records)
    dropout_records = [
        record for record in records
        if record.parameter_name == "dropout_voltage"
    ]
    assert len(dropout_records) == 14
    assert all(
        "IOUT = 200 mA" in record.test_conditions
        for record in dropout_records
    )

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
    assert len(csv_rows) == 24
    assert len(json_payload["records"]) == 24
    assert all(row["test_conditions"].strip() for row in csv_rows)

    exported_dropout = [
        record for record in json_payload["records"]
        if record["parameter_name"] == "dropout_voltage"
    ]
    assert len(exported_dropout) == 14
    assert all(
        "IOUT = 200 mA" in record["test_conditions"]
        for record in exported_dropout
    )
    assert all(
        "ev-fn-fn-p7-4" in {
            item["evidence_id"] for item in record["evidence"]
        }
        for record in exported_dropout
    )
