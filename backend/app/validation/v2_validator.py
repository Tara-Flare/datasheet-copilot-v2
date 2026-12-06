"""Unified V2 Candidate validator.

This module is the single source of truth for Candidate evidence checks. It
reuses V1 unit conversion, numeric parsing and MIN/TYP/MAX relation rules, and
supports confirmed TableRowFragment evidence.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from app.evaluation.evidence_rules import (
    parse_table_defaults,
    resolve_conditions,
    split_condition_text,
)
from app.parsing.evidence_store import EvidenceStoreError
from app.parsing.normalization import (
    normalize_header,
    parse_number,
)
from app.schemas.candidate import ParameterCandidate
from app.schemas.document import EvidenceRef
from app.schemas.validation import (
    ValidationIssue,
    ValidationReport,
    ValidationResult,
    ValidationSummary,
)
from app.skills.loader import get_ldo_skill
from app.skills.schema import ParameterDefinition
from app.validation.rules import check_min_typ_max
from app.validation.units import convert_to_base, normalize_unit


_LDO_SKILL = get_ldo_skill()
VALUE_TYPE_ALIASES = dict(_LDO_SKILL.value_type_aliases)
VALUE_COLUMN_ALIASES = {
    key: set(values)
    for key, values in _LDO_SKILL.value_column_aliases.items()
}

VALUE_PREFIX_RE = re.compile(
    r"^(min|typ|max|nom|nominal)\s*=\s*(.*)$",
    re.IGNORECASE,
)
NUMERIC_TOKEN_RE = re.compile(r"[+-]?\d+(?:\.\d+)?")
VARIANT_CODE_RE = re.compile(r"/\s*([A-Za-z0-9]+)")
TOKEN_RE = re.compile(r"[a-z0-9]+")


def normalize_comparison(value: Any) -> str:
    """Whitespace- and symbol-insensitive comparison for controlled fields."""

    text = str(value or "").lower()
    for source, target in (
        ("≤", "<="),
        ("≥", ">="),
        ("–", "-"),
        ("−", "-"),
        ("µ", "u"),
        ("μ", "u"),
        ("×", "x"),
        ("|", ";"),
        ("；", ";"),
    ):
        text = text.replace(source, target)
    return re.sub(r"\s+", "", text)


CONDITION_VARIABLE_ALIASES = {
    "IL": "ILOAD",
    "ILOAD": "ILOAD",
    "EN": "VEN",
    "VENABLE": "VEN",
    "VEN": "VEN",
}


def canonical_condition_text(value: Any) -> str:
    text = normalize_comparison(value)
    text = re.sub(r"\(\s*note\s*\d+\s*\)", "", text)
    text = text.replace("(", "").replace(")", "")
    text = re.sub(r"^(?:for|at)", "", text)
    for alias, canonical in CONDITION_VARIABLE_ALIASES.items():
        text = re.sub(
            rf"(?<![a-z0-9]){alias.lower()}(?![a-z0-9])",
            canonical.lower(),
            text,
        )
    return text.strip(" .")


def condition_clauses(value: Any) -> list[str]:
    """Split a condition string into normalized independent clauses."""

    text = normalize_comparison(value)
    if not text:
        return []
    return [
        canonical_condition_text(clause)
        for clause in re.split(r"[;,]", text)
        if clause
    ]


def _clause_in_text(clause: str, text: str) -> bool:
    """Find a clause without matching a numeric prefix or suffix.

    ``IOUT = 0`` must not be satisfied by ``IOUT = 0.5 mA`` and
    ``TJ = 25`` must not be satisfied by ``TJ = 250``.
    """

    if not clause or not text:
        return False
    start = 0
    while True:
        index = text.find(clause, start)
        if index < 0:
            return False
        before = text[index - 1] if index > 0 else ""
        end = index + len(clause)
        after = text[end] if end < len(text) else ""
        starts_numeric = clause[0].isdigit() or clause[0] in "+-."
        ends_numeric = clause[-1].isdigit() or clause[-1] == "."
        if starts_numeric and (before.isdigit() or before == "."):
            start = index + 1
            continue
        if ends_numeric and (after.isdigit() or after == "."):
            start = index + 1
            continue
        return True


def normalize_value_type(value: Any) -> str | None:
    return VALUE_TYPE_ALIASES.get(str(value or "").strip().lower())


def _tokens(value: Any) -> set[str]:
    return set(TOKEN_RE.findall(str(value or "").lower()))


def _append_issue(
    issues: list[ValidationIssue],
    code: str,
    message: str,
    severity: str = "pending",
) -> None:
    if any(
        issue.code == code and issue.message == message
        for issue in issues
    ):
        return
    issues.append(
        ValidationIssue(
            code=code,
            message=message,
            severity=severity,
        )
    )


def _status(issues: list[ValidationIssue]) -> str:
    if any(issue.severity == "error" for issue in issues):
        return "invalid"
    if issues:
        return "pending_review"
    return "validated"


def _section_header_text(text: str) -> str:
    """Return the preamble before the first table header/row.

    A whole section may contain both enabled and disabled rows. Working-state
    context must come from the section preamble, not from unrelated rows.
    """

    source = str(text or "")
    match = re.search(
        r"\n(?:PARAMETER|SYMBOL|MIN|MAX|TYP|VIN|VOUT|IOUT)\b",
        source,
        re.IGNORECASE,
    )
    if match:
        source = source[:match.start()]
    return source[:1200]


CONDITION_ATOM_RE = re.compile(
    r"([A-Za-z][A-Za-z0-9_()/]*)\s*"
    r"(<=|>=|≤|≥|=|<|>)\s*([^,;]+)"
)
CONDITION_RANGE_RE = re.compile(
    r"([0-9][0-9.]*\s*[A-Za-zµμ%°]+)\s*"
    r"(<=|>=|≤|≥)\s*"
    r"([A-Za-z][A-Za-z0-9_()/]*)\s*"
    r"(<=|>=|≤|≥)\s*([^,;|]+)"
)
FOOTNOTE_CONDITION_VARS = {
    "IOUT",
    "IIN",
    "VIN",
    "VEN",
    "EN",
    "TJ",
    "TA",
    "TEMP",
    "LOAD",
}


@dataclass(frozen=True)
class ConditionContext:
    row_conditions: str | None
    table_conditions: str | None
    section_conditions: str | None
    footnote_atoms: list[str]
    effective_conditions: str | None
    sources: list[str]
    conflicts: list[str]


def _clean_condition_value(value: str) -> str:
    text = re.split(
        r"\((?:unless|note|typical)",
        str(value or ""),
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    return text.strip(" .")


def _clean_atom(atom: str) -> str:
    return re.sub(r"\s*\(\s*\)\s*$", "", atom).strip(" .")


def _condition_atoms(
    text: str,
    *,
    variables: set[str] | None = None,
) -> list[str]:
    atoms: list[str] = []
    for line in str(text or "").splitlines():
        ranges: list[tuple[int, int, str]] = []
        for match in CONDITION_RANGE_RE.finditer(line):
            lower, variable, upper = (
                match.group(1).strip(),
                match.group(3).strip(),
                match.group(5).strip(),
            )
            if variables is not None and variable.upper() not in variables:
                continue
            atom = _clean_atom(
                f"{lower} {match.group(2).strip()} {variable} "
                f"{match.group(4).strip()} {upper}"
            )
            ranges.append((match.start(), match.end(), atom))
            if atom not in atoms:
                atoms.append(atom)
        for match in CONDITION_ATOM_RE.finditer(line):
            if any(
                start <= match.start() and match.end() <= end
                for start, end, _ in ranges
            ):
                continue
            variable = match.group(1).strip()
            if variables is not None and variable.upper() not in variables:
                continue
            value = _clean_condition_value(match.group(3))
            if not value:
                continue
            atom = _clean_atom(
                f"{variable} {match.group(2).strip()} {value}"
            )
            if atom not in atoms:
                atoms.append(atom)
    return atoms


def _atom_variable(atom: str) -> str | None:
    match = CONDITION_ATOM_RE.match(atom)
    if match is None:
        return None
    variable = match.group(1).strip().upper()
    return CONDITION_VARIABLE_ALIASES.get(variable, variable)


SECTION_NUMBER_RE = re.compile(r"^\s*\d+(?:\.\d+)*\.?\s*")


def _container_condition_text(section) -> str | None:
    header = _section_header_text(getattr(section, "text", ""))
    lines = [line.strip() for line in header.splitlines() if line.strip()]
    title = str(getattr(section, "title", "") or "").strip()
    while lines and re.fullmatch(r"\d+(?:\.\d+)*\.?", lines[0]):
        lines = lines[1:]
    title_text = SECTION_NUMBER_RE.sub("", title)
    while (
        lines
        and title_text
        and normalize_comparison(
            SECTION_NUMBER_RE.sub("", lines[0])
        )
        == normalize_comparison(title_text)
    ):
        lines = lines[1:]
    text = " ".join(lines)
    return text.strip() or None


def resolve_condition_context(
    document_index,
    evidence: EvidenceRef,
    cited_refs=(),
) -> ConditionContext:
    """Resolve evidence-backed conditions by scope.

    Precedence is row > table context > section context. Footnote atoms are
    appended only when cited, table-bound, and non-conflicting. No condition is
    invented when no evidence source exists.
    """

    row_conditions = str(evidence.test_conditions or "").strip() or None
    table_conditions: str | None = None
    section_conditions: str | None = None
    table_source: str | None = None
    section_source: str | None = None

    if document_index is not None:
        if evidence.table_id is not None:
            table = document_index.get_table(evidence.table_id)
            if table is not None and table.section_id:
                section = document_index.get_section(table.section_id)
                if section is not None:
                    table_conditions = _container_condition_text(section)
                    if table_conditions:
                        table_source = f"table:{table.section_id}"
        if evidence.section_id:
            section = document_index.get_section(evidence.section_id)
            if section is not None:
                section_conditions = _container_condition_text(section)
                if section_conditions:
                    section_source = f"section:{evidence.section_id}"

    base = row_conditions or table_conditions or section_conditions
    sources: list[str] = []
    if row_conditions:
        sources.append("row")
    elif table_conditions:
        sources.append(table_source or "table")
    elif section_conditions:
        sources.append(section_source or "section")

    footnote_atoms: list[str] = []
    footnote_sources: list[str] = []
    seen_atoms: set[str] = set()
    for ref in cited_refs or ():
        if getattr(ref, "kind", None) != "footnote":
            continue
        if not footnote_applies(ref, evidence):
            continue
        atoms = _condition_atoms(
            getattr(ref, "text", "") or "",
            variables=FOOTNOTE_CONDITION_VARS,
        )
        for atom in atoms:
            key = normalize_comparison(atom)
            if key in seen_atoms:
                continue
            seen_atoms.add(key)
            footnote_atoms.append(atom)
            footnote_sources.append(
                f"footnote:{getattr(ref, 'evidence_id', '')}"
            )

    base_by_var: dict[str, set[str]] = defaultdict(set)
    for atom in _condition_atoms(base or ""):
        variable = _atom_variable(atom)
        if variable:
            base_by_var[variable].add(normalize_comparison(atom))
    footnote_by_var: dict[str, set[str]] = defaultdict(set)
    for atom in footnote_atoms:
        variable = _atom_variable(atom)
        if variable:
            footnote_by_var[variable].add(normalize_comparison(atom))

    conflicts: list[str] = []
    for variable, values in footnote_by_var.items():
        if len(values) > 1:
            conflicts.append(f"CONDITION_CONFLICT:{variable}")
        if (
            variable in base_by_var
            and values != base_by_var[variable]
        ):
            conflicts.append(f"CONDITION_CONFLICT:{variable}")
    conflict_vars = {
        item.split(":", 1)[1]
        for item in conflicts
    }
    effective = base
    appended_footnote = False
    for atom in footnote_atoms:
        variable = _atom_variable(atom)
        if variable in conflict_vars:
            continue
        if effective and normalize_comparison(atom) in (
            normalize_comparison(effective)
        ):
            continue
        effective = (
            f"{effective} | {atom}"
            if effective
            else atom
        )
        appended_footnote = True
    if appended_footnote:
        for source in footnote_sources:
            if source not in sources:
                sources.append(source)

    return ConditionContext(
        row_conditions=row_conditions,
        table_conditions=table_conditions,
        section_conditions=section_conditions,
        footnote_atoms=footnote_atoms,
        effective_conditions=effective,
        sources=sources,
        conflicts=list(dict.fromkeys(conflicts)),
    )


def _source_text(evidence: EvidenceRef) -> str:
    return " ".join(
        value
        for value in evidence.raw_fields.values()
        if str(value or "").strip()
    )


def _condition_number(value: str, unit: str | None) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if str(unit or "").strip().casefold() == "mv":
        number /= 1000.0
    return number


def _document_condition_state(
    document_index,
    evidence: EvidenceRef,
) -> str | None:
    """Resolve enabled/disabled only from explicit document evidence."""

    if document_index is None:
        return None
    table = (
        document_index.get_table(evidence.table_id)
        if evidence.table_id is not None
        else None
    )
    section = (
        document_index.get_section(table.section_id)
        if table is not None and table.section_id
        else None
    )
    row_text = str(evidence.test_conditions or "")
    has_local_state = bool(re.search(r"\b(?:VEN|ENABLE|EN|VENABLE)\b", row_text, re.I))
    preamble = _container_condition_text(section) if section is not None else None
    condition_text = (
        row_text
        if has_local_state
        else f"{row_text} {preamble or ''}".strip()
    )
    atoms = [
        atom
        for part in re.split(
            r"\s+(?=(?:At|For)\s+)",
            condition_text,
        )
        for atom in _condition_atoms(part)
    ]
    state_atoms = [
        atom for atom in atoms
        if _atom_variable(atom) in {"VEN", "ENABLE", "EN", "VENABLE"}
    ]
    if not state_atoms:
        return None

    enabled_values: set[float] = set()
    disabled_values: set[float] = set()
    for candidate_table in document_index.tables:
        for row in candidate_table.rows:
            text = " ".join(cell for cell in row if cell)
            if not re.search(r"\benable", text, re.I):
                continue
            numbers = {
                number
                for token in re.findall(r"\d+(?:\.\d+)?", text)
                if (number := _condition_number(token, None)) is not None
            }
            if re.search(r"\b(?:enabled|high)\b", text, re.I):
                enabled_values.update(numbers)
            if re.search(r"\b(?:disabled|shutdown|low)\b", text, re.I):
                disabled_values.update(numbers)

    all_text = " ".join(
        f"{item.title} {item.text}"
        for item in document_index.sections
    )
    logic_high_enable = bool(re.search(
        r"logic\s+high[^.]*enable|enable[^.]*logic\s+high",
        all_text,
        re.I,
    ))
    logic_low_shutdown = bool(re.search(
        r"logic\s+low[^.]*(?:shutdown|disable)|"
        r"(?:shutdown|disable)[^.]*logic\s+low",
        all_text,
        re.I,
    ))

    for atom in state_atoms:
        match = CONDITION_ATOM_RE.match(atom)
        if match is None:
            continue
        operator = {
            "≤": "<=", "≥": ">=", "–": "-", "−": "-",
        }.get(match.group(2), match.group(2))
        symbolic = match.group(3).strip().casefold()
        if "vin" in symbolic or symbolic in {
            "1", "high", "on", "enabled",
        }:
            return "enabled"
        if symbolic in {"0", "low", "off", "disabled"} or re.match(
            r"^0(?:\.0+)?\s*(?:v|mv)?$",
            symbolic,
        ):
            return "disabled"
        value = _condition_number(match.group(3), None)
        if value is None:
            numbers = re.findall(r"[+-]?\d+(?:\.\d+)?", match.group(3))
            value = _condition_number(numbers[0], None) if numbers else None
        if value is None:
            continue
        if operator in {"=", ">=", ">"}:
            if (
                value in enabled_values
                or (logic_high_enable and operator in {">=", ">"})
                or (
                    operator == "="
                    and enabled_values
                    and value >= min(enabled_values)
                )
            ):
                return "enabled"
        if operator in {"=", "<=", "<"}:
            if (
                value in disabled_values
                or (logic_low_shutdown and operator in {"<=", "<"})
                or (
                    operator == "="
                    and disabled_values
                    and value <= max(disabled_values)
                )
            ):
                return "disabled"
    return None


def _document_has_enable_pin(document_index) -> bool:
    if document_index is None:
        return False
    for table in document_index.tables:
        for row in table.rows:
            text = " ".join(cell for cell in row if cell)
            if re.search(r"\b(?:ENABLE|VENABLE|VEN)\b", text, re.I):
                return True
            if re.search(r"(?<![A-Za-z])EN(?![A-Za-z])", text):
                return True
            if re.search(r"\bEnable\b", text, re.I):
                return True
    return False


def _is_measurement_definition(text: str) -> bool:
    lowered = str(text or "").casefold()
    return (
        ("95%" in lowered or "0.95" in lowered)
        and "vout" in lowered
    )


def _is_generic_scope_condition(text: str) -> bool:
    lowered = str(text or "").strip().casefold()
    return (
        lowered.startswith("over operating")
        and not re.search(r"[=<>≤≥]", lowered)
    )


def _footnote_condition_clause(text: str, marker: str | None) -> str | None:
    clean = re.sub(
        r"^\s*(?:Note\s*)?\(?\d+\)?\s*:?\s*",
        "",
        str(text or ""),
        flags=re.IGNORECASE,
    ).strip()
    if not clean:
        return None
    if _is_measurement_definition(clean):
        atoms = [
            atom
            for atom in _condition_atoms(clean)
            if not _is_measurement_definition(atom)
        ]
        return "; ".join(atoms) if atoms else None
    match = re.search(
        r"not applicable to output voltage\s*([0-9.]+)\s*V\s*or less",
        clean,
        flags=re.IGNORECASE,
    )
    if match:
        return f"VOUT > {match.group(1)} V (Note {marker})"
    atoms = _condition_atoms(clean)
    comparisons = re.findall(r"[≤≥=<>]", clean)
    if len(atoms) == 1 and len(comparisons) <= 1:
        if "measured" in clean.casefold():
            return clean.rstrip(".")
        return atoms[0]
    return f"Note {marker}" if marker else None


def _table_boldface_temperature_policy(section_text: str | None) -> bool:
    lowered = str(section_text or "").casefold()
    return (
        "boldface" in lowered
        and "junction temperature" in lowered
        and ("-40" in lowered or "–40" in lowered)
        and "125" in lowered
    )


def _document_temperature_range(document_index) -> str | None:
    if document_index is None:
        return None
    for table in document_index.tables:
        for row in table.rows:
            text = " ".join(cell for cell in row if cell)
            lowered = text.casefold()
            if (
                "junction temperature" in lowered
                and re.search(r"[-–]\s*40", text)
                and "125" in text
            ):
                return "TJ = -40°C to +125°C"
    return None


def footnote_markers_for_evidence(evidence: EvidenceRef) -> set[str]:
    """Return markers actually present on one row/fragment."""

    text = " ".join((
        evidence.text or "",
        evidence.parameter_name or "",
        evidence.test_conditions or "",
        _source_text(evidence),
    ))
    markers = set(re.findall(r"\((\d+)\)", text))
    markers |= {
        match.group(1)
        for match in re.finditer(
            r"\bNote\s*(\d+)\b",
            text,
            flags=re.IGNORECASE,
        )
    }
    parameter = str(evidence.parameter_name or "")
    match = re.search(r"\s+(\d{1,2})\s*$", parameter)
    if match:
        markers.add(match.group(1))
    match = re.match(r"\s*(\d{1,2})\s*:", str(evidence.text or ""))
    if match:
        markers.add(match.group(1))
    return markers


def footnote_applies(
    ref: EvidenceRef,
    evidence: EvidenceRef,
) -> bool:
    if ref.kind != "footnote":
        return False
    markers = footnote_markers_for_evidence(evidence)
    if not markers:
        return False
    ref_text = str(ref.text or "")
    ref_markers = set(re.findall(r"\((\d+)\)", ref_text))
    ref_markers |= {
        match.group(1)
        for match in re.finditer(
            r"\bNote\s*(\d+)\b",
            ref_text,
            flags=re.IGNORECASE,
        )
    }
    return bool(markers & ref_markers)


class V2Validator:
    """Validate Candidate identity, values, units, conditions and evidence."""

    def __init__(self, document_index, evidence_store, *, skill=None):
        self.document_index = document_index
        self.evidence_store = evidence_store
        self.skill = skill or get_ldo_skill()
        self.skill_id = self.skill.skill_id
        self.skill_version = self.skill.skill_version

    def _definition(
        self,
        candidate: ParameterCandidate,
    ) -> ParameterDefinition | None:
        return self.skill.get_supported_parameter(
            candidate.parameter_name
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def validate_candidates(
        self,
        candidates: list[ParameterCandidate],
        *,
        expected_parameter_name: str | None = None,
    ) -> ValidationReport:
        results = [
            self.validate_candidate(
                candidate,
                candidate_index=index,
                expected_parameter_name=expected_parameter_name,
            )
            for index, candidate in enumerate(candidates, start=1)
        ]

        summary = ValidationSummary(
            total=len(results),
            validated=sum(
                result.status == "validated" for result in results
            ),
            correctable=sum(
                result.status == "correctable" for result in results
            ),
            pending_review=sum(
                result.status == "pending_review" for result in results
            ),
            invalid=sum(
                result.status == "invalid" for result in results
            ),
            not_found=sum(
                result.status == "not_found" for result in results
            ),
            not_disclosed=sum(
                result.status == "not_disclosed" for result in results
            ),
            out_of_scope=sum(
                result.status == "out_of_scope" for result in results
            ),
        )

        parameter_name = (
            expected_parameter_name
            or (results[0].parameter_name if results else "")
        )
        return ValidationReport(
            parameter_name=parameter_name,
            results=results,
            summary=summary,
        )

    def validate_candidate(
        self,
        candidate: ParameterCandidate,
        *,
        candidate_index: int = 1,
        expected_parameter_name: str | None = None,
    ) -> ValidationResult:
        issues: list[ValidationIssue] = []
        effective_value_type: str | None = None
        definition = self._definition(candidate)
        self._check_evidence_kinds(candidate, definition, issues)
        evidence = self._select_row(candidate, issues, definition)

        if evidence is not None:
            self._check_source(candidate, evidence, issues, definition)
            self._check_auxiliary_evidence(
                candidate,
                evidence,
                issues,
                definition,
            )
            self._check_identity(
                candidate,
                evidence,
                issues,
                expected_parameter_name,
                definition,
            )
            effective_value_type = self._check_value(
                candidate,
                evidence,
                issues,
            )
            self._check_unit(candidate, evidence, issues, definition)
            self._check_conditions(
                candidate,
                evidence,
                issues,
                definition,
            )
            self._check_order(evidence, issues)
            self._check_footnotes(candidate, evidence, issues, definition)
            self._check_variants(candidate, evidence, issues)

        error_codes = list(dict.fromkeys(
            issue.code for issue in issues
        ))
        return ValidationResult(
            candidate_index=candidate_index,
            candidate_id=candidate.candidate_id,
            candidate_version=candidate.candidate_version,
            source_document_id=self.document_index.document_id,
            parameter_name=candidate.parameter_name,
            value_type=effective_value_type,
            variant=candidate.variant,
            status=_status(issues),
            raw_value=candidate.raw_value,
            unit=candidate.unit,
            test_conditions=candidate.test_conditions,
            evidence_ids=[
                ref.evidence_id for ref in candidate.evidence_refs
            ],
            issues=issues,
            error_codes=error_codes,
        )

    # ------------------------------------------------------------------
    # Evidence source
    # ------------------------------------------------------------------

    def _check_evidence_kinds(
        self,
        candidate: ParameterCandidate,
        definition: ParameterDefinition | None,
        issues: list[ValidationIssue],
    ) -> None:
        if (
            definition is None
            or definition.enforcement.evidence != "hard"
        ):
            return
        allowed = set(definition.evidence.allowed_kinds)
        auxiliary = set(
            definition.evidence.allowed_auxiliary_kinds
        )
        for ref in candidate.evidence_refs:
            # A table container is not a value citation; require_table_row
            # already rejects candidates that only point at a whole table.
            if ref.kind == "table":
                continue
            if ref.kind in allowed or ref.kind in auxiliary:
                continue
            _append_issue(
                issues,
                "EVIDENCE_KIND_NOT_ALLOWED",
                f"Evidence kind is not allowed: {ref.kind}",
                "error",
            )

    def _check_auxiliary_evidence(
        self,
        candidate: ParameterCandidate,
        primary: EvidenceRef,
        issues: list[ValidationIssue],
        definition: ParameterDefinition | None,
    ) -> None:
        if (
            definition is None
            or definition.enforcement.evidence != "hard"
        ):
            return
        auxiliary = set(
            definition.evidence.allowed_auxiliary_kinds
        )
        for ref in candidate.evidence_refs:
            if ref.kind not in auxiliary:
                continue
            try:
                expected = self.evidence_store.get(ref.evidence_id)
            except EvidenceStoreError:
                _append_issue(
                    issues,
                    "AUXILIARY_EVIDENCE_INVALID",
                    "Auxiliary evidence cannot be resolved",
                    "error",
                )
                continue
            if expected.kind != ref.kind:
                _append_issue(
                    issues,
                    "AUXILIARY_EVIDENCE_INVALID",
                    "Auxiliary evidence kind does not match the store",
                    "error",
                )
            if expected.document_id != self.document_index.document_id:
                _append_issue(
                    issues,
                    "AUXILIARY_EVIDENCE_DOCUMENT_MISMATCH",
                    "Auxiliary evidence belongs to another document",
                    "error",
                )
            if expected.source_hash != ref.source_hash:
                _append_issue(
                    issues,
                    "AUXILIARY_EVIDENCE_HASH_MISMATCH",
                    "Auxiliary evidence source_hash does not match",
                    "error",
                )
            if primary.section_id:
                if ref.section_id != primary.section_id:
                    _append_issue(
                        issues,
                        "AUXILIARY_EVIDENCE_SECTION_MISMATCH",
                        "Auxiliary evidence is from another section",
                        "error",
                    )
            elif ref.page not in primary.page_numbers:
                _append_issue(
                    issues,
                    "AUXILIARY_EVIDENCE_PAGE_MISMATCH",
                    "Auxiliary evidence is from another page",
                    "error",
                )

    def _select_row(
        self,
        candidate: ParameterCandidate,
        issues: list[ValidationIssue],
        definition: ParameterDefinition | None,
    ) -> EvidenceRef | None:
        rows = [
            ref
            for ref in candidate.evidence_refs
            if ref.kind == "table_row"
        ]
        require_table_row = (
            definition is None
            or definition.enforcement.evidence != "hard"
            or definition.evidence.require_table_row
        )
        if not rows:
            if require_table_row:
                _append_issue(
                    issues,
                    "NO_TABLE_ROW_EVIDENCE",
                    "Candidate has no table_row EvidenceRef",
                )
            return None
        if len(rows) > 1:
            _append_issue(
                issues,
                "MULTIPLE_ROW_EVIDENCE",
                "Candidate cites more than one table_row EvidenceRef",
            )
        return rows[0]

    def _check_source(
        self,
        candidate: ParameterCandidate,
        evidence: EvidenceRef,
        issues: list[ValidationIssue],
        definition: ParameterDefinition | None,
    ) -> None:
        if evidence.document_id != self.document_index.document_id:
            _append_issue(
                issues,
                "EVIDENCE_DOCUMENT_MISMATCH",
                "EvidenceRef belongs to a different document",
                "error",
            )

        if evidence.table_id is None or evidence.row_index is None:
            _append_issue(
                issues,
                "SOURCE_LOCATION_MISSING",
                "EvidenceRef has no table_id/row_index",
                "error",
            )
            return

        table = self.document_index.get_table(evidence.table_id)
        if table is None:
            _append_issue(
                issues,
                "SOURCE_TABLE_NOT_FOUND",
                f"Source table not found: {evidence.table_id}",
                "error",
            )
            return

        if (
            evidence.section_id
            and table.section_id
            and evidence.section_id != table.section_id
        ):
            _append_issue(
                issues,
                "SOURCE_SECTION_MISMATCH",
                "Evidence section does not match the source table section",
                "error",
            )

        section_text = ""
        if evidence.section_id:
            section = self.document_index.get_section(
                evidence.section_id
            )
            if section is not None:
                section_text = " ".join((
                    section.title,
                    section.text,
                ))
        excluded_by_skill = bool(
            section_text
            and self.skill.is_excluded_source(section_text)
        )
        excluded_by_parameter = bool(
            definition is not None
            and section_text
            and any(
                keyword.casefold() in section_text.casefold()
                for keyword in (
                    definition.sources.excluded_section_keywords
                )
            )
        )
        if excluded_by_skill or excluded_by_parameter:
            _append_issue(
                issues,
                "EXCLUDED_SOURCE_SECTION",
                "Source section is excluded for this parameter",
                "error",
            )

        if evidence.page not in table.page_numbers:
            _append_issue(
                issues,
                "SOURCE_PAGE_MISMATCH",
                "Evidence page is not a page of the source table",
                "error",
            )

        if evidence.fragment_index is not None:
            fragment = next(
                (
                    item
                    for item in table.fragments_for_row(
                        evidence.row_index
                    )
                    if item.fragment_index == evidence.fragment_index
                ),
                None,
            )
            if fragment is None:
                _append_issue(
                    issues,
                    "SOURCE_ROW_INVALID",
                    "Fragment does not exist for this table row",
                    "error",
                )
                return
            expected_id = (
                f"ev-t{evidence.table_id}-r{evidence.row_index}"
                f"-f{evidence.fragment_index}"
            )
        else:
            if not (0 <= evidence.row_index < len(table.rows)):
                _append_issue(
                    issues,
                    "SOURCE_ROW_INVALID",
                    "Evidence row_index is outside the source table",
                    "error",
                )
                return
            expected_id = (
                f"ev-t{evidence.table_id}-r{evidence.row_index}"
            )

        if evidence.evidence_id != expected_id:
            _append_issue(
                issues,
                "EVIDENCE_ID_MISMATCH",
                "EvidenceRef evidence_id does not match its source location",
                "error",
            )

        expected = self._expected_evidence(evidence)
        if expected is None:
            _append_issue(
                issues,
                "SOURCE_EVIDENCE_MISSING",
                "EvidenceRef cannot be resolved from the EvidenceStore",
                "error",
            )
            return

        require_source_hash = (
            definition is None
            or definition.enforcement.evidence != "hard"
            or definition.evidence.require_source_hash
        )
        if (
            require_source_hash
            and expected.source_hash != evidence.source_hash
        ):
            _append_issue(
                issues,
                "EVIDENCE_MISMATCH",
                "EvidenceRef source_hash does not match the store",
                "error",
            )
        if expected.raw_fields != evidence.raw_fields:
            _append_issue(
                issues,
                "EVIDENCE_MISMATCH",
                "EvidenceRef raw_fields do not match the store",
                "error",
            )
        if set(expected.cell_ids) != set(evidence.cell_ids):
            _append_issue(
                issues,
                "EVIDENCE_MISMATCH",
                "EvidenceRef cell_ids do not match the store",
                "error",
            )
        if expected.parameter_name != evidence.parameter_name:
            _append_issue(
                issues,
                "EVIDENCE_MISMATCH",
                "EvidenceRef parameter_name does not match the store",
                "error",
            )
        if expected.raw_unit != evidence.raw_unit:
            _append_issue(
                issues,
                "EVIDENCE_MISMATCH",
                "EvidenceRef raw_unit does not match the store",
                "error",
            )
        if expected.test_conditions != evidence.test_conditions:
            _append_issue(
                issues,
                "EVIDENCE_MISMATCH",
                "EvidenceRef test_conditions do not match the store",
                "error",
            )

    def _expected_evidence(
        self,
        evidence: EvidenceRef,
    ) -> EvidenceRef | None:
        if evidence.kind == "footnote":
            try:
                return self.evidence_store.get(evidence.evidence_id)
            except EvidenceStoreError:
                return None

        if evidence.table_id is None or evidence.row_index is None:
            return None

        if evidence.fragment_index is not None:
            evidence_id = (
                f"ev-t{evidence.table_id}-r{evidence.row_index}"
                f"-f{evidence.fragment_index}"
            )
        else:
            evidence_id = evidence.evidence_id

        try:
            return self.evidence_store.get(evidence_id)
        except EvidenceStoreError:
            return self.evidence_store.physical_row_evidence(
                evidence.table_id,
                evidence.row_index,
            )

    # ------------------------------------------------------------------
    # Identity
    # ------------------------------------------------------------------

    def _check_identity(
        self,
        candidate: ParameterCandidate,
        evidence: EvidenceRef,
        issues: list[ValidationIssue],
        expected_parameter_name: str | None,
        definition: ParameterDefinition | None,
    ) -> None:
        if not str(candidate.parameter_name or "").strip():
            _append_issue(
                issues,
                "PARAMETER_NAME_MISSING",
                "Candidate parameter_name is empty",
                "error",
            )
            return

        if (
            expected_parameter_name
            and candidate.parameter_name != expected_parameter_name
        ):
            _append_issue(
                issues,
                "PARAMETER_NAME_MISMATCH",
                "Candidate parameter_name differs from the requested parameter",
                "error",
            )

        if definition is None:
            resolution = self.skill.resolve_identity(
                candidate.parameter_name
            )
            if resolution.status == "ambiguous":
                _append_issue(
                    issues,
                    "PARAMETER_IDENTITY_AMBIGUOUS",
                    "Ambiguous parameter identity is not mapped",
                    "error",
                )
            else:
                _append_issue(
                    issues,
                    "PARAMETER_IDENTITY_NOT_SUPPORTED",
                    "Parameter identity is not supported by the Skill",
                    "error",
                )

        state_text = _document_condition_state(
            self.document_index,
            evidence,
        )
        has_enable_pin = _document_has_enable_pin(
            self.document_index
        )
        if (
            candidate.parameter_name == "quiescent_current"
            and has_enable_pin
            and state_text != "enabled"
        ):
            _append_issue(
                issues,
                "PARAMETER_ROW_STATE_MISMATCH",
                "Quiescent current requires explicit enabled-state "
                "evidence; the source row is disabled or state is unclear",
                "error" if state_text == "disabled" else "pending",
            )
        if (
            candidate.parameter_name == "shutdown_current"
            and has_enable_pin
            and state_text != "disabled"
        ):
            _append_issue(
                issues,
                "PARAMETER_ROW_STATE_MISMATCH",
                "Shutdown current requires explicit disabled-state "
                "evidence",
                "error" if state_text == "enabled" else "pending",
            )

        requested = _tokens(candidate.parameter_name)
        row_parameter = _tokens(
            re.sub(r"\(\d+\)", " ", evidence.parameter_name or "")
        )
        if requested and not requested.issubset(row_parameter):
            section_text = ""
            if evidence.section_id:
                section = self.document_index.get_section(
                    evidence.section_id
                )
                if section is not None:
                    section_text = _section_header_text(section.text)
            row_identity = self.skill.resolve_row_identity(
                evidence.parameter_name or "",
                evidence.test_conditions,
                context=(
                    f"{section_text} {state_text or ''}".strip()
                ),
            )
            accepted = (
                row_identity.status in {"canonical", "alias"}
                and row_identity.canonical_name
                == candidate.parameter_name
            )
            if not accepted:
                _append_issue(
                    issues,
                    "PARAMETER_ROW_MISMATCH",
                    "Candidate parameter is not the parameter in the "
                    "source row",
                    "error",
                )
                if (
                    row_identity.canonical_name
                    == candidate.parameter_name
                    and row_identity.status == "ambiguous"
                ):
                    reasons = ", ".join(
                        row_identity.reason_codes
                    ) or "ROW_IDENTITY_CONDITION_NOT_MET"
                    _append_issue(
                        issues,
                        "ROW_IDENTITY_CONDITION_MISMATCH",
                        "Conditional row alias rejected: "
                        f"{reasons}",
                        "error",
                    )

    # ------------------------------------------------------------------
    # Value and value_type
    # ------------------------------------------------------------------

    def _available_value_types(
        self,
        evidence: EvidenceRef,
    ) -> tuple[dict[str, str], set[str]]:
        return available_value_fields(evidence)

    def _paired_source_condition(
        self,
        candidate: ParameterCandidate,
        evidence: EvidenceRef,
        source_text: str | None = None,
        value=None,
    ) -> str | None:
        text = source_text
        if text is None:
            available, _ = self._available_value_types(evidence)
            text = available.get(candidate.value_type or "")
        if text is None:
            return None
        numbers = [
            number
            for token in NUMERIC_TOKEN_RE.findall(str(text))
            if (number := parse_number(token)) is not None
        ]
        if len(numbers) < 2:
            return None
        binding_parts: list[str] = []
        for part in re.split(r"[;,]", str(evidence.test_conditions or "")):
            binding_parts.extend(
                item.strip()
                for item in re.split(r"\s+(?=For\s+)", part)
                if item.strip()
            )
        atoms = [
            atom
            for part in binding_parts
            for atom in _condition_atoms(part)
        ]
        if len(atoms) != len(numbers):
            return None
        if value is None:
            value = parse_number(
                str(candidate.raw_value or "").strip()
            )
        if value is None:
            return None
        for index, number in enumerate(numbers):
            if number == value:
                return atoms[index]
        return None

    def _check_multi_value_binding(
        self,
        candidate: ParameterCandidate,
        evidence: EvidenceRef,
        source_text: str,
        value,
        issues: list[ValidationIssue],
    ) -> None:
        numbers = [
            number
            for token in NUMERIC_TOKEN_RE.findall(source_text)
            if (number := parse_number(token)) is not None
        ]
        if len(numbers) < 2:
            return
        binding_parts: list[str] = []
        for part in re.split(r"[;,]", str(evidence.test_conditions or "")):
            binding_parts.extend(
                item.strip()
                for item in re.split(r"\s+(?=For\s+)", part)
                if item.strip()
            )
        atoms = [
            atom
            for part in binding_parts
            for atom in _condition_atoms(part)
        ]
        if len(atoms) != len(numbers):
            _append_issue(
                issues,
                "MULTI_VALUE_BINDING_AMBIGUOUS",
                "Multi-value source cell cannot be paired one-to-one with "
                "row conditions",
            )
            return
        value_index = None
        for index, number in enumerate(numbers):
            if number == value:
                value_index = index
                break
        if value_index is None:
            _append_issue(
                issues,
                "MULTI_VALUE_BINDING_AMBIGUOUS",
                "Candidate value is not uniquely positioned in the source "
                "multi-value cell",
            )
            return
        candidate_conditions = canonical_condition_text(
            candidate.test_conditions or ""
        )
        matching = [
            index
            for index, atom in enumerate(atoms)
            if canonical_condition_text(atom) in candidate_conditions
        ]
        if len(matching) != 1:
            _append_issue(
                issues,
                "MULTI_VALUE_BINDING_AMBIGUOUS",
                "Candidate conditions do not uniquely select one paired "
                "source condition",
            )
            return
        if matching[0] != value_index:
            _append_issue(
                issues,
                "VALUE_CONDITION_MISMATCH",
                "Multi-value source cell value does not match the paired "
                "condition at the same position",
                "error",
            )

    def _check_value(
        self,
        candidate: ParameterCandidate,
        evidence: EvidenceRef,
        issues: list[ValidationIssue],
    ) -> str | None:
        available, ambiguous = self._available_value_types(evidence)
        raw_text = str(candidate.raw_value or "").strip()
        prefix = VALUE_PREFIX_RE.match(raw_text)
        prefix_type = (
            normalize_value_type(prefix.group(1))
            if prefix
            else None
        )

        if candidate.value_type:
            value_type = normalize_value_type(candidate.value_type)
            if value_type is None:
                _append_issue(
                    issues,
                    "VALUE_TYPE_INVALID",
                    "value_type must be min, typ, max or nominal",
                    "error",
                )
                return None
        elif prefix_type is not None:
            # Legacy compatibility: an explicit MAX= prefix is a value field
            # marker, not a raw_name inference.
            value_type = prefix_type
        else:
            if len(available) == 1:
                value_type = next(iter(available))
            elif len(available) > 1 or ambiguous:
                _append_issue(
                    issues,
                    "VALUE_TYPE_AMBIGUOUS",
                    "Multiple MIN/TYP/MAX fields and no value_type",
                )
                return None
            else:
                _append_issue(
                    issues,
                    "VALUE_TYPE_MISSING",
                    "No MIN/TYP/MAX field and no value_type",
                )
                return None

        if value_type in ambiguous:
            _append_issue(
                issues,
                "VALUE_COLUMN_AMBIGUOUS",
                "More than one source column matches value_type",
            )
            return value_type

        if prefix:
            if prefix_type != value_type:
                _append_issue(
                    issues,
                    "VALUE_TYPE_MISMATCH",
                    "raw_value prefix does not match value_type",
                    "error",
                )
            raw_text = prefix.group(2).strip()

        if len(NUMERIC_TOKEN_RE.findall(raw_text)) > 1:
            _append_issue(
                issues,
                "VALUE_AMBIGUOUS",
                "raw_value contains more than one number",
            )
            return value_type

        value = parse_number(raw_text)
        if value is None:
            _append_issue(
                issues,
                "VALUE_NOT_NUMERIC",
                "raw_value is not a single number",
                "error",
            )
            return value_type

        source_text = available.get(value_type)
        if source_text is None:
            _append_issue(
                issues,
                "VALUE_FIELD_MISSING",
                "Source row has no usable value for value_type",
            )
            return value_type

        source_value = parse_number(source_text)
        if source_value is None:
            # Multi-value cells are common in merged datasheet rows, e.g.
            # "250 200" with one condition per value. Accept a candidate when
            # its value is one of the numbers in the cited field; conditions
            # still have to match the source row / footnote.
            source_values = {
                number
                for token in NUMERIC_TOKEN_RE.findall(source_text)
                if (number := parse_number(token)) is not None
            }
            if value not in source_values:
                _append_issue(
                    issues,
                    "VALUE_NOT_IN_EVIDENCE",
                    "raw_value does not match any number in the cited field",
                    "error",
                )
            else:
                self._check_multi_value_binding(
                    candidate,
                    evidence,
                    source_text,
                    value,
                    issues,
                )
            return value_type

        if value != source_value:
            other_match = any(
                other_type != value_type
                and parse_number(other_text) == value
                for other_type, other_text in available.items()
            )
            if other_match:
                _append_issue(
                    issues,
                    "VALUE_TYPE_MISMATCH",
                    "raw_value belongs to a different MIN/TYP/MAX field",
                    "error",
                )
            else:
                _append_issue(
                    issues,
                    "VALUE_NOT_IN_EVIDENCE",
                    "raw_value does not match the cited source field",
                    "error",
                )

        return value_type

    def _check_unit(
        self,
        candidate: ParameterCandidate,
        evidence: EvidenceRef,
        issues: list[ValidationIssue],
        definition: ParameterDefinition | None,
    ) -> None:
        candidate_unit = (
            normalize_unit(candidate.unit)
            if candidate.unit
            else ""
        )
        source_unit = (
            normalize_unit(evidence.raw_unit)
            if evidence.raw_unit
            else ""
        )

        if candidate_unit and not source_unit:
            _append_issue(
                issues,
                "UNIT_NOT_IN_EVIDENCE",
                "Candidate unit is not present in the source row",
            )
        elif candidate_unit and source_unit:
            if candidate_unit != source_unit:
                _append_issue(
                    issues,
                    "UNIT_MISMATCH",
                    "Candidate unit differs from the source unit",
                    "error",
                )
        elif not candidate_unit and source_unit:
            _append_issue(
                issues,
                "UNIT_MISSING",
                "Candidate unit is missing",
            )

        unit = candidate_unit or source_unit
        if unit:
            try:
                normalized = convert_to_base(1.0, unit)
            except ValueError:
                _append_issue(
                    issues,
                    "UNIT_UNSUPPORTED",
                    f"Unsupported unit: {unit}",
                )
                normalized = None

            if (
                normalized is not None
                and definition is not None
                and definition.enforcement.unit == "hard"
            ):
                allowed = {
                    normalize_unit(allowed_unit)
                    for allowed_unit in definition.unit.allowed_units
                }
                if unit not in allowed:
                    _append_issue(
                        issues,
                        "UNIT_NOT_ALLOWED",
                        f"Unit {unit} is not allowed for "
                        f"{definition.name}",
                        "error",
                    )
                if normalized.dimension != definition.unit.dimension:
                    _append_issue(
                        issues,
                        "UNIT_DIMENSION_MISMATCH",
                        f"Unit {unit} has dimension "
                        f"{normalized.dimension}, expected "
                        f"{definition.unit.dimension}",
                        "error",
                    )

    # ------------------------------------------------------------------
    # Conditions
    # ------------------------------------------------------------------

    def assemble_conditions(
        self,
        evidence_refs: list[EvidenceRef],
        value_type: str | None,
        raw_value: str | None = None,
    ) -> str | None:
        """Assemble source-backed test conditions without LLM free-form text."""

        primary = next(
            (
                ref for ref in evidence_refs
                if getattr(ref, "kind", None) == "table_row"
            ),
            None,
        )
        if primary is None:
            return None
        table = (
            self.document_index.get_table(primary.table_id)
            if primary.table_id is not None
            else None
        )
        section = (
            self.document_index.get_section(table.section_id)
            if table is not None and table.section_id
            else None
        )
        defaults = (
            parse_table_defaults(section.text.splitlines()).get(
                "conditions", []
            )
            if section is not None
            else []
        )
        row_text = primary.test_conditions or ""
        if raw_value and value_type:
            available, _ = available_value_fields(primary)
            source_text = available.get(
                normalize_value_type(value_type) or value_type,
                "",
            )
            numbers = [
                number
                for token in NUMERIC_TOKEN_RE.findall(source_text)
                if (number := parse_number(token)) is not None
            ]
            target = parse_number(str(raw_value))
            if len(numbers) > 1 and target is not None and target in numbers:
                parts = [
                    part.strip()
                    for part in re.split(r"\s+(?=For\s+)", row_text)
                    if part.strip()
                ]
                if len(parts) == len(numbers):
                    row_text = parts[numbers.index(target)]
        row_clauses: list[str] = []
        for clause in split_condition_text(row_text):
            clause = clause.strip(" .")
            if not clause:
                continue
            if _is_measurement_definition(clause):
                row_clauses.extend(
                    atom
                    for atom in _condition_atoms(clause)
                    if not _is_measurement_definition(atom)
                )
                continue
            match = re.match(
                r"^(.*?),\s*\((Note\s*\d+(?:\s*,\s*Note\s*\d+)*)\)$",
                clause,
                flags=re.IGNORECASE,
            )
            if match:
                row_clauses.append(match.group(1).strip())
                row_clauses.extend(
                    note.strip()
                    for note in match.group(2).split(",")
                    if note.strip()
                )
            else:
                row_clauses.append(clause)
        row_clauses.extend(_condition_atoms(primary.parameter_name or ""))
        if row_clauses:
            defaults = [
                default
                for default in defaults
                if not _is_generic_scope_condition(default)
            ]
        footnote_clauses: list[str] = []
        notes = list(
            self.evidence_store.footnotes_for_evidence(primary)
        )
        notes.extend(
            ref for ref in evidence_refs
            if getattr(ref, "kind", None) == "footnote"
        )
        seen_notes: set[str] = set()
        for note in notes:
            if note.evidence_id in seen_notes:
                continue
            seen_notes.add(note.evidence_id)
            marker_match = re.search(r"(\d+)", note.text or "")
            marker = marker_match.group(1) if marker_match else None
            clause = _footnote_condition_clause(
                note.text or "",
                marker,
            )
            if clause:
                footnote_clauses.append(clause)
        resolved = resolve_conditions(
            list(defaults),
            row_clauses,
            footnote_clauses,
        )
        conditions = [
            item for item in resolved.get("effective_conditions", [])
            if item and not _is_measurement_definition(item)
        ]
        if (
            table is not None
            and primary.row_index is not None
            and value_type in {"min", "max"}
        ):
            row = (
                table.rows[primary.row_index]
                if 0 <= primary.row_index < len(table.rows)
                else []
            )
            section_text = (
                section.text if section is not None else None
            )
            if (
                any(
                    str(cell).strip() in {"·", "•", "●"}
                    for cell in row
                )
                or (
                    value_type in {"min", "max"}
                    and _table_boldface_temperature_policy(section_text)
                )
            ):
                full_range = _document_temperature_range(
                    self.document_index
                )
                if full_range:
                    conditions = [
                        item for item in conditions
                        if not item.casefold().startswith("ta")
                    ]
                    conditions.append(full_range)
        deduped: list[str] = []
        seen: set[str] = set()
        for item in conditions:
            clean = re.sub(
                r"^(?:For|At)\s+",
                "",
                _clean_atom(item),
                flags=re.IGNORECASE,
            )
            key = clean.casefold()
            if key and key not in seen:
                seen.add(key)
                deduped.append(clean)
        return "; ".join(deduped) or None

    def footnote_refs_for_conditions(
        self,
        evidence_refs: list[EvidenceRef],
        conditions: str | None,
    ) -> list[EvidenceRef]:
        """Return bound footnotes cited by assembled ``Note N`` clauses."""

        markers = set(
            re.findall(r"\bNote\s*(\d+)\b", str(conditions or ""),
                       flags=re.IGNORECASE)
        )
        if not markers:
            return []
        existing = {ref.evidence_id for ref in evidence_refs}
        refs: list[EvidenceRef] = []
        for ref in evidence_refs:
            if getattr(ref, "kind", None) != "table_row":
                continue
            for footnote in self.evidence_store.footnotes_for_evidence(
                ref
            ):
                marker = re.search(r"(\d+)", footnote.text or "")
                if (
                    marker
                    and marker.group(1) in markers
                    and footnote.evidence_id not in existing
                ):
                    existing.add(footnote.evidence_id)
                    refs.append(footnote)
        return refs

    def _check_conditions(
        self,
        candidate: ParameterCandidate,
        evidence: EvidenceRef,
        issues: list[ValidationIssue],
        definition: ParameterDefinition | None,
    ) -> None:
        context = resolve_condition_context(
            self.document_index,
            evidence,
            candidate.evidence_refs,
        )
        if context.conflicts:
            _append_issue(
                issues,
                "CONDITION_CONFLICT",
                "; ".join(context.conflicts),
            )

        candidate_clauses = set(
            condition_clauses(candidate.test_conditions)
        )
        paired_source = self._paired_source_condition(
            candidate,
            evidence,
        )
        required_text = (
            paired_source
            or context.row_conditions
            or context.table_conditions
            or context.section_conditions
        )
        required_clauses = set(condition_clauses(required_text))

        allowed_parts = [
            evidence.parameter_name,
            context.row_conditions,
            context.table_conditions,
            context.section_conditions,
            _document_temperature_range(self.document_index),
        ]
        for ref in candidate.evidence_refs:
            if ref.kind == "text":
                allowed_parts.append(ref.text)
            elif ref.kind == "footnote" and footnote_applies(
                ref, evidence
            ):
                allowed_parts.append(ref.text)
                marker = re.search(r"(\d+)", ref.text or "")
                derived = _footnote_condition_clause(
                    ref.text or "",
                    marker.group(1) if marker else None,
                )
                if derived:
                    allowed_parts.append(derived)
        allowed_text = canonical_condition_text(
            " ".join(value for value in allowed_parts if value)
        )

        if not candidate_clauses:
            if required_clauses or (
                definition is not None
                and definition.conditions.required
            ):
                _append_issue(
                    issues,
                    "CONDITION_MISSING",
                    "Candidate test_conditions is missing",
                )
            return

        if not required_clauses:
            unsupported = [
                clause
                for clause in candidate_clauses
                if not _clause_in_text(clause, allowed_text)
            ]
            if unsupported:
                _append_issue(
                    issues,
                    "CONDITION_NOT_IN_EVIDENCE",
                    "Candidate conditions are not present in the cited "
                    "row, table, section or footnote evidence",
                )
            return

        if not required_clauses.issubset(candidate_clauses):
            if candidate_clauses.issubset(required_clauses):
                _append_issue(
                    issues,
                    "CONDITION_PARTIAL",
                    "Candidate conditions are only a partial source "
                    "condition",
                )
            else:
                _append_issue(
                    issues,
                    "CONDITION_NOT_IN_EVIDENCE",
                    "Candidate conditions do not cover the source row",
                )
            return

        unsupported = [
            clause
            for clause in candidate_clauses - required_clauses
            if not _clause_in_text(clause, allowed_text)
        ]
        if unsupported:
            _append_issue(
                issues,
                "CONDITION_NOT_IN_EVIDENCE",
                "Candidate adds a condition not supported by the cited "
                "row, table, section or footnote evidence",
            )

    # ------------------------------------------------------------------
    # MIN/TYP/MAX relation
    # ------------------------------------------------------------------

    def _check_order(
        self,
        evidence: EvidenceRef,
        issues: list[ValidationIssue],
    ) -> None:
        available, _ = self._available_value_types(evidence)
        params = []
        for value_type in ("min", "typ", "max"):
            source_text = available.get(value_type)
            if not source_text:
                continue
            value = parse_number(source_text)
            if value is None:
                continue
            params.append({
                "name": evidence.parameter_name or "",
                "test_conditions": evidence.test_conditions or "",
                "value_type": value_type,
                "value": float(value),
                "unit": evidence.raw_unit or "",
                "evidence": {
                    "table_id": evidence.table_id,
                    "row_index": evidence.row_index,
                    "source_text": evidence.text,
                },
            })

        if len(params) < 2:
            return

        relation_errors = check_min_typ_max(params)
        if not relation_errors:
            return

        messages = sorted({
            message
            for group in relation_errors.values()
            for message in group
        })
        _append_issue(
            issues,
            "MIN_TYP_MAX_ORDER",
            "; ".join(messages) or "MIN/TYP/MAX order is invalid",
            "error",
        )

    # ------------------------------------------------------------------
    # Footnotes
    # ------------------------------------------------------------------

    def _check_footnotes(
        self,
        candidate: ParameterCandidate,
        evidence: EvidenceRef,
        issues: list[ValidationIssue],
        definition: ParameterDefinition | None,
    ) -> None:
        if (
            definition is not None
            and definition.enforcement.evidence == "hard"
            and not definition.evidence.require_footnote_when_marker
        ):
            return
        markers = sorted(
            footnote_markers_for_evidence(evidence)
        )
        if not markers:
            return

        footnotes = [
            ref
            for ref in candidate.evidence_refs
            if ref.kind == "footnote"
        ]
        for marker in sorted({f"({number})" for number in markers}):
            marker_number = marker.strip("()")
            matching = [
                ref
                for ref in footnotes
                if marker_number in footnote_markers_for_evidence(ref)
            ]
            if not matching:
                _append_issue(
                    issues,
                    f"FOOTNOTE_MISSING:{marker}",
                    f"Footnote {marker} is not cited",
                )
                continue

            for ref in matching:
                if (
                    evidence.table_id is not None
                    and evidence.table_id not in ref.table_ids
                ):
                    _append_issue(
                        issues,
                        f"FOOTNOTE_TABLE_MISMATCH:{marker}",
                        f"Footnote {marker} is not bound to the source table",
                    )
                expected = self._expected_evidence(ref)
                if expected is None:
                    _append_issue(
                        issues,
                        f"FOOTNOTE_SOURCE_INVALID:{marker}",
                        f"Footnote {marker} cannot be resolved",
                    )
                elif expected.source_hash != ref.source_hash:
                    _append_issue(
                        issues,
                        f"FOOTNOTE_SOURCE_INVALID:{marker}",
                        f"Footnote {marker} source_hash does not match the store",
                        "error",
                    )

    # ------------------------------------------------------------------
    # Variants
    # ------------------------------------------------------------------

    def _check_variants(
        self,
        candidate: ParameterCandidate,
        evidence: EvidenceRef,
        issues: list[ValidationIssue],
    ) -> None:
        known = list(self.document_index.variants or [])
        if not known:
            return

        if candidate.variant:
            if not self._variant_is_known(candidate.variant, known):
                _append_issue(
                    issues,
                    "VARIANT_UNKNOWN",
                    "Candidate variant is not a document variant",
                    "error",
                )
                return

            if evidence.variant:
                if normalize_comparison(
                    candidate.variant
                ) != normalize_comparison(evidence.variant):
                    _append_issue(
                        issues,
                        "VARIANT_MISMATCH",
                        "Candidate variant differs from the evidence variant",
                        "error",
                    )
                return

            found = self._variant_codes_in_text(
                _source_text(evidence),
                known,
            )
            if len(found) == 1 and not self._variant_matches_code(
                candidate.variant,
                next(iter(found)),
            ):
                _append_issue(
                    issues,
                    "VARIANT_MISMATCH",
                    "Candidate variant differs from the source row variant",
                    "error",
                )
            return

        found = self._variant_codes_in_text(
            _source_text(evidence),
            known,
        )
        if len(found) > 1:
            _append_issue(
                issues,
                "VARIANT_AMBIGUOUS",
                "Source row mentions multiple variants but Candidate has none",
            )

    def _variant_codes(self, variants: list[str]) -> set[str]:
        codes = set()
        for variant in variants:
            match = VARIANT_CODE_RE.search(variant)
            if match:
                codes.add(match.group(1).lower())
        return codes

    def _variant_codes_in_text(
        self,
        text: str,
        variants: list[str],
    ) -> set[str]:
        lowered = str(text or "").lower()
        return {
            code
            for code in self._variant_codes(variants)
            if re.search(
                rf"(?<![a-z0-9]){re.escape(code)}(?![a-z0-9])",
                lowered,
            )
        }

    def _variant_is_known(
        self,
        candidate_variant: str,
        known: list[str],
    ) -> bool:
        candidate = normalize_comparison(candidate_variant)
        for variant in known:
            if candidate in normalize_comparison(variant):
                return True
            match = VARIANT_CODE_RE.search(variant)
            if (
                match
                and candidate == normalize_comparison(match.group(1))
            ):
                return True
        return False

    def _variant_matches_code(
        self,
        candidate_variant: str,
        code: str,
    ) -> bool:
        candidate = normalize_comparison(candidate_variant)
        return candidate == normalize_comparison(code) or (
            normalize_comparison(code) in candidate
        )


def available_value_fields(
    evidence: EvidenceRef,
) -> tuple[dict[str, str], set[str]]:
    """Return value_type -> source text and ambiguous value types.

    This is shared by V2Validator and the Repair Controller so both use the
    same field mapping without a second set of business rules.
    """

    grouped: dict[str, list[str]] = defaultdict(list)
    for key, value in evidence.raw_fields.items():
        text = str(value or "").strip()
        if not text:
            continue
        header = normalize_header(key)
        for value_type, aliases in VALUE_COLUMN_ALIASES.items():
            if header in aliases:
                grouped[value_type].append(text)

    available = {
        value_type: values[0]
        for value_type, values in grouped.items()
        if len(values) == 1
    }
    ambiguous = {
        value_type
        for value_type, values in grouped.items()
        if len(values) > 1
    }
    return available, ambiguous


def apply_validation_result(
    candidate: ParameterCandidate,
    result: ValidationResult,
) -> ParameterCandidate:
    """Keep Candidate compatibility while preserving the true validation state.

    - validated -> Candidate.status = candidate
    - pending_review/invalid -> Candidate.status = pending_review
    - ValidationResult.status is never overwritten
    - historical Candidate without value_type receives the inferred value_type
    """

    updates: dict[str, Any] = {
        "status": (
            "candidate"
            if result.status == "validated"
            else "pending_review"
        ),
        "notes": list(result.error_codes),
        "validation": result,
    }
    if (
        candidate.value_type is None
        and result.value_type is not None
    ):
        updates["value_type"] = result.value_type
    return candidate.model_copy(update=updates)


def fragment_matches_candidate(
    evidence: EvidenceRef,
    *,
    raw_value: str,
    unit: str | None,
    test_conditions: str | None,
) -> bool:
    """Match a merged-row citation to one confirmed fragment.

    This is intentionally the same value/unit/condition logic used by
    V2Validator. It does not validate source/footnote rules; those still run
    after the fragment is selected.
    """

    grouped: dict[str, list[str]] = defaultdict(list)
    for key, value in evidence.raw_fields.items():
        text = str(value or "").strip()
        if not text:
            continue
        header = normalize_header(key)
        for value_type, aliases in VALUE_COLUMN_ALIASES.items():
            if header in aliases:
                grouped[value_type].append(text)

    if any(len(values) != 1 for values in grouped.values()):
        return False

    value_fields = {
        value_type: values[0]
        for value_type, values in grouped.items()
    }

    raw_text = str(raw_value or "").strip()
    prefix = VALUE_PREFIX_RE.match(raw_text)
    if prefix:
        raw_text = prefix.group(2).strip()

    if len(NUMERIC_TOKEN_RE.findall(raw_text)) != 1:
        return False
    value = parse_number(raw_text)
    if value is None:
        return False

    matches = [
        value_type
        for value_type, source_text in value_fields.items()
        if parse_number(source_text) == value
    ]
    if len(matches) != 1:
        return False

    candidate_unit = normalize_unit(unit) if unit else ""
    source_unit = normalize_unit(evidence.raw_unit) if evidence.raw_unit else ""
    if candidate_unit != source_unit:
        return False

    if test_conditions:
        candidate_conditions = normalize_comparison(test_conditions)
        source_conditions = normalize_comparison(
            evidence.test_conditions or ""
        )
        if candidate_conditions not in source_conditions:
            return False

    return True
