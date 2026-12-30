"""The bets actually made: side, line, price and size, graded on the number
that was taken rather than the closing one.

One file per season, bets/<season>.csv, written from the app. The repo is
public, so size is kept in units and never in dollars.

Line is always from the bet's own side: PHI +3.5 is 3.5 with Side PHI, and a
total is just the number. Price is American odds at a sportsbook, or the
average cents paid per contract, fees included, on Kalshi.
"""
from __future__ import annotations
import base64
import csv
import datetime as dt
import io
import uuid

import requests

from . import snapshots as snap

FIELDS = ["Id", "LoggedAt", "Week", "Away", "Home", "Kickoff", "Market",
          "Side", "Line", "Venue", "Price", "Units", "Edge", "Formula"]
MARKETS = ("Spread", "Total", "Moneyline")
BOOK, KALSHI = "Sportsbook", "Kalshi"
UTC = dt.timezone.utc


def path_for(season: int) -> str:
    return f"bets/{int(season)}.csv"


def _num(v):
    try:
        f = float(v)
        return None if f != f else f
    except (TypeError, ValueError):
        return None


def _time(v):
    try:
        t = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=UTC)
    except ValueError:
        return None


# ---- one bet ---------------------------------------------------------------
def win_per_unit(venue: str, price) -> float | None:
    """Profit on one unit risked if the bet wins. None if the price is bad."""
    p = _num(price)
    if p is None:
        return None
    if venue == KALSHI:
        return (100 - p) / p if 0 < p < 100 else None
    if abs(p) < 100:
        return None
    return p / 100 if p > 0 else 100 / -p


def problem(row: dict) -> str:
    """Why this bet can't be logged, or ''."""
    if win_per_unit(row["Venue"], row["Price"]) is None:
        return ("Kalshi prices run from 1 to 99 cents."
                if row["Venue"] == KALSHI else
                "Sportsbook odds are -100 or lower, or +100 or higher.")
    if not (_num(row["Units"]) or 0) > 0:
        return "Units must be more than zero."
    if row["Market"] != "Moneyline" and _num(row["Line"]) is None:
        return "Enter the line you got."
    return ""


def edge_for(market: str, side: str, home: str, line, walters_home,
             market_home) -> float | None:
    """The model's edge on the side that was bet. Spreads use the line that
    was taken; a moneyline uses the board's spread. Negative: the model
    likes the other team. Totals have none."""
    w = _num(walters_home)
    if w is None or market == "Total":
        return None
    if market == "Moneyline":
        m = _num(market_home)
        if m is None:
            return None
        line = m if side == home else -m
    line = _num(line)
    if line is None:
        return None
    return round(line - w if side == home else line + w, 2)


def label(r: dict) -> str:
    line = _num(r.get("Line"))
    if r["Market"] == "Moneyline" or line is None:
        return f"{r['Side']} ML"
    return (f"{r['Side']} {line:g}" if r["Market"] == "Total"
            else f"{r['Side']} {line:+g}")


def price_txt(r: dict) -> str:
    p = _num(r.get("Price"))
    if p is None:
        return ""
    return f"{p:g}¢" if r["Venue"] == KALSHI else f"{p:+g}"


# ---- the file --------------------------------------------------------------
def from_csv(text: str | None) -> list[dict]:
    return list(csv.DictReader(io.StringIO(text))) if text else []


def to_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=FIELDS, extrasaction="ignore")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def load(repo: str, token: str, season: int) -> list[dict]:
    return from_csv(snap.get_existing(repo, token, path_for(season))[1])


def _change(repo, token, season, edit, message, timeout=20) -> bool:
    """Read, edit, write. If something else was committed in between, read
    again, so no bet is ever dropped. edit(rows) -> new rows, or None."""
    path = path_for(season)
    for attempt in range(4):
        sha, text = snap.get_existing(repo, token, path, timeout)
        rows = edit(from_csv(text))
        if rows is None:
            return False
        payload = {"message": message, "content":
                   base64.b64encode(to_csv(rows).encode()).decode()}
        if sha:
            payload["sha"] = sha
        r = requests.put(f"{snap.API}/repos/{repo}/contents/{path}",
                         headers=snap._headers(token), json=payload,
                         timeout=timeout)
        if r.status_code in (409, 422) and attempt < 3:
            continue
        r.raise_for_status()
        return True
    return False


def add(repo: str, token: str, season: int, row: dict, now=None) -> bool:
    """Log one bet. False if the same bet went in within two minutes, which
    is a double tap."""
    now = now or dt.datetime.now(UTC)
    new = {k: "" if row.get(k) is None else row.get(k) for k in FIELDS}
    new["Id"] = uuid.uuid4().hex[:8]
    new["LoggedAt"] = f"{now:%Y-%m-%dT%H:%M:%SZ}"
    same = [k for k in FIELDS if k not in ("Id", "LoggedAt", "Edge",
                                           "Formula")]

    def edit(rows):
        for r in rows:
            t = _time(r["LoggedAt"])
            if t and now - t < dt.timedelta(minutes=2) \
                    and all(str(r[k]) == str(new[k]) for k in same):
                return None
        return rows + [new]
    return _change(repo, token, season, edit,
                   f"Bet {season} wk{new['Week']}: {label(new)}")


def remove(repo: str, token: str, season: int, bet_id: str) -> bool:
    def edit(rows):
        keep = [r for r in rows if r["Id"] != bet_id]
        return keep if len(keep) < len(rows) else None
    return _change(repo, token, season, edit, f"Remove bet {bet_id}")


# ---- grading ---------------------------------------------------------------
def grade(rows: list[dict], closing: dict, formula: list[dict] = ()
          ) -> list[dict]:
    """Each bet with result, units won and points of closing-line value.

    closing: datasources.closing.closing_lines. formula: formula_log.picks,
    used only where the bet carries no Formula flag of its own."""
    f_side = {(p["week"], p["away"], p["home"], p["market"]): p["side"]
              for p in formula}
    f_games = {k[:3] for k in closing if closing[k].get("home_score")
               is not None}
    out = []
    for r in rows:
        try:
            key = (int(r["Week"]), r["Away"], r["Home"])
        except (KeyError, ValueError):
            continue
        c = closing.get(key) or {}
        line, units = _num(r["Line"]), _num(r["Units"]) or 0
        is_home = r["Side"] == r["Home"]
        hs, as_ = c.get("home_score"), c.get("away_score")

        by = None                       # points the bet won by
        if hs is not None and as_ is not None:
            if r["Market"] == "Total":
                over = hs + as_ - line
                by = over if r["Side"] == "Over" else -over
            else:
                by = (hs - as_) if is_home else (as_ - hs)
                if r["Market"] == "Spread":
                    by += line
        res = "" if by is None else ("P" if abs(by) < 1e-9
                                     else "W" if by > 0 else "L")
        won = {"W": units * (win_per_unit(r["Venue"], r["Price"]) or 0),
               "L": -units, "P": 0.0}.get(res)

        clv = None                      # + = better number than the close
        if r["Market"] == "Spread" and c.get("home_spread") is not None:
            clv = line - (c["home_spread"] if is_home else -c["home_spread"])
        elif r["Market"] == "Total" and c.get("total") is not None:
            clv = (c["total"] - line if r["Side"] == "Over"
                   else line - c["total"])
        if not res:                     # the close isn't known until kickoff
            clv = None

        on_f = {"1": True, "0": False}.get(str(r.get("Formula") or ""))
        if on_f is None and formula and key in f_games:
            m = "total" if r["Market"] == "Total" else "spread"
            on_f = f_side.get(key + (m,)) == r["Side"]
        t, k = _time(r["LoggedAt"]), _time(r["Kickoff"])
        out.append(dict(
            r, week=key[0], result=res, by=by, units=units, won=won, clv=clv,
            edge=_num(r.get("Edge")), formula=on_f,
            late=not (t and k and t < k),
            score="" if by is None else f"{as_:.0f}-{hs:.0f}"))
    return out


def totals(rows: list[dict]) -> dict:
    """Record, units and return. Breakeven comes from the prices paid."""
    d = [r for r in rows if r["result"]]
    w, l, p = (sum(1 for r in d if r["result"] == x) for x in "WLP")
    risk = sum(r["units"] for r in d if r["result"] != "P")
    won = sum(r["won"] for r in d)
    clv = [r["clv"] for r in d if r["clv"] is not None]
    need = [1 / (1 + (win_per_unit(r["Venue"], r["Price"]) or 0)) for r in d]
    return dict(W=w, L=l, P=p, n=len(d), units=round(won, 2),
                win_pct=round(100 * w / (w + l), 1) if w + l else None,
                roi=round(100 * won / risk, 1) if risk else None,
                clv=round(sum(clv) / len(clv), 2) if clv else None,
                breakeven=round(100 * sum(need) / len(need), 1)
                if need else None)


def cuts(rows: list[dict], min_edge: float) -> list[tuple[str, dict]]:
    """The record sliced by what the bet was based on."""
    def big(r):
        return r["edge"] is not None and round(r["edge"], 1) >= min_edge
    return [(n, totals([r for r in rows if f(r)])) for n, f in (
        (f"Walters {min_edge:g}+ and Formula",
         lambda r: big(r) and r["formula"]),
        (f"Walters {min_edge:g}+, no Formula",
         lambda r: big(r) and not r["formula"]),
        ("Formula, smaller edge or total",
         lambda r: r["formula"] and not big(r)),
        ("Neither", lambda r: not r["formula"] and not big(r)),
        (BOOK, lambda r: r["Venue"] == BOOK),
        (KALSHI, lambda r: r["Venue"] == KALSHI))]
