"""Export trade-rules test vectors for the in-browser JS engine.

The Python engine (trade_rules.py) is the verified source of truth. The Trade
Machine UI runs a JS port for instant drag-and-drop verdicts; this script
freezes a set of scenarios WITH the Python engine's verdicts so the JS port
can prove parity (the page runs every vector on load in dev mode and any
mismatch is loud). Re-run whenever trade_rules.py or the CBA config changes.

Output: cache/trade_vectors.json  [{name, trade, expected_codes, legal}]
"""
import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from trade_rules import (CBAConfig, Trade, TradeException, TradePick,  # noqa: E402
                         TradePlayer, TradeTeam, validate)

CFG = CBAConfig.load("2026-27")
JULY = "2026-07-27"


def team(abbr, payroll, roster=15, firsts=None, **kw):
    return TradeTeam(abbr=abbr, payroll=payroll, roster_size=roster,
                     owned_future_firsts=firsts or [], **kw)


def swap(a, b, pa, pb):
    a.out_players, b.in_players = pa, pa
    b.out_players, a.in_players = pb, pb


def V(name, *teams, date=JULY):
    t = Trade(teams=list(teams), trade_date=date)
    r = validate(t, CFG)
    return {
        "name": name,
        "trade": {"trade_date": date, "teams": [asdict(x) for x in teams]},
        "legal": r.legal,
        "violation_codes": sorted({v.code for v in r.violations}),
        "note_codes": sorted({n.code for n in r.notes}),
    }


ALL7 = list(range(2027, 2034))
vectors = []

a, b = team("DAL", 180.0), team("BKN", 150.0)
swap(a, b, [TradePlayer("A", 20.0)], [TradePlayer("B", 29.0)])
vectors.append(V("below-apron matching legal", a, b))

a, b = team("DAL", 180.0), team("BKN", 150.0)
swap(a, b, [TradePlayer("A", 20.0)], [TradePlayer("B", 29.2)])
vectors.append(V("below-apron matching illegal", a, b))

a, b = team("BOS", 215.0), team("DET", 140.0)
swap(a, b, [TradePlayer("A", 30.0)], [TradePlayer("B", 30.1)])
vectors.append(V("apron1 flat 100 illegal", a, b))

a, b = team("PHX", 230.0), team("CHA", 130.0)
swap(a, b, [TradePlayer("A", 10.0), TradePlayer("A2", 8.0)], [TradePlayer("B", 17.0)])
vectors.append(V("apron2 aggregation ban", a, b))

a, b = team("PHX", 224.0), team("CHA", 130.0)
swap(a, b, [TradePlayer("A", 10.0), TradePlayer("A2", 8.0)], [TradePlayer("B", 12.0)])
vectors.append(V("post-trade apron evaluation legal + hardcap note", a, b))

a, b = team("DEN", 200.0), team("CHA", 130.0)
a.cash_out, b.cash_in = 1.0, 1.0
swap(a, b, [TradePlayer("A", 10.0)], [TradePlayer("B", 9.0)])
vectors.append(V("cash below apron2 legal + note", a, b))

a, b = team("MIA", 170.0), team("CHA", 130.0)
a.cash_out, b.cash_in, a.cash_sent_ytd = 3.0, 3.0, 6.0
swap(a, b, [TradePlayer("A", 10.0)], [TradePlayer("B", 9.0)])
vectors.append(V("annual cash limit", a, b))

a, b = team("UTA", 130.0), team("LAC", 190.0)
swap(a, b, [TradePlayer("A", 1.0)], [TradePlayer("B", 25.0)])
vectors.append(V("room team absorbs", a, b))

a, b = team("NYK", 210.0), team("CHA", 130.0)
swap(a, b, [TradePlayer("A", 2.0)], [TradePlayer("B", 2.4, signed_via="min")])
vectors.append(V("min exception exempt", a, b))

a, b = team("GSW", 207.0, hard_cap=CFG.apron1), team("CHA", 130.0)
swap(a, b, [TradePlayer("A", 5.0)], [TradePlayer("B", 8.0)])
vectors.append(V("existing hard cap absolute", a, b))

a, b = team("MEM", 160.0, firsts=list(ALL7)), team("CHA", 130.0, firsts=list(ALL7))
a.out_picks = [TradePick(2028, 1), TradePick(2029, 1)]
b.in_picks = list(a.out_picks)
vectors.append(V("stepien consecutive", a, b))

a, b = team("MEM", 160.0, firsts=[2031, 2032, 2033]), team("CHA", 130.0, firsts=list(ALL7))
a.out_picks = [TradePick(2033, 1)]
b.in_picks = list(a.out_picks)
vectors.append(V("stepien pre-existing gap not worsened", a, b))

a, b = team("ORL", 150.0), team("MIL", 209.0)
snt = TradePlayer("S", 25.0, signed_via="sign_and_trade")
swap(b, a, [TradePlayer("X", 24.0)], [snt])
vectors.append(V("snt over apron1 illegal", a, b))

a, b = team("LAL", 190.0), team("CHA", 130.0)
swap(a, b, [TradePlayer("A", 10.0, signed_date="2026-07-10")], [TradePlayer("B", 9.0)])
vectors.append(V("recently signed dec15", a, b))

a, b = team("HOU", 170.0, roster=21), team("CHA", 130.0, roster=14)
swap(a, b, [TradePlayer("A", 10.0)],
     [TradePlayer("B", 4.0), TradePlayer("C", 3.0), TradePlayer("D", 2.0)])
vectors.append(V("roster max offseason", a, b))

a, b = team("CHA", 175.0), team("LAL", 200.0)
a.tpes = [TradeException(40.77, "LaMelo Ball", prior_season=False)]
swap(b, a, [TradePlayer("Big", 30.0)], [])
a.in_players[0].via_tpe = True
vectors.append(V("tpe absorb same-season legal", a, b))

a, b = team("BOS", 195.0), team("LAL", 200.0)
a.tpes = [TradeException(27.68, "Anfernee Simons", prior_season=True)]
swap(b, a, [TradePlayer("Mid", 10.0)], [])
a.in_players[0].via_tpe = True
vectors.append(V("tpe prior-season hardcap note", a, b))

a, b = team("BOS", 205.0), team("LAL", 200.0)
a.tpes = [TradeException(27.68, "Anfernee Simons", prior_season=True)]
swap(b, a, [TradePlayer("Big", 10.0)], [])
a.in_players[0].via_tpe = True
vectors.append(V("tpe prior-season above apron1 illegal", a, b))

a, b = team("CLE", 170.0), team("LAL", 200.0)
a.tpes = [TradeException(10.0, "Lonzo Ball", prior_season=True)]
swap(b, a, [TradePlayer("Big", 10.3)], [])
a.in_players[0].via_tpe = True
vectors.append(V("tpe does not fit", a, b))

a, b = team("MIL", 170.0), team("LAL", 200.0)
a.tpes = [TradeException(25.46, "Giannis Antetokounmpo", prior_season=False)]
swap(a, b, [TradePlayer("Out", 15.0)],
     [TradePlayer("Matched", 16.0), TradePlayer("Absorbed", 20.0)])
a.in_players[1].via_tpe = True
vectors.append(V("tpe mixed with matching", a, b))

def snt_player(name, new, prior=None):
    return TradePlayer(name, new, signed_via="sign_and_trade",
                       snt_out=True, prior_salary=prior)

a, b = team("DET", 130.0), team("CHA", 150.0)
swap(a, b, [snt_player("FA", 20.0, prior=5.0)], [TradePlayer("Back", 18.0)])
vectors.append(V("snt builder under-cap legal", a, b))

a, b = team("MIA", 170.0), team("CHA", 150.0)
swap(a, b, [snt_player("FA", 20.0, prior=5.0)], [TradePlayer("Back", 20.0)])
vectors.append(V("snt builder byc blocks take-back", a, b))

a, b = team("MIA", 170.0), team("CHA", 150.0)
swap(a, b, [snt_player("FA", 20.0, prior=18.0)], [TradePlayer("Back", 20.0)])
vectors.append(V("snt builder no byc under 20pct raise", a, b))

a, b = team("UTA", 140.0), team("BOS", 205.0)
swap(a, b, [snt_player("FA", 20.0, prior=5.0)], [TradePlayer("Back", 10.0)])
vectors.append(V("snt builder receiver above apron1", a, b))

# ── spec 3.1: aggregation is about NECESSITY, not a head count ────────────
# The ban was a head count until 2026-11-20 and refused this trade, in which
# each incoming player is covered one-to-one by a single outgoing salary.
# Spec 3.1: "Multiple players in a deal each matched separately ... is NOT
# aggregation." The verdict-sensitive vector for that fix.
a, b = team("DEN", 230.0), team("BKN", 170.0)
swap(a, b, [TradePlayer("O1", 12.0), TradePlayer("O2", 9.0)],
           [TradePlayer("I1", 11.0), TradePlayer("I2", 8.5)])
vectors.append(V("apron2 one-to-one is not aggregation", a, b))

# ── spec 3.4 / CBA row J: S&T-generated exceptions ────────────────────────
# Absent from BOTH engines until 2026-11-20. Denver holds a $10.23M exception
# generated by signing and trading Peyton Watson away, and absorbing into it
# finished Denver $5.45M above the second apron, legal, with no violation.
a = team("DEN", 218.137, roster=14,
         tpes=[TradeException(amount=10.23, label="Peyton Watson",
                              prior_season=False, snt=True)])
b = team("OKC", 150.0, roster=15)
a.in_players = [TradePlayer("Big", 9.0, via_tpe=True)]
b.out_players = [TradePlayer("Big", 9.0)]
vectors.append(V("row J: snt tpe above apron2 refused", a, b))

# below the line the same action is legal and hard-caps instead (spec 4b.4)
a = team("UTA", 180.0, roster=14,
         tpes=[TradeException(amount=10.23, label="Watson",
                              prior_season=False, snt=True)])
b = team("OKC", 150.0, roster=15)
a.in_players = [TradePlayer("Big", 9.0, via_tpe=True)]
b.out_players = [TradePlayer("Big", 9.0)]
vectors.append(V("row J: snt tpe below apron2 hard-caps", a, b))

# an ordinary outgoing-salary TPE is NOT an S&T one: still legal above the line
a = team("DEN", 218.137, roster=14,
         tpes=[TradeException(amount=10.23, label="Ordinary",
                              prior_season=False, snt=False)])
b = team("OKC", 150.0, roster=15)
a.in_players = [TradePlayer("Big", 9.0, via_tpe=True)]
b.out_players = [TradePlayer("Big", 9.0)]
vectors.append(V("row J: plain tpe above apron2 still legal", a, b))

# THE BOUNDARY, spec section 9 item 7: a PURE outbound S&T dump with nothing
# taken back is legal per the CBA text and only contested in the media, so
# row J must not widen into a blanket S&T ban.
a, b = team("DEN", 230.0, roster=14), team("OKC", 150.0, roster=14)
a.out_players = [snt_player("FA", 12.0, prior=10.0)]
b.in_players = [TradePlayer("FA", 12.0)]
vectors.append(V("row J: pure outbound snt dump stays legal", a, b))

# Receiver credit (2026-12-02). A pool or swap share carries its terms in
# `protection` but always leaves its holder a first; the ledger says so with
# guaranteed=True, and an acquired share then covers its year. MEM already has
# no 2030 first, so sending 2029 is legal only if the 2030 it receives counts.
GAP30 = [2027, 2028, 2029, 2031, 2032, 2033]
for label, kw, legal_expected in [
        ("certain share covers its year",
         dict(protection="best of BOS/SAS", guaranteed=True), True),
        ("protected, undeclared share does not cover",
         dict(protection="protected 1-16"), False),
        ("explicit denial does not cover",
         dict(guaranteed=False), False)]:
    a, b = team("MEM", 160.0, firsts=list(GAP30)), team("CHA", 130.0, firsts=list(ALL7))
    a.out_picks = [TradePick(2029, 1)]
    b.in_picks = list(a.out_picks)
    b.out_picks = [TradePick(2030, 1, **kw)]
    a.in_picks = list(b.out_picks)
    vec = V(f"stepien receiver credit: {label}", a, b)
    assert vec["legal"] is legal_expected, (label, vec)
    vectors.append(vec)

# Sender side (2026-12-02, Barrett: "fix the sender side too"). Coverage is a
# COUNT of covering firsts per year: sending one of two 2029 firsts keeps 2029,
# and sending a pick that never covered (protected, a claim) changes nothing.
# MEM has no 2028 first in all three, so emptying 2029 would break the rule.
GAP28 = [2027, 2029, 2030, 2031, 2032, 2033]
for label, counts, kw, legal_expected in [
        ("sender keeps a year it still holds another first in",
         {2029: 2}, {}, True),
        ("sending a pick that never covered changes nothing",
         {}, dict(protection="protected 1-16"), True),
        ("sending the last covering first still counts",
         {}, {}, False)]:
    a = team("MEM", 160.0, firsts=list(GAP28),
             future_first_counts={y: counts.get(y, 1) for y in GAP28})
    b = team("CHA", 130.0, firsts=list(ALL7))
    a.out_picks = [TradePick(2029, 1, **kw)]
    b.in_picks = list(a.out_picks)
    vec = V(f"stepien sender side: {label}", a, b)
    assert vec["legal"] is legal_expected, (label, vec)
    vectors.append(vec)

# Swaps and seconds never change coverage, in either direction. Until the
# 2026-12-02 review no vector carried a swap or second-round leg, so dropping
# `round == 1` or `not swap` from either count loop of the JS port passed every
# vector while disagreeing with this engine on up to 1,367 real-ledger trades.
# Each case differs from a sender-side case above only by a leg that must
# change nothing.
for label, counts, out_legs, in_legs, legal_expected in [
        ("an outgoing swap spends no first",
         {2029: 2}, [TradePick(2029, 1), TradePick(2029, 1, swap=True)], [], True),
        ("an outgoing second spends no first",
         {2029: 2}, [TradePick(2029, 1), TradePick(2029, 2)], [], True),
        ("an incoming swap does not fill an empty year",
         {}, [TradePick(2029, 1)], [TradePick(2028, 1, swap=True)], False),
        ("an incoming second does not fill an empty year",
         {}, [TradePick(2029, 1)], [TradePick(2028, 2)], False)]:
    a = team("MEM", 160.0, firsts=list(GAP28),
             future_first_counts={y: counts.get(y, 1) for y in GAP28})
    b = team("CHA", 130.0, firsts=list(ALL7))
    a.out_picks, b.in_picks = out_legs, list(out_legs)
    b.out_picks, a.in_picks = in_legs, list(in_legs)
    vec = V(f"stepien swaps and seconds: {label}", a, b)
    assert vec["legal"] is legal_expected, (label, vec)
    vectors.append(vec)

# The check runs only for a team sending a first OUTRIGHT. With no ownership
# loaded it says so (STEPIEN_UNKNOWN, the control); a swap or a second alone
# never asks.
for label, legs, unknown_expected in [
        ("a first sent outright needs ownership", [TradePick(2029, 1)], True),
        ("a swap or second alone is not checked",
         [TradePick(2029, 1, swap=True), TradePick(2029, 2)], False)]:
    a, b = team("MEM", 160.0), team("CHA", 130.0, firsts=list(ALL7))
    a.out_picks, b.in_picks = legs, list(legs)
    vec = V(f"stepien gate: {label}", a, b)
    assert ("STEPIEN_UNKNOWN" in vec["note_codes"]) is unknown_expected, (label, vec)
    vectors.append(vec)

# ── spec 1.11: the two-month aggregation freeze on a player acquired by trade ──
# Frozen only for AGGREGATION (spec 3.1): a frozen player matched alone is fine.
# Each case pins the Python verdict it exports, so the JS port must agree on it.
# New Orleans at $195.0M sends Porter Jr. (acquired 2026-12-11) and Jones;
# Lakers at $205.0M send Reaves and Vanderbilt (Barrett's trade, 2026-12-11).
def _freeze_case(label, nop_out, lal_out, date, expect_wait):
    a, b = team("NOP", 195.0, roster=14), team("LAL", 205.0, roster=14)   # room for a 2-for-1
    swap(a, b, nop_out, lal_out)
    vec = V(f"aggregation freeze: {label}", a, b, date=date)
    assert ("AGGREGATION_WAIT" in vec["violation_codes"]) is expect_wait, (label, vec)
    vectors.append(vec)

MPJ = lambda: TradePlayer("Michael Porter Jr.", 40.81, acquired_date="2026-12-11")
_freeze_case("each matched alone is not aggregation",
             [MPJ(), TradePlayer("Herbert Jones", 14.9)],
             [TradePlayer("Austin Reaves", 41.2), TradePlayer("Jarred Vanderbilt", 12.4)],
             "2026-12-20", False)
_freeze_case("combined for one player waits",
             [MPJ(), TradePlayer("Herbert Jones", 14.9)],
             [TradePlayer("Big Salary", 55.0)], "2026-12-20", True)
_freeze_case("the day before the deadline clears the carve-out",
             [MPJ(), TradePlayer("Herbert Jones", 14.9)],
             [TradePlayer("Big Salary", 55.0)], "2027-02-10", False)
_freeze_case("two days before the deadline still waits",
             [MPJ(), TradePlayer("Herbert Jones", 14.9)],
             [TradePlayer("Big Salary", 55.0)], "2027-02-09", True)
_freeze_case("acquired after Dec 16 has no carve-out",
             [TradePlayer("Late Arrival", 40.81, acquired_date="2026-12-20"),
              TradePlayer("Herbert Jones", 14.9)],
             [TradePlayer("Big Salary", 55.0)], "2027-02-10", True)
_freeze_case("two months on, aggregation is open",
             [TradePlayer("Nique Clifford", 3.2634, acquired_date="2026-11-08"),
              TradePlayer("Filler", 9.0)],
             [TradePlayer("Mid Salary", 14.0)], "2027-01-08", False)
_freeze_case("a throw-in the others cover is not aggregated",
             [TradePlayer("Small Frozen", 2.0, acquired_date="2026-12-11"),
              TradePlayer("Big Free", 40.0)],
             [TradePlayer("Incoming", 45.0)], "2026-12-20", False)
_freeze_case("one frozen player alone is no aggregation",
             [MPJ()], [TradePlayer("Austin Reaves", 41.2)], "2026-12-20", False)
# one outgoing salary may take back two players: Porter's $51.26M covers both
_freeze_case("one frozen salary taking back two is not aggregation",
             [MPJ(), TradePlayer("Throw-in", 2.6)],
             [TradePlayer("Austin Reaves", 41.2), TradePlayer("Six Million", 6.0)],
             "2026-12-20", False)
# ...but no more than it covers alone: $53.2M needs the throw-in's $2.6M with it
_freeze_case("a frozen salary covers only what it matches alone",
             [MPJ(), TradePlayer("Throw-in", 2.6)],
             [TradePlayer("Austin Reaves", 41.2), TradePlayer("Twelve Million", 12.0)],
             "2026-12-20", True)
# the others alone, with their idle teammates combined: $4.0M takes one $8.2M,
# the two $2.0Ms together the other; all three combined would fall short
_freeze_case("the others alone and their idle teammates combined",
             [TradePlayer("Frozen Throw-in", 1.0, acquired_date="2026-12-11"),
              TradePlayer("Four", 4.0), TradePlayer("Two A", 2.0), TradePlayer("Two B", 2.0)],
             [TradePlayer("Eight A", 8.2), TradePlayer("Eight B", 8.2)], "2026-12-20", False)
# the others all combined: $30.0M and $4.0M together take $40.1M and $2.0M,
# though the $4.0M alone on the $2.0M would strand $40.1M with the $30.0M
_freeze_case("the others all combined, past a frozen throw-in",
             [TradePlayer("Frozen Throw-in", 0.5, acquired_date="2026-12-11"),
              TradePlayer("Thirty", 30.0), TradePlayer("Four", 4.0)],
             [TradePlayer("Forty", 40.1), TradePlayer("Two", 2.0)], "2026-12-20", False)
# alone and short, it is a matching problem, not a combining one
_freeze_case("a lone frozen player who cannot match is no freeze",
             [MPJ()], [TradePlayer("Sixty Million", 60.0)], "2026-12-20", False)
# a two-way's salary never matches (1.8), so he is never the one combined
_freeze_case("a two-way is never frozen",
             [TradePlayer("Two-Way", 0.6, two_way=True, acquired_date="2026-12-11"),
              TradePlayer("Ten A", 10.0), TradePlayer("Ten B", 10.0)],
             [TradePlayer("Thirty-Five", 35.0)], "2026-12-20", False)

# The second-apron ban asks the same kind of question (_aggregation_needed):
# one $20.0M salary takes back $10.0M and $9.5M, the $1.0M rides along.
a, b = team("DEN", 230.0), team("BKN", 170.0)
swap(a, b, [TradePlayer("O1", 20.0), TradePlayer("O2", 1.0)],
           [TradePlayer("I1", 10.0), TradePlayer("I2", 9.5)])
vec = V("apron2 one salary taking back two is not aggregation", a, b)
assert "APRON2_AGGREGATION" not in vec["violation_codes"], vec
vectors.append(vec)

# ── the 2026-12-11 review: real trades, real payrolls ─────────────────────
# Each pins a verdict the frozen-first packing got wrong, or a hard cap it
# lost. New Orleans' committed payroll is $195.119M; salaries as on the page.
def _real(label, a, b, date="2026-12-20", wait=None, has=(), lacks=()):
    vec = V(f"freeze review: {label}", a, b, date=date)
    if wait is not None:
        assert ("AGGREGATION_WAIT" in vec["violation_codes"]) is wait, (label, vec)
    assert set(has) <= set(vec["note_codes"]) and not set(lacks) & set(vec["note_codes"]), (label, vec)
    vectors.append(vec)

GREEN = lambda: TradePlayer("Jalen Green", 36.25, acquired_date="2026-12-03")
MANN = lambda: TradePlayer("Terance Mann", 15.5, acquired_date="2026-12-11")
JONES = lambda: TradePlayer("Herbert Jones", 14.9)
# Green alone takes Daniels and Dort ($42.7M of his $45.5M); Jones and Fears
# together take Johnson. The packing gave Green Johnson first: "Works from Feb 3"
a, b = team("NOP", 195.119, roster=14), team("ATL", 180.0, roster=14)
swap(a, b, [GREEN(), JONES(), TradePlayer("Jeremiah Fears", 7.9)],
     [TradePlayer("Jalen Johnson", 30.0), TradePlayer("Dyson Daniels", 25.0),
      TradePlayer("Luguentz Dort", 17.7)])
_real("Green alone takes two, the others take one", a, b, wait=False)
# above the first apron, flat: Murray's $32.8M takes both $16.4Ms, Brooks the $21.0M
a, b = team("PHX", 210.307, roster=14), team("ATL", 170.0, roster=14)
swap(a, b, [TradePlayer("Dejounte Murray", 32.8, acquired_date="2026-12-03"),
            TradePlayer("Dillon Brooks", 21.0)],
     [TradePlayer("CJ McCollum", 21.0), TradePlayer("Luguentz Dort", 16.4),
      TradePlayer("Nickeil Alexander-Walker", 16.4)])
_real("Murray alone takes two at 100%", a, b, wait=False)
# Mann alone takes Adams and Sheppard ($24.1M of $24.6M), Jones takes Eason
a, b = team("NOP", 195.119, roster=14), team("HOU", 180.0, roster=15)
swap(a, b, [MANN(), JONES()],
     [TradePlayer("Tari Eason", 14.1), TradePlayer("Steven Adams", 13.0),
      TradePlayer("Reed Sheppard", 11.1)])
_real("Mann alone takes two, Jones one", a, b, wait=False)
# only Green's freeze holds this up: Green and Jones cover $64.1M, Mann and
# Jones $39.5M; the wait names Green alone (message pinned in the tests)
a, b = team("NOP", 195.119, roster=14), team("BOS", 190.0, roster=14)
swap(a, b, [GREEN(), MANN(), JONES()], [TradePlayer("Jayson Tatum", 58.5)])
_real("only the freeze that holds it up", a, b, wait=True)
# ...and the later freeze can be the one: Green alone covers the $45.0M, the
# $35.0M needs Mann and Jones combined, so the wait names Mann (Feb 10)
a, b = team("NOP", 195.119, roster=14), team("LAL", 170.0, roster=14)
swap(a, b, [GREEN(), MANN(), JONES()], [TradePlayer("Forty-Five", 45.0), TradePlayer("Thirty-Five", 35.0)])
_real("a later freeze holds it up", a, b, wait=True)
# Barrett's trade at the real payrolls: Porter alone on Reaves takes back more
# than 100% of his salary, the only way while he is frozen: first apron
a, b = team("NOP", 195.119, roster=14), team("LAL", 200.911, roster=14)
swap(a, b, [TradePlayer("Michael Porter Jr.", 40.81, acquired_date="2026-12-11"), JONES()],
     [TradePlayer("Austin Reaves", 41.24), TradePlayer("Jarred Vanderbilt", 12.4)])
_real("Porter alone on Reaves is the expanded exception", a, b, date="2027-01-15",
      wait=False, has=["HARDCAP_APRON1_FREEZE"], lacks=["HARDCAP_APRON2_AGG"])
a, b = team("NOP", 195.119, roster=14), team("LAL", 200.911, roster=14)
swap(a, b, [TradePlayer("Michael Porter Jr.", 40.81, acquired_date="2026-12-11"), JONES()],
     [TradePlayer("Austin Reaves", 41.24), TradePlayer("Jarred Vanderbilt", 12.4)])
_real("from Feb 10 Porter and Jones combine within 100%", a, b, date="2027-02-10",
      wait=False, has=["HARDCAP_APRON2_AGG"], lacks=["HARDCAP_APRON1_FREEZE"])
# nothing frozen: $20.0M on $25.0M alone would be 125%, so the team combines
# $30.0M for $29.0M instead, a second-apron hard cap (lost for a day on 2026-12-11)
a, b = team("AAA", 180.0, roster=14), team("BBB", 150.0, roster=14)
swap(a, b, [TradePlayer("A20", 20.0), TradePlayer("A10", 10.0)],
     [TradePlayer("B25", 25.0), TradePlayer("B4", 4.0)])
_real("combining within 100% beats a leg above it", a, b,
      has=["HARDCAP_APRON2_AGG"], lacks=["HARDCAP_APRON1", "HARDCAP_APRON1_FREEZE"])
# EXACT packing, where best fit is not: $8.0M takes $5.0M and $3.0M, $7.0M takes
# $4.0M and $3.0M, each within 100%. Best fit, largest first, puts $5.0M on the
# $7.0M and strands a $3.0M, and above the second apron that refused the trade.
a, b = team("DEN", 230.0, roster=13), team("CHA", 130.0, roster=15)
swap(a, b, [TradePlayer("Eight", 8.0), TradePlayer("Seven", 7.0)],
     [TradePlayer("Five", 5.0), TradePlayer("Four", 4.0), TradePlayer("Three A", 3.0),
      TradePlayer("Three B", 3.0)])
vec = V("freeze review: an exact packing best fit misses is not aggregation", a, b, date="2026-12-20")
assert "APRON2_AGGREGATION" not in vec["violation_codes"], vec
vectors.append(vec)
# above the second apron nothing may be combined, frozen or not: the ban, no wait
a, b = team("PHX", 230.0, roster=14), team("CHA", 130.0, roster=14)
swap(a, b, [TradePlayer("Frozen Ten", 10.0, acquired_date="2026-12-11"), TradePlayer("Eight", 8.0)],
     [TradePlayer("Seventeen", 17.0)])
vec = V("freeze review: above the second apron it is the ban, not a wait", a, b, date="2026-12-20")
assert vec["violation_codes"].count("APRON2_AGGREGATION") == 1 and "AGGREGATION_WAIT" not in vec["violation_codes"], vec
vectors.append(vec)

# ── the second 2026-12-11 review ───────────────────────────────────────────
# Each pins a sentence or verdict the first round of the freeze work got wrong.
# tests/test_trade_vectors_js.py compares these SENTENCES between the engines.
def _r3(label, *teams, date="2026-12-20", has=(), lacks=(), vio=(), text=(), notext=()):
    vec = V(f"second review: {label}", *teams, date=date)
    r = validate(Trade(teams=list(teams), trade_date=date), CFG)
    words = " | ".join(x.message for x in r.violations + r.notes)
    assert set(has) <= set(vec["note_codes"]) and not set(lacks) & set(vec["note_codes"]), (label, vec)
    assert set(vio) <= set(vec["violation_codes"]), (label, vec)
    assert all(s in words for s in text) and not any(s in words for s in notext), (label, words)
    vectors.append(vec)

# each named player with HIS day: Green's freeze ends Feb 3, Porter Jr.'s Feb 10;
# both are needed apart, and New Orleans is already capped at the first apron
a = team("NOP", 195.119, roster=14, hard_cap=CFG.apron1)
b = team("SAS", 170.0, roster=13)
swap(a, b, [GREEN(), TradePlayer("Michael Porter Jr.", 40.81, acquired_date="2026-12-11"),
            TradePlayer("Terance Mann", 15.5), TradePlayer("Yves Missi", 3.5)],
     [TradePlayer("Thirty", 30.1), TradePlayer("Forty-Nine", 48.9), TradePlayer("Eleven", 11.5)])
_r3("each frozen player with his own day", a, b, date="2026-12-15", has=["HARDCAP_APRON1_FREEZE"],
    text=["Jalen Green's salary cannot be combined with other salaries until 2027-02-03 and "
          "Michael Porter Jr.'s until 2027-02-10",
          "NOP is already hard-capped at the first apron ($209.0M) this season"])
# where any one of several frees it, only those freed THAT day: F1's freeze
# ended long before and freeing him changes nothing
a, b = team("AAA", 190.0, roster=14), team("BBB", 150.0, roster=12)
swap(a, b, [TradePlayer("F1", 1.0, acquired_date="2026-10-20"),
            TradePlayer("F2", 10.0, acquired_date="2026-12-11"),
            TradePlayer("F3", 10.0, acquired_date="2026-12-11"), TradePlayer("O", 10.0)],
     [TradePlayer("Nineteen", 19.0)])
_r3("only the players freed that day are named", a, b, date="2026-12-15",
    has=["HARDCAP_APRON1_FREEZE"], text=["The salaries of F2 and F3 cannot be combined"], notext=["F1"])
# within the $250K cushion the freeze's hard cap is contested, as HARDCAP_APRON1 says
a, b = team("AAA", 190.0, roster=14), team("BBB", 150.0, roster=14)
swap(a, b, [TradePlayer("Frozen Ten", 10.0, acquired_date="2026-12-11"), TradePlayer("Ten", 10.0)],
     [TradePlayer("Ten Two", 10.2), TradePlayer("Nine Eight", 9.8)])
_r3("a freeze's sliver inside the cushion is contested", a, b, has=["HARDCAP_APRON1_FREEZE"],
    text=["(Within the $250K cushion this is contested"])
# Barrett's trade with both teams' real hard caps: every note says it adds no new limit
a = team("NOP", 195.119, roster=14, hard_cap=CFG.apron1)
b = team("LAL", 200.911, roster=14, hard_cap=CFG.apron1)
swap(a, b, [TradePlayer("Michael Porter Jr.", 40.81, acquired_date="2026-12-11"), JONES()],
     [TradePlayer("Austin Reaves", 41.24), TradePlayer("Jarred Vanderbilt", 12.4)])
_r3("already hard-capped, the freeze and the take-back add nothing", a, b, date="2027-01-15",
    has=["HARDCAP_APRON1_FREEZE", "HARDCAP_APRON1"],
    text=["LAL is already hard-capped at the first apron ($209.0M) this season, so this adds no new limit."])
a = team("NOP", 195.119, roster=14, hard_cap=CFG.apron1)
b = team("LAL", 200.911, roster=14, hard_cap=CFG.apron1)
swap(a, b, [TradePlayer("Michael Porter Jr.", 40.81, acquired_date="2026-12-11"), JONES()],
     [TradePlayer("Austin Reaves", 41.24), TradePlayer("Jarred Vanderbilt", 12.4)])
_r3("already capped at the first apron, combining adds nothing", a, b, date="2027-02-10",
    has=["HARDCAP_APRON2_AGG"],
    text=["Aggregating salaries hard-caps NOP at the second apron ($221.7M) for the rest of the "
          "season. NOP is already hard-capped at the first apron ($209.0M) this season"])
# capped at the SECOND apron, a first-apron trigger is a new, lower limit: no clause
a, b = team("AAA", 180.0, roster=14, hard_cap=CFG.apron2), team("BBB", 150.0, roster=14)
swap(a, b, [TradePlayer("Twenty", 20.0)], [TradePlayer("Twenty-Eight", 28.0)])
_r3("capped at the second apron, a first-apron cap is new", a, b, has=["HARDCAP_APRON1"],
    notext=["already hard-capped"])
# the other hard-cap notes on capped teams (offseason: a sign-and-trade is legal)
a = team("AAA", 180.0, roster=14, hard_cap=CFG.apron1,
         tpes=[TradeException(12.0, "Old Exception", prior_season=True)])
b = team("BBB", 200.0, roster=14, hard_cap=CFG.apron2)
swap(a, b, [TradePlayer("Ten", 10.0)],
     [TradePlayer("Eleven", 11.0, via_tpe=True), snt_player("New Deal", 8.0, prior=7.5)])
a.cash_in, b.cash_out = 1.0, 1.0
_r3("every hard-cap note on a capped team", a, b, date=JULY,
    has=["HARDCAP_APRON1_TPE", "HARDCAP_APRON1_SNT", "HARDCAP_APRON2_CASH", "HARDCAP_APRON2_SNT"],
    text=["AAA is already hard-capped at the first apron ($209.0M)",
          "BBB is already hard-capped at the second apron ($221.7M)"])
# a team under the cap that takes back no more than its room allows absorbs
# into room: no exception, nothing combined, nothing to wait for
a = team("AAA", 160.0, roster=13, tpes=[TradeException(8.0, "Spare", prior_season=False)])
b = team("BBB", 150.0, roster=14)
swap(a, b, [TradePlayer("Frozen Ten", 10.0, acquired_date="2026-12-11"), TradePlayer("Ten", 10.0)],
     [TradePlayer("Nineteen Five", 19.5), TradePlayer("Into Exception", 6.0, via_tpe=True)])
_r3("room absorbs it: no combining, no wait", a, b, lacks=["HARDCAP_APRON2_AGG"])
assert "AGGREGATION_WAIT" not in vectors[-1]["violation_codes"], vectors[-1]
# the arrivals that need no matching stay out of the freeze's question: one
# into an exception, one at the minimum and a two-way (spec 1.7, 1.8, 2.x)
a = team("NOP", 195.119, roster=12, two_way_size=2,
         tpes=[TradeException(26.0, "Current", prior_season=False)])
b = team("LAL", 200.911, roster=15, two_way_size=3)
swap(a, b, [TradePlayer("Michael Porter Jr.", 40.81, acquired_date="2026-12-11"), JONES()],
     [TradePlayer("Austin Reaves", 41.24), TradePlayer("Into Exception", 25.0, via_tpe=True),
      TradePlayer("Minimum", 2.3, signed_via="min"), TradePlayer("Two-Way", 0.6, two_way=True)])
_r3("an arrival into an exception is not matched", a, b, has=["HARDCAP_APRON1_FREEZE"])
assert vectors[-1]["legal"] and "AGGREGATION_WAIT" not in vectors[-1]["violation_codes"], vectors[-1]
# one frozen salary alone takes back $50.9M of its $51.26M: counted in, the
# minimum arrival or the two-way would overflow it and read as a wait
a = team("AAA", 170.0, roster=12, two_way_size=2,
         tpes=[TradeException(26.0, "Current", prior_season=False)])
b = team("BBB", 180.0, roster=15, two_way_size=3)
swap(a, b, [TradePlayer("Frozen Forty", 40.81, acquired_date="2026-12-11")],
     [TradePlayer("Fifty-Nine", 50.9), TradePlayer("Into Exception", 25.0, via_tpe=True),
      TradePlayer("Minimum", 2.3, signed_via="min"), TradePlayer("Two-Way", 0.6, two_way=True)])
_r3("arrivals at the minimum or on two-way deals are not matched", a, b, has=["HARDCAP_APRON1"])
assert vectors[-1]["legal"] and "AGGREGATION_WAIT" not in vectors[-1]["violation_codes"], vectors[-1]
# an exception gone by the trade date: Boston's Simons exception lapses Feb 5,
# and a trade asked about Feb 10 (the day a freeze ends) has none to use
a = team("NOP", 195.119, roster=14)
b = team("BOS", 190.0, roster=14,
         tpes=[TradeException(27.68, "Anfernee Simons", prior_season=True, expires="2027-02-05")])
swap(a, b, [TradePlayer("Michael Porter Jr.", 40.81, acquired_date="2026-12-11"),
            TradePlayer("Herbert Jones", 14.9, via_tpe=True)],
     [TradePlayer("Fifty", 50.0)])
_r3("an exception gone by the day is no exception", a, b, date="2027-02-10", vio=["TPE_NONE"],
    text=["BOS's $27.68M Anfernee Simons exception (expired 2027-02-05) can no longer be used."])
# ...still usable ON its last day
a = team("NOP", 195.119, roster=14)
b = team("BOS", 190.0, roster=14,
         tpes=[TradeException(27.68, "Anfernee Simons", prior_season=True, expires="2027-02-05")])
swap(a, b, [TradePlayer("Michael Porter Jr.", 40.81, acquired_date="2026-12-11"),
            TradePlayer("Herbert Jones", 14.9, via_tpe=True)],
     [TradePlayer("Fifty", 50.0)])
_r3("an exception is usable through its last day", a, b, date="2027-02-05", has=["TPE_ABSORB"])
# a live exception too small, beside a lapsed one that would have taken him
a = team("AAA", 190.0, roster=14)
b = team("BBB", 190.0, roster=14,
         tpes=[TradeException(3.0, "Small", prior_season=False),
               TradeException(20.0, "Lapsed", prior_season=False, expires="2027-01-31"),
               TradeException(4.0, "Too Small Anyway", prior_season=False, expires="2027-01-31")])
swap(a, b, [TradePlayer("Twelve", 12.4, via_tpe=True)], [])
_r3("a lapsed exception that would have fit is named", a, b, date="2027-02-02", vio=["TPE_FIT"],
    text=["BBB's $20.00M Lapsed exception (expired 2027-01-31) can no longer be used."],
    notext=["Too Small Anyway"])
# a second-apron team taking salary back against a contract it signs and trades
a, b = team("DEN", 230.0, roster=14), team("CHA", 130.0, roster=14)
swap(a, b, [snt_player("Signed Here", 9.0, prior=8.5)], [TradePlayer("Eight", 8.0)])
_r3("above the second apron an S&T salary is no matching credit", a, b, date=JULY,
    vio=["APRON2_SNT_MATCH"], text=["cannot use Signed Here's outgoing salary"])

# ── 2026-12-15: separate groups (spec 3.1), the trading window, cash pools ──
def _v3(label, *teams, date="2026-12-20", vio=(), lacks_vio=(), has=(), legal=None):
    vec = V(f"follow-ups: {label}", *teams, date=date)
    assert set(vio) <= set(vec["violation_codes"]), (label, vec)
    assert not set(lacks_vio) & set(vec["violation_codes"]), (label, vec)
    assert set(has) <= set(vec["note_codes"]), (label, vec)
    assert legal is None or vec["legal"] is legal, (label, vec)
    vectors.append(vec)

# apart, each $20.0M takes one $29.0M (up to $29.1M); combined $40.0M allows $50.25M
a, b = team("AAA", 180.0, roster=14), team("BBB", 150.0, roster=14)
swap(a, b, [TradePlayer("Twenty A", 20.0), TradePlayer("Twenty B", 20.0)],
     [TradePlayer("Twenty-Nine A", 29.0), TradePlayer("Twenty-Nine B", 29.0)])
_v3("two-for-two matches apart", a, b, lacks_vio=["MATCH_BELOW_APRON"], has=["MATCH_SPLIT", "HARDCAP_APRON1"])
# ...the small end of the formula: two $5.0M for two $10.25M (apart, up to $10.25M each)
a, b = team("AAA", 180.0, roster=14), team("BBB", 150.0, roster=14)
swap(a, b, [TradePlayer("Five A", 5.0), TradePlayer("Five B", 5.0)],
     [TradePlayer("Ten A", 10.25), TradePlayer("Ten B", 10.25)])
_v3("two small salaries match apart", a, b, lacks_vio=["MATCH_BELOW_APRON"], has=["MATCH_SPLIT"])
# ...but not one $58.0M: no split to make
a, b = team("AAA", 180.0, roster=14), team("BBB", 150.0, roster=15)
swap(a, b, [TradePlayer("Twenty A", 20.0), TradePlayer("Twenty B", 20.0)],
     [TradePlayer("Fifty-Eight", 58.0)])
_v3("one salary cannot be split", a, b, vio=["MATCH_BELOW_APRON"])
# Brooklyn: Murphy III (frozen to Feb 10) and Clowney take Maxey, Saraf takes Simons
for day, wait in (("2026-12-20", True), ("2027-02-10", False)):
    a = team("BKN", 165.05, roster=14)
    b = team("PHI", 190.0, roster=14)
    swap(a, b, [TradePlayer("Trey Murphy III", 27.0, acquired_date="2026-12-11"),
                TradePlayer("Noah Clowney", 5.4), TradePlayer("Ben Saraf", 3.0)],
         [TradePlayer("Tyrese Maxey", 40.8), TradePlayer("Anfernee Simons", 6.0)])
    _v3(f"Brooklyn's split on {day}", a, b, date=day, lacks_vio=["MATCH_BELOW_APRON"],
        vio=["AGGREGATION_WAIT"] if wait else [], has=[] if wait else ["MATCH_SPLIT"])

# spec 1.7 anti-stuffing: three contracts for one, two of them minimums, in July
def _stuffed(mins, date):
    a, b = team("AAA", 180.0, roster=15), team("BBB", 150.0, roster=13)
    swap(a, b, [TradePlayer("Ten", 10.0),
                TradePlayer("Min A", 2.3, signed_via="min" if mins > 0 else "standard"),
                TradePlayer("Min B", 2.3, signed_via="min" if mins > 1 else "standard")],
         [TradePlayer("Sixteen", 16.0)])
    return a, b
_v3("three for one with two minimums, offseason", *_stuffed(2, JULY), date=JULY, vio=["MIN_AGGREGATION"])
_v3("three for one with one minimum, offseason", *_stuffed(1, JULY), date=JULY, lacks_vio=["MIN_AGGREGATION"])
_v3("three for one with two minimums, Dec 15 to the deadline", *_stuffed(2, "2026-12-20"),
    date="2026-12-20", lacks_vio=["MIN_AGGREGATION"])

# nine incoming, each of three outgoing salaries taking three one-to-one, above
# the second apron: exact now (it was best fit past eight, and refused)
a, b = team("AAA", 230.0, roster=8), team("BBB", 160.0, roster=15)
swap(a, b, [TradePlayer("Seventeen", 17.0), TradePlayer("Five Five", 5.5), TradePlayer("Sixteen Five", 16.5)],
     [TradePlayer(f"In {i}", x) for i, x in enumerate([9.3, 5.9, 1.8, 1.6, 2.1, 1.8, 7.6, 7.0, 1.9])])
_v3("nine incoming matched one-to-one above the second apron", a, b, lacks_vio=["APRON2_AGGREGATION"])
# a frozen salary and six others: past five others the search tries a grouping
# built for the items ({39.6, 7.1}, {6.5, 4.9, 2.9, 1.7}), not only all or each
a, b = team("AAA", 175.8, roster=8), team("BBB", 150.0, roster=12)
swap(a, b, [TradePlayer("Frozen", 22.7, acquired_date="2026-12-11")]
     + [TradePlayer(f"O{i}", x) for i, x in enumerate([4.9, 39.6, 6.5, 1.7, 2.9, 7.1])],
     [TradePlayer("Fifty-Seven", 57.6), TradePlayer("Twenty-One", 21.7), TradePlayer("Twenty-Five", 25.3)])
_v3("seven outgoing, a grouping built for the items", a, b, lacks_vio=["AGGREGATION_WAIT"])

# cash: the receiving limit is separate from the sending one (8.1); BBB has
# received $7.0M, so $2.0M more is past $8.495M though AAA has sent nothing
a, b = team("AAA", 150.0, roster=14), team("BBB", 150.0, roster=14, cash_received_ytd=7.0)
a.cash_out, b.cash_in = 2.0, 2.0
swap(a, b, [TradePlayer("Mover", 5.0)], [])
_v3("cash received past its own limit", a, b, vio=["CASH_RECEIVE_LIMIT"], lacks_vio=["CASH_LIMIT"])
a, b = team("AAA", 150.0, roster=14, cash_sent_ytd=7.35), team("BBB", 150.0, roster=14, cash_received_ytd=6.4)
a.cash_out, b.cash_in = 1.0, 1.0
swap(a, b, [TradePlayer("Mover", 5.0)], [])
_v3("cash within both limits", a, b, lacks_vio=["CASH_LIMIT", "CASH_RECEIVE_LIMIT"])

# money summed left to right, as the browser does: 53.150000000000006 prints
# "$53.2M"; Python's compensated sum() gives 53.15, "$53.1M"
a, b = team("AAA", 150.0, roster=14), team("BBB", 150.0, roster=12)
swap(a, b, [TradePlayer(f"Out {x}", x) for x in (26.61, 9.45, 17.09)], [TradePlayer("Eighty", 80.0)])
_v3("three salaries summed left to right", a, b, vio=["MATCH_BELOW_APRON"])

# after the deadline: no team trades through the regular season's last day; from
# Apr 12 a team whose season is over can (a note: nobody here knows who is out).
# The note's last day is a CONFIG fact the runbook sets once the NBA announces
# the Finals, so no vector sits on June 30: May 15 is inside any playoffs (a
# vector there broke the page's parity check on that edit; review, 2026-12-16)
for day, vio_, note_ in (("2027-02-11", False, False), ("2027-02-12", True, False),
                         ("2027-04-11", True, False), ("2027-04-12", False, True),
                         ("2027-05-15", False, True), ("2027-07-01", False, False)):
    a, b = team("AAA", 150.0, roster=14), team("BBB", 150.0, roster=14)
    swap(a, b, [TradePlayer("A", 10.0)], [TradePlayer("B", 10.0)])
    _v3(f"after the deadline, {day}", a, b, date=day,
        vio=["TRADE_WINDOW"] if vio_ else [], lacks_vio=[] if vio_ else ["TRADE_WINDOW"],
        has=["TRADE_AFTER_SEASON"] if note_ else [])

# ── 2026-12-16: the third review ────────────────────────────────────────────
# who a wait names: Green (Feb 3) AND one of Porter Jr. or Mann (Feb 10); it
# named Green alone, a week before the trade works
for day, wait in (("2026-12-20", True), ("2027-02-03", True), ("2027-02-10", False)):
    a, b = team("NOP", 195.119, roster=14), team("OPP", 175.0, roster=13)
    swap(a, b, [TradePlayer("Jalen Green", 36.25, acquired_date="2026-12-03"),
                TradePlayer("Michael Porter Jr.", 40.81, acquired_date="2026-12-11"),
                TradePlayer("Terance Mann", 15.5, acquired_date="2026-12-11")],
         [TradePlayer("Forty-Six Seven", 46.7), TradePlayer("Forty-Seven Three", 47.3)])
    _v3(f"a wait names whoever sets its day, {day}", a, b, date=day,
        vio=["AGGREGATION_WAIT"] if wait else [], legal=not wait)
# ...and the freeze note: Early (Feb 3) and Late A or Late B (Feb 10)
a, b = team("AAA", 180.0, roster=14), team("BBB", 150.0, roster=13)
swap(a, b, [TradePlayer("Early", 15.0, acquired_date="2026-12-03"),
            TradePlayer("Late A", 8.0, acquired_date="2026-12-11"),
            TradePlayer("Late B", 8.0, acquired_date="2026-12-11")],
     [TradePlayer("Twenty-Two Five", 22.5), TradePlayer("Eight", 8.0)])
_v3("the freeze note names whoever sets its day", a, b, has=["HARDCAP_APRON1_FREEZE"])
# the $250K cushion per matched group, the frozen kept apart
for day in ("2026-12-20", "2027-02-10"):
    a, b = team("NOP", 195.119, roster=14), team("LAL", 200.911, roster=14)
    swap(a, b, [TradePlayer("Michael Porter Jr.", 40.81, acquired_date="2026-12-11"),
                TradePlayer("Herbert Jones", 14.9)],
         [TradePlayer("Austin Reaves", 41.24), TradePlayer("Fourteen Six", 14.6)])
    _v3(f"the cushion with Porter Jr. frozen, {day}", a, b, date=day, has=["HARDCAP_APRON1"], legal=True)
a, b = team("AAA", 180.0, roster=14), team("BBB", 150.0, roster=14)
swap(a, b, [TradePlayer("Ten A", 10.0), TradePlayer("Ten B", 10.0)],
     [TradePlayer("Ten Two A", 10.2), TradePlayer("Ten Two B", 10.2)])
_v3("two inside their own cushions", a, b, has=["HARDCAP_APRON1"], legal=True)
# MIN_AGGREGATION: a sign-and-trade is one of the three; the window's edges,
# both inclusive; a team finishing under the cap; a two-way is no contract here
a, b = team("AAA", 180.0, roster=15), team("BBB", 150.0, roster=13)
swap(a, b, [snt_player("Signed Here", 10.0, prior=9.0),
            TradePlayer("Min A", 2.3, signed_via="min"), TradePlayer("Min B", 2.3, signed_via="min")],
     [TradePlayer("Twenty", 20.0)])
_v3("a sign-and-trade is one of the three", a, b, date=JULY, vio=["MIN_AGGREGATION"])
for day, refused in (("2026-12-14", True), ("2026-12-15", False), ("2027-02-11", False),
                     ("2027-02-12", True)):
    _v3(f"two minimums in three for one, {day}", *_stuffed(2, day), date=day,
        vio=["MIN_AGGREGATION"] if refused else [], lacks_vio=[] if refused else ["MIN_AGGREGATION"])
a, b = _stuffed(2, JULY)
a.payroll = 120.0
_v3("two minimums from a team finishing under the cap", a, b, date=JULY, lacks_vio=["MIN_AGGREGATION"])
a, b = team("AAA", 180.0, roster=15), team("BBB", 150.0, roster=13)
swap(a, b, [TradePlayer("Min A", 2.3, signed_via="min"), TradePlayer("Min B", 2.3, signed_via="min"),
            TradePlayer("Two-Way", 0.0, two_way=True)], [TradePlayer("Six", 6.0)])
_v3("two minimums and a two-way for one", a, b, date=JULY, lacks_vio=["MIN_AGGREGATION"])
# Charlotte's two pools, each spent apart: $2.11M sent, $4.50M received
for label, cin, cout, vio_ in (("receives $3.90M", 3.9, 0.0, []), ("receives $4.00M", 4.0, 0.0, ["CASH_RECEIVE_LIMIT"]),
                               ("sends $6.00M", 0.0, 6.0, []), ("sends $6.40M", 0.0, 6.4, ["CASH_LIMIT"])):
    a = team("CHA", 150.0, roster=14, cash_sent_ytd=2.11, cash_received_ytd=4.5)
    b = team("BBB", 150.0, roster=14)
    a.cash_in, b.cash_out, a.cash_out, b.cash_in = cin, cin, cout, cout
    swap(a, b, [TradePlayer("Mover", 5.0)], [TradePlayer("Back", 5.0)])
    _v3(f"Charlotte {label}", a, b, vio=vio_,
        lacks_vio=[c for c in ("CASH_LIMIT", "CASH_RECEIVE_LIMIT") if c not in vio_])

# ── 2026-12-16: the fix check ───────────────────────────────────────────────
# who a wait names on its release day: Porter Jr., needed alone, and not
# Mann, freed the same day, who takes his own $15.0M back
for day in ("2026-12-20", "2027-02-03"):
    a, b = team("NOP", 195.0, roster=14), team("LAL", 205.0, roster=14)
    swap(a, b, [TradePlayer("Michael Porter Jr.", 40.81, acquired_date="2026-12-11"),
                TradePlayer("Herbert Jones", 14.9),
                TradePlayer("Terance Mann", 15.5, acquired_date="2026-12-11")],
         [TradePlayer("Big Salary", 55.0), TradePlayer("Fifteen", 15.0)])
    _v3(f"Porter Jr. alone sets the day, {day}", a, b, date=day, vio=["AGGREGATION_WAIT"])
# ...of those freed that day, only those whose release alone does it: Early
# (Feb 3) with A or B (Feb 10); C takes his own $2.4M back
for day in ("2026-12-20", "2027-02-03"):
    a, b = team("AAA", 200.0, roster=14), team("BBB", 150.0, roster=13)
    swap(a, b, [TradePlayer("Early", 30.0, acquired_date="2026-12-03"),
                TradePlayer("A", 10.0, acquired_date="2026-12-11"),
                TradePlayer("B", 10.0, acquired_date="2026-12-11"),
                TradePlayer("C", 2.0, acquired_date="2026-12-11")],
         [TradePlayer("Forty-Five", 45.0), TradePlayer("Two-Four", 2.4)])
    _v3(f"one freed that day who does nothing alone, {day}", a, b, date=day, vio=["AGGREGATION_WAIT"])
# ...and all of them when none does it alone (any two of three with O)
a, b = team("AAA", 180.0, roster=14), team("BBB", 150.0, roster=12)
swap(a, b, [TradePlayer("A", 3.0, acquired_date="2026-12-11"), TradePlayer("B", 3.0, acquired_date="2026-12-11"),
            TradePlayer("C", 3.0, acquired_date="2026-12-11"), TradePlayer("O", 1.0)],
     [TradePlayer("Nine", 9.0)])
_v3("any two of three freed that day", a, b, vio=["AGGREGATION_WAIT"])
# MIN_AGGREGATION: an arrival into an exception is not matched; a two-way
# coming back is no player taken back; three for three is not fewer
a, b = team("AAA", 180.0, roster=15), team("BBB", 150.0, roster=13)
a.tpes = [TradeException(13.0, "Exc", prior_season=False)]
swap(a, b, [TradePlayer("Ten", 10.0), TradePlayer("Min A", 2.3, signed_via="min"),
            TradePlayer("Min B", 2.3, signed_via="min")], [TradePlayer("Twelve", 12.0, via_tpe=True)])
_v3("two minimums for one into an exception", a, b, date=JULY, lacks_vio=["MIN_AGGREGATION"])
a, b = team("AAA", 180.0, roster=15), team("BBB", 150.0, roster=13, two_way_size=1)
swap(a, b, [TradePlayer("Ten", 10.0), TradePlayer("Min A", 2.3, signed_via="min"),
            TradePlayer("Min B", 2.3, signed_via="min")],
     [TradePlayer("Seven A", 7.0), TradePlayer("Seven B", 7.0), TradePlayer("Two-Way", 0.0, two_way=True)])
_v3("two minimums for two and a two-way", a, b, date=JULY, vio=["MIN_AGGREGATION"])
a, b = team("AAA", 180.0, roster=15), team("BBB", 150.0, roster=13)
swap(a, b, [TradePlayer("Ten", 10.0), TradePlayer("Min A", 2.3, signed_via="min"),
            TradePlayer("Min B", 2.3, signed_via="min")],
     [TradePlayer("Five A", 5.0), TradePlayer("Five B", 5.0), TradePlayer("Five C", 5.0)])
_v3("two minimums in three for three", a, b, date=JULY, lacks_vio=["MIN_AGGREGATION"])

# ── 2026-12-16: the final check ─────────────────────────────────────────────
# when no one freed that day does it alone, those in some set of them that
# does it with no one to spare: D at $4.0M takes $8.0M alone and is not
# named; at $2.0M taking $2.4M he is one of any two of four
for d_sal, back in ((4.0, 8.0), (2.0, 2.4)):
    a, b = team("AAA", 180.0, roster=14), team("BBB", 150.0, roster=12)
    swap(a, b, [TradePlayer("A", 3.0, acquired_date="2026-12-11"), TradePlayer("B", 3.0, acquired_date="2026-12-11"),
                TradePlayer("C", 3.0, acquired_date="2026-12-11"), TradePlayer("D", d_sal, acquired_date="2026-12-11"),
                TradePlayer("O", 1.0)],
         [TradePlayer("Nine", 9.0), TradePlayer("Back", back)])
    _v3(f"those some release needs, D at {d_sal}", a, b, vio=["AGGREGATION_WAIT"])
# a payroll that lands on a line, summed a hair over it, is not above it: the
# first apron, the second, and the cap plus the room buffer
for payroll, outs, ins, unwanted in ((204.595, [6.38, 7.83, 8.64], [13.25, 14.02], "MATCH_APRON"),
                                     (221.776, [11.47, 3.26], [14.64], "APRON2_AGGREGATION"),
                                     (148.491, [9.11], [18.85, 6.98], "HARDCAP_APRON1")):
    a, b = team("AAA", payroll, roster=14), team("BBB", 150.0, roster=13)
    swap(a, b, [TradePlayer(f"Out {i + 1}", x) for i, x in enumerate(outs)],
         [TradePlayer(f"In {i + 1}", x) for i, x in enumerate(ins)])
    vec = V(f"follow-ups: on the line, {unwanted}", a, b, date="2026-12-20")
    assert vec["legal"] and unwanted not in vec["violation_codes"] + vec["note_codes"], vec
    vectors.append(vec)

# ── 2026-12-21: an extension over the extend-and-trade limits (spec 7.7(c)) ──
# Barrett: "fix saddiq". Six calendar months from the day it is signed, with
# no Dec 15 floor, and a day the month lacks is its last (Aug 31 + 6 = Feb 28).
# Saddiq Bey's own dates first: extended 2026-09-17, tradeable 2027-03-17.
for label, signed, via, day, want in (
        ("Bey waits six months", "2026-09-17", "extension", "2026-12-21", False),
        ("the day before", "2026-07-08", "extension", "2027-01-07", False),
        ("the day itself", "2026-07-08", "extension", "2027-01-08", True),
        ("no Dec 15 floor", "2026-05-20", "extension", "2026-11-25", True),
        ("a free agent signed that day waits for Dec 15", "2026-05-20", "standard", "2026-11-25", False),
        ("a day the month lacks", "2026-08-31", "extension", "2027-02-10", False)):
    a, b = team("AAA", 180.0, roster=14), team("BBB", 150.0, roster=14)
    swap(a, b, [TradePlayer("Extended", 10.0, signed_date=signed, signed_via=via)],
         [TradePlayer("Back", 10.0)])
    vec = V(f"extension: {label}", a, b, date=day)
    assert vec["legal"] is want and vec["violation_codes"] == ([] if want else ["RECENTLY_SIGNED"]), vec
    vectors.append(vec)

# ── 2026-12-24: a player no trade may send (spec 7.9) ──────────────────────
# Barrett: "fix all of those". The NBA's 2026-12-19 ruling bars Milwaukee from
# trading Gary Trent Jr.'s amended contract, and he is on the Jan 15 list too:
# both engines read "cannot be traded until 2027-01-15" and then let him go.
# A refusal on every day, with no signing wait beside it; another player's
# own wait in the same trade is still told; the same card without the ruling
# is the control. tests/test_trade_vectors_js.py compares the sentence.
TRENT_CITE = "NBA ruling, Dec 19, 2026 (salary-cap circumvention)"


def _trent(ruled=True):
    return TradePlayer("Gary Trent Jr.", 15.2, signed_date="2026-07-01",
                       signed_via="bird_resign", raise_pct=31.4,
                       untradeable=TRENT_CITE if ruled else "")


for label, day, ruled, want in (
        ("before Jan 15", "2026-12-24", True, ["UNTRADEABLE"]),
        ("from Jan 15", "2027-01-15", True, ["UNTRADEABLE"]),
        ("after the season", "2027-04-20", True, ["UNTRADEABLE"]),
        ("control, no ruling, before Jan 15", "2026-12-24", False, ["RECENTLY_SIGNED"]),
        ("control, no ruling, from Jan 15", "2027-01-15", False, [])):
    a, b = team("MIL", 180.0, roster=14), team("BBB", 150.0, roster=14)
    swap(a, b, [_trent(ruled)], [TradePlayer("Back", 15.0)])
    vec = V(f"untradeable: {label}", a, b, date=day)
    assert vec["violation_codes"] == want, (label, vec)
    vectors.append(vec)
a, b = team("MIL", 180.0, roster=13), team("BBB", 150.0, roster=14)
swap(a, b, [_trent(), TradePlayer("Signed In July", 5.0, signed_date="2026-07-10")],
     [TradePlayer("Back", 20.0)])
vec = V("untradeable: another player's own wait is still told", a, b, date="2026-12-10")
assert vec["violation_codes"] == ["RECENTLY_SIGNED", "UNTRADEABLE"], vec
vectors.append(vec)

out = ROOT / "cache" / "trade_vectors.json"
out.write_text(json.dumps(vectors, separators=(",", ":")))
print(f"wrote {out.name}: {len(vectors)} vectors, "
      f"{sum(1 for v in vectors if not v['legal'])} illegal cases")
