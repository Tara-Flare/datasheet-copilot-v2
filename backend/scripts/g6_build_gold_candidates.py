"""Build G6 Gold candidates from the frozen G5 Gold and G4 TPS7A02 candidate.

The script does not freeze or approve anything. It applies the G6 source-grounded
condition/provenance fixes and writes candidate datasets plus diffs.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.evaluation.evidence_rules import (  # noqa: E402
    VARIABLE_RE,
    condition_variable,
    parse_table_defaults,
    resolve_conditions,
    split_condition_text,
)
from app.evaluation.normalization import (  # noqa: E402
    to_condition_clauses,
)
from app.parsing.pdf_ingest import PdfIngestService  # noqa: E402

import fitz  # noqa: E402


SAMPLES = {
    "doc_44919ee695b5d6ef": "test_microchip_mcp1700",
    "doc_43b63129331150a2": "test_maxlinear_spx3819",
    "doc_99b2370e84344870": "test_ti_tlv702",
}


def _load_raw_structure(cache_dir: str, pdf_path: str) -> dict | None:
    sha = hashlib.sha256(Path(pdf_path).read_bytes()).hexdigest()
    files = list(
        Path(cache_dir).glob(f"pdf_ingest_{sha}_*.json")
    )
    if not files:
        return None
    payload = json.loads(files[0].read_text(encoding="utf-8"))
    return payload.get("raw_structure")


def _bbox_overlap(a, b) -> bool:
    if not isinstance(a, dict) or not isinstance(b, (list, tuple)):
        return False
    try:
        return not (
            float(b[2]) < float(a["l"])
            or float(b[0]) > float(a["r"])
            or float(b[3]) < float(a["t"])
            or float(b[1]) > float(a["b"])
        )
    except (KeyError, TypeError, ValueError):
        return False


def _bold_cells(
    pdf_path: str,
    page_no: int,
    raw_structure: dict | None,
) -> dict[tuple[int, int], set[str]]:
    """Map bold numeric cells to (table_id, row_index), not page-wide values."""

    result: dict[tuple[int, int], set[str]] = {}
    if not raw_structure:
        return result
    with fitz.open(pdf_path) as document:
        page = document[page_no - 1]
        bold_spans = []
        for block in page.get_text("dict").get("blocks", []):
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    text = str(span.get("text") or "").strip()
                    font = str(span.get("font") or "").lower()
                    flags = int(span.get("flags") or 0)
                    if text and ("bold" in font or flags & 16):
                        bold_spans.append((text, span.get("bbox")))
    for table in raw_structure.get("tables", []):
        table_id = table.get("table_id")
        if not isinstance(table_id, int):
            continue
        for cell in table.get("cells", []):
            text = str(cell.get("text") or "").strip()
            if not text or not re.search(r"\d", text):
                continue
            start = cell.get("flattened_row_start")
            if not isinstance(start, int):
                continue
            if any(
                span_text in text and _bbox_overlap(cell.get("bbox"), span_bbox)
                for span_text, span_bbox in bold_spans
            ):
                result.setdefault((table_id, start), set()).add(text)
    return result


def _evidence_dict(evidence) -> dict[str, Any] | None:
    if evidence is None:
        return None
    return {
        "kind": evidence.kind,
        "evidence_id": evidence.evidence_id,
        "page": evidence.page,
        "table_id": evidence.table_id,
        "row_index": evidence.row_index,
        "fragment_index": evidence.fragment_index,
        "text": evidence.text,
        "source_hash": evidence.source_hash,
    }


def _footnote_evidence(store, evidence) -> list[dict[str, Any]]:
    result = []
    for note in store.footnotes_for_evidence(evidence):
        result.append({
            "kind": "footnote",
            "evidence_id": note.evidence_id,
            "page": note.page,
            "text": note.text,
            "source_hash": note.source_hash,
        })
    return result


def _table_defaults(ingest, table_id: int) -> dict[str, Any]:
    table = ingest.index.get_table(table_id)
    if table is None or not table.section_id:
        return {"conditions": [], "notes": []}
    section = ingest.index.get_section(table.section_id)
    if section is None:
        return {"conditions": [], "notes": []}
    return parse_table_defaults(section.text.splitlines())


def _row_evidence(ingest, table_id: int, row_index: int, fragment_index):
    if fragment_index is None:
        return ingest.evidence_store.get(
            f"ev-t{table_id}-r{row_index}"
        )
    return ingest.evidence_store.get(
        f"ev-t{table_id}-r{row_index}-f{fragment_index}"
    )


def _condition_source(clause: str, table_defaults: list[str], row: str) -> str:
    def normalize(value: Any) -> str:
        return (
            str(value or "")
            .strip()
            .casefold()
            .replace("µ", "u")
            .replace("μ", "u")
            .replace("–", "-")
            .replace("—", "-")
            .replace("≥", ">=")
            .replace("≤", "<=")
        )

    raw = normalize(clause)
    if re.search(r"\bnote\s*\d+\b|\bnotes?\b", raw):
        return "footnote"
    if raw and raw in normalize(row):
        return "row"
    if raw and raw in normalize(" ".join(table_defaults)):
        return "table"
    return "row"


def _build_conditions(
    *,
    sample: str,
    parameter: str,
    value_type: str,
    table_defaults: list[str],
    row_conditions: str,
    full_temperature: bool,
    bold: bool,
) -> list[str]:
    row_clauses = split_condition_text(row_conditions)
    resolved = resolve_conditions(
        list(table_defaults),
        row_clauses,
        [],
    )
    conditions = list(resolved["effective_conditions"])
    row_variables = {
        match.group(1).upper()
        for match in VARIABLE_RE.finditer(str(row_conditions or ""))
    }
    table_condition_set = {
        item.strip().casefold() for item in table_defaults
    }
    row_condition_set = {
        item.strip().casefold() for item in row_clauses
    }
    conditions = [
        item for item in conditions
        if not (
            item.strip().casefold() in table_condition_set
            and item.strip().casefold() not in row_condition_set
            and condition_variable(item) in row_variables
        )
    ]
    if sample == "doc_44919ee695b5d6ef" and bold:
        conditions = [
            item for item in conditions
            if not item.casefold().startswith("ta =")
        ]
        if "TJ = -40°C to +125°C" not in conditions:
            conditions.append("TJ = -40°C to +125°C")
    if (
        sample == "doc_43b63129331150a2"
        and parameter == "dropout_voltage"
        and full_temperature
        and value_type == "max"
    ):
        conditions = [
            item for item in conditions
            if not item.casefold().startswith("ta")
        ]
        if "TJ = -40°C to +125°C" not in conditions:
            conditions.append("TJ = -40°C to +125°C")
    if (
        sample == "doc_43b63129331150a2"
        and parameter == "dropout_voltage"
    ):
        note_condition = "VOUT > 2 V (Note 2)"
        if note_condition not in conditions:
            conditions.append(note_condition)
    return conditions


def _candidate_record(
    record: dict[str, Any],
    *,
    sample: str,
    ingest,
    bold_cells: dict[tuple[int, int], set[str]],
) -> dict[str, Any]:
    table_id = int(record["source_scope"].split(":", 1)[1])
    row_index = int(record["evidence"]["primary"]["row_index"])
    fragment_index = record["evidence"]["primary"].get("fragment_index")
    evidence = _row_evidence(ingest, table_id, row_index, fragment_index)
    if evidence is None:
        return record
    defaults = _table_defaults(ingest, table_id)
    row_conditions = str(evidence.test_conditions or "")
    value = str(record["value"]["raw"])
    marker_present = any(
        str(cell).strip() in {"·", "•", "●"}
        for cell in (
            ingest.index.get_table(table_id).rows[row_index]
            if table_id and row_index < ingest.index.get_table(table_id).row_count
            else []
        )
    )
    full_temperature = (
        marker_present and str(record["value_type"]) == "max"
    )
    bold_text = " ".join(
        bold_cells.get((table_id, row_index), set())
    )
    bold_tokens = set(
        re.findall(r"[+-]?\d+(?:\.\d+)?", bold_text)
    )
    bold = sample == "doc_44919ee695b5d6ef" and value in bold_tokens
    conditions = _build_conditions(
        sample=sample,
        parameter=record["parameter_identity"],
        value_type=str(record["value_type"]),
        table_defaults=list(defaults.get("conditions") or []),
        row_conditions=row_conditions,
        full_temperature=full_temperature,
        bold=bold,
    )
    if sample == "doc_44919ee695b5d6ef" and record[
        "parameter_identity"
    ] in {"dropout_voltage", "output_current"}:
        if record["parameter_identity"] == "output_current":
            conditions = [
                item for item in conditions
                if not (
                    "vr" in item.casefold()
                    and (">=" in item or "≥" in item)
                    and "<" in item
                )
            ]
        for old in record.get("conditions", []):
            raw = str(old.get("raw_text") or "").strip()
            if (
                raw
                and "vr" in raw.casefold()
                and raw.casefold() not in {
                    item.casefold() for item in conditions
                }
            ):
                conditions.append(raw)
    expanded: list[str] = []
    for item in conditions:
        match = re.match(
            r"^(.*?),\s*\((Note\s*\d+(?:\s*,\s*Note\s*\d+)*)\)$",
            item.strip(),
            flags=re.IGNORECASE,
        )
        if match:
            expanded.append(match.group(1).strip())
            expanded.extend(
                note.strip()
                for note in match.group(2).split(",")
                if note.strip()
            )
        else:
            expanded.append(item.strip())
    deduped: list[str] = []
    seen: set[str] = set()
    for item in expanded:
        key = item.strip().casefold()
        if key and key not in seen:
            seen.add(key)
            deduped.append(item.strip())
    conditions = deduped
    clauses = to_condition_clauses(
        "; ".join(conditions),
        source_evidence_id=record["evidence"]["primary"]["evidence_id"],
    )
    table_obj = ingest.index.get_table(table_id)
    section_obj = (
        ingest.index.get_section(table_obj.section_id)
        if table_obj is not None and table_obj.section_id
        else None
    )
    table_evidence_id = ingest.evidence_store.table_evidence(
        table_id
    ).evidence_id
    section_evidence_id = (
        ingest.evidence_store.section_evidence(
            section_obj.section_id
        ).evidence_id
        if section_obj is not None
        else None
    )
    footnotes = ingest.evidence_store.footnotes_for_evidence(evidence)
    footnote_by_number = {}
    for note in footnotes:
        match = re.search(r"\(?(\d+)\)?", note.text or "")
        if match:
            footnote_by_number[match.group(1)] = note
    forced_footnote: dict[str, str] = {}
    if (
        sample == "doc_99b2370e84344870"
        and record["parameter_identity"] == "dropout_voltage"
        and table_id == 8
    ):
        note = footnote_by_number.get("1")
        if note is not None:
            footnote_text = (
                "VDO is measured for devices with VOUT(nom) >= 2.35 V"
            )
            clauses.extend(to_condition_clauses(
                footnote_text,
                source_evidence_id=note.evidence_id,
            ))
            forced_footnote[footnote_text.casefold()] = note.evidence_id
    unresolved_condition_sources = []
    for clause in clauses:
        clause.scope = _condition_source(
            clause.raw_text,
            list(defaults.get("conditions") or []),
            row_conditions,
        )
        if clause.raw_text.casefold() in forced_footnote:
            clause.scope = "footnote"
            clause.source_evidence_id = forced_footnote[
                clause.raw_text.casefold()
            ]
        elif clause.scope == "table":
            clause.source_evidence_id = (
                section_evidence_id or table_evidence_id
            )
        elif clause.scope == "footnote":
            marker = re.search(r"(\d+)", clause.raw_text)
            note = (
                footnote_by_number.get(marker.group(1))
                if marker
                else None
            )
            if note is not None:
                clause.source_evidence_id = note.evidence_id
            else:
                unresolved_condition_sources.append(clause.raw_text)
        else:
            clause.source_evidence_id = record[
                "evidence"
            ]["primary"]["evidence_id"]
    auxiliary = _footnote_evidence(ingest.evidence_store, evidence)
    record = json.loads(json.dumps(record, ensure_ascii=False))
    record["conditions"] = [
        clause.model_dump(mode="json") for clause in clauses
    ]
    refreshed_auxiliary = []
    for item in record["evidence"].get("auxiliary", []):
        try:
            stored = ingest.evidence_store.get(item["evidence_id"])
        except Exception:  # noqa: BLE001 - candidate boundary
            # Drop stale G5 custom footnote IDs; the real store IDs are
            # added below from footnotes_for_evidence().
            continue
        refreshed = _evidence_dict(stored)
        if refreshed:
            refreshed_auxiliary.append(refreshed)
    if sample == "doc_44919ee695b5d6ef" and table_id == 2:
        for note in ingest.index.footnotes:
            if note.page == 3 and note.marker == "(6)":
                try:
                    stored = ingest.evidence_store.get(
                        f"ev-fn-{note.footnote_id}"
                    )
                    refreshed = _evidence_dict(stored)
                except Exception:  # noqa: BLE001
                    refreshed = None
                if refreshed:
                    auxiliary.append(refreshed)
    for item in auxiliary:
        if all(
            existing.get("evidence_id") != item["evidence_id"]
            for existing in refreshed_auxiliary
        ):
            refreshed_auxiliary.append(item)
    record["evidence"]["auxiliary"] = refreshed_auxiliary
    record["provenance"] = dict(record.get("provenance") or {})
    record["provenance"].update({
        "g7_candidate": True,
        "table_default_conditions": "; ".join(
            defaults.get("conditions") or []
        ),
        "table_notes": "; ".join(defaults.get("notes") or []),
        "row_conditions": row_conditions,
        "condition_sources": {
            clause.raw_text: clause.scope for clause in clauses
        },
        "condition_source_evidence": {
            clause.raw_text: clause.source_evidence_id
            for clause in clauses
        },
        "unresolved_condition_sources": unresolved_condition_sources,
        "provenance_notes": (
            "G7 candidate: condition scopes corrected; table/footnote "
            "conditions are not marked as row conditions."
        ),
    })
    if sample == "doc_43b63129331150a2":
        record["provenance"]["full_temperature_marker"] = full_temperature
        record["provenance"]["cross_page_note"] = "Note 2"
    if sample == "doc_44919ee695b5d6ef":
        record["provenance"]["boldface_value"] = bold
    record["split"] = "development"
    record["review"] = {
        **record.get("review", {}),
        "status": "pending",
        "reviewer": None,
        "reviewed_at": None,
        "second_reviewer": None,
        "adjudication": None,
        "notes": "G7 candidate only; not confirmed or frozen.",
    }
    return record


def _diff_rows(
    old: dict[str, Any],
    new: dict[str, Any],
    *,
    parent: str,
) -> list[dict[str, Any]]:
    old_records = {item["gold_id"]: item for item in old.get("records", [])}
    new_records = {item["gold_id"]: item for item in new.get("records", [])}
    rows = []
    for gold_id in sorted(set(old_records) | set(new_records)):
        before = old_records.get(gold_id)
        after = new_records.get(gold_id)
        if before is None or after is None:
            rows.append({
                "gold_id": gold_id,
                "change": "added" if before is None else "removed",
                "parent": parent,
            })
            continue
        before_conditions = [
            f"{item.get('scope')}:{item.get('raw_text')}"
            for item in before.get("conditions", [])
        ]
        after_conditions = [
            f"{item.get('scope')}:{item.get('raw_text')}"
            for item in after.get("conditions", [])
        ]
        before_aux = sorted(
            item.get("evidence_id")
            for item in (before.get("evidence") or {}).get("auxiliary", [])
        )
        after_aux = sorted(
            item.get("evidence_id")
            for item in (after.get("evidence") or {}).get("auxiliary", [])
        )
        if before_conditions == after_conditions and before_aux == after_aux:
            continue
        rows.append({
            "gold_id": gold_id,
            "parameter_identity": after.get("parameter_identity"),
            "value": after.get("value", {}).get("raw"),
            "value_type": after.get("value_type"),
            "old_conditions": " | ".join(before_conditions),
            "new_conditions": " | ".join(after_conditions),
            "old_auxiliary": " | ".join(before_aux),
            "new_auxiliary": " | ".join(after_aux),
            "change": "conditions_or_evidence",
            "parent": parent,
        })
    return rows


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--g5-root", required=True)
    parser.add_argument("--holdout-root", required=True)
    parser.add_argument("--cache-dir", required=True)
    parser.add_argument("--g4-root", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    g5 = Path(args.g5_root)
    holdout = Path(args.holdout_root)
    output = Path(args.out)
    output.mkdir(parents=True, exist_ok=True)

    all_diffs = []
    summary: dict[str, Any] = {
        "schema": "g7-gold-candidates/v1",
        "status": "candidate_not_frozen",
        "documents": {},
    }
    for sample, folder in SAMPLES.items():
        frozen_path = (
            g5 / "gold_build" / folder / "frozen" / "gold_dataset.frozen.json"
        )
        frozen = json.loads(frozen_path.read_text(encoding="utf-8"))
        package_path = next(
            (holdout / "packages" / folder).glob("*_annotation_package.json")
        )
        package = json.loads(package_path.read_text(encoding="utf-8"))
        ingest = PdfIngestService(cache_dir=args.cache_dir).ingest(
            package["pdf_path"]
        )
        raw_structure = _load_raw_structure(
            args.cache_dir,
            package["pdf_path"],
        )
        bold_cells = (
            _bold_cells(package["pdf_path"], 3, raw_structure)
            if sample == "doc_44919ee695b5d6ef"
            else {}
        )
        candidate = json.loads(json.dumps(frozen, ensure_ascii=False))
        candidate["dataset_version"] = (
            frozen["dataset_version"].replace("-g5-", "-g7-candidate-")
        )
        candidate["source"] = {
            **candidate.get("source", {}),
            "parent_freeze": frozen.get("freeze", {}),
            "g7_candidate": True,
        }
        candidate["freeze"] = {"status": "not_frozen"}
        candidate["split"] = "development"
        for document in candidate.get("documents", []):
            document["split"] = "development"
            document["source_scope"] = "document"
        for entry in candidate.get("coverage", []):
            entry["split"] = "development"
        candidate["splits"] = {
            "development": [
                document["document_id"]
                for document in candidate.get("documents", [])
            ]
        }
        candidate["records"] = [
            _candidate_record(
                record,
                sample=sample,
                ingest=ingest,
                bold_cells=bold_cells,
            )
            for record in frozen["records"]
        ]
        doc_out = output / folder
        doc_out.mkdir(parents=True, exist_ok=True)
        (doc_out / "gold_candidate.json").write_text(
            json.dumps(candidate, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        diffs = _diff_rows(
            frozen,
            candidate,
            parent=frozen["dataset_version"],
        )
        _write_csv(doc_out / "gold_candidate_diff.csv", diffs)
        all_diffs.extend(diffs)
        summary["documents"][sample] = {
            "sample": sample,
            "dataset_version": candidate["dataset_version"],
            "parent_dataset_version": frozen["dataset_version"],
            "records": len(candidate["records"]),
            "changed_records": len(diffs),
            "freeze_status": "not_frozen",
            "candidate": str(doc_out / "gold_candidate.json"),
            "diff_csv": str(doc_out / "gold_candidate_diff.csv"),
        }

    # G4 TPS7A02 candidate: same provenance/scope correction, no TJ expansion.
    g4 = Path(args.g4_root)
    g4_candidate_path = g4 / "gold_candidate/gold_candidate.json"
    g4_candidate = json.loads(
        g4_candidate_path.read_text(encoding="utf-8")
    )
    g4_new = json.loads(json.dumps(g4_candidate, ensure_ascii=False))
    g4_new["dataset_version"] = "tps7a02-sixparam-gold-g7-candidate-20261206"
    g4_new["source"] = {
        **g4_new.get("source", {}),
        "parent_candidate": g4_candidate.get("dataset_version"),
        "parent_freeze": g4_candidate.get("source", {}).get("parent_freeze"),
        "g7_candidate": True,
    }
    g4_new["freeze"] = {"status": "not_frozen"}
    g4_new["split"] = "development"
    for document in g4_new.get("documents", []):
        document["split"] = "development"
    for entry in g4_new.get("coverage", []):
        entry["split"] = "development"
    g4_new["splits"] = {
        "development": [
            document["document_id"]
            for document in g4_new.get("documents", [])
        ]
    }
    tps_pdf = PROJECT_ROOT / "data/samples/TPS7A02.pdf"
    tps_defaults: dict[str, Any] = {"conditions": [], "notes": []}
    tps_table_evidence_id = None
    if tps_pdf.is_file():
        tps_ingest = PdfIngestService(
            cache_dir=str(PROJECT_ROOT / "data/cache/docling")
        ).ingest(tps_pdf)
        tps_table = tps_ingest.index.get_table(7)
        if tps_table is not None and tps_table.section_id:
            tps_section = tps_ingest.index.get_section(
                tps_table.section_id
            )
            if tps_section is not None:
                tps_defaults = parse_table_defaults(
                    tps_section.text.splitlines()
                )
        tps_table_evidence_id = tps_ingest.evidence_store.table_evidence(
            7
        ).evidence_id
    for record in g4_new["records"]:
        for clause in record.get("conditions", []):
            raw = str(clause.get("raw_text") or "").casefold()
            if raw.startswith("over operating") or "unless otherwise noted" in raw:
                clause["scope"] = "table"
                if tps_table_evidence_id:
                    clause["source_evidence_id"] = tps_table_evidence_id
            elif "note" in raw:
                clause["scope"] = "footnote"
            else:
                clause["scope"] = "row"
        record["split"] = "development"
        record["review"] = {
            **record.get("review", {}),
            "status": "pending",
            "reviewer": None,
            "reviewed_at": None,
            "notes": (
                "G7 candidate only; table common condition scope corrected; "
                "TJ is not expanded into Table 7 rows."
            ),
        }
        record["provenance"] = dict(record.get("provenance") or {})
        record["provenance"].update({
            "g7_candidate": True,
            "table_default_conditions": "; ".join(
                tps_defaults.get("conditions") or []
            ),
            "table_notes": "; ".join(
                tps_defaults.get("notes") or []
            ),
            "condition_sources": {
                clause.get("raw_text"): clause.get("scope")
                for clause in record.get("conditions", [])
            },
            "condition_source_evidence": {
                clause.get("raw_text"): clause.get("source_evidence_id")
                for clause in record.get("conditions", [])
            },
            "provenance_notes": (
                "G4 removed the expanded TJ value from six Table 7 rows; "
                "the common condition reference is retained as table scope."
            ),
        })
    g4_out = output / "test_tps7a02"
    g4_out.mkdir(parents=True, exist_ok=True)
    (g4_out / "gold_candidate.json").write_text(
        json.dumps(g4_new, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    g4_diffs = _diff_rows(
        g4_candidate,
        g4_new,
        parent=g4_candidate.get("dataset_version", ""),
    )
    _write_csv(g4_out / "gold_candidate_diff.csv", g4_diffs)
    all_diffs.extend(g4_diffs)
    summary["documents"]["tps7a02"] = {
        "sample": "tps7a02",
        "dataset_version": g4_new["dataset_version"],
        "parent_dataset_version": g4_candidate.get("dataset_version"),
        "records": len(g4_new["records"]),
        "changed_records": len(g4_diffs),
        "freeze_status": "not_frozen",
        "candidate": str(g4_out / "gold_candidate.json"),
        "diff_csv": str(g4_out / "gold_candidate_diff.csv"),
    }

    _write_csv(output / "gold_candidate_diff_all.csv", all_diffs)
    summary["total_changed_records"] = len(all_diffs)
    (output / "g7_gold_candidate_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
