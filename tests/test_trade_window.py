"""After the trade deadline (2026-12-15, Barrett: "do all this").

A team trades again once its own season is over (Hoops Rumors' 2026 deadline
primer; the Desmond Bane trade went official during the 2025 Finals). So no
team can trade from the day after the deadline through the regular season's
last day (TRADE_WINDOW), and from `trading_reopens` until the Finals end only a
team that is out can (TRADE_AFTER_SEASON, a note: nothing here knows who is
still playing).
"""
import dataclasses
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from trade_rules import CBAConfig, Trade, TradePlayer, TradeTeam, validate  # noqa: E402

CFG = CBAConfig.load("2026-27")


def test_the_config_carries_the_days():
    assert CFG.trade_deadline == "2027-02-11"
    assert CFG.trading_reopens == "2027-04-12"       # the regular season ends Sunday 2027-04-11
    # finals_last_day is not pinned: docs/season_rollover.md has it set once the
    # NBA announces the Finals (a pin to null broke that edit; review,
    # 2026-12-16). Set, it is a day in June, after trading reopens.
    assert CFG.finals_last_day is None or "2027-06-01" <= CFG.finals_last_day <= "2027-06-30"


def _trade(day, cfg=CFG):
    a = TradeTeam("AAA", payroll=150.0, roster_size=14)
    b = TradeTeam("BBB", payroll=150.0, roster_size=14)
    pa, pb = TradePlayer("A", 10.0), TradePlayer("B", 10.0)
    a.out_players, b.in_players = [pa], [pa]
    b.out_players, a.in_players = [pb], [pb]
    return validate(Trade(teams=[a, b], trade_date=day), cfg)


@pytest.mark.parametrize("day,vio,note", [
    ("2027-02-11", False, False),      # deadline day: open until 3:00 pm ET
    ("2027-02-12", True, False),
    ("2027-03-15", True, False),
    ("2027-04-11", True, False),       # the regular season's last day
    ("2027-04-12", False, True),       # a team whose season is over trades again
    ("2027-05-15", False, True),       # inside any playoffs, whatever day the Finals end
    ("2027-07-01", False, False),      # the next league year
    ("2026-12-20", False, False),
])
def test_the_window_and_the_note(day, vio, note):
    r = _trade(day)
    assert [v.code for v in r.violations] == (["TRADE_WINDOW"] if vio else [])
    assert [n.code for n in r.notes if not n.team] == (["TRADE_AFTER_SEASON"] if note else [])
    assert r.legal is (not vio)


def test_the_sentences():
    v = _trade("2027-03-01").violations[0]
    assert (v.team, v.message) == ("", (
        "No trade can be made after the trade deadline (2027-02-11) until the regular season "
        "is over. From 2027-04-12 a team can trade again once its own season ends."))
    n = next(x for x in _trade("2027-05-01").notes if x.code == "TRADE_AFTER_SEASON")
    assert n.message == ("Until the Finals end, a team can trade only once its own season is "
                         "over: a team still in the play-in or the playoffs cannot until it is "
                         "eliminated.")


def test_the_note_ends_with_the_finals_once_they_are_set():
    cfg = dataclasses.replace(CFG, finals_last_day="2027-06-19")
    assert [n.code for n in _trade("2027-06-19", cfg).notes if not n.team] == ["TRADE_AFTER_SEASON"]
    assert [n.code for n in _trade("2027-06-20", cfg).notes if not n.team] == []


@pytest.mark.parametrize("day,note", [("2027-06-30", True), ("2027-07-01", False)])
def test_with_no_finals_date_the_note_runs_to_the_cap_years_end(day, note):
    """On a copy: the live config may carry the Finals' last day by then."""
    cfg = dataclasses.replace(CFG, finals_last_day=None)
    assert [n.code for n in _trade(day, cfg).notes if not n.team] == (["TRADE_AFTER_SEASON"] if note else [])
