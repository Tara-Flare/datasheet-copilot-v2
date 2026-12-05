"""Unit and condition normalization for Gold evaluation."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Iterable

from app.evaluation.schemas import ConditionClause, ValueSpec
from app.validation.units import UNIT_MAP, normalize_unit


SYMBOL_REPLACEMENTS = (
    ("≤", "<="),
    ("≥", ">="),
    ("–", "-"),
    ("−", "-"),
    ("—", "-"),
    ("µ", "u"),
    ("μ", "u"),
    ("×", "x"),
    ("·", "*"),
    ("⋅", "*"),
    ("Ω", "ohm"),
    ("Ω", "ohm"),
    ("|", ";"),
    ("；", ";"),
)
CONDITION_SPLIT_RE = re.compile(r"[;|]")
CONDITION_COMMA_SPLIT_RE = re.compile(
    r",\s*(?=(?:[A-Za-z]|\d|\.)[^,;]{0,32}?(?:<=|>=|<|>|=))"
)
CONDITION_ATOM_RE = re.compile(
    r"([A-Za-z][A-Za-z0-9_()/]*)\s*"
    r"(<=|>=|=|<|>)\s*"
    r"([^,;]+)"
)
NUMBER_RE = re.compile(
    r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$"
)


def normalize_text(value) -> str:
    text = str(value or "").casefold()
    for source, target in SYMBOL_REPLACEMENTS:
        text = text.replace(source, target)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def normalize_condition_text(value) -> str:
    return re.sub(r"\s+", "", normalize_text(value))


def parse_decimal(value) -> Decimal | None:
    text = str(value or "").strip()
    if not NUMBER_RE.fullmatch(text):
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def canonical_unit(unit: str | None) -> str | None:
    if unit is None:
        return None
    normalized = normalize_unit(str(unit))
    return normalized or None


def unit_dimension(unit: str | None) -> str | None:
    normalized = canonical_unit(unit)
    if normalized is None or normalized not in UNIT_MAP:
        return None
    return UNIT_MAP[normalized][0]


def to_base(value, unit: str | None) -> tuple[Decimal | None, str | None]:
    number = parse_decimal(value)
    normalized = canonical_unit(unit)
    if number is None or normalized is None:
        return None, None
    if normalized not in UNIT_MAP:
        return None, None
    dimension, factor, _ = UNIT_MAP[normalized]
    return number * Decimal(str(factor)), dimension


def measurement_equivalent(
    gold_value: ValueSpec,
    gold_unit: str | None,
    pred_value: ValueSpec,
    pred_unit: str | None,
) -> bool:
    gv, gdim = to_base(gold_value.numeric or gold_value.raw, gold_unit)
    pv, pdim = to_base(pred_value.numeric or pred_value.raw, pred_unit)
    if gv is not None and pv is not None:
        return gdim == pdim and gv == pv
    # Fallback: compare normalized raw value + unit for non-convertible units.
    return (
        normalize_text(gold_value.numeric or gold_value.raw)
        == normalize_text(pred_value.numeric or pred_value.raw)
        and canonical_unit(gold_unit) == canonical_unit(pred_unit)
    )


def unit_equivalent(gold_unit: str | None, pred_unit: str | None) -> bool:
    """Unit-field accuracy: canonical token equality, not physical scaling."""

    return canonical_unit(gold_unit) == canonical_unit(pred_unit)


def condition_clause_texts(value: str | None) -> list[str]:
    text = normalize_text(value)
    if not text:
        return []
    parts: list[str] = []
    for part in CONDITION_SPLIT_RE.split(text):
        for subpart in CONDITION_COMMA_SPLIT_RE.split(part):
            value = subpart.strip()
            if value:
                parts.append(value)
    return parts


def canonical_condition_set(values: Iterable[str | ConditionClause]) -> tuple[str, ...]:
    clauses: list[str] = []
    for value in values:
        if isinstance(value, ConditionClause):
            clauses.append(normalize_condition_text(value.normalized_text))
        else:
            clauses.extend(
                normalize_condition_text(part)
                for part in condition_clause_texts(value)
            )
    return tuple(sorted({clause for clause in clauses if clause}))


def conditions_equivalent(
    gold_conditions: Iterable[str | ConditionClause],
    pred_conditions: Iterable[str | ConditionClause],
) -> bool:
    return canonical_condition_set(gold_conditions) == canonical_condition_set(
        pred_conditions
    )


def condition_coverage(
    gold_conditions: Iterable[str | ConditionClause],
    pred_conditions: Iterable[str | ConditionClause],
) -> float | None:
    gold = set(canonical_condition_set(gold_conditions))
    pred = set(canonical_condition_set(pred_conditions))
    if not gold:
        return None
    return len(gold & pred) / len(gold)


def to_condition_clauses(
    raw_conditions: str | None,
    *,
    scope: str = "row",
    source_evidence_id: str | None = None,
    required: bool = True,
) -> list[ConditionClause]:
    clauses: list[ConditionClause] = []
    for index, part in enumerate(condition_clause_texts(raw_conditions)):
        match = CONDITION_ATOM_RE.search(part)
        variable = match.group(1) if match else None
        operator = match.group(2) if match else None
        value = match.group(3).strip() if match else None
        unit = None
        if value:
            unit_match = re.search(
                r"([A-Za-z%°][A-Za-z0-9%°/]*)\s*$", value
            )
            if unit_match:
                unit = unit_match.group(1)
        clauses.append(
            ConditionClause(
                clause_id=f"cond-{index + 1}",
                raw_text=part,
                normalized_text=normalize_condition_text(part),
                variable=variable,
                operator=operator,
                value=value,
                unit=unit,
                scope=scope,
                source_evidence_id=source_evidence_id,
                required=required,
            )
        )
    return clauses


def value_spec(raw: str, *, numeric: str | None = None) -> ValueSpec:
    text = str(raw or "").strip()
    parsed = parse_decimal(text)
    if numeric is not None:
        parsed = parse_decimal(numeric)
    if parsed is None:
        return ValueSpec(raw=text, numeric=None, kind="non_numeric")
    return ValueSpec(raw=text, numeric=str(parsed), kind="numeric")
