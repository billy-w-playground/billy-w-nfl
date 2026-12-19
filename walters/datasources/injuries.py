"""NFL injury reports via ESPN.

Primary: the aggregate injuries endpoint used by ESPN's injuries page.
Fallback: per-team site API. Both are unofficial; on any failure this
returns {} and the app shows 'injury data unavailable' rather than dying.

Output: {abbr: {"players": [{"name","position","status"}], "count": int,
                "qb_flag": bool, "qb_detail": str, "qb_gated": bool}}

qb_flag fires only for a team's DEPTH-CHART QB1, on any status in
BAD_STATUSES or SOFT_STATUSES (so Questionable counts). Pass depth_charts
from depth.fetch_all() to get that gating; without it the flag falls back
to "any quarterback on the report", which is what it used to mean and
which fires on third-stringers parked on IR since training camp.

Known limitation: a starter on long-term IR is often REMOVED from the
depth chart, which promotes his backup to QB1 and clears the flag. That is
the intended read — the team has a settled starter and the market has
priced it — but it does mean the flag answers "is this week's starter in
doubt", not "is the usual starter available".
"""
from __future__ import annotations
import requests

from ..teams import TEAMS, resolve
from .depth import norm_name

AGG_URL = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/injuries"
TEAM_URL = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/teams/{abbr}"

BAD_STATUSES = {"out", "doubtful", "injured reserve", "ir",
                "physically unable to perform", "pup", "suspension"}
SOFT_STATUSES = {"questionable"}


def _qb1(team_depth: dict | None) -> set[str]:
    """Normalized names sitting at QB, depth rank 1. Empty if unknown."""
    return {name for name, (pos, rank) in (team_depth or {}).items()
            if pos.upper() == "QB" and rank == 1}


def _classify(players: list[dict], team_depth: dict | None = None) -> dict:
    starters = _qb1(team_depth)
    hits = []
    for p in players:
        if p["position"].upper() != "QB":
            continue
        if p["status"].lower() not in BAD_STATUSES | SOFT_STATUSES:
            continue
        # No depth chart for this team -> fail OPEN and flag any QB. A false
        # alarm costs a glance at Game detail; a missed starter costs a bet.
        if starters and norm_name(p["name"]) not in starters:
            continue
        hits.append(f"{p['name']} ({p['status']})")
    return {"players": players, "count": len(players),
            "qb_flag": bool(hits), "qb_detail": "; ".join(hits),
            "qb_gated": bool(starters)}


def fetch(timeout: int = 20,
          depth_charts: dict | None = None) -> dict[str, dict]:
    try:
        r = requests.get(AGG_URL, timeout=timeout,
                         headers={"User-Agent": "Mozilla/5.0 (walters-model)"})
        r.raise_for_status()
        data = r.json()
        out: dict[str, dict] = {}
        for team_blob in data.get("injuries", []):
            abbr = resolve(team_blob.get("displayName", "")
                           or team_blob.get("team", {}).get("displayName", ""))
            if not abbr:
                continue
            players = []
            for inj in team_blob.get("injuries", []):
                ath = inj.get("athlete", {})
                players.append(dict(
                    name=ath.get("displayName", "?"),
                    position=(ath.get("position", {}) or {}).get(
                        "abbreviation", "?"),
                    status=inj.get("status", "?"),
                ))
            out[abbr] = _classify(players, (depth_charts or {}).get(abbr))
        if out:
            return out
    except Exception:
        pass

    # Fallback: per-team (slower, 32 calls)
    out = {}
    for abbr in TEAMS:
        try:
            r = requests.get(TEAM_URL.format(abbr=abbr.lower()),
                             params={"enable": "injuries"}, timeout=timeout)
            r.raise_for_status()
            team = r.json().get("team", {})
            players = []
            for inj in team.get("injuries", []) or []:
                ath = inj.get("athlete", {})
                players.append(dict(
                    name=ath.get("displayName", "?"),
                    position=(ath.get("position", {}) or {}).get(
                        "abbreviation", "?"),
                    status=inj.get("status", "?"),
                ))
            out[abbr] = _classify(players, (depth_charts or {}).get(abbr))
        except Exception:
            continue
    return out
