"""Cross-layer Domain Skill version checks."""

from __future__ import annotations

from typing import Any, Mapping

from app.skills.schema import SkillManifest, SkillVersionMismatchError


def skill_mismatch(
    expected: SkillManifest,
    actual: SkillManifest | None,
    *,
    layer: str,
) -> SkillVersionMismatchError | None:
    actual_id = getattr(actual, "skill_id", None)
    actual_version = getattr(actual, "skill_version", None)
    if (
        actual_id == expected.skill_id
        and actual_version == expected.skill_version
    ):
        return None
    return SkillVersionMismatchError(
        layer,
        expected_id=expected.skill_id,
        expected_version=expected.skill_version,
        actual_id=actual_id,
        actual_version=actual_version,
    )


def ensure_skill_matches(
    expected: SkillManifest,
    actual: SkillManifest | None,
    *,
    layer: str,
) -> None:
    mismatch = skill_mismatch(expected, actual, layer=layer)
    if mismatch is not None:
        raise mismatch


def plan_skill_mismatch(
    values: Mapping[str, Any] | None,
    expected: SkillManifest,
) -> SkillVersionMismatchError | None:
    """Return a mismatch when a checkpoint plan was produced by another Skill."""

    if not values:
        return None
    plan = values.get("plan")
    if plan is None:
        return None
    if isinstance(plan, Mapping):
        actual_id = plan.get("skill_id")
        actual_version = plan.get("skill_version")
    else:
        actual_id = getattr(plan, "skill_id", None)
        actual_version = getattr(plan, "skill_version", None)
    if (
        actual_id == expected.skill_id
        and actual_version == expected.skill_version
    ):
        return None
    return SkillVersionMismatchError(
        "checkpoint",
        expected_id=expected.skill_id,
        expected_version=expected.skill_version,
        actual_id=actual_id,
        actual_version=actual_version,
    )
