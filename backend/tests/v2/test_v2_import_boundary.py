"""Static and runtime import boundaries for the independent V2 path."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = PROJECT_ROOT / "backend"
APP_ROOT = BACKEND_ROOT / "app"
FIXTURE_ROOT = Path(os.environ.get("V2_FIXTURE_ROOT", PROJECT_ROOT))
TPS7A02_PDF = FIXTURE_ROOT / "data/samples/TPS7A02.pdf"
BOUNDARY_PROBE = Path(__file__).with_name("runtime_boundary_probe.py")
CONDITIONS = "TJ = -40°C to +85°C; 0.8 V ≤ VOUT < 1.0 V"

FORBIDDEN_V1_MODULES = {
    "app.pipeline",
    "app.main",
    "app.agents.graph",
    "app.agents.nodes",
    "app.agents.state",
    "app.agents.routers",
    "app.extraction.artifact_store",
    "app.extraction.deepseek_extractor",
    "app.extraction.evidence",
    "app.extraction.extractor",
    "app.extraction.input_mode",
    "app.extraction.logical_source",
    "app.extraction.logical_table_adapter",
    "app.extraction.prompts",
    "app.evaluation.ab_scoring",
    "app.parsers.raw_structure",
    "app.parsers.structure_recovery",
    "app.parsers.table_cache",
    "app.parsers.table_selector",
    "app.schemas.parameter",
    "app.validation.offline",
    "app.validation.recovered_evidence",
    "app.validation.recovered_integration",
    "app.validation.validator",
}

V2_RUNTIME_SOURCES = [
    "cli",
    "services",
    "budget",
    "checkpoint",
    "export",
    "repository",
    "parsing",
    "schemas",
    "skills",
    "tools",
    "validation/v2_validator.py",
    "validation/gate.py",
    "validation/rules.py",
    "validation/units.py",
    "parsers/pdf_parser.py",
    "parsers/table_parser.py",
    "agents/datasheet_extraction_agent.py",
    "agents/document_graph.py",
    "agents/document_state.py",
    "agents/parameter_graph.py",
    "agents/parameter_repair.py",
    "agents/parameter_state.py",
    "agents/parameter_status.py",
    "agents/review.py",
]


def _source_files() -> list[Path]:
    files: list[Path] = []
    for relative in V2_RUNTIME_SOURCES:
        path = APP_ROOT / relative
        if path.is_dir():
            files.extend(
                item for item in path.rglob("*.py")
                if "__pycache__" not in item.parts
            )
        elif path.is_file():
            files.append(path)
    return sorted(set(files))


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    result: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            result.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            result.add(node.module)
    return result


def test_static_v2_runtime_sources_do_not_import_v1_modules():
    violations = {}
    for path in _source_files():
        found = sorted(_imports(path) & FORBIDDEN_V1_MODULES)
        if found:
            violations[str(path.relative_to(BACKEND_ROOT))] = found
    assert violations == {}


def test_runtime_import_boundary_excludes_v1_modules():
    code = (
        "import json, sys\n"
        "import app.cli.main\n"
        "import app.services.run_service\n"
        "import app.parsing.pdf_ingest\n"
        "import app.parsers.table_parser\n"
        "import app.parsing.glyph_restoration\n"
        "print(json.dumps(sorted(\n"
        "    name for name in sys.modules if name.startswith('app.')\n"
        ")))\n"
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([
        str(BACKEND_ROOT),
        env.get("PYTHONPATH", ""),
    ])
    completed = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert completed.returncode == 0, completed.stderr
    loaded = set(json.loads(completed.stdout.strip().splitlines()[-1]))

    assert not (loaded & FORBIDDEN_V1_MODULES)
    assert "app.cli.main" in loaded
    assert "app.services.run_service" in loaded
    assert "app.parsing.docling_env" in loaded
    assert "app.parsing.normalization" in loaded
    assert "app.parsing.raw_structure" in loaded
    assert "app.parsing.glyph_restoration" in loaded


def _fake_script(path: Path) -> Path:
    candidate = {
        "raw_name": "VDO / Dropout voltage",
        "raw_value": "1050",
        "unit": "mV",
        "test_conditions": CONDITIONS,
        "evidence_ids": ["ev-t9-r18", "ev-fn-fn-p7-4"],
    }
    events = [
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
    path.write_text(json.dumps(events, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture(scope="session")
def boundary_pdf_cache(tmp_path_factory):
    return tmp_path_factory.mktemp("boundary-pdf-cache")


@pytest.mark.requires_data
def test_boundary_after_real_pdf_cold_hot_and_full_cli(
    boundary_pdf_cache,
    tmp_path,
):
    script = _fake_script(tmp_path / "boundary-fake.json")
    state_dir = tmp_path / "state"
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([
        str(BACKEND_ROOT),
        env.get("PYTHONPATH", ""),
    ])
    completed = subprocess.run(
        [
            sys.executable,
            str(BOUNDARY_PROBE),
            str(TPS7A02_PDF),
            str(boundary_pdf_cache),
            str(state_dir),
            str(script),
            "boundary-cli-run",
        ],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout.strip().splitlines()[-1])

    assert payload["cold"]["cache_status"] == "miss"
    assert payload["cold"]["cache_hit"] is False
    assert payload["hot"]["cache_status"] == "hit"
    assert payload["hot"]["cache_hit"] is True
    assert payload["cli_exit_code"] == 0
    assert payload["cli_output"]["status"] == "succeeded"
    assert payload["cli_output"]["commit"]["committed_count"] == 1
    assert payload["cli_output"]["export"]["status"] == "exported"

    loaded = set(payload["loaded_modules"])
    assert not (loaded & FORBIDDEN_V1_MODULES)
    assert "app.cli.main" in loaded
    assert "app.parsing.pdf_ingest" in loaded
    assert "app.parsing.docling_env" in loaded
    assert "app.parsing.raw_structure" in loaded
    assert "app.parsing.glyph_restoration" in loaded
