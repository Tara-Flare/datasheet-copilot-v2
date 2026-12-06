"""Traceable evidence store backed by a V2 DocumentIndex.

The store is read-only after construction. It deliberately supports text
evidence without table_id/row_index, so Features/footnote evidence never
needs fabricated coordinates.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from typing import Iterable, Literal

from app.parsing.normalization import normalize_header
from app.schemas.document import (
    DocumentIndex,
    EvidenceRef,
    FootnoteEntry,
    SectionEntry,
    TableEntry,
    TableRowFragment,
)


EvidenceKind = Literal["table", "table_row", "text", "footnote"]
TOKEN_RE = re.compile(r"[a-z0-9]+")


class EvidenceStoreError(ValueError):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail or code


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _tokens(text: str) -> list[str]:
    return TOKEN_RE.findall(str(text or "").lower())


def _cell(value) -> str:
    return "" if value is None else str(value).strip()


def _field_value(columns: list[str], row: list[str], pattern: str) -> str:
    regex = re.compile(pattern, re.IGNORECASE)
    values = []
    for index, column in enumerate(columns):
        if regex.search(column) and index < len(row):
            value = _cell(row[index])
            if value:
                values.append(value)
    return " | ".join(dict.fromkeys(values))


def _raw_fields(columns: list[str], row: list[str]) -> dict[str, str]:
    fields: dict[str, str] = {}
    for index, column in enumerate(columns):
        key = column or f"column_{index}"
        if key in fields:
            key = f"{key}#{index}"
        fields[key] = _cell(row[index]) if index < len(row) else ""
    return fields


def _raw_value(columns: list[str], row: list[str]) -> str:
    values = []
    value_headers = {
        "min", "minimum", "nom", "nominal",
        "typ", "typical", "max", "maximum",
    }
    for index, column in enumerate(columns):
        header = normalize_header(column)
        if header in value_headers:
            value = _cell(row[index]) if index < len(row) else ""
            if value:
                values.append(f"{column.strip()}={value}")
    return "; ".join(values)


_VALUE_HEADERS = {
    "min",
    "minimum",
    "nom",
    "nominal",
    "typ",
    "typical",
    "max",
    "maximum",
    "unit",
}
_DESCRIPTOR_HEADERS = {
    "",
    "parameter",
    "symbol",
    "description",
    "name",
    "function",
}
_NUMERIC_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)")
_UNIT_ONLY_RE = re.compile(
    r"^(?:[pnumkKMGTµu]?(?:V|A|Ω|F|H|Hz|s|S|W|C)|%|°C|dB(?:m)?)$"
)


def _row_parameter_name(
    columns: list[str],
    row: list[str],
) -> str | None:
    """Resolve the source-row parameter identity.

    Many Recommended Operating Conditions tables use two unlabeled leading
    columns (symbol and description) instead of a ``PARAMETER`` header. Use
    those descriptor cells only when no explicit parameter/symbol column is
    present, so value/unit cells are never mistaken for identity.
    """

    explicit = _field_value(
        columns,
        row,
        r"parameter|symbol",
    )
    if explicit:
        return explicit

    parts: list[str] = []
    for index, column in enumerate(columns):
        header = re.sub(r"[^a-z0-9]", "", str(column).lower())
        if header and header not in _DESCRIPTOR_HEADERS:
            continue
        value = _cell(row[index]) if index < len(row) else ""
        if not value:
            continue
        if _NUMERIC_RE.match(value) or _UNIT_ONLY_RE.match(value):
            continue
        parts.append(value)
    return " | ".join(dict.fromkeys(parts)) or None


class EvidenceStore:
    """Index-backed evidence lookup with table and text support."""

    def __init__(
        self,
        document_index: DocumentIndex,
        *,
        raw_structure: dict | None = None,
    ):
        self.document_index = document_index
        self._evidence: dict[str, EvidenceRef] = {}
        self._by_table: dict[int, list[str]] = defaultdict(list)
        self._by_page: dict[int, list[str]] = defaultdict(list)
        self._by_section: dict[str, list[str]] = defaultdict(list)
        self._footnotes: list[FootnoteEntry] = list(
            document_index.footnotes
        )
        self._raw_cells_by_table: dict[int, list[dict]] = {}

        if isinstance(raw_structure, dict):
            for table in raw_structure.get("tables", []):
                table_id = table.get("table_id")
                if isinstance(table_id, int):
                    self._raw_cells_by_table[table_id] = list(
                        table.get("cells", [])
                    )

        self._build()

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def _add(self, evidence: EvidenceRef) -> None:
        self._evidence[evidence.evidence_id] = evidence
        self._by_page[evidence.page].append(evidence.evidence_id)
        if evidence.table_id is not None:
            self._by_table[evidence.table_id].append(evidence.evidence_id)
        if evidence.section_id:
            self._by_section[evidence.section_id].append(
                evidence.evidence_id
            )

    def _build(self) -> None:
        index = self.document_index

        for section in index.sections:
            self._add(self._section_evidence(section))

        for table in index.tables:
            self._add(self._table_evidence(table))
            for row_index, row in enumerate(table.rows):
                # Keep the original physical row evidence for historical
                # traceability and replay. Tools use logical fragments when
                # present, but old run IDs and E5 evidence remain resolvable.
                self._add(self._row_evidence(table, row_index, row))
                for fragment in table.fragments_for_row(row_index):
                    self._add(
                        self._fragment_evidence(
                            table,
                            row_index,
                            fragment,
                        )
                    )

        for footnote in index.footnotes:
            self._add(self._footnote_evidence(footnote))

    def _base(
        self,
        *,
        evidence_id: str,
        kind: EvidenceKind,
        page: int,
        text: str,
        source_hash: str,
        page_numbers: list[int] | None = None,
        section_id: str | None = None,
        table_id: int | None = None,
        table_ids: list[int] | None = None,
        row_index: int | None = None,
        fragment_index: int | None = None,
        cell_ids: list[int] | None = None,
        bbox: list[float] | None = None,
        raw_fields: dict[str, str] | None = None,
        parameter_name: str | None = None,
        raw_value: str | None = None,
        raw_unit: str | None = None,
        test_conditions: str | None = None,
    ) -> EvidenceRef:
        return EvidenceRef(
            evidence_id=evidence_id,
            document_id=self.document_index.document_id,
            kind=kind,
            page=page,
            page_numbers=page_numbers or [page],
            section_id=section_id,
            table_id=table_id,
            table_ids=table_ids or ([table_id] if table_id is not None else []),
            row_index=row_index,
            fragment_index=fragment_index,
            cell_ids=cell_ids or [],
            bbox=bbox,
            text=text,
            source_hash=source_hash,
            part_number=self.document_index.part_number,
            raw_fields=raw_fields or {},
            parameter_name=parameter_name,
            raw_value=raw_value,
            raw_unit=raw_unit,
            test_conditions=test_conditions,
        )

    def _section_evidence(self, section: SectionEntry) -> EvidenceRef:
        return self._base(
            evidence_id=f"ev-sec-{section.section_id}",
            kind="text",
            page=section.page,
            section_id=section.section_id,
            bbox=section.bbox,
            text=section.text,
            source_hash=section.source_hash,
        )

    def _table_evidence(self, table: TableEntry) -> EvidenceRef:
        page = table.page_numbers[0] if table.page_numbers else 0
        text = " ".join(table.columns)
        if table.rows:
            text += " " + " ".join(
                " ".join(cell for cell in row if cell)
                for row in table.rows
            )
        return self._base(
            evidence_id=f"ev-table-{table.table_id}",
            kind="table",
            page=page,
            page_numbers=table.page_numbers,
            section_id=table.section_id,
            table_id=table.table_id,
            text=text,
            source_hash=table.source_hash,
        )

    def _row_evidence(
        self,
        table: TableEntry,
        row_index: int,
        row: list[str],
    ) -> EvidenceRef:
        page = table.page_numbers[0] if table.page_numbers else 0
        cell_ids = self._cell_ids_for_row(table.table_id, row_index)
        text = " | ".join(cell for cell in row if cell)
        return self._base(
            evidence_id=f"ev-t{table.table_id}-r{row_index}",
            kind="table_row",
            page=page,
            page_numbers=table.page_numbers,
            section_id=table.section_id,
            table_id=table.table_id,
            row_index=row_index,
            cell_ids=cell_ids,
            text=text,
            source_hash=_sha256_text(
                "\x1f".join(row) + f"|{table.table_id}|{row_index}"
            ),
            raw_fields=_raw_fields(table.columns, row),
            parameter_name=_row_parameter_name(table.columns, row),
            raw_value=_raw_value(table.columns, row) or None,
            raw_unit=(
                _field_value(table.columns, row, r"^units?$")
                or None
            ),
            test_conditions=(
                _field_value(
                    table.columns,
                    row,
                    r"condition",
                )
                or None
            ),
        )

    def _fragment_evidence(
        self,
        table: TableEntry,
        row_index: int,
        fragment: TableRowFragment,
    ) -> EvidenceRef:
        page = table.page_numbers[0] if table.page_numbers else 0
        row_cell_ids = set(self._cell_ids_for_row(
            table.table_id,
            row_index,
        ))
        row_cell_ids.update(fragment.source_cell_ids)
        return self._base(
            evidence_id=(
                f"ev-t{table.table_id}-r{row_index}"
                f"-f{fragment.fragment_index}"
            ),
            kind="table_row",
            page=page,
            page_numbers=table.page_numbers,
            section_id=table.section_id,
            table_id=table.table_id,
            row_index=row_index,
            fragment_index=fragment.fragment_index,
            cell_ids=sorted(row_cell_ids),
            text=" | ".join(
                cell for cell in fragment.cells if cell
            ),
            source_hash=_sha256_text(
                "\x1f".join(fragment.cells)
                + f"|{table.table_id}|{row_index}"
                + f"|f{fragment.fragment_index}"
            ),
            raw_fields=_raw_fields(table.columns, fragment.cells),
            parameter_name=_row_parameter_name(
                table.columns,
                fragment.cells,
            ),
            raw_value=(
                _raw_value(table.columns, fragment.cells)
                or None
            ),
            raw_unit=(
                _field_value(
                    table.columns,
                    fragment.cells,
                    r"^units?$",
                )
                or None
            ),
            test_conditions=(
                _field_value(
                    table.columns,
                    fragment.cells,
                    r"condition",
                )
                or None
            ),
        )

    def _footnote_evidence(self, footnote: FootnoteEntry) -> EvidenceRef:
        return self._base(
            evidence_id=f"ev-fn-{footnote.footnote_id}",
            kind="footnote",
            page=footnote.page,
            table_ids=list(footnote.table_ids),
            text=footnote.text,
            source_hash=footnote.source_hash,
        )

    def _cell_ids_for_row(self, table_id: int, row_index: int) -> list[int]:
        cells = self._raw_cells_by_table.get(table_id, [])
        ids = []
        for cell in cells:
            start = cell.get("flattened_row_start")
            end = cell.get("flattened_row_end")
            if start is None or end is None:
                continue
            if start <= row_index < end:
                cell_id = cell.get("cell_id")
                if isinstance(cell_id, int):
                    ids.append(cell_id)
        return sorted(set(ids))

    # ------------------------------------------------------------------
    # Lookup and search
    # ------------------------------------------------------------------

    def get(self, evidence_id: str) -> EvidenceRef:
        evidence = self._evidence.get(evidence_id)
        if evidence is None:
            raise EvidenceStoreError(
                "EVIDENCE_NOT_FOUND",
                f"evidence not found: {evidence_id}",
            )
        return evidence

    def table_evidence(self, table_id: int) -> EvidenceRef:
        evidence_id = f"ev-table-{table_id}"
        if evidence_id not in self._evidence:
            raise EvidenceStoreError(
                "TABLE_NOT_FOUND",
                f"table not found: {table_id}",
            )
        return self._evidence[evidence_id]

    def rows_for_table(self, table_id: int) -> list[EvidenceRef]:
        return sorted(
            [
                self._evidence[evidence_id]
                for evidence_id in self._by_table.get(table_id, [])
                if self._evidence[evidence_id].kind == "table_row"
            ],
            key=lambda item: (
                item.row_index if item.row_index is not None else -1,
                (
                    item.fragment_index
                    if item.fragment_index is not None
                    else -1
                ),
            ),
        )

    def evidence_for_row(
        self,
        table_id: int,
        row_index: int,
    ) -> list[EvidenceRef]:
        table = self.document_index.get_table(table_id)
        if table is None:
            raise EvidenceStoreError(
                "TABLE_NOT_FOUND",
                f"table not found: {table_id}",
            )

        fragments = table.fragments_for_row(row_index)
        if fragments:
            return [
                self.get(
                    f"ev-t{table_id}-r{row_index}"
                    f"-f{fragment.fragment_index}"
                )
                for fragment in fragments
            ]

        return [self.get(f"ev-t{table_id}-r{row_index}")]

    def physical_row_evidence(
        self,
        table_id: int,
        row_index: int,
    ) -> EvidenceRef | None:
        """Build the original merged-row evidence for ambiguity review.

        This is not exposed by the tools; it is only used to keep an
        unresolvable legacy citation as pending_review instead of dropping it.
        """

        table = self.document_index.get_table(table_id)
        if table is None:
            return None
        if not (0 <= row_index < len(table.rows)):
            return None
        return self._row_evidence(
            table,
            row_index,
            table.rows[row_index],
        )

    def section_evidence(self, section_id: str) -> EvidenceRef:
        for evidence_id in self._by_section.get(section_id, []):
            evidence = self._evidence[evidence_id]
            if evidence.kind == "text":
                return evidence
        raise EvidenceStoreError(
            "SECTION_NOT_FOUND",
            f"section not found: {section_id}",
        )

    def footnotes_for_table(self, table_id: int) -> list[EvidenceRef]:
        return [
            evidence for evidence in self._evidence.values()
            if evidence.kind == "footnote"
            and table_id in evidence.table_ids
        ]

    @staticmethod
    def footnote_markers_for_evidence(
        evidence: EvidenceRef,
    ) -> set[str]:
        """Return footnote markers actually referenced by one row."""

        text = " ".join((
            evidence.text or "",
            evidence.parameter_name or "",
            evidence.test_conditions or "",
            *(
                str(value or "")
                for value in (evidence.raw_fields or {}).values()
            ),
        ))
        markers = set(re.findall(r"\((\d+)\)", text))
        markers |= {
            match.group(1)
            for match in re.finditer(
                r"\bNote\s*(\d+)\b",
                text,
                flags=re.IGNORECASE,
            )
        }
        parameter = str(evidence.parameter_name or "")
        match = re.search(r"\s+(\d{1,2})\s*$", parameter)
        if match:
            markers.add(match.group(1))
        return markers

    def footnotes_for_evidence(
        self,
        evidence: EvidenceRef,
    ) -> list[EvidenceRef]:
        markers = self.footnote_markers_for_evidence(evidence)
        if not markers:
            return []
        table_ids = set(evidence.table_ids or [])
        if evidence.table_id is not None:
            table_ids.add(evidence.table_id)
        result = []
        for footnote in self._evidence.values():
            if footnote.kind != "footnote":
                continue
            if table_ids and not (table_ids & set(footnote.table_ids)):
                continue
            footnote_text = str(footnote.text or "")
            footnote_markers = set(
                re.findall(r"\((\d+)\)", footnote_text)
            )
            footnote_markers |= {
                match.group(1)
                for match in re.finditer(
                    r"\bNote\s*(\d+)\b",
                    footnote_text,
                    flags=re.IGNORECASE,
                )
            }
            leading = re.match(r"\s*(\d{1,2})\s*:", footnote_text)
            if leading:
                footnote_markers.add(leading.group(1))
            if footnote_markers & markers:
                result.append(footnote)
        return sorted(result, key=lambda item: item.evidence_id)

    def footnotes_for_row(
        self,
        table_id: int,
        row_index: int,
    ) -> list[EvidenceRef]:
        result: dict[str, EvidenceRef] = {}
        for evidence in self.evidence_for_row(table_id, row_index):
            for footnote in self.footnotes_for_evidence(evidence):
                result[footnote.evidence_id] = footnote
        return [
            result[key] for key in sorted(result)
        ]

    def footnotes_for_page(self, page: int) -> list[EvidenceRef]:
        return [
            evidence for evidence in self._evidence.values()
            if evidence.kind == "footnote" and evidence.page == page
        ]

    def search(
        self,
        query: str,
        *,
        kinds: Iterable[EvidenceKind] | None = None,
        page_start: int | None = None,
        page_end: int | None = None,
        limit: int = 20,
    ) -> list[EvidenceRef]:
        query = str(query or "").strip()
        if not query:
            raise EvidenceStoreError("INVALID_QUERY", "query is empty")
        if page_start is not None and page_end is not None and page_start > page_end:
            raise EvidenceStoreError(
                "INVALID_PAGE_RANGE",
                "page_start cannot exceed page_end",
            )

        query_tokens = _tokens(query)
        query_phrase = " ".join(query_tokens)
        allowed = set(kinds) if kinds else None
        scored = []

        for evidence in self._evidence.values():
            if allowed is not None and evidence.kind not in allowed:
                continue
            if page_start is not None and evidence.page < page_start:
                continue
            if page_end is not None and evidence.page > page_end:
                continue

            text = evidence.text.lower()
            tokens = _tokens(text)
            if not tokens:
                continue

            token_hits = sum(
                1 for token in query_tokens if token in tokens
            )
            if token_hits == 0:
                continue

            phrase_bonus = 2 if query_phrase and query_phrase in text else 0
            score = token_hits + phrase_bonus
            scored.append((score, evidence))

        scored.sort(
            key=lambda item: (
                -item[0],
                item[1].kind != "table_row",
                item[1].page,
                item[1].row_index if item[1].row_index is not None else -1,
            )
        )

        return [evidence for _, evidence in scored[:max(1, int(limit))]]

    def stats(self) -> dict[str, int]:
        counts: dict[str, int] = defaultdict(int)
        for evidence in self._evidence.values():
            counts[evidence.kind] += 1
        return dict(counts)
