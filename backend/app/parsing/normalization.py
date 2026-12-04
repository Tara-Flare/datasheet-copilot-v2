"""V2-neutral numeric and header normalization primitives.

This module intentionally has no dependency on V1 extraction, validation or
graph code. V1 keeps its historical implementation unchanged.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation


def normalize_header(value: str) -> str:
    """Normalize a table header, ignoring footnote markers."""

    text = str(value).lower()
    text = re.sub(r"\([^)]*\)", " ", text)
    return re.sub(r"[^a-z]", "", text)


def parse_number(value):
    """Parse a single numeric cell value into Decimal, or return None."""

    text = str(value).strip()
    pattern = (
        r"[+-]?"
        r"(?:\d+(?:\.\d*)?|\.\d+)"
        r"(?:[eE][+-]?\d+)?"
    )
    if not re.fullmatch(pattern, text):
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None
