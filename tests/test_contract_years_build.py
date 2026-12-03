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


def test_a_traded_player_follows_his_employer_before_the_source_posts_it(bcy):
    """Dejounte Murray and Jalen Green were traded for each other on 2026-12-02,
    and the next night's pages still had each man on his OLD team. The Trade
    Machine and /Rosters join this file on (team, player) against a roster
    built from master_roster, so a row left on the old team is a contract chip
    that silently vanishes from both cards. A synthetic roster, not the real
    one, so the test does not expire the next time either man moves."""
    def emp(name, team):
        return {k: team for k in bcy.utils.name_keys(bcy.normalize(name))}
    roster = {**emp("Dejounte Murray", "PHX"), **emp("Jalen Green", "NOP"),
              **emp("Zion Williamson", "NOP")}
    rows = (bcy.parse_page("NOP", _page([
                ("Dejounte Murray", [("", "$32,786,034"), ("pl", "$30,801,103")]),
                ("Zion Williamson", [("", "$42,166,000"), ("", "$44,900,000")])]))
            + bcy.parse_page("PHO", _page([
                ("Jalen Green", [("", "$36,250,000"), ("pl", "$36,000,000")])])))
    live, dead, dup = bcy.live_rows(rows, {}, roster)
    assert live["dejounte murray"]["team"] == "PHX", live["dejounte murray"]
    assert live["dejounte murray"]["bref_team"] == "NOP", "the move is not reported"
    assert live["jalen green"]["team"] == "NOP", live["jalen green"]
    # the contract itself is still the page's: only the team follows the roster
    assert live["dejounte murray"]["seasons"] == "2026:G|2027:P", live["dejounte murray"]
    # control: a man whose page IS his employer is untouched and unflagged
    assert live["zion williamson"]["team"] == "NOP"
    assert "bref_team" not in live["zion williamson"]
    # control: nobody employs him (a free agent's row, or no row), so the page stands
    solo, _, _ = bcy.live_rows(
        bcy.parse_page("NOP", _page([("Jaden Springer", [("", "$2,000,000")])])), {}, {})
    assert solo["jaden springer"]["team"] == "NOP"
    assert "bref_team" not in solo["jaden springer"]
    # and the WRITTEN row carries the employer's team, through the merge
    existing = [{"team": "NOP", "player": "Dejounte Murray", "years_left": "2",
                 "guaranteed_years": "1", "last_year_type": "player_option",
                 "end_season": "2027-28", "seasons": "2026:G|2027:P",
                 "spotrac_player": ""}]
    out, rep = bcy.merge({"dejounte murray": live["dejounte murray"]}, existing, {})
    assert [r["team"] for r in out] == ["PHX"], out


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


def test_the_check_is_wired_into_the_refresh_pipeline():
    src = (ROOT / "scripts" / "refresh_live_season.py").read_text()
    assert "scripts/check_contract_years.py" in src
