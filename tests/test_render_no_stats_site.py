"""Render cannot reach stats.nba.com, so its readers answer at once there.

Review, 2026-12-23: with no copy on disk (the live season has no committed
league_stats or advanced parquet) every hourly memo miss on Render blocked a
visitor while a reader's retry loop timed out against a site Render cannot
reach, to hand back nothing: fetch_league_stats about 52 s (_bootstrap_warm
after every deploy, Search, the Contract Predictor), fetch_advanced_stats
EIGHT tries, about 3 min (the Contract Predictor), fetch_monthly_scores and
the splits panel about 48 s each (Rankings). Barrett, 2026-12-24: "fix all of
those". Each now asks utils._on_render() first and returns at once what its
loop ends in. A second review the same day found one more on a request path,
fetch_rookie_scale_players (15 s per season with no committed set), at the
end of this file.

Every test plants nba_api's endpoints with a stand-in that RECORDS each
request and refuses it, and records every sleep. On Render nothing may be
asked for and nothing slept. The control runs the same call off Render and
expects the stand-in to be asked, so a stand-in that is not on the real
request path cannot make the Render half pass.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import utils  # noqa: E402

LIVE = utils.SEASONS[0]


class _Site:
    """nba_api endpoint modules as one stand-in: any endpoint class built from
    it is a request, recorded and refused as an unreachable site refuses it."""

    def __init__(self, calls: list, module: str):
        self.calls, self.module = calls, module

    def __getattr__(self, cls):
        if cls.startswith("__"):
            raise AttributeError(cls)

        def request(*a, **k):
            self.calls.append(f"{self.module}.{cls}")
            raise ConnectionError("stats.nba.com is unreachable from here")
        return request


@pytest.fixture
def site(monkeypatch, tmp_path):
    """An empty cache, every stats.nba.com endpoint planted, sleeps recorded.
    Returns (requests, sleeps, background refreshes); the test sets the host."""
    calls, sleeps, bg = [], [], []
    monkeypatch.setattr(utils, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(utils.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(utils, "_refresh_in_background",
                        lambda key, fn: bg.append(key))
    # module-level lazy endpoints (utils.leaguedashplayerstats, ...)
    for name in ("leaguedashplayerstats", "playercareerstats", "playerindex"):
        monkeypatch.setattr(utils, name, _Site(calls, name))
    # and the ones a reader imports itself, `from nba_api.stats.endpoints import x`
    import nba_api.stats.endpoints as eps
    for name in ("leaguedashplayerstats", "playergamelog", "teamgamelog",
                 "leaguedashteamstats"):
        mod = _Site(calls, name)
        monkeypatch.setattr(eps, name, mod, raising=False)
        monkeypatch.setitem(sys.modules, f"nba_api.stats.endpoints.{name}", mod)
    return calls, sleeps, bg


def _host(monkeypatch, render: bool):
    monkeypatch.setattr(utils, "_on_render", lambda: render)


# (label, call) -- each answers with an empty frame, or None for the bare fetch
READERS = [
    ("player table", lambda: utils._league_stats_live(LIVE, "Regular Season",
                                                       utils._dc_path("x.parquet"))),
    ("league stats", lambda: utils.fetch_league_stats.__wrapped__(LIVE)),
    ("advanced stats", lambda: utils.fetch_advanced_stats.__wrapped__(LIVE)),
    ("monthly scores", lambda: utils.fetch_monthly_scores.__wrapped__(203999, LIVE)),
    ("season splits", lambda: utils._player_season_splits_raw(203999, LIVE)),
]


@pytest.mark.parametrize("label, call", READERS, ids=[r[0] for r in READERS])
def test_on_render_a_reader_asks_nothing_and_waits_for_nothing(monkeypatch, site, label, call):
    calls, sleeps, bg = site
    _host(monkeypatch, True)
    t0 = time.monotonic()
    got = call()
    assert (calls, sleeps, bg) == ([], [], []), (label, calls, sleeps, bg)
    assert time.monotonic() - t0 < 2.0, label
    if label == "player table":
        assert got is None
    else:
        assert isinstance(got, pd.DataFrame) and got.empty, label


@pytest.mark.parametrize("label, call", READERS, ids=[r[0] for r in READERS])
def test_off_render_the_same_reader_asks_the_site(monkeypatch, site, label, call):
    """The control: the stand-in is on each reader's real request path, so the
    Render half's empty record means the request was never made."""
    calls, sleeps, _bg = site
    _host(monkeypatch, False)
    got = call()
    assert calls, f"{label}: the planted endpoint was never asked, so the Render test proves nothing"
    assert sleeps, label            # its retries back off, as they did on Render
    assert got is None if label == "player table" else got.empty


def test_advanced_stats_on_disk_are_served_on_render_without_a_refresh(monkeypatch, site, tmp_path):
    """A copy on disk past its hour is what the reader serves; off Render it
    also starts a refresh behind the visitor, which on Render could only time
    out, so there it is never started."""
    calls, sleeps, bg = site
    path = tmp_path / f"adv_stats_{LIVE.replace('-', '_')}.parquet"
    pd.DataFrame({"PLAYER_ID": [1], "USG_PCT": [0.3]}).to_parquet(path, index=False)
    old = time.time() - 3 * 86_400
    os.utime(path, (old, old))
    monkeypatch.setattr(utils, "season_is_live", lambda s: s == LIVE)
    _host(monkeypatch, True)
    got = utils.fetch_advanced_stats.__wrapped__(LIVE)
    assert list(got["USG_PCT"]) == [0.3]
    assert (calls, sleeps, bg) == ([], [], [])
    _host(monkeypatch, False)
    utils.fetch_advanced_stats.__wrapped__(LIVE)
    assert bg == [str(path)], "control: off Render a stale copy starts a refresh"


def test_a_finished_season_on_disk_still_reads_on_render(monkeypatch, site, tmp_path):
    """The guard sits after the disk: a committed, final season's file is read
    on Render exactly as before."""
    calls, sleeps, bg = site
    season = utils.SEASONS[1]
    path = tmp_path / f"league_stats_{season.replace('-', '_')}.parquet"
    pd.DataFrame({"PLAYER_NAME": ["A"], "PTS": [10.0]}).to_parquet(path, index=False)
    monkeypatch.setattr(utils, "season_is_live", lambda s: False)
    _host(monkeypatch, True)
    got = utils.fetch_league_stats.__wrapped__(season)
    assert list(got["PLAYER_NAME"]) == ["A"]
    assert (calls, sleeps, bg) == ([], [], [])


def test_render_logs_no_failure_for_the_answer_it_expects(monkeypatch, site, caplog):
    """None from the bare fetch is a FAILURE everywhere but Render, where it is
    the only answer there is: no warning an hour for it."""
    _host(monkeypatch, True)
    with caplog.at_level("WARNING", logger="hoopsvalue"):
        utils.fetch_league_stats.__wrapped__(LIVE)
    assert not [r for r in caplog.records if "league stats fetch failed" in r.getMessage()]
    _host(monkeypatch, False)
    with caplog.at_level("WARNING", logger="hoopsvalue"):
        utils.fetch_league_stats.__wrapped__(LIVE)
    assert [r for r in caplog.records if "league stats fetch failed" in r.getMessage()]


# --- the rookie-scale set (second review, 2026-12-24) ----------------------
# fetch_rookie_scale_players derives a season's set from a live PlayerIndex
# request (timeout 15 s) whenever none is on disk, and only the two newest
# seasons' sets are committed. Rankings asks for the selected season at module
# level, so on Render a visitor picking 2024-25 waited out the timeout for an
# empty set, once per season and day. No retry loop here, so no sleeps to
# count: the record is the request itself.

HISTORIC = "2015-16"


def test_rookie_scale_on_render_derives_nothing(monkeypatch, site):
    calls, sleeps, bg = site
    _host(monkeypatch, True)
    t0 = time.monotonic()
    got = utils.fetch_rookie_scale_players.__wrapped__(HISTORIC)
    assert got == set()
    assert (calls, sleeps, bg) == ([], [], [])
    assert time.monotonic() - t0 < 2.0
    _host(monkeypatch, False)
    assert utils.fetch_rookie_scale_players.__wrapped__(HISTORIC) == set()
    assert calls == ["playerindex.PlayerIndex"], (
        "control: off Render the derive asks the planted site, so the Render "
        "half's empty record means it was never asked")


def test_rookie_scale_on_disk_is_served_on_render_without_a_refresh(monkeypatch, site, tmp_path):
    """A set on disk past its day is served at once either way; off Render a
    refresh starts behind the visitor, which on Render could only time out."""
    calls, sleeps, bg = site
    path = tmp_path / f"rookie_scale_{HISTORIC.replace('-', '_')}_v3.pkl"
    utils._pkl_save(path, {"a rookie", "another"})
    old = time.time() - 3 * 86_400
    os.utime(path, (old, old))
    _host(monkeypatch, True)
    assert utils.fetch_rookie_scale_players.__wrapped__(HISTORIC) == {"a rookie", "another"}
    assert (calls, sleeps, bg) == ([], [], [])
    _host(monkeypatch, False)
    assert utils.fetch_rookie_scale_players.__wrapped__(HISTORIC) == {"a rookie", "another"}
    assert bg == [path.name], "control: off Render a stale set starts a refresh"
    assert calls == []
