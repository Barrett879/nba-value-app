"""master_roster as the last salary source, and the player it was written for.

Written 2026-11-28. Barrett asked why Gabe Vincent read "ATL, $11.5M" on a
board that also knew he had played a game for Sacramento.

The answer was not the one the repo already had written down. data/
team_corrections.csv carried a comment calling him "a coverage bug" -- missing
from the 481-row current frame -- and said an override there would hide it.
The first half was right and the second half was the wrong diagnosis: he was
not missing from the stats feed at all. cache/league_stats_2026_27.parquet has
him at SAC, 1 GP, 3.2 MPG. He was missing from the BOARD, and the line that
removed him is

    stats = stats.dropna(subset=["salary"])

in _build_raw_live. He signed with Sacramento on 2026-11-23. ESPN's salary feed
did not have him, Spotrac answers 403 to this host, hoopshype is off limits by
robots.txt, and the two-way scale does not reach a standard contract, so he had
no salary and a player with no salary is deleted rather than shown. The blended
board then fell back to his 2025-26 row, which is where ATL and $11.5M came
from: not a wrong team on a right row, a right team on a row that was gone.

Two other players were in the same state on the same day, and they are useful
precisely because the fix treats them differently:

  Jonas Aidoo (UTA, 1 GP) needed nothing. He is a two-way, and master_roster
  gained his row at 12:19 today while the live board was built at 03:06, so the
  two-way scale that already existed covers him on the next rebuild. A fix that
  claimed him would have been claiming credit for a clock.

  Lawson Lovering (MEM, 3 GP, and 20 minutes on 2026-11-27) is STILL dropped
  after this change, on purpose. master_roster calls him an unsigned free agent
  at 0, so there is no figure to fill with, and filling 0 would publish a man
  on a $0 contract. (Settled 2026-12-10: his MEM deal was a 10-day hardship
  contract that ended 2026-12-07, so that row is right again and dropping him
  is the intended outcome for an ended contract.)

So the rule these tests pin: master_roster fills a BLANK salary and never
overwrites one, for the current season only, from standard and two_way rows
that carry a figure. Its figures are roster-grade -- 65 of the 424 board rows
it also names agree to the dollar, 401 agree within 1%, 12 are over 5% out --
which is why "never overwrites" is the load-bearing half. The worst it can do
is price a player approximately instead of deleting him.
"""
from __future__ import annotations
import csv
import logging
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

logging.disable(logging.WARNING)
from utils import (NameIndex, SEASONS, TWO_WAY_SALARY,  # noqa: E402
                   _fill_salaries_from_roster, _roster_salary_rows, normalize,
                   roster_salaries, two_way_players)
logging.disable(logging.NOTSET)

MASTER = ROOT / "data" / "master_roster.csv"
UTILS = (ROOT / "utils.py").read_text(encoding="utf-8")
FEED = ROOT / "cache" / "league_stats_2026_27.parquet"
ESPN = ROOT / "cache" / "espn_salaries_v1_2027.parquet"


def _index():
    ni = NameIndex()
    for n, v in roster_salaries():
        ni.add(n, v)
    return ni


def _master_rows():
    with open(MASTER, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(
            l for l in fh if l.strip() and not l.lstrip().startswith("#")))


# ── the shape of what it returns ──────────────────────────────────────────────

def test_every_figure_is_dollars_not_millions():
    """salary_M is in millions; the board's salary column is in dollars. A
    missed multiply prices the whole league at under two dollars."""
    rows = roster_salaries()
    assert rows, "roster_salaries is empty: master_roster unreadable?"
    assert all(v > 0 for _, v in rows), "a non-positive figure got through"
    assert min(v for _, v in rows) >= 100_000, (
        "smallest figure looks like millions, not dollars: "
        f"{min(rows, key=lambda p: p[1])}")
    assert max(v for _, v in rows) <= 100_000_000, "figure too large for a salary"


def test_millions_become_dollars_to_the_cent():
    """1.970799 -> 1,970,799 and not 1,970,798 or 1,970,800."""
    assert _index().get("Gabe Vincent") == pytest.approx(1_970_799, abs=0.5)


# ── which rows are allowed to price anyone ────────────────────────────────────

def test_a_free_agent_row_never_prices_anyone(tmp_path):
    """A free_agent row's team is the rights holder, and a figure on one is
    that team's money, not a wage anyone is being paid.

    The fixture has to CARRY a figure. Every free_agent row in the live file
    sits at 0 today (118 rows, 0 priced), so testing against the live file
    passes whether the kind filter exists or not -- the `m > 0` filter is doing
    the work. Deleting the kind filter then went undetected in mutation
    testing. This isolates it.
    """
    fp = tmp_path / "m.csv"
    fp.write_text("asof,team,player,salary_M,kind,pos,notes\n"
                  "2026-11-28,TOR,Rights Holder,12.5,free_agent,PG,x\n"
                  "2026-11-28,SAC,On A Roster,2.5,standard,PG,x\n")
    assert _roster_salary_rows(fp) == (("On A Roster", 2_500_000.0),)

    # and the live file, as the standing invariant
    priced = {normalize(n) for n, _ in roster_salaries()}
    fa = {normalize((r.get("player") or "").strip()) for r in _master_rows()
          if (r.get("kind") or "").strip() == "free_agent"}
    assert fa, "no free_agent rows found: the invariant is vacuous"
    assert not (fa & priced), f"free_agent rows priced players: {sorted(fa & priced)}"


def test_a_zero_figure_is_not_a_price():
    """Most two_way rows sit at 0. Treating 0 as a salary would publish a man
    on a $0 contract AND defeat dropna, which is the only thing that still
    makes a missing player visible."""
    zeros = [(r.get("player") or "").strip() for r in _master_rows()
             if (r.get("salary_M") or "").strip() in ("0", "0.0", "")]
    assert zeros, "no zero-salary rows found: the filter is untested"
    priced = {normalize(n) for n, _ in roster_salaries()}
    assert not ({normalize(z) for z in zeros} & priced)
    # Jonas Aidoo is the live instance, and the two-way scale is his answer.
    assert _index().get("Jonas Aidoo") is None


def test_a_blank_line_above_the_header_is_harmless_here(tmp_path):
    """NOT the team_corrections failure, and the difference is the point.

    A blank line above a CSV header makes csv.DictReader take the BLANK as the
    header: every field name becomes empty and the real header arrives as a
    data row. That is what made check_roster_invariants report PASS over zero
    rows. This parse cannot hit it, because its generator drops blank lines
    before the reader sees them -- the same `if l.strip()` the four
    grandfathered readers of data/team_corrections.csv do NOT have.

    Asserted as immunity rather than as a guard, because asserting the failure
    is how a test ends up describing a bug its subject does not have. The first
    version of this test did exactly that and failed.
    """
    good = tmp_path / "good.csv"
    good.write_text("asof,team,player,salary_M,kind,pos,notes\n"
                    "2026-11-28,SAC,Gabe Vincent,1.970799,standard,PG/SG,x\n")
    expected = (("Gabe Vincent", 1_970_799.0),)
    assert _roster_salary_rows(good) == expected

    blanked = tmp_path / "blanked.csv"
    blanked.write_bytes(b"\n" + good.read_bytes())
    assert _roster_salary_rows(blanked) == expected, (
        "blank-line filtering regressed: a blank line now shifts the header")


def test_a_header_shaped_row_prices_nobody(tmp_path):
    """What the `player == "player"` guard is for, isolated.

    A plain doubled header is caught by the kind filter instead ("kind" is not
    standard), so that fixture passes with the guard deleted and mutation
    testing proved it. The row below is the one where only the guard can help:
    a header-shaped player field on an otherwise well-formed row, which is what
    a column shift or a re-pasted header looks like once the other fields line
    up again.
    """
    fp = tmp_path / "m.csv"
    fp.write_text("asof,team,player,salary_M,kind,pos,notes\n"
                  "2026-11-28,SAC,player,1.5,standard,PG,x\n"
                  "2026-11-28,SAC,Real Person,1.5,standard,PG,x\n")
    assert _roster_salary_rows(fp) == (("Real Person", 1_500_000.0),)


def test_an_unparseable_figure_is_skipped_not_zeroed(tmp_path):
    fp = tmp_path / "m.csv"
    fp.write_text("asof,team,player,salary_M,kind,pos,notes\n"
                  "2026-11-28,SAC,Bad Row,n/a,standard,PG,x\n"
                  "2026-11-28,SAC,Good Row,2.5,standard,PG,x\n")
    assert _roster_salary_rows(fp) == (("Good Row", 2_500_000.0),)


# ── the hard safety property, through the production call ────────────────────
# These call _fill_salaries_from_roster itself. An earlier draft replayed the
# join inside the test instead, which would have passed a call site rewritten
# to overwrite every row.

DROPPED = ("Gabe Vincent", "Jonas Aidoo", "Lawson Lovering")
SENTINEL = 12_345.0


def _feed_with_sentinels():
    """The real 2026-27 feed, every row priced but the three the board lost."""
    stats = pd.read_parquet(FEED)[["PLAYER_NAME"]].copy()
    stats["salary"] = np.nan
    stats.loc[~stats["PLAYER_NAME"].isin(DROPPED), "salary"] = SENTINEL
    assert int(stats["salary"].isna().sum()) == len(DROPPED), (
        "the feed moved: one of the three is no longer in it")
    return stats


def test_the_fill_never_overwrites_a_priced_row():
    """The whole reason a roster-grade source is safe here."""
    stats = _fill_salaries_from_roster(_feed_with_sentinels(), SEASONS[0])
    priced = stats[stats["PLAYER_NAME"].isin(DROPPED) == False]["salary"]  # noqa: E712
    assert (priced == SENTINEL).all(), (
        f"{int((priced != SENTINEL).sum())} priced rows were overwritten")


def test_the_fill_rescues_gabe_vincent_at_the_verified_figure():
    stats = _fill_salaries_from_roster(_feed_with_sentinels(), SEASONS[0])
    row = stats[stats["PLAYER_NAME"] == "Gabe Vincent"]
    assert len(row) == 1
    assert float(row["salary"].iloc[0]) == pytest.approx(1_970_799, abs=0.5)
    survived = set(stats.dropna(subset=["salary"])["PLAYER_NAME"])
    assert "Gabe Vincent" in survived


def test_the_fill_is_gated_to_the_season_master_roster_describes():
    """master_roster is a snapshot of TODAY. Ungated this pays every 2019-20
    player this year's money, and build_all_seasons_combined walks every
    season through the same code."""
    before = _feed_with_sentinels()
    after = _fill_salaries_from_roster(before.copy(), "2019-20")
    assert after["salary"].isna().sum() == len(DROPPED), (
        "a historical season was priced from today's roster file")
    assert _fill_salaries_from_roster(before.copy(), SEASONS[0])["salary"].isna().sum() \
        < len(DROPPED), "control failed: the current season was not filled either"


def test_dropna_still_deletes_a_player_nothing_can_price():
    """Absence must stay visible. Lawson Lovering has games in the feed and no
    figure anywhere, and must come out the far side still missing rather than
    quietly priced at 0. His only deal this season, a 10-day hardship contract
    with MEM, ended 2026-12-07 (settled 2026-12-10), so an unsigned free agent
    at 0 is what he is."""
    feed = pd.read_parquet(FEED)
    assert (feed["PLAYER_NAME"].astype(str) == "Lawson Lovering").any(), (
        "control failed: he is not in the feed, so this proves nothing")
    stats = _fill_salaries_from_roster(_feed_with_sentinels(), SEASONS[0])
    survived = set(stats.dropna(subset=["salary"])["PLAYER_NAME"])
    assert "Lawson Lovering" not in survived
    assert "Jonas Aidoo" not in survived, (
        "Aidoo was priced here; the two-way scale ahead of this is his answer")


def test_the_fill_names_who_it_priced(caplog):
    """A roster-grade figure standing in for a salary feed must not be
    invisible: the log line names the player and the figure, not a count."""
    with caplog.at_level(logging.INFO, logger="hoopsvalue"):
        _fill_salaries_from_roster(_feed_with_sentinels(), SEASONS[0])
    msgs = [r.getMessage() for r in caplog.records
            if "master_roster priced" in r.getMessage()]
    assert msgs, "the fill priced someone and said nothing"
    assert "Gabe Vincent" in msgs[0] and "1,970,799" in msgs[0], msgs[0]
    assert "ROSTER-GRADE" in msgs[0], "the log does not flag the figure's grade"


def test_a_frame_with_no_blanks_is_returned_untouched():
    stats = pd.DataFrame({"PLAYER_NAME": ["Gabe Vincent"], "salary": [9.0]})
    assert _fill_salaries_from_roster(stats, SEASONS[0])["salary"].iloc[0] == 9.0


# ── the bug, pinned end to end ────────────────────────────────────────────────

def test_gabe_vincent_was_in_the_feed_and_unpriced():
    """The actual regression: the stats feed had him, no salary feed did."""
    feed = pd.read_parquet(FEED)
    row = feed[feed["PLAYER_NAME"].astype(str).str.strip() == "Gabe Vincent"]
    assert len(row) == 1, "Gabe Vincent is not in the current-season stats feed"
    assert str(row["TEAM_ABBREVIATION"].iloc[0]) == "SAC"

    espn = pd.read_parquet(ESPN)
    lk = {normalize(str(n)) for n in espn["name"]}
    assert normalize("Domantas Sabonis") in lk, "control failed: ESPN lookup broken"
    assert normalize("Gabe Vincent") not in lk, (
        "ESPN now prices him; this test's premise is stale, not wrong")


# ── ordering, read off the source ─────────────────────────────────────────────

def test_the_two_way_scale_still_gets_first_refusal():
    """A two-way must be priced from the league scale, not from whatever figure
    master_roster happens to carry for him (15 of 89 rows carry one)."""
    tw = UTILS.index("# Two-way deals, last")
    mr = UTILS.index("# master_roster LAST")
    assert tw < mr, "master_roster now runs before the two-way scale"
    ni = NameIndex({n: TWO_WAY_SALARY[SEASONS[0]] for n in two_way_players()})
    assert ni.get("Jonas Aidoo") == TWO_WAY_SALARY[SEASONS[0]]


def test_the_fill_runs_before_the_dropna_that_deletes_the_unpriced():
    fill = UTILS.index("stats = _fill_salaries_from_roster(stats, season)")
    # the live season's drop of the unpriced (a $0 included since 2026-12-11)
    drop = UTILS.index('stats = stats[pd.to_numeric(stats["salary"], errors="coerce").fillna(0) > 0]')
    assert fill < drop, "the fill now runs after the rows it was meant to save"


# ── the current season's hand supplement ─────────────────────────────────────

def test_the_current_season_supplement_agrees_with_master_roster():
    """utils.SALARY_SUPPLEMENT[SEASONS[0]] runs BEFORE the last-board carry, so a
    row there outranks a stale carried figure: Blake Wesley's one-day $14,077
    from his LAC 10-day rode every board through r66 although IND signed him
    2026-12-20. It is a second hand-kept copy of a master_roster salary, so the
    two must agree to the dollar or one of them is wrong."""
    from utils import SALARY_SUPPLEMENT
    ni = _index()
    bad = [(n, v, ni.get(n)) for n, v in SALARY_SUPPLEMENT.get(SEASONS[0], {}).items()
           if ni.get(n) is None or abs(float(ni.get(n)) - float(v)) > 0.5]
    assert not bad, f"supplement rows master_roster does not price the same: {bad}"


def test_the_supplement_runs_before_the_last_board_carry():
    sup = UTILS.index("supplement = SALARY_SUPPLEMENT.get(season, {})")
    carry = UTILS.index("_last_known_salaries(season, playoffs)")
    assert sup < carry, "the last-board carry now outranks the hand supplement"
