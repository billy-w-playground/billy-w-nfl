"""Backtest / self-grading: how do Walters edges actually perform?

For any completed week, ESPN's scoreboard carries both the final score and
the market spread, so the app can re-run the model and grade every pick
against the number without storing anything.

METHODOLOGICAL WARNING (surfaced in the UI too): power ratings are fetched
CURRENT, not as-of that week. Sonny Moore's ratings for Week 6 already
reflect Weeks 1-5 results, so grading past weeks with today's ratings gives
the model information it would not have had — look-ahead bias that flatters
the record. Treat backtested numbers as a sanity check on the FACTOR logic,
not as proof of edge. An honest forward record needs a weekly snapshot of
the board, which the Walters tab's download button produces.
"""
from __future__ import annotations

from .pipeline import run_week


def grade_pick(bet_side: str, home: str, away: str, market_home_spread: float,
               home_score: int, away_score: int) -> str | None:
    """Return 'W' / 'L' / 'P' for the bet against the number."""
    if not bet_side or market_home_spread is None:
        return None
    margin = home_score - away_score
    if bet_side == home:
        result = margin + market_home_spread
    else:
        result = -margin - market_home_spread
    if abs(result) < 1e-9:
        return "P"
    return "W" if result > 0 else "L"


def grade_weeks(season: int, weeks: list[int], sonny: dict[str, float],
                hfa: float, factor_scale: float,
                sb_winner: str | None, sb_loser: str | None,
                repo: str = "") -> list[dict]:
    """Re-run and grade every completed game in the given weeks.

    If a week has a committed ratings file (ratings/<season>_wk<NN>.csv), it
    is used for that week — those weeks are graded with the ratings the model
    actually had, so they carry NO look-ahead bias."""
    from .ratings import load_from_repo

    graded: list[dict] = []
    for wk in weeks:
        file_r = load_from_repo(repo, season, wk) if repo else None
        wk_sonny = None if file_r else sonny
        if not file_r and not wk_sonny:
            continue
        try:
            results = run_week(season, wk, file_r, wk_sonny, odds_lookup=None,
                               hfa=hfa, factor_scale=factor_scale,
                               sb_winner=sb_winner, sb_loser=sb_loser,
                               fetch_weather=False, injuries={})
        except Exception:
            continue
        for r in results:
            if not r.get("completed_scores"):
                continue
            hs, as_ = r["home_score"], r["away_score"]
            res = grade_pick(r["bet_side"], r["home"], r["away"],
                             r["market_home_spread"], hs, as_)
            if res is None:
                continue
            graded.append(dict(
                week=wk, ratings="file" if file_r else "current",
                away=r["away"], home=r["home"],
                bet=r["bet_side"], edge=r["edge"],
                walters=r["walters_home_line"],
                market=r["market_home_spread"],
                score=f"{as_}-{hs}", result=res,
            ))
    return graded


# Split at 4 and 5 because those are the thresholds actually in use on the
# Best Bets screen — the buckets should answer "what does my cutoff buy me".
EDGE_BUCKETS = [(1, 2), (2, 3), (3, 4), (4, 5), (5, 8), (8, 99)]


def _label(lo, hi) -> str:
    return f"{lo}-{hi} pts" if hi < 99 else f"{lo}+ pts"


def _decided(graded: list[dict]) -> list[dict]:
    """Rows that actually carry a W/L/P. include_unbet rows do not."""
    return [g for g in graded if g.get("result") in ("W", "L", "P")]


def bucket_stats(graded: list[dict]) -> list[dict]:
    """Win% by absolute-edge bucket — the core question: bigger edge, better?"""
    rows = []
    for lo, hi in EDGE_BUCKETS:
        sel = [g for g in _decided(graded)
               if g["edge"] is not None and lo <= abs(g["edge"]) < hi]
        w = sum(1 for g in sel if g["result"] == "W")
        l = sum(1 for g in sel if g["result"] == "L")
        p = sum(1 for g in sel if g["result"] == "P")
        decided = w + l
        rows.append(dict(
            bucket=_label(lo, hi), n=len(sel), W=w, L=l, P=p,
            win_pct=round(100 * w / decided, 1) if decided else None,
        ))
    return rows


def bucket_cover_stats(graded: list[dict]) -> list[dict]:
    """Average points covered by, per edge bucket.

    Win rate throws away magnitude: a 10-point cover and a half-point cover
    are both one W. Keeping the size means each game carries more
    information, so the shape of the edge/outcome relationship firms up on a
    smaller sample. It is NOT independent evidence — if the model has skill,
    cover margin rising with edge is close to arithmetic.
    """
    rows = []
    for lo, hi in EDGE_BUCKETS:
        sel = [g["cover"] for g in graded
               if g.get("cover") is not None and g["edge"] is not None
               and lo <= abs(g["edge"]) < hi]
        rows.append(dict(
            bucket=_label(lo, hi), n=len(sel),
            avg_cover=round(sum(sel) / len(sel), 2) if sel else None,
            median_cover=(round(sorted(sel)[len(sel) // 2], 2) if sel else None),
            beat_line=sum(1 for c in sel if c > 0),
        ))
    return rows


def residual_stats(rows: list[dict], key: str = "resid") -> dict:
    """Model error: actual home margin minus the predicted one.

    bias  — mean signed error. Positive means home teams beat the
            prediction on average; a model with no systematic lean sits
            near zero.
    mae   — typical miss, in points.
    sd    — the honest width of the model's uncertainty. This is the number
            that converges fast: a few dozen games pins it down, where an
            ATS win rate needs hundreds. Compare it against the same figure
            for the closing line (key='mkt_resid') — a model no more
            accurate than the market has no prediction edge, whatever its
            record looks like so far.
    """
    v = [r[key] for r in rows if r.get(key) is not None]
    if not v:
        return dict(n=0, bias=None, mae=None, sd=None)
    n = len(v)
    mean = sum(v) / n
    var = sum((x - mean) ** 2 for x in v) / n
    return dict(n=n, bias=round(mean, 2),
                mae=round(sum(abs(x) for x in v) / n, 2),
                sd=round(var ** 0.5, 2))


def residual_histogram(rows: list[dict], key: str = "resid",
                       width: int = 5, span: int = 35) -> list[dict]:
    """Counts of model error in fixed-width bins, for a bar chart."""
    v = [r[key] for r in rows if r.get(key) is not None]
    edges = list(range(-span, span + width, width))
    out = []
    for lo in edges[:-1]:
        hi = lo + width
        if lo == edges[0]:
            n = sum(1 for x in v if x < hi)
        elif hi == edges[-1]:
            n = sum(1 for x in v if x >= lo)
        else:
            n = sum(1 for x in v if lo <= x < hi)
        out.append(dict(bin=f"{lo:+d}", n=n))
    return out


def at_least(graded: list[dict], min_edge: float) -> list[dict]:
    """Picks whose absolute edge is >= min_edge. Absolute, because a -6 edge
    on the away side is the same size disagreement as +6 on the home side."""
    return [g for g in graded
            if g.get("edge") is not None and abs(g["edge"]) >= min_edge]


def overall(graded: list[dict]) -> dict:
    graded = _decided(graded)
    w = sum(1 for g in graded if g["result"] == "W")
    l = sum(1 for g in graded if g["result"] == "L")
    p = sum(1 for g in graded if g["result"] == "P")
    decided = w + l
    # -110 juice: risk 1.1 to win 1.0
    units = round(w * 1.0 - l * 1.1, 2)
    return dict(W=w, L=l, P=p, n=len(graded),
                win_pct=round(100 * w / decided, 1) if decided else None,
                units=units,
                breakeven=52.4)


# --- was the row priced before kickoff? -----------------------------------
# A row's Walters line is only a real prediction if it was computed from
# ratings that did not yet know the result. Repair (Source=backfill) and any
# save made after kickoff can fail that test: Sonny Moore updates after games,
# so a line priced afterwards is a line priced with the score in hand.
#
#   pre         first saved before its own kickoff
#   pinned      saved after kickoff, but priced off that week's ratings
#               archive, which was committed before kickoff — same line
#   after       priced after kickoff off ratings that may include the result
#   unverified  no save time on record (an older save the audit hasn't seen)
#
# Only pre and pinned count toward the record.
COUNTED = ("pre", "pinned")
AUDIT_PATH = "audit/{season}_save_times.csv"


def _ts(v):
    """'2026-12-20T18:00Z' / '...:00Z' / '+00:00' -> aware datetime, or None."""
    import datetime as _dt
    if not v:
        return None
    try:
        t = _dt.datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=_dt.timezone.utc)
    except ValueError:
        return None


def parse_audit(text: str) -> dict:
    """{(week, away, home): timing} from an audit CSV."""
    import csv as _csv
    import io as _io
    out = {}
    for r in _csv.DictReader(_io.StringIO(text or "")):
        try:
            out[(int(r["Week"]), r["Away"], r["Home"])] = r["Timing"]
        except (KeyError, ValueError):
            continue
    return out


def load_audit(season: int, repo: str = "", branch: str = "main",
               timeout: int = 15) -> dict:
    """The one-time audit of saves made before rows carried their own save
    time. Local checkout first, then the repo's raw URL. Empty if missing."""
    from pathlib import Path
    rel = AUDIT_PATH.format(season=season)
    p = Path(__file__).resolve().parent.parent / rel
    if p.is_file():
        return parse_audit(p.read_text())
    if repo:
        try:
            import requests
            r = requests.get(f"https://raw.githubusercontent.com/{repo}/"
                             f"{branch}/{rel}", timeout=timeout)
            if r.ok:
                return parse_audit(r.text)
        except Exception:
            pass
    return {}


def row_timing(row: dict, week: int, audit: dict | None = None) -> str:
    """Timing verdict for one saved row. A row's own SavedAt/Kickoff stamps
    win; then the audit; then Source=backfill is known-after."""
    saved, kick = _ts(row.get("SavedAt")), _ts(row.get("Kickoff"))
    if saved and kick:
        return "pre" if saved < kick else "after"
    t = (audit or {}).get((int(week), row.get("Away"), row.get("Home")))
    if t:
        return t
    if (row.get("Source") or "").strip() == "backfill":
        return "after"
    return "unverified"


def counted(rows: list[dict]) -> list[dict]:
    """Rows priced before kickoff — the only ones the record should use."""
    return [r for r in rows if r.get("timing") in COUNTED]


def grade_snapshots(season: int, saved: list[tuple[int, str]],
                    qb_data: dict | None = None,
                    flag_games: bool = True,
                    include_unbet: bool = False,
                    audit: dict | None = None) -> list[dict]:
    """Grade saved boards against actual results.

    Every row carries `timing` (see row_timing). A saved board is only free
    of look-ahead when it was priced before kickoff, and since week 4 of
    2026 most rows were written by Repair after the games — so callers must
    filter with counted() before treating anything as a record.

    include_unbet also returns games the board had no pick on (result "").
    Those carry no W/L but they DO carry a residual, and model accuracy is a
    property of the model, not of which games cleared a betting threshold —
    so the error stats get the full board while the record gets the bets.
    """
    import csv as _csv
    import io as _io

    from .datasources import espn
    from .datasources import postgame

    graded: list[dict] = []
    flag_cache: dict = {}
    for wk, text in saved:
        try:
            games = {(g["away"], g["home"]): g
                     for g in espn.fetch_week(season, wk)}
        except Exception:
            continue
        for row in _csv.DictReader(_io.StringIO(text)):
            bet = (row.get("Bet") or "").strip()
            if not bet and not include_unbet:
                continue
            away, home = row.get("Away"), row.get("Home")
            g = games.get((away, home))
            if not g or not g.get("completed"):
                continue
            try:
                market = float(row.get("Market (Home)"))
                edge = float(row.get("Edge"))
            except (TypeError, ValueError):
                continue

            actual = g["home_score"] - g["away_score"]   # + = home won by
            # "Walters (Home)" is a LINE: negative means home favored. The
            # model's predicted home MARGIN is therefore its negation.
            try:
                pred = -float(row.get("Walters (Home)"))
            except (TypeError, ValueError):
                pred = None
            resid = None if pred is None else round(actual - pred, 1)
            # The market's own error on the same game, for comparison. A
            # model no more accurate than the close has no prediction edge.
            mkt_resid = round(actual + market, 1)

            res, cover = "", None
            if bet:
                side = bet.split()[0]        # "SEA -3.5" -> "SEA"
                res = grade_pick(side, home, away, market,
                                 g["home_score"], g["away_score"]) or ""
                if res:
                    # Backing home at spread M wins by actual + M; the away
                    # side is the mirror image of the same number.
                    cover = round(actual + market if side == home
                                  else -(actual + market), 1)
            if not res and not include_unbet:
                continue

            flag = {"clean": None, "reason": "", "detail": ""}
            if flag_games and res:
                ck = (wk, away, home)
                if ck not in flag_cache:
                    flag_cache[ck] = postgame.flag_game(season, wk, away,
                                                        home, qb_data)
                flag = flag_cache[ck]
            graded.append(dict(
                week=wk, away=away, home=home, bet=bet, edge=edge,
                walters=row.get("Walters (Home)"), market=market,
                score=f"{g['away_score']}-{g['home_score']}", result=res,
                cover=cover, resid=resid, mkt_resid=mkt_resid,
                pred=(None if pred is None else round(pred, 1)), actual=actual,
                clean=("✓" if flag["clean"] is True
                       else ("⚠" if flag["clean"] is False else "?")),
                note=flag["detail"],
                timing=row_timing(row, wk, audit),
            ))
    return graded
