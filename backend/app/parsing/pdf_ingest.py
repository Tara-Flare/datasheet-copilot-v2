"""PDF-to-DocumentIndex ingestion with content-addressed caching.

This module reuses the existing PyMuPDF/PDFParser, Docling TableParser,
raw table structure and DocumentIndex/EvidenceStore builders. It does not
implement a second parsing algorithm.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal

from app.parsing.document_index import build_index_and_evidence
from app.parsing.docling_env import configure_docling_environment
from app.parsing.raw_structure import (
    RAW_STRUCTURE_VERSION,
    parse_config_from_options,
)


PDF_INGEST_CACHE_VERSION = "pdf-ingest/v1"
PDF_INGEST_PIPELINE_VERSION = "table-parser-raw/v1"
PDF_MAGIC = b"%PDF-"

CacheStatus = Literal["disabled", "miss", "hit", "invalidated"]


class PdfIngestError(RuntimeError):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail or code


@dataclass(frozen=True)
class PdfIngestResult:
    pdf_path: str
    pdf_sha256: str
    cache_key: str | None
    cache_status: CacheStatus
    cache_invalidation_reason: str | None
    cache_hit: bool
    parse_elapsed_ms: float
    total_elapsed_ms: float
    parse_config: dict[str, Any]
    index: Any
    evidence_store: Any


class _PdfIngestCache:
    def __init__(self, cache_dir: str | Path):
        self.cache_dir = Path(cache_dir)

    def path_for(self, key: str) -> Path:
        return self.cache_dir / key

    def exists(self, key: str) -> bool:
        return self.path_for(key).is_file()

    def load(self, key: str) -> Any | None:
        path = self.path_for(key)
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def save(self, key: str, payload: dict[str, Any]) -> None:
        path = self.path_for(key)
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(
                json.dumps(
                    payload,
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                encoding="utf-8",
            )
            tmp.replace(path)
        except OSError:
            # Cache failure must not break a successful parse.
            pass


class PdfIngestService:
    """Build a DocumentIndex/EvidenceStore from one real PDF."""

    def __init__(
        self,
        *,
        cache_dir: str | Path | None = None,
        parser_factory: Callable[[], Any] | None = None,
    ):
        self.cache = (
            _PdfIngestCache(cache_dir)
            if cache_dir is not None
            else None
        )
        self.parser_factory = parser_factory

    def ingest(self, pdf_path: str | Path) -> PdfIngestResult:
        started = time.perf_counter()
        path, pdf_sha256, _ = self._validate_pdf(pdf_path)
        parser = self._build_parser()
        parse_config = parse_config_from_options(
            getattr(parser, "pipeline_options", None)
        )
        signature = {
            "cache_version": PDF_INGEST_CACHE_VERSION,
            "pipeline_version": PDF_INGEST_PIPELINE_VERSION,
            "raw_structure_version": RAW_STRUCTURE_VERSION,
            "parse_config": parse_config,
        }
        cache_key = self._cache_key(pdf_sha256, signature)
        cache_status: CacheStatus = "disabled"
        invalidation_reason: str | None = None
        tables: list[dict] | None = None
        raw_structure: dict | None = None
        parse_elapsed_ms = 0.0

        if self.cache is not None:
            if not self.cache.exists(cache_key):
                cache_status = "miss"
            else:
                cached = self.cache.load(cache_key)
                if cached is None:
                    cache_status = "invalidated"
                    invalidation_reason = "CACHE_CORRUPT"
                else:
                    invalidation_reason = self._cache_invalidation_reason(
                        cached,
                        pdf_sha256=pdf_sha256,
                        signature=signature,
                    )
                    if invalidation_reason is None:
                        cache_status = "hit"
                        tables = cached["tables"]
                        raw_structure = cached["raw_structure"]
                    else:
                        cache_status = "invalidated"

        cache_hit = cache_status == "hit"

        if not cache_hit:
            parse_started = time.perf_counter()
            try:
                parsed = parser.parse(
                    str(path),
                    include_raw_structure=True,
                )
            except Exception as exc:  # noqa: BLE001 - parser boundary
                raise PdfIngestError(
                    "PDF_PARSE_FAILED",
                    f"{type(exc).__name__}: {exc}",
                ) from exc
            parse_elapsed_ms = round(
                (time.perf_counter() - parse_started) * 1000,
                3,
            )
            tables = parsed.get("tables")
            raw_structure = parsed.get("raw_structure")
            if not isinstance(tables, list) or not isinstance(
                raw_structure,
                dict,
            ):
                raise PdfIngestError(
                    "PDF_PARSE_INCOMPLETE",
                    "TableParser did not return tables and raw_structure",
                )

            raw_source = raw_structure.setdefault("source", {})
            raw_source["ingest_version"] = PDF_INGEST_CACHE_VERSION
            raw_source["parse_config"] = parse_config
            raw_source["pdf_sha256"] = pdf_sha256

            if self.cache is not None:
                self.cache.save(cache_key, {
                    "cache_version": PDF_INGEST_CACHE_VERSION,
                    "pipeline_version": PDF_INGEST_PIPELINE_VERSION,
                    "raw_structure_version": RAW_STRUCTURE_VERSION,
                    "pdf_sha256": pdf_sha256,
                    "parse_config": parse_config,
                    "created_at": _utc_now(),
                    "tables": tables,
                    "raw_structure": raw_structure,
                })

        try:
            index, evidence_store = build_index_and_evidence(
                path,
                tables=tables,
                raw_structure=raw_structure,
            )
        except Exception as exc:  # noqa: BLE001 - index boundary
            raise PdfIngestError(
                "PDF_INDEX_BUILD_FAILED",
                f"{type(exc).__name__}: {exc}",
            ) from exc

        return PdfIngestResult(
            pdf_path=str(path),
            pdf_sha256=pdf_sha256,
            cache_key=cache_key,
            cache_status=cache_status,
            cache_invalidation_reason=invalidation_reason,
            cache_hit=cache_hit,
            parse_elapsed_ms=parse_elapsed_ms,
            total_elapsed_ms=round(
                (time.perf_counter() - started) * 1000,
                3,
            ),
            parse_config=parse_config,
            index=index,
            evidence_store=evidence_store,
        )

    # ------------------------------------------------------------------
    # Validation and cache
    # ------------------------------------------------------------------

    def _validate_pdf(self, pdf_path: str | Path) -> tuple[Path, str, int]:
        path = Path(pdf_path)
        if not path.is_file():
            raise PdfIngestError(
                "PDF_NOT_FOUND",
                f"PDF not found: {path}",
            )

        try:
            with path.open("rb") as handle:
                header = handle.read(len(PDF_MAGIC))
                size = path.stat().st_size
        except OSError as exc:
            raise PdfIngestError(
                "PDF_UNREADABLE",
                str(exc),
            ) from exc
        if header != PDF_MAGIC or size <= len(PDF_MAGIC):
            raise PdfIngestError(
                "PDF_INVALID",
                "file does not start with a valid PDF header",
            )

        try:
            import pymupdf
        except ImportError as exc:  # pragma: no cover - dependency guard
            raise PdfIngestError(
                "PDF_VALIDATOR_UNAVAILABLE",
                "PyMuPDF is not installed",
            ) from exc

        try:
            document = pymupdf.open(str(path))
        except Exception as exc:  # noqa: BLE001 - PDF boundary
            raise PdfIngestError(
                "PDF_INVALID",
                f"{type(exc).__name__}: {exc}",
            ) from exc
        try:
            page_count = int(document.page_count)
        finally:
            document.close()
        if page_count <= 0:
            raise PdfIngestError(
                "PDF_INVALID",
                "PDF has no pages",
            )

        return path, self._file_sha256(path), size

    def _build_parser(self):
        if self.parser_factory is not None:
            return self.parser_factory()

        from app.parsers.table_parser import TableParser

        configure_docling_environment()
        return TableParser()

    def _cache_key(
        self,
        pdf_sha256: str,
        signature: dict[str, Any],
    ) -> str:
        signature_hash = hashlib.sha256(
            json.dumps(
                signature,
                sort_keys=True,
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()
        return (
            f"pdf_ingest_{pdf_sha256}_"
            f"{signature_hash[:16]}.json"
        )

    def _cache_invalidation_reason(
        self,
        payload: Any,
        *,
        pdf_sha256: str,
        signature: dict[str, Any],
    ) -> str | None:
        if not isinstance(payload, dict):
            return "CACHE_INVALID"
        if payload.get("cache_version") != PDF_INGEST_CACHE_VERSION:
            return "CACHE_VERSION_MISMATCH"
        if payload.get("pdf_sha256") != pdf_sha256:
            return "CACHE_PDF_SHA_MISMATCH"
        if payload.get("pipeline_version") != PDF_INGEST_PIPELINE_VERSION:
            return "CACHE_PIPELINE_VERSION_MISMATCH"
        if payload.get("raw_structure_version") != RAW_STRUCTURE_VERSION:
            return "CACHE_RAW_STRUCTURE_VERSION_MISMATCH"
        if payload.get("parse_config") != signature.get("parse_config"):
            return "CACHE_PARSE_CONFIG_MISMATCH"

        tables = payload.get("tables")
        raw_structure = payload.get("raw_structure")
        if not isinstance(tables, list) or not isinstance(
            raw_structure,
            dict,
        ):
            return "CACHE_PAYLOAD_INVALID"
        source = raw_structure.get("source")
        if not isinstance(source, dict):
            return "CACHE_RAW_SOURCE_MISSING"
        if source.get("pdf_sha256") != pdf_sha256:
            return "CACHE_RAW_SOURCE_MISMATCH"
        if source.get("ingest_version") != PDF_INGEST_CACHE_VERSION:
            return "CACHE_INGEST_VERSION_MISMATCH"
        raw_tables = raw_structure.get("tables")
        if not isinstance(raw_tables, list):
            return "CACHE_RAW_TABLES_MISSING"
        if len(raw_tables) != len(tables):
            return "CACHE_TABLE_COUNT_MISMATCH"
        raw_ids = {
            table.get("table_id")
            for table in raw_tables
            if isinstance(table, dict)
        }
        table_ids = {
            table.get("table_id")
            for table in tables
            if isinstance(table, dict)
        }
        if raw_ids != table_ids:
            return "CACHE_TABLE_ID_MISMATCH"
        return None

    @staticmethod
    def _file_sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()
