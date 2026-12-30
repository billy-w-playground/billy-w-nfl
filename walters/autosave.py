"""Save every game about 15 minutes before it kicks off, with nobody watching.

Run by .github/workflows/autosave.yml:  python -m walters.autosave

GitHub's scheduler is not punctual. A job set for 12:45 can start at 1:10 or
not at all, and a save after kickoff doesn't count. So nothing here depends on
WHEN the job starts: it looks five and a half hours ahead, and if a game is
coming it waits inside the job until 15 minutes before kickoff.

It's scheduled twice an hour, but GitHub really starts it 3 to 5 times a day.
In Week 16 of 2026 that left gaps a 200-minute look-ahead couldn't cover, and
five games went unsaved. A job can run 6 hours at most, so 330 minutes is
close to the ceiling. A game that still slips through fails the run.

A game already saved (by hand, or by an earlier run) is never touched.
"""
from __future__ import annotations
import datetime as dt
import os
import sys
import time

from . import weeks

LEAD = dt.timedelta(minutes=15)         # save this long before kickoff
LOOKAHEAD = dt.timedelta(minutes=330)   # how far ahead a run takes charge;
                                        # keep under the job's timeout-minutes
ALERT = dt.timedelta(hours=16)          # keep flagging a missed game this long
STOP = dt.timedelta(seconds=45)         # too close to kickoff to start a save
RETRY_SECONDS = 45
UTC = dt.timezone.utc


def log(msg: str) -> None:
    print(f"{dt.datetime.now(UTC):%H:%M:%SZ}  {msg}", flush=True)


def season_of(now: dt.datetime) -> int:
    return now.year if now.month >= 8 else now.year - 1


def kick(g: dict) -> dt.datetime:
    return dt.datetime.fromisoformat(g["date_utc"])


def active_week(season: int, fetch_week, now: dt.datetime,
                start: int = 1) -> tuple[int, list[dict]]:
    """First week with a game still to come, and its games. Playoff rounds
    are weeks 19-22 and appear once their matchups are set."""
    for wk in range(max(1, start), weeks.SUPER_BOWL + 1):
        games = fetch_week(season, wk)
        if any(kick(g) > now for g in games):
            return wk, games
    return 0, []


def current_week() -> int:
    """ESPN's own week number: a starting point that saves 15 requests."""
    import requests
    from .datasources.espn import BASE
    try:
        return weeks.from_espn(requests.get(BASE, timeout=20).json())
    except Exception:
        return 1


def due(games: list[dict], saved: set, now: dt.datetime) -> list[list[dict]]:
    """Unsaved games kicking off within reach of this run, by kickoff."""
    by: dict = {}
    for g in games:
        if now + STOP < kick(g) <= now + LOOKAHEAD \
                and (g["away"], g["home"]) not in saved:
            by.setdefault(kick(g), []).append(g)
    return [by[k] for k in sorted(by)]


def slipped(which, season: int, repo: str, token: str, fetch_week, snap,
            now: dt.datetime) -> list[str]:
    """Games that kicked off recently and were never saved. A run that starts
    after a kickoff sees nothing to do and would otherwise pass."""
    out = []
    for wk in which:
        recent = [g for g in fetch_week(season, wk)
                  if now - ALERT <= kick(g) <= now]
        if recent:
            saved = snap.saved_games(repo, token, season, wk)
            out += [f"week {wk} {g['away']}@{g['home']}" for g in recent
                    if (g["away"], g["home"]) not in saved]
    return out


def save_group(group: list[dict], season: int, week: int, repo: str,
               token: str, price, snap, now, sleep) -> int:
    """Wait for the moment, then price and save one kickoff's games. Keeps
    trying until just before kickoff. Returns how many were saved."""
    from .board import DEFAULT_HFA, board_rows
    at = kick(group[0])
    names = ", ".join(f"{g['away']}@{g['home']}" for g in group)
    wait = (at - LEAD - now()).total_seconds()
    if wait > 0:
        log(f"{names}: waiting {wait / 60:.0f} min")
        sleep(wait)
    want = {(g["away"], g["home"]) for g in group}
    while now() < at - STOP:
        try:
            results, ratings, had_file = price(season, week, repo)
            rows = [r for r in board_rows(results, DEFAULT_HFA)
                    if (r["Away"], r["Home"]) in want]
            blank = [r for r in rows if r["Market (Home)"] is None]
            last_try = now() + dt.timedelta(minutes=3) >= at
            if len(rows) < len(want) or (blank and not last_try):
                raise RuntimeError("a game is missing its line")
            if now() >= at - STOP:      # pricing ran long: don't save late
                break
            for r in rows:
                r["Source"] = "auto"
            added, _ = snap.save_incremental(repo, token, season, week, rows,
                                             list(rows[0]))
            log(f"{names}: saved {added}")
            if not had_file:
                try:
                    log("ratings: " + snap.save_ratings(
                        repo, token, season, week, ratings))
                except Exception as e:
                    log(f"ratings not archived: {e}")
            return added
        except Exception as e:
            log(f"{names}: {type(e).__name__}: {e}")
            sleep(RETRY_SECONDS)
    log(f"{names}: MISSED")
    return -1


def log_lines(games: list[dict], season: int, week: int, repo: str,
              token: str, snap, fetch_splits, now, force: bool) -> bool:
    """Add a line snapshot if today (Eastern) doesn't have one yet."""
    from zoneinfo import ZoneInfo
    from . import lines
    et = ZoneInfo("America/New_York")
    path = lines.path_for(season, week)
    _, text = snap.get_existing(repo, token, path)
    last = lines.last_at(text)
    if last and not force:
        when = dt.datetime.fromisoformat(last.replace("Z", "+00:00"))
        if when.astimezone(et).date() == now().astimezone(et).date():
            return False
    try:
        splits = fetch_splits(season, week)
    except Exception as e:
        log(f"splits unavailable: {e}")
        splits = {}
    rows = lines.snapshot(games, splits, week, f"{now():%Y-%m-%dT%H:%MZ}")
    if not any(r["Spread (Home)"] is not None for r in rows):
        log("no lines posted yet")
        return False
    snap.save_text(repo, token, path, lines.append(text, rows),
                   f"Lines {season} wk{week}: {len(rows)} games, "
                   f"{sum(1 for r in rows if r['home_bets_pct'] is not None)}"
                   " with splits")
    log(f"lines: {len(rows)} games logged, {len(splits)} with splits")
    return True


def log_kalshi(group: list[dict], season: int, week: int, repo: str,
               token: str, snap, fetch_kalshi, now) -> int:
    """Save Kalshi's prices for the games about to kick off. Returns how many
    contracts were logged."""
    from .datasources import kalshi
    prices = fetch_kalshi()
    if now() >= kick(group[0]):         # these would be in-game prices
        log("kalshi: too late, not logged")
        return 0
    rows = kalshi.rows(group, prices, week, f"{now():%Y-%m-%dT%H:%MZ}")
    if rows:
        path = kalshi.path_for(season, week)
        _, text = snap.get_existing(repo, token, path)
        snap.save_text(repo, token, path, kalshi.append(text, rows),
                       f"Kalshi {season} wk{week}: {len(group)} games")
    log(f"kalshi: {len(rows)} contracts for {len(group)} games")
    return len(rows)


def archive_formula(season: int, repo: str, token: str, snap, fetch_splits,
                    closing: dict, fetch_openers) -> int:
    """Add finished weeks that aren't in formula/<season>_splits.csv yet:
    spread, total and moneyline splits plus opening lines. Returns how many
    weeks were added."""
    from . import formula_log as flog
    done: dict = {}
    for (w, _, _), g in closing.items():
        done.setdefault(w, []).append(g["home_score"] is not None)
    finished = sorted(w for w, d in done.items() if all(d))
    path = flog.path_for(season)
    _, text = snap.get_existing(repo, token, path)
    old = flog.from_csv(text)
    have = {r["week"] for r in old}
    if set(finished) <= have:
        return 0
    rows, missing = flog.gather(season, finished, fetch_splits, old, have)
    no_open = flog.add_openers(rows, closing, fetch_openers)
    new = {r["week"] for r in rows} - have
    if new:
        snap.save_text(repo, token, path, flog.to_csv(rows),
                       f"Formula archive {season}: {len(rows)} games, "
                       f"weeks {min(new)}-{max(new)} added")
    log(f"archive {season}: {len(rows)} games, {len(new)} weeks added, "
        f"{no_open} without openers, unreadable weeks {missing}")
    return len(new)


def run(repo: str, token: str, *, fetch_week, price, snap, fetch_splits,
        archive=None, fetch_kalshi=None, start_week: int = 1, now=lambda: dt.datetime.now(UTC),
        sleep=time.sleep) -> int:
    """One wake-up. Returns the number of kickoffs missed."""
    season = season_of(now())
    week, games = active_week(season, fetch_week, now(), start_week)
    if not week:
        log("no games on the schedule")
        return 0
    fresh = False
    try:
        fresh = log_lines(games, season, week, repo, token, snap,
                          fetch_splits, now, force=False)
    except Exception as e:                  # never let this block a save
        log(f"lines not logged: {e}")
    groups = due(games, snap.saved_games(repo, token, season, week), now())
    if not groups:
        log(f"week {week}: nothing to save in the next "
            f"{LOOKAHEAD.seconds // 60} min")
        if fresh and archive:               # once a day, when there's time
            try:
                archive(season)
            except Exception as e:
                log(f"archive failed: {e}")
        return 0
    missed = 0
    for group in groups:
        n = save_group(group, season, week, repo, token, price, snap, now,
                       sleep)
        missed += n < 0
        try:    # the splits as they stood just before this kickoff
            log_lines(fetch_week(season, week), season, week, repo, token,
                      snap, fetch_splits, now, force=True)
        except Exception as e:
            log(f"lines not logged: {e}")
        if fetch_kalshi:
            try:
                log_kalshi(group, season, week, repo, token, snap,
                           fetch_kalshi, now)
            except Exception as e:
                log(f"kalshi not logged: {type(e).__name__}: {e}")
    return missed


def main() -> int:
    from . import snapshots
    from .board import price_week
    from .datasources import closing, espn, kalshi, openers, splits
    repo, token = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"]

    def archive(yr):
        return archive_formula(yr, repo, token, snapshots, splits.fetch,
                               closing.closing_lines(yr), openers.fetch_many)
    for attempt in range(1, 5):
        try:
            missed = run(repo, token, fetch_week=espn.fetch_week,
                         price=price_week, snap=snapshots,
                         fetch_splits=splits.fetch, archive=archive,
                         fetch_kalshi=kalshi.fetch,
                         start_week=current_week())
            break
        except Exception as e:      # one bad response shouldn't cost a slate
            log(f"attempt {attempt} failed: {type(e).__name__}: {e}")
            if attempt == 4:
                raise
            time.sleep(60)
    if os.environ.get("CHECK") == "1":
        # A test run also proves the parts a quiet day never reaches.
        season = season_of(dt.datetime.now(UTC))
        for yr in (season, season - 1):
            try:
                archive(yr)
            except Exception as e:
                log(f"archive {yr} failed: {type(e).__name__}: {e}")
        wk, _ = active_week(season, espn.fetch_week, dt.datetime.now(UTC),
                            current_week())
        if wk:
            log_lines(espn.fetch_week(season, wk), season, wk, repo, token,
                      snapshots, splits.fetch, lambda: dt.datetime.now(UTC),
                      force=True)
            res, ratings, _ = price_week(season, wk, repo)
            log(f"check: week {wk} priced {len(res)} games, "
                f"{len(ratings)} ratings, "
                f"{sum(r['market_home_spread'] is not None for r in res)} "
                f"lines, {sum(r['edge_inj'] is not None for r in res)} "
                "injury-adjusted")
            try:
                got = kalshi.rows(espn.fetch_week(season, wk), kalshi.fetch(),
                                  wk, "")
                log("check: kalshi has " + ", ".join(
                    f"{sum(r['Market'] == k for r in got)} {k}"
                    for k in kalshi.SERIES) + " contracts on "
                    f"{len({(r['Away'], r['Home']) for r in got})} games")
            except Exception as e:
                log(f"check: kalshi failed: {type(e).__name__}: {e}")
    # ESPN may already be on the next week when Monday's game is checked.
    wk = current_week()
    try:
        gone = slipped([w for w in (wk - 1, wk) if 1 <= w <= weeks.SUPER_BOWL],
                       season_of(dt.datetime.now(UTC)), repo, token,
                       espn.fetch_week, snapshots, dt.datetime.now(UTC))
    except Exception as e:
        log(f"couldn't check for missed games: {type(e).__name__}: {e}")
        gone = []
    if gone:
        print("::error title=Games not saved before kickoff::"
              + ", ".join(gone), flush=True)
    return 1 if missed or gone else 0


if __name__ == "__main__":
    sys.exit(main())
