"""Week numbers, playoffs included.

Weeks 1-18 are the regular season and 19-22 the playoff rounds, the same
numbering nflverse uses. Each source has its own names for those rounds, and
the Super Bowl is week 5 at ESPN (the Pro Bowl is 4) but post-4 at
scoresandodds. Both checked against the 2025 season.
"""
from __future__ import annotations

LAST_REG, SUPER_BOWL = 18, 22
ROUNDS = {19: "Wild Card", 20: "Divisional", 21: "Conference championships",
          22: "Super Bowl"}
_ESPN = {19: 1, 20: 2, 21: 3, 22: 5}


def name(week: int) -> str:
    return ROUNDS.get(int(week), f"Week {int(week)}")


def is_playoff(week: int) -> bool:
    return int(week) > LAST_REG


def to_espn(week: int) -> tuple[int, int]:
    """(seasontype, week) for ESPN's scoreboard."""
    return (3, _ESPN[int(week)]) if is_playoff(week) else (2, int(week))


def from_espn(payload: dict) -> int:
    """Our week number from ESPN's current scoreboard. 1 in the preseason,
    23 once the season is over."""
    kind, n = int(payload["season"]["type"]), int(payload["week"]["number"])
    if kind == 2:
        return min(max(n, 1), LAST_REG)
    if kind == 3:                       # 4 is Pro Bowl week: Super Bowl next
        return min(LAST_REG + max(n, 1), SUPER_BOWL)
    return 1 if kind == 1 else SUPER_BOWL + 1


def splits_slug(season: int, week: int) -> str:
    return (f"{season}-post-{int(week) - LAST_REG}" if is_playoff(week)
            else f"{season}-reg-{int(week)}")
