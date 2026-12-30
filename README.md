# Billy Walters NFL Model (Streamlit)

A power-rating and game-factor model built from the Walters book chapter. Hit
**Run model** to see Walters lines against the market for every game that
week, with an injury-adjusted edge and the Formula (betting splits) beside
them.

## How a line is made
1. **Power**: each team's rating, centered so an average team is 0. Sonny
   Moore by default. If `ratings/<season>_wk<NN>.csv` exists, that week uses
   the file instead.
2. **Home field**: 1.5 points by default, 0 at neutral sites. There's a slider
   in the sidebar.
3. **Factors**: the book's table (turf, division and conference, primetime,
   Monday-night hangover, byes by team quality, Super Bowl carryover, schedule
   fatigue, travel, proximity, body clock, blowout bounce-back, cold weather).
   Each unit is worth **0.2 points**, per the book.
4. **Raw edge**: the gap between that line and the market. One point is the
   smallest edge that counts as a bet.

## Injuries
The injury edge is the same line, shifted for who is missing. It is a second
number: the raw line and raw edge never change. Code: `walters/injury_value.py`.

- **Quarterbacks**: this week's starter against the average of whoever started
  the team's earlier games, using points added per pass play (EPA per
  dropback). Those games are already in the rating, so a backup's penalty
  fades the longer he starts.
- **Everyone else**: 0.83 points per missing full-time player, scaled by his
  snap share, how many of the team's games he has played, and his chance of
  sitting.
- **Chance of sitting**, measured on 2022-24:

  | Report says | Chance he sits |
  |---|---|
  | Out | 100% |
  | Doubtful | 98% |
  | Questionable | 27%, or 38% if he missed the last game |
  | Not listed, but missed the last game | 89% |

- **Positions count equally.** Separate position weights fit past seasons
  better and predicted new games no better.
- **Blank means no data**, not "no injuries". Week 1 is always blank.

**Where the numbers come from:** fitted on the 2022-24 seasons with nflverse
data, then tested on games from 2025-26 that they had not seen. They are not
Walters' own player values. ESPN's injury feed isn't used for the points
because it stops at 25 players per team. It only feeds the 🚑 flag and the
injury lists under Game detail.

### Why Raw does the ranking
Adjusting for injuries makes the lines a little more accurate. It has not made
the picks better.

Both tables replay 2025 and weeks 2-15 of 2026 (through December 19), graded
on closing lines.

| Typical miss (RMSE), points | Raw | Injury | Closing line |
|---|---|---|---|
| 2025 | 13.06 | 12.77 | 12.47 |
| 2026 | 12.30 | 12.32 | 11.76 |

| 4+ edge in | Record |
|---|---|
| Raw | 45-40-2 (53%) |
| Injury | 36-47-2 (43%) |
| Injury but not Raw | 11-25 (31%) |

So **Raw picks the bet and sorts the table**. Injury sits beside it as an
explanation, and it only gets a ⭐ when Raw has one on the same team. These are
small samples, and the last row was found by looking for it. Treat it as a
warning sign, not a rule to bet against.

## The Formula
A side qualifies when it has under 40% of the bets, under 40% of the money, and
at least 1 point more money than bets. All three are sliders, and so is how far
the line may have moved against the side (any amount by default).

Splits come from scoresandodds.com, for spreads, totals and moneylines. On the
moneyline, 💰 means the same team passes there too, and ⚠️ means it already has
at least half of the moneyline money.

## Pages
- **This Week**: the table to act on. Bet, Raw, Injury and Formula for each
  game, sorted by Raw, plus the cost of the nearest Kalshi contract. ⭐ is a 4+ edge (adjustable), 🎯 means the Formula is on
  the same side, 🚑 means a starting QB is in doubt. Settings and save status
  sit below it.
- **Record**: every method on the raw and injury edges. *Live picks* are games
  saved before kickoff. *Season replay* re-runs the season with only what was
  known before each game. *How close were they?* splits wins and losses decided
  by 2 points or less. Playoff games have their own record.
- **Details**
  - **Walters board**: every column, top plays, and the factors and injuries
    behind each game.
  - **Formula**: this week's qualifying sides and the season record.
  - **Overlap**: how games do when the Formula and Walters agree.
  - **History & repair**: results by edge size, model error, every graded pick,
    and a button that fills gaps in a saved week.

## Saving
A GitHub Actions job (`.github/workflows/autosave.yml`) saves each game about
15 minutes before kickoff, with nothing to press. It never replaces a game that
is already saved. You can still save by hand on This Week.

Only games priced before kickoff count toward the record. Ratings move once
results are in, so a line priced afterwards already knows the score.

| Folder | Holds |
|---|---|
| `history/` | Saved boards, one file per week |
| `ratings/` | The power ratings a week was priced on |
| `lines/` | Daily and pre-kickoff log of lines and splits |
| `kalshi/` | Kalshi winner, spread and total prices just before kickoff. 2025 and weeks 1-16 of 2026 were filled in afterwards by `python -m walters.kalshi_backfill` |
| `formula/` | Final splits and opening lines for past weeks |
| `audit/` | Save times for boards from before rows carried their own |

**Playoffs** are weeks 19-22: Wild Card, Divisional, Conference championships,
Super Bowl. They save the same way once matchups are set.

## Data sources
| Source | Used for | If it fails |
|---|---|---|
| ESPN (unofficial) | Schedule, scores, lines, openers, depth charts, 🚑 flag | No schedule means no board |
| Sonny Moore | Power ratings | Needs a ratings file for that week |
| nflverse (GitHub) | Injury reports, snap counts, QB stats, closing lines, past scores | Injury edge goes blank, raw edge unaffected |
| scoresandodds.com | Bets% and money% | Formula columns go empty |
| Kalshi (public API) | Contract prices, for tracking only | Kalshi column goes empty |
| Open-Meteo | Kickoff temperature and rain | Weather factors skipped |
| The Odds API (optional key) | Consensus lines | Falls back to ESPN |

## Known gaps
- **Inactives aren't read.** A Questionable player stays a percentage even at
  the save 15 minutes before kickoff.
- **No star or cluster effect.** A missing star costs the same as any other
  full-time player, and several injuries at one position simply add up.
- **Overtime hangover never fires.** The schedule feed doesn't mark overtime.
- **Super Bowl winner and loser** are set by hand each season: `SB_WINNER` and
  `SB_LOSER` in `walters/board.py`, or the sidebar for a single run.
- **ESPN's opener can be weeks old.** The app uses its own logged opener when
  there is one.

## Run it
```
pip install -r requirements.txt
streamlit run app.py
```
To deploy: push to GitHub, then point share.streamlit.io at `app.py`. First-time
setup is in `SETUP_GUIDE.md`.

## Tests
```
python tests/test_scoring.py
python tests/test_injury_formula.py
python tests/test_autosave.py
python tests/test_playoffs_kalshi.py
```
