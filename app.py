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
from walters import asof, autosave, lines, overlap
from walters import bets as betlog      # 'bets' is a loop variable below
from walters.board import (DEFAULT_HFA, SB_LOSER, SB_WINNER, bet_str,
                           board_rows, edge_cells, slate_of)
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
@media (max-width: 640px) {
  .board { font-size: 0.78rem; }
  .board td, .board th { padding: 5px 5px; }
}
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


@st.cache_data(ttl=60, show_spinner=False)
def load_bets(season: int) -> list[dict]:
    """The bet log, from the repo. Raises on failure so an outage is never
    mistaken for an empty log."""
    return betlog.load(st.secrets.get("github_repo", ""),
                     st.secrets.get("github_token", ""), season)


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
    for w in weeks:                  # our own logged lines, where they exist
        ours = {k: v for k, v in lines.load_local(season, w).items()
                if {"open_home_spread", "close_home_spread"} <= v.keys()}
        for r in rows:
            if r["week"] == w and (r["away"], r["home"]) in ours:
                r.update(ours[(r["away"], r["home"])])
    no_open = flog.add_openers(rows, load_closing(season),
                               openers_api.fetch_many)
    for r in rows:
        r["season"] = season
    return rows, missing, no_open


@st.cache_data(ttl=3600, show_spinner=False)
def load_backtest(season: int, weeks: tuple, hfa: float, factor_scale: float,
                  sb_winner: str | None, sb_loser: str | None) -> list[dict]:
    """The season replay: past weeks re-priced with only what was known
    before each game. See walters/asof.py."""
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
        "Home field advantage (pts)", 0.0, 4.0, DEFAULT_HFA, 0.1,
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
    sb_winner = st.selectbox("Last SB winner", _opts, index=_opts.index(SB_WINNER))
    sb_loser = st.selectbox("Last SB loser", _opts, index=_opts.index(SB_LOSER))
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
    # shape on the next tap and st.tabs would jump back to the first one.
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


# Saved with the board but not worth a column on screen.
HIDDEN_COLS = ["Kickoff", "Open (Home)", "Total", "Open Total"]


# The full board is built once, above the tabs, because both This Week
# (for saving) and the Walters board (for display) need it.
# Our own same-week opener beats ESPN's, which can be weeks old.
lines.apply_openers(results, int(season), int(week))
_rows = board_rows(results, hfa)
df = pd.DataFrame(_rows)
GH_TOKEN = st.secrets.get("github_token", "")
GH_REPO = st.secrets.get("github_repo", "")
SAVE_PW = st.secrets.get("save_password", "")
saved_rows = {}
if GH_TOKEN and GH_REPO:
    try:
        saved_rows = snap.saved_rows(GH_REPO, GH_TOKEN, int(season), int(week))
    except Exception:
        pass
already = set(saved_rows)
df["Saved"] = ["✓" if (a, h) in already else ""
               for a, h in zip(df["Away"], df["Home"])]
# Sorted by the raw edge; the injury edge sits beside it. See
# board.edge_cells for why the injury number doesn't do the ranking.
df = (df.assign(_k=df["Edge"].astype("float64"))
      .sort_values("_k", ascending=False, na_position="last")
      .drop(columns="_k"))

st.caption(f"Now: {now_et()} — all kickoff times shown in Eastern.")


# Saved-board grading is computed once, here, above the tabs. History owns the
# detail but Record shows the headline, and Streamlit runs every tab body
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


def unlocked(key: str) -> bool:
    """True once the save password is in. Draws the box until then."""
    if not SAVE_PW or st.session_state.get("save_unlocked"):
        return True
    entered = st.text_input("Password to save", type="password", key=key)
    if entered == SAVE_PW:
        st.session_state["save_unlocked"] = True
        st.rerun()
    elif entered:
        st.error("Wrong password.")
    return False


tab_week, tab_rec, tab_deep = st.tabs(
    ["🏈 This Week", "📊 Record", "🔧 Details"])
with tab_deep:
    tab_w, tab_form, tab_over, tab_hist = st.tabs(
        ["Walters board", "Formula", "Overlap", "History & repair"])
with tab_form:
    # This week's Formula detail sits above the season record in that tab.
    screens_box = st.container()

# --- This Week ---------------------------------------------------------------
# One table to act on. Settings are read before it and drawn below it.
with tab_week:
    week_box = st.container()
    bet_box = st.container()
    save_box = st.container()
    settings = st.expander("⚙️ Settings")

with settings:
    st.markdown("**Walters**")
    min_edge = st.slider("Edge that counts as a play (pts)", 1.0, 12.0, 4.0,
                         0.5, key="bb_min_edge",
                         help="Marks the ⭐ edges and sets the cutoff on the "
                              "Record tab.")
    st.markdown("**Formula**")
    max_bets = st.slider("Max bets % on the side", 5.0, 100.0, 40.0, 1.0,
                         key="bb_max_bets",
                         help="Ticket minority — the public is elsewhere.")
    max_money = st.slider("Max money % on the side", 20.0, 100.0, 40.0, 1.0,
                          key="bb_max_money")
    min_diff = st.slider("Min money − bets differential", 0.0, 30.0, 1.0, 0.5,
                         key="bb_min_diff")
    max_against = st.select_slider(
        "How far the line may move against the side",
        options=[0.0, 0.5, 1.0, 2.0, 3.0, None], value=None,
        key="bb_max_against",
        format_func=lambda v: "any" if v is None else f"{v:g} pt",
        help="Starts at 'any' because ESPN's opener is often a number posted "
             "weeks before the game, so a stricter rule drops good sides. "
             "From week 16 of 2026 the auto-save job logs its own opener "
             "early each week, and that's used instead.")
    line_txt = ("any line move" if max_against is None else
                f"line no more than {max_against:g} against")
    st.markdown("**Games**")
    # A game that has kicked off is not a bet any more. This is separate
    # from "already saved" — it drops finished games even if never recorded.
    backfill = st.checkbox(
        "Include games that already kicked off", value=False,
        key="bb_backfill",
        help="For looking back. The Walters line is only fair while this "
             "week's ratings are pinned by an archived ratings file.")
    if st.button("🔄 Refresh splits", key="bb_refresh_splits",
                 help="Pull scoresandodds again for every game this week."):
        load_splits.clear()

with week_box:
    live = results if backfill else [r for r in results
                                     if not r.get("completed_scores")]
    dropped = len(results) - len(live)
    if backfill and not had_file and any(r.get("completed_scores")
                                         for r in results):
        st.warning("Finished games are priced off live Sonny Moore ratings, "
                   "which have moved since kickoff. Those Walters lines will "
                   "not match what the model showed at the time.")
    splits = load_splits(int(season), int(week))
    if not splits:
        st.warning("Splits unavailable — the Formula columns are empty this "
                   "run. Walters picks are unaffected.")

    def _move(cur, opn):
        return None if (cur is None or opn is None) else round(cur - opn, 1)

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
                ml_b, ml_m = splits_api.moneyline(
                    s, "home" if side == r["home"] else "away")
                sp_rows.append({
                    "Away": r["away"], "Home": r["home"],
                    "Market": "spread", "Side": side,
                    "HomeSpread": ch, "Open": opn, "Now": now,
                    "Bets%": sig["bets_pct"], "Money%": sig["money_pct"],
                    "Diff": sig["differential"],
                    "Move": sig["line_move"] if sig["line_move"] is not None else "",
                    "ML bets%": ml_b, "ML money%": ml_m,
                    "ML": splits_api.ml_mark(ml_b, ml_m, max_money, min_diff,
                                             max_bets),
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

    f_side = {(x["Away"], x["Home"]): x["Side"] for x in sp_rows}
    f_ml = {(x["Away"], x["Home"]): x["ML"] for x in sp_rows}
    wk_rows = []
    for r in live:
        side = r["bet_side"]
        form = f_side.get((r["away"], r["home"]), "")
        raw_txt, inj_txt = edge_cells(r, min_edge)
        wk_rows.append({
            "_k": -1 if r["edge"] is None else abs(r["edge"]),
            "": "🎯" if side and form == side else "",
            "Game": f"{r['away']} @ {r['home']}"
                    + (" 🚑" if r["qb_flag"] else ""),
            "Bet": bet_str(r) or "—",
            "Raw": raw_txt,
            "Injury": inj_txt,
            "Formula": f"{form} {f_ml.get((r['away'], r['home']), '')}".strip(),
        })
    wk_rows.sort(key=lambda x: -x["_k"])
    if wk_rows:
        board_table(pd.DataFrame(wk_rows).drop(columns="_k"),
                    team_cols=("Bet",), signal_cols=("Formula",))
        st.caption("**Raw** is the model's edge before injuries. It picks "
                   "the bet and sorts the table. **Injury** is the same edge "
                   f"after them. ⭐ marks a Raw edge of {min_edge:g}+. Injury "
                   "gets one too if it's also that big on the same team, "
                   "never by itself. A team name beside a number means that "
                   "edge is on a team other than the bet. 🎯 the Formula is "
                   "on the same side · 🚑 a starting QB is in doubt. In the "
                   "Formula column, 💰 means that team passes the Formula on "
                   "the moneyline too, and ⚠️ means most of the moneyline "
                   "money is already on it."
                   + (f" {dropped} finished game(s) hidden." if dropped else ""))
    else:
        st.info("Every game this week has kicked off.")
    if ou_rows:
        st.markdown("**Formula totals**")
        board_table(pd.DataFrame([{
            "Game": f"{x['Away']} @ {x['Home']}",
            "Bet": f"{x['Side']} {x['Total']:g}" if x["Total"] is not None
                   else x["Side"],
            "Bets": f"{x['Bets%']:g}%", "Money": f"{x['Money%']:g}%",
        } for x in sorted(ou_rows, key=lambda x: -x["Diff"])]),
            team_cols=("Bet",), dim_cols=("Bets", "Money"))

with screens_box:
    st.markdown("#### This week")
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


with bet_box, st.expander("✍️ Log a bet"):
    if st.session_state.get("bet_msg"):
        st.success(st.session_state.pop("bet_msg"))
    if not (GH_TOKEN and GH_REPO):
        st.info("Add `github_token` and `github_repo` in the app's Streamlit "
                "**Secrets** to log bets.")
    elif unlocked("bet_pw_input"):
        _by_game = {f"{r['away']} @ {r['home']}": r for r in sorted(
            results, key=lambda r: (bool(r.get("completed_scores")),
                                    r.get("date_utc") or ""))}
        b_game = st.selectbox(f"Week {int(week)} game", list(_by_game),
                              key=f"bet_game_{season}_{week}")
        br = _by_game[b_game]
        ba, bh = br["away"], br["home"]
        b_mkt = st.radio("Bet", betlog.MARKETS, horizontal=True, key="bet_mkt")
        _sides = ["Over", "Under"] if b_mkt == "Total" else [ba, bh]
        _k = f"{season}_{week}_{ba}_{bh}_{b_mkt}"
        b_side = st.radio(
            "Side", _sides, horizontal=True, key=f"bet_side_{_k}",
            index=_sides.index(br["bet_side"])
            if br["bet_side"] in _sides else 0)
        _mh = br.get("market_home_spread")
        if b_mkt == "Total":
            _line = br.get("market_total")
        else:
            _line = None if _mh is None else (_mh if b_side == bh else -_mh)
        l1, l2 = st.columns(2)
        # Greyed out for a moneyline, not removed: the page keeps its shape.
        b_line = l1.number_input(
            "Line you got", value=None if b_mkt == "Moneyline" else
            (None if _line is None else float(_line)), step=0.5, format="%.1f",
            key=f"bet_line_{_k}_{b_side}", disabled=b_mkt == "Moneyline",
            help="From your side: -3.5 if you laid it, 3.5 if you took it.")
        b_where = l2.radio("Where", [betlog.BOOK, betlog.KALSHI], horizontal=True,
                           key="bet_where")
        p1, p2 = st.columns(2)
        if b_where == betlog.KALSHI:
            b_price = p1.number_input(
                "Cents per contract, with fees", 1.0, 99.0, 52.0, 0.5,
                format="%.1f", key="bet_price_k")
        else:
            b_price = p1.number_input("Odds", value=-110, step=5,
                                      key="bet_price_b")
        b_units = p2.number_input(
            "Units risked", 0.05, 100.0, 1.0, 0.25, key="bet_units",
            help="1 unit = your normal bet. On Kalshi it's what you paid.")
        _started = bool(br.get("completed_scores")) or (
            bool(br.get("date_utc")) and
            autosave.kick(br) <= dt.datetime.now(dt.timezone.utc))
        if _started:
            st.caption("This game has kicked off, so the bet is marked as "
                       "logged late and kept out of the main bet record.")
        if st.button("Log bet", type="primary", use_container_width=True,
                     key="bet_save"):
            # After kickoff the model's line only counts if it was saved
            # before; the Formula flag is filled in from the final splits.
            _w = br.get("walters_home_line")
            if _started:
                _sr = saved_rows.get((ba, bh)) or {}
                _w = (_sr.get("Walters (Home)") if hist.row_timing(
                    _sr, int(week), load_audit(int(season))) in hist.COUNTED
                    else None)
            _f = ""
            if splits.get((ba, bh)) and not _started:
                _pool = ou_rows if b_mkt == "Total" else sp_rows
                _f = int(any(x["Away"] == ba and x["Home"] == bh
                             and x["Side"] == b_side for x in _pool))
            _bet = dict(Week=int(week), Away=ba, Home=bh,
                        Kickoff=br.get("date_utc") or "", Market=b_mkt,
                        Side=b_side, Venue=b_where, Price=b_price,
                        Line=None if b_mkt == "Moneyline" else b_line,
                        Units=b_units, Formula=_f,
                        Edge=betlog.edge_for(b_mkt, b_side, bh, b_line, _w, _mh))
            _why = betlog.problem(_bet)
            if _why:
                st.error(_why)
            else:
                try:
                    _new = betlog.add(GH_REPO, GH_TOKEN, int(season), _bet)
                except Exception as e:
                    st.error(f"Not logged — {e}")
                else:
                    load_bets.clear()
                    st.session_state["bet_msg"] = (
                        f"Logged {betlog.label(_bet)} at {betlog.price_txt(_bet)}, "
                        f"{b_units:g}u." if _new
                        else "That bet was already logged.")
                    st.rerun()
        st.caption("Your GitHub repo is public, so anyone can see logged "
                   "bets. That's why this takes units, not dollars.")
        try:
            _mine = [b for b in load_bets(int(season))
                     if str(b["Week"]) == str(int(week))]
        except Exception as e:
            _mine = []
            st.warning(f"Couldn't read the bet log: {e}")
        if _mine:
            st.markdown(f"**Week {int(week)} bets**")
            board_table(pd.DataFrame([{
                "Bet": betlog.label(b), "Game": f"{b['Away']} @ {b['Home']}",
                "Price": betlog.price_txt(b), "Units": b["Units"],
            } for b in _mine]), team_cols=("Bet",), dim_cols=("Game",))
            _ids = {b["Id"]: f"{betlog.label(b)} ({b['Away']} @ {b['Home']}), "
                             f"{betlog.price_txt(b)}, {b['Units']}u"
                    for b in _mine}
            _gone = st.selectbox("Remove one", list(_ids), index=None,
                                 format_func=_ids.get, key="bet_remove",
                                 placeholder="Logged by mistake?")
            if st.button("Remove bet", key="bet_remove_btn",
                         disabled=_gone is None):
                try:
                    betlog.remove(GH_REPO, GH_TOKEN, int(season), _gone)
                except Exception as e:
                    st.error(f"Not removed — {e}")
                else:
                    load_bets.clear()
                    st.session_state["bet_msg"] = f"Removed {_ids[_gone]}."
                    st.rerun()


with save_box:
    # Is the auto-save doing its job? Anything that got away shows up here.
    _now = dt.datetime.now(dt.timezone.utc)
    _kick = {(r["away"], r["home"]): autosave.kick(r) for r in results
             if r.get("date_utc")}
    _lost = [f"{a} @ {h}" for (a, h), k in _kick.items()
             if k <= _now and (a, h) not in already]
    _next = min((k for g, k in _kick.items()
                 if k > _now and g not in already), default=None)
    if GH_TOKEN and GH_REPO:
        if _lost:
            st.warning("Kicked off without being saved: " + ", ".join(_lost)
                       + ". These can't count toward your record.")
        # A repaired game is on file but was priced after kickoff, so it
        # must not read as a normal save.
        _timing = [hist.row_timing(saved_rows[g], int(week),
                                   load_audit(int(season)))
                   for g in already & set(_kick)]
        _n_ok = sum(t in hist.COUNTED for t in _timing)
        _n_late = len(_timing) - _n_ok
        st.caption(f"💾 {_n_ok} of {len(_kick)} games saved before kickoff"
                   + (f", {_n_late} repaired afterward (not in your record)"
                      if _n_late else "") + ". " + (
                       "Next auto-save: about " + kickoff_et(
                           (_next - autosave.LEAD).isoformat()) + " ET."
                       if _next else "Nothing left to save this week."))

with save_box, st.expander("Save by hand"):
    # ---- save the Walters board, by slate
    st.caption("You normally don't need this: the auto-save job saves each "
               "game about 15 minutes before kickoff. Saving here locks in "
               "the number as it is now, and the job won't replace it.")

    if not (GH_TOKEN and GH_REPO):
        st.info("Add `github_token` and `github_repo` in the app's Streamlit "
                "**Secrets** to enable saving.")
    elif unlocked("save_pw_input"):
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
            if _kick and all(k <= _now for k in _kick.values()):
                st.info("No games left to save this week.")
            else:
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
    st.caption("Sorted by Edge, the model as it has always "
               "been. Edge (Inj) adds "
               "points for the starting QB and every missing regular, from "
               "the official report and snap counts. On 385 games it wasn't "
               "fitted to, it cut the prediction error from 12.7 to 12.4 points "
               "(closing line: 12.0). It did not beat the spread there, so "
               "a bigger Edge (Inj) isn't proven to win more.")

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
    st.caption("Saving to the repo lives on the **This Week** tab — one "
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
        st.markdown("##### Season replay — every Walters pick")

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
        st.info("Unlock saving on the This Week tab first.")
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


# Everything the Record and Details tabs share, loaded once.
with tab_rec:
    with st.spinner("Loading the season…"):
        F = season_formula(int(season))
        replay = (season_walters(int(season), F["weeks"])
                  if not F.get("error") else [])


with tab_form:
    st.caption("Every side the Formula would have flagged this season, graded "
               "against the closing number. It rebuilds itself from past "
               "weeks, so nothing has to be logged by hand. It uses the "
               "Formula settings on This Week: change those and this "
               "re-grades.")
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

        st.subheader("Does the moneyline back it up?")
        board_table(pd.DataFrame(flog.ml_table(f_sp)), dim_cols=("Moneyline",))
        st.caption("Formula spread sides, split by the same team's moneyline. "
                   "💰 it passes the same bets, money and gap settings there "
                   "(moneyline movement is ignored). ⚠️ it already has at "
                   "least half the moneyline money.")

        if f_picks:
            st.subheader("Every graded side")
            board_table(pd.DataFrame(sorted(
                f_picks, key=lambda p: (-p["week"], -p["diff"])))
                .drop(columns=["season", "mv"]),
                team_cols=("away", "home", "side"), signal_cols=("result",),
                dim_cols=("week", "market", "score", "move"))

with tab_over:
    st.caption("Games where the Formula and Walters landed on the same spread "
               "side. Uses the Formula settings on This Week.")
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
            packs = [(F, replay)]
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
        record_box(b1, "Season replay", agreed(rebuilt), " games")
        record_box(b2, "Live picks", agreed(real), " games")
        st.markdown(f"**Season replay:** {overlap.verdict(rebuilt)}")
        if max_against is not None:
            o = hist.overall(agreed(ruled))
            st.caption(f"With your line rule ({line_txt}): {o['W']}-{o['L']} "
                       f"on {o['n']}. The boxes and tables ignore line "
                       "movement.")
        if not rebuilt_rows:
            st.warning("Couldn't replay past weeks this run.")
        o = hist.overall(agreed(boards))
        st.caption(f"Every board you've saved shows {o['W']}-{o['L']}, but "
                   "that includes games saved after they were played, priced "
                   "off ratings that already knew the score. Don't bet off it.")

        st.subheader("Is agreeing better than either one alone?")
        board_table(pd.DataFrame(overlap.by_group(rebuilt)),
                    dim_cols=("Group",))
        st.caption("Season replay. 'Opposite sides' is graded "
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

        for title, rows_ in (("season replay", rebuilt),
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

# --- Record ------------------------------------------------------------------
def rec_txt(rows: list[dict]) -> str:
    o = hist.overall(rows)
    if not o["n"]:
        return "—"
    return (f"{o['W']}-{o['L']}" + (f"-{o['P']}" if o["P"] else "")
            + (f" ({o['win_pct']:.0f}%)" if o["win_pct"] is not None else ""))


def record_table(walters: list[dict], formula: list[dict]) -> pd.DataFrame:
    """Every method at a glance, on the raw and the injury-adjusted edge."""
    def won(injured, cut):
        e, r = (("edge_inj", "result_inj") if injured else ("edge", "result"))
        return [dict(result=g[r]) for g in walters
                if g.get(r) and round(abs(g.get(e) or 0), 1) >= cut]

    def both(injured, cut):
        return [r for r in overlap.join(formula, walters, cut, injured)
                if r["group"] == overlap.AGREE]
    c = f"{min_edge:g}+"
    games = {(g["week"], g["away"], g["home"]) for g in walters}
    alone = [p for p in formula if p["market"] == "spread"
             and (p["week"], p["away"], p["home"]) in games]
    rows = [("Walters, every pick", won(False, 1), won(True, 1)),
            (f"Walters {c}", won(False, min_edge), won(True, min_edge)),
            ("Formula spreads", alone, alone),
            (f"Formula {splits_api.ML_BONUS}", *[
                [p for p in alone if p["ml"] == splits_api.ML_BONUS]] * 2),
            ("🎯 Both agree", both(False, 1), both(True, 1)),
            (f"🎯 Both, Walters {c}", both(False, min_edge),
             both(True, min_edge))]
    return pd.DataFrame([{"": n, "Raw edge": rec_txt(a),
                          "Injury edge": rec_txt(b)} for n, a, b in rows])


with tab_rec:
    f_all = ([] if F.get("error") else
             flog.picks(F["rows"], F["closing"], max_against, max_bets,
                        max_money, min_diff))
    st.markdown("#### My bets")
    _bets, _bets_err = [], ""
    if GH_TOKEN and GH_REPO:
        try:
            _bets = betlog.grade(load_bets(int(season)),
                               load_closing(int(season)), f_all)
        except Exception as e:
            _bets_err = str(e)
    _ontime = [b for b in _bets if not b["late"]]
    _late = [b for b in _bets if b["late"]]

    def bet_txt(o):
        return (f"{o['W']}-{o['L']}" + (f"-{o['P']}" if o["P"] else "")
                if o["n"] else "—")
    if _bets_err:
        st.warning(f"Couldn't read the bet log: {_bets_err}")
    elif not _bets:
        st.info("No bets logged yet. Add them under **Log a bet** on This "
                "Week.")
    else:
        o = betlog.totals(_ontime)
        _open = sum(1 for b in _bets if not b["result"])
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Record", bet_txt(o))
        m2.metric("Units", f"{o['units']:+.2f}" if o["n"] else "—")
        m3.metric("Return", "—" if o["roi"] is None else f"{o['roi']:+.1f}%")
        m4.metric("vs close", "—" if o["clv"] is None
                  else f"{o['clv']:+.2f} pts")
        st.caption(
            "Bets logged before kickoff, graded on your line and price."
            + (f" At those prices you need {o['breakeven']:.1f}% to break "
               f"even; you're at {o['win_pct']:.1f}%."
               if o["win_pct"] is not None else "")
            + " **vs close** is how much better your number was than the "
              "closing line, on average."
            + (f" {_open} still to be graded." if _open else ""))
        if o["n"]:
            board_table(pd.DataFrame([{
                "": n, "Record": bet_txt(c), "Units": f"{c['units']:+.2f}",
                "vs close": "" if c["clv"] is None else f"{c['clv']:+.2f}",
            } for n, c in betlog.cuts(_ontime, min_edge) if c["n"]]),
                team_cols=("",))
        if _late:
            c = betlog.totals(_late)
            st.caption(f"Logged after kickoff, kept separate: {bet_txt(c)}, "
                       f"{c['units']:+.2f}u.")
        with st.expander("Every bet"):
            board_table(pd.DataFrame([{
                "Wk": b["week"], "Bet": betlog.label(b),
                "Game": f"{b['Away']} @ {b['Home']}",
                "Price": betlog.price_txt(b), "Units": f"{b['units']:g}",
                "Edge": "" if b["edge"] is None else f"{b['edge']:+.1f}",
                "Formula": "✓" if b["formula"] else "",
                "Score": b["score"], "Result": b["result"],
                "Won": "" if b["won"] is None else f"{b['won']:+.2f}",
                "vs close": "" if b["clv"] is None else f"{b['clv']:+.1f}",
                "Late": "✓" if b["late"] else "",
            } for b in sorted(_bets, key=lambda b: (b["week"], b["LoggedAt"]),
                              reverse=True)]),
                team_cols=("Bet",), signal_cols=("Result",),
                dim_cols=("Wk", "Game", "Score"))
    st.markdown("#### Live picks")
    st.caption("Every pick the model made on games saved before kickoff, bet "
               "or not, graded on the saved line.")
    board_table(record_table(rows_counted, f_all), team_cols=("",))
    st.markdown("#### Season replay")
    st.caption("The whole season run again, letting the model see only what "
               "was known before each game. A bigger sample, but not picks "
               "you actually had, and graded on the closing line.")
    if replay:
        board_table(record_table(replay, f_all), team_cols=("",))
    else:
        st.info(F.get("error") or "Couldn't replay past weeks this run.")
    st.caption("Breakeven is 52.4%. Under about 100 bets, a good or bad "
               "record is mostly luck. 'Both agree' uses the Formula settings "
               "on This Week.")
    hits = [r for r in overlap.join(f_all, replay, 1.0, False)
            if r["group"] == overlap.AGREE]
    if hits:
        st.markdown("#### Every time both agreed")
        board_table(pd.DataFrame([{
            "Wk": r["week"], "Game": f"{r['away']} @ {r['home']}",
            "Bet": r["formula"], "Edge": f"{r['edge']:.1f}",
            "Result": r["result"],
        } for r in sorted(hits, key=lambda r: -r["week"])]),
            team_cols=("Bet",), signal_cols=("Result",), dim_cols=("Wk",))
