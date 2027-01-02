"""Alpha Strike pilot skill rules. Pure functions only."""

from __future__ import annotations

BASE_SKILL = 4
MIN_SKILL = 0
MAX_SKILL = 7


def skill_adjusted_pv(base_pv: int, skill: int) -> int:
    """Point value of a unit at a pilot skill, from its skill 4 point value.

    Each level better than 4 adds 1 PV up to 7 PV, then 1 more per further 5 PV.
    Each level worse than 4 removes 1 PV up to 14 PV, then 1 more per further 10 PV.
    """
    if base_pv <= 0:
        return base_pv
    levels = BASE_SKILL - skill
    if levels >= 0:
        return base_pv + levels * (1 + max(0, (base_pv - 3) // 5))
    return max(1, base_pv + levels * (1 + max(0, (base_pv - 5) // 10)))
