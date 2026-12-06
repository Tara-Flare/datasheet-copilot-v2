"""G6 regression tests for evaluator scopes, section/table mapping and units."""

from __future__ import annotations

from pathlib import Path

from app.evaluation.coverage import CoverageManager
from app.evaluation.metrics import compute_metrics
from app.evaluation.schemas import (
    CoverageEntry,
    GoldDataset,
    GoldDocument,
    PredictionRecord,
    UnitSpec,
    ValueSpec,
    EvidenceBundle,
    EvidenceSpec,
)
from app.evaluation.evidence_rules import resolve_conditions
from app.evaluation.review import _scoped_condition_clauses
from app.evaluation.normalization import to_condition_clauses
from app.parsing.document_index import (
    _is_heading,
    _section_for_table,
    build_index_and_evidence,
)
from app.schemas.document import SectionEntry
from app.tools.datasheet import DatasheetTools
from app.validation.v2_validator import (
    condition_clauses,
    footnote_markers_for_evidence,
)
from app.schemas.document import EvidenceRef
from app.skills.schema import (
    _condition_has_disabled,
    _condition_has_enabled,
)


def _prediction(
    *,
    document_id: str = "doc_x",
    parameter: str = "shutdown_current",
    table_id: int = 2,
) -> PredictionRecord:
    return PredictionRecord(
        prediction_id=f"p-{parameter}",
        document_id=document_id,
        parameter_identity=parameter,
        value_type="typ",
        value=ValueSpec(raw="1", numeric="1"),
        unit=UnitSpec(raw="uA"),
        source_scope=f"table:{table_id}",
        stage="candidate",
        evidence=EvidenceBundle(primary=EvidenceSpec(
            kind="table_row",
            evidence_id="ev-t2-r0",
            table_id=table_id,
            row_index=0,
        )),
    )


def _dataset(coverage_status: str) -> GoldDataset:
    document = GoldDocument(
        document_id="doc_x",
        sample_id="sample",
        page_count=1,
        split="test",
    )
    coverage = [
        CoverageEntry(
            document_id="doc_x",
            parameter_identity=parameter,
            source_scope="table:2",
            status=coverage_status,
            reason="test",
            gold_record_count=0,
            expected_scope="specification",
            split="test",
        )
        for parameter in (
            "input_voltage",
            "output_voltage",
            "output_current",
            "quiescent_current",
            "dropout_voltage",
            "shutdown_current",
        )
    ]
    return GoldDataset(
        dataset_version="test",
        documents=[document],
        records=[],
        coverage=coverage,
        splits={"test": ["doc_x"]},
    )


def test_confirmed_absent_prediction_is_false_positive():
    dataset = _dataset("confirmed_absent")
    metrics = compute_metrics(
        dataset.records,
        [_prediction()],
        stage="candidate",
        coverage=CoverageManager(dataset),
    )
    assert metrics["official"]["fp"] == 1
    assert metrics["official"]["tp"] == 0
    assert metrics["out_of_scope_predictions"] == []


def test_true_out_of_scope_prediction_is_not_false_positive():
    dataset = _dataset("out_of_scope")
    metrics = compute_metrics(
        dataset.records,
        [_prediction()],
        stage="candidate",
        coverage=CoverageManager(dataset),
    )
    assert metrics["official"]["fp"] == 0
    assert len(metrics["out_of_scope_predictions"]) == 1


def test_condition_scope_uses_table_and_footnote_provenance():
    clauses = to_condition_clauses(
        "VIN = VR + 1V; TA = +25°C; IL = 250 mA; Note 1"
    )
    scoped = _scoped_condition_clauses(
        clauses,
        row={
            "table_default_conditions": "VIN = VR + 1V; TA = +25°C",
            "row_conditions": "IL = 250 mA",
            "footnote_conditions": "Note 1",
            "condition_sources": {},
        },
    )
    by_text = {item.raw_text.lower(): item.scope for item in scoped}
    assert by_text["vin = vr + 1v"] == "table"
    assert by_text["ta = +25°c"] == "table"
    assert by_text["il = 250 ma"] == "row"
    assert by_text["note 1"] == "footnote"


def test_generic_capability_headings_are_recognized():
    assert _is_heading("DC CHARACTERISTICS")
    assert _is_heading("ELECTRICAL SPECIFICATIONS")
    assert _is_heading("6.3 Recommended Operating Conditions")
    assert not _is_heading("MIN NOM MAX UNIT")
    assert not _is_heading("SPX3819M5-L/TR")
    assert not _is_heading("0.2 • VIN = VEN = VOUT +1 <= 8V")


def test_table_uses_nearest_preceding_heading():
    sections = [
        SectionEntry(
            section_id="sec-1",
            title="6 Specifications",
            page=4,
            text="",
            bbox=[50, 70, 200, 90],
            source_hash="a",
        ),
        SectionEntry(
            section_id="sec-2",
            title="6.1 Absolute Maximum Ratings",
            page=4,
            text="",
            bbox=[50, 95, 300, 110],
            source_hash="b",
        ),
        SectionEntry(
            section_id="sec-3",
            title="6.3 Recommended Operating Conditions",
            page=4,
            text="",
            bbox=[50, 400, 300, 415],
            source_hash="c",
        ),
    ]
    table = {"page_numbers": [4]}
    raw_table = {
        "table_bbox": {
            "coord_origin": "BOTTOMLEFT",
            "l": 50,
            "r": 500,
            "b": 300,
            "t": 360,
        }
    }
    assert _section_for_table(
        sections,
        table,
        raw_table,
        {4: 792.0},
    ) == "sec-3"


class _FakePDFParser:
    def parse(self, pdf_path):
        return {
            "filename": Path(pdf_path).name,
            "page_count": 1,
            "pages": [{
                "page": 1,
                "width": 612,
                "height": 792,
                "text": "DC CHARACTERISTICS\nPreamble\nPARAMETER MIN TYP MAX UNIT",
                "blocks": [
                    {
                        "text": "DC CHARACTERISTICS",
                        "bbox": [50, 50, 200, 65],
                    },
                    {
                        "text": "Preamble",
                        "bbox": [50, 70, 300, 85],
                    },
                ],
            }],
        }


def test_read_table_uses_units_alias_and_full_temperature(tmp_path):
    pdf = tmp_path / "sample.pdf"
    pdf.write_bytes(b"%PDF-1.4\n% synthetic\n")
    tables = [{
        "table_id": 1,
        "page_numbers": [1],
        "columns": ["Parameter", "Typ.", "Units", "Conditions", ""],
        "rows": [["Dropout Voltage", "10", "mV", "IL = 100 mA", "·"]],
        "row_count": 1,
        "column_count": 5,
    }]
    raw = {"tables": [{
        "table_id": 1,
        "table_bbox": {
            "coord_origin": "TOPLEFT",
            "l": 50,
            "r": 500,
            "t": 100,
            "b": 200,
        },
    }]}
    index, store = build_index_and_evidence(
        pdf,
        tables=tables,
        raw_structure=raw,
        pdf_parser=_FakePDFParser(),
    )
    tools = DatasheetTools(index, store)
    output = tools.read_table({"table_id": 1})
    assert output.rows[0].raw_unit == "mV"
    assert output.rows[0].full_temperature is True
    assert output.section_title == "DC CHARACTERISTICS"


def test_variable_aliases_and_enable_gates():
    assert condition_clauses("IL = 100 uA") == condition_clauses(
        "ILOAD = 100 uA"
    )
    assert _condition_has_enabled("enabled")
    assert _condition_has_disabled("disabled")
    assert not _condition_has_enabled("ven=0.9v")
    assert not _condition_has_disabled("ven<=0.4v")


def test_note_style_footnote_markers():
    evidence = EvidenceRef(
        evidence_id="ev-t2-r7",
        document_id="doc",
        kind="table_row",
        page=1,
        table_id=2,
        row_index=7,
        text="Dropout Voltage (VIN-VOUT) 2 | 10 | 60 | mV",
        source_hash="x",
        parameter_name="Dropout Voltage (VIN-VOUT) 2",
    )
    assert footnote_markers_for_evidence(evidence) == {"2"}


def test_row_condition_overrides_table_condition():
    resolved = resolve_conditions(
        ["IOUT = 10 mA", "TJ = -40°C to +125°C"],
        ["IOUT = 300 mA"],
        [],
    )
    assert "IOUT = 10 mA" not in resolved["effective_conditions"]
    assert "IOUT = 300 mA" in resolved["effective_conditions"]
