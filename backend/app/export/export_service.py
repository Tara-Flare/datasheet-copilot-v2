"""CSV/JSON export of committed records from the SQLite Repository."""

from __future__ import annotations

import csv
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from app.schemas.document import EvidenceRef
from app.schemas.export import ExportRecord, ExportResult
from app.schemas.repository import CommitResult


class ExportError(RuntimeError):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail or code


CSV_FIELDS = [
    "record_id",
    "record_key",
    "business_key",
    "document_id",
    "part_number",
    "parameter_name",
    "raw_value",
    "value_type",
    "original_unit",
    "normalized_unit",
    "condition_hash",
    "test_conditions",
    "variant_scope",
    "evidence_ids_json",
    "evidence_json",
    "source_fingerprint",
    "content_fingerprint",
    "record_idempotency_key",
    "candidate_id",
    "candidate_version",
    "record_version",
    "validation_status",
    "persistence_status",
    "run_id",
    "committed_at",
]

EXPORTABLE_OUTCOMES = {
    "committed",
    "already_committed",
    "version_updated",
}


def _json(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", value)
    return cleaned.strip("_") or "export"


class ExportService:
    def __init__(
        self,
        repository,
        output_dir: str | Path,
        *,
        dry_run: bool = False,
        formats: tuple[str, ...] = ("csv", "json"),
    ):
        self.repository = repository
        self.output_dir = Path(output_dir)
        self.dry_run = dry_run
        self.formats = tuple(formats)
        unsupported = set(self.formats) - {"csv", "json"}
        if unsupported:
            raise ValueError(f"unsupported export formats: {unsupported}")

    def export(self, commit_result: CommitResult) -> ExportResult:
        records = self._build_records(commit_result)
        status = (
            "dry_run"
            if self.dry_run
            else ("empty" if not records else "exported")
        )
        result = ExportResult(
            status=status,
            dry_run=self.dry_run,
            run_id=commit_result.run_id,
            commit_id=commit_result.commit_id,
            document_id=commit_result.document_id,
            part_number=(
                records[0].part_number if records else None
            ),
            record_count=len(records),
            records=records,
            created_at=_now(),
        )
        if self.dry_run:
            return result

        base = _safe_name(
            f"{commit_result.document_id}__{commit_result.commit_id}"
        )
        temp_paths: dict[str, str] = {}
        final_paths: dict[str, str] = {}
        try:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            for fmt in self.formats:
                final = self.output_dir / f"{base}.{fmt}"
                final_paths[fmt] = str(final)
                handle = tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    newline="",
                    dir=self.output_dir,
                    prefix=f".{base}.{fmt}.",
                    suffix=".tmp",
                    delete=False,
                )
                temp_paths[fmt] = handle.name
                try:
                    if fmt == "csv":
                        self._write_csv(handle, records)
                    else:
                        self._write_json(handle, result)
                    handle.flush()
                    os.fsync(handle.fileno())
                finally:
                    handle.close()

            for fmt, temp_path in temp_paths.items():
                os.replace(temp_path, final_paths[fmt])
            temp_paths.clear()
        except Exception as exc:  # noqa: BLE001 - file boundary
            for path in temp_paths.values():
                try:
                    Path(path).unlink(missing_ok=True)
                except OSError:
                    pass
            raise ExportError("EXPORT_WRITE_FAILED", str(exc)) from exc

        result.files = final_paths
        return result

    def _build_records(
        self,
        commit_result: CommitResult,
    ) -> list[ExportRecord]:
        records: dict[str, ExportRecord] = {}
        for item in commit_result.records:
            if item.outcome not in EXPORTABLE_OUTCOMES:
                continue
            if item.record_id is None:
                continue
            current = self.repository.get_record_by_id(item.record_id)
            if current is None:
                raise ExportError(
                    "EXPORT_RECORD_MISSING",
                    item.record_id,
                )
            version_number = (
                current.record_version
                if item.outcome == "already_committed"
                else (
                    item.candidate_version
                    if item.candidate_version is not None
                    else current.record_version
                )
            )
            version = self.repository.get_version(
                current.record_id,
                version_number,
            )
            if version is None:
                raise ExportError(
                    "EXPORT_VERSION_MISSING",
                    f"{current.record_id}@{version_number}",
                )
            evidence_rows = self.repository.list_evidence(
                version["version_id"]
            )
            if not evidence_rows:
                raise ExportError(
                    "EXPORT_EVIDENCE_MISSING",
                    version["version_id"],
                )
            evidence = [
                EvidenceRef.model_validate_json(row["evidence_json"])
                for row in evidence_rows
            ]
            record = ExportRecord(
                record_id=current.record_id,
                record_key=current.record_key,
                business_key=current.business_key,
                document_id=version["document_id"],
                part_number=current.part_number,
                parameter_name=current.parameter_name,
                raw_value=version["raw_value"],
                value_type=version["value_type"],
                original_unit=version["original_unit"],
                normalized_unit=version["normalized_unit"],
                condition_hash=version["condition_hash"],
                test_conditions=version["test_conditions"],
                variant_scope=version["variant_scope"],
                evidence=evidence,
                source_fingerprint=version["source_fingerprint"],
                content_fingerprint=version["content_fingerprint"],
                record_idempotency_key=version["record_idempotency_key"],
                candidate_id=version["candidate_id"],
                candidate_version=version["candidate_version"],
                record_version=version["candidate_version"],
                validation_status=current.validation_status,
                persistence_status=version["persistence_status"],
                run_id=version["run_id"],
                committed_at=version["created_at"],
            )
            records[record.record_id] = record
        return sorted(
            records.values(),
            key=lambda record: record.business_key,
        )

    def _write_csv(self, handle, records: list[ExportRecord]) -> None:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for record in records:
            data = record.model_dump(mode="json")
            evidence = data.pop("evidence")
            data["evidence_ids_json"] = _json([
                item["evidence_id"] for item in evidence
            ])
            data["evidence_json"] = _json(evidence)
            writer.writerow(data)

    def _write_json(self, handle, result: ExportResult) -> None:
        payload = {
            "schema_version": "1",
            "status": result.status,
            "run_id": result.run_id,
            "commit_id": result.commit_id,
            "document_id": result.document_id,
            "part_number": result.part_number,
            "record_count": result.record_count,
            "records": [
                record.model_dump(mode="json")
                for record in result.records
            ],
        }
        json.dump(
            payload,
            handle,
            ensure_ascii=False,
            indent=2,
            sort_keys=False,
        )
        handle.write("\n")
