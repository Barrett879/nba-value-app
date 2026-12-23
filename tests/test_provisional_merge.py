"""The provisional box scores fold in a game only when the stat feed lacks it.

data/provisional_box_scores.csv carries ESPN box scores for games the stat
feed has not published yet, and utils._merge_provisional_box_scores folds them
into the feed's per-game frame. Whether the feed already has a game is decided
by utils._provisional_blocks_in_feed.

Until 2026-12-22 that decision read a team's games off its own players only
(the most games any of them had played). With nobody on a team having played
every game, that reads one game short, so the newest game was folded in a
second time: on the r67 board 32 Cleveland, Indiana and Orlando players stood
a game over both the stat feed and Basketball-Reference. The other team in
the same game settles it, and a settled game settles every earlier game of
both teams.

Every test plants its own feed and its own provisional rows; the last one
runs on the real feed and rows of 2026-12-22, frozen under tests/fixtures.
"""
from __future__ import annotations

import csv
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


def _feed(players):
    """players: [(name, team, gp)] -> a feed frame, 10.0 in every stat."""
    f = pd.DataFrame({"PLAYER_ID": range(1, len(players) + 1),
                      "PLAYER_NAME": [p[0] for p in players],
                      "TEAM_ABBREVIATION": [p[1] for p in players],
                      "GP": [p[2] for p in players]})
    for c in STAT_COLS:
        f[c] = 10.0
    return f


def _block(date, team, opp, gp_after, players, minutes=30):
    """One team's box for one game, as the fetcher writes it: a row per
    player plus the TEAM checksum row, which the merge never folds in."""
    base = {"season": SEASON, "game_date": date, "team": team, "opponent": opp,
            "team_gp_after": str(gp_after), "source": "ESPN box score API"}
    stats = {"min": str(minutes), "pts": "20", "fga": "15", "fta": "4", "reb": "8",
             "ast": "5", "tov": "2", "stl": "1", "blk": "1", "oreb": "2",
             "dreb": "6", "pf": "3"}
    rows = [{**base, "player": p, **stats} for p in players]
    rows.append({**base, "player": "TEAM", **{k: "0" for k in stats}})
    return rows


def _game(date, a, b, gp_a, gp_b, players_a, players_b):
    """Both teams' boxes for one game, each pointing at the other."""
    return (_block(date, a, b, gp_a, players_a)
            + _block(date, b, a, gp_b, players_b))


def _merge(monkeypatch, feed, rows):
    monkeypatch.setattr(utils, "_provisional_rows", lambda season: tuple(rows))
    return utils._merge_provisional_box_scores(feed.copy(), SEASON)


def _settled(feed, rows):
    by_team = {}
    for r in rows:
        by_team.setdefault((r["team"], r["game_date"]), []).append(r)
    return utils._provisional_blocks_in_feed(feed, by_team)


def _gp(frame):
    return dict(zip(frame["PLAYER_NAME"], frame["GP"]))


# ── the bug: a team where nobody has played every game ─────────────────────

def test_a_team_with_no_every_game_player_does_not_count_its_newest_game_twice(monkeypatch):
    """Cleveland has played 30 and the feed has all 30, but its busiest
    player has 29. New York's every-game player shows the feed has the game."""
    feed = _feed([("Cle Star", "CLE", 29), ("Cle Bench", "CLE", 27),
                  ("Nyk Iron", "NYK", 29)])
    rows = _game("2026-12-21", "CLE", "NYK", 30, 29,
                 ["Cle Star", "Cle Bench"], ["Nyk Iron"])
    assert _settled(feed, rows) == {("CLE", "2026-12-21"): "opponent",
                                    ("NYK", "2026-12-21"): "own"}
    out = _merge(monkeypatch, feed, rows)
    assert _gp(out) == {"Cle Star": 29, "Cle Bench": 27, "Nyk Iron": 29}
    assert len(out) == len(feed)
    for c in STAT_COLS:                    # the averages are untouched too
        assert (out[c] == 10.0).all(), c


def test_a_game_the_feed_lacks_still_folds_in_for_both_teams(monkeypatch):
    """New York's every-game player has 28: the feed has not got game 29, so
    the game is new for both teams and folds in for every player in it."""
    feed = _feed([("Cle Star", "CLE", 29), ("Cle Bench", "CLE", 27),
                  ("Nyk Iron", "NYK", 28)])
    rows = _game("2026-12-21", "CLE", "NYK", 30, 29,
                 ["Cle Star", "Cle Bench"], ["Nyk Iron"])
    assert _settled(feed, rows) == {}
    out = _merge(monkeypatch, feed, rows)
    assert _gp(out) == {"Cle Star": 30, "Cle Bench": 28, "Nyk Iron": 29}
    star = out.set_index("PLAYER_NAME").loc["Cle Star"]
    assert star["MIN"] == pytest.approx((10.0 * 29 + 30) / 30, abs=1e-3)


def test_a_settled_later_game_settles_the_earlier_ones_for_both_teams(monkeypatch):
    """Neither Cleveland (busiest player 28 of 30) nor Utah (27 of 29) can
    settle their 12-20 game on its own. New York settles Cleveland's 12-21
    game, which settles Cleveland's 12-20 game, which settles Utah's side."""
    feed = _feed([("Cle Star", "CLE", 28), ("Uta Star", "UTA", 27),
                  ("Nyk Iron", "NYK", 29)])
    rows = (_game("2026-12-20", "CLE", "UTA", 29, 29, ["Cle Star"], ["Uta Star"])
            + _game("2026-12-21", "CLE", "NYK", 30, 29, ["Cle Star"], ["Nyk Iron"]))
    assert _settled(feed, rows) == {("CLE", "2026-12-20"): "later game",
                                    ("UTA", "2026-12-20"): "opponent",
                                    ("CLE", "2026-12-21"): "opponent",
                                    ("NYK", "2026-12-21"): "own"}
    out = _merge(monkeypatch, feed, rows)
    assert _gp(out) == {"Cle Star": 28, "Uta Star": 27, "Nyk Iron": 29}


def test_a_game_neither_team_can_settle_is_folded_in(monkeypatch):
    """The limit named in _provisional_blocks_in_feed's docstring, for a
    frame WITHOUT the source's own team counts (TEAM_GP): Cleveland and
    Indiana both lack an every-game player and neither has a later game to
    go on, so their game folds in as before. Pinned so a change here is a
    decision, not an accident. With TEAM_GP the same game settles:
    tests/test_team_games_count.py."""
    feed = _feed([("Cle Star", "CLE", 29), ("Ind Star", "IND", 28)])
    rows = _game("2026-12-21", "CLE", "IND", 30, 29, ["Cle Star"], ["Ind Star"])
    assert _settled(feed, rows) == {}
    out = _merge(monkeypatch, feed, rows)
    assert _gp(out) == {"Cle Star": 30, "Ind Star": 29}


# ── the opponent lookup ─────────────────────────────────────────────────────

@pytest.mark.parametrize("frame_codes", [("CHA", "BKN"), ("CHO", "BRK")])
def test_the_opponents_count_is_read_in_the_frames_dialect(monkeypatch, frame_codes):
    """The file is written in BBRef codes (CHO, BRK). The NBA feed spells them
    CHA and BKN, the BBRef fallback CHO and BRK; the game settles either way."""
    cha, bkn = frame_codes
    feed = _feed([("Cha Star", cha, 26), ("Bkn Iron", bkn, 27)])
    rows = _game("2026-12-21", "CHO", "BRK", 27, 27, ["Cha Star"], ["Bkn Iron"])
    assert _settled(feed, rows) == {("CHO", "2026-12-21"): "opponent",
                                    ("BRK", "2026-12-21"): "own"}
    assert _gp(_merge(monkeypatch, feed, rows)) == {"Cha Star": 26, "Bkn Iron": 27}


def test_an_opponent_block_that_points_elsewhere_settles_nothing(monkeypatch):
    """Cleveland's block names New York, but New York's block that day names
    Boston: they are not the same game, so New York's count says nothing."""
    feed = _feed([("Cle Star", "CLE", 29), ("Nyk Iron", "NYK", 29)])
    rows = (_block("2026-12-21", "CLE", "NYK", 30, ["Cle Star"])
            + _block("2026-12-21", "NYK", "BOS", 29, ["Nyk Iron"]))
    assert ("CLE", "2026-12-21") not in _settled(feed, rows)
    assert _gp(_merge(monkeypatch, feed, rows))["Cle Star"] == 30


@pytest.mark.parametrize("record", ["0", ""])
def test_a_side_with_no_record_never_settles_the_other_side(monkeypatch, record):
    """The fetcher writes team_gp_after 0 when ESPN gives no record. Every
    count reaches 0, so as evidence it would settle Denver's real, unpublished
    game. Miami's own zero block stays unfolded, as it always was."""
    feed = _feed([("Mia Iron", "MIA", 20), ("Den Iron", "DEN", 20)])
    rows = (_block("2026-12-21", "MIA", "DEN", record, ["Mia Iron"])
            + _block("2026-12-21", "DEN", "MIA", 21, ["Den Iron"]))
    assert _settled(feed, rows) == {("MIA", "2026-12-21"): "own"}
    assert _gp(_merge(monkeypatch, feed, rows)) == {"Mia Iron": 20, "Den Iron": 21}


@pytest.mark.parametrize("own, folds", [(29, True), (30, False)])
def test_without_the_opponents_block_a_team_goes_on_its_own_count(monkeypatch, own, folds):
    feed = _feed([("Cle Star", "CLE", own), ("Nyk Iron", "NYK", 29)])
    rows = _block("2026-12-21", "CLE", "NYK", 30, ["Cle Star"])
    assert _settled(feed, rows) == ({} if folds else {("CLE", "2026-12-21"): "own"})
    assert _gp(_merge(monkeypatch, feed, rows))["Cle Star"] == own + (1 if folds else 0)


# ── folding in ──────────────────────────────────────────────────────────────

def test_one_game_filed_under_two_dates_folds_in_once(monkeypatch):
    """A team's games-played count names its game: two blocks of Cleveland at
    30 are one game, however they are dated."""
    feed = _feed([("Cle Star", "CLE", 28), ("Cle Bench", "CLE", 27)])
    rows = (_block("2026-12-21", "CLE", "IND", 30, ["Cle Star", "Cle Bench"])
            + _block("2026-12-22", "CLE", "IND", 30, ["Cle Star", "Cle Bench"]))
    assert _gp(_merge(monkeypatch, feed, rows)) == {"Cle Star": 29, "Cle Bench": 28}


def test_a_player_the_feed_lacks_enters_only_with_a_game_it_lacks(monkeypatch):
    """A debut in an unpublished game adds his row; a name in a published
    game adds nothing, because the whole block is the feed's already."""
    feed = _feed([("Cle Star", "CLE", 29), ("Nyk Iron", "NYK", 29)])
    published = _game("2026-12-21", "CLE", "NYK", 30, 29,
                      ["Cle Star", "Cle Rookie"], ["Nyk Iron"])
    assert len(_merge(monkeypatch, feed, published)) == len(feed)
    unpublished = _game("2026-12-21", "CLE", "NYK", 30, 30,
                        ["Cle Star", "Cle Rookie"], ["Nyk Iron"])
    out = _merge(monkeypatch, feed, unpublished)
    assert _gp(out) == {"Cle Star": 30, "Nyk Iron": 30, "Cle Rookie": 1.0}


# ── a playoff build never reads the regular season's file ─────────────────

def _plant_build(monkeypatch, stats, calls):
    """_build_raw_live with every source planted and nothing written (the
    pattern of tests/test_rounds_teams_careers.py), the merge replaced by a
    spy that records each call."""
    monkeypatch.setattr(utils, "fetch_league_stats", lambda s, t="Regular Season": stats.copy())
    monkeypatch.setattr(utils, "fetch_bref_player_stats", lambda s, playoffs=False: pd.DataFrame())
    monkeypatch.setattr(utils, "fetch_salaries", lambda y: pd.DataFrame())
    monkeypatch.setattr(utils, "fetch_hoopshype_salaries", lambda s: {})
    monkeypatch.setattr(utils, "fetch_bref_salaries", lambda s: {})
    monkeypatch.setattr(utils, "traded_stint_teams", lambda s: {})
    monkeypatch.setattr(utils, "fetch_dlebron", lambda s: {})
    monkeypatch.setattr(utils, "fetch_defense_blend", lambda s: {})
    monkeypatch.setattr(utils, "fetch_playoff_rounds", lambda s: {})
    monkeypatch.setattr(utils, "_atomic_to_parquet", lambda df, path: None)
    monkeypatch.setattr(utils, "_pkl_save", lambda path, obj: None)
    monkeypatch.setattr(utils, "_merge_provisional_box_scores",
                        lambda st, s: (calls.append(s), st)[1])


def test_a_playoff_build_never_folds_in_the_provisional_file(monkeypatch):
    """The file is regular-season games under the season's name. A playoff
    frame's counts sit far below the file's, so every block would fold in."""
    stats = _feed([("Den Iron", "DEN", 20), ("Phx Iron", "PHX", 11)])
    stats["FG_PCT"], stats["FT_PCT"] = 0.5, 0.8
    calls: list = []
    _plant_build(monkeypatch, stats, calls)
    utils._build_raw_live("2022-23", playoffs=True)
    assert calls == []
    utils._build_raw_live("2022-23")                 # positive control
    assert calls == ["2022-23"]


# ── a team's games, for the availability denominator ──────────────────────

def _team_games(monkeypatch, tmp_path, frame, rows):
    """utils.team_games_played on planted rows, writing only under tmp_path."""
    monkeypatch.setattr(utils, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(utils, "_provisional_rows", lambda season: tuple(rows))
    return utils.team_games_played(SEASON, frame)


def test_a_teams_games_are_not_its_busiest_players(monkeypatch, tmp_path):
    """Cleveland has played 30 and nobody has played all 30. The file's
    newest Cleveland game is number 30, which is the floor; New York's
    every-game player already says 29, and the file cannot lower it."""
    feed = _feed([("Cle Star", "CLE", 29), ("Cle Bench", "CLE", 27),
                  ("Nyk Iron", "NYK", 29)])
    rows = (_game("2026-12-20", "CLE", "NYK", 29, 28, ["Cle Star"], ["Nyk Iron"])
            + _game("2026-12-21", "CLE", "NYK", 30, 29, ["Cle Star"], ["Nyk Iron"]))
    assert _team_games(monkeypatch, tmp_path, feed, rows) == {"CLE": 30, "NYK": 29}
    assert (tmp_path / f"team_games_{SEASON}.json").exists()


@pytest.mark.parametrize("record", ["0", "", "n/a"])
def test_a_block_without_a_count_raises_nothing(monkeypatch, tmp_path, record):
    feed = _feed([("Cle Star", "CLE", 29)])
    rows = _block("2026-12-21", "CLE", "NYK", record, ["Cle Star"])
    assert _team_games(monkeypatch, tmp_path, feed, rows) == {"CLE": 29}


def test_the_file_is_read_in_the_frames_dialect(monkeypatch, tmp_path):
    feed = _feed([("Cha Star", "CHA", 26), ("Bkn Iron", "BKN", 27)])
    rows = _game("2026-12-21", "CHO", "BRK", 27, 27, ["Cha Star"], ["Bkn Iron"])
    assert _team_games(monkeypatch, tmp_path, feed, rows) == {"CHA": 27, "BKN": 27}


def test_the_2026_12_22_team_games_match_the_lineup_feed(monkeypatch, tmp_path):
    """On the frozen feed, after the merge, every team's count equals the
    lineup feed's count of its games that morning (ESPN's 434 games, frozen in
    lineup_team_games.json). The busiest player alone read Cleveland 29,
    Indiana 28 and Orlando 27."""
    feed, rows = _fixture()
    merged = _merge(monkeypatch, feed, rows)
    busiest = merged.groupby("TEAM_ABBREVIATION")["GP"].max()
    assert (busiest["CLE"], busiest["IND"], busiest["ORL"]) == (29, 28, 27)
    lineup = __import__("json").loads((FIXTURE / "lineup_team_games.json").read_text())
    assert _team_games(monkeypatch, tmp_path, merged, rows) == lineup


# ── the nightly says how many players carry an unpublished game ───────────

def _nightly():
    import importlib.util
    spec = importlib.util.spec_from_file_location("_nightly_prov", ROOT / "scripts" / "nightly.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)           # module level only; main() is guarded
    return mod


def test_the_nightly_counts_players_carrying_an_unpublished_game(monkeypatch, tmp_path):
    """Against the feed's parquet on disk, the file the build read. The
    memoised fetch_league_stats can still hold the copy from before the
    refresh (a game short for everyone here), and must not be the one used."""
    report = _nightly().provisional_report
    feed = _feed([("Cle Star", "CLE", 29), ("Cle Bench", "CLE", 27), ("Nyk Iron", "NYK", 29)])
    monkeypatch.setattr(utils, "CACHE_DIR", tmp_path)
    feed.to_parquet(tmp_path / "league_stats_2026_27.parquet")
    stale = feed.assign(GP=feed["GP"] - 1)
    monkeypatch.setattr(utils, "fetch_league_stats", lambda s, t="Regular Season": stale.copy())
    path = tmp_path / "raw.parquet"
    board = pd.DataFrame({"PLAYER_ID": [1, 2, 3], "Player": ["Cle Star", "Cle Bench", "Nyk Iron"],
                          "Team": ["CLE", "CLE", "NYK"], "GP": [29.0, 27.0, 29.0]})
    board.to_parquet(path)
    assert report(path, SEASON) == "0 players carry a game the stat feed has not published"
    over = pd.concat([board.assign(GP=[30.0, 27.0, 29.0]),       # a game over the feed
                      pd.DataFrame({"PLAYER_ID": [-7], "Player": ["Cle Rookie"],
                                    "Team": ["CLE"], "GP": [1.0]})])   # unknown to the feed
    over.to_parquet(path)
    assert report(path, SEASON) == ("2 player(s) carry a game the stat feed has not "
                                     "published: CLE 2")
    (tmp_path / "league_stats_2026_27.parquet").unlink()
    assert report(path, SEASON).startswith("not measured")


# ── the real feed and rows of 2026-12-22 ────────────────────────────────────

def _fixture():
    feed = pd.read_csv(FIXTURE / "feed.csv")
    with open(FIXTURE / "provisional.csv", newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    return feed, rows


def test_the_2026_12_22_feed_gains_no_game(monkeypatch):
    """The morning of 2026-12-22 the stat feed had every game of Dec 18-21
    (Basketball-Reference agreed with it player for player), so folding in
    the provisional rows for those dates must change nobody. The old rule
    gave 32 Cleveland, Indiana and Orlando players a 12-21 game twice."""
    feed, rows = _fixture()
    assert len(feed) == 501 and len(rows) == 826
    settled = _settled(feed, rows)
    blocks = {(r["team"], r["game_date"]) for r in rows}
    assert set(settled) == blocks                    # every block is the feed's
    assert {k for k, v in settled.items() if v == "opponent"} == {
        ("CLE", "2026-12-21"), ("IND", "2026-12-21"), ("ORL", "2026-12-21")}
    out = _merge(monkeypatch, feed, rows)
    assert len(out) == len(feed)
    gp = dict(zip(out["PLAYER_ID"], out["GP"]))
    before = dict(zip(feed["PLAYER_ID"], feed["GP"]))
    assert {pid for pid in before if gp[pid] != before[pid]} == set()
    named = dict(zip(out["PLAYER_NAME"], out["GP"]))
    assert (named["Donovan Mitchell"], named["Pascal Siakam"], named["Blake Wesley"]) == (29, 28, 4)
