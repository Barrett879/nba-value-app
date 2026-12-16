"""The two-month aggregation freeze on a player acquired by trade (spec 1.11),
and the hard caps that follow from how a side is matched.

Barrett, 2026-12-11, with Michael Porter Jr. and Herbert Jones going to the
Lakers for Austin Reaves and Jarred Vanderbilt: "cant mpj not be traded for a
while now too?". A player acquired with an exception CAN be traded at once,
alone; for two months his salary may not be COMBINED with others' to match
(CBA Art. VII 6(j)(4)(i)), and one acquired on or before Dec 16 may also be
combined on deadline day or the day before.

The engine had the rule and it never fired: every Trade Machine card sent
acquired_date null. data/trade_acquisitions_2026_27.csv now carries the dates.
The rule was also a head count (two or more outgoing), which would have
blocked Barrett's trade though nothing in it is combined: Porter's $40.8M
covers Reaves's $41.2M alone under New Orleans' matching rule.

The review of that change (2026-12-11) found the packing that replaced the head
count too strict on real trades (Jalen Green, Herbert Jones and Jeremiah Fears
for Jalen Johnson, Dyson Daniels and Luguentz Dort read "Works from Feb 3"),
naming frozen players who were matched alone, and silent about a hard cap:
Porter alone on Reaves takes back more than 100% of his salary, the expanded
exception, which hard-caps New Orleans at the first apron. trade_rules now
searches exactly (_fits, _grouped_fits, _match_plan); the brute-force tests
below hold it to an independent search.
"""
from __future__ import annotations

import csv
import json
import re
import sys
from datetime import date
from itertools import product
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import trade_rules as tr  # noqa: E402
from trade_rules import CBAConfig, Trade, TradePlayer, TradeTeam, validate  # noqa: E402
from utils import TRADE_ACQUISITIONS_CSV, NameIndex  # noqa: E402

CFG = CBAConfig.load("2026-27")
ACQ = ROOT / "data" / TRADE_ACQUISITIONS_CSV


def _team(abbr, payroll, out=(), roster=14):
    return TradeTeam(abbr=abbr, payroll=payroll, roster_size=roster,
                     owned_future_firsts=[], out_players=list(out))


def _trade(a, b, date_):
    a.in_players, b.in_players = list(b.out_players), list(a.out_players)
    return validate(Trade(teams=[a, b], trade_date=date_), CFG)


def _mpj():
    return TradePlayer("Michael Porter Jr.", 40.81, acquired_date="2026-12-11")


def _codes(r, team=None):
    return {v.code for v in r.violations if team is None or v.team == team}


def _notes(r, team=None):
    return {n.code for n in r.notes if team is None or n.team == team}


def _waits(r):
    return [v.message for v in r.violations if v.code == "AGGREGATION_WAIT"]


def test_the_config_carries_the_carve_out():
    assert CFG.aggregation_wait_months == 2
    assert CFG.aggregation_carveout_by == "2026-12-16" and CFG.trade_deadline == "2027-02-11"


@pytest.mark.parametrize("acquired,until", [
    ("2026-11-08", "2027-01-08"),       # Nique Clifford: two months
    ("2026-12-03", "2027-02-03"),       # Murray and Green
    ("2026-12-11", "2027-02-10"),       # the four of the Nets-Pelicans trade: the day before the deadline
    ("2026-12-16", "2027-02-10"),       # the last day the carve-out takes
    ("2026-12-17", "2027-02-17"),       # after it: two months, past the deadline
])
def test_when_a_freeze_ends(acquired, until):
    """Hoops Rumors' 2026-27 trade-eligibility list (first posted 2026-11-20
    and kept up to date; read 2026-12-11) gives players acquired Dec 11 to
    Dec 16 Feb 10, and Porter and Mann Feb 10 by name."""
    assert tr._aggregation_wait_until(acquired, CFG).isoformat() == until


# ── Barrett's trade ──────────────────────────────────────────────────────────

def _barretts(date_):
    """At the page's own figures: New Orleans' committed payroll $195.119M,
    the Lakers' $200.911M; Reaves re-signed with a 195.9% raise (Jan 15)."""
    nop = _team("NOP", 195.119, [_mpj(), TradePlayer("Herbert Jones", 14.9)])
    lal = _team("LAL", 200.911, [TradePlayer("Austin Reaves", 41.24, signed_date="2026-07-01",
                                             signed_via="bird_resign", raise_pct=195.9),
                                 TradePlayer("Jarred Vanderbilt", 12.4)])
    return _trade(nop, lal, date_)


FREEZE_NOTE = ("Michael Porter Jr.'s salary cannot be combined with other salaries until "
               "2027-02-10, so part of this trade takes back more than 100% of the salary "
               "NOP sends for it, which hard-caps NOP at the first apron ($209.0M) for the "
               "rest of the season.")


def test_barretts_trade_waits_only_for_reaves_and_caps_new_orleans_at_the_first_apron():
    """Porter covers Reaves alone and Jones covers Vanderbilt: no freeze. But
    Reaves's $41.24M is more than 100% of Porter's $40.81M, the expanded
    exception, and while Porter cannot be combined that is the only way: a
    first-apron hard cap for New Orleans. Until 2026-12-11 this read as a
    SECOND-apron cap ("aggregating"), then for a few hours as none at all."""
    r = _barretts("2026-12-20")
    assert _codes(r) == {"RECENTLY_SIGNED"}                  # Reaves's Jan 15, nothing else
    assert [n.message for n in r.notes if n.team == "NOP"] == [FREEZE_NOTE]
    assert _notes(r, "LAL") == {"HARDCAP_APRON1"}          # the Lakers take back more than they send
    assert "HARDCAP_APRON2_AGG" not in _notes(r)
    assert {i.abbr: i.hard_cap_triggered for i in r.impact} == {"NOP": CFG.apron1, "LAL": CFG.apron1}
    # on Jan 15, the day the page says it works, Porter is still frozen
    assert _notes(_barretts("2027-01-15"), "NOP") == {"HARDCAP_APRON1_FREEZE"}


def test_from_feb_10_new_orleans_combines_within_100_percent_instead():
    """The freeze over, Porter and Jones ($55.71M) take back $53.64M together:
    combining at 100%, a SECOND-apron cap, the gentler of the two."""
    r = _barretts("2027-02-10")
    assert r.legal
    assert _notes(r, "NOP") == {"HARDCAP_APRON2_AGG"}
    assert next(i for i in r.impact if i.abbr == "NOP").hard_cap_triggered == CFG.apron2


def test_combining_a_frozen_salary_waits_for_the_carve_out():
    nop = _team("NOP", 195.0, [_mpj(), TradePlayer("Herbert Jones", 14.9)])
    lal = _team("LAL", 205.0, [TradePlayer("Big Salary", 55.0)])
    r = _trade(nop, lal, "2026-12-20")
    assert _waits(r) == ["Michael Porter Jr. was acquired on 2026-12-11 and cannot be combined "
                         "with other salaries until 2027-02-10."]
    for date_, waits in (("2027-02-09", True), ("2027-02-10", False)):
        nop = _team("NOP", 195.0, [_mpj(), TradePlayer("Herbert Jones", 14.9)])
        lal = _team("LAL", 205.0, [TradePlayer("Big Salary", 55.0)])
        assert ("AGGREGATION_WAIT" in _codes(_trade(nop, lal, date_))) is waits, date_


def test_a_frozen_player_alone_or_as_a_throw_in_is_not_combined():
    nop = _team("NOP", 195.0, [_mpj()])
    lal = _team("LAL", 205.0, [TradePlayer("Austin Reaves", 41.2)])
    assert "AGGREGATION_WAIT" not in _codes(_trade(nop, lal, "2026-12-20"))
    nop = _team("NOP", 195.0, [TradePlayer("Small Frozen", 2.0, acquired_date="2026-12-11"),
                               TradePlayer("Big Free", 40.0)])
    lal = _team("LAL", 205.0, [TradePlayer("Incoming", 45.0)])
    assert "AGGREGATION_WAIT" not in _codes(_trade(nop, lal, "2026-12-20"))


def test_above_the_first_apron_the_match_is_flat():
    """At $215M a team matches flat 100%: $40.8M no longer covers $41.2M alone,
    so sending Porter with Jones for the same two players combines him."""
    nop = _team("NOP", 215.0, [_mpj(), TradePlayer("Herbert Jones", 14.9)])
    lal = _team("LAL", 160.0, [TradePlayer("Austin Reaves", 41.2),
                               TradePlayer("Jarred Vanderbilt", 12.4)])
    assert "AGGREGATION_WAIT" in _codes(_trade(nop, lal, "2026-12-20"), "NOP")


def test_above_the_second_apron_a_freeze_is_the_ban_not_a_wait():
    """No salary may be combined above the second apron (3.1), so waiting out
    the freeze changes nothing: the ban, and no date to wait for."""
    a = _team("PHX", 230.0, [TradePlayer("Frozen Ten", 10.0, acquired_date="2026-12-11"),
                             TradePlayer("Eight", 8.0)])
    b = _team("CHA", 130.0, [TradePlayer("Seventeen", 17.0)])
    c = _codes(_trade(a, b, "2026-12-20"), "PHX")
    assert "APRON2_AGGREGATION" in c and "AGGREGATION_WAIT" not in c, c


def test_a_team_finishing_under_the_cap_matches_nothing():
    a = _team("CHA", 130.0, [TradePlayer("Frozen", 4.0, acquired_date="2026-12-11"),
                             TradePlayer("B", 3.0), TradePlayer("C", 2.0)])
    b = _team("HOU", 170.0, [TradePlayer("Ten", 10.0)])
    r = _trade(a, b, "2026-12-20")
    assert "AGGREGATION_WAIT" not in _codes(r, "CHA")
    assert not _notes(r, "CHA") & {"HARDCAP_APRON2_AGG", "HARDCAP_APRON1_FREEZE"}


# ── the review's real trades ─────────────────────────────────────────────────

def _green():
    return TradePlayer("Jalen Green", 36.25, acquired_date="2026-12-03")


def _mann():
    return TradePlayer("Terance Mann", 15.5, acquired_date="2026-12-11")


def _jones():
    return TradePlayer("Herbert Jones", 14.9)


@pytest.mark.parametrize("label,a,b", [
    # Green alone takes Daniels and Dort ($42.7M of his $45.5M); Jones and
    # Fears together take Johnson. The frozen-first packing gave Green Johnson.
    ("green", lambda: _team("NOP", 195.119, [_green(), _jones(), TradePlayer("Jeremiah Fears", 7.9)]),
     lambda: _team("ATL", 180.0, [TradePlayer("Jalen Johnson", 30.0), TradePlayer("Dyson Daniels", 25.0),
                                  TradePlayer("Luguentz Dort", 17.7)])),
    # Mann alone takes Adams and Sheppard ($24.1M of $24.6M), Jones takes Eason
    ("mann", lambda: _team("NOP", 195.119, [_mann(), _jones()]),
     lambda: _team("HOU", 180.0, [TradePlayer("Tari Eason", 14.1), TradePlayer("Steven Adams", 13.0),
                                  TradePlayer("Reed Sheppard", 11.1)], roster=15)),
    # above the first apron, flat: Murray takes both $16.4Ms, Brooks the $21.0M
    ("murray", lambda: _team("PHX", 210.307, [TradePlayer("Dejounte Murray", 32.8, acquired_date="2026-12-03"),
                                              TradePlayer("Dillon Brooks", 21.0)]),
     lambda: _team("ATL", 170.0, [TradePlayer("CJ McCollum", 21.0), TradePlayer("Luguentz Dort", 16.4),
                                  TradePlayer("Nickeil Alexander-Walker", 16.4)])),
])
def test_nothing_frozen_is_combined_so_nothing_waits(label, a, b):
    r = _trade(a(), b(), "2026-12-20")
    assert not _waits(r), (label, _waits(r))
    assert not {"MATCH_APRON", "MATCH_BELOW_APRON"} & _codes(r), (label, _codes(r))


def test_only_the_freeze_that_holds_the_trade_up_is_named():
    """Green and Jones ($51.15M) cover Tatum's $58.5M; Mann and Jones ($30.4M)
    cannot. The trade works the day Green's freeze ends, Feb 3, so Mann's
    Feb 10 is not in the list (it was, under a "Works from Feb 3" headline)."""
    r = _trade(_team("NOP", 195.119, [_green(), _mann(), _jones()]),
               _team("BOS", 190.0, [TradePlayer("Jayson Tatum", 58.5)]), "2026-12-20")
    assert _waits(r) == ["Jalen Green was acquired on 2026-12-03 and cannot be combined with "
                         "other salaries until 2027-02-03."]
    # and on Feb 3 the engine agrees: Mann is still frozen, and it does not matter
    r = _trade(_team("NOP", 195.119, [_green(), _mann(), _jones()]),
               _team("BOS", 190.0, [TradePlayer("Jayson Tatum", 58.5)]), "2027-02-03")
    assert not _waits(r)
    # Porter covers Reaves alone; Green and Jones combine for the $60.0M from Feb 3
    r = _trade(_team("NOP", 195.119, [_mpj(), _green(), _jones()]),
               _team("LAL", 170.0, [TradePlayer("Austin Reaves", 41.2), TradePlayer("Sixty", 60.0)]),
               "2026-12-20")
    assert [m.split(" was ")[0] for m in _waits(r)] == ["Jalen Green"]


def test_a_later_freeze_can_be_the_one_that_holds_it_up():
    """Green (free Feb 3) covers the $45.0M alone; the $35.0M needs Mann and
    Jones combined, and Mann is frozen until Feb 10. Freeing Green changes
    nothing, so the wait names Mann alone, with his Feb 10."""
    r = _trade(_team("NOP", 195.119, [_green(), _mann(), _jones()]),
               _team("LAL", 170.0, [TradePlayer("Forty-Five", 45.0), TradePlayer("Thirty-Five", 35.0)]),
               "2026-12-20")
    assert _waits(r) == ["Terance Mann was acquired on 2026-12-11 and cannot be combined with "
                         "other salaries until 2027-02-10."]


def test_one_outgoing_salary_is_never_an_aggregation():
    """Above the second apron, a single outgoing salary that cannot cover what
    comes back is a matching problem, whatever else is wrong: there is nothing
    to combine it with."""
    a = _team("PHX", 230.0, [TradePlayer("Ten", 10.0)])
    b = _team("CHA", 130.0, [TradePlayer("Twelve", 12.0)])
    c = _codes(_trade(a, b, "2026-12-20"), "PHX")
    assert "MATCH_APRON" in c and "APRON2_AGGREGATION" not in c, c


def test_when_either_freeze_would_do_both_are_named():
    """Two players freed the same day, either of whom frees the trade: no one
    is needed on his own, so both are named, with the same day."""
    a = _team("NOP", 195.0, [TradePlayer("F1", 20.0, acquired_date="2026-12-11"),
                             TradePlayer("F2", 20.0, acquired_date="2026-12-11"),
                             TradePlayer("Ten", 10.0),
                             # freed the same day, but a two-way's salary never
                             # matches (1.8): he is never the one named
                             TradePlayer("Two-Way", 0.0, two_way=True, acquired_date="2026-12-11")])
    b = _team("LAL", 205.0, [TradePlayer("Big", 37.0), TradePlayer("Two-Way Back", 0.0, two_way=True)])
    names = [m.split(" was ")[0] for m in _waits(_trade(a, b, "2026-12-20"))]
    assert names == ["F1", "F2"]


def test_combining_within_100_percent_is_a_second_apron_cap():
    """Nothing frozen. $20.0M alone on $25.0M would be 125%, the expanded
    exception; combining $30.0M for $29.0M is within 100%. The team picks the
    gentler cap, the second apron (this note was lost for a few hours on
    2026-12-11, when matching alone counted the expanded formula)."""
    r = _trade(_team("AAA", 180.0, [TradePlayer("A20", 20.0), TradePlayer("A10", 10.0)]),
               _team("BBB", 150.0, [TradePlayer("B25", 25.0), TradePlayer("B4", 4.0)]), "2026-12-20")
    assert _notes(r, "AAA") == {"HARDCAP_APRON2_AGG"}


def test_a_first_apron_cap_is_the_one_that_binds():
    """A team that must take back more than 100% is capped at the first apron;
    it is not also told about a second-apron cap it will never reach, and its
    impact shows the lower line even beside a second-apron trigger (cash)."""
    a = _team("AAA", 180.0, [TradePlayer("Ten A", 10.0), TradePlayer("Ten B", 10.0)])
    b = _team("BBB", 150.0, [TradePlayer("Twenty-Five", 25.0)])
    a.cash_out, b.cash_in = 1.0, 1.0
    r = _trade(a, b, "2026-12-20")
    assert {"HARDCAP_APRON1", "HARDCAP_APRON2_CASH"} <= _notes(r, "AAA")
    assert "HARDCAP_APRON2_AGG" not in _notes(r, "AAA")
    assert next(i for i in r.impact if i.abbr == "AAA").hard_cap_triggered == CFG.apron1


def test_the_others_may_combine_around_a_frozen_throw_in():
    """Every route the others have: all combined ($30.0M and $4.0M take $40.1M
    and $2.0M, though the $4.0M taking the $2.0M alone would strand the $40.1M),
    and alone with their idle teammates combined ($4.0M takes one $8.2M, the
    two $2.0Ms the other; all three combined fall short)."""
    frozen = lambda s: TradePlayer("Frozen", s, acquired_date="2026-12-11")
    for out, inc in (([frozen(0.5), TradePlayer("Thirty", 30.0), TradePlayer("Four", 4.0)],
                      [TradePlayer("Forty", 40.1), TradePlayer("Two", 2.0)]),
                     ([frozen(1.0), TradePlayer("Four", 4.0), TradePlayer("Two A", 2.0),
                       TradePlayer("Two B", 2.0)],
                      [TradePlayer("Eight A", 8.2), TradePlayer("Eight B", 8.2)])):
        r = _trade(_team("NOP", 195.0, out), _team("LAL", 205.0, inc), "2026-12-20")
        assert not {"AGGREGATION_WAIT", "MATCH_BELOW_APRON", "MATCH_APRON"} & _codes(r), _codes(r)


def test_a_two_way_is_never_frozen():
    """Two-way salaries never match (1.8), so one acquired by trade is never the
    salary being combined; a trade the others cannot cover is a matching
    problem, not his freeze."""
    nop = _team("NOP", 195.0, [TradePlayer("Two-Way", 0.6, two_way=True, acquired_date="2026-12-11"),
                               TradePlayer("Ten A", 10.0), TradePlayer("Ten B", 10.0)])
    lal = _team("LAL", 205.0, [TradePlayer("Thirty-Five", 35.0)])
    c = _codes(_trade(nop, lal, "2026-12-20"), "NOP")
    assert "AGGREGATION_WAIT" not in c and {"MATCH_BELOW_APRON", "MATCH_APRON"} & c, c


def test_one_salary_may_take_back_two_players():
    """A throw-in beside Porter is not combined with him: his $40.8M takes back
    Reaves and a $6.0M player together ($47.2M of his $51.26M)."""
    nop = _team("NOP", 195.0, [_mpj(), TradePlayer("Throw-in", 2.6)])
    lal = _team("LAL", 205.0, [TradePlayer("Austin Reaves", 41.2), TradePlayer("Six", 6.0)])
    r = _trade(nop, lal, "2026-12-20")
    assert "AGGREGATION_WAIT" not in _codes(r)
    assert "HARDCAP_APRON2_AGG" not in _notes(r, "NOP")
    nop = _team("NOP", 195.0, [_mpj(), TradePlayer("Throw-in", 2.6)])
    lal = _team("LAL", 205.0, [TradePlayer("Austin Reaves", 41.2), TradePlayer("Twelve", 12.0)])
    r = _trade(nop, lal, "2026-12-20")
    assert "AGGREGATION_WAIT" in _codes(r, "NOP")          # $53.2M: past what he covers alone
    assert not {"MATCH_BELOW_APRON", "MATCH_APRON"} & _codes(r), _codes(r)


def test_a_lone_frozen_player_who_cannot_match_is_a_matching_problem():
    """Above the first apron ($60.0M for $40.81M) and below it ($52.0M, past
    the $51.26M his salary covers there): nothing to combine him with, so no
    wait could fix it."""
    for payroll, back, code in ((195.0, 60.0, "MATCH_APRON"), (160.0, 52.0, "MATCH_BELOW_APRON")):
        nop = _team("NOP", payroll, [_mpj()])
        lal = _team("LAL", 205.0, [TradePlayer("Back", back)])
        c = _codes(_trade(nop, lal, "2026-12-20"), "NOP")
        assert code in c and "AGGREGATION_WAIT" not in c, (payroll, c)


def test_the_second_apron_ban_lets_one_salary_take_back_two():
    a = _team("DEN", 230.0, [TradePlayer("O1", 20.0), TradePlayer("O2", 1.0)], roster=15)
    b = _team("BKN", 170.0, [TradePlayer("I1", 10.0), TradePlayer("I2", 9.5)], roster=15)
    assert "APRON2_AGGREGATION" not in _codes(_trade(a, b, "2026-12-20"))
    a = _team("DEN", 230.0, [TradePlayer("O1", 10.0), TradePlayer("O2", 9.0)], roster=15)
    b = _team("BKN", 170.0, [TradePlayer("I1", 18.0)], roster=15)
    assert "APRON2_AGGREGATION" in _codes(_trade(a, b, "2026-12-20"))    # the control


# ── the search, against brute force ──────────────────────────────────────────

def _packing_exists(caps, items):
    """Independent: try every assignment of items to allowances."""
    for assign in product(range(len(caps)), repeat=len(items)):
        room = list(caps)
        for n, k in zip(items, assign):
            room[k] -= n
        if all(r + 1e-9 >= 0 for r in room):
            return True
    return not items


def test_fits_is_exact_and_best_fit_never_claims_a_packing():
    """3,000 small cases: _fits agrees with brute force both ways, and the
    best-fit fallback (past _FIT_ITEMS) is never True when no packing exists."""
    import random
    rng = random.Random(20261211)
    one_for_two = 0
    for _ in range(3000):
        caps = [round(rng.uniform(1, 50), 2) for _ in range(rng.randint(0, 4))]
        items = [round(rng.uniform(1, 40), 2) for _ in range(rng.randint(0, 5))]
        truth = _packing_exists(caps, items)
        assert tr._fits(caps, items) is truth, (caps, items)
        if tr._best_fit(caps, items):
            assert truth, (caps, items)
        one_for_two += truth and len(items) > len(caps)
    assert one_for_two > 0          # the control: one allowance taking several


def _partitions(xs):
    """Independent of trade_rules._groupings: every set partition of a list,
    by putting the first element into each block of a partition of the rest."""
    if not xs:
        yield []
        return
    first, rest = xs[0], xs[1:]
    for part in _partitions(rest):
        for i in range(len(part)):
            yield part[:i] + [[first] + part[i]] + part[i + 1:]
        yield [[first]] + part


def _brute_plan(t, frozen):
    """trade_rules._match_plan's ladder over an independent search: every set
    partition of the outgoing salaries (a frozen one alone in its block), every
    assignment of the incoming ones to blocks."""
    need = [p.salary for p in t.in_players
            if not p.two_way and p.signed_via != "min" and not p.via_tpe]
    after = t.payroll_after()
    outs = t.counted_out()
    if not need or after <= CFG.cap + CFG.room_buffer or not outs:
        return None
    flat = lambda s: CFG.apron_match_pct * s
    credits = [(t.out_credit(p, CFG), p.name in frozen) for p in outs]

    def can(cover, combine, freeze=True):
        for part in _partitions(list(range(len(credits)))):
            if any(len(b) > 1 and (not combine or (freeze and any(credits[i][1] for i in b)))
                   for b in part):
                continue
            caps = [cover(sum(credits[i][0] for i in b)) for b in part]
            if _packing_exists(caps, need):
                return True
        return False

    if can(flat, False):
        return None
    if can(flat, True):
        return "combine"
    total, out = t.matchable_in(), t.matching_out(CFG)
    has_frozen = any(fz for _c, fz in credits)
    if after > CFG.apron1:
        if not has_frozen or total > flat(out) + 1e-9:
            return None
        return "combine" if after > CFG.apron2 else "wait"
    if not can(CFG.matching_limit, True, freeze=False):
        return None                 # no grouping matches: the matching check refuses it
    if not has_frozen or can(CFG.matching_limit, True):
        return "expand"
    return "wait"


def test_the_plan_matches_an_independent_search():
    """4,000 random sides over the cap, in every regime, some players frozen,
    taking back between half and 140% of what they send: the engine's plan
    equals the brute-force one, so it is neither too strict (the review's
    false waits) nor too permissive. The control: every answer turns up often."""
    import random
    rng = random.Random(1211)
    seen = {}
    for i in range(4000):
        outs = [TradePlayer(f"O{j}", round(rng.choice([rng.uniform(1, 12), rng.uniform(5, 45)]), 2),
                            acquired_date="2026-12-11" if rng.random() < 0.5 else None)
                for j in range(rng.randint(1, 4))]
        cut = sorted(rng.random() for _ in range(rng.randint(0, 3)))
        back = sum(p.salary for p in outs) * rng.uniform(0.5, 1.4)
        ins = [TradePlayer(f"I{j}", round(max(0.5, back * (b - a)), 2))
               for j, (a, b) in enumerate(zip([0.0] + cut, cut + [1.0]))]
        t = TradeTeam(abbr="AAA", payroll=round(rng.uniform(165, 235), 2), roster_size=13,
                      out_players=outs, in_players=ins)
        frozen = {p.name for p in outs if p.acquired_date}
        got, want = tr._match_plan(t, CFG, frozen), _brute_plan(t, frozen)
        assert got == want, (i, t.payroll, [(p.salary, p.name in frozen) for p in outs],
                             [p.salary for p in ins], got, want)
        seen[got] = seen.get(got, 0) + 1
    assert min(seen.get(k, 0) for k in (None, "combine", "expand", "wait")) >= 100, seen


def test_every_grouping_is_tried():
    """The set partitions of n salaries number 1, 1, 2, 5, 15, 52 (the Bell
    numbers), each once. The search needs THREE groups here: three $10.0M
    salaries each take a $15.0M player alone under the expanded formula
    ($19.1M each), while any two of them together cover only $29.1M. And a
    plan needs the others APART: two $10.0M together cover $29.1M, not the
    $29.5M they take back, though apart each covers its own ($19.1M), and the
    whole side passes the matching check combined ($30.0M of $30.1M)."""
    for n, bell in enumerate((1, 1, 2, 5, 15, 52)):
        ways = tr._groupings([float(10 ** i) for i in range(n)])
        assert len(ways) == bell and len({tuple(sorted(w)) for w in ways}) == bell, n
    ml = CFG.matching_limit
    assert tr._grouped_fits([ml(1.0)], [10.0, 10.0, 10.0], [15.0, 15.0, 15.0], ml)
    assert not tr._grouped_fits([ml(1.0)], [10.0, 10.0, 10.0], [15.0, 15.0, 15.0, 15.0], ml)
    t = _team("NOP", 195.0, [TradePlayer("Frozen", 1.0, acquired_date="2026-12-11"),
                             TradePlayer("Ten A", 10.0), TradePlayer("Ten B", 10.0)])
    t.in_players = [TradePlayer("Fourteen Eight", 14.8), TradePlayer("Fourteen Seven", 14.7),
                    TradePlayer("Half", 0.5)]
    assert t.matchable_in() <= CFG.matching_limit(t.matching_out(CFG))
    assert tr._match_plan(t, CFG, {"Frozen"}) == "expand"


def test_money_is_summed_and_printed_as_the_browser_does():
    """Both engines print the same sentence only if they add and round the same
    way. $26.61M, $9.45M and $17.09M added left to right (the browser's reduce)
    come to 53.150000000000006, "$53.2M"; Python's sum() has compensated since
    3.12 and gives 53.15, "$53.1M" (the 2026-12-15 fuzz found "$68.5M" against
    "$68.4M" this way). And toFixed rounds the exact double half up: an exact
    $50.25M prints "$50.3M", where Python's format printed "$50.2M"."""
    xs = [26.61, 9.45, 17.09]
    assert tr._lsum(xs) == 53.150000000000006 != sum(xs)
    assert tr._fx(tr._lsum(xs), 1) == "53.2"
    assert (tr._fx(50.25, 1), tr._fx(0.25, 1), tr._fx(-50.25, 1), tr._fx(8.495, 2)) == \
        ("50.3", "0.3", "-50.3", "8.49")
    r = _trade(_team("AAA", 150.0, [TradePlayer(f"Out {x}", x) for x in xs]),
               _team("BBB", 150.0, [TradePlayer("Eighty", 80.0)], roster=12), "2026-12-20")
    msg = next(v.message for v in r.violations if v.code == "MATCH_BELOW_APRON")
    assert msg.startswith("AAA sends out $53.2M, which allows taking back at most $68.4M"), msg  # its room


def test_a_negative_item_can_offset_the_largest():
    """The page's fix hints try "take back $X less" as a NEGATIVE incoming item,
    which may share an allowance with the largest and offset it: $75.0M and
    -$5.2M fit one $69.89M allowance. The largest-item shortcut must not refuse
    it (it did, 2026-12-15, and a fix that needs a freeze over read as working
    today)."""
    assert tr._fits([69.89], [75.0, -5.2]) is True
    assert tr._fits([69.89], [75.0, -5.0]) is False
    assert tr._fits([51.26, 24.0], [75.0, -5.2]) is False      # apart, nothing takes it


def test_nine_incoming_are_searched_exactly():
    """Second review, 2026-12-11 (a): above the second apron, $17.0M, $5.5M and
    $16.5M each take three of nine incoming players one-to-one, and best fit
    missed it: the ban fired on a trade that combines nothing."""
    t = _team("AAA", 230.0, [TradePlayer("Seventeen", 17.0), TradePlayer("Five Five", 5.5),
                             TradePlayer("Sixteen Five", 16.5)], roster=8)
    t.in_players = [TradePlayer(f"In {i}", x) for i, x in
                    enumerate([9.3, 5.9, 1.8, 1.6, 2.1, 1.8, 7.6, 7.0, 1.9])]
    assert t.payroll_after() > CFG.apron2 and len(t.in_players) == tr._FIT_ITEMS
    assert not tr._aggregation_needed(t, CFG)


def test_a_grouping_built_for_the_items_past_five_others():
    """Second review, 2026-12-11 (b): a frozen $22.7M and six others [4.9, 39.6,
    6.5, 1.7, 2.9, 7.1] for [57.6, 21.7, 25.3]. Frozen alone takes $25.3M,
    {39.6, 7.1} takes $57.6M and {6.5, 4.9, 2.9, 1.7} takes $21.7M: it works
    today (the expanded exception), and "all together or each alone" called it
    a wait for the freeze."""
    t = _team("AAA", 175.8, [TradePlayer("Frozen", 22.7, acquired_date="2026-12-11")]
              + [TradePlayer(f"O{i}", x) for i, x in enumerate([4.9, 39.6, 6.5, 1.7, 2.9, 7.1])], roster=8)
    t.in_players = [TradePlayer("Fifty-Seven", 57.6), TradePlayer("Twenty-One", 21.7),
                    TradePlayer("Twenty-Five", 25.3)]
    assert len(t.out_players) - 1 > tr._FIT_GROUPS
    assert CFG.cap < t.payroll_after() <= CFG.apron1          # $195.0M, below the first apron
    assert tr._match_plan(t, CFG, {"Frozen"}) == "expand"
    assert tr._greedy_groups([4.9, 39.6, 6.5, 1.7, 2.9, 7.1], [57.6, 21.7, 25.3],
                             CFG.matching_limit) == [46.7, 16.0]


def test_past_its_sizes_the_search_stays_sound():
    """Nine incoming salaries: best fit, which may miss a packing but never
    claims one. Six others to group: all together or each alone."""
    assert tr._fits([10.0] * 9, [1.0] * 9) is True
    assert tr._fits([10.0], [1.2] * 9) is False                 # $10.8M into $10.0M
    big = [1.0] * 6
    assert len(big) > tr._FIT_GROUPS
    assert tr._grouped_fits([], big, [5.5], lambda s: s) is True   # all six together
    assert tr._grouped_fits([], big, [6.5], lambda s: s) is False


# ── the second review (2026-12-11) ───────────────────────────────────────────

FREEZE_TAIL = (", so part of this trade takes back more than 100% of the salary NOP sends "
               "for it, which hard-caps NOP at the first apron ($209.0M) for the rest of the season.")
ALREADY = " NOP is already hard-capped at the first apron ($209.0M) this season, so this adds no new limit."


def _freeze_note(r, team="NOP"):
    return [n.message for n in r.notes if n.code == "HARDCAP_APRON1_FREEZE" and n.team == team]


def test_each_frozen_player_is_named_with_his_own_day():
    """Green's freeze ends Feb 3, Porter Jr.'s Feb 10, and the trade needs both
    apart: the note gave them both Feb 10. New Orleans is hard-capped at the
    first apron already (data/hard_caps_2026_27.csv): the note says so."""
    nop = _team("NOP", 195.119, [_green(), _mpj(), TradePlayer("Terance Mann", 15.5),
                                 TradePlayer("Yves Missi", 3.5)])
    nop.hard_cap = CFG.apron1
    sas = _team("SAS", 170.0, [TradePlayer("Thirty", 30.1), TradePlayer("Forty-Nine", 48.9),
                               TradePlayer("Eleven", 11.5)], roster=13)
    r = _trade(nop, sas, "2026-12-15")
    assert _freeze_note(r) == [
        "Jalen Green's salary cannot be combined with other salaries until 2027-02-03 and "
        "Michael Porter Jr.'s until 2027-02-10" + FREEZE_TAIL + ALREADY]


def test_the_players_of_one_day_share_it_and_the_days_run_in_order():
    """Three frozen salaries over two days, each needed apart."""
    t = _team("NOP", 195.0, [TradePlayer("B", 10.0, acquired_date="2026-12-11"),
                             TradePlayer("A", 10.0, acquired_date="2026-12-03"),
                             TradePlayer("C", 10.0, acquired_date="2026-12-11")])
    frozen = tr._frozen_at(t, CFG, date(2026, 12, 15))
    note = tr._freeze_cap_note(t, CFG, frozen, ["B", "A", "C"], False).message
    assert note.startswith("A's salary cannot be combined with other salaries until 2027-02-03 "
                           "and those of B and C until 2027-02-10, so part")
    note = tr._freeze_cap_note(t, CFG, frozen, ["B", "C"], False).message
    assert note.startswith("The salaries of B and C cannot be combined with other salaries "
                           "until 2027-02-10, so part")


def test_where_any_one_would_do_only_those_freed_that_day_are_named():
    """F1's freeze ended long before (Dec 20) and freeing him changes nothing:
    naming him beside F2 and F3 gave him their Feb 10."""
    outs = lambda: [TradePlayer("F1", 1.0, acquired_date="2026-10-20"),
                    TradePlayer("F2", 10.0, acquired_date="2026-12-11"),
                    TradePlayer("F3", 10.0, acquired_date="2026-12-11"), TradePlayer("O", 10.0)]
    r = _trade(_team("AAA", 190.0, outs()), _team("BBB", 150.0, [TradePlayer("Nineteen", 19.0)], roster=12),
               "2026-12-15")
    assert _freeze_note(r, "AAA") == [
        "The salaries of F2 and F3 cannot be combined with other salaries until 2027-02-10, so part of "
        "this trade takes back more than 100% of the salary AAA sends for it, which hard-caps AAA at "
        "the first apron ($209.0M) for the rest of the season."]
    # between the aprons the same side waits, and the wait names F2 and F3 only
    r = _trade(_team("AAA", 225.0, outs()), _team("BBB", 150.0, [TradePlayer("Nineteen Five", 19.5)], roster=12),
               "2026-12-15")
    assert [w.split(" was ")[0] for w in _waits(r)] == ["F2", "F3"]


def test_a_freeze_inside_the_cushion_is_contested():
    """S9.4: within 100% plus $250K the hard cap is contested, as HARDCAP_APRON1
    says of the same margin. $10.0M frozen takes back $10.2M alone."""
    r = _trade(_team("AAA", 190.0, [TradePlayer("Frozen Ten", 10.0, acquired_date="2026-12-11"),
                                    TradePlayer("Ten", 10.0)]),
               _team("BBB", 150.0, [TradePlayer("Ten Two", 10.2), TradePlayer("Nine Eight", 9.8)]),
               "2026-12-15")
    assert _freeze_note(r, "AAA")[0].endswith(tr._SLIVER)
    # the control: $10.4M is past the cushion, and certain
    r = _trade(_team("AAA", 190.0, [TradePlayer("Frozen Ten", 10.0, acquired_date="2026-12-11"),
                                    TradePlayer("Ten", 10.0)]),
               _team("BBB", 150.0, [TradePlayer("Ten Four", 10.4), TradePlayer("Nine Six", 9.6)]),
               "2026-12-15")
    assert _freeze_note(r, "AAA") and "cushion" not in _freeze_note(r, "AAA")[0]


@pytest.mark.parametrize("hard_cap, level, says", [
    ("apron1", "apron1", "the first apron ($209.0M)"),
    ("apron1", "apron2", "the first apron ($209.0M)"),
    ("apron2", "apron2", "the second apron ($221.7M)"),
    ("apron2", "apron1", None),            # a lower line is a NEW limit
    (None, "apron1", None),
])
def test_a_team_already_hard_capped_gains_no_new_limit(hard_cap, level, says):
    t = _team("NOP", 195.0)
    t.hard_cap = getattr(CFG, hard_cap) if hard_cap else None
    got = tr._already_capped(t, CFG, getattr(CFG, level))
    assert got == (f" NOP is already hard-capped at {says} this season, so this adds no new limit."
                   if says else "")


def test_barretts_trade_tells_both_teams_they_are_capped_already():
    """Both are hard-capped at the first apron this season (data/hard_caps_2026_27.csv)."""
    nop = _team("NOP", 195.119, [_mpj(), TradePlayer("Herbert Jones", 14.9)])
    lal = _team("LAL", 200.911, [TradePlayer("Austin Reaves", 41.24),
                                 TradePlayer("Jarred Vanderbilt", 12.4)])
    nop.hard_cap = lal.hard_cap = CFG.apron1
    r = _trade(nop, lal, "2027-01-15")
    assert _freeze_note(r) == ["Michael Porter Jr.'s salary cannot be combined with other "
                               "salaries until 2027-02-10" + FREEZE_TAIL + ALREADY]
    lal_note = [n.message for n in r.notes if n.code == "HARDCAP_APRON1" and n.team == "LAL"]
    assert lal_note and lal_note[0].endswith(
        "LAL is already hard-capped at the first apron ($209.0M) this season, so this adds no new limit.")


def test_a_team_under_the_cap_that_absorbs_into_room_waits_for_nothing():
    """Room is not an exception: nothing is combined, so nothing waits and no
    second-apron cap follows. The $6.0M into an exception pushes it past the
    cap plus the buffer, so the side is matched, and its room covers $19.5M."""
    a = _team("AAA", 160.0, [TradePlayer("Frozen Ten", 10.0, acquired_date="2026-12-11"),
                             TradePlayer("Ten", 10.0)])
    a.tpes = [tr.TradeException(8.0, "Spare", prior_season=False)]
    b = _team("BBB", 150.0, [TradePlayer("Nineteen Five", 19.5),
                             TradePlayer("Into Exception", 6.0, via_tpe=True)])
    r = _trade(a, b, "2026-12-15")
    assert r.legal and not _waits(r) and _notes(r, "AAA") == {"TPE_ABSORB"}
    # the control: over the cap before the trade, the same side must combine
    # the frozen $10.0M to take back $19.5M ($19.1M alone), so it waits
    a = _team("AAA", 166.0, [TradePlayer("Frozen Ten", 10.0, acquired_date="2026-12-11"),
                             TradePlayer("Ten", 10.0)])
    a.tpes = [tr.TradeException(8.0, "Spare", prior_season=False)]
    b = _team("BBB", 150.0, [TradePlayer("Nineteen Five", 19.5),
                             TradePlayer("Into Exception", 6.0, via_tpe=True)])
    assert _waits(_trade(a, b, "2026-12-15"))


@pytest.mark.parametrize("arrival", [
    TradePlayer("Into Exception", 25.0, via_tpe=True),
    TradePlayer("Minimum", 2.3, signed_via="min"),
    TradePlayer("Two-Way", 0.6, two_way=True),
])
def test_an_arrival_that_needs_no_matching_is_not_matched(arrival):
    """A frozen $40.81M alone takes back $50.9M of its $51.26M; counted in, the
    arrival into an exception, at the minimum or on a two-way would overflow
    it and read as a wait (review, 2026-12-11: no test held these filters)."""
    a = _team("AAA", 170.0, [TradePlayer("Frozen Forty", 40.81, acquired_date="2026-12-11")], roster=12)
    a.two_way_size = 2
    a.tpes = [tr.TradeException(26.0, "Current", prior_season=False)]
    b = _team("BBB", 180.0, [TradePlayer("Fifty-Nine", 50.9), arrival], roster=15)
    b.two_way_size = 3
    r = _trade(a, b, "2026-12-15")
    assert r.legal and not _waits(r), [v.message for v in r.violations]


def test_an_exception_counts_through_its_last_day_and_not_after():
    """Boston's $27.68M Anfernee Simons exception expires 2027-02-05; a trade
    asked about Feb 10, when Porter Jr.'s freeze ends, has none to use."""
    def at(day):
        nop = _team("NOP", 195.119, [_mpj(), TradePlayer("Herbert Jones", 14.9, via_tpe=True)])
        bos = _team("BOS", 190.0, [TradePlayer("Fifty", 50.0)])
        bos.tpes = [tr.TradeException(27.68, "Anfernee Simons", prior_season=True,
                                      expires="2027-02-05")]
        return _trade(nop, bos, day)
    assert "TPE_ABSORB" in _notes(at("2027-02-05"), "BOS")
    r = at("2027-02-06")
    assert [v.message for v in r.violations if v.code == "TPE_NONE"] == [
        "BOS has no outstanding trade exception to absorb Herbert Jones into. BOS's $27.68M "
        "Anfernee Simons exception (expired 2027-02-05) can no longer be used."]


def test_a_lapsed_exception_is_named_only_if_it_would_have_fit():
    a = _team("AAA", 190.0, [TradePlayer("Twelve", 12.4, via_tpe=True)])
    b = _team("BBB", 190.0)
    b.tpes = [tr.TradeException(3.0, "Small", prior_season=False),
              tr.TradeException(20.0, "Lapsed", prior_season=False, expires="2027-01-31"),
              tr.TradeException(4.0, "Too Small Anyway", prior_season=False, expires="2027-01-31")]
    r = _trade(a, b, "2027-02-02")
    assert [v.message for v in r.violations if v.code == "TPE_FIT"] == [
        "Twelve ($12.4M) does not fit in BBB's remaining trade exceptions (largest: $3.00M plus "
        "the $0.25M allowance). BBB's $20.00M Lapsed exception (expired 2027-01-31) can no "
        "longer be used."]


def test_a_split_matches_what_everything_combined_cannot():
    """Spec 3.1 (2026-12-15, Barrett: "do all this"): players matched apart
    are not an aggregation, and below the first apron each group earns its own
    cushion and flat add. AAA at $180.0M sends two $20.0M for two $29.0M:
    combined, $40.0M allows $50.25M against $58.0M; apart, each $20.0M takes
    one $29.0M (up to $29.1M). Legal, hard-capped at the first apron (more
    than 100% back), the expanded exception whether or not one is frozen."""
    t = _team("AAA", 180.0, [TradePlayer("Twenty A", 20.0, acquired_date="2026-12-11"),
                             TradePlayer("Twenty B", 20.0)])
    t.in_players = [TradePlayer("Twenty-Nine A", 29.0), TradePlayer("Twenty-Nine B", 29.0)]
    assert tr._split_matches(t, CFG)
    assert tr._match_plan(t, CFG, set()) == "expand"
    assert tr._match_plan(t, CFG, {"Twenty A"}) == "expand"
    r = validate(Trade(teams=[t, _team("BBB", 150.0)], trade_date="2026-12-15"), CFG)
    assert "MATCH_BELOW_APRON" not in _codes(r, "AAA")
    assert {"MATCH_SPLIT", "HARDCAP_APRON1"} <= _notes(r, "AAA")
    # the control: two $20.0M for ONE $58.0M has no split to make
    t.in_players = [TradePlayer("Fifty-Eight", 58.0)]
    assert not tr._split_matches(t, CFG) and tr._match_plan(t, CFG, set()) is None
    r = validate(Trade(teams=[t, _team("BBB", 150.0)], trade_date="2026-12-15"), CFG)
    assert "MATCH_BELOW_APRON" in _codes(r, "AAA")


def test_brooklyns_split_waits_for_murphy_then_matches():
    """Brooklyn sends Trey Murphy III ($27.0M, acquired 2026-12-11), Noah
    Clowney ($5.4M) and Ben Saraf ($3.0M) to Philadelphia for Tyrese Maxey
    ($40.8M) and Anfernee Simons ($6.0M). Combined, $35.4M allows $44.5M
    against $46.8M. Murphy and Clowney ($32.4M, up to $41.5M) cover Maxey and
    Saraf (up to $6.25M) covers Simons: that combines Murphy, so it waits for
    his freeze (Feb 10) and then works."""
    def at(day):
        bkn = _team("BKN", 165.05, [TradePlayer("Trey Murphy III", 27.0, acquired_date="2026-12-11"),
                                    TradePlayer("Noah Clowney", 5.4), TradePlayer("Ben Saraf", 3.0)])
        phi = _team("PHI", 190.0, [TradePlayer("Tyrese Maxey", 40.8), TradePlayer("Anfernee Simons", 6.0)])
        return _trade(bkn, phi, day)
    r = at("2026-12-20")
    assert "MATCH_BELOW_APRON" not in _codes(r, "BKN")
    assert _waits(r) == ["Trey Murphy III was acquired on 2026-12-11 and cannot be combined "
                         "with other salaries until 2027-02-10."]
    r = at("2027-02-10")
    assert not _codes(r, "BKN") and {"MATCH_SPLIT", "HARDCAP_APRON1"} <= _notes(r, "BKN")


def _stuffed(mins):
    a = _team("AAA", 180.0, [TradePlayer("Ten", 10.0),
                             TradePlayer("Min A", 2.3, signed_via="min" if mins > 0 else "standard"),
                             TradePlayer("Min B", 2.3, signed_via="min" if mins > 1 else "standard")],
              roster=15)
    return a, _team("BBB", 150.0, [TradePlayer("Sixteen", 16.0)], roster=13)


@pytest.mark.parametrize("mins, day, refused", [
    (2, "2026-07-27", True),     # the offseason: at most one minimum
    (1, "2026-07-27", False),
    (2, "2026-12-14", True),     # the day before the window opens
    (2, "2026-12-15", False),    # Dec 15 to the deadline: suspended
    (2, "2027-02-11", False),
])
def test_three_contracts_for_one_carry_at_most_one_minimum(mins, day, refused):
    """Spec 1.7 (CBA Art. VII 6(j)(4)(ii)), in neither engine until 2026-12-15."""
    r = _trade(*_stuffed(mins), day)
    assert ("MIN_AGGREGATION" in _codes(r, "AAA")) is refused


def test_the_minimum_rule_needs_three_contracts_and_fewer_back():
    a, b = _stuffed(2)
    a.out_players = a.out_players[1:]                       # two minimums alone
    assert "MIN_AGGREGATION" not in _codes(_trade(a, b, "2026-07-27"))
    a, b = _stuffed(2)
    b.out_players.append(TradePlayer("Back A", 1.0)); b.out_players.append(TradePlayer("Back B", 1.0))
    assert "MIN_AGGREGATION" not in _codes(_trade(a, b, "2026-07-27"))   # three for three



# ── the third review (2026-12-16) ────────────────────────────────────────────

def test_a_wait_names_whoever_sets_its_day():
    """Green alone falls short of the $46.7M ($45.56M); Porter Jr. alone takes
    the $47.3M. So the side needs Green AND one of Porter Jr. or Mann combined,
    and works Feb 10. The wait named Green alone, "until 2027-02-03", a week
    early: nobody freed on Feb 10 was needed ALONE, so they were dropped."""
    def at(day):
        return _trade(_team("NOP", 195.119, [_green(), _mpj(), _mann()]),
                      _team("OPP", 175.0, [TradePlayer("Forty-Six Seven", 46.7),
                                           TradePlayer("Forty-Seven Three", 47.3)], roster=13), day)
    assert _waits(at("2026-12-20")) == [
        "Jalen Green was acquired on 2026-12-03 and cannot be combined with other salaries until 2027-02-03.",
        "Michael Porter Jr. was acquired on 2026-12-11 and cannot be combined with other salaries until 2027-02-10.",
        "Terance Mann was acquired on 2026-12-11 and cannot be combined with other salaries until 2027-02-10."]
    assert [w.split(" was ")[0] for w in _waits(at("2027-02-03"))] == ["Michael Porter Jr.", "Terance Mann"]
    assert at("2027-02-09").violations and at("2027-02-10").legal


def test_the_freeze_note_names_whoever_sets_its_day():
    """The same flaw in HARDCAP_APRON1_FREEZE: Early (Feb 3) and one of Late A
    or Late B (Feb 10) are needed apart, and the note named Early alone."""
    r = _trade(_team("AAA", 180.0, [TradePlayer("Early", 15.0, acquired_date="2026-12-03"),
                                    TradePlayer("Late A", 8.0, acquired_date="2026-12-11"),
                                    TradePlayer("Late B", 8.0, acquired_date="2026-12-11")]),
               _team("BBB", 150.0, [TradePlayer("Twenty-Two Five", 22.5), TradePlayer("Eight", 8.0)],
                     roster=13), "2026-12-20")
    assert _freeze_note(r, "AAA") == [
        "Early's salary cannot be combined with other salaries until 2027-02-03 and those of "
        "Late A and Late B until 2027-02-10, so part of this trade takes back more than 100% of "
        "the salary AAA sends for it, which hard-caps AAA at the first apron ($209.0M) for the "
        "rest of the season."]


def test_the_cushion_is_read_per_matched_group():
    """S9.4's $250K cushion, on HARDCAP_APRON1 as on the freeze note: per
    matched group, the frozen kept apart. On combined totals Porter Jr. and
    Jones for $41.24M and $14.6M read "contested" while Porter, frozen, takes
    the $41.24M alone (past 100% + $250K); from Feb 10, combined, it is."""
    def nop(day):
        r = _trade(_team("NOP", 195.119, [_mpj(), _jones()]),
                   _team("LAL", 200.911, [TradePlayer("Austin Reaves", 41.24),
                                          TradePlayer("Fourteen Six", 14.6)]), day)
        assert r.legal
        return [n.message for n in r.notes if n.code == "HARDCAP_APRON1" and n.team == "NOP"]
    assert len(nop("2026-12-20")) == 1 and tr._SLIVER not in nop("2026-12-20")[0]
    assert nop("2027-02-10")[0].endswith(tr._SLIVER)
    # two $10.0M for two $10.2M: each inside its own cushion, so contested
    r = _trade(_team("AAA", 180.0, [TradePlayer("Ten A", 10.0), TradePlayer("Ten B", 10.0)]),
               _team("BBB", 150.0, [TradePlayer("Ten Two A", 10.2), TradePlayer("Ten Two B", 10.2)]),
               "2026-12-20")
    assert [n.message for n in r.notes if n.code == "HARDCAP_APRON1"][0].endswith(tr._SLIVER)
    # the control: one $20.0M for one $20.4M is past its one cushion
    r = _trade(_team("AAA", 180.0, [TradePlayer("Twenty", 20.0)]),
               _team("BBB", 150.0, [TradePlayer("Twenty Four", 20.4)]), "2026-12-20")
    assert tr._SLIVER not in [n.message for n in r.notes if n.code == "HARDCAP_APRON1"][0]


def test_a_sign_and_trade_counts_among_the_three_contracts():
    """Spec 6.7 aggregates a sign-and-trade contract "subject to ...
    minimum-contract anti-stuffing", and the second-apron ban counts it: so
    does MIN_AGGREGATION (it left him out until 2026-12-16)."""
    a = _team("AAA", 180.0, [TradePlayer("Signed Here", 10.0, signed_via="sign_and_trade",
                                         snt_out=True, prior_salary=9.0),
                             TradePlayer("Min A", 2.3, signed_via="min"),
                             TradePlayer("Min B", 2.3, signed_via="min")], roster=15)
    r = _trade(a, _team("BBB", 150.0, [TradePlayer("Twenty", 20.0)], roster=13), "2026-07-27")
    assert "MIN_AGGREGATION" in _codes(r, "AAA")


def test_the_minimum_rule_spares_a_team_under_the_cap_and_a_two_way():
    """No matching needed (it finishes under the cap) is no aggregation; a
    two-way's salary never matches, so he is not a third contract."""
    a = _team("AAA", 120.0, [TradePlayer("Ten", 10.0), TradePlayer("Min A", 2.3, signed_via="min"),
                             TradePlayer("Min B", 2.3, signed_via="min")], roster=15)
    r = _trade(a, _team("BBB", 150.0, [TradePlayer("Sixteen", 16.0)], roster=13), "2026-07-27")
    assert r.legal and tr._match_ceiling(a, CFG) is None
    a = _team("AAA", 180.0, [TradePlayer("Min A", 2.3, signed_via="min"),
                             TradePlayer("Min B", 2.3, signed_via="min"),
                             TradePlayer("Two-Way", 0.0, two_way=True)], roster=15)
    r = _trade(a, _team("BBB", 150.0, [TradePlayer("Six", 6.0)], roster=13), "2026-07-27")
    assert "MIN_AGGREGATION" not in _codes(r)


# ── the fix check (2026-12-16) ───────────────────────────────────────────────

def test_one_needed_alone_on_the_release_day_is_named_without_the_rest():
    """Porter Jr. and Jones must be combined for the $55.0M; Mann takes his own
    $15.0M back. Both are frozen until Feb 10, and only Porter Jr. holds the
    trade up. A copy of _release that named everyone freed that day named Mann
    too, and no test failed (fix check, 2026-12-16)."""
    def at(day):
        return _trade(_team("NOP", 195.0, [_mpj(), _jones(), _mann()]),
                      _team("LAL", 205.0, [TradePlayer("Big Salary", 55.0),
                                           TradePlayer("Fifteen", 15.0)]), day)
    assert _waits(at("2026-12-20")) == [
        "Michael Porter Jr. was acquired on 2026-12-11 and cannot be combined with other "
        "salaries until 2027-02-10."]
    assert at("2027-02-09").violations and at("2027-02-10").legal


def test_of_those_freed_that_day_only_one_whose_release_does_it_is_named():
    """Early ($30.0M, Feb 3) with A or B ($10.0M each, Feb 10) covers the
    $45.0M; C ($2.0M, Feb 10) takes his own $2.4M back, so his freeze never
    holds the trade up. He was named beside A and B (fix check, 2026-12-16)."""
    def at(day):
        return _trade(_team("AAA", 200.0, [TradePlayer("Early", 30.0, acquired_date="2026-12-03"),
                                           TradePlayer("A", 10.0, acquired_date="2026-12-11"),
                                           TradePlayer("B", 10.0, acquired_date="2026-12-11"),
                                           TradePlayer("C", 2.0, acquired_date="2026-12-11")]),
                      _team("BBB", 150.0, [TradePlayer("Forty-Five", 45.0),
                                           TradePlayer("Two-Four", 2.4)], roster=13), day)
    assert [w.split(" was ")[0] for w in _waits(at("2026-12-20"))] == ["Early", "A", "B"]
    assert [w.split(" was ")[0] for w in _waits(at("2027-02-03"))] == ["A", "B"]
    assert at("2027-02-09").violations and at("2027-02-10").legal
    # when no one freed that day does it alone (any two of A, B and C with O
    # take the $9.0M, one with O falls short), all of them are named
    def three(day):
        return _trade(_team("AAA", 180.0, [TradePlayer("A", 3.0, acquired_date="2026-12-11"),
                                           TradePlayer("B", 3.0, acquired_date="2026-12-11"),
                                           TradePlayer("C", 3.0, acquired_date="2026-12-11"),
                                           TradePlayer("O", 1.0)]),
                      _team("BBB", 150.0, [TradePlayer("Nine", 9.0)], roster=12), day)
    assert [w.split(" was ")[0] for w in _waits(three("2026-12-20"))] == ["A", "B", "C"]
    assert three("2027-02-10").legal


def test_the_minimum_rule_reads_matched_salary_and_counts_no_two_way_back():
    """Two more of the rule's exemptions were held by no test (fix check,
    2026-12-16): an arrival absorbed into a trade exception is not matched, so
    nothing is combined for it; a two-way coming back is not a player taken
    back, so two players and a two-way for three contracts is fewer."""
    def stuffed(backs, tpes=()):
        a = _team("AAA", 180.0, [TradePlayer("Ten", 10.0), TradePlayer("Min A", 2.3, signed_via="min"),
                                 TradePlayer("Min B", 2.3, signed_via="min")], roster=15)
        a.tpes = list(tpes)
        b = _team("BBB", 150.0, backs, roster=13)
        b.two_way_size = sum(p.two_way for p in backs)
        return _trade(a, b, "2026-07-27")
    r = stuffed([TradePlayer("Twelve", 12.0, via_tpe=True)],
                [tr.TradeException(13.0, "Exc", prior_season=False)])
    assert "MIN_AGGREGATION" not in _codes(r)
    r = stuffed([TradePlayer("Seven A", 7.0), TradePlayer("Seven B", 7.0),
                 TradePlayer("Two-Way", 0.0, two_way=True)])
    assert "MIN_AGGREGATION" in _codes(r, "AAA")
    # the control: the same $12.0M matched is the rule's case
    r = stuffed([TradePlayer("Twelve", 12.0)])
    assert "MIN_AGGREGATION" in _codes(r, "AAA")


# ── the final check (2026-12-16) ─────────────────────────────────────────────

def test_the_fallback_names_only_those_some_release_needs():
    """When no one freed on the release day does it alone, those named are the
    ones in some set of them that does it with no one to spare. Any two of A,
    B and C ($3.0M each, frozen to Feb 10) with O take Nine; D ($4.0M, frozen
    too) takes Back ($8.0M) alone, which no $3.0M player could, so his freeze
    never holds the trade up, and he was named beside them. With D at $2.0M
    taking $2.4M, one of A, B or C with D and O holds Nine: any two of the four."""
    def at(d_sal, back, day):
        return _trade(_team("AAA", 180.0, [TradePlayer("A", 3.0, acquired_date="2026-12-11"),
                                           TradePlayer("B", 3.0, acquired_date="2026-12-11"),
                                           TradePlayer("C", 3.0, acquired_date="2026-12-11"),
                                           TradePlayer("D", d_sal, acquired_date="2026-12-11"),
                                           TradePlayer("O", 1.0)]),
                      _team("BBB", 150.0, [TradePlayer("Nine", 9.0), TradePlayer("Back", back)],
                            roster=12), day)
    who = lambda r: [w.split(" was ")[0] for w in _waits(r)]
    assert who(at(4.0, 8.0, "2026-12-20")) == ["A", "B", "C"]
    assert at(4.0, 8.0, "2027-02-09").violations and at(4.0, 8.0, "2027-02-10").legal
    assert who(at(2.0, 2.4, "2026-12-20")) == ["A", "B", "C", "D"]


@pytest.mark.parametrize("payroll, outs, ins, unwanted", [
    # $204.595M - $22.85M + $27.27M is the first apron itself: matched by the
    # formula, not the flat 100% above it
    (204.595, [6.38, 7.83, 8.64], [13.25, 14.02], "MATCH_APRON"),
    # the second apron itself: two salaries may still be combined
    (221.776, [11.47, 3.26], [14.64], "APRON2_AGGREGATION"),
    # the cap plus the $250K buffer: a team there absorbs into room, and no
    # hard cap follows
    (148.491, [9.11], [18.85, 6.98], "HARDCAP_APRON1"),
])
def test_a_payroll_that_lands_on_a_line_is_not_above_it(payroll, outs, ins, unwanted):
    """A fix hint lands a team exactly on a line, and floating point summed
    it a hair over: 209.01500000000001 read as above the first apron, so the
    page refused the trade its own hint had sized (final check, 2026-12-16).
    Every comparison of a payroll after the trade with a line now allows the
    same 1e-9 the hard cap always did."""
    a = _team("AAA", payroll, [TradePlayer(f"Out {i + 1}", x) for i, x in enumerate(outs)])
    b = _team("BBB", 150.0, [TradePlayer(f"In {i + 1}", x) for i, x in enumerate(ins)], roster=13)
    r = _trade(a, b, "2026-12-20")
    line = {"MATCH_APRON": CFG.apron1, "APRON2_AGGREGATION": CFG.apron2,
            "HARDCAP_APRON1": CFG.cap + CFG.room_buffer}[unwanted]
    assert line < a.payroll_after() < line + 1e-9          # what the engine sums
    assert unwanted not in _codes(r, "AAA") | _notes(r, "AAA"), [v.message for v in r.violations]
    assert r.legal


def test_every_line_a_payroll_after_the_trade_is_held_to_allows_the_tolerance():
    """Both engines, every comparison of a payroll after the trade with the
    cap or an apron carries the 1e-9, so a new one cannot bring back the flip
    above (the three cases test three of them; this holds the rest)."""
    py = (ROOT / "trade_rules.py").read_text(encoding="utf-8")
    js = (ROOT / "templates" / "trade_machine.html").read_text(encoding="utf-8")
    found = []
    for src, pat in (
            (py, r"\b(?:after|payroll_after\(\))\s*(?:<=|>=|<|>)\s*(cfg\.(?:apron1|apron2|cap)\b[^:\n]*)"),
            (js, r"\b(?:after|payAfter\(t\))\s*(?:<=|>=|<|>)\s*(CFG\.(?:apron1|apron2|cap)\b[^)?;&\n]*)")):
        for m in re.finditer(pat, src):
            found.append(m.group(0))
            assert "1e-9" in m.group(1), m.group(0)
    assert len(found) >= 20, found

# ── the file ─────────────────────────────────────────────────────────────────

FIELDS = ["player", "team", "acquired", "from", "via", "source"]


def _acquisitions():
    with ACQ.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(x for x in fh if x.strip() and not x.lstrip().startswith("#")))


def _roster_rows():
    with (ROOT / "data" / "master_roster.csv").open(newline="", encoding="utf-8") as fh:
        return [r for r in csv.DictReader(x for x in fh if x.strip() and not x.lstrip().startswith("#"))
                if r["kind"] != "free_agent"]


def test_the_acquisitions_file_is_well_formed():
    """The page hands `acquired` to the browser, whose engine compares dates as
    text: "2026/12/11" passed a string range check and froze Porter until
    "NaN-NaN-NaN" (review, 2026-12-11). One row per player and team, because
    the page keeps the newest and a forgotten older row would speak for him."""
    with ACQ.open(encoding="utf-8") as fh:
        head = next(ln for ln in fh if ln.strip() and not ln.lstrip().startswith("#"))
    assert next(csv.reader([head])) == FIELDS
    rows = _acquisitions()
    assert rows, "the file lost its rows"
    seen: dict = {}
    for r in rows:
        assert date.fromisoformat(r["acquired"]).isoformat() == r["acquired"], r
        assert "2026-07-01" <= r["acquired"] <= "2027-06-30", r
        assert r["via"] in {"exception", "room"}, r
        assert re.fullmatch(r"[A-Z]{3}", r["team"]) and re.fullmatch(r"[A-Z]{3}", r["from"]), r
        assert r["from"] != r["team"] and r["source"].strip(), r
        idx = seen.setdefault(r["team"], NameIndex())
        assert idx.get(r["player"]) is None, f"two rows for {r['player']} on {r['team']}"
        idx.add(r["player"], 1)


def test_every_acquisition_is_on_his_team():
    """A row whose team is not his master_roster team is stale: he was traded
    again (the new trade's row replaces it) or left (delete it). Joined by
    NameIndex, as the page joins it, so either spelling of a name passes
    (Herb Jones / Herbert Jones)."""
    teams: dict = {}
    for r in _roster_rows():
        teams.setdefault(r["team"], NameIndex()).add(r["player"], 1)
    for r in _acquisitions():
        assert (teams.get(r["team"]) or NameIndex()).get(r["player"]), (
            f"{r['player']} is not on {r['team']} in master_roster.csv: a stale row")


# The file's scope (its header): every trade made official on or after
# 2026-10-12, the earliest whose freeze was still running when it began
# (2026-12-11: a 2026-10-11 trade's freeze ended that day, _frozen_at).
SCOPE_FROM, SCOPE_TO = date(2026, 10, 12), date(2027, 6, 30)
# a period after these is not the end of a clause ("Porter Jr. traded ...")
_ABBR = {"jr", "sr", "no", "st", "vs", "mr", "mt", "ft", "jan", "feb", "mar", "apr", "jun",
         "jul", "aug", "sep", "sept", "oct", "nov", "dec", "est", "approx", "incl"}
_MONTHS = {"january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
           "july": 7, "august": 8, "september": 9, "october": 10, "november": 11,
           "december": 12, "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7,
           "aug": 8, "sept": 9, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
_MONTH_RE = "|".join(sorted(_MONTHS, key=len, reverse=True))
# a trade, not a "trade kicker", "trade bonus", "trade exception" or "trade rule";
# "deal" is left out on purpose: these notes call a contract a deal
_TRADE = re.compile(r"\b(acquired|traded)\b|\btrade\b(?![\s-]*(kicker|bonus|exception|rule))",
                    re.I)
# ...or a move written team to team ("SAC -> OKC", "NOP to BKN", "IND-to-CHI")
_TEAM_TO_TEAM = re.compile(r"\b[A-Z]{3}[ -]?(?:to|->)[ -]?[A-Z]{3}\b")


def _clauses(note):
    """A note cut at semicolons and sentence ends: a date belongs to the trade
    its own clause names ("nobody was waived or traded. ... Unsigned from
    2026-12-07" names no trade beside its date)."""
    out, cur = [], ""
    for piece in re.split(r"(;|\.\s+)", note):
        if piece == ";":
            out.append(cur)
            cur = ""
        elif re.fullmatch(r"\.\s+", piece):
            last = re.findall(r"([A-Za-z.]+)$", cur)
            if last and last[0].lower().strip(".") in _ABBR:
                cur += piece
            else:
                out.append(cur)
                cur = ""
        else:
            cur += piece
    out.append(cur)
    return [c for c in out if c.strip()]


def _dates(text):
    """[(date, marked official, position)]: m/d/yy, m/d/yyyy, yyyy-mm-dd,
    'Month d, yyyy' or 'Mon. d, yyyy', and 'official m/d' with the year of
    another date in the text (or the scope's season)."""
    found = []

    def add(pos, y, m, d):
        try:
            found.append((date(y, m, d), "official" in text[max(0, pos - 12):pos].lower(), pos))
        except ValueError:
            pass
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})\b", text):
        add(m.start(), int(m[3]) + (2000 if len(m[3]) == 2 else 0), int(m[1]), int(m[2]))
    for m in re.finditer(r"\b(20\d\d)-(\d\d)-(\d\d)\b", text):
        add(m.start(), int(m[1]), int(m[2]), int(m[3]))
    for m in re.finditer(r"\b(" + _MONTH_RE + r")\.? (\d{1,2}),? (20\d\d)\b", text, re.I):
        add(m.start(), int(m[3]), _MONTHS[m[1].lower()], int(m[2]))
    years = [d.year for d, _o, _p in found]
    for m in re.finditer(r"\bofficial (\d{1,2})/(\d{1,2})\b(?!/)", text, re.I):
        mo = int(m[1])
        add(m.start(1), years[0] if years else SCOPE_FROM.year + (mo < 7), mo, int(m[2]))
    return found


def _trade_date(note):
    """The day of the latest trade a master_roster note records: in each clause
    naming a trade, the date marked official, else the date nearest the trade
    word; the latest of those. None when no clause dates a trade."""
    best = None
    for c in _clauses(note or ""):
        words = [m.start() for rx in (_TRADE, _TEAM_TO_TEAM) for m in rx.finditer(c)]
        ds = _dates(c)
        if not words or not ds:
            continue
        off = [d for d, o, _p in ds if o]
        when = max(off) if off else min(ds, key=lambda x: min(abs(x[2] - w) for w in words))[0]
        best = when if best is None or when > best else best
    return best


def _unrecorded(roster_rows, acquisitions):
    """The roster rows whose notes record a trade inside the file's scope that
    has no row in the acquisitions file, as "TEAM Player (date)"."""
    have: dict = {}
    for r in acquisitions:
        have.setdefault(r["team"], NameIndex()).add(r["player"], 1)
    missing = []
    for r in roster_rows:
        when = _trade_date(r["notes"])
        if when is not None and SCOPE_FROM <= when <= SCOPE_TO \
                and not (have.get(r["team"]) or NameIndex()).get(r["player"]):
            missing.append(f"{r['team']} {r['player']} ({when})")
    return missing


def test_a_trade_recorded_in_master_roster_has_its_row():
    """A TRIPWIRE, not a source: the file is kept by hand, and nothing else
    notices a trade nobody added (the freeze would just never fire). A trade
    edit to master_roster.csv writes the player's note; a trade it dates inside
    the file's scope needs a row here. Its reading of the notes is pinned on
    planted notes below, never on a count of live ones (review, 2026-12-11: a
    `matched >= 7` control would have gone red the day one of the seven left)."""
    missing = _unrecorded(_roster_rows(), _acquisitions())
    assert not missing, ("master_roster records these trades but "
                         f"{TRADE_ACQUISITIONS_CSV} has no row: {missing}")


# The ways these notes say it, each with the day the tripwire must read: the
# real notes' styles and the ones the 2026-12-11 review found it missed.
PLANTED_NOTES = [
    ("acquired from BKN with Terance Mann in the X trade (agreed 12/10/26, official 12/11, "
     "Hoops Rumors); expiring", date(2026, 12, 11)),
    ("TRADED SAC -> OKC 2026-11-08 for two second-rounders; verified 2026-11-19 from BBRef "
     "payroll notes ('Traded from SAC to OKC November 8, 2026')", date(2026, 11, 8)),
    ("acquired from PHX in the Murray-for-Green trade agreed 12/2/26; cap hit includes "
     "trade-bonus proration", date(2026, 12, 2)),
    ("Acquired 12/20/26 from BKN in 3-team trade", date(2026, 12, 20)),
    ("acquired by trade 12/20/26", date(2026, 12, 20)),
    ("Acquired via trade from BKN 12/20/2026", date(2026, 12, 20)),
    ("BKN to NYK 12/20/26 in the X trade", date(2026, 12, 20)),
    ("acquired 12/20/26 in the three-team X deal", date(2026, 12, 20)),
    ("traded from BKN Dec 20, 2026", date(2026, 12, 20)),
    ("acquired from BKN Feb 5, 2027", date(2027, 2, 5)),
    ("Michael Porter Jr. traded to NYK 12/20/26", date(2026, 12, 20)),
    # the period after "Jr." must not cut the trade word from its date
    ("acquired Kelly Oubre Jr. from BKN 12/20/26", date(2026, 12, 20)),
    # a later trade in a later clause is the one that counts
    ("traded MEM to NOP 9/8/26; then NOP to BKN 12/20/26", date(2026, 12, 20)),
    ("Traded IND-to-CHI on draft night 6/24/26, waived, signed a two-way 7/4/26",
     date(2026, 6, 24)),
    # outside the scope: dated, never flagged
    ("traded MEM to NOP 9/8/26; 2027-28 club option due 10/31/26", date(2026, 9, 8)),
    # no trade beside a date in any clause
    ("10-day deal; nobody was waived or traded. 5 games for MEM. Unsigned from 2026-12-07",
     None),
    ("signed a two-year veteran-minimum deal 2026-11-25; 15% trade kicker", None),
]


def test_the_tripwire_reads_the_ways_these_notes_say_it():
    for note, when in PLANTED_NOTES:
        assert _trade_date(note) == when, note
    rows = [{"team": "NYK", "player": f"Planted {i}", "kind": "standard", "notes": note}
            for i, (note, _w) in enumerate(PLANTED_NOTES)]
    expect = [f"NYK Planted {i} ({w})" for i, (_n, w) in enumerate(PLANTED_NOTES)
              if w is not None and SCOPE_FROM <= w <= SCOPE_TO]
    assert _unrecorded(rows, []) == expect and len(expect) == 13
    # a row in the file clears its player, under either spelling of his name
    assert _unrecorded(rows[:1], [{"team": "NYK", "player": "Planted 0"}]) == []
    assert _unrecorded([dict(rows[0], player="Herbert Jones")],
                       [{"team": "NYK", "player": "Herb Jones"}]) == []
    # ...but only on his team
    assert _unrecorded(rows[:1], [{"team": "BKN", "player": "Planted 0"}]) == [expect[0]]


def test_the_stored_vectors_pin_every_freeze_verdict():
    """The exporter asserts these verdicts when it writes cache/trade_vectors.json;
    this pins the stored file to them. tests/test_trade_vectors_js.py runs the
    JS port on the same file and test_vectors_are_current re-runs Python."""
    vecs = [v for v in json.loads((ROOT / "cache" / "trade_vectors.json").read_text())
            if v["name"].startswith(("aggregation freeze", "freeze review"))]
    assert {v["name"]: ("AGGREGATION_WAIT" in v["violation_codes"]) for v in vecs} == {
        "aggregation freeze: each matched alone is not aggregation": False,
        "aggregation freeze: combined for one player waits": True,
        "aggregation freeze: the day before the deadline clears the carve-out": False,
        "aggregation freeze: two days before the deadline still waits": True,
        "aggregation freeze: acquired after Dec 16 has no carve-out": True,
        "aggregation freeze: two months on, aggregation is open": False,
        "aggregation freeze: a throw-in the others cover is not aggregated": False,
        "aggregation freeze: one frozen player alone is no aggregation": False,
        "aggregation freeze: one frozen salary taking back two is not aggregation": False,
        "aggregation freeze: a frozen salary covers only what it matches alone": True,
        "aggregation freeze: the others alone and their idle teammates combined": False,
        "aggregation freeze: a lone frozen player who cannot match is no freeze": False,
        "aggregation freeze: the others all combined, past a frozen throw-in": False,
        "aggregation freeze: a two-way is never frozen": False,
        "freeze review: Green alone takes two, the others take one": False,
        "freeze review: Murray alone takes two at 100%": False,
        "freeze review: Mann alone takes two, Jones one": False,
        "freeze review: only the freeze that holds it up": True,
        "freeze review: a later freeze holds it up": True,
        "freeze review: Porter alone on Reaves is the expanded exception": False,
        "freeze review: from Feb 10 Porter and Jones combine within 100%": False,
        "freeze review: combining within 100% beats a leg above it": False,
        "freeze review: above the second apron it is the ban, not a wait": False,
        "freeze review: an exact packing best fit misses is not aggregation": False,
    }
    notes = {v["name"]: set(v["note_codes"]) for v in vecs}
    assert "HARDCAP_APRON1_FREEZE" in notes["freeze review: Porter alone on Reaves is the expanded exception"]
    assert "HARDCAP_APRON2_AGG" in notes["freeze review: from Feb 10 Porter and Jones combine within 100%"]
