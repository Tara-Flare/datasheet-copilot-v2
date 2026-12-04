"""Unified Run Service for the V2 Document Graph.

The service owns only orchestration and resource lifecycle. It reuses the
existing DocumentIndex/EvidenceStore, Skill, Agent, Tool Registry, V2Validator,
Parameter Graph, Document Graph, CommitService and ExportService. It does not
duplicate extraction, validation, gate or persistence rules.
"""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from app.agents.datasheet_extraction_agent import (
    AgentConfig,
    DatasheetExtractionAgent,
)
from app.agents.document_graph import (
    build_document_graph,
    run_document_state,
)
from app.agents.parameter_graph import run_parameter_task
from app.agents.review import normalize_review_submissions
from app.budget.manager import (
    BudgetAlreadyExistsError,
    BudgetError,
    BudgetManager,
    SQLiteBudgetStore,
)
from app.budget.retry import RetryPolicy
from app.checkpoint.serde import document_graph_serde
from app.export.export_service import ExportService
from app.parsing.pdf_ingest import (
    PdfIngestError,
    PdfIngestResult,
    PdfIngestService,
)
from app.repository.commit_service import CommitService
from app.repository.sqlite_repository import SQLiteRepository
from app.schemas.budget import BudgetLimits
from app.schemas.document import DocumentIndex
from app.schemas.document_workflow import DocumentRequest
from app.schemas.parameter_workflow import ParameterTask, ParameterVerdict
from app.schemas.run import RunStatus
from app.skills.loader import get_ldo_skill
from app.skills.schema import SkillManifest, SkillVersionMismatchError
from app.skills.versioning import plan_skill_mismatch
from app.tools.datasheet import DatasheetTools
from app.validation.v2_validator import V2Validator


ParameterRunner = Callable[[ParameterTask], ParameterVerdict]


class RunServiceError(RuntimeError):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail or code


class RunConfigurationError(RunServiceError):
    """The service cannot be assembled from the supplied configuration."""


class RunAlreadyExistsError(RunServiceError):
    """The run id already has checkpoint state and must be resumed."""


class RunNotFoundError(RunServiceError):
    """No checkpoint state exists for the requested run id."""


class RunResumeError(RunServiceError):
    """The checkpoint cannot be resumed against the current inputs."""


class RunReviewError(RunServiceError):
    """A review submission is not valid for the current run state."""


class RunServiceClosedError(RunServiceError):
    """The service has already released its owned resources."""


@dataclass(frozen=True)
class RunConfig:
    """Static configuration for one RunService instance."""

    business_db_path: str | Path | None = None
    checkpoint_db_path: str | Path | None = None
    export_output_dir: str | Path | None = None
    export_formats: tuple[str, ...] = ("csv", "json")
    export_dry_run: bool = False
    pdf_cache_dir: str | Path | None = None
    model: str | None = None
    agent_config: AgentConfig = field(default_factory=AgentConfig)
    budget_limits: BudgetLimits = field(default_factory=BudgetLimits)
    budget_store_path: str | Path | None = None
    retry_policy: RetryPolicy = field(
        default_factory=lambda: RetryPolicy(max_retries=2)
    )
    interrupt_before: tuple[str, ...] | None = None
    interrupt_after: tuple[str, ...] | None = None


@dataclass(frozen=True)
class _Runtime:
    tools: DatasheetTools | None
    validator: V2Validator
    agent: DatasheetExtractionAgent | None
    parameter_runner: ParameterRunner
    budget: BudgetManager | None


class RunService:
    """Assemble and drive one document-level V2 run.

    Required formal-run components are resolved lazily so ``get_run_status``
    can inspect an existing checkpoint without needing an LLM client. Missing
    components fail with a typed ``RunConfigurationError`` before execution.
    """

    def __init__(
        self,
        document_index: DocumentIndex | None = None,
        evidence_store=None,
        config: RunConfig | None = None,
        *,
        pdf_path: str | Path | None = None,
        pdf_cache_dir: str | Path | None = None,
        pdf_ingest_service: PdfIngestService | None = None,
        client: Any | None = None,
        skill: SkillManifest | None = None,
        tools: DatasheetTools | None = None,
        validator: V2Validator | None = None,
        agent: DatasheetExtractionAgent | None = None,
        repository: SQLiteRepository | None = None,
        commit_service: CommitService | None = None,
        export_service: ExportService | None = None,
        checkpointer: Any | None = None,
        checkpointer_factory: Callable[[Path], Any] | None = None,
        parameter_runner: ParameterRunner | None = None,
        budget_manager: BudgetManager | None = None,
        budget_store: SQLiteBudgetStore | None = None,
        budget_limits: BudgetLimits | None = None,
        retry_policy: RetryPolicy | None = None,
    ):
        self.config = config or RunConfig()
        self.pdf_ingest: PdfIngestResult | None = None

        if pdf_path is not None:
            if document_index is not None or evidence_store is not None:
                raise RunConfigurationError(
                    "RUN_PDF_INPUT_CONFLICT",
                    "pass either pdf_path or an existing index/store",
                )
            ingestor = pdf_ingest_service or PdfIngestService(
                cache_dir=(
                    pdf_cache_dir
                    if pdf_cache_dir is not None
                    else self.config.pdf_cache_dir
                )
            )
            try:
                self.pdf_ingest = ingestor.ingest(pdf_path)
            except PdfIngestError as exc:
                raise RunConfigurationError(
                    exc.code,
                    exc.detail,
                ) from exc
            document_index = self.pdf_ingest.index
            evidence_store = self.pdf_ingest.evidence_store

        if document_index is None:
            raise RunConfigurationError(
                "RUN_DOCUMENT_INDEX_MISSING",
                "document_index or pdf_path is required",
            )
        if evidence_store is None:
            raise RunConfigurationError(
                "RUN_EVIDENCE_STORE_MISSING",
                "evidence_store is required when index is injected",
            )

        store_index = getattr(evidence_store, "document_index", None)
        if (
            store_index is not None
            and store_index.document_id != document_index.document_id
        ):
            raise RunConfigurationError(
                "RUN_EVIDENCE_DOCUMENT_MISMATCH",
                "DocumentIndex and EvidenceStore do not share a document",
            )

        self.document_index = document_index
        self.evidence_store = evidence_store
        self._client = client
        self._skill = skill
        self._tools = tools
        self._validator = validator
        self._agent = agent
        self._repository = repository
        self._commit_service = commit_service
        self._export_service = export_service
        self._checkpointer = checkpointer
        self._checkpointer_factory = checkpointer_factory
        self._parameter_runner = parameter_runner
        self._budget_manager = budget_manager
        self._budget_store = budget_store
        self._budget_limits = budget_limits
        self._retry_policy = retry_policy
        self._runtime_run_id: str | None = None
        self._runtime: _Runtime | None = None
        self._checkpointer_conn = None
        self._checkpointer_close: Callable[[], Any] | None = None
        self._closed = False

    @classmethod
    def from_pdf(
        cls,
        pdf_path: str | Path,
        config: RunConfig | None = None,
        **kwargs,
    ) -> "RunService":
        """Build a RunService directly from a real PDF."""

        return cls(
            config=config,
            pdf_path=pdf_path,
            **kwargs,
        )

    # ------------------------------------------------------------------
    # Public properties
    # ------------------------------------------------------------------

    @property
    def skill(self) -> SkillManifest:
        return self._ensure_skill()

    @property
    def validator(self) -> V2Validator:
        return self._ensure_validator()

    @property
    def repository(self):
        return self._ensure_backend()[0]

    @property
    def commit_service(self):
        return self._ensure_backend()[1]

    @property
    def export_service(self):
        return self._ensure_backend()[2]

    @property
    def checkpointer(self):
        return self._ensure_checkpointer()

    @property
    def budget_manager(self):
        return self._budget_manager

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def close(self) -> None:
        """Release resources owned by this service. Safe to call twice."""

        if self._closed:
            return
        self._closed = True
        if self._checkpointer_close is not None:
            self._checkpointer_close()
            self._checkpointer_close = None
        if self._checkpointer_conn is not None:
            self._checkpointer_conn.close()
            self._checkpointer_conn = None

    def __enter__(self) -> "RunService":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Public run entry points
    # ------------------------------------------------------------------

    def start_run(self, request: DocumentRequest) -> RunStatus:
        """Start a new run. Existing run ids are never replayed as new work."""

        self._ensure_open()
        request = self._resolve_request(request)
        _, commit_service, export_service = self._ensure_backend()
        checkpointer = self._ensure_checkpointer()
        run_id = request.run_id or ""
        document_id = request.document_id or self.document_index.document_id
        resolved = request.model_copy(update={
            "run_id": run_id,
            "document_id": document_id,
        })
        snapshot = self._status_graph(checkpointer).get_state(
            self._thread_config(run_id)
        )
        if snapshot.values:
            raise RunAlreadyExistsError(
                "RUN_ALREADY_EXISTS",
                f"run_id={run_id} already has checkpoint state; "
                "use resume_run",
            )

        runtime = self._ensure_runtime(run_id, resume=False)
        try:
            run_document_state(
                runtime.agent,
                runtime.validator,
                resolved,
                tools=runtime.tools,
                parameter_runner=runtime.parameter_runner,
                commit_service=commit_service,
                export_service=export_service,
                checkpointer=checkpointer,
                run_id=run_id,
                interrupt_before=self._interrupt_before(),
                interrupt_after=self._interrupt_after(),
                budget=runtime.budget,
            )
        except SkillVersionMismatchError as exc:
            raise RunConfigurationError(
                "RUN_SKILL_VERSION_MISMATCH",
                str(exc),
            ) from exc

        return self.get_run_status(run_id)

    def get_run_status(self, run_id: str) -> RunStatus:
        """Return the persisted status for a run id, or ``exists=False``."""

        self._ensure_open()
        run_id = self._require_run_id(run_id)
        validator = self._ensure_validator()
        checkpointer = self._ensure_checkpointer()
        graph = build_document_graph(
            None,
            validator,
            parameter_runner=self._unused_runner,
            checkpointer=checkpointer,
        )
        snapshot = graph.get_state(self._thread_config(run_id))
        if not snapshot.values:
            return RunStatus(run_id=run_id, exists=False)
        return self._status_from_values(
            run_id,
            snapshot.values,
            list(snapshot.next),
        )

    def resume_run(
        self,
        run_id: str,
        resume_value: Any | None = None,
    ) -> RunStatus:
        """Resume a persisted run after a crash, interrupt or review."""

        self._ensure_open()
        run_id = self._require_run_id(run_id)
        _, commit_service, export_service = self._ensure_backend()
        checkpointer = self._ensure_checkpointer()
        config = self._thread_config(run_id)
        snapshot = self._status_graph(checkpointer).get_state(config)
        if not snapshot.values:
            raise RunNotFoundError(
                "RUN_NOT_FOUND",
                f"run_id={run_id}",
            )

        self._validate_resume(run_id, snapshot.values)

        final_verdict = snapshot.values.get("final_verdict")
        if not snapshot.next and final_verdict is not None:
            return self._status_from_values(
                run_id,
                snapshot.values,
                [],
            )

        awaiting_review = (
            "await_review" in snapshot.next
            or snapshot.values.get("review_state") == "awaiting_action"
        )
        if resume_value is None and awaiting_review:
            raise RunReviewError(
                "RUN_REVIEW_REQUIRED",
                f"run_id={run_id} needs submit_review",
            )

        runtime = self._ensure_runtime(run_id, resume=True)
        document_id = (
            snapshot.values.get("document_id")
            or self.document_index.document_id
        )
        request = DocumentRequest(
            run_id=run_id,
            document_id=document_id,
        )
        try:
            run_document_state(
                runtime.agent,
                runtime.validator,
                request,
                tools=runtime.tools,
                parameter_runner=runtime.parameter_runner,
                commit_service=commit_service,
                export_service=export_service,
                checkpointer=checkpointer,
                resume=resume_value is None,
                resume_value=resume_value,
                run_id=run_id,
                interrupt_before=self._interrupt_before(),
                interrupt_after=self._interrupt_after(),
                budget=runtime.budget,
            )
        except SkillVersionMismatchError as exc:
            raise RunResumeError(
                "RUN_SKILL_VERSION_MISMATCH",
                str(exc),
            ) from exc

        return self.get_run_status(run_id)

    def submit_review(
        self,
        run_id: str,
        submission: Any,
    ) -> RunStatus:
        """Submit one or more review actions and resume the run."""

        status = self.get_run_status(run_id)
        if not status.exists:
            raise RunNotFoundError("RUN_NOT_FOUND", f"run_id={run_id}")
        if (
            status.review_state != "awaiting_action"
            or not status.review_batch
        ):
            raise RunReviewError(
                "RUN_NOT_AWAITING_REVIEW",
                f"run_id={run_id} review_state={status.review_state}",
            )
        try:
            submissions = normalize_review_submissions(submission)
        except Exception as exc:  # noqa: BLE001 - input boundary
            raise RunReviewError(
                "REVIEW_SUBMISSION_INVALID",
                str(exc),
            ) from exc
        if not submissions:
            raise RunReviewError(
                "REVIEW_SUBMISSION_INVALID",
                "submission list is empty",
            )
        return self.resume_run(run_id, resume_value=submissions)

    # ------------------------------------------------------------------
    # Assembly
    # ------------------------------------------------------------------

    def _ensure_open(self) -> None:
        if self._closed:
            raise RunServiceClosedError(
                "RUN_SERVICE_CLOSED",
                "RunService.close() has already been called",
            )

    def _ensure_skill(self) -> SkillManifest:
        if self._skill is None:
            self._skill = get_ldo_skill()
        return self._skill

    def _ensure_validator(self) -> V2Validator:
        if self._validator is None:
            self._validator = V2Validator(
                self.document_index,
                self.evidence_store,
                skill=self._ensure_skill(),
            )
        return self._validator

    def _ensure_runtime(
        self,
        run_id: str,
        *,
        resume: bool,
    ) -> _Runtime:
        if self._runtime is not None:
            if self._runtime_run_id != run_id:
                raise RunConfigurationError(
                    "RUN_SERVICE_SINGLE_RUN",
                    "one RunService instance can drive only one run_id",
                )
            return self._runtime

        skill = self._ensure_skill()
        budget = self._ensure_budget(run_id, resume=resume)
        agent = self._agent
        tools = self._tools
        if tools is None and agent is not None:
            tools = getattr(agent, "tools", None)
        if tools is None:
            tools = DatasheetTools(
                self.document_index,
                self.evidence_store,
            )

        validator = self._validator
        if validator is None and agent is not None:
            validator = getattr(agent, "validator", None)
        if validator is None:
            validator = V2Validator(
                self.document_index,
                self.evidence_store,
                skill=skill,
            )
            self._validator = validator

        retry_policy = (
            self._retry_policy
            if self._retry_policy is not None
            else self.config.retry_policy
        )
        runner = self._parameter_runner
        if runner is None:
            if agent is None:
                if self._client is None:
                    raise RunConfigurationError(
                        "RUN_CLIENT_MISSING",
                        "client or agent or parameter_runner is required",
                    )
                if not self.config.model:
                    raise RunConfigurationError(
                        "RUN_MODEL_MISSING",
                        "model is required when the service builds an agent",
                    )
                agent = DatasheetExtractionAgent(
                    self._client,
                    tools,
                    model=self.config.model,
                    config=self.config.agent_config,
                    skill=skill,
                    budget=budget,
                    retry_policy=retry_policy,
                )
                self._agent = agent
            else:
                agent.budget = budget
                agent.retry_policy = retry_policy
                executor = getattr(agent, "executor", None)
                if executor is not None:
                    executor.budget = budget
                    executor.budget_scope = "extraction"

            def runner(task: ParameterTask) -> ParameterVerdict:
                return run_parameter_task(
                    agent,
                    validator,
                    task,
                    tools=tools,
                    budget=budget,
                )

        runtime = _Runtime(
            tools=tools,
            validator=validator,
            agent=agent,
            parameter_runner=runner,
            budget=budget,
        )
        self._runtime = runtime
        self._runtime_run_id = run_id
        return runtime

    def _status_graph(self, checkpointer):
        return build_document_graph(
            None,
            self._ensure_validator(),
            parameter_runner=self._unused_runner,
            checkpointer=checkpointer,
        )

    def _ensure_budget(
        self,
        run_id: str,
        *,
        resume: bool,
    ) -> BudgetManager:
        if self._budget_manager is not None:
            if self._budget_manager.run_id != run_id:
                raise RunConfigurationError(
                    "RUN_BUDGET_RUN_MISMATCH",
                    "budget manager belongs to another run",
                )
            return self._budget_manager

        limits = self._budget_limits or self.config.budget_limits
        store = self._budget_store
        if store is None and self.config.budget_store_path is not None:
            store = SQLiteBudgetStore(self.config.budget_store_path)
        if store is None and self.config.checkpoint_db_path is not None:
            checkpoint_path = Path(self.config.checkpoint_db_path)
            store = SQLiteBudgetStore(
                checkpoint_path.with_name(
                    f"{checkpoint_path.stem}.budget.sqlite"
                )
            )
        try:
            self._budget_manager = BudgetManager(
                run_id,
                limits=limits,
                store=store,
                resume=resume,
            )
        except BudgetAlreadyExistsError as exc:
            raise RunAlreadyExistsError(
                "RUN_ALREADY_EXISTS",
                str(exc),
            ) from exc
        except BudgetError as exc:
            raise RunConfigurationError(
                "RUN_BUDGET_ERROR",
                str(exc),
            ) from exc
        return self._budget_manager

    def _ensure_backend(self):
        repository = self._repository
        commit_service = self._commit_service
        export_service = self._export_service

        if repository is None:
            repository = getattr(commit_service, "repository", None)

        if repository is None and (
            commit_service is None or export_service is None
        ):
            path = self.config.business_db_path
            if path is None:
                raise RunConfigurationError(
                    "RUN_REPOSITORY_MISSING",
                    "business_db_path or repository is required",
                )
            repository = SQLiteRepository(path)
            repository.initialize()
            self._repository = repository

        if commit_service is None:
            if repository is None:
                raise RunConfigurationError(
                    "RUN_COMMIT_SERVICE_MISSING",
                    "commit_service or repository is required",
                )
            commit_service = CommitService(repository)
            self._commit_service = commit_service

        if export_service is None:
            if repository is None:
                raise RunConfigurationError(
                    "RUN_EXPORT_REPOSITORY_MISSING",
                    "export requires a repository",
                )
            if self.config.export_output_dir is None:
                raise RunConfigurationError(
                    "RUN_EXPORT_DIR_MISSING",
                    "export_output_dir or export_service is required",
                )
            export_service = ExportService(
                repository,
                self.config.export_output_dir,
                dry_run=self.config.export_dry_run,
                formats=self.config.export_formats,
            )
            self._export_service = export_service

        return repository, commit_service, export_service

    def _ensure_checkpointer(self):
        if self._checkpointer is not None:
            return self._checkpointer

        path = self.config.checkpoint_db_path
        if self._checkpointer_factory is not None:
            if path is None:
                raise RunConfigurationError(
                    "RUN_CHECKPOINT_PATH_MISSING",
                    "checkpoint_db_path is required for a factory",
                )
            produced = self._checkpointer_factory(Path(path))
            if isinstance(produced, tuple):
                self._checkpointer = produced[0]
                self._checkpointer_close = produced[1]
            else:
                self._checkpointer = produced
            return self._checkpointer

        if path is None:
            raise RunConfigurationError(
                "RUN_CHECKPOINT_PATH_MISSING",
                "checkpoint_db_path or checkpointer is required",
            )
        try:
            from langgraph.checkpoint.sqlite import SqliteSaver
        except ImportError as exc:
            raise RunConfigurationError(
                "RUN_CHECKPOINTER_UNAVAILABLE",
                "langgraph-checkpoint-sqlite is not installed",
            ) from exc

        checkpoint_path = Path(path)
        checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            str(checkpoint_path),
            check_same_thread=False,
        )
        self._checkpointer_conn = conn
        self._checkpointer = SqliteSaver(
            conn,
            serde=document_graph_serde(),
        )
        return self._checkpointer

    def _build_graph(
        self,
        runtime: _Runtime,
        checkpointer,
        commit_service,
        export_service,
    ):
        return build_document_graph(
            runtime.agent,
            runtime.validator,
            tools=runtime.tools,
            parameter_runner=runtime.parameter_runner,
            commit_service=commit_service,
            export_service=export_service,
            checkpointer=checkpointer,
            interrupt_before=self._interrupt_before(),
            interrupt_after=self._interrupt_after(),
        )

    # ------------------------------------------------------------------
    # Validation helpers
    # ------------------------------------------------------------------

    def _resolve_request(
        self,
        request: DocumentRequest,
    ) -> DocumentRequest:
        if not isinstance(request, DocumentRequest):
            request = DocumentRequest.model_validate(request)
        document_id = request.document_id or self.document_index.document_id
        if document_id != self.document_index.document_id:
            raise RunConfigurationError(
                "RUN_DOCUMENT_MISMATCH",
                (
                    f"request document_id={document_id}, "
                    f"index document_id={self.document_index.document_id}"
                ),
            )
        run_id = (request.run_id or "").strip() or uuid.uuid4().hex
        return request.model_copy(update={
            "run_id": run_id,
            "document_id": document_id,
        })

    def _validate_resume(self, run_id: str, values) -> None:
        plan = values.get("plan")
        final_verdict = values.get("final_verdict")
        if plan is None and final_verdict is not None:
            plan = getattr(final_verdict, "plan", None)

        request_value = values.get("request")
        if isinstance(request_value, dict):
            request_document_id = request_value.get("document_id")
        else:
            request_document_id = getattr(
                request_value,
                "document_id",
                None,
            )
        plan_document_id = getattr(plan, "document_id", None)
        checkpoint_document_id = (
            values.get("document_id")
            or plan_document_id
            or request_document_id
        )
        if (
            checkpoint_document_id
            and checkpoint_document_id != self.document_index.document_id
        ):
            raise RunResumeError(
                "RUN_DOCUMENT_MISMATCH",
                (
                    f"run_id={run_id} checkpoint document_id="
                    f"{checkpoint_document_id}, index document_id="
                    f"{self.document_index.document_id}"
                ),
            )

        context = values.get("context") or {}
        checkpoint_source = context.get("source_hash")
        if (
            checkpoint_source
            and checkpoint_source != self.document_index.source_hash
        ):
            raise RunResumeError(
                "RUN_SOURCE_MISMATCH",
                (
                    f"run_id={run_id} checkpoint source_hash="
                    f"{checkpoint_source}, index source_hash="
                    f"{self.document_index.source_hash}"
                ),
            )
        checkpoint_pdf = context.get("pdf_sha256")
        if (
            checkpoint_pdf
            and checkpoint_pdf != self.document_index.pdf_sha256
        ):
            raise RunResumeError(
                "RUN_SOURCE_MISMATCH",
                (
                    f"run_id={run_id} checkpoint pdf_sha256="
                    f"{checkpoint_pdf}, index pdf_sha256="
                    f"{self.document_index.pdf_sha256}"
                ),
            )

        checkpoint_ingest = context.get("pdf_ingest_version")
        current_ingest = getattr(
            self.document_index,
            "pdf_ingest_version",
            None,
        )
        if checkpoint_ingest and checkpoint_ingest != current_ingest:
            raise RunResumeError(
                "RUN_PARSE_VERSION_MISMATCH",
                (
                    f"run_id={run_id} checkpoint ingest_version="
                    f"{checkpoint_ingest}, index ingest_version="
                    f"{current_ingest}"
                ),
            )

        checkpoint_parse_config = context.get("pdf_parse_config")
        current_parse_config = getattr(
            self.document_index,
            "pdf_parse_config",
            None,
        )
        if (
            checkpoint_parse_config
            and checkpoint_parse_config != current_parse_config
        ):
            raise RunResumeError(
                "RUN_PARSE_CONFIG_MISMATCH",
                (
                    f"run_id={run_id} parse_config changed for the "
                    "same PDF source"
                ),
            )

        mismatch = plan_skill_mismatch(
            {"plan": plan},
            self._ensure_skill(),
        )
        if mismatch is not None:
            raise RunResumeError(
                "RUN_SKILL_VERSION_MISMATCH",
                str(mismatch),
            )

    def _status_from_values(
        self,
        run_id: str,
        values,
        next_nodes: list[str],
    ) -> RunStatus:
        plan = values.get("plan")
        final = values.get("final_verdict")
        plan = plan or getattr(final, "plan", None)
        review_batch = (
            list(final.review_batch)
            if final is not None
            else list(values.get("review_batch") or [])
        )
        summary = (
            final.summary
            if final is not None
            else values.get("summary")
        )
        budget_summary = (
            final.budget_summary
            if final is not None
            else values.get("budget_summary")
        )
        if (
            budget_summary is None
            and self._budget_manager is not None
            and self._budget_manager.run_id == run_id
        ):
            budget_summary = self._budget_manager.summary()
        document_id = (
            values.get("document_id")
            or getattr(plan, "document_id", None)
            or getattr(final, "document_id", None)
        )
        skill_id = getattr(plan, "skill_id", None)
        skill_version = getattr(plan, "skill_version", None)
        if final is not None:
            status = final.status
            outcome = final.outcome
            review_state = final.review_state
            reason_codes = list(final.reason_codes)
        else:
            status = str(values.get("status") or "running")
            outcome = values.get("outcome")
            review_state = str(
                values.get("review_state") or "none"
            )
            reason_codes = list(values.get("reason_codes") or [])

        return RunStatus(
            run_id=run_id,
            exists=True,
            document_id=document_id,
            skill_id=skill_id,
            skill_version=skill_version,
            status=status,
            outcome=outcome,
            review_state=review_state,
            review_required=bool(review_batch),
            review_batch=review_batch,
            next_nodes=next_nodes,
            reason_codes=reason_codes,
            summary=summary,
            budget_summary=budget_summary,
            verdict=final,
        )

    def _thread_config(self, run_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": run_id}}

    def _interrupt_before(self):
        if self.config.interrupt_before is None:
            return None
        return list(self.config.interrupt_before)

    def _interrupt_after(self):
        if self.config.interrupt_after is None:
            return None
        return list(self.config.interrupt_after)

    @staticmethod
    def _require_run_id(run_id: str) -> str:
        value = str(run_id or "").strip()
        if not value:
            raise RunConfigurationError(
                "RUN_ID_MISSING",
                "run_id is required",
            )
        return value

    def _unused_runner(self, task: ParameterTask) -> ParameterVerdict:
        raise RunConfigurationError(
            "RUN_AGENT_MISSING",
            "status inspection must not execute a parameter task",
        )
