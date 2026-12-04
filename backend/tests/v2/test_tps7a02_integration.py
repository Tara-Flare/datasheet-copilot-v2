"""Real TPS7A02 integration tests for V2 index, evidence, and tools."""

from __future__ import annotations

import pytest

from app.tools.datasheet import DatasheetTools


pytestmark = pytest.mark.requires_data


def test_tps7a02_index_is_traceable(tps7a02_index):
    index, store = tps7a02_index

    assert index.part_number == "TPS7A02"
    assert index.page_count == 48
    assert index.pdf_sha256.startswith("ed213c153f1db847")
    assert len(index.variants) == 3
    assert index.get_table(9) is not None
    assert index.get_table(9).page_numbers == [6]
    assert index.get_table(9).section_id is not None
    assert "Electrical Characteristics" in (
        index.get_section(index.get_table(9).section_id).title
    )
    assert store.stats()["table_row"] > 0
    assert store.stats()["footnote"] > 0


def test_tps7a02_search_tables_dropout_voltage(tps7a02_tools):
    result = tps7a02_tools.search_tables("dropout voltage")

    assert result.found is True
    assert result.results
    top = result.results[0]
    assert top.table_id == 9
    assert top.page_numbers == [6]
    assert 18 in top.matched_rows
    assert top.evidence_ref.evidence_id == "ev-t9-r18"
    assert top.evidence_ref.page == 6
    assert top.evidence_ref.table_id == 9
    assert top.evidence_ref.row_index == 18
    assert "Dropout voltage" in (top.evidence_ref.parameter_name or "")
    assert top.evidence_ref.source_hash


def test_tps7a02_read_table_merged_unit_and_conditions(tps7a02_tools):
    result = tps7a02_tools.read_table({
        "table_id": 9,
        "row_indices": [18, 25],
    })

    assert result.table_id == 9
    assert result.page_numbers == [6]
    assert len(result.rows) == 2

    first = result.rows[0]
    assert first.row_index == 18
    assert "VDO" in (first.parameter_name or "")
    assert "Dropout voltage" in (first.parameter_name or "")
    assert first.raw_value == "MAX=1050"
    assert first.raw_unit == "mV"
    assert first.test_conditions == (
        "TJ = -40°C to +85°C | 0.8 V ≤ VOUT < 1.0 V"
    )
    assert first.raw_fields["UNIT"] == "mV"
    assert first.evidence_ref.cell_ids

    second = result.rows[1]
    assert second.row_index == 25
    assert second.raw_value == "MAX=1100"
    assert second.raw_unit == "mV"
    assert second.test_conditions == (
        "TJ = -40°C to +125°C | 0.8 V ≤ VOUT < 1.0 V"
    )


def test_tps7a02_merged_cell_values_are_grounded(tps7a02_index):
    index, _ = tps7a02_index
    table = index.get_table(9)

    assert table.rows[18] == [
        "VDO",
        "Dropout voltage (4)",
        "TJ = -40°C to +85°C",
        "0.8 V ≤ VOUT < 1.0 V",
        "",
        "",
        "1050",
        "mV",
    ]
    assert table.rows[25] == [
        "VDO",
        "Dropout voltage (4)",
        "TJ = -40°C to +125°C",
        "0.8 V ≤ VOUT < 1.0 V",
        "",
        "",
        "1100",
        "mV",
    ]
    # The merged UNIT cell must not leak into an unrelated parameter block.
    assert table.rows[31][7] == "dB"


def test_tps7a02_row30_fragments_preserve_source(tps7a02_index):
    index, store = tps7a02_index
    table = index.get_table(9)
    fragments = table.fragments_for_row(30)

    assert [fragment.fragment_index for fragment in fragments] == [0, 1]
    assert fragments[0].cells[3] == "2.5 V ≤ VOUT < 3.3 V"
    assert fragments[0].cells[6] == "360"
    assert fragments[0].cells[7] == "mV"
    assert fragments[1].cells[3] == "3.3 V ≤ VOUT ≤ 5.0 V"
    assert fragments[1].cells[6] == "310"
    assert fragments[1].cells[7] == "mV"
    assert fragments[0].source_cell_ids == [96, 120, 121]
    assert fragments[1].source_cell_ids == [96, 120, 121]

    # The original merged physical row is still retained.
    assert "2.5 V ≤ VOUT < 3.3 V 3.3 V ≤ VOUT ≤ 5.0 V" in table.rows[30]
    assert "360 310" in table.rows[30]

    refs = store.evidence_for_row(9, 30)
    assert [ref.evidence_id for ref in refs] == [
        "ev-t9-r30-f0",
        "ev-t9-r30-f1",
    ]
    assert [ref.fragment_index for ref in refs] == [0, 1]
    assert refs[0].row_index == 30
    assert refs[0].raw_value == "MAX=360"
    assert refs[0].raw_unit == "mV"
    assert refs[0].test_conditions == (
        "TJ = -40°C to +125°C | 2.5 V ≤ VOUT < 3.3 V"
    )
    assert refs[1].raw_value == "MAX=310"
    assert refs[1].test_conditions == (
        "TJ = -40°C to +125°C | 3.3 V ≤ VOUT ≤ 5.0 V"
    )
    assert refs[0].cell_ids == [91, 92, 96, 109, 120, 121]
    assert refs[1].cell_ids == [91, 92, 96, 109, 120, 121]
    assert refs[0].source_hash
    assert refs[1].source_hash


def test_tps7a02_read_table_row30_returns_two_logical_rows(tps7a02_tools):
    result = tps7a02_tools.read_table({
        "table_id": 9,
        "row_indices": [30],
    })

    assert len(result.rows) == 2
    first, second = result.rows

    assert first.row_index == 30
    assert first.fragment_index == 0
    assert first.source_row_index == 30
    assert first.raw_value == "MAX=360"
    assert first.raw_unit == "mV"
    assert first.test_conditions == (
        "TJ = -40°C to +125°C | 2.5 V ≤ VOUT < 3.3 V"
    )
    assert first.evidence_ref.evidence_id == "ev-t9-r30-f0"
    assert first.evidence_ref.fragment_index == 0

    assert second.row_index == 30
    assert second.fragment_index == 1
    assert second.source_row_index == 30
    assert second.raw_value == "MAX=310"
    assert second.raw_unit == "mV"
    assert second.test_conditions == (
        "TJ = -40°C to +125°C | 3.3 V ≤ VOUT ≤ 5.0 V"
    )
    assert second.evidence_ref.evidence_id == "ev-t9-r30-f1"
    assert second.evidence_ref.fragment_index == 1


def test_tps7a02_search_360_uses_row30_fragment(tps7a02_tools):
    result = tps7a02_tools.search_tables({"query": "360", "limit": 10})
    top = next(
        item for item in result.results if item.table_id == 9
    )

    assert 30 in top.matched_rows
    assert top.evidence_ref.evidence_id == "ev-t9-r30-f0"
    assert top.evidence_ref.fragment_index == 0
    assert "360" in top.matched_text


def test_tps7a02_footnotes_bind_to_table(tps7a02_tools):
    result = tps7a02_tools.read_footnotes({"table_id": 9})

    assert result.found is True
    assert result.table_id == 9
    assert len(result.footnotes) >= 4
    assert all(note.page == 7 for note in result.footnotes)
    assert any("Dropout is measured" in note.text for note in result.footnotes)


def test_tps7a02_search_sections(tps7a02_tools):
    result = tps7a02_tools.search_sections("electrical characteristics")

    assert result.found is True
    assert any(
        item.page == 6 and "Electrical Characteristics" in item.title
        for item in result.results
    )
    electrical = next(
        item for item in result.results if item.page == 6
    )
    assert electrical.evidence_ref.kind == "text"
    assert electrical.evidence_ref.table_id is None
    assert electrical.evidence_ref.row_index is None


def test_tps7a02_not_found_and_invalid_table(tps7a02_tools):
    missing = tps7a02_tools.search_tables("xylophonic-regulator-zzzz")
    assert missing.found is False

    with pytest.raises(Exception) as exc:
        tps7a02_tools.read_table({"table_id": 9999})
    assert getattr(exc.value, "code", None) == "TABLE_NOT_FOUND"


def test_tps7a02_actual_query_snapshot(tps7a02_tools):
    """Printable evidence snapshot for the Phase 1 delivery report."""

    result = tps7a02_tools.search_tables("dropout voltage")
    top = result.results[0]

    assert top.table_id == 9
    assert top.page_numbers == [6]
    assert top.evidence_ref.evidence_id == "ev-t9-r18"
    assert top.evidence_ref.page_numbers == [6]
    assert top.evidence_ref.source_hash
    assert top.matched_text
    assert top.columns
