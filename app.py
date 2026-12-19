"""Billy Walters NFL model — Streamlit app.

Tabs: Walters Board | History & Edge Analysis
Run:  streamlit run app.py
"""
import datetime as dt

import pandas as pd
import streamlit as st

from walters.pipeline import run_week
from walters.scoring import BOOK_FACTOR_SCALE
from walters.datasources import splits as splits_api
from walters.datasources import (sonnymoore, odds as odds_api,
                                 injuries as inj_api, depth as depth_api)
from walters import history as hist
from walters import snapshots as snap
from walters import ratings as ratings_files
from walters import injury_value as inj_val
from walters import formula_log as flog
from walters import asof, overlap
from walters.datasources import openers as openers_api

st.set_page_config(page_title="Walters NFL Model", page_icon="🏈", layout="wide")

BOARD_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=VT323&family=IBM+Plex+Mono:wght@500;700&display=swap');
html, body, [data-testid="stAppViewContainer"] { background: #000 !important; }
h1 { font-family: 'VT323', monospace !important; color: #ffbf00 !important;
     letter-spacing: 2px; font-size: 3rem !important; }
[data-testid="stMetricValue"] { font-family: 'VT323', monospace;
     color: #00e63c; font-size: 2.6rem; }
[data-testid="stMetricLabel"] { color: #7a7a7a; }
button[data-baseweb="tab"] { font-family: 'VT323', monospace;
     font-size: 1.3rem; color: #00e63c; }
button[data-baseweb="tab"][aria-selected="true"] { color: #ffbf00; }
.board { width: 100%; border-collapse: collapse;
     font-family: 'IBM Plex Mono', monospace; font-size: 0.86rem;
     background: #000; }
.board th { color: #7a7a7a; text-align: left; font-weight: 500;
     border-bottom: 1px solid #262626; padding: 4px 10px;
     font-size: 0.72rem; }
.board td { padding: 5px 10px; border-bottom: 1px solid #141414;
     color: #ffbf00; font-weight: 700; white-space: nowrap; }
.board td.team { color: #00e63c; }
.board td.neg { color: #ff3b30; }
.board td.sig { color: #00e63c; }
.board td.dim { color: #555; font-weight: 500; }
.board tr:hover td { background: #0d0d0d; }
</style>
"""
st.markdown(BOARD_CSS, unsafe_allow_html=True)


@st.cache_data(ttl=1800, show_spinner=False)
def load_closing(season: int) -> dict:
    """nflverse closing lines — the market for games ESPN no longer quotes."""
    from walters.datasources.closing import closing_lines
    try:
        return closing_lines(season)
    except Exception:
        return {}


@st.cache_data(ttl=900, show_spinner=False)
def load_splits(season: int, week: int) -> dict:
    """Public bets%/money% from scoresandodds (server-rendered HTML)."""
    try:
        return splits_api.fetch(season, week)
    except Exception:
        return {}


@st.cache_data(ttl=1800, show_spinner=False)
def load_qb_data(season: int) -> dict:
    """nflverse QB attempts + depth-chart QB1s, for post-game flagging."""
    from walters.datasources import postgame
    try:
        return postgame.load(season)
    except Exception:
        return {}


@st.cache_data(ttl=3600, show_spinner=False)
def load_audit(season: int) -> dict:
    """Save-time audit for rows saved before rows carried their own stamp."""
    try:
        return hist.load_audit(season, st.secrets.get("github_repo", ""))
    except Exception:
        return {}


@st.cache_data(ttl=3600, show_spinner=False)
def load_depth_charts() -> dict:
    """All 32 depth charts, cached — 33 requests, so not every rerun."""
    try:
        return depth_api.fetch_all()
    except Exception:
        return {}


@st.cache_resource(ttl=3600, show_spinner=False)
def load_injury_data(season: int) -> dict:
    """nflverse injury reports, snap shares and QB stats. Read-only, so
    cache_resource: no copy on every rerun. Raises on failure so that a bad
    download is retried instead of being cached for an hour."""
    return inj_val.load(season)


def injury_data(season: int):
    try:
        return load_injury_data(season)
    except Exception:
        return None


@st.cache_data(ttl=3600, show_spinner=False)
def load_formula_weeks(season: int, weeks: tuple, finished: tuple):
    """(rows, unreadable weeks, finished games with no opener) — past weeks'
    final splits plus opening lines. Archived weeks come from the repo."""
    rows, missing = flog.gather(season, list(weeks), splits_api.fetch,
                                flog.load_local(season), set(finished))
    if not rows:
        raise RuntimeError("no splits")         # don't cache a total failure
    no_open = flog.add_openers(rows, load_closing(season),
                               openers_api.fetch_many)
    for r in rows:
        r["season"] = season
    return rows, missing, no_open


@st.cache_data(ttl=3600, show_spinner=False)
def load_backtest(season: int, weeks: tuple, hfa: float, factor_scale: float,
                  sb_winner: str | None, sb_loser: str | None) -> list[dict]:
    """Past weeks re-priced without hindsight. See walters/asof.py."""
    res = asof.load_results(season)
    out = hist.grade_weeks(season, list(weeks),
                           lambda w: asof.ratings(res, season, w),
                           load_closing(season), hfa, factor_scale,
                           sb_winner, sb_loser)
    if not out:
        raise RuntimeError("nothing could be re-priced")
    return out


def played_weeks(season: int) -> tuple[tuple, tuple]:
    """(weeks with any final score, weeks that are completely finished)."""
    done: dict = {}
    for (w, _, _), g in load_closing(season).items():
        done.setdefault(w, []).append(g["home_score"] is not None)
    return (tuple(sorted(w for w, d in done.items() if any(d))),
            tuple(sorted(w for w, d in done.items() if all(d))))


# (winner, loser) of the Super Bowl played just before that season.
PAST_SB = {2024: ("KC", "SF"), 2025: ("PHI", "KC")}


@st.cache_data(ttl=3600)
def default_week(season: int) -> int:
    """Current NFL week from ESPN, so saves land under the right number."""
    try:
        import requests as _rq
        r = _rq.get(
            "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard",
            timeout=10)
        r.raise_for_status()
        wk = int(r.json().get("week", {}).get("number", 1))
        return min(max(wk, 1), 18)
    except Exception:
        return 1


def board_table(df, team_cols=(), signal_cols=(), dim_cols=()):
    """Render a dataframe as a Vegas-board HTML table."""
    import html as _html
    head = "".join(f"<th>{_html.escape(str(c))}</th>" for c in df.columns)
    rows = []
    for _, row in df.iterrows():
        cells = []
        for c in df.columns:
            v = row[c]
            txt = "" if v is None or (isinstance(v, float) and pd.isna(v)) else v
            if isinstance(txt, float):
                txt = f"{txt:+.1f}" if c not in ("Injuries",) else f"{txt:.0f}"
            txt = _html.escape(str(txt))
            cls = ""
            if c in team_cols:
                cls = "team"
            elif c in signal_cols and str(v).strip():
                cls = "sig"
            elif c in dim_cols:
                cls = "dim"
            elif isinstance(v, (int, float)) and not isinstance(v, bool) and v < 0:
                cls = "neg"
            cells.append(f'<td class="{cls}">{txt}</td>')
        rows.append("<tr>" + "".join(cells) + "</tr>")
    st.markdown(f'<table class="board"><thead><tr>{head}</tr></thead>'
                f'<tbody>{"".join(rows)}</tbody></table>',
                unsafe_allow_html=True)


st.title("🏈 BILLY WALTERS NFL BOARD")

with st.sidebar:
    st.header("Run settings")
    today = dt.date.today()
    default_season = today.year if today.month >= 8 else today.year - 1
    season = st.number_input("Season", 2020, 2035, default_season)
    week = st.number_input("Week", 1, 18, default_week(int(season)),
                           help="Auto-detected from the schedule; override "
                                "if you want a different week.")
    hfa = st.slider(
        "Home field advantage (pts)", 0.0, 4.0, 1.5, 0.1,
        help="Commonly assumed to be 3. Measured 1974-2022 it is nearer 2.5, "
             "and in the four seasons before Walters' book it was under 1 "
             "point. Default 1.5 splits the long-run and recent evidence.")
    # Book spec only: the chapter is explicit that each factor unit is worth
    # one-fifth of a point. The old raw weighting was a spreadsheet bug.
    factor_scale = BOOK_FACTOR_SCALE

    st.divider()
    st.header("Super Bowl carryover")
    from walters.teams import TEAMS as _T
    _opts = ["(none)"] + sorted(_T)
    sb_winner = st.selectbox("Last SB winner", _opts, index=_opts.index("SEA"))
    sb_loser = st.selectbox("Last SB loser", _opts, index=_opts.index("NE"))
    sb_winner = "" if sb_winner == "(none)" else sb_winner
    sb_loser = "" if sb_loser == "(none)" else sb_loser

    st.divider()
    st.header("Data sources")
    st.caption("Ratings: a committed `ratings/<season>_wk<NN>.csv` is used "
               "for that week; every other week uses Sonny Moore "
               "automatically.")

    use_weather = st.checkbox("Fetch weather (Open-Meteo)", True)
    use_injuries = st.checkbox("Fetch injury reports (ESPN)", True)

    odds_key = st.text_input("The Odds API key (optional)", type="password")


run = st.button("▶ Run model", type="primary", use_container_width=True)

# Streamlit reruns this whole script on ANY widget interaction (a checkbox,
# deleting a chip from a multiselect). Results therefore live in
# st.session_state so the board survives those reruns instead of vanishing
# and forcing another fetch.
if run:
    st.session_state.pop("run_data", None)

if not run and "run_data" not in st.session_state:
    st.info("← Check the **week** in the left sidebar (it auto-rolls forward "
            "to the current week), then hit **Run model**.")
    st.stop()

if not run:
    _d = st.session_state["run_data"]
    results = _d["results"]
    sonny_r = _d["sonny_r"]
    ratings_used = _d.get("ratings_used")
    had_file = _d.get("had_file", False)
    season, week = _d["season"], _d["week"]
    hfa, factor_scale = _d["hfa"], _d["factor_scale"]
    sb_winner, sb_loser = _d["sb_winner"], _d["sb_loser"]
    st.caption(f"Showing saved run: {season} week {week}. "
               "Hit **Run model** to refresh.")
    with st.container():
        for _kind, _msg in _d.get("notes") or []:
            getattr(st, _kind)(_msg)
else:
    prog = st.progress(0, "Power ratings…")
    warnings, notes = [], []

    gh_repo_cfg = st.secrets.get("github_repo", "")
    # A committed ratings file wins for that week; otherwise Sonny Moore.
    # No toggle — the file's presence IS the choice. Read straight from the
    # repo checkout, so no secrets are involved.
    file_r = ratings_files.load_from_repo(gh_repo_cfg, int(season), int(week))

    sonny_r = None
    if file_r:
        notes.append(("success", "Ratings: "
                      f"{ratings_files.path_for(int(season), int(week))} "
                      f"({len(file_r)} teams)."))
    else:
        try:
            sonny_r = sonnymoore.fetch()
        except Exception as e:
            warnings.append(f"Sonny Moore fetch failed: {e}")

    prog.progress(20, "Odds…")

    odds_lookup = None
    if odds_key.strip():
        try:
            odds_lookup = odds_api.fetch(odds_key.strip())
        except Exception as e:
            warnings.append(f"Odds API failed: {e} — using ESPN lines.")
    prog.progress(35, "Injuries…")

    injuries = {}
    if use_injuries:
        injuries = inj_api.fetch(depth_charts=load_depth_charts())
        if not injuries:
            warnings.append("Injury fetch returned nothing — reports unavailable.")
    prog.progress(60, "Schedule, weather, scoring…")

    if not sonny_r and not file_r:
        for w in warnings:
            st.warning(w)
        st.error(
            "No ratings available: Sonny Moore's fetch failed and there is no "
            "`" + ratings_files.path_for(int(season), int(week)) + "` in the "
            "repo. Commit that file (exact path, lowercase, zero-padded week) "
            "and rerun.")
        st.stop()

    try:
        results = run_week(int(season), int(week), file_r, sonny_r,
                           odds_lookup=odds_lookup, hfa=hfa,
                           factor_scale=factor_scale,
                           sb_winner=sb_winner.strip().upper() or None,
                           sb_loser=sb_loser.strip().upper() or None,
                           fetch_weather=use_weather, injuries=injuries)
    except Exception as e:
        st.error(f"Pipeline failed: {e}")
        st.stop()
    prog.progress(85, "Injury adjustment…")
    # Adds Edge (Inj) beside the raw edge; the raw numbers are not touched.
    _priced = inj_val.annotate(results, injury_data(int(season)), int(week),
                               load_depth_charts())
    if results and not _priced:
        warnings.append("Injury adjustment unavailable this run — Edge (Inj) "
                        "is blank. The raw edges are unaffected.")
    prog.progress(100, "Done")

    notes += [("warning", w) for w in warnings]
    unknown_venues = [r["venue"] for r in results
                      if r["neutral_site"] and not r.get("venue_recognized", True)]
    if unknown_venues:
        notes.append(("warning",
                      "Unrecognized international venue(s) — travel factors "
                      "skipped: " + ", ".join(sorted(set(unknown_venues))) +
                      ". Add coordinates to INTL_VENUES in walters/teams.py."))
    if not results:
        st.info("No games found for that season/week.")
        st.stop()

    ratings_used = dict(file_r or sonny_r)
    had_file = bool(file_r)
    st.session_state["run_data"] = dict(
        results=results, sonny_r=sonny_r,
        ratings_used=ratings_used, had_file=bool(file_r),
        season=int(season), week=int(week),
        hfa=hfa, factor_scale=factor_scale,
        sb_winner=sb_winner, sb_loser=sb_loser, notes=notes)
    # Draw the page from the saved run, as every later interaction will. If
    # the first draw had a progress bar the rest don't, the page would change
    # shape on the next tap and st.tabs would jump back to Best Bets.
    st.rerun()

def kickoff_et(date_utc: str | None) -> str:
    """'Sun 1:00 PM' in Eastern — the clock everything in the NFL runs on."""
    if not date_utc:
        return ""
    try:
        import datetime as _dt
        from zoneinfo import ZoneInfo
        d = _dt.datetime.fromisoformat(date_utc)
        et = d.astimezone(ZoneInfo("America/New_York"))
        return et.strftime("%a %-I:%M %p")
    except Exception:
        return ""


def now_et() -> str:
    import datetime as _dt
    from zoneinfo import ZoneInfo
    return _dt.datetime.now(ZoneInfo("America/New_York")).strftime(
        "%a %b %-d, %-I:%M %p ET")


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


def bet_str(r, key="bet_side"):
    """'SEA -3.0' — the actual ticket, not a model number."""
    m = r["market_home_spread"]
    if not r.get(key) or m is None:
        return ""
    line = m if r[key] == r["home"] else -m
    return f"{r[key]} {line:+.1f}"


def inj_edge(r):
    """Size of the injury-adjusted edge, or None when it wasn't priced."""
    e = r.get("edge_inj")
    return None if e is None else round(abs(e), 2)


# Saved with the board but not worth a column on screen.
HIDDEN_COLS = ["Kickoff", "Open (Home)", "Total", "Open Total"]


# The full board is built once, above the tabs, because both the Best Bets
# tab (for saving) and the Walters tab (for display) need it.
_rows = []
for _r in results:
    _flags = []
    if _r["qb_flag"]:
        # Keep the literal "QB" in the string — the Walters tab's
        # high-confidence filter matches on it.
        _flags.append("🚑 QB " + "/".join(_r.get("qb_flag_teams") or []))
    if _r["neutral_site"]:
        _flags.append("🌍 INTL")
        if not _r.get("venue_recognized", True):
            _flags.append("⚠️ VENUE?")
    _rows.append({
        "Away": _r["away"], "Home": _r["home"], "Day": _r["game_day"],
        "Slate": slate_of(_r["game_day"], _r.get("kickoff_et_hour")),
        "Walters (Home)": _r["walters_home_line"],
        "Market (Home)": _r["market_home_spread"],
        "Edge": (abs(_r["edge"]) if _r["edge"] is not None else None),
        "Bet": bet_str(_r),
        "Walters (Inj)": _r.get("walters_inj"),
        "Edge (Inj)": inj_edge(_r),
        "Bet (Inj)": bet_str(_r, "bet_side_inj"),
        "Flags": " ".join(_flags),
        "Injuries": _r["injury_count"],
        "HFA": hfa,
        # Saved with the row. History compares it with the save time to
        # tell a real pre-kickoff prediction from one priced afterwards.
        "Kickoff": _r.get("date_utc") or "",
        # What the live Formula screen was looking at when this was saved.
        "Open (Home)": _r.get("open_home_spread"),
        "Total": _r.get("market_total"),
        "Open Total": _r.get("open_total"),
    })
df = pd.DataFrame(_rows)
GH_TOKEN = st.secrets.get("github_token", "")
GH_REPO = st.secrets.get("github_repo", "")
SAVE_PW = st.secrets.get("save_password", "")
already = set()
if GH_TOKEN and GH_REPO:
    try:
        already = snap.saved_games(GH_REPO, GH_TOKEN, int(season), int(week))
    except Exception:
        pass
df["Saved"] = ["✓" if (a, h) in already else ""
               for a, h in zip(df["Away"], df["Home"])]
df = df.sort_values("Edge", ascending=False, na_position="last")

st.caption(f"Now: {now_et()} — all kickoff times shown in Eastern.")


# Saved-board grading is computed once, here, above the tabs. History owns the
# detail but Best Bets shows the 5+ headline, and Streamlit runs every tab body
# on every rerun regardless of which one is open — so hoisting costs nothing.
_saved_boards = snap.list_saved_local(int(season))
_saved_err = ""
if not _saved_boards and GH_TOKEN and GH_REPO:
    try:
        _saved_boards = snap.list_saved(GH_REPO, GH_TOKEN, int(season))
    except Exception as e:
        _saved_err = str(e)
try:
    # include_unbet gives the full saved board, not just the picks. Model
    # error is a property of the model, so it gets every game; the record
    # and cover margin only make sense on games there was a bet on.
    rows_all = (hist.grade_snapshots(int(season), _saved_boards,
                                     load_qb_data(int(season)),
                                     include_unbet=True,
                                     audit=load_audit(int(season)))
                if _saved_boards else [])
except Exception as e:
    rows_all, _saved_err = [], _saved_err or str(e)
_inj_data = injury_data(int(season)) if rows_all else None


def _inj_points(wk, away, home):
    a = inj_val.home_adjustment(_inj_data, wk, away, home)
    return None if a is None else a["points"]


hist.add_injury(rows_all, _inj_points)
graded_all = [g for g in rows_all if g.get("result")]
# The record: rows priced BEFORE kickoff only. Everything priced afterwards
# used ratings that already knew the score — see hist.row_timing.
rows_counted = hist.counted(rows_all)
graded_counted = hist.counted(graded_all)


def record_box(col, label, graded, sub=""):
    """A big, boxed W-L for a headline cut of the record.

    n is rendered on the card on purpose: a 5+ edge filter leaves a handful of
    games this early, and a bare '3-1' invites reading it as a trend.
    """
    o = hist.overall(graded)
    rec = f"{o['W']}-{o['L']}" + (f"-{o['P']}" if o['P'] else "")
    pct = f"{o['win_pct']}%" if o["win_pct"] is not None else "—"
    if not o["n"]:
        rec, pct = "—", "—"
    with col.container(border=True):
        st.markdown(
            "<div style='text-align:center;padding:2px 0 6px'>"
            "<div style='font-size:.78rem;letter-spacing:.06em;"
            f"text-transform:uppercase;opacity:.65'>{label}</div>"
            "<div style='font-size:2.6rem;font-weight:700;line-height:1.15;"
            f"margin:2px 0'>{rec}</div>"
            f"<div style='font-size:1.05rem;opacity:.85'>{pct} &nbsp;·&nbsp; "
            f"{o['units']:+.2f}u</div>"
            f"<div style='font-size:.78rem;opacity:.55;margin-top:3px'>"
            f"n = {o['n']}{sub}</div></div>",
            unsafe_allow_html=True)
    return o


tab_best, tab_w, tab_over, tab_hist, tab_form = st.tabs(
    ["⭐ Best Bets", "🏈 Walters Board", "🎯 Overlap",
     "📊 History & Edge Analysis", "📈 Formula Record"])

# --- Tab 0: Best Bets --------------------------------------------------------
with tab_best:
    st.caption("Two independent screens. Walters compares the model to the "
               "market; Formula reads the public bets/money split and line "
               "movement. They share no inputs — agreement on a side is the "
               "strongest read, not a requirement. Open and Now are both "
               "ESPN/DraftKings numbers, so Move is real movement at one "
               "book.")

    if graded_all:
        r1, r2 = st.columns([1, 2])
        record_box(r1, "Walters 5+ pt edge — priced before kickoff",
                   hist.at_least(graded_counted, 5.0), " picks graded")
        r2.caption("Only games saved before kickoff count. Games added "
                   "afterwards by Repair were priced off ratings that "
                   "already knew the score, so they're kept out — the "
                   "History tab shows them separately. **Save each slate "
                   "before it kicks off** or it can't count.")

    f1, f2, f3, f4 = st.columns(4)
    min_edge = f1.slider("Min Walters edge (pts)", 0.0, 12.0, 4.0, 0.5,
                         key="bb_min_edge",
                         help="Thresholds are unproven. The History tab's "
                              "edge buckets are how you find the real one.")
    max_bets = f2.slider("Max bets % on the side", 5.0, 100.0, 40.0, 1.0,
                         key="bb_max_bets",
                         help="Ticket minority — the public is elsewhere.")
    max_money = f3.slider("Max money % on the side", 20.0, 100.0, 40.0, 1.0,
                          key="bb_max_money")
    min_diff = f4.slider("Min money − bets differential", 0.0, 30.0, 1.0, 0.5,
                         key="bb_min_diff",
                         help="At 1 point this fires on close to half the "
                              "board — a 1-pt gap is inside the rounding noise "
                              "of published percentages. Raise it if Formula "
                              "is showing you everything.")

    max_against = st.select_slider(
        "Formula: how far the line may move against the side",
        options=[0.0, 0.5, 1.0, 2.0, 3.0, None], value=0.5,
        key="bb_max_against",
        format_func=lambda v: "any" if v is None else f"{v:g} pt",
        help="Flat always counts. Half a point is noise: another book may "
             "not have moved at all. ESPN's opener is often a number posted "
             "weeks before the game, so this can drop good sides. Set it to "
             "'any' to see them all.")
    line_txt = ("any line move" if max_against is None else
                f"line no more than {max_against:g} against")

    # A game that has kicked off is not a bet any more. This is separate
    # from "already saved" — it drops finished games even if never recorded.
    backfill = st.checkbox(
        "Backfill: include games that already kicked off", value=False,
        key="bb_backfill",
        help="Splits and the closing line are fixed at kickoff, so logging "
             "them afterwards is not hindsight. But the WALTERS line depends "
             "on power ratings — safe only while this week's ratings are "
             "pinned by a committed ratings file (or already archived). "
             "After Sonny Moore updates, a backfilled board carries "
             "look-ahead bias.")
    live = results if backfill else [r for r in results
                                     if not r.get("completed_scores")]
    dropped = 0 if backfill else len(results) - len(live)

    saved_w = already

    hide_recorded = st.checkbox("Hide Walters games already saved", value=True,
                                key="bb_hide_saved")
    if dropped:
        st.caption(f"{dropped} game(s) already kicked off and are excluded.")
    if backfill:
        n_done = sum(1 for r in results if r.get("completed_scores"))
        st.warning(f"Backfill on — {n_done} completed game(s) included. "
                   "Ratings this week: "
                   + ("pinned by a committed file, so the board reproduces "
                      "exactly." if had_file else
                      "live Sonny Moore, which has moved since kickoff — the "
                      "Walters lines will NOT match what the model showed at "
                      "the time."))

    rc1, rc2 = st.columns([1, 3])
    if rc1.button("🔄 Refresh splits", key="bb_refresh_splits",
                  help="Pull scoresandodds again for every game this week, "
                       "started or not. Splits are fixed once a game kicks "
                       "off, so a late pull still captures the real numbers."):
        load_splits.clear()
    splits = load_splits(int(season), int(week))
    if splits:
        rc2.caption(f"Splits loaded for {len(splits)} game(s).")
    if not splits:
        st.warning("Splits unavailable — Formula screens are empty this run. "
                   "Walters picks below are unaffected.")

    def _move(cur, opn):
        return None if (cur is None or opn is None) else round(cur - opn, 1)

    # ---- Walters screen
    w_rows = []
    for r in live:
        if r["edge"] is None or abs(r["edge"]) < min_edge or not r["bet_side"]:
            continue
        is_saved = (r["away"], r["home"]) in saved_w
        if is_saved and hide_recorded:
            continue
        w_rows.append({
            "Saved": "✓" if is_saved else "",
            "Away": r["away"], "Home": r["home"],
            "Slate": slate_of(r["game_day"], r.get("kickoff_et_hour")),
            "Bet": bet_str(r), "Edge": round(abs(r["edge"]), 1),
            "Edge (Inj)": inj_edge(r),
            "Bet (Inj)": bet_str(r, "bet_side_inj") or "no bet",
            "Walters": r["walters_home_line"], "Market": r["market_home_spread"],
            "Flags": ("🚑 " + "/".join(r.get("qb_flag_teams") or [])
                      if r["qb_flag"] else ""),
        })
    st.subheader(f"🏈 Walters — edge ≥ {min_edge:g}")
    if w_rows:
        board_table(pd.DataFrame(sorted(w_rows, key=lambda x: -x["Edge"])),
                    team_cols=("Away", "Home", "Bet"), signal_cols=("Bet",),
                    dim_cols=("Saved", "Slate", "Flags"))
        st.caption("Chosen on the raw Edge, as before. Edge (Inj) is the same "
                   "game after pricing who's actually available. When it's "
                   "much smaller, or Bet (Inj) differs, the raw edge is "
                   "mostly an injury the market already knows about.")
    else:
        st.info("No games clear that edge.")
    inj_only = [r for r in live
                if r.get("edge_inj") is not None and r.get("bet_side_inj")
                and abs(r["edge_inj"]) >= min_edge
                and not (r["edge"] is not None and r["bet_side"]
                         and abs(r["edge"]) >= min_edge)]
    if inj_only:
        st.markdown("**Clears it only after the injury adjustment**")
        board_table(pd.DataFrame([{
            "Away": r["away"], "Home": r["home"],
            "Bet (Inj)": bet_str(r, "bet_side_inj"),
            "Edge (Inj)": inj_edge(r),
            "Edge": None if r["edge"] is None else round(abs(r["edge"]), 1),
        } for r in sorted(inj_only, key=lambda x: -abs(x["edge_inj"]))]),
            team_cols=("Away", "Home", "Bet (Inj)"))

    # ---- Formula screens (spreads and totals)
    sp_rows, ou_rows = [], []
    for r in live:
        s = splits.get((r["away"], r["home"]))
        if not s:
            continue
        # spread: movement toward a side = opener minus current, per side
        mv_home = _move(r.get("open_home_spread"), r.get("market_home_spread"))
        oh, ch = r.get("open_home_spread"), r.get("market_home_spread")
        for side, bets, money, mv, opn, now in (
            (r["away"], s.get("away_bets_pct"), s.get("away_money_pct"),
             None if mv_home is None else -mv_home,
             None if oh is None else -oh, None if ch is None else -ch),
            (r["home"], s.get("home_bets_pct"), s.get("home_money_pct"),
             mv_home, oh, ch),
        ):
            sig = splits_api.formula_signal(bets, money, max_money, min_diff,
                                            max_bets, mv)
            # Reject a line that moved too far against the side. Both numbers
            # are ESPN/DraftKings, so the comparison is same-book; mixing in
            # a consensus "now" made phantom moves.
            if sig and flog.line_ok(mv, max_against):
                sp_rows.append({
                    "Away": r["away"], "Home": r["home"],
                    "Market": "spread", "Side": side,
                    "HomeSpread": ch, "Open": opn, "Now": now,
                    "Bets%": sig["bets_pct"], "Money%": sig["money_pct"],
                    "Diff": sig["differential"],
                    "Move": sig["line_move"] if sig["line_move"] is not None else "",
                })
        # totals
        mv_over = _move(r.get("market_total"), r.get("open_total"))
        # ESPN (DraftKings) for BOTH, so Open->Now is a real move rather
        # than the gap between two books' numbers.
        now_total = r.get("market_total")
        open_total = r.get("open_total")
        for side, bets, money, mv in (
            ("Over", s.get("over_bets_pct"), s.get("over_money_pct"), mv_over),
            ("Under", s.get("under_bets_pct"), s.get("under_money_pct"),
             None if mv_over is None else -mv_over),
        ):
            sig = splits_api.formula_signal(bets, money, max_money, min_diff,
                                            max_bets, mv)
            if sig and flog.line_ok(mv, max_against):
                ou_rows.append({
                    "Away": r["away"], "Home": r["home"],
                    "Market": "total", "Side": side,
                    "Total": now_total, "Open": open_total, "Now": now_total,
                    "Bets%": sig["bets_pct"], "Money%": sig["money_pct"],
                    "Diff": sig["differential"],
                    "Move": sig["line_move"] if sig["line_move"] is not None else "",
                })

    st.subheader(f"📈 Formula — spreads (bets < {max_bets:g}%, "
                 f"money < {max_money:g}%, diff ≥ {min_diff:g}, "
                 f"{line_txt})")
    if sp_rows:
        _sp = pd.DataFrame(sorted(sp_rows, key=lambda x: -x["Diff"]))
        board_table(_sp.drop(columns=["Market", "HomeSpread"]),
                    team_cols=("Away", "Home", "Side"), signal_cols=("Side",),
                    dim_cols=("Open", "Now"))
    else:
        st.info("No spread sides clear those thresholds.")

    st.subheader(f"⬆️⬇️ Formula — totals (bets < {max_bets:g}%, "
                 f"money < {max_money:g}%, diff ≥ {min_diff:g}, "
                 f"{line_txt})")
    if ou_rows:
        _ou = pd.DataFrame(sorted(ou_rows, key=lambda x: -x["Diff"]))
        board_table(_ou.drop(columns=["Market", "Total"]),
                    team_cols=("Away", "Home", "Side"), signal_cols=("Side",),
                    dim_cols=("Open", "Now"))
    else:
        st.info("No totals sides clear those thresholds.")

    # ---- overlap
    w_sides = {(x["Away"], x["Home"], x["Bet"].split()[0]) for x in w_rows}  # noqa
    both = [x for x in sp_rows
            if (x["Away"], x["Home"], x["Side"]) in w_sides]
    if both:
        st.subheader("🎯 Both screens agree")
        board_table(pd.DataFrame(both).drop(columns=["Market", "HomeSpread"]),
                    team_cols=("Away", "Home", "Side"), signal_cols=("Side",),
                    dim_cols=("Open", "Now"))


    # ---- save the Walters board, by slate
    st.divider()
    st.markdown("##### Save the Walters board")
    st.caption("Saves the board for a kickoff window: the model line, the "
               "market line and the pick for every game in it. First save of "
               "a game wins, so save each window before it plays.")

    if not (GH_TOKEN and GH_REPO):
        st.info("Add `github_token` and `github_repo` in the app's Streamlit "
                "**Secrets** to enable saving.")
    elif SAVE_PW and not st.session_state.get("save_unlocked"):
        entered = st.text_input("Password to save", type="password",
                                key="save_pw_input")
        if entered:
            if entered == SAVE_PW:
                st.session_state["save_unlocked"] = True
                st.rerun()
            else:
                st.error("Wrong password.")
    else:
        live_keys = {(r["away"], r["home"]) for r in live}
        is_live = pd.Series(
            [(a_, h_) in live_keys
             for a_, h_ in zip(df["Away"], df["Home"])], index=df.index)
        board_unsaved = df[(df["Saved"] == "") & is_live]
        _first = {}
        for r in live:
            sl = slate_of(r["game_day"], r.get("kickoff_et_hour"))
            d = r.get("date_utc") or ""
            if sl not in _first or d < _first[sl]:
                _first[sl] = d
        days = sorted(set(board_unsaved["Slate"].tolist()),
                      key=lambda s: _first.get(s, "9999"))
        if not days:
            st.success("Every game still to come is already saved.")
        else:
            counts = {d: int((board_unsaved["Slate"] == d).sum()) for d in days}
            picks = st.multiselect(
                "Which slate(s)?", options=days, default=days[:1],
                key="save_slates",
                format_func=lambda d: (f"{d} — {counts[d]} game"
                                       f"{'s' if counts[d] != 1 else ''}"),
                help="Only the next window is selected by default.")
            sel_board = board_unsaved[board_unsaved["Slate"].isin(picks)]
            if st.button(f"💾 Save {len(sel_board)} board row(s)",
                         type="primary", use_container_width=True,
                         disabled=sel_board.empty, key="save_slate_btn"):
                msgs, errs = [], []
                try:
                    cols = [c for c in df.columns if not c.startswith("_")]
                    added, _ = snap.save_incremental(
                        GH_REPO, GH_TOKEN, int(season), int(week),
                        sel_board[cols].to_dict("records"), cols)
                    if added:
                        msgs.append(f"{added} game(s)")
                        if not had_file and ratings_used:
                            try:
                                if snap.save_ratings(GH_REPO, GH_TOKEN,
                                                     int(season), int(week),
                                                     ratings_used) == "created":
                                    msgs.append("ratings archived")
                            except Exception as e:
                                errs.append(f"ratings: {e}")
                except Exception as e:
                    errs.append(f"board: {e}")
                for e in errs:
                    st.error(f"Save failed — {e}")
                if msgs:
                    st.success("Saved: " + "; ".join(msgs) + ".")
                elif not errs:
                    st.info("Nothing new to save.")

# --- Tab 1: Walters ----------------------------------------------------------
with tab_w:
    fc1, fc2 = st.columns(2)
    hide_qb = fc1.checkbox("High-confidence only (hide QB-injury games)",
                           value=False, key="hide_qb_games")
    hide_saved = fc2.checkbox("Hide games already saved", value=False,
                              key="hide_saved_games", disabled=not already)
    view = df
    if hide_qb:
        view = view[~view["Flags"].str.contains("QB")]
    if hide_saved:
        view = view[view["Saved"] == ""]
    top = df[df["Bet"] != ""].head(3)
    if len(top):
        st.markdown("#### 🔥 TOP PLAYS")
        tcols = st.columns(len(top))
        for tc, (_, tr) in zip(tcols, top.iterrows()):
            tc.metric(f"{tr['Away']} @ {tr['Home']}", tr["Bet"],
                      f"edge {tr['Edge']:.1f}")
    c1, c2, c3 = st.columns(3)
    c1.metric("Games", len(df))
    c2.metric("Edges ≥ 1 pt", int((df["Bet"] != "").sum()))
    c3.metric("QB-flagged", int(df["Flags"].str.contains("QB").sum()))
    board_table(view.drop(columns=HIDDEN_COLS, errors="ignore"),
                team_cols=("Away", "Home", "Bet", "Bet (Inj)"),
                signal_cols=("Bet",), dim_cols=("Day", "Flags"))
    st.caption("Edge is the model as it has always been. Edge (Inj) adds "
               "points for the starting QB and every missing regular, from "
               "the official report and snap counts. On 385 games it wasn't "
               "fitted to, it cut the prediction error from 12.7 to 12.4 points "
               "(closing line: 12.0). It did not beat the spread there, so "
               "treat it as a check on the raw edge, not a better pick.")

    st.subheader("Game detail")
    for r in sorted(results, key=lambda x: -(abs(x["edge"]) if x["edge"] is not None else -1)):
        label = f"{r['away']} @ {r['home']} — Walters {r['walters_home_line']:+.1f}"
        if r["bet_side"]:
            label += f" → BET {r['bet_side']} ({r['edge']:+.1f})"
        if r["qb_flag"]:
            label += "  🚑 " + (r.get("qb_detail")
                                or "/".join(r.get("qb_flag_teams") or []))
        with st.expander(label):
            if r["factors"]:
                st.table(pd.DataFrame(r["factors"],
                                      columns=["Factor", "Units", "Credits"]))
            if r.get("edge_inj") is not None:
                st.markdown(
                    f"**After injuries:** Walters {r['walters_inj']:+.1f}, "
                    + (f"{bet_str(r, 'bet_side_inj')} with a "
                       f"{abs(r['edge_inj']):.1f}-point edge"
                       if r.get("bet_side_inj") else "no bet"))
                for note in r.get("inj_notes") or []:
                    st.caption(note)
            for side, plist in (("Home", r["injuries_home"]),
                                ("Away", r["injuries_away"])):
                if plist:
                    st.caption(f"{side} injuries: " + "; ".join(
                        f"{p['name']} ({p['position']}, {p['status']})"
                        for p in plist))

    st.divider()
    st.download_button("⬇ Download this board (CSV)",
                       df.to_csv(index=False).encode(),
                       file_name=f"walters_{season}_wk{week}.csv",
                       mime="text/csv")
    st.caption("Saving to the repo lives on the **Best Bets** tab — one "
               "button per slate. It saves the Walters board; Formula picks "
               "are not saved.")

# --- Tab 2: History & Edge Analysis -----------------------------------------
with tab_hist:
    gh_token, gh_repo = GH_TOKEN, GH_REPO
    saved, graded_s = _saved_boards, graded_all
    if _saved_err:
        st.warning(f"Could not read saved boards: {_saved_err}")

    if saved:
        n_cnt = sum(1 for r in rows_all if r.get("timing") in hist.COUNTED)
        n_aft = sum(1 for r in rows_all if r.get("timing") == "after")
        n_unv = sum(1 for r in rows_all if r.get("timing") == "unverified")
        st.markdown(
            f"Grading **{len(saved)}** saved boards: **{n_cnt}** games priced "
            f"before kickoff (counted), **{n_aft}** priced after kickoff (not "
            "counted)" + (f", **{n_unv}** with no save time on record (not "
            "counted)" if n_unv else "") + ".")
        if graded_s:
            b1, b2 = st.columns(2)
            o5 = record_box(b1, "Walters 5+ pts · before kickoff",
                            hist.at_least(graded_counted, 5.0), " picks")
            o4 = record_box(b2, "Walters 4+ pts · before kickoff",
                            hist.at_least(graded_counted, 4.0), " picks")
            if max(o5["n"], o4["n"]) < 20:
                st.caption("Small samples. At n under ~20 a record this size "
                           "is noise either way — breakeven is 52.4%, and it "
                           "takes hundreds of bets to separate a real edge "
                           "from a hot run.")
            st.markdown("")
            o = hist.overall(graded_counted)
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Record (before kickoff)",
                      f"{o['W']}-{o['L']}" + (f"-{o['P']}" if o['P'] else ""))
            c2.metric("Win %", f"{o['win_pct']}%" if o['win_pct'] is not None else "—")
            c3.metric("Units (-110)", f"{o['units']:+.2f}")
            c4.metric("Breakeven", f"{o['breakeven']}%")

            oa = hist.overall([g for g in graded_s if g.get("timing") == "after"])
            if oa["n"]:
                st.warning(
                    "**Not counted — priced after kickoff:** "
                    f"{oa['W']}-{oa['L']}" + (f"-{oa['P']}" if oa['P'] else "")
                    + (f" ({oa['win_pct']}%)" if oa['win_pct'] is not None else "")
                    + f" on {oa['n']} picks. Repair added these once the games "
                    "were over, pricing them off Sonny Moore ratings that "
                    "already included the results. That inflates both the "
                    "edge and the win rate, which is why this runs higher "
                    "than the record above. The fix is saving each slate "
                    "before it kicks off.")

            st.subheader("Raw edge vs injury-adjusted")
            board_table(pd.DataFrame(hist.compare_injury(rows_counted)),
                        dim_cols=("Min edge",))
            n_inj = sum(1 for g in rows_counted
                        if g.get("edge_inj") is not None)
            st.caption(f"Same {n_inj} games, priced before kickoff, graded "
                       "both ways. Games without injury data (week 1) are "
                       "left out of both columns. The adjustment uses only "
                       "what was public before each kickoff. The sample is "
                       "far too small to pick a winner yet.")

            flagged = [g for g in graded_counted if g.get("clean") == "⚠"]
            if flagged:
                clean_only = [g for g in graded_counted if g.get("clean") != "⚠"]
                oc = hist.overall(clean_only)
                st.caption(
                    f"{len(flagged)} counted game(s) flagged for a starting "
                    "QB not finishing — the modelled team isn't the team "
                    "that played. Shown alongside; the record above stays "
                    "the headline.")
                d1, d2, d3 = st.columns(3)
                d1.metric("Record (QB-clean)",
                          f"{oc['W']}-{oc['L']}" + (f"-{oc['P']}" if oc['P'] else ""))
                d2.metric("Win % (QB-clean)",
                          f"{oc['win_pct']}%" if oc['win_pct'] is not None else "—")
                d3.metric("Units (QB-clean)", f"{oc['units']:+.2f}")

            # Stable keys + a constant element tree: st.tabs remounts (and
            # snaps back to tab 1) when the widget tree changes shape.
            t1, t2 = st.columns(2)
            incl_after = t1.checkbox(
                "Include games priced after kickoff", value=False,
                key="incl_after",
                help="Off by default. Turning it on mixes in rows priced "
                     "with the result already known — useful only to see "
                     "how much they distort the picture.")
            use_clean = t2.checkbox("QB-clean games only", value=False,
                                    key="edge_clean_only",
                                    disabled=not flagged)
            pool = graded_s if incl_after else graded_counted
            rows_pool = rows_all if incl_after else rows_counted
            basis = [g for g in pool if g.get("clean") != "⚠"] if use_clean \
                else pool
            _sfx = (" — incl. after kickoff" if incl_after else "") \
                + (" — QB-clean" if use_clean else "")
            st.subheader("Win % by edge size" + _sfx)
            bs = pd.DataFrame(hist.bucket_stats(basis))
            board_table(bs, dim_cols=("bucket",))
            ch = bs.dropna(subset=["win_pct"]).set_index("bucket")
            # Always render the chart element, even with nothing in it, so the
            # element count never changes between toggle states.
            st.bar_chart(ch["win_pct"] if len(ch)
                         else pd.Series(dtype="float64", name="win_pct"))

            st.subheader("Cover margin by edge size" + _sfx)
            st.caption("Points the bet won by: actual margin minus the line "
                       "you laid or took. Win rate counts a 10-point cover "
                       "and a half-point cover the same; this keeps the "
                       "size, so the shape firms up on fewer games. Not "
                       "independent evidence — if the model has any skill, "
                       "cover rising with edge is close to arithmetic.")
            cs = pd.DataFrame(hist.bucket_cover_stats(basis))
            board_table(cs, dim_cols=("bucket",))
            cch = cs.dropna(subset=["avg_cover"]).set_index("bucket")
            st.bar_chart(cch["avg_cover"] if len(cch)
                         else pd.Series(dtype="float64", name="avg_cover"))

            # --- model accuracy: every saved game, bet or not -------------
            st.subheader("Model error — every saved game, bet or not"
                         + (" — incl. after kickoff" if incl_after else ""))
            me = hist.residual_stats(rows_pool)
            mk = hist.residual_stats(rows_pool, "mkt_resid")
            e1, e2, e3, e4 = st.columns(4)
            e1.metric("Games", me["n"])
            e2.metric("Bias", f"{me['bias']:+.2f}" if me["bias"] is not None else "—",
                      help="Mean signed error. Positive = home teams beat the "
                           "model on average. Near zero = no systematic lean.")
            e3.metric("Avg miss", f"{me['mae']:.2f}" if me["mae"] is not None else "—",
                      help="Typical distance from the true margin, in points.")
            e4.metric("Error SD", f"{me['sd']:.2f}" if me["sd"] is not None else "—",
                      help="The honest width of the model's uncertainty. This "
                           "converges in dozens of games, not hundreds.")
            if me["n"] and mk["n"]:
                verdict = ("sharper than" if me["sd"] < mk["sd"] - 0.5
                           else ("blunter than" if me["sd"] > mk["sd"] + 0.5
                                 else "level with"))
                st.caption(
                    f"Closing line over the same {mk['n']} games: bias "
                    f"{mk['bias']:+.2f}, avg miss {mk['mae']:.2f}, SD "
                    f"{mk['sd']:.2f}. The model is **{verdict}** the market "
                    "at predicting margins. Level with it is not failure — "
                    "the close is hard to beat — but it does mean any ATS "
                    "edge comes from *where* the two disagree, not from "
                    "being more accurate overall. Bias near the market's "
                    "own bias is a league-season effect, not a flaw to "
                    "chase with the HFA slider.")
            hb = pd.DataFrame(hist.residual_histogram(rows_pool)).set_index("bin")
            st.bar_chart(hb["n"])
            st.caption("Model error in 5-point bins, 0 = exact. A game "
                       "landing within a point of the prediction is a coin "
                       "on its edge at this spread, not proof of precision.")

            st.subheader("Graded picks")
            st.caption("Every graded row, counted or not. timing: pre = saved "
                       "before kickoff; pinned = saved after but priced off "
                       "ratings archived before kickoff; after = priced with "
                       "the result known (not counted).")
            board_table(pd.DataFrame(graded_s),
                        team_cols=("away", "home", "bet"),
                        signal_cols=("result",),
                        dim_cols=("week", "score", "clean", "note",
                                  "pred", "actual", "mkt_resid"))
        else:
            st.info("Saved boards found, but none of those games have "
                    "finished yet.")
        st.divider()
        st.markdown("##### Backtest (no hindsight)")

    st.caption("Re-prices every completed week and grades it against the "
               "closing line. A week uses its archived ratings file if there "
               "is one, otherwise ratings rebuilt from scores before that "
               "week. Rebuilt weeks test this kind of model; they aren't the "
               "picks the app showed you. The saved record above is.")
    if week <= 1:
        st.info("No completed weeks yet this season. Come back after Week 1 "
                "and this fills in automatically.")
    else:
        weeks = tuple(w for w in played_weeks(int(season))[0] if w <= int(week))
        with st.spinner("Re-pricing past weeks…"):
            try:
                graded = [g for g in load_backtest(
                    int(season), weeks, hfa, factor_scale,
                    sb_winner.strip().upper() or None,
                    sb_loser.strip().upper() or None) if g["result"]]
            except Exception:
                graded = []
        if not graded:
            st.info("No graded games yet.")
        else:
            o = hist.overall(graded)
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Record", f"{o['W']}-{o['L']}" + (f"-{o['P']}" if o['P'] else ""))
            c2.metric("Win %", f"{o['win_pct']}%" if o['win_pct'] is not None else "—")
            c3.metric("Units (-110)", f"{o['units']:+.2f}")
            c4.metric("Breakeven", f"{o['breakeven']}%")

            st.subheader("Does a bigger edge mean a better record?")
            bstats = pd.DataFrame(hist.bucket_stats(graded))
            board_table(bstats, dim_cols=("bucket",))
            chartable = bstats.dropna(subset=["win_pct"]).set_index("bucket")
            if len(chartable):
                st.bar_chart(chartable["win_pct"])
                st.caption("Breakeven at -110 juice is 52.4%. A rising line "
                           "left-to-right is the result you want; a flat or "
                           "falling one means edge size is not predictive.")

            st.subheader("Every graded pick")
            board_table(pd.DataFrame(graded), team_cols=("away", "home", "bet"),
                        signal_cols=("result",), dim_cols=("week", "score"))

    # ---- repair / backfill the saved record for this week
    st.divider()
    st.subheader("🛠 Repair this week's record")
    st.caption(
        "Fills gaps in the saved board for the week you ran. Rows saved "
        "after kickoff have an EMPTY market — ESPN drops the odds once a "
        "game goes live — so they can't be graded. This fills those from "
        "nflverse's closing line, keeping the saved Walters line untouched. "
        "Games that were never saved at all are added from this run. Rows "
        "that already have a market are never modified.")
    started_keys = {(r["away"], r["home"]) for r in results
                    if r.get("started") or r.get("completed_scores")}
    n_missing = sum(1 for k in started_keys
                    if k not in already)
    st.caption(f"Week {int(week)}: {len(started_keys)} game(s) kicked off, "
               f"{n_missing} of them not in the saved board.")
    if n_missing and abs(hfa - 1.0) > 1e-9 and int(week) <= 2:
        st.warning(
            f"Missing games are computed with the CURRENT home-field "
            f"setting ({hfa:g}). Weeks 1-2 were saved at 1.0 — set the "
            "slider to 1.0 before repairing them so the week stays "
            "internally consistent.")
    if not (GH_TOKEN and GH_REPO):
        st.info("Needs `github_token` and `github_repo` in Secrets.")
    elif SAVE_PW and not st.session_state.get("save_unlocked"):
        st.info("Unlock saving on the Best Bets tab first.")
    elif st.button(f"🛠 Repair week {int(week)}", key="repair_btn",
                   use_container_width=True):
        closing = load_closing(int(season))
        if not closing:
            st.error("Couldn't load nflverse closing lines — nothing changed.")
        else:
            fresh = [row for row in df.to_dict("records")
                     if (row["Away"], row["Home"]) in started_keys]
            cols = [c for c in df.columns if not c.startswith("_")]
            try:
                c = snap.repair_week(GH_REPO, GH_TOKEN, int(season),
                                     int(week), fresh, cols, closing)
                st.success(
                    f"Week {int(week)}: {c['filled']} empty market(s) filled, "
                    f"{c['added']} missing game(s) added, {c['kept']} "
                    f"original record(s) untouched"
                    + (f", {c['unresolved']} without a closing line yet"
                       if c['unresolved'] else "") + ".")
                if c['unresolved']:
                    st.caption("Unresolved games are usually ones nflverse "
                               "hasn't posted yet — rerun the repair later.")
            except Exception as e:
                st.error(f"Repair failed: {e}")

# --- Formula record and Overlap ----------------------------------------------
# Last on purpose: the first load reads a season of pages, and everything above
# is already on screen and usable by then. Cached for an hour afterwards.
def season_formula(yr: int) -> dict:
    """Formula inputs for one season, or an 'error' to show instead."""
    weeks, finished = played_weeks(yr)
    if not weeks:
        return dict(error="No finished games with scores available yet.")
    try:
        rows, missing, no_open = load_formula_weeks(yr, weeks, finished)
    except Exception:
        return dict(error=f"Couldn't read past splits for {yr} this run.")
    return dict(rows=rows, missing=missing, no_open=no_open, weeks=weeks,
                finished=finished, closing=load_closing(yr))


def season_walters(yr: int, weeks: tuple) -> list[dict]:
    """Re-priced Walters rows for one season, raw and injury-adjusted."""
    w, l = ((sb_winner.strip().upper() or None, sb_loser.strip().upper() or None)
            if yr == int(season) else PAST_SB.get(yr, (None, None)))
    try:
        rows = load_backtest(yr, weeks, hfa, factor_scale, w, l)
    except Exception:
        return []
    data = injury_data(yr)

    def price(wk, away, home):
        a = inj_val.home_adjustment(data, wk, away, home)
        return None if a is None else a["points"]
    return hist.add_injury(rows, price)


def archive_button(f: dict, yr: int):
    """Store a season's splits and openers in the repo: later loads are quick
    and nothing is lost if the site stops serving old weeks."""
    if not (GH_TOKEN and GH_REPO) or (
            SAVE_PW and not st.session_state.get("save_unlocked")):
        return
    if st.button(f"💾 Archive {yr} splits and openers to GitHub",
                 key=f"formula_archive_{yr}",
                 help="Only finished weeks are saved."):
        try:
            keep = [r for r in f["rows"] if r["week"] in f["finished"]]
            res = snap.save_text(
                GH_REPO, GH_TOKEN, flog.path_for(yr), flog.to_csv(keep),
                f"Formula splits archive {yr}: {len(keep)} games")
            st.success("Archived." if res == "saved"
                       else "Already up to date.")
        except Exception as e:
            st.error(f"Archive failed: {e}")


with tab_form:
    st.caption("Every side the Formula would have flagged this season, graded "
               "against the closing number. It rebuilds itself from past "
               "weeks, so nothing has to be logged by hand. It uses the "
               "Formula sliders on the Best Bets tab: move those and this "
               "re-grades.")
    with st.spinner("Loading the season's splits and opening lines…"):
        F = season_formula(int(season))
    if F.get("error"):
        st.info(F["error"])
    else:
        f_picks = flog.picks(F["rows"], F["closing"], max_against,
                             max_bets, max_money, min_diff)
        f_sp = [p for p in f_picks if p["market"] == "spread"]
        f_ou = [p for p in f_picks if p["market"] == "total"]
        k1, k2 = st.columns(2)
        record_box(k1, "Formula spreads", f_sp, " sides")
        record_box(k2, "Formula totals", f_ou, " sides")
        st.caption(f"bets < {max_bets:g}%, money < {max_money:g}%, gap ≥ "
                   f"{min_diff:g}, {line_txt}. Breakeven is 52.4%. If you "
                   "move the sliders until this looks good, you've fitted the past, "
                   "not found an edge: pick the rule first, then read it.")
        n_bad = flog.unread(F["rows"])
        st.caption(
            f"{len(F['rows'])} games from {len(F['weeks']) - len(F['missing'])} "
            "weeks, using the final percentages at kickoff."
            + (f" Couldn't read week(s) {', '.join(map(str, F['missing']))}."
               if F["missing"] else "")
            + (f" {n_bad} game(s) have an incomplete split." if n_bad else "")
            + (f" {F['no_open']} finished game(s) have no opening line, so "
               "the line rule couldn't be checked on them."
               if F["no_open"] else ""))

        st.subheader("Does a bigger money gap win more?")
        g1, g2 = st.columns(2)
        with g1:
            st.markdown("**Spreads**")
            board_table(pd.DataFrame(flog.diff_table(f_sp)), dim_cols=("Gap",))
        with g2:
            st.markdown("**Totals**")
            board_table(pd.DataFrame(flog.diff_table(f_ou)), dim_cols=("Gap",))

        if f_picks:
            st.subheader("Every graded side")
            board_table(pd.DataFrame(sorted(
                f_picks, key=lambda p: (-p["week"], -p["diff"])))
                .drop(columns=["season", "mv"]),
                team_cols=("away", "home", "side"), signal_cols=("result",),
                dim_cols=("week", "market", "score", "move"))

        archive_button(F, int(season))

with tab_over:
    st.caption("Games where the Formula and Walters landed on the same spread "
               "side. Uses the Formula sliders on the Best Bets tab.")
    o1, o2 = st.columns(2)
    ov_kind = o1.radio("Walters edge", ["Raw", "Injury-adjusted"],
                       key="ov_kind", horizontal=True)
    ov_edge = o2.slider("Min Walters edge (pts)", 1.0, 8.0, 1.0, 0.5,
                        key="ov_edge",
                        help="1 point is the smallest edge the model bets.")
    ov_last = o1.checkbox(f"Add the {int(season) - 1} season", value=False,
                          key="ov_last",
                          help="Roughly doubles the rebuilt sample. The first "
                               "load takes a minute or so.")
    if F.get("error"):
        st.info(F["error"])
    else:
        inj_on = ov_kind == "Injury-adjusted"
        with st.spinner("Matching the two methods…"):
            packs = [(F, season_walters(int(season), F["weeks"]))]
            if ov_last:
                F0 = season_formula(int(season) - 1)
                if F0.get("error"):
                    st.info(F0["error"])
                else:
                    packs.append((F0, season_walters(int(season) - 1,
                                                     F0["weeks"])))

        def formula_sides(limit):
            return [p for f, _ in packs for p in flog.picks(
                f["rows"], f["closing"], limit, max_bets, max_money,
                min_diff)]

        f_any, f_rule = formula_sides(None), formula_sides(max_against)
        rebuilt_rows = [g for _, w in packs for g in w]
        rebuilt = overlap.join(f_any, rebuilt_rows, ov_edge, inj_on)
        ruled = overlap.join(f_rule, rebuilt_rows, ov_edge, inj_on)
        real = overlap.join(f_any, rows_counted, ov_edge, inj_on)
        boards = overlap.join(f_any, rows_all, ov_edge, inj_on)

        def agreed(rows):
            return [r for r in rows if r["group"] == overlap.AGREE]

        st.subheader("When both agree")
        b1, b2 = st.columns(2)
        record_box(b1, "No hindsight · any line move", agreed(rebuilt),
                   " games")
        record_box(b2, f"No hindsight · {line_txt}", agreed(ruled), " games")
        st.markdown(f"**No hindsight, any line move:** "
                    f"{overlap.verdict(rebuilt)}")
        st.caption("Every week re-priced with ratings made only from earlier "
                   "scores. Those run about two points a game away from Sonny "
                   "Moore's, so this tests the idea, not your exact picks.")
        if not rebuilt_rows:
            st.warning("Couldn't re-price past weeks this run.")
        b3, b4 = st.columns(2)
        record_box(b3, "Your boards · saved before kickoff", agreed(real),
                   " games")
        record_box(b4, "Your boards · all, with hindsight", agreed(boards),
                   " games")
        st.caption("The right-hand box includes games priced after they were "
                   "played, off ratings that already knew the score. It's "
                   "what the app showed you, and it flatters the record. "
                   "Don't bet off it.")

        st.subheader("Is agreeing better than either one alone?")
        board_table(pd.DataFrame(overlap.by_group(rebuilt)),
                    dim_cols=("Group",))
        st.caption("No hindsight, any line move. 'Opposite sides' is graded "
                   "on the Formula side. Agreement only means something if "
                   "its row beats both 'only' rows.")

        st.subheader("Does line movement matter when they agree?")
        board_table(pd.DataFrame(overlap.by_move(rebuilt)),
                    dim_cols=("Line",))
        st.caption("Measured from ESPN's opener, which is often posted weeks "
                   "before the game. Expect big moves against: when a line "
                   "runs away from a team, the model's edge on that team "
                   "grows, so Walters tends to pick sides the line left "
                   "behind.")

        st.subheader("By Walters edge, when they agree")
        board_table(pd.DataFrame(overlap.by_edge(rebuilt)),
                    dim_cols=("Walters edge",))

        for title, rows_ in (("no hindsight", rebuilt),
                             ("your saved boards", boards)):
            hit = sorted(agreed(rows_),
                         key=lambda r: (-(r["season"] or 0), -r["week"]))
            if hit:
                st.subheader(f"Every agreement — {title}")
                board_table(pd.DataFrame(hit).drop(columns=["group", "mv"]),
                            team_cols=("away", "home", "formula", "walters"),
                            signal_cols=("result",),
                            dim_cols=("season", "week", "score", "move",
                                      "priced"))
        if boards:
            st.caption("priced: pre or pinned = before kickoff; after = once "
                       "the result was known; archived = that week's Sonny "
                       "Moore file; rebuilt = ratings from earlier scores.")

        if len(packs) > 1:
            st.divider()
            archive_button(packs[1][0], int(season) - 1)
