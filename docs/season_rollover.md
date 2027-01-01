# Season rollover and in-season operation

Written 2026-10-19, the eve of the 2026-27 opener, when the season being PLAYED
and the season being SCORED diverged for the first time.

## The one idea worth keeping

`utils.SEASONS[0]` is the season the site SCORES. It is not the season being
played. Everything else is derived from it:

| derived from `SEASONS[0]` | today | after a flip to 2026-27 |
|---|---|---|
| the player board and Barrett Score | 2025-26 | 2026-27 |
| `_NEXT_SEASON` (the "actual salary" column) | 2026-27 | 2027-28 |
| `_FA_YEAR` (the free-agent class) | 2026 | 2027 |
| which caches are immutable | everything but 2025-26 | everything but 2026-27 |
| which cap prices a max contract | `SALARY_CAP_M["2026-27"]` | `SALARY_CAP_M["2027-28"]` |

Nothing in that table raises when it is wrong. Each one silently publishes a
wrong number, which is why the rollover is a checklist and not an edit.

## Do not flip on opening night

The board should keep scoring the last COMPLETE season until the new one has
enough games to mean something. Per-game rates and the availability multiplier
are both unstable across a handful of games, so flipping early publishes noise
with a straight face. `scripts/preflight_season_rollover.py` holds at
`MIN_GAMES = 20`, about a quarter of the season, which lands near the start of
December.

The correct state on opening night is: board on 2025-26, salaries on 2026-27,
preflight reporting HOLD.

## Procedure

Run the preflight first. It is read-only and exits non-zero only when something
would ship a wrong number.

```bash
/opt/anaconda3/bin/python3 -u scripts/preflight_season_rollover.py
```

`PASS` is ready, `FAIL` must be fixed, `WAIT` means it is simply too early.

When it reports READY:

1. Prepend the new season to `utils.SEASONS`. Everything in the table above
   follows automatically; that is the point of deriving them.
2. Confirm `SALARY_CAP_M` has the NEW `_NEXT_SEASON` key. The preflight checks
   this, because `_amax_floor` and `_amax_cap` use
   `SALARY_CAP_M.get(_NEXT_SEASON, 165.0)` and a missing key does not raise, it
   just prices the max tier at a stale cap.
3. Create the new free-agent class files, `data/real_signings_<year>.csv` and
   `data/option_decisions_<year>.csv`. `pages/Free_Agent_Class.py` reads them
   through `_FA_YEAR`, so it follows on its own (`app.py` no longer reads them).
   The 2026 files then become a closed historical record for the free-agent
   page, as does the accuracy scorecard built from them. The Trade Machine
   still reads `real_signings_2026.csv`: see step 4.
4. Decide what the forward-looking contract set is. `dead_money_2026_27.csv`,
   `hard_caps_2026_27.csv`, `trade_exceptions_2026_27.csv`,
   `contract_years_2026_27.csv`, `salary_supplement_2026_27.csv`,
   `jan15_trade_rule_2026_27.csv`, `trade_acquisitions_2026_27.csv`,
   `trade_cash_2026_27.csv`, `special_trade_dates_2026_27.csv`,
   `untradeable_2026_27.csv` and `cba_config_2026_27.json` do not move,
   but their MEANING changes from "next season's books" to "this season's
   books". The Trade Machine and Rosters want the current season, which is what
   they will now get.

   These are LEAGUE-YEAR files, and the league year turns on July 1, not at
   this flip. The Trade Machine also names `real_signings_2026.csv` literally:
   it dates each 2026 offseason signing for the Dec 15 and Jan 15 trade rules,
   so it keeps reading the 2026 file until the 2027-28 league year opens. Then
   it needs `real_signings_2027.csv`, and the Jan 15 rule needs a NEW list,
   `jan15_trade_rule_2027_28.csv` (Hoops Rumors' Jan 15 list for that season),
   with `utils.JAN15_RULE_CSV` pointed at it. Left alone, the 2026 list keeps
   joining 2026 signings, and every 2027 Jan 15 player reads as tradeable from
   Dec 15: the bug fixed on 2026-12-07.

   The same turn needs `trade_acquisitions_2027_28.csv`, with
   `utils.TRADE_ACQUISITIONS_CSV` pointed at it, and a 2027-28 config with that
   season's `trade_deadline`, `aggregation_carveout_by`, `trading_reopens`
   (the day after that regular season ends) and `finals_last_day` (null until
   the Finals schedule is announced). The new file does
   NOT start empty: the two-month freeze runs across July 1 (only the Dec 16
   carve-out stops at the cap year's deadline), so a trade made official after
   the Finals, a draft-week deal on 2027-06-24 say, is frozen into late
   August. Carry over every 2026-27 row whose two months end after June 30.
   Python's CBAConfig refuses a config without these keys; the page hands
   the raw JSON to the browser, whose engine needs them as much. The July
   moratorium (no trade can be made official from July 1 until noon ET on
   July 6, Hoops Rumors' glossary) is in neither engine: a trade looked at
   on July 1-5 reads as working that day. The tests are
   written for 2026-27 and must move with the file:
   tests/test_aggregation_wait.py loads `CBAConfig.load("2026-27")` and pins
   its two keys, checks every `acquired` lies in 2026-07-01..2027-06-30 (a
   carried-over June row fits, a July trade fails), and scopes its
   master_roster tripwire to SCOPE_FROM..SCOPE_TO (2026-10-12..2027-06-30), so
   a 2027-28 trade note is never asked for a row until those move.
   tests/test_trade_machine_dates.py reads `real_signings_2026.csv` and the
   2026-27 config for its signing-month check. tests/test_trade_window.py
   pins `trade_deadline` and `trading_reopens`, and the window's days ride in
   `scripts/export_trade_vectors.py` (re-run it: `cache/trade_vectors.json`
   is what the page's parity check reads), tests/test_trade_window.py and
   tests/test_trade_machine_summary.py.

   Cash in trades resets on July 1: the 2027-28 league year needs
   `trade_cash_2027_28.csv` with all 30 teams at $0 sent and received, and
   `pages/Trade_Machine.py` pointed at it (it names the 2026-27 file
   literally), along with the `"cap"` group in `utils.VERIFIED_GROUPS`.
   Left alone, a team that sent cash in 2026-27 keeps reading that amount
   against the new season's limit. tests/test_trade_cash.py pins the 2026-27
   totals ($18.91M each way) and must move with the file.

   The special trade dates move the same way: `special_trade_dates_2027_28.csv`
   (Hoops Rumors' "Special Trade Eligibility Dates" for that league year), with
   `utils.SPECIAL_TRADE_DATES_CSV` pointed at it. It does NOT start empty
   either: an extension over the extend-and-trade limits waits six months
   from the day it is signed (spec 7.7(c)), so one signed after New Year's
   Day 2027 still waits in July; carry over every `extension` row whose date
   falls after June 30 (no floor, so the new config dates it the same). Do
   NOT carry a `signing` row as it is: both engines floor a signing at the
   config's `recently_signed_floor`, the NEW season's Dec 15, while the CBA
   floors it at the Dec 15 of the cap year it was signed in (Art. VII
   8(d)(ii)(B)), so a 2027-04-05 signing due 2027-07-05 would read Dec 15,
   2027. One signed after March 31 whose three months run past June 30 needs
   the floor taken from its own cap year first. tests/test_special_trade_dates.py
   pins the 2026-27 rows and their days, and must move with the file.

   So does the list of players no trade may send (spec 7.9):
   `untradeable_2027_28.csv`, with `utils.UNTRADEABLE_CSV` pointed at it.
   Its rows are league rulings, or a CBA bar neither engine models yet (Art.
   VII 8(c), spec 7.8), so carry one over only if it still bars a contract
   that runs into the new league year. Gary Trent Jr.'s POR row does not:
   his one-season Portland deal (signed 2026-12-25, after Milwaukee
   terminated the ruled contract) ends with 2026-27 and he is a free agent.
   Milwaukee may not reacquire him (Charania, via Hoops Rumors 2026-12-19)
   and cannot re-sign him in the 2027 offseason (Hoops Rumors 2026-12-25);
   neither engine models a bar on reacquiring, nor do the free-agent tools,
   which may list Milwaukee among his suitors. tests/test_untradeable.py
   pins his row and must move with the file.
5. Warm the new season before the first user does. `serve.py`'s boot warm and
   `_bootstrap_warm()` both reference `SEASONS[0]`, so they pick it up, but the
   first cold start after the flip has no disk cache to serve and the
   serve-then-refresh path has nothing to fall back on. Build the caches locally
   and commit them, or accept one slow cold start.
6. Re-run the preflight after deploying and confirm it still reports READY with
   the new `SEASONS[0]`.
7. **Run the post-flip gate.** This is the step whose absence broke Team
   Analysis on 2026-10-22.

   ```bash
   /opt/anaconda3/bin/python3 -u scripts/check_season_surfaces.py
   ```

   The preflight above is a PRE-flip gate and it disarms itself by succeeding:
   the moment `SEASONS[0]` moves it rolls forward to the NEXT flip, so every
   leftover from the one you just did stops being reported on the day it
   becomes real. Step 3 was skipped for exactly that reason and nothing said
   so.

   `check_season_surfaces.py` covers what the preflight never did, which is
   whether a PAGE still works:

   - a minutes floor sized for a complete season. `DEFAULT_MIN_THRESHOLD` is a
     noise filter in April and an empty page in October; use
     `utils.live_min_threshold`, never the constant, for a live-season default.
   - season strings written as literals. `"2025-26"` means "the season being
     scored" in one place and "the last complete season" in another, and after
     a flip half of them are quietly a year stale while the page still renders.
     Derive `_CUR = SEASONS[0]` and `_PRIOR = SEASONS[1]` and say which you
     mean.
   - hand-maintained files named by year, and overrides that pin a season the
     page has stopped loading.
   - the behavioural check: build the real pool at the real default and assert
     somebody survives.

8. Re-run `scripts/check_name_canon.py`. A flip changes which SOURCE serves the
   live season, and the sources disagree about diacritics. On 2026-10-22 the
   NBA API returned nothing for 2026-27, so the BBRef fallback served it and
   four players arrived accented for the live season and ASCII for the one
   before. Add rows to `data/name_canon.csv`.

9. Add the new season's draft class to the draft table. The table the site
   reads (`cache/` + `utils.DRAFT_HISTORY_FILE`) is committed, and until a
   class is in it every rookie of that draft reads "Undrafted" on his page
   (the whole 2026 class did until 2027-01-01). Write the table under a NEW
   file name (`draft_history_v3.parquet` after `_v2`) and point
   `DRAFT_HISTORY_FILE` at it: Render seeds a cache file only when its name
   is missing. Keep the existing rows as they are; take only the new
   class from the NBA's DraftHistory endpoint, which respells old rows
   ("Terrence Shannon Jr" for the board's "Terrence Shannon Jr.").
   `tests/test_draft_classes_and_faces.py` fails after the flip until this
   is done.

## Why the preflight was not enough

Written after 2026-10-22, when Barrett opened Team Analysis and found an empty
chart under the words "Salary coverage for 2026-27 is 0%". Coverage was 100%.

The preflight checked the salary cap, the stat caches, the derived FA class
year and the accuracy tracker, and all of those held. It checked DATA. What
broke was PRESENTATION: a 500-minute floor against a league whose busiest
player had 41 minutes.

Two lessons worth keeping separate from the checklist above.

**A gate that only runs before the event cannot catch what the event leaves
behind.** Hence step 7.

**Fixing the surface that was reported is not fixing the defect.** Rankings had
this identical bug a day earlier and was fixed in isolation. Four pages carried
it. The habit that catches this is to ask, every time, which OTHER callers
share the assumption, and then to write the check that answers it permanently.

## What changes about the verification rounds

Rounds so far have been offseason-shaped: signings, options, waivers. In season
the inputs change.

- **Stats move nightly.** `_dc_fresh` now keys on `season_is_live(season)`
  rather than on the calendar month, so a season in progress refreshes hourly
  and a finished season is immutable. Before that change, FINAL 2025-26 counted
  as mutable and queued a background refetch every hour forever.
- **Rosters keep moving**: 10-day contracts, two-way conversions, hardship
  signings, and from the trade deadline onward a wave of buyouts and waivers.
  Dead money grows all season rather than settling.
- **The accuracy tracker is closed.** Every 2026 signing has happened, so the
  scorecard is now a historical record. It still must be checked each round,
  because it is the top-priority salary source and the Signed flag, not a
  display statistic.

## Dates that matter in 2026-27

Confidence is marked, because some of these come from this project's own
verified data and some from reporting.

| date | what | source |
|---|---|---|
| 2026-10-20 | opening night | reported |
| 2026-10-31 | Walter Clayton Jr.'s 2027-28 club option was due | our own row, verified |
| 2026-12-15 | most July signings become trade-eligible; the Trade Machine already applies this | engine rule |
| 2027-01-06 | Neemias Queta (BOS) becomes trade-eligible, and Donovan Mitchell (CLE) on 2027-01-08: six months from extensions over the extend-and-trade limits (spec 7.7(c); `data/special_trade_dates_2026_27.csv`, both engines since 2026-12-21) | engine rule, official dates, Hoops Rumors |
| 2027-01-08 | Nique Clifford's salary can be combined in a trade again: two months from his 2026-11-08 trade to Oklahoma City (spec 1.11; `data/trade_acquisitions_2026_27.csv`) | engine rule, official date |
| 2027-01-15 | twelve of the thirteen re-signings on the Jan 15 list (`data/jan15_trade_rule_2026_27.csv`) become trade-eligible; the Trade Machine applies this since 2026-12-07. The thirteenth, Gary Trent Jr., left the list on 2026-12-27: Milwaukee terminated the ruled contract on 2026-12-25 and Portland signed him for the rest of the season, a deal both engines refuse all season (his POR row in `data/untradeable_2026_27.csv`: the three-month wait ends 2027-03-25, after the deadline, where Art. VII 8(c) takes over) | engine rule, Hoops Rumors' list; the ruling, Hoops Rumors and CBS 2026-12-19; the release and signing, Hoops Rumors 2026-12-25 |
| 2027-01-10 | league-wide date non-guaranteed deals become guaranteed; Jamal Cain's row turns on it | our own row, verified |
| 2027-01-27 | Bouyea's contract-specific guarantee date (Highsmith's fell away when PHX waived him 2026-10-17) | reported 2026-10 |
| 2027-02-03 | Dejounte Murray's and Jalen Green's salaries can be combined again (their 2026-12-03 trade) | engine rule, official date |
| 2027-02-08 | Dillon Brooks (PHX) becomes trade-eligible, three days before the deadline. Barred past the deadline (`data/special_trade_dates_2026_27.csv`): the extensions of Bey (2027-03-17), Larsson, Curry, Pritchard, Ighodaro and McDaniels, whose trades the page reads "Works after the season" (", from Apr 16, 2027" for Pritchard, Apr 19 for Ighodaro and McDaniels), rightly, since each has years left; and the signings after Nov 11 (Porter Jr., Vincent, Thomas, Peterson, Wesley). For those five "Works after the season" is WRONG: Art. VII 8(c) bars trading a player after the deadline in what is, or could be by an option, the last season of his contract, and neither engine has it (spec 7.8). Vincent and Wesley cannot be traded on these deals at all; Porter Jr., Thomas and Peterson only once their 2027-28 team options are exercised | engine rule, Hoops Rumors 2026-12-18, CBA Art. VII 8(c) |
| 2027-02-10 | the day before the deadline: Porter Jr., Mann, Murphy III and Poole (traded 2026-12-11) and Gordon, Nnaji, Hachimura, Jones Jr. and Dunn (traded 2026-12-16, the last day that counts) can be combined again under the carve-out | engine rule, Hoops Rumors |
| 2027-02-11 | trade deadline, 3:00 pm ET. `cba_config_2026_27.json` carries it as `trade_deadline`: the aggregation carve-out counts back from it, and from the next day no team can trade (TRADE_WINDOW, both engines since 2026-12-15; the page reads a trade held up only by waits as "Works after the season") | reported: Hoops Rumors 2026-12-11, twice (the Nets-Pelicans trade and its trade-eligibility list); the time, Hoops Rumors 2026-08-05 |
| 2027-04-11 | the regular season's last day, the last day of the closed window | reported: Hoops Rumors 2026-08-13 and 2026-10-22 |
| 2027-04-12 | `trading_reopens`: a team whose season is over can trade again, the rest as they are eliminated (Hoops Rumors' 2026 deadline primer; the Desmond Bane trade went official 2025-06-15, during those Finals). Until the Finals end every trade carries the note TRADE_AFTER_SEASON: nothing here knows who is still playing | rule: Hoops Rumors 2026-02-05, 2020-07-02, 2019-06-13 |
| 2027 Finals | when the NBA announces the schedule (2026's came on 2026-01-20), set `finals_last_day` to the possible Game 7 so the note stops with the Finals; until then it runs to June 30. A config-only edit: no vector or test sits on a day it moves (they use May 15 for "inside the playoffs", and June 30 only on a copy with the key null; a June 30 vector once put the page's parity banner in front of every visitor on this edit, review 2026-12-16). Run tests/test_trade_window.py, tests/test_trade_vectors_js.py and tests/test_trade_machine_summary.py after it | to do |
| 2027-03-01 | waived after this and a player is playoff-ineligible | reported, and it is why Cam Thomas could not play in 2026 |
| 2027-06-30 | cap year ends, so a 2026-27 dead-money charge expires. This is exactly how Cameron Thomas's $845K ended up wrongly sitting in a 2026-27 file | CBA |
| 2027-07-01 | free agency opens, and the 2027 class becomes live | CBA |

## Ship a BOARD_REV copy for the season that just finished

**This is a step, not a note.** The moment `SEASONS[0]` moves on, the season
that just ended stops resolving through `_rev_path` and starts resolving to the
plain `raw_<season>_<FORMULA_VERSION>.parquet`. Render's `/data` disk seeds a
file only when its NAME is missing, and by then it already holds a copy that
**Render built itself**, mid-season, with whatever salary coverage it could
reach from there. That copy wins forever and no re-commit can displace it.

That is not hypothetical. On 2026-11-07 the live 2025-26 board served **347
players against the repo's 379**, and no committed version of the file has ever
said 347. Nothing on the site could show it either, because a player the board
cannot price is simply absent rather than blank; it surfaced only when Splits
View joined an artifact built on this machine onto that board.

So, at rollover, for the season that just finished, the copy is a REBUILD,
made after the two Basketball-Reference records below exist (its rounds and
its teams feed the build): `scripts/rebuild_history.py` builds both boards
through `utils._build_raw_live` and writes them under the `BOARD_REV` name.

```bash
# AFTER the flip, when the season just finished is SEASONS[1] (both scripts
# refuse the season the site scores):
/opt/anaconda3/bin/python3 -u scripts/build_playoff_rounds.py --seasons <season>
/opt/anaconda3/bin/python3 -u scripts/check_season_teams.py --seasons <season> --write   # read the list
/opt/anaconda3/bin/python3 -u scripts/rebuild_history.py --seasons <season> --new-boards   # read its compare
/opt/anaconda3/bin/python3 scripts/check_cache_seeding.py  # must list both copies as ok
```

There is no plain `raw_<season>_v7.parquet` to copy: a live season's boards
carry DATA_REV names (`raw_<season>_v7_r<N>.parquet`). If a copy is ever
needed instead of the rebuild, take the last DATA_REV board and compare its
row count with the site's before committing it.

Bump `utils.BOARD_REV` instead if a season already has a copy under the current
revision that is itself wrong. `check_cache_seeding.py` checks every `raw_*_<BOARD_REV>.parquet`
is tracked, because a copy written and not committed is the same bug under a
new name.

`BOARD_REV` is `b3` since 2026-12-11. `b2` was `scripts/rebuild_history.py`
rebuilding every finished season from 1996-97 that had dropped players for want
of a salary, with 2025-26's `b1` carried forward; `b3` is every playoff board
rebuilt with its round credit and the regular boards whose teams
`data/season_team_corrections.csv` corrects, every other board carried forward
from `b2`. Bumping orphans every copy under the old
revision, so a season that has one needs a copy under the new revision too, or
it falls back to its plain file; the script's `carry_forward` does that, and
`tests/test_history_and_availability.py` checks it. At the next rollover, a
`b3` copy of the season just finished is the step above.

## Build the finished season's Basketball-Reference table (v4)

While a season is live its Basketball-Reference per-game table is the v3 file
the nightly keeps (`cache/bref_stats_v3_<season>.parquet`, one row per name,
Basketball-Reference's spellings and team codes, which the provisional box
scores expect). Once it is finished, `utils.bref_stats_path` asks for
`bref_stats_v4_<season>.parquet` (one row per player, the feed's ids, spellings
and team codes). Readers fall back to the v3 file until it exists, but build it
and commit it at the flip, for the regular season and, once played, the
postseason:

```bash
/opt/anaconda3/bin/python3 -u scripts/build_bref_box_scores.py --seasons <season>
/opt/anaconda3/bin/python3 scripts/check_cache_seeding.py   # wants it whenever the feed is not committed
```

## Record the finished postseason's rounds, and check the season's teams

The two records the rebuild above reads. Both scripts refuse the season the
site scores, so they run after the flip, and the rebuild after them.

The postseason's rounds. A playoff board's availability is round x engagement:
a team's deepest round over four, times a player's share of his team's games.
While the postseason is live, `utils.fetch_playoff_rounds` reads Basketball-
Reference's summary page and keeps it for 12 hours (and keeps the saved copy
when a refresh fails); once recorded here it is read from
`data/playoff_rounds.json` and never fetched. Until 2026-12-11 the reader
looked for headings the page had stopped printing, so no playoff board from
1973-74 to 2025-26 ever got its round credit. The script also records each
team's playoff games from the series results, which tests hold every playoff
board to (a feed saved mid-series shows up as an iron man short of them: the
2025-26 feed was saved between Finals Games 1 and 2). It refuses a season
whose field does not add up (two teams at round 4, two at 3, four at 2, eight
at 1):

```bash
/opt/anaconda3/bin/python3 -u scripts/build_playoff_rounds.py --seasons <season>
```

The season's teams. The league feed gives a player the team he is on when it
is DOWNLOADED, so a season fetched after the June trades and July signings puts
the players who moved on teams they never played for that season: 2024-25 had
Desmond Bane at Orlando from a June 2025 trade, and 80 player-seasons from
1996-97 to 2025-26 needed correcting. `scripts/check_season_teams.py` writes
those to `data/season_team_corrections.csv` (the team becomes his playoff team
if he played in the postseason, else the last team Basketball-Reference's
per-game table lists). It does not correct a feed team he DID play for: that
table lists each team once, in the order of his first stint, so a player who
went back to an earlier team (Greg Monroe's 2021-22 Minnesota) cannot be told
from one who left it. `utils._build_raw_live` applies the file to a finished
season after its salaries and before the playoff availability reads the team.

```bash
/opt/anaconda3/bin/python3 -u scripts/check_season_teams.py --seasons <season> --write
```

## Compile the contract-years CSV before the flip, or Next $ goes blank

**Also a step, not a note**, and it has already cost a week of production.

The Next $ column cannot be derived live during a season. `fetch_next_year_contracts`
calls `fetch_salaries(espn_year + 1)`, and ESPN only publishes a season's
salaries once that season has begun, so for eleven months of the year that call
returns zero rows and the sanity gate hands back a 4-entry dict. The committed
artifact is the only real source.

On 2026-10-20 the season flipped, the code began asking for
`next_contracts_2027_v7.pkl`, which had never been built, and **all 372 players
showed the gray dash for a week**. Nothing logged, because the legend defines
that dash as "UFA": an empty column and a league of free agents are the same
bytes.

Since 2026-11-13 `scripts/build_next_contracts.py` runs as **step 3c of the
nightly**, deliberately BEFORE the step-4 checks rather than after them (step 4
fails on a stale rebuild stamp, so a builder downstream of that gate could never
clear it and the nightly would roll back every night forever), so the artifact rebuilds itself every night and no longer depends on
anyone remembering. Its season literals are derived from `SEASONS[0]`, so the
code needs no edit at a rollover. What it still needs is its two **data** files,
and those are hand-compiled:

```
data/contract_years_<new SEASONS[0]>.csv              e.g. contract_years_2027_28.csv
data/next_contract_supplement_<the season after>.csv  e.g. next_contract_supplement_2028_29.csv
```

The CSV supplies the option TYPE, which Spotrac's yearly cell does not carry.
Without it the builder **refuses outright** rather than falling back to the
previous season's file, because the quiet failure here would be every team
option and player option rendering as plain guaranteed money: a different
contract than the one the player actually has.

`scripts/check_next_contracts.py` fails when the artifact's sidecar stamp is
missing, older than seven days, or describes the wrong season, so a rollover
that forgets this is loud on the first nightly instead of silent for a week.
Verify with:

```bash
/opt/anaconda3/bin/python3 scripts/build_next_contracts.py            # dry run, read the report
/opt/anaconda3/bin/python3 scripts/build_next_contracts.py --write    # the check needs the stamp
/opt/anaconda3/bin/python3 scripts/check_next_contracts.py            # must PASS
/opt/anaconda3/bin/python3 scripts/check_next_contracts.py --selftest
```

The `--write` is not optional in that recipe: the check fails without a stamp,
and only `--write` produces one.

## Known gaps, carried forward

- `fetch_monthly_scores` still blocks: it has no disk cache to serve, so it
  cannot use the serve-then-refresh pattern the other fetchers use. It mattered
  less in the offseason because the numbers were static. It matters more now.
- A full 30-team dead-money reconciliation against Spotrac. The 2026-10-19 round
  did the six teams it touched and found two bad rows in them.
- `python3` on this machine resolves to Xcode's interpreter, which has no numpy.
  Use `/opt/anaconda3/bin/python3` for anything importing `utils`.
