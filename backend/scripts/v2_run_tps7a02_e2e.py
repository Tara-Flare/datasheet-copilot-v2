"""TPS7A02 dropout_voltage E2E entry point for a real model provider.

Default mode is a no-network readiness check. Live mode requires both
``--live`` and ``--confirm-live``; it then reads ``LLM_API_KEY``,
``LLM_BASE_URL`` and ``LLM_MODEL`` from the project ``.env`` and makes a real
native Tool Calling request through DatasheetExtractionAgent.

No secret value is printed. The report contains only a masked endpoint and
sanitized traces.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_ROOT = Path(os.environ.get("V2_FIXTURE_ROOT", PROJECT_ROOT))
BACKEND_ROOT = PROJECT_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.agents.datasheet_extraction_agent import (  # noqa: E402
    AgentConfig,
    DatasheetExtractionAgent,
)
from app.parsing.document_index import build_index_and_evidence  # noqa: E402
from app.validation.v2_validator import normalize_comparison  # noqa: E402
from app.tools.datasheet import DatasheetTools  # noqa: E402
from app.tools.registry import ToolRegistry  # noqa: E402


DEFAULT_PDF = FIXTURE_ROOT / "data/samples/TPS7A02.pdf"
DEFAULT_RAW = FIXTURE_ROOT / "data/outputs/TPS7A02.raw_structure.v1.json"
DEFAULT_CACHE_DIR = FIXTURE_ROOT / "data/cache/docling"
DEFAULT_CACHE_FILE = DEFAULT_CACHE_DIR / "ed213c153f1db84762558fcac2ff9752e322151a1d44672cf554988b860cebc8_ed052c50f04757b3693fd3df7e5f7c9df6d0692512c6c93cd1031234e930e6d5.json"
DEFAULT_MAX_MODEL_REQUESTS = 4
DEFAULT_MAX_TOOL_CALLS = 6
DEFAULT_MAX_TOKENS = 2048
DEFAULT_TIMEOUT_SECONDS = 60.0

EXPECTED_TOOLS = [
    "read_footnotes",
    "read_table",
    "search_sections",
    "search_tables",
]


class RunnerError(RuntimeError):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail or code


@dataclass(frozen=True)
class ProviderConfig:
    model: str
    base_url: str = field(repr=False)
    api_key: str = field(repr=False)
    api_key_present: bool
    timeout_seconds: float = 60.0

    @property
    def endpoint_display(self) -> str:
        return mask_endpoint(self.base_url)


def mask_endpoint(endpoint: str) -> str:
    parsed = urlparse(str(endpoint or ""))
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return f"{parsed.scheme}://{parsed.hostname or '***'}/***"
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}/***"
    return "offline://synthetic"


def _env_float(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except (TypeError, ValueError) as exc:
        raise RunnerError(
            "CONFIG_INVALID",
            f"{name} must be a number",
        ) from exc
    if value <= 0:
        raise RunnerError(
            "CONFIG_INVALID",
            f"{name} must be positive",
        )
    return value


def load_provider_config(*, require_all: bool) -> ProviderConfig:
    load_dotenv(PROJECT_ROOT / ".env", override=False)

    api_key = os.getenv("LLM_API_KEY") or ""
    base_url = os.getenv("LLM_BASE_URL") or ""
    model = os.getenv("LLM_MODEL") or ""

    missing = [
        name
        for name, value in (
            ("LLM_API_KEY", api_key),
            ("LLM_BASE_URL", base_url),
            ("LLM_MODEL", model),
        )
        if not value
    ]
    if require_all and missing:
        raise RunnerError(
            "CONFIG_MISSING",
            "missing: " + ", ".join(missing),
        )

    return ProviderConfig(
        model=model or "unset",
        base_url=base_url,
        api_key=api_key,
        api_key_present=bool(api_key),
        timeout_seconds=_env_float("V2_E2E_TIMEOUT_SECONDS", 60.0),
    )


def resolve_cache_file(cache_dir: Path) -> Path:
    override = os.getenv("V2_DOCLING_CACHE_PATH")
    path = (
        Path(override)
        if override
        else Path(cache_dir) / DEFAULT_CACHE_FILE.name
    )
    if not path.is_file():
        raise RunnerError(
            "CACHE_NOT_FOUND",
            f"required cached table json not found: {path}",
        )
    return path


def load_artifacts(
    pdf_path: Path,
    raw_structure_path: Path,
    cache_file: Path,
) -> tuple[Any, DatasheetTools]:
    for path in (pdf_path, raw_structure_path, cache_file):
        if not path.is_file():
            raise RunnerError(
                "ARTIFACT_NOT_FOUND",
                f"missing artifact: {path}",
            )

    raw_structure = json.loads(
        raw_structure_path.read_text(encoding="utf-8")
    )
    tables = json.loads(
        cache_file.read_text(encoding="utf-8")
    )["tables"]

    index, store = build_index_and_evidence(
        pdf_path,
        tables=tables,
        raw_structure=raw_structure,
    )
    return index, DatasheetTools(index, store)


def build_check_report(
    index: Any,
    tools: DatasheetTools,
) -> dict[str, bool]:
    table = index.get_table(9)
    row18 = table.rows[18] if table and table.row_count > 18 else []
    row25 = table.rows[25] if table and table.row_count > 25 else []
    footnote4 = [
        note
        for note in index.footnotes
        if note.marker == "(4)" and 9 in note.table_ids
    ]
    row30_fragments = table.fragments_for_row(30) if table else []
    row30_values = [
        fragment.cells[6]
        for fragment in row30_fragments
        if len(fragment.cells) > 6
    ]
    row30_conditions = [
        fragment.cells[3]
        for fragment in row30_fragments
        if len(fragment.cells) > 3
    ]
    row30_refs = (
        tools.evidence_store.evidence_for_row(9, 30)
        if table
        else []
    )
    registry = ToolRegistry(tools)

    checks = {
        "part_number_tps7a02": index.part_number == "TPS7A02",
        "page_count_48": index.page_count == 48,
        "table9_page6": bool(table and table.page_numbers == [6]),
        "row18_unit_mV": len(row18) > 7 and row18[7] == "mV",
        "row18_tj85": "TJ = -40°C to +85°C" in row18,
        "row18_dropout_condition": (
            "0.8 V ≤ VOUT < 1.0 V" in row18
        ),
        "row25_unit_mV": len(row25) > 7 and row25[7] == "mV",
        "row25_tj125": "TJ = -40°C to +125°C" in row25,
        "row25_dropout_condition": (
            "0.8 V ≤ VOUT < 1.0 V" in row25
        ),
        "footnote4_bound_to_table9": bool(footnote4),
        "row30_two_fragments": len(row30_fragments) == 2,
        "row30_values_360_310": row30_values == ["360", "310"],
        "row30_conditions_split": row30_conditions == [
            "2.5 V ≤ VOUT < 3.3 V",
            "3.3 V ≤ VOUT ≤ 5.0 V",
        ],
        "row30_source_cells": all(
            fragment.source_cell_ids == [96, 120, 121]
            for fragment in row30_fragments
        ) and len(row30_fragments) == 2,
        "row30_evidence_ids": [
            ref.evidence_id for ref in row30_refs
        ] == ["ev-t9-r30-f0", "ev-t9-r30-f1"],
        "four_tools_registered": registry.names() == EXPECTED_TOOLS,
    }
    checks["passed"] = all(checks.values())
    return checks


def _candidate_matches(
    candidate: Any,
    *,
    row_index: int,
    raw_value: str,
    unit: str,
    temperature: str,
    condition: str,
) -> bool:
    row_refs = [
        ref
        for ref in candidate.evidence_refs
        if ref.kind == "table_row"
    ]
    if len(row_refs) != 1:
        return False

    row = row_refs[0]
    if row.row_index != row_index:
        return False
    if str(row.raw_fields.get("MAX", "")).strip() != raw_value:
        return False
    if str(candidate.raw_value).strip() not in {
        raw_value,
        f"MAX={raw_value}",
    }:
        return False
    if str(candidate.unit or "").strip().lower() != unit.lower():
        return False

    conditions = normalize_comparison(candidate.test_conditions or "")
    if (
        normalize_comparison(temperature) not in conditions
        or normalize_comparison(condition) not in conditions
    ):
        return False

    if candidate.status != "candidate" or candidate.notes:
        return False

    return any(
        ref.kind == "footnote"
        and ref.text.lstrip().startswith("(4)")
        for ref in candidate.evidence_refs
    )


def evaluate_live_acceptance(
    result: Any,
    config: AgentConfig,
) -> dict[str, bool]:
    checks = {
        "status_candidate_ready": result.status == "CANDIDATE_READY",
        "used_tools": (
            result.tool_calls > 0
            and any(entry.status == "ok" for entry in result.tool_trace)
        ),
        "budget_respected": (
            result.model_requests <= config.max_model_requests
            and result.tool_calls <= config.max_tool_calls
        ),
        "no_errors": not result.errors,
        "token_usage_recorded": result.total_tokens > 0,
        "latency_recorded": result.latency_ms > 0,
        "row18_candidate": any(
            _candidate_matches(
                candidate,
                row_index=18,
                raw_value="1050",
                unit="mV",
                temperature="TJ = -40°C to +85°C",
                condition="0.8 V ≤ VOUT < 1.0 V",
            )
            for candidate in result.candidates
        ),
        "row25_candidate": any(
            _candidate_matches(
                candidate,
                row_index=25,
                raw_value="1100",
                unit="mV",
                temperature="TJ = -40°C to +125°C",
                condition="0.8 V ≤ VOUT < 1.0 V",
            )
            for candidate in result.candidates
        ),
        "two_candidates": len(result.candidates) >= 2,
        "all_candidates_bound": bool(result.candidates) and all(
            candidate.status == "candidate" and not candidate.notes
            for candidate in result.candidates
        ),
    }
    checks["passed"] = all(checks.values())
    return checks


def sanitize_report(
    value: Any,
    *,
    secrets: tuple[str, ...] = (),
) -> Any:
    if isinstance(value, dict):
        cleaned = {}
        for key, child in value.items():
            if key.lower() in {
                "api_key",
                "authorization",
                "secret",
                "password",
            }:
                cleaned[key] = "***"
            else:
                cleaned[key] = sanitize_report(
                    child,
                    secrets=secrets,
                )
        return cleaned

    if isinstance(value, list):
        return [
            sanitize_report(item, secrets=secrets)
            for item in value
        ]

    if isinstance(value, str):
        text = value
        for secret in secrets:
            if secret:
                text = text.replace(secret, "***")
        return text

    return value


def build_report(
    *,
    mode: str,
    provider: ProviderConfig,
    index: Any,
    result: Any | None,
    checks: dict[str, bool],
    config: AgentConfig | None = None,
) -> dict[str, Any]:
    report = {
        "mode": mode,
        "status": (
            result.status
            if result is not None
            else ("CHECK_OK" if checks.get("passed") else "CHECK_FAILED")
        ),
        "parameter_name": (
            result.parameter_name
            if result is not None
            else "dropout_voltage"
        ),
        "provider": {
            "model": provider.model,
            "endpoint_display": provider.endpoint_display,
            "api_key_present": provider.api_key_present,
        },
        "document": {
            "document_id": index.document_id,
            "part_number": index.part_number,
            "page_count": index.page_count,
            "variants": index.variants,
            "sections": len(index.sections),
            "tables": len(index.tables),
            "footnotes": len(index.footnotes),
        },
        "budget": (
            {
                "max_model_requests": config.max_model_requests,
                "max_tool_calls": config.max_tool_calls,
                "max_tokens": config.max_tokens,
                "timeout_seconds": config.timeout_seconds,
            }
            if config is not None
            else None
        ),
        "metrics": (
            {
                "model_requests": result.model_requests,
                "tool_calls": result.tool_calls,
                "prompt_tokens": result.prompt_tokens,
                "completion_tokens": result.completion_tokens,
                "total_tokens": result.total_tokens,
                "latency_ms": result.latency_ms,
            }
            if result is not None
            else None
        ),
        "checks": checks,
        "errors": list(result.errors) if result is not None else [],
        "final_response": (
            result.final_response if result is not None else ""
        ),
        "tool_trace": (
            [entry.model_dump() for entry in result.tool_trace]
            if result is not None
            else []
        ),
        "model_trace": (
            [entry.model_dump() for entry in result.model_trace]
            if result is not None
            else []
        ),
        "candidates": (
            [item.model_dump() for item in result.candidates]
            if result is not None
            else []
        ),
    }
    return sanitize_report(
        report,
        secrets=(provider.api_key,),
    )


def create_live_client(provider: ProviderConfig):
    # Imported only in live mode so --check never creates a provider client.
    from openai import OpenAI

    return OpenAI(
        api_key=provider.api_key,
        base_url=provider.base_url,
        timeout=provider.timeout_seconds,
        max_retries=0,
    )


def run_live(
    tools: DatasheetTools,
    provider: ProviderConfig,
    config: AgentConfig,
):
    client = create_live_client(provider)
    agent = DatasheetExtractionAgent(
        client,
        tools,
        model=provider.model,
        config=config,
    )
    return agent.run("dropout_voltage")


def _write_report(report: dict[str, Any], output: Path | None) -> None:
    if output is None:
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "TPS7A02 dropout_voltage E2E entry point; no network by default."
        )
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="build the index and validate artifacts without network (default)",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="enable the real provider request; requires --confirm-live",
    )
    parser.add_argument(
        "--confirm-live",
        action="store_true",
        help="second explicit confirmation for the real provider request",
    )
    parser.add_argument("--pdf", type=Path, default=DEFAULT_PDF)
    parser.add_argument(
        "--raw-structure",
        type=Path,
        default=DEFAULT_RAW,
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=DEFAULT_CACHE_DIR,
    )
    parser.add_argument("--cache-file", type=Path, default=None)
    parser.add_argument(
        "--max-model-requests",
        type=int,
        default=DEFAULT_MAX_MODEL_REQUESTS,
    )
    parser.add_argument(
        "--max-tool-calls",
        type=int,
        default=DEFAULT_MAX_TOOL_CALLS,
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=DEFAULT_MAX_TOKENS,
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
    )
    parser.add_argument("--output", type=Path, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.live and args.check:
        parser.error("--check and --live cannot be combined")
    if args.max_model_requests < 1:
        parser.error("--max-model-requests must be positive")
    if args.max_tool_calls < 1:
        parser.error("--max-tool-calls must be positive")
    if args.max_tokens < 1:
        parser.error("--max-tokens must be positive")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")

    if args.live and not args.confirm_live:
        print(json.dumps({
            "mode": "live",
            "status": "LIVE_NOT_CONFIRMED",
            "message": "live mode requires --live and --confirm-live",
        }, ensure_ascii=False, indent=2))
        return 2

    try:
        # Validate provider configuration before building the index in live
        # mode, so a missing env value never looks like a parsing failure.
        provider = load_provider_config(require_all=args.live)

        cache_file = (
            args.cache_file
            if args.cache_file is not None
            else resolve_cache_file(args.cache_dir)
        )
        index, tools = load_artifacts(
            args.pdf,
            args.raw_structure,
            cache_file,
        )

        if not args.live:
            checks = build_check_report(index, tools)
            report = build_report(
                mode="check",
                provider=provider,
                index=index,
                result=None,
                checks=checks,
            )
            _write_report(report, args.output)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if checks["passed"] else 1

        config = AgentConfig(
            max_model_requests=args.max_model_requests,
            max_tool_calls=args.max_tool_calls,
            max_tokens=args.max_tokens,
            timeout_seconds=args.timeout,
        )
        result = run_live(tools, provider, config)
        checks = evaluate_live_acceptance(result, config)
        report = build_report(
            mode="live",
            provider=provider,
            index=index,
            result=result,
            checks=checks,
            config=config,
        )
        _write_report(report, args.output)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if checks["passed"] else 1
    except RunnerError as exc:
        print(json.dumps({
            "mode": "live" if args.live else "check",
            "status": exc.code,
            "errors": [exc.code],
        }, ensure_ascii=False, indent=2))
        return 1
    except Exception as exc:  # noqa: BLE001 - runner boundary
        print(json.dumps({
            "mode": "live" if args.live else "check",
            "status": "E2E_ERROR",
            "errors": [type(exc).__name__],
        }, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
