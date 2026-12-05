"""Declarative Domain Skill contracts."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field


IdentityStatus = Literal[
    "canonical",
    "alias",
    "ambiguous",
    "excluded",
    "unsupported",
]

ConstraintMode = Literal["hard", "guidance"]


class EnforcementSpec(BaseModel):
    """Classify which Skill rules are executable hard constraints.

    Only ``hard`` rules are enforced by the runtime. ``guidance`` rules stay
    documentation / review hints, so unresolved domain semantics are not
    silently frozen into the validator.
    """

    identity: ConstraintMode = "hard"
    unit: ConstraintMode = "hard"
    evidence: ConstraintMode = "hard"
    source: ConstraintMode = "guidance"
    conditions: ConstraintMode = "guidance"


class UnitSpec(BaseModel):
    dimension: Literal["voltage", "current"]
    canonical_unit: str
    allowed_units: list[str]
    notes: str = ""


class ConditionSpec(BaseModel):
    required: bool = True
    require_temperature: bool = False
    require_load: bool = False
    require_no_load: bool = False
    require_enabled: bool = False
    require_disabled: bool = False
    max_clauses: int = 3
    ambiguous_connectors: list[str] = Field(
        default_factory=lambda: [" and ", " or "]
    )
    guidance: str = ""


class EvidenceSpec(BaseModel):
    allowed_kinds: list[str] = Field(
        default_factory=lambda: ["table_row", "footnote"]
    )
    # Auxiliary evidence may explain a row but can never replace a primary
    # table_row/footnote citation.
    allowed_auxiliary_kinds: list[str] = Field(
        default_factory=lambda: ["text"]
    )
    require_table_row: bool = True
    require_footnote_when_marker: bool = True
    require_source_section: bool = True
    require_source_hash: bool = True


class SourceSpec(BaseModel):
    preferred_sections: list[str] = Field(default_factory=list)
    excluded_section_keywords: list[str] = Field(default_factory=list)
    notes: str = ""


class ParameterBoundary(BaseModel):
    canonical_name: str
    excludes: list[str] = Field(default_factory=list)
    rules: list[str] = Field(default_factory=list)


class ParameterDefinition(BaseModel):
    name: str
    display_name: str
    family: str
    aliases: list[str] = Field(default_factory=list)
    symbols: list[str] = Field(default_factory=list)
    unit: UnitSpec
    value_types: list[str] = Field(
        default_factory=lambda: ["min", "typ", "max"]
    )
    conditions: ConditionSpec = Field(default_factory=ConditionSpec)
    evidence: EvidenceSpec = Field(default_factory=EvidenceSpec)
    sources: SourceSpec = Field(default_factory=SourceSpec)
    enforcement: EnforcementSpec = Field(default_factory=EnforcementSpec)
    boundary: ParameterBoundary
    provisional: bool = False
    prompt_hint: str = ""


class IdentityRule(BaseModel):
    names: list[str]
    canonical_name: str | None = None
    status: IdentityStatus = "alias"
    reason_codes: list[str] = Field(default_factory=list)
    provisional: bool = False
    note: str = ""
    # Conditional row-level aliases. These gates apply only when a source row
    # name matches this rule; they never make the user-facing name canonical.
    require_no_load: bool = False
    require_enabled: bool = False
    require_disabled: bool = False
    excluded_row_keywords: list[str] = Field(default_factory=list)
    excluded_condition_keywords: list[str] = Field(default_factory=list)


class IdentityResolution(BaseModel):
    raw_name: str
    normalized_name: str
    canonical_name: str | None = None
    status: IdentityStatus
    reason_codes: list[str] = Field(default_factory=list)
    provisional: bool = False
    boundary: str = ""


class SkillManifest(BaseModel):
    skill_id: str
    skill_version: str
    status: Literal["provisional", "approved"]
    parameter_schema_version: str
    identity_version: str
    unit_version: str
    condition_version: str
    prompt_version: str
    evaluator_version: str
    tool_policy_version: str
    parameters: dict[str, ParameterDefinition]
    identity_rules: list[IdentityRule] = Field(default_factory=list)
    domain_prompt: str
    tool_allowlist: list[str] = Field(default_factory=list)
    global_excluded_source_keywords: list[str] = Field(
        default_factory=list
    )
    value_type_aliases: dict[str, str] = Field(default_factory=dict)
    value_column_aliases: dict[str, list[str]] = Field(
        default_factory=dict
    )

    @property
    def parameter_names(self) -> tuple[str, ...]:
        return tuple(self.parameters.keys())

    def get_parameter(self, name: str) -> ParameterDefinition | None:
        if name in self.parameters:
            return self.parameters[name]
        resolved = self.resolve_identity(name)
        if resolved.canonical_name:
            return self.parameters.get(resolved.canonical_name)
        return None

    def get_supported_parameter(
        self,
        name: str,
    ) -> ParameterDefinition | None:
        """Return a definition only for canonical/alias identities.

        Ambiguous, excluded and unsupported names are deliberately not mapped
        here; callers must handle them conservatively instead of treating an
        ambiguous name as a canonical parameter.
        """

        resolved = self.resolve_identity(name)
        if resolved.status not in {"canonical", "alias"}:
            return None
        if not resolved.canonical_name:
            return None
        return self.parameters.get(resolved.canonical_name)

    def is_parameter(self, name: str) -> bool:
        return self.get_supported_parameter(name) is not None

    def resolve_identity(self, value: str) -> IdentityResolution:
        normalized = _normalize_identity(value)
        explicit = {}
        for rule in self.identity_rules:
            for name in rule.names:
                explicit[_normalize_identity(name)] = rule

        if normalized in explicit:
            rule = explicit[normalized]
            return IdentityResolution(
                raw_name=value,
                normalized_name=normalized,
                canonical_name=rule.canonical_name,
                status=rule.status,
                reason_codes=list(rule.reason_codes),
                provisional=rule.provisional,
                boundary=rule.note,
            )

        for name, definition in self.parameters.items():
            candidates = [
                name,
                definition.display_name,
                *definition.aliases,
                *definition.symbols,
            ]
            for candidate in candidates:
                if _normalize_identity(candidate) != normalized:
                    continue
                return IdentityResolution(
                    raw_name=value,
                    normalized_name=normalized,
                    canonical_name=name,
                    status=(
                        "canonical"
                        if _normalize_identity(candidate)
                        == _normalize_identity(name)
                        else "alias"
                    ),
                    provisional=definition.provisional,
                    boundary="; ".join(definition.boundary.rules),
                )

        return IdentityResolution(
            raw_name=value,
            normalized_name=normalized,
            status="unsupported",
            reason_codes=["UNSUPPORTED_PARAMETER"],
        )

    def resolve_row_identity(
        self,
        value: str,
        conditions: str | None = None,
        *,
        context: str | None = None,
    ) -> IdentityResolution:
        """Resolve a source row name using conditional Skill aliases.

        User-facing ``resolve_identity`` stays unchanged. This method is for
        source-row identity only and requires all declared condition gates to
        pass before an ambiguous row name can be treated as an alias.
        """

        normalized = _normalize_identity(value)
        condition_text = _normalize_condition_text(conditions)
        context_text = _normalize_condition_text(context)
        enabled_text = ";".join(
            value
            for value in (condition_text, context_text)
            if value
        )
        matches: list[tuple[int, IdentityRule]] = []
        for rule in self.identity_rules:
            for name in rule.names:
                name_normalized = _normalize_identity(name)
                if (
                    name_normalized
                    and name_normalized in normalized
                ):
                    matches.append((len(name_normalized), rule))
        matches.sort(key=lambda item: item[0], reverse=True)

        for _, rule in matches:
            if rule.canonical_name is None:
                return self.resolve_identity(value)

            row_excluded = any(
                _normalize_identity(keyword) in normalized
                for keyword in rule.excluded_row_keywords
            )
            condition_excluded = any(
                _normalize_condition_text(keyword) in condition_text
                for keyword in rule.excluded_condition_keywords
            )
            gates_failed = row_excluded or condition_excluded
            if (
                not gates_failed
                and rule.require_no_load
                and not _condition_has_no_load(condition_text)
            ):
                gates_failed = True
            if (
                not gates_failed
                and rule.require_disabled
                and not _condition_has_disabled(condition_text)
            ):
                gates_failed = True
            if (
                not gates_failed
                and rule.require_enabled
                and not _condition_has_enabled(enabled_text)
            ):
                gates_failed = True

            reasons = list(rule.reason_codes)
            if gates_failed:
                reasons.append("ROW_IDENTITY_CONDITION_NOT_MET")
                return IdentityResolution(
                    raw_name=value,
                    normalized_name=normalized,
                    canonical_name=rule.canonical_name,
                    status="ambiguous",
                    reason_codes=list(dict.fromkeys(reasons)),
                    provisional=rule.provisional,
                    boundary=rule.note,
                )

            reasons.append("CONDITIONAL_ROW_IDENTITY_ACCEPTED")
            return IdentityResolution(
                raw_name=value,
                normalized_name=normalized,
                canonical_name=rule.canonical_name,
                status="alias",
                reason_codes=list(dict.fromkeys(reasons)),
                provisional=rule.provisional,
                boundary=rule.note,
            )

        return self.resolve_identity(value)

    def is_excluded_source(self, text: str) -> bool:
        lowered = str(text or "").casefold()
        return any(
            keyword.casefold() in lowered
            for keyword in self.global_excluded_source_keywords
        )

    def render_prompt(self, parameter_name: str | None = None) -> str:
        prompt = self.domain_prompt
        if not parameter_name:
            return prompt

        resolution = self.resolve_identity(parameter_name)
        if resolution.status not in {"canonical", "alias"}:
            reasons = ", ".join(resolution.reason_codes) or "<none>"
            return (
                f"{prompt}\n\nLDO Skill {self.skill_id}@{self.skill_version}"
                f" (prompt {self.prompt_version})\n"
                f"Requested name: {parameter_name}\n"
                f"Identity status: {resolution.status}; reasons: {reasons}\n"
                "Do NOT map this name to a supported parameter. Report it as "
                "out of scope (or ask for clarification when ambiguous) and "
                "do not extract a candidate for it."
            )

        canonical = resolution.canonical_name or parameter_name
        definition = self.parameters.get(canonical)
        if definition is None:
            return prompt
        enforcement = definition.enforcement
        prompt += (
            f"\n\nLDO Skill {self.skill_id}@{self.skill_version}"
            f" (prompt {self.prompt_version})\n"
            f"Canonical parameter: {definition.name}\n"
            f"Aliases: {', '.join(definition.aliases) or '<none>'}\n"
            f"Unit dimension: {definition.unit.dimension}; "
            f"canonical unit: {definition.unit.canonical_unit}; "
            f"allowed: {', '.join(definition.unit.allowed_units)} "
            f"({enforcement.unit} constraint)\n"
            f"Condition policy ({enforcement.conditions}): "
            f"{definition.conditions.guidance}\n"
            f"Evidence policy ({enforcement.evidence}): table_row="
            f"{definition.evidence.require_table_row}, "
            f"footnote_when_marker="
            f"{definition.evidence.require_footnote_when_marker}, "
            f"source_section="
            f"{definition.evidence.require_source_section}\n"
            f"Boundary: {'; '.join(definition.boundary.rules)}"
        )
        return prompt


def _normalize_identity(value: str) -> str:
    text = str(value or "").casefold()
    text = text.replace("_", " ").replace("-", " ")
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _normalize_condition_text(value: str | None) -> str:
    text = str(value or "").casefold()
    for source, target in (
        ("≤", "<="),
        ("≥", ">="),
        ("–", "-"),
        ("−", "-"),
        ("µ", "u"),
        ("μ", "u"),
        ("|", ";"),
        ("；", ";"),
    ):
        text = text.replace(source, target)
    return re.sub(r"\s+", "", text)


def _condition_has_no_load(text: str) -> bool:
    compact = text.replace("-", "")
    if any(
        token in compact
        for token in ("noload", "noloadcurrent")
    ):
        return True
    return bool(re.search(
        r"iout=0(?:\.0+)?(?:a|ma|ua|na)?(?![0-9.])",
        text,
    ))


def _condition_has_disabled(text: str) -> bool:
    if any(
        token in text
        for token in ("shutdown", "standby", "disabled")
    ):
        return True
    return any(
        token in text
        for token in ("ven=0", "en=0")
    )


def _condition_has_enabled(text: str) -> bool:
    """Require positive enabled-state evidence, not just absence of VEN=0."""

    if _condition_has_disabled(text):
        return False
    return any(
        token in text
        for token in (
            "enabled",
            "ven=vin",
            "en=vin",
            "ven=1",
            "en=1",
            "ven=high",
            "en=high",
            "ven=on",
            "en=on",
        )
    )


class SkillNotFoundError(KeyError):
    pass


class SkillVersionMismatchError(ValueError):
    """Raised when two runtime layers use different Skill versions."""

    code = "SKILL_VERSION_MISMATCH"

    def __init__(
        self,
        layer: str,
        *,
        expected_id: str,
        expected_version: str,
        actual_id: str | None,
        actual_version: str | None,
    ):
        self.layer = layer
        self.expected_id = expected_id
        self.expected_version = expected_version
        self.actual_id = actual_id
        self.actual_version = actual_version
        super().__init__(
            f"{layer} uses Skill "
            f"{actual_id or '<none>'}@{actual_version or '<none>'}, "
            f"expected {expected_id}@{expected_version}"
        )
