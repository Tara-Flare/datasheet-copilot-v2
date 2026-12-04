"""Persistent CLI run registry (configuration only, never credentials)."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.agents.datasheet_extraction_agent import AgentConfig
from app.budget.retry import RetryPolicy
from app.schemas.budget import BudgetLimits
from app.services.run_service import RunConfig


class RegistryError(RuntimeError):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail or code


@dataclass
class RunRecord:
    run_id: str
    pdf_path: str
    parameter_names: list[str] = field(default_factory=list)
    max_parallel_workers: int = 3
    model_mode: str = "fake"
    model: str | None = None
    max_model_requests: int = 3
    max_tool_calls: int = 6
    max_tokens: int = 2048
    max_repair_rounds: int = 2
    repair_budget: int = 20
    repair_tool_budget: int = 2
    budget_limits: dict[str, Any] = field(default_factory=dict)
    retry: dict[str, Any] = field(default_factory=dict)
    cache_dir: str | None = None
    checkpoint_db: str | None = None
    business_db: str | None = None
    export_dir: str | None = None
    budget_db: str | None = None
    export_formats: list[str] = field(default_factory=lambda: ["csv", "json"])
    interrupt_before: list[str] = field(default_factory=list)
    fake_client_script: str | None = None
    document_id: str | None = None
    pdf_sha256: str | None = None
    created_at: str = field(default_factory=lambda: _now())
    updated_at: str = field(default_factory=lambda: _now())

    def to_run_config(self) -> RunConfig:
        return RunConfig(
            business_db_path=self.business_db,
            checkpoint_db_path=self.checkpoint_db,
            export_output_dir=self.export_dir,
            export_formats=tuple(self.export_formats),
            pdf_cache_dir=self.cache_dir,
            model=self.model,
            agent_config=AgentConfig(
                max_model_requests=self.max_model_requests,
                max_tool_calls=self.max_tool_calls,
                max_tokens=self.max_tokens,
            ),
            budget_limits=BudgetLimits.model_validate(
                self.budget_limits or {}
            ),
            budget_store_path=self.budget_db,
            retry_policy=RetryPolicy(
                max_retries=int(self.retry.get("max_retries", 2)),
                base_delay_seconds=float(
                    self.retry.get("base_delay_seconds", 0.25)
                ),
                max_delay_seconds=float(
                    self.retry.get("max_delay_seconds", 2.0)
                ),
                jitter_ratio=float(
                    self.retry.get("jitter_ratio", 0.2)
                ),
            ),
            interrupt_before=tuple(self.interrupt_before) or None,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            field_name: getattr(self, field_name)
            for field_name in self.__dataclass_fields__
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "RunRecord":
        known = {
            name for name in cls.__dataclass_fields__
        }
        return cls(**{
            key: value
            for key, value in payload.items()
            if key in known
        })


class RunRegistry:
    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

    def get(self, run_id: str) -> RunRecord | None:
        with self._connect() as conn:
            self._ensure_schema(conn)
            row = conn.execute(
                "SELECT payload_json FROM run_configs WHERE run_id=?",
                (run_id,),
            ).fetchone()
        if row is None:
            return None
        try:
            payload = json.loads(row["payload_json"])
        except (TypeError, ValueError) as exc:
            raise RegistryError(
                "RUN_CONFIG_CORRUPT",
                str(exc),
            ) from exc
        return RunRecord.from_dict(payload)

    def save(self, record: RunRecord, *, create_only: bool = False) -> None:
        record.updated_at = _now()
        payload = json.dumps(
            record.to_dict(),
            ensure_ascii=False,
            sort_keys=True,
        )
        with self._connect() as conn:
            self._ensure_schema(conn)
            conn.execute("BEGIN IMMEDIATE")
            try:
                if create_only and conn.execute(
                    "SELECT 1 FROM run_configs WHERE run_id=?",
                    (record.run_id,),
                ).fetchone():
                    raise RegistryError(
                        "RUN_ALREADY_EXISTS",
                        record.run_id,
                    )
                conn.execute(
                    """
                    INSERT INTO run_configs(
                        run_id, payload_json, created_at, updated_at
                    ) VALUES(?,?,?,?)
                    ON CONFLICT(run_id) DO UPDATE SET
                        payload_json=excluded.payload_json,
                        updated_at=excluded.updated_at
                    """,
                    (
                        record.run_id,
                        payload,
                        record.created_at,
                        record.updated_at,
                    ),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self.db_path,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    @staticmethod
    def _ensure_schema(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS run_configs(
                run_id TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
