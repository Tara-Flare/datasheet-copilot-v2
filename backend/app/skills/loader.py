"""Unified Domain Skill loading entry point."""

from __future__ import annotations

from app.skills.ldo.manifest import LDO_SKILL
from app.skills.schema import SkillManifest, SkillNotFoundError


_SKILLS: dict[str, SkillManifest] = {
    LDO_SKILL.skill_id: LDO_SKILL,
}


def list_skills() -> tuple[str, ...]:
    return tuple(_SKILLS.keys())


def load_skill(skill_id: str = "ldo") -> SkillManifest:
    try:
        return _SKILLS[skill_id]
    except KeyError as exc:
        raise SkillNotFoundError(skill_id) from exc


def get_ldo_skill() -> SkillManifest:
    return load_skill("ldo")
