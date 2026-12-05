"""Native Tool Registry and Executor for V2 datasheet tools."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable

from pydantic import BaseModel, Field

from app.schemas.candidate import ToolCallTrace
from app.schemas.document import EvidenceRef
from app.skills.loader import get_ldo_skill
from app.tools.datasheet import (
    DatasheetTools,
    ReadFootnotesInput,
    ReadTableInput,
    SearchSectionsInput,
    SearchTablesInput,
    ToolError,
)


class ToolExecutionResult(BaseModel):
    ok: bool
    tool_name: str
    # Full internal payload; used for EvidenceRef collection and validation.
    data: dict[str, Any] = Field(default_factory=dict)
    # Reduced payload actually sent to the model.
    model_data: dict[str, Any] = Field(default_factory=dict)
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    error_code: str | None = None


def _compact_evidence_ref(ref: dict[str, Any]) -> dict[str, Any]:
    """Keep the traceable identity of an EvidenceRef, not its full text."""

    # source_hash, full text and raw_fields stay in ToolExecutionResult.data
    # and in the server-side EvidenceStore; the model only needs the identity.
    compact: dict[str, Any] = {
        "evidence_id": ref.get("evidence_id"),
        "kind": ref.get("kind"),
        "page": ref.get("page"),
    }
    for key in ("section_id", "table_id", "row_index", "fragment_index"):
        value = ref.get(key)
        if value is not None:
            compact[key] = value
    table_ids = ref.get("table_ids") or []
    if table_ids:
        compact["table_ids"] = list(table_ids)
    return compact


def _compact_values(raw_fields: dict[str, Any]) -> dict[str, str]:
    """Keep only the value-bearing MIN/TYP/MAX/NOM fields."""

    values: dict[str, str] = {}
    for key, value in (raw_fields or {}).items():
        text = str(value or "").strip()
        if not text:
            continue
        upper = str(key).upper()
        if any(
            token in upper
            for token in ("MIN", "TYP", "MAX", "NOM")
        ):
            values[str(key)] = text
    return values


def _compact_footnote(ref: dict[str, Any]) -> dict[str, Any]:
    return {
        "evidence_id": ref.get("evidence_id"),
        "page": ref.get("page"),
        "text": ref.get("text", ""),
        "table_ids": list(ref.get("table_ids") or []),
    }


def _compact_table_row(row: dict[str, Any]) -> dict[str, Any]:
    compact: dict[str, Any] = {
        "row_index": row.get("row_index"),
        "parameter_name": row.get("parameter_name"),
        "values": _compact_values(row.get("raw_fields", {})),
        "unit": row.get("raw_unit"),
        "test_conditions": row.get("test_conditions"),
        "footnotes": [
            _compact_footnote(note)
            for note in row.get("footnotes", [])
        ],
        "evidence_ref": _compact_evidence_ref(
            row.get("evidence_ref", {})
        ),
    }
    if row.get("fragment_index") is not None:
        compact["fragment_index"] = row["fragment_index"]
    if row.get("source_row_index") is not None:
        compact["source_row_index"] = row["source_row_index"]
    return compact


def compact_tool_data(
    tool_name: str,
    data: dict[str, Any],
) -> dict[str, Any]:
    """Build the small model-facing view of a tool result.

    The full result stays in ``ToolExecutionResult.data`` so evidence
    collection and Candidate validation keep using the complete row.
    """

    if tool_name == "search_tables":
        return {
            "query": data.get("query"),
            "found": data.get("found"),
            "results": [
                {
                    "table_id": item.get("table_id"),
                    "page_numbers": item.get("page_numbers", []),
                    "section_id": item.get("section_id"),
                    "matched_rows": item.get("matched_rows", []),
                    "matched_text": str(
                        item.get("matched_text", "")
                    )[:240],
                    "score": item.get("score", 0),
                    "evidence_ref": _compact_evidence_ref(
                        item.get("evidence_ref", {})
                    ),
                }
                for item in data.get("results", [])
            ],
        }

    if tool_name == "read_table":
        return {
            "table_id": data.get("table_id"),
            "page_numbers": data.get("page_numbers", []),
            "section_id": data.get("section_id"),
            "columns": data.get("columns", []),
            "rows": [
                _compact_table_row(row)
                for row in data.get("rows", [])
            ],
            "footnotes": [
                _compact_footnote(note)
                for note in data.get("footnotes", [])
            ],
            "evidence_ref": _compact_evidence_ref(
                data.get("evidence_ref", {})
            ),
        }

    if tool_name == "read_footnotes":
        return {
            "page_number": data.get("page_number"),
            "table_id": data.get("table_id"),
            "found": data.get("found"),
            "footnotes": [
                _compact_footnote(note)
                for note in data.get("footnotes", [])
            ],
        }

    if tool_name == "search_sections":
        return {
            "query": data.get("query"),
            "found": data.get("found"),
            "results": [
                {
                    "section_id": item.get("section_id"),
                    "title": item.get("title"),
                    "page": item.get("page"),
                    "excerpt": str(item.get("excerpt", ""))[:240],
                    "score": item.get("score", 0),
                    "evidence_ref": _compact_evidence_ref(
                        item.get("evidence_ref", {})
                    ),
                }
                for item in data.get("results", [])
            ],
        }

    return data


def _collect_evidence(value: Any, out: dict[str, EvidenceRef]) -> None:
    if isinstance(value, dict):
        if "evidence_id" in value and "document_id" in value:
            try:
                evidence = EvidenceRef.model_validate(value)
            except Exception:
                evidence = None
            if evidence is not None:
                out[evidence.evidence_id] = evidence
        for child in value.values():
            _collect_evidence(child, out)
    elif isinstance(value, list):
        for child in value:
            _collect_evidence(child, out)


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    input_model: type[BaseModel]
    method_name: str

    def openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.input_model.model_json_schema(),
            },
        }


class ToolRegistry:
    """Registry of allowed datasheet tools."""

    def __init__(self, tools: DatasheetTools, *, skill=None):
        self.tools = tools
        self.skill = skill or get_ldo_skill()
        self._all_definitions = {
            "search_sections": ToolDefinition(
                name="search_sections",
                description=(
                    "按关键词搜索 Datasheet 章节，返回章节标题、页码、"
                    "原文摘要和 EvidenceRef。"
                ),
                input_model=SearchSectionsInput,
                method_name="search_sections",
            ),
            "search_tables": ToolDefinition(
                name="search_tables",
                description=(
                    "按关键词搜索 Datasheet 表格，返回 table_id、页码、"
                    "命中行和 EvidenceRef。只返回真实表格；用 table_id "
                    "再调用 read_table 获取行值。"
                ),
                input_model=SearchTablesInput,
                method_name="search_tables",
            ),
            "read_table": ToolDefinition(
                name="read_table",
                description=(
                    "读取指定 table_id 的行，返回 values(MIN/TYP/MAX)、"
                    "unit、完整 test_conditions、相关脚注和 EvidenceRef。"
                ),
                input_model=ReadTableInput,
                method_name="read_table",
            ),
            "read_footnotes": ToolDefinition(
                name="read_footnotes",
                description=(
                    "按页码或 table_id 读取真实脚注文本及 EvidenceRef。"
                ),
                input_model=ReadFootnotesInput,
                method_name="read_footnotes",
            ),
        }
        allowlist = set(self.skill.tool_allowlist or [])
        self._definitions = {
            name: definition
            for name, definition in self._all_definitions.items()
            if not allowlist or name in allowlist
        }

    def names(self) -> list[str]:
        return sorted(self._definitions)

    def openai_tools(self) -> list[dict[str, Any]]:
        return [
            definition.openai_schema()
            for definition in self._definitions.values()
        ]

    def get(self, name: str) -> ToolDefinition:
        definition = self._definitions.get(name)
        if definition is not None:
            return definition
        if name in self._all_definitions:
            raise ToolError(
                "TOOL_NOT_ALLOWED",
                f"tool is not allowed by Skill: {name}",
            )
        raise ToolError(
            "TOOL_NOT_FOUND",
            f"tool is not registered: {name}",
        )


class ToolExecutor:
    """Executes registered tools with budget and trace."""

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        max_calls: int = 6,
        budget=None,
        budget_scope: str = "extraction",
    ):
        self.registry = registry
        self.max_calls = max_calls
        self.budget = budget
        self.budget_scope = budget_scope
        self.trace: list[ToolCallTrace] = []
        self.evidence: dict[str, EvidenceRef] = {}

    def execute(
        self,
        name: str,
        arguments: dict[str, Any],
    ) -> ToolExecutionResult:
        started = time.perf_counter()

        if len(self.trace) >= self.max_calls:
            result = ToolExecutionResult(
                ok=False,
                tool_name=name,
                error_code="TOOL_BUDGET_EXHAUSTED",
            )
            self._record(
                name,
                arguments,
                result,
                started,
            )
            return result

        if self.budget is not None:
            decision = self.budget.reserve_tool_call(
                scope=self.budget_scope,
            )
            if not decision.allowed:
                result = ToolExecutionResult(
                    ok=False,
                    tool_name=name,
                    error_code=(
                        decision.reason_code
                        or "GLOBAL_BUDGET_EXHAUSTED"
                    ),
                )
                self._record(name, arguments, result, started)
                return result

        try:
            definition = self.registry.get(name)
            method: Callable = getattr(
                self.registry.tools,
                definition.method_name,
            )
            output = method(arguments)
            data = output.model_dump()
            evidence: dict[str, EvidenceRef] = {}
            _collect_evidence(data, evidence)
            self.evidence.update(evidence)
            result = ToolExecutionResult(
                ok=True,
                tool_name=name,
                data=data,
                model_data=compact_tool_data(name, data),
                evidence_refs=list(evidence.values()),
            )
        except ToolError as exc:
            result = ToolExecutionResult(
                ok=False,
                tool_name=name,
                error_code=exc.code,
            )
        except Exception:  # noqa: BLE001 - tool boundary
            result = ToolExecutionResult(
                ok=False,
                tool_name=name,
                error_code="TOOL_EXECUTION_ERROR",
            )

        self._record(name, arguments, result, started)
        return result

    def _record(
        self,
        name: str,
        arguments: dict[str, Any],
        result: ToolExecutionResult,
        started: float,
    ) -> None:
        self.trace.append(
            ToolCallTrace(
                tool_name=name,
                arguments=arguments,
                status="ok" if result.ok else "error",
                error_code=result.error_code,
                duration_ms=round(
                    (time.perf_counter() - started) * 1000,
                    3,
                ),
                evidence_ids=[
                    evidence.evidence_id
                    for evidence in result.evidence_refs
                ],
            )
        )
