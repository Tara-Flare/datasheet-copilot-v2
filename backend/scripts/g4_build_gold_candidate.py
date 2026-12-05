"""Build a G4 Gold review candidate without modifying frozen G3 Gold.

The only semantic change is spec-driven: a table-header common condition
reference is not expanded into a separate parameter row's numeric value when
that numeric value is absent from the cited row/footnote evidence.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.evaluation.normalization import normalize_condition_text
from app.evaluation.schemas import (  # noqa: E402
    GoldDataset,
    ReviewSpec,
)


COMMON_MARKERS = (
    "over operating",
    "unless otherwise noted",
    "specified at",
    "typical values",
)
VARIABLES = ("TJ", "TA", "VIN", "VOUT", "IOUT", "ILOAD", "VEN")


def _evidence_text(record) -> str:
    parts: list[str] = []
    refs = []
    if record.evidence.primary is not None:
        refs.append(record.evidence.primary)
    refs.extend(record.evidence.auxiliary)
    for ref in refs:
        parts.append(ref.text or "")
    return normalize_condition_text(" ".join(parts))


def _is_common_clause(text: str) -> bool:
    lowered = normalize_condition_text(text)
    return any(
        normalize_condition_text(marker) in lowered
        for marker in COMMON_MARKERS
    )


def _expanded_clause(text: str, evidence_text: str) -> bool:
    clause = normalize_condition_text(text)
    if not clause:
        return False
    evidence_normalized = normalize_condition_text(evidence_text)
    if any(
        normalize_condition_text(variable) in clause
        for variable in VARIABLES
    ):
        return clause not in evidence_normalized
    return False


def build_candidate(frozen_path: str | Path) -> tuple[GoldDataset, list[dict[str, Any]]]:
    payload = json.loads(Path(frozen_path).read_text(encoding="utf-8"))
    dataset = GoldDataset.model_validate(payload)
    diff_rows: list[dict[str, Any]] = []
    records = []
    for record in dataset.records:
        evidence_text = _evidence_text(record)
        clauses = [clause.raw_text for clause in record.conditions]
        has_common = any(_is_common_clause(text) for text in clauses)
        kept = []
        removed = []
        for clause in record.conditions:
            if (
                has_common
                and not _is_common_clause(clause.raw_text)
                and _expanded_clause(clause.raw_text, evidence_text)
            ):
                removed.append(clause.raw_text)
                continue
            kept.append(clause)
        if removed:
            diff_rows.append({
                "gold_id": record.gold_id,
                "document_id": record.document_id,
                "parameter_identity": record.parameter_identity,
                "value": record.value.raw,
                "value_type": record.value_type,
                "old_conditions": " | ".join(clauses),
                "new_conditions": " | ".join(
                    clause.raw_text for clause in kept
                ),
                "removed_clauses": " | ".join(removed),
                "reason": (
                    "EXTRACTION_SPEC: common condition reference is not "
                    "expanded into another parameter row's numeric value"
                ),
                "evidence_id": (
                    record.evidence.primary.evidence_id
                    if record.evidence.primary else None
                ),
                "evidence_text": (
                    record.evidence.primary.text
                    if record.evidence.primary else ""
                ),
            })
        records.append(record.model_copy(update={
            "conditions": kept,
            "review": ReviewSpec(
                status="pending",
                reviewer=None,
                notes=(
                    "G4 review candidate only; not confirmed or frozen. "
                    "Common condition references are kept as written."
                ),
            ),
            "provenance": {
                **record.provenance,
                "g4_candidate": True,
                "g4_removed_conditions": removed,
            },
        }))

    candidate = dataset.model_copy(update={
        "dataset_version": (
            "tps7a02-sixparam-gold-g4-candidate-20261205"
        ),
        "records": records,
        "freeze": {"status": "not_frozen"},
        "source": {
            **dataset.source,
            "kind": "g4_gold_candidate",
            "parent_dataset_version": dataset.dataset_version,
            "parent_freeze": dataset.freeze,
            "review_status": "pending",
            "change_basis": "docs/v2/evaluation/EXTRACTION_SPEC.md",
        },
    })
    return candidate, diff_rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--frozen-gold", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    output = Path(args.out)
    output.mkdir(parents=True, exist_ok=True)
    candidate, diff_rows = build_candidate(args.frozen_gold)
    (output / "gold_candidate.json").write_text(
        json.dumps(
            candidate.model_dump(mode="json"),
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    fields = list(diff_rows[0]) if diff_rows else [
        "gold_id", "document_id", "parameter_identity", "value",
        "value_type", "old_conditions", "new_conditions",
        "removed_clauses", "reason", "evidence_id", "evidence_text",
    ]
    with (output / "gold_candidate_diff.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(diff_rows)
    lines = [
        "# G4 Gold Candidate Diff",
        "",
        f"- parent frozen dataset: `{candidate.source.get('parent_dataset_version')}`",
        f"- parent freeze SHA256: `{candidate.source.get('parent_freeze', {}).get('sha256')}`",
        f"- candidate records: {len(candidate.records)}",
        f"- changed records: {len(diff_rows)}",
        "",
        "| Gold ID | Parameter | Old conditions | New conditions | Removed |",
        "|---|---|---|---|---|",
    ]
    for row in diff_rows:
        values = {
            **row,
            "old_conditions": str(row["old_conditions"]).replace("|", "\\|"),
            "new_conditions": str(row["new_conditions"]).replace("|", "\\|"),
            "removed_clauses": str(row["removed_clauses"]).replace("|", "\\|"),
        }
        lines.append(
            "| {gold_id} | {parameter_identity} | {old_conditions} | "
            "{new_conditions} | {removed_clauses} |".format(**values)
        )
    (output / "gold_candidate_diff.md").write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )
    summary = {
        "parent_dataset_version": candidate.source.get(
            "parent_dataset_version"
        ),
        "parent_freeze_sha256": candidate.source.get(
            "parent_freeze", {}
        ).get("sha256"),
        "candidate_dataset_version": candidate.dataset_version,
        "records": len(candidate.records),
        "changed_records": len(diff_rows),
        "freeze_status": candidate.freeze.get("status"),
        "files": {
            "candidate": str(output / "gold_candidate.json"),
            "diff_csv": str(output / "gold_candidate_diff.csv"),
            "diff_md": str(output / "gold_candidate_diff.md"),
        },
    }
    (output / "gold_candidate_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
