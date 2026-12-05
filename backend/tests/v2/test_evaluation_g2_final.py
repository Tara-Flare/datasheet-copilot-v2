"""G2 final ground-current, footnote and coverage tests."""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path

import pytest

from app.evaluation.e5_diagnostic import build_e5_missed_report
from app.evaluation.evidence_rules import (
    applicable_footnotes,
    footnote_condition_clauses,
    parse_ground_current_groups,
    parse_table_defaults,
    resolve_conditions,
)
from app.evaluation.normalization import (
    conditions_equivalent,
    to_condition_clauses,
)
from app.evaluation.review import _coverage_template
from app.evaluation.suggestions import (
    INCLUDE_DECISIONS,
    build_suggestion_package,
    load_review_suggestions,
    read_pdf_page_lines,
    repair_ground_current_group,
)
from app.parsing.pdf_ingest import PdfIngestService


PDF = Path("data/samples/TPS7A02.pdf")
CACHE = Path("data/cache/docling")
SUGGESTIONS = Path(
    "/data/data1/sys/jupyter-lab/v2-eval-runs/"
    "g2-20261205T061606Z/TPS7A02_review_suggestions.csv"
)


def _require_sources() -> None:
    if not PDF.is_file() or not CACHE.is_dir() or not SUGGESTIONS.is_file():
        pytest.skip("TPS7A02 source/suggestions fixture is not available")


class _Note:
    def __init__(self, evidence_id: str, text: str):
        self.evidence_id = evidence_id
        self.text = text


def test_comma_separated_conditions_are_split_equivalently():
    comma = to_condition_clauses(
        "VEN = 0 V, 1.5 V ≤ VIN ≤ 5.0 V, TJ = 25°C"
    )
    semicolon = to_condition_clauses(
        "VEN = 0 V; 1.5 V ≤ VIN ≤ 5.0 V; TJ = 25°C"
    )

    assert conditions_equivalent(comma, semicolon) is True


def test_table_defaults_and_row_override_precedence():
    defaults = [
        "IOUT = 1 mA",
        "TJ = -40°C to +125°C",
        "VIN = VOUT(nom) + 0.5 V",
    ]
    resolved = resolve_conditions(
        defaults,
        ["IOUT = 0 mA", "TJ = -40°C to +85°C"],
        ["IOUT = 200 mA"],
    )

    assert "IOUT = 0 mA" in resolved["effective_conditions"]
    assert "TJ = -40°C to +85°C" in resolved["effective_conditions"]
    assert resolved["condition_sources"]["IOUT"] == "row"
    assert resolved["condition_sources"]["TJ"] == "row"
    assert any(
        item["variable"] == "IOUT" and item["to"] == "row"
        for item in resolved["overrides"]
    )


def test_footnote_binding_uses_only_row_markers():
    notes = [
        _Note("fn-1", "(1) VIN = 2.0 V for VOUT ≤ 1.5 V."),
        _Note("fn-2", "(2) Load Regulation is normalized at IOUT = 1 mA."),
        _Note("fn-3", "(3) Specified by design"),
        _Note(
            "fn-4",
            "(4) Dropout is measured by ramping VIN down until "
            "VOUT = VOUT (nom) x 95%, with IOUT = 200 mA.",
        ),
    ]

    assert [n.evidence_id for n in applicable_footnotes("IGND | Ground current", notes)] == []
    assert [
        n.evidence_id
        for n in applicable_footnotes("VDO | Dropout voltage (4)", notes)
    ] == ["fn-4"]
    assert [
        n.evidence_id
        for n in applicable_footnotes(
            "ΔVOUT(ΔIOUT) | Load regulation (2) | "
            "VIN = VOUT(nom) + 0.5 V (1)",
            notes,
        )
    ] == ["fn-1", "fn-2"]
    footnote_clauses = footnote_condition_clauses(
        notes[3].text
    )
    assert "IOUT = 200 mA" in footnote_clauses
    assert any(clause.startswith("VIN = swept") for clause in footnote_clauses)


@pytest.mark.requires_data
def test_ground_current_pdf_groups_are_not_cross_contaminated():
    _require_sources()
    lines = read_pdf_page_lines(PDF, 6)
    groups = parse_ground_current_groups(lines)
    by_symbol = {group["symbol"]: group for group in groups}

    ignd_blocks = by_symbol["IGND"]["blocks"]
    assert any(
        block["values"] == ["60"]
        and any("IOUT = 0 mA" in item for item in block["conditions"])
        and any(
            "-40" in item.replace("–", "-")
            and "85" in item
            for item in block["conditions"]
        )
        for block in ignd_blocks
    )
    iout_blocks = by_symbol["IGND/IOUT"]["blocks"]
    assert any(
        block["values"] == ["1"]
        and any("5 µA" in item for item in block["conditions"])
        and block["unit"] == "%"
        for block in iout_blocks
    )
    for block in ignd_blocks + iout_blocks:
        assert not (
            "60" in block["values"] and "1" in block["values"]
        )


@pytest.mark.requires_data
def test_ground_current_repair_assigns_values_to_correct_rows():
    _require_sources()
    ingest = PdfIngestService(cache_dir=CACHE).ingest(PDF)
    lines = read_pdf_page_lines(PDF, 6)
    records = repair_ground_current_group(
        pdf_path=PDF,
        page_no=6,
        table_id=9,
        document_id=ingest.index.document_id,
        part_number=ingest.index.part_number,
        store=ingest.evidence_store,
        page_lines=lines,
    )

    repaired_60 = next(
        record for record in records
        if record["value"] == "60" and record["value_type"] == "max"
    )
    loaded_1 = next(
        record for record in records
        if record["value"] == "1" and record["value_type"] == "typ"
    )

    assert "IOUT = 0 mA" in repaired_60["conditions"]
    assert any(
        "-40" in item.replace("–", "-") and "85" in item
        for item in repaired_60["conditions"]
    )
    assert repaired_60["unit"] == "nA"
    assert repaired_60["evidence_status"] in {
        "repaired",
        "logical_fragment",
    }
    assert repaired_60["evidence_id"] == "ev-t9-r9-f0"
    assert "ev-t9-r9" in repaired_60["supersedes"]

    assert any("5 µA" in item for item in loaded_1["conditions"])
    assert loaded_1["unit"] == "%"
    assert loaded_1["evaluation_eligible"] is False
    assert loaded_1["evidence_status"] in {
        "repaired",
        "logical_fragment",
    }
    assert loaded_1["evidence_id"] == "ev-t9-r9-f1"

    assert not any(
        record["evaluation_eligible"] and record["unit"] == "%"
        for record in records
    )
    assert not any(
        record["value"] == "60"
        and any("5 µA" in item for item in record["conditions"])
        for record in records
    )


@pytest.mark.requires_data
def test_suggestion_package_counts_follow_source_decisions(tmp_path):
    _require_sources()
    package = build_suggestion_package(
        PDF,
        SUGGESTIONS,
        tmp_path / "package",
        cache_dir=CACHE,
        document_id="tps7a02",
        split="development",
    )
    suggestions = load_review_suggestions(SUGGESTIONS)
    expected = [
        row for row in suggestions
        if row["decision"] in INCLUDE_DECISIONS
        and str(row.get("proposed_value") or "").strip()
    ]
    assert package["proposed_spec_records"] == len(expected)
    assert package["proposed_spec_parameter_counts"] == {
        parameter: sum(
            1 for row in expected
            if row["parameter_identity"] == parameter
        )
        for parameter in sorted({
            row["parameter_identity"] for row in expected
        })
    }

    payload = json.loads(
        (tmp_path / "package" / "tps7a02_annotation_package.json").read_text()
    )
    rows = payload["rows"]
    drafts = payload["draft_rows"]

    assert all(row["review_status"] == "unreviewed" for row in rows)
    assert all(not row["gold_value"] for row in rows)
    assert all(draft["review_status"] == "unreviewed" for draft in drafts)
    assert all(
        draft["draft_status"] == "unreviewed" for draft in drafts
    )

    repaired_60 = next(
        row for row in drafts
        if row["suggested_value"] == "60"
        and row["suggested_value_type"] == "max"
    )
    assert repaired_60["evidence_status"] == "logical_fragment"
    assert repaired_60["primary_evidence_id"] == "ev-t9-r9-f0"
    assert "IOUT = 0 mA" in repaired_60["suggested_conditions"]
    assert any(
        "-40" in item.replace("–", "-") and "85" in item
        for item in repaired_60["effective_conditions"]
    )
    assert repaired_60["applicable_footnote_ids"] == []

    residual_1 = next(
        row for row in drafts
        if row["suggested_value"] == "1"
        and row["suggested_value_type"] == "typ"
    )
    assert residual_1["suggested_review_status"] == "reject"
    assert any(
        "5 µA" in item for item in residual_1["effective_conditions"]
    )

    dropout = next(
        row for row in drafts
        if row["parameter_identity"] == "dropout_voltage"
        and row["suggested_review_status"] == "pending"
    )
    assert "ev-fn-fn-p7-4" in dropout["applicable_footnote_ids"]
    assert "IOUT = 200 mA" in dropout["effective_conditions"]

    recommended = next(
        row for row in drafts
        if row["table_id"] == 7
        and row["suggested_review_status"] == "pending"
    )
    assert recommended["table_default_conditions"] == [
        "over operating junction temperature range (unless otherwise noted)",
        "TJ = -40°C to 125°C",
    ]
    assert all(
        "IOUT = 1 mA" not in item
        for item in recommended["table_default_conditions"]
    )

    coverage = list(csv.DictReader(
        (tmp_path / "package" / "coverage_template.csv").open(
            encoding="utf-8-sig"
        )
    ))
    assert coverage
    assert all(row["split"] == "development" for row in coverage)

    evidence = json.loads(
        (tmp_path / "package" / "evidence"
         / "tps7a02_evidence_store.repaired.json").read_text()
    )
    assert any(
        row["value"] == "60" and row["value_type"] == "max"
        for row in evidence["repaired_evidence"]
    )
    mapping = json.loads(
        (tmp_path / "package" / "mapping"
         / "tps7a02_evidence_map.json").read_text()
    )
    assert any(
        row["evidence_status"] in {"repaired", "logical_fragment"}
        and row["value"] == "60"
        for row in mapping["records"]
    )


def test_coverage_template_uses_package_split():
    package = {
        "document_id": "doc",
        "split": "development",
        "rows": [
            {"table_id": 7, "scope_class": "specification"},
            {"table_id": 9, "scope_class": "specification"},
        ],
    }
    rows = _coverage_template(package, document_id="doc")
    assert rows
    assert all(row["split"] == "development" for row in rows)

    package["split"] = "test"
    rows = _coverage_template(package, document_id="doc")
    assert all(row["split"] == "test" for row in rows)


@pytest.mark.requires_data
def test_e5_missed_diagnostic_uses_unreviewed_suggestions(tmp_path):
    _require_sources()
    run_root = os.getenv("V2_E5_RUN_ROOT", "")
    if not run_root or not Path(run_root).is_dir():
        pytest.skip("V2_E5_RUN_ROOT is not set")
    package = build_suggestion_package(
        PDF,
        SUGGESTIONS,
        tmp_path / "package",
        cache_dir=CACHE,
        document_id="tps7a02",
        split="development",
    )
    report = build_e5_missed_report(
        tmp_path / "package" / "tps7a02_annotation_package.json",
        run_root,
        tmp_path / "reports",
    )

    assert report["diagnostic_only"] is True
    assert report["gold_record_count"] == package["proposed_spec_records"]
    content = report["reports"]["content"]
    assert content["tp"] > 0
    assert content["fn"] >= 1
    missing_values = {
        (item["parameter_identity"], item["value"], item["value_type"])
        for item in json.loads(
            (tmp_path / "reports" / "e5_missed_report.json").read_text()
        )["reports"]["content"]["missing"]
    }
    assert ("quiescent_current", "60", "max") in missing_values
