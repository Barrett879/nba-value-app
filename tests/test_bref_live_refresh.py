"""Render's hourly board rebuild reads Basketball-Reference's table afresh.

Review, 2026-12-23: on Render _build_raw_live takes the live season from
fetch_bref_player_stats (stats.nba.com is unreachable), and that function's
memo lasts 30 days. The hourly rebuild (_spawn_raw_refresh) cleared the
board's memos but not this one, so every rebuild in a process re-merged the
process's FIRST read and the board took no new game until a deploy restarted
it (12-18 to 12-20: about 37 hours). Barrett, 2026-12-24: "fix all of those".

utils._bref_stats_for_build, called by that hourly rebuild (background=True),
reads a season in progress through the function under the memo, which keeps
the table's own hour on disk, and when that leaves this hour's table on disk
it drops the season's memo entries (under both call shapes the memo keys
apart) and refills the build's from disk. A finished season, or a build on a
request path (background False: no parquet yet, as for the live playoff board
before April), keeps the memo as before.

A second review the same day: a read that lands nothing must not touch the
memo or be repeated in the same build. Before, it fell back to the memo,
which when empty fetched again (two requests, and a second minute asleep
under a 429).

2026-12-27 (Barrett: "update games"): such a read then handed back the table
on disk, and on Render that is the 68-row table seeded on opening night
(2026-10-21): no read there has landed a table this season, and a deploy seeds
a file only when its name is missing. The live board went backwards, 302 of
its 335 players a game or more short of the board the 12-24 push shipped. Now
a read that leaves no fresh table hands back its own rows when they are a
whole table and otherwise nothing (no rebuild: the board keeps its last
build), and _persist_raw_frame refuses any hourly rebuild that counts fewer
games than the board it would replace (_games_behind).
"""
from __future__ import annotations

import ast
import os
import sys
import time
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import utils  # noqa: E402

LIVE = utils.SEASONS[0]
OLD = pd.DataFrame({"PLAYER_NAME": ["A"], "TEAM_ABBREVIATION": ["BOS"], "GP": [29], "PTS": [20.0]})
NEW = pd.DataFrame({"PLAYER_NAME": ["A"], "TEAM_ABBREVIATION": ["BOS"], "GP": [30], "PTS": [21.0]})


class _Memoised:
    """fetch_bref_player_stats as the build sees it: a memo keyed by the call's
    SHAPE (as st.cache_data keys it) over a function reading the table.
    `read` is what one read hands back (the table by default)."""

    def __init__(self, memo: dict, disk: pd.DataFrame, raise_on_read=False, read=None):
        self.memo, self.disk, self.raise_on_read = memo, disk, raise_on_read
        self.read = disk if read is None else read
        self.reads, self.cleared, self.computed = [], [], []

    def __wrapped__(self, season, playoffs=False):
        self.reads.append((season, playoffs))
        if self.raise_on_read:
            raise TimeoutError("Basketball-Reference timed out")
        return self.read.copy()

    @staticmethod
    def _shape(args, kwargs):
        return (tuple(args), tuple(sorted(kwargs.items())))

    def clear(self, *args, **kwargs):
        self.cleared.append(self._shape(args, kwargs))
        self.memo.pop(self._shape(args, kwargs), None)

    def __call__(self, *args, **kwargs):
        key = self._shape(args, kwargs)
        if key not in self.memo:
            self.computed.append(key)
            self.memo[key] = self.disk.copy()
        return self.memo[key]


BUILD_SHAPE = ((LIVE,), (("playoffs", False),))
RANKINGS_SHAPE = ((LIVE,), ())


ON_DISK = pd.DataFrame({"PLAYER_NAME": ["A"], "TEAM_ABBREVIATION": ["BOS"], "GP": [28], "PTS": [19.0]})


def _stub(monkeypatch, memo, disk, live=True, fresh=True, raise_on_read=False, read=None):
    fn = _Memoised(memo, disk, raise_on_read, read)
    fn.disk_reads = []
    monkeypatch.setattr(utils, "fetch_bref_player_stats", fn)
    monkeypatch.setattr(utils, "season_is_live", lambda s: live)
    monkeypatch.setattr(utils, "_dc_fresh", lambda path, season=None, ttl=None: fresh)
    monkeypatch.setattr(utils, "bref_box_scores_on_disk",
                        lambda s, playoffs=False: (fn.disk_reads.append((s, playoffs)), ON_DISK.copy())[1])
    return fn


def test_a_live_season_is_read_past_the_memo(monkeypatch):
    memo = {BUILD_SHAPE: OLD, RANKINGS_SHAPE: OLD}
    fn = _stub(monkeypatch, memo, NEW)
    got = utils._bref_stats_for_build(LIVE, background=True)
    assert fn.reads == [(LIVE, False)]
    assert fn.cleared == [BUILD_SHAPE, RANKINGS_SHAPE]
    assert list(got["GP"]) == [30], "the build took the memo's first read"
    assert list(memo[BUILD_SHAPE]["GP"]) == [30], "the request paths' memo was not refilled"
    assert RANKINGS_SHAPE not in memo, "the other call shape still holds the first read"


def test_a_playoff_table_clears_only_its_own_entry(monkeypatch):
    shape = ((LIVE,), (("playoffs", True),))
    memo = {shape: OLD, RANKINGS_SHAPE: OLD}
    fn = _stub(monkeypatch, memo, NEW)
    utils._bref_stats_for_build(LIVE, True, background=True)
    assert fn.reads == [(LIVE, True)]
    assert fn.cleared == [shape]
    assert RANKINGS_SHAPE in memo, "the regular season's entry is not the playoffs' to drop"


@pytest.mark.parametrize("label, kw", [
    ("the read fails", {"raise_on_read": True}),
    ("it answers a fragment and keeps no fresh table", {"fresh": False}),
    ("it answers nothing", {"fresh": False, "read": pd.DataFrame()})])
@pytest.mark.parametrize("memo_full", [True, False], ids=["memo full", "memo empty"])
def test_a_read_that_does_not_land_builds_nothing(monkeypatch, caplog, label, kw, memo_full):
    """ONE read, the memo untouched (neither cleared nor asked: asked empty,
    it would read again), and the build gets NOTHING, so it writes nothing and
    the board keeps its last build. Never the table on disk (GP 28 here): on
    Render that is whatever Render last fetched, however old, and it moved the
    live board backwards (2026-12-27). Never the memo's first read (GP 29)."""
    memo = {BUILD_SHAPE: OLD} if memo_full else {}
    fn = _stub(monkeypatch, memo, NEW, **kw)
    with caplog.at_level("WARNING", logger="hoopsvalue"):
        got = utils._bref_stats_for_build(LIVE, background=True)
    assert fn.reads == [(LIVE, False)], label
    assert (fn.cleared, fn.computed) == ([], []), label
    assert memo == ({BUILD_SHAPE: OLD} if memo_full else {}), label
    assert got.empty, label
    assert fn.disk_reads == [], f"{label}: the build was handed the table on disk"
    assert any("keeps its last build" in r.getMessage() for r in caplog.records), label


@pytest.mark.parametrize("rows, used", [(51, True), (50, False)])
def test_a_whole_table_the_read_could_not_keep_is_still_used(monkeypatch, rows, used):
    """Rows the read got but could not leave on disk (a full disk, say) are
    this hour's: a whole table is used. 50 rows or fewer is a fragment, the
    size fetch_bref_player_stats itself declines to keep, and builds nothing."""
    whole = pd.DataFrame({"PLAYER_NAME": [f"P{i}" for i in range(rows)], "TEAM_ABBREVIATION": "BOS",
                          "GP": 31, "PTS": 10.0})
    fn = _stub(monkeypatch, {}, NEW, fresh=False, read=whole)
    got = utils._bref_stats_for_build(LIVE, background=True)
    assert len(got) == (rows if used else 0)
    assert (fn.reads, fn.disk_reads) == ([(LIVE, False)], [])


def test_a_finished_season_keeps_the_memo(monkeypatch):
    memo = {BUILD_SHAPE: OLD}
    fn = _stub(monkeypatch, memo, NEW, live=False)
    got = utils._bref_stats_for_build(LIVE, background=True)
    assert (fn.reads, fn.cleared) == ([], [])
    assert list(got["GP"]) == [29]


def test_a_request_path_build_keeps_the_memo(monkeypatch):
    """No parquet yet (the live playoff board before April), so build_raw
    builds inside the visitor's request: the memo answers, as it did before
    any of this, and Basketball-Reference is not asked from the request."""
    memo = {BUILD_SHAPE: OLD}
    fn = _stub(monkeypatch, memo, NEW)
    got = utils._bref_stats_for_build(LIVE)
    assert (fn.reads, fn.cleared, fn.disk_reads) == ([], [], [])
    assert list(got["GP"]) == [29]


def test_a_stand_in_with_no_memo_is_called_as_it_is(monkeypatch):
    """Tests plant plain functions here; there is no memo to read past."""
    monkeypatch.setattr(utils, "fetch_bref_player_stats", lambda s, playoffs=False: NEW.copy())
    monkeypatch.setattr(utils, "season_is_live", lambda s: True)
    assert list(utils._bref_stats_for_build(LIVE, background=True)["GP"]) == [30]


def test_streamlit_keys_the_two_call_shapes_apart():
    """WHY both shapes are cleared: st.cache_data keys a call by the arguments
    as passed, so f(s) and f(s, playoffs=False) are two entries, and a clear
    reaches only the shape it is given. Pinned on the installed Streamlit."""
    calls = []

    @st.cache_data(show_spinner=False)
    def f(season: str, playoffs: bool = False) -> int:
        calls.append((season, playoffs))
        return len(calls)

    f.clear()
    f("x"), f("x", playoffs=False), f("x", False)
    assert calls == [("x", False), ("x", False)], "f(s) and f(s, playoffs=False) shared an entry"
    f.clear("x", playoffs=False)
    f("x"), f("x", False)
    assert len(calls) == 3, "a keyword clear should drop the positional-False entry too, and only it"
    f.clear("x")
    f("x")
    assert len(calls) == 4
    f.clear()


@pytest.fixture
def real_memo(monkeypatch, tmp_path):
    """The real fetch_bref_player_stats over a planted table in a scratch cache,
    with Basketball-Reference unreachable. Its memo is process-wide, so it is
    emptied before and after: a scratch frame must never reach another test."""
    utils.fetch_bref_player_stats.clear()
    monkeypatch.setattr(utils, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(utils, "season_is_live", lambda s: s == LIVE)
    asked = []

    def no_net(*a, **k):
        asked.append(a[0] if a else k.get("url"))
        raise ConnectionError("no network in this test")
    monkeypatch.setattr(utils.requests, "get", no_net)
    yield asked
    utils.fetch_bref_player_stats.clear()


def test_the_real_memo_is_replaced_by_this_hours_table(real_memo):
    """End to end on the real cache: the memo holds the first read, the table
    on disk moves on, and the build's read hands back the new table, leaves it
    in the memo for the request paths, and asks the network nothing."""
    path = utils.bref_stats_path(LIVE)
    OLD.to_parquet(path, index=False)
    assert list(utils.fetch_bref_player_stats(LIVE, playoffs=False)["GP"]) == [29]
    NEW.to_parquet(path, index=False)                   # this hour's table, fresh on disk
    assert list(utils.fetch_bref_player_stats(LIVE, playoffs=False)["GP"]) == [29], \
        "control: the memo still answers with the first read"
    got = utils._bref_stats_for_build(LIVE, background=True)
    assert list(got["GP"]) == [30]
    assert list(utils.fetch_bref_player_stats(LIVE, playoffs=False)["GP"]) == [30]
    assert real_memo == []


def test_an_hour_old_table_and_no_network_builds_nothing(real_memo):
    """Render, as found on 2026-12-27: the read fails and the table on disk is
    past its hour. The build gets nothing (no rebuild: the board keeps its last
    build), not that table; the memo keeps its first read for the request
    paths; the network was asked once."""
    path = utils.bref_stats_path(LIVE)
    OLD.to_parquet(path, index=False)
    utils.fetch_bref_player_stats(LIVE, playoffs=False)
    NEW.to_parquet(path, index=False)
    old = time.time() - 2 * 3600
    os.utime(path, (old, old))                           # past its hour: a read means the network
    got = utils._bref_stats_for_build(LIVE, background=True)
    assert got.empty, "the failed read handed the build the table on disk"
    assert len(real_memo) == 1, f"one read, not {len(real_memo)}"
    assert list(utils.fetch_bref_player_stats(LIVE, playoffs=False)["GP"]) == [29], \
        "a read that landed nothing must leave the memo alone"


def test_an_empty_memo_is_not_a_second_read(real_memo):
    """Right after a deploy the memo is empty. The failed read used to fall
    back to it, and the memo, empty, read again: two requests per build, and
    two minutes asleep under a 429 (second review, 2026-12-24)."""
    path = utils.bref_stats_path(LIVE)
    NEW.to_parquet(path, index=False)
    old = time.time() - 2 * 3600
    os.utime(path, (old, old))
    got = utils._bref_stats_for_build(LIVE, background=True)
    assert got.empty
    assert len(real_memo) == 1, f"one read, not {len(real_memo)}"


def test_on_a_request_path_the_real_memo_answers_with_no_read(real_memo):
    path = utils.bref_stats_path(LIVE)
    OLD.to_parquet(path, index=False)
    utils.fetch_bref_player_stats(LIVE, playoffs=False)
    NEW.to_parquet(path, index=False)
    assert list(utils._bref_stats_for_build(LIVE)["GP"]) == [29]
    assert real_memo == []


def _calls(name: str, callee: str) -> list:
    tree = ast.parse((ROOT / "utils.py").read_text(encoding="utf-8"))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    return [c for c in ast.walk(fn) if isinstance(c, ast.Call)
            and getattr(c.func, "id", None) == callee]


def test_the_raw_build_falls_back_through_it():
    """_build_raw_live must take Basketball-Reference's table through
    _bref_stats_for_build, never the memo directly, and hand it its own
    `background` (a test cannot run the live build itself: it rewrites the
    committed board)."""
    assert _calls("_build_raw_live", "fetch_bref_player_stats") == []
    [c] = _calls("_build_raw_live", "_bref_stats_for_build")
    assert [ast.unparse(a) for a in c.args] == ["season", "playoffs", "background"]


def test_only_the_hourly_refresh_reads_past_the_memo():
    """_spawn_raw_refresh is the one caller that says background=True;
    build_raw's own builds (no parquet, or a script) leave it False."""
    [c] = _calls("_spawn_raw_refresh", "_build_raw_live")
    assert [(k.arg, ast.unparse(k.value)) for k in c.keywords] == [("background", "True")]
    for c in _calls("build_raw", "_build_raw_live"):
        assert not c.keywords and len(c.args) == 2, ast.unparse(c)


def test_the_hourly_build_never_reads_the_table_on_disk():
    assert _calls("_bref_stats_for_build", "bref_box_scores_on_disk") == []


# ── NEVER BACKWARDS: _games_behind and _persist_raw_frame (2026-12-27) ───────

def _board(gp, ids=None, names=None) -> pd.DataFrame:
    n = len(gp)
    return pd.DataFrame({
        "PLAYER_ID": list(range(1, n + 1)) if ids is None else ids,
        "Player": [f"Player {i}" for i in range(n)] if names is None else names,
        "Team": [("BOS", "NYK", "LAL")[i % 3] for i in range(n)],
        "GP": gp, "MPG": 30.0, "salary": 5e6, "barrett_score": 10.0})


def test_a_board_may_move_forward_or_stand_still():
    was = _board([20] * 100)
    assert utils._games_behind(_board([21] * 50 + [20] * 50), was) is None
    assert utils._games_behind(was.copy(), was) is None


def test_a_few_corrections_are_allowed_and_no_more():
    """max(3, 1%): 3 of 100 may lose a game, 4 may not; 6 of 600 may, 7 not."""
    assert utils._games_behind(_board([19] * 3 + [20] * 97), _board([20] * 100)) is None
    why = utils._games_behind(_board([19] * 4 + [20] * 96), _board([20] * 100))
    assert why == ("4 of 100 players count fewer games than the board it would "
                   "replace (4 games in all; up to 3 may)")
    assert utils._games_behind(_board([19] * 6 + [20] * 594), _board([20] * 600)) is None
    assert utils._games_behind(_board([19] * 7 + [20] * 593), _board([20] * 600))


def test_players_the_ids_miss_are_paired_by_name():
    """A frame from Basketball-Reference's table numbers the players it cannot
    match to the league's ids itself (negative ids), and spells them its way."""
    was = _board([20] * 100, names=[f"Nikola Jokić {i}" for i in range(100)])
    now = _board([18] * 100, ids=[-i for i in range(1, 101)],
                 names=[f"NIKOLA JOKIC {i}" for i in range(100)])
    assert utils._games_behind(now, was).startswith("100 of 100 players")


def test_a_key_two_rows_share_pairs_nobody():
    """Five ids and five names each on two rows of the rebuild: neither row
    can stand for the player, so none of the ten is compared (kept, either
    would read as five players a game short, over the three allowed)."""
    was = _board([20] * 10)
    now = _board([18] * 10, ids=[1, 1, 2, 2, 3, 3, 4, 4, 5, 5],
                 names=[f"Someone Else {i}" for i in range(10)])
    assert utils._games_behind(now, was) is None
    now = _board([18] * 10, ids=[-i for i in range(1, 11)],
                 names=[f"Player {i // 2}" for i in range(10)])
    assert utils._games_behind(now, was) is None


def test_no_games_column_is_no_verdict():
    assert utils._games_behind(_board([20] * 10).drop(columns="GP"), _board([20] * 10)) is None
    assert utils._games_behind(_board([20] * 10), None) is None


def test_the_live_board_of_2026_12_27_is_refused():
    """The board Render served on 2026-12-27 (Rankings, every player over the
    minutes floor) against the board the 12-24 push shipped
    (raw_2026_27_v7_r70), both kept in the fixture: 302 of 335 players a
    game or more short. The other way round is a board moving forward."""
    fx = pd.read_csv(ROOT / "tests" / "fixtures" / "live_board_2026_12_27.csv")
    live = fx.rename(columns={"live_gp": "GP"})[["Player", "Team", "GP"]]
    shipped = fx.rename(columns={"shipped_gp": "GP"})[["Player", "Team", "GP"]]
    assert utils._games_behind(live, shipped).startswith("302 of 335 players")
    assert utils._games_behind(shipped, live) is None


@pytest.fixture
def scratch(monkeypatch, tmp_path):
    """A scratch cache, the live season live. The board visitors are served is
    the parquet at _raw_disk_path."""
    monkeypatch.setattr(utils, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(utils, "season_is_live", lambda s: s == LIVE)
    return tmp_path


def _serve(board: pd.DataFrame):
    path = utils._raw_disk_path(LIVE)
    board.to_parquet(path, index=False)
    return path, path.read_bytes()


def test_the_hourly_rebuild_never_moves_the_board_back(scratch, caplog):
    path, before = _serve(_board([29] * 60))
    with caplog.at_level("ERROR", logger="hoopsvalue"):
        got = utils._persist_raw_frame(_board([27] * 60), LIVE, background=True)
    assert path.read_bytes() == before, "an older frame was written over the board"
    assert list(got["GP"]) == [29] * 60, "the build kept is not the board on disk"
    assert got.attrs["refused"].startswith("60 of 60 players count fewer games")
    assert any("REFUSING" in r.getMessage() for r in caplog.records)


def test_a_rebuild_with_new_games_is_written(scratch):
    path, _ = _serve(_board([29] * 60))
    got = utils._persist_raw_frame(_board([30] * 60), LIVE, background=True)
    assert list(pd.read_parquet(path)["GP"]) == [30] * 60
    assert "refused" not in got.attrs


def test_the_nightly_and_a_finished_season_are_not_held_to_it(scratch, monkeypatch):
    """The nightly's own build (background False) is read by a human; a
    finished season's games do not move."""
    path, _ = _serve(_board([29] * 60))
    utils._persist_raw_frame(_board([27] * 60), LIVE)
    assert list(pd.read_parquet(path)["GP"]) == [27] * 60
    _serve(_board([29] * 60))
    monkeypatch.setattr(utils, "season_is_live", lambda s: False)
    utils._persist_raw_frame(_board([27] * 60), LIVE, background=True)
    assert list(pd.read_parquet(path)["GP"]) == [27] * 60


def test_the_board_compared_is_the_one_served(scratch):
    """Not the newest file by date: an older revision written later (a
    process still on the old DATA_REV during a deploy) must not stand in."""
    path, before = _serve(_board([29] * 60))
    stale = scratch / path.name.replace(utils.DATA_REV, "r1")
    _board([25] * 60).to_parquet(stale, index=False)
    later = time.time() + 60
    os.utime(stale, (later, later))
    got = utils._persist_raw_frame(_board([27] * 60), LIVE, background=True)
    assert path.read_bytes() == before
    assert got.attrs["refused"].startswith("60 of 60")


def test_a_collapse_refusal_is_marked_too(scratch):
    path, before = _serve(_board([29] * 60))
    got = utils._persist_raw_frame(_board([29] * 20), LIVE)
    assert path.read_bytes() == before
    assert got.attrs["refused"].startswith("rows collapsed to 20")


def _spawn_inline(monkeypatch, out):
    class _Inline:
        def __init__(self, target, daemon=None):
            self.target = target

        def start(self):
            self.target()
    monkeypatch.setattr(utils.threading, "Thread", _Inline)
    monkeypatch.setattr(utils, "_build_raw_live", lambda s, p=False, background=False: out)
    cleared = []
    monkeypatch.setattr(utils.build_raw, "clear", lambda *a, **k: cleared.append("build_raw"))
    monkeypatch.setattr(utils.build_ranked_projected, "clear",
                        lambda *a, **k: cleared.append("projected"))
    return cleared


def test_a_refused_rebuild_is_logged_as_refused(scratch, monkeypatch):
    """The refresh log is the only trail the hourly rebuild leaves on Render;
    until 2026-12-27 a refusal went down there as "ok"."""
    kept = _board([29] * 60)
    kept.attrs["refused"] = "60 of 60 players count fewer games than the board"
    cleared = _spawn_inline(monkeypatch, kept)
    utils._spawn_raw_refresh(LIVE)
    import json
    last = json.loads((scratch / "refresh_log.json").read_text())[-1]
    assert (last["outcome"], last["rows"]) == ("refused", 60)
    assert last["detail"].startswith("60 of 60 players")
    assert cleared == [], "nothing on disk changed, so the memos stay"


def test_a_written_rebuild_is_logged_ok(scratch, monkeypatch):
    cleared = _spawn_inline(monkeypatch, _board([30] * 60))
    utils._spawn_raw_refresh(LIVE)
    import json
    assert json.loads((scratch / "refresh_log.json").read_text())[-1]["outcome"] == "ok"
    assert cleared == ["build_raw", "projected"]


def test_an_empty_rebuild_is_logged_empty_and_changes_nothing(scratch, monkeypatch):
    """Render's hourly outcome while no read there lands a table: no rows, so
    "empty", and the memos stay (clearing them is the October 2026 freeze the
    comment in _spawn_raw_refresh describes)."""
    cleared = _spawn_inline(monkeypatch, pd.DataFrame())
    utils._spawn_raw_refresh(LIVE)
    import json
    last = json.loads((scratch / "refresh_log.json").read_text())[-1]
    assert (last["outcome"], last["rows"]) == ("empty", 0)
    assert cleared == []


def test_a_real_refusal_reaches_the_refresh_log(scratch, monkeypatch):
    """The mark set by the real _persist_raw_frame, not a planted one, is what
    _spawn_raw_refresh logs; the board on disk is untouched."""
    path, before = _serve(_board([29] * 60))
    cleared = _spawn_inline(monkeypatch, None)
    monkeypatch.setattr(utils, "_build_raw_live", lambda s, p=False, background=False:
                        utils._persist_raw_frame(_board([27] * 60), s, p, background))
    utils._spawn_raw_refresh(LIVE)
    import json
    last = json.loads((scratch / "refresh_log.json").read_text())[-1]
    assert (last["outcome"], last["rows"]) == ("refused", 60)
    assert last["detail"].startswith("60 of 60 players count fewer games")
    assert path.read_bytes() == before
    assert cleared == []


def test_the_raw_build_saves_through_the_guards():
    """_build_raw_live RETURNS what _persist_raw_frame returns: on a refusal
    that is the board kept, marked for the refresh log. A bare call followed
    by `return result` would hand back the refused frame, and log it "ok"
    (review, 2026-12-27)."""
    tree = ast.parse((ROOT / "utils.py").read_text(encoding="utf-8"))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_build_raw_live")
    rets = [n for n in ast.walk(fn) if isinstance(n, ast.Return) and isinstance(n.value, ast.Call)
            and getattr(n.value.func, "id", None) == "_persist_raw_frame"]
    assert len(rets) == 1, "the build must return _persist_raw_frame's result"
    assert [ast.unparse(a) for a in rets[0].value.args] == ["result", "season", "playoffs", "background"]
    assert len(_calls("_build_raw_live", "_persist_raw_frame")) == 1
    assert _calls("_build_raw_live", "_atomic_to_parquet") == []
