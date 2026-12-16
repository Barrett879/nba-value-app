"""Cash in trades: two separate annual limits (CBA Art. VII 8(a)).

A team may send up to the limit AND receive up to the limit in a league year;
the two pools are independent. Until 2026-12-15 the Trade Machine started
every team at $0 sent, and nothing checked what a team received at all.
data/trade_cash_2026_27.csv now carries each team's season so far, kept by
hand from Hoops Rumors' tracker.
"""
import csv
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from trade_rules import CBAConfig, Trade, TradePlayer, TradeTeam, validate  # noqa: E402

CASH = ROOT / "data" / "trade_cash_2026_27.csv"
CFG = CBAConfig.load("2026-27")
CODES = set("ATL BKN BOS CHA CHI CLE DAL DEN DET GSW HOU IND LAC LAL MEM MIA MIL "
            "MIN NOP NYK OKC ORL PHI PHX POR SAC SAS TOR UTA WAS".split())


def _rows():
    with CASH.open(encoding="utf-8") as f:
        return list(csv.DictReader(x for x in f if not x.lstrip().startswith("#")))


def test_every_team_is_listed_once():
    teams = [r["team"] for r in _rows()]
    assert sorted(teams) == sorted(CODES), sorted(set(CODES) ^ set(teams))


def test_every_dollar_sent_was_received():
    """Within one league year every dollar one team sends, another receives:
    the two columns must total the same, or a deal is half-recorded."""
    rows = _rows()
    sent = round(sum(float(r["sent_M"]) for r in rows), 6)
    got = round(sum(float(r["received_M"]) for r in rows), 6)
    assert sent == got == 18.91, (sent, got)


def test_no_team_is_past_either_limit_already():
    for r in _rows():
        for col in ("sent_M", "received_M"):
            assert 0 <= float(r[col]) <= CFG.cash_annual_limit + 1e-9, (r["team"], col, r[col])


def test_a_team_with_money_names_its_deals():
    for r in _rows():
        moved = float(r["sent_M"]) > 0 or float(r["received_M"]) > 0
        assert bool((r.get("deals") or "").strip()) == moved, r["team"]


def test_the_file_says_when_it_was_checked():
    head = [ln for ln in CASH.read_text(encoding="utf-8").splitlines() if ln.startswith("#")]
    assert any(re.search(r"verified_as_of: \d{4}-\d{2}-\d{2}", ln) for ln in head)


def _trade(sent_ytd=0.0, received_ytd=0.0, cash=2.0):
    a = TradeTeam("AAA", payroll=150.0, roster_size=14, cash_sent_ytd=sent_ytd)
    b = TradeTeam("BBB", payroll=150.0, roster_size=14, cash_received_ytd=received_ytd)
    p = TradePlayer("Mover", 5.0)
    a.out_players, b.in_players = [p], [p]
    a.cash_out = b.cash_in = cash
    return Trade(teams=[a, b], trade_date="2026-12-20")


def _codes(trade):
    return [(v.code, v.team) for v in validate(trade, CFG).violations]


def test_the_receiving_limit_is_checked_on_its_own():
    # BBB has received $7.0M: $2.0M more is past $8.495M, though AAA has sent none
    assert ("CASH_RECEIVE_LIMIT", "BBB") in _codes(_trade(received_ytd=7.0))
    res = validate(_trade(received_ytd=7.0), CFG)
    msg = next(v.message for v in res.violations if v.code == "CASH_RECEIVE_LIMIT")
    assert msg == ("BBB would exceed the $8.495M annual limit on cash received in trades "
                   "($7.00M already received + $2.00M here).")
    # within it, and the sending side's own history does not count against BBB
    assert _codes(_trade(received_ytd=6.4)) == []
    assert _codes(_trade(sent_ytd=0.0, received_ytd=0.0, cash=8.495)) == []


def test_the_sending_limit_reads_the_season_so_far():
    # Cleveland's real position: $7.35M already sent, $1.145M left
    assert ("CASH_LIMIT", "AAA") in _codes(_trade(sent_ytd=7.35, cash=1.5))
    assert _codes(_trade(sent_ytd=7.35, cash=1.0)) == []
    res = validate(_trade(sent_ytd=7.35, cash=1.5), CFG)
    msg = next(v.message for v in res.violations if v.code == "CASH_LIMIT")
    assert msg == ("AAA would exceed the $8.495M annual limit on cash sent in trades "
                   "($7.35M already sent + $1.50M here).")


def test_one_team_with_both_pools_spends_each_apart():
    """Review, 2026-12-16: every test gave a team one side of history, so one
    combined limit passed them all. Charlotte really has both ($2.11M sent,
    $4.50M received): it may still receive $3.995M and send $6.385M."""
    def cha(cash_in=0.0, cash_out=0.0):
        cha = TradeTeam("CHA", payroll=150.0, roster_size=14, cash_sent_ytd=2.11, cash_received_ytd=4.5)
        other = TradeTeam("BBB", payroll=150.0, roster_size=14)
        p, q = TradePlayer("Mover", 5.0), TradePlayer("Back", 5.0)
        cha.out_players, other.in_players = [p], [p]
        other.out_players, cha.in_players = [q], [q]
        cha.cash_in, other.cash_out = cash_in, cash_in
        cha.cash_out, other.cash_in = cash_out, cash_out
        return [(v.code, v.team) for v in validate(Trade(teams=[cha, other], trade_date="2026-12-20"), CFG).violations]
    assert cha(cash_in=3.9) == [] and cha(cash_in=4.0) == [("CASH_RECEIVE_LIMIT", "CHA")]
    assert cha(cash_out=6.0) == [] and cha(cash_out=6.4) == [("CASH_LIMIT", "CHA")]
