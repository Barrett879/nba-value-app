"""The NBA Cup championship is not a regular-season game here.

Barrett, 2026-12-17: "do not include the cup, but remind me of that next week
in case i change my mind". The championship (SAS at BOS, 2026-12-11) counts
for nothing in the regular season, neither the standings nor anyone's
statistics (NBA rule), and the official stat feed leaves it out. ESPN files it
as a regular-season game all the same (season type 2) and marks it only by its
competition type, "CC". Counted, its lineups went into the defensive blend and
both finalists stood a game ahead of the stat feed for the rest of the season.

One rule, def_lib.regular_season_event, for every reader of ESPN's scoreboard;
def_lib.COUNT_CUP_FINAL turns the final back on. Every test runs on
constructed events, never the live feed.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import io
import json
import logging
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

logging.disable(logging.WARNING)
import def_lib as L  # noqa: E402
logging.disable(logging.NOTSET)


def _event(away, home, season_type=2, comp_type="STD", eid="401900002"):
    return {"id": eid, "season": {"type": season_type},
            "competitions": [{"type": {"abbreviation": comp_type},
                              "status": {"type": {"completed": True}},
                              "competitors": [
                                  {"homeAway": "away", "team": {"abbreviation": away}},
                                  {"homeAway": "home", "team": {"abbreviation": home}}]}]}


CUP_FINAL = _event("SA", "BOS", comp_type="CC", eid="401900001")
ORDINARY = _event("NY", "CHA")
PRESEASON = _event("BOS", "ATL", season_type=1, eid="401900003")


def test_the_cup_final_is_not_a_regular_season_game(monkeypatch):
    assert L.COUNT_CUP_FINAL is False
    assert L.regular_season_event(ORDINARY)
    assert not L.regular_season_event(CUP_FINAL)
    assert not L.regular_season_event(PRESEASON)
    # the switch counts the final and nothing else
    monkeypatch.setattr(L, "COUNT_CUP_FINAL", True)
    assert L.regular_season_event(CUP_FINAL)
    assert not L.regular_season_event(PRESEASON)


def _scoreboard(monkeypatch, tmp_path, by_day):
    """ESPN's scoreboard, constructed: by_day maps YYYYMMDD to its events,
    every other day has none; days are saved under tmp_path only."""
    import urllib.request
    monkeypatch.setattr(L, "_ESPN_DIR", tmp_path)

    def fake(req, timeout=30):
        day = req.full_url.split("dates=")[1]
        return io.BytesIO(json.dumps({"events": by_day.get(day, [])}).encode())
    monkeypatch.setattr(urllib.request, "urlopen", fake)


def test_espn_completed_leaves_the_cup_final_out(monkeypatch, tmp_path):
    _scoreboard(monkeypatch, tmp_path, {"20261211": [CUP_FINAL], "20261210": [ORDINARY]})
    got = L.espn_completed("2026-27", today=dt.date(2026, 12, 17))
    assert ("NYK", "CHA", "20261210") in got
    assert ("SAS", "BOS", "20261211") not in got
    # a past day is saved as it was filtered, which is why turning the switch
    # on means deleting that day's file
    assert json.loads((tmp_path / "20261211.json").read_text()) == []
    monkeypatch.setattr(L, "COUNT_CUP_FINAL", True)
    assert ("SAS", "BOS", "20261211") not in L.espn_completed("2026-27", today=dt.date(2026, 12, 17))
    (tmp_path / "20261211.json").unlink()
    assert ("SAS", "BOS", "20261211") in L.espn_completed("2026-27", today=dt.date(2026, 12, 17))


def _provisional():
    spec = importlib.util.spec_from_file_location(
        "fetch_provisional_box_scores", ROOT / "scripts" / "fetch_provisional_box_scores.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_provisional_box_scores_skip_the_cup_final(monkeypatch, capsys):
    """The provisional ingest takes every completed game on a date it is
    given. On the final's date it takes nothing and asks for no box score."""
    mod = _provisional()
    asked = []

    def fake_get(url):
        asked.append(url)
        if "scoreboard" in url:
            return {"events": [CUP_FINAL]}
        raise AssertionError(f"asked for a box score: {url}")
    monkeypatch.setattr(mod, "get", fake_get)
    monkeypatch.setattr(sys, "argv", ["fetch_provisional_box_scores.py", "2026-12-11"])
    assert mod.main() == 0
    assert "nothing to ingest" in capsys.readouterr().out
    assert len(asked) == 1
    # the control: an ordinary game on that date does go on to its box score
    monkeypatch.setattr(mod, "get", lambda url: {"events": [ORDINARY]} if "scoreboard" in url
                        else (_ for _ in ()).throw(AssertionError(f"asked for a box score: {url}")))
    with pytest.raises(AssertionError, match="asked for a box score"):
        mod.main()


def test_every_scoreboard_reader_uses_the_one_rule():
    """espn_completed, the lineup backfill and the provisional box scores
    read the scoreboard; each asks regular_season_event, and none tests the
    season type by hand (a reader that did would count the final again)."""
    readers = {"scripts/def_lib.py": "if not regular_season_event(e):",
               "scripts/espn_lineupopp.py": "if not L.regular_season_event(x):",
               "scripts/fetch_provisional_box_scores.py": "and regular_season_event(e)]"}
    for path, call in readers.items():
        src = (ROOT / path).read_text(encoding="utf-8")
        assert call in src, f"{path} no longer asks regular_season_event"
        by_hand = re.findall(r'get\("season"\)[^\n]*\.get\("type"\)\s*[!=]=\s*2', src)
        assert len(by_hand) == (1 if path == "scripts/def_lib.py" else 0), (path, by_hand)
