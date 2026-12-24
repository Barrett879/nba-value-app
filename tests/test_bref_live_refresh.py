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
under a 429). Now a failed read hands back the table on disk, and one that
leaves no fresh table hands back its own rows, or the table on disk.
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


@pytest.mark.parametrize("label, kw, want", [
    ("the read fails", {"raise_on_read": True}, 28),
    ("it answers rows but keeps no fresh table", {"fresh": False}, 30),
    ("it answers nothing", {"fresh": False, "read": pd.DataFrame()}, 28)])
@pytest.mark.parametrize("memo_full", [True, False], ids=["memo full", "memo empty"])
def test_a_read_that_does_not_land_is_not_repeated(monkeypatch, caplog, label, kw, want, memo_full):
    """ONE read, the memo untouched (neither cleared nor asked: asked empty,
    it would read again), and the build gets that read's rows (GP 30) or, with
    none, the table on disk (GP 28). The memo's first read (GP 29) is never
    the answer: it is older than either."""
    memo = {BUILD_SHAPE: OLD} if memo_full else {}
    fn = _stub(monkeypatch, memo, NEW, **kw)
    with caplog.at_level("WARNING", logger="hoopsvalue"):
        got = utils._bref_stats_for_build(LIVE, background=True)
    assert fn.reads == [(LIVE, False)], label
    assert (fn.cleared, fn.computed) == ([], []), label
    assert memo == ({BUILD_SHAPE: OLD} if memo_full else {}), label
    assert list(got["GP"]) == [want], label
    assert fn.disk_reads == ([] if want == 30 else [(LIVE, False)]), label
    if kw.get("raise_on_read"):
        assert any("Basketball-Reference read" in r.getMessage() for r in caplog.records)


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


def test_an_hour_old_table_and_no_network_leaves_the_memo(real_memo):
    """The read fails: the build takes the table on disk, the memo keeps its
    first read for the request paths, and the network was asked once."""
    path = utils.bref_stats_path(LIVE)
    OLD.to_parquet(path, index=False)
    utils.fetch_bref_player_stats(LIVE, playoffs=False)
    NEW.to_parquet(path, index=False)
    old = time.time() - 2 * 3600
    os.utime(path, (old, old))                           # past its hour: a read means the network
    got = utils._bref_stats_for_build(LIVE, background=True)
    assert list(got["GP"]) == [30], "the failed read must leave the board the table on disk"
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
    assert list(got["GP"]) == [30]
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
