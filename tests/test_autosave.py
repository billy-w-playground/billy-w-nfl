"""The auto-save job: it must never save late, and never overwrite."""
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from walters import autosave as a  # noqa: E402
from walters import lines  # noqa: E402

UTC = dt.timezone.utc
KICK = dt.datetime(2026, 12, 27, 18, 0, tzinfo=UTC)


class Clock:
    def __init__(self, t):
        self.t = t

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += dt.timedelta(seconds=s)


def game(away, home, k, spread=-3.0, state="pre"):
    return dict(away=away, home=home, date_utc=k.isoformat(), state=state,
                market_home_spread=spread, over_under=44.5)


def result(g, spread=-3.0):
    return dict(away=g["away"], home=g["home"], game_day="Sun",
                kickoff_et_hour=13, qb_flag=False, neutral_site=False,
                walters_home_line=-7.0, market_home_spread=spread, edge=4.0,
                bet_side=g["home"], injury_count=0, date_utc=g["date_utc"])


class Repo:
    """Stands in for walters.snapshots, and remembers when saves happened."""
    def __init__(self, clock, saved=()):
        self.c, self.saved, self.files = clock, dict.fromkeys(saved), {}
        self.ratings = 0

    def saved_games(self, *_):
        return set(self.saved)

    def save_incremental(self, _r, _t, _s, _w, rows, _f):
        new = [r for r in rows if (r["Away"], r["Home"]) not in self.saved]
        for r in new:
            assert r["Source"] == "auto"
            self.saved[(r["Away"], r["Home"])] = self.c.now()
        return len(new), len(rows) - len(new)

    def save_ratings(self, *_):
        self.ratings += 1
        return "created"

    def get_existing(self, _r, _t, path):
        return None, self.files.get(path)

    def save_text(self, _r, _t, path, text, _m):
        self.files[path] = text


def go(start, games, repo=None, price=None):
    c = Clock(start)
    repo = repo or Repo(c)
    repo.c = c
    price = price or (lambda s, w, r: ([result(g) for g in games], {}, True))
    missed = a.run("r", "t", fetch_week=lambda s, w: games if w == 16 else [],
                   price=price, snap=repo, fetch_splits=lambda s, w: {},
                   start_week=16, now=c.now, sleep=c.sleep)
    return missed, repo, c


def test_waits_then_saves_15_minutes_before():
    g = [game("A", "B", KICK)]
    missed, repo, _ = go(KICK - dt.timedelta(minutes=95), g)
    assert missed == 0 and repo.saved[("A", "B")] == KICK - a.LEAD


def test_starting_late_still_saves_if_there_is_time():
    g = [game("A", "B", KICK)]
    _, repo, _ = go(KICK - dt.timedelta(minutes=4), g)
    assert repo.saved[("A", "B")] < KICK


def test_never_saves_after_kickoff():
    g = [game("A", "B", KICK)]
    _, repo, _ = go(KICK + dt.timedelta(seconds=1), g)
    assert not repo.saved
    _, repo, _ = go(KICK - dt.timedelta(seconds=30), g)
    assert not repo.saved


def test_slow_pricing_past_kickoff_is_not_saved():
    g = [game("A", "B", KICK)]
    c = Clock(KICK - dt.timedelta(minutes=5))
    repo = Repo(c)

    def slow(*_):
        c.sleep(600)
        return [result(g[0])], {}, True
    assert a.save_group(g, 2026, 16, "r", "t", slow, repo, c.now,
                        c.sleep) == -1
    assert not repo.saved


def test_two_kickoffs_in_one_run():
    late = KICK + dt.timedelta(minutes=20)
    g = [game("A", "B", KICK), game("C", "D", late)]
    _, repo, _ = go(KICK - dt.timedelta(minutes=80), g)
    assert repo.saved == {("A", "B"): KICK - a.LEAD,
                          ("C", "D"): late - a.LEAD}


def test_hand_saved_games_are_left_alone():
    g = [game("A", "B", KICK), game("C", "D", KICK)]
    repo = Repo(None, saved=[("A", "B")])
    go(KICK - dt.timedelta(minutes=60), g, repo)
    assert repo.saved[("A", "B")] is None and repo.saved[("C", "D")]


def test_nothing_soon_exits_without_waiting():
    g = [game("A", "B", KICK)]
    start = KICK - dt.timedelta(hours=5)
    missed, repo, c = go(start, g)
    assert missed == 0 and not repo.saved and c.now() == start


def test_failures_are_retried_until_kickoff():
    g = [game("A", "B", KICK)]
    calls = []

    def flaky(*_):
        calls.append(1)
        if len(calls) < 4:
            raise RuntimeError("down")
        return [result(g[0])], {"A": 1.0}, False
    _, repo, _ = go(KICK - dt.timedelta(minutes=30), g, price=flaky)
    assert KICK - a.LEAD < repo.saved[("A", "B")] < KICK
    assert repo.ratings == 1

    def dead(*_):
        raise RuntimeError("down")
    missed, repo, _ = go(KICK - dt.timedelta(minutes=30), g, price=dead)
    assert missed == 1 and not repo.saved


def test_missing_line_waits_then_saves_anyway():
    g = [game("A", "B", KICK)]
    _, repo, _ = go(KICK - dt.timedelta(minutes=30), g,
                    price=lambda *_: ([result(g[0], None)], {}, True))
    assert dt.timedelta(0) < KICK - repo.saved[("A", "B")] \
        <= dt.timedelta(minutes=3)


def test_one_line_snapshot_a_day():
    g = [game("A", "B", KICK)]
    c = Clock(KICK - dt.timedelta(days=5))
    repo, path = Repo(c), lines.path_for(2026, 16)
    go(c.now(), g, repo)
    go(c.now() + dt.timedelta(hours=1), g, repo)
    assert repo.files[path].count("\n") == 2            # header + one row
    g[0]["market_home_spread"] = -4.5
    go(c.now() + dt.timedelta(days=1), g, repo)
    o = lines.week_lines(repo.files[path])[("A", "B")]
    assert (o["open_home_spread"], o["close_home_spread"]) == (-3.0, -4.5)


def test_same_week_opener_replaces_espn():
    old = lines.load_local
    lines.load_local = lambda s, w: {("A", "B"): dict(open_home_spread=-3.0,
                                                      open_total=44.0)}
    try:
        r = [dict(away="A", home="B", open_home_spread=5.5, open_total=40.0),
             dict(away="C", home="D", open_home_spread=1.0, open_total=41.0)]
        assert lines.apply_openers(r, 2026, 16) == 1
        assert r[0]["open_home_spread"] == -3.0
        assert r[1]["open_home_spread"] == 1.0
    finally:
        lines.load_local = old


if __name__ == "__main__":
    for k, v in list(globals().items()):
        if k.startswith("test_"):
            v()
            print(f"PASS {k}")
