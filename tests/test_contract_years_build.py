"""The contract feed the Trade Machine reads, and the check that it agrees with
the other one.

Written 2026-11-30. data/contract_years_2026_27.csv is what the Trade Machine
and /Rosters render every contract-length chip from. It was built from Spotrac
by scripts/scrape_contract_years.py; Spotrac began answering 403 to this machine
on 2026-11-18, so that builder could not run, and NOTHING ELSE REBUILT IT.
Nothing compared it to anything either. By 2026-11-30:

  * 129 of 404 live rows disagreed with Basketball Reference
  * 30 players had no row at all, James Harden and Jalen Duren among them
  * Stephen Curry read "1", an expiring deal, against three seasons ending
    2028-29 with a player option -- while Rankings, reading the nightly
    next_contracts artifact, showed him $55.7M for 2027-28
  * Kawhi Leonard was still a Clipper, four months after being traded to Toronto

THE MERGE IS THE THING UNDER TEST, not the scrape. Neither source is uniformly
right and these pin which half each one owns:

  SHAPE comes from Basketball Reference. Six contracts were adjudicated against
  ESPN and NBA.com and it won five.
  GUARANTEE DETAIL does not. Its only mark for unguaranteed money is an italic,
  it drops a non-guaranteed tail outright (Isaiah Crawford's four years publish
  as two), and where the two differ on nothing else the flips run 22 N->G
  against 7 G->N on exactly the minimum-salary players whose deals are not
  guaranteed until January.
  TWO-WAY contracts come from master_roster, which lists 71 against the
  source's 1.
  DEAD MONEY is excluded by the same classify_row build_next_contracts uses, so
  one rule covers both builders and they cannot drift apart.
"""
from __future__ import annotations
import csv
import importlib.util
import subprocess
import tempfile
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
PY = "/opt/anaconda3/bin/python3"

SPEC = importlib.util.spec_from_file_location(
    "build_contract_years", ROOT / "scripts" / "build_contract_years.py")


@pytest.fixture(scope="module")
def bcy():
    mod = importlib.util.module_from_spec(SPEC)
    sys.modules["build_contract_years"] = mod
    SPEC.loader.exec_module(mod)
    return mod


def _page(rows, start=2026):
    """A minimal team page in the shape the real one has.

    rows: [(name, [(mark, amount), ...])] where mark is "" | "tm" | "pl" | "em".
    """
    head = "".join(
        f'<th data-stat="y{i}" aria-label="{start + i - 1}-{str(start + i)[-2:]}">x</th>'
        for i in range(1, 7))
    body = []
    for name, cells in rows:
        tds = []
        for i in range(1, 7):
            if i <= len(cells):
                mark, amt = cells[i - 1]
                cls = "right salary-tm" if mark == "tm" else \
                      "right salary-pl" if mark == "pl" else "right"
                txt = f"<em>{amt}</em>" if mark == "em" else amt
                tds.append(f'<td data-stat="y{i}" class="{cls}">{txt}</td>')
            else:
                tds.append(f'<td data-stat="y{i}" class="right iz"></td>')
        body.append(f'<tr><th data-stat="player" csk="{name}">'
                    f'<a href="#">{name}</a></th>{"".join(tds)}</tr>')
    return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>"


# ── the current-season option is history, not a choice ───────────────────────

def test_an_option_on_the_season_being_played_is_guaranteed(bcy):
    """Basketball Reference keeps marking a rookie-scale fourth year as a team
    option after it has been exercised. 81 of 462 rows arrive that way, every
    2023 first-rounder being paid right now among them. Honouring the marker
    put exact agreement with the committed file at 277 of 418 rows; treating it
    as history put it at 331. This is that 54-row difference."""
    html = _page([("Rookie Scale Guy", [("tm", "$10,000,000"), ("", "$12,000,000")])])
    rows = bcy.parse_page("ATL", html)
    assert rows[0]["seasons"] == "2026:G|2027:G", rows[0]
    assert rows[0]["guaranteed_years"] == "2"


def test_a_future_option_is_still_an_option(bcy):
    """The correction above must not swallow the real ones, which is the whole
    point of the field."""
    html = _page([("Future Option Guy", [("", "$10,000,000"), ("pl", "$12,000,000")])])
    rows = bcy.parse_page("ATL", html)
    assert rows[0]["seasons"] == "2026:G|2027:P"
    assert rows[0]["last_year_type"] == "player_option"
    assert rows[0]["guaranteed_years"] == "1"


def test_an_italic_amount_is_not_fully_guaranteed(bcy):
    html = _page([("Camp Guy", [("em", "$2,000,000")])])
    assert bcy.parse_page("ATL", html)[0]["seasons"] == "2026:N"


def test_an_empty_cell_ends_the_contract(bcy):
    html = _page([("Expiring Guy", [("", "$5,000,000")])])
    r = bcy.parse_page("ATL", html)[0]
    assert r["years_left"] == "1" and r["end_season"] == "2026-27"


def test_team_codes_are_resolved_into_this_repos_dialect(bcy):
    """The source answers BRK/CHO/PHO where this repo writes BKN/CHA/PHX."""
    for raw, want in (("BRK", "BKN"), ("CHO", "CHA"), ("PHO", "PHX")):
        html = _page([("Someone", [("", "$5,000,000")])])
        assert bcy.parse_page(raw, html)[0]["team"] == want


# ── shape from the scrape, guarantee detail from the committed file ──────────

def test_a_guarantee_marker_is_not_overwritten_by_the_scrape(bcy):
    """22 N->G flips against 7 the other way, on minimum-salary players whose
    deals are not guaranteed until January, are far more likely to be a missing
    italic than 22 contracts quietly becoming guaranteed."""
    assert bcy.keep_guarantee("2026:N", "2026:G") == "2026:N"
    assert bcy.keep_guarantee("2026:Q|2027:T", "2026:G|2027:T") == "2026:Q|2027:T"


def test_an_option_marker_IS_taken_from_the_scrape(bcy):
    """The half it is good at. Curry's 2028-29 player option exists only there."""
    assert bcy.keep_guarantee("2026:G", "2026:G|2027:G|2028:P") == "2026:G|2027:G|2028:P"
    assert bcy.keep_guarantee("2026:G|2027:G", "2026:G|2027:T") == "2026:G|2027:T"


def test_a_season_only_the_scrape_has_is_taken_whole(bcy):
    assert bcy.keep_guarantee("2026:G", "2026:G|2027:N") == "2026:G|2027:N"


def test_derive_falls_back_rather_than_inventing_a_label(bcy):
    """"Q" is undocumented in this file's own legend and reaches three rows.
    PJ Washington's Q years are called partly_guaranteed, which is finer than
    anything the scrape can spell and not a merge's to discard."""
    y, g, kind, end = bcy._derive("2026:G|2027:Q", "partly_guaranteed")
    assert (y, g, kind, end) == ("2", "1", "partly_guaranteed", "2027-28")


# ── the committed artifact ───────────────────────────────────────────────────

ADJUDICATED = [
    # Settled 2026-11-30 against ESPN and NBA.com, not taken from one source.
    ("Stephen Curry", "GSW", "3", "player_option", "2026:G|2027:G|2028:P"),
    ("Kawhi Leonard", "TOR", "3", "player_option", "2026:G|2027:G|2028:P"),
    ("James Harden", "CLE", "3", "player_option", "2026:G|2027:G|2028:P"),
    ("Jonathan Kuminga", "MIN", "2", "player_option", "2026:G|2027:P"),
    ("Jalen Duren", "DET", "5", "guaranteed", "2026:G|2027:G|2028:G|2029:G|2030:G"),
    ("Dillon Brooks", "PHX", "4", "guaranteed", "2026:G|2027:G|2028:G|2029:G"),
    # hoopsrumors: four years, non-guaranteed. The scrape publishes two.
    ("Isaiah Crawford", "HOU", "4", "team_option", "2026:N|2027:N|2028:N|2029:T"),
    # OKC DECLINED the rookie option on 2026-10-31, so one year is CORRECT here
    # and must not be "fixed" back to two by a rule that distrusts shrinking.
    ("Nikola Topic", "OKC", "1", "guaranteed", "2026:G"),
    # Option sweep 2026-12-09, after Barrett asked why Suggs showed a TO: the
    # source switch to Basketball Reference on 2026-12-01 changed eight option
    # marks, and Hoops Rumors settled each one. BBRef INVENTED Suggs' option
    # ("fully guaranteed, with no options", Fischer and Beede) and DROPPED the
    # next six; it was right on Kobe Sanders, whose old N was wrong.
    ("Jalen Suggs", "ORL", "4", "guaranteed", "2026:G|2027:G|2028:G|2029:G"),
    ("Jordan Walsh", "BOS", "4", "team_option", "2026:G|2027:G|2028:G|2029:T"),
    ("Landry Shamet", "NYK", "4", "player_option", "2026:G|2027:G|2028:N|2029:P"),
    ("Mohamed Diawara", "NYK", "4", "team_option", "2026:G|2027:G|2028:N|2029:T"),
    ("Jay Huff", "IND", "2", "team_option", "2026:Q|2027:T"),
    ("Scotty Pippen Jr.", "MEM", "2", "team_option", "2026:G|2027:T"),
    ("Quinten Post", "MEM", "3", "team_option", "2026:G|2027:N|2028:T"),
    ("Kobe Sanders", "LAC", "4", "team_option", "2026:G|2027:G|2028:N|2029:T"),
    # Barrett 2026-12-22, with Hoops Rumors: Phoenix EXERCISED the 2027-28 team
    # option when he signed three years and $29M from 2028-29. BBRef still marks
    # the cell salary-tm, which listed him on the 2027 free-agent class.
    ("Oso Ighodaro", "PHX", "5", "guaranteed", "2026:G|2027:G|2028:G|2029:G|2030:G"),
]


@pytest.fixture(scope="module")
def committed(bcy):
    return {bcy.normalize(r["player"]): r
            for r in bcy._commented_csv(bcy.CSV) if (r.get("player") or "").strip()}


@pytest.mark.parametrize("name,team,years,kind,seasons", ADJUDICATED,
                         ids=[a[0] for a in ADJUDICATED])
def test_the_committed_file_matches_what_the_sources_say(
        committed, bcy, name, team, years, kind, seasons):
    r = committed.get(bcy.normalize(name))
    assert r is not None, f"{name} has no row at all"
    assert (r["team"], r["years_left"], r["last_year_type"], r["seasons"]) == \
        (team, years, kind, seasons), f"{name}: {r}"


def test_curry_is_not_published_as_an_expiring_contract(committed, bcy):
    """The row this whole round started from. yrsLabel renders years_left,
    guaranteed_years and last_year_type as "2+PO"; it rendered "1"."""
    r = committed[bcy.normalize("Stephen Curry")]
    assert r["years_left"] != "1"
    assert int(r["guaranteed_years"]) == 2 and r["last_year_type"] == "player_option"


def test_every_team_has_contracts(committed, bcy):
    teams = {r["team"] for r in committed.values()}
    missing = set(bcy.bnc.SLUG) - teams
    assert not missing, f"no contracts for {sorted(missing)}"


def test_two_way_rows_come_from_master_roster(committed, bcy):
    """master_roster decides who is on a two-way, not the scrape, which lists
    1 of 71. Cam Christie is the case that forced it: his stale row here was
    the team-option deal his two-way replaced, so his card said "2NG" while the
    engine traded him as a two-way."""
    tw = bcy.two_way_players()
    assert len(tw) > 50, f"only {len(tw)} two-ways found in master_roster"
    for n in tw:
        r = committed.get(n)
        if r is not None:
            assert r["last_year_type"] == "two_way", f"{r['player']} is {r}"


# ── the merge itself, not the file it already produced ──────────────────────
# The first version of this section only read the committed CSV. That file was
# already correct, so deleting the two-way override, the overrides pass or the
# dead-money exclusion changed nothing any test looked at and all three
# mutations survived. These drive the code.

def test_dead_money_never_becomes_a_contract(bcy):
    """The source carries a team's stretched annuity as an ordinary row marked
    as a team option: Cam Whitmore appears on Cleveland at $1,819,437 for three
    seasons, which is the waiver, not a deal. 27 of 462 rows are dead money."""
    charges, roster = bcy.bnc.dead_money_charges(), bcy.bnc.employers()
    rows = bcy.parse_page("CLE", _page([("Cam Whitmore",
                                         [("tm", "$1,819,437")] * 3)]))
    live, dead, dup = bcy.live_rows(rows, charges, roster)
    assert "cam whitmore" not in live, "a stretched waiver was kept as a contract"
    assert [r["player"] for r, _, _ in dead] == ["Cam Whitmore"]


def test_a_live_contract_on_another_team_survives_the_same_sweep(bcy):
    """The control. Bradley Beal is a Phoenix annuity AND a live Clippers
    contract at the same time, so the rule has to drop one and keep the other
    or it is just deleting anyone with dead money."""
    charges, roster = bcy.bnc.dead_money_charges(), bcy.bnc.employers()
    rows = (bcy.parse_page("PHO", _page([("Bradley Beal", [("", "$19,383,010")] * 4)]))
            + bcy.parse_page("LAC", _page([("Bradley Beal", [("", "$6,746,040")])])))
    live, dead, dup = bcy.live_rows(rows, charges, roster)
    assert live["bradley beal"]["team"] == "LAC", live.get("bradley beal")
    assert len(dead) == 1 and dead[0][0]["team"] == "PHX"


def _emp(bcy, **teams):
    """A synthetic employer map (name key -> team), keyed as bnc.employers()."""
    out = {}
    for name, team in teams.items():
        out.update({k: team for k in bcy.utils.name_keys(bcy.normalize(name.replace("_", " ")))})
    return out


def _sal(bcy, **money):
    """A synthetic salary map (name key -> dollars), keyed as employer_salaries()."""
    out = {}
    for name, dollars in money.items():
        out.update({k: float(dollars) for k in bcy.utils.name_keys(bcy.normalize(name.replace("_", " ")))})
    return out


@pytest.fixture
def no_overrides(bcy, tmp_path, monkeypatch):
    """merge() reads data/contract_years_overrides.csv, whose rows set a team.
    Pointed at an empty file so a test about MOVING a player cannot start
    failing the day someone writes an override row for him."""
    ov = tmp_path / "no_overrides.csv"
    ov.write_text("team,player,years_left,guaranteed_years,last_year_type,"
                  "end_season,seasons,source\n", encoding="utf-8")
    monkeypatch.setattr(bcy, "OVERRIDES", ov)
    return ov


def test_a_traded_player_follows_his_employer_before_the_source_posts_it(bcy, no_overrides):
    """Dejounte Murray and Jalen Green were traded for each other on 2026-12-02,
    and the next night's pages still had each man on his OLD team. The Trade
    Machine and /Rosters join this file on (team, player) against a roster
    built from master_roster, so a row left on the old team is a contract chip
    that silently vanishes from both cards. Synthetic roster, synthetic
    overrides, pages dated from bcy.START: nothing here expires when either man
    moves again or when the season flips."""
    y0, y1 = bcy.START, bcy.START + 1
    roster = _emp(bcy, Dejounte_Murray="PHX", Jalen_Green="NOP", Zion_Williamson="NOP")
    salaries = _sal(bcy, Dejounte_Murray=32_790_000, Jalen_Green=36_250_000,
                    Zion_Williamson=42_170_000)
    rows = (bcy.parse_page("NOP", _page([
                ("Dejounte Murray", [("", "$32,785,071"), ("pl", "$30,751,504")]),
                ("Zion Williamson", [("", "$42,166,000"), ("", "$44,900,000")])],
                start=y0))
            + bcy.parse_page("PHO", _page([
                ("Jalen Green", [("", "$36,251,166"), ("pl", "$36,000,000")])],
                start=y0)))
    live, dead, dup = bcy.live_rows(rows, {}, roster, salaries)
    assert live["dejounte murray"]["team"] == "PHX", live["dejounte murray"]
    assert live["dejounte murray"]["bref_team"] == "NOP", "the move is not reported"
    assert live["jalen green"]["team"] == "NOP", live["jalen green"]
    # the contract itself is still the page's: only the team follows the roster
    assert live["dejounte murray"]["seasons"] == f"{y0}:G|{y1}:P", live["dejounte murray"]
    # control: a man whose page IS his employer is untouched and unflagged
    assert live["zion williamson"]["team"] == "NOP"
    assert "bref_team" not in live["zion williamson"]
    assert "unfollowed" not in live["zion williamson"]
    # control: nobody employs him (a free agent's row, or no row), so the page stands
    solo, _, _ = bcy.live_rows(
        bcy.parse_page("NOP", _page([("Jaden Springer", [("", "$2,000,000")])],
                                    start=y0)), {}, {}, {})
    assert solo["jaden springer"]["team"] == "NOP"
    assert "bref_team" not in solo["jaden springer"]
    # without salaries nothing moves: the guard is not optional
    bare, _, _ = bcy.live_rows(rows, {}, roster)
    assert bare["dejounte murray"]["team"] == "NOP", bare["dejounte murray"]
    # and the WRITTEN row carries the employer's team, through the merge
    existing = [{"team": "NOP", "player": "Dejounte Murray", "years_left": "2",
                 "guaranteed_years": "1", "last_year_type": "player_option",
                 "end_season": f"{y1}-{str(y1 + 1)[-2:]}",
                 "seasons": f"{y0}:G|{y1}:P", "spotrac_player": ""}]
    out, rep = bcy.merge({"dejounte murray": live["dejounte murray"]}, existing, {})
    assert [r["team"] for r in out] == ["PHX"], out
    lines = "\n".join(bcy.follow_report({"dejounte murray": live["dejounte murray"]}, out))
    assert "FOLLOWED" in lines and "Dejounte Murray" in lines, lines
    assert "OVERRIDE PINS" not in lines and "NOT FOLLOWED" not in lines, lines


def _notes(entries, commented=True):
    """The payroll-notes table as the real pages ship it: INSIDE an HTML
    comment, one row per player, his newest event first."""
    rows = "".join(
        f'<tr><th scope="row" class="left " data-stat="player"><a href="#">{n}</a></th>'
        f'<td class="left " data-stat="notes"><ul class="bullets">'
        + "".join(f"<li>{e}</li>" for e in events) + "</ul></td></tr>"
        for n, events in entries)
    table = f'<div><table id="payroll-notes"><tbody>{rows}</tbody></table></div>'
    return f"<!--\n{table}\n-->" if commented else table


def test_the_page_says_who_it_no_longer_employs(bcy):
    """leftover_notes reads the commented table, newest event first."""
    html = _page([("Pat Connaughton", [("em", "$3,815,861")])], start=bcy.START) + _notes([
        ("Pat Connaughton", ["Waived October 16, 2026.", "Team option exercised June 29, 2026."]),
        ("Keshon Gilbert", ["Ended November 16, 2026.", "Signed two-way contract July 22, 2026."]),
        ("Klay Thompson", ["Waived and agreed to buyout August 21, 2026."]),
        ("Luguentz Dort", ["Traded from OKC to ATL July 19, 2026."]),
        ("Day'Ron Sharpe", ["2027-28 is a team option."]),
    ])
    gone = bcy.leftover_notes(bcy.BeautifulSoup(html, "html.parser"))
    assert set(gone) == {"pat connaughton", "keshon gilbert", "klay thompson"}, gone
    assert gone["pat connaughton"].startswith("Waived October 16")
    # the same table shipped as plain markup is read too: the guard cannot
    # switch itself off the day the site drops the comment
    plain = bcy.leftover_notes(bcy.BeautifulSoup(
        _notes([("Pat Connaughton", ["Waived October 16, 2026."])], commented=False),
        "html.parser"))
    assert "pat connaughton" in plain
    # and parse_page carries it onto the row it describes
    row = bcy.parse_page("CHO", html)[0]
    assert row["_gone"] == "Waived October 16, 2026.", row


def test_a_waived_players_old_deal_never_follows_him(bcy, no_overrides):
    """The case both pre-push reviews pressed on. The pages keep a WAIVED
    player's old deal on the waiving team with no dead-money charge when
    nothing was owed: Pat Connaughton sat on Charlotte's page at $3,815,861,
    "Waived October 16, 2026", with no row in data/dead_money_2026_27.csv
    because the deal was non-guaranteed. Once he signs elsewhere, a lone row
    off his employer's team is the deal he was CUT from.

    Money cannot catch this for a minimum player: a new multi-year veteran
    minimum is booked at $3.88M, inside any tolerance of $3,815,861. The page's
    own note is what says so."""
    y0 = bcy.START
    roster = _emp(bcy, Pat_Connaughton="MIA")
    page = _page([("Pat Connaughton", [("em", "$3,815,861")])], start=y0)
    noted = page + _notes([("Pat Connaughton", ["Waived October 16, 2026."])])
    for new_deal in (3_880_000, 2_300_000):     # a vet minimum either way
        live, dead, dup = bcy.live_rows(bcy.parse_page("CHO", noted), {}, roster,
                                        _sal(bcy, Pat_Connaughton=new_deal))
        r = live["pat connaughton"]
        assert r["team"] == "CHA", f"an old deal was moved onto the new team's card: {r}"
        assert "bref_team" not in r
        assert r["unfollowed"]["emp"] == "MIA" and r["unfollowed"]["gone"], r
    out, _ = bcy.merge(live, [], {})
    lines = "\n".join(bcy.follow_report(live, out))
    assert "NOT FOLLOWED" in lines and "Waived October 16" in lines, lines
    # with no note the money guard still refuses a figure that is clearly not his
    live, _, _ = bcy.live_rows(bcy.parse_page("CHO", page), {}, roster,
                               _sal(bcy, Pat_Connaughton=1_200_000))
    assert live["pat connaughton"]["team"] == "CHA", live["pat connaughton"]
    # and a TRADED contract whose money moved far (a trade bonus booked before
    # the page shows it) is held back too: no chip is better than a wrong one
    live2, _, _ = bcy.live_rows(
        bcy.parse_page("NOP", _page([("Dejounte Murray", [("", "$32,785,071")])],
                                    start=y0)),
        {}, _emp(bcy, Dejounte_Murray="PHX"), _sal(bcy, Dejounte_Murray=37_700_000))
    assert live2["dejounte murray"]["team"] == "NOP", live2["dejounte murray"]


def test_a_trade_follows_even_when_master_roster_books_incentives(bcy, no_overrides):
    """The second review's other direction: master_roster's cap hit can include
    likely incentives the page leaves out (Keldon Johnson $17,500,000 on the
    page against 18.00 booked). A 2% guard refused that trade and left the new
    team's card without a chip."""
    live, _, _ = bcy.live_rows(
        bcy.parse_page("SAS", _page([("Keldon Johnson", [("", "$17,500,000")])],
                                    start=bcy.START)),
        {}, _emp(bcy, Keldon_Johnson="BOS"), _sal(bcy, Keldon_Johnson=18_000_000))
    assert live["keldon johnson"]["team"] == "BOS", live["keldon johnson"]
    assert live["keldon johnson"]["bref_team"] == "SAS"


def test_same_contract_allows_cap_hit_noise_and_nothing_more(bcy):
    assert bcy.same_contract(32_785_071, 32_790_000)          # Murray
    assert bcy.same_contract(36_251_166, 36_250_000)          # Green
    assert bcy.same_contract(17_500_000, 18_000_000)          # incentives booked
    assert bcy.same_contract(19_992_727, 20_990_000)          # Dillon Brooks, $1M likely
    assert not bcy.same_contract(3_815_861, 2_300_000)        # a leftover vs a new min
    assert not bcy.same_contract(32_785_071, 37_700_000)      # a far-off figure
    assert not bcy.same_contract(None, 2_300_000)
    assert not bcy.same_contract(2_300_000, None)
    # the documented limit: money CANNOT tell two minimums apart, which is why
    # the page's waived note is the first guard
    assert bcy.same_contract(3_815_861, 3_880_000)


def test_an_override_that_pins_an_old_team_is_reported_not_called_a_move(
        bcy, tmp_path, monkeypatch):
    """merge's override pass copies an override row's TEAM, so a hand-verified
    row can put a traded player back on his old team. The report is read off
    the final rows, so it says so instead of claiming the move."""
    y0, y1 = bcy.START, bcy.START + 1
    ov = tmp_path / "ov.csv"
    ov.write_text("team,player,years_left,guaranteed_years,last_year_type,"
                  "end_season,seasons,source\n"
                  f"CHI,Zach Collins,2,1,team_option,{y1}-{str(y1 + 1)[-2:]},"
                  f"{y0}:G|{y1}:T,test\n", encoding="utf-8")
    monkeypatch.setattr(bcy, "OVERRIDES", ov)
    rows = bcy.parse_page("CHI", _page([("Zach Collins", [("", "$8,500,000"),
                                                          ("", "$8,707,317")])],
                                       start=y0))
    live, _, _ = bcy.live_rows(rows, {}, _emp(bcy, Zach_Collins="BOS"),
                               _sal(bcy, Zach_Collins=8_500_000))
    assert live["zach collins"]["team"] == "BOS"
    out, _ = bcy.merge(live, [], {})
    assert [r["team"] for r in out] == ["CHI"], out        # the override wins the row
    lines = "\n".join(bcy.follow_report(live, out))
    assert "OVERRIDE PINS" in lines and "Zach Collins" in lines, lines
    assert "FOLLOWED master_roster" not in lines, lines


def test_master_roster_decides_who_is_on_a_two_way(bcy):
    existing = [{"team": "LAC", "player": "Cam Christie", "years_left": "2",
                 "guaranteed_years": "0", "last_year_type": "team_option",
                 "end_season": "2027-28", "seasons": "2026:N|2027:T",
                 "spotrac_player": ""}]
    out, rep = bcy.merge({}, existing, {bcy.normalize("Cam Christie"): "LAC"})
    assert out[0]["last_year_type"] == "two_way", out[0]
    assert out[0]["seasons"].endswith(":W")
    assert rep["two_way"], "the correction was applied but not reported"


def test_a_hand_verified_override_outranks_the_scrape(bcy, tmp_path, monkeypatch):
    """Isaiah Crawford signed four years; the source publishes two, because the
    last two are non-guaranteed. Without this the Trade Machine loses half a
    contract."""
    ov = tmp_path / "ov.csv"
    ov.write_text("team,player,years_left,guaranteed_years,last_year_type,"
                  "end_season,seasons,source\n"
                  "HOU,Isaiah Crawford,4,0,team_option,2029-30,"
                  "2026:N|2027:N|2028:N|2029:T,a cited source\n")
    monkeypatch.setattr(bcy, "OVERRIDES", ov)
    existing = [{"team": "HOU", "player": "Isaiah Crawford", "years_left": "2",
                 "guaranteed_years": "2", "last_year_type": "guaranteed",
                 "end_season": "2027-28", "seasons": "2026:G|2027:G",
                 "spotrac_player": ""}]
    out, rep = bcy.merge({}, existing, {})
    assert out[0]["years_left"] == "4" and out[0]["seasons"].endswith("2029:T")
    assert rep["overridden"], "the override was applied but not reported"


def test_an_override_for_an_earlier_season_is_reported_not_applied(bcy, tmp_path,
                                                                  monkeypatch):
    """An override pins the season it was written in. After the flip, Oso
    Ighodaro's 2026:G..2030:G would write five seasons into 2027-28's file, so
    the builder lists it instead (review, 2026-12-23). A row written for the
    season being built still applies."""
    ov = tmp_path / "ov.csv"
    ov.write_text("team,player,years_left,guaranteed_years,last_year_type,"
                  "end_season,seasons,source\n"
                  "PHX,Oso Ighodaro,5,5,guaranteed,2030-31,"
                  "2026:G|2027:G|2028:G|2029:G|2030:G,written for 2026-27\n"
                  "HOU,Isaiah Crawford,3,0,team_option,2029-30,"
                  "2027:N|2028:N|2029:T,written for 2027-28\n")
    monkeypatch.setattr(bcy, "OVERRIDES", ov)
    monkeypatch.setattr(bcy, "START", 2027)
    existing = [
        {"team": "PHX", "player": "Oso Ighodaro", "years_left": "4",
         "guaranteed_years": "4", "last_year_type": "guaranteed",
         "end_season": "2030-31", "seasons": "2027:G|2028:G|2029:G|2030:G",
         "spotrac_player": ""},
        {"team": "HOU", "player": "Isaiah Crawford", "years_left": "1",
         "guaranteed_years": "1", "last_year_type": "guaranteed",
         "end_season": "2027-28", "seasons": "2027:G", "spotrac_player": ""}]
    out, rep = bcy.merge({}, existing, {})
    by = {r["player"]: r for r in out}
    assert by["Oso Ighodaro"]["seasons"] == "2027:G|2028:G|2029:G|2030:G"
    assert [o["player"] for _row, o in rep["stale_override"]] == ["Oso Ighodaro"]
    assert by["Isaiah Crawford"]["seasons"] == "2027:N|2028:N|2029:T"


def test_a_row_the_scrape_lacks_is_carried_not_dropped(bcy):
    """Kevin Porter Jr. appears on the source only as Milwaukee dead money
    although Orlando employs him, so a wholesale rebuild would delete him."""
    existing = [{"team": "ORL", "player": "Kevin Porter Jr.", "years_left": "2",
                 "guaranteed_years": "1", "last_year_type": "team_option",
                 "end_season": "2027-28", "seasons": "2026:G|2027:T",
                 "spotrac_player": ""}]
    out, rep = bcy.merge({}, existing, {})
    assert len(out) == 1 and out[0]["years_left"] == "2"
    assert rep["carried"], "a dropped row has to be reported"


def test_the_committed_spelling_survives_the_merge(bcy):
    """NameIndex bridges "C.J. McCollum" to the source's "CJ McCollum" to find
    the row; writing that spelling back would rename players in a file other
    readers join against, and not all of them use NameIndex."""
    live = {"cj mccollum": {"team": "ATL", "player": "CJ McCollum",
                            "years_left": "1", "guaranteed_years": "1",
                            "last_year_type": "guaranteed",
                            "end_season": "2026-27", "seasons": "2026:G",
                            "spotrac_player": ""}}
    existing = [{"team": "ATL", "player": "C.J. McCollum", "years_left": "1",
                 "guaranteed_years": "1", "last_year_type": "guaranteed",
                 "end_season": "2026-27", "seasons": "2026:G",
                 "spotrac_player": "C.J. McCollum"}]
    out, _ = bcy.merge(live, existing, {})
    assert out[0]["player"] == "C.J. McCollum"


def test_a_partial_scrape_refuses_rather_than_emptying_a_roster(bcy, tmp_path):
    """A team that comes back empty does not lose a chip, it turns a whole
    roster into free agents."""
    (tmp_path / "ATL.html").write_text("x" * 60_000)
    assert bcy.fetch_pages(tmp_path) == {}


# ── the check that keeps the two artifacts honest ────────────────────────────

def _run_check(args=()):
    return subprocess.run([PY, "-I", str(ROOT / "scripts" / "check_contract_years.py"),
                           *args], cwd=ROOT, capture_output=True, text=True)


def test_the_two_contract_artifacts_agree_today():
    r = _run_check()
    assert r.returncode == 0, r.stdout[-2500:]


def test_the_check_catches_a_planted_disagreement(tmp_path, monkeypatch):
    """0 issues is indistinguishable from a check that checks nothing, and this
    repo has been burned by exactly that. Curry's real row is put back to what
    it said this morning and the check must fail on it."""
    src = (ROOT / "data" / "contract_years_2026_27.csv").read_bytes()
    stale = src.replace(
        b"GSW,Stephen Curry,3,2,player_option,2028-29,2026:G|2027:G|2028:P",
        b"GSW,Stephen Curry,1,1,guaranteed,2026-27,2026:G")
    assert stale != src, "the fixture no longer matches the committed row"
    # Planted in a TEMP file. This test used to overwrite the real committed
    # file and restore it in a `finally`, which a killed process skips -- and
    # the nightly stages data/contract_years_*.csv explicitly, so a stale copy
    # left behind would ship. The real file is now only ever read here.
    planted = tmp_path / "contract_years_2026_27.csv"
    planted.write_bytes(stale)
    r = _run_check([f"--csv={planted}"])
    assert r.returncode == 1, (
        "the check PASSED a board where the Trade Machine calls Curry "
        f"expiring and Rankings pays him $55.7M:\n{r.stdout[-1800:]}")
    assert "Stephen Curry" in r.stdout, (
        f"it failed but never named him:\n{r.stdout[-1500:]}")
    assert (ROOT / "data" / "contract_years_2026_27.csv").read_bytes() == src, (
        "the real committed file changed during a test that must only read it")


def test_the_count_ceiling_fires_on_many_small_disagreements(bcy):
    """The OTHER half of the check, and it needed its own test.

    Planting Curry fails through the big-money floor, so deleting the count
    ceiling altogether left every test passing. Many small wrong contracts are
    their own failure: that is what the file looked like when nothing was
    watching, 17 of them, mostly rookie extensions worth less than $10M each.
    """
    path = ROOT / "data" / "contract_years_2026_27.csv"
    src = path.read_bytes()
    feed = bcy.utils._pkl_load(bcy.utils._rev_path(
        f"next_contracts_{bcy.utils.season_to_espn_year('2026-27')}_v7.pkl")) or {}
    small = {k for k, v in feed.items()
             if isinstance(v, dict) and 0 < (v.get("salary") or 0) < 10_000_000}
    text = src.decode("utf-8")
    planted, lines = 0, []
    for line in text.split("\n"):
        parts = line.split(",")
        if (planted < 12 and len(parts) >= 7
                and bcy.normalize(parts[1]) in small
                and parts[5] != "2026-27"):
            parts[2], parts[3], parts[4] = "1", "1", "guaranteed"
            parts[5], parts[6] = "2026-27", "2026:G"
            line = ",".join(parts)
            planted += 1
        lines.append(line)
    assert planted >= 10, f"only {planted} plantable rows; the fixture is stale"
    tmp = Path(tempfile.mkdtemp()) / "contract_years_2026_27.csv"
    tmp.write_bytes("\n".join(lines).encode("utf-8"))
    r = _run_check([f"--csv={tmp}"])
    assert r.returncode == 1, (
        f"the check PASSED {planted} planted stale contracts:\n"
        f"{r.stdout[-1800:]}")
    assert "ceiling" in r.stdout
    assert path.read_bytes() == src, (
        "the real committed file changed during a test that must only read it")


def test_the_check_never_writes_to_either_artifact(bcy):
    import hashlib
    csvp = ROOT / "data" / "contract_years_2026_27.csv"
    before = hashlib.md5(csvp.read_bytes()).hexdigest()
    _run_check()
    assert hashlib.md5(csvp.read_bytes()).hexdigest() == before


def test_the_check_is_wired_into_the_nightly():
    """The reason the file rotted: nothing ran, and nothing compared."""
    src = (ROOT / "scripts" / "nightly.py").read_text()
    assert "scripts/check_contract_years.py" in src
    assert "scripts/build_contract_years.py" in src, (
        "the nightly checks the file but never rebuilds it, which is a check "
        "whose repair step never runs")
    assert src.index("build_contract_years.py") < src.index('"scripts/check_contract_years.py"') \
        or "DATA_CHECKS" in src


def test_contract_years_are_rebuilt_before_next_contracts():
    """check_contract_years compares the OPTION TYPE of the two artifacts, and
    build_next_contracts takes a type from contract_years whenever its source
    carries none. Rebuilt in the other order, Next $ read last night's file and
    a $10M+ option change landing between the two steps failed the check and
    rolled the whole night back over a timing gap (second pre-push review,
    2026-12-03). Nothing in build_contract_years reads the Next $ artifact."""
    src = (ROOT / "scripts" / "nightly.py").read_text()
    cy = src.index('sh(["scripts/build_contract_years.py", "--write"]')
    nc = src.index('sh(["scripts/build_next_contracts.py", "--write"]')
    assert cy < nc, "the nightly rebuilds Next $ before the contract file it reads"


def test_the_check_is_wired_into_the_refresh_pipeline():
    src = (ROOT / "scripts" / "refresh_live_season.py").read_text()
    assert "scripts/check_contract_years.py" in src


def test_every_override_row_is_in_the_committed_file(committed, bcy):
    """An override reaches the Trade Machine chip and the free-agent class only
    through data/contract_years_<season>.csv, which takes it at the nightly's
    step 3d. Next $ reads the overrides file directly on every request. So a row
    added between nightlies has to be byte-edited into the committed file in the
    same push (the overrides file's header says so), or the two surfaces
    disagree until the next nightly. This makes forgetting that a failure."""
    bad = []
    for o in bcy._commented_csv(bcy.OVERRIDES):
        if not (o.get("player") or "").strip():
            continue
        r = committed.get(bcy.normalize(o["player"]))
        fields = [f for f in bcy.FIELDS if f not in ("player", "spotrac_player")
                  and (o.get(f) or "").strip()]
        diff = {f: (o[f].strip(), (r or {}).get(f)) for f in fields
                if r is None or o[f].strip() != r.get(f)}
        if diff:
            bad.append((o["player"], diff))
    assert not bad, f"override rows missing from the committed file: {bad}"


def test_no_option_sits_before_more_money(committed, bcy):
    """An option followed by paid seasons is one of two things. Either it was
    EXERCISED, early, to make room for an extension (settle it on Hoops Rumors
    and add an override row), or it is a rookie-scale third-year option whose
    fourth-year option mark the source dropped (mark that year T). A rookie
    deal's third-year option followed by its fourth-year option (T, T) passes.
    Under Spotrac the file carried the second kind for months: Ben Saraf (BKN),
    Christian Anderson (CHA) and Cameron Boozer (MEM), fourth years read N or G.

    Phoenix picked up Oso Ighodaro's $2,486,995 2027-28 team option when he
    signed three years and $29M from 2028-29 (Hoops Rumors, 2026-10). Basketball
    Reference kept the salary-tm class on that cell while counting the money in
    his remaining guarantee, the nightly copied the mark, and the 2027 free-agent
    class listed him as a "Team Option" until Barrett caught it on 2026-12-22.

    The nightly cannot fail on this (a failed data check rolls the whole refresh
    back), so it is caught here instead."""
    bad = []
    for r in committed.values():
        marks = [m.split(":", 1)[1].strip()
                 for m in (r.get("seasons") or "").split("|") if ":" in m]
        for i, m in enumerate(marks):
            if m in ("T", "P", "M") and set(marks[i + 1:]) & {"G", "N", "Q"}:
                bad.append((r["team"], r["player"], r["seasons"]))
                break
    assert not bad, ("an option with paid seasons after it: either exercised "
                     "(settle it on Hoops Rumors and add an override row) or a "
                     "rookie-scale year whose next option mark was dropped (mark "
                     f"that year T): {bad}")
