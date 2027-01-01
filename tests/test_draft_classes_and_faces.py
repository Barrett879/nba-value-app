"""The committed draft table and the headshot id map (2027-01-01).

Two gaps with one cause, a table frozen in time. The draft table the site reads
stopped at the 2025 draft, so every 2026 rookie's page read "Undrafted" (Caleb
Wilson, the No. 4 pick, on the live site). And headshot ids came only from
nba_api's bundled players table, frozen at its release, so the same rookies and
the late two-way signings had no picture: 79 of the 506 players on the board.

The draft table now carries the 2026 class under a new file name (Render's disk
seeds a repo cache file only when its name is missing), and the id map fills
what the bundled table lacks from the committed pooled board, whose PLAYER_ID
is the same nba.com id. Everything here reads committed files; nothing reaches
the network.
"""
import io
import os
import subprocess
import sys
import time
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import utils  # noqa: E402
from utils import NameIndex, face_img, normalize  # noqa: E402

DRAFT = ROOT / "cache" / utils.DRAFT_HISTORY_FILE


def _committed(name: str) -> pd.DataFrame:
    """A cache parquet as staged or committed (the git index), not the working
    file: the app's own 30-day refresh can add a class to the working copy that
    Render, seeded from the commit, never gets."""
    r = subprocess.run(["git", "show", f":cache/{name}"], cwd=ROOT, capture_output=True)
    if r.returncode == 0 and r.stdout:
        return pd.read_parquet(io.BytesIO(r.stdout))
    return pd.read_parquet(ROOT / "cache" / name)


@pytest.fixture(scope="module")
def table():
    return _committed(utils.DRAFT_HISTORY_FILE)


@pytest.fixture
def lookup(table, monkeypatch):
    """The production lookup (get_player_draft_info) over the committed table."""
    monkeypatch.setattr(utils, "fetch_draft_classes", lambda: table)
    return utils.get_player_draft_info


@pytest.fixture(scope="module")
def board():
    return pd.read_parquet(utils._raw_disk_path(utils.SEASONS[0]))


# ── the draft table ──────────────────────────────────────────────────────────

def test_the_draft_table_production_reads_is_committed():
    r = subprocess.run(["git", "ls-files", "--error-unmatch", f"cache/{utils.DRAFT_HISTORY_FILE}"],
                       cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, (
        f"cache/{utils.DRAFT_HISTORY_FILE} is not tracked: production would have no draft "
        "table to seed, and every player would read 'Undrafted'")


def test_the_scored_seasons_draft_class_is_in_the_table(table):
    """Tied to SEASONS[0], not the clock: this fails at the season rollover
    until the new class is added, which is the reminder."""
    year = int(utils.SEASONS[0][:4])
    cls = table[table["draft_year"] == year]
    picks = set(pd.to_numeric(cls["OVERALL_PICK"]).astype(int))
    assert set(range(1, 31)) <= picks and 58 <= len(cls) <= 60, (
        f"the {year} draft is missing from or incomplete in {DRAFT.name} ({len(cls)} rows). "
        "Add it under a NEW file name and point utils.DRAFT_HISTORY_FILE at it: Render "
        "seeds a cache file only when its name is missing, so an edited file never ships")
    assert not cls["OVERALL_PICK"].duplicated().any()


def test_every_row_keys_on_the_normalized_name(table):
    assert (table["player_norm"] == table["Player"].map(normalize)).all()


def test_2026_rookies_read_their_pick(lookup):
    assert lookup("Caleb Wilson") == {"draft_tier": "Lottery", "draft_pick": 4, "draft_year": 2026}
    assert lookup("AJ Dybantsa") == {"draft_tier": "Lottery", "draft_pick": 1, "draft_year": 2026}
    assert lookup("Braden Smith") == {"draft_tier": "2nd", "draft_pick": 38, "draft_year": 2026}


def test_the_spellings_the_board_uses_resolve(lookup):
    """The board spells them "Bobby Portis Jr." and "Terrence Shannon Jr.". The
    committed table said "Bobby Portis" until 2027-01-01, so Portis read
    'Undrafted'; the NBA's own table now says "Terrence Shannon Jr" (no period),
    which is why a refresh must not rewrite existing rows."""
    assert lookup("Bobby Portis Jr.") == {"draft_tier": "Mid-1st", "draft_pick": 22, "draft_year": 2015}
    assert lookup("Terrence Shannon Jr.") == {"draft_tier": "Late-1st", "draft_pick": 27, "draft_year": 2024}


def test_sons_are_not_their_fathers(lookup):
    """Exact keys only. A suffix-tolerant lookup would hand Gary Payton II his
    father's 1990 No. 2 pick and Ron Harper Jr. his father's 1986 No. 8; both
    sons went undrafted."""
    for son in ("Gary Payton II", "Ron Harper Jr."):
        assert lookup(son)["draft_tier"] == "Undrafted", son


def test_a_shared_name_reads_the_newest_row_first(lookup):
    """get_player_draft_info takes the first matching row, so the table stays
    newest first: John Collins is the 2017 No. 19, not the older row."""
    assert lookup("John Collins")["draft_year"] == 2017


def test_fetch_draft_classes_reads_the_named_file(tmp_path, monkeypatch):
    tiny = pd.DataFrame({"Player": ["Test Player"], "draft_year": [2026], "ROUND_NUMBER": [1],
                         "ROUND_PICK": [1], "OVERALL_PICK": [1], "player_norm": ["test player"]})
    tiny.to_parquet(tmp_path / utils.DRAFT_HISTORY_FILE)
    monkeypatch.setattr(utils, "CACHE_DIR", tmp_path)
    called = []
    monkeypatch.setattr(utils, "_refresh_in_background", lambda *a, **k: called.append(a))
    got = utils.fetch_draft_classes.__wrapped__()
    assert got["Player"].tolist() == ["Test Player"] and not called


class _FakeDraftHistory:
    frame = None

    def __init__(self, *a, **k):
        pass

    def get_data_frames(self):
        return [self.frame]


def _nba(rows):
    """Rows as the NBA's DraftHistory endpoint returns them (extra columns too)."""
    return pd.DataFrame([{"PERSON_ID": 1, "PLAYER_NAME": n, "SEASON": str(y), "ROUND_NUMBER": r,
                          "ROUND_PICK": rp, "OVERALL_PICK": op, "TEAM_ID": 0}
                         for n, y, r, rp, op in rows])


def test_the_refresh_adds_new_classes_and_rewrites_nothing(tmp_path, monkeypatch):
    import nba_api.stats.endpoints.drafthistory as dh
    monkeypatch.setattr(utils, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(utils.time, "sleep", lambda s: None)
    monkeypatch.setattr(dh, "DraftHistory", _FakeDraftHistory)
    have = utils._draft_frame(_nba([("Terrence Shannon Jr.", 2024, 1, 27, 27),
                                    ("Bobby Portis Jr.", 2015, 1, 22, 22)]))
    path = tmp_path / utils.DRAFT_HISTORY_FILE
    have.to_parquet(path)

    # The NBA respells an old row and has a class the file lacks.
    _FakeDraftHistory.frame = _nba([("Next Rookie", 2027, 1, 1, 1),
                                    ("Terrence Shannon Jr", 2024, 1, 27, 27),
                                    ("Bobby Portis Jr.", 2015, 1, 22, 22)])
    utils._draft_classes_live()
    got = pd.read_parquet(path)
    assert got["Player"].tolist() == ["Next Rookie", "Terrence Shannon Jr.", "Bobby Portis Jr."]
    assert list(got.columns) == list(have.columns)

    # Nothing new: the bytes stay, only the clock restarts.
    before = path.read_bytes()
    os.utime(path, (time.time() - 40 * 86_400,) * 2)
    _FakeDraftHistory.frame = _nba([("Terrence Shannon Jr", 2024, 1, 27, 27)])
    utils._draft_classes_live()
    assert path.read_bytes() == before
    assert time.time() - path.stat().st_mtime < 60


def test_the_refresh_completes_a_class_first_fetched_half_drafted(tmp_path, monkeypatch):
    """Between the two nights of a draft the NBA lists only the first round.
    Matching on (year, overall pick) lets a later refresh add the second."""
    import nba_api.stats.endpoints.drafthistory as dh
    monkeypatch.setattr(utils, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(utils.time, "sleep", lambda s: None)
    monkeypatch.setattr(dh, "DraftHistory", _FakeDraftHistory)
    path = tmp_path / utils.DRAFT_HISTORY_FILE
    utils._draft_frame(_nba([("First Pick", 2027, 1, 1, 1), ("Second Pick", 2027, 1, 2, 2),
                             ("Terrence Shannon Jr.", 2024, 1, 27, 27)])).to_parquet(path)
    _FakeDraftHistory.frame = _nba([("First Pick Jr", 2027, 1, 1, 1), ("Second Pick", 2027, 1, 2, 2),
                                    ("Round Two", 2027, 2, 1, 31), ("Terrence Shannon Jr", 2024, 1, 27, 27)])
    utils._draft_classes_live()
    got = pd.read_parquet(path)
    assert sorted(got["Player"]) == ["First Pick", "Round Two", "Second Pick", "Terrence Shannon Jr."]


def test_a_failed_seed_falls_back_to_the_old_file(tmp_path, monkeypatch):
    """Only the pre-_v2 table on the disk: serve it, as _rev_path does for a
    revisioned file, rather than an empty table that reads everyone as
    'Undrafted'."""
    old = pd.DataFrame({"Player": ["Old Row"], "draft_year": [2025], "ROUND_NUMBER": [1],
                        "ROUND_PICK": [1], "OVERALL_PICK": [1], "player_norm": ["old row"]})
    old.to_parquet(tmp_path / "draft_history.parquet")
    monkeypatch.setattr(utils, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(utils, "_refresh_in_background", lambda *a, **k: None)
    assert utils.fetch_draft_classes.__wrapped__()["Player"].tolist() == ["Old Row"]


# ── the headshot id map ──────────────────────────────────────────────────────

def _bundled():
    from nba_api.stats.static import players as P
    m = {}
    for p in P.get_players():
        k = normalize(p["full_name"])
        if k not in m or p.get("is_active"):
            m[k] = p["id"]
    return m


def test_a_bundled_id_is_never_overridden():
    m = utils._headshot_id_map()
    wrong = [(k, v, m.get(k)) for k, v in _bundled().items() if m.get(k) != v]
    assert not wrong, wrong[:5]


def test_every_player_on_the_board_has_a_picture(board):
    """Every row with a real nba.com id. A player the stat feed has not listed
    yet can come in through Basketball Reference or a provisional box score with
    a negative placeholder id, and has no picture until the feed lists him:
    that happened on 19 of the 73 boards committed up to r75."""
    m = NameIndex(utils._headshot_id_map())
    real = board[pd.to_numeric(board["PLAYER_ID"], errors="coerce") > 0]
    missing = [p for p in real["Player"].astype(str) if not face_img(p, "x") or not m.get(p)]
    assert not missing, f"{len(missing)} board players have no headshot id: {missing[:10]}"


def test_a_2026_rookie_gets_the_feed_id():
    """From the pooled board, which keeps 2026-27 after the rollover too."""
    pool = pd.read_parquet(utils.all_seasons_path(0), columns=["PLAYER_ID", "Player", "Season"])
    pool["PLAYER_ID"] = pd.to_numeric(pool["PLAYER_ID"], errors="coerce")
    mine = pool[(pool["Player"] == "Caleb Wilson") & (pool["PLAYER_ID"] > 0)].sort_values("Season")
    assert len(mine), "Caleb Wilson has no real id in the pooled board"
    assert utils._headshot_id_map()[normalize("Caleb Wilson")] == int(mine["PLAYER_ID"].iloc[-1])


def test_a_name_two_pool_players_share_takes_the_newest(tmp_path, monkeypatch):
    """A name the bundled table lacks, carried by two careers: the newest
    season's id wins, since a plain name on a current surface is the current
    player (career labels tell historical namesakes apart)."""
    p = tmp_path / "pool.parquet"
    older, newer = 9_000_111, 9_000_222           # ids no bundled player carries
    assert not {older, newer} & set(_bundled().values())
    pd.DataFrame({"PLAYER_ID": [older, newer, -5], "Player": ["Zq Namesake", "Zq Namesake", "Zq Bbrefonly"],
                  "Season": ["1998-99", "2026-27", "1980-81"]}).to_parquet(p)
    monkeypatch.setattr(utils, "all_seasons_path", lambda *a, **k: p)
    m = utils._headshot_id_map.__wrapped__()
    assert m[normalize("Zq Namesake")] == newer
    assert normalize("Zq Bbrefonly") not in m


def test_a_bundled_id_never_goes_to_another_name(tmp_path, monkeypatch):
    """A provisional row takes nba_api's first substring match, so a new
    "Al Bridges" could carry Mikal Bridges' id. An id the bundled table gives
    another name is never attached to a new one."""
    taken = next(iter(_bundled().values()))
    p = tmp_path / "pool.parquet"
    pd.DataFrame({"PLAYER_ID": [taken, 9_999_999], "Player": ["Zq Borrowed", "Zq Newcomer"],
                  "Season": ["2026-27", "2026-27"]}).to_parquet(p)
    monkeypatch.setattr(utils, "all_seasons_path", lambda *a, **k: p)
    m = utils._headshot_id_map.__wrapped__()
    assert normalize("Zq Borrowed") not in m
    assert m[normalize("Zq Newcomer")] == 9_999_999


def test_a_player_with_no_league_id_borrows_no_face():
    """The 1979-92 Cliff Robinson has no nba.com id in the pool (a negative
    placeholder), so the map must not invent one; Clifford Robinson's id is
    not his."""
    assert normalize("Cliff Robinson") not in utils._headshot_id_map()


def test_the_nav_search_carries_a_picture_for_everyone_the_pool_can_name():
    import json
    nav = json.loads((ROOT / "cache" / "nav_search_v1.json").read_text())["players"]
    pool = pd.read_parquet(utils.all_seasons_path(0), columns=["PLAYER_ID", "Player"])
    named = set(pool.loc[pd.to_numeric(pool["PLAYER_ID"], errors="coerce") > 0, "Player"].map(normalize))
    missing = [p["n"] for p in nav if not p.get("h") and normalize(p["n"]) in named]
    assert not missing, missing[:10]
