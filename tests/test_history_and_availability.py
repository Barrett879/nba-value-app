"""History keeps every player; salaries never come from the wrong year; free
agents are offered only while they can be signed. (2026-12-11, Barrett: "fix
everything".)

The historical boards had lost 2,338 player-seasons since 1996-97 (Tim Duncan,
Grant Hill and Chris Webber's 1999-00 among them): a finished season dropped
every player no salary source priced, and the Basketball-Reference scrape that
should have priced them swallowed its own rate-limit error and cached partial
tables. ESPN's salary cache held fifteen copies of the CURRENT page under the
years 1985-1999. Search read 0.0 points for every season before 1996-97. The
Trade Machine offered free agents from a July snapshot.

Nothing here calls a builder or the network: fetchers are patched, and the
rebuild script is imported without its network lock.
"""
from __future__ import annotations

import csv
import importlib.util
import json
import re
import os
import pickle
import socket
import sys
import time
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import utils  # noqa: E402


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ── which seasons keep an unpriced player, and when Basketball-Reference fills ─

def test_history_keeps_every_player_and_the_live_board_does_not():
    live = utils.SEASONS[0]
    assert utils.keeps_unpriced_players("1999-00")
    assert utils.keeps_unpriced_players("2003-04")
    assert utils.keeps_unpriced_players("2025-26")
    assert not utils.keeps_unpriced_players(live)
    # Basketball-Reference: any gap in a finished season, only a collapse live
    assert utils.wants_bref_salaries("2003-04", 0.05)
    assert not utils.wants_bref_salaries("2003-04", 0.0)
    assert not utils.wants_bref_salaries(live, 0.05)
    assert utils.wants_bref_salaries(live, 0.6)


def test_the_build_asks_those_two_rules():
    src = (ROOT / "utils.py").read_text(encoding="utf-8")
    body = src[src.index("def _build_raw_live("):]
    body = body[:body.index("\ndef ", 10)]
    assert 'if wants_bref_salaries(season, float(stats["salary"].isna().mean())):' in body
    assert "if keeps_unpriced_players(season):" in body
    assert "_bref_at = bref_salary_lookup(bref_lookup)" in body
    assert "no_salary_source" not in body


def test_a_basketball_reference_salary_matches_without_stretching_a_first_name():
    at = utils.bref_salary_lookup({"amar'e stoudemire": 4.5e6, "christian johnson": 1e6,
                                   "tim hardaway jr.": 2e6})
    assert at("Amare Stoudemire", sole=True) == 4.5e6          # punctuation
    assert at("Tim Hardaway Jr", sole=True) == 2e6              # suffix punctuation
    assert at("Chris Johnson", sole=True) is None               # never a prefix match
    # a bare number (an older table) says nothing about whose it is: with two
    # players of that name on the floor (2013-14's Tony Mitchells), neither
    old = utils.bref_salary_lookup({"tony mitchell": 500_000.0})
    assert old("Tony Mitchell", "DET") is None and old("Tony Mitchell", "DET", sole=True) == 500_000.0
    # a table that kept its teams says whose it is
    new = utils.bref_salary_lookup({"tony mitchell": {"DET": 500_000.0}})
    assert new("Tony Mitchell", "DET") == 500_000.0 and new("Tony Mitchell", "MIL") is None


# ── salary fetchers ──────────────────────────────────────────────────────────

def test_espn_is_never_asked_for_a_year_it_does_not_cover(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("ESPN was asked for a year before 1999-2000")
    monkeypatch.setattr(utils.requests, "get", boom)
    out = utils.fetch_salaries(1995)
    assert out.empty and list(out.columns) == ["name", "salary"]


def test_a_failed_espn_fetch_serves_the_last_complete_scrape(monkeypatch, tmp_path):
    """A planted cache, not the disk's: the 2000-2026 copies are local files
    git does not track, and a test that skips without one cannot fail."""
    cached = tmp_path / "espn_salaries_v1_2004.parquet"
    monkeypatch.setattr(utils, "_salary_cache_path", lambda y: tmp_path / f"espn_salaries_v1_{y}.parquet")

    def down(*a, **k):
        raise utils.requests.ConnectionError("no network")
    monkeypatch.setattr(utils.requests, "get", down)
    monkeypatch.setattr(utils.time, "sleep", lambda s: None)
    empty = utils.fetch_salaries(2004)                    # nothing cached: nothing served
    assert empty.empty and list(empty.columns) == ["name", "salary"]
    planted = pd.DataFrame({"name": ["Steve Smith", "Kevin Garnett"], "salary": [9.9e6, 28e6]})
    planted.to_parquet(cached)
    before = cached.read_bytes()
    out = utils.fetch_salaries(2004)
    assert out.equals(planted)
    assert cached.read_bytes() == before                   # served, not rewritten


def test_a_rate_limit_reaches_the_scraper(monkeypatch):
    class R:
        status_code = 429
    monkeypatch.setattr(utils.requests, "get", lambda *a, **k: R())
    with pytest.raises(RuntimeError):
        utils._bref_team_salaries("LAL", 2004)


def test_the_scraper_paces_itself_and_names_the_teams_that_gave_nothing(monkeypatch):
    """A page that did not answer (None) is missing and asked again; a page
    that answered with no salary table ([]) is Basketball-Reference having no
    record for that team (1986-87 Golden State and five more, 1989-90
    Indiana, Minnesota and Orlando: their player pages skip the season too),
    which asking again cannot change. In the LIVE season every page carries a
    table, so there one without is missing too."""
    slept = []
    monkeypatch.setattr(utils, "_bref_team_abbrs", lambda end_year: ["AAA", "BBB", "CCC"])
    monkeypatch.setattr(utils, "_bref_team_salaries",
                        lambda abbr, y: {"AAA": [("Joe Smith", 1e6)], "BBB": None, "CCC": []}[abbr])
    monkeypatch.setattr(utils.time, "sleep", slept.append)
    table, missing = utils.scrape_bref_salaries("2003-04")
    assert table == {"joe smith": {"AAA": 1e6}} and missing == ["BBB"]
    assert slept == [utils.BREF_REQUEST_GAP_S] * 3 and utils.BREF_REQUEST_GAP_S >= 3.5
    rows, missing = utils.scrape_bref_team_rows("2003-04")
    assert rows == {"AAA": [("Joe Smith", 1e6)], "CCC": []} and missing == ["BBB"]
    _, missing = utils.scrape_bref_salaries(utils.SEASONS[0])
    assert missing == ["BBB", "CCC"]


def test_only_a_complete_salary_table_is_cached(monkeypatch, tmp_path):
    monkeypatch.setattr(utils, "_dc_path", lambda name: tmp_path / name)
    pkl = tmp_path / "bref_salaries_2003-04.pkl"
    pkl.write_bytes(pickle.dumps({"old guy": 5.0}))
    old = time.time() - 40 * 86_400                  # past the 30-day freshness
    os.utime(pkl, (old, old))
    utils.fetch_bref_salaries.clear()
    try:
        monkeypatch.setattr(utils, "scrape_bref_salaries", lambda s: ({"new guy": 1.0}, ["BBB"]))
        assert utils.fetch_bref_salaries("2003-04") == {"old guy": 5.0, "new guy": 1.0}
        assert pickle.loads(pkl.read_bytes()) == {"old guy": 5.0}      # untouched
        utils.fetch_bref_salaries.clear()
        monkeypatch.setattr(utils, "scrape_bref_salaries", lambda s: ({"new guy": 1.0}, []))
        assert utils.fetch_bref_salaries("2003-04") == {"new guy": 1.0}
        assert pickle.loads(pkl.read_bytes()) == {"new guy": 1.0}      # complete: kept
    finally:
        utils.fetch_bref_salaries.clear()


def test_the_rebuilt_salary_tables_are_whole():
    """The 1999-00 table held no salaries at all, 2003-04 173: the scrape the
    rebuild ran keeps a table only when every team answered."""
    for season, floor in (("1999-00", 400), ("2003-04", 400)):
        f = ROOT / "cache" / f"bref_salaries_{season}.pkl"
        assert f.exists() and len(pickle.loads(f.read_bytes())) >= floor, season


# ── Search before 1996-97 ────────────────────────────────────────────────────

def test_a_career_before_1996_97_has_its_box_scores(monkeypatch):
    """Gary Payton's 1990-91 to 1995-96 read 0.0 points on Search (career 10.4
    PPG): the league's feed is empty before 1996-97 and the fast path had no
    other table. Builders are patched to record themselves and fail."""
    built = []

    def no_build(*a, **k):
        built.append(a)
        raise RuntimeError("the career test reached a builder")

    def disk_feed(season, season_type="Regular Season"):
        tag = "_playoff" if season_type == "Playoffs" else ""
        f = ROOT / "cache" / f"league_stats_{season.replace('-', '_')}{tag}.parquet"
        return pd.read_parquet(f) if f.exists() else pd.DataFrame()

    monkeypatch.setattr(utils, "fetch_league_stats", disk_feed)
    for fn in ("build_raw", "apply_rankings", "fetch_bref_player_stats"):
        monkeypatch.setattr(utils, fn, no_build)
    utils.fetch_player_full_career.clear()
    try:
        df = utils.fetch_player_full_career("Gary Payton")
    finally:
        utils.fetch_player_full_career.clear()
    assert not built
    early = df[df["Season"] < "1996-97"]
    assert len(early) == 6 and (early["PTS"] > 0).all(), early[["Season", "PTS"]].to_dict("records")
    row = early.set_index("Season").loc["1994-95"]
    assert row["PTS"] == 20.6 and row["REB"] == pytest.approx(3.4, abs=0.05)


def test_the_disk_reader_never_scrapes(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network")
    monkeypatch.setattr(utils.requests, "get", boom)
    assert len(utils.bref_box_scores_on_disk("1990-91")) > 300
    assert utils.bref_box_scores_on_disk("1850-51").empty


# ── the rebuild script ───────────────────────────────────────────────────────

def test_importing_the_rebuild_script_leaves_the_network_alone():
    real_dns, real_hh = socket.getaddrinfo, utils.fetch_hoopshype_salaries
    _load("_rebuild_history_import", "scripts/rebuild_history.py")
    assert socket.getaddrinfo is real_dns
    assert utils.fetch_hoopshype_salaries is real_hh


def test_the_rebuild_refuses_a_board_that_lost_anyone_or_moved_too_far():
    rh = _load("_rebuild_history_cmp", "scripts/rebuild_history.py")
    old = pd.DataFrame({"Player": ["Ann Able", "Bob Baker"], "barrett_score": [10.0, 5.0],
                        "salary": [1e6, 0.0]})
    ok = pd.DataFrame({"Player": ["Ann Able", "Bob Baker", "Cy Cole"],
                       "barrett_score": [10.2, 5.1, 3.0], "salary": [1e6, 2e6, 0.0]})
    c = rh.compare(old, ok)
    assert c["rows"] == (2, 3) and c["priced"] == (1, 2) and c["added"] == 1
    assert rh.verdict(c) == []
    lost = ok[ok["Player"] != "Bob Baker"]
    assert any("vanished" in w for w in rh.verdict(rh.compare(old, lost)))
    far = ok.assign(barrett_score=[12.0, 5.1, 3.0])
    assert any("moved" in w for w in rh.verdict(rh.compare(old, far)))


def test_the_rebuild_reads_the_board_production_serves_and_carries_old_copies(
        monkeypatch, tmp_path):
    rh = _load("_rebuild_history_paths", "scripts/rebuild_history.py")
    monkeypatch.setattr(utils, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(utils, "BOARD_REV", "b2")
    frame = lambda n: pd.DataFrame({"Player": [f"P{i}" for i in range(n)]})
    frame(1).to_parquet(tmp_path / "raw_2025_26_v7.parquet")
    frame(2).to_parquet(tmp_path / "raw_2025_26_v7_b1.parquet")
    assert len(rh.served_board("2025-26", False)[1]) == 2          # b1 over plain
    frame(3).to_parquet(tmp_path / "raw_2003_04_v7_b1.parquet")
    frame(4).to_parquet(tmp_path / "raw_2003_04_v7_b2.parquet")
    rh.carry_forward()
    b2 = tmp_path / "raw_2025_26_v7_b2.parquet"
    assert b2.read_bytes() == (tmp_path / "raw_2025_26_v7_b1.parquet").read_bytes()
    assert len(pd.read_parquet(tmp_path / "raw_2003_04_v7_b2.parquet")) == 4   # kept
    assert len(rh.served_board("2025-26", False)[1]) == 2


def test_the_board_revision_ships_every_season_it_names():
    """A BOARD_REV bump orphans every copy under an older revision, so a season
    with one must have a copy under the current revision too (2025-26's b1
    exists because Render had built a 347-player board itself; b3, 2026-12-11,
    carried every board it did not rebuild forward from b2), and
    check_cache_seeding.py requires each to be tracked."""
    rev = utils.BOARD_REV
    assert rev == "b3"
    n = int(rev.lstrip("b"))
    for older in range(1, n):
        for f in (ROOT / "cache").glob(f"raw_*_b{older}.parquet"):
            assert (ROOT / "cache" / f.name.replace(f"_b{older}.", f"_{rev}.")).exists(), f.name
    p = utils._raw_disk_path("1999-00")
    assert p.name == f"raw_1999_00_v7_{rev}.parquet" and len(pd.read_parquet(p)) >= 430


def test_the_rebuilt_seasons_have_their_players():
    """Read the way production reads (utils._raw_disk_path)."""
    cases = {"1999-00": ("Tim Duncan", "Grant Hill", "Chris Webber"),
             "2003-04": ("Amar'e Stoudemire", "Gilbert Arenas", "Gary Payton"),
             "2017-18": ("Aaron Gordon", "JJ Redick", "Zach LaVine")}
    for season, names in cases.items():
        board = pd.read_parquet(utils._raw_disk_path(season))
        idx = utils.NameIndex({n: n for n in board["Player"]})
        assert all(idx.get(n) for n in names), (season, [n for n in names if not idx.get(n)])


# ── previews, search index, injury notes ─────────────────────────────────────

def test_a_rerender_applies_a_spelling_decision(monkeypatch, tmp_path):
    bsm = _load("_bsm_canon", "scripts/build_share_meta.py")
    season = "2026-27"
    before = {
        "old spelling": bsm._record("Old Spelling", "MIN", 5.0, 100, 2.0, 3.0, 1.0,
                                    season, season, 3.0, None),
        "kept apart": bsm._record("Kept Apart", "MIN", 4.0, 120, 2.0, 2.5, 0.5,
                                  season, season, 2.0, None),
        "kept apart jr.": bsm._record("Kept Apart Jr.", "BOS", 3.0, 150, 1.0, 1.5, 0.5,
                                      season, season, 1.0, None),
        "_meta": {"built_at": "2026-12-10T08:00:00", "season": season},
    }
    f = tmp_path / "share_meta.json"
    f.write_text(json.dumps(before, separators=(",", ":")), encoding="utf-8")
    monkeypatch.setattr(bsm, "OUT", f)
    # utils.roster_status keys its answer by the names it is ASKED about, so
    # the stub does too: "Kept Apart" is a waived free agent, and only a
    # lookup under his own name finds that.
    asked = []

    def statuses(names):
        asked.extend(names)
        return {utils.normalize(n): "free agent" for n in names if n == "Kept Apart"}
    monkeypatch.setattr(bsm, "_statuses", statuses)
    monkeypatch.setattr(utils, "_name_canon_map",
                        lambda: {"Old Spelling": "New Spelling", "Kept Apart": "Kept Apart Jr."})
    bsm.rerender()
    after = json.loads(f.read_text(encoding="utf-8"))
    assert "old spelling" not in after and after["new spelling"]["n"] == "New Spelling"
    assert after["new spelling"]["d"].startswith("New Spelling (MIN)")
    # a decision that would land on another player's record is not applied,
    # and that record keeps the status its own name has
    assert after["kept apart"]["n"] == "Kept Apart" and after["kept apart jr."]["n"] == "Kept Apart Jr."
    assert "Kept Apart" in asked
    assert after["kept apart"].get("st") == "free agent"
    assert after["kept apart"]["d"].startswith("Kept Apart (free agent)")
    assert "st" not in after["kept apart jr."]


def test_a_rerender_carries_a_team_correction(monkeypatch, tmp_path):
    """data/team_corrections.csv reaches the previews between nightlies, the
    current season's only, as a full build (build_ranked_blended) applies it."""
    bsm = _load("_bsm_team", "scripts/build_share_meta.py")
    season = utils.SEASONS[0]
    before = {"sean pedulla": bsm._record("Sean Pedulla", "LAC", -0.4, 569, 0.6, 0.7, -0.0,
                                          "2025-26", season, None, None),
              "_meta": {"built_at": "2026-12-11T13:10:00", "season": season}}
    f = tmp_path / "share_meta.json"
    f.write_text(json.dumps(before, separators=(",", ":")), encoding="utf-8")
    monkeypatch.setattr(bsm, "OUT", f)
    monkeypatch.setattr(bsm, "_statuses", lambda names: {})
    monkeypatch.setattr(utils, "team_corrections", lambda: {"sean pedulla": "SAC"})
    bsm.rerender()
    after = json.loads(f.read_text(encoding="utf-8"))
    assert after["sean pedulla"]["tm"] == "SAC"
    assert after["sean pedulla"]["d"].startswith("Sean Pedulla (SAC)")
    # a file stamped with another season keeps its teams
    before["_meta"]["season"] = "2025-26"
    f.write_text(json.dumps(before, separators=(",", ":")), encoding="utf-8")
    bsm.rerender()
    assert json.loads(f.read_text(encoding="utf-8"))["sean pedulla"]["tm"] == "LAC"


def test_the_search_index_spells_everyone_as_the_site_does():
    nav = json.loads((ROOT / "cache" / "nav_search_v1.json").read_text(encoding="utf-8"))
    rows = nav if isinstance(nav, list) else (nav.get("players") or nav.get("rows") or [])
    names = [r.get("n") if isinstance(r, dict) else r[0] for r in rows]
    assert len(names) > 500
    canon = utils._name_canon_map()
    assert not [n for n in names if n in canon], "a spelling the decisions replace"


def test_an_injury_note_spells_the_players_own_name_as_the_card_does(monkeypatch):
    # a planted roster, so the test never depends on who is signed today
    monkeypatch.setattr(utils, "master_roster_kinds", lambda: {
        "Karim Lopez": "standard", "Brook Lopez": "standard", "Dante Exum": "free_agent",
        "N'Faly Dante": "standard", "Luka Doncic": "standard", "Kristaps Porzingis": "standard",
        "Nikola Djurisic": "free_agent", "Nikola Jokic": "standard"})
    monkeypatch.setattr(utils, "_ROSTER_PLAIN_MEMO", (None, frozenset()))
    r = utils.respell_own_name
    assert r("Nov 6: Porzingis announced", "Kristaps Porziņģis") == \
        "Nov 6: Porziņģis announced"
    assert r("Djurisic (ankle); Jokic said", "Nikola Đurišić") == \
        "Đurišić (ankle); Jokic said"              # nobody else's name
    assert r("Jokicx jokic", "Nikola Jokić") == "Jokicx jokic"   # whole words, as written
    assert r(None, "X") == "" and r("", "X") == ""
    # a namesake word in another player's name stays as the source wrote it
    assert r("Lopez (ankle) is out; Brook Lopez will start. Karim Lopez said",
             "Karim López") == "López (ankle) is out; Brook Lopez will start. Karim López said"
    assert r("Dante Exum (knee) is out. N'Faly Dante was waived.", "Danté Exum") == \
        "Danté Exum (knee) is out. N'Faly Dante was waived."
    assert r("Out Thursday. Lopez will rest.", "Karim López") == "Out Thursday. López will rest."
    # an ordinary capitalized word before the name is English, not a player
    assert r("Dec 8: If Lopez can't go, Brook Lopez starts.", "Karim López") == \
        "Dec 8: If López can't go, Brook Lopez starts."
    assert r("When Doncic returns, said Tuesday Doncic will play", "Luka Dončić") == \
        "When Dončić returns, said Tuesday Dončić will play"
    assert r("Dec 8: Coach said Lopez will play.", "Karim López") == "Dec 8: Coach said López will play."
    # the namesake rule reads the roster it is given
    assert r("Brook Lopez sat.", "Karim López", others=frozenset()) == "Brook López sat."
    src = (ROOT / "pages" / "Rosters.py").read_text(encoding="utf-8")
    assert '"icmt": (respell_own_name(_ij.get("comment"), display_name(name)) or None)' in src


# ── free agents: who can be offered, once each ──────────────────────────────

def test_the_free_agent_pool_lists_each_player_once():
    fas = json.loads((ROOT / "cache" / "fa_pool_v1.json").read_text(encoding="utf-8"))["fas"]
    names = [utils.normalize(x["n"]) for x in fas]
    assert len(names) == len(set(names))
    # the rule the export runs, run here: first row per player, order kept
    rows = [("UTA", "Kevin Love"), ("NYK", "Bruce Brown"), ("UTA", "Kevin Love"),
            ("DEN", "Bruce Brown"), ("MIA", "Kevin Lové")]
    assert utils.first_per_name(rows, lambda r: r[1]) == [("UTA", "Kevin Love"), ("NYK", "Bruce Brown")]
    assert utils.first_per_name([], lambda r: r) == []
    variants = ["C.J. Example", "CJ Example", "Joe Example Jr.", "Joe Example", "Ann Smith-Jones",
                "Ann Smith Jones"]
    assert utils.first_per_name(variants, lambda n: n) == ["C.J. Example", "Joe Example Jr.",
                                                         "Joe Example", "Ann Smith-Jones"]
    # ...and the export calls it on each list it writes, keyed by the NAME,
    # before that list is sorted or indexed
    import ast
    src = (ROOT / "scripts" / "export_fa_spreadsheet.py").read_text(encoding="utf-8")
    calls = {}
    for node in ast.walk(ast.parse(src)):
        if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)
                and getattr(node.value.func, "id", "") == "first_per_name"):
            calls[node.targets[0].id] = (node.lineno, ast.unparse(node.value.args[1]))
    assert calls == {"fa_rows": (calls["fa_rows"][0], "lambda r: r[1]"),
                     "_pool": (calls["_pool"][0], "lambda x: x['n']")}, calls
    lines = src.splitlines()
    first_use = lambda pat: next(i + 1 for i, l in enumerate(lines) if pat in l)
    assert calls["fa_rows"][0] < first_use("fa_rows.sort(")
    assert calls["_pool"][0] < first_use("_by_name = {")


def test_the_trade_machine_offers_only_todays_signable_free_agents():
    rights = utils.free_agent_rights_today()
    for gone in ("Max Shulga", "Tre Scott", "Nikola Djurisic", "Xavier Tillman Sr."):
        assert rights.get(gone) is None, gone                     # abroad
    assert rights.get("Norchad Omier") is None                    # a CLE two-way now
    assert rights.get("Bruce Brown") == "NYK"
    src = (ROOT / "pages" / "Trade_Machine.py").read_text(encoding="utf-8")
    loop = src[src.index('fa_path = _ROOT / "cache" / "fa_pool_v1.json"'):]
    loop = loop[:loop.index('fas.setdefault(ab, [])')]
    assert "_rights = free_agent_rights_today()" in loop
    assert 'if _rights.get(f["n"]) != ab:' in loop


def test_three_players_signed_abroad_are_recorded():
    gone = utils.unavailable_players()
    for nm, since in (("Tre Scott", "2026-07-14"), ("Nikola Djurisic", "2026-03-18"),
                      ("Max Shulga", "2026-08-14")):
        assert gone[nm]["reason"] == "overseas" and gone[nm]["since"] == since, nm


def test_every_roster_row_names_a_real_position():
    """A bare "G" or a blank shows as written on Teams and as a guess on the
    board pages; the sixteen there were filled from Wikipedia on 2026-12-11."""
    import team_suitors as ts
    lines = [l for l in (ROOT / "data" / "master_roster.csv").read_text(encoding="utf-8").splitlines()
             if l.strip() and not l.lstrip().startswith("#")]
    bad = [(r["player"], r["pos"]) for r in csv.DictReader(lines)
           if (r.get("player") or "").strip() and not ts._spot_parts((r.get("pos") or "").strip())]
    assert not bad, bad


def test_search_shows_an_unknown_salary_as_unknown():
    src = (ROOT / "pages" / "Search.py").read_text(encoding="utf-8")
    line = next(l for l in src.splitlines() if l.strip().startswith('"Salary $M": lambda v:'))
    fmt = eval(line.strip()[len('"Salary $M": '):].rstrip(","))
    assert [fmt(v) for v in (0.0, float("nan"), None, 2.5)] == ["—"] * 3 + ["$2.50M"]


# ── a corrupt feed, a split at the seam, a name two players share ────────────

def test_the_corrupt_2003_04_playoff_feed_is_not_used():
    """Each UNTRUSTED_LEAGUE_FEEDS entry is held to its evidence: the file on
    disk short of the minutes its games need, Basketball-Reference's table for
    the same postseason whole."""
    assert ("2003-04", "Playoffs") in utils.UNTRUSTED_LEAGUE_FEEDS
    assert utils.fetch_league_stats("2003-04", "Playoffs").empty
    assert not utils.fetch_league_stats("2002-03", "Playoffs").empty      # only that one

    def shares(df):
        return {t: float((g["MIN"] * g["GP"]).sum() / (g["GP"].max() * 240))
                for t, g in df.groupby("TEAM_ABBREVIATION") if g["GP"].max() >= 3}
    bad = pd.read_parquet(ROOT / "cache" / "league_stats_2003_04_playoff.parquet")
    good = utils.bref_box_scores_on_disk("2003-04", playoffs=True)
    assert shares(bad)["HOU"] < 0.5 and "Kobe Bryant" not in set(bad["PLAYER_NAME"])
    assert all(0.95 <= v <= 1.05 for v in shares(good).values())
    board = pd.read_parquet(utils._raw_disk_path("2003-04", playoffs=True))
    francis = board[board["Player"] == "Steve Francis"].iloc[0]
    assert francis["MPG"] > 40 and "Kobe Bryant" in set(board["Player"])


def test_the_seeding_guard_requires_what_replaces_a_refused_feed(monkeypatch, capsys):
    """The 2003-04 postseason now reads Basketball-Reference's table; if the
    repo does not carry it, Render scrapes on a request path."""
    ccs = _load("_check_cache_seeding", "scripts/check_cache_seeding.py")
    need = f"cache/{utils.bref_stats_path('2003-04', True).name}"
    real = ccs.tracked()
    monkeypatch.setattr(ccs, "tracked", lambda: real - {need})
    assert ccs.main() == 1
    assert need in capsys.readouterr().out.split("FAIL:")[-1]


def test_the_rebuild_tells_two_players_of_one_name_apart():
    rh = _load("_rebuild_history_dupes", "scripts/rebuild_history.py")
    old = pd.DataFrame({"Player": ["Marcus Williams", "Marcus Williams"], "Team": ["NJN", "SAS"],
                        "barrett_score": [9.0, 2.0], "salary": [1e6, 1e6]})
    new = old.assign(barrett_score=[9.1, 2.05])
    c = rh.compare(old, new)
    assert c["max_move"] == pytest.approx(0.1) and rh.verdict(c) == []


def test_no_career_changes_its_spelling_at_the_1996_97_seam():
    """Basketball-Reference supplies every season through 1995-96 and the NBA
    from 1996-97; a career the two sources spell differently was two players
    (Steve Smith and Steven Smith, Clarence and "Clar." Weatherspoon) until
    data/name_canon.csv said otherwise."""
    p = utils._apply_name_canon(pd.read_parquet(utils.all_seasons_path(0)))
    pre = p[p["Season"] == "1995-96"]
    post = set(p[p["Season"] == "1996-97"]["Player"])
    idx = utils.NameIndex({n: n for n in post})
    split = [(n, idx.get(n)) for n in pre["Player"] if n not in post and idx.get(n) and idx.get(n) != n]
    assert not split, split


def test_one_postseason_one_spelling_across_sources():
    """The 2003-04 playoff board comes from Basketball-Reference (accented, and
    its own forms of some names) and the regular season from the NBA: the
    decisions make them one. Legacy groups careers by the exact name, so
    "Manu Ginóbili" was a one-season player beside Manu Ginobili's fourteen."""
    reg = set(utils._apply_name_canon(pd.read_parquet(utils._raw_disk_path("2003-04")))["Player"])
    po = set(utils._apply_name_canon(pd.read_parquet(utils._raw_disk_path("2003-04", playoffs=True)))["Player"])
    for nm in ("Hedo Türkoğlu", "Peja Stojaković", "Nenê", "Darko Miličić", "Manu Ginóbili",
               "Rasho Nesterović", "Zoran Planinić", "Slava Medvedenko", "Michael Sweetney",
               "Wang Zhi-zhi"):
        assert nm in reg and nm in po, nm
    # nobody in the postseason is spelled differently from his regular season
    by_key = {utils.normalize(n): n for n in reg}
    assert not [(n, by_key[utils.normalize(n)]) for n in po
                if utils.normalize(n) in by_key and by_key[utils.normalize(n)] != n]
    idx = utils.NameIndex({n: n for n in reg})
    assert not [n for n in po if idx.get(n) is None], "a postseason name the season never had"


def test_two_sources_name_one_season_the_same():
    """1996-97 is in both Basketball-Reference's table and the NBA's feed. Each
    NBA row, found in Basketball-Reference's by team, games and points, must
    carry the same name once the decisions apply: Basketball-Reference's
    "Isaac Austin" was the NBA's Ike Austin, a career split at the 1996-97
    seam that the name matcher cannot see (Isaac does not stretch to Ike)."""
    canon = utils._name_canon_map()
    c = lambda n: canon.get(str(n), str(n))
    bref = pd.read_parquet(utils.bref_stats_path("1996-97"))
    nba = pd.read_parquet(ROOT / "cache" / "league_stats_1996_97.parquet")
    teams = set(bref["TEAM_ABBREVIATION"].astype(str))
    idx = utils.NameIndex({c(n): c(n) for n in bref["PLAYER_NAME"]})
    differ = []
    for _, r in nba.iterrows():
        if idx.get(c(r["PLAYER_NAME"])):
            continue
        t = utils.resolve_team_code(str(r["TEAM_ABBREVIATION"]), teams)
        twin = bref[(bref["TEAM_ABBREVIATION"] == t) & (bref["GP"] == r["GP"])
                    & ((bref["PTS"] - r["PTS"]).abs() < 0.15)]
        differ.append((r["PLAYER_NAME"], list(twin["PLAYER_NAME"])))
    assert not differ, differ


# ── an unknown salary is unknown: the ladder, the live board, the pages ──────

def _season(rows):
    """(name, score, salary) rows as a ranked frame, through production code."""
    df = pd.DataFrame(rows, columns=["Player", "barrett_score", "salary"]).assign(
        total_min=500.0, Team="XXX")
    return utils.apply_projections(utils.apply_rankings(df))


def test_the_market_ladder_is_made_of_real_salaries():
    """2017-18's restored players sat on the ladder at $0, so the bottom of the
    season was "worth" nothing and Gordon Hayward read $29.7M overpaid."""
    df = _season([("A", 30.0, 30e6), ("B", 20.0, 0.0), ("C", 10.0, 10e6),
                  ("D", 5.0, 5e6), ("E", 1.0, 0.0)]).set_index("Player")
    # priced players are ranked among the priced: A 1st, C 2nd, D 3rd
    assert df.loc["A", "projected_salary"] == 30e6
    assert df.loc["C", "projected_salary"] == 10e6
    assert df.loc["D", "projected_salary"] == 5e6
    # an unpriced player gets the rung his score stands on, and no gap
    assert df.loc["B", "projected_salary"] == 10e6 and df.loc["E", "projected_salary"] == 5e6
    assert df["value_diff"].isna().tolist() == [False, True, False, False, True]
    assert df.loc["D", "value_diff"] == 0.0


def test_a_fully_priced_season_projects_exactly_as_before():
    rows = [(f"P{i}", float(s), float(m) * 1e6) for i, (s, m) in
            enumerate([(40, 50), (35, 3), (35, 20), (20, 20), (10, 1), (-2, 8)])]
    df = _season(rows)
    ladder = sorted((r[2] for r in rows), reverse=True)
    old = [ladder[min(int(r) - 1, len(ladder) - 1)] for r in df["score_rank"]]
    assert df["projected_salary"].tolist() == old
    assert (df["value_diff"] == df["salary"] - df["projected_salary"]).all()


def test_nobody_priced_means_no_market():
    df = _season([("A", 3.0, 0.0), ("B", 1.0, 0.0)])
    assert df["projected_salary"].isna().all() and df["value_diff"].isna().all()


def test_the_live_board_never_carries_a_player_it_cannot_price(monkeypatch):
    """2025-26's rebuilt board keeps 31 unpriced players; carried onto the live
    board they read "$0.00M" and counted as bargains. An older season that
    priced one may still carry him, as it did before his row existed."""
    live, back1, back2 = utils.SEASONS[0], utils.SEASONS[1], utils.SEASONS[2]
    frames = {live: [("Now Playing", 20.0, 5e6)],
              back1: [("Priced Back", 12.0, 2e6), ("Unpriced Back", 9.0, 0.0),
                      ("Older Priced", 8.0, 0.0)],
              back2: [("Older Priced", 7.0, 1e6), ("Untracked Old", 6.0, 1e6)]}

    def raw(season, playoffs=False):
        rows = frames.get(season, [])
        return pd.DataFrame(rows, columns=["Player", "barrett_score", "salary"]).assign(
            total_min=500.0, Team="XXX")
    monkeypatch.setattr(utils, "build_raw", raw)
    monkeypatch.setattr(utils, "_raw_disk_exists", lambda s, playoffs=False: True)
    monkeypatch.setattr(utils, "tracked_players", lambda: ("Older Priced", "Unpriced Back"))
    df = utils.build_ranked_blended(live).set_index("Player")
    assert set(df.index) == {"Now Playing", "Priced Back", "Older Priced"}
    assert df.loc["Older Priced", "score_season"] == back2 and (df["salary"] > 0).all()
    assert df["value_diff"].notna().all()


def test_the_cells_say_unknown():
    assert [utils.salary_cell(v) for v in (0, 0.0, None, float("nan"), -1, "x")] == ["—"] * 6
    assert utils.salary_cell(12.345) == "$12.35M" and utils.salary_cell(1.26, places=1) == "$1.3M"
    assert utils.money_cell(float("nan")) == "—" and utils.money_cell(None) == "—"
    assert utils.money_cell(0) == "$0.00M" and utils.money_cell(-5.832) == "$-5.83M"
    assert utils.money_cell(3.2, sign=True) == "$+3.20M"
    # html_table hands a two-argument formatter the row: these must take one
    assert utils.salary_cell.__code__.co_argcount == 1 and utils.money_cell.__code__.co_argcount == 1


def _page_functions(rel, names, **glb):
    """The named top-level functions of a page, exec'd from its source with
    `glb` as their globals: the page itself cannot be imported."""
    import ast
    src = (ROOT / rel).read_text(encoding="utf-8")
    tree = ast.parse(src)
    code = "\n\n".join(ast.get_source_segment(src, n) for n in tree.body
                        if isinstance(n, ast.FunctionDef) and n.name in names)
    ns = dict(glb)
    exec(code, ns)
    missing = [n for n in names if n not in ns]
    assert not missing, (rel, missing)
    return ns


def test_rankings_shows_an_unpriced_player_as_unknown():
    """Run the page's own cell functions on an unpriced row (salary 0, the
    bottom salary rank, a rank gap the data still holds)."""
    import math
    f = _page_functions("pages/Rankings.py",
                        ["_priced", "_fmt_salary_rs", "_fmt_salary_rank", "_fmt_rank_diff",
                         "_hsty_salary", "_hsty_rankdiff", "_hsty_rankdiff_priced"],
                        normalize=utils.normalize, _rookie_scale={"rookie guy"})
    unpriced = {"Player": "Rookie Guy", "Salary": 0.0}
    priced = {"Player": "Rookie Guy", "Salary": 1.2}
    for v in (0.0, float("nan"), None):
        assert f["_fmt_salary_rs"](v, {"Player": "X", "Salary": v}) == "—"
    assert f["_fmt_salary_rs"](1.2, priced).startswith("$1.20M<sup")       # rookie scale: RS mark
    assert f["_fmt_salary_rank"](73, unpriced) == "—" and f["_fmt_salary_rank"](5.0, priced) == "5"
    assert f["_fmt_rank_diff"](70, unpriced) == "—" and f["_fmt_rank_diff"](-3.0, priced) == "-3"
    assert f["_hsty_salary"](0.0, unpriced) == "" and "purple" in f["_hsty_salary"](1.2, priced)
    assert f["_hsty_rankdiff_priced"](70, unpriced) == "" and f["_hsty_rankdiff_priced"](70, priced)
    assert not f["_priced"]({"Salary": math.nan}) and f["_priced"]({"Salary": 0.01})
    # ...and both tables that can list an unpriced player use them
    src = (ROOT / "pages" / "Rankings.py").read_text(encoding="utf-8")
    for used in ('"Salary Rank": _fmt_salary_rank,', '"Salary Rank":   _fmt_salary_rank,',
                 '"Rank Diff": _fmt_rank_diff,', '"Rank Diff":     _fmt_rank_diff,',
                 '"Δ Market": money_cell,', '"Δ Market":      money_cell,',
                 '"Rank Diff": _hsty_rankdiff_priced,', '"Rank Diff":     _hsty_rankdiff_priced,'):
        assert src.count(used) == 1, used
    assert src.count('"Salary": _fmt_salary_rs,') + src.count('"Salary":        _fmt_salary_rs,') == 2
    # the steal and overpay cards, when nobody left is priced, print no "$nanM"
    heroes = src[src.index("_no_pay_sub = "):src.index("with h4:")]
    assert heroes.count("    if _value_pool.empty:\n") == 2 and heroes.count("_no_pay_sub),") == 2


def test_legacy_and_the_hub_show_an_unknown_salary_as_unknown():
    legacy = (ROOT / "pages" / "Legacy.py").read_text(encoding="utf-8")
    # the arc, the all-time rankings and the team rush table
    assert legacy.count('"Salary $M": salary_cell') == 3
    assert legacy.count('"Δ Market $M": money_cell') == 2
    assert 'lambda v: f"${v:.2f}M", "Δ Market $M": lambda v: f"${v:.2f}M"' not in legacy
    app = (ROOT / "app.py").read_text(encoding="utf-8")
    for used in ('"Salary": lambda v: salary_cell(v, places=1)},',
                 '"Top Salary": lambda v: salary_cell(v, places=1),',
                 'y=_mine["salary"].where(_mine["salary"] > 0) / 1e6'):
        assert app.count(used) == 1, used


def test_team_analysis_values_only_priced_players():
    """2014-15 Washington: Nene was the best value at -$5.83M on a $0 salary
    the sources put at $13.0M. Run the page's own aggregation lines."""
    src = (ROOT / "pages" / "Team_Analysis.py").read_text(encoding="utf-8")
    start = src.index("_priced = df[\"salary\"] > 0")
    agg = src[start:src.index("_chart_grp = team_grp[", start)]
    best = src[src.index("_valued = df["):src.index("team_tbl = team_grp.drop(")]
    df = _season([("Nene", 9.0, 0.0), ("John Wall", 20.0, 14.75e6), ("Bench", 2.0, 1e6),
                  ("Star", 25.0, 20e6)]).assign(Team=["WAS", "WAS", "WAS", "XXX"])
    ns = {"df": df, "pd": pd}
    exec(agg + "\n" + best, ns)
    was = ns["team_grp"].set_index("Team").loc["WAS"]
    assert was["actual_payroll"] - was["proj_payroll"] == pytest.approx(was["net_delta"])
    assert ns["best_player"]["WAS"] != "Nene" and ns["_n_unpriced"] == 1


# ── Basketball-Reference's salary tables: per team where a name is shared ───

def test_a_name_two_team_pages_price_differently_is_priced_through_the_team(monkeypatch):
    """1998-99: the Clippers' Charles Smith ($677,080) and the Spurs' Charles
    Smith ($4,375,143, who did not play). Keyed by name, the Clipper got the
    Spur's salary."""
    pages = {"LAC": [("Charles Smith", 677_080.0), ("Maurice Taylor", 1e6)],
             "SAS": [("Charles Smith", 4_375_143.0), ("Tim Duncan", 3e6)],
             "PHO": [("Traded Guy", 2e6)], "NYK": [("Traded Guy", 2e6)]}
    monkeypatch.setattr(utils, "_bref_team_abbrs", lambda y: sorted(pages))
    monkeypatch.setattr(utils, "_bref_team_salaries", lambda abbr, y: pages[abbr])
    monkeypatch.setattr(utils.time, "sleep", lambda s: None)
    table, missing = utils.scrape_bref_salaries("1998-99")
    assert missing == [] and table["charles smith"] == {"LAC": 677_080.0, "SAS": 4_375_143.0}
    assert table["traded guy"] == {"NYK": 2e6, "PHO": 2e6}      # every name keeps its teams
    at = utils.bref_salary_lookup(table)
    assert at("Charles Smith", "LAC") == 677_080.0 and at("Charles Smith", "SAS") == 4_375_143.0
    # two of that name on the floor and a page that is neither's: unknown
    assert at("Charles Smith") is None and at("Charles Smith", "2TM") is None
    assert at("Traded Guy", "PHX") == 2e6             # either team-code dialect
    assert utils.bref_salary_lookup({"x y": {"PHO": 1.0, "BOS": 2.0}})("X Y", "PHX") == 1.0
    # pages that disagree and are none of his teams': unknown (1997-98's
    # Clipper Charles Smith was on no page; the larger one was the Spur's)
    clipper = utils.bref_salary_lookup({"charles smith": {"MIA": 619_200.0, "SAS": 3_957_143.0}})
    assert clipper("Charles Smith", "LAC", sole=True) is None
    # the teams he played for decide a traded player's row (1985-86 Eddie
    # Johnson, ATL and CLE, against the Kings' Eddie Johnson's page)
    traded = utils.bref_salary_lookup({"eddie johnson": {"ATL": 275_000.0, "SAC": 325_000.0}})
    assert traded("Eddie Johnson", "2TM", sole=True, teams={"ATL", "CLE"}) == 275_000.0
    assert traded("Eddie Johnson", "2TM", sole=True) is None
    assert traded("Eddie Johnson", "2TM", teams={"ATL", "CLE"}) is None      # not the only one
    both = utils.bref_salary_lookup({"doc rivers": {"NYK": 1_405_000.0, "SAS": 109_750.0}})
    assert both("Doc Rivers", "2TM", sole=True, teams={"NYK", "SAS"}) == 1_405_000.0  # his biggest
    assert both("Doc Rivers", "SAS", sole=True) == 109_750.0                  # his own team first
    agree = utils.bref_salary_lookup({"x y": {"A": 5.0, "B": 0.0}})           # one real figure
    assert agree("X Y", "C", sole=True) == 5.0 and agree("X Y", "C") is None
    # Washington: "WSB" on Basketball-Reference's pages through 1996-97, "WAS" in the feed
    bullets = utils.bref_salary_lookup({"chris webber": {"WSB": 5e6, "GSW": 1e6}})
    assert bullets("Chris Webber", "WAS") == 5e6


def test_a_page_that_lists_a_player_at_zero_says_nothing_about_his_pay(monkeypatch):
    """2017-18: Milwaukee's page lists Joel Bolomboy (a two-way) at $0, Utah's
    at $1,312,611; the $0 on his own team's page won, and he lost his salary."""
    pages = {"MIL": [("Joel Bolomboy", 0.0), ("Camp Cut", 0.0)], "UTA": [("Joel Bolomboy", 1_312_611.0)]}
    monkeypatch.setattr(utils, "_bref_team_abbrs", lambda y: sorted(pages))
    monkeypatch.setattr(utils, "_bref_team_salaries", lambda abbr, y: pages[abbr])
    monkeypatch.setattr(utils.time, "sleep", lambda s: None)
    table, _ = utils.scrape_bref_salaries("2017-18")
    assert table == {"joel bolomboy": {"UTA": 1_312_611.0}}
    # tables saved before carry such $0s: the lookup reads them as nothing
    saved = utils.bref_salary_lookup({"joel bolomboy": {"MIL": 0.0, "UTA": 1_312_611.0},
                                      "camp cut": 0.0, "two zeros": {"A": 0.0, "B": 0.0}})
    assert saved("Joel Bolomboy", "MIL", sole=True) == 1_312_611.0
    assert saved("Joel Bolomboy", "MIL") is None          # another of that name may be the Buck
    assert saved("Camp Cut", "MIL", sole=True) is None and saved("Two Zeros", "A", sole=True) is None


def test_a_rate_limit_partway_keeps_the_teams_already_read(monkeypatch, tmp_path):
    pages = {"AAA": [("Ann Able", 1e6)], "BBB": None, "CCC": [("Cy Cole", 3e6)]}

    def team(abbr, y):
        if pages[abbr] is None:
            raise RuntimeError("BBRef rate-limited")
        return pages[abbr]
    monkeypatch.setattr(utils, "_bref_team_abbrs", lambda y: sorted(pages))
    monkeypatch.setattr(utils, "_bref_team_salaries", team)
    monkeypatch.setattr(utils.time, "sleep", lambda s: None)
    with pytest.raises(utils.BrefRateLimited) as e:
        utils.scrape_bref_salaries("2003-04")
    assert isinstance(e.value, RuntimeError)
    assert e.value.table == {"ann able": {"AAA": 1e6}} and e.value.missing == ["BBB", "CCC"]
    # fetch_bref_salaries serves that part over what an earlier run kept, and writes nothing
    monkeypatch.setattr(utils, "_dc_path", lambda name: tmp_path / name)
    pkl = tmp_path / "bref_salaries_2003-04.pkl"
    pkl.write_bytes(pickle.dumps({"old guy": 5.0}))
    old = time.time() - 40 * 86_400
    os.utime(pkl, (old, old))
    utils.fetch_bref_salaries.clear()
    try:
        assert utils.fetch_bref_salaries("2003-04") == {"old guy": 5.0, "ann able": {"AAA": 1e6}}
        assert pickle.loads(pkl.read_bytes()) == {"old guy": 5.0}
    finally:
        utils.fetch_bref_salaries.clear()


def test_a_salary_join_goes_through_the_spelling_decisions(monkeypatch):
    """The restored seasons kept Steven Smith, "Clar." Weatherspoon and Nene at
    no salary while the tables held Steve Smith, Clarence Weatherspoon and
    Nene Hilario: the decisions were applied only after pricing."""
    monkeypatch.setattr(utils, "_name_canon_map", lambda: {
        "Steve Smith": "Steven Smith", "Clar. Weatherspoon": "Clarence Weatherspoon",
        "Nene Hilario": "Nenê", "Nene": "Nenê"})
    keys = utils.salary_canon_keys()
    assert keys == {"steve smith": "steven smith", "clar. weatherspoon": "clarence weatherspoon",
                    "nene hilario": "nene"}                    # accents alone are no decision
    at = utils.bref_salary_lookup({"steve smith": 8.1e6, "clarence weatherspoon": 4.5e6,
                                   "nene hilario": 13e6, "gary trent jr.": 2e6, "gary trent": 7e6})
    assert at("Steven Smith", sole=True) == 8.1e6 and at("Clar. Weatherspoon", sole=True) == 4.5e6
    assert at("Nene", sole=True) == 13e6 and at("Nenê", sole=True) == 13e6
    assert at("Gary Trent", sole=True) == 7e6 and at("Gary Trent Jr.", sole=True) == 2e6   # exact first
    assert utils.salary_name_key("Steve Smith", keys) == utils.salary_name_key("Steven Smith", keys)
    src = (ROOT / "utils.py").read_text(encoding="utf-8")
    body = src[src.index("def _build_raw_live("):]
    body = body[:body.index("\ndef ", 10)]
    assert "sal_lookup = ({salary_name_key(n, _skeys): s" in body
    assert "lambda n: sal_lookup.get(salary_name_key(n, _skeys))" in body
    assert "[_bref_at(n, t, sole=_count.get(k, 0) == 1, teams=_stints.get(k)," in body


def test_the_rebuild_reports_an_empty_rebuild_and_holds_a_new_board_to_its_shape():
    rh = _load("_rebuild_history_empty", "scripts/rebuild_history.py")
    old = pd.DataFrame({"Player": ["Ann Able"], "barrett_score": [1.0], "salary": [1e6]})
    for empty in (pd.DataFrame(), pd.DataFrame({"x": []})):
        c = rh.compare(old, empty)
        assert c["empty"] and rh.verdict(c) == [
            "the rebuild returned no players (feed and Basketball-Reference both empty)"]
    teams = [f"T{i:02d}" for i in range(16)]
    new = pd.DataFrame({"Player": [f"P{i}" for i in range(160)], "Team": teams * 10,
                        "barrett_score": 1.0, "salary": 1e6})
    c = rh.compare(None, new)
    assert c["new_board"] and c["rows"] == (0, 160) and rh.verdict(c) == []
    assert rh.verdict(rh.compare(None, new[new["Team"] != "T00"]))       # 15 teams
    assert rh.verdict(rh.compare(None, new.head(100)))                    # too few rows


def test_a_failed_position_scrape_keeps_the_saved_table(monkeypatch, tmp_path):
    """A local run with the network off blanked two tracked position tables
    (2015, 2018): the background refresh saved its empty result, and an empty
    table reads as no cache, so every later request scraped."""
    monkeypatch.setattr(utils, "_dc_path", lambda name: tmp_path / name)
    pkl = tmp_path / "bref_positions_2018_v3.pkl"
    pkl.write_bytes(pickle.dumps({"joe smith": "Forward", "ann able": "Guard"}))
    before = pkl.read_bytes()

    def down(*a, **k):
        raise utils.requests.ConnectionError("no network")
    monkeypatch.setattr(utils.requests, "get", down)
    refresh = utils.fetch_bref_positions.__wrapped__
    assert refresh(2018, 3, True) == {"joe smith": "Forward", "ann able": "Guard"}
    assert pkl.read_bytes() == before
    gone = tmp_path / "bref_positions_2019_v3.pkl"                 # nothing saved: nothing written
    assert refresh(2019, 3, True) == {} and not gone.exists()


def test_basketball_reference_names_on_disk_read_as_written():
    """22 box-score tables (1981-82 to 1995-96) were scraped while requests
    read Basketball-Reference's charset-less pages as latin-1: 53 names are
    mojibake on disk ("PÃ©tur GuÃ°mundsson"). Repaired on read."""
    fix = utils.undo_latin1_mojibake
    assert fix("PÃ©tur GuÃ°mundsson") == "Pétur Guðmundsson"
    assert fix("DraÅ¾en PetroviÄ\u0087") == "Dražen Petrović"
    for ok in ("José Ortiz", "Nikola Đurišić", "Michael Jordan", "", "Nenê"):
        assert fix(ok) == ok                        # correct names pass through
    import re
    mark = re.compile("[ÃÄÅÂ]")
    for season, po in (("1990-91", False), ("1995-96", True), ("1985-86", False)):
        names = list(utils.bref_box_scores_on_disk(season, playoffs=po)["PLAYER_NAME"])
        assert not [n for n in names if mark.search(n)], (season, po)
    assert "Dražen Petrović" in set(utils.bref_box_scores_on_disk("1990-91")["PLAYER_NAME"])
    src = (ROOT / "utils.py").read_text(encoding="utf-8")
    body = src[src.index("def fetch_bref_player_stats("):]
    assert "return bref_names_repaired(cached)" in body[:body.index("\ndef ", 10)]


def test_an_accented_career_before_1996_97_has_its_box_scores(monkeypatch):
    """Search's fast path reads those tables: with mojibake on disk, Drazen
    Petrovic's four seasons before 1993-94 matched nobody."""
    def no_build(*a, **k):
        raise RuntimeError("the career test reached a builder")

    def disk_feed(season, season_type="Regular Season"):
        tag = "_playoff" if season_type == "Playoffs" else ""
        f = ROOT / "cache" / f"league_stats_{season.replace('-', '_')}{tag}.parquet"
        return pd.read_parquet(f) if f.exists() else pd.DataFrame()
    monkeypatch.setattr(utils, "fetch_league_stats", disk_feed)
    for fn in ("build_raw", "apply_rankings", "fetch_bref_player_stats"):
        monkeypatch.setattr(utils, fn, no_build)
    utils.fetch_player_full_career.clear()
    try:
        df = utils.fetch_player_full_career("Dražen Petrović")
    finally:
        utils.fetch_player_full_career.clear()
    seasons = set(df["Season"])
    assert {"1989-90", "1990-91", "1991-92", "1992-93"} <= seasons, sorted(seasons)
    assert (df.set_index("Season").loc["1992-93", "PTS"]) > 20


def test_the_build_tells_the_lookup_who_is_the_only_player_of_his_name():
    src = (ROOT / "utils.py").read_text(encoding="utf-8")
    body = src[src.index("def _build_raw_live("):]
    body = body[:body.index("\ndef ", 10)]
    assert '_keys = stats["PLAYER_NAME"].map(lambda n: salary_name_key(n, _skeys))' in body
    assert "[_bref_at(n, t, sole=_count.get(k, 0) == 1, teams=_stints.get(k)," in body


def test_the_rebuild_refuses_a_board_where_one_player_loses_his_salary():
    """A COUNT of priced rows can rise while a player loses his salary: 2004-05
    went 434 -> 438 priced and still dropped Eddie House's $563,327."""
    rh = _load("_rebuild_history_lost", "scripts/rebuild_history.py")
    old = pd.DataFrame({"Player": ["Ann Able", "Bob Baker", "Cy Cole"], "barrett_score": [9.0, 5.0, 3.0],
                        "salary": [1e6, 2e6, 0.0]})
    new = old.assign(salary=[1e6, 0.0, 3e6])                 # Bob lost his, Cy gained one
    c = rh.compare(old, new)
    assert c["priced"] == (2, 2) and c["lost_price"] == ["Bob Baker"]
    assert any("lost a salary" in w for w in rh.verdict(c))


def test_reused_salary_tables_are_only_the_ones_this_scrape_recorded(monkeypatch, tmp_path):
    rh = _load("_rebuild_history_manifest", "scripts/rebuild_history.py")
    cache, partial = tmp_path / "cache", tmp_path / "partial"
    cache.mkdir()
    monkeypatch.setattr(utils, "_dc_path", lambda name: cache / name)
    monkeypatch.setattr(utils.time, "sleep", lambda s: None)
    # a fresh-looking table nobody recorded is never reused
    utils._pkl_save(cache / "bref_salaries_2003-04.pkl", {"old guy": 5.0})
    assert rh.saved_table("2003-04", partial) is None and rh.saved_table("2003-04", None) is None
    # a complete scrape is recorded and reused; a partial one is reused AS partial
    monkeypatch.setattr(utils, "scrape_bref_team_rows",
                        lambda season, abbrs=None: ({"AAA": [("Ann Able", 1e6)]}, []))
    assert rh.salary_table("2003-04", partial) == ({"ann able": {"AAA": 1e6}}, [])
    assert rh.saved_table("2003-04", partial) == ({"ann able": {"AAA": 1e6}}, [])
    monkeypatch.setattr(utils, "scrape_bref_team_rows",
                        lambda season, abbrs=None: ({"AAA": [("Cy Cole", 2e6)]}, ["BBB"]))
    table, missing = rh.salary_table("1986-87", partial)
    assert missing == ["BBB"] and rh.saved_table("1986-87", partial) == (table, ["BBB"])
    # a table put back over the recorded one (a restore from git, a copy) is
    # not the one recorded, whatever its timestamp
    utils._pkl_save(cache / "bref_salaries_2003-04.pkl", {"charles smith": 4_375_143.0})
    assert rh.saved_table("2003-04", partial) is None
    utils._pkl_save(cache / "bref_salaries_2003-04.pkl", {"ann able": {"AAA": 1e6}})   # the recorded bytes again
    assert rh.saved_table("2003-04", partial) == ({"ann able": {"AAA": 1e6}}, [])
    m = json.loads((partial / "manifest.json").read_text(encoding="utf-8"))
    m["2003-04"]["at"] = time.time() - 2 * 86_400                  # older than a day
    (partial / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    assert rh.saved_table("2003-04", partial) is None


def test_a_salaries_only_run_reports_a_partial_season_as_partial(monkeypatch, tmp_path, capsys):
    rh = _load("_rebuild_history_partial", "scripts/rebuild_history.py")
    monkeypatch.setattr(rh, "lock_down", lambda: None)
    monkeypatch.setattr(rh, "salary_table", lambda season, partial_dir=None: (
        ({"x y": 1.0}, ["GSW", "LAC"]) if season == "1986-87" else ({"x y": 1.0}, [])))
    monkeypatch.setattr(sys, "argv", ["rebuild_history.py", "--salaries-only", "--seasons",
                                      "1986-87", "1987-88", "--partial-dir", str(tmp_path)])
    assert rh.main() == 2
    out = capsys.readouterr().out
    assert "done: 1 of 2 seasons OK" in out and "PARTIAL 1986-87: no answer from GSW, LAC" in out


def test_a_rank_gap_compares_priced_players_only():
    """1990-91's Duane Ferrell read Rank Diff -174 ("overpaid") beside a market
    gap of -$0.40M: the gap counted every unpriced player above him."""
    df = _season([("U1", 30.0, 0.0), ("U2", 25.0, 0.0), ("Cheap", 20.0, 10e6),
                  ("Dear", 10.0, 30e6)]).set_index("Player")
    assert df.loc["Cheap", "rank_diff"] == 1 and df.loc["Dear", "rank_diff"] == -1
    assert df.loc["Cheap", "value_diff"] < 0 < df.loc["Dear", "value_diff"]      # they agree
    assert df.loc[["U1", "U2"], ["salary_rank", "rank_diff"]].isna().all().all()
    assert df.loc["U1", "score_rank"] == 1                    # the score rank still counts everyone
    full = _season([("A", 30.0, 5e6), ("B", 20.0, 9e6)])     # fully priced: integers, as before
    assert str(full["salary_rank"].dtype).startswith("int") and list(full["rank_diff"]) == [1, -1]


def test_a_cell_that_shows_a_dash_sorts_as_unknown(monkeypatch):
    out = []
    monkeypatch.setattr(utils.st, "markdown", lambda body, **k: out.append(body))
    df = pd.DataFrame({"Player": ["A", "B", "C"], "Salary": [0.0, 2.5, float("nan")],
                       "Score": [1.0, 2.0, 3.0]})
    utils.html_table(df, formatters={"Salary": utils.salary_cell}, numeric={"Salary", "Score"})
    cells = re.findall(r'<td data-v="([^"]*)"[^>]*>([^<]*)</td>', out[0])
    salary = [(v, d) for v, d in cells if d in ("—", "$2.50M")]
    assert salary == [("", "—"), ("2.5", "$2.50M"), ("", "—")]
    assert ("3.0", "3.0") in cells                                     # other numbers untouched


def test_team_analysis_shows_a_team_nobody_priced_as_unknown():
    """1994-95, before the salary tables were re-scraped: 23 of 29 teams had
    nobody priced and printed "nan" for Best and Worst Value and $0.0M as
    their payroll. Run the page's own lines on such a season."""
    src = (ROOT / "pages" / "Team_Analysis.py").read_text(encoding="utf-8")
    start = src.index("_priced = df[\"salary\"] > 0")
    agg = src[start:src.index("_chart_grp = team_grp[", start)]
    agg += src[src.index("_chart_grp = team_grp["):].split("\n", 1)[0] + "\n"
    best = src[src.index("_valued = df["):src.index("team_tbl = team_grp.drop(")]
    face = src[src.index("def _face_cell(v):"):src.index("html_table(", src.index("def _face_cell(v):"))]
    df = _season([("A", 9.0, 0.0), ("B", 20.0, 0.0), ("C", 15.0, 5e6), ("D", 3.0, 1e6)]).assign(
        Team=["SEA", "SEA", "LAL", "LAL"])
    ns = {"df": df, "pd": pd, "html": __import__("html"), "face_img": lambda n, c: ""}
    exec(agg + "\n" + best + "\n" + face, ns)
    g = ns["team_grp"].set_index("Team")
    assert g.loc["SEA", ["actual_payroll", "proj_payroll", "net_delta"]].isna().all()
    assert list(ns["team_grp"]["Team"]) == ["LAL", "SEA"]            # unknown sorts last
    assert list(ns["_chart_grp"]["Team"]) == ["LAL"]                 # and gets no bar
    shown = ns["team_grp"]["Team"].map(ns["best_player"])           # what the table maps
    assert [ns["_face_cell"](v) for v in shown][1] == "—"
    assert ns["_face_cell"]("C").endswith("C")
    assert "SEA" not in ns["best_player"] and ns["best_player"]["LAL"] in ("C", "D")


def test_no_position_scrape_for_a_year_espn_does_not_cover(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("ESPN was asked for a year before 1999-2000")
    monkeypatch.setattr(utils.requests, "get", boom)
    assert utils.fetch_bref_positions.__wrapped__(1995, 3, True) == {}
    assert utils.fetch_bref_positions.__wrapped__(1981, 3) == {}


def test_the_rebuild_reads_a_garbled_old_name_as_the_same_player():
    rh = _load("_rebuild_history_moji", "scripts/rebuild_history.py")
    old = pd.DataFrame({"Player": ["Gheorghe MureÈ\u0099an"], "barrett_score": [9.0], "salary": [1e6]})
    new = pd.DataFrame({"Player": ["Gheorghe Mureșan"], "barrett_score": [9.0], "salary": [1e6]})
    assert rh.verdict(rh.compare(old, new)) == []



def test_no_board_is_built_from_a_partial_salary_table(monkeypatch, tmp_path, capsys):
    """Render seeds a board's NAME once, so a board priced from a partial table
    (1986-87: six teams' pages carry none) could never be replaced."""
    rh = _load("_rebuild_history_partial_board", "scripts/rebuild_history.py")
    monkeypatch.setattr(rh, "lock_down", lambda: None)
    monkeypatch.setattr(rh, "salary_table", lambda season, partial_dir=None: ({"x y": 1.0}, ["GSW"]))
    plain = tmp_path / "plain.parquet"
    plain.write_bytes(b"x")
    monkeypatch.setattr(rh, "plain_path", lambda season, playoffs: plain)

    def never(*a, **k):
        raise AssertionError("a board was rebuilt from a partial table")
    monkeypatch.setattr(rh, "rebuild", never)
    monkeypatch.setattr(rh, "served_board", lambda season, playoffs: (None, None))
    monkeypatch.setattr(rh.time, "sleep", lambda s: None)
    monkeypatch.setattr(sys, "argv", ["rebuild_history.py", "--seasons", "1986-87", "--regular-only",
                                      "--no-write"])
    assert rh.main() == 1
    assert "[1986-87] NOT WRITTEN: salary table partial (no answer from GSW)" in capsys.readouterr().out


def test_a_repaired_name_gets_the_players_real_id():
    """The ids of the mojibake rows were resolved from the garbled names, so
    the player list never found them: Toni Kukoc's three seasons before
    1996-97 sat under a synthetic id while his other ten are 389."""
    df = pd.DataFrame({"PLAYER_NAME": ["Toni Kuko\u00c4\u008d", "Michael Jordan"],
                       "PLAYER_ID": [-801548394, 893]})
    out = utils.bref_names_repaired(df.copy())
    assert list(out["PLAYER_NAME"]) == ["Toni Kuko\u010d", "Michael Jordan"]
    assert list(out["PLAYER_ID"]) == [389, 893]
    board = utils.bref_box_scores_on_disk("1994-95")
    assert board.loc[board["PLAYER_NAME"] == "Toni Kuko\u010d", "PLAYER_ID"].tolist() == [389]


def test_a_traded_players_teams_come_from_basketball_reference_stints():
    assert utils.traded_stint_teams("1985-86")[utils.salary_name_key("Eddie Johnson")] == {"ATL", "CLE"}
    assert utils.traded_stint_teams("1994-95")[utils.salary_name_key("Doc Rivers")] == {"NYK", "SAS"}
    src = (ROOT / "utils.py").read_text(encoding="utf-8")
    body = src[src.index("def _build_raw_live("):]
    body = body[:body.index("\ndef ", 10)]
    assert "_bref_at(n, t, sole=_count.get(k, 0) == 1, teams=_stints.get(k)," in body
    # ESPN's list has no team: two of one name in a finished season go to the per-team pages
    assert "if season == SEASONS[0] or _name_count.get(salary_name_key(n, _skeys), 0) < 2 else None)" in body


# ── the third review: the real salary chain, run; the cells and sorts ───────

def test_a_finished_seasons_salary_chain_runs_as_described(monkeypatch):
    """_build_raw_live itself, on 2007-08's own feed, with the salary sources
    planted and nothing written: ESPN's two nameless "Marcus Williams" rows
    never pay either namesake, Basketball-Reference's per-team pages do; a
    spelling decision joins a table's spelling to the feed's; a player no
    source prices stays, at 0 (unknown)."""
    feed = pd.read_parquet(ROOT / "cache" / "league_stats_2007_08.parquet")
    keep = pd.concat([feed[feed["PLAYER_NAME"] == "Marcus Williams"],
                      feed[(feed["PLAYER_NAME"] != "Marcus Williams") & (feed["GP"] >= 60)].head(88)]).copy()
    assert (keep["PLAYER_NAME"] == "Marcus Williams").sum() == 2
    names = [n for n in keep["PLAYER_NAME"] if n != "Marcus Williams"]
    renamed, unpriced = names[0], names[1]
    espn = pd.DataFrame({"name": ["Marcus Williams", "Marcus Williams"] + names[2:],
                         "salary": [1_180_200.0, 50_254.0] + [2e6] * len(names[2:])})
    bref = {"marcus williams": {"NJN": 1_180_200.0, "SAS": 50_254.0},
            "table spelling": 3_333_000.0}
    monkeypatch.setattr(utils, "_name_canon_map", lambda: {"Table Spelling": renamed})
    monkeypatch.setattr(utils, "fetch_league_stats", lambda s, t="Regular Season": keep.copy())
    monkeypatch.setattr(utils, "fetch_salaries", lambda y: espn.copy())
    monkeypatch.setattr(utils, "fetch_hoopshype_salaries", lambda s: {})
    monkeypatch.setattr(utils, "fetch_bref_salaries", lambda s: dict(bref))
    monkeypatch.setattr(utils, "_merge_provisional_box_scores", lambda st, s: st)
    monkeypatch.setattr(utils, "fetch_dlebron", lambda s: {})
    monkeypatch.setattr(utils, "fetch_defense_blend", lambda s: {})
    written = {}
    monkeypatch.setattr(utils, "_atomic_to_parquet", lambda df, path: written.setdefault("df", df.copy()))
    out = utils._build_raw_live("2007-08")
    assert len(out) == len(keep)                                   # nobody dropped
    sal = {(r["Player"], r["Team"]): r["salary"] for _, r in out.iterrows()}
    assert sal[("Marcus Williams", "NJN")] == 1_180_200.0          # his team's page
    assert sal[("Marcus Williams", "LAC")] == 0.0                  # on no page: unknown, not ESPN's last row
    assert sal[(renamed, keep.loc[keep["PLAYER_NAME"] == renamed, "TEAM_ABBREVIATION"].iloc[0])] == 3_333_000.0
    assert sal[(unpriced, keep.loc[keep["PLAYER_NAME"] == unpriced, "TEAM_ABBREVIATION"].iloc[0])] == 0.0
    assert written and len(written["df"]) == len(keep)
    # ...and the live season drops what it cannot price, a $0 included
    src = (ROOT / "utils.py").read_text(encoding="utf-8")
    body = src[src.index("def _build_raw_live("):]
    body = body[:body.index("\ndef ", 10)]
    assert 'stats = stats[pd.to_numeric(stats["salary"], errors="coerce").fillna(0) > 0]' in body


def test_the_home_boards_exact_zero_gap_is_a_value_and_its_salary_rank_never_crashes():
    import math
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    start = src.index('"+/-": lambda v: (')
    expr = src[start + len('"+/-": '):src.index("),\n", start) + 1]
    fmt = eval(expr)
    assert fmt(0.0) == "$0.0M" and fmt(-3.14) == "-$3.1M" and fmt(2.0) == "+$2.0M"
    assert fmt(float("nan")) == "—" and fmt(None) == "—"
    start = src.index('"SalRank": (')
    sal_rank = src[start + len('"SalRank": '):src.index("else 0),", start) + len("else 0)")]
    for r, want in (({"salary_rank": math.nan}, 0), ({"salary_rank": 12.0}, 12), ({"salary_rank": 7}, 7), ({}, 0)):
        assert eval(sal_rank, {"_r": r, "int": int}) == want


def test_rankings_survives_two_players_of_one_name():
    """2007-08's two Marcus Williamses made a duplicate index, and the page's
    .map raised at a low minutes filter. Run the page's own lines."""
    src = (ROOT / "pages" / "Rankings.py").read_text(encoding="utf-8")
    start = src.index("_one_per_name = df[")
    code = src[start:src.index("\n", src.index("splits_mpg_lookup = ", start))]
    df = pd.DataFrame({"Player": ["Marcus Williams", "Marcus Williams", "Ann Able"], "MPG": [16.1, 3.3, 30.0]})
    ns = {"df": df}
    exec(code, ns)
    assert df["Player"].map(ns["splits_mpg_lookup"]).tolist() == [16.1, 16.1, 30.0]


def test_the_injury_respell_rereads_a_changed_roster(monkeypatch, tmp_path):
    roster = tmp_path / "master_roster.csv"
    roster.write_text("team,player,pos\nMEM,Karim Lopez,F\nLAC,Brook Lopez,C\n", encoding="utf-8")
    monkeypatch.setattr(utils, "_ROSTER_FILE", roster)
    monkeypatch.setattr(utils, "_ROSTER_PLAIN_MEMO", (None, frozenset()))
    r = utils.respell_own_name
    assert r("Robin Lopez sat; Brook Lopez started.", "Karim López") == \
        "Robin López sat; Brook Lopez started."
    roster.write_text("team,player,pos\nMEM,Karim Lopez,F\nLAC,Brook Lopez,C\nMIL,Robin Lopez,C\n",
                      encoding="utf-8")                              # a new stamp: re-read
    assert r("Robin Lopez sat; Brook Lopez started.", "Karim López") == \
        "Robin Lopez sat; Brook Lopez started."
    roster.unlink()                                                 # no roster: no namesakes known
    assert r("Brook Lopez started.", "Karim López") == "Brook López started."


def test_team_analysis_draws_and_prints_only_what_it_knows():
    src = (ROOT / "pages" / "Team_Analysis.py").read_text(encoding="utf-8")
    assert src.count("lambda v: money_cell(v, places=1),") == 3              # Actual, Proj., Net
    assert "fig_teams = px.bar(\n    _chart_grp," in src and "text=_chart_grp[" in src
    drill = src[src.index('"Salary $M":     salary_cell,'):]
    assert drill.index('"Proj. $M":      money_cell,') < 200 and drill.index('"Δ $M":          money_cell,') < 300


def test_rankings_hero_cards_on_a_season_nobody_is_priced():
    """Run the page's own steal/overpaid card lines on an all-unpriced pool."""
    import contextlib
    src = (ROOT / "pages" / "Rankings.py").read_text(encoding="utf-8")
    block = src[src.index("_no_pay_sub = "):src.index("with h4:")]
    # the pool and the steal/overpaid picks, from the page's own lines
    pool_src = src[src.index("_value_pool = df["):src.index("# Most Improved")]
    board = _season([("Cowens", 30.0, 0.0), ("Barry", 25.0, 0.0)])
    pns = {"df": board, "_best_row": board.iloc[0]}
    exec(pool_src, pns)
    assert pns["_value_pool"].empty and pns["_steal_row"] is pns["_best_row"]
    cards = []
    best = pd.Series({"Player": "Dave Cowens", "Team": "BOS", "barrett_score": 30.0, "salary": 0.0,
                      "value_diff": float("nan"), "projected_salary": 4e5})

    class St:
        @staticmethod
        def markdown(body, **k):
            cards.append(body)
    for pool, steal, over in ((pd.DataFrame(), best, best),):
        ns = {"_value_pool": pool, "_steal_row": steal, "_overpaid_row": over, "st": St,
              "h2": contextlib.nullcontext(), "h3": contextlib.nullcontext(),
              "_hero_card": lambda *a: " | ".join(str(x) for x in a)}
        exec(block, ns)
    assert len(cards) == 2 and not any("nan" in c for c in cards)
    assert all("No salary on record" in c for c in cards)
    cards.clear()
    priced = best.copy()
    priced["salary"], priced["value_diff"] = 2e6, -1.5e6
    ns.update({"_value_pool": pd.DataFrame([priced]), "_steal_row": priced, "_overpaid_row": priced})
    exec(block, ns)
    assert "-$1.5M" in cards[0] and "+$-1.5M" in cards[1]



def test_a_synthetic_id_on_an_accented_name_is_re_resolved_on_read():
    """1989-90 is still served from a board built while Basketball-Reference's
    names were mojibake, so Drazen Petrovic sat under an id hashed from the
    garbled name, and the hub's id-keyed career list showed him twice."""
    df = pd.DataFrame({"Player": ["Dra\u017een Petrovi\u0107", "Eddie Johnson", "Unknown Pl\u00e1yer"],
                       "PLAYER_ID": [-954561546, -5, -7]})
    utils._repair_synthetic_ids(df)
    assert df.loc[0, "PLAYER_ID"] == 77845
    assert df.loc[1, "PLAYER_ID"] == -5            # a plain name may be two players: left alone
    assert df.loc[2, "PLAYER_ID"] == utils.bref_player_id("Unknown Pl\u00e1yer") < 0   # stable per name
    src = (ROOT / "utils.py").read_text(encoding="utf-8")
    body = src[src.index("def build_raw("):]
    body = body[:body.index("\ndef ", 10)]
    assert "            _apply_name_canon(cached)\n            _repair_synthetic_ids(cached)\n" in body


def test_the_two_sources_of_2003_04_spell_every_player_alike():
    """The decisions, held against the RAW sources: Basketball-Reference's
    2003-04 playoff table and the NBA's regular-season feed, each read as
    written, then canonicalised here. The rebuilt boards already store the
    canonical spelling, so a test of the boards alone cannot see a decision go
    missing (Manu Ginobili, Stanislav Medvedenko)."""
    canon = utils._name_canon_map()
    c = lambda n: canon.get(str(n), str(n))
    po = {c(n) for n in utils.bref_box_scores_on_disk("2003-04", playoffs=True)["PLAYER_NAME"]}
    reg = {c(n) for n in pd.read_parquet(ROOT / "cache" / "league_stats_2003_04.parquet")["PLAYER_NAME"]}
    assert not sorted(po - reg), sorted(po - reg)


def test_no_career_reads_two_ways_across_the_seam_in_the_raw_sources():
    """Basketball-Reference supplies 1995-96 and the NBA 1996-97, each read as
    written; once the decisions apply, a player in both must be spelled ONE
    way, accents included (Legacy groups by the exact name). Gheorghe Muresan
    was 'Mureșan' to one and 'Muresan' to the other."""
    canon = utils._name_canon_map()
    c = lambda n: canon.get(str(n), str(n))
    before = {c(n) for n in utils.bref_box_scores_on_disk("1995-96")["PLAYER_NAME"]}
    after = {c(n) for n in pd.read_parquet(ROOT / "cache" / "league_stats_1996_97.parquet")["PLAYER_NAME"]}
    by_key = {}
    for n in after:
        by_key.setdefault(utils.normalize(n), set()).add(n)
    two_ways = sorted((n, sorted(by_key[utils.normalize(n)])) for n in before
                      if utils.normalize(n) in by_key and n not in by_key[utils.normalize(n)])
    assert not two_ways, two_ways
