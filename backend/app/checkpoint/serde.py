"""Checkpoint serializer allowlist for Document Graph state types.

LangGraph's msgpack serializer blocks unregistered Pydantic types by default
in strict mode. These exact symbols are the state/verdict types that may be
stored by the Document Graph.
"""

from __future__ import annotations

import copy

from langgraph.checkpoint.base import maybe_add_typed_methods
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer


DOCUMENT_GRAPH_ALLOWLIST = (
    ("app.schemas.budget", "BudgetLimits"),
    ("app.schemas.budget", "BudgetSummary"),
    ("app.schemas.document_workflow", "DocumentRequest"),
    ("app.schemas.document_workflow", "DocumentPlan"),
    ("app.schemas.document_workflow", "DocumentSummary"),
    ("app.schemas.document_workflow", "DocumentVerdict"),
    ("app.schemas.document_workflow", "ReviewCorrection"),
    ("app.schemas.document_workflow", "ReviewSubmission"),
    ("app.schemas.document_workflow", "ReviewItem"),
    ("app.schemas.document_workflow", "ReviewRecord"),
    ("app.schemas.gate", "GateRecord"),
    ("app.schemas.gate", "GateCounts"),
    ("app.schemas.gate", "GateResult"),
    ("app.schemas.repository", "ParameterRecord"),
    ("app.schemas.repository", "CommitRecordResult"),
    ("app.schemas.repository", "CommitResult"),
    ("app.schemas.export", "ExportRecord"),
    ("app.schemas.export", "ExportResult"),
    ("app.schemas.parameter_workflow", "ParameterTask"),
    ("app.schemas.parameter_workflow", "ParameterVerdict"),
    ("app.schemas.parameter_workflow", "RepairRecord"),
    ("app.schemas.parameter_workflow", "VerdictConflict"),
    ("app.schemas.candidate", "ParameterCandidate"),
    ("app.schemas.candidate", "ToolCallTrace"),
    ("app.schemas.document", "EvidenceRef"),
    ("app.schemas.validation", "ValidationIssue"),
    ("app.schemas.validation", "ValidationResult"),
    ("app.schemas.validation", "ValidationSummary"),
)


def document_graph_serde() -> JsonPlusSerializer:
    return JsonPlusSerializer(
        allowed_msgpack_modules=DOCUMENT_GRAPH_ALLOWLIST,
        allowed_json_modules=DOCUMENT_GRAPH_ALLOWLIST,
    )


def with_document_graph_allowlist(saver):
    """Return a saver clone with the Document Graph allowlist applied."""

    serde = getattr(saver, "serde", None)
    if (
        isinstance(serde, JsonPlusSerializer)
        and getattr(serde, "_allowed_msgpack_modules", None) is True
    ):
        clone = copy.copy(saver)
        clone.serde = maybe_add_typed_methods(document_graph_serde())
        return clone
    return saver.with_allowlist(DOCUMENT_GRAPH_ALLOWLIST)
