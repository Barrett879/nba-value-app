"""Search's 2026-27 row reads the committed per-game artifact (2026-12-27).

On Render the live season's feed is always empty (stats.nba.com is
unreachable) and the Basketball-Reference table on its disk is the
opening-night seed of 2026-10-21 (68 rows, six teams), which no read there
has replaced all season. fetch_player_full_career fell back to that table, so
Search's Season by Season table showed opening-night lines for six teams'
players and 0.0 points, assists and rebounds for everyone else, and the
GP-weighted career averages counted those zeros (Wembanyama 24.54 to 21.83,
Jokic 22.28 to 21.51). fetch_season_component_distribution got nothing at all,
so the Score Breakdown said "No league-wide component data on disk" for the
newest season. Both now read utils.live_per_game_table first: the artifact the
hub, Rankings, Rosters, the Trade Machine and Redraft already read. The season
in progress never falls back to the table on disk, or to a network read from a
visitor's request.
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import utils  # noqa: E402

LIVE = utils.SEASONS[0]
OLD = utils.SEASONS[1]
VER = re.search(r"per_game_\{season\.replace\('-', '_'\)\}_v(\d+)\.json",
                (ROOT / "utils.py").read_text(encoding="utf-8")).group(1)

# The artifact's lines (feed spelling), and the opening-night table Render keeps.
ARTIFACT = {
    "Victor Wembanyama": {"GP": 30.0, "MIN": 31.9, "PTS": 31.9, "AST": 2.9, "REB": 12.7,
                          "OREB": 2.7, "DREB": 9.9, "STL": 1.4, "BLK": 3.6, "TOV": 2.3, "PF": 2.2},
    "Nikola Jokić": {"GP": 29.0, "MIN": 35.9, "PTS": 23.2, "AST": 9.1, "REB": 10.1,
                     "OREB": 2.0, "DREB": 8.1, "STL": 1.6, "BLK": 0.8, "TOV": 3.7, "PF": 2.8},
}
SEED = pd.DataFrame({"PLAYER_ID": [1641705], "PLAYER_NAME": ["Victor Wembanyama"],
                     "TEAM_ABBREVIATION": ["SAS"], "GP": [1], "MIN": [31.7], "PTS": [12.0],
                     "AST": [3.0], "OREB": [4.0], "DREB": [9.0], "BLK": [6.0], "STL": [1.0],
                     "TOV": [2.0], "PF": [3.0], "FGA": [15.0], "FTA": [2.0]})
OLD_FEED = pd.DataFrame({"PLAYER_ID": [1641705, 203999], "PLAYER_NAME": ["Victor Wembanyama", "Nikola Jokić"],
                         "TEAM_ABBREVIATION": ["SAS", "DEN"], "GP": [64, 70], "MIN": [33.0, 36.0],
                         "PTS": [24.5, 29.0], "AST": [3.5, 10.0], "OREB": [2.5, 3.0], "DREB": [8.5, 9.5],
                         "REB": [11.1, 12.6],      # the feed's own totals: not always the parts' sum
                         "BLK": [3.8, 0.7], "STL": [1.3, 1.8], "TOV": [3.2, 3.3], "PF": [2.1, 2.5]})


def _pool() -> pd.DataFrame:
    rows = []
    for name, pid, team in (("Victor Wembanyama", 1641705, "SAS"), ("Nikola Jokić", 203999, "DEN")):
        for season, gp in ((OLD, 64), (LIVE, 30)):
            rows.append({"PLAYER_ID": pid, "Player": name, "Season": season, "Team": team,
                         "GP": gp, "MPG": 32.0, "barrett_score": 40.0, "barrett_score_raw": 40.0,
                         "score_rank": 2, "avail_mult": 0.95, "ts_pct": 0.6, "d_lebron": 2.0,
                         "efficiency_adj": 1.0, "salary": 3e7})
    return pd.DataFrame(rows)


def _board() -> pd.DataFrame:
    """The live board as build_raw serves it (apply_rankings adds the ranks)."""
    p = _pool()
    return p[p["Season"] == LIVE].drop(columns=["Season", "score_rank"]).reset_index(drop=True)


@pytest.fixture
def render(monkeypatch, tmp_path):
    """Render's state in a scratch cache: the artifact committed, the live
    feed empty, the opening-night table on disk. Records every read of that
    table and every Basketball-Reference read."""
    monkeypatch.setattr(utils, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(utils, "_on_render", lambda: True)
    (tmp_path / f"per_game_{LIVE.replace('-', '_')}_v{VER}.json").write_text(
        json.dumps({"_meta": {"season": LIVE}, "values": ARTIFACT}), encoding="utf-8")
    pool = tmp_path / "pool.parquet"
    _pool().to_parquet(pool, index=False)
    monkeypatch.setattr(utils, "all_seasons_path", lambda min_threshold=0, playoffs=False: pool)
    monkeypatch.setattr(utils, "career_of", lambda text: None)
    monkeypatch.setattr(utils, "latest_career", lambda name: None)
    feeds = {LIVE: pd.DataFrame(), OLD: OLD_FEED}
    monkeypatch.setattr(utils, "fetch_league_stats",
                        lambda s, t="Regular Season": feeds.get(s, pd.DataFrame()).copy())
    log = {"disk": [], "bref": []}

    def disk(s, playoffs=False):
        log["disk"].append(s)
        return SEED.copy() if s == LIVE else pd.DataFrame()

    def bref(s, playoffs=False):
        log["bref"].append(s)
        return SEED.copy()
    monkeypatch.setattr(utils, "bref_box_scores_on_disk", disk)
    monkeypatch.setattr(utils, "fetch_bref_player_stats", bref)
    log["feeds"] = feeds
    utils.fetch_player_full_career.clear()
    utils.fetch_season_component_distribution.clear()
    yield log
    utils.fetch_player_full_career.clear()
    utils.fetch_season_component_distribution.clear()


def test_the_live_row_reads_the_artifact(render):
    df = utils.fetch_player_full_career("Victor Wembanyama")
    live = df[df["Season"] == LIVE].iloc[0]
    assert (live["PTS"], live["AST"], live["STL"], live["BLK"]) == (31.9, 2.9, 1.4, 3.6)
    assert live["REB"] == 12.7, "the artifact's own REB, as the hub shows it, not 2.7 + 9.9"
    assert (live["GP"], live["Team"]) == (30, "SAS"), "GP and team still come from the board's pool"
    assert LIVE not in render["disk"], "the live season read the opening-night table"
    old = df[df["Season"] == OLD].iloc[0]
    assert (old["PTS"], old["REB"]) == (24.5, 11.1), "a finished season still reads its own feed"


def test_a_table_with_no_rebound_total_keeps_the_sum(render, monkeypatch):
    """Basketball-Reference's tables (every season before 1996-97) carry no
    REB: the row adds the parts, as it always has."""
    render["feeds"][OLD] = pd.DataFrame()
    monkeypatch.setattr(utils, "bref_box_scores_on_disk", lambda s, playoffs=False:
                        OLD_FEED.drop(columns="REB") if s == OLD else pd.DataFrame())
    df = utils.fetch_player_full_career("Victor Wembanyama")
    assert df[df["Season"] == OLD].iloc[0]["REB"] == pytest.approx(2.5 + 8.5)


def test_with_no_artifact_the_live_row_never_reads_the_disk_table(render, monkeypatch):
    """No artifact and no feed: no stat line (0.0, as before 2026-12-11),
    never the opening-night line. A finished season with no feed still reads
    the table on disk, its only source before 1996-97."""
    for f in utils.CACHE_DIR.glob("per_game_*.json"):
        f.unlink()
    render["feeds"][OLD] = pd.DataFrame()
    df = utils.fetch_player_full_career("Victor Wembanyama")
    live = df[df["Season"] == LIVE].iloc[0]
    assert live["PTS"] == 0.0 and live["PTS"] != SEED["PTS"].iloc[0]
    assert render["disk"] == [OLD], render["disk"]


def test_the_breakdown_has_a_live_distribution(render, monkeypatch):
    monkeypatch.setattr(utils, "build_raw", lambda s, playoffs=False: _board() if s == LIVE else pd.DataFrame())
    dist = utils.fetch_season_component_distribution(LIVE)
    assert len(dist) == 2, "the breakdown would say there is no league-wide data"
    by = dist.set_index("Player")
    assert by.loc["Victor Wembanyama", "Scoring"] == 31.9
    assert by.loc["Nikola Jokić", "Playmaking"] == pytest.approx(9.1 * 1.5 - 3.7 / 1.5)
    assert LIVE not in render["bref"], "a network read from a visitor's request"


def test_with_no_artifact_the_breakdown_makes_no_network_read(render, monkeypatch):
    for f in utils.CACHE_DIR.glob("per_game_*.json"):
        f.unlink()
    monkeypatch.setattr(utils, "build_raw", lambda s, playoffs=False: _board())
    assert utils.fetch_season_component_distribution(LIVE).empty
    assert render["bref"] == []


def test_the_legacy_loop_reads_the_artifact_and_takes_the_boards_team(render, monkeypatch):
    """The loop the fast path falls back to: no pool, so it runs; the live
    season is on disk, and the artifact carries no team."""
    monkeypatch.setattr(utils, "all_seasons_path",
                        lambda min_threshold=0, playoffs=False: utils.CACHE_DIR / "none.parquet")
    _board().to_parquet(utils._raw_disk_path(LIVE), index=False)
    monkeypatch.setattr(utils, "build_raw", lambda s, playoffs=False: _board() if s == LIVE else pd.DataFrame())
    df = utils.fetch_player_full_career("Victor Wembanyama")
    assert df["Season"].tolist() == [LIVE]
    live = df.iloc[0]
    assert (live["PTS"], live["REB"], live["Team"], live["GP"]) == (31.9, 12.7, "SAS", 30)
    assert render["bref"] == [] and render["disk"] == []


def test_with_no_artifact_the_legacy_loop_makes_no_network_read(render, monkeypatch):
    for f in utils.CACHE_DIR.glob("per_game_*.json"):
        f.unlink()
    monkeypatch.setattr(utils, "all_seasons_path",
                        lambda min_threshold=0, playoffs=False: utils.CACHE_DIR / "none.parquet")
    _board().to_parquet(utils._raw_disk_path(LIVE), index=False)
    monkeypatch.setattr(utils, "build_raw", lambda s, playoffs=False: _board() if s == LIVE else pd.DataFrame())
    assert utils.fetch_player_full_career("Victor Wembanyama").empty
    assert render["bref"] == [], "a network read from a visitor's request"


def test_a_playoff_career_never_reads_the_regular_seasons_artifact(render):
    df = utils.fetch_player_full_career("Victor Wembanyama", playoffs=True)
    live = df[df["Season"] == LIVE].iloc[0]
    assert live["PTS"] == 0.0, "the playoff row took the regular season's line"
    assert LIVE not in render["disk"]


def test_the_legacy_loop_never_gives_a_playoff_row_the_regular_seasons_line(render, monkeypatch):
    monkeypatch.setattr(utils, "all_seasons_path",
                        lambda min_threshold=0, playoffs=False: utils.CACHE_DIR / "none.parquet")
    _board().to_parquet(utils._raw_disk_path(LIVE, True), index=False)
    monkeypatch.setattr(utils, "build_raw", lambda s, playoffs=False: _board() if s == LIVE else pd.DataFrame())
    assert utils.fetch_player_full_career("Victor Wembanyama", playoffs=True).empty
    assert render["bref"] == []


def test_the_playoff_breakdown_never_reads_the_regular_seasons_artifact(render, monkeypatch):
    monkeypatch.setattr(utils, "build_raw", lambda s, playoffs=False: _board())
    assert utils.fetch_season_component_distribution(LIVE, playoffs=True).empty
    assert render["bref"] == []


def test_the_artifact_reader(render):
    t = utils.live_per_game_table(LIVE)
    assert set(t["PLAYER_NAME"]) == set(ARTIFACT)
    assert t.set_index("PLAYER_NAME").loc["Nikola Jokić", "AST"] == 9.1
    # a finished season has no artifact to read, even one left under its name
    (utils.CACHE_DIR / f"per_game_{OLD.replace('-', '_')}_v{VER}.json").write_text(
        json.dumps({"values": ARTIFACT}), encoding="utf-8")
    assert utils.live_per_game_table(OLD).empty, "only the season in progress reads one"
    (utils.CACHE_DIR / f"per_game_{LIVE.replace('-', '_')}_v{VER}.json").write_text("{not json")
    assert utils.live_per_game_table(LIVE).empty


def test_the_nightly_and_the_seeding_check_know_the_reader():
    """A per-game literal the nightly does not bump is a reader that stops
    opening anything at the next bump: Search would go back to the feed."""
    rx = r"per_game_\{season\.replace\('-', '_'\)\}_v(\d+)\.json"
    tree = ast.parse((ROOT / "scripts" / "nightly.py").read_text(encoding="utf-8"))
    versioned = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                     and getattr(n.targets[0], "id", None) == "VERSIONED")
    assert ("utils.py", rx) in versioned["per_game"]
    seeding = (ROOT / "scripts" / "check_cache_seeding.py").read_text(encoding="utf-8")
    assert '("per_game", "utils.py"' in seeding
    built = re.search(r'^VERSION = "v(\d+)"', (ROOT / "scripts" / "build_per_game.py").read_text(), re.M)
    assert built.group(1) == VER


def test_real_board_players_read_their_artifact_line(monkeypatch):
    """On the committed files, with only Render's live inputs simulated: the
    three players with the most games (among those who have scored, so a
    season's first night cannot pick a 0.0 line) read their artifact line, not
    the opening-night table and not zeros.

    The builders raise: the fast path must serve every row. If it ever fell to
    the legacy loop, that loop would call build_raw, which outside Streamlit
    REBUILDS the live board on the real cache (review, 2026-12-27). A missing
    artifact FAILS rather than skips: it is the state that breaks Search on
    Render, and check_cache_seeding refuses to ship it."""
    art = utils.CACHE_DIR / f"per_game_{LIVE.replace('-', '_')}_v{VER}.json"
    pool_path = utils.all_seasons_path(0)
    assert art.exists(), f"{art.name} is not on disk: Search's {LIVE} row would read nothing"
    assert pool_path.exists(), f"{pool_path.name} is not on disk"

    def no_build(*a, **k):
        raise AssertionError("the fast path fell to the legacy loop on the real cache")
    for fn in ("build_raw", "apply_rankings", "fetch_bref_player_stats"):
        monkeypatch.setattr(utils, fn, no_build)
    frame = utils._apply_name_canon(utils.live_per_game_table(LIVE))
    by_key = {utils.normalize(str(r["PLAYER_NAME"])): r for r in frame.to_dict("records")}
    pool = utils._apply_name_canon(pd.read_parquet(pool_path))
    live = pool[pool["Season"] == LIVE]
    live = live[[float(by_key.get(utils.normalize(str(p)), {}).get("PTS") or 0) > 0
                 for p in live["Player"]]]
    live = live.sort_values(["GP", "Player"], ascending=[False, True])
    real_feed = utils.fetch_league_stats
    monkeypatch.setattr(utils, "fetch_league_stats", lambda s, t="Regular Season":
                        pd.DataFrame() if s == LIVE else real_feed(s, t))
    real_disk = utils.bref_box_scores_on_disk
    monkeypatch.setattr(utils, "bref_box_scores_on_disk", lambda s, playoffs=False:
                        SEED.copy() if s == LIVE else real_disk(s, playoffs))
    utils.fetch_player_full_career.clear()
    try:
        names = live["Player"].head(3).tolist()
        assert len(names) == 3, f"only {len(names)} scoring players in the {LIVE} pool"
        for name in names:
            line = by_key[utils.normalize(str(name))]
            df = utils.fetch_player_full_career(str(name))
            row = df[df["Season"] == LIVE].iloc[0]
            assert (row["PTS"], row["AST"], row["REB"]) == (line["PTS"], line["AST"], line["REB"]), name
            assert row["PTS"] > 0, name
    finally:
        utils.fetch_player_full_career.clear()
