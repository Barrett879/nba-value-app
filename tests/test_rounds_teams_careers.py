"""Playoff round credit, a finished season's teams, and one career per player.
(2026-12-11, Barrett: "update games, push everything, then fix this".)

1. Round credit never ran. utils.fetch_playoff_rounds read round names from
   <h2>/<h3> headings that Basketball-Reference no longer prints, found none,
   and every playoff board from 1973-74 on was built with the games-played
   fallback. It reads the page's series table now, and a finished postseason
   comes from data/playoff_rounds.json.
2. The league feed names the team a player was on when it was DOWNLOADED.
   2024-25, fetched after a June 2025 trade, had Desmond Bane at Orlando and
   Kentavious Caldwell-Pope and Cole Anthony at Memphis: 80 player-seasons from
   1996-97 to 2025-26 named a team the player never played for
   (data/season_team_corrections.csv). The 2025-26 postseason feed, saved
   mid-Finals, is replaced by Basketball-Reference's table.
3. Search, Legacy and the Rankings panel and compare box found a career by
   NAME, so two players of one name read as one career. A shared name's
   players now go by career labels ("Eddie Johnson (1977-87)") keyed by id.

Nothing here calls a builder or the network.
"""
from __future__ import annotations

import csv
import importlib.util
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import utils  # noqa: E402

FINISHED = utils.SEASONS[1:]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("this test reached the network")
    monkeypatch.setattr(utils.requests, "get", refuse)


# ── 1. playoff rounds ─────────────────────────────────────────────────────────

def _series_row(label, a, b, year):
    return (f'<tr><td><strong>{label}</strong></td>'
            f'<td><a href="/teams/{a}/{year}.html">A</a> over '
            f'<a href="/teams/{b}/{year}.html">B</a> (4-1)</td>'
            f'<td><a href="/playoffs/{year}-x.html">Series Stats</a></td></tr>'
            f'<tr class="toggleable"><td>Game 1</td><td>A 100 @ B 90</td></tr>'
            f'<tr><td>Game 1</td><td><a href="/boxscores/x.html">Box</a> A @ B</td></tr>')


def _summary_page(year, wrap_comment=False):
    rows = (_series_row("Finals", "DEN", "MIA", year)
            + '<tr class="thead"><td></td></tr>'
            + _series_row("Eastern Conference Finals", "MIA", "BOS", year)
            + _series_row("Western Conference Finals", "DEN", "LAL", year)
            + _series_row("Eastern Conference Semifinals", "MIA", "NYK", year)
            + _series_row("Western Conference First Round", "PHO", "LAC", year)
            + _series_row("Eastern Conference First Round", "BRK", "PHI", year))
    table = f'<table id="all_playoffs">{rows}</table>'
    if wrap_comment:
        table = f"<!--\n{table}\n-->"
    return f"<html><body><h2>Playoff Series</h2>{table}</body></html>"


def test_rounds_come_from_the_series_table():
    r = utils.parse_bref_playoff_rounds(_summary_page(2023), 2023)
    assert r == {"DEN": 4, "MIA": 4, "BOS": 3, "LAL": 3, "NYK": 2, "PHO": 1,
                 "LAC": 1, "BRK": 1, "PHI": 1}


def test_rounds_come_from_a_table_inside_a_comment():
    assert utils.parse_bref_playoff_rounds(_summary_page(2023, True), 2023)["DEN"] == 4


def test_the_old_headings_still_parse():
    page = ("<h2>Finals</h2><a href='/teams/BOS/1974.html'>x</a><a href='/teams/MIL/1974.html'>y</a>"
            "<h3>Eastern Conference Finals</h3><a href='/teams/NYK/1974.html'>z</a>")
    assert utils.parse_bref_playoff_rounds(page, 1974) == {"BOS": 4, "MIL": 4, "NYK": 3}


def test_another_years_team_links_count_for_nobody():
    page = _summary_page(2023).replace("/teams/DEN/2023", "/teams/DEN/2022")
    assert "DEN" not in utils.parse_bref_playoff_rounds(page, 2023)


def test_every_finished_postseason_has_its_field():
    builder = _load("build_playoff_rounds", "scripts/build_playoff_rounds.py")
    doc = json.loads(utils.PLAYOFF_ROUNDS_FILE.read_text())
    seasons = doc["seasons"]
    assert sorted(seasons) == sorted(FINISHED)
    for season, rounds in seasons.items():
        assert not builder.problems(rounds, utils.season_to_espn_year(season)), season


def test_the_field_check_knows_each_era():
    builder = _load("build_playoff_rounds", "scripts/build_playoff_rounds.py")
    assert builder.expected_counts(1974) == (0, 4, 2, 2)
    assert builder.expected_counts(1976) == (2, 4, 2, 2)
    assert builder.expected_counts(1977) == (4, 4, 2, 2)     # 12 teams after the merger
    assert builder.expected_counts(1984) == (8, 4, 2, 2)
    assert builder.problems({"A": 4, "B": 4, "C": 3}, 2000)


def test_a_finished_postseason_is_read_not_fetched():
    r = utils.fetch_playoff_rounds("2022-23")
    assert r["DEN"] == 4 and r["MIA"] == 4 and r["LAL"] == 3


def test_a_live_postseason_is_rechecked_within_a_day(monkeypatch):
    seen = {}
    monkeypatch.setattr(utils, "_committed_playoff_rounds", lambda: {})
    monkeypatch.setattr(utils, "season_is_live", lambda s: True)

    def fresh(path, season=None, ttl=None):
        seen["ttl"] = ttl
        return True
    monkeypatch.setattr(utils, "_dc_fresh", fresh)
    monkeypatch.setattr(utils, "_pkl_load", lambda p: {"OKC": 2})
    assert utils.fetch_playoff_rounds("2026-27") == {"OKC": 2}
    assert seen["ttl"] == 43_200


def test_a_failed_refresh_keeps_the_saved_rounds(monkeypatch, tmp_path):
    """Stale beats empty: past its 12 hours, a live postseason whose refresh
    fails keeps the rounds it had, rather than building on the fallback."""
    import pickle
    monkeypatch.setattr(utils, "_committed_playoff_rounds", lambda: {})
    monkeypatch.setattr(utils, "season_is_live", lambda s: True)
    monkeypatch.setattr(utils, "_dc_fresh", lambda *a, **k: False)
    monkeypatch.setattr(utils, "_dc_path", lambda name: tmp_path / name)
    monkeypatch.setattr(utils, "_pkl_save", lambda path, obj: None)
    (tmp_path / "bref_playoff_rounds_2026-27.pkl").write_bytes(pickle.dumps({"OKC": 2, "NYK": 3}))
    assert utils.fetch_playoff_rounds("2026-27") == {"OKC": 2, "NYK": 3}
    (tmp_path / "bref_playoff_rounds_2026-27.pkl").unlink()
    assert utils.fetch_playoff_rounds("2026-27") == {}               # nothing saved: nothing


def test_series_results_give_each_teams_games():
    assert utils.parse_bref_playoff_games(_summary_page(2023), 2023) == {
        "DEN": 10, "MIA": 15, "BOS": 5, "LAL": 5, "NYK": 5, "PHO": 5, "LAC": 5, "BRK": 5, "PHI": 5}


@pytest.mark.parametrize("season", FINISHED)
def test_every_team_iron_man_played_its_series(season):
    """A board's most-used player plays all his team's postseason games: a team
    short of them was built from a feed saved mid-series. The 2025-26 feed was
    saved between Finals Games 1 and 2 (Knicks' 15 of 19, Spurs' 19 of 23)."""
    games = json.loads(utils.PLAYOFF_ROUNDS_FILE.read_text())["games"][season]
    b = _served(season, True)
    want = {utils._feed_team_code(t, set(b["Team"])): n for t, n in games.items()}
    got = b.groupby("Team")["GP"].max().to_dict()
    assert got == want, {t: (got.get(t), want.get(t)) for t in set(got) | set(want) if got.get(t) != want.get(t)}


def test_the_mid_finals_2025_26_feed_is_not_used():
    """UNTRUSTED_LEAGUE_FEEDS's 2025-26 entry, held to its evidence."""
    assert ("2025-26", "Playoffs") in utils.UNTRUSTED_LEAGUE_FEEDS
    assert utils.fetch_league_stats("2025-26", "Playoffs").empty
    bad = pd.read_parquet(ROOT / "cache" / "league_stats_2025_26_playoff.parquet")
    games = json.loads(utils.PLAYOFF_ROUNDS_FILE.read_text())["games"]["2025-26"]
    short = bad.groupby("TEAM_ABBREVIATION")["GP"].max()
    assert short["NYK"] < games["NYK"] and short["SAS"] < games["SAS"]
    good = utils.bref_box_scores_on_disk("2025-26", playoffs=True)
    assert good.groupby("TEAM_ABBREVIATION")["GP"].max()[["NYK", "SAS"]].tolist() == [games["NYK"], games["SAS"]]


def test_rounds_are_spelled_as_the_board_spells_teams(monkeypatch):
    monkeypatch.setattr(utils, "fetch_playoff_rounds",
                        lambda s: {"PHO": 4, "BRK": 2, "WSB": 3, "BOS": 1})
    assert utils.playoff_rounds_by_team("2005-06", ["PHX", "BKN", "WAS", "BOS"]) == {
        "PHX": 4, "BKN": 2, "WAS": 3, "BOS": 1}
    # a board built from Basketball-Reference's own tables keeps its codes
    assert utils.playoff_rounds_by_team("1985-86", ["PHO", "WSB", "BOS"])["PHO"] == 4


def _served(season, playoffs):
    p = utils._raw_disk_path(season, playoffs)
    return pd.read_parquet(p) if p.exists() else None


@pytest.mark.parametrize("season", FINISHED)
def test_every_playoff_board_ran_round_credit(season):
    b = _served(season, True)
    assert b is not None, f"no playoff board for {season}"
    rounds = utils.playoff_rounds_by_team(season, b["Team"].unique())
    assert set(b["Team"]) <= set(rounds), f"{season}: teams without a round"
    # A team's iron man earns exactly round/4 under the square root: 1.00 for a
    # Finals team, 0.65 for a first-round exit. Under the games-played fallback
    # a Finals team that played fewer games than the league's most (2022-23
    # Denver, 20 to Miami's 23) stayed short of 1.00.
    want = {4: 1.0, 3: 0.30 + 0.70 * 0.75 ** 0.5, 2: 0.30 + 0.70 * 0.5 ** 0.5, 1: 0.65}
    for team, g in b.groupby("Team"):
        iron = g.loc[g["GP"].idxmax()]
        assert iron["avail_mult"] == pytest.approx(want[rounds[team]], abs=1e-9), (season, team)


def test_round_credit_moved_a_finals_team_off_the_fallback():
    """Positive control for the parametrized test: the case it exists for."""
    b = _served("2022-23", True)
    den = b[b["Team"] == "DEN"]
    assert den["GP"].max() < b["GP"].max()          # Miami played more
    assert den.loc[den["GP"].idxmax(), "avail_mult"] == pytest.approx(1.0)


def _plant_build(monkeypatch, stats, corrections=None):
    """_build_raw_live with every source planted and nothing written."""
    monkeypatch.setattr(utils, "fetch_league_stats", lambda s, t="Regular Season": stats.copy())
    monkeypatch.setattr(utils, "fetch_bref_player_stats", lambda s, playoffs=False: pd.DataFrame())
    monkeypatch.setattr(utils, "fetch_salaries", lambda y: pd.DataFrame())
    monkeypatch.setattr(utils, "fetch_hoopshype_salaries", lambda s: {})
    monkeypatch.setattr(utils, "fetch_bref_salaries", lambda s: {})
    monkeypatch.setattr(utils, "traded_stint_teams", lambda s: {})
    monkeypatch.setattr(utils, "_merge_provisional_box_scores", lambda st, s: st)
    monkeypatch.setattr(utils, "fetch_dlebron", lambda s: {})
    monkeypatch.setattr(utils, "fetch_defense_blend", lambda s: {})
    monkeypatch.setattr(utils, "_atomic_to_parquet", lambda df, path: None)
    monkeypatch.setattr(utils, "_pkl_save", lambda path, obj: None)
    if corrections is not None:
        monkeypatch.setattr(utils, "season_team_corrections", lambda: corrections)


def _box(ids, names, teams, gp):
    f = pd.DataFrame({"PLAYER_ID": ids, "PLAYER_NAME": names, "TEAM_ABBREVIATION": teams,
                      "GP": gp, "MIN": 30.0, "PTS": 15.0})
    for c in ("AST", "OREB", "DREB", "BLK", "STL", "TOV", "PF"):
        f[c] = 1.0
    f["FGA"], f["FTA"], f["FG_PCT"], f["FT_PCT"] = 10.0, 3.0, 0.5, 0.8
    return f


def test_a_playoff_board_credits_rounds_in_its_own_dialect(monkeypatch):
    """The build itself: the page's PHO and BRK meet a feed board's PHX and
    BKN, and a corrected player is credited with his real team's run."""
    stats = _box([1, 2, 3, 4, 99], ["Den Iron", "Phx Iron", "Phx Bench", "Bkn Iron", "Moved Man"],
                 ["DEN", "PHX", "PHX", "BKN", "ORL"], [20, 11, 5, 4, 10])
    _plant_build(monkeypatch, stats, {("2022-23", "Playoffs"): {99: "DEN"}})
    monkeypatch.setattr(utils, "fetch_playoff_rounds", lambda s: {"DEN": 4, "PHO": 2, "BRK": 1})
    out = utils._build_raw_live("2022-23", playoffs=True).set_index("Player")
    assert out.loc["Den Iron", "avail_mult"] == pytest.approx(1.0)
    assert out.loc["Phx Iron", "avail_mult"] == pytest.approx(0.30 + 0.70 * 0.5 ** 0.5)
    assert out.loc["Phx Bench", "avail_mult"] == pytest.approx(0.30 + 0.70 * (0.5 * 5 / 11) ** 0.5)
    assert out.loc["Bkn Iron", "avail_mult"] == pytest.approx(0.65)
    assert out.loc["Moved Man", "Team"] == "DEN"
    assert out.loc["Moved Man", "avail_mult"] == pytest.approx(0.30 + 0.70 * (10 / 20) ** 0.5)


def test_a_finished_regular_season_is_built_on_the_corrected_teams(monkeypatch):
    stats = _box([1630217, 2544], ["Desmond Bane", "LeBron James"], ["ORL", "LAL"], [69, 70])
    _plant_build(monkeypatch, stats)          # the committed corrections file
    out = utils._build_raw_live("2024-25").set_index("Player")
    assert out.loc["Desmond Bane", "Team"] == "MEM"
    assert out.loc["LeBron James", "Team"] == "LAL"


# ── 2. a finished season's teams ──────────────────────────────────────────────

def _corrections():
    with utils.SEASON_TEAM_CORRECTIONS_FILE.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def test_the_corrections_file_says_what_it_corrects():
    rows = _corrections()
    assert len(rows) >= 80
    keys = [(r["season"], r["season_type"], r["player_id"]) for r in rows]
    assert len(keys) == len(set(keys))
    for r in rows:
        assert r["season"] in FINISHED and int(r["season"][:4]) >= 1996, r
        assert r["season_type"] in {"Regular Season", "Playoffs"}, r
        teams = r["bref_teams"].split("|")
        assert r["feed_team"] not in teams, r        # only a team he never played for
        assert r["team"] in teams, r
        int(r["player_id"])


def test_a_correction_agrees_with_his_playoff_team():
    """A player who played the postseason finished with that team: where it is
    one of his regular-season teams, the correction must name it. Five rows of
    the first version failed this (Greg Monroe's 2021-22 read UTA; he went back
    to MIN and played its playoffs)."""
    for r in _corrections():
        if r["season_type"] != "Regular Season":
            continue
        po = _served(r["season"], True)
        mine = po[pd.to_numeric(po["PLAYER_ID"], errors="coerce") == int(r["player_id"])]
        if len(mine):
            t = mine["Team"].iloc[0]
            assert t == r["team"] or t not in r["bref_teams"].split("|"), (r, t)
    # the five returners keep the feed's team
    for season, pid, team in [("1996-97", 241, "ATL"), ("2008-09", 1502, "ORL"),
                              ("2010-11", 202419, "POR"), ("2013-14", 201858, "ATL"),
                              ("2021-22", 202328, "MIN")]:
        b = _served(season, False)
        assert b.loc[pd.to_numeric(b["PLAYER_ID"]) == pid, "Team"].iloc[0] == team, (season, pid)


def test_a_correction_moves_a_finished_season_only():
    frame = pd.DataFrame({"PLAYER_ID": [1630217, 1], "PLAYER_NAME": ["Desmond Bane", "X"],
                          "TEAM_ABBREVIATION": ["ORL", "BOS"]})
    out = utils.apply_season_team_corrections(frame, "2024-25")
    assert out["TEAM_ABBREVIATION"].tolist() == ["MEM", "BOS"]
    assert frame["TEAM_ABBREVIATION"].tolist() == ["ORL", "BOS"]          # not in place
    assert utils.apply_season_team_corrections(frame, "2024-25", playoffs=True)[
        "TEAM_ABBREVIATION"].tolist() == ["ORL", "BOS"]
    assert utils.apply_season_team_corrections(frame, utils.SEASONS[0])[
        "TEAM_ABBREVIATION"].tolist() == ["ORL", "BOS"]


def test_a_correction_never_reaches_the_live_season(monkeypatch):
    frame = pd.DataFrame({"PLAYER_ID": [1630217], "TEAM_ABBREVIATION": ["ORL"]})
    live = utils.SEASONS[0]
    monkeypatch.setattr(utils, "season_team_corrections",
                        lambda: {(live, "Regular Season"): {1630217: "MEM"},
                                 ("2024-25", "Regular Season"): {1630217: "MEM"}})
    assert utils.apply_season_team_corrections(frame, live)["TEAM_ABBREVIATION"].tolist() == ["ORL"]
    monkeypatch.setattr(utils, "season_is_live", lambda s: True)        # still being played
    assert utils.apply_season_team_corrections(frame, "2024-25")["TEAM_ABBREVIATION"].tolist() == ["ORL"]


def test_the_three_2025_traded_players_are_on_their_teams():
    b = _served("2024-25", False).set_index("PLAYER_ID")
    assert b.loc[1630217, "Team"] == "MEM"      # Desmond Bane
    assert b.loc[203484, "Team"] == "ORL"       # Kentavious Caldwell-Pope
    assert b.loc[1630175, "Team"] == "ORL"      # Cole Anthony


def test_every_correction_is_on_its_board():
    for r in _corrections():
        b = _served(r["season"], r["season_type"] == "Playoffs")
        row = b[pd.to_numeric(b["PLAYER_ID"], errors="coerce") == int(r["player_id"])]
        assert len(row) == 1, r
        assert row["Team"].iloc[0] == r["team"], r


def _per_game_page(rows):
    body = "".join(
        f'<tr><th data-stat="ranker">1</th>'
        f'<td data-stat="name_display" data-append-csv="{bid}"><a href="#">{name}</a></td>'
        f'<td data-stat="team_name_abbr">{team}</td><td data-stat="games">10</td></tr>'
        for bid, name, team in rows)
    return f'<table id="per_game_stats"><tbody>{body}</tbody></table>'


def test_the_checker_corrects_only_a_team_never_played_for(monkeypatch):
    chk = _load("check_season_teams", "scripts/check_season_teams.py")
    page = _per_game_page([("hancoda01", "Darrin Hancock", "3TM"), ("hancoda01", "Darrin Hancock", "MIL"),
                           ("hancoda01", "Darrin Hancock", "ATL"), ("hancoda01", "Darrin Hancock", "SAS"),
                           ("banede01", "Desmond Bane", "MEM"), ("jamesle01", "LeBron James", "LAL"),
                           ("moverxx01", "Mover Man", "2TM"), ("moverxx01", "Mover Man", "BOS"),
                           ("moverxx01", "Mover Man", "CHI")])
    # each team once, in the order of the first stint with it
    assert chk.stints(page)["hancoda01"] == ("Darrin Hancock", ["MIL", "ATL", "SAS"])
    feed = pd.DataFrame({"PLAYER_ID": [241, 1630217, 2544, 7],
                         "PLAYER_NAME": ["Darrin Hancock", "Desmond Bane", "LeBron James", "Mover Man"],
                         "TEAM_ABBREVIATION": ["ATL", "ORL", "LAL", "DEN"]})
    monkeypatch.setattr(utils, "fetch_league_stats", lambda s, t="Regular Season": feed)
    rows, unmatched = chk.check("2024-25", False, page, {"moverxx01": "BOS"})
    got = {r["player"]: (r["feed_team"], r["team"], r["note"]) for r in rows}
    # Hancock went back to Atlanta (and played its playoffs): a team he played
    # for is never corrected, whatever the table's last row says
    assert "Darrin Hancock" not in got
    assert got["Desmond Bane"][:2] == ("ORL", "MEM") and "never played for ORL" in got["Desmond Bane"][2]
    # a mover who played the postseason finished with that team
    assert got["Mover Man"][:2] == ("DEN", "BOS") and "postseason" in got["Mover Man"][2]
    assert "LeBron James" not in got and not unmatched


# ── 3. one career per player ──────────────────────────────────────────────────

def test_every_shared_name_has_a_label_per_player():
    labels = utils.career_labels()
    assert len(labels) >= 60 and len(set(labels.values())) == len(labels)
    assert labels[76616] == "Mike Dunleavy (1976-90)"
    assert labels[2399] == "Mike Dunleavy (2002-17)"
    assert labels[77144] == "Eddie Johnson (1977-87)" and labels[698] == "Eddie Johnson (1981-99)"
    # the same years take the last team
    assert {labels[203183], labels[203502]} == {"Tony Mitchell (2013-14, MIL)",
                                                "Tony Mitchell (2013-14, DET)"}
    assert 2544 not in labels                    # LeBron James: one player, his name


def test_a_label_finds_its_player():
    for pid, lab in utils.career_labels().items():
        assert utils.career_of(lab)[1] == pid, lab
    # last season's end year, a career still being played
    assert utils.career_of("Brandon Williams (2021-26)") == ("Brandon Williams", 1630314)
    assert utils.career_of("Eddie Johnson") is None
    assert utils.career_of("Tony Mitchell (2013-14)") is None       # two of them: says which
    assert utils.careers_named("Eddie Johnson") == ["Eddie Johnson (1977-87)",
                                                    "Eddie Johnson (1981-99)"]
    assert utils.careers_named("LeBron James") == []
    assert utils.latest_career("Brandon Williams") == ("Brandon Williams", 1630314)


def test_only_a_shared_name_is_relabelled():
    df = pd.DataFrame({"PLAYER_ID": [77144, 698, 2544], "Player": ["Eddie Johnson"] * 2 + ["LeBron James"]})
    assert utils.label_careers(df).tolist() == ["Eddie Johnson (1977-87)", "Eddie Johnson (1981-99)",
                                                "LeBron James"]


def test_each_namesake_takes_the_draft_before_his_debut():
    draft = pd.DataFrame({"player_norm": ["eddie johnson", "eddie johnson", "bobby jones",
                                          "mike dunleavy", "mike dunleavy", "lebron james"],
                          "draft_year": [1977, 1981, 1974, 1976, 2002, 2003]})
    assert utils.namesake_draft_years(draft) == {77144: 1977, 698: 1981, 77193: 1974,
                                                 76616: 1976, 2399: 2002}


def test_draft_classes_from_the_real_draft_table():
    """On the committed draft table: Charles Jones (1983-98) is the 1979 pick,
    not one of two 1983 Charles Joneses who never played; nobody's draft row
    goes to a career 46 years later (Nate Williams, 2022) or to one of two
    careers debuting the same season (Tony Mitchell, 2013)."""
    years = utils.namesake_draft_years(pd.read_parquet(ROOT / "cache" / utils.DRAFT_HISTORY_FILE))
    assert years[279] == 1979 and years[77178] == 1984
    assert 1631466 not in years and 203183 not in years and 203502 not in years
    assert years[77144] == 1977 and years[698] == 1981
    assert years[77193] == 1974                   # Bobby Jones, not the 1971 row
    assert years[78190] == 1968                   # a career that starts with the data (1973-74)


def test_a_label_is_one_career_in_search():
    sr = utils.fetch_player_full_career("Mike Dunleavy (1976-90)")
    jr = utils.fetch_player_full_career("Mike Dunleavy (2002-17)")
    assert len(sr) and all(int(s[:4]) <= 1989 for s in sr["Season"])
    assert len(jr) and all(int(s[:4]) >= 2002 for s in jr["Season"])
    # a plain shared name means the latest of its players to the Contract
    # Predictor (fetch_player_full_career), the one with the most games to Search
    assert utils.fetch_player_full_career("Mike Dunleavy")["Season"].tolist() == jr["Season"].tolist()
    assert utils.principal_career("Patrick Ewing") == "Patrick Ewing (1985-2002)"
    assert utils.principal_career("LeBron James") is None
    # 1985-86, both on the board: each his own row
    hawk = utils.fetch_player_full_career("Eddie Johnson (1977-87)").set_index("Season")
    king = utils.fetch_player_full_career("Eddie Johnson (1981-99)").set_index("Season")
    assert hawk.loc["1985-86", "Team"] != king.loc["1985-86", "Team"]
    assert king.loc["1985-86", "PTS"] == pytest.approx(18.7, abs=0.05)


def test_a_label_wears_its_own_face():
    assert "/77144.png" in utils.face_img("Eddie Johnson (1977-87)", "x")
    assert "/698.png" in utils.face_img("Eddie Johnson (1981-99)", "x")
    assert utils.face_img("George Johnson (1973-74)", "x") == ""      # no league id
    assert "/2544.png" in utils.face_img("LeBron James", "x")


def test_the_compare_trend_is_one_career(monkeypatch):
    # fetch_career_trend walks every season's board; the live one is never
    # asked for here: built from a stale disk copy it REBUILDS the live board
    # (a mutation run rewrote cache/raw_2026_27_v7_r64.parquet that way)
    real = utils.build_raw
    monkeypatch.setattr(utils, "build_raw",
                        lambda s, p=False: pd.DataFrame() if s == utils.SEASONS[0] else real(s, p))
    hawk = utils.fetch_career_trend(77144, num_seasons=30)
    king = utils.fetch_career_trend(698, num_seasons=30)
    assert hawk["Season"].iloc[0] == "1977-78" and hawk["Season"].iloc[-1] == "1986-87"
    assert king["Season"].iloc[0] == "1981-82" and king["Season"].iloc[-1] == "1998-99"


def test_a_hidden_column_reaches_the_panel_but_not_the_table(monkeypatch):
    out, seen = [], []
    monkeypatch.setattr(utils.st, "markdown", lambda body, **kw: out.append(body))
    df = pd.DataFrame({"Player": ["Eddie Johnson", "Eddie Johnson"], "Team": ["SAC", "2TM"],
                       "PLAYER_ID": [698, 77144]})

    def panel(rd):
        seen.append(rd["PLAYER_ID"])
        return f"<b>{rd['PLAYER_ID']}</b>"
    utils.html_table(df, detail=panel, detail_col="Player", hidden={"PLAYER_ID"})
    assert seen == [698, 77144]
    assert "PLAYER_ID" not in out[0] and ">698<" not in out[0].split("<b>")[0]


def _page_function(page: str, name: str, ns: dict):
    """A function lifted out of a Streamlit page (it runs top to bottom on
    import), its decorators dropped, defined in `ns`."""
    import ast
    src = (ROOT / "pages" / page).read_text(encoding="utf-8")
    fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == name)
    fn.decorator_list = []
    exec(compile(ast.Module(body=[fn], type_ignores=[]), page, "exec"), ns)
    return ns[name]


def _career_options():
    pool = pd.read_parquet(utils.all_seasons_path(0), columns=["PLAYER_ID", "Player"])
    return sorted(set(utils.label_careers(pool)))


def test_search_resolves_links_to_careers():
    ns = {"all_names": _career_options(), "careers_named": utils.careers_named,
          "career_of": utils.career_of, "principal_career": utils.principal_career,
          "player_param_key": utils.player_param_key, "normalize": utils.normalize}
    resolve = _page_function("Search.py", "_resolve_qs_name", ns)
    assert resolve("Eddie Johnson") == ["Eddie Johnson (1981-99)"]          # the most games
    assert resolve("Patrick Ewing") == ["Patrick Ewing (1985-2002)"]
    assert resolve("Eddie Johnson (1977-87)") == ["Eddie Johnson (1977-87)"]
    assert resolve("Brandon Williams (2021-26)") == ["Brandon Williams (2021-27)"]   # last season's years
    assert resolve("LeBron James") == ["LeBron James"]
    assert "Eddie Johnson" not in ns["all_names"]


def test_search_finds_a_careers_rows_by_id():
    ns = {"career_of": utils.career_of, "normalize": utils.normalize, "pd": pd}
    _page_function("Search.py", "_name_of", ns)
    rows_for = _page_function("Search.py", "_rows_for", ns)
    frame = pd.DataFrame({"PLAYER_ID": [698, 77144, 2544],
                          "Player": ["Eddie Johnson", "Eddie Johnson", "LeBron James"], "v": [1, 2, 3]})
    assert rows_for(frame, "Eddie Johnson (1977-87)")["v"].tolist() == [2]
    assert rows_for(frame, "Eddie Johnson (1981-99)")["v"].tolist() == [1]
    assert rows_for(frame, "LeBron James")["v"].tolist() == [3]


def test_a_playoff_board_panel_reads_playoff_lines():
    """The Rankings row panel on a PLAYOFF board shows the postseason's line,
    not the regular season's (Stephen Curry 2021-22)."""
    ns = {"SEASONS": utils.SEASONS, "season_is_live": utils.season_is_live,
          "fetch_league_stats": utils.fetch_league_stats,
          "bref_box_scores_on_disk": utils.bref_box_scores_on_disk,
          "fetch_bref_player_stats": utils.fetch_bref_player_stats,
          "_dc_path": utils._dc_path, "json": json,
          "_PG_KEEP": ("PTS", "REB", "AST", "MIN", "GP")}
    lookup = _page_function("Rankings.py", "_per_game_lookup", ns)
    po = utils.fetch_league_stats("2021-22", "Playoffs").set_index("PLAYER_NAME")
    rs = utils.fetch_league_stats("2021-22").set_index("PLAYER_NAME")
    got = lookup("2021-22", True)["Stephen Curry"]["PTS"]
    assert got == po.loc["Stephen Curry", "PTS"] and got != rs.loc["Stephen Curry", "PTS"]
    assert lookup(utils.SEASONS[0], True) == {}          # the live postseason: no fetch


def test_the_three_pages_go_by_career():
    """The pages are Streamlit scripts this suite does not run; what wires them
    to the helpers above is checked where it is written."""
    search = (ROOT / "pages" / "Search.py").read_text(encoding="utf-8")
    legacy = (ROOT / "pages" / "Legacy.py").read_text(encoding="utf-8")
    rankings = (ROOT / "pages" / "Rankings.py").read_text(encoding="utf-8")
    assert "get_all_player_names(careers=True)" in search
    assert "principal_career(qs_name)" in search and "_rows_for(_dist, player_name)" in search
    assert 'all_df["Player"] = label_careers(all_df)' in legacy
    assert "namesake_draft_years(draft_df)" in legacy
    assert 'hidden={"PLAYER_ID"}' in rankings and "_bkey(rd.get(\"Player\", \"\"), rd.get(\"PLAYER_ID\"))" in rankings
    assert '_shared_names = set(_df_all["Player"]' in rankings          # a namesake the slider hides
    assert 'df_row = df[pd.to_numeric(df["PLAYER_ID"], errors="coerce") == pid]' in rankings
    assert "_per_game_lookup(season, playoff_mode)" in rankings
    app = (ROOT / "app.py").read_text(encoding="utf-8")
    assert 'career_label(_sel["Player"], _sel.get("PID"))' in app      # the hub names one career
    assert 'player_id_map_full = dict(zip(label_careers(df)' in rankings
    assert 'display_fmt["MPG"] = display["MPG"].values' in rankings
