"""Fixtures for V2 document-index and tool tests."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from app.parsing.document_index import build_index_and_evidence
from app.tools.datasheet import DatasheetTools


PROJECT_ROOT = Path(__file__).resolve().parents[3]
FIXTURE_ROOT = Path(os.environ.get("V2_FIXTURE_ROOT", PROJECT_ROOT))
TPS7A02_PDF = FIXTURE_ROOT / "data/samples/TPS7A02.pdf"
TPS7A02_RAW = FIXTURE_ROOT / "data/outputs/TPS7A02.raw_structure.v1.json"
DOCLING_CACHE = Path(os.environ.get(
    "V2_DOCLING_CACHE_PATH",
    FIXTURE_ROOT
    / "data/cache/docling"
    / "ed213c153f1db84762558fcac2ff9752e322151a1d44672cf554988b860cebc8_ed052c50f04757b3693fd3df7e5f7c9df6d0692512c6c93cd1031234e930e6d5.json",
))


def _cache_table_path() -> Path | None:
    return DOCLING_CACHE if DOCLING_CACHE.is_file() else None


@pytest.fixture(scope="session")
def tps7a02_artifacts():
    cache_path = _cache_table_path()

    if not TPS7A02_PDF.is_file() or not TPS7A02_RAW.is_file() or cache_path is None:
        pytest.skip(
            "缺少 TPS7A02 本地 fixture（PDF/raw_structure/cache）"
        )

    raw_structure = json.loads(
        TPS7A02_RAW.read_text(encoding="utf-8")
    )
    tables = json.loads(
        cache_path.read_text(encoding="utf-8")
    )["tables"]

    return {
        "pdf": TPS7A02_PDF,
        "raw_structure": raw_structure,
        "tables": tables,
    }


@pytest.fixture(scope="session")
def tps7a02_index(tps7a02_artifacts):
    index, store = build_index_and_evidence(
        tps7a02_artifacts["pdf"],
        tables=tps7a02_artifacts["tables"],
        raw_structure=tps7a02_artifacts["raw_structure"],
    )
    return index, store


@pytest.fixture()
def tps7a02_tools(tps7a02_index):
    index, store = tps7a02_index
    return DatasheetTools(index, store)
