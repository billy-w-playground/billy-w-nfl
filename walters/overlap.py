"""Where the Formula and Walters land on the same side, and how that does.

Formula sides come from formula_log.picks, Walters sides from graded rows
(history.grade_snapshots or history.grade_weeks). Spreads only: the Walters
model has no totals.
"""
from __future__ import annotations

from .history import overall

AGREE, OPPOSITE = "Both agree", "Opposite sides"
F_ONLY, W_ONLY = "Formula only", "Walters only"


def _key(r: dict) -> tuple:
    return (r.get("season"), r["week"], r["away"], r["home"])


def _walters(g: dict, injured: bool) -> tuple[str, float, str]:
    """(side, size of edge, result) on the raw or injury-adjusted line."""
    if injured:
        return g.get("bet_inj") or "", abs(g.get("edge_inj") or 0), \
            g.get("result_inj") or ""
    return ((g.get("bet") or "").split() or [""])[0], \
        abs(g.get("edge") or 0), g.get("result") or ""


def join(formula: list[dict], walters: list[dict], min_edge: float = 1.0,
         injured: bool = False) -> list[dict]:
    """One row per game on which either method had a spread side.

    Only games BOTH methods could have bet are compared, so the groups are
    drawn from the same pool. 'Opposite sides' is graded on the Formula side;
    the Walters record there is its mirror image."""
    f = {_key(p): p for p in formula if p["market"] == "spread"}
    out = []
    for g in walters:
        p = f.get(_key(g))
        side, edge, res = _walters(g, injured)
        on = bool(side) and round(edge, 1) >= min_edge and res in ("W", "L", "P")
        if not p and not on:
            continue
        if p and on:
            kind = AGREE if p["side"] == side else OPPOSITE
        else:
            kind = F_ONLY if p else W_ONLY
        out.append(dict(
            season=g.get("season"), week=g["week"], away=g["away"],
            home=g["home"], group=kind,
            formula=(f"{p['side']} {p['line']:+.1f}" if p else ""),
            walters=(side if on else ""), edge=(round(edge, 1) if on else None),
            bets=(p["bets"] if p else None), money=(p["money"] if p else None),
            move=(p["move"] if p else ""), mv=(p["mv"] if p else None),
            score=g.get("score"),
            # An agreement is graded on the Walters row's own line: the saved
            # one for live picks, the close in a replay.
            result=(p["result"] if p and kind != AGREE else res),
            cover=(p.get("cover") if p and kind != AGREE else
                   g.get("cover_inj" if injured else "cover")),
            priced=g.get("timing") or g.get("ratings") or ""))
    return out


def _row(label: str, rows: list[dict], head: str) -> dict:
    o = overall(rows)
    return {head: label, "n": o["n"], "W": o["W"], "L": o["L"], "P": o["P"],
            "win_pct": o["win_pct"], "units": o["units"] if o["n"] else None}


def by_group(rows: list[dict]) -> list[dict]:
    return [_row(k, [r for r in rows if r["group"] == k], "Group")
            for k in (AGREE, F_ONLY, W_ONLY, OPPOSITE)]


def by_move(rows: list[dict]) -> list[dict]:
    """Agreements split by where the line went after opening."""
    a = [r for r in rows if r["group"] == AGREE]
    def cut(lo, hi):
        return [r for r in a if r["mv"] is not None and lo <= r["mv"] < hi]
    return [_row("Toward the side, or flat", cut(0, 99), "Line"),
            _row("Against by half a point", cut(-0.75, 0), "Line"),
            _row("Against by 1 to 2.5", cut(-2.75, -0.75), "Line"),
            _row("Against by 3 or more", cut(-99, -2.75), "Line"),
            _row("No opener found", [r for r in a if r["mv"] is None], "Line")]


def by_edge(rows: list[dict], cuts=(1, 2, 3, 4, 5)) -> list[dict]:
    a = [r for r in rows if r["group"] == AGREE]
    return [_row(f"{c}+", [r for r in a if r["edge"] >= c], "Walters edge")
            for c in cuts]


def verdict(rows: list[dict]) -> str:
    """Plain reading of the agreement record, with its uncertainty."""
    from math import sqrt
    o = overall([r for r in rows if r["group"] == AGREE])
    n = o["W"] + o["L"]
    if n < 20:
        return (f"{n} decided bet(s) is too few to say anything. A coin "
                "flip produces any record at this size.")
    p, z = o["W"] / n, 1.96
    mid = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    lo, hi = 100 * (mid - half), 100 * (mid + half)
    tail = ("The whole range is above the 52.4% breakeven." if lo > 52.4 else
            "The whole range is below the 52.4% breakeven." if hi < 52.4 else
            "Breakeven (52.4%) is inside that range, so this isn't proof "
            "either way.")
    return f"The true rate is plausibly anywhere from {lo:.0f}% to {hi:.0f}%. {tail}"
