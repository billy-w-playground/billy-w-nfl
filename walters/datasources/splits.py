"""Public betting splits from scoresandodds.com (Action Network data).

WHY THIS SOURCE: the consensus page is SERVER-RENDERED — the bets%/money%
numbers are in the HTML, not filled in by JavaScript. That's what made
OddsCrowd and Action's own endpoints painful. Openers are NOT taken from
here; they come from ESPN's odds payload, so if this scrape breaks you lose
splits only and keep line movement.

Page layout, per game, three blocks (moneyline, spread, total). After tags
are stripped each block reads:

    SF (+3.5)  % of Bets  LA (-3.5)   41% 59%   66% 34%   % of Money

so the first team token is the AWAY side, the second is HOME, the first
percentage pair is tickets and the second is money. Totals blocks use
"Over (o48.5)" / "Under (u48.5)"; moneyline blocks carry no line.

Historical weeks are addressable with ?week=<season>-reg-<n>,
and playoff rounds with <season>-post-<1 to 4>.
"""
from __future__ import annotations
import re

import requests

from .. import weeks
from ..teams import resolve

URL = "https://www.scoresandodds.com/nfl/consensus-picks"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/152.0.0.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml",
}

# scoresandodds uses a few non-standard abbreviations
ABBR_FIX = {"LA": "LAR", "WAS": "WSH", "JAC": "JAX", "OAK": "LV", "SD": "LAC"}

_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")
# TEAM or TEAM (+3.5) / Over (o48.5)
_SIDE = re.compile(r"\b([A-Z]{2,3}|Over|Under)\b\s*(?:\(([^)]+)\))?")
_PCT = re.compile(r"(\d{1,3})%")


# What a blank bar can contain: spaces written any way, comments, or an empty
# element inside it. Guessing "nothing at all" missed the live page.
_PAD = (r"(?:\s|&nbsp;|&#160;|&#xa0;|&#8203;|<!--.*?-->"
        r"|<(?:i|b|em|small|span|div)\b[^>]*>(?:\s|&nbsp;)*"
        r"</(?:i|b|em|small|span|div)>|<br\s*/?>)*")
_GAP = re.compile(r"(?:\s|&nbsp;|&#160;|<!--.*?-->)*", re.S)
# An element holding a percentage, or nothing readable.
_LEAF = re.compile(r"<(\w+)\b[^>]*>" + _PAD + r"(?:(\d{1,3})\s*%)?" + _PAD
                   + r"</\1>", re.S)


def fill_blank_labels(html: str) -> str:
    """Write in the percentages the site leaves off.

    A bar under 10% is too narrow for its label, so the page prints 92% on
    one side and NOTHING on the other. The block then has three numbers
    instead of four and used to be skipped — which threw away exactly the
    low-ticket sides the Formula looks for. Each pair sums to 100, so the
    missing one is known; the empty element says which side it belongs to.
    If a lone number has blanks on both sides (or neither), the side is
    ambiguous and it is left alone rather than guessed.
    """
    leaves = list(_LEAF.finditer(html))

    def touching(i, j):
        return (0 <= i < len(leaves) and j < len(leaves)
                and leaves[i].group(1) == leaves[j].group(1)
                and _GAP.fullmatch(html, leaves[i].end(), leaves[j].start()))

    fixes = {}
    for i, m in enumerate(leaves):
        if m.group(2) is None:
            continue
        before = touching(i - 1, i) and leaves[i - 1] or None
        after = touching(i, i + 1) and leaves[i + 1] or None
        if any(n is not None and n.group(2) is not None
               for n in (before, after)):
            continue                                  # already a full pair
        blanks = [n for n in (before, after) if n is not None]
        if len(blanks) == 1 and 90 < int(m.group(2)) <= 100:
            fixes[blanks[0].start()] = (blanks[0], 100 - int(m.group(2)))
    out, pos = [], 0
    for start in sorted(fixes):
        m, pct = fixes[start]
        close = html.rindex("</", m.start(), m.end())
        out += [html[pos:close], f"{pct}%"]
        pos = close
    return "".join(out) + html[pos:]


def _strip(html: str) -> str:
    txt = _TAG.sub(" ", html)
    txt = (txt.replace("&nbsp;", " ").replace("&amp;", "&")
              .replace("&#039;", "'").replace("&quot;", '"'))
    return _WS.sub(" ", txt)


def fetch_raw(week_slug: str | None = None, timeout: int = 25) -> str:
    params = {"week": week_slug} if week_slug else None
    r = requests.get(URL, params=params, headers=HEADERS, timeout=timeout)
    r.raise_for_status()
    return r.text


def week_slug(season: int, week: int) -> str:
    return weeks.splits_slug(season, week)


def _norm(tok: str) -> str | None:
    tok = tok.strip().upper()
    tok = ABBR_FIX.get(tok, tok)
    return resolve(tok)


def parse(html: str) -> dict[tuple[str, str], dict]:
    """{(away, home): {spread/total bets% and money% ...}}"""
    # Only the stretch between the two labels holds bars; scanning the whole
    # page the same way takes seconds.
    html = re.sub(r"(% of Bets)(.{0,4000}?)(% of Money)",
                  lambda m: m.group(1) + fill_blank_labels(m.group(2))
                  + m.group(3), html, flags=re.S)
    txt = _strip(html)
    out: dict[tuple[str, str], dict] = {}
    current = None          # the game the last team block belonged to
    # each block runs from a '% of Bets' label to the following '% of Money'
    for m in re.finditer(r"([^%]{0,120}?)% of Bets(.{0,220}?)% of Money",
                         txt, re.S):
        head, body = m.group(1), m.group(2)
        # The two labels sit either side of "% of Bets": the last one before
        # it and the first one after.
        sides = _SIDE.findall(head)[-1:] + _SIDE.findall(body)[:1]
        pcts = [int(p) for p in _PCT.findall(body)]
        if len(sides) < 2:
            continue
        (a_tok, a_line), (h_tok, h_line) = sides[0], sides[1]
        totals = a_tok in ("Over", "Under") or h_tok in ("Over", "Under")
        if not totals:
            # Move on to this game even if its numbers can't be read.
            # Otherwise its totals would land on the game before it.
            a_, h_ = _norm(a_tok), _norm(h_tok)
            current = (a_, h_) if a_ and h_ else None
            if current:
                out.setdefault(current, dict(away=a_, home=h_))
        if len(pcts) < 4:
            continue
        a_bets, h_bets, a_money, h_money = pcts[0], pcts[1], pcts[2], pcts[3]

        if totals:
            if not current:
                continue
            key = current
            try:
                total = float(str(a_line or h_line).lstrip("ou"))
            except (TypeError, ValueError):
                total = None
            out[key]["total_line"] = total
            out[key]["over_bets_pct"] = a_bets
            out[key]["under_bets_pct"] = h_bets
            out[key]["over_money_pct"] = a_money
            out[key]["under_money_pct"] = h_money
            continue

        away, home = _norm(a_tok), _norm(h_tok)
        if not away or not home:
            continue
        key = (away, home)
        rec = out.setdefault(key, dict(away=away, home=home))
        if a_line and re.search(r"[+-]", str(a_line)):
            # spread block
            try:
                rec["home_spread"] = float(str(h_line).replace("+", ""))
            except (TypeError, ValueError):
                pass
            rec.update(away_bets_pct=a_bets, home_bets_pct=h_bets,
                       away_money_pct=a_money, home_money_pct=h_money)
        else:
            # moneyline block — keep it, it also anchors the game order
            rec.update(ml_away_bets_pct=a_bets, ml_home_bets_pct=h_bets,
                       ml_away_money_pct=a_money, ml_home_money_pct=h_money)
    return out


def fetch(season: int | None = None, week: int | None = None,
          timeout: int = 25) -> dict[tuple[str, str], dict]:
    slug = week_slug(season, week) if (season and week) else None
    return parse(fetch_raw(slug, timeout))


# --- moneyline ---------------------------------------------------------------
ML_PCTS = ("ml_away_bets_pct", "ml_home_bets_pct", "ml_away_money_pct",
           "ml_home_money_pct")
ML_BONUS, ML_CAUTION = "💰", "⚠️"


def moneyline(rec: dict, side: str) -> tuple:
    """(bets%, money%) on 'away' or 'home' to win outright."""
    return rec.get(f"ml_{side}_bets_pct"), rec.get(f"ml_{side}_money_pct")


def ml_mark(bets: float | None, money: float | None, max_money: float = 40.0,
            min_diff: float = 1.0, max_bets: float = 40.0) -> str:
    """Does the moneyline repeat what the spread is doing?

    💰  the same team passes the same Formula test on the moneyline: few
        tickets, a minority of the money, but more money than tickets. Line
        movement is ignored here; only the splits count.
    ⚠️  most of the moneyline money is already on that team, the opposite of
        what the spread is showing.
    """
    if bets is None or money is None:
        return ""
    if formula_signal(bets, money, max_money, min_diff, max_bets):
        return ML_BONUS
    return ML_CAUTION if money >= 50 else ""


# --- the Formula ------------------------------------------------------------
def formula_signal(bets_pct: float | None, money_pct: float | None,
                   max_money: float = 40.0, min_diff: float = 1.0,
                   max_bets: float = 40.0,
                   line_move: float | None = None) -> dict | None:
    """A side qualifies on three conditions:

      * bets%  < max_bets   — the public isn't on it (ticket minority)
      * money% < max_money  — it still holds a minority of the handle
      * money% - bets% >= min_diff — but more money than tickets, i.e.
        fewer and larger wagers

    line_move (points moved toward this side, from ESPN's opener) is
    reported for context and NEVER gates the signal: the method allows the
    line to move against the side or stay flat.
    """
    if bets_pct is None or money_pct is None:
        return None
    diff = money_pct - bets_pct
    if bets_pct < max_bets and money_pct < max_money and diff >= min_diff:
        return dict(bets_pct=bets_pct, money_pct=money_pct,
                    differential=round(diff, 1), line_move=line_move)
    return None
