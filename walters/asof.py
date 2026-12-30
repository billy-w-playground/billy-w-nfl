"""Power ratings rebuilt as of a past week, from scores alone.

WHY: a Walters line is only a fair prediction if its ratings didn't know the
result. Sonny Moore publishes only today's numbers, so a week that wasn't
saved in time can't be re-priced with his. These can: the ratings for week N
use only games played before week N.

NOT the same thing as Sonny Moore's. Against the four weeks of his that were
archived (2, 3, 6 and 15 of 2026) they correlate 0.92-0.98 and land about two
points away on a typical game. Good enough to ask "does this KIND of model
agree with the Formula profitably", not to say what the app would have picked.

Method: least squares on scoring margin with home field, recent games
weighted more (8-week decay), last season carried over at a discount, and
blowouts capped at 24.
"""
from __future__ import annotations
import csv
import io

import requests

URL = ("https://raw.githubusercontent.com/nflverse/nfldata/master/data/"
       "games.csv")
DECAY_WEEKS = 8.0
RIDGE = 2.0
CAP = 24.0
SEASON_GAP = 30             # an offseason counts as 12 extra weeks


def load_results(season: int, timeout: int = 60) -> list[tuple]:
    """[(clock, away, home, home margin, at home?)] for three seasons."""
    from .datasources.closing import _t
    r = requests.get(URL, timeout=timeout)
    r.raise_for_status()
    out = []
    for g in csv.DictReader(io.StringIO(r.text)):
        yr = int(g["season"])
        if not season - 2 <= yr <= season:
            continue
        # This season's playoffs count, for pricing later rounds. Earlier
        # seasons' don't, so past replays keep the ratings they always had.
        if g.get("game_type") != "REG" and yr != season:
            continue
        try:
            margin = float(g["home_score"]) - float(g["away_score"])
        except (TypeError, ValueError):
            continue
        out.append((yr * SEASON_GAP + int(g["week"]), _t(g["away_team"]),
                    _t(g["home_team"]), margin, g.get("location") == "Home"))
    return out


def ratings(results: list[tuple], season: int, week: int) -> dict[str, float]:
    """{team: points vs average}, from games before this week only."""
    import numpy as np
    now = season * SEASON_GAP + week
    use = [g for g in results if now - 45 < g[0] < now]
    teams = sorted({t for g in use for t in g[1:3]})
    if not teams:
        return {}
    ix = {t: i for i, t in enumerate(teams)}
    n = len(teams)
    X = np.zeros((len(use), n + 1))
    for r, (_, away, home, _, at_home) in enumerate(use):
        X[r, ix[home]], X[r, ix[away]], X[r, n] = 1, -1, at_home
    w = np.exp([-(now - g[0]) / DECAY_WEEKS for g in use])
    y = np.clip([g[3] for g in use], -CAP, CAP)
    A = X.T @ (X * w[:, None]) + RIDGE * np.eye(n + 1)
    A[n, n] -= RIDGE
    b = np.linalg.solve(A, X.T @ (w * y))
    return {t: float(b[i]) for t, i in ix.items()}
