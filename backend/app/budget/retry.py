"""Explicit retry policy for model provider failures."""

from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from typing import Callable


RETRYABLE_STATUS_CODES = frozenset({
    408,  # request timeout
    425,  # too early
    429,  # rate limit
    500,
    502,
    503,
    504,
})

RETRYABLE_EXCEPTION_NAMES = {
    "APIConnectionError",
    "APITimeoutError",
    "ConnectError",
    "ConnectTimeout",
    "ConnectionError",
    "InternalServerError",
    "RateLimitError",
    "ReadTimeout",
    "RemoteProtocolError",
    "ServiceUnavailableError",
    "Timeout",
    "TimeoutError",
    "TransportError",
    "WriteTimeout",
}

NON_RETRYABLE_EXCEPTION_NAMES = {
    "AuthenticationError",
    "BadRequestError",
    "KeyError",
    "PermissionDeniedError",
    "TypeError",
    "ValueError",
}


@dataclass(frozen=True)
class RetryPolicy:
    """Retry only explicitly recoverable provider failures."""

    max_retries: int = 0
    base_delay_seconds: float = 0.25
    max_delay_seconds: float = 2.0
    jitter_ratio: float = 0.2
    retry_status_codes: frozenset[int] = RETRYABLE_STATUS_CODES
    sleep: Callable[[float], None] = field(
        default=time.sleep,
        repr=False,
        compare=False,
    )
    random: Callable[[], float] = field(
        default=random.random,
        repr=False,
        compare=False,
    )

    def is_retryable(self, exc: BaseException) -> bool:
        name = type(exc).__name__
        if name in NON_RETRYABLE_EXCEPTION_NAMES:
            return False

        status = _status_code(exc)
        if status is not None:
            return status in self.retry_status_codes

        if isinstance(exc, (TimeoutError, ConnectionError)):
            return True

        if name in RETRYABLE_EXCEPTION_NAMES:
            return True

        module = type(exc).__module__.lower()
        if any(token in module for token in ("httpx", "httpcore", "openai")):
            return any(
                token in name.lower()
                for token in (
                    "timeout",
                    "connect",
                    "ratelimit",
                    "service",
                    "server",
                    "transport",
                )
            )
        return False

    def reason_code(self, exc: BaseException) -> str:
        status = _status_code(exc)
        if status == 429:
            return "RETRYABLE_RATE_LIMIT"
        if status in {408, 504}:
            return "RETRYABLE_TIMEOUT"
        if status is not None and 500 <= status <= 599:
            return "RETRYABLE_SERVER_ERROR"
        name = type(exc).__name__.lower()
        if "timeout" in name:
            return "RETRYABLE_TIMEOUT"
        if "connect" in name or "transport" in name:
            return "RETRYABLE_NETWORK"
        return "RETRYABLE_ERROR"

    def delay_for(self, retry_number: int) -> float:
        """Exponential backoff with bounded symmetric jitter."""

        exponent = max(0, int(retry_number) - 1)
        base = min(
            self.max_delay_seconds,
            self.base_delay_seconds * (2 ** exponent),
        )
        if self.jitter_ratio <= 0:
            return max(0.0, base)
        spread = base * self.jitter_ratio
        jitter = (self.random() * 2.0 - 1.0) * spread
        return max(0.0, min(self.max_delay_seconds, base + jitter))

    def wait(self, retry_number: int) -> None:
        self.sleep(self.delay_for(retry_number))


def _status_code(exc: BaseException) -> int | None:
    for attr in ("status_code", "status", "http_status"):
        value = getattr(exc, attr, None)
        if value is None:
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    response = getattr(exc, "response", None)
    value = getattr(response, "status_code", None)
    if value is not None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
    return None
