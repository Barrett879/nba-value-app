"""The per-game line on a player card is the season its SCORE is on.

Barrett, 2026-12-10: "have other players not had their scores updated this
season?" The scores had (only Keegan Murray's carried an old override), but the
Rosters page printed LAST season's per-game line for everybody, next to this
season's score and with no tag: 414 players showed last season's points beside
a current score, and 72 who had played this season (mostly rookies) showed no
line at all. The Trade Machine already had the right rule in its own copy.

The rule now lives in one function, utils.season_line, and both pages call it.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from utils import season_line  # noqa: E402

PRIOR = {"ppg": 22.5, "apg": 4.8, "rpg": 10.1, "dl": 1.2, "age": 24}
CUR = {"ppg": 24.0, "apg": 5.1, "rpg": 9.6}


def test_a_current_score_gets_this_seasons_line():
    out = season_line(PRIOR, CUR, None, "25-26")
    assert out == {"ppg": 24.0, "apg": 5.1, "rpg": 9.6, "dl": 1.2}
    assert "box_yr" not in out           # the current season carries no tag


def test_a_prior_score_keeps_its_own_seasons_line_even_with_games_now():
    """A score tagged (25-26) is a 25-26 number, so its line is too, whatever
    the player has done since: the line never disagrees with the score."""
    out = season_line(PRIOR, CUR, "25-26", "25-26")
    assert (out["ppg"], out["box_yr"]) == (22.5, "25-26")


def test_a_current_score_with_no_current_line_falls_back_tagged():
    out = season_line(PRIOR, None, None, "25-26")
    assert (out["ppg"], out["box_yr"]) == (22.5, "25-26")


def test_a_rookie_gets_his_first_line():
    """No prior season at all: the line is this season's, and there is no
    D-LEBRON to show."""
    out = season_line(None, CUR, None, "25-26")
    assert out == {"ppg": 24.0, "apg": 5.1, "rpg": 9.6, "dl": None}


def test_no_line_at_all_is_empty():
    assert season_line(None, None, None, "25-26") == {}
    assert season_line({}, None, "24-25", "25-26") == {}


def test_each_page_keeps_its_own_tag_format():
    assert season_line(PRIOR, None, "2025-26", "2025-26")["box_yr"] == "2025-26"   # Trade Machine
    assert season_line(PRIOR, None, "25-26", "25-26")["box_yr"] == "25-26"         # Rosters


def test_both_pages_call_the_one_rule():
    """The bug was two copies of one rule, one fixed and one not."""
    tm = (ROOT / "pages" / "Trade_Machine.py").read_text(encoding="utf-8")
    ro = (ROOT / "pages" / "Rosters.py").read_text(encoding="utf-8")
    assert "return season_line(_box_prior.get(name), _box_cur.get(name), bs_yr, _PRIOR)" in tm
    assert "out.update(season_line(prior, box_cur.get(name), bs_yr, _tag(_PRIOR)))" in ro
    # no card spreads last season's line in directly any more
    assert "**(box.get(" not in ro, "a card still takes last season's line raw"
    assert ro.count("**line_of(") == 2


def test_rosters_reads_this_seasons_line_from_the_committed_artifact():
    """Never league_stats_<current>.parquet or fetch_league_stats: on Render the
    live season has no league_stats file. The same per_game artifact (and the
    same version literal) the games-played column already reads."""
    ro = (ROOT / "pages" / "Rosters.py").read_text(encoding="utf-8")
    assert re.search(r"per_game_\{_CUR\.replace\('-', '_'\)\}_v\d+\.json", ro)
    assert "box_cur.add(_nm" in ro
    assert "league_stats_{_CUR" not in ro


# ── the template prints what the payload says ────────────────────────────────

def _stat_line(cards: list, tmp_path) -> list:
    src = (ROOT / "templates" / "rosters.html").read_text(encoding="utf-8")
    esc = re.search(r"(const esc = s => .*?;\n)", src, re.S)
    fn = re.search(r"(function statLine\(p\)\{.*?\n\})", src, re.S)
    assert esc and fn, "repoint this test: esc or statLine moved"
    js = (esc.group(1) + fn.group(1) + "\nvar CARDS = " + json.dumps(cards)
          + ";\nJSON.stringify(CARDS.map(statLine));\n")
    fp = tmp_path / "statline.js"
    fp.write_text(js, encoding="utf-8")
    r = subprocess.run(["osascript", "-l", "JavaScript", str(fp)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout.strip())


def test_the_card_tags_a_line_that_is_not_this_season(tmp_path):
    cur = dict(season_line(PRIOR, CUR, None, "25-26"), age=24, barrett=33.7, bs_yr=None)
    old = dict(season_line(PRIOR, CUR, "25-26", "25-26"), age=24, barrett=7.2, bs_yr="25-26")
    rookie = dict(season_line(None, CUR, None, "25-26"), barrett=8.8, bs_yr=None)
    a, b, c = _stat_line([cur, old, rookie], tmp_path)
    assert "33.7 BS &middot; 24.0p 5.1a 9.6r &middot;" in a and "(25-26)" not in a
    assert "7.2 BS (25-26) &middot; 22.5p 4.8a 10.1r (25-26)" in b
    assert "8.8 BS &middot; 24.0p 5.1a 9.6r" in c and "DLEB" not in c
    # D-LEBRON says which season it is, without naming one that will go stale
    assert 'title="Defensive LEBRON from last season' in a
