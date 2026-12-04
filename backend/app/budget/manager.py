"""Concurrency-safe run-level budget ledger."""

from __future__ import annotations

import copy
import json
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from app.schemas.budget import BudgetLimits, BudgetSummary


BUDGET_SCHEMA_VERSION = "budget/v1"


class BudgetError(RuntimeError):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail or code


class BudgetAlreadyExistsError(BudgetError):
    pass


class BudgetStateError(BudgetError):
    pass


@dataclass(frozen=True)
class BudgetDecision:
    allowed: bool
    reason_code: str | None = None
    reservation_id: str | None = None


class SQLiteBudgetStore:
    """Small durable ledger store, separate from business data."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        busy_timeout_ms: int = 5000,
    ):
        self.db_path = str(db_path)
        self.busy_timeout_ms = int(busy_timeout_ms)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

    def load(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            self._ensure_schema(conn)
            row = conn.execute(
                "SELECT payload_json FROM run_budgets WHERE run_id=?",
                (run_id,),
            ).fetchone()
            if row is None:
                return None
            try:
                return json.loads(row["payload_json"])
            except (TypeError, ValueError) as exc:
                raise BudgetStateError(
                    "BUDGET_LEDGER_CORRUPT",
                    str(exc),
                ) from exc

    def save(self, run_id: str, payload: dict[str, Any]) -> None:
        text = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
        )
        updated_at = str(payload.get("updated_at") or _utc_now())
        with self._connect() as conn:
            self._ensure_schema(conn)
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    INSERT INTO run_budgets(
                        run_id, payload_json, updated_at
                    ) VALUES(?,?,?)
                    ON CONFLICT(run_id) DO UPDATE SET
                        payload_json=excluded.payload_json,
                        updated_at=excluded.updated_at
                    """,
                    (run_id, text, updated_at),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self.db_path,
            timeout=self.busy_timeout_ms / 1000,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
        return conn

    @staticmethod
    def _ensure_schema(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS run_budgets(
                run_id TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )


class BudgetManager:
    """Run-level ledger shared by all parallel workers.

    In-process mutations are serialized with an RLock. If a store is
    supplied, every mutation is written durably before the caller proceeds.
    """

    def __init__(
        self,
        run_id: str,
        *,
        limits: BudgetLimits | None = None,
        store: SQLiteBudgetStore | None = None,
        resume: bool = False,
        clock: Callable[[], datetime] | None = None,
    ):
        self.run_id = str(run_id or "").strip()
        if not self.run_id:
            raise BudgetStateError(
                "BUDGET_RUN_ID_MISSING",
                "run_id is required",
            )
        self.limits = limits or BudgetLimits()
        self.store = store
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = threading.RLock()
        self._state = self._new_state()

        loaded = self.store.load(self.run_id) if self.store else None
        if loaded is not None and not resume:
            raise BudgetAlreadyExistsError(
                "BUDGET_ALREADY_EXISTS",
                f"run_id={self.run_id}",
            )
        if resume and loaded is not None:
            self._restore(loaded)
        elif resume:
            self._add_reason_locked("BUDGET_LEDGER_MISSING")
            self._persist_locked()

    # ------------------------------------------------------------------
    # Public read model
    # ------------------------------------------------------------------

    def summary(self) -> BudgetSummary:
        with self._lock:
            return self._summary_locked()

    def is_exhausted(self) -> bool:
        with self._lock:
            return bool(self._state["exhausted"])

    @property
    def reason_codes(self) -> list[str]:
        with self._lock:
            return list(self._state["reason_codes"])

    def pause_runtime(self) -> None:
        """Pause the runtime clock, for example while waiting for HITL."""

        with self._lock:
            if self._state.get("paused_at"):
                return
            self._state["paused_at"] = self._now_text()
            self._persist_locked()

    def resume_runtime(self) -> None:
        """Resume the clock after a paused HITL wait."""

        with self._lock:
            paused_at = self._state.get("paused_at")
            if not paused_at:
                return
            paused = _parse_time(paused_at)
            now = self._clock()
            self._state["paused_seconds"] = float(
                self._state.get("paused_seconds") or 0.0
            ) + max(0.0, (now - paused).total_seconds())
            self._state["paused_at"] = None
            self._persist_locked()

    # ------------------------------------------------------------------
    # Model request budget
    # ------------------------------------------------------------------

    def reserve_model_request(
        self,
        *,
        scope: str,
        requested_tokens: int | None = None,
    ) -> BudgetDecision:
        with self._lock:
            reason = self._runtime_reason_locked()
            if reason is None:
                limit = self._state["limits"]["model_requests"]
                if (
                    limit is not None
                    and self._state["model_requests"] >= limit
                ):
                    reason = "BUDGET_MODEL_REQUESTS_EXHAUSTED"
            reserved = (
                self.limits.model_token_reservation
                if requested_tokens is None
                else requested_tokens
            )
            reserved = max(0, int(reserved or 0))
            if reason is None:
                limit = self._state["limits"]["tokens"]
                if limit is not None:
                    available = max(
                        0,
                        limit
                        - self._state["tokens"]
                        - self._state["reserved_tokens"],
                    )
                    if reserved > available:
                        reason = "BUDGET_TOKENS_EXHAUSTED"

            if reason is not None:
                return BudgetDecision(
                    False,
                    self._exhaust_locked(reason, scope),
                )

            reservation_id = "br_" + uuid.uuid4().hex
            self._state["model_requests"] += 1
            self._state["reserved_tokens"] += reserved
            self._state["pending"].append({
                "reservation_id": reservation_id,
                "kind": "model_request",
                "scope": str(scope or "unknown"),
                "reserved_tokens": reserved,
                "created_at": self._now_text(),
            })
            self._persist_locked()
            return BudgetDecision(
                True,
                reservation_id=reservation_id,
            )

    def settle_model_request(
        self,
        reservation_id: str,
        *,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        usage_available: bool = True,
    ) -> BudgetSummary:
        with self._lock:
            pending = self._state["pending"]
            index = next(
                (
                    position
                    for position, item in enumerate(pending)
                    if item.get("reservation_id") == reservation_id
                ),
                None,
            )
            if index is None:
                self._add_reason_locked(
                    "BUDGET_UNKNOWN_MODEL_RESERVATION"
                )
                self._persist_locked()
                return self._summary_locked()

            reservation = pending.pop(index)
            reserved = int(reservation.get("reserved_tokens") or 0)
            usable = (
                usage_available
                and prompt_tokens is not None
                and completion_tokens is not None
            )
            if usable:
                actual = max(0, int(prompt_tokens)) + max(
                    0,
                    int(completion_tokens),
                )
                overage = max(0, actual - reserved)
                self._state["tokens"] += actual
                self._state["reserved_tokens"] = max(
                    0,
                    self._state["reserved_tokens"] - reserved,
                )
                if overage:
                    self._state["overage_tokens"] += overage
                    self._add_reason_locked("BUDGET_TOKEN_OVERAGE")
                limit = self._state["limits"].get("tokens")
                if limit is not None and (
                    self._state["tokens"]
                    + self._state["reserved_tokens"]
                    > int(limit)
                ):
                    self._state["exhausted"] = True
                    if not self._state.get("exhausted_scope"):
                        self._state["exhausted_scope"] = str(
                            reservation.get("scope") or "unknown"
                        )
                    self._add_reason_locked(
                        "BUDGET_TOKEN_LIMIT_EXCEEDED"
                    )
                    self._add_reason_locked(
                        "GLOBAL_BUDGET_EXHAUSTED"
                    )
            else:
                # Keep the reservation held: exact usage is unknown and must
                # not be silently refunded or invented.
                self._state["uncertain_model_requests"] += 1
                self._state["uncertain_tokens"] += reserved
                self._add_reason_locked(
                    "BUDGET_UNCERTAIN_TOKEN_USAGE"
                )
            self._persist_locked()
            return self._summary_locked()

    # ------------------------------------------------------------------
    # Tool and retry budgets
    # ------------------------------------------------------------------

    def reserve_tool_call(self, *, scope: str) -> BudgetDecision:
        with self._lock:
            reason = self._runtime_reason_locked()
            if reason is None:
                limit = self._state["limits"]["tool_calls"]
                if (
                    limit is not None
                    and self._state["tool_calls"] >= limit
                ):
                    reason = "BUDGET_TOOL_CALLS_EXHAUSTED"
            if reason is not None:
                return BudgetDecision(
                    False,
                    self._exhaust_locked(reason, scope),
                )
            self._state["tool_calls"] += 1
            self._persist_locked()
            return BudgetDecision(True)

    def consume_retry(self, *, scope: str) -> BudgetDecision:
        with self._lock:
            reason = self._runtime_reason_locked()
            if reason is None:
                limit = self._state["limits"]["retries"]
                if (
                    limit is not None
                    and self._state["retries"] >= limit
                ):
                    reason = "BUDGET_RETRIES_EXHAUSTED"
            if reason is not None:
                return BudgetDecision(
                    False,
                    self._exhaust_locked(reason, scope),
                )
            self._state["retries"] += 1
            self._persist_locked()
            return BudgetDecision(True)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _new_state(self) -> dict[str, Any]:
        now = self._now_text()
        return {
            "schema_version": BUDGET_SCHEMA_VERSION,
            "run_id": self.run_id,
            "limits": self.limits.model_dump(),
            "model_requests": 0,
            "tool_calls": 0,
            "tokens": 0,
            "retries": 0,
            "reserved_tokens": 0,
            "overage_tokens": 0,
            "uncertain_model_requests": 0,
            "uncertain_tokens": 0,
            "pending": [],
            "exhausted": False,
            "exhausted_scope": None,
            "reason_codes": [],
            "started_at": now,
            "updated_at": now,
            "paused_at": None,
            "paused_seconds": 0.0,
        }

    def _restore(self, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict):
            raise BudgetStateError("BUDGET_LEDGER_CORRUPT")
        if payload.get("schema_version") != BUDGET_SCHEMA_VERSION:
            raise BudgetStateError(
                "BUDGET_LEDGER_VERSION_MISMATCH",
                str(payload.get("schema_version")),
            )
        if payload.get("run_id") != self.run_id:
            raise BudgetStateError(
                "BUDGET_LEDGER_RUN_MISMATCH",
                str(payload.get("run_id")),
            )
        state = copy.deepcopy(self._state)
        state.update(payload)
        state["pending"] = list(payload.get("pending") or [])
        # Keep persisted limits on resume: a new config must not erase usage.
        state["limits"] = dict(payload.get("limits") or {})
        self._state = state
        self.limits = BudgetLimits.model_validate(state["limits"])

        pending = self._state["pending"]
        carried = [
            item for item in pending
            if item.get("kind") == "model_request"
        ]
        if carried:
            self._state["pending"] = [
                item for item in pending
                if item.get("kind") != "model_request"
            ]
            for item in carried:
                reserved = int(item.get("reserved_tokens") or 0)
                self._state["uncertain_model_requests"] += 1
                self._state["uncertain_tokens"] += reserved
            self._add_reason_locked("BUDGET_UNCERTAIN_MODEL_USAGE")
        self._state["pending"] = [
            item for item in self._state["pending"]
            if item.get("kind") != "tool_call"
        ]
        self._persist_locked()

    def _runtime_reason_locked(self) -> str | None:
        limit = self._state["limits"].get("runtime_seconds")
        if limit is None:
            return None
        if self._elapsed_locked() >= float(limit):
            return "BUDGET_RUNTIME_EXHAUSTED"
        return None

    def _elapsed_locked(self) -> float:
        started = _parse_time(self._state.get("started_at"))
        now = self._clock()
        return max(
            0.0,
            (now - started).total_seconds()
            - self._paused_seconds_locked(now),
        )

    def _paused_seconds_locked(self, now: datetime | None = None) -> float:
        now = now or self._clock()
        paused_seconds = float(
            self._state.get("paused_seconds") or 0.0
        )
        paused_at = self._state.get("paused_at")
        if paused_at:
            paused_seconds += max(
                0.0,
                (now - _parse_time(paused_at)).total_seconds(),
            )
        return paused_seconds

    def _exhaust_locked(self, reason: str, scope: str) -> str:
        self._state["exhausted"] = True
        if not self._state.get("exhausted_scope"):
            self._state["exhausted_scope"] = str(scope or "unknown")
        self._add_reason_locked(reason)
        self._add_reason_locked("GLOBAL_BUDGET_EXHAUSTED")
        self._persist_locked()
        return reason

    def _add_reason_locked(self, reason: str) -> None:
        if reason and reason not in self._state["reason_codes"]:
            self._state["reason_codes"].append(reason)

    def _summary_locked(self) -> BudgetSummary:
        elapsed = self._elapsed_locked()
        pending = self._state["pending"]
        return BudgetSummary(
            run_id=self.run_id,
            limits=BudgetLimits.model_validate(
                self._state["limits"]
            ),
            model_requests=int(self._state["model_requests"]),
            tool_calls=int(self._state["tool_calls"]),
            tokens=int(self._state["tokens"]),
            retries=int(self._state["retries"]),
            reserved_tokens=int(self._state["reserved_tokens"]),
            overage_tokens=int(self._state.get("overage_tokens") or 0),
            uncertain_model_requests=int(
                self._state["uncertain_model_requests"]
            ),
            uncertain_tokens=int(self._state["uncertain_tokens"]),
            elapsed_seconds=round(elapsed, 3),
            paused_seconds=round(self._paused_seconds_locked(), 3),
            pending_model_requests=sum(
                item.get("kind") == "model_request"
                for item in pending
            ),
            exhausted=bool(self._state["exhausted"]),
            exhausted_scope=self._state.get("exhausted_scope"),
            reason_codes=list(self._state["reason_codes"]),
            started_at=str(self._state["started_at"]),
            updated_at=str(self._state["updated_at"]),
        )

    def _persist_locked(self) -> None:
        self._state["updated_at"] = self._now_text()
        if self.store is not None:
            self.store.save(self.run_id, copy.deepcopy(self._state))

    def _now_text(self) -> str:
        return self._clock().isoformat()

    def _now_dt(self):
        return self._clock()


def _parse_time(value: Any) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise BudgetStateError(
            "BUDGET_TIME_INVALID",
            str(value),
        ) from exc
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()
