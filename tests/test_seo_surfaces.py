"""What a crawler sees. No network, no server, no board build.

Every assertion here corresponds to a defect that was live on 2026-11-12:

  * /?player=X served <link rel="canonical" href="https://hoopsvalue.com/">,
    which tells Google the page is a duplicate of the homepage and should not
    be indexed. Several hundred player pages were disclaiming themselves.
  * Those pages carried the HOMEPAGE'S <noscript> body, so the only text a
    crawler could read never mentioned the player it was titled after.
  * Ten indexable routes shipped ten titles over one identical body.
  * The marker-upgrade path bumped the version and left the body from whatever
    release first patched the file.
  * The sitemap listed eleven URLs and no player pages, and nothing crawlable
    linked to one.

A test that only asserts the new behaviour would pass against a shell that
still carried the old canonical, so several of these assert the OLD output is
GONE rather than that the new output is present.
"""
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import seo_selfheal as S  # noqa: E402

# A minimal stand-in for Streamlit's SPA shell.
RAW = ('<!doctype html><html lang="en"><head><meta charset="utf-8"/>'
       '<title>Streamlit</title><link rel="shortcut icon" href="./favicon.png"/>'
       '</head><body><noscript>You need to enable JavaScript to run this app.'
       '</noscript><div id="root"></div></body></html>')


@pytest.fixture(scope="module")
def shell():
    return S.seo_html(RAW)


@pytest.fixture(scope="module")
def records():
    recs = [(k, v) for k, v in S._share_meta().items()
            if not k.startswith("_") and isinstance(v, dict)]
    if not recs:
        pytest.skip("cache/share_meta.json absent; run scripts/build_share_meta.py")
    return recs


def _tag(html, pattern):
    m = re.search(pattern, html)
    return m.group(1) if m else None


def _canonical(html):
    return _tag(html, r'<link rel="canonical" href="([^"]*)"')


def _noscript(html):
    m = re.search(r"<noscript>(.*?)</noscript>", html, re.S)
    return m.group(1) if m else ""


def _jsonld(html):
    return [json.loads(b.replace("<\\/", "</")) for b in
            re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)]


# --- the shell ---------------------------------------------------------------

def test_shell_is_idempotent(shell):
    assert S.seo_html(shell) == shell


def test_shell_has_one_canonical(shell):
    assert shell.count('rel="canonical"') == 1


def test_site_jsonld(shell):
    blocks = _jsonld(shell)
    assert len(blocks) == 1
    nodes = {n["@type"]: n for n in blocks[0]["@graph"]}
    assert "WebSite" in nodes and "Organization" in nodes
    assert nodes["WebSite"]["potentialAction"]["@type"] == "SearchAction"
    # "hoops value" as two words is how people type it, and nothing on the site
    # ever spelled it that way, so there was no signal tying the query to the
    # brand at all.
    assert "Hoops Value" in nodes["WebSite"]["alternateName"]
    assert "Hoops Value" in shell


def test_marker_upgrade_regenerates_the_body(shell):
    """A shell on an older marker must come out carrying the CURRENT body."""
    stale = shell.replace(S.MARKER, "hv-seo-v3", 1)
    stale = re.sub(r"<noscript>.*?</noscript>",
                   "<noscript><h1>Old</h1><ul><li><a href='/A'>A</a></li></ul></noscript>",
                   stale, count=1, flags=re.S)
    up = S.seo_html(stale)
    assert S.MARKER in up
    assert "<h1>Old</h1>" not in up
    assert up.count('<li><a href="/') == len(S.PAGES)
    assert "application/ld+json" in up


# --- player landing pages ----------------------------------------------------

def test_player_canonical_is_not_the_homepage(shell, records):
    _k, rec = records[0]
    page = S.player_shell(shell, rec["n"])
    assert _canonical(page) != "https://hoopsvalue.com/"
    assert _canonical(page).startswith("https://hoopsvalue.com/?player=")
    assert _tag(page, r'<meta property="og:url" content="([^"]*)"') == _canonical(page)


def test_ascii_and_accented_requests_share_one_canonical(shell):
    """Both spellings must resolve to ONE canonical or they compete as two
    pages for one player."""
    accented = "Nikola Vučević"
    a = S.player_shell(shell, "Nikola Vucevic")
    b = S.player_shell(shell, accented)
    if a == shell:
        pytest.skip("player not in this board")
    assert _canonical(a) == _canonical(b)
    # and the one they share is the DISPLAY spelling, not the request's
    assert _canonical(a) == S.player_url(accented)
    assert _canonical(a) != S.player_url("Nikola Vucevic")


def test_player_body_names_the_player(shell, records):
    _k, rec = records[0]
    body = _noscript(S.player_shell(shell, rec["n"]))
    assert rec["n"] in body
    assert rec["n"] in body.split("</h1>")[0]
    # the homepage's copy must not be what a crawler reads here
    assert "HoopsValue rates every NBA player" not in body


def test_player_jsonld(shell, records):
    _k, rec = records[0]
    blocks = _jsonld(S.player_shell(shell, rec["n"]))
    assert len(blocks) == 2, "site graph + this player"
    pj = blocks[1]
    assert pj["@type"] == "ProfilePage"
    assert pj["mainEntity"]["@type"] == "Person"
    assert pj["mainEntity"]["name"] == rec["n"]
    assert pj["isPartOf"]["@id"] == "https://hoopsvalue.com/#website"


@pytest.mark.parametrize("name", ["Not A Real Player", "", None])
def test_unknown_player_changes_nothing(shell, name):
    assert S.player_shell(shell, name) == shell


def test_no_page_prints_one_number_two_ways(shell, records):
    """The description formats from the stored value, and the body formats from
    the same stored value, so a page cannot say $2.4M in one and $2.5M in the
    other. It did, before the builder rounded once."""
    money = re.compile(r"\$(\d+\.\d)M")
    bad = []
    for _k, rec in records:
        body = _noscript(S.player_shell(shell, rec["n"]))
        in_body = set(money.findall(body))
        for fig in money.findall(rec["d"]):
            if fig not in in_body:
                bad.append((rec["n"], fig, sorted(in_body)))
                break
    assert not bad, f"{len(bad)} page(s) disagree with themselves, e.g. {bad[:3]}"


def test_fallback_scores_name_their_season(shell, records):
    """A score carried over from a previous season must say so, exactly as the
    hub panel does. Otherwise the page states a number for a season the player
    has not played."""
    tagged = [r for _k, r in records if r.get("sy")]
    if not tagged:
        pytest.skip("no fallback rows in this board")
    for rec in tagged[:25]:
        assert rec["sy"] in rec["d"]
        assert rec["sy"] in _noscript(S.player_shell(shell, rec["n"]))


# --- section routes ----------------------------------------------------------

@pytest.mark.parametrize("route", sorted(S._PAGE_BODY))
def test_route_is_self_canonical_with_its_own_body(shell, route):
    page = S.page_shell(shell, route)
    assert _canonical(page) == "https://hoopsvalue.com" + route
    body = _noscript(page)
    assert body and body != _noscript(shell)
    assert "—" not in body, "no em dashes in copy (house style)"


def test_every_route_body_is_distinct(shell):
    bodies = [_noscript(S.page_shell(shell, r)) for r in S._PAGE_BODY]
    assert len(set(bodies)) == len(bodies)


def test_homepage_route_is_untouched(shell):
    assert S.page_shell(shell, "/") == shell


def test_rankings_links_down_to_player_pages(shell):
    """The sitemap is a hint; a link is a path. Before this the only crawlable
    links to a player page were on the team pages, which are parked and 404."""
    body = _noscript(S.page_shell(shell, "/Rankings"))
    assert body.count('href="https://hoopsvalue.com/?player=') >= 100


# --- sitemap inputs ----------------------------------------------------------

def test_player_urls_cover_every_record(records):
    urls = S.player_urls()
    assert len(urls) == len(records)
    assert len({u for _n, u in urls}) == len(urls)
    assert all(u.startswith("https://hoopsvalue.com/?player=") for _n, u in urls)
    # a <loc> carrying a raw & or < is invalid XML and voids the whole sitemap
    assert not [u for _n, u in urls if set("&<>\"") & set(u)]


def test_build_stamp_present():
    assert len(S.share_meta_built_at()) >= 10


# --- team pages (parked behind HV_TEAM_PAGES, must still render clean) -------

def test_team_page_renders_without_contradicting_itself():
    page = S.team_page_html("LAL")
    if page is None:
        pytest.skip("cache/team_pages.json absent")
    # read "Value reflects each player's 2026-27 season, the latest one played,
    # 2026-27 has not started yet" once and the bug is obvious; it shipped
    # because value_season and contract_season became equal at the rollover.
    assert "has not started yet" not in page or \
        S.team_pages().get("value_season") != S.team_pages().get("contract_season")
    assert 'href="/team/' in page, "cross-links must reach the sibling pages"
    assert 'href="/Rosters?team=' not in page


def test_unknown_team_is_none():
    assert S.team_page_html("ZZZ") is None


# --- players no team holds (2026-12-07) ---------------------------------------
# Tony Bradley, waived by Utah on 11-30, kept a preview reading "Tony Bradley
# (UTA) ... Paid $2.4M" and Person memberOf Utah Jazz, and 86 other free agents
# the same of their LAST team. The record now carries "st" and every surface
# reading it names the status instead. Planted records, built by the builder's
# own _record, so this holds the builder and the renderer to each other.

import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("build_share_meta",
                                               ROOT / "scripts" / "build_share_meta.py")
BSM = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(BSM)
sys.path.insert(0, str(ROOT / "scripts"))
from check_share_meta import _NUM  # noqa: E402

SEASON = "2026-27"


def _planted():
    rec = BSM._record
    return {
        "tony bradley": rec("Tony Bradley", "UTA", 0.62, 503, 2.4, 1.4, 1.0, SEASON, SEASON,
                            3.8, "free agent"),
        "terry rozier": rec("Terry Rozier", "MIA", 9.21, 242, 24.9, 6.1, 18.8, "2024-25",
                            SEASON, None, "free agent"),
        "chris paul": rec("Chris Paul", "LAC", 1.3, 461, 2.3, 2.3, 0.0, "2025-26", SEASON,
                          2.0, "retired"),
        "cam thomas": rec("Cam Thomas", "UTA", 4.76, 339, 2.2, 3.1, -0.9, SEASON, SEASON,
                          3.7, None),
        "gary harris": rec("Gary Harris", "MIL", 3.8, 363, 3.6, 2.8, 0.8, "2025-26", SEASON,
                           2.9, "on waivers"),
        "_meta": {"built_at": "2026-12-07T08:11:47", "season": SEASON},
    }


@pytest.fixture
def planted_meta(monkeypatch):
    monkeypatch.setattr(S, "_SHARE_META", _planted())
    monkeypatch.setattr(S, "_TEAM_PAGES", {"season": SEASON, "teams": {
        "UTA": {"name": "Utah Jazz"}, "MIA": {"name": "Miami Heat"},
        "LAC": {"name": "LA Clippers"}, "MIL": {"name": "Milwaukee Bucks"}}})
    monkeypatch.setattr(S, "_top_links_cache", None)
    return S._SHARE_META


def _person(page):
    return _jsonld(page)[1]["mainEntity"]


def test_a_free_agent_is_described_as_one(planted_meta):
    d = planted_meta["tony bradley"]["d"]
    assert d.startswith("Tony Bradley (free agent): 0.6 Barrett Score, ranked #503")
    assert "(UTA)" not in d and "Paid" not in d
    assert "His production is worth $1.4M a year." in d
    assert d.endswith("HoopsValue projects his next contract at $3.8M.")
    rz = planted_meta["terry rozier"]["d"]
    assert "Paid $24.9M" not in rz and "overpaid" not in rz
    assert "in 2024-25, his most recent season," in rz
    cp = planted_meta["chris paul"]["d"]
    assert cp.startswith("Chris Paul (retired):") and "next contract" not in cp
    # and a rostered player reads exactly as before
    assert planted_meta["cam thomas"]["d"] == (
        "Cam Thomas (UTA): 4.8 Barrett Score, ranked #339 in the NBA by value. "
        "Paid $2.2M, worth $3.1M. HoopsValue projects his next contract at $3.7M.")
    assert "st" not in planted_meta["cam thomas"]


def test_check_share_meta_still_reads_every_wording(planted_meta):
    """check_share_meta compares each description's score and rank with the
    board through _NUM; a wording it cannot parse is a player it stops checking."""
    for k, v in planted_meta.items():
        if k.startswith("_"):
            continue
        m = _NUM.search(v["d"])
        assert m and float(m.group(1)) == v["s"] and int(m.group(2)) == v["r"], v["d"]


def test_a_free_agents_page_names_no_team_and_no_salary(shell, planted_meta):
    page = S.player_shell(shell, "Tony Bradley")
    assert "memberOf" not in _person(page)
    body = _noscript(page)
    assert "Tony Bradley (free agent)" in body
    assert "Utah Jazz" not in body and "(UTA)" not in body
    assert "salary:" not in body and "Verdict:" not in body
    assert "What that production is worth: $1.4M" in body
    assert "Projected next contract: $3.8M a year" in body
    retired = _noscript(S.player_shell(shell, "Chris Paul"))
    assert "Chris Paul (retired)" in retired and "Projected next contract" not in retired


def test_a_rostered_players_page_is_unchanged(shell, planted_meta):
    page = S.player_shell(shell, "Cam Thomas")
    assert _person(page)["memberOf"] == {"@type": "SportsTeam", "name": "Utah Jazz"}
    body = _noscript(page)
    assert "Cam Thomas (Utah Jazz)" in body
    assert f"{SEASON} salary: $2.2M" in body
    assert "Verdict: underpaid" not in body          # a $0.9M gap is "about what he is worth"
    assert "Verdict: paid about what he is worth" in body


def test_the_rankings_links_name_the_status(planted_meta):
    links = S._top_player_links()
    assert "Tony Bradley</a> (free agent, 0.6 Barrett Score)" in links
    assert "Cam Thomas</a> (UTA, 4.8 Barrett Score)" in links


def test_the_committed_file_is_what_the_builder_writes(records):
    """Every committed record is exactly what _record writes from its own
    stored numbers and status, so --rerender and a full build cannot word one
    player two ways. (A full build of an unchanged board, and a re-render of an
    unchanged roster, both reproduce the file byte for byte.)"""
    season = S._share_meta()["_meta"]["season"]
    bad = []
    for k, v in records:
        out = BSM._record(v["n"], v["tm"], float(v["s"]), int(v["r"]), v["pd"], v["w"], v["vd"],
                          str(v.get("sy") or ""), season, v.get("pcv"), v.get("st"))
        if out != v:
            bad.append(k)
    assert not bad, f"{len(bad)} record(s) the builder would word differently: {bad[:5]}"


def test_the_committed_statuses_follow_the_roster(records):
    """The previews' "st" must be what the roster says TODAY. A roster change
    (a waiver, a signing) that has not reached share_meta fails here, and the
    fix is `python scripts/build_share_meta.py --rerender` (or the nightly)."""
    import utils
    names = [v["n"] for _k, v in records]
    status = utils.roster_status(names)
    want = {utils.normalize(n): status.get(utils.normalize(n)) for n in names}
    have = {utils.normalize(v["n"]): v.get("st") for _k, v in records}
    diff = sorted(n for n in want if want[n] != have[n])
    assert not diff, (f"{len(diff)} preview(s) disagree with master_roster, e.g. "
                      f"{[(n, have[n], want[n]) for n in diff[:5]]}")


def test_rerender_rewords_only_who_the_roster_moved(tmp_path, monkeypatch):
    """--rerender on a planted file: the player the roster now calls a free
    agent is reworded, everyone else is left byte for byte, and the build stamp
    survives (the numbers were not rebuilt) with the re-render stamped beside it."""
    before = _planted()
    before["tony bradley"] = BSM._record("Tony Bradley", "UTA", 0.62, 503, 2.4, 1.4, 1.0,
                                         SEASON, SEASON, 3.8, None)   # as written before the waiver
    f = tmp_path / "share_meta.json"
    f.write_text(json.dumps(before, separators=(",", ":")), encoding="utf-8")
    monkeypatch.setattr(BSM, "OUT", f)
    monkeypatch.setattr(BSM, "_statuses", lambda names: {
        "tony bradley": "free agent", "terry rozier": "free agent", "chris paul": "retired"})
    BSM.rerender()
    after = json.loads(f.read_text(encoding="utf-8"))
    assert after["tony bradley"]["st"] == "free agent"
    assert after["tony bradley"]["d"].startswith("Tony Bradley (free agent):")
    assert "Tony Bradley (UTA)" in before["tony bradley"]["d"]
    for k in ("terry rozier", "chris paul", "cam thomas"):
        assert after[k] == before[k]
    assert after["_meta"]["built_at"] == before["_meta"]["built_at"]
    assert after["_meta"]["rerendered_at"]


def _boom(*a, **k):
    raise AssertionError("the preview statuses read a signing/option file")


def test_the_builder_asks_the_one_rule(monkeypatch):
    """_statuses is utils.roster_status over the board's spellings, on a planted
    roster: dots in the roster's spelling, a retirement, a G League player, one
    on waivers, one only the unavailable file knows, a rostered player and one
    nothing mentions. The signing and option readers are booby-trapped: the
    nightly's share_meta step is fatal, and the tracker's reader raises on a
    torn file by design (review, 2026-12-07)."""
    import utils
    monkeypatch.setattr(utils, "master_roster_kinds", lambda: {
        "Tony Bradley": "free_agent", "Chris Paul": "free_agent", "K.J. Simpson": "free_agent",
        "Gary Harris": "free_agent", "Cam Thomas": "standard"})
    monkeypatch.setattr(utils, "unavailable_players", lambda *a, **k: {
        "Chris Paul": {"reason": "retired"}, "K.J. Simpson": {"reason": "g_league"},
        "Nicolas Batum": {"reason": "retired"}})
    monkeypatch.setattr(utils, "on_waivers_norms", lambda today: frozenset({"gary harris"}))
    for name in ("tracked_signings", "accuracy_tracker", "option_decisions"):
        monkeypatch.setattr(utils, name, _boom)
    got = BSM._statuses(["Tony Bradley", "Chris Paul", "KJ Simpson", "Gary Harris",
                         "Nicolas Batum", "Cam Thomas", "Kennedy Chandler"])
    assert got == {"tony bradley": "free agent", "chris paul": "retired",
                   "kj simpson": "free agent", "gary harris": "on waivers",
                   "nicolas batum": "retired"}


def test_the_nightly_build_path_runs_end_to_end(tmp_path, monkeypatch):
    """main() as the nightly's step 5d runs it, on a planted three-player board
    instead of build_ranked_blended (which must never run in a test), with a
    planted roster. A NameError or a wrong argument here would roll a whole
    night back, and nothing else exercises this path before a real night."""
    import pandas as pd
    import utils
    board = pd.DataFrame({
        "Player": ["Cam Thomas", "Tony Bradley", "Chris Paul"],
        "Team": ["UTA", "UTA", "LAC"],
        "barrett_score": [4.7612, 0.6213, 1.3],
        "score_rank": [339, 503, 461],
        "salary": [2175301.0, 2449421.0, 2296271.0],
        "projected_salary": [3.1e6, 1.4e6, 2.3e6],
        "value_diff": [-0.9e6, 1.0e6, 0.0],
        "score_season": ["2026-27", "2026-27", "2025-26"],
    })
    monkeypatch.setattr(utils, "build_ranked_blended", lambda season: board)
    monkeypatch.setattr(utils, "master_roster_kinds", lambda: {
        "Cam Thomas": "standard", "Tony Bradley": "free_agent", "Chris Paul": "free_agent"})
    monkeypatch.setattr(utils, "unavailable_players", lambda *a, **k: {
        "Chris Paul": {"reason": "retired"}})
    for name in ("tracked_signings", "accuracy_tracker", "option_decisions"):
        monkeypatch.setattr(utils, name, _boom)    # a torn tracker cannot fail step 5d
    monkeypatch.setattr(utils, "on_waivers_norms", lambda today: frozenset())
    out = tmp_path / "share_meta.json"
    monkeypatch.setattr(BSM, "OUT", out)
    monkeypatch.setattr(sys, "argv", ["build_share_meta.py"])
    BSM.main()
    got = json.loads(out.read_text(encoding="utf-8"))
    assert set(got) == {"cam thomas", "tony bradley", "chris paul", "_meta"}
    assert got["_meta"]["season"] == utils.SEASONS[0] and got["_meta"]["players"] == 3
    assert got["tony bradley"]["st"] == "free agent"
    assert got["tony bradley"]["d"].startswith("Tony Bradley (free agent): 0.6 Barrett Score")
    assert got["chris paul"]["st"] == "retired"
    assert "st" not in got["cam thomas"]
    assert got["cam thomas"]["d"].startswith("Cam Thomas (UTA): 4.8 Barrett Score, ranked #339")
    assert got["cam thomas"]["pd"] == 2.2


def test_the_stock_sentences_follow_the_status(shell, planted_meta):
    """No "whether his contract is a bargain or an overpay" for a player with no
    contract, and no "predicted next deal" for a retired one (review,
    2026-12-07). A rostered player's sentences are exactly as before."""
    fa = _noscript(S.player_shell(shell, "Tony Bradley"))
    assert "so you can see what his next contract should be worth.</p>" in fa
    assert "bargain or an overpay" not in fa
    assert "comparable contracts and predicted next deal." in fa
    ret = _noscript(S.player_shell(shell, "Chris Paul"))
    assert "prices that production at the going rate.</p>" in ret
    assert "for his full season history and comparable contracts." in ret
    assert "predicted next deal" not in ret and "next contract" not in ret
    cam = _noscript(S.player_shell(shell, "Cam Thomas"))
    assert ("prices that production at the going rate so you can see whether his "
            "contract is a bargain or an overpay.</p>") in cam
    assert ("for his full season history, comparable contracts and predicted next "
            "deal. You can also browse") in cam


def test_a_player_on_waivers_is_described_as_on_waivers(shell, planted_meta):
    d = planted_meta["gary harris"]["d"]
    assert d.startswith("Gary Harris (on waivers): 3.8 Barrett Score in 2025-26,")
    assert "Paid" not in d and "(MIL)" not in d
    page = S.player_shell(shell, "Gary Harris")
    assert "memberOf" not in _person(page)
    body = _noscript(page)
    assert "Gary Harris (on waivers)" in body and "Milwaukee Bucks" not in body


def test_the_rerender_command_rebuilds_the_search_index(monkeypatch):
    """--rerender rewords share_meta, then rebuilds the index built from it, so
    the search box cannot keep the old labels until the nightly."""
    calls = []
    monkeypatch.setattr(BSM, "rerender", lambda: calls.append("rerender"))
    monkeypatch.setattr(BSM, "_rebuild_nav_search", lambda: calls.append("nav"))
    monkeypatch.setattr(sys, "argv", ["build_share_meta.py", "--rerender"])
    BSM.main()
    assert calls == ["rerender", "nav"]
