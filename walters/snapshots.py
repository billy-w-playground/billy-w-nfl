"""Persist weekly boards to the GitHub repo (the app's own storage).

Streamlit Cloud's filesystem is ephemeral — anything written there is lost
on reboot or redeploy — so saved boards go into the repo itself via the
GitHub Contents API. A snapshot written BEFORE kickoff is the only
bias-free record of what the model actually predicted.

Setup (one time):
  1. github.com -> Settings -> Developer settings -> Personal access tokens
     -> Fine-grained tokens -> Generate new token
       - Repository access: only your formula-nfl repo
       - Permissions: Repository permissions -> Contents -> Read and write
  2. share.streamlit.io -> your app -> Settings -> Secrets, paste:
       github_token = "github_pat_..."
       github_repo  = "billy-w-playground/formula-nfl"
  3. Save. The app picks it up on the next run.
"""
from __future__ import annotations
import base64
from pathlib import Path

import requests

API = "https://api.github.com"
DIR = "history"


def _now_utc() -> str:
    """Save time, stamped on every row as it is first written. History
    compares it with the row's Kickoff to tell a pre-kickoff prediction from
    one priced off ratings that already knew the result."""
    import datetime as _dt
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def _headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def path_for(season: int, week: int) -> str:
    return f"{DIR}/{season}_wk{int(week):02d}.csv"


def get_existing(repo: str, token: str, path: str, timeout: int = 20):
    """Return (sha, decoded_text) if the file exists, else (None, None)."""
    r = requests.get(f"{API}/repos/{repo}/contents/{path}",
                     headers=_headers(token), timeout=timeout)
    if r.status_code == 404:
        return None, None
    r.raise_for_status()
    j = r.json()
    text = base64.b64decode(j.get("content", "")).decode("utf-8", "replace")
    return j.get("sha"), text


def saved_games(repo: str, token: str, season: int, week: int,
                timeout: int = 20) -> set[tuple[str, str]]:
    """(away, home) pairs already recorded for this week."""
    return set(saved_rows(repo, token, season, week, timeout))


def saved_rows(repo: str, token: str, season: int, week: int,
               timeout: int = 20) -> dict[tuple[str, str], dict]:
    """{(away, home): row} as recorded for this week."""
    import csv as _csv
    import io as _io
    _, text = get_existing(repo, token, path_for(season, week), timeout)
    if not text:
        return {}
    return {(r.get("Away", ""), r.get("Home", "")): r
            for r in _csv.DictReader(_io.StringIO(text))}


def save_incremental(repo: str, token: str, season: int, week: int,
                     rows: list[dict], fieldnames: list[str],
                     timeout: int = 20) -> tuple[int, int]:
    """Merge rows into the week's file, keeping the FIRST snapshot of each
    game. Returns (added, skipped_already_saved).

    Slates are saved separately across the week (Thu, then Sun, then Mon),
    so a game recorded before kickoff is never replaced by a rerun after
    the result is known."""
    import csv as _csv
    import io as _io

    path = path_for(season, week)
    sha, text = get_existing(repo, token, path, timeout)
    existing: list[dict] = []
    if text:
        existing = list(_csv.DictReader(_io.StringIO(text)))
    have = {(r.get("Away", ""), r.get("Home", "")) for r in existing}

    stamp = _now_utc()
    added = 0
    for row in rows:
        key = (str(row.get("Away", "")), str(row.get("Home", "")))
        if key in have:
            continue
        new = {k: row.get(k, "") for k in fieldnames}
        new["SavedAt"] = stamp
        existing.append(new)
        have.add(key)
        added += 1
    skipped = len(rows) - added
    if added == 0:
        return 0, skipped

    # UNION of the file's existing columns and this board's. Writing only
    # this board's columns used to drop anything a Repair had added (Source)
    # from every row already in the file.
    cols = list(dict.fromkeys(
        [k for r in existing for k in r] + list(fieldnames) + ["SavedAt"]))
    buf = _io.StringIO()
    w = _csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    w.writerows(existing)

    payload = {
        "message": f"Board snapshot {season} wk{week}: +{added} game(s)",
        "content": base64.b64encode(buf.getvalue().encode()).decode(),
    }
    if sha:
        payload["sha"] = sha
    r = requests.put(f"{API}/repos/{repo}/contents/{path}",
                     headers=_headers(token), json=payload, timeout=timeout)
    r.raise_for_status()
    return added, skipped


def list_saved_local(season: int | None = None) -> list[tuple[int, str]]:
    """Saved boards already committed to the repo are on local disk."""
    d = Path(__file__).resolve().parent.parent / DIR
    out = []
    if not d.is_dir():
        return out
    for p in sorted(d.glob("*.csv")):
        try:
            seas, wk = p.stem.split("_wk")
            seas, wk = int(seas), int(wk)
        except ValueError:
            continue
        if season is not None and seas != season:
            continue
        out.append((wk, p.read_text(encoding="utf-8-sig")))
    return sorted(out)


def list_saved(repo: str, token: str, season: int | None = None,
               timeout: int = 20) -> list[tuple[int, str]]:
    """Return [(week, csv_text)] for every saved snapshot, oldest first."""
    r = requests.get(f"{API}/repos/{repo}/contents/{DIR}",
                     headers=_headers(token), timeout=timeout)
    if r.status_code == 404:
        return []
    r.raise_for_status()
    out = []
    for item in r.json():
        name = item.get("name", "")
        if not name.endswith(".csv"):
            continue
        try:
            seas, wk = name[:-4].split("_wk")
            seas, wk = int(seas), int(wk)
        except ValueError:
            continue
        if season is not None and seas != season:
            continue
        d = requests.get(item["download_url"], timeout=timeout)
        d.raise_for_status()
        out.append((wk, d.text))
    return sorted(out)


def save_ratings(repo: str, token: str, season: int, week: int,
                 ratings: dict[str, float], timeout: int = 20) -> str:
    """Archive the ratings a week was priced with, as ratings/<s>_wk<NN>.csv.

    Written on the FIRST board save of the week and never overwritten, so
    every slate that week prices off the same numbers and the History tab
    re-grades the week with the ratings the model actually had — no
    look-ahead. Returns 'created' | 'exists' | 'skipped'.
    """
    from .teams import TEAMS
    if not ratings:
        return "skipped"
    path = f"ratings/{season}_wk{int(week):02d}.csv"
    sha, _ = get_existing(repo, token, path, timeout)
    if sha:
        return "exists"
    lines = ["Team,Rating"]
    for abbr, val in sorted(ratings.items(), key=lambda kv: -kv[1]):
        name = TEAMS.get(abbr, {}).get("full_name", abbr)
        lines.append(f"{name},{round(float(val), 4)}")
    payload = {
        "message": f"Ratings snapshot {season} wk{week}",
        "content": base64.b64encode(("\n".join(lines) + "\n").encode()).decode(),
    }
    r = requests.put(f"{API}/repos/{repo}/contents/{path}",
                     headers=_headers(token), json=payload, timeout=timeout)
    r.raise_for_status()
    return "created"


def save_text(repo: str, token: str, path: str, text: str, message: str,
              timeout: int = 20) -> str:
    """Create or update one text file. Returns 'saved' | 'unchanged'."""
    sha, old = get_existing(repo, token, path, timeout)
    if old == text:
        return "unchanged"
    payload = {"message": message,
               "content": base64.b64encode(text.encode()).decode()}
    if sha:
        payload["sha"] = sha
    r = requests.put(f"{API}/repos/{repo}/contents/{path}",
                     headers=_headers(token), json=payload, timeout=timeout)
    r.raise_for_status()
    return "saved"


def _num(v):
    try:
        f = float(v)
        return None if f != f else f          # NaN -> None
    except (TypeError, ValueError):
        return None


def repair_week(repo: str, token: str, season: int, week: int,
                fresh_rows: list[dict], fieldnames: list[str],
                closing: dict, timeout: int = 20) -> dict:
    """Fix a week's saved board without rewriting any real prediction.

    * A row that already has a market line is LEFT ALONE — that's a genuine
      pre-kickoff record and first-save-wins still applies.
    * A row saved with an EMPTY market (saved after kickoff, when ESPN had
      already dropped the odds) keeps its saved Walters line and gets the
      closing spread from nflverse, with Edge and Bet derived from the two.
    * A game missing entirely is added from `fresh_rows` — whatever the
      current run computed — with the closing line filled in if ESPN has
      none. Those rows are stamped Source=backfill.
    Returns counts of each action.
    """
    import csv as _csv
    import io as _io

    path = path_for(season, week)
    sha, text = get_existing(repo, token, path, timeout)
    existing = list(_csv.DictReader(_io.StringIO(text))) if text else []
    have = {(r.get("Away", ""), r.get("Home", "")): r for r in existing}
    counts = dict(kept=0, filled=0, added=0, unresolved=0)

    def derive(row):
        w = _num(row.get("Walters (Home)"))
        m = _num(row.get("Market (Home)"))
        if w is None or m is None:
            return
        signed = m - w                      # + => home is the value side
        row["Edge"] = round(abs(signed), 2)
        if signed >= 1:
            row["Bet"] = f"{row['Home']} {m:+.1f}"
        elif signed <= -1:
            row["Bet"] = f"{row['Away']} {-m:+.1f}"
        else:
            row["Bet"] = ""

    for key, row in have.items():
        if _num(row.get("Market (Home)")) is not None:
            counts["kept"] += 1
            continue
        cl = closing.get((int(week), key[0], key[1])) or {}
        if cl.get("home_spread") is None:
            counts["unresolved"] += 1
            continue
        row["Market (Home)"] = cl["home_spread"]
        row["Source"] = "closing-line repair"
        derive(row)
        counts["filled"] += 1

    for fr in fresh_rows:
        key = (str(fr.get("Away", "")), str(fr.get("Home", "")))
        if key in have:
            continue
        row = {k: fr.get(k, "") for k in fieldnames}
        if _num(row.get("Market (Home)")) is None:
            cl = closing.get((int(week), key[0], key[1])) or {}
            if cl.get("home_spread") is None:
                counts["unresolved"] += 1
                continue
            row["Market (Home)"] = cl["home_spread"]
        row["Source"] = "backfill"
        row["SavedAt"] = _now_utc()
        derive(row)
        existing.append(row)
        have[key] = row
        counts["added"] += 1

    if not (counts["filled"] or counts["added"]):
        return counts

    cols = list(dict.fromkeys([k for r in existing for k in r]
                              + list(fieldnames) + ["Source", "SavedAt"]))
    buf = _io.StringIO()
    w = _csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    w.writerows(existing)
    payload = {
        "message": (f"Repair {season} wk{week}: "
                    f"{counts['filled']} filled, {counts['added']} added"),
        "content": base64.b64encode(buf.getvalue().encode()).decode(),
    }
    if sha:
        payload["sha"] = sha
    r = requests.put(f"{API}/repos/{repo}/contents/{path}",
                     headers=_headers(token), json=payload, timeout=timeout)
    r.raise_for_status()
    return counts
