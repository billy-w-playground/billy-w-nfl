"""Opening lines for finished games, from ESPN's core odds feed.

The scoreboard endpoint drops its odds block at kickoff, but the per-event
odds resource keeps the opening and closing numbers afterwards (checked on
weeks 1 and 10 of 2026, DraftKings, and week 10 of 2025, ESPN BET). Open and
close are always taken from the SAME book, so the difference is a real move
and not the gap between two books.
Event ids come from nflverse's games file.
"""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor

import requests

URL = ("https://sports.core.api.espn.com/v2/sports/football/leagues/nfl/"
       "events/{id}/competitions/{id}/odds")


def _num(node) -> float | None:
    """{'american': '+8.5'} -> 8.5. A pick'em can be spelled out."""
    for k in ("american", "alternateDisplayValue"):
        v = str((node or {}).get(k, "")).strip().lower()
        if not v:
            continue
        if v in ("pk", "pick", "even", "ev"):
            return 0.0
        try:
            return float(v.lstrip("ou"))
        except ValueError:
            continue
    return None


def parse(payload: dict) -> dict | None:
    """Opening and closing home spread and total from the first book that has
    both ends, or None. In-play "Live Odds" entries carry no close."""
    for item in payload.get("items") or []:
        home = item.get("homeTeamOdds") or {}
        out = dict(
            open_home_spread=_num((home.get("open") or {}).get("pointSpread")),
            close_home_spread=_num((home.get("close") or {}).get("pointSpread")),
            open_total=_num((item.get("open") or {}).get("total")),
            close_total=_num((item.get("close") or {}).get("total")))
        if None not in (out["open_home_spread"], out["close_home_spread"]):
            return out
    return None


def fetch(event_id: str, timeout: int = 20) -> dict | None:
    r = requests.get(URL.format(id=event_id), timeout=timeout)
    r.raise_for_status()
    return parse(r.json())


def fetch_many(ids: dict, workers: int = 8) -> dict:
    """{key: event id} -> {key: openers}. Games that fail are left out."""
    def one(kv):
        try:
            return kv[0], fetch(kv[1])
        except Exception:
            return kv[0], None
    with ThreadPoolExecutor(max_workers=workers) as ex:
        return {k: v for k, v in ex.map(one, ids.items()) if v}
