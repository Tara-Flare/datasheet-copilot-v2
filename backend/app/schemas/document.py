"""V2 document index and evidence schemas.

These models are independent from the V1 extraction schema on purpose:
V1 `ParameterEvidence` requires table_id/row_index, while V2 must be able to
represent plain text and footnote evidence without inventing row indices.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


EvidenceKind = Literal["table", "table_row", "text", "footnote"]


class SectionEntry(BaseModel):
    section_id: str
    title: str
    page: int
    text: str
    bbox: list[float] | None = None
    source_hash: str
    table_ids: list[int] = Field(default_factory=list)


class TableRowFragment(BaseModel):
    """A logical row split out of one merged physical row."""

    row_index: int
    fragment_index: int
    cells: list[str] = Field(default_factory=list)
    source_cell_ids: list[int] = Field(default_factory=list)


class TableEntry(BaseModel):
    table_id: int
    page_numbers: list[int]
    section_id: str | None = None
    columns: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)
    fragments: list[TableRowFragment] = Field(default_factory=list)
    row_count: int = 0
    column_count: int = 0
    source_hash: str
    raw_table_available: bool = False
    footnote_markers: list[str] = Field(default_factory=list)

    def fragments_for_row(self, row_index: int) -> list[TableRowFragment]:
        return [
            fragment
            for fragment in self.fragments
            if fragment.row_index == row_index
        ]


class FootnoteEntry(BaseModel):
    footnote_id: str
    marker: str
    page: int
    text: str
    source_hash: str
    table_ids: list[int] = Field(default_factory=list)


class EvidenceRef(BaseModel):
    evidence_id: str
    document_id: str
    kind: EvidenceKind
    page: int
    page_numbers: list[int] = Field(default_factory=list)
    section_id: str | None = None
    table_id: int | None = None
    table_ids: list[int] = Field(default_factory=list)
    row_index: int | None = None
    fragment_index: int | None = None
    cell_ids: list[int] = Field(default_factory=list)
    bbox: list[float] | None = None
    text: str = ""
    source_hash: str
    part_number: str | None = None
    variant: str | None = None
    raw_fields: dict[str, str] = Field(default_factory=dict)
    parameter_name: str | None = None
    raw_value: str | None = None
    raw_unit: str | None = None
    test_conditions: str | None = None


class DocumentIndex(BaseModel):
    document_id: str
    filename: str
    pdf_sha256: str
    part_number: str | None = None
    variants: list[str] = Field(default_factory=list)
    page_count: int
    sections: list[SectionEntry] = Field(default_factory=list)
    tables: list[TableEntry] = Field(default_factory=list)
    footnotes: list[FootnoteEntry] = Field(default_factory=list)
    source_hash: str
    # Populated by the PDF ingest layer; empty for directly injected indexes.
    pdf_ingest_version: str | None = None
    pdf_parse_config: dict[str, Any] = Field(default_factory=dict)

    def get_table(self, table_id: int) -> TableEntry | None:
        for table in self.tables:
            if table.table_id == table_id:
                return table
        return None

    def get_section(self, section_id: str) -> SectionEntry | None:
        for section in self.sections:
            if section.section_id == section_id:
                return section
        return None
