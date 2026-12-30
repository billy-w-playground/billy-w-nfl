"""The bet log: graded on the number taken, and never loses a bet."""
import base64
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from walters import bets as b  # noqa: E402

UTC = dt.timezone.utc
NOW = dt.datetime(2027, 1, 3, 15, 0, tzinfo=UTC)
CLOSE = {(17, "A", "B"): dict(home_spread=-3.0, total=44.0, home_score=24.0,
                              away_score=21.0)}


def bet(**k):
    d = dict(Id="x", LoggedAt="2027-01-03T15:00:00Z", Week=17, Away="A",
             Home="B", Kickoff="2027-01-03T18:00:00+00:00", Market="Spread",
             Side="A", Line=3.5, Venue=b.BOOK, Price=-110, Units=1, Edge="",
             Formula="")
    return d | k


def one(**k):
    return b.grade([bet(**k)], CLOSE)[0]


def test_payouts():
    assert round(b.win_per_unit(b.BOOK, -110), 4) == 0.9091
    assert b.win_per_unit(b.BOOK, 150) == 1.5
    assert b.win_per_unit(b.KALSHI, 40) == 1.5
    for venue, p in ((b.BOOK, 50), (b.KALSHI, 100), (b.KALSHI, 0),
                     (b.BOOK, "")):
        assert b.win_per_unit(venue, p) is None


def test_graded_on_the_line_taken_not_the_close():
    # Home won by exactly 3: a push at the close, but +3.5 cashed.
    g = one(Line=3.5)
    assert (g["result"], round(g["won"], 2), g["clv"]) == ("W", 0.91, 0.5)
    assert one(Line=3)["result"] == "P" and one(Line=3)["won"] == 0
    g = one(Side="B", Line=-3.5, Units=2)
    assert (g["result"], g["won"], g["clv"]) == ("L", -2, -0.5)
    assert one(Side="B", Line=-2.5)["clv"] == 0.5


def test_totals_and_moneyline():
    g = one(Market="Total", Side="Over", Line=43.5)
    assert (g["result"], g["clv"]) == ("W", 0.5)
    g = one(Market="Total", Side="Under", Line=44.5)
    assert (g["result"], g["clv"]) == ("L", 0.5)
    g = one(Market="Moneyline", Side="B", Line="", Venue=b.KALSHI, Price=60)
    assert (g["result"], round(g["won"], 3), g["clv"]) == ("W", 0.667, None)


def test_unplayed_games_are_open():
    g = b.grade([bet()], {(17, "A", "B"): dict(
        home_spread=-3.0, total=44.0, home_score=None, away_score=None)})[0]
    assert g["result"] == "" and g["won"] is None and g["clv"] is None
    assert b.totals([g])["n"] == 0


def test_edge_is_on_the_side_bet_at_the_line_taken():
    # Model: home by 1. Market: home -6.
    assert b.edge_for("Spread", "A", "B", 6.5, -1.0, -6.0) == 5.5
    assert b.edge_for("Spread", "B", "B", -6.0, -1.0, -6.0) == -5.0
    assert b.edge_for("Moneyline", "A", "B", None, -1.0, -6.0) == 5.0
    assert b.edge_for("Total", "Over", "B", 44, -1.0, -6.0) is None
    assert b.edge_for("Spread", "A", "B", 6.5, None, -6.0) is None


def test_late_bets_are_marked_and_formula_filled_in():
    assert one()["late"] is False
    assert one(LoggedAt="2027-01-03T18:00:00Z")["late"] is True
    f = [dict(week=17, away="A", home="B", market="spread", side="A")]
    assert b.grade([bet()], CLOSE, f)[0]["formula"] is True
    assert b.grade([bet(Side="B", Line=-3)], CLOSE, f)[0]["formula"] is False
    assert b.grade([bet(Formula="0")], CLOSE, f)[0]["formula"] is False


def test_totals_and_cuts():
    rows = b.grade([bet(Edge=5, Formula="1"), bet(Side="B", Line=-3.5),
                    bet(Line=3)], CLOSE)
    t = b.totals(rows)
    assert (t["W"], t["L"], t["P"], t["win_pct"]) == (1, 1, 1, 50.0)
    assert t["units"] == -0.09 and t["breakeven"] == 52.4
    c = dict(b.cuts(rows, 4.0))
    assert c["Walters 4+ and Formula"]["W"] == 1 and c["Neither"]["L"] == 1


class Resp:
    def __init__(self, code):
        self.status_code = code

    def raise_for_status(self):
        assert self.status_code < 400


def test_log_survives_a_clash_and_a_double_tap():
    store = {"sha": None, "text": None, "clash": 1}

    def get(_r, _t, _p, _timeout=20):
        return store["sha"], store["text"]

    def put(_url, headers, json, timeout):
        if store["clash"]:              # someone else's bet lands first
            store["clash"] = 0
            store.update(sha="1", text=b.to_csv([bet(Id="other")]))
            return Resp(409)
        assert json.get("sha") == store["sha"]
        store.update(sha=store["sha"] + "1",
                     text=base64.b64decode(json["content"]).decode())
        return Resp(200)
    old = b.snap.get_existing, b.requests.put
    b.snap.get_existing, b.requests.put = get, put
    try:
        new = bet(Side="B", Line=-3.0)
        assert b.add("r", "t", 2026, new, NOW)
        assert not b.add("r", "t", 2026, new, NOW + dt.timedelta(seconds=9))
        assert b.add("r", "t", 2026, new, NOW + dt.timedelta(minutes=5))
        rows = b.load("r", "t", 2026)
        assert [r["Side"] for r in rows] == ["A", "B", "B"]
        assert b.remove("r", "t", 2026, "other")
        assert not b.remove("r", "t", 2026, "nope")
        assert len(b.load("r", "t", 2026)) == 2
    finally:
        b.snap.get_existing, b.requests.put = old


if __name__ == "__main__":
    for k, v in list(globals().items()):
        if k.startswith("test_"):
            v()
            print(f"PASS {k}")
