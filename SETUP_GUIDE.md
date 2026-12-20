# Setup guide: billy-w-nfl

No coding experience assumed. Sections 1-4 are for using the app. Sections 5-7
are for setting it up from scratch on a Mac.

## 1. Each week
1. Open the app and hit **Run model**. The season and week fill in by
   themselves.
2. Read the table on **This Week**. It's sorted by the Raw edge.

That's all. Saving, injuries, ratings, lines, splits and grading are automatic.

| Happens by itself | Where it comes from |
|---|---|
| Schedule, scores and lines | ESPN |
| Power ratings | Sonny Moore, or that week's ratings file (section 3) |
| Injury reports, snap counts, QB stats | nflverse |
| Bets% and money% | scoresandodds.com |
| Kickoff weather | Open-Meteo |
| Saving each game about 15 minutes before kickoff | A GitHub Actions job |
| Grading past weeks | ESPN scores, nflverse closing lines |

**Injuries: there is nothing to type in.** The app reads the official reports
and works out the points itself, for quarterbacks and everyone else. The result
is the **Injury** column beside **Raw**. Raw never changes. The README explains
how the points are set.

- A blank Injury column means the data didn't load, or it's week 1. It doesn't
  mean nobody is hurt. Raw still works.
- The "Fetch injury reports (ESPN)" checkbox only controls the 🚑 flag and the
  injury lists under Game detail. The Injury column doesn't use it.
- The app doesn't read the inactives list that comes out before kickoff. For a
  Questionable player, check that yourself.

**Did it save?** The line under the table says how many games are saved and when
the next save is due, and warns you if a game kicked off without one. To lock in
a number early, use **Save by hand**. The first save of a game always wins, so
the job won't replace it.

**Missed a game?** Details -> History & repair -> Repair. It fills the gap, but
a game priced after kickoff doesn't count toward your record.

## 2. Settings
On This Week, under ⚙️ Settings. None of these are proven, so pick a rule first
and then read the record. Moving sliders until the record looks good only fits
the past.

| Setting | Starts at | What it does |
|---|---|---|
| Edge that counts as a play | 4 | How big a Raw edge needs to be for a ⭐ |
| Max bets % | 40 | The Formula side must have fewer bets than this |
| Max money % | 40 | It must also have less of the money than this |
| Money minus bets | 1 | It must have this much more money than bets |
| Line move against the side | any | How far the line may have moved away from it |

Home field (1.5 points) and the Super Bowl teams are in the left sidebar.
Changing them there affects your run, including anything you save by hand. The
auto-save job always uses the defaults in `walters/board.py`.

## 3. Using a different power rating for a week
Sonny Moore is automatic, but his page can still show last season's numbers
until after week 1. To use your own ratings for a week:

1. Get the file. Massey: masseyratings.com/nfl/ratings -> **More -> Export**.
   Or build a two-column CSV yourself:

       Team,Rating
       Seattle Seahawks,6.05
       New England Patriots,1.35

2. In the repo: **Add file -> Create new file**, name it exactly
   `ratings/2026_wk01.csv` (typing the slash creates the folder), paste the
   file contents, Commit. Use `_wk02`, `_wk03` and so on for later weeks.
3. Run the model again. It confirms
   "Ratings: ratings/2026_wk01.csv (32 teams)".

There is no switch: a week with a file uses the file, and every other week uses
Sonny Moore. Ratings must be in points, so a 3-point gap means a 3-point
spread. Only the gaps between teams matter.

**You'll see these files appear by themselves.** The first save of each week
also stores the ratings it used. Every game that week is then priced off the
same numbers, and the week is always graded with the ratings the model really
had.

## 4. Before each new season
1. **Turn auto-save back on.** GitHub switches off scheduled jobs in a public
   repo after 60 days with no activity, and the offseason is longer than that.
   In the repo: **Actions -> Auto-save**, and press **Enable workflow** if it's
   there. Then **Run workflow** to test it.
2. **Change the Super Bowl teams.** In `walters/board.py`, set `SB_WINNER` and
   `SB_LOSER`. In `app.py`, add the old pair to `PAST_SB` so last season's
   replay keeps using the right teams.
3. **Add a week 1 ratings file** (section 3).

## 5. Starting from scratch: the files
Skip this if the app is already running.

1. In the existing repo, press **Code -> Download ZIP** and unzip it.
2. github.com -> "+" -> New repository -> name it **billy-w-nfl** -> Public ->
   **Add README: OFF** -> Create repository.
3. On the empty repo page click "uploading an existing file". Drag in
   everything you can see in the unzipped folder, as WHOLE icons. Don't open
   the folders.
4. Before committing, check that the list shows paths WITH slashes, like
   `walters/scoring.py`. If they're all bare filenames, remove them and drag the
   folders again. Commit.
5. Two files live in hidden folders, which a Mac won't show or drag by default.
   For each one: **Add file -> Create new file**, type the full name (the slash
   creates the folder), paste the contents from the old repo, Commit.
   - `.streamlit/config.toml` is the black and green theme.
   - `.github/workflows/autosave.yml` is the auto-save job. Without it, nothing
     saves by itself.

## 6. Starting from scratch: the app
share.streamlit.io -> Create app -> repo: `<your-username>/billy-w-nfl` ->
branch main -> main file path **app.py** -> Deploy. A couple of minutes later
you have a link that works on your phone.

Every change on GitHub updates the app by itself. If it looks old after a
change: **Manage app -> Reboot**.

## 7. Starting from scratch: saving
The auto-save job needs no setup beyond the file in section 5. GitHub gives it
its own access.

Saving by hand, the repair button and the save status need a token:

1. **Make a token**: github.com -> Settings -> Developer settings ->
   Personal access tokens -> **Fine-grained tokens** -> Generate new token.
   Repository access: only `billy-w-nfl`. Repository permissions ->
   **Contents: Read and write**. Generate it and copy it.
2. **Add it to the app**: share.streamlit.io -> your app -> Settings ->
   **Secrets**. Paste these lines and save:

       github_token = "github_pat_...your token..."
       github_repo  = "<your-username>/billy-w-nfl"

3. Optional: add `save_password = "..."` so that only people with the password
   can save by hand.

Never put the token in a file in the repo. The repo is public.
