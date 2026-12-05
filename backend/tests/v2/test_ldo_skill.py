"""Contract tests for the LDO Domain Skill."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.agents.datasheet_extraction_agent import (
    AgentConfig,
    DatasheetExtractionAgent,
)
from app.agents.document_graph import (
    build_document_graph,
    initial_document_state,
    run_document_state,
)
from app.checkpoint.serde import document_graph_serde
from app.parsing.evidence_store import EvidenceStore
from app.schemas.candidate import ParameterCandidate
from app.schemas.document import DocumentIndex, TableEntry
from app.schemas.document_workflow import DocumentRequest
from app.schemas.parameter_workflow import ParameterVerdict
from app.schemas.validation import ValidationSummary
from app.skills.loader import (
    get_ldo_skill,
    list_skills,
    load_skill,
)
from app.skills.schema import (
    SkillNotFoundError,
    SkillVersionMismatchError,
)
from app.tools.datasheet import DatasheetTools, ToolError
from app.tools.registry import ToolRegistry
from app.validation.v2_validator import V2Validator


def test_load_ldo_skill_contract():
    skill = load_skill("ldo")

    assert skill.skill_id == "ldo"
    assert skill.skill_version == "0.3.0"
    assert skill.status == "provisional"
    assert skill.parameter_names == (
        "input_voltage",
        "output_voltage",
        "output_current",
        "quiescent_current",
        "dropout_voltage",
        "shutdown_current",
    )
    assert "ldo" in list_skills()
    assert skill.tool_allowlist == [
        "search_tables",
        "read_table",
        "search_sections",
        "read_footnotes",
    ]
    assert skill.parameter_schema_version == "1"
    assert skill.identity_version == "2"
    assert skill.unit_version == "1"
    assert skill.condition_version == "3"
    assert skill.prompt_version == "4"
    assert skill.evaluator_version == "4-validator"

    for name in skill.parameter_names:
        definition = skill.get_parameter(name)
        assert definition is not None
        assert definition.name == name
        assert definition.unit.allowed_units
        assert definition.conditions.required is True
        assert definition.evidence.require_table_row is True
        assert definition.evidence.require_source_section is True
        assert definition.sources.preferred_sections
        assert definition.boundary.rules
        assert definition.prompt_hint


def test_skill_identity_and_business_boundaries():
    skill = get_ldo_skill()

    alias = skill.resolve_identity("dropout")
    assert alias.status == "alias"
    assert alias.canonical_name == "dropout_voltage"

    symbol = skill.resolve_identity("VDO")
    assert symbol.canonical_name == "dropout_voltage"

    quiescent = skill.resolve_identity("quiescent current")
    assert quiescent.status == "canonical"
    assert quiescent.canonical_name == "quiescent_current"

    ground = skill.resolve_identity("ground current")
    assert ground.status == "ambiguous"
    assert ground.canonical_name == "quiescent_current"
    assert ground.provisional is True
    assert "GROUND_CURRENT_REQUIRES_NO_LOAD_ENABLED" in (
        ground.reason_codes
    )

    current_limit = skill.resolve_identity("current limit")
    assert current_limit.status == "excluded"
    assert current_limit.canonical_name is None
    assert "CURRENT_LIMIT_NOT_OUTPUT_CURRENT" in (
        current_limit.reason_codes
    )

    standby = skill.resolve_identity("standby current")
    assert standby.status == "ambiguous"
    assert standby.canonical_name == "shutdown_current"
    assert standby.provisional is True
    assert "STANDBY_CONDITIONAL_SHUTDOWN" in standby.reason_codes

    absolute = skill.resolve_identity("Absolute Maximum Ratings")
    assert absolute.status == "excluded"
    assert "ABSOLUTE_MAX_NOT_MVP" in absolute.reason_codes

    unknown = skill.resolve_identity("psrr")
    assert unknown.status == "unsupported"

    with pytest.raises(SkillNotFoundError):
        load_skill("unknown")


def test_skill_units_and_conditions():
    skill = get_ldo_skill()

    voltage = skill.get_parameter("dropout_voltage")
    current = skill.get_parameter("output_current")
    quiescent = skill.get_parameter("quiescent_current")
    shutdown = skill.get_parameter("shutdown_current")

    assert voltage.unit.dimension == "voltage"
    assert voltage.unit.canonical_unit == "V"
    assert "mV" in voltage.unit.allowed_units
    assert current.unit.dimension == "current"
    assert current.unit.canonical_unit == "A"
    assert "mA" in current.unit.allowed_units

    assert quiescent.conditions.require_no_load is True
    assert quiescent.conditions.require_enabled is True
    assert shutdown.conditions.require_disabled is True
    assert "Current limit" in current.boundary.excludes
    assert "Ground current in dropout" in quiescent.boundary.excludes
    assert "Absolute Maximum Ratings" in voltage.boundary.excludes


def test_planner_uses_skill_aliases_and_versions():
    index = DocumentIndex(
        document_id="doc_skill",
        filename="skill.pdf",
        pdf_sha256="pdf-hash",
        part_number="TPS7A02",
        page_count=1,
        source_hash="index-hash",
    )
    validator = V2Validator(index, EvidenceStore(index))

    def runner(task):
        return ParameterVerdict(
            task_id=task.task_id,
            parameter_name=task.parameter_name,
            task_status="failed",
            outcome="system_failed",
            summary=ValidationSummary(),
        )

    state = run_document_state(
        None,
        validator,
        DocumentRequest(
            document_id="doc_skill",
            parameter_names=["dropout", "vin"],
        ),
        parameter_runner=runner,
    )

    plan = state["plan"]
    assert plan.skill_id == "ldo"
    assert plan.skill_version == "0.3.0"
    assert [task.parameter_name for task in plan.tasks] == [
        "dropout_voltage",
        "input_voltage",
    ]


def test_agent_prompt_is_injected_from_skill():
    index = DocumentIndex(
        document_id="doc_prompt",
        filename="prompt.pdf",
        pdf_sha256="pdf-hash",
        part_number="TPS7A02",
        page_count=1,
        source_hash="index-hash",
    )
    tools = DatasheetTools(index, EvidenceStore(index))

    class Completions:
        def __init__(self):
            self.calls = []

        def create(self, **kwargs):
            self.calls.append(kwargs)
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content="{}",
                            tool_calls=[],
                        ),
                        finish_reason="stop",
                    )
                ],
                usage=SimpleNamespace(
                    prompt_tokens=1,
                    completion_tokens=1,
                ),
            )

    completions = Completions()
    client = SimpleNamespace(
        chat=SimpleNamespace(completions=completions)
    )
    agent = DatasheetExtractionAgent(
        client,
        tools,
        model="offline-skill-prompt",
        config=AgentConfig(max_model_requests=1),
    )

    agent.run("dropout_voltage")

    system = completions.calls[0]["messages"][0]["content"]
    user = completions.calls[0]["messages"][1]["content"]
    assert "LDO Skill ldo@0.3.0" in system
    assert "Canonical parameter: dropout_voltage" in system
    assert "Absolute Maximum" in system
    assert "dropout_voltage" in user
    assert agent.skill.skill_id == "ldo"


def _unit_index(unit: str = "mV"):
    columns = [
        "PARAMETER",
        "TEST CONDITIONS",
        "MIN",
        "TYP",
        "MAX",
        "UNIT",
    ]
    table = TableEntry(
        table_id=1,
        page_numbers=[1],
        section_id="sec-p1-1",
        columns=columns,
        rows=[
            ["VDO | Dropout voltage", "TJ = 25°C", "", "", "10", unit]
        ],
        row_count=1,
        column_count=len(columns),
        source_hash="table-hash",
    )
    index = DocumentIndex(
        document_id="doc_skill_units",
        filename="skill-units.pdf",
        pdf_sha256="pdf-hash",
        part_number="TPS7A02",
        page_count=1,
        tables=[table],
        source_hash="index-hash",
    )
    return index, EvidenceStore(index)


def _candidate(store, *, unit: str) -> ParameterCandidate:
    return ParameterCandidate(
        parameter_name="dropout_voltage",
        raw_name="VDO (MAX)",
        raw_value="10",
        value_type="max",
        unit=unit,
        test_conditions="TJ = 25°C",
        evidence_refs=[store.get("ev-t1-r0")],
    )


def test_skill_declares_hard_and_guidance_constraints():
    skill = get_ldo_skill()

    for name in skill.parameter_names:
        definition = skill.get_parameter(name)
        assert definition.enforcement.unit == "hard"
        assert definition.enforcement.evidence == "hard"
        assert definition.enforcement.identity == "hard"
        assert definition.enforcement.source == "guidance"
        assert definition.enforcement.conditions == "guidance"

    # Provisional ground/standby semantics stay guidance, not frozen rules.
    quiescent = skill.get_parameter("quiescent_current")
    shutdown = skill.get_parameter("shutdown_current")
    assert quiescent.conditions.require_no_load is True
    assert shutdown.conditions.require_disabled is True
    assert quiescent.enforcement.conditions == "guidance"
    assert shutdown.enforcement.conditions == "guidance"


def test_validator_enforces_skill_unit_dimension_and_allowlist():
    index, store = _unit_index(unit="A")
    candidate = _candidate(store, unit="A")

    result = V2Validator(index, store).validate_candidate(
        candidate,
        expected_parameter_name="dropout_voltage",
    )

    assert result.status == "invalid"
    assert "UNIT_NOT_ALLOWED" in result.error_codes
    assert "UNIT_DIMENSION_MISMATCH" in result.error_codes


def test_validator_accepts_allowed_skill_unit():
    index, store = _unit_index(unit="mV")
    candidate = _candidate(store, unit="mV")

    result = V2Validator(index, store).validate_candidate(
        candidate,
        expected_parameter_name="dropout_voltage",
    )

    assert result.status == "validated"
    assert "UNIT_NOT_ALLOWED" not in result.error_codes


def test_tool_registry_enforces_skill_allowlist():
    index, store = _unit_index()
    tools = DatasheetTools(index, store)
    restricted = get_ldo_skill().model_copy(
        update={"tool_allowlist": ["search_tables"]}
    )
    registry = ToolRegistry(tools, skill=restricted)

    assert registry.names() == ["search_tables"]
    assert [
        tool["function"]["name"]
        for tool in registry.openai_tools()
    ] == ["search_tables"]
    with pytest.raises(ToolError) as exc:
        registry.get("read_table")
    assert exc.value.code == "TOOL_NOT_ALLOWED"


def test_planner_records_out_of_scope_and_ambiguous_without_dispatch():
    index = DocumentIndex(
        document_id="doc_skill_scope",
        filename="skill-scope.pdf",
        pdf_sha256="pdf-hash",
        part_number="TPS7A02",
        page_count=1,
        source_hash="index-hash",
    )
    validator = V2Validator(index, EvidenceStore(index))
    calls: list[str] = []

    def runner(task):
        calls.append(task.parameter_name)
        return ParameterVerdict(
            task_id=task.task_id,
            parameter_name=task.parameter_name,
            task_status="failed",
            outcome="system_failed",
            summary=ValidationSummary(),
        )

    state = run_document_state(
        None,
        validator,
        DocumentRequest(
            document_id="doc_skill_scope",
            parameter_names=[
                "current limit",
                "psrr",
                "ground current",
                "dropout",
            ],
        ),
        parameter_runner=runner,
    )
    plan = state["plan"]

    assert plan.tasks[0].parameter_name == "dropout_voltage"
    assert calls == ["dropout_voltage"]
    assert plan.out_of_scope_parameters == ["current limit", "psrr"]
    assert plan.ambiguous_parameters == ["ground current"]
    assert "OUT_OF_SCOPE_PARAMETERS" in plan.reason_codes
    assert "AMBIGUOUS_PARAMETERS" in plan.reason_codes
    assert {
        verdict.parameter_name: verdict.outcome
        for verdict in state["final_verdict"].verdicts
    }["ground current"] == "out_of_scope"
    assert {
        verdict.parameter_name: verdict.outcome
        for verdict in state["final_verdict"].verdicts
    }["current limit"] == "out_of_scope"


def test_planner_out_of_scope_consumes_zero_workers():
    index = DocumentIndex(
        document_id="doc_skill_zero",
        filename="skill-zero.pdf",
        pdf_sha256="pdf-hash",
        part_number="TPS7A02",
        page_count=1,
        source_hash="index-hash",
    )
    validator = V2Validator(index, EvidenceStore(index))
    calls: list[str] = []

    def runner(task):
        calls.append(task.parameter_name)
        return ParameterVerdict(
            task_id=task.task_id,
            parameter_name=task.parameter_name,
            task_status="failed",
            outcome="system_failed",
            summary=ValidationSummary(),
        )

    state = run_document_state(
        None,
        validator,
        DocumentRequest(
            document_id="doc_skill_zero",
            parameter_names=["current limit", "psrr"],
        ),
        parameter_runner=runner,
    )
    plan = state["plan"]

    assert calls == []
    assert state["tasks"] == {}
    assert state["worker_trace"] == []
    assert plan.tasks == []
    assert plan.out_of_scope_parameters == ["current limit", "psrr"]
    assert state["final_verdict"].summary.completed_count == 2


def test_skill_version_mismatch_is_rejected_by_graph_layers():
    index = DocumentIndex(
        document_id="doc_skill_version",
        filename="skill-version.pdf",
        pdf_sha256="pdf-hash",
        part_number="TPS7A02",
        page_count=1,
        source_hash="index-hash",
    )
    stale = get_ldo_skill().model_copy(
        update={"skill_version": "0.0.9-stale"}
    )
    validator = V2Validator(
        index,
        EvidenceStore(index),
        skill=stale,
    )

    with pytest.raises(SkillVersionMismatchError) as exc:
        build_document_graph(None, validator)
    assert exc.value.code == "SKILL_VERSION_MISMATCH"
    assert exc.value.layer == "validator"


def test_checkpoint_restore_detects_skill_version_mismatch():
    index = DocumentIndex(
        document_id="doc_skill_cp",
        filename="skill-checkpoint.pdf",
        pdf_sha256="pdf-hash",
        part_number="TPS7A02",
        page_count=1,
        source_hash="index-hash",
    )
    validator = V2Validator(index, EvidenceStore(index))
    saver = InMemorySaver(serde=document_graph_serde())
    run_id = "run-skill-version"
    config = {"configurable": {"thread_id": run_id}}

    def runner(task):
        return ParameterVerdict(
            task_id=task.task_id,
            parameter_name=task.parameter_name,
            task_status="failed",
            outcome="system_failed",
            summary=ValidationSummary(),
        )

    request = DocumentRequest(
        run_id=run_id,
        document_id="doc_skill_cp",
        parameter_names=["dropout_voltage"],
    )
    graph = build_document_graph(
        None,
        validator,
        parameter_runner=runner,
        checkpointer=saver,
        interrupt_before=["collect"],
    )
    graph.invoke(
        initial_document_state(request, run_id=run_id),
        config=config,
    )

    plan = graph.get_state(config).values["plan"]
    graph.update_state(
        config,
        {"plan": plan.model_copy(update={"skill_version": "0.0.9-stale"})},
    )

    with pytest.raises(SkillVersionMismatchError) as exc:
        run_document_state(
            None,
            validator,
            request,
            parameter_runner=runner,
            checkpointer=saver,
            resume=True,
            run_id=run_id,
        )
    assert exc.value.layer == "checkpoint"


def test_ground_current_row_identity_is_condition_gated():
    skill = get_ldo_skill()

    accepted = skill.resolve_row_identity(
        "IGND | Ground current",
        "IOUT = 0 mA | TJ = 25°C",
        context="Specified at VEN = VIN unless otherwise noted",
    )
    assert accepted.status == "alias"
    assert accepted.canonical_name == "quiescent_current"
    assert "CONDITIONAL_ROW_IDENTITY_ACCEPTED" in (
        accepted.reason_codes
    )

    loaded = skill.resolve_row_identity(
        "IGND | Ground current",
        "5 µA ≤ IOUT < 1 mA | TJ = -40°C to +85°C | VEN = VIN",
    )
    assert loaded.status == "ambiguous"
    assert loaded.canonical_name == "quiescent_current"
    assert "ROW_IDENTITY_CONDITION_NOT_MET" in loaded.reason_codes

    dropout = skill.resolve_row_identity(
        "IGND(DO) | Ground current in dropout",
        "IOUT = 0 mA | TJ = 25°C",
    )
    assert dropout.status == "ambiguous"
    assert "ROW_IDENTITY_CONDITION_NOT_MET" in dropout.reason_codes

    disabled = skill.resolve_row_identity(
        "IGND | Ground current",
        "VEN = 0 V, IOUT = 0 mA",
    )
    assert disabled.status == "ambiguous"

    no_enabled_evidence = skill.resolve_row_identity(
        "IGND | Ground current",
        "IOUT = 0 mA | TJ = 25°C",
    )
    assert no_enabled_evidence.status == "ambiguous"
    assert "ROW_IDENTITY_CONDITION_NOT_MET" in (
        no_enabled_evidence.reason_codes
    )

    # User-facing identity remains ambiguous; only the row-level conditional
    # alias is allowed.
    assert skill.resolve_identity("ground current").status == "ambiguous"
