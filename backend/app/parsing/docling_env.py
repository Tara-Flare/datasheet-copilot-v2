"""Docling environment configuration shared by the V2 parsing path."""

from __future__ import annotations

import os
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DOCLING_ARTIFACTS = PROJECT_ROOT / "docling-models"


def configure_docling_environment() -> None:
    """Prefer CPU and the repository-local Docling model directory offline."""

    if os.environ.get("CUDA_VISIBLE_DEVICES") is None:
        os.environ["CUDA_VISIBLE_DEVICES"] = ""

    if (
        not os.getenv("DOCLING_ARTIFACTS_PATH")
        and DEFAULT_DOCLING_ARTIFACTS.is_dir()
    ):
        os.environ["DOCLING_ARTIFACTS_PATH"] = str(
            DEFAULT_DOCLING_ARTIFACTS
        )
