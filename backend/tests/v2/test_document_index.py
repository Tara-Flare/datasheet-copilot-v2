"""Unit tests for V2 DocumentIndex and EvidenceStore."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.parsing.document_index import build_index_and_evidence
from app.parsing.evidence_store import EvidenceStoreError
from app.tools.datasheet import DatasheetTools, ToolError


class FakePDFParser:
    def parse(self, pdf_path):
        return {
            "filename": Path(pdf_path).name,
            "page_count": 3,
            "status": "parsed",
            "pages": [
                {
                    "page": 1,
                    "text": "1 Features\nSynthetic device overview\nTable 1-1. Example\n",
                    "blocks": [
                        {
                            "text": "1 Features",
                            "bbox": [10, 10, 100, 20],
                        }
                    ],
                },
                {
                    "page": 2,
                    "text": (
                        "6.5 Electrical Characteristics\n"
                        "PARAMETER TEST CONDITIONS MIN TYP MAX UNIT\n"
                        "Dropout voltage(1) IOUT=1mA 200 mV\n"
                    ),
                    "blocks": [
                        {
                            "text": "6.5 Electrical Characteristics",
                            "bbox": [10, 40, 200, 50],
                        }
                    ],
                },
                {
                    "page": 3,
                    "text": "(1) Footnote text for synthetic table",
                    "blocks": [],
                },
            ],
        }


def make_tables():
    return [
        {
            "table_id": 1,
            "page_numbers": [2],
            "columns": [
                "PARAMETER",
                "TEST CONDITIONS",
                "MIN",
                "TYP",
                "MAX",
                "UNIT",
            ],
            "rows": [
                [
                    "Dropout voltage(1)",
                    "IOUT = 1 mA",
                    "",
                    "200",
                    "",
                    "mV",
                ]
            ],
            "row_count": 1,
            "column_count": 6,
        }
    ]


@pytest.fixture()
def synthetic_index(tmp_path):
    pdf = tmp_path / "sample.pdf"
    pdf.write_bytes(b"%PDF-1.4\n% synthetic\n")
    return build_index_and_evidence(
        pdf,
        tables=make_tables(),
        pdf_parser=FakePDFParser(),
    )


def test_document_index_identity_and_sections(synthetic_index):
    index, _ = synthetic_index

    assert index.document_id.startswith("doc_")
    assert len(index.document_id) > 12
    assert index.filename == "sample.pdf"
    assert index.page_count == 3
    assert index.part_number == "sample"
    assert any(section.page == 1 and "Features" in section.title
               for section in index.sections)
    electrical = [
        section for section in index.sections
        if section.page == 2 and "Electrical Characteristics" in section.title
    ]
    assert electrical
    assert electrical[0].source_hash


def test_document_index_table_and_footnote(synthetic_index):
    index, _ = synthetic_index
    table = index.get_table(1)

    assert table is not None
    assert table.page_numbers == [2]
    assert table.section_id is not None
    assert table.row_count == 1
    assert table.footnote_markers == ["(1)"]
    assert index.footnotes[0].marker == "(1)"
    assert index.footnotes[0].table_ids == [1]


def test_evidence_store_table_row_and_text(synthetic_index):
    _, store = synthetic_index
    row = store.get("ev-t1-r0")
    section = store.section_evidence("sec-p2-1")

    assert row.kind == "table_row"
    assert row.table_id == 1
    assert row.row_index == 0
    assert row.parameter_name == "Dropout voltage(1)"
    assert row.raw_value == "TYP=200"
    assert row.raw_unit == "mV"
    assert row.test_conditions == "IOUT = 1 mA"
    assert row.source_hash

    assert section.kind == "text"
    assert section.table_id is None
    assert section.row_index is None
    assert "Electrical Characteristics" in section.text


def test_evidence_store_search_and_missing(synthetic_index):
    _, store = synthetic_index

    rows = store.search("dropout voltage", kinds={"table_row"})
    assert rows
    assert rows[0].evidence_id == "ev-t1-r0"

    with pytest.raises(EvidenceStoreError) as exc:
        store.get("ev-missing")
    assert exc.value.code == "EVIDENCE_NOT_FOUND"


def test_tools_search_and_read_table(synthetic_index):
    index, store = synthetic_index
    tools = DatasheetTools(index, store)

    result = tools.search_tables("dropout voltage")
    assert result.found is True
    assert result.results[0].table_id == 1
    assert result.results[0].evidence_ref.row_index == 0

    table = tools.read_table({"table_id": 1, "row_indices": [0]})
    assert table.rows[0].parameter_name == "Dropout voltage(1)"
    assert table.rows[0].raw_unit == "mV"
    assert table.footnotes[0].text.startswith("(1)")

    assert tools.trace[-1].tool_name == "read_table"
    assert tools.trace[-1].status == "ok"


def test_tools_footnotes_and_invalid_cases(synthetic_index):
    index, store = synthetic_index
    tools = DatasheetTools(index, store)

    notes = tools.read_footnotes({"table_id": 1})
    assert notes.found is True
    assert notes.footnotes[0].page == 3

    no_notes = tools.read_footnotes({"page_number": 1})
    assert no_notes.found is False

    with pytest.raises(ToolError) as exc:
        tools.read_table({"table_id": 999})
    assert exc.value.code == "TABLE_NOT_FOUND"

    with pytest.raises(ToolError) as exc:
        tools.read_table({"table_id": 1, "row_indices": [9]})
    assert exc.value.code == "ROW_OUT_OF_RANGE"

    with pytest.raises(ToolError) as exc:
        tools.search_tables({"query": ""})
    assert exc.value.code == "INVALID_ARGUMENT"


def test_evidence_store_derives_identity_from_unlabeled_columns(
    tmp_path,
):
    pdf = tmp_path / "operating.pdf"
    pdf.write_bytes(b"%PDF-1.4\n% synthetic\n")
    tables = [
        {
            "table_id": 1,
            "page_numbers": [2],
            "columns": ["", "", "MIN", "NOM", "MAX", "UNIT"],
            "rows": [
                ["VIN", "Input voltage", "1.5", "", "6.0", "V"],
                ["VOUT", "Output voltage", "0.8", "", "5.0", "V"],
                ["IOUT", "Output current", "0", "", "200", "mA"],
            ],
            "row_count": 3,
            "column_count": 6,
        }
    ]
    index, store = build_index_and_evidence(
        pdf,
        tables=tables,
        pdf_parser=FakePDFParser(),
    )

    assert store.get("ev-t1-r0").parameter_name == (
        "VIN | Input voltage"
    )
    assert store.get("ev-t1-r1").parameter_name == (
        "VOUT | Output voltage"
    )
    assert store.get("ev-t1-r2").parameter_name == (
        "IOUT | Output current"
    )
    assert store.get("ev-t1-r0").raw_value == "MIN=1.5; MAX=6.0"
