"""Deterministic evidence/condition rules for annotation and repair.

The helpers in this module only use source text, table rows and footnote
markers. They do not read Candidate, E5 output or Gold answers.
"""

from __future__ import annotations

import re
from collections import OrderedDict
from typing import Any, Iterable

from app.parsing.logical_rows import parse_ground_current_groups


FOOTNOTE_MARKER_RE = re.compile(r"\((\d+)\)")
VARIABLE_RE = re.compile(
    r"\b(VIN|VOUT|IOUT|ILOAD|IL|TJ|TA|VEN|CIN|COUT|CL|VDO|VUVLO)\b",
    re.IGNORECASE,
)
ASSIGNMENT_RE = re.compile(
    r"\b([A-Z][A-Z0-9()/]*)\s*=\s*"
    r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)\s*[A-Za-zµ%°]+)",
)
NUMERIC_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")
UNIT_TOKEN_RE = re.compile(
    r"^(?:[pnumkKMGTµu]?(?:V|A|Ω|F|H|Hz|s|S|W|C)|%|°C|dB(?:m)?|mV|mA|nA|µA|uA)$"
)
NON_CONDITION_NOTES = (
    "unless otherwise noted",
    "typical values",
    "specified by design",
)


def extract_footnote_markers(text: str | None) -> set[str]:
    raw = str(text or "")
    markers = set(FOOTNOTE_MARKER_RE.findall(raw))
    markers |= {
        match.group(1)
        for match in re.finditer(
            r"\bNote\s*(\d+)\b",
            raw,
            flags=re.IGNORECASE,
        )
    }
    # Datasheets commonly put a superscript footnote number after the
    # parameter name, e.g. "Dropout Voltage (VIN-VOUT) 2 | ...".
    parameter = raw.split("|", 1)[0]
    match = re.search(r"\s+(\d{1,2})\s*$", parameter)
    if match:
        markers.add(match.group(1))
    return markers


def applicable_footnotes(
    text: str,
    footnotes: Iterable[Any],
) -> list[Any]:
    """Return only footnotes whose markers occur in the row text."""

    markers = extract_footnote_markers(text)
    if not markers:
        return []
    result = []
    for note in footnotes:
        marker = str(getattr(note, "marker", "") or "").strip()
        if not marker:
            text_markers = FOOTNOTE_MARKER_RE.findall(
                str(getattr(note, "text", "") or "")
            )
            marker = text_markers[0] if text_markers else ""
        normalized = marker.strip("()")
        if normalized in markers:
            result.append(note)
    return result


def split_condition_text(text: str | None) -> list[str]:
    """Split row/table condition text without breaking ranges."""

    raw = str(text or "").strip()
    if not raw:
        return []
    parts: list[str] = []
    for part in re.split(r"[;|]", raw):
        subparts = re.split(
            r",\s*(?=(?:[A-Za-z]|\d|\.)[^,;]{0,32}?"
            r"(?:<=|>=|<|>|=|≤|≥))",
            part,
        )
        for subpart in subparts:
            value = subpart.strip(" .")
            if value:
                parts.append(value)
    return parts


CONDITION_VARIABLE_ALIASES = {
    "IL": "ILOAD",
    "EN": "VEN",
    "VENABLE": "VEN",
}


def condition_variable(clause: str) -> str | None:
    match = VARIABLE_RE.search(str(clause or ""))
    if match is None:
        return None
    variable = match.group(1).upper()
    return CONDITION_VARIABLE_ALIASES.get(variable, variable)


def parse_table_defaults(lines: list[str]) -> dict[str, Any]:
    """Parse the table-level 'Specified at ... unless otherwise noted' block."""

    start = None
    for index, line in enumerate(lines):
        lowered = line.casefold()
        if (
            "specified at" in lowered
            or lowered.startswith("over operating")
            or (
                (
                    "unless otherwise noted" in lowered
                    and (
                        lowered.startswith("at ")
                        or " at " in lowered
                    )
                )
                or (
                    lowered.startswith("at ")
                    and "=" in lowered
                )
                or (
                    (
                        "unless otherwise specified" in lowered
                        or "unless otherwise noted" in lowered
                        or "unless otherwise indicated" in lowered
                    )
                    and ("all limits" in lowered or "=" in lowered)
                )
            )
        ):
            start = index
            break
    if start is None:
        return {"conditions": [], "notes": []}
    if lines[start].casefold().startswith("over operating"):
        return {
            "conditions": [lines[start].strip(" .")],
            "notes": [],
        }
    collected: list[str] = []
    for line in lines[start:]:
        if line.strip().upper().startswith("PARAMETER"):
            break
        collected.append(line.strip())
    raw_text = " ".join(collected)
    notes: list[str] = []
    if "boldface" in raw_text.casefold():
        boldface = re.search(
            r"Boldface[^.]*\.",
            raw_text,
            flags=re.IGNORECASE,
        )
        if boldface:
            notes.append(boldface.group(0).strip(" ."))
    if "full operating junction temperature" in raw_text.casefold():
        full_temp = re.search(
            r"Specifications with standard type.*?\.",
            raw_text,
            flags=re.IGNORECASE,
        )
        if full_temp:
            notes.append(full_temp.group(0).strip(" ."))
    text = raw_text
    text = re.sub(
        r"^(?:Specified at|At)\s+",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"^.*?Electrical Characteristics:\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"^.*?unless otherwise specified,?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"^.*?unless otherwise indicated,?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"unless otherwise noted\.?",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"^.*?all limits are established for\s+",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = re.split(
        r"\.\s*Boldface",
        text,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    text = re.sub(r"\s+and\s+", ", ", text)
    clauses = split_condition_text(text)
    conditions: list[str] = []
    for clause in clauses:
        pieces = re.split(
            r"\(unless otherwise noted\)|Typical values",
            clause,
            flags=re.IGNORECASE,
        )
        condition_text = pieces[0].strip(" ,.")
        note_text = " ".join(
            piece.strip(" ,.") for piece in pieces[1:] if piece.strip(" ,.")
        )
        if note_text:
            notes.append(note_text)
        if condition_text and condition_variable(condition_text):
            conditions.append(condition_text)
        elif condition_text:
            notes.append(condition_text)
    # Remove trailing conjunction leftovers.
    conditions = [
        re.sub(r"^and\s+", "", clause, flags=re.IGNORECASE).strip(" ,.")
        for clause in conditions
    ]
    return {"conditions": conditions, "notes": notes}


def footnote_condition_clauses(footnote_text: str | None) -> list[str]:
    """Extract only explicit variable assignments from a footnote."""

    text = str(footnote_text or "")
    clauses = []
    for match in ASSIGNMENT_RE.finditer(text):
        variable = match.group(1).upper()
        value = match.group(2).strip(" .")
        if variable in {
            "VIN",
            "VOUT",
            "IOUT",
            "ILOAD",
            "TJ",
            "TA",
            "VEN",
            "CIN",
            "COUT",
            "CL",
        }:
            clauses.append(f"{variable} = {value}")
    if "ramping vin down" in text.casefold():
        clauses.append("VIN = swept down to VOUT = 95% × VOUT(nom)")
    return clauses


def resolve_conditions(
    table_defaults: list[str],
    row_conditions: list[str],
    footnote_conditions: list[str],
) -> dict[str, Any]:
    """Resolve effective conditions with row > footnote > table precedence."""

    effective: OrderedDict[str, str] = OrderedDict()
    sources: dict[str, str] = {}
    overrides: list[dict[str, str]] = []

    def apply(clauses: list[str], source: str) -> None:
        for clause in clauses:
            key = condition_variable(clause) or clause
            if key in effective:
                overrides.append({
                    "variable": key,
                    "from": sources.get(key, ""),
                    "to": source,
                    "previous": effective[key],
                    "replacement": clause,
                })
            effective[key] = clause
            sources[key] = source

    apply(table_defaults, "table")
    apply(footnote_conditions, "footnote")
    apply(row_conditions, "row")
    return {
        "effective_conditions": list(effective.values()),
        "condition_sources": sources,
        "overrides": overrides,
    }
