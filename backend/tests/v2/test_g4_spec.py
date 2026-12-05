"""G4 extraction-spec candidate rule tests."""

from __future__ import annotations

import importlib.util
from pathlib import Path


def _candidate_module():
    path = Path(__file__).resolve().parents[2] / "scripts" / "g4_build_gold_candidate.py"
    spec = importlib.util.spec_from_file_location("g4_candidate", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_common_condition_reference_is_not_expanded():
    module = _candidate_module()

    assert module._is_common_clause(
        "over operating junction temperature range (unless otherwise noted)"
    )
    assert module._expanded_clause(
        "TJ = -40°C to 125°C",
        "VIN | Input voltage | 1.5 | 6.0 | V",
    )
    assert not module._expanded_clause(
        "TJ = 25°C",
        "IGND | Ground current | IOUT = 0 mA | TJ = 25°C",
    )
