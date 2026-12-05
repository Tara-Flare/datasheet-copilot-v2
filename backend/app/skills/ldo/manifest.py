"""Declarative LDO Skill manifest."""

from __future__ import annotations

from app.skills.ldo.prompts import DOMAIN_PROMPT
from app.skills.schema import (
    ConditionSpec,
    EnforcementSpec,
    EvidenceSpec,
    IdentityRule,
    ParameterBoundary,
    ParameterDefinition,
    SkillManifest,
    SourceSpec,
    UnitSpec,
)


VOLTAGE_UNIT = UnitSpec(
    dimension="voltage",
    canonical_unit="V",
    allowed_units=["V", "mV", "uV"],
    notes="Keep the source unit; normalize only for comparison.",
)

CURRENT_UNIT = UnitSpec(
    dimension="current",
    canonical_unit="A",
    allowed_units=["A", "mA", "uA", "nA"],
    notes="Keep the source unit; normalize only for comparison.",
)


def _conditions(guidance: str, **updates) -> ConditionSpec:
    return ConditionSpec(guidance=guidance, **updates)


def _evidence() -> EvidenceSpec:
    return EvidenceSpec(
        allowed_kinds=["table_row", "footnote"],
        allowed_auxiliary_kinds=["text"],
        require_table_row=True,
        require_footnote_when_marker=True,
        require_source_section=True,
        require_source_hash=True,
    )


def _enforcement() -> EnforcementSpec:
    return EnforcementSpec(
        identity="hard",
        unit="hard",
        evidence="hard",
        # Source preferences and condition semantics are still provisional for
        # quiescent/shutdown current; keep them as guidance/review rules.
        source="guidance",
        conditions="guidance",
    )


def _sources(*sections: str, notes: str = "") -> SourceSpec:
    return SourceSpec(
        preferred_sections=list(sections),
        excluded_section_keywords=["Absolute Maximum"],
        notes=notes,
    )


PARAMETERS = {
    "input_voltage": ParameterDefinition(
        name="input_voltage",
        display_name="Input Voltage",
        family="voltage",
        aliases=[
            "vin",
            "input voltage",
            "operating input voltage",
            "input supply voltage",
        ],
        symbols=["VIN"],
        unit=VOLTAGE_UNIT,
        value_types=["min", "typ", "max"],
        conditions=_conditions(
            "Preserve the complete recommended input voltage condition.",
            require_temperature=True,
        ),
        evidence=_evidence(),
        enforcement=_enforcement(),
        sources=_sources(
            "Recommended Operating Conditions",
            "Electrical Characteristics",
        ),
        boundary=ParameterBoundary(
            canonical_name="input_voltage",
            excludes=["Absolute Maximum Ratings", "UVLO threshold"],
            rules=[
                "Absolute Maximum VIN is not an operating input voltage.",
                "UVLO rising/falling thresholds are not input_voltage.",
            ],
        ),
        prompt_hint="Use recommended operating input voltage, not stress ratings.",
    ),
    "output_voltage": ParameterDefinition(
        name="output_voltage",
        display_name="Output Voltage",
        family="voltage",
        aliases=[
            "vout",
            "output voltage",
            "regulated output voltage",
        ],
        symbols=["VOUT"],
        unit=VOLTAGE_UNIT,
        value_types=["min", "typ", "max"],
        conditions=_conditions(
            "Preserve load, input and temperature conditions.",
            require_load=True,
            require_temperature=True,
        ),
        evidence=_evidence(),
        enforcement=_enforcement(),
        sources=_sources(
            "Electrical Characteristics",
            "Recommended Operating Conditions",
        ),
        boundary=ParameterBoundary(
            canonical_name="output_voltage",
            excludes=["Output voltage accuracy"],
            rules=[
                "Output voltage accuracy is not output_voltage.",
            ],
        ),
        prompt_hint="Do not confuse regulated VOUT with accuracy.",
    ),
    "output_current": ParameterDefinition(
        name="output_current",
        display_name="Output Current",
        family="current",
        aliases=[
            "iout",
            "output current",
            "maximum output current",
            "rated output current",
        ],
        symbols=["IOUT"],
        unit=CURRENT_UNIT,
        value_types=["min", "typ", "max"],
        conditions=_conditions(
            "Preserve load, input and temperature conditions.",
            require_temperature=True,
        ),
        evidence=_evidence(),
        enforcement=_enforcement(),
        sources=_sources(
            "Electrical Characteristics",
            "Recommended Operating Conditions",
        ),
        boundary=ParameterBoundary(
            canonical_name="output_current",
            excludes=[
                "Current limit",
                "Short-circuit current",
                "Foldback current",
            ],
            rules=[
                "Current limit / ICL / short-circuit current is not "
                "rated output current.",
            ],
        ),
        prompt_hint="Output current means rated/maximum continuous current.",
    ),
    "quiescent_current": ParameterDefinition(
        name="quiescent_current",
        display_name="Quiescent Current",
        family="current",
        aliases=[
            "iq",
            "quiescent current",
            "no-load current",
            "quiescent supply current",
        ],
        symbols=["IQ"],
        unit=CURRENT_UNIT,
        value_types=["min", "typ", "max"],
        conditions=_conditions(
            "Require no-load and enabled condition; preserve IOUT=0 and "
            "temperature conditions.",
            require_no_load=True,
            require_enabled=True,
            require_temperature=True,
        ),
        evidence=_evidence(),
        enforcement=_enforcement(),
        sources=_sources("Electrical Characteristics"),
        boundary=ParameterBoundary(
            canonical_name="quiescent_current",
            excludes=[
                "Ground current with load",
                "Ground current in dropout",
            ],
            rules=[
                "Only no-load, enabled ground current may be a "
                "quiescent_current candidate.",
                "Loaded or dropout ground current is not quiescent current.",
            ],
        ),
        provisional=True,
        prompt_hint="Do not map every ground current row to quiescent current.",
    ),
    "dropout_voltage": ParameterDefinition(
        name="dropout_voltage",
        display_name="Dropout Voltage",
        family="voltage",
        aliases=[
            "dropout",
            "dropout voltage",
            "vdo",
            "vdrop",
        ],
        symbols=["VDO", "VDROP"],
        unit=VOLTAGE_UNIT,
        value_types=["min", "typ", "max"],
        conditions=_conditions(
            "Require the dropout load current and output-voltage range.",
            require_load=True,
            require_temperature=True,
        ),
        evidence=_evidence(),
        enforcement=_enforcement(),
        sources=_sources("Electrical Characteristics"),
        boundary=ParameterBoundary(
            canonical_name="dropout_voltage",
            excludes=["Absolute Maximum Ratings"],
            rules=[
                "Dropout voltage must stay tied to its IOUT/VOUT condition.",
            ],
        ),
        prompt_hint="Preserve the dropout measurement condition.",
    ),
    "shutdown_current": ParameterDefinition(
        name="shutdown_current",
        display_name="Shutdown Current",
        family="current",
        aliases=[
            "ishdn",
            "shutdown current",
            "quiescent current in shutdown",
            "ground pin current in shutdown",
        ],
        symbols=["ISHDN"],
        unit=CURRENT_UNIT,
        value_types=["min", "typ", "max"],
        conditions=_conditions(
            "Require disabled state (VEN=0 / EN=0) and preserve conditions.",
            require_disabled=True,
            require_no_load=True,
            require_temperature=True,
        ),
        evidence=_evidence(),
        enforcement=_enforcement(),
        sources=_sources("Electrical Characteristics"),
        boundary=ParameterBoundary(
            canonical_name="shutdown_current",
            excludes=["Enabled quiescent current"],
            rules=[
                "Shutdown current applies only when the device is disabled.",
                "Standby current needs explicit disabled-state evidence.",
            ],
        ),
        prompt_hint="Keep shutdown/standby condition; do not merge with IQ.",
    ),
}


IDENTITY_RULES = [
    IdentityRule(
        names=[
            "ground current",
            "ground_current",
            "ground current in dropout",
            "ground current vs load current",
            "ignd",
            "ground pin current",
        ],
        canonical_name="quiescent_current",
        status="ambiguous",
        reason_codes=[
            "GROUND_CURRENT_REQUIRES_NO_LOAD_ENABLED",
        ],
        provisional=True,
        note=(
            "Only no-load, enabled ground current may be treated as "
            "quiescent current; loaded/dropout ground current is not MVP."
        ),
        require_no_load=True,
        require_enabled=True,
        excluded_row_keywords=[
            "dropout",
            "shutdown",
            "standby",
            "vs load",
        ],
        excluded_condition_keywords=[
            "dropout",
            "shutdown",
            "standby",
            "ven = 0",
            "en = 0",
        ],
    ),
    IdentityRule(
        names=[
            "current limit",
            "current_limit",
            "output current limit",
            "icl",
            "short circuit current",
            "short-circuit current",
            "short circuit current limit",
        ],
        canonical_name=None,
        status="excluded",
        reason_codes=["CURRENT_LIMIT_NOT_OUTPUT_CURRENT"],
        note="Current limit and short-circuit current are not output_current.",
    ),
    IdentityRule(
        names=[
            "standby current",
            "standby_current",
            "istb",
            "standby",
            "quiescent current in standby",
        ],
        canonical_name="shutdown_current",
        status="ambiguous",
        reason_codes=["STANDBY_CONDITIONAL_SHUTDOWN"],
        provisional=True,
        note=(
            "Standby may map to shutdown_current only with explicit "
            "disabled-state evidence; never merge unconditionally."
        ),
    ),
    IdentityRule(
        names=[
            "absolute maximum",
            "absolute maximum rating",
            "absolute maximum ratings",
            "absolute max",
            "abs max",
        ],
        canonical_name=None,
        status="excluded",
        reason_codes=["ABSOLUTE_MAX_NOT_MVP"],
        note="Absolute Maximum Ratings cannot be a six-parameter source.",
    ),
    IdentityRule(
        names=[
            "output voltage accuracy",
            "output_voltage_accuracy",
            "accuracy",
        ],
        canonical_name=None,
        status="excluded",
        reason_codes=["OUTPUT_ACCURACY_NOT_OUTPUT_VOLTAGE"],
        note="Output accuracy is not output_voltage.",
    ),
]


LDO_SKILL = SkillManifest(
    skill_id="ldo",
    skill_version="0.2.0",
    status="provisional",
    parameter_schema_version="1",
    identity_version="2",
    unit_version="1",
    condition_version="2",
    prompt_version="3",
    evaluator_version="3-validator",
    tool_policy_version="1",
    parameters=PARAMETERS,
    identity_rules=IDENTITY_RULES,
    domain_prompt=DOMAIN_PROMPT,
    tool_allowlist=[
        "search_tables",
        "read_table",
        "search_sections",
        "read_footnotes",
    ],
    global_excluded_source_keywords=[
        "absolute maximum",
        "absolute max",
    ],
    value_type_aliases={
        "min": "min",
        "minimum": "min",
        "typ": "typ",
        "typical": "typ",
        "max": "max",
        "maximum": "max",
        "nom": "nominal",
        "nominal": "nominal",
    },
    value_column_aliases={
        "min": ["min", "minimum"],
        "typ": ["typ", "typical"],
        "max": ["max", "maximum"],
        "nominal": ["nom", "nominal"],
    },
)
