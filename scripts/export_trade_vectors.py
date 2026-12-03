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

out = ROOT / "cache" / "trade_vectors.json"
out.write_text(json.dumps(vectors, separators=(",", ":")))
print(f"wrote {out.name}: {len(vectors)} vectors, "
      f"{sum(1 for v in vectors if not v['legal'])} illegal cases")
