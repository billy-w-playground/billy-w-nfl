"""Automatic injury adjustment — the points behind Edge (inj).

WHAT IT DOES: works out how different each team's available lineup is from
the one its power rating was built on, and converts that to points. It never
touches the raw Walters line; callers show both.

SOURCE: nflverse files on GitHub, not ESPN. ESPN's injury feed returns 25
players per team and stops, so a hurt starter can be missing from it.
nflverse carries the full official report plus every player's snap share.

THE MODEL (fitted on 2022-24, frozen, then tested on 385 games of 2025-26):
  QB      passing EPA per dropback of this week's starter, minus the average
          of whoever started the team's games so far, x 35 dropbacks x 0.67.
          A backup who has started for a month is already in the rating, so
          his penalty fades on its own.
  others  each absent regular counts his snap share x the share of the
          team's games he has played x the chance he sits, and every
          regular's worth of absence costs 0.83 points. Positions are
          weighted equally on purpose: per-position weights fitted the past
          better and did no better on the test games.
  Test: prediction error (RMSE) 12.66 -> 12.42 points; closing line 11.98.
  The test used score-based ratings built for the purpose, because past
  Sonny Moore ratings aren't archived, so expect similar, not identical.

WHAT IT IS NOT: proof of a betting edge. The market already prices QB changes
almost fully, and in that test the adjusted picks did not beat the spread.
Its main job is to expose raw edges that only exist because the rating still
thinks an injured starter is playing.
"""
from __future__ import annotations
import csv
import io
import math
import re
from collections import defaultdict

import requests

BASE = "https://github.com/nflverse/nflverse-data/releases/download"
GAMES_URL = ("https://raw.githubusercontent.com/nflverse/nfldata/master/"
             "data/games.csv")
CODE_FIX = {"LA": "LAR", "WAS": "WSH", "JAC": "JAX", "OAK": "LV",
            "SD": "LAC", "STL": "LAR"}

QB_WEIGHT = 0.67            # fitted 2022-24
REGULAR_POINTS = 0.83       # fitted 2022-24, per absent every-down regular
DROPBACKS = 35
REPLACEMENT_EPA = -0.09     # non-starting QBs, 2021-24
PRIOR_DROPBACKS = 150       # shrink small samples toward replacement
LAST_SEASON_WEIGHT = 0.7
QB_DECAY_WEEKS = 12
MIN_WEEK = 2                # needs at least one played game

# Chance a regular sits, by (played last game, missed last game). Measured on
# 2022-24 regulars. "none" = not on the report at all.
SIT = {"Out": (1.0, 1.0), "Doubtful": (0.98, 0.98),
       "Questionable": (0.27, 0.38), "DNP": (0.07, 0.75),
       "Limited": (0.03, 0.15), "Full": (0.015, 0.10),
       "Listed": (0.03, 0.15), "none": (0.03, 0.89)}

POSITIONS = {"T", "OT", "G", "OG", "C", "OL", "LT", "RT", "WR", "TE", "RB",
             "FB", "HB", "DE", "OLB", "EDGE", "DT", "NT", "DL", "LB", "ILB",
             "MLB", "CB", "S", "FS", "SS", "DB"}


def norm_name(name: str) -> str:
    n = re.sub(r"[^a-z ]", "", (name or "").lower().replace("-", " "))
    return re.sub(r"\b(jr|sr|ii|iii|iv|v)\b", "", n).replace(" ", "")


def _team(code: str) -> str:
    c = (code or "").upper()
    return CODE_FIX.get(c, c)


def _f(v) -> float:
    try:
        x = float(v)
        return 0.0 if x != x else x
    except (TypeError, ValueError):
        return 0.0


def _status(row: dict) -> str:
    s = (row.get("report_status") or "").strip()
    if s in ("Out", "Doubtful", "Questionable"):
        return s
    p = (row.get("practice_status") or "").strip()
    return ("Full" if p.startswith("Full") else
            "Limited" if p.startswith("Limited") else
            "DNP" if p.startswith("Did") else "Listed")


def _rows(url: str, timeout: int):
    r = requests.get(url, timeout=timeout)
    r.raise_for_status()
    return csv.DictReader(io.StringIO(r.content.decode("utf-8", "replace")))


def load(season: int, timeout: int = 90) -> dict:
    """Everything needed to price a season's absences. Cache this."""
    season = int(season)
    starters, played = {}, set()
    for r in _rows(GAMES_URL, timeout):
        if r.get("season") != str(season) or r.get("game_type") == "PRE":
            continue
        wk = int(r["week"])
        for side in ("home", "away"):
            t = _team(r[f"{side}_team"])
            starters[(wk, t)] = (r.get(f"{side}_qb_id") or "",
                                 r.get(f"{side}_qb_name") or "")
            if (r.get("home_score") or "") not in ("", "NA"):
                played.add((wk, t))

    qb_weeks, qb_prev = defaultdict(list), {}
    qb_ids: dict[str, str] = {}
    qb_names: dict[str, str] = {}
    for yr in (season - 1, season):
        try:
            rows = _rows(f"{BASE}/stats_player/stats_player_week_{yr}.csv",
                         timeout)
        except Exception:
            if yr == season:
                raise
            continue
        for r in rows:
            if r.get("season_type") != "REG" and (
                    yr != season or r.get("season_type") != "POST"):
                continue
            db = _f(r.get("attempts")) + _f(r.get("sacks_suffered"))
            if db <= 0:
                continue
            pid, epa = r["player_id"], _f(r.get("passing_epa"))
            if r.get("position") == "QB":
                qb_ids[norm_name(r.get("player_display_name"))] = pid
                qb_names[pid] = r.get("player_display_name") or ""
            if yr == season:
                qb_weeks[pid].append((int(r["week"]), db, epa))
            else:
                n, e = qb_prev.get(pid, (0.0, 0.0))
                qb_prev[pid] = (n + db, e + epa)

    snaps = defaultdict(dict)        # (team, week) -> {name: (pos, share, label)}
    for r in _rows(f"{BASE}/snap_counts/snap_counts_{season}.csv", timeout):
        if r.get("game_type") == "PRE":
            continue
        share = max(_f(r.get("offense_pct")), _f(r.get("defense_pct")))
        if share > 0:
            snaps[(_team(r["team"]), int(r["week"]))][
                norm_name(r["player"])] = (r["position"], share, r["player"])

    status = {}
    for r in _rows(f"{BASE}/injuries/injuries_{season}.csv", timeout):
        if r.get("game_type") != "PRE":
            status[(_team(r["team"]), int(r["week"]),
                    norm_name(r["full_name"]))] = _status(r)

    return dict(season=season, starters=starters, played=played,
                qb_weeks=dict(qb_weeks), qb_prev=qb_prev, qb_ids=qb_ids,
                qb_names=qb_names,
                snaps=dict(snaps), status=status)


def qb_epa(data: dict, pid: str, week: int) -> float:
    """EPA per dropback entering `week`, shrunk toward replacement level."""
    n, e = data["qb_prev"].get(pid, (0.0, 0.0))
    n, e = n * LAST_SEASON_WEIGHT, e * LAST_SEASON_WEIGHT
    for wk, db, epa in data["qb_weeks"].get(pid, []):
        if wk < week:
            n, e = n + db, e + epa
    return (e + REPLACEMENT_EPA * PRIOR_DROPBACKS) / (n + PRIOR_DROPBACKS)


def _qb(data: dict, team: str, week: int,
        depth: dict | None) -> tuple[float, str]:
    """(points vs the QBs already in the rating, note)."""
    pid, name = data["starters"].get((week, team), ("", ""))
    past = [(w, data["starters"][(w, team)][0]) for w in range(1, week)
            if (w, team) in data["played"] and data["starters"][(w, team)][0]]
    if not pid or not past:
        return 0.0, ""
    now, note = qb_epa(data, pid, week), name
    # A finished game's starter is a fact. Before kickoff he may be ruled out.
    if (week, team) not in data["played"]:
        st = data["status"].get((team, week, norm_name(name)), "none")
        sits = SIT[st][0]
        if sits >= 0.1:
            backup, bid = "backup", ""
            qbs = sorted((rank, nm) for nm, (pos, rank) in (depth or {}).items()
                         if pos == "QB" and norm_name(nm) != norm_name(name))
            for _, nm in qbs:
                if data["status"].get((team, week, norm_name(nm))) != "Out":
                    bid = data["qb_ids"].get(norm_name(nm), "")
                    break
            backup = data["qb_names"].get(bid) or backup
            alt = qb_epa(data, bid, week) if bid else REPLACEMENT_EPA
            now = (1 - sits) * now + sits * alt
            note = f"{name} {st.lower()}" + (f", {backup} in" if sits > .9 else "")
    wts = [math.exp(-(week - w) / QB_DECAY_WEEKS) for w, _ in past]
    base = sum(k * qb_epa(data, q, week)
               for k, (_, q) in zip(wts, past)) / sum(wts)
    return (now - base) * DROPBACKS * QB_WEIGHT, note


def absences(data: dict, team: str, week: int) -> list[tuple[str, str, str, float]]:
    """[(player, position, why, regulars' worth missing)], biggest first.

    Quarterbacks are excluded; _qb prices them."""
    weeks = sorted(w for (t, w) in data["snaps"] if t == team and w < week)
    if not weeks:
        return []
    shares, info = defaultdict(list), {}
    for w in weeks:
        for k, (pos, share, label) in data["snaps"][(team, w)].items():
            shares[k].append(share)
            info[k] = (pos, label)
    last = data["snaps"][(team, weeks[-1])]
    out = []
    for k, v in shares.items():
        pos, label = info[k]
        if pos not in POSITIONS:
            continue
        avg = sum(v) / len(v)
        st = data["status"].get((team, week, k), "none")
        if st == "none" and (avg < 0.5 or len(v) < 2):
            continue
        sits = SIT[st][0 if k in last else 1]
        if sits < 0.1:
            continue
        why = {"none": "missed last game", "DNP": "not practicing"}.get(
            st, st.lower())
        out.append((label, pos, why, avg * len(v) / len(weeks) * sits))
    return sorted(out, key=lambda r: -r[3])


def team_points(data: dict, team: str, week: int,
                depth: dict | None = None) -> dict:
    qb_pts, qb_note = _qb(data, team, week, depth)
    gone = absences(data, team, week)
    others = -REGULAR_POINTS * sum(r[3] for r in gone)
    bits = []
    if abs(qb_pts) >= 0.25:
        bits.append(f"QB {qb_pts:+.1f} ({qb_note})")
    top = [f"{n} {p} ({why})" for n, p, why, x in gone if x >= 0.25][:5]
    if abs(others) >= 0.25:
        bits.append(f"others {others:+.1f}"
                    + (": " + ", ".join(top) if top else ""))
    return dict(points=qb_pts + others, qb=qb_pts, others=others,
                note=f"{team} {qb_pts + others:+.1f}"
                     + (" — " + "; ".join(bits) if bits else ""))


def home_adjustment(data: dict | None, week: int, away: str, home: str,
                    depth: dict | None = None) -> dict | None:
    """Points to ADD to the home team's predicted margin, or None when there
    is nothing to price from. None must show as blank, never as zero: 'no
    data' and 'no injuries' are different answers."""
    if not data or int(week) < MIN_WEEK:
        return None
    week = int(week)
    if not all(any((t, w) in data["snaps"] for w in range(1, week))
               for t in (home, away)):
        return None
    h = team_points(data, home, week, (depth or {}).get(home))
    a = team_points(data, away, week, (depth or {}).get(away))
    return dict(points=round(h["points"] - a["points"], 2),
                home_note=h["note"], away_note=a["note"])


def adjusted(home_line: float | None, market: float | None, points: float,
             home: str, away: str) -> dict:
    """Walters (inj), signed Edge (inj) and the side, using the same 1-point
    rule as the raw board. Lines are home lines: negative = home favoured."""
    if home_line is None:
        return dict(line=None, edge=None, side="")
    line = round(home_line - points, 2)
    if market is None:
        return dict(line=line, edge=None, side="")
    edge = round(market - line, 2)
    return dict(line=line, edge=edge,
                side=home if edge >= 1 else (away if edge <= -1 else ""))


def annotate(results: list[dict], data: dict | None, week: int,
             depth_charts: dict | None = None) -> int:
    """Add the adjusted fields to each result in place, next to the raw ones.
    Returns how many games could be priced."""
    n = 0
    for r in results:
        r.update(walters_inj=None, edge_inj=None, bet_side_inj="",
                 inj_points=None, inj_notes=[])
        try:
            adj = home_adjustment(data, week, r["away"], r["home"],
                                  depth_charts)
        except Exception:
            adj = None
        if adj is None:
            continue
        a = adjusted(r["walters_home_line"], r["market_home_spread"],
                     adj["points"], r["home"], r["away"])
        r.update(walters_inj=a["line"], edge_inj=a["edge"],
                 bet_side_inj=a["side"], inj_points=adj["points"],
                 inj_notes=[adj["away_note"], adj["home_note"]])
        n += 1
    return n
