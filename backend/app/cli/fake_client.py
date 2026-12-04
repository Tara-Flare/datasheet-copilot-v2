"""Scripted offline client used only when explicitly requested."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any


class FakeClientError(RuntimeError):
    pass


class FakeProviderError(Exception):
    def __init__(
        self,
        message: str = "fake provider failure",
        *,
        status_code: int | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code


class ScriptedFakeClient:
    def __init__(self, script_path: str | Path | None):
        self.script_path = (
            str(Path(script_path).resolve())
            if script_path is not None
            else None
        )
        self.events = self._load(script_path)
        self.index = 0
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self.create)
        )

    def create(self, **kwargs):
        if self.index >= len(self.events):
            raise FakeClientError("FAKE_CLIENT_SCRIPT_EXHAUSTED")
        event = self.events[self.index]
        self.index += 1
        if not isinstance(event, dict):
            raise FakeClientError("FAKE_CLIENT_SCRIPT_INVALID")
        if "raise" in event:
            raise _exception(event["raise"])
        return _response(event)

    @staticmethod
    def _load(script_path) -> list[Any]:
        if script_path is None:
            return []
        path = Path(script_path)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise FakeClientError(
                f"FAKE_CLIENT_SCRIPT_INVALID: {exc}"
            ) from exc
        if not isinstance(payload, list):
            raise FakeClientError("FAKE_CLIENT_SCRIPT_INVALID")
        return payload


def _exception(spec) -> BaseException:
    if not isinstance(spec, dict):
        return FakeProviderError()
    kind = str(spec.get("class") or "provider").lower()
    message = str(spec.get("message") or "fake provider failure")
    status = spec.get("status_code")
    if kind in {"value", "valueerror"}:
        return ValueError(message)
    if kind in {"type", "typeerror"}:
        return TypeError(message)
    if kind in {"timeout", "timeouterror"}:
        return TimeoutError(message)
    if kind in {"connection", "connectionerror"}:
        return ConnectionError(message)
    return FakeProviderError(
        message,
        status_code=int(status) if status is not None else None,
    )


def _response(event: dict[str, Any]):
    calls = []
    for raw in event.get("tool_calls") or []:
        calls.append(SimpleNamespace(
            id=str(raw.get("id") or ""),
            type="function",
            function=SimpleNamespace(
                name=str(raw.get("name") or ""),
                arguments=json.dumps(
                    raw.get("arguments") or {},
                    ensure_ascii=False,
                ),
            ),
        ))
    usage = event.get("usage")
    if usage is None:
        usage = {
            "prompt_tokens": 10,
            "completion_tokens": 5,
        }
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content=event.get("content"),
                    tool_calls=calls,
                ),
                finish_reason=str(
                    event.get("finish_reason") or "stop"
                ),
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(
                usage.get("completion_tokens") or 0
            ),
        ),
    )
