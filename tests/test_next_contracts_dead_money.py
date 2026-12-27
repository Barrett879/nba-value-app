"""A stretched waiver is ONE row, so the aggregate guard cannot see it.

Written 2026-11-29. Basketball Reference's /contracts/players.html lists a
player once per team that still owes him money, and `bref_league` already
refused any player appearing on TWO teams, because the year columns there carry
a league-wide SUM. That guard is correct and it is not this bug.

A team that waived and STRETCHED a player, and whose player then signed
elsewhere for nothing next season, appears on exactly ONE row. `len(rows) > 1`
never fires, the figure is real to the dollar, and nothing in the row says the
club quoting it no longer employs him. Every such row was written as "active".

That is a MISLABEL, not a missing filter: scripts/build_next_contracts.py's
main() has always dropped dead money with

    if kind != "active":
        continue                      # dead money and cap holds owe nothing

and that line worked for as long as Spotrac was the source, because Spotrac
publishes its Dead Money table separately and team_money() labels it "other".
Basketball Reference has no such table, so when it became the live source on
2026-11-18 the filter had nothing left to fire on. Seven annuities were served
as player pay for the next eleven days and thirteen revisions, r45 to r57:

    Cole Anthony    MEM  $3,700,000     Cam Whitmore    CLE  $1,819,437
    Nassir Little   PHX  $3,107,143     Vasilije Micic  MIL    $666,667
    JaVale McGee    DAL  $2,208,856     Didi Louzada    POR    $268,032
    John Konchar    MIN  $2,055,000

every one of them matching data/dead_money_2026_27.csv to the dollar. Only
Whitmore is on the board, so only he reached a reader: team_payroll sums this
artifact into the team that ROSTERS a player, which charged Denver $1,819,437
of Cleveland's money, and fmt_next_contract rendered it "$1.8M TO" -- a team
option on a contract that no longer exists.

WHAT THESE TESTS PIN, and the second is the one that keeps the fix honest:

  THAT THE SEVEN ARE CAUGHT, against the real committed books, so the rule is
  tested on the data it was written for rather than on a fixture that agrees
  with it by construction.

  THAT REAL MONEY IS NEVER DELETED. The failure mode of a too-eager rule is
  far worse than the bug: a dropped contract renders as the gray UFA sentinel,
  which the legend defines as "free agent", for a player who is paid. So the
  team must disagree with the EMPLOYER before anything is dropped, a figure-less
  row is never classified at all, and a player his quoting team re-signed is
  reported for a human instead of resolved here.
"""
from __future__ import annotations
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

BN_SPEC = importlib.util.spec_from_file_location(
    "build_next_contracts", ROOT / "scripts" / "build_next_contracts.py")


def _bn():
    """build_next_contracts, imported fresh (it is monkeypatched per test)."""
    mod = importlib.util.module_from_spec(BN_SPEC)
    sys.modules["build_next_contracts"] = mod
    BN_SPEC.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def bn():
    return _bn()


BASE = {"type": "guaranteed", "flag": None, "guaranteed": "", "years": {}}

# (display, the team Basketball Reference quotes, the 2027-28 figure).
# Lifted from the live page on 2026-11-29, not invented.
SEVEN = [("Cole Anthony", "MEM", 3_700_000.0),
         ("Nassir Little", "PHO", 3_107_143.0),
         ("JaVale McGee", "DAL", 2_208_856.0),
         ("John Konchar", "MIN", 2_055_000.0),
         ("Cam Whitmore", "CLE", 1_819_437.0),
         ("Vasilije Micic", "MIL", 666_667.0),
         ("Didi Louzada", "POR", 268_032.0)]


def _rows(items):
    """{normalized key: [one row]} shaped like bref_next_money.league_money."""
    from utils import normalize
    return {normalize(d): [{"display": d, "team": t, "salary": s, **BASE}]
            for d, t, s in items}


# ── the books these tests stand on ───────────────────────────────────────────

def test_the_books_are_not_empty_so_these_tests_can_fail(bn):
    """The control for every test below. If dead_money or master_roster parsed
    to nothing, "no dead row was found" would pass for the wrong reason."""
    charges, roster = bn.dead_money_charges(), bn.employers()
    assert len(charges) >= 30, f"only {len(charges)} dead-money pairs"
    assert len(roster) >= 400, f"only {len(roster)} employed players"


def test_the_dead_money_path_is_derived_from_the_current_season(bn):
    """Hardcoded "2026_27" would survive the rollover looking correct while
    describing LAST season's waivers, and an unmatched row does not raise --
    it just lets every stretched annuity back into the pay column."""
    import utils
    assert utils.SEASONS[0].replace("-", "_") in bn.DEAD.name
    assert "dead_money" in bn.DEAD.name


def test_employers_reads_kind_not_the_team_column(bn):
    """master_roster records where a FREE AGENT last played in its TEAM field.

    Reading that column as an employer puts Cole Anthony on Milwaukee and John
    Konchar on New York when neither club employs either man -- and because the
    rule below only drops a row when the quoting team is NOT the employer, that
    misreading would have KEPT both men's dead money as pay."""
    roster = bn.employers()
    assert roster.get("cole anthony") is None
    assert roster.get("john konchar") is None
    # and a two-way IS a job, which is how Whitmore has an employer at all
    assert roster.get("cam whitmore") == "DEN"


# ── that the seven are caught ────────────────────────────────────────────────

def test_all_seven_stretched_waivers_are_dropped(bn, monkeypatch, capsys):
    monkeypatch.setattr(bn.bref_next_money, "league_money", lambda label: _rows(
        SEVEN + [("Real Contract Guy", "BOS", 20_000_000.0)]))
    league, types = bn.bref_league()
    active = {k for k, v in league.items() if v[0] == "active"}
    assert active == {"real contract guy"}, (
        f"these should not be priced as pay: {sorted(active - {'real contract guy'})}")
    for d, _, _ in SEVEN:
        from utils import normalize
        assert league[normalize(d)][0] == "dead", f"{d} was not labelled dead"
        assert normalize(d) not in types, (
            f"{d} kept an option type, which is what rendered Whitmore '$1.8M TO'")


def test_the_report_names_every_player_it_drops(bn, monkeypatch, capsys):
    """A silent drop is the same hazard as the silent keep it replaces: if this
    rule ever deletes a real contract, the only way anyone finds out is by
    reading who it took."""
    monkeypatch.setattr(bn.bref_next_money, "league_money",
                        lambda label: _rows(SEVEN))
    bn.bref_league()
    out = capsys.readouterr().out
    assert "DEAD MONEY" in out
    for d, team, _ in SEVEN:
        assert d in out, f"{d} was dropped without being named"
    assert "DEN" in out, "Whitmore's real employer is not in the report"


def test_whitmore_specifically_is_not_charged_to_denver(bn, monkeypatch):
    """The one of the seven who reached a reader. He is a DEN two-way; the
    $1,819,437 is Cleveland's stretch, running 2026-27 through 2028-29."""
    monkeypatch.setattr(bn.bref_next_money, "league_money", lambda label: {
        "cam whitmore": [{"display": "Cam Whitmore", "team": "CLE",
                          "salary": 1_819_437.0, **BASE}]})
    league, _ = bn.bref_league()
    assert league["cam whitmore"][0] == "dead"


# ── that real money is never deleted ─────────────────────────────────────────

def test_a_player_his_quoting_team_employs_is_kept(bn):
    """Waived, stretched, then RE-SIGNED by the same club. The figure may be a
    genuine new deal and nothing here can tell, so it stays pay and is
    reported. Dropping it would print the UFA sentinel for a paid player."""
    charges = {("someone", "BOS"): 5.0}
    roster = {"someone": "BOS"}
    assert bn.classify_row("someone", "BOS", charges, roster)[0] == "resigned"


def test_a_team_that_never_waived_him_is_untouched(bn):
    charges = {("someone", "BOS"): 5.0}
    assert bn.classify_row("someone", "LAL", charges, {})[0] == "active"
    assert bn.classify_row("someone else", "BOS", charges, {})[0] == "active"


def test_a_row_with_no_figure_is_never_classified(bn, monkeypatch, capsys):
    """A row with no 2027-28 cell has no money to misattribute, so it needs no
    verdict -- and calling one "dead" takes it out of the `no_money`
    diagnostic, which exists to show a player the CSV expects money for and
    the source does not. Classifying every row dropped 22 against the 7 that
    actually reach the column, emptying that report of 15 real entries."""
    monkeypatch.setattr(bn.bref_next_money, "league_money", lambda label: {
        "dalton knecht": [{"display": "Dalton Knecht", "team": "LAL",
                           "salary": None, **BASE}]})
    league, _ = bn.bref_league()
    assert league["dalton knecht"][0] == "active", (
        "a figure-less row was classified as dead money, which loses it from "
        "the no_money report; Knecht is in dead_money and has no 2027-28 cell")
    assert "Dalton Knecht" not in capsys.readouterr().out


def _tmp_dead(bn, monkeypatch, tmp_path, body: str):
    """Point bn.DEAD at a one-row ledger. The real file cannot exercise these:
    it spells every team in this repo's dialect and every suffix the same way
    Basketball Reference does, so the two defences below are invisible against
    it -- which is exactly how a test that looked like it covered them passed
    with both of them deleted."""
    fp = tmp_path / "dead.csv"
    fp.write_text("# a comment preamble, as the real file has\n"
                  "asof,team,player,amount_M,status,notes\n" + body)
    monkeypatch.setattr(bn, "DEAD", fp)
    return bn.dead_money_charges()


def test_charges_resolve_a_basketball_reference_team_code(bn, monkeypatch, tmp_path):
    """A hand-added ledger row may well be spelled the way the SOURCE spells
    it -- the notes column of the real file cites /contracts/<TEAM>.html pages
    throughout, so copying PHO, CHO or BRK out of one is the obvious mistake.
    Unresolved, that row matches nothing and the annuity stays in the pay
    column with no complaint."""
    charges = _tmp_dead(bn, monkeypatch, tmp_path,
                        "2026-09-04,PHO,Nassir Little,3.107,waived,\n")
    assert ("nassir little", "PHX") in charges, (
        f"a PHO row did not land under PHX; keys were {sorted(charges)}")


def test_charges_expand_the_ledger_spelling(bn, monkeypatch, tmp_path):
    """Written under every utils.name_keys variant, so a ledger that spells a
    suffix and a source that does not still meet."""
    charges = _tmp_dead(bn, monkeypatch, tmp_path,
                        "2026-09-04,MIL,Bobby Portis Jr.,1.0,waived,\n")
    assert ("bobby portis", "MIL") in charges
    assert ("bobby portis jr.", "MIL") in charges


def test_classify_row_expands_the_sources_spelling(bn):
    """The OTHER direction, and the one only classify_row can cover: the ledger
    spells him plainly and the page adds the suffix. name_keys("bobby portis")
    cannot produce "bobby portis jr.", so the write-side expansion above is
    no help here and the lookup has to do its own."""
    charges = {("bobby portis", "MIL"): 1.0}          # the exact key, unexpanded
    assert bn.classify_row("bobby portis jr.", "MIL", charges, {})[0] == "dead"
    assert bn.classify_row("bobby portis", "MIL", charges, {})[0] == "dead"


def test_a_raw_bbref_team_code_on_the_row_is_resolved_too(bn, monkeypatch):
    """The resolution that is load-bearing TODAY, and it is on the row, not on
    the ledger: Nassir Little's real row arrives as 'PHO' against a ledger that
    says 'PHX'. Driven through bref_league, because that is where the row's
    code is resolved."""
    monkeypatch.setattr(bn.bref_next_money, "league_money", lambda label: {
        "nassir little": [{"display": "Nassir Little", "team": "PHO",
                           "salary": 3_107_143.0, **BASE}]})
    league, _ = bn.bref_league()
    assert league["nassir little"][0] == "dead", (
        "a 'PHO' row was not matched against the ledger's 'PHX', so every "
        "Net, Hornet and Sun's dead money would stay priced as pay")


# ── that it refuses rather than degrading quietly ────────────────────────────

def _spy(bn, monkeypatch):
    """Record whether the page was fetched, rather than raising to signal it.

    An earlier version raised from here, and bref_league's own broad
    `except Exception` swallowed it and returned None -- which is what the test
    asserted, so it passed on a build that had fetched the page and dropped
    the refusal entirely. A returned value cannot be mistaken for a refusal
    the way a None can."""
    seen = []

    def _fake(label):
        seen.append(label)
        return {}
    monkeypatch.setattr(bn.bref_next_money, "league_money", _fake)
    return seen


def test_it_refuses_the_source_when_the_ledger_is_missing(bn, monkeypatch, capsys):
    """Without the books a stretch is indistinguishable from a contract here.

    Refusing drops to the committed artifact -- stale but correct -- which is
    what this file prefers everywhere else. Serving $7.6M of other teams' dead
    money as player pay is not the safer degradation. It refuses BEFORE the
    request, so a missing book costs no page view either."""
    seen = _spy(bn, monkeypatch)
    monkeypatch.setattr(bn, "DEAD", ROOT / "data" / "no_such_dead_money.csv")
    assert bn.bref_league() is None, (
        "an empty league is not a refusal: scrape_league tests `if got:` on a "
        "2-tuple, which is truthy even when both halves are empty, so main() "
        "would accept a league of nobody")
    assert not seen, "the page was fetched before the books were read"
    out = capsys.readouterr().out
    assert "REFUSING" in out and "classify_row" in out


def test_it_refuses_when_the_roster_book_is_missing(bn, monkeypatch, capsys):
    seen = _spy(bn, monkeypatch)
    monkeypatch.setattr(bn, "ROSTER", ROOT / "data" / "no_such_roster.csv")
    assert bn.bref_league() is None
    assert not seen, "the page was fetched before the books were read"
    assert "REFUSING" in capsys.readouterr().out


def test_it_refuses_when_a_book_parses_to_nothing(bn, monkeypatch, capsys, tmp_path):
    """A present-but-empty file is the quieter failure of the two: nothing
    raises, so only a count can catch it. A ledger that parsed to zero rows
    would classify every annuity as pay."""
    seen = _spy(bn, monkeypatch)
    fp = tmp_path / "dead.csv"
    fp.write_text("# every row commented out\nasof,team,player,amount_M,status,notes\n")
    monkeypatch.setattr(bn, "DEAD", fp)
    assert bn.bref_league() is None
    assert not seen
    assert "REFUSING" in capsys.readouterr().out


def test_the_aggregate_guard_still_fires_independently(bn, monkeypatch):
    """The two rules are separate and both must hold. A multi-team row carries
    a league-wide SUM and is dropped WITHOUT being written to the league map at
    all, which is different from the dead-money verdict below it."""
    monkeypatch.setattr(bn.bref_next_money, "league_money", lambda label: {
        "split guy": [{"display": "Split Guy", "team": "MIL",
                       "salary": 36_620_603.0, **BASE},
                      {"display": "Split Guy", "team": "POR",
                       "salary": 36_620_603.0, **BASE}]})
    league, _ = bn.bref_league()
    assert "split guy" not in league


# ── the homepage hub's contract-end map (2026-12-27) ─────────────────────────
# Basketball Reference kept listing Gary Trent Jr.'s terminated MIL deal to
# 2029-30 after Portland signed him, so the hub called him signed through it
# while the free-agent board listed him as a 2027 UFA. The hub builder now
# drops such rows with the same rule (dead_money_contract_rows).

def test_the_contract_end_map_loses_a_terminated_teams_row(bn):
    entries = {"gone": {"current_team": "MIL", "end_season": "2029-30"},
               "kept by his team": {"current_team": "BOS", "end_season": "2028-29"},
               "never waived": {"current_team": "LAL", "end_season": "2027-28"},
               "brk code": {"current_team": "BRK", "end_season": "2027-28"}}
    charges = {("gone", "MIL"): 15.2, ("kept by his team", "BOS"): 5.0, ("brk code", "BKN"): 2.0}
    roster = {"gone": "POR", "kept by his team": "BOS", "never waived": "LAL", "brk code": "DEN"}
    assert bn.dead_money_contract_rows(entries, charges, roster) == ["gone", "brk code"]


def test_the_real_books_drop_trents_mil_row_and_nothing_on_portland(bn):
    """On the committed ledger and master_roster: MIL carries his $15.2M as
    dead money and POR employs him, so a MIL contract-end row is dead money;
    a POR row would be his contract."""
    assert bn.dead_money_contract_rows({"gary trent jr.": {"current_team": "MIL"}}) == ["gary trent jr."]
    assert bn.dead_money_contract_rows({"gary trent jr.": {"current_team": "POR"}}) == []


def test_the_hub_builder_drops_those_rows_before_it_writes():
    src = (ROOT / "scripts" / "build_player_hub.py").read_text(encoding="utf-8")
    fetch = src.index("contract_end = utils.fetch_contract_end_years()")
    drop = src.index("dead_money_contract_rows(contract_end)")
    pop = src.index("contract_end.pop(_k, None)")
    write = src.index("def _write(")
    assert fetch < drop < pop < write


def test_the_committed_hub_cache_carries_no_dead_money_row(bn):
    """The committed cache/player_hub_pcv_v2.json (read from the repo by the
    homepage) must already be what the builder writes: no contract-end row a
    team has let go of."""
    import json
    ce = json.loads((ROOT / "cache" / "player_hub_pcv_v2.json").read_text())["contract_end"]
    assert len(ce) > 300
    assert bn.dead_money_contract_rows(ce) == []
