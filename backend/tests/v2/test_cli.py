"""CLI tests using the real TPS7A02 PDF and an explicit fake client."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.repository.sqlite_repository import SQLiteRepository


PROJECT_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = PROJECT_ROOT / "backend"
FIXTURE_ROOT = Path(os.environ.get("V2_FIXTURE_ROOT", PROJECT_ROOT))
TPS7A02_PDF = FIXTURE_ROOT / "data/samples/TPS7A02.pdf"
CONDITIONS = "TJ = -40°C to +85°C; 0.8 V ≤ VOUT < 1.0 V"


def _run_cli(*args, env=None, timeout=300):
    full_env = os.environ.copy()
    full_env["PYTHONPATH"] = os.pathsep.join([
        str(BACKEND_ROOT),
        full_env.get("PYTHONPATH", ""),
    ])
    if env:
        full_env.update(env)
    return subprocess.run(
        [sys.executable, "-m", "app.cli", *args],
        cwd=str(PROJECT_ROOT),
        env=full_env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _payload(completed):
    try:
        return json.loads(completed.stdout)
    except ValueError:
        raise AssertionError(
            f"invalid JSON output\nstdout={completed.stdout}\n"
            f"stderr={completed.stderr}"
        )


def _write_script(path: Path, events) -> Path:
    path.write_text(
        json.dumps(events, ensure_ascii=False),
        encoding="utf-8",
    )
    return path


def _valid_events(test_conditions=CONDITIONS):
    candidate = {
        "raw_name": "VDO / Dropout voltage",
        "raw_value": "1050",
        "unit": "mV",
        "evidence_ids": ["ev-t9-r18", "ev-fn-fn-p7-4"],
    }
    if test_conditions is not None:
        candidate["test_conditions"] = test_conditions
    return [
        {
            "tool_calls": [{
                "id": "call-search",
                "name": "search_tables",
                "arguments": {"query": "dropout voltage"},
            }],
            "finish_reason": "tool_calls",
        },
        {
            "tool_calls": [
                {
                    "id": "call-table",
                    "name": "read_table",
                    "arguments": {"table_id": 9, "row_indices": [18]},
                },
                {
                    "id": "call-notes",
                    "name": "read_footnotes",
                    "arguments": {"table_id": 9},
                },
            ],
            "finish_reason": "tool_calls",
        },
        {
            "content": json.dumps({
                "parameter_name": "dropout_voltage",
                "candidates": [candidate],
            }, ensure_ascii=False),
            "finish_reason": "stop",
        },
    ]


@pytest.fixture(scope="session")
def cli_cache_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("cli-pdf-cache")


@pytest.mark.requires_data
def test_cli_full_run_status_and_outputs(cli_cache_dir, tmp_path):
    script = _write_script(
        tmp_path / "valid.json",
        _valid_events(),
    )
    state = tmp_path / "state"
    run = _run_cli(
        "run",
        "--pdf", str(TPS7A02_PDF),
        "--parameter", "dropout_voltage",
        "--fake-client",
        "--fake-client-script", str(script),
        "--state-dir", str(state),
        "--cache-dir", str(cli_cache_dir),
        "--run-id", "cli-full",
        "--max-parallel-workers", "1",
        "--json",
    )
    assert run.returncode == 0, run.stderr
    payload = _payload(run)
    assert payload["status"] == "succeeded"
    assert payload["run_id"] == "cli-full"
    assert len(payload["parameters"]) == 1
    assert payload["parameters"][0]["validated"] == 1
    assert payload["commit"]["committed_count"] == 1
    assert payload["export"]["status"] == "exported"
    assert set(payload["export"]["files"]) == {"csv", "json"}
    assert payload["budget"]["model_requests"] == 3
    for path in payload["export"]["files"].values():
        assert Path(path).is_file()

    repository = SQLiteRepository(state / "business.sqlite")
    records = repository.list_records()
    assert len(records) == 1
    assert records[0].parameter_name == "dropout_voltage"

    status = _run_cli(
        "status",
        "--run-id", "cli-full",
        "--state-dir", str(state),
        "--json",
    )
    assert status.returncode == 0, status.stderr
    persisted = _payload(status)
    assert persisted["status"] == "succeeded"
    assert persisted["commit"]["committed_count"] == 1
    assert persisted["pdf_ingest"]["cache_hit"] is True


@pytest.mark.requires_data
def test_cli_review_flow(cli_cache_dir, tmp_path):
    script = _write_script(
        tmp_path / "review.json",
        _valid_events(test_conditions=None),
    )
    state = tmp_path / "state"
    run = _run_cli(
        "run",
        "--pdf", str(TPS7A02_PDF),
        "--parameter", "dropout_voltage",
        "--fake-client",
        "--fake-client-script", str(script),
        "--state-dir", str(state),
        "--cache-dir", str(cli_cache_dir),
        "--run-id", "cli-review",
        "--max-parallel-workers", "1",
        "--max-model-requests", "4",
        "--max-tool-calls", "6",
        "--max-repair-rounds", "0",
        "--json",
    )
    assert run.returncode == 3, run.stdout + run.stderr
    waiting = _payload(run)
    assert waiting["status"] == "awaiting_review"
    assert waiting["review_required"] is True
    assert len(waiting["review_batch"]) == 1

    reviewed = _run_cli(
        "review",
        "--run-id", "cli-review",
        "--state-dir", str(state),
        "--action", "correct",
        "--conditions", CONDITIONS,
        "--json",
    )
    assert reviewed.returncode == 0, reviewed.stdout + reviewed.stderr
    payload = _payload(reviewed)
    assert payload["status"] == "succeeded"
    assert payload["commit"]["committed_count"] == 1
    assert payload["export"]["status"] == "exported"

    status = _run_cli(
        "status",
        "--run-id", "cli-review",
        "--state-dir", str(state),
        "--json",
    )
    assert status.returncode == 0, status.stderr
    persisted = _payload(status)
    assert persisted["review_state"] == "settled"
    assert persisted["review_batch"] == []


@pytest.mark.requires_data
def test_cli_cross_process_resume(cli_cache_dir, tmp_path):
    script = _write_script(
        tmp_path / "resume.json",
        _valid_events(),
    )
    state = tmp_path / "state"
    initial = _run_cli(
        "run",
        "--pdf", str(TPS7A02_PDF),
        "--parameter", "dropout_voltage",
        "--fake-client",
        "--fake-client-script", str(script),
        "--state-dir", str(state),
        "--cache-dir", str(cli_cache_dir),
        "--run-id", "cli-resume",
        "--max-parallel-workers", "1",
        "--interrupt-before", "collect",
        "--json",
    )
    assert initial.returncode == 4, initial.stdout + initial.stderr
    assert _payload(initial)["status"] == "running"

    resumed = _run_cli(
        "resume",
        "--run-id", "cli-resume",
        "--state-dir", str(state),
        "--json",
    )
    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    payload = _payload(resumed)
    assert payload["status"] == "succeeded"
    assert payload["commit"]["committed_count"] == 1
    assert payload["export"]["status"] == "exported"


@pytest.mark.requires_data
def test_cli_explicit_configuration_errors(tmp_path):
    state = tmp_path / "state"

    no_mode = _run_cli(
        "run",
        "--pdf", str(TPS7A02_PDF),
        "--state-dir", str(state),
        "--run-id", "cli-no-mode",
        "--json",
    )
    assert no_mode.returncode == 1
    assert _payload(no_mode)["error"]["code"] == "MODEL_CONFIG_MISSING"

    no_script = _run_cli(
        "run",
        "--pdf", str(TPS7A02_PDF),
        "--fake-client",
        "--state-dir", str(state),
        "--run-id", "cli-no-script",
        "--json",
    )
    assert no_script.returncode == 1
    assert _payload(no_script)["error"]["code"] == (
        "FAKE_CLIENT_SCRIPT_REQUIRED"
    )

    no_model = _run_cli(
        "run",
        "--pdf", str(TPS7A02_PDF),
        "--confirm-live",
        "--state-dir", str(state),
        "--run-id", "cli-no-model",
        "--json",
        env={"LLM_MODEL": "", "LLM_API_KEY": ""},
    )
    assert no_model.returncode == 1
    assert _payload(no_model)["error"]["code"] == "MODEL_CONFIG_MISSING"

    no_key = _run_cli(
        "run",
        "--pdf", str(TPS7A02_PDF),
        "--confirm-live",
        "--model", "offline-model",
        "--state-dir", str(state),
        "--run-id", "cli-no-key",
        "--json",
        env={"LLM_API_KEY": ""},
    )
    assert no_key.returncode == 1
    assert _payload(no_key)["error"]["code"] == (
        "MODEL_CREDENTIALS_MISSING"
    )


def test_cli_unknown_status_is_explicit(tmp_path):
    status = _run_cli(
        "status",
        "--run-id", "missing-run",
        "--state-dir", str(tmp_path / "state"),
        "--json",
    )
    assert status.returncode == 1
    assert _payload(status)["error"]["code"] == "RUN_CONFIG_NOT_FOUND"
