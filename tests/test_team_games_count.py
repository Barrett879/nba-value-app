"""A team's games come from the stat frame's own source, not its busiest player.

Until 2026-12-22 every reader worked out a team's games from its players: the
most games any one of them had played. That is the team's count only while
somebody has played every game. The provisional merge
(utils._provisional_blocks_in_feed) settled the gap that day by the other team
in the same game, but a game between two teams that BOTH lack an every-game
player could still be folded in twice, and by spring most teams lack one.

Now each frame carries TEAM_GP, written by the code that fetched it:
  * the NBA feed: the stats site's team totals, read just before and just
    after the player table and kept only when the two reads agree
    (utils._attach_team_gp);
  * Basketball-Reference: games started over five, off the same page
    (utils._bref_team_games). Five men start every game.
utils.feed_team_games is the one reader, and a team with TEAM_GP is decided
by TEAM_GP: its own, or the other team's when both have one. Nothing read off
players overrules it, because the NBA feed files some players under a team
they have not played for yet, with their old team's games (Zeke Nnaji under
LAC, 2026-12-22). Where a frame has no TEAM_GP, the floor read off players
leaves out the NBA feed's traded players, whose games for two teams once read
a team HIGH (Buddy Hield, 84 for PHI in 2023-24). Render, which cannot reach
the stats site, never asks it for the totals.

Every test plants its own frames, except the three real-feed tests, which run
on the feeds of 2026-12-22 frozen under tests/fixtures.
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import utils  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "provisional_2026_12_21"
SEASON = "2026-27"
STAT_COLS = [c for c, _ in utils._PROV_COLS]
TEAM_IDS = {"CLE": 1610612739, "IND": 1610612754, "NYK": 1610612752,
            "PHI": 1610612755, "BOS": 1610612738}


def _feed(players, team_gp=None):
    """players: [(name, team, gp)] or [(name, team, gp, team_count, w, l)].
    team_gp: {team: games} written as TEAM_GP, as a fetcher would."""
    rows = []
    for i, p in enumerate(players, 1):
        r = {"PLAYER_ID": i, "PLAYER_NAME": p[0], "TEAM_ABBREVIATION": p[1],
             "TEAM_ID": TEAM_IDS.get(p[1], 0), "GP": p[2]}
        if len(p) > 3:
            r.update({"TEAM_COUNT": p[3], "W": p[4], "L": p[5]})
        rows.append(r)
    f = pd.DataFrame(rows)
    for c in STAT_COLS:
        f[c] = 10.0
    if team_gp is not None:
        f[utils.TEAM_GP_COL] = f["TEAM_ABBREVIATION"].map(team_gp)
    return f


def _block(date, team, opp, gp_after, players):
    base = {"season": SEASON, "game_date": date, "team": team, "opponent": opp,
            "team_gp_after": str(gp_after), "source": "ESPN box score API"}
    stats = {"min": "30", "pts": "20", "fga": "15", "fta": "4", "reb": "8",
             "ast": "5", "tov": "2", "stl": "1", "blk": "1", "oreb": "2",
             "dreb": "6", "pf": "3"}
    rows = [{**base, "player": p, **stats} for p in players]
    rows.append({**base, "player": "TEAM", **{k: "0" for k in stats}})
    return rows


def _game(date, a, b, gp_a, gp_b, players_a, players_b):
    return _block(date, a, b, gp_a, players_a) + _block(date, b, a, gp_b, players_b)


def _settled(feed, rows):
    by_team = {}
    for r in rows:
        by_team.setdefault((r["team"], r["game_date"]), []).append(r)
    return utils._provisional_blocks_in_feed(feed, by_team)


def _merge(monkeypatch, feed, rows):
    monkeypatch.setattr(utils, "_provisional_rows", lambda season: tuple(rows))
    return utils._merge_provisional_box_scores(feed.copy(), SEASON)


def _gp(frame):
    return dict(zip(frame["PLAYER_NAME"], frame["GP"]))


# ── the one reader ──────────────────────────────────────────────────────────

def test_a_team_figure_is_the_count():
    feed = _feed([("Cle Star", "CLE", 29), ("Cle Bench", "CLE", 27),
                  ("Nyk Iron", "NYK", 29)], team_gp={"CLE": 30, "NYK": 29})
    assert utils.feed_team_games(feed) == {"CLE": (30, True), "NYK": (29, True)}


def test_without_a_team_figure_the_count_is_the_players_floor():
    feed = _feed([("Cle Star", "CLE", 29), ("Cle Bench", "CLE", 27)])
    assert utils.feed_team_games(feed) == {"CLE": (29, False)}


def test_a_player_above_the_team_figure_never_overrules_it():
    """The NBA feed files a player under a team he has not played for yet,
    with his old team's games: Zeke Nnaji under the Clippers on 2026-12-22,
    7 of Denver's games. Such a row can sit above his new team's count, and
    proves nothing about it. A first version let it discard the team's
    figure."""
    feed = _feed([("Lac Star", "LAC", 27, 1, 5, 22), ("Not Yet", "LAC", 29, 1, 20, 9)],
                 team_gp={"LAC": 28})
    assert utils.feed_team_games(feed) == {"LAC": (28, True)}


def test_two_figures_for_one_team_are_not_a_count():
    feed = _feed([("Cle Star", "CLE", 29), ("Cle Bench", "CLE", 27)])
    feed[utils.TEAM_GP_COL] = [30, 31]
    assert utils.feed_team_games(feed) == {"CLE": (29, False)}


def test_a_traded_player_never_lifts_his_new_teams_floor():
    """The NBA feed files a traded player under his new team with his games
    for both. Philadelphia has played 29; his 31 must not read as its count."""
    feed = _feed([("Traded In", "PHI", 31, 2, 20, 11), ("Phi Star", "PHI", 28, 1, 18, 10)])
    assert utils.feed_team_games(feed) == {"PHI": (28, False)}


def test_the_floor_never_adds_wins_to_losses():
    """A player filed under Sacramento before playing for it carries San
    Antonio's 9-1. Added to a Sacramento player's 19 losses, the most wins
    plus the most losses would read 28 games for a team whose busiest player
    has 24: one team's wins on another team's losses (review, 2026-12-22)."""
    feed = _feed([("Sac Star", "SAC", 24, 1, 5, 19), ("Not Yet", "SAC", 10, 1, 9, 1)])
    assert utils.feed_team_games(feed) == {"SAC": (24, False)}


def test_a_combined_code_is_not_a_team():
    feed = _feed([("Two Teams", "2TM", 30), ("Cle Star", "CLE", 29)],
                 team_gp={"CLE": 30})
    assert utils.feed_team_games(feed) == {"CLE": (30, True)}


# ── the merge ───────────────────────────────────────────────────────────────

def test_two_teams_without_an_every_game_player_no_longer_double_count(monkeypatch):
    """The case the 2026-12-22 fix could not settle: Cleveland and Indiana
    both lack an every-game player, so off players alone neither side shows
    the game. Their source's own counts do."""
    players = [("Cle Star", "CLE", 29), ("Ind Star", "IND", 28)]
    rows = _game("2026-12-21", "CLE", "IND", 30, 29, ["Cle Star"], ["Ind Star"])
    assert _settled(_feed(players), rows) == {}                  # the old limit
    feed = _feed(players, team_gp={"CLE": 30, "IND": 29})
    assert _settled(feed, rows) == {("CLE", "2026-12-21"): "own",
                                    ("IND", "2026-12-21"): "own"}
    out = _merge(monkeypatch, feed, rows)
    assert _gp(out) == {"Cle Star": 29, "Ind Star": 28}
    for c in STAT_COLS:
        assert (out[c] == 10.0).all(), c


def test_a_game_the_source_lacks_still_folds_in(monkeypatch):
    feed = _feed([("Cle Star", "CLE", 29), ("Ind Star", "IND", 28)],
                 team_gp={"CLE": 29, "IND": 28})
    rows = _game("2026-12-21", "CLE", "IND", 30, 29, ["Cle Star"], ["Ind Star"])
    assert _settled(feed, rows) == {}
    assert _gp(_merge(monkeypatch, feed, rows)) == {"Cle Star": 30, "Ind Star": 29}


def test_a_traded_players_games_no_longer_hide_an_unpublished_game(monkeypatch):
    """Philadelphia has 29 games published and the 30th is not. Its busiest
    row is a traded player at 31, for two teams. Read as Philadelphia's count
    it settled game 30 as published, and Boston's side of the same game by
    "opponent": both teams a game short. Left out of the floor, the game
    folds in for both."""
    feed = _feed([("Traded In", "PHI", 31, 2, 20, 11), ("Phi Star", "PHI", 29, 1, 19, 10),
                  ("Bos Iron", "BOS", 29, 1, 21, 8)])
    rows = _game("2026-12-21", "PHI", "BOS", 30, 30, ["Traded In", "Phi Star"], ["Bos Iron"])
    assert _settled(feed, rows) == {}
    old = feed.drop(columns=["TEAM_COUNT", "W", "L"])           # what the reader used to see
    assert _settled(old, rows) == {("PHI", "2026-12-21"): "own",
                                   ("BOS", "2026-12-21"): "opponent"}
    assert _gp(_merge(monkeypatch, feed, rows)) == {"Traded In": 32, "Phi Star": 30,
                                                    "Bos Iron": 30}


def test_a_misfiled_player_cannot_hide_an_unpublished_game(monkeypatch):
    """Sacramento has 28 games published and game 29 is not. A player filed
    under it before playing for it shows 33 games, all San Antonio's. The
    team's own count decides, so the game folds in for both teams."""
    feed = _feed([("Sac Star", "SAC", 28, 1, 6, 22), ("Not Yet", "SAC", 33, 1, 25, 8),
                  ("Lac Star", "LAC", 28, 1, 5, 23)], team_gp={"SAC": 28, "LAC": 28})
    rows = _game("2026-12-22", "SAC", "LAC", 29, 29, ["Sac Star"], ["Lac Star"])
    assert _settled(feed, rows) == {}
    assert _gp(_merge(monkeypatch, feed, rows)) == {"Sac Star": 29, "Not Yet": 33,
                                                    "Lac Star": 29}


def test_a_team_with_its_own_count_is_not_overruled_by_its_opponent(monkeypatch):
    """Los Angeles has its count (28: game 29 unpublished); Sacramento has
    none, and a misfiled player reads its floor at 33. Sacramento's own block
    settles on that, the documented limit of a frame without TEAM_GP. But
    the opponent rule may not carry it across: Los Angeles's game 29 folds
    in."""
    feed = _feed([("Sac Star", "SAC", 28, 1, 6, 22), ("Not Yet", "SAC", 33, 1, 25, 8),
                  ("Lac Star", "LAC", 28, 1, 5, 23)], team_gp={"LAC": 28})
    rows = _game("2026-12-22", "SAC", "LAC", 29, 29, ["Sac Star"], ["Lac Star"])
    assert _settled(feed, rows) == {("SAC", "2026-12-22"): "own"}
    assert _gp(_merge(monkeypatch, feed, rows))["Lac Star"] == 29


def test_two_teams_with_their_own_counts_settle_each_other(monkeypatch):
    """Both teams carry TEAM_GP from one snapshot and the game is published,
    but ESPN numbered Phoenix's side one high. Los Angeles's count shows the
    game, so it is settled for both. The first version let Phoenix's block
    fold in: a published game counted twice (review, 2026-12-23)."""
    feed = _feed([("Phx Iron", "PHX", 29), ("Lal Iron", "LAL", 29)],
                 team_gp={"PHX": 29, "LAL": 29})
    rows = _game("2026-12-22", "PHX", "LAL", 30, 29, ["Phx Iron"], ["Lal Iron"])
    assert _settled(feed, rows) == {("LAL", "2026-12-22"): "own",
                                    ("PHX", "2026-12-22"): "opponent"}
    assert _gp(_merge(monkeypatch, feed, rows)) == {"Phx Iron": 29, "Lal Iron": 29}


def test_two_teams_with_their_own_counts_still_fold_an_unpublished_game(monkeypatch):
    """The same two counts with the game not yet published, and ESPN numbering
    Los Angeles's side one high: neither count shows the game, so it folds in
    for both."""
    feed = _feed([("Phx Iron", "PHX", 29), ("Lal Iron", "LAL", 29)],
                 team_gp={"PHX": 29, "LAL": 29})
    rows = _game("2026-12-22", "PHX", "LAL", 30, 31, ["Phx Iron"], ["Lal Iron"])
    assert _settled(feed, rows) == {}
    assert _gp(_merge(monkeypatch, feed, rows)) == {"Phx Iron": 30, "Lal Iron": 30}


def test_an_exact_count_settles_only_the_game_both_blocks_name():
    """Phoenix's block names Los Angeles, but Los Angeles's block for that
    date names another opponent: the rows disagree about the game, so Los
    Angeles's count settles nothing for Phoenix."""
    feed = _feed([("Phx Iron", "PHX", 29), ("Lal Iron", "LAL", 29)],
                 team_gp={"PHX": 29, "LAL": 29})
    rows = (_block("2026-12-22", "PHX", "LAL", 30, ["Phx Iron"])
            + _block("2026-12-22", "LAL", "DEN", 29, ["Lal Iron"]))
    assert _settled(feed, rows) == {("LAL", "2026-12-22"): "own"}


def test_totals_newer_than_the_player_table_hide_the_game(monkeypatch):
    """Pinned, the documented limit (utils._attach_team_gp): totals a game
    newer than the player table say game 30 is published while every player
    sits at 29. Nothing in the frame tells, so the game settles by each team's
    own count and its players sit a game short until the next fetch. A fix
    that sees it should change this test on purpose."""
    feed = _feed([("Phx Iron", "PHX", 29), ("Lal Iron", "LAL", 29)],
                 team_gp={"PHX": 30, "LAL": 30})
    rows = _game("2026-12-22", "PHX", "LAL", 30, 30, ["Phx Iron"], ["Lal Iron"])
    assert _settled(feed, rows) == {("PHX", "2026-12-22"): "own",
                                    ("LAL", "2026-12-22"): "own"}
    assert _gp(_merge(monkeypatch, feed, rows)) == {"Phx Iron": 29, "Lal Iron": 29}


def test_without_a_team_figure_a_misfiled_player_still_reads_high():
    """Pinned, the fallback's documented limit (utils._team_gp_floor): with no
    TEAM_GP, nothing in the frame tells a misfiled TEAM_COUNT 1 row apart, so
    it lifts his new team up to his old team's count, as it always could."""
    feed = _feed([("Sac Star", "SAC", 28, 1, 6, 22), ("Not Yet", "SAC", 33, 1, 25, 8)])
    assert utils.feed_team_games(feed) == {"SAC": (33, False)}


# ── the availability denominator ───────────────────────────────────────────

def _team_games(monkeypatch, tmp_path, frame, rows=()):
    monkeypatch.setattr(utils, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(utils, "_provisional_rows", lambda season: tuple(rows))
    return utils.team_games_played(SEASON, frame)


def test_the_denominator_is_the_sources_count(monkeypatch, tmp_path):
    """Cleveland has 30 and nobody on it has 30, with no provisional row to
    lift it: only the team figure can say 30."""
    feed = _feed([("Cle Star", "CLE", 29), ("Nyk Iron", "NYK", 29)],
                 team_gp={"CLE": 30, "NYK": 29})
    assert _team_games(monkeypatch, tmp_path, feed) == {"CLE": 30, "NYK": 29}


def test_a_folded_game_lifts_the_denominator(monkeypatch, tmp_path):
    feed = _feed([("Cle Star", "CLE", 29), ("Nyk Iron", "NYK", 29)],
                 team_gp={"CLE": 29, "NYK": 29})
    rows = _game("2026-12-21", "CLE", "NYK", 30, 30, ["Cle Star"], ["Nyk Iron"])
    merged = _merge(monkeypatch, feed, rows)
    assert _team_games(monkeypatch, tmp_path, merged, rows) == {"CLE": 30, "NYK": 30}


def test_a_combined_code_keeps_its_busiest_player(monkeypatch, tmp_path):
    """Unchanged on purpose: a Basketball-Reference 2TM row's denominator was
    the busiest 2TM player before this, and still is."""
    feed = _feed([("Two Teams", "2TM", 31), ("Also Two", "2TM", 20), ("Cle Star", "CLE", 29)],
                 team_gp={"CLE": 30})
    assert _team_games(monkeypatch, tmp_path, feed) == {"2TM": 31, "CLE": 30}


def test_a_traded_players_debut_does_not_lift_his_old_team(monkeypatch, tmp_path):
    """Basketball-Reference still files him under Denver, where he played
    all 27 of its games; his first game for the Clippers is folded in on
    that row. Read off players, Denver's denominator became 28 (review,
    2026-12-22). Its own count keeps it at 27."""
    feed = _feed([("Moved", "DEN", 27), ("Den Star", "DEN", 26), ("Lac Star", "LAC", 28)],
                 team_gp={"DEN": 27, "LAC": 28})
    rows = _block("2026-12-22", "LAC", "DEN", 29, ["Moved", "Lac Star"])
    merged = _merge(monkeypatch, feed, rows)
    assert _gp(merged) == {"Moved": 28, "Den Star": 26, "Lac Star": 29}
    assert _team_games(monkeypatch, tmp_path, merged, rows) == {"DEN": 27, "LAC": 29}


def test_without_a_team_figure_the_denominator_is_unchanged(monkeypatch, tmp_path):
    """Only a team's own count changes the denominator. A team without one
    keeps exactly what it read before TEAM_GP existed: its busiest row, a
    traded player's included."""
    feed = _feed([("Traded In", "PHI", 31, 2, 20, 11), ("Phi Star", "PHI", 29, 1, 19, 10),
                  ("Bos Iron", "BOS", 29, 1, 21, 8)], team_gp={"BOS": 29})
    assert _team_games(monkeypatch, tmp_path, feed) == {"PHI": 31, "BOS": 29}


# ── the NBA feed: attaching the team totals ────────────────────────────────

def _nba_table():
    return _feed([("Cle Star", "CLE", 29, 1, 12, 17), ("Nyk Iron", "NYK", 29, 1, 15, 14)])


def test_agreeing_reads_are_attached_by_team_id():
    reads = {TEAM_IDS["CLE"]: 30, TEAM_IDS["NYK"]: 29}
    out = utils._attach_team_gp(_nba_table(), dict(reads), dict(reads))
    assert dict(zip(out["TEAM_ABBREVIATION"], out[utils.TEAM_GP_COL])) == {"CLE": 30, "NYK": 29}


@pytest.mark.parametrize("before, after", [
    ({1610612739: 30, 1610612752: 29}, {1610612739: 30, 1610612752: 30}),   # a game went final
    (None, {1610612739: 30, 1610612752: 29}),                               # a read failed
    ({1610612739: 30, 1610612752: 29}, None),
    ({}, {}),
])
def test_totals_that_may_not_match_the_table_are_left_off(before, after):
    table = _nba_table()
    out = utils._attach_team_gp(table, before, after)
    assert utils.TEAM_GP_COL not in out.columns
    assert out.equals(table)


def test_a_team_the_totals_miss_is_read_off_its_players_alone():
    out = utils._attach_team_gp(_nba_table(), {TEAM_IDS["CLE"]: 30}, {TEAM_IDS["CLE"]: 30})
    assert utils.feed_team_games(out) == {"CLE": (30, True), "NYK": (29, False)}


def test_one_misfiled_player_does_not_switch_the_totals_off():
    """Read twice alike, the totals are attached even where a player sits
    above his team's total. A first version refused them for all 30 teams
    when one team did, and a player filed under a team he has not played
    for yet (Nnaji, 2026-12-22) does exactly that."""
    table = pd.concat([_nba_table(), _feed([("Not Yet", "CLE", 31, 1, 20, 11)])],
                      ignore_index=True)
    reads = {TEAM_IDS["CLE"]: 30, TEAM_IDS["NYK"]: 29}
    out = utils._attach_team_gp(table, dict(reads), dict(reads))
    assert utils.feed_team_games(out) == {"CLE": (30, True), "NYK": (29, True)}


class _Players:
    """A stand-in for utils.leaguedashplayerstats that records each call."""
    def __init__(self, calls, table):
        self.calls, self.table = calls, table

    def LeagueDashPlayerStats(self, **kw):
        self.calls.append("players")
        table = self.table

        class _R:
            def get_data_frames(self):
                return [table.copy()]
        return _R()


def _live(monkeypatch, season, season_type, reads, kw=None):
    """utils._league_stats_live with both endpoints planted. reads: the
    successive answers of the team totals; kw, if given, collects each team
    read's (season, season type, attempts, timeout). Returns (calls, frame
    written)."""
    calls, written = [], {}
    queue = list(reads)

    def team_reads(s, t, attempts=2, timeout=15):
        calls.append("teams")
        if kw is not None:
            kw.append((s, t, attempts, timeout))
        return queue.pop(0) if queue else None
    monkeypatch.setattr(utils, "_league_team_gp_live", team_reads)
    monkeypatch.setattr(utils, "leaguedashplayerstats", _Players(calls, _nba_table()))
    monkeypatch.setattr(utils, "_atomic_to_parquet",
                        lambda df, path: written.__setitem__("df", df))
    monkeypatch.setattr(utils.time, "sleep", lambda s: None)
    utils._league_stats_live(season, season_type, Path("unused.parquet"))
    return calls, written.get("df")


def test_the_live_regular_season_brackets_the_player_table(monkeypatch):
    reads = {TEAM_IDS["CLE"]: 30, TEAM_IDS["NYK"]: 29}
    calls, df = _live(monkeypatch, utils.SEASONS[0], "Regular Season", [reads, dict(reads)])
    assert calls == ["teams", "players", "teams"]
    assert dict(zip(df["TEAM_ABBREVIATION"], df[utils.TEAM_GP_COL])) == {"CLE": 30, "NYK": 29}


def test_a_failed_first_read_skips_the_second(monkeypatch):
    calls, df = _live(monkeypatch, utils.SEASONS[0], "Regular Season", [None])
    assert calls == ["teams", "players"]
    assert utils.TEAM_GP_COL not in df.columns


@pytest.mark.parametrize("season, season_type", [
    (utils.SEASONS[0], "Playoffs"), (utils.SEASONS[1], "Regular Season")])
def test_no_other_frame_reads_the_team_totals(monkeypatch, season, season_type):
    calls, df = _live(monkeypatch, season, season_type, [{1: 1}, {1: 1}])
    assert calls == ["players"]
    assert utils.TEAM_GP_COL not in df.columns


def test_off_render_the_first_read_gets_its_full_retries(monkeypatch):
    """The first version gave the read before the table one 10 s attempt,
    sized for Render, on every host. Off Render it keeps the reader's own two
    tries at 15 s: on a slow night the count is what the nightly needs most
    (review, 2026-12-23)."""
    kw = []
    reads = {TEAM_IDS["CLE"]: 30, TEAM_IDS["NYK"]: 29}
    _live(monkeypatch, utils.SEASONS[0], "Regular Season", [reads, dict(reads)], kw)
    assert kw == [(utils.SEASONS[0], "Regular Season", 2, 15)] * 2


def test_render_reads_nothing_from_the_stats_site(monkeypatch):
    """Render cannot reach the stats site, and this runs there on visitor
    request paths. A team read only added its timeout (review, 2026-12-23),
    and since 2026-12-24 the player table is not asked for either: its three
    tries cost ~52 s for a frame that never came (Barrett: "fix all of
    those"). Its frames are Basketball-Reference's, which carry starts."""
    monkeypatch.setattr(utils, "_on_render", lambda: True)
    calls, df = _live(monkeypatch, utils.SEASONS[0], "Regular Season", [{1: 1}, {1: 1}])
    assert calls == []
    assert df is None


def test_render_is_the_host_whose_cache_is_its_disk(monkeypatch):
    monkeypatch.setattr(utils, "CACHE_DIR", utils._RENDER_DISK)
    assert utils._on_render()
    monkeypatch.setattr(utils, "CACHE_DIR", ROOT / "cache")
    assert not utils._on_render()


class _TeamTotals:
    """A stand-in for nba_api's leaguedashteamstats module. The first `fail`
    calls raise, as a timeout would."""
    def __init__(self, frame, fail=0):
        self.calls, self.frame, self.fail = [], frame, fail

    def LeagueDashTeamStats(self, **kw):
        self.calls.append(kw)
        if len(self.calls) <= self.fail:
            raise TimeoutError("planted")
        frame = self.frame

        class _R:
            def get_data_frames(self):
                return [frame.copy()]
        return _R()


def _plant_team_totals(monkeypatch, stub):
    import types
    import nba_api.stats.endpoints as eps
    mod = types.ModuleType("nba_api.stats.endpoints.leaguedashteamstats")
    mod.LeagueDashTeamStats = stub.LeagueDashTeamStats
    monkeypatch.setattr(eps, "leaguedashteamstats", mod, raising=False)
    monkeypatch.setitem(sys.modules, "nba_api.stats.endpoints.leaguedashteamstats", mod)
    monkeypatch.setattr(utils.time, "sleep", lambda s: None)


def test_the_team_totals_reader_returns_games_by_team_id(monkeypatch):
    """The reader itself, with nba_api's endpoint planted: games played by
    TEAM_ID, for the season and season type asked, never wins (review,
    2026-12-23: no test ran its body, so reading W survived)."""
    stub = _TeamTotals(pd.DataFrame({
        "TEAM_ID": [TEAM_IDS["CLE"], TEAM_IDS["IND"]], "TEAM_NAME": ["Cleveland", "Indiana"],
        "GP": [30, 29], "W": [21, 9], "L": [9, 20]}))
    _plant_team_totals(monkeypatch, stub)
    assert utils._league_team_gp_live("2026-27", "Regular Season") == {
        TEAM_IDS["CLE"]: 30, TEAM_IDS["IND"]: 29}
    assert stub.calls == [{"season": "2026-27", "season_type_all_star": "Regular Season",
                           "per_mode_detailed": "PerGame", "timeout": 15}]


def test_the_team_totals_reader_retries_then_gives_up(monkeypatch):
    frame = pd.DataFrame({"TEAM_ID": [TEAM_IDS["CLE"]], "GP": [30]})
    stub = _TeamTotals(frame, fail=1)
    _plant_team_totals(monkeypatch, stub)
    assert utils._league_team_gp_live("2026-27", "Regular Season") == {TEAM_IDS["CLE"]: 30}
    stub = _TeamTotals(frame, fail=5)
    _plant_team_totals(monkeypatch, stub)
    assert utils._league_team_gp_live("2026-27", "Regular Season") is None
    assert len(stub.calls) == 2


# ── Basketball-Reference: games started over five ─────────────────────────

def _bref_html(rows):
    """A per_game_stats table in the shape of the live season's page."""
    head = ("<table id='per_game_stats'><thead><tr><th>Rk</th><th>Player</th>"
            "<th>Age</th><th>Team</th><th>Pos</th><th>G</th><th>GS</th><th>MP</th>"
            "<th>FGA</th><th>FTA</th><th>ORB</th><th>DRB</th><th>AST</th><th>STL</th>"
            "<th>BLK</th><th>TOV</th><th>PF</th><th>PTS</th></tr></thead><tbody>")
    body = "".join(
        f"<tr><td>{i}</td><td>{p}</td><td>25</td><td>{t}</td><td>G</td><td>{g}</td>"
        f"<td>{gs}</td><td>30.0</td><td>10</td><td>3</td><td>1</td><td>4</td><td>3</td>"
        f"<td>1</td><td>0.5</td><td>2</td><td>2</td><td>15</td></tr>"
        for i, (p, t, g, gs) in enumerate(rows, 1))
    return head + body + "</tbody></table>"


# Cleveland has played 3 (15 starts); nobody played all 3. A traded player
# started 2 for Indiana and 1 for Cleveland, so his per-team rows carry them.
CLE_IND = [("Cle A", "CLE", 2, 2), ("Cle B", "CLE", 2, 2), ("Cle C", "CLE", 2, 2),
           ("Cle D", "CLE", 2, 2), ("Cle E", "CLE", 2, 2), ("Cle F", "CLE", 2, 2),
           ("Cle G", "CLE", 2, 2),
           ("Moved", "2TM", 3, 3), ("Moved", "IND", 2, 2), ("Moved", "CLE", 1, 1),
           ("Ind A", "IND", 3, 3), ("Ind B", "IND", 3, 3), ("Ind C", "IND", 3, 3),
           ("Ind D", "IND", 3, 3), ("Ind E", "IND", 2, 1)]


def test_starts_over_five_count_a_team_nobody_played_every_game_for():
    df = utils._bref_per_game_by_name(_bref_html(CLE_IND))
    assert utils.feed_team_games(df) == {"CLE": (3, True), "IND": (3, True)}
    moved = df[df["PLAYER_NAME"] == "Moved"]
    assert list(moved["TEAM_ABBREVIATION"]) == ["2TM"]               # one row, as before
    assert moved[utils.TEAM_GP_COL].isna().all()


@pytest.mark.parametrize("bad, why", [
    ([("Cle A", "CLE", 2, 3)], "16 starts do not divide by five"),
    ([("Cle A", "CLE", 4, 2)], "a player shows more games than 15 starts allow"),
    ([("Cle A", "CLE", 2, "")], "a row with no starts figure"),
    # The other 15 still divide by five: a blank is an unknown, not a zero.
    ([("Cle A", "CLE", 2, ""), ("Cle B", "CLE", 2, 4)], "a blank the rest hides"),
])
def test_a_team_whose_starts_do_not_add_up_is_read_off_its_players(bad, why):
    swap = {b[0]: b for b in bad}
    rows = [swap.get(r[0], r) if r[1] == "CLE" else r for r in CLE_IND]
    # The counter itself refuses the team, not only the reader after it.
    table = pd.DataFrame(rows, columns=["Player", "Team", "G", "GS"]).replace("", None)
    assert utils._bref_team_games(table, "Team") == {"IND": 3}, why
    counts = utils.feed_team_games(utils._bref_per_game_by_name(_bref_html(rows)))
    assert counts["CLE"][1] is False, why
    assert counts["IND"] == (3, True)


def test_combined_rows_are_never_counted_as_a_team():
    """Five traded players' 2TM rows whose starts happen to add up like a
    team's (15 over five is 3, and nobody shows more than 3 games): still no
    team."""
    table = pd.DataFrame(CLE_IND + [(f"Moved {i}", "2TM", 3, 3) for i in range(4)],
                         columns=["Player", "Team", "G", "GS"])
    assert utils._bref_team_games(table, "Team") == {"CLE": 3, "IND": 3}


# ── the real feeds of 2026-12-22 ────────────────────────────────────────────

def _lineup():
    return json.loads((FIXTURE / "lineup_team_games.json").read_text())


def test_basketball_reference_starts_give_every_team_its_real_count():
    """The live page as served on 2026-12-23, through the 12-21 games: for all
    30 teams, starts over five equal the lineup feed's count, including
    Cleveland 30, Indiana 29 and Orlando 28, whose busiest players read a
    game short."""
    table = pd.read_csv(FIXTURE / "bref_starts.csv")
    counts = utils._bref_team_games(table, "Team")
    lineup = _lineup()
    assert len(counts) == 30
    assert {utils.resolve_team_code(t, set(lineup)): n for t, n in counts.items()} == lineup
    busiest = table[~table["Team"].astype(str).str.match(utils.COMBINED_TEAM_RE)] \
        .groupby("Team")["G"].max()
    assert (busiest["CLE"], busiest["IND"], busiest["ORL"]) == (29, 28, 27)


def _real_nba_feed():
    feed = pd.read_csv(FIXTURE / "feed.csv").merge(
        pd.read_csv(FIXTURE / "feed_teams.csv"), on="PLAYER_ID", validate="one_to_one")
    lineup = _lineup()
    ids = feed.groupby("TEAM_ABBREVIATION")["TEAM_ID"].first()
    totals = {int(ids[t]): n for t, n in lineup.items()}
    return feed, totals


def test_the_real_totals_count_every_team():
    """The stats feed of 2026-12-22 with that morning's team counts: all 30
    attached and exact, the Clippers included, under whom the feed files
    Zeke Nnaji with 7 of Denver's games."""
    feed, totals = _real_nba_feed()
    nnaji = feed[feed["PLAYER_NAME"] == "Zeke Nnaji"].iloc[0]       # Denver's games
    assert (nnaji["TEAM_ABBREVIATION"], nnaji["TEAM_COUNT"], nnaji["GP"]) == ("LAC", 1, 7)
    out = utils._attach_team_gp(feed, dict(totals), dict(totals))
    counts = utils.feed_team_games(out)
    assert len(counts) == 30 and all(x for _n, x in counts.values())
    assert {t: n for t, (n, _x) in counts.items()} == _lineup()


def test_the_real_feed_settles_every_block_by_its_own_count(monkeypatch):
    """The same day's provisional rows (Dec 18-21, all published): with the
    team totals every block is settled by its own team's count, where off
    players alone Cleveland, Indiana and Orlando needed their opponents, and
    nobody gains a game."""
    feed, totals = _real_nba_feed()
    feed = utils._attach_team_gp(feed, dict(totals), dict(totals))
    with open(FIXTURE / "provisional.csv", newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    settled = _settled(feed, rows)
    assert set(settled) == {(r["team"], r["game_date"]) for r in rows}
    assert set(settled.values()) == {"own"}
    out = _merge(monkeypatch, feed, rows)
    assert len(out) == len(feed)
    assert dict(zip(out["PLAYER_ID"], out["GP"])) == dict(zip(feed["PLAYER_ID"], feed["GP"]))


# ── the nightly ─────────────────────────────────────────────────────────────

def _nightly():
    import importlib.util
    spec = importlib.util.spec_from_file_location("_nightly_tg", ROOT / "scripts" / "nightly.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)           # module level only; main() is guarded
    return mod


@pytest.mark.parametrize("team_gp, says", [
    ({"CLE": 30, "NYK": 29}, "the stats site's own count for all 2 teams"),
    (None, "read off the players for all 2 teams: the feed on disk carries no team totals"),
    ({"CLE": 30}, "the stats site's own count for 1 of 2 teams; players for NYK"),
])
def test_the_nightly_says_whether_the_team_totals_were_attached(monkeypatch, tmp_path,
                                                                 team_gp, says):
    monkeypatch.setattr(utils, "CACHE_DIR", tmp_path)
    feed = _feed([("Cle Star", "CLE", 29), ("Nyk Iron", "NYK", 29)], team_gp=team_gp)
    feed.to_parquet(tmp_path / "league_stats_2026_27.parquet")
    assert _nightly().team_games_report(SEASON).startswith(says)


@pytest.mark.parametrize("team_gp, says", [
    ({"CLE": 30, "IND": 29}, "starts over five for all 2 teams"),
    (None, "read off the players for all 2 teams: the table on disk carries no starts"),
    ({"CLE": 30}, "starts over five for 1 of 2 teams; players for IND"),
])
def test_the_nightly_says_whether_basketball_references_count_is_there(
        monkeypatch, tmp_path, team_gp, says):
    """Render's live board merges against Basketball-Reference's table, and
    _bref_team_games refuses a team in silence: this is the only line that
    says so (review, 2026-12-23)."""
    monkeypatch.setattr(utils, "CACHE_DIR", tmp_path)
    table = _feed([("Cle Star", "CLE", 29), ("Ind Star", "IND", 28)], team_gp=team_gp)
    table.to_parquet(utils.bref_stats_path(SEASON))
    assert _nightly().bref_team_games_report(SEASON).startswith(says)


def test_the_nightly_bref_line_without_a_table(monkeypatch, tmp_path):
    monkeypatch.setattr(utils, "CACHE_DIR", tmp_path)
    assert _nightly().bref_team_games_report(SEASON).startswith("not measured")


def test_the_nightly_picks_its_box_score_dates_with_the_same_reader():
    src = (ROOT / "scripts" / "nightly.py").read_text()
    step2 = src[src.index("# ---- 2 PROVISIONAL"):src.index("# ---- 3 BUMP")]
    assert "utils.feed_team_games(src)" in step2
    assert '["GP"].max()' not in step2
