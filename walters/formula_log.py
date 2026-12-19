"""Formula record — every side the Formula would have flagged, graded.

scoresandodds keeps each past week's final bets%/money% at ?week=, so the
record can be rebuilt for the whole season without anything having been
logged at the time. The splits are archived to formula/<season>_splits.csv
in case the site ever stops serving old weeks.

Opening lines come from ESPN's per-event odds (datasources/openers.py), so the
line-movement rule can be applied to past weeks too.

LIMITS, both shown in the app:
  * These are the FINAL percentages at kickoff. A side that qualified on
    Saturday and not at kickoff is missing, and the reverse.
  * ESPN's "open" looks like the first number the book ever posted, often
    weeks ahead, not that week's opener (Miami "opened" +5.5 and closed +16.5
    in week 14 of 2026). So the line rule drops more than it should.
"""
from __future__ import annotations
import csv
import io
from pathlib import Path

from .datasources.splits import (ML_BONUS, ML_CAUTION, ML_PCTS,
                                 formula_signal, ml_mark, moneyline)

PCTS = ("away_bets_pct", "home_bets_pct", "away_money_pct", "home_money_pct",
        "over_bets_pct", "under_bets_pct", "over_money_pct",
        "under_money_pct")
LINES = ("open_home_spread", "close_home_spread", "open_total",
         "close_total")
FIELDS = (("week", "away", "home", "home_spread", "total_line") + PCTS + LINES
          + ML_PCTS)


def path_for(season: int) -> str:
    return f"formula/{int(season)}_splits.csv"


def _num(v):
    try:
        x = float(v)
        return None if x != x else x
    except (TypeError, ValueError):
        return None


def to_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=FIELDS, extrasaction="ignore",
                       lineterminator="\n")
    w.writeheader()
    w.writerows(sorted(rows, key=lambda r: (int(r["week"]), r["away"])))
    return buf.getvalue()


def from_csv(text: str) -> list[dict]:
    out = []
    for r in csv.DictReader(io.StringIO(text or "")):
        row = {k: _num(r.get(k)) for k in FIELDS}
        row.update(week=int(r["week"]), away=r["away"], home=r["home"])
        out.append(row)
    return out


def load_local(season: int) -> list[dict]:
    p = Path(__file__).resolve().parent.parent / path_for(season)
    try:
        return from_csv(p.read_text()) if p.is_file() else []
    except Exception:
        return []


def week_rows(week: int, splits: dict) -> list[dict]:
    return [dict({k: s.get(k) for k in FIELDS}, week=int(week),
                 away=a, home=h) for (a, h), s in splits.items()]


def gather(season: int, weeks: list[int], fetch, archived: list[dict],
           finished: set[int]) -> tuple[list[dict], list[int]]:
    """(rows, weeks that could not be read). A finished week already in the
    archive is not fetched again."""
    from concurrent.futures import ThreadPoolExecutor
    have: dict[int, list[dict]] = {}
    for r in archived:
        have.setdefault(r["week"], []).append(r)
    todo = [w for w in weeks if not (w in have and w in finished)]

    def one(w):
        try:
            return w, week_rows(w, fetch(season, w))
        except Exception:
            return w, []
    with ThreadPoolExecutor(max_workers=3) as ex:
        for w, rows in ex.map(one, todo):
            if rows:
                have[w] = rows
    missing = [w for w in weeks if not have.get(w)]
    return [r for w in weeks for r in have.get(w, [])], missing


def add_openers(rows: list[dict], closing: dict, fetch_many) -> int:
    """Fill in opening/closing lines for finished games that lack them, in
    place. Returns how many finished games still have none."""
    def done(r):
        c = closing.get((r["week"], r["away"], r["home"])) or {}
        return c.get("home_score") is not None and c.get("espn_id")
    todo = {i: closing[(r["week"], r["away"], r["home"])]["espn_id"]
            for i, r in enumerate(rows)
            if r.get("open_home_spread") is None and done(r)}
    got = fetch_many(todo) if todo else {}
    for i, o in got.items():
        rows[i].update(o)
    return len(todo) - len(got)


def line_ok(move: float | None, max_against: float | None) -> bool:
    """Is the line move acceptable for this side? move is points toward the
    side (negative = against). Flat always passes, and so does a game with no
    opener to check. max_against=None ignores line movement."""
    return (max_against is None or move is None
            or move >= -max_against - 1e-9)


def picks(rows: list[dict], closing: dict, max_against: float | None = 0.5,
          max_bets: float = 40.0, max_money: float = 40.0,
          min_diff: float = 1.0) -> list[dict]:
    """Every qualifying side of every finished game, graded at the close.

    max_against is the live screen's line rule (see line_ok). A game with no
    opener on record is kept, marked 'not checked'."""
    out = []
    for r in rows:
        key = (r["week"], r["away"], r["home"])
        cl = closing.get(key) or {}
        hs, as_ = cl.get("home_score"), cl.get("away_score")
        if hs is None or as_ is None:
            continue
        spread = cl.get("home_spread")
        spread = r.get("home_spread") if spread is None else spread
        total = cl.get("total")
        total = r.get("total_line") if total is None else total
        # Open and close from the same book, not the grading line.
        o, c = r.get("open_home_spread"), r.get("close_home_spread")
        mv_h = None if None in (o, c) else round(o - c, 1)
        o, c = r.get("open_total"), r.get("close_total")
        mv_o = None if None in (o, c) else round(c - o, 1)
        margin, points = hs - as_, hs + as_
        sides = []
        if spread is not None:
            sides += [("spread", r["away"], "away", -spread,
                       -(margin + spread), None if mv_h is None else -mv_h),
                      ("spread", r["home"], "home", spread,
                       margin + spread, mv_h)]
        if total is not None:
            sides += [("total", "Over", "over", total, points - total, mv_o),
                      ("total", "Under", "under", total, total - points,
                       None if mv_o is None else -mv_o)]
        for market, side, k, line, cover, mv in sides:
            sig = formula_signal(r.get(f"{k}_bets_pct"),
                                 r.get(f"{k}_money_pct"),
                                 max_money, min_diff, max_bets, mv)
            if not sig or not line_ok(mv, max_against):
                continue
            mv = 0.0 if mv == 0 else mv                  # no "-0.0"
            mb, mm = moneyline(r, k) if market == "spread" else (None, None)
            out.append(dict(
                season=r.get("season"),
                week=r["week"], away=r["away"], home=r["home"],
                market=market, side=side, line=line,
                bets=sig["bets_pct"], money=sig["money_pct"],
                diff=sig["differential"],
                move=("not checked" if mv is None else f"{mv:+.1f}"), mv=mv,
                ml_bets=mb, ml_money=mm,
                ml=ml_mark(mb, mm, max_money, min_diff, max_bets),
                score=f"{as_:.0f}-{hs:.0f}", cover=round(cover, 1),
                result="P" if abs(cover) < 1e-9 else ("W" if cover > 0
                                                      else "L")))
    return out


def unread(rows: list[dict]) -> int:
    """Games whose spread or total split is still incomplete."""
    return sum(1 for r in rows
               if any(r.get(k) is None for k in PCTS))


def ml_table(spreads: list[dict]) -> list[dict]:
    """Formula spread record by what the moneyline was doing."""
    from .history import overall
    known = [g for g in spreads if g.get("ml_money") is not None]
    out = []
    for label, rows in (
            (f"{ML_BONUS} passes the Formula too",
             [g for g in known if g["ml"] == ML_BONUS]),
            ("Doesn't pass", [g for g in known if g["ml"] == ""]),
            (f"{ML_CAUTION} most money on our side",
             [g for g in known if g["ml"] == ML_CAUTION]),
            ("No moneyline data",
             [g for g in spreads if g.get("ml_money") is None])):
        o = overall(rows)
        out.append({"Moneyline": label, "n": o["n"], "W": o["W"],
                    "L": o["L"], "P": o["P"], "win_pct": o["win_pct"]})
    return out


def diff_table(graded: list[dict]) -> list[dict]:
    """Record by size of the money-minus-bets gap."""
    from .history import overall
    out = []
    for lo, hi in ((1, 5), (5, 10), (10, 20), (20, 101)):
        o = overall([g for g in graded if lo <= g["diff"] < hi])
        out.append({"Gap": f"{lo}-{hi}" if hi < 101 else f"{lo}+",
                    "n": o["n"], "W": o["W"], "L": o["L"], "P": o["P"],
                    "win_pct": o["win_pct"]})
    return out
