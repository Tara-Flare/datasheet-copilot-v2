"""Cross-process probe for RunService resume tests.

This is a test helper, not a production CLI. It only resumes an existing
checkpoint in a fresh Python process.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace


PROJECT_ROOT = Path(__file__).resolve().parents[3]
FIXTURE_ROOT = Path(os.environ.get("V2_FIXTURE_ROOT", PROJECT_ROOT))
BACKEND_ROOT = PROJECT_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.parsing.document_index import build_index_and_evidence  # noqa: E402
from app.services.run_service import RunConfig, RunService  # noqa: E402


TPS7A02_PDF = FIXTURE_ROOT / "data/samples/TPS7A02.pdf"
TPS7A02_RAW = FIXTURE_ROOT / "data/outputs/TPS7A02.raw_structure.v1.json"
DOCLING_CACHE = Path(os.environ.get(
    "V2_DOCLING_CACHE_PATH",
    FIXTURE_ROOT
    / "data/cache/docling"
    / "ed213c153f1db84762558fcac2ff9752e322151a1d44672cf554988b860cebc8_ed052c50f04757b3693fd3df7e5f7c9df6d0692512c6c93cd1031234e930e6d5.json",
))
RUN_ID = "run-service-cross-process"


def load_artifacts():
    if not DOCLING_CACHE.is_file():
        raise RuntimeError("missing docling cache")
    raw_structure = json.loads(
        TPS7A02_RAW.read_text(encoding="utf-8")
    )
    tables = json.loads(
        DOCLING_CACHE.read_text(encoding="utf-8")
    )["tables"]
    return build_index_and_evidence(
        TPS7A02_PDF,
        tables=tables,
        raw_structure=raw_structure,
    )


def main() -> None:
    mode = sys.argv[1]
    workdir = Path(sys.argv[2])
    config = RunConfig(
        business_db_path=workdir / "business.sqlite",
        checkpoint_db_path=workdir / "checkpoints.sqlite",
        export_output_dir=workdir / "exports",
        model="offline-fake",
    )

    if mode == "resume":
        index, store = load_artifacts()
        service = RunService(
            index,
            store,
            config,
            client=SimpleNamespace(),
        )
    elif mode == "pdf_resume":
        cache_dir = Path(sys.argv[3])
        pdf_path = TPS7A02_PDF
        config = RunConfig(
            business_db_path=workdir / "business.sqlite",
            checkpoint_db_path=workdir / "checkpoints.sqlite",
            export_output_dir=workdir / "exports",
            pdf_cache_dir=cache_dir,
            model="offline-fake",
        )
        service = RunService.from_pdf(
            pdf_path,
            config,
            client=SimpleNamespace(),
        )
    else:
        raise SystemExit(f"unknown mode: {mode}")

    try:
        status = service.resume_run(RUN_ID)
        final = status.verdict
        commit = final.commit_result if final is not None else None
        export = final.export_result if final is not None else None
        ingest = service.pdf_ingest
        budget = status.budget_summary
        payload = {
            "run_id": status.run_id,
            "exists": status.exists,
            "status": status.status,
            "outcome": status.outcome,
            "records": len(
                service.repository.list_records(
                    service.document_index.document_id
                )
            ) if service.repository is not None else 0,
            "committed_count": (
                commit.committed_count if commit is not None else 0
            ),
            "export_status": (
                export.status if export is not None else None
            ),
            "export_files": (
                sorted(export.files) if export is not None else []
            ),
            "cache_status": (
                ingest.cache_status if ingest is not None else None
            ),
            "cache_hit": (
                ingest.cache_hit if ingest is not None else None
            ),
            "parse_elapsed_ms": (
                ingest.parse_elapsed_ms if ingest is not None else None
            ),
            "budget_model_requests": (
                budget.model_requests if budget is not None else None
            ),
            "budget_tool_calls": (
                budget.tool_calls if budget is not None else None
            ),
            "budget_tokens": (
                budget.tokens if budget is not None else None
            ),
        }
    finally:
        service.close()

    print(json.dumps(payload, ensure_ascii=False))


if __name__ == "__main__":
    main()
