"""One row per player, one id per career, recorded salaries over estimates.
(2026-12-11, Barrett: "can we fix these", after the history round.)

Basketball-Reference's per-game tables, the only box scores before 1996-97,
were keyed by NAME, so the second player of a name in a season was dropped:
the 1985-86 Kings' Eddie Johnson (18.7 points a game) had no row, and both of
1988-89 Washington's Charles Joneses were one. The same name gave both players
one id, so Larry Johnson's career held another Larry Johnson's 1977-78.
Salary tables keyed by name priced both Charles Joneses at one figure, and
hand-entered estimates overruled Basketball-Reference's recorded salaries for
25 star seasons. The 2022-23 to 2024-25 postseasons had no board in the repo.

Nothing here calls a builder or the network: fetchers are patched, and the
scripts are imported without their network locks.
"""
from __future__ import annotations

import csv
import hashlib
import importlib.util
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import utils  # noqa: E402

BREF_ERA = [f"{y}-{str(y + 1)[-2:]}" for y in range(1973, 1996)]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _row(bid, name, team, g, pts, new_layout=True, cls=""):
    n, t, gg = (("name_display", "team_name_abbr", "games") if new_layout
                else ("player", "team_id", "g"))
    stats = "".join(f'<td data-stat="{s}">{v}</td>' for s, v in (
        ("mp_per_g", "30.0"), ("fga_per_g", "10.0"), ("fta_per_g", "3.0"), ("orb_per_g", "1.0"),
        ("drb_per_g", "3.0"), ("trb_per_g", "4.0"), ("ast_per_g", "2.0"), ("stl_per_g", "1.0"),
        ("blk_per_g", "0.5"), ("tov_per_g", "2.0"), ("pf_per_g", "2.5"), ("pts_per_g", pts)))
    return (f'<tr class="{cls}"><th data-stat="ranker">1</th>'
            f'<td data-stat="{n}" data-append-csv="{bid}"><a href="/players/x/{bid}.html">{name}</a></td>'
            f'<td data-stat="{t}">{team}</td><td data-stat="{gg}">{g}</td>{stats}</tr>')


_HEAD = "".join(f"<th>{h}</th>" for h in ("Rk", "Player", "Team", "G", "MP", "FGA", "FTA", "ORB", "DRB",
                                              "TRB", "AST", "STL", "BLK", "TOV", "PF", "PTS"))


def _page(*rows, comment=False):
    table = (f'<table id="per_game_stats"><thead><tr>{_HEAD}</tr></thead><tbody>'
             + "".join(rows) + "</tbody></table>")
    return f"<html><body>{'<!--' + table + '-->' if comment else table}</body></html>"


# ── the parser: one row per player ───────────────────────────────────────────

def test_two_players_of_one_name_are_two_rows():
    """1985-86: the Kings' Eddie Johnson and the Hawks-to-Sonics one, who was
    traded (a 2TM row and a row per team)."""
    html = _page(_row("johnsed03", "Eddie Johnson", "SAC", 82, "18.7"),
                 _row("johnsed02", "Eddie Johnson", "2TM", 71, "10.0"),
                 _row("johnsed02", "Eddie Johnson", "ATL", 39, "9.9", cls="partial_table"),
                 _row("johnsed02", "Eddie Johnson", "SEA", 32, "10.1", cls="partial_table"),
                 _row("jordami01", "Michael Jordan*", "CHI", 18, "22.7"))
    df = utils.parse_bref_per_game(html)
    assert len(df) == 3
    ej = df[df["PLAYER_NAME"] == "Eddie Johnson"].set_index("BREF_ID")
    assert ej.loc["johnsed03", ["TEAM_ABBREVIATION", "GP", "PTS"]].tolist() == ["SAC", 82, 18.7]
    assert ej.loc["johnsed02", ["TEAM_ABBREVIATION", "GP", "PTS"]].tolist() == ["2TM", 71, 10.0]
    assert "Michael Jordan" in set(df["PLAYER_NAME"])                 # the Hall of Fame star goes
    assert "PLAYER_ID" not in df.columns                              # identities come after
    # the postseason pages' older layout, and a table served in a comment
    old = utils.parse_bref_per_game(_page(_row("abdulka01", "Kareem Abdul-Jabbar*", "LAL", 14, "25.9",
                                                new_layout=False), comment=True))
    assert old[["BREF_ID", "PLAYER_NAME", "TEAM_ABBREVIATION", "GP", "PTS"]].values.tolist() == [
        ["abdulka01", "Kareem Abdul-Jabbar", "LAL", 14, 25.9]]


def test_a_stat_one_team_kept_counts_for_nobody():
    """1973-74 and 1974-75: Basketball-Reference has turnovers for Seattle's
    players alone (the league kept none until 1977-78). Charged to the Sonics
    only, they cost Spencer Haywood 2.2 points that no one else paid."""
    rows = [_row(f"p{i:02d}", f"Player {i}", "SEA" if i < 3 else "NYK", 70, "10.0") for i in range(8)]
    rows = [r if i < 3 else r.replace('<td data-stat="tov_per_g">2.0</td>', '<td data-stat="tov_per_g"></td>')
            for i, r in enumerate(rows)]
    df = utils.parse_bref_per_game(_page(*rows))
    assert (df["TOV"] == 0).all()                                  # 3 of 8 recorded: nobody
    full = utils.parse_bref_per_game(_page(*[_row(f"p{i:02d}", f"Player {i}", "SEA", 70, "10.0") for i in range(8)]))
    assert (full["TOV"] == 2.0).all()                              # a season that kept them
    for season in ("1973-74", "1974-75"):
        assert (pd.read_parquet(utils.bref_stats_path(season))["TOV"] == 0).all(), season


def test_a_traded_player_without_his_combined_row_refuses_the_page():
    """A layout that stopped marking the combined row would keep one team's
    part of his season and call it his season."""
    html = _page(_row("x01", "Traded Guy", "ATL", 30, "9.0"), _row("x01", "Traded Guy", "SEA", 20, "8.0"))
    with pytest.raises(ValueError):
        utils.parse_bref_per_game(html)
    assert utils.parse_bref_per_game("<html></html>").empty


# ── identities: the decisions, then the season's own feed, then the name ─────

def test_identities_follow_the_decisions_then_the_feed_then_the_name(monkeypatch):
    feed = pd.DataFrame({"PLAYER_ID": [202710, 1631260, 1, 2],
                         "PLAYER_NAME": ["Jimmy Butler III", "AJ Green", "Same Name", "Same Name"],
                         "TEAM_ABBREVIATION": ["MIA", "MIL", "BKN", "PHX"]})
    monkeypatch.setattr(utils, "_season_feed", lambda season: feed if season == "2022-23" else pd.DataFrame())
    monkeypatch.setattr(utils, "bref_player_id_decisions", lambda: {"decided01": 77144})
    df = pd.DataFrame({"BREF_ID": ["butleji01", "greenaj01", "samena01", "samena02", "decided01", "nobody01"],
                       "PLAYER_NAME": ["Jimmy Butler", "A.J. Green", "Same Name", "Same Name",
                                       "Jimmy Butler", "Nobody Atall"],
                       "TEAM_ABBREVIATION": ["MIA", "MIL", "BRK", "PHO", "MIA", "MIA"]})
    ids, names = utils.bref_table_identities(df, "2022-23")
    assert ids[:4] == [202710, 1631260, 1, 2]                 # feed, either team-code dialect
    assert names[:4] == ["Jimmy Butler III", "AJ Green", "Same Name", "Same Name"]
    assert ids[4] == 77144 and names[4] == "Jimmy Butler"     # a decision outranks the feed
    assert ids[5] == utils.bref_player_id("Nobody Atall") and names[5] == "Nobody Atall"
    # a match on another team is somebody else: the name decides nothing
    wrong_team = df.iloc[[0]].assign(TEAM_ABBREVIATION="DEN")
    assert utils.bref_table_identities(wrong_team, "2022-23")[1] == ["Jimmy Butler"]
    # before 1996-97 there is no feed: the decisions, else the static list
    ids, names = utils.bref_table_identities(df.iloc[[0, 4]], "1985-86")
    assert ids == [utils.bref_player_id("Jimmy Butler"), 77144] and names == ["Jimmy Butler"] * 2


def test_a_postseason_table_writes_teams_as_its_season_does(monkeypatch):
    """Basketball-Reference's BRK and PHO are the feed's BKN and PHX, season
    by season: 2003-04's feed writes New Orleans NOH, and BBREF_TO_NBA would
    have made it NOP."""
    feed = pd.DataFrame({"PLAYER_ID": [1, 2, 3, 4], "PLAYER_NAME": list("ABCD"),
                         "TEAM_ABBREVIATION": ["BKN", "PHX", "NOH", "LAL"]})
    monkeypatch.setattr(utils, "_season_feed", lambda s: feed if s == "2003-04" else pd.DataFrame())
    df = pd.DataFrame({"TEAM_ABBREVIATION": ["BRK", "PHO", "NOH", "2TM", "LAL"]})
    assert utils.bref_table_teams(df, "2003-04") == ["BKN", "PHX", "NOH", "2TM", "LAL"]
    assert utils.bref_table_teams(df, "1985-86") == ["BRK", "PHO", "NOH", "2TM", "LAL"]


def test_a_name_takes_only_the_id_of_a_player_with_that_name():
    """The NBA list's lookup is a regex search: "Ron Williams" found Aaron
    Williams first and "Ron Davis" Baron Davis, so their 1970s seasons sat in
    those careers on the hub. Accents aside, only an equal name counts."""
    assert utils.bref_player_id("Ron Williams") == 78567
    assert utils.bref_player_id("Ron Davis") == 76534
    assert utils.bref_player_id("Dražen Petrović") == 77845          # the list writes it in ASCII
    assert utils.bref_player_id("Michael Jordan") == 893
    assert utils.bref_player_id("Nobody Atall") < 0                  # made up, and stable
    assert utils.bref_player_id("Nobody Atall") == utils.bref_player_id("Nobody Atall")


def test_each_id_decision_holds_to_its_evidence():
    """data/bref_player_ids.csv: a player of the era who continues into
    1996-97 takes the NBA feed's id for his 1996-97 row (Basketball-Reference
    and the feed agree on his team, games and points); his namesake takes the
    NBA list's other id for the name, one the feed never carries; three
    George Johnsons with three such ids get ids of their own."""
    rows = list(csv.DictReader(l for l in open(ROOT / "data" / "bref_player_ids.csv", encoding="utf-8")
                               if l.strip() and not l.startswith("#")))
    assert len(rows) == len(utils.bref_player_id_decisions()) == 24
    b97 = pd.read_parquet(utils.bref_stats_path("1996-97"))
    f97 = pd.read_parquet(ROOT / "cache" / "league_stats_1996_97.parquet")
    feed_ids = set()
    for f in (ROOT / "cache").glob("league_stats_*.parquet"):
        if "playoff" not in f.name:
            feed_ids |= set(pd.read_parquet(f, columns=["PLAYER_ID"])["PLAYER_ID"].astype(int))
    import re
    from nba_api.stats.static import players as static
    for r in rows:
        bid, pid = r["bref_id"], int(r["player_id"])
        m = re.search(r"\((?:([A-Z]{3}), )?(\d+) games, ([\d.]+)", r["evidence"])
        if "is the NBA feed's" in r["evidence"]:
            mine = b97[b97["BREF_ID"] == bid]
            assert len(mine) == 1 and int(mine["GP"].iloc[0]) == int(m.group(2)), r
            assert abs(float(mine["PTS"].iloc[0]) - float(m.group(3))) < 0.05, r
            twin = f97[f97["PLAYER_ID"] == pid]
            assert len(twin) == 1 and int(twin["GP"].iloc[0]) == int(m.group(2)), r
            assert int(mine["PLAYER_ID"].iloc[0]) == pid, r         # and the table carries it
        elif r["player"] == "George Johnson":
            assert pid == -(int(hashlib.md5(("bref:" + bid).encode()).hexdigest()[:12], 16) % 10 ** 9)
            assert not {p["id"] for p in static.find_players_by_full_name("George Johnson")} & feed_ids
        else:
            assert pid in {p["id"] for p in static.find_players_by_full_name(r["player"])}, r
            assert pid not in feed_ids, r


# ── salary tables: a player's own figure, by Basketball-Reference's id ───────

def test_two_of_one_name_on_one_page_are_priced_by_id_or_not_at_all():
    """1988-89 Washington paid one Charles Jones $300,000 and the other
    $100,000; the name alone priced both at the last one read."""
    rows = {"WSB": [("Charles Jones", 300_000.0, "jonesch02"), ("Charles Jones", 100_000.0, "jonesch01"),
                    ("Bernard King", 1_100_000.0, "kingbe01")],
            "GSW": [], "NJN": [("Waived Guy", 400_000.0, "waived01")], "SAC": [("Waived Guy", 200_000.0, "waived01")]}
    table = utils.bref_salary_table(rows)
    assert pd.isna(table["charles jones"]["WSB"])
    assert table["bref:jonesch02"] == {"WSB": 300_000.0} and table["bref:jonesch01"] == {"WSB": 100_000.0}
    at = utils.bref_salary_lookup(table)
    assert at("Charles Jones", "WSB", bref_id="jonesch02") == 300_000.0
    assert at("Charles Jones", "WSB", bref_id="jonesch01") == 100_000.0
    assert at("Charles Jones", "WSB", sole=True) is None         # the name cannot say which
    # ...not even when another page names him too: his own page is the one that cannot say
    two = utils.bref_salary_lookup({"charles jones": {"WSB": float("nan"), "POR": 400_000.0}})
    assert two("Charles Jones", "WSB", sole=True) is None
    assert two("Charles Jones", "POR", sole=True) == 400_000.0
    assert at("Charles Jones", "WAS", bref_id="jonesch02") == 300_000.0   # either dialect
    # his own pages, by the name's rules and no `sole` needed: his team's page,
    # else (a trade) the larger of the teams he played for, else one figure
    # every page of his agrees on (1991-92 Bob Thornton: Utah's page does not
    # list him, Minnesota's $335,000 does), else unknown
    assert at("Waived Guy", "SAC", bref_id="waived01") == 200_000.0
    assert at("Waived Guy", "2TM", bref_id="waived01", teams={"NJN", "SAC"}) == 400_000.0
    assert at("Waived Guy", "2TM", bref_id="waived01") is None          # pages disagree, none named
    assert at("Waived Guy", "LAL", bref_id="waived01") is None
    assert at("Waived Guy", "2TM", bref_id="waived01", teams={"LAL", "BOS"}) is None
    thornton = utils.bref_salary_lookup({"bob thornton": {"MIN": 335_000.0}, "bref:thornbo01": {"MIN": 335_000.0}})
    assert thornton("Bob Thornton", "UTA", bref_id="thornbo01") == 335_000.0
    # an id the table does not hold falls back to the name rules
    assert at("Bernard King", "WSB", sole=True, bref_id="notthere01") == 1_100_000.0


def test_a_hand_entered_estimate_never_overrules_a_recorded_salary(monkeypatch):
    """_build_raw_live on a planted 1989-90 table: Basketball-Reference's
    $3.75M for Patrick Ewing, not the estimate's $2.75M; an estimate fills
    only a player nothing records, and never one of two of a name; two
    namesakes are priced from their own entries by id."""
    n = 7
    stats = pd.DataFrame({
        "PLAYER_ID": list(range(1, n + 1)),
        "BREF_ID": ["ewingpa01", "robinda01", "smithch01", "smithch02", "nobody01", "twin01", "twin02"],
        "PLAYER_NAME": ["Patrick Ewing", "David Robinson", "Charles Smith", "Charles Smith", "No Body",
                        "Twin Name", "Twin Name"],
        "TEAM_ABBREVIATION": ["NYK", "SAS", "LAC", "BOS", "SAS", "DEN", "UTA"],
        "GP": [82, 82, 78, 60, 50, 40, 40], "MIN": [38.6, 36.6, 34.0, 8.0, 10.0, 9.0, 9.0],
        "PTS": [28.6, 24.3, 21.1, 2.9, 3.0, 3.0, 3.0]})
    for c in ("AST", "OREB", "DREB", "BLK", "STL", "TOV", "PF"):
        stats[c] = 1.0
    stats["FGA"], stats["FTA"] = 10.0, 3.0
    bref = {"patrick ewing": {"NYK": 3_750_000.0}, "charles smith": {"LAC": 1_000_000.0, "BOS": 200_000.0},
            "bref:ewingpa01": {"NYK": 3_750_000.0}, "bref:smithch01": {"LAC": 1_000_000.0},
            "bref:smithch02": {"BOS": 200_000.0}}
    est = {"patrick ewing": 2_750_000, "david robinson": 2_500_000, "charles smith": 9_000_000,
           "twin name": 5_000_000}
    monkeypatch.setitem(utils.HISTORICAL_SALARY_ESTIMATES, "1989-90", est)
    monkeypatch.setattr(utils, "fetch_league_stats", lambda s, t="Regular Season": pd.DataFrame())
    monkeypatch.setattr(utils, "fetch_bref_player_stats", lambda s, playoffs=False: stats.copy())
    monkeypatch.setattr(utils, "fetch_salaries", lambda y: pd.DataFrame())
    monkeypatch.setattr(utils, "fetch_hoopshype_salaries", lambda s: {})
    monkeypatch.setattr(utils, "fetch_bref_salaries", lambda s: dict(bref))
    monkeypatch.setattr(utils, "traded_stint_teams", lambda s: {})
    monkeypatch.setattr(utils, "_merge_provisional_box_scores", lambda st, s: st)
    monkeypatch.setattr(utils, "fetch_dlebron", lambda s: {})
    monkeypatch.setattr(utils, "fetch_defense_blend", lambda s: {})
    monkeypatch.setattr(utils, "_atomic_to_parquet", lambda df, path: None)
    out = utils._build_raw_live("1989-90")
    sal = {(r["Player"], r["Team"]): r["salary"] for _, r in out.iterrows()}
    assert sal[("Patrick Ewing", "NYK")] == 3_750_000.0          # recorded, not 2.75M
    assert sal[("David Robinson", "SAS")] == 2_500_000.0         # nothing records him: the estimate
    assert sal[("Charles Smith", "LAC")] == 1_000_000.0 and sal[("Charles Smith", "BOS")] == 200_000.0
    assert sal[("No Body", "SAS")] == 0.0                        # unknown
    marked = {(r["Player"], r["Team"]): bool(r["salary_estimate"]) for _, r in out.iterrows()}
    assert marked[("David Robinson", "SAS")] and not marked[("Patrick Ewing", "NYK")]
    assert not marked[("Charles Smith", "LAC")] and not marked[("Twin Name", "DEN")]
    assert sal[("Twin Name", "DEN")] == 0.0 and sal[("Twin Name", "UTA")] == 0.0   # whose estimate?
    assert not any("1989-90" == s for s in utils.SALARY_SUPPLEMENT)  # the estimates left it


# ── what a page says about a season most of whose salaries are not on record ─

def test_the_coverage_note_counts_the_board():
    f = pd.DataFrame({"Player": ["Patrick Ewing", "A", "B", "C", "D"],
                      "salary": [3_750_000.0, 0.0, 0.0, 0.0, 0.0]})
    note = utils.salary_coverage_note("1989-90", f)
    assert note.startswith("Salaries are known for only 1 of the 5 players here in 1989-90;")
    assert "estimate" not in note
    # an estimate by the build's mark (salary_estimate), never by its value
    est = f.assign(salary=[2_750_000.0, 0.0, 0.0, 0.0, 0.0], salary_estimate=[True] + [False] * 4)
    assert "(1 of them an estimate, not a recorded figure)" in utils.salary_coverage_note("1989-90", est)
    same_value = f.assign(salary=[2_750_000.0, 0.0, 0.0, 0.0, 0.0])
    assert "estimate" not in utils.salary_coverage_note("1989-90", same_value)
    assert utils.salary_coverage_note("1989-90", f.assign(salary=[1.0, 1.0, 1.0, 0.0, 0.0])) is None
    assert utils.salary_coverage_note(utils.SEASONS[0], f) is None          # the live board
    assert utils.salary_coverage_note("1975-76", f.assign(salary=0.0)).startswith("No player here")
    for text in (note, utils.salary_coverage_note("1975-76", f.assign(salary=0.0))):
        assert "—" not in text and "$" not in text and text.isascii()
    assert utils.season_runs(["1986-87", "1973-74", "1974-75", "1975-76", "1989-90"]) == \
        "1973-74 to 1975-76, 1986-87 and 1989-90"
    assert utils.season_runs(["1986-87", "1989-90"]) == "1986-87 and 1989-90"
    assert utils.season_runs(["1989-90"]) == "1989-90" and utils.season_runs([]) == ""


def test_no_page_still_says_every_season_before_1990_shows_zero():
    """The old note said figures before 1990 covered the ~10 best-paid stars
    and everyone else "show[ed] $0 salary": false since Basketball-Reference
    priced 64 to 93% of every season from 1984-85 but two, and since an
    unknown salary shows a dash."""
    assert not hasattr(utils, "PRE_1990_SALARY_NOTE")
    for page in ("Rankings.py", "Team_Analysis.py", "Search.py"):
        src = (ROOT / "pages" / page).read_text(encoding="utf-8")
        assert "PRE_1990_SALARY_NOTE" not in src and "_is_pre_1990" not in src, page
        assert "salary_coverage_note(" in src or "sparse_salary_seasons(" in src, page


# ── the rebuild compares one man with one man ────────────────────────────────

def test_a_merged_row_split_in_two_is_one_kept_and_one_added():
    rh = _load("_rebuild_history_split", "scripts/rebuild_history.py")
    old = pd.DataFrame({"Player": ["Eddie Johnson", "Other Guy"], "Team": ["2TM", "BOS"],
                        "PLAYER_ID": [698, 7], "barrett_score": [10.0, 5.0], "salary": [400_000.0, 1e6]})
    new = pd.DataFrame({"Player": ["Eddie Johnson", "Eddie Johnson", "Other Guy"], "Team": ["2TM", "SAC", "BOS"],
                        "PLAYER_ID": [77144, 698, 7], "barrett_score": [10.0, 18.0, 5.0],
                        "salary": [400_000.0, 650_000.0, 1e6]})
    c = rh.compare(old, new)
    assert c["vanished"] == [] and c["added"] == 1 and c["max_move"] == 0.0
    assert c["id_changed"] == ["Eddie Johnson | 2TM 698->77144"]
    assert rh.verdict(c) == []
    # two of one name on ONE team (1988-89 Washington): the games say which is which
    old = pd.DataFrame({"Player": ["Charles Jones"], "Team": ["WSB"], "GP": [53], "PLAYER_ID": [279],
                        "barrett_score": [3.0], "salary": [100_000.0]})
    new = pd.DataFrame({"Player": ["Charles Jones"] * 2, "Team": ["WSB"] * 2, "GP": [53, 43],
                        "PLAYER_ID": [279, 77178], "barrett_score": [3.0, 5.8], "salary": [100_000.0, 300_000.0]})
    c = rh.compare(old, new)
    assert c["vanished"] == [] and c["added"] == 1 and c["max_move"] == 0.0, c
    assert c["salary_moves"] == [] and rh.verdict(c) == []


def test_the_seeding_guard_wants_every_box_score_table_production_reads(monkeypatch, capsys):
    """Search reads Basketball-Reference's table for every season whose
    league feed is empty (before 1996-97) or absent (the 2022-23 to 2024-25
    postseasons): without it on Render, every box score reads 0.0."""
    ccs = _load("_check_cache_seeding_v4", "scripts/check_cache_seeding.py")
    real = ccs.tracked()
    for need in (f"cache/{utils.bref_stats_path('1985-86').name}",
                 f"cache/{utils.bref_stats_path('1985-86', True).name}",
                 f"cache/{utils.bref_stats_path('2023-24', True).name}"):
        assert need in real, need
        monkeypatch.setattr(ccs, "tracked", lambda need=need: real - {need})
        assert ccs.main() == 1
        assert need in capsys.readouterr().out.split("FAIL:")[-1]


# ── Search's career: each of two namesakes keeps his own box score ───────────

def test_a_namesakes_box_score_is_his_own():
    stats = pd.DataFrame({"PLAYER_ID": [77144, 698], "PLAYER_NAME": ["Eddie Johnson", "Eddie Johnson"],
                          "PTS": [10.0, 18.7]})
    mask = stats["PLAYER_NAME"] == "Eddie Johnson"
    assert utils._own_stat_row(stats, mask, 698)["PTS"] == 18.7
    assert utils._own_stat_row(stats, mask, 77144)["PTS"] == 10.0
    assert utils._own_stat_row(stats, mask, None)["PTS"] == 10.0          # no id: the first
    assert utils._own_stat_row(stats, mask, 5)["PTS"] == 10.0
    assert utils._own_stat_row(stats, stats["PLAYER_NAME"] == "Nobody", 698) is None


def test_the_season_distribution_counts_each_namesake_once(monkeypatch):
    raw = pd.DataFrame({"PLAYER_ID": [77144, 698, 3], "PLAYER_NAME": ["Eddie Johnson", "Eddie Johnson", "X Y"],
                        "PTS": [10.0, 18.7, 5.0], "AST": [1.0] * 3, "OREB": [1.0] * 3, "DREB": [1.0] * 3,
                        "BLK": [0.0] * 3, "STL": [0.0] * 3, "TOV": [0.0] * 3, "PF": [0.0] * 3})
    board = pd.DataFrame({"PLAYER_ID": [698, 77144, 3], "Player": ["Eddie Johnson", "Eddie Johnson", "X Y"],
                          "d_lebron": [0.0] * 3, "efficiency_adj": [0.0] * 3, "avail_mult": [1.0] * 3})
    monkeypatch.setattr(utils, "fetch_league_stats", lambda s, t="Regular Season": pd.DataFrame())
    monkeypatch.setattr(utils, "fetch_bref_player_stats", lambda s, playoffs=False: raw.copy())
    monkeypatch.setattr(utils, "build_raw", lambda s, p=False: board.copy())
    monkeypatch.setattr(utils, "apply_rankings", lambda df: df)
    out = utils.fetch_season_component_distribution.__wrapped__("1985-86")
    assert len(out) == 3
    got = dict(zip(out["PLAYER_ID"], out["Scoring"]))
    assert got == {698: 18.7, 77144: 10.0, 3: 5.0}


# ── the committed tables ─────────────────────────────────────────────────────

def _v3(season, po):
    f = ROOT / "cache" / f"bref_stats_v3_{season}{'_playoff' if po else ''}.parquet"
    return utils.bref_names_repaired(pd.read_parquet(f))


def _keys(df, col="BREF_NAME"):
    names = df[col] if col in df.columns else df["PLAYER_NAME"]
    return [(str(n), str(t), int(g), round(float(p), 1))
            for n, t, g, p in zip(names, df["TEAM_ABBREVIATION"], df["GP"], df["PTS"])]


def test_every_table_before_1996_97_keeps_each_player_once_and_loses_nobody():
    """Against the v3 tables: every row kept, and exactly the 27 players the
    name merged away added (George, Eddie and Larry Johnson's seasons, the
    Charles Joneses, Charles Smiths and Michael Smiths)."""
    added = []
    for season in BREF_ERA:
        for po in (False, True):
            new = pd.read_parquet(utils.bref_stats_path(season, po))
            assert not new["BREF_ID"].duplicated().any(), (season, po)
            assert not new["PLAYER_ID"].duplicated().any(), (season, po)    # one id, one man
            have, old = set(_keys(new)), _v3(season, po)
            assert not [k for k in _keys(old, "PLAYER_NAME") if k not in have], (season, po)
            was = set(_keys(old, "PLAYER_NAME"))
            added += [(season, po) + k for k in _keys(new) if k not in was]
    assert len(added) == 27
    assert ("1985-86", False, "Eddie Johnson", "SAC", 82, 18.7) in added
    assert ("1988-89", False, "Charles Jones", "WSB", 43, 2.6) in added
    assert {a[2] for a in added} == {"George Johnson", "Eddie Johnson", "Charles Jones",
                                     "Charles Smith", "Michael Smith"}


def test_one_career_keeps_one_id_across_the_1996_97_seam():
    """Basketball-Reference's 1996-97 table carries the NBA feed's ids; every
    player in it and in 1995-96 carries the same id in both."""
    a = pd.read_parquet(utils.bref_stats_path("1995-96"))
    b = pd.read_parquet(utils.bref_stats_path("1996-97"))
    both = a.merge(b, on="BREF_ID", suffixes=("_95", "_96"))
    assert len(both) == 350                  # everyone in both tables
    assert (both["PLAYER_ID_95"] == both["PLAYER_ID_96"]).all(), \
        both.loc[both["PLAYER_ID_95"] != both["PLAYER_ID_96"], ["BREF_NAME_95", "PLAYER_ID_95", "PLAYER_ID_96"]]
    feed = pd.read_parquet(ROOT / "cache" / "league_stats_1996_97.parquet")
    assert set(b["PLAYER_ID"]) <= set(feed["PLAYER_ID"]) | {utils.bref_player_id(n) for n in b["PLAYER_NAME"]}
    lj = pd.read_parquet(utils.bref_stats_path("1977-78"))
    assert lj.loc[lj["BREF_ID"] == "johnsla01", "PLAYER_ID"].tolist() == [77156]   # not Grandmama's 913


@pytest.mark.parametrize("season", ["2003-04", "2022-23", "2023-24", "2024-25"])
def test_a_postseason_from_basketball_reference_reads_as_its_season(season):
    """Each player's id and spelling are the season's own feed's: no made-up
    id (the 2003-04 board gave five players one), and the name the regular
    season shows (Jimmy Butler III, AJ Green, Slava Medvedenko)."""
    po = pd.read_parquet(utils.bref_stats_path(season, True))
    feed = pd.read_parquet(ROOT / "cache" / f"league_stats_{season.replace('-', '_')}.parquet")
    canon = utils._name_canon_map()
    c = lambda n: canon.get(str(n), str(n))
    by_id = {int(i): c(n) for i, n in zip(feed["PLAYER_ID"], feed["PLAYER_NAME"])}
    assert (po["PLAYER_ID"] > 0).all(), po.loc[po["PLAYER_ID"] <= 0, "PLAYER_NAME"].tolist()
    on_feed = po[po["PLAYER_ID"].isin(by_id)]
    assert [c(n) for n in on_feed["PLAYER_NAME"]] == [by_id[int(i)] for i in on_feed["PLAYER_ID"]]
    # the few the feed lacks are named in the NBA's own list under that id
    from nba_api.stats.static import players as static
    for n, i in zip(po.loc[~po["PLAYER_ID"].isin(by_id), "PLAYER_NAME"], po.loc[~po["PLAYER_ID"].isin(by_id), "PLAYER_ID"]):
        assert int(i) in {p["id"] for p in static.find_players_by_full_name(n)}, (n, i)
    assert len(po) >= 180 and po["TEAM_ABBREVIATION"].nunique() == 16
    assert set(po["TEAM_ABBREVIATION"]) <= set(feed["TEAM_ABBREVIATION"])      # BKN, not BRK


def test_the_season_in_progress_keeps_its_v3_table_and_reading(monkeypatch, tmp_path):
    """The nightly refreshes and stages bref_stats_v3_<live season>, and its
    readers expect Basketball-Reference's spellings and team codes: the
    provisional box scores check their codes (BRK) against this frame's. A
    finished season reads one row per player, with the feed's codes."""
    live = utils.SEASONS[0]
    assert utils.bref_stats_path(live).name == f"bref_stats_v3_{live}.parquet"
    assert utils.bref_stats_path("1985-86").name == "bref_stats_v4_1985-86.parquet"
    html = _page(_row("aaaa01", "Same Name", "BRK", 10, "5.0"), _row("aaaa02", "Same Name", "PHO", 12, "9.0"),
                 _row("bbbb01", "Other Guy", "BRK", 20, "7.0"))

    class R:
        status_code = 200
    monkeypatch.setattr(utils.requests, "get", lambda *a, **k: R())
    monkeypatch.setattr(utils, "_html_text", lambda r: html)
    monkeypatch.setattr(utils, "_dc_fresh", lambda *a, **k: False)
    monkeypatch.setattr(utils, "_dc_path", lambda name: tmp_path / name)
    monkeypatch.setattr(utils, "_season_feed", lambda s: pd.DataFrame(
        {"PLAYER_ID": [7, 8], "PLAYER_NAME": ["Same Name", "Other Guy"], "TEAM_ABBREVIATION": ["PHX", "BKN"]}))
    old = utils.fetch_bref_player_stats.__wrapped__(live)
    assert "BREF_ID" not in old.columns and list(old["TEAM_ABBREVIATION"]) == ["BRK", "BRK"]   # by name, as before
    new = utils.fetch_bref_player_stats.__wrapped__("2022-23")
    assert sorted(new["BREF_ID"]) == ["aaaa01", "aaaa02", "bbbb01"]
    assert sorted(new["TEAM_ABBREVIATION"]) == ["BKN", "BKN", "PHX"]


def test_the_rankings_panel_leaves_a_shared_name_out():
    """Rankings' row panel looks a per-game line up by name alone: with two
    Eddie Johnsons in 1985-86 each would show the other's. Run the page's lines."""
    import textwrap
    src = (ROOT / "pages" / "Rankings.py").read_text(encoding="utf-8")
    start = src.index('    shared = set(src["PLAYER_NAME"]')
    end = src.index("if str(n) not in shared}", start) + len("if str(n) not in shared}")
    code = textwrap.dedent(src[start:end]).replace("return {", "out = {")
    planted = pd.DataFrame({"PLAYER_NAME": ["Eddie Johnson", "Eddie Johnson", "X Y"], "PTS": [10.0, 18.7, 5.0]})
    ns = {"src": planted, "keep": ["PTS"]}
    exec(code, ns)
    assert ns["out"] == {"X Y": {"PTS": 5.0}}


# ── the rebuilt boards ───────────────────────────────────────────────────────

def _board(season, po=False):
    return utils._apply_name_canon(pd.read_parquet(utils._raw_disk_path(season, po)))


def test_the_boards_keep_both_namesakes_with_their_own_ids_and_pay():
    b = _board("1985-86")
    ej = b[b["Player"] == "Eddie Johnson"].set_index("Team")
    assert set(ej.index) == {"SAC", "2TM"} and set(ej["PLAYER_ID"]) == {698, 77144}
    assert ej.loc["SAC", "PLAYER_ID"] == 698                     # the one who played on, as the feed has him
    w = _board("1988-89")
    cj = w[(w["Player"] == "Charles Jones") & (w["Team"] == "WSB")].set_index("GP")
    assert cj.loc[43, "salary"] == 300_000.0 and cj.loc[53, "salary"] == 100_000.0   # by id, his own
    for season in BREF_ERA:
        for po in (False, True):
            d = pd.read_parquet(utils._raw_disk_path(season, po))
            v4 = pd.read_parquet(utils.bref_stats_path(season, po))
            assert utils._raw_disk_path(season, po).name.endswith(f"_{utils.BOARD_REV}.parquet"), (season, po)
            assert len(d) == len(v4) and not d["PLAYER_ID"].duplicated().any(), (season, po)


def test_recorded_salaries_win_and_estimates_only_fill():
    def pay(season, name):
        b = _board(season)
        return b.loc[b["Player"] == name, "salary"].tolist()
    assert pay("1989-90", "Patrick Ewing") == [3_750_000.0]      # the estimate said 2.75M
    assert pay("1983-84", "Magic Johnson") == [460_000.0]        # the estimate said 1.2M
    assert pay("1986-87", "Michael Jordan") == [737_500.0]       # the estimate said 630,000
    assert pay("1983-84", "Moses Malone") == [2_200_000.0]       # nothing records him: the estimate


@pytest.mark.parametrize("season", ["2022-23", "2023-24", "2024-25"])
def test_the_new_postseason_boards_read_as_their_seasons(season):
    po, reg = _board(season, True), _board(season)
    assert utils._raw_disk_path(season, True).name.endswith(f"_playoff_p4_v7_{utils.BOARD_REV}.parquet")
    assert len(po) >= 180 and po["Team"].nunique() == 16
    assert set(po["Team"]) <= set(reg["Team"])                                  # BKN, PHX
    ids = dict(zip(reg["PLAYER_ID"], reg["Player"]))
    same = po[po["PLAYER_ID"].isin(ids)]
    assert len(same) >= len(po) - 3
    assert all(ids[i] == n for i, n in zip(same["PLAYER_ID"], same["Player"]))   # one spelling
    assert po["barrett_score"].between(-10, 60).all() and po["avail_mult"].between(0.3, 1.0).all()
    priced = (pd.to_numeric(po["salary"], errors="coerce").fillna(0) > 0).mean()
    assert priced > 0.9


# ── from the review (2026-12-11) ─────────────────────────────────────────────

def test_a_suffix_is_the_same_man_and_a_longer_name_is_not():
    """The live season's own table writes Walter Clayton, Robert Williams and
    DaRon Holmes; the NBA's list adds Jr., III and II. The first, stricter
    rule gave all three made-up ids; Aaron Williams must stay somebody else."""
    assert utils.bref_player_id("Walter Clayton") == 1642383
    assert utils.bref_player_id("Robert Williams") == 1629057
    assert utils.bref_player_id("DaRon Holmes") == 1641747
    assert utils.bref_player_id("Ron Williams") == 78567 and utils.bref_player_id("Ron Davis") == 76534


def test_a_postseason_built_from_basketball_reference_never_asks_the_nba(monkeypatch, tmp_path):
    """2022-23 to 2024-25: no playoff feed on disk, a committed table. The
    Contract Predictor asks for a playoff career on every run, and the blocking
    fetch cost up to ~50 s a season on Render."""
    asked = []
    monkeypatch.setattr(utils, "_league_stats_live", lambda *a: asked.append(a) or pd.DataFrame({"x": [1]}))
    for season in ("2022-23", "2023-24", "2024-25"):
        assert utils.fetch_league_stats.__wrapped__(season, "Playoffs").empty
    assert asked == []
    monkeypatch.setattr(utils, "_dc_path", lambda name: tmp_path / name)      # no table either: ask
    utils.fetch_league_stats.__wrapped__("2022-23", "Playoffs")
    assert asked and asked[0][:2] == ("2022-23", "Playoffs")


def test_the_note_counts_the_estimates_the_build_applied():
    """By the build's own mark, not by value: 1989-90 Jordan's, Hakeem's and
    Robinson's $2.5M are recorded on their teams' pages AND equal the estimate."""
    f = pd.DataFrame({"Player": ["Michael Jordan", "A", "B", "C", "D"],
                      "salary": [2_500_000.0, 0.0, 0.0, 0.0, 0.0],
                      "salary_estimate": [False, False, False, False, False]})
    assert "estimate" not in utils.salary_coverage_note("1989-90", f)
    assert "(1 of them an estimate, not a recorded figure)" in utils.salary_coverage_note("1989-90", f.assign(
        salary_estimate=[True, False, False, False, False]))
    assert "(2 of them estimates, not recorded figures)" in utils.salary_coverage_note("1989-90", f.assign(
        salary=[2_500_000.0, 1.0, 0.0, 0.0, 0.0], salary_estimate=[True, True, False, False, False]))
    b = _board("1989-90")
    assert "salary_estimate" in b.columns and not b["salary_estimate"].any()      # all 65 recorded
    h = _board("1986-87")
    assert h.loc[h["Player"] == "Hakeem Olajuwon", ["salary", "salary_estimate"]].values.tolist() == [[1_500_000.0, True]]


def test_no_player_before_1996_97_carries_a_later_namesakes_id():
    """Mike Dunleavy's 1976-90 sat under his son's id (2399), and three more.
    Where the NBA's list holds another id for the name, one its feed never
    carries, a player who did not continue into 1996-97 is not the feed's man."""
    from nba_api.stats.static import players as static
    era = {}
    for season in BREF_ERA:
        for po in (False, True):
            t = pd.read_parquet(utils.bref_stats_path(season, po), columns=["BREF_ID", "PLAYER_NAME", "PLAYER_ID"])
            era.update({b: (n, int(i)) for b, n, i in zip(t["BREF_ID"], t["PLAYER_NAME"], t["PLAYER_ID"])})
    seam = set(pd.read_parquet(utils.bref_stats_path("1996-97"), columns=["BREF_ID"])["BREF_ID"])
    feed = set()
    for f in (ROOT / "cache").glob("league_stats_*.parquet"):
        if "playoff" not in f.name:
            feed |= set(pd.read_parquet(f, columns=["PLAYER_ID"])["PLAYER_ID"].astype(int))
    bad = []
    for b, (n, i) in era.items():
        if i in feed and b not in seam:
            other = [p["id"] for p in static.find_players_by_full_name(n)
                     if utils.normalize(p["full_name"]) == utils.normalize(n) and p["id"] != i and p["id"] not in feed]
            if other:
                bad.append((b, n, i, other))
    assert not bad, bad
    assert utils.bref_player_id_decisions()["dunlemi01"] == 76616


def test_only_a_real_player_id_keys_a_salary(monkeypatch):
    """1986-87 New York's salary row for Gerald Henderson says "multiple"."""
    html = ('<html><body><!--<table id="salaries2"><tbody>'
            '<tr><th>1</th><td data-append-csv="multiple">Gerald Henderson</td><td>$375,000</td></tr>'
            '<tr><th>2</th><td data-append-csv="ewingpa01">Patrick Ewing</td><td>$1,500,000</td></tr>'
            '</tbody></table>--></body></html>')

    class R:
        status_code = 200
    monkeypatch.setattr(utils.requests, "get", lambda *a, **k: R())
    monkeypatch.setattr(utils, "_html_text", lambda r: html)
    rows = utils._bref_team_salaries("NYK", 1987)
    assert rows == [("Gerald Henderson", 375_000.0, None), ("Patrick Ewing", 1_500_000.0, "ewingpa01")]


def test_washington_is_wsb_on_basketball_reference_and_was_in_the_feed(monkeypatch):
    feed = pd.DataFrame({"PLAYER_ID": [7, 8], "PLAYER_NAME": ["Gheorghe Muresan", "X Y"],
                         "TEAM_ABBREVIATION": ["WAS", "PHX"]})
    monkeypatch.setattr(utils, "_season_feed", lambda s: feed)
    df = pd.DataFrame({"BREF_ID": ["muresgh01", "xy01"], "PLAYER_NAME": ["Gheorghe Mureșan", "X Y"],
                       "TEAM_ABBREVIATION": ["WSB", "PHO"]})
    assert utils.bref_table_teams(df, "1996-97") == ["WAS", "PHX"]
    assert utils.bref_table_identities(df, "1996-97") == ([7, 8], ["Gheorghe Muresan", "X Y"])
    t = pd.read_parquet(utils.bref_stats_path("1996-97"))
    assert "WSB" not in set(t["TEAM_ABBREVIATION"]) and "WAS" in set(t["TEAM_ABBREVIATION"])


def test_the_box_score_script_never_writes_the_live_seasons_table(monkeypatch):
    bb = _load("_build_bref_box_scores_live", "scripts/build_bref_box_scores.py")
    monkeypatch.setattr(sys, "argv", ["x", "--seasons", utils.SEASONS[0], "--no-write"])
    with pytest.raises(SystemExit) as e:
        bb.main()
    assert "live season" in str(e.value)


def test_a_season_that_has_just_rolled_over_reads_its_v3_table(monkeypatch, tmp_path):
    monkeypatch.setattr(utils, "_dc_path", lambda name: tmp_path / name)
    (tmp_path / "bref_stats_v3_1985-86.parquet").write_bytes(b"x")
    assert utils._bref_table_on_disk("1985-86").name == "bref_stats_v3_1985-86.parquet"
    (tmp_path / "bref_stats_v4_1985-86.parquet").write_bytes(b"x")
    assert utils._bref_table_on_disk("1985-86").name == "bref_stats_v4_1985-86.parquet"
    assert utils._bref_table_on_disk("1990-91").name == "bref_stats_v4_1990-91.parquet"   # neither: v4


def test_a_redraft_card_shows_its_own_players_photo():
    import json
    pool = json.loads((ROOT / "cache" / "redraft_alltime_v1.json").read_text(encoding="utf-8"))["players"]
    ej = {(p["yr"], p["pid"]) for p in pool if p["n"] == "Eddie Johnson"}
    assert ("1980-81", 77144) in ej and ("1983-84", 698) in ej, ej


def test_every_estimate_names_a_player_of_its_season():
    """A key nobody of that season answers to never prices anyone: 'akeem
    olajuwon' (Basketball-Reference writes Hakeem) left 1986-87 Hakeem unpriced;
    1973-74 Wilt Chamberlain (retired) and 1978-79 Bill Walton (out all year)
    could never apply."""
    for season, est in utils.HISTORICAL_SALARY_ESTIMATES.items():
        names = set(pd.read_parquet(utils.bref_stats_path(season), columns=["PLAYER_NAME"])["PLAYER_NAME"]
                    .map(utils.normalize))
        assert not [k for k in est if k not in names], season
