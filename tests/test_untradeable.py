"""Players no trade may send this season: data/untradeable_2026_27.csv.

The NBA's 2026-12-19 ruling (Milwaukee's salary-cap circumvention) cut Gary
Trent Jr.'s deal to one year and bars Milwaukee from trading it, or ever
re-signing or reacquiring him. He is also on the Jan 15 list, so both engines
read "cannot be traded until 2027-01-15" and from that day let him go
(receipt 2026-12-21-hoopsvalue-december-roster-catch-up.md, open item 1;
Barrett, 2026-12-24: "fix all of those").

A row here is a bar no day lifts. The engine refuses the trade (UNTRADEABLE,
spec 7.9), with the row's cite under the refusal, and does not report the
player's signing wait beside it. The page's half (the card carries the cite,
the browser's engine refuses him) is in tests/test_trade_machine_dates.py and
tests/test_trade_machine_summary.py; the parity vectors hold the two engines
to one sentence (tests/test_trade_vectors_js.py).

2026-12-27 (Barrett: "move trent to portland"): Milwaukee terminated the
contract on 2026-12-25 and Portland signed him that evening, so the MIL row
went with it (the file's upkeep rule). A POR row keeps him refused: his
one-season deal waits until 2027-03-25, after the deadline
(data/special_trade_dates_2026_27.csv), and CBA Art. VII 8(c) then bars a
last-season deal, which neither engine models (spec 7.8). Without it his
trades read "Works after the season", including one back to Milwaukee
(review, 2026-12-27).
"""
from __future__ import annotations

import csv
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import utils  # noqa: E402
from trade_rules import CBAConfig, Trade, TradePlayer, TradeTeam, validate  # noqa: E402
from utils import JAN15_RULE_CSV, UNTRADEABLE_CSV, NameIndex, untradeable_players  # noqa: E402

CFG = CBAConfig.load("2026-27")
FILE = ROOT / "data" / UNTRADEABLE_CSV
TEAMS = {a for conf in utils.NBA_DIVISIONS.values() for div in conf.values() for a in div}
TRENT_CITE = "NBA ruling, Dec 19, 2026 (salary-cap circumvention)"
REFUSED = "Gary Trent Jr. cannot be traded this season."


def _rows(path: Path = FILE) -> list:
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(
            x for x in f if x.strip() and not x.lstrip().startswith("#")))


def test_the_file_is_tracked_so_it_ships_with_the_code():
    """Optional to the page, like the other season files: untracked, a commit
    of the code alone ships a Trade Machine that lets Trent go on Jan 15."""
    name = f"data/{UNTRADEABLE_CSV}"
    tracked = subprocess.run(["git", "ls-files", "--", name], cwd=ROOT,
                             capture_output=True, text=True).stdout.strip()
    assert tracked == name, f"{name} is not tracked in git; commit it with the code"


POR_CITE = ("Signed Dec 25, 2026 for this season only; his three-month wait ends Mar 25, "
            "after the deadline, so no trade this season (CBA Art. VII 8(c), 8(d))")


def test_trent_is_refused_on_portland_not_milwaukee():
    """Pinned. Milwaukee terminated the contract the ruling barred it from
    trading (2026-12-25), so the MIL row went with it. His Portland deal is a
    December signing whose three-month wait ends after the deadline, where
    8(c) takes over; a row dropped by accident would let the page call his
    trades "Works after the season"."""
    assert [(r["player"], r["team"], r["cite"]) for r in _rows()
            if NameIndex({r["player"]: 1}).get("Gary Trent Jr.")] == [
        ("Gary Trent Jr.", "POR", POR_CITE)]
    special = _rows(ROOT / "data" / utils.SPECIAL_TRADE_DATES_CSV)
    assert [(r["team"], r["kind"], r["signed"], r["until"]) for r in special
            if r["player"] == "Gary Trent Jr."] == [("POR", "signing", "2026-12-25", "2027-03-25")]
    assert "2027-03-25" > CFG.trade_deadline, "his wait no longer passes the deadline"


def test_every_row_is_well_formed_and_read():
    """Empty this season since 2026-12-27; the header must still be the one
    the reader expects, and any row a new ruling adds must be complete."""
    with FILE.open(encoding="utf-8") as f:
        header = next(x for x in f if x.strip() and not x.lstrip().startswith("#"))
    assert header.strip().split(",") == ["player", "team", "cite", "source"]
    rows = _rows()
    if not rows:
        assert untradeable_players(rows) == {}
    for r in rows:
        assert r["team"] in TEAMS, r
        assert r["player"].strip() and r["cite"].strip(), r
        assert r["source"].startswith("https://"), r
        assert "\u2014" not in r["cite"] and "\u2013" not in r["cite"], r   # printed on the page
    got = untradeable_players(rows)
    assert set(got) == {r["team"] for r in rows}
    for r in rows:
        assert got[r["team"]].get(r["player"]) == r["cite"]


def test_the_reader_skips_a_row_it_cannot_use():
    out = untradeable_players([
        {"player": "No Team", "team": "", "cite": "x"},
        {"player": "", "team": "MIL", "cite": "x"},
        {"player": "No Cite", "team": "MIL", "cite": "  "},
        {"player": "Kept", "team": "MIL", "cite": "a ruling"}])
    assert list(out) == ["MIL"]
    assert out["MIL"].get("Kept") == "a ruling"
    assert out["MIL"].get("No Cite") is None


def test_every_listed_player_is_on_his_team():
    """The page joins per team: a row naming a team he has left acts on no
    card. The upkeep rule is to delete it in the same change, and this fails
    until someone does (it did, for Trent, until his row went on 2026-12-27)."""
    roster = _rows(ROOT / "data" / "master_roster.csv")
    for r in _rows():
        assert any(m["team"] == r["team"] and m["kind"] in ("standard", "two_way")
                   and NameIndex({m["player"]: 1}).get(r["player"])
                   for m in roster), (r["player"], r["team"])


def test_trent_left_the_jan_15_list_with_his_release():
    """His Jan 15 wait belonged to the terminated Milwaukee contract, and went
    with it. The case for the refusal outranking a wait (the tests below) is
    kept on a planted card: a teammate's or a new ruling's."""
    j15 = _rows(ROOT / "data" / JAN15_RULE_CSV)
    assert not any(r["player"] == "Gary Trent Jr." for r in j15)


def _trade(day, out, back_salary=15.0, mil_roster=14):
    mil = TradeTeam(abbr="MIL", payroll=180.0, roster_size=mil_roster)
    other = TradeTeam(abbr="BKN", payroll=150.0, roster_size=14)
    back = [TradePlayer("Back", back_salary)]
    mil.out_players, other.in_players = out, out
    other.out_players, mil.in_players = back, back
    return validate(Trade(teams=[mil, other], trade_date=day), CFG)


def _trent(ruled=True):
    return TradePlayer("Gary Trent Jr.", 15.2, signed_date="2026-07-01",
                       signed_via="bird_resign", raise_pct=31.4,
                       untradeable=TRENT_CITE if ruled else "")


@pytest.mark.parametrize("day", ["2026-12-24", "2027-01-14", "2027-01-15", "2027-02-11",
                                 "2027-06-01"])
def test_the_python_engine_refuses_him_on_every_day(day):
    r = _trade(day, [_trent()])
    assert not r.legal
    mine = [(v.code, v.team, v.message, v.rule_cite) for v in r.violations
            if "Trent" in v.message]
    assert mine == [("UNTRADEABLE", "MIL", REFUSED, TRENT_CITE)], (day, mine)


@pytest.mark.parametrize("day, wait", [("2026-12-24", True), ("2027-01-15", False)])
def test_without_the_ruling_the_same_card_waits_for_jan_15(day, wait):
    """The control, and the bug: his card as it was, a Bird re-signing over
    20%, waits for Jan 15 and then trades."""
    r = _trade(day, [_trent(ruled=False)])
    codes = sorted(v.code for v in r.violations)
    assert codes == (["RECENTLY_SIGNED"] if wait else []), (day, codes)
    if wait:
        assert r.violations[0].message.endswith("cannot be traded until 2027-01-15.")


def test_a_teammates_own_wait_is_still_told():
    july = TradePlayer("Signed In July", 5.0, signed_date="2026-07-10")
    r = _trade("2026-12-10", [_trent(), july], back_salary=20.0, mil_roster=13)
    got = sorted((v.code, v.message) for v in r.violations)
    assert got == [("RECENTLY_SIGNED", "Signed In July signed recently and cannot be "
                    "traded until 2026-12-15."), ("UNTRADEABLE", REFUSED)]


def test_receiving_him_is_not_refused_by_the_receiver():
    """The bar is on the team that holds him: the refusal is filed under MIL,
    once, never under the team he would go to."""
    r = _trade("2026-12-24", [_trent()])
    assert [v.team for v in r.violations if v.code == "UNTRADEABLE"] == ["MIL"]
