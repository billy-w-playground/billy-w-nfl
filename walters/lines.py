"""A running log of this week's lines and splits: lines/<season>_wk<NN>.csv.

The auto-save job adds a snapshot once a day and again just before each
kickoff. The first one of the week is a true same-week opener, which no free
source keeps for past games (ESPN's "open" is often weeks old), and the rest
show what the splits looked like midweek, when bets actually get made.
"""
from __future__ import annotations
import csv
import io
from pathlib import Path

from .datasources.splits import ML_PCTS

PCTS = ("away_bets_pct", "home_bets_pct", "away_money_pct", "home_money_pct",
        "over_bets_pct", "under_bets_pct", "over_money_pct",
        "under_money_pct") + ML_PCTS
FIELDS = ("At", "Week", "Away", "Home", "Kickoff", "Spread (Home)",
          "Total") + PCTS
DIR = "lines"


def path_for(season: int, week: int) -> str:
    return f"{DIR}/{int(season)}_wk{int(week):02d}.csv"


def _num(v):
    try:
        x = float(v)
        return None if x != x else x
    except (TypeError, ValueError):
        return None


def snapshot(games: list[dict], splits: dict, week: int, at: str) -> list[dict]:
    """One row per game that hasn't started."""
    out = []
    for g in games:
        if g.get("state") != "pre":
            continue
        s = splits.get((g["away"], g["home"])) or {}
        out.append(dict({k: s.get(k) for k in PCTS}, At=at, Week=week,
                        Away=g["away"], Home=g["home"],
                        Kickoff=g["date_utc"],
                        **{"Spread (Home)": g["market_home_spread"],
                           "Total": g["over_under"]}))
    return out


def append(text: str | None, rows: list[dict]) -> str:
    """Rewrites the whole file, so a column added later lines up with rows
    logged before it existed."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=FIELDS, extrasaction="ignore",
                       lineterminator="\n")
    w.writeheader()
    w.writerows(list(csv.DictReader(io.StringIO(text or ""))) + rows)
    return buf.getvalue()


def last_at(text: str | None) -> str:
    rows = list(csv.DictReader(io.StringIO(text or "")))
    return max((r["At"] for r in rows), default="")


def week_lines(text: str | None) -> dict:
    """{(away, home): first and last line of the week}, same book, taken from
    snapshots before kickoff that actually had a number."""
    out: dict = {}
    for r in sorted(csv.DictReader(io.StringIO(text or "")),
                    key=lambda r: r["At"]):
        o = out.setdefault((r["Away"], r["Home"]), {})
        for col, name in (("Spread (Home)", "home_spread"), ("Total", "total")):
            v = _num(r.get(col))
            if v is not None:
                o.setdefault(f"open_{name}", v)
                o[f"close_{name}"] = v
    return out


def apply_openers(results: list[dict], season: int, week: int) -> int:
    """Swap ESPN's opener for our own same-week one where there is one.
    Returns how many games now have a same-week opener."""
    ours = load_local(season, week)
    n = 0
    for r in results:
        o = ours.get((r["away"], r["home"])) or {}
        if "open_home_spread" in o:
            r["open_home_spread"] = o["open_home_spread"]
            r["open_total"] = o.get("open_total")
            n += 1
    return n


def load_local(season: int, week: int) -> dict:
    p = Path(__file__).resolve().parent.parent / path_for(season, week)
    try:
        return week_lines(p.read_text()) if p.is_file() else {}
    except Exception:
        return {}
