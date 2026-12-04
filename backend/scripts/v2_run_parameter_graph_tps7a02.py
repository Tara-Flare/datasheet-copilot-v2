"""Offline LangGraph replay of the saved TPS7A02 real E2E result."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_ROOT = Path(os.environ.get("V2_FIXTURE_ROOT", PROJECT_ROOT))
BACKEND_ROOT = PROJECT_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.agents.datasheet_extraction_agent import (  # noqa: E402
    AgentConfig,
    DatasheetExtractionAgent,
)
from app.agents.parameter_graph import run_parameter_state  # noqa: E402
from app.parsing.document_index import build_index_and_evidence  # noqa: E402
from app.schemas.parameter_workflow import ParameterTask  # noqa: E402
from app.tools.datasheet import DatasheetTools  # noqa: E402
from app.validation.v2_validator import V2Validator  # noqa: E402


DEFAULT_PDF = FIXTURE_ROOT / "data/samples/TPS7A02.pdf"
DEFAULT_RAW = FIXTURE_ROOT / "data/outputs/TPS7A02.raw_structure.v1.json"
DEFAULT_CACHE_DIR = FIXTURE_ROOT / "data/cache/docling"
DEFAULT_CACHE_FILE = DEFAULT_CACHE_DIR / "ed213c153f1db84762558fcac2ff9752e322151a1d44672cf554988b860cebc8_ed052c50f04757b3693fd3df7e5f7c9df6d0692512c6c93cd1031234e930e6d5.json"
DEFAULT_REPORT = FIXTURE_ROOT / "data/fixtures/tps7a02-e2e-compact.json"


class ReplayError(RuntimeError):
    pass


class ReplayCompletions:
    def __init__(self, responses):
        self.responses = list(responses)

    def create(self, **kwargs):
        if not self.responses:
            raise ReplayError("no scripted response left")
        return self.responses.pop(0)


class ReplayClient:
    def __init__(self, responses):
        self.chat = SimpleNamespace(
            completions=ReplayCompletions(responses)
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


def _resolve_cache_file() -> Path:
    override = os.getenv("V2_DOCLING_CACHE_PATH")
    path = Path(override) if override else DEFAULT_CACHE_FILE
    if not path.is_file():
        raise ReplayError(
            f"required cached table json not found: {path}"
        )
    return path


def _load_tools():
    for path in (DEFAULT_PDF, DEFAULT_RAW):
        if not path.is_file():
            raise ReplayError(f"missing artifact: {path}")

    raw_structure = json.loads(
        DEFAULT_RAW.read_text(encoding="utf-8")
    )
    tables = json.loads(
        _resolve_cache_file().read_text(encoding="utf-8")
    )["tables"]
    index, store = build_index_and_evidence(
        DEFAULT_PDF,
        tables=tables,
        raw_structure=raw_structure,
    )
    return DatasheetTools(index, store)


def _row_indices(report: dict) -> list[int]:
    for entry in report.get("tool_trace", []):
        if entry.get("tool_name") != "read_table":
            continue
        indices = (entry.get("arguments") or {}).get(
            "row_indices"
        )
        if isinstance(indices, list) and indices:
            return [int(index) for index in indices]
    return [13, *range(18, 31), 32]


def _run(report_path: Path) -> dict:
    if not report_path.is_file():
        raise ReplayError(
            f"saved E2E report not found: {report_path}"
        )

    report = json.loads(
        report_path.read_text(encoding="utf-8")
    )
    final_response = report.get("final_response")
    if not isinstance(final_response, str) or not final_response.strip():
        raise ReplayError("saved report has no final_response")

    tools = _load_tools()
    client = ReplayClient([
        _response(
            tool_calls=[
                _tool_call(
                    "graph_search",
                    "search_tables",
                    {"query": "dropout voltage"},
                )
            ],
            finish_reason="tool_calls",
        ),
        _response(
            tool_calls=[
                _tool_call(
                    "graph_table",
                    "read_table",
                    {
                        "table_id": 9,
                        "row_indices": _row_indices(report),
                    },
                )
            ],
            finish_reason="tool_calls",
        ),
        _response(content=final_response, finish_reason="stop"),
    ])
    agent = DatasheetExtractionAgent(
        client,
        tools,
        model="offline-graph-replay",
        config=AgentConfig(
            max_model_requests=4,
            max_tool_calls=6,
        ),
    )
    validator = V2Validator(
        tools.document_index,
        tools.evidence_store,
    )
    task = ParameterTask(
        task_id="tps7a02-dropout",
        parameter_name="dropout_voltage",
        document_id=tools.document_index.document_id,
    )

    state = run_parameter_state(agent, validator, task)
    verdict = state["verdict"]
    agent_result = state.get("agent_result")

    return {
        "task": task.model_dump(),
        "path": state.get("trace", []),
        "context": state.get("context", {}),
        "agent_status": (
            agent_result.status
            if agent_result is not None
            else None
        ),
        "route": state.get("route"),
        "task_status": verdict.task_status,
        "outcome": verdict.outcome,
        "review_required": verdict.review_required,
        "reason_codes": verdict.reason_codes,
        "repair_rounds": verdict.repair_rounds,
        "repair_actions_used": verdict.repair_actions_used,
        "repair_history": [
            record.model_dump()
            for record in verdict.repair_history
        ],
        "original_candidate_count": len(
            verdict.original_candidates
        ),
        "summary": verdict.summary.model_dump(),
        "errors": verdict.errors,
        "candidates": [
            {
                "index": (
                    candidate.validation.candidate_index
                    if candidate.validation is not None
                    else index
                ),
                "raw_value": candidate.raw_value,
                "value_type": candidate.value_type,
                "unit": candidate.unit,
                "candidate_status": candidate.status,
                "validation_status": (
                    candidate.validation.status
                    if candidate.validation is not None
                    else None
                ),
                "error_codes": candidate.notes,
                "evidence_ids": [
                    ref.evidence_id
                    for ref in candidate.evidence_refs
                ],
            }
            for index, candidate in enumerate(
                verdict.candidates,
                start=1,
            )
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Offline LangGraph replay of the saved TPS7A02 E2E result."
        )
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=DEFAULT_REPORT,
    )
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        payload = _run(args.report)
    except ReplayError as exc:
        print(json.dumps({
            "status": "REPLAY_ERROR",
            "error": str(exc),
        }, ensure_ascii=False, indent=2))
        return 1

    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
