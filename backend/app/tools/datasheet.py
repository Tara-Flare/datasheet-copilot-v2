"""Read-only Datasheet tools for V2 DocumentIndex/EvidenceStore.

The tools are deterministic and never call an LLM, database, or external API.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, TypeVar

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)

from app.parsing.evidence_store import EvidenceStore, EvidenceStoreError
from app.schemas.document import EvidenceRef


TOKEN_RE = re.compile(r"[a-z0-9]+")


class ToolError(ValueError):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail or code


class ToolCallLog(BaseModel):
    tool_name: str
    status: str
    duration_ms: float
    arguments: dict[str, Any] = Field(default_factory=dict)
    error_code: str | None = None


class SearchSectionsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1)
    page_start: int | None = Field(default=None, ge=1)
    page_end: int | None = Field(default=None, ge=1)
    limit: int = Field(default=5, ge=1, le=20)

    @model_validator(mode="after")
    def _check_range(self):
        if (
            self.page_start is not None
            and self.page_end is not None
            and self.page_start > self.page_end
        ):
            raise ValueError("page_start cannot exceed page_end")
        return self


class SearchTablesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1)
    page_start: int | None = Field(default=None, ge=1)
    page_end: int | None = Field(default=None, ge=1)
    limit: int = Field(default=8, ge=1, le=20)

    @model_validator(mode="after")
    def _check_range(self):
        if (
            self.page_start is not None
            and self.page_end is not None
            and self.page_start > self.page_end
        ):
            raise ValueError("page_start cannot exceed page_end")
        return self


class ReadTableInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table_id: int = Field(ge=1)
    row_start: int | None = Field(default=None, ge=0)
    row_end: int | None = Field(default=None, ge=0)
    row_indices: list[int] | None = None

    @model_validator(mode="after")
    def _check_rows(self):
        if (
            self.row_start is not None
            and self.row_end is not None
            and self.row_start > self.row_end
        ):
            raise ValueError("row_start cannot exceed row_end")
        if self.row_indices is not None:
            if any(index < 0 for index in self.row_indices):
                raise ValueError("row_indices must be non-negative")
            if self.row_start is not None or self.row_end is not None:
                raise ValueError(
                    "row_indices cannot be combined with row_start/row_end"
                )
        return self


class ReadFootnotesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    page_number: int | None = Field(default=None, ge=1)
    table_id: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _check_target(self):
        if self.page_number is None and self.table_id is None:
            raise ValueError("page_number or table_id is required")
        if self.page_number is not None and self.table_id is not None:
            raise ValueError(
                "page_number and table_id cannot be combined"
            )
        return self


class SectionSearchResult(BaseModel):
    section_id: str
    title: str
    page: int
    excerpt: str
    score: int
    evidence_ref: EvidenceRef


class SearchSectionsOutput(BaseModel):
    query: str
    found: bool
    results: list[SectionSearchResult] = Field(default_factory=list)


class TableSearchResult(BaseModel):
    table_id: int
    page_numbers: list[int]
    section_id: str | None = None
    columns: list[str] = Field(default_factory=list)
    matched_rows: list[int] = Field(default_factory=list)
    matched_text: str = ""
    score: int = 0
    evidence_ref: EvidenceRef


class SearchTablesOutput(BaseModel):
    query: str
    found: bool
    results: list[TableSearchResult] = Field(default_factory=list)


class TableRowResult(BaseModel):
    row_index: int
    fragment_index: int | None = None
    source_row_index: int | None = None
    cells: list[str]
    raw_fields: dict[str, str] = Field(default_factory=dict)
    parameter_name: str | None = None
    raw_value: str | None = None
    raw_unit: str | None = None
    test_conditions: str | None = None
    full_temperature: bool = False
    footnotes: list[EvidenceRef] = Field(default_factory=list)
    evidence_ref: EvidenceRef


class ReadTableOutput(BaseModel):
    table_id: int
    page_numbers: list[int]
    section_id: str | None = None
    section_title: str | None = None
    section_conditions: list[str] = Field(default_factory=list)
    section_notes: list[str] = Field(default_factory=list)
    columns: list[str] = Field(default_factory=list)
    rows: list[TableRowResult] = Field(default_factory=list)
    footnotes: list[EvidenceRef] = Field(default_factory=list)
    evidence_ref: EvidenceRef


class ReadFootnotesOutput(BaseModel):
    page_number: int | None = None
    table_id: int | None = None
    found: bool
    footnotes: list[EvidenceRef] = Field(default_factory=list)


ModelT = TypeVar("ModelT", bound=BaseModel)
OutputT = TypeVar("OutputT", bound=BaseModel)


def _tokens(text: str) -> list[str]:
    return TOKEN_RE.findall(str(text or "").lower())


QUERY_ALIASES = {
    "input voltage": ["vin", "input"],
    "output voltage": ["vout", "output"],
    "output current": ["iout", "output"],
    "quiescent current": ["iq", "ignd", "ground", "quiescent"],
    "ground current": ["ignd", "ground"],
    "shutdown current": ["ishdn", "shutdown", "disabled"],
    "dropout voltage": ["vdo", "dropout"],
}


def _query_tokens(query: str) -> list[str]:
    tokens = _tokens(query)
    lowered = " ".join(str(query or "").casefold().split())
    for phrase, aliases in QUERY_ALIASES.items():
        if phrase in lowered:
            tokens.extend(
                token for token in aliases if token not in tokens
            )
    return tokens


def _score(query_tokens: list[str], text: str) -> int:
    tokens = _tokens(text)
    if not tokens:
        return 0
    return sum(1 for token in query_tokens if token in tokens)


class DatasheetTools:
    """Deterministic read-only tools over one indexed Datasheet."""

    def __init__(self, document_index, evidence_store: EvidenceStore):
        self.document_index = document_index
        self.evidence_store = evidence_store
        self.trace: list[ToolCallLog] = []

    def _validate(self, model: type[ModelT], payload: Any) -> ModelT:
        try:
            return model.model_validate(payload)
        except ValidationError as exc:
            raise ToolError(
                "INVALID_ARGUMENT",
                f"{model.__name__} validation failed: "
                f"{exc.error_count()} error(s)",
            ) from exc

    def _invoke(
        self,
        tool_name: str,
        model: type[ModelT],
        payload: Any,
        operation: Callable[[ModelT], OutputT],
    ) -> OutputT:
        started = time.perf_counter()
        request = self._validate(model, payload)
        try:
            result = operation(request)
        except ToolError as exc:
            self.trace.append(
                ToolCallLog(
                    tool_name=tool_name,
                    status="error",
                    duration_ms=round(
                        (time.perf_counter() - started) * 1000, 3
                    ),
                    arguments=request.model_dump(),
                    error_code=exc.code,
                )
            )
            raise
        except EvidenceStoreError as exc:
            self.trace.append(
                ToolCallLog(
                    tool_name=tool_name,
                    status="error",
                    duration_ms=round(
                        (time.perf_counter() - started) * 1000, 3
                    ),
                    arguments=request.model_dump(),
                    error_code=exc.code,
                )
            )
            raise ToolError(exc.code, exc.detail) from exc

        self.trace.append(
            ToolCallLog(
                tool_name=tool_name,
                status="ok",
                duration_ms=round(
                    (time.perf_counter() - started) * 1000, 3
                ),
                arguments=request.model_dump(),
            )
        )
        return result

    # ------------------------------------------------------------------
    # search_sections
    # ------------------------------------------------------------------

    def search_sections(
        self,
        payload: SearchSectionsInput | dict | str,
    ) -> SearchSectionsOutput:
        if isinstance(payload, str):
            payload = {"query": payload}

        def operation(request: SearchSectionsInput):
            query_tokens = _query_tokens(request.query)
            results = []

            for section in self.document_index.sections:
                if request.page_start is not None and section.page < request.page_start:
                    continue
                if request.page_end is not None and section.page > request.page_end:
                    continue

                text = f"{section.title} {section.text}"
                score = _score(query_tokens, text)
                if score <= 0:
                    continue

                try:
                    evidence = self.evidence_store.section_evidence(
                        section.section_id
                    )
                except EvidenceStoreError:
                    continue

                results.append(
                    SectionSearchResult(
                        section_id=section.section_id,
                        title=section.title,
                        page=section.page,
                        excerpt=section.text[:500],
                        score=score,
                        evidence_ref=evidence,
                    )
                )

            results.sort(
                key=lambda item: (-item.score, item.page, item.section_id)
            )
            results = results[:request.limit]

            return SearchSectionsOutput(
                query=request.query,
                found=bool(results),
                results=results,
            )

        return self._invoke(
            "search_sections",
            SearchSectionsInput,
            payload,
            operation,
        )

    # ------------------------------------------------------------------
    # search_tables
    # ------------------------------------------------------------------

    def search_tables(
        self,
        payload: SearchTablesInput | dict | str,
    ) -> SearchTablesOutput:
        if isinstance(payload, str):
            payload = {"query": payload}

        def operation(request: SearchTablesInput):
            query_tokens = _query_tokens(request.query)
            results = []

            for table in self.document_index.tables:
                if request.page_start is not None and all(
                    page < request.page_start for page in table.page_numbers
                ):
                    continue
                if request.page_end is not None and all(
                    page > request.page_end for page in table.page_numbers
                ):
                    continue

                section = (
                    self.document_index.get_section(table.section_id)
                    if table.section_id
                    else None
                )
                table_text = " ".join(table.columns)
                if section is not None:
                    table_text += f" {section.title} {section.text[:2000]}"
                matched_rows = []
                row_scores: dict[int, int] = {}

                for row_index, row in enumerate(table.rows):
                    row_text = " ".join(cell for cell in row if cell)
                    row_score = _score(query_tokens, row_text)
                    if row_score > 0:
                        matched_rows.append(row_index)
                        row_scores[row_index] = row_score
                    table_text += " " + row_text

                score = _score(query_tokens, table_text)
                if score <= 0:
                    continue

                if matched_rows:
                    best_row = max(
                        matched_rows,
                        key=lambda index: (
                            row_scores.get(index, 0),
                            -index,
                        ),
                    )
                    fragments = table.fragments_for_row(best_row)
                    if fragments:
                        best_fragment = max(
                            fragments,
                            key=lambda fragment: _score(
                                query_tokens,
                                " ".join(
                                    cell
                                    for cell in fragment.cells
                                    if cell
                                ),
                            ),
                        )
                        evidence = self.evidence_store.get(
                            f"ev-t{table.table_id}-r{best_row}"
                            f"-f{best_fragment.fragment_index}"
                        )
                        matched_text = " | ".join(
                            cell
                            for cell in best_fragment.cells
                            if cell
                        )
                    else:
                        evidence = self.evidence_store.get(
                            f"ev-t{table.table_id}-r{best_row}"
                        )
                        matched_text = " | ".join(
                            cell
                            for cell in table.rows[best_row]
                            if cell
                        )
                else:
                    evidence = self.evidence_store.table_evidence(
                        table.table_id
                    )
                    matched_text = " ".join(table.columns)

                results.append(
                    TableSearchResult(
                        table_id=table.table_id,
                        page_numbers=table.page_numbers,
                        section_id=table.section_id,
                        columns=table.columns,
                        matched_rows=matched_rows,
                        matched_text=matched_text,
                        score=score,
                        evidence_ref=evidence,
                    )
                )

            results.sort(
                key=lambda item: (-item.score, item.table_id)
            )
            results = results[:request.limit]

            return SearchTablesOutput(
                query=request.query,
                found=bool(results),
                results=results,
            )

        return self._invoke(
            "search_tables",
            SearchTablesInput,
            payload,
            operation,
        )

    # ------------------------------------------------------------------
    # read_table
    # ------------------------------------------------------------------

    def read_table(
        self,
        payload: ReadTableInput | dict,
    ) -> ReadTableOutput:
        def operation(request: ReadTableInput):
            table = self.document_index.get_table(request.table_id)
            if table is None:
                raise ToolError(
                    "TABLE_NOT_FOUND",
                    f"table not found: {request.table_id}",
                )
            section = (
                self.document_index.get_section(table.section_id)
                if table.section_id
                else None
            )
            defaults = {"conditions": [], "notes": []}
            if section is not None:
                from app.evaluation.evidence_rules import (
                    parse_table_defaults,
                )

                defaults = parse_table_defaults(
                    section.text.splitlines()
                )
            full_temperature_markers = {"·", "•", "●", "*"}

            if request.row_indices is not None:
                row_indices = list(request.row_indices)
                for index in row_indices:
                    if index >= table.row_count:
                        raise ToolError(
                            "ROW_OUT_OF_RANGE",
                            f"row index {index} outside table {table.table_id}",
                        )
            else:
                start = request.row_start if request.row_start is not None else 0
                end = (
                    request.row_end
                    if request.row_end is not None
                    else table.row_count
                )
                if start > table.row_count:
                    raise ToolError(
                        "ROW_OUT_OF_RANGE",
                        f"row_start {start} outside table {table.table_id}",
                    )
                end = min(end, table.row_count)
                row_indices = list(range(start, end))

            rows = []
            for row_index in row_indices:
                fragments = table.fragments_for_row(row_index)
                if fragments:
                    for fragment in fragments:
                        evidence = self.evidence_store.get(
                            f"ev-t{table.table_id}-r{row_index}"
                            f"-f{fragment.fragment_index}"
                        )
                        rows.append(
                            TableRowResult(
                                row_index=row_index,
                                fragment_index=fragment.fragment_index,
                                source_row_index=row_index,
                                cells=list(fragment.cells),
                                raw_fields=dict(evidence.raw_fields),
                                parameter_name=evidence.parameter_name,
                                raw_value=evidence.raw_value,
                                raw_unit=evidence.raw_unit,
                                test_conditions=evidence.test_conditions,
                                full_temperature=any(
                                    str(cell).strip()
                                    in full_temperature_markers
                                    for cell in fragment.cells
                                ),
                                footnotes=(
                                    self.evidence_store
                                    .footnotes_for_evidence(evidence)
                                ),
                                evidence_ref=evidence,
                            )
                        )
                    continue

                evidence = self.evidence_store.get(
                    f"ev-t{table.table_id}-r{row_index}"
                )
                rows.append(
                    TableRowResult(
                        row_index=row_index,
                        cells=list(table.rows[row_index]),
                        raw_fields=dict(evidence.raw_fields),
                        parameter_name=evidence.parameter_name,
                        raw_value=evidence.raw_value,
                        raw_unit=evidence.raw_unit,
                        test_conditions=evidence.test_conditions,
                        full_temperature=any(
                            str(cell).strip()
                            in full_temperature_markers
                            for cell in table.rows[row_index]
                        ),
                        footnotes=(
                            self.evidence_store
                            .footnotes_for_evidence(evidence)
                        ),
                        evidence_ref=evidence,
                    )
                )

            applicable_footnotes: dict[str, EvidenceRef] = {}
            for row in rows:
                for footnote in row.footnotes:
                    applicable_footnotes[
                        footnote.evidence_id
                    ] = footnote
            return ReadTableOutput(
                table_id=table.table_id,
                page_numbers=table.page_numbers,
                section_id=table.section_id,
                section_title=section.title if section else None,
                section_conditions=list(
                    defaults.get("conditions") or []
                ),
                section_notes=list(defaults.get("notes") or []),
                columns=table.columns,
                rows=rows,
                footnotes=[
                    applicable_footnotes[key]
                    for key in sorted(applicable_footnotes)
                ],
                evidence_ref=self.evidence_store.table_evidence(
                    table.table_id
                ),
            )

        return self._invoke(
            "read_table",
            ReadTableInput,
            payload,
            operation,
        )

    # ------------------------------------------------------------------
    # read_footnotes
    # ------------------------------------------------------------------

    def read_footnotes(
        self,
        payload: ReadFootnotesInput | dict,
    ) -> ReadFootnotesOutput:
        def operation(request: ReadFootnotesInput):
            if request.table_id is not None:
                if self.document_index.get_table(request.table_id) is None:
                    raise ToolError(
                        "TABLE_NOT_FOUND",
                        f"table not found: {request.table_id}",
                    )
                footnotes = self.evidence_store.footnotes_for_table(
                    request.table_id
                )
            else:
                footnotes = self.evidence_store.footnotes_for_page(
                    int(request.page_number)
                )

            return ReadFootnotesOutput(
                page_number=request.page_number,
                table_id=request.table_id,
                found=bool(footnotes),
                footnotes=footnotes,
            )

        return self._invoke(
            "read_footnotes",
            ReadFootnotesInput,
            payload,
            operation,
        )
