"""Regression tests for the compact model-facing tool payload."""

from __future__ import annotations

import json

from app.tools.registry import ToolExecutor, ToolRegistry


def _executor(tools):
    return ToolExecutor(ToolRegistry(tools), max_calls=10)


def test_read_table_compact_preserves_min_typ_max_and_conditions(
    tps7a02_tools,
):
    executor = _executor(tps7a02_tools)
    result = executor.execute(
        "read_table",
        {"table_id": 9, "row_indices": [15, 18, 25]},
    )

    assert result.ok is True
    full_rows = {row["row_index"]: row for row in result.data["rows"]}
    compact_rows = {
        row["row_index"]: row for row in result.model_data["rows"]
    }

    # Full internal evidence still carries raw_fields/cells for validation.
    assert full_rows[15]["raw_fields"]["MIN"] == "240"
    assert full_rows[15]["raw_fields"]["TYP"] == "450"
    assert full_rows[15]["raw_fields"]["MAX"] == "750"
    assert full_rows[18]["cells"]
    assert full_rows[18]["evidence_ref"]["source_hash"]

    # The model sees only value fields, unit, conditions and evidence identity.
    row15 = compact_rows[15]
    assert row15["values"] == {
        "MIN": "240",
        "TYP": "450",
        "MAX": "750",
    }
    assert row15["unit"] == "mA"
    assert "raw_fields" not in row15
    assert "cells" not in row15

    row18 = compact_rows[18]
    assert row18["values"] == {"MAX": "1050"}
    assert row18["unit"] == "mV"
    assert row18["test_conditions"] == (
        "TJ = -40°C to +85°C | 0.8 V ≤ VOUT < 1.0 V"
    )
    assert row18["evidence_ref"]["evidence_id"] == "ev-t9-r18"
    assert row18["evidence_ref"]["table_id"] == 9
    assert row18["evidence_ref"]["row_index"] == 18
    assert "text" not in row18["evidence_ref"]
    assert "source_hash" not in row18["evidence_ref"]

    row25 = compact_rows[25]
    assert row25["values"] == {"MAX": "1100"}
    assert row25["unit"] == "mV"
    assert row25["test_conditions"] == (
        "TJ = -40°C to +125°C | 0.8 V ≤ VOUT < 1.0 V"
    )
    assert row25["evidence_ref"]["evidence_id"] == "ev-t9-r25"


def test_read_table_compact_keeps_footnotes_and_table_identity(
    tps7a02_tools,
):
    executor = _executor(tps7a02_tools)
    result = executor.execute(
        "read_table",
        {"table_id": 9, "row_indices": [18]},
    )

    model = result.model_data
    assert model["table_id"] == 9
    assert model["page_numbers"] == [6]
    assert model["section_id"] == "sec-p6-1"
    assert model["evidence_ref"]["evidence_id"] == "ev-table-9"
    assert "text" not in model["evidence_ref"]
    assert "source_hash" not in model["evidence_ref"]

    notes = {
        note["evidence_id"]: note for note in model["footnotes"]
    }
    note4 = notes["ev-fn-fn-p7-4"]
    assert note4["page"] == 7
    assert note4["table_ids"] == [9]
    assert "Dropout is measured" in note4["text"]

    # Full internal footnote retains the hash for final Candidate evidence.
    full_note4 = next(
        note
        for note in result.data["footnotes"]
        if note["evidence_id"] == "ev-fn-fn-p7-4"
    )
    assert full_note4["source_hash"]


def test_full_table_read_is_compacted_without_losing_rows(tps7a02_tools):
    executor = _executor(tps7a02_tools)
    result = executor.execute("read_table", {"table_id": 9})

    full_text = json.dumps(result.data, ensure_ascii=False)
    model_text = json.dumps(result.model_data, ensure_ascii=False)

    # Logical fragments (dropout row 30 and the ground-current group) expand
    # the model-facing rows without dropping any source rows.
    assert len(result.model_data["rows"]) == len(result.data["rows"])
    assert len(result.model_data["rows"]) >= 36
    assert len(model_text) < len(full_text) * 0.4
    assert {18, 25, 30}.issubset(
        {row["row_index"] for row in result.model_data["rows"]}
    )

    row18 = next(
        row
        for row in result.model_data["rows"]
        if row["row_index"] == 18
    )
    assert row18["values"] == {"MAX": "1050"}
    assert row18["unit"] == "mV"
    assert row18["test_conditions"] == (
        "TJ = -40°C to +85°C | 0.8 V ≤ VOUT < 1.0 V"
    )
    assert row18["evidence_ref"]["evidence_id"] == "ev-t9-r18"

    row30 = [
        row
        for row in result.model_data["rows"]
        if row["row_index"] == 30
    ]
    assert [row["fragment_index"] for row in row30] == [0, 1]
    assert [row["source_row_index"] for row in row30] == [30, 30]
    assert [row["values"] for row in row30] == [
        {"MAX": "360"},
        {"MAX": "310"},
    ]
    assert [row["test_conditions"] for row in row30] == [
        "TJ = -40°C to +125°C | 2.5 V ≤ VOUT < 3.3 V",
        "TJ = -40°C to +125°C | 3.3 V ≤ VOUT ≤ 5.0 V",
    ]
    assert [
        row["evidence_ref"]["evidence_id"] for row in row30
    ] == ["ev-t9-r30-f0", "ev-t9-r30-f1"]


def test_search_and_footnote_results_are_compact(tps7a02_tools):
    executor = _executor(tps7a02_tools)

    search = executor.execute(
        "search_tables",
        {"query": "dropout voltage"},
    )
    assert search.ok is True
    top = search.model_data["results"][0]
    assert top["table_id"] == 9
    assert top["page_numbers"] == [6]
    assert 18 in top["matched_rows"]
    assert top["evidence_ref"]["evidence_id"] == "ev-t9-r18"
    assert "columns" not in top
    assert "text" not in top["evidence_ref"]
    assert "source_hash" not in top["evidence_ref"]

    notes = executor.execute(
        "read_footnotes",
        {"table_id": 9},
    )
    assert notes.ok is True
    note4 = next(
        note
        for note in notes.model_data["footnotes"]
        if note["evidence_id"] == "ev-fn-fn-p7-4"
    )
    assert note4["page"] == 7
    assert "Dropout is measured" in note4["text"]

    sections = executor.execute(
        "search_sections",
        {"query": "electrical characteristics"},
    )
    assert sections.ok is True
    assert sections.model_data["results"]
    assert all(
        len(item["excerpt"]) <= 240
        for item in sections.model_data["results"]
    )
