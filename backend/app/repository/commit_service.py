"""Idempotent commit service for the SQLite business repository."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from app.repository.sqlite_repository import (
    RepositoryError,
    SQLiteRepository,
)
from app.schemas.candidate import ParameterCandidate
from app.schemas.gate import GateRecord, GateResult
from app.schemas.parameter_workflow import ParameterVerdict
from app.schemas.repository import (
    CommitRecordResult,
    CommitResult,
    ParameterRecord,
)
from app.validation.v2_validator import (
    normalize_comparison,
    normalize_value_type,
)


def _json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _sha(value: Any) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _business_key_from_gate(gate: GateRecord) -> str:
    return "|".join([
        gate.part_number or "",
        gate.variant_scope or "",
        gate.parameter_name,
        gate.value_type or "",
        gate.normalized_conditions or "",
    ])


@dataclass(frozen=True)
class _Prepared:
    gate: GateRecord
    verdict: ParameterVerdict
    candidate: ParameterCandidate
    business_key: str
    record_key: str
    condition_hash: str
    normalized_unit: str
    source_fingerprint: str
    content_fingerprint: str
    record_id: str
    version_id: str
    record_idempotency_key: str


@dataclass(frozen=True)
class _Verification:
    prepared: _Prepared | None
    reason_codes: list[str]


class CommitService:
    def __init__(self, repository: SQLiteRepository):
        self.repository = repository

    def commit(
        self,
        *,
        run_id: str,
        document_id: str,
        verdicts: list[ParameterVerdict],
        gate_result: GateResult,
        part_number: str | None = None,
    ) -> CommitResult:
        if not document_id:
            raise RepositoryError("COMMIT_DOCUMENT_MISSING")
        if gate_result.document_id != document_id:
            raise RepositoryError("COMMIT_DOCUMENT_MISMATCH")
        if gate_result.run_id and gate_result.run_id != run_id:
            raise RepositoryError("COMMIT_STALE_GATE_RUN")
        if (
            part_number
            and gate_result.part_number
            and part_number != gate_result.part_number
        ):
            raise RepositoryError("COMMIT_PART_NUMBER_MISMATCH")

        effective_part = (
            part_number
            or gate_result.part_number
            or ""
        )
        if not effective_part:
            raise RepositoryError("COMMIT_PART_NUMBER_MISSING")
        eligible_in_records = sum(
            record.classification == "commit_eligible"
            for record in gate_result.records
        )
        if eligible_in_records != len(gate_result.commit_eligible):
            raise RepositoryError("COMMIT_GATE_RESULT_INCONSISTENT")

        candidates = self._candidate_map(verdicts)
        prepared: list[_Prepared] = []
        results: list[CommitRecordResult] = []
        planned: list[
            tuple[GateRecord, CommitRecordResult, _Prepared | None]
        ] = []

        for gate in gate_result.records:
            if gate.classification != "commit_eligible":
                result = CommitRecordResult(
                    record_key=(
                        hashlib.sha256(gate.business_key.encode()).hexdigest()
                        if gate.business_key
                        else None
                    ),
                    business_key=gate.business_key,
                    candidate_id=gate.candidate_id,
                    candidate_version=gate.candidate_version,
                    gate_classification=gate.classification,
                    outcome="skipped",
                    reason_codes=[
                        f"GATE_{gate.classification.upper()}",
                        *gate.reason_codes,
                    ],
                )
                planned.append((gate, result, None))
                results.append(result)
                continue

            verification = self._verify_gate_record(
                gate,
                candidates,
                document_id=document_id,
                part_number=effective_part,
            )
            if verification.prepared is None:
                result = CommitRecordResult(
                    record_key=(
                        hashlib.sha256(gate.business_key.encode()).hexdigest()
                        if gate.business_key
                        else None
                    ),
                    business_key=gate.business_key,
                    candidate_id=gate.candidate_id,
                    candidate_version=gate.candidate_version,
                    gate_classification=gate.classification,
                    outcome="conflict",
                    reason_codes=verification.reason_codes,
                )
                planned.append((gate, result, None))
                results.append(result)
                continue

            prepared_record = verification.prepared
            prepared.append(prepared_record)
            result = CommitRecordResult(
                record_key=prepared_record.record_key,
                business_key=prepared_record.business_key,
                candidate_id=gate.candidate_id,
                candidate_version=gate.candidate_version,
                gate_classification=gate.classification,
                outcome="failed",
            )
            planned.append((gate, result, prepared_record))
            results.append(result)

        idempotency_key = self._commit_idempotency_key(
            run_id=run_id,
            document_id=document_id,
            gate_result=gate_result,
            verdicts=verdicts,
        )
        commit_id = "cmt_" + idempotency_key[:32]
        created_at = _now()

        with self.repository.transaction() as conn:
            existing = conn.execute(
                "SELECT result_json FROM commit_attempts "
                "WHERE idempotency_key=?",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                return CommitResult.model_validate_json(
                    existing["result_json"]
                )

            self._ensure_document(
                conn,
                document_id=document_id,
                part_number=effective_part,
                created_at=created_at,
            )
            conn.execute(
                """
                INSERT INTO commit_attempts(
                    commit_id, idempotency_key, run_id, document_id,
                    status, result_json, created_at
                ) VALUES(?,?,?,?,?,?,?)
                """,
                (
                    commit_id,
                    idempotency_key,
                    run_id,
                    document_id,
                    "pending",
                    "{}",
                    created_at,
                ),
            )

            for gate, result, prepared_record in planned:
                if prepared_record is not None:
                    self._apply_prepared(
                        conn,
                        prepared_record,
                        result,
                        run_id=run_id,
                        created_at=created_at,
                    )
                self._insert_audit(
                    conn,
                    commit_id=commit_id,
                    result=result,
                    created_at=created_at,
                )

            status = self._status(results)
            reason_codes = list(dict.fromkeys(
                code
                for result in results
                for code in result.reason_codes
            ))
            commit_result = CommitResult(
                commit_id=commit_id,
                idempotency_key=idempotency_key,
                run_id=run_id,
                document_id=document_id,
                status=status,
                records=results,
                committed_count=sum(
                    result.outcome == "committed"
                    for result in results
                ),
                version_updated_count=sum(
                    result.outcome == "version_updated"
                    for result in results
                ),
                reused_count=sum(
                    result.outcome == "already_committed"
                    for result in results
                ),
                conflict_count=sum(
                    result.outcome == "conflict"
                    for result in results
                ),
                skipped_count=sum(
                    result.outcome == "skipped"
                    for result in results
                ),
                reason_codes=reason_codes,
                created_at=created_at,
            )
            conn.execute(
                "UPDATE commit_attempts "
                "SET status=?, result_json=? WHERE commit_id=?",
                (
                    commit_result.status,
                    commit_result.model_dump_json(),
                    commit_id,
                ),
            )
            return commit_result

    def _candidate_map(
        self,
        verdicts: list[ParameterVerdict],
    ) -> dict[tuple[str, int], tuple[ParameterVerdict, ParameterCandidate]]:
        result: dict[
            tuple[str, int],
            tuple[ParameterVerdict, ParameterCandidate],
        ] = {}
        for verdict in verdicts:
            for candidate in verdict.candidates:
                if candidate.candidate_id is None:
                    continue
                key = (candidate.candidate_id, candidate.candidate_version)
                if key in result:
                    raise RepositoryError(
                        "COMMIT_DUPLICATE_CANDIDATE",
                        candidate.candidate_id,
                    )
                result[key] = (verdict, candidate)
        return result

    def _verify_gate_record(
        self,
        gate: GateRecord,
        candidates: dict[
            tuple[str, int],
            tuple[ParameterVerdict, ParameterCandidate],
        ],
        *,
        document_id: str,
        part_number: str,
    ) -> _Verification:
        if gate.candidate_id is None or gate.candidate_version is None:
            return _Verification(None, ["GATE_CANDIDATE_MISSING"])

        found = candidates.get((
            gate.candidate_id,
            gate.candidate_version,
        ))
        if found is None:
            return _Verification(None, ["STALE_GATE_RESULT"])

        verdict, candidate = found
        validation = candidate.validation
        if validation is None or validation.status != "validated":
            return _Verification(None, ["CANDIDATE_NOT_VALIDATED"])

        reasons: list[str] = []
        if (
            candidate.parameter_name != verdict.parameter_name
            or candidate.parameter_name != gate.parameter_name
        ):
            reasons.append("PARAMETER_IDENTITY_MISMATCH")
        if (
            validation.candidate_id != candidate.candidate_id
            or validation.candidate_version != candidate.candidate_version
        ):
            reasons.append("STALE_GATE_RESULT")
        if validation.source_document_id != document_id:
            reasons.append("VALIDATION_DOCUMENT_MISMATCH")
        if (
            gate.source_document_id
            and gate.source_document_id != document_id
        ):
            reasons.append("GATE_DOCUMENT_MISMATCH")
        if any(
            ref.document_id != document_id
            for ref in candidate.evidence_refs
        ):
            reasons.append("EVIDENCE_DOCUMENT_MISMATCH")
        if gate.business_key != _business_key_from_gate(gate):
            reasons.append("GATE_RECORD_INCONSISTENT")

        normalized_type = normalize_value_type(candidate.value_type)
        normalized_conditions = normalize_comparison(
            candidate.test_conditions
        )
        variant_scope = candidate.variant or "*"
        if gate.part_number != part_number:
            reasons.append("GATE_PART_NUMBER_MISMATCH")
        if gate.variant_scope != variant_scope:
            reasons.append("GATE_VARIANT_SCOPE_MISMATCH")
        if gate.value_type != normalized_type:
            reasons.append("GATE_VALUE_TYPE_MISMATCH")
        if gate.normalized_conditions != normalized_conditions:
            reasons.append("GATE_CONDITIONS_MISMATCH")
        if set(gate.evidence_ids) != {
            ref.evidence_id for ref in candidate.evidence_refs
        }:
            reasons.append("GATE_EVIDENCE_MISMATCH")

        if (
            validation.parameter_name != candidate.parameter_name
            or validation.raw_value != candidate.raw_value
            or normalize_value_type(validation.value_type)
            != normalized_type
            or normalize_comparison(validation.unit)
            != normalize_comparison(candidate.unit)
            or normalize_comparison(validation.test_conditions)
            != normalized_conditions
            or validation.variant != candidate.variant
            or set(validation.evidence_ids)
            != {ref.evidence_id for ref in candidate.evidence_refs}
        ):
            reasons.append("VALIDATION_CONTENT_MISMATCH")

        if reasons:
            return _Verification(None, list(dict.fromkeys(reasons)))

        business_key = gate.business_key
        if not business_key:
            return _Verification(None, ["GATE_BUSINESS_KEY_MISSING"])

        record_key = hashlib.sha256(business_key.encode()).hexdigest()
        condition_hash = hashlib.sha256(
            normalized_conditions.encode()
        ).hexdigest()
        evidence_refs = sorted(
            candidate.evidence_refs,
            key=lambda ref: ref.evidence_id,
        )
        source_payload = [
            {
                "evidence_id": ref.evidence_id,
                "document_id": ref.document_id,
                "kind": ref.kind,
                "page": ref.page,
                "table_id": ref.table_id,
                "row_index": ref.row_index,
                "source_hash": ref.source_hash,
            }
            for ref in evidence_refs
        ]
        source_fingerprint = _sha(source_payload)
        content_fingerprint = _sha({
            "business_key": business_key,
            "raw_value": candidate.raw_value,
            "value_type": normalized_type,
            "original_unit": candidate.unit,
            "normalized_unit": normalize_comparison(candidate.unit),
            "normalized_conditions": normalized_conditions,
            "variant_scope": variant_scope,
            "part_number": part_number,
            "source_fingerprint": source_fingerprint,
            "evidence_ids": sorted(
                ref.evidence_id for ref in evidence_refs
            ),
        })
        record_id = "rec_" + hashlib.sha256(
            f"{document_id}|{record_key}".encode()
        ).hexdigest()[:32]
        version_id = "ver_" + hashlib.sha256(
            (
                f"{record_id}|{candidate.candidate_id}|"
                f"{candidate.candidate_version}"
            ).encode()
        ).hexdigest()[:32]
        record_idempotency_key = _sha({
            "business_key": business_key,
            "candidate_id": candidate.candidate_id,
            "candidate_version": candidate.candidate_version,
            "source_fingerprint": source_fingerprint,
            "content_fingerprint": content_fingerprint,
        })

        return _Verification(
            _Prepared(
                gate=gate,
                verdict=verdict,
                candidate=candidate,
                business_key=business_key,
                record_key=record_key,
                condition_hash=condition_hash,
                normalized_unit=normalize_comparison(candidate.unit),
                source_fingerprint=source_fingerprint,
                content_fingerprint=content_fingerprint,
                record_id=record_id,
                version_id=version_id,
                record_idempotency_key=record_idempotency_key,
            ),
            [],
        )

    def _apply_prepared(
        self,
        conn: sqlite3.Connection,
        prepared: _Prepared,
        result: CommitRecordResult,
        *,
        run_id: str,
        created_at: str,
    ) -> None:
        candidate = prepared.candidate
        existing = conn.execute(
            "SELECT * FROM parameter_records "
            "WHERE document_id=? AND record_key=?",
            (self._document_id(prepared), prepared.record_key),
        ).fetchone()

        if existing is None:
            self._insert_record(
                conn,
                prepared,
                run_id=run_id,
                created_at=created_at,
            )
            result.outcome = "committed"
            result.reason_codes = ["COMMITTED"]
            result.record_id = prepared.record_id
            result.persistence_status = "committed"
            return

        result.record_id = existing["record_id"]
        if existing["content_fingerprint"] == prepared.content_fingerprint:
            result.outcome = "already_committed"
            result.reason_codes = (
                ["SAME_CONTENT_DIFFERENT_RUN"]
                if existing["run_id"] != run_id
                else ["SAME_COMMIT_REPLAY"]
            )
            if existing["candidate_id"] != candidate.candidate_id:
                result.reason_codes.append(
                    "SAME_CONTENT_DIFFERENT_CANDIDATE"
                )
            result.persistence_status = "committed"
            return

        same_chain = (
            existing["candidate_id"] == candidate.candidate_id
        )
        newer_version = (
            candidate.candidate_version > existing["record_version"]
        )
        if same_chain and newer_version:
            conn.execute(
                "UPDATE parameter_record_versions "
                "SET persistence_status='superseded', superseded_at=? "
                "WHERE record_id=? AND candidate_version=? "
                "AND superseded_at IS NULL",
                (
                    created_at,
                    existing["record_id"],
                    existing["record_version"],
                ),
            )
            self._update_record(
                conn,
                prepared,
                record_id=existing["record_id"],
                run_id=run_id,
                created_at=created_at,
            )
            result.outcome = "version_updated"
            result.reason_codes = ["LEGAL_VERSION_UPDATE"]
            result.persistence_status = "committed"
            return

        if not same_chain:
            result.reason_codes = ["INDEPENDENT_CANDIDATE_CONFLICT"]
        else:
            result.reason_codes = ["STALE_CANDIDATE_VERSION"]
        result.outcome = "conflict"

    def _document_id(self, prepared: _Prepared) -> str:
        for ref in prepared.candidate.evidence_refs:
            return ref.document_id
        raise RepositoryError("COMMIT_DOCUMENT_MISSING")

    def _insert_record(
        self,
        conn: sqlite3.Connection,
        prepared: _Prepared,
        *,
        run_id: str,
        created_at: str,
    ) -> None:
        candidate = prepared.candidate
        document_id = self._document_id(prepared)
        conn.execute(
            """
            INSERT INTO parameter_records(
                record_id, record_key, business_key, document_id,
                part_number, parameter_name, raw_value, value_type,
                original_unit, normalized_unit, condition_hash,
                test_conditions, normalized_conditions, variant_scope,
                evidence_ids_json,
                source_fingerprint, content_fingerprint,
                record_idempotency_key, candidate_id,
                candidate_version, validation_status, persistence_status,
                record_version, run_id, committed_at, updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                prepared.record_id,
                prepared.record_key,
                prepared.business_key,
                document_id,
                prepared.gate.part_number,
                candidate.parameter_name,
                candidate.raw_value,
                normalize_value_type(candidate.value_type),
                candidate.unit or "",
                prepared.normalized_unit,
                prepared.condition_hash,
                candidate.test_conditions or "",
                normalize_comparison(candidate.test_conditions),
                candidate.variant or "*",
                _json([
                    ref.evidence_id
                    for ref in candidate.evidence_refs
                ]),
                prepared.source_fingerprint,
                prepared.content_fingerprint,
                prepared.record_idempotency_key,
                candidate.candidate_id,
                candidate.candidate_version,
                "validated",
                "committed",
                candidate.candidate_version,
                run_id,
                created_at,
                created_at,
            ),
        )
        self._insert_version_evidence(
            conn,
            prepared,
            run_id=run_id,
            created_at=created_at,
            persistence_status="committed",
        )

    def _update_record(
        self,
        conn: sqlite3.Connection,
        prepared: _Prepared,
        *,
        record_id: str,
        run_id: str,
        created_at: str,
    ) -> None:
        candidate = prepared.candidate
        conn.execute(
            """
            UPDATE parameter_records SET
                business_key=?, part_number=?, parameter_name=?,
                raw_value=?, value_type=?, original_unit=?,
                normalized_unit=?, condition_hash=?,
                test_conditions=?, normalized_conditions=?,
                variant_scope=?,
                evidence_ids_json=?, source_fingerprint=?,
                content_fingerprint=?, record_idempotency_key=?,
                candidate_id=?, candidate_version=?, validation_status=?,
                persistence_status='committed', record_version=?,
                run_id=?, updated_at=?
            WHERE record_id=?
            """,
            (
                prepared.business_key,
                prepared.gate.part_number,
                candidate.parameter_name,
                candidate.raw_value,
                normalize_value_type(candidate.value_type),
                candidate.unit or "",
                prepared.normalized_unit,
                prepared.condition_hash,
                candidate.test_conditions or "",
                normalize_comparison(candidate.test_conditions),
                candidate.variant or "*",
                _json([
                    ref.evidence_id
                    for ref in candidate.evidence_refs
                ]),
                prepared.source_fingerprint,
                prepared.content_fingerprint,
                prepared.record_idempotency_key,
                candidate.candidate_id,
                candidate.candidate_version,
                "validated",
                candidate.candidate_version,
                run_id,
                created_at,
                record_id,
            ),
        )
        self._insert_version_evidence(
            conn,
            prepared,
            run_id=run_id,
            created_at=created_at,
            persistence_status="committed",
        )

    def _insert_version_evidence(
        self,
        conn: sqlite3.Connection,
        prepared: _Prepared,
        *,
        run_id: str,
        created_at: str,
        persistence_status: str,
    ) -> None:
        candidate = prepared.candidate
        conn.execute(
            """
            INSERT INTO parameter_record_versions(
                version_id, record_id, document_id, business_key,
                candidate_id, candidate_version, raw_value, value_type,
                original_unit, normalized_unit, condition_hash,
                test_conditions, normalized_conditions, variant_scope,
                evidence_ids_json,
                source_fingerprint, content_fingerprint,
                record_idempotency_key, persistence_status,
                run_id, created_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                prepared.version_id,
                prepared.record_id,
                self._document_id(prepared),
                prepared.business_key,
                candidate.candidate_id,
                candidate.candidate_version,
                candidate.raw_value,
                normalize_value_type(candidate.value_type),
                candidate.unit or "",
                prepared.normalized_unit,
                prepared.condition_hash,
                candidate.test_conditions or "",
                normalize_comparison(candidate.test_conditions),
                candidate.variant or "*",
                _json([
                    ref.evidence_id
                    for ref in candidate.evidence_refs
                ]),
                prepared.source_fingerprint,
                prepared.content_fingerprint,
                prepared.record_idempotency_key,
                persistence_status,
                run_id,
                created_at,
            ),
        )
        for ref in candidate.evidence_refs:
            conn.execute(
                """
                INSERT INTO parameter_record_evidence(
                    version_id, record_id, candidate_id,
                    candidate_version, evidence_id, evidence_json,
                    document_id, source_hash, kind, page,
                    table_id, row_index
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    prepared.version_id,
                    prepared.record_id,
                    candidate.candidate_id,
                    candidate.candidate_version,
                    ref.evidence_id,
                    ref.model_dump_json(),
                    ref.document_id,
                    ref.source_hash,
                    ref.kind,
                    ref.page,
                    ref.table_id,
                    ref.row_index,
                ),
            )

    def _insert_audit(
        self,
        conn: sqlite3.Connection,
        *,
        commit_id: str,
        result: CommitRecordResult,
        created_at: str,
    ) -> None:
        audit_id = "aud_" + uuid.uuid4().hex
        conn.execute(
            """
            INSERT INTO commit_records(
                audit_id, commit_id, record_key, business_key,
                candidate_id, candidate_version, gate_classification,
                outcome, reason_codes_json, record_id,
                persistence_status, created_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                audit_id,
                commit_id,
                result.record_key,
                result.business_key,
                result.candidate_id,
                result.candidate_version,
                result.gate_classification,
                result.outcome,
                _json(result.reason_codes),
                result.record_id,
                result.persistence_status,
                created_at,
            ),
        )

    def _ensure_document(
        self,
        conn: sqlite3.Connection,
        *,
        document_id: str,
        part_number: str,
        created_at: str,
    ) -> None:
        existing = conn.execute(
            "SELECT part_number FROM documents WHERE document_id=?",
            (document_id,),
        ).fetchone()
        if existing is not None:
            if (
                existing["part_number"]
                and existing["part_number"] != part_number
            ):
                raise RepositoryError("COMMIT_DOCUMENT_PART_CONFLICT")
            return
        conn.execute(
            "INSERT INTO documents(document_id, part_number, created_at) "
            "VALUES(?,?,?)",
            (document_id, part_number, created_at),
        )

    def _verdict_fingerprint(
        self,
        verdicts: list[ParameterVerdict],
    ) -> list[dict[str, Any]]:
        payload: list[dict[str, Any]] = []
        for verdict in sorted(
            verdicts,
            key=lambda item: item.task_id,
        ):
            candidates = []
            for candidate in sorted(
                verdict.candidates,
                key=lambda item: (
                    item.candidate_id or "",
                    item.candidate_version,
                ),
            ):
                validation = candidate.validation
                candidates.append({
                    "candidate_id": candidate.candidate_id,
                    "candidate_version": candidate.candidate_version,
                    "parameter_name": candidate.parameter_name,
                    "raw_value": candidate.raw_value,
                    "value_type": candidate.value_type,
                    "unit": candidate.unit,
                    "test_conditions": candidate.test_conditions,
                    "variant": candidate.variant,
                    "review_status": candidate.review_status,
                    "evidence": sorted([
                        {
                            "evidence_id": ref.evidence_id,
                            "document_id": ref.document_id,
                            "source_hash": ref.source_hash,
                            "kind": ref.kind,
                            "page": ref.page,
                            "table_id": ref.table_id,
                            "row_index": ref.row_index,
                        }
                        for ref in candidate.evidence_refs
                    ], key=lambda item: _json(item)),
                    "evidence_ids": sorted(
                        ref.evidence_id
                        for ref in candidate.evidence_refs
                    ),
                    "validation_status": (
                        validation.status
                        if validation is not None
                        else None
                    ),
                    "validation_candidate_id": (
                        validation.candidate_id
                        if validation is not None
                        else None
                    ),
                    "validation_candidate_version": (
                        validation.candidate_version
                        if validation is not None
                        else None
                    ),
                    "validation_document_id": (
                        validation.source_document_id
                        if validation is not None
                        else None
                    ),
                })
            payload.append({
                "task_id": verdict.task_id,
                "parameter_name": verdict.parameter_name,
                "candidates": candidates,
            })
        return payload

    def _commit_idempotency_key(
        self,
        *,
        run_id: str,
        document_id: str,
        gate_result: GateResult,
        verdicts: list[ParameterVerdict],
    ) -> str:
        records = []
        for gate in gate_result.records:
            records.append({
                "record_key": (
                    hashlib.sha256(gate.business_key.encode()).hexdigest()
                    if gate.business_key
                    else None
                ),
                "business_key": gate.business_key,
                "candidate_id": gate.candidate_id,
                "candidate_version": gate.candidate_version,
                "classification": gate.classification,
                "reason_codes": sorted(gate.reason_codes),
                "evidence_ids": sorted(gate.evidence_ids),
            })
        return _sha({
            "run_id": run_id,
            "document_id": document_id,
            "records": sorted(
                records,
                key=lambda item: _json(item),
            ),
            "verdicts": self._verdict_fingerprint(verdicts),
        })

    def _status(self, results: list[CommitRecordResult]) -> str:
        written = any(
            result.outcome in {"committed", "version_updated"}
            for result in results
        )
        conflicts = any(
            result.outcome == "conflict" for result in results
        )
        skipped = any(
            result.outcome == "skipped" for result in results
        )
        if written:
            return "partially_committed" if conflicts or skipped else "committed"
        if conflicts:
            return "conflict"
        if results and all(
            result.outcome == "already_committed" for result in results
        ):
            return "already_committed"
        return "no_eligible_records"
