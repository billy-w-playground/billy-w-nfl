"""Playoff weeks, Kalshi prices and close-game splits."""
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from walters import autosave as a  # noqa: E402
from walters import history as hist  # noqa: E402
from walters import overlap, weeks  # noqa: E402
from walters.board import board_rows  # noqa: E402
from walters.datasources import espn, kalshi  # noqa: E402
from walters.pipeline import run_week  # noqa: E402
from walters.teams import TEAMS  # noqa: E402

UTC = dt.timezone.utc


# ---- weeks -----------------------------------------------------------------
def test_week_numbers_at_each_source():
    assert [weeks.to_espn(w) for w in (1, 18, 19, 21, 22)] == [
        (2, 1), (2, 18), (3, 1), (3, 3), (3, 5)]
    assert [weeks.splits_slug(2025, w) for w in (18, 19, 22)] == [
        "2025-reg-18", "2025-post-1", "2025-post-4"]

    def now(kind, n):
        return weeks.from_espn(dict(season=dict(type=kind),
                                    week=dict(number=n)))
    assert [now(1, 3), now(2, 17), now(3, 1), now(3, 3), now(3, 4),
            now(3, 5), now(4, 1)] == [1, 17, 19, 21, 22, 22, 23]


def test_matchups_not_set_are_left_out():
    def side(ha, abbr):
        return dict(homeAway=ha, team=dict(abbreviation=abbr,
                                           displayName=abbr), score="0")

    def ev(a_, h):
        return dict(id="1", date="2027-01-16T21:30Z", competitions=[dict(
            competitors=[side("home", h), side("away", a_)])])
    seen = {}

    class R:
        def raise_for_status(self):
            pass

        def json(self):
            return dict(events=[ev("TBD", "TBD"), ev("BUF", "NE")])
    old = espn.requests.get
    espn.requests.get = lambda u, params, timeout: seen.update(params) or R()
    try:
        g = espn.fetch_week(2026, 22)
    finally:
        espn.requests.get = old
    assert [(x["away"], x["home"], x["week"]) for x in g] == [
        ("BUF", "NE", 22)]
    assert (seen["seasontype"], seen["week"], seen["dates"]) == (3, 5, 2026)


def test_autosave_finds_a_playoff_round():
    k = dt.datetime(2027, 1, 23, 21, 30, tzinfo=UTC)
    g = [dict(away="A", home="B", date_utc=k.isoformat())]
    wk, games = a.active_week(2026, lambda s, w: g if w == 20 else [],
                              k - dt.timedelta(days=1), 19)
    assert (wk, games) == (20, g)
    assert a.active_week(2026, lambda s, w: [], k, 23) == (0, [])


def _game(away, home, day="Sat", done=False, neutral=False, venue=""):
    return dict(away=away, home=home, game_day=day, completed=done,
                kickoff_et_hour=16.5, neutral_site=neutral, venue=venue,
                date_utc="2027-01-23T21:30:00+00:00", state="pre",
                home_score=20, away_score=17, market_home_spread=-3.0,
                over_under=44.0)


def _hits(week, sched):
    r = run_week(2026, week, {t: 0.0 for t in TEAMS}, None, hfa=1.5,
                 fetch_weather=False,
                 fetch_schedule=lambda s, w: sched.get(w, []))
    return r, [f[0] for f in r[0]["factors"]]


def test_top_seed_gets_the_playoff_bye_not_the_regular_one():
    r, hits = _hits(20, {19: [_game("BUF", "NE", done=True)],
                         20: [_game("BUF", "KC")]})
    assert "Bye in playoffs" in hits
    assert not any("off bye" in h for h in hits)


def test_super_bowl_home_team_is_only_a_label():
    r, hits = _hits(22, {
        21: [_game("BUF", "KC", done=True), _game("PHI", "DET", done=True)],
        22: [_game("KC", "DET", "Sun", neutral=True, venue="SoFi Stadium")]})
    assert not any(w in h for h in hits for w in
                   ("turf", "conference", "Proximity", "bye", "time zones"))
    assert abs(r[0]["walters_home_line"]) <= 0.4    # no home field
    row = board_rows(r, 1.5)[0]
    assert "SB" in row["Flags"] and "INTL" not in row["Flags"]
    assert "VENUE" not in row["Flags"]


# ---- Kalshi ----------------------------------------------------------------
DAY = dt.date(2027, 1, 3)


def _m(event, tail, bid, ask, strike=None):
    return dict(ticker=f"{event}-{tail}", event_ticker=event,
                yes_bid_dollars=bid, yes_ask_dollars=ask, floor_strike=strike,
                volume_fp="10.00")


def test_event_tickers():
    g = kalshi.event_game
    assert g("KXNFLGAME-27JAN03DENNE") == (DAY, "DEN", "NE")
    assert g("KXNFLGAME-27JAN03LARTB") == (DAY, "LAR", "TB")
    assert g("KXNFLGAME-27JAN03NOATL") == (DAY, "NO", "ATL")
    assert g("KXNFLGAME-27JAN02WASJAC")[1:] == ("WSH", "JAX")
    assert g("KXNFLGAME-27JAN02KCLAC")[1:] == ("KC", "LAC")
    assert g("KXNFLGAME-SOMETHING") is None and g(None) is None


def test_every_pair_of_teams_reads_one_way():
    codes = [{"WSH": "WAS", "JAX": "JAC"}.get(t, t) for t in TEAMS] + ["LA"]
    want = dict({c: kalshi.resolve(c) for c in codes}, LA="LAR")
    for x in codes:
        for y in codes:
            if want[x] != want[y]:
                got = kalshi.event_game(f"KXNFLGAME-27JAN03{x}{y}")
                assert got and got[1:] == (want[x], want[y]), (x, y, got)


def test_spread_quotes_cover_both_sides():
    e = "KXNFLSPREAD-27JAN03DENNE"
    c = kalshi.parse("spread", [
        _m(e, "DEN4", "0.4400", "0.4600", 3.5),
        _m(e, "DEN3", "0.5000", "0.5200", 2.5),
        _m(e, "NE4", "0.1000", "0.4000", 3.5)])[(DAY, "DEN", "NE")]
    q = kalshi.spread_quote
    assert q(c, "DEN", -3.5) == (-3.5, 0.46)
    assert q(c, "NE", 3.5) == (3.5, 0.56)       # NO on Denver by over 3.5
    # -3 isn't listed: take the easier half point.
    assert q(c, "DEN", -3.0) == (-2.5, 0.52)
    assert q(c, "NE", 3.0) == (3.5, 0.56)
    assert q(c, "NE", -3.5) is None             # 30-cent gap: no real price
    assert q(c, "DEN", -9.5) is None and q([], "DEN", -3) is None


def test_prices_match_the_game_by_eastern_date():
    g = dict(away="DEN", home="NE", date_utc="2027-01-04T01:20:00+00:00")
    e = "KXNFLGAME-27JAN03DENNE"
    p = kalshi.parse("winner", [_m(e, "NE", "0.38", "0.39"),
                                _m(e, "DEN", "0.61", "0.63"),
                                _m(e, "TIE", "0.01", "0.02")])
    r = kalshi.rows([g], p, 17, "t")
    assert [(x["Side"], x["Ask"]) for x in r] == [("DEN", .63), ("NE", .39)]
    swapped = dict(g, away="NE", home="DEN")
    assert len(kalshi.contracts(p, swapped)) == 2
    assert not kalshi.contracts(p, dict(g, date_utc="2027-01-17T18:00:00"
                                                    "+00:00"))
    # Moved from Sunday to Saturday after Kalshi listed it.
    assert len(kalshi.contracts(p, dict(
        g, date_utc="2027-01-02T21:30:00+00:00"))) == 2
    text = kalshi.append(kalshi.append(None, r), r)
    assert text.count("\n") == 5


def test_kalshi_can_never_cost_a_save():
    from tests.test_autosave import KICK, Clock, Repo, game, result
    g = [game("A", "B", KICK)]

    def go(fetch):
        c = Clock(KICK - dt.timedelta(minutes=60))
        repo = Repo(c)
        missed = a.run("r", "t", fetch_week=lambda s, w: g if w == 16 else [],
                       price=lambda *_: ([result(x) for x in g], {}, True),
                       snap=repo, fetch_splits=lambda s, w: {},
                       fetch_kalshi=lambda: fetch(c), start_week=16,
                       now=c.now, sleep=c.sleep)
        return missed, repo

    def down(_):
        raise RuntimeError("down")
    missed, repo = go(down)
    assert missed == 0 and repo.saved[("A", "B")] == KICK - a.LEAD
    price = {(dt.date(2026, 12, 27), "A", "B"): [dict(
        market="winner", side="A", line=None, bid=.4, ask=.5, volume=1)]}
    _, repo = go(lambda c: price)
    assert "kalshi/2026_wk16.csv" in repo.files

    def slow(c):
        c.sleep(3600)
        return price
    _, repo = go(slow)                  # answered after kickoff: don't keep
    assert "kalshi/2026_wk16.csv" not in repo.files and repo.saved


# ---- close games -----------------------------------------------------------
def test_close_games_are_split_both_ways():
    def g(r, c):
        return dict(result=r, cover=c)
    assert hist.margins([g("W", 0.5), g("W", 2.0), g("W", 2.5), g("L", -1.5),
                         g("L", -14), g("P", 0), g("", None)]) == dict(
        clear_w=1, close_w=2, close_l=1, clear_l=1)


def test_agreement_is_graded_on_the_saved_line():
    w = [dict(season=2026, week=5, away="X", home="A", bet="A -3.0", edge=5.0,
              result="W", cover=0.5, score="")]
    f = [dict(season=2026, week=5, away="X", home="A", market="spread",
              side="A", line=-3.5, bets=1, money=2, move="", mv=None,
              result="L", cover=-0.5)]
    r = overlap.join(f, w)[0]
    assert (r["group"], r["result"], r["cover"]) == (overlap.AGREE, "W", 0.5)


if __name__ == "__main__":
    for k, v in list(globals().items()):
        if k.startswith("test_"):
            v()
            print(f"PASS {k}")
