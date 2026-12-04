"""SQLite business repository for committed parameter records.

The database is intentionally separate from the LangGraph checkpoint database.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from app.schemas.repository import ParameterRecord


SCHEMA_VERSION = "1"

REQUIRED_COLUMNS = {
    "documents": {
        "document_id", "part_number", "created_at",
    },
    "parameter_records": {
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
        "normalized_conditions",
        "variant_scope",
        "evidence_ids_json",
        "source_fingerprint",
        "content_fingerprint",
        "record_idempotency_key",
        "candidate_id",
        "candidate_version",
        "validation_status",
        "persistence_status",
        "record_version",
        "run_id",
        "committed_at",
        "updated_at",
    },
    "parameter_record_versions": {
        "version_id",
        "record_id",
        "document_id",
        "business_key",
        "candidate_id",
        "candidate_version",
        "raw_value",
        "value_type",
        "original_unit",
        "normalized_unit",
        "condition_hash",
        "test_conditions",
        "normalized_conditions",
        "variant_scope",
        "evidence_ids_json",
        "source_fingerprint",
        "content_fingerprint",
        "record_idempotency_key",
        "persistence_status",
        "run_id",
        "created_at",
        "superseded_at",
    },
    "parameter_record_evidence": {
        "version_id",
        "record_id",
        "candidate_id",
        "candidate_version",
        "evidence_id",
        "evidence_json",
        "document_id",
        "source_hash",
        "kind",
        "page",
        "table_id",
        "row_index",
    },
    "commit_attempts": {
        "commit_id",
        "idempotency_key",
        "run_id",
        "document_id",
        "status",
        "result_json",
        "created_at",
    },
    "commit_records": {
        "audit_id",
        "commit_id",
        "record_key",
        "business_key",
        "candidate_id",
        "candidate_version",
        "gate_classification",
        "outcome",
        "reason_codes_json",
        "record_id",
        "persistence_status",
        "created_at",
    },
}


class RepositoryError(RuntimeError):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail or code


SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_metadata (
    key             TEXT PRIMARY KEY,
    value           TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    document_id     TEXT PRIMARY KEY,
    part_number     TEXT,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS parameter_records (
    record_id       TEXT PRIMARY KEY,
    record_key      TEXT NOT NULL,
    business_key    TEXT NOT NULL,
    document_id     TEXT NOT NULL,
    part_number     TEXT NOT NULL,
    parameter_name  TEXT NOT NULL,
    raw_value       TEXT NOT NULL,
    value_type      TEXT NOT NULL,
    original_unit   TEXT NOT NULL,
    normalized_unit TEXT NOT NULL,
    condition_hash  TEXT NOT NULL,
    test_conditions TEXT NOT NULL,
    normalized_conditions TEXT NOT NULL,
    variant_scope   TEXT NOT NULL,
    evidence_ids_json TEXT NOT NULL,
    source_fingerprint TEXT NOT NULL,
    content_fingerprint TEXT NOT NULL,
    record_idempotency_key TEXT NOT NULL,
    candidate_id    TEXT NOT NULL,
    candidate_version INTEGER NOT NULL,
    validation_status TEXT NOT NULL,
    persistence_status TEXT NOT NULL,
    record_version  INTEGER NOT NULL,
    run_id          TEXT NOT NULL,
    committed_at    TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    UNIQUE(document_id, record_key),
    FOREIGN KEY(document_id) REFERENCES documents(document_id)
);

CREATE INDEX IF NOT EXISTS idx_parameter_records_business
    ON parameter_records(document_id, business_key);
CREATE INDEX IF NOT EXISTS idx_parameter_records_candidate
    ON parameter_records(candidate_id, candidate_version);

CREATE TABLE IF NOT EXISTS parameter_record_versions (
    version_id      TEXT PRIMARY KEY,
    record_id       TEXT NOT NULL,
    document_id     TEXT NOT NULL,
    business_key    TEXT NOT NULL,
    candidate_id    TEXT NOT NULL,
    candidate_version INTEGER NOT NULL,
    raw_value       TEXT NOT NULL,
    value_type      TEXT NOT NULL,
    original_unit   TEXT NOT NULL,
    normalized_unit TEXT NOT NULL,
    condition_hash  TEXT NOT NULL,
    test_conditions TEXT NOT NULL,
    normalized_conditions TEXT NOT NULL,
    variant_scope   TEXT NOT NULL,
    evidence_ids_json TEXT NOT NULL,
    source_fingerprint TEXT NOT NULL,
    content_fingerprint TEXT NOT NULL,
    record_idempotency_key TEXT NOT NULL,
    persistence_status TEXT NOT NULL,
    run_id          TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    superseded_at   TEXT,
    UNIQUE(record_id, candidate_id, candidate_version),
    FOREIGN KEY(record_id) REFERENCES parameter_records(record_id)
);

CREATE INDEX IF NOT EXISTS idx_parameter_versions_record
    ON parameter_record_versions(record_id, candidate_version);

CREATE TABLE IF NOT EXISTS parameter_record_evidence (
    version_id      TEXT NOT NULL,
    record_id       TEXT NOT NULL,
    candidate_id    TEXT NOT NULL,
    candidate_version INTEGER NOT NULL,
    evidence_id     TEXT NOT NULL,
    evidence_json   TEXT NOT NULL,
    document_id     TEXT NOT NULL,
    source_hash     TEXT NOT NULL,
    kind            TEXT NOT NULL,
    page            INTEGER NOT NULL,
    table_id        INTEGER,
    row_index       INTEGER,
    PRIMARY KEY(version_id, evidence_id),
    FOREIGN KEY(version_id)
        REFERENCES parameter_record_versions(version_id)
        ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS commit_attempts (
    commit_id       TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    run_id          TEXT NOT NULL,
    document_id     TEXT NOT NULL,
    status          TEXT NOT NULL,
    result_json     TEXT NOT NULL,
    created_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_commit_attempts_run
    ON commit_attempts(run_id, document_id);

CREATE TABLE IF NOT EXISTS commit_records (
    audit_id        TEXT PRIMARY KEY,
    commit_id       TEXT NOT NULL,
    record_key      TEXT,
    business_key    TEXT,
    candidate_id    TEXT,
    candidate_version INTEGER,
    gate_classification TEXT NOT NULL,
    outcome         TEXT NOT NULL,
    reason_codes_json TEXT NOT NULL,
    record_id       TEXT,
    persistence_status TEXT,
    created_at      TEXT NOT NULL,
    FOREIGN KEY(commit_id)
        REFERENCES commit_attempts(commit_id)
        ON DELETE CASCADE
);
"""


def _json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _record_from_row(row: sqlite3.Row) -> ParameterRecord:
    return ParameterRecord(
        record_id=row["record_id"],
        record_key=row["record_key"],
        business_key=row["business_key"],
        document_id=row["document_id"],
        part_number=row["part_number"],
        parameter_name=row["parameter_name"],
        raw_value=row["raw_value"],
        value_type=row["value_type"],
        original_unit=row["original_unit"],
        normalized_unit=row["normalized_unit"],
        condition_hash=row["condition_hash"],
        test_conditions=row["test_conditions"],
        normalized_conditions=row["normalized_conditions"],
        variant_scope=row["variant_scope"],
        evidence_ids=json.loads(row["evidence_ids_json"]),
        source_fingerprint=row["source_fingerprint"],
        content_fingerprint=row["content_fingerprint"],
        record_idempotency_key=row["record_idempotency_key"],
        candidate_id=row["candidate_id"],
        candidate_version=row["candidate_version"],
        validation_status=row["validation_status"],
        persistence_status=row["persistence_status"],
        record_version=row["record_version"],
        run_id=row["run_id"],
        committed_at=row["committed_at"],
    )


class SQLiteRepository:
    def __init__(
        self,
        db_path: str | Path,
        *,
        busy_timeout_ms: int = 5000,
    ):
        self.db_path = str(db_path)
        self.busy_timeout_ms = int(busy_timeout_ms)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self.db_path,
            timeout=self.busy_timeout_ms / 1000,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
        return conn

    def initialize(self) -> None:
        conn = self.connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            self._precheck_existing_schema(conn)
            try:
                conn.executescript(SCHEMA)
            except sqlite3.Error as exc:
                raise RepositoryError(
                    "REPOSITORY_SCHEMA_INCOMPATIBLE",
                    str(exc),
                ) from exc
            conn.execute(
                "INSERT OR IGNORE INTO schema_metadata(key, value) "
                "VALUES('schema_version', ?)",
                (SCHEMA_VERSION,),
            )
            self._check_schema(conn)
        finally:
            conn.close()

    def _precheck_existing_schema(
        self,
        conn: sqlite3.Connection,
    ) -> None:
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if "schema_metadata" in tables:
            version = conn.execute(
                "SELECT value FROM schema_metadata "
                "WHERE key='schema_version'"
            ).fetchone()
            if version is not None and version["value"] != SCHEMA_VERSION:
                raise RepositoryError(
                    "REPOSITORY_SCHEMA_INCOMPATIBLE",
                    (
                        "expected schema_version="
                        f"{SCHEMA_VERSION}, found {version['value']}"
                    ),
                )
        problems: list[str] = []
        for table, required in REQUIRED_COLUMNS.items():
            if table not in tables:
                continue
            existing = {
                row["name"]
                for row in conn.execute(
                    f"PRAGMA table_info({table})"
                ).fetchall()
            }
            missing = sorted(required - existing)
            if missing:
                problems.append(
                    f"{table} missing columns: {', '.join(missing)}"
                )
        if problems:
            raise RepositoryError(
                "REPOSITORY_SCHEMA_INCOMPATIBLE",
                "; ".join(problems),
            )

    def _check_schema(self, conn: sqlite3.Connection) -> None:
        version = conn.execute(
            "SELECT value FROM schema_metadata "
            "WHERE key='schema_version'"
        ).fetchone()
        if version is None or version["value"] != SCHEMA_VERSION:
            raise RepositoryError(
                "REPOSITORY_SCHEMA_INCOMPATIBLE",
                (
                    "expected schema_version="
                    f"{SCHEMA_VERSION}, found "
                    f"{version['value'] if version else 'missing'}"
                ),
            )
        problems: list[str] = []
        for table, required in REQUIRED_COLUMNS.items():
            rows = conn.execute(
                f"PRAGMA table_info({table})"
            ).fetchall()
            existing = {row["name"] for row in rows}
            if not existing:
                problems.append(f"{table} table missing")
                continue
            missing = sorted(required - existing)
            if missing:
                problems.append(
                    f"{table} missing columns: {', '.join(missing)}"
                )
        if problems:
            raise RepositoryError(
                "REPOSITORY_SCHEMA_INCOMPATIBLE",
                "; ".join(problems),
            )

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except sqlite3.Error as exc:
            conn.rollback()
            raise RepositoryError(
                "COMMIT_TRANSACTION_FAILED",
                str(exc),
            ) from exc
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def get_record(
        self,
        document_id: str,
        record_key: str,
    ) -> ParameterRecord | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM parameter_records "
                "WHERE document_id=? AND record_key=?",
                (document_id, record_key),
            ).fetchone()
            return _record_from_row(row) if row else None
        finally:
            conn.close()

    def get_record_by_id(
        self,
        record_id: str,
    ) -> ParameterRecord | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM parameter_records WHERE record_id=?",
                (record_id,),
            ).fetchone()
            return _record_from_row(row) if row else None
        finally:
            conn.close()

    def get_version(
        self,
        record_id: str,
        candidate_version: int,
    ) -> dict[str, Any] | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM parameter_record_versions "
                "WHERE record_id=? AND candidate_version=?",
                (record_id, candidate_version),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def get_record_by_business_key(
        self,
        document_id: str,
        business_key: str,
    ) -> ParameterRecord | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM parameter_records "
                "WHERE document_id=? AND business_key=?",
                (document_id, business_key),
            ).fetchone()
            return _record_from_row(row) if row else None
        finally:
            conn.close()

    def list_records(
        self,
        document_id: str | None = None,
    ) -> list[ParameterRecord]:
        conn = self.connect()
        try:
            if document_id is None:
                rows = conn.execute(
                    "SELECT * FROM parameter_records "
                    "ORDER BY document_id, business_key"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM parameter_records "
                    "WHERE document_id=? "
                    "ORDER BY business_key",
                    (document_id,),
                ).fetchall()
            return [_record_from_row(row) for row in rows]
        finally:
            conn.close()

    def list_versions(self, record_id: str) -> list[dict[str, Any]]:
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT * FROM parameter_record_versions "
                "WHERE record_id=? "
                "ORDER BY candidate_version",
                (record_id,),
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()

    def list_evidence(
        self,
        version_id: str,
    ) -> list[dict[str, Any]]:
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT * FROM parameter_record_evidence "
                "WHERE version_id=? ORDER BY evidence_id",
                (version_id,),
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()

    def get_commit_attempt(
        self,
        idempotency_key: str,
    ) -> dict[str, Any] | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM commit_attempts WHERE idempotency_key=?",
                (idempotency_key,),
            ).fetchone()
            if row is None:
                return None
            result = dict(row)
            result["result"] = json.loads(result.pop("result_json"))
            return result
        finally:
            conn.close()

    def count_records(self, document_id: str | None = None) -> int:
        conn = self.connect()
        try:
            if document_id is None:
                return int(conn.execute(
                    "SELECT COUNT(*) FROM parameter_records"
                ).fetchone()[0])
            return int(conn.execute(
                "SELECT COUNT(*) FROM parameter_records "
                "WHERE document_id=?",
                (document_id,),
            ).fetchone()[0])
        finally:
            conn.close()
