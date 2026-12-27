"""The Trade Machine's special trade-eligibility dates.

Barrett, 2026-12-21, "fix saddiq": a search answer citing Hoops Rumors said
Saddiq Bey cannot be traded until 2027-03-17, and the Trade Machine called Bey
to the Lakers for Sandro Mamukelashvili "Trade works". Bey's veteran extension
with New Orleans, signed 2026-09-17, is over the extend-and-trade limits, and
that bars a trade for six months (spec 7.7(c)). The engine had no such rule,
and the file it took signing dates from, data/real_signings_2026.csv, cannot
date one (utils.trade_signing). Nor does it carry every free agent signed in
season, whose three months run past Dec 15. The check of 2026-12-03 had listed
both kinds (receipt 2026-12-03-hoopsvalue-collins-extension-and-option.md,
"Found, NOT fixed").

data/special_trade_dates_2026_27.csv is Hoops Rumors' list of them. A row
carries the day the deal was signed, which the engine computes from, and the
day the engine must reach (`until`). For ten rows Hoops Rumors prints that day,
and the two are independent records of one fact, held to each other here; for
the five where it prints none (COMPUTED_UNTIL) `until` is the CBA's day from
`signed`, so the check guards the arithmetic and the engine, not the signing
day itself, which rests on the transaction logs the row cites. The page's half
(each row reaching its card over the signings file, and the browser's engine
holding him) is in tests/test_trade_machine_dates.py.
"""
from __future__ import annotations

import csv
import datetime as dt
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import utils  # noqa: E402
from trade_rules import (CBAConfig, Trade, TradePlayer, TradeTeam,  # noqa: E402
                         _tradeable_from, validate)
from utils import (JAN15_RULE_CSV, SPECIAL_TRADE_DATES_CSV, NameIndex,  # noqa: E402
                   special_trade_dates, today_et)

CFG = CBAConfig.load("2026-27")
FILE = ROOT / "data" / SPECIAL_TRADE_DATES_CSV
VIA = {"extension": "extension", "signing": "standard"}
TEAMS = {a for conf in utils.NBA_DIVISIONS.values() for div in conf.values() for a in div}
assert len(TEAMS) == 30


def _rows(path: Path = FILE) -> list:
    """A data CSV the way the Trade Machine reads one: # comments and blank
    lines out, the first remaining line is the header."""
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(
            x for x in f if x.strip() and not x.lstrip().startswith("#")))


def _same(a: str, b: str) -> bool:
    return NameIndex({a: 1}).get(b) is not None


# Hoops Rumors' list, as checked on 2026-12-21: (player, team, kind, signed,
# until). Pinned on purpose: a row dropped by accident would otherwise just
# quietly free a player months early.
HOOPS_RUMORS = {
    ("Jaden Bradley", "TOR", "signing", "2026-09-21", "2026-12-21"),
    ("Drew Peterson", "CHI", "signing", "2026-12-13", "2027-03-13"),
    ("Kevin Porter Jr.", "ORL", "signing", "2026-11-25", "2027-02-25"),
    ("Cam Thomas", "UTA", "signing", "2026-11-30", "2027-02-28"),
    ("Gabe Vincent", "SAC", "signing", "2026-11-23", "2027-02-23"),
    ("Blake Wesley", "IND", "signing", "2026-12-20", "2027-03-20"),
    # 2026-12-27: MIL terminated Gary Trent Jr.'s contract 12/25 and POR signed
    # him that evening. Hoops Rumors' list prints no day for him yet: the CBA's.
    ("Gary Trent Jr.", "POR", "signing", "2026-12-25", "2027-03-25"),
    ("Neemias Queta", "BOS", "extension", "2026-07-06", "2027-01-06"),
    ("Donovan Mitchell", "CLE", "extension", "2026-07-08", "2027-01-08"),
    ("Dillon Brooks", "PHX", "extension", "2026-08-08", "2027-02-08"),
    ("Saddiq Bey", "NOP", "extension", "2026-09-17", "2027-03-17"),
    ("Pelle Larsson", "MIA", "extension", "2026-09-22", "2027-03-22"),
    ("Stephen Curry", "GSW", "extension", "2026-09-25", "2027-03-25"),
    ("Payton Pritchard", "BOS", "extension", "2026-10-16", "2027-04-16"),
    ("Oso Ighodaro", "PHX", "extension", "2026-10-19", "2027-04-19"),
    ("Jaden McDaniels", "MIN", "extension", "2026-10-19", "2027-04-19"),
}

# The rows Hoops Rumors prints no day for, whose `until` the file computed from
# `signed` by the CBA (their source says "CBA from signed"). Pinned, so the set
# the engine check cannot independently confirm never grows unnoticed.
COMPUTED_UNTIL = {"Saddiq Bey", "Pelle Larsson", "Stephen Curry", "Payton Pritchard",
                  "Blake Wesley", "Gary Trent Jr."}

# Signed, and on Hoops Rumors' list, but not yet on our roster: such a row
# waits for its card (the page joins per team). Each must really be missing,
# so this empties as the roster catches up. Empty since 2026-12-21, when the
# December catch-up added Drew Peterson (CHI) and Blake Wesley (IND).
NOT_ON_OUR_ROSTER_YET = set()


def test_the_file_is_the_hoops_rumors_list():
    got = {(r["player"], r["team"], r["kind"], r["signed"], r["until"]) for r in _rows()}
    assert got == HOOPS_RUMORS, (sorted(got - HOOPS_RUMORS), sorted(HOOPS_RUMORS - got))


def test_the_engine_reaches_every_date_hoops_rumors_gives():
    """The day signed, through the engine's own rule (trade_rules._tradeable_from,
    which both engines share by parity), must give `until`. Where Hoops Rumors
    prints the day, a wrong signing day, a wrong kind or a wrong rule fails
    here; for COMPUTED_UNTIL only a wrong kind, a typo or a changed rule can
    (Bey at Hoops Rumors' 09-18 with until 03-18 would still pass: his day rests
    on the three transaction logs his row cites)."""
    wrong = []
    for r in _rows():
        day, _cite = _tradeable_from(TradePlayer(r["player"], 1.0, signed_date=r["signed"],
                                                 signed_via=VIA[r["kind"]]), CFG)
        if day is None or day.isoformat() != r["until"]:
            wrong.append((r["player"], r["kind"], r["signed"], r["until"],
                          day and day.isoformat()))
    assert not wrong, wrong


def test_the_rows_with_no_hoops_rumors_day_are_pinned():
    """Every other row's source names the Hoops Rumors page that prints its
    day; these five say the day is the CBA's from the day signed."""
    computed = {r["player"] for r in _rows() if r["source"].startswith("CBA from signed")}
    assert computed == COMPUTED_UNTIL
    printed = [r["player"] for r in _rows() if r["player"] not in COMPUTED_UNTIL
               and "Hoops Rumors" not in r["source"].split(";")[0]]
    assert not printed, printed


def test_every_row_is_well_formed_and_read():
    """A kind the reader knows, ISO days (the browser compares dates as text),
    a real team, a source, one row per player and team; and the reader keeps
    every row as the engine needs it."""
    rows = _rows()
    assert rows, "the file is empty"
    seen = []
    for r in rows:
        assert r["kind"] in VIA, r
        for k in ("signed", "until"):
            assert dt.date.fromisoformat(r[k]).isoformat() == r[k], (k, r)
        assert r["signed"] < r["until"], r
        assert r["team"] in TEAMS, r
        assert (r.get("source") or "").strip(), f"{r['player']}: no source"
        assert not [s for s in seen if s[0] == r["team"] and _same(s[1], r["player"])], (
            f"{r['player']} ({r['team']}) is listed twice")
        seen.append((r["team"], r["player"]))
    got = special_trade_dates(rows)
    for r in rows:
        assert (got.get(r["team"]) or NameIndex()).get(r["player"]) == {
            "date": r["signed"], "via": VIA[r["kind"]]}, r


def test_the_reader_skips_a_row_it_cannot_use():
    """A kind it does not know, a day that is not ISO (a month, or slashes),
    no team: skipped, so a typo frees nobody it should not and dates nobody
    wrongly. Of two rows for one player and team the LAST counts (NameIndex
    keeps the first value it is given, so the reader goes newest first)."""
    out = special_trade_dates([
        {"player": "Kept Extension", "team": "NOP", "kind": " Extension ", "signed": "2026-09-17"},
        {"player": "Unknown Kind", "team": "NOP", "kind": "trade", "signed": "2026-09-17"},
        {"player": "Slashed Day", "team": "NOP", "kind": "signing", "signed": "2026/11/11"},
        {"player": "Only A Month", "team": "NOP", "kind": "signing", "signed": "2026-11"},
        {"player": "Compact Day", "team": "NOP", "kind": "signing", "signed": "20261111"},
        {"player": "No Team", "team": "", "kind": "signing", "signed": "2026-11-11"},
        {"player": "Twice Listed", "team": "SAC", "kind": "signing", "signed": "2026-11-01"},
        {"player": "Twice Listed", "team": "SAC", "kind": "signing", "signed": "2026-11-11"},
    ])
    assert set(out) == {"NOP", "SAC"}
    nop = out["NOP"]
    assert nop.get("Kept Extension") == {"date": "2026-09-17", "via": "extension"}
    for name in ("Unknown Kind", "Slashed Day", "Only A Month", "Compact Day"):
        assert nop.get(name) is None, name
    assert out["SAC"].get("Twice Listed") == {"date": "2026-11-11", "via": "standard"}


def test_no_player_is_on_this_list_and_the_jan_15_list():
    """Hoops Rumors' special dates leave out the Dec 15 and Jan 15 players. A
    player on both files would be sent as a Bird re-signing (the Jan 15 raise
    decides the kind) on the special row's day: the Jan 15 floor stays and the
    six-month extension rule is lost (Bey would read 2027-01-15, not
    2027-03-17), so the two must never meet."""
    j15 = _rows(ROOT / "data" / JAN15_RULE_CSV)
    both = [r["player"] for r in _rows()
            for j in j15 if j["team"] == r["team"] and _same(j["player"], r["player"])]
    assert not both, both


def test_where_the_signings_file_dates_a_listed_player_the_two_agree():
    """data/real_signings_2026.csv dates some in-season signings to the day
    (Kevin Porter Jr., Gabe Vincent, Cam Thomas). Where a listed player has a
    row there for the same team, an extension row sits beside a row typed
    `extension` (a free-agent type would mean the two files disagree on what
    he signed), and a signing row agrees on the day when that row has one."""
    sigs = _rows(ROOT / "data" / "real_signings_2026.csv")
    bad = []
    for r in _rows():
        for s in sigs:
            if s["team"] != r["team"] or not _same(s["player"], r["player"]):
                continue
            kind = (s.get("type") or "").strip().lower()
            day = (s.get("signed_date") or "").strip()
            if r["kind"] == "extension" and kind != "extension":
                bad.append((r["player"], "typed " + kind))
            if r["kind"] == "signing" and len(day) == 10 and day != r["signed"]:
                bad.append((r["player"], day, r["signed"]))
    assert not bad, bad


def test_every_player_still_waiting_is_on_his_team():
    """data/master_roster.csv is the roster spine. A row whose day is still
    ahead must name the team that holds the player, or the page (which joins
    per team) never finds his card. A row whose day has passed stops mattering
    and is not asked about, so this only grows more lenient with time; a
    player waived before his day fails it, and that row should then go."""
    today = today_et()
    roster = _rows(ROOT / "data" / "master_roster.csv")

    def on_team(player, team):
        return any(m["team"] == team and m["kind"] == "standard"
                   and _same(m["player"], player) for m in roster)
    missing = [(r["player"], r["team"]) for r in _rows() if r["until"] > today
               and (r["player"], r["team"]) not in NOT_ON_OUR_ROSTER_YET
               and not on_team(r["player"], r["team"])]
    assert not missing, missing
    arrived = sorted(x for x in NOT_ON_OUR_ROSTER_YET if on_team(*x))
    assert not arrived, f"now on the roster, take them off NOT_ON_OUR_ROSTER_YET: {arrived}"


def test_the_file_is_tracked_so_it_ships_with_the_code():
    """The payload opens it on every build, and the file existing HERE proves
    nothing: untracked, a commit of the code alone ships a Trade Machine
    without the rule."""
    name = f"data/{SPECIAL_TRADE_DATES_CSV}"
    tracked = subprocess.run(["git", "ls-files", "--", name], cwd=ROOT,
                             capture_output=True, text=True).stdout.strip()
    assert tracked == name, f"{name} is not tracked in git; commit it with the code"


def test_six_months_is_the_config():
    assert CFG.extension_wait_months == 6


BEY_WAITS = ("Saddiq Bey signed an extension on 2026-09-17 and cannot be traded "
             "until 2027-03-17.")


@pytest.mark.parametrize("today, message", [
    ("2026-12-21", BEY_WAITS),       # the day Barrett asked
    ("2027-02-11", BEY_WAITS),       # deadline day: still waiting
    ("2027-03-16", BEY_WAITS),       # the day before (the window is shut too)
    ("2027-03-17", None),            # his day: the wait is over
    ("2027-04-12", None)])           # trading reopens
def test_the_python_engine_holds_bey_six_months(today, message):
    """trade_rules.py, the reference the page's engine is held to by parity:
    Bey for Mamukelashvili, the trade in Barrett's screenshot."""
    nop = TradeTeam(abbr="NOP", payroll=190.0, roster_size=15)
    lal = TradeTeam(abbr="LAL", payroll=205.0, roster_size=15)
    out = [TradePlayer("Saddiq Bey", 6.56, signed_date="2026-09-17", signed_via="extension")]
    back = [TradePlayer("Sandro Mamukelashvili", 13.0)]
    nop.out_players, lal.in_players = out, out
    lal.out_players, nop.in_players = back, back
    r = validate(Trade(teams=[nop, lal], trade_date=today), CFG)
    got = [v.message for v in r.violations if v.code == "RECENTLY_SIGNED"]
    assert got == ([message] if message else [])
