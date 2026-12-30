"""Kalshi prices for NFL games: winner, spread and total. Read-only, no key.

A game is one event per series, KXNFLSPREAD-27JAN03DENNE: the Eastern game
date, then away and home. Spreads and totals are ladders of yes/no contracts,
one per half point:

    KXNFLSPREAD-27JAN03DENNE-NE4    New England wins by over 3.5

The number in the ticker is rounded up, so the line comes from floor_strike.
There is no contract for "NE +3.5"; that is NO on Denver by over 3.5, which
costs 1 minus the yes bid. All prices here are before Kalshi's fees.
"""
from __future__ import annotations
import csv
import datetime as dt
import io
import re

import requests

from ..teams import resolve

URL = "https://external-api.kalshi.com/trade-api/v2/markets"
SERIES = {"winner": "KXNFLGAME", "spread": "KXNFLSPREAD",
          "total": "KXNFLTOTAL"}
FIELDS = ("At", "Week", "Away", "Home", "Kickoff", "Market", "Side", "Line",
          "Bid", "Ask", "Volume")
_EVENT = re.compile(r"^[A-Z]+-(\d{2}[A-Z]{3}\d{2})([A-Z]+)$")


def path_for(season: int, week: int) -> str:
    return f"kalshi/{int(season)}_wk{int(week):02d}.csv"


def _num(v):
    try:
        x = float(v)
        return None if x != x else x
    except (TypeError, ValueError):
        return None


def _team(code: str) -> str | None:
    return "LAR" if code == "LA" else resolve(code)     # the Rams in 2025


def find(keyed: dict, day: dt.date, away: str, home: str) -> tuple | None:
    """The key in `keyed` for this game. The date in a ticker is the one it
    was listed with, so a game moved by a day or two (every Week 18) keeps the
    old one. At the Super Bowl either team may come first."""
    for shift in (0, 1, -1, 2, -2):
        d = day + dt.timedelta(days=shift)
        for k in ((d, away, home), (d, home, away)):
            if k in keyed:
                return k
    return None


def event_game(event_ticker: str) -> tuple | None:
    """'KXNFLGAME-27JAN03DENNE' -> (date, 'DEN', 'NE')."""
    m = _EVENT.match(event_ticker or "")
    if not m:
        return None
    try:
        day = dt.datetime.strptime(m.group(1).title(), "%y%b%d").date()
    except ValueError:
        return None
    t = m.group(2)
    fits = {(_team(t[:i]), _team(t[i:])) for i in (2, 3)
            if len(t[:i]) <= 3 and len(t[i:]) <= 3}
    fits = {f for f in fits if all(f) and f[0] != f[1]}
    return (day, *fits.pop()) if len(fits) == 1 else None


def game_key(g: dict) -> tuple:
    """The same key from one of our games: its Eastern date and teams."""
    from zoneinfo import ZoneInfo
    k = dt.datetime.fromisoformat(g["date_utc"])
    return (k.astimezone(ZoneInfo("America/New_York")).date(), g["away"],
            g["home"])


def contracts(prices: dict, g: dict) -> list[dict]:
    """This game's contracts."""
    return prices.get(find(prices, *game_key(g))) or []


def parse(kind: str, markets: list[dict]) -> dict:
    """{(date, away, home): [contract]}, skipping anything unreadable."""
    out: dict = {}
    for m in markets:
        key = event_game(m.get("event_ticker"))
        bid, ask = (_num(m.get(f"yes_{x}_dollars")) for x in ("bid", "ask"))
        if not key or (bid is None and ask is None):
            continue
        line = _num(m.get("floor_strike"))
        if kind == "total":
            side = "Over"
        else:
            tail = str(m.get("ticker", "")).rsplit("-", 1)[-1]
            side = _team(tail.rstrip("0123456789."))
            if side not in key[1:]:             # a tie contract, or unknown
                continue
        if kind != "winner" and line is None:
            continue
        out.setdefault(key, []).append(dict(
            market=kind, side=side, line=None if kind == "winner" else line,
            bid=bid, ask=ask, volume=_num(m.get("volume_fp"))))
    return out


def fetch(timeout: int = 20) -> dict:
    """Every open NFL game: {(date, away, home): [contract]}. A series that
    fails is left out; all three failing raises."""
    out, errors = {}, []
    for kind, series in SERIES.items():
        try:
            cursor, markets = "", []
            for _ in range(20):
                r = requests.get(URL, timeout=timeout, params={
                    "series_ticker": series, "status": "open", "limit": 1000,
                    **({"cursor": cursor} if cursor else {})})
                r.raise_for_status()
                j = r.json()
                markets += j.get("markets") or []
                cursor = j.get("cursor")
                if not cursor:
                    break
            for k, v in parse(kind, markets).items():
                out.setdefault(k, []).extend(v)
        except Exception as e:
            errors.append(e)
    if len(errors) == len(SERIES):
        raise errors[0]
    return out


def spread_quote(listed: list[dict], side: str, line: float | None,
                 max_gap: float = 0.10) -> tuple[float, float] | None:
    """(line, cost) of the contract nearest to `side` at `line`, at most one
    point away. On a tie it takes the line that is easier to cover. Skips
    contracts with a wide bid-ask gap, where the price means little."""
    if line is None:
        return None
    found = []
    for c in listed or []:
        if c["market"] != "spread" or not c["bid"] or not c["ask"] \
                or c["ask"] >= 1 or c["ask"] - c["bid"] > max_gap + 1e-9:
            continue
        ours, cost = ((-c["line"], c["ask"]) if c["side"] == side
                      else (c["line"], 1 - c["bid"]))
        if abs(ours - line) <= 1:
            found.append((abs(ours - line), -ours, round(cost, 4)))
    if not found:
        return None
    _, neg, cost = min(found)
    return -neg, cost


def rows(games: list[dict], prices: dict, week: int, at: str) -> list[dict]:
    """File rows for these games."""
    return [dict(At=at, Week=week, Away=g["away"], Home=g["home"],
                 Kickoff=g["date_utc"], Market=c["market"], Side=c["side"],
                 Line=c["line"], Bid=c["bid"], Ask=c["ask"],
                 Volume=c["volume"])
            for g in games
            for c in sorted(contracts(prices, g), key=lambda c: (
                c["market"], c["side"], c["line"] or 0))]


def append(text: str | None, new: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=FIELDS, extrasaction="ignore",
                       lineterminator="\n")
    w.writeheader()
    w.writerows(list(csv.DictReader(io.StringIO(text or ""))) + new)
    return buf.getvalue()
