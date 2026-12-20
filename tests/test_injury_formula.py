"""Injury adjustment, Formula record, and the split-page label fix."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from walters import asof, overlap  # noqa: E402
from walters import formula_log as flog  # noqa: E402
from walters import history as hist  # noqa: E402
from walters import injury_value as iv  # noqa: E402
from walters.board import edge_cells  # noqa: E402
from walters.datasources import openers, splits  # noqa: E402


def _card(a, h, bets, money):
    def bar(p):
        return "".join(f'<span class="p-{k}">{v}</span>'
                       for k, v in zip("ab", p))
    return (f"<li><div><strong>{a}</strong><span>% of Bets</span>"
            f"<strong>{h}</strong></div><div>{bar(bets)}</div>"
            f"<div>{bar(money)}</div><div><span>% of Money</span></div></li>")


def test_small_side_without_a_label_is_recovered():
    # Week 10, 2026: the page prints 92% and leaves the Jets' side empty.
    page = _card("BUF (-8.5)", "NYJ (+8.5)", ("92%", ""), ("90%", "10%"))
    g = splits.parse(page)[("BUF", "NYJ")]
    assert (g["away_bets_pct"], g["home_bets_pct"]) == (92, 8)
    assert (g["away_money_pct"], g["home_money_pct"]) == (90, 10)
    assert splits.formula_signal(g["home_bets_pct"], g["home_money_pct"])


def test_small_side_first():
    page = _card("GB (+2.5)", "MIN (-2.5)", ("", "91%"), ("16%", "84%"))
    g = splits.parse(page)[("GB", "MIN")]
    assert (g["away_bets_pct"], g["home_bets_pct"]) == (9, 91)
    assert (g["away_money_pct"], g["home_money_pct"]) == (16, 84)


def test_every_way_a_blank_bar_can_be_written():
    # SEA@PHI, week 15: 88/12 on bets, 92 and a blank on money.
    for blank in ("", " ", "&nbsp;", "&#160;", "\u00a0", "<!-- -->",
                  "<!---->\n", "<span></span>", "<i> </i>"):
        page = _card("SEA (-11.5)", "PHI (+11.5)", ("88%", "12%"),
                     ("92%", blank))
        g = splits.parse(page)[("SEA", "PHI")]
        assert (g["away_money_pct"], g["home_money_pct"]) == (92, 8), blank
        assert (g["away_bets_pct"], g["home_bets_pct"]) == (88, 12), blank


def test_unreadable_game_keeps_its_totals_to_itself():
    page = (_card("KC (-3)", "ATL (+3)", ("79%", "21%"), ("62%", "38%"))
            + _card("Over (o47.5)", "Under (u47.5)", ("59%", "41%"),
                    ("70%", "30%"))
            + _card("SEA (-11.5)", "PHI (+11.5)", ("88%", "12%"), ("92%",))
            + _card("Over (o39.5)", "Under (u39.5)", ("82%", "18%"),
                    ("81%", "19%")))
    out = splits.parse(page)
    assert out[("KC", "ATL")]["over_bets_pct"] == 59
    assert out[("KC", "ATL")]["total_line"] == 47.5
    assert out[("SEA", "PHI")]["over_bets_pct"] == 82
    assert out[("SEA", "PHI")].get("away_bets_pct") is None


def test_moneyline_block_is_read_per_team():
    page = ("<h3>SEA GB</h3>"       # stray capitals before the label
            + _card("SEA", "PHI", ("96%", "&nbsp;"), ("86%", "14%"))
            + _card("SEA (-11.5)", "PHI (+11.5)", ("88%", "12%"),
                    ("92%", "&nbsp;")))
    g = splits.parse(page)[("SEA", "PHI")]
    assert splits.moneyline(g, "home") == (4, 14)
    assert splits.moneyline(g, "away") == (96, 86)
    assert (g["home_bets_pct"], g["home_money_pct"]) == (12, 8)


def test_moneyline_marks():
    assert splits.ml_mark(4, 14) == splits.ML_BONUS
    assert splits.ml_mark(12, 14) == splits.ML_BONUS      # same 1-pt gap rule
    assert splits.ml_mark(12, 12) == ""
    assert splits.ml_mark(30, 42) == ""                   # too much money
    assert splits.ml_mark(12, 14, min_diff=5) == ""       # follows the sliders
    assert splits.ml_mark(20, 80) == splits.ML_CAUTION   # money already here
    assert splits.ml_mark(61, 80) == splits.ML_CAUTION
    assert splits.ml_mark(None, 40) == ""


def test_moneyline_reaches_the_graded_side_and_survives_the_archive():
    closing = {(10, "BUF", "NYJ"): dict(home_spread=8.5, total=50.5,
                                        home_score=12.0, away_score=31.0)}
    r = flog.from_csv(flog.to_csv([_split(ml_home_bets_pct=2,
                                          ml_home_money_pct=12,
                                          ml_away_bets_pct=98,
                                          ml_away_money_pct=88)]))
    p = flog.picks(r, closing)
    assert (p[0]["side"], p[0]["ml_bets"], p[0]["ml_money"], p[0]["ml"]) == \
        ("NYJ", 2, 12, splits.ML_BONUS)
    assert [t["n"] for t in flog.ml_table(p)] == [1, 0, 0, 0]


def test_full_labels_and_ambiguous_blanks_are_untouched():
    full = _card("KC (-3)", "ATL (+3)", ("79%", "21%"), ("62%", "38%"))
    assert splits.fill_blank_labels(full) == full
    amb = "<div><i></i><i>95%</i><i></i></div>"
    assert splits.fill_blank_labels(amb) == amb


def _data(report=None, week=5):
    names = {"HOM": "Star Passer", "AWY": "Other Guy"}
    ids = {"HOM": "q1", "AWY": "q2"}
    return dict(
        season=2026,
        starters={(w, t): (ids[t], names[t]) for w in range(1, week + 1)
                  for t in ids},
        played={(w, t) for w in range(1, week) for t in ids},
        qb_weeks={"q1": [(w, 35.0, 7.0) for w in range(1, week)],
                  "q2": [(w, 35.0, 0.0) for w in range(1, week)]},
        qb_prev={}, qb_ids={"starpasser": "q1", "otherguy": "q2"},
        qb_names={"q1": "Star Passer", "q2": "Other Guy"},
        snaps={(t, w): {"bigtackle": ("T", 1.0, "Big Tackle")}
               for t in ids for w in range(1, week)},
        status=report or {})


def test_healthy_teams_need_no_adjustment():
    assert iv.home_adjustment(_data(), 5, "AWY", "HOM")["points"] == 0


def test_starting_qb_out_costs_his_team():
    d = _data({("HOM", 5, "starpasser"): "Out"})
    out = iv.home_adjustment(d, 5, "AWY", "HOM")
    assert out["points"] < -2 and "Star Passer out" in out["home_note"]
    q = _data({("HOM", 5, "starpasser"): "Questionable"})
    assert out["points"] < iv.home_adjustment(q, 5, "AWY", "HOM")["points"] < 0


def test_regular_out_costs_points_and_cleared_player_does_not():
    d = _data({("AWY", 5, "bigtackle"): "Out"})
    assert iv.home_adjustment(d, 5, "AWY", "HOM")["points"] == iv.REGULAR_POINTS
    d = _data({("AWY", 5, "bigtackle"): "Full"})
    assert iv.home_adjustment(d, 5, "AWY", "HOM")["points"] == 0


def test_no_data_is_blank_not_zero():
    assert iv.home_adjustment(None, 5, "AWY", "HOM") is None
    assert iv.home_adjustment(_data(), 1, "AWY", "HOM") is None
    r = [dict(away="AWY", home="HOM", walters_home_line=-3.0,
              market_home_spread=-1.0, edge=2.0, bet_side="HOM")]
    assert iv.annotate(r, None, 5) == 0
    assert r[0]["edge_inj"] is None and r[0]["edge"] == 2.0


def test_adjusted_uses_home_line_convention():
    # Home favoured by 6 here, market -3.5; losing 5 points flips the side.
    a = iv.adjusted(-6.0, -3.5, -5.0, "HOM", "AWY")
    assert a == dict(line=-1.0, edge=-2.5, side="AWY")


def _wk(edge, side, edge_inj, side_inj):
    return dict(edge=edge, bet_side=side, edge_inj=edge_inj,
                bet_side_inj=side_inj)


def test_injury_never_stars_a_game_by_itself():
    cells = lambda *a: edge_cells(_wk(*a), 4.0)  # noqa: E731
    assert cells(5.0, "HOM", 6.2, "HOM") == ("⭐ 5.0", "⭐ 6.2")
    assert cells(3.7, "HOM", 4.4, "HOM") == ("3.7", "4.4")
    assert cells(-4.4, "AWY", -1.8, "AWY") == ("⭐ 4.4", "1.8")
    # Injuries flip a starred game to the other team: named, not starred.
    assert cells(4.5, "HOM", -5.0, "AWY") == ("⭐ 4.5", "AWY 5.0")
    # Raw has no bet at all.
    assert cells(0.4, "", -4.6, "AWY") == ("0.4", "AWY 4.6")


def test_star_cutoff_uses_the_number_on_screen():
    assert edge_cells(_wk(3.97, "HOM", 3.96, "HOM"), 4.0) == \
        ("⭐ 4.0", "⭐ 4.0")
    assert edge_cells(_wk(3.94, "HOM", 4.2, "HOM"), 4.0) == ("3.9", "4.2")


def test_unpriced_edges_are_blank():
    assert edge_cells(_wk(5.0, "HOM", None, ""), 4.0) == ("⭐ 5.0", "")
    assert edge_cells(_wk(None, "", None, ""), 4.0) == ("", "")


def test_add_injury_grades_both_ways():
    g = [dict(week=5, away="AWY", home="HOM", walters="-6.0", market=-3.5,
              edge=2.5, result="L", actual=1)]
    hist.add_injury(g, lambda *_: -5.0)
    assert g[0]["bet_inj"] == "AWY" and g[0]["result_inj"] == "W"
    row = hist.compare_injury(g, cuts=(1.0,))[0]
    assert row["Raw"] == "0-1" and row["Injury-adj"] == "1-0"


def _split(**kw):
    base = dict(week=10, away="BUF", home="NYJ", home_spread=8.5,
                total_line=50.5, away_bets_pct=92, home_bets_pct=8,
                away_money_pct=90, home_money_pct=10, over_bets_pct=61,
                under_bets_pct=39, over_money_pct=73, under_money_pct=27)
    return dict(base, **kw)


def test_formula_grades_at_the_close():
    closing = {(10, "BUF", "NYJ"): dict(home_spread=8.5, total=50.5,
                                        home_score=12.0, away_score=31.0)}
    p = flog.picks([_split()], closing)
    assert [(x["side"], x["result"], x["cover"]) for x in p] == \
        [("NYJ", "L", -10.5)]


def test_formula_line_move_rule():
    closing = {(10, "BUF", "NYJ"): dict(home_spread=8.5, total=50.5,
                                        home_score=12.0, away_score=31.0)}
    assert flog.picks([_split()], closing)[0]["move"] == "not checked"
    # Really happened: Jets opened +7 and closed +8.5, against them.
    moved = _split(open_home_spread=7.0, close_home_spread=8.5)
    assert flog.picks([moved], closing) == []
    assert flog.picks([moved], closing, max_against=None)[0]["mv"] == -1.5
    toward = _split(open_home_spread=9.5, close_home_spread=8.5)
    assert flog.picks([toward], closing)[0]["mv"] == 1.0


def test_flat_and_half_point_moves_are_fine():
    ok = flog.line_ok
    assert ok(0.0, 0.5) and ok(-0.5, 0.5) and ok(3.0, 0.5) and ok(None, 0.0)
    assert not ok(-1.0, 0.5) and not ok(-0.5, 0.0)
    assert ok(-9.0, None)


def test_openers_come_from_one_book():
    live = dict(provider={"id": "59"}, homeTeamOdds={
        "open": {"pointSpread": {"american": "+9.5"}}})
    book = dict(provider={"id": "58"}, homeTeamOdds={
        "open": {"pointSpread": {"american": "+9.5"}},
        "close": {"pointSpread": {"american": "+8.5"}}},
        open={"total": {"american": "48.5"}},
        close={"total": {"american": "50.5"}})
    assert openers.parse({"items": [live, book]}) == dict(
        open_home_spread=9.5, close_home_spread=8.5, open_total=48.5,
        close_total=50.5)
    assert openers.parse({"items": [live]}) is None
    assert openers.parse({}) is None


def test_add_openers_only_fetches_finished_games():
    rows = [_split(), _split(week=11)]
    closing = {(10, "BUF", "NYJ"): dict(home_score=12.0, espn_id="1"),
               (11, "BUF", "NYJ"): dict(home_score=None, espn_id="2")}
    asked = {}

    def many(ids):
        asked.update(ids)
        return {k: dict(open_home_spread=7.0, close_home_spread=8.5)
                for k in ids}
    assert flog.add_openers(rows, closing, many) == 0
    assert list(asked.values()) == ["1"]
    assert rows[0]["open_home_spread"] == 7.0


def test_rebuilt_ratings_ignore_the_week_itself_and_later():
    S = asof.SEASON_GAP
    past = [(2026 * S + w, "BBB", "AAA", 7.0, True) for w in (1, 2, 3)]
    future = [(2026 * S + w, "BBB", "AAA", -40.0, True) for w in (4, 5)]
    r = asof.ratings(past, 2026, 4)
    assert r == asof.ratings(past + future, 2026, 4)
    assert r["AAA"] > r["BBB"]


def test_overlap_groups():
    def w(home, bet, edge, result):
        return dict(season=2026, week=5, away="X", home=home, bet=bet,
                    edge=edge, result=result, score="")

    def f(home, side, result, mv=0.0):
        return dict(season=2026, week=5, away="X", home=home, market="spread",
                    side=side, line=3.0, bets=20, money=30, move="", mv=mv,
                    result=result)
    walters = [w("A", "A -3.0", 2.0, "W"), w("B", "X +3.0", -4.0, "L"),
               w("C", "", 0.2, ""), w("D", "D -3.0", 5.0, "W"),
               w("E", "", 0.1, "")]
    formula = [f("A", "A", "W", 1.0), f("B", "B", "W"), f("C", "C", "L"),
               dict(f("D", "Over", "W"), market="total")]
    rows = overlap.join(formula, walters)
    assert {r["home"]: r["group"] for r in rows} == {
        "A": overlap.AGREE, "B": overlap.OPPOSITE, "C": overlap.F_ONLY,
        "D": overlap.W_ONLY}
    moved = {r["Line"]: r["n"] for r in overlap.by_move(
        [dict(group=overlap.AGREE, result="W", mv=m)
         for m in (1.0, 0.0, -0.5, -1.0, -9.0, None)])}
    assert list(moved.values()) == [2, 1, 1, 1, 1]
    # Raising the edge cutoff turns A's agreement into Formula-only.
    assert overlap.join(formula, walters, 3.0)[0]["group"] == overlap.F_ONLY
    assert "too few" in overlap.verdict(rows)


def test_overlap_can_use_the_injury_side():
    g = [dict(season=2026, week=5, away="X", home="A", bet="A -3.0", edge=2.0,
              result="W", bet_inj="X", edge_inj=-1.5, result_inj="L")]
    f = [dict(season=2026, week=5, away="X", home="A", market="spread",
              side="X", line=3.0, bets=1, money=2, move="", mv=None,
              result="L")]
    assert overlap.join(f, g)[0]["group"] == overlap.OPPOSITE
    assert overlap.join(f, g, injured=True)[0]["group"] == overlap.AGREE


def test_unplayed_games_are_not_graded():
    closing = {(10, "BUF", "NYJ"): dict(home_spread=8.5, total=50.5,
                                        home_score=None, away_score=None)}
    assert flog.picks([_split()], closing) == []


def test_archive_round_trip_and_reuse():
    rows = flog.from_csv(flog.to_csv([_split()]))
    assert rows[0]["home_bets_pct"] == 8 and rows[0]["week"] == 10
    calls = []

    def fetch(season, week):
        calls.append(week)
        if week == 12:
            raise RuntimeError("down")
        return {("KC", "ATL"): dict(away_bets_pct=79)}
    got, missing = flog.gather(2026, [10, 11, 12], fetch, rows, {10, 11})
    assert sorted(calls) == [11, 12] and missing == [12]
    assert {r["week"] for r in got} == {10, 11}


if __name__ == "__main__":
    fns = [v for k, v in list(globals().items()) if k.startswith("test_")]
    for f in fns:
        f()
        print(f"PASS {f.__name__}")
    print(f"\n{len(fns)} tests passed.")
