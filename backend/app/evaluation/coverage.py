"""Coverage control for Gold evaluation scopes."""

from __future__ import annotations

from collections import Counter, defaultdict

from app.evaluation.schemas import (
    CoverageEntry,
    GoldDataset,
    SplitName,
)


MVP_PARAMETERS = [
    "input_voltage",
    "output_voltage",
    "output_current",
    "quiescent_current",
    "dropout_voltage",
    "shutdown_current",
]
EVALUABLE_STATUSES = {"complete", "confirmed_absent"}


class CoverageManager:
    def __init__(self, dataset: GoldDataset):
        self.dataset = dataset
        self._entries = {
            (
                entry.document_id,
                entry.parameter_identity,
                entry.source_scope,
            ): entry
            for entry in dataset.coverage
        }

    def entry(
        self,
        document_id: str,
        parameter_identity: str,
        source_scope: str = "document",
    ) -> CoverageEntry:
        entry = self._entries.get(
            (document_id, parameter_identity, source_scope)
        )
        if entry is not None:
            return entry
        # Fall back to a document-level entry for the same parameter.
        entry = self._entries.get(
            (document_id, parameter_identity, "document")
        )
        if entry is not None:
            return entry
        split = next(
            (
                doc.split
                for doc in self.dataset.documents
                if doc.document_id == document_id
            ),
            "unassigned",
        )
        return CoverageEntry(
            document_id=document_id,
            parameter_identity=parameter_identity,
            source_scope=source_scope,
            status="unannotated",
            reason="NO_COVERAGE_DECLARATION",
            split=split,
        )

    def is_evaluable(
        self,
        document_id: str,
        parameter_identity: str,
        source_scope: str = "document",
    ) -> bool:
        return (
            self.entry(document_id, parameter_identity, source_scope).status
            in EVALUABLE_STATUSES
        )

    def status_counts(self) -> dict[str, int]:
        return dict(Counter(
            entry.status for entry in self.dataset.coverage
        ))

    def by_document(self) -> dict[str, dict[str, str]]:
        result: dict[str, dict[str, str]] = defaultdict(dict)
        for entry in self.dataset.coverage:
            result[entry.document_id][entry.parameter_identity] = (
                entry.status
            )
        return dict(result)

    def report(self) -> dict:
        counts = self.status_counts()
        evaluable_parameters = sorted({
            entry.parameter_identity
            for entry in self.dataset.coverage
            if entry.status == "complete"
        })
        return {
            "dataset_version": self.dataset.dataset_version,
            "status_counts": counts,
            "evaluable_parameters": evaluable_parameters,
            "not_evaluable": sorted(
                parameter
                for parameter in MVP_PARAMETERS
                if parameter not in evaluable_parameters
            ),
            "by_document": self.by_document(),
            "entries": [
                entry.model_dump(mode="json")
                for entry in self.dataset.coverage
            ],
        }

    def scopes_for_split(
        self,
        split: SplitName,
    ) -> list[CoverageEntry]:
        return [
            entry
            for entry in self.dataset.coverage
            if entry.split == split
        ]
