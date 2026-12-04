"""Shared pytest configuration for public and internal test runs.

Tests that need local ``data/`` fixtures are marked ``requires_data``.
A clean public clone does not ship PDFs, Gold files or experiment
artifacts, so those tests are skipped automatically. Self-contained
tests always run.

Internal full run (with local fixtures)::

    PYTHONPATH=backend python -m pytest -q

Public run (no ``data/``)::

    PYTHONPATH=backend python -m pytest -q

See ``docs/DATA_LAYOUT.md`` for the fixture layout.
"""

import os
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_ROOT = Path(os.environ.get("V2_FIXTURE_ROOT", PROJECT_ROOT))

# Sentinels that only exist in the internal, fixture-enabled checkout.
# Do not use ``data/`` itself: test runs may create an empty data directory.
DATA_SENTINELS = (
    FIXTURE_ROOT / "data/samples/TPS7A02.pdf",
    FIXTURE_ROOT / "data/outputs/TPS7A02.raw_structure.v1.json",
    FIXTURE_ROOT / "data/cache/docling"
    / "ed213c153f1db84762558fcac2ff9752e322151a1d44672cf554988b860cebc8_ed052c50f04757b3693fd3df7e5f7c9df6d0692512c6c93cd1031234e930e6d5.json",
    FIXTURE_ROOT / "data/fixtures/tps7a02-e2e-compact.json",
)


def data_fixtures_available() -> bool:
    """Return whether local (non-published) data fixtures are present."""

    return all(path.is_file() for path in DATA_SENTINELS)


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "requires_data: test needs local data/ fixtures that are not "
        "published in the public repository",
    )


def pytest_collection_modifyitems(config, items):
    if data_fixtures_available():
        return

    skip = pytest.mark.skip(
        reason=(
            "缺少本地 data/ fixtures；公开仓库只运行自包含测试，"
            "fixture 说明见 docs/DATA_LAYOUT.md"
        )
    )
    for item in items:
        if "requires_data" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def project_root() -> Path:
    return PROJECT_ROOT
