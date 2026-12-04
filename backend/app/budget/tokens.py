"""Conservative token estimation without provider-specific tokenizers."""

from __future__ import annotations

import json
from typing import Any


MESSAGE_OVERHEAD_TOKENS = 6
TOOL_OVERHEAD_TOKENS = 8


def estimate_text_tokens(value: Any) -> int:
    """Conservative estimate for text that may contain ASCII or CJK.

    Real tokenizers are provider/model specific. Without introducing one, the
    runtime uses the larger of a character-count and UTF-8 byte-count bound,
    which intentionally over-estimates rather than under-reserving.
    """

    if value is None:
        return 0
    text = value if isinstance(value, str) else json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
    )
    if not text:
        return 0
    chars = len(text)
    byte_count = len(text.encode("utf-8"))
    char_bound = (chars + 2) // 3
    byte_bound = (byte_count + 1) // 2
    return max(1, char_bound, byte_bound)


def estimate_chat_tokens(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    *,
    max_output_tokens: int = 0,
) -> int:
    """Estimate full request tokens including messages and tool schemas."""

    total = 0
    for message in messages or []:
        total += MESSAGE_OVERHEAD_TOKENS
        total += estimate_text_tokens(message.get("role"))
        total += estimate_text_tokens(message.get("content"))
        if message.get("tool_calls"):
            total += estimate_text_tokens(message.get("tool_calls"))
    for tool in tools or []:
        total += TOOL_OVERHEAD_TOKENS
        total += estimate_text_tokens(tool)
    return total + max(0, int(max_output_tokens or 0))
