"""Offline HITL interrupt/resume tests for the Document Graph."""

from __future__ import annotations

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.agents.document_graph import (
    build_document_graph,
    initial_document_state,
)
from app.checkpoint.serde import document_graph_serde
from app.parsing.evidence_store import EvidenceStore
from app.schemas.candidate import ParameterCandidate
from app.schemas.document import (
    DocumentIndex,
    SectionEntry,
    TableEntry,
)
from app.schemas.document_workflow import (
    DocumentRequest,
    ReviewCorrection,
    ReviewSubmission,
)
from app.schemas.parameter_workflow import ParameterVerdict
from app.schemas.validation import (
    ValidationResult,
    ValidationSummary,
)
from app.validation.v2_validator import V2Validator


RUN_ID = "run-hitl"


def _artifacts():
    index = DocumentIndex(
        document_id="doc_hitl",
        filename="hitl.pdf",
        pdf_sha256="pdf-hash",
        part_number="TPS7A02",
        page_count=1,
        sections=[
            SectionEntry(
                section_id="sec-char",
                title="6.5 Electrical Characteristics",
                page=1,
                text="Recommended operating values.",
                source_hash="section-hash",
            )
        ],
        tables=[
            TableEntry(
                table_id=1,
                page_numbers=[1],
                section_id="sec-char",
                columns=[
                    "PARAMETER",
                    "TEST CONDITIONS",
                    "MIN",
                    "MAX",
                    "UNIT",
                ],
                rows=[
                    ["dropout_voltage", "TJ = 25°C", "", "1", "V"],
                    ["input_voltage", "TJ = 25°C", "", "5", "V"],
                ],
                row_count=2,
                column_count=5,
                source_hash="table-hash",
            )
        ],
        source_hash="index-hash",
    )
    store = EvidenceStore(index)
    return store, V2Validator(index, store)


def _pending_verdict(
    task,
    store,
    *,
    raw_value="2",
    candidate_id="c1",
    evidence_id="ev-t1-r0",
    parameter_name="dropout_voltage",
) -> ParameterVerdict:
    candidate = ParameterCandidate(
        parameter_name=parameter_name,
        raw_name="VDO",
        raw_value=raw_value,
        value_type="max",
        unit="V",
        test_conditions="TJ = 25°C",
        candidate_id=candidate_id,
        candidate_version=0,
        evidence_refs=[store.get(evidence_id)],
        status="pending_review",
        notes=["VALUE_NOT_IN_EVIDENCE"],
        validation=ValidationResult(
            candidate_index=1,
            candidate_id=candidate_id,
            candidate_version=0,
            source_document_id=store.document_index.document_id,
            parameter_name=parameter_name,
            value_type="max",
            status="pending_review",
            raw_value=raw_value,
            unit="V",
            test_conditions="TJ = 25°C",
            evidence_ids=[evidence_id],
            error_codes=["VALUE_NOT_IN_EVIDENCE"],
        ),
    )
    return ParameterVerdict(
        task_id=task.task_id,
        parameter_name=task.parameter_name,
        task_status="awaiting_review",
        outcome="records_found",
        review_required=True,
        reason_codes=["PENDING_REVIEW"],
        candidates=[candidate],
        validations=[candidate.validation],
        summary=ValidationSummary(total=1, pending_review=1),
    )


def _validated_verdict(task, store) -> ParameterVerdict:
    candidate = ParameterCandidate(
        parameter_name="input_voltage",
        raw_name="VIN",
        raw_value="5",
        value_type="max",
        unit="V",
        test_conditions="TJ = 25°C",
        candidate_id="c2",
        candidate_version=0,
        evidence_refs=[store.get("ev-t1-r1")],
        status="candidate",
        validation=ValidationResult(
            candidate_index=1,
            candidate_id="c2",
            candidate_version=0,
            source_document_id=store.document_index.document_id,
            parameter_name="input_voltage",
            value_type="max",
            status="validated",
            raw_value="5",
            unit="V",
            test_conditions="TJ = 25°C",
            evidence_ids=["ev-t1-r1"],
        ),
    )
    return ParameterVerdict(
        task_id=task.task_id,
        parameter_name=task.parameter_name,
        task_status="succeeded",
        outcome="records_found",
        candidates=[candidate],
        validations=[candidate.validation],
        summary=ValidationSummary(total=1, validated=1),
    )


def _runner(store):
    def run(task):
        if task.parameter_name == "dropout_voltage":
            return _pending_verdict(task, store)
        return _validated_verdict(task, store)

    return run


def _request(*names: str) -> DocumentRequest:
    return DocumentRequest(
        run_id=RUN_ID,
        document_id="doc_hitl",
        parameter_names=list(names),
    )


def _config() -> dict:
    return {"configurable": {"thread_id": RUN_ID}}


def _start(*names: str):
    store, validator = _artifacts()
    saver = InMemorySaver(serde=document_graph_serde())
    graph = build_document_graph(
        None,
        validator,
        parameter_runner=_runner(store),
        checkpointer=saver,
    )
    state = graph.invoke(
        initial_document_state(
            _request(*names),
            run_id=RUN_ID,
        ),
        config=_config(),
    )
    return graph, store, validator, state


def _submission(
    *,
    action_id="action-1",
    candidate_id="c1",
    candidate_version=0,
    action="correct",
    correction=None,
) -> ReviewSubmission:
    return ReviewSubmission(
        action_id=action_id,
        candidate_id=candidate_id,
        candidate_version=candidate_version,
        action=action,
        correction=correction,
    )


def test_correct_resumes_and_revalidates_through_v2_validator():
    graph, store, validator, state = _start(
        "dropout_voltage",
        "input_voltage",
    )
    assert "__interrupt__" in state
    snapshot = graph.get_state(_config())
    assert snapshot.next == ("await_review",)
    assert len(snapshot.values["review_batch"]) == 1
    assert snapshot.values["review_generation"] == 0

    resumed = graph.invoke(
        Command(resume=_submission(
            correction=ReviewCorrection(raw_value="1"),
        )),
        config=_config(),
    )
    final = resumed["final_verdict"]
    assert resumed["trace"] == [
        "initialize",
        "ingest",
        "plan",
        "dispatch",
        "collect",
        "gate",
        "await_review",
        "review",
        "gate",
        "commit",
        "export",
        "finalize",
    ]
    assert final.status == "succeeded"
    assert final.review_state == "settled"
    assert final.review_generation == 1
    assert final.review_batch == []
    assert len(final.review_history) == 1
    assert final.gate_result is not None
    assert final.gate_result.counts.commit_eligible == 2
    assert final.gate_result.counts.review_required == 0
    assert len(final.gate_history) == 2

    record = final.review_history[0]
    assert record.action == "correct"
    assert record.status == "applied"
    assert record.revalidated is True
    assert record.validation_status == "validated"
    assert record.before["candidate_version"] == 0
    assert record.after["candidate_version"] == 1

    dropout = next(
        verdict
        for verdict in final.verdicts
        if verdict.parameter_name == "dropout_voltage"
    )
    candidate = dropout.candidates[0]
    assert candidate.candidate_version == 1
    assert candidate.review_status == "corrected"
    assert candidate.validation.status == "validated"
    # Same validator result, not a manually assigned validated status.
    revalidated = validator.validate_candidate(
        candidate.model_copy(update={"validation": None}),
        candidate_index=1,
        expected_parameter_name="dropout_voltage",
    )
    assert revalidated.status == "validated"

    input_verdict = next(
        verdict
        for verdict in final.verdicts
        if verdict.parameter_name == "input_voltage"
    )
    assert input_verdict.candidates[0].candidate_version == 0
    assert input_verdict.candidates[0].validation.status == "validated"
    assert final.summary.validated_records == 2


def test_approve_does_not_bypass_validator():
    graph, store, validator, state = _start("dropout_voltage")
    assert "__interrupt__" in state

    resumed = graph.invoke(
        Command(resume=_submission(action="approve")),
        config=_config(),
    )
    snapshot = graph.get_state(_config())
    assert "final_verdict" not in resumed
    assert snapshot.next == ("await_review",)
    assert snapshot.values["review_state"] == "awaiting_action"
    assert len(snapshot.values["review_batch"]) == 1
    assert snapshot.values["gate_result"].counts.review_required == 1
    assert snapshot.values["gate_result"].counts.commit_eligible == 0

    record = snapshot.values["review_history"][0]
    assert record.action == "approve"
    assert record.status == "revalidation_failed"
    assert record.revalidated is True
    assert record.validation_status == "invalid"

    candidate = snapshot.values["collected_verdicts"][0].candidates[0]
    assert candidate.candidate_version == 1
    assert candidate.review_status == "pending"
    assert candidate.validation.status == "invalid"
    assert candidate.validation.status != "validated"


def test_reject_preserves_other_validated_record():
    graph, store, validator, state = _start(
        "dropout_voltage",
        "input_voltage",
    )
    assert "__interrupt__" in state

    resumed = graph.invoke(
        Command(resume=_submission(action="reject")),
        config=_config(),
    )
    final = resumed["final_verdict"]
    assert final.status == "partially_succeeded"
    assert final.review_state == "settled"
    assert final.review_batch == []
    assert final.review_history[0].status == "applied"
    assert final.review_history[0].validation_status == "pending_review"
    assert final.gate_result is not None
    assert final.gate_result.counts.commit_eligible == 1
    assert final.gate_result.counts.rejected == 1

    dropout = next(
        verdict
        for verdict in final.verdicts
        if verdict.parameter_name == "dropout_voltage"
    )
    rejected = dropout.candidates[0]
    assert rejected.review_status == "rejected"
    assert rejected.candidate_version == 1
    assert dropout.summary.total == 0
    assert dropout.summary.validated == 0

    input_verdict = next(
        verdict
        for verdict in final.verdicts
        if verdict.parameter_name == "input_voltage"
    )
    assert input_verdict.task_status == "succeeded"
    assert input_verdict.candidates[0].candidate_version == 0
    assert input_verdict.candidates[0].validation.status == "validated"
    assert final.summary.validated_records == 1


def test_duplicate_action_id_is_idempotent():
    graph, store, validator, state = _start("dropout_voltage")
    assert "__interrupt__" in state
    submission = _submission(
        correction=ReviewCorrection(raw_value="1"),
    )

    resumed = graph.invoke(
        Command(resume=[submission, submission]),
        config=_config(),
    )
    final = resumed["final_verdict"]
    assert [record.status for record in final.review_history] == [
        "applied",
        "duplicate_action",
    ]
    assert final.review_history[1].reason_codes == [
        "REVIEW_DUPLICATE_ACTION"
    ]
    candidate = final.verdicts[0].candidates[0]
    assert candidate.candidate_version == 1
    assert candidate.review_status == "corrected"
    assert candidate.validation.status == "validated"
    assert final.review_generation == 1


def test_stale_candidate_version_does_not_change_record():
    graph, store, validator, state = _start("dropout_voltage")
    assert "__interrupt__" in state

    resumed = graph.invoke(
        Command(resume=_submission(
            candidate_version=1,
            correction=ReviewCorrection(raw_value="1"),
        )),
        config=_config(),
    )
    snapshot = graph.get_state(_config())
    assert "final_verdict" not in resumed
    assert snapshot.next == ("await_review",)
    assert snapshot.values["review_state"] == "awaiting_action"
    assert snapshot.values["review_history"][0].status == (
        "stale_version"
    )
    assert snapshot.values["review_history"][0].reason_codes == [
        "REVIEW_VERSION_CONFLICT"
    ]
    assert len(snapshot.values["review_batch"]) == 1
    candidate = snapshot.values["collected_verdicts"][0].candidates[0]
    assert candidate.candidate_version == 0
    assert candidate.review_status is None
    assert candidate.validation.status == "pending_review"
    assert resumed["trace"].count("review") == 1


def test_unknown_candidate_id_is_recorded_without_crashing():
    graph, store, validator, state = _start("dropout_voltage")
    assert "__interrupt__" in state

    resumed = graph.invoke(
        Command(resume=_submission(candidate_id="missing")),
        config=_config(),
    )
    snapshot = graph.get_state(_config())
    assert "final_verdict" not in resumed
    assert snapshot.next == ("await_review",)
    assert snapshot.values["review_history"][0].status == "not_found"
    assert snapshot.values["review_history"][0].reason_codes == [
        "REVIEW_TARGET_NOT_FOUND"
    ]
    assert snapshot.values["review_state"] == "awaiting_action"
    assert len(snapshot.values["review_batch"]) == 1
    assert (
        snapshot.values["collected_verdicts"][0]
        .candidates[0]
        .candidate_version
        == 0
    )


def test_empty_correction_keeps_candidate_pending():
    graph, store, validator, state = _start("dropout_voltage")
    assert "__interrupt__" in state

    resumed = graph.invoke(
        Command(resume=_submission(action="correct")),
        config=_config(),
    )
    snapshot = graph.get_state(_config())
    assert "final_verdict" not in resumed
    assert snapshot.next == ("await_review",)
    assert snapshot.values["review_history"][0].status == (
        "invalid_correction"
    )
    assert snapshot.values["review_history"][0].reason_codes == [
        "REVIEW_CORRECTION_EMPTY"
    ]
    assert snapshot.values["review_state"] == "awaiting_action"
    assert len(snapshot.values["review_batch"]) == 1
    candidate = snapshot.values["collected_verdicts"][0].candidates[0]
    assert candidate.candidate_version == 0
    assert candidate.review_status is None


def test_invalid_review_payload_waits_for_a_new_submission():
    graph, store, validator, state = _start("dropout_voltage")
    assert "__interrupt__" in state

    resumed = graph.invoke(
        Command(resume={"unexpected": "payload"}),
        config=_config(),
    )
    snapshot = graph.get_state(_config())
    assert "final_verdict" not in resumed
    assert snapshot.next == ("await_review",)
    assert snapshot.values["review_state"] == "awaiting_action"
    assert "REVIEW_SUBMISSION_INVALID" in snapshot.values["reason_codes"]
    assert len(snapshot.values["review_batch"]) == 1
    assert resumed["trace"].count("review") == 1


def test_approve_revalidates_valid_candidate_without_direct_assignment():
    store, validator = _artifacts()
    saver = InMemorySaver(serde=document_graph_serde())
    graph = build_document_graph(
        None,
        validator,
        parameter_runner=lambda task: _pending_verdict(
            task,
            store,
            raw_value="1",
        ),
        checkpointer=saver,
    )
    graph.invoke(
        initial_document_state(
            _request("dropout_voltage"),
            run_id=RUN_ID,
        ),
        config=_config(),
    )

    resumed = graph.invoke(
        Command(resume=_submission(action="approve")),
        config=_config(),
    )
    final = resumed["final_verdict"]
    assert final.status == "succeeded"
    assert final.review_state == "settled"
    record = final.review_history[0]
    assert record.status == "applied"
    assert record.revalidated is True
    assert record.validation_status == "validated"

    candidate = final.verdicts[0].candidates[0]
    assert candidate.candidate_version == 1
    assert candidate.review_status == "approved"
    assert candidate.validation.status == "validated"
    assert any(
        original.candidate_version == 0
        for original in final.verdicts[0].original_candidates
    )


def test_batch_submissions_settle_multiple_pending_records():
    store, validator = _artifacts()
    saver = InMemorySaver(serde=document_graph_serde())

    def runner(task):
        if task.parameter_name == "dropout_voltage":
            return _pending_verdict(task, store)
        return _pending_verdict(
            task,
            store,
            raw_value="4",
            candidate_id="c2",
            evidence_id="ev-t1-r1",
            parameter_name="input_voltage",
        )

    graph = build_document_graph(
        None,
        validator,
        parameter_runner=runner,
        checkpointer=saver,
    )
    graph.invoke(
        initial_document_state(
            _request("dropout_voltage", "input_voltage"),
            run_id=RUN_ID,
        ),
        config=_config(),
    )
    snapshot = graph.get_state(_config())
    assert snapshot.next == ("await_review",)
    assert len(snapshot.values["review_batch"]) == 2

    resumed = graph.invoke(
        Command(resume=[
            _submission(
                action_id="action-c1",
                candidate_id="c1",
                correction=ReviewCorrection(raw_value="1"),
            ),
            _submission(
                action_id="action-c2",
                candidate_id="c2",
                correction=ReviewCorrection(raw_value="5"),
            ),
        ]),
        config=_config(),
    )
    final = resumed["final_verdict"]
    assert final.status == "succeeded"
    assert final.review_state == "settled"
    assert final.review_batch == []
    assert final.review_generation == 1
    assert [record.status for record in final.review_history] == [
        "applied",
        "applied",
    ]
    assert [
        record.validation_status for record in final.review_history
    ] == ["validated", "validated"]
    assert all(
        verdict.candidates[0].validation.status == "validated"
        for verdict in final.verdicts
    )


def test_failed_correction_requires_new_submission_round():
    graph, store, validator, state = _start("dropout_voltage")
    assert "__interrupt__" in state

    # First round: a correction that still fails validation.
    graph.invoke(
        Command(resume=_submission(
            action_id="round-1",
            correction=ReviewCorrection(raw_value="9"),
        )),
        config=_config(),
    )
    snapshot = graph.get_state(_config())
    assert snapshot.next == ("await_review",)
    assert snapshot.values["review_state"] == "awaiting_action"
    assert len(snapshot.values["review_batch"]) == 1
    first_record = snapshot.values["review_history"][0]
    assert first_record.action_id == "round-1"
    assert first_record.status == "revalidation_failed"
    candidate = snapshot.values["collected_verdicts"][0].candidates[0]
    assert candidate.candidate_version == 1
    assert candidate.review_status == "pending"
    assert candidate.validation.status == "invalid"

    # Second round: only a new ReviewSubmission starts review again.
    resumed = graph.invoke(
        Command(resume=_submission(
            action_id="round-2",
            candidate_version=1,
            correction=ReviewCorrection(raw_value="1"),
        )),
        config=_config(),
    )
    final = resumed["final_verdict"]
    assert final.status == "succeeded"
    assert final.review_state == "settled"
    assert final.review_generation == 2
    assert final.gate_result is not None
    assert final.gate_result.counts.commit_eligible == 1
    assert len(final.gate_history) == 3
    assert [record.action_id for record in final.review_history] == [
        "round-1",
        "round-2",
    ]
    assert [record.status for record in final.review_history] == [
        "revalidation_failed",
        "applied",
    ]
    candidate = final.verdicts[0].candidates[0]
    assert candidate.candidate_version == 2
    assert candidate.review_status == "corrected"
    assert candidate.validation.status == "validated"


def test_remaining_pending_waits_for_a_new_round():
    store, validator = _artifacts()
    saver = InMemorySaver(serde=document_graph_serde())

    def runner(task):
        if task.parameter_name == "dropout_voltage":
            return _pending_verdict(task, store)
        return _pending_verdict(
            task,
            store,
            raw_value="4",
            candidate_id="c2",
            evidence_id="ev-t1-r1",
            parameter_name="input_voltage",
        )

    graph = build_document_graph(
        None,
        validator,
        parameter_runner=runner,
        checkpointer=saver,
    )
    graph.invoke(
        initial_document_state(
            _request("dropout_voltage", "input_voltage"),
            run_id=RUN_ID,
        ),
        config=_config(),
    )
    assert graph.get_state(_config()).next == ("await_review",)

    # Round 1 resolves only dropout. input_voltage remains pending.
    first = graph.invoke(
        Command(resume=_submission(
            action_id="round-1",
            candidate_id="c1",
            correction=ReviewCorrection(raw_value="1"),
        )),
        config=_config(),
    )
    snapshot = graph.get_state(_config())
    assert "final_verdict" not in first
    assert snapshot.next == ("await_review",)
    assert snapshot.values["review_state"] == "awaiting_action"
    assert [item.candidate_id for item in snapshot.values["review_batch"]] == [
        "c2"
    ]
    assert snapshot.values["review_generation"] == 1
    assert snapshot.values["gate_result"].counts.commit_eligible == 1
    assert snapshot.values["gate_result"].counts.review_required == 1

    # Round 2 requires a new ReviewSubmission.
    second = graph.invoke(
        Command(resume=_submission(
            action_id="round-2",
            candidate_id="c2",
            correction=ReviewCorrection(raw_value="5"),
        )),
        config=_config(),
    )
    final = second["final_verdict"]
    assert final.status == "succeeded"
    assert final.review_state == "settled"
    assert final.review_generation == 2
    assert final.review_batch == []
    assert final.gate_result is not None
    assert final.gate_result.counts.commit_eligible == 2
    assert [record.action_id for record in final.review_history] == [
        "round-1",
        "round-2",
    ]
    assert all(
        verdict.candidates[0].validation.status == "validated"
        for verdict in final.verdicts
    )
