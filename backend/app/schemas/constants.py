"""Shared V2 domain constants derived from the active Domain Skill."""

from app.skills.loader import get_ldo_skill


LDO_PARAMETERS = get_ldo_skill().parameter_names
