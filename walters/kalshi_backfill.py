"""Fill in Kalshi prices for games that were never logged live.

    python -m walters.kalshi_backfill 2025 2026

Writes the same kalshi/<season>_wk<NN>.csv files as the auto-save job, one row
per contract, using the last quote at least 15 minutes before kickoff. Only
contracts within RANGE points of the closing line are kept. Volume is left
blank, because Kalshi's figure for a settled market includes in-game trading.
Games already in a file are skipped, so it is safe to run again.
"""
from __future__ import annotations
import csv
import datetime as dt
import io
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from .asof import URL as GAMES_URL
from .datasources import kalshi
from .datasources.closing import _t

BASE = "https://external-api.kalshi.com/trade-api/v2"
ROOT = Path(__file__).resolve().parent.parent
RANGE = 3.6
LEAD = 15 * 60
ET = ZoneInfo("America/New_York")


def get(path: str, **params):
    """One request. When Kalshi says to slow down it also says for how long,
    so wait that long before asking again."""
    for _ in range(40):
        r = requests.get(BASE + path, params=params, timeout=30)
        if r.status_code != 429 and r.status_code < 500:
            break
        time.sleep(1 + (kalshi._num(r.headers.get("x-ratelimit-reset")) or 5))
    r.raise_for_status()
    return r.json()


def listing(series: str) -> dict:
    """{ticker: (market, is it in the archive?)} for every settled market."""
    out = {}
    for path, extra, old in (("/historical/markets", {}, True),
                             ("/markets", {"status": "settled"}, False)):
        cursor = ""
        while True:
            j = get(path, series_ticker=series, limit=1000, **extra,
                    **({"cursor": cursor} if cursor else {}))
            for m in j.get("markets") or []:
                out[m["ticker"]] = (m, old)
            cursor = j.get("cursor")
            if not cursor:
                break
    return out


def quote(ticker: str, series: str, old: bool, kick: int) -> tuple | None:
    """(time, bid, ask) from the last candle that closed LEAD seconds before
    kickoff or earlier: by the minute, then by the hour if it was quiet."""
    path = (f"/historical/markets/{ticker}/candlesticks" if old else
            f"/series/{series}/markets/{ticker}/candlesticks")
    for interval, back in ((1, 3 * 3600), (60, 24 * 3600)):
        j = get(path, start_ts=kick - back, end_ts=kick - LEAD,
                period_interval=interval)
        for c in reversed(j.get("candlesticks") or []):
            def close(k):
                d = c.get(k) or {}
                return kalshi._num(d.get("close_dollars", d.get("close")))
            bid, ask = close("yes_bid"), close("yes_ask")
            if c["end_period_ts"] <= kick - LEAD and None not in (bid, ask):
                return c["end_period_ts"], bid, ask
    return None


def games(seasons: list[int]) -> dict:
    """{(Eastern date, away, home): finished game}"""
    r = requests.get(GAMES_URL, timeout=60)
    r.raise_for_status()
    out = {}
    for g in csv.DictReader(io.StringIO(r.text)):
        if int(g["season"]) not in seasons or g["game_type"] == "PRE" \
                or g["home_score"] in ("", "NA") or not g["gametime"]:
            continue
        k = dt.datetime.fromisoformat(
            f"{g['gameday']}T{g['gametime']}").replace(tzinfo=ET)
        out[(k.date(), _t(g["away_team"]), _t(g["home_team"]))] = dict(
            season=int(g["season"]), week=int(g["week"]), kick=k,
            spread=-float(g["spread_line"]), total=float(g["total_line"]),
            home=int(g["home_score"]), away=int(g["away_score"]))
    return out


def main(seasons: list[int]) -> None:
    sched = games(seasons)
    print(f"{len(sched)} finished games", flush=True)
    done = set()
    for s in seasons:
        for p in (ROOT / "kalshi").glob(f"{s}_wk*.csv"):
            done |= {(s, r["Week"], r["Away"], r["Home"])
                     for r in csv.DictReader(p.open())}
    jobs, seen, checked, wrong = [], {}, 0, []
    for kind, series in kalshi.SERIES.items():
        ms = listing(series)
        print(f"{series}: {len(ms)} settled markets", flush=True)
        for ticker, (m, old) in ms.items():
            key = kalshi.event_game(m.get("event_ticker"))
            key = key and kalshi.find(sched, *key)
            g = sched.get(key)
            c = g and kalshi.parse(kind, [dict(m, yes_bid_dollars="0",
                                               yes_ask_dollars="1")])
            if not c:
                continue
            c = next(iter(c.values()))[0]
            seen.setdefault(kind, set()).add(key)
            # Our reading of a contract must settle the way Kalshi settled it.
            margin = g["home"] - g["away"]
            if c["side"] == key[1]:
                margin = -margin
            hit = (g["home"] + g["away"] > c["line"] if kind == "total"
                   else margin > (c["line"] or 0))
            if m.get("result") in ("yes", "no") and (kind != "winner"
                                                     or margin):
                checked += 1
                if hit != (m["result"] == "yes"):
                    wrong.append(ticker)
            if (g["season"], str(g["week"]), key[1], key[2]) in done:
                continue
            mid = (g["total"] if kind == "total" else
                   -g["spread"] if c["side"] == key[2] else g["spread"])
            if kind == "winner" or abs(c["line"] - mid) <= RANGE:
                jobs.append((key, g, c, ticker, series, old))
    print("games found:", {k: len(v) for k, v in seen.items()},
          f"| settlement check: {checked - len(wrong)}/{checked} agree",
          wrong[:8], flush=True)
    print(f"{len(jobs)} contracts to price", flush=True)

    def one(j):
        key, g, c, ticker, series, old = j
        try:
            q = quote(ticker, series, old, int(g["kick"].timestamp()))
        except Exception as e:
            return j, None, f"{type(e).__name__}: {e}"[:90]
        return j, q, "" if q else "no quote"
    rows, bad = {}, {}
    with ThreadPoolExecutor(max_workers=2) as ex:
        for n, (j, q, why) in enumerate(ex.map(one, jobs), 1):
            if n % 1000 == 0:
                print(f"  {n} done, {sum(bad.values())} without a price",
                      flush=True)
            key, g, c, *_ = j
            if not q:
                bad[why] = bad.get(why, 0) + 1
                continue
            at = dt.datetime.fromtimestamp(q[0], dt.timezone.utc)
            rows.setdefault((g["season"], g["week"]), []).append(dict(
                At=f"{at:%Y-%m-%dT%H:%MZ}", Week=g["week"], Away=key[1],
                Home=key[2], Kickoff=g["kick"].astimezone(
                    dt.timezone.utc).isoformat(), Market=c["market"],
                Side=c["side"], Line=c["line"], Bid=q[1], Ask=q[2],
                Volume=None))
    print("without a price:", dict(sorted(
        bad.items(), key=lambda x: -x[1])[:6]), flush=True)
    for (s, w), new in sorted(rows.items()):
        p = ROOT / kalshi.path_for(s, w)
        p.parent.mkdir(exist_ok=True)
        new.sort(key=lambda r: (r["Kickoff"], r["Away"], r["Market"],
                                r["Side"], r["Line"] or 0))
        p.write_text(kalshi.append(p.read_text() if p.is_file() else None,
                                   new))
        print(f"{p.name}: +{len(new)} contracts, "
              f"{len({(r['Away'], r['Home']) for r in new})} games",
              flush=True)


if __name__ == "__main__":
    main([int(a) for a in sys.argv[1:]] or [2025, 2026])
