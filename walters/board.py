"""One week's board, start to finish, with no Streamlit in it.

The app and the auto-save job both build rows here, so a game saved by the
job is the same row the app would have saved.
"""
from __future__ import annotations

from .weeks import SUPER_BOWL

# The app's sidebar starts from these and the auto-save job always uses them.
DEFAULT_HFA = 1.5
SB_WINNER, SB_LOSER = "SEA", "NE"        # played just before the 2026 season


def slate_of(day: str, hour: float | None) -> str:
    """Group games by KICKOFF WINDOW, not just day.

    Saving all of Sunday at 11am freezes the Sunday-night number nine hours
    early, and lines move. International games kick around 9:30am ET, which
    is earlier still, so they get their own window too.
    """
    if day != "Sun" or hour is None:
        return day
    if hour < 12:
        return "Sun AM"
    if hour < 15:
        return "Sun early"
    if hour < 18:
        return "Sun late"
    return "Sun night"


def bet_str(r: dict, key: str = "bet_side") -> str:
    """'SEA -3.0' — the actual ticket, not a model number."""
    m = r["market_home_spread"]
    if not r.get(key) or m is None:
        return ""
    line = m if r[key] == r["home"] else -m
    return f"{r[key]} {line:+.1f}"


def inj_edge(r: dict) -> float | None:
    """Size of the injury-adjusted edge, or None when it wasn't priced."""
    e = r.get("edge_inj")
    return None if e is None else round(abs(e), 2)


def edge_cells(r: dict, min_edge: float) -> tuple[str, str]:
    """(Raw, Injury) as the This Week table prints them.

    Raw picks the bet and Injury explains it. A star means the edge is at the
    cutoff, judged on the one-decimal number on screen, so a shown 4.0 is 4+.
    Injury is starred only when Raw is too, on the same team: replayed over
    2025 and weeks 2-15 of 2026, 4+ edges that only the injury number reached
    went 11-25, against 45-40-2 for Raw. A team name beside a number means
    that edge isn't on the team being bet."""
    bet = r.get("bet_side") or ""

    def big(edge, team):
        return bool(team) and edge is not None \
            and round(abs(edge), 1) >= min_edge

    def cell(edge, team, star):
        if edge is None:
            return ""
        other = f"{team} " if team and team != bet else ""
        return f"{'⭐ ' if star else ''}{other}{abs(edge):.1f}"

    raw, inj = r.get("edge"), r.get("edge_inj")
    side = r.get("bet_side_inj") or ""
    raw_star = big(raw, bet)
    return (cell(raw, bet, raw_star),
            cell(inj, side, raw_star and side == bet and big(inj, side)))


def board_rows(results: list[dict], hfa: float) -> list[dict]:
    """The rows that get shown and saved, one per game."""
    rows = []
    for r in results:
        flags = []
        if r["qb_flag"]:
            # Keep the literal "QB" in the string — the Walters tab's
            # high-confidence filter matches on it.
            flags.append("🚑 QB " + "/".join(r.get("qb_flag_teams") or []))
        if r.get("week") == SUPER_BOWL:
            flags.append("🏆 SB")
        elif r["neutral_site"]:
            flags.append("🌍 INTL")
            if not r.get("venue_recognized", True):
                flags.append("⚠️ VENUE?")
        rows.append({
            "Away": r["away"], "Home": r["home"], "Day": r["game_day"],
            "Slate": slate_of(r["game_day"], r.get("kickoff_et_hour")),
            "Walters (Home)": r["walters_home_line"],
            "Market (Home)": r["market_home_spread"],
            "Edge": (abs(r["edge"]) if r["edge"] is not None else None),
            "Bet": bet_str(r),
            "Walters (Inj)": r.get("walters_inj"),
            "Edge (Inj)": inj_edge(r),
            "Bet (Inj)": bet_str(r, "bet_side_inj"),
            "Flags": " ".join(flags),
            "Injuries": r["injury_count"],
            "HFA": hfa,
            # Saved with the row. History compares it with the save time to
            # tell a real pre-kickoff prediction from one priced afterwards.
            "Kickoff": r.get("date_utc") or "",
            # What the live Formula screen was looking at when this was saved.
            "Open (Home)": r.get("open_home_spread"),
            "Total": r.get("market_total"),
            "Open Total": r.get("open_total"),
        })
    return rows


def price_week(season: int, week: int, repo: str = "") -> tuple:
    """(results, ratings used, had an archived ratings file) for one week,
    with the app's default settings. Raises if there are no ratings; every
    other source is optional, exactly as in the app."""
    from . import injury_value, lines
    from .datasources import depth, injuries, sonnymoore
    from .pipeline import run_week
    from .ratings import load_from_repo
    from .scoring import BOOK_FACTOR_SCALE

    def quiet(fn, default):
        try:
            return fn()
        except Exception:
            return default

    file_r = load_from_repo(repo, season, week)
    sonny = None if file_r else sonnymoore.fetch()
    if not file_r and not sonny:
        raise RuntimeError("no power ratings available")
    charts = quiet(depth.fetch_all, {})
    hurt = quiet(lambda: injuries.fetch(depth_charts=charts), {})
    results = run_week(season, week, file_r, sonny, hfa=DEFAULT_HFA,
                       factor_scale=BOOK_FACTOR_SCALE, sb_winner=SB_WINNER,
                       sb_loser=SB_LOSER, injuries=hurt)
    injury_value.annotate(results, quiet(lambda: injury_value.load(season),
                                         None), week, charts)
    lines.apply_openers(results, season, week)
    return results, dict(file_r or sonny), bool(file_r)
