"""All-time Redraft seasons wear the team they were played for.

Barrett, 2026-12-10: "color the all time players by their team that season".

- utils.team_identity: the city and name a season was played under, so a
  1995-96 Sonic is SEA (Sonics green and gold), not OKC; the Bobcats and the
  1996-97 Bullets, whom the feeds write CHA and WAS, are told apart by season.
- utils.primary_team: a traded player's season belongs to the team he played
  the most games for (then minutes, then the later stint), read from
  data/traded_stints.csv (scripts/build_traded_stints.py, Basketball-Reference).
- scripts/build_redraft_alltime.py writes it as `tm` on every season, and the
  board washes the row in that team's colours (utils.HIST_TEAM_HEX for the
  teams that no longer exist by that name).
"""
from __future__ import annotations

import csv
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from utils import (HIST_TEAM_HEX, HIST_TEAM_HEX_2, HIST_TEAM_NAMES,  # noqa: E402
                   NameIndex, TEAM_HEX, TEAM_HEX_2, is_combined_team_code,
                   primary_team, team_identity)
import test_redraft_board as trb  # noqa: E402
import test_trade_machine_summary as tms  # noqa: E402

ALLTIME = ROOT / "cache" / "redraft_alltime_v1.json"
STINTS = ROOT / "data" / "traded_stints.csv"
BUILDER = ROOT / "scripts" / "build_redraft_alltime.py"
RD = ROOT / "templates" / "redraft.html"


def _builder():
    spec = importlib.util.spec_from_file_location("build_redraft_alltime", BUILDER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)          # main() runs only as a script
    return mod


# ── the rules ────────────────────────────────────────────────────────────────

def test_team_identity_is_the_team_of_that_season():
    cases = {
        ("PHO", "1990-91"): "PHX", ("CHO", "2016-17"): "CHA", ("BRK", "2014-15"): "BKN",
        ("chi", "1987-88"): "CHI",
        # the Bobcats, whom both feeds also wrote CHA, then today's Hornets
        ("CHA", "2004-05"): "CHB", ("CHA", "2013-14"): "CHB", ("CHA", "2014-15"): "CHA",
        ("CHH", "1992-93"): "CHH", ("CHA", "1995-96"): "CHH",
        # the 1996-97 Bullets, whom the NBA's feed writes WAS
        ("WAS", "1996-97"): "WSB", ("WAS", "1997-98"): "WAS", ("WSB", "1980-81"): "WSB",
        ("WAS", "1973-74"): "CAP",
        # the New Orleans Hornets are not the Pelicans here
        ("NOH", "2008-09"): "NOH", ("NOK", "2005-06"): "NOK", ("NOP", "2014-15"): "NOP",
        ("SEA", "1995-96"): "SEA", ("NJN", "2002-03"): "NJN", ("VAN", "1999-00"): "VAN",
        # not a team: a traded player's combined row, or nothing
        ("2TM", "1993-94"): None, ("TOT", "1980-81"): None, ("", "1980-81"): None,
        (None, "1980-81"): None, (float("nan"), "1980-81"): None,
    }
    got = {k: team_identity(*k) for k in cases}
    assert got == cases


def test_primary_team_is_the_one_he_played_most_for():
    s = lambda t, g, mp=0: {"team": t, "g": g, "mp": mp}
    assert primary_team([s("ATL", 49, 1687), s("LAC", 25, 948)]) == "ATL"
    assert primary_team([s("LAL", 42), s("DAL", 9)]) == "LAL"
    # games tie: minutes; minutes tie too: the later stint
    assert primary_team([s("A", 10, 300), s("B", 10, 200)]) == "A"
    assert primary_team([s("A", 10, 300), s("B", 10, 300)]) == "B"
    # a team he played for twice counts once, both stints summed
    assert primary_team([s("A", 20), s("B", 30), s("A", 15)]) == "A"
    # strings, as the CSV reads them
    assert primary_team([{"team": "X", "g": "3", "mp": "40"},
                         {"team": "Y", "g": "12", "mp": "300"}]) == "Y"
    assert primary_team([]) is None


def test_the_builder_takes_the_stints_only_when_they_add_up():
    b = _builder()
    ix = NameIndex()
    ix.add("Dominique Wilkins", [
        {"player": "Dominique Wilkins", "team": "ATL", "g": "49", "mp": "1687", "stint": "1"},
        {"player": "Dominique Wilkins", "team": "LAC", "g": "25", "mp": "948", "stint": "2"}])
    ix.add("Tony Twin", b.AMBIGUOUS)
    stints = {"1993-94": ix}
    assert b.season_team("Dominique Wilkins", "1993-94", "2TM", 74, stints) == ("ATL", "stints")
    # games that do not add up to the board's: a namesake, so the board stands
    assert b.season_team("Dominique Wilkins", "1993-94", "LAC", 70, stints) == (
        "LAC", "stints disagree with the board's games")
    assert b.season_team("Tony Twin", "1993-94", "SEA", 60, stints) == (
        "SEA", "ambiguous name in the stints")
    # stayed put: the board's team, in that season's name
    assert b.season_team("Shawn Kemp", "1993-94", "SEA", 79, stints) == ("SEA", "board")
    assert b.season_team("Larry Johnson", "1993-94", "CHH", 51, stints) == ("CHH", "board")
    # a combined row nobody can resolve: no team rather than a wrong one
    assert b.season_team("Nobody Known", "1993-94", "2TM", 60, stints)[0] is None
    assert b.season_team("Nobody Known", "1950-51", "2TM", 60, stints) == (
        None, "no stints for this season")


# ── the data ─────────────────────────────────────────────────────────────────

def _stints():
    with STINTS.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_the_stints_cover_every_season_with_real_teams():
    rows = _stints()
    assert list(rows[0].keys()) == ["season", "player", "bref_id", "stint", "team", "g", "mp"]
    seasons = sorted({r["season"] for r in rows})
    # every season of the all-time pool; more may be added with --seasons
    assert set(f"{y}-{str(y + 1)[-2:]}" for y in range(1973, 2026)) <= set(seasons)
    assert not [r for r in rows if is_combined_team_code(r["team"]) or not r["team"]]
    by = {}
    for r in rows:
        by.setdefault((r["season"], r["bref_id"]), []).append(r)
        assert int(r["g"]) >= 0 and int(r["mp"]) >= 0
    # every traded player has two stints or more, numbered 1..k in order
    for k, st in by.items():
        assert len(st) >= 2, k
        assert [int(r["stint"]) for r in st] == list(range(1, len(st) + 1)), k
    pick = lambda s, pid: [(r["team"], int(r["g"])) for r in by[(s, pid)]]
    assert pick("1993-94", "wilkido01") == [("ATL", 49), ("LAC", 25)]
    assert pick("1994-95", "drexlcl01") == [("POR", 41), ("HOU", 35)]
    assert pick("2024-25", "davisan02") == [("LAL", 42), ("DAL", 9)]


def _alltime():
    return json.loads(ALLTIME.read_text(encoding="utf-8"))["players"]


def test_every_alltime_season_has_a_coloured_team():
    rows = _alltime()
    assert rows and all("tm" in p for p in rows)
    nobody = [(p["n"], p["yr"]) for p in rows if not p["tm"]]
    assert not nobody, nobody
    palette1, palette2 = {**TEAM_HEX, **HIST_TEAM_HEX}, {**TEAM_HEX_2, **HIST_TEAM_HEX_2}
    unknown = sorted({p["tm"] for p in rows if p["tm"] not in palette1 or p["tm"] not in palette2})
    assert not unknown, unknown
    assert set(HIST_TEAM_HEX) == set(HIST_TEAM_HEX_2) == set(HIST_TEAM_NAMES)
    # complete seasons only: through the ladder season, never the one being played
    seasons = sorted({p["yr"] for p in rows})
    assert seasons[0] == "1973-74" and seasons[-1] == "2025-26"
    # no mis-decoded names (the old file had "DraÅ¾en PetroviÄ‡")
    assert not [p["n"] for p in rows if re.search("[\u00c3\u00c5\u00c4][\u0080-\u00ff]", p["n"])]


def test_known_seasons_wear_the_right_team():
    by = {(p["n"], p["yr"]): p["tm"] for p in _alltime()}
    want = {
        ("Michael Jordan", "1987-88"): "CHI",
        ("Kareem Abdul-Jabbar", "1975-76"): "LAL",
        ("David Robinson", "1993-94"): "SAS",
        # traded: the team he played the most games for
        ("Dominique Wilkins", "1993-94"): "ATL",
        ("Clyde Drexler", "1994-95"): "POR",
        ("Anthony Davis", "2024-25"): "LAL",
        ("Kevin Durant", "2022-23"): "BKN",
        ("James Harden", "2021-22"): "BKN",
        ("Luka Dončić", "2024-25"): "LAL",
    }
    got = {k: by.get(k) for k in want}
    assert got == want
    # Traded TWICE (POR 45 games, ATL 1, DET 22), asked of the rule itself: which
    # of his seasons the pool picks moved when 2003-04 got its missing players
    # back (2026-12-11), and the rule does not depend on that.
    b = _builder()
    assert b.season_team("Rasheed Wallace", "2003-04", "DET", 68, b.load_stints()) == ("POR", "stints")
    # teams that no longer exist by that name keep their own identity
    teams = {p["tm"] for p in _alltime()}
    for t in ("SEA", "NJN", "VAN", "KCK", "BUF", "SDC", "NOJ", "NOH", "CHB", "CHH", "WSB"):
        assert t in teams, t
    assert "PHO" not in teams and "BRK" not in teams and "CHO" not in teams


# ── the board ────────────────────────────────────────────────────────────────

def test_the_page_ships_the_historical_palette():
    src = (ROOT / "pages" / "Redraft.py").read_text(encoding="utf-8")
    assert '"colors": {**{a: TEAM_HEX[a] for a in abbrs}, **HIST_TEAM_HEX},' in src
    assert '"colors2": {**{a: TEAM_HEX_2[a] for a in abbrs}, **HIST_TEAM_HEX_2},' in src
    assert '"names": {**{a: names.get(a, a) for a in abbrs}, **HIST_TEAM_NAMES},' in src
    # who holds no roster spot today, keyed by the date the page is served
    assert "def _payload(today: str) -> str:" in src
    assert '_off = roster_status([q["n"] for q in players], today)' in src
    assert 'q["off"] = _off[normalize(q["n"])]' in src
    assert "script_json(_payload(today_et()))" in src


def _run(data, body, tmp_path, name):
    js = "const DATA = " + json.dumps(data) + ";\n" + trb._lift() + "\n" + body
    fp = tmp_path / f"{name}.js"
    fp.write_text(js, encoding="utf-8")
    r = subprocess.run(["osascript", "-l", "JavaScript", str(fp)],
                       capture_output=True, text=True, timeout=180)
    assert r.returncode == 0, f"JavaScriptCore failed:\n{r.stderr[-2000:]}"
    return json.loads(r.stdout.strip())


def _data():
    d = trb._data()
    d["colors"] = {**TEAM_HEX, **HIST_TEAM_HEX}
    d["colors2"] = {**TEAM_HEX_2, **HIST_TEAM_HEX_2}
    d["names"] = {**{a: a for a in TEAM_HEX}, "CHI": "Chicago Bulls", "WAS": "Washington Wizards",
                  **HIST_TEAM_NAMES}
    d["alltime"] = [
        {"n": "MJ", "yr": "1990-91", "bs": 60.0, "sal": 59.0, "tm": "CHI"},
        {"n": "MJ", "yr": "2001-02", "bs": 30.0, "sal": 20.0, "tm": "WAS"},
        {"n": "Kemp", "yr": "1995-96", "bs": 40.0, "sal": 30.0, "tm": "SEA"},
        {"n": "Nobody", "yr": "1980-81", "bs": 10.0, "sal": 1.0, "tm": None},
    ]
    return d


def test_alltime_rows_and_their_seasons_wear_that_seasons_team(tmp_path):
    body = r"""
state.mode = "all"; syncRosters();
const o = {};
let pool = poolPanel();
o.kemp = pool.includes(`<tr data-pick="Kemp|1995-96"${fillOf("SEA")}>`);
o.mjBest = pool.includes(`<tr data-pick="MJ|1990-91"${fillOf("CHI")}>`);
o.nobody = pool.includes(`<tr data-pick="Nobody|1980-81">`);
o.kempTitle = pool.includes(`title="Kemp, 1995-96 Seattle SuperSonics"`);
state.open["MJ"] = true; pool = poolPanel();
o.altWiz = pool.includes(`<tr class="alt" data-pick="MJ|2001-02"${fillOf("WAS")}`);
o.altBulls = pool.includes(`<tr class="alt on" data-pick="MJ|1990-91"${fillOf("CHI")}`);
o.altTitle = pool.includes("Click to use 2001-02 (Washington Wizards) for MJ");
// drafted: the drafting team's colours, as in Today
state.rosters[0][0] = "Kemp|1995-96";
o.slot = teamPanel().includes(`<div class="slot"${fillOf(state.order[0])}`);
o.sea = teamWash("SEA").slice(0, 60);
JSON.stringify(o);
"""
    got = _run(_data(), body, tmp_path, "alltime_rows")
    assert got.pop("sea").startswith("linear-gradient(100deg, rgba(0,88,48,0.26)")
    assert got == {"kemp": True, "mjBest": True, "nobody": True, "kempTitle": True,
                   "altWiz": True, "altBulls": True, "altTitle": True, "slot": True}


def test_an_expanded_season_keeps_its_wash():
    src = RD.read_text(encoding="utf-8")
    assert ".ptable tr.alt{background-color:var(--tintz)}" in src
    # the chosen season's edge is on its first cell, which a phone freezes
    # over the row: an edge drawn on the row would be hidden there
    assert ".ptable tr.alt.on td:first-child{box-shadow:inset 2px 0 0 var(--teal)}" in src
    assert (".ptable tr.alt.on td:first-child{box-shadow:inset 2px 0 0 var(--teal),"
            "inset -1px 0 0 var(--line)}") in src
    assert ".ptable tr.alt.on{box-shadow" not in src
    assert '.ptable tr.alt.on:not([style*="--pw"]){background-color:var(--tintg)}' in src
    # no shorthand left on the rows that carry a wash
    assert not re.search(r"\.ptable tr\.alt[^{]*\{background:", src)
    assert ".ptable .best{color:var(--fg2)}" in src and ".ptable .picked{color:var(--fg1)}" in src


def test_historical_colours_read_at_aa(tmp_path):
    body = "JSON.stringify(Object.fromEntries(Object.keys(DATA.hist).map(t=>[t,teamWash(t)])));\n"
    data = _data()
    data["hist"] = HIST_TEAM_HEX
    washes = _run(data, body, tmp_path, "hist_washes")
    assert set(washes) == set(HIST_TEAM_HEX) and all(washes.values())
    sheen = tms._sheen(RD.read_text(encoding="utf-8"))
    worst = []
    for theme in ("_DARK", "_LIGHT"):
        tok = trb._redraft_tokens(theme)
        for ab, css in washes.items():
            bgs = []
            for under in ("panel", "card"):
                bgs += tms._wash_backdrops(css, tok[under], sheen[theme])
            c1, c2 = tms._rgb(HIST_TEAM_HEX[ab]), tms._rgb(HIST_TEAM_HEX_2[ab])
            dark = c1 if tms._ratio(c1, [0, 0, 0]) <= tms._ratio(c2, [0, 0, 0]) else c2
            bgs.append(tms._mix(dark, tok["panel"], .26))
            for bg in bgs:
                for ink in ("fg1", "fg2"):
                    worst.append((round(tms._ratio(tok[ink], bg), 2), theme, ab, ink))
    worst.sort()
    assert worst[0][0] >= 4.5, worst[:5]


def test_the_builder_keeps_complete_seasons_and_names_its_teams():
    """A rebuild must not add the season being played (its ranks move every
    night and this file is not rebuilt nightly), and every season must leave
    with a team."""
    src = BUILDER.read_text(encoding="utf-8")
    assert 'df = df[df["Season"] <= LADDER_SEASON]' in src
    assert '"tm": tm,' in src
    assert "tm, why = season_team(name, season, r.Team, r.GP, stints)" in src


def _stints_builder():
    spec = importlib.util.spec_from_file_location(
        "build_traded_stints", ROOT / "scripts" / "build_traded_stints.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _totals_page(rows: str, filler: int = 150, wrap: bool = False) -> str:
    fill = "".join(
        f'<tr><td data-stat="name_display" data-append-csv="fill{i:03d}">Filler {i}</td>'
        f'<td data-stat="team_name_abbr">BOS</td><td data-stat="games">10</td>'
        f'<td data-stat="mp">100</td></tr>' for i in range(filler))
    table = ('<table id="totals_stats"><thead><tr><th data-stat="name_display">Player</th></tr></thead>'
             '<tbody><tr class="thead"><th>Player</th></tr>' + rows + fill +
             '<tr><td data-stat="name_display">League Average</td><td data-stat="team_name_abbr"></td></tr>'
             '</tbody></table>')
    return f"<html><body><!--{table}--></body></html>" if wrap else f"<html><body>{table}</body></html>"


def _row(pid, name, team, g, mp):
    return (f'<tr><td data-stat="name_display" data-append-csv="{pid}">{name}</td>'
            f'<td data-stat="team_name_abbr">{team}</td><td data-stat="games">{g}</td>'
            f'<td data-stat="mp">{mp}</td></tr>')


def test_the_stints_parser_reads_a_totals_page():
    st = _stints_builder()
    rows = (_row("wilkido01", "Dominique Wilkins*", "2TM", 74, 2635)
            + _row("wilkido01", "Dominique Wilkins*", "ATL", 49, 1687)
            + _row("wilkido01", "Dominique Wilkins*", "LAC", 25, 948)
            + _row("wallara01", "Rasheed Wallace", "3TM", 68, 2390)
            + _row("wallara01", "Rasheed Wallace", "POR", 45, 1675)
            + _row("wallara01", "Rasheed Wallace", "ATL", 1, 42)
            + _row("wallara01", "Rasheed Wallace", "DET", 22, 673)
            + _row("olajuha01", "Hakeem Olajuwon*", "HOU", 80, 3277))
    for wrap in (False, True):                 # inline, or inside a comment
        got = st.parse_totals(_totals_page(rows, wrap=wrap), "1993-94")
        assert [(r["player"], r["stint"], r["team"], r["g"], r["mp"]) for r in got] == [
            ("Dominique Wilkins", 1, "ATL", 49, 1687), ("Dominique Wilkins", 2, "LAC", 25, 948),
            ("Rasheed Wallace", 1, "POR", 45, 1675), ("Rasheed Wallace", 2, "ATL", 1, 42),
            ("Rasheed Wallace", 3, "DET", 22, 673)]
    # a combined row with no team rows under it is a page that did not parse
    import pytest
    with pytest.raises(RuntimeError, match="combined rows with no team rows"):
        st.parse_totals(_totals_page(_row("x01", "Lone", "2TM", 5, 50)), "1993-94")
    with pytest.raises(RuntimeError, match="did not parse"):
        st.parse_totals(_totals_page(rows, filler=10), "1993-94")


def test_load_stints_orders_stints_and_refuses_a_shared_name(tmp_path, monkeypatch):
    b = _builder()
    f = tmp_path / "stints.csv"
    f.write_text("season,player,bref_id,stint,team,g,mp\n"
                 "1993-94,Dominique Wilkins,wilkido01,2,LAC,25,948\n"
                 "1993-94,Dominique Wilkins,wilkido01,1,ATL,49,1687\n"
                 "1993-94,Tony Twin,twinto01,1,SEA,10,100\n"
                 "1993-94,Tony Twin,twinto01,2,POR,12,120\n"
                 "1993-94,Tony Twin,twinto02,1,NJN,30,300\n"
                 "1993-94,Tony Twin,twinto02,2,MIA,5,50\n", encoding="utf-8")
    monkeypatch.setattr(b, "STINTS", f)
    st = b.load_stints()
    assert [r["team"] for r in st["1993-94"].get("Dominique Wilkins")] == ["ATL", "LAC"]
    assert st["1993-94"].get("Tony Twin") == b.AMBIGUOUS
    monkeypatch.setattr(b, "STINTS", tmp_path / "missing.csv")
    assert b.load_stints() == {}


def test_a_season_named_twice_is_fetched_once():
    src = (ROOT / "scripts" / "build_traded_stints.py").read_text(encoding="utf-8")
    assert "seasons = list(dict.fromkeys(s.strip() for s in seasons))" in src


def test_a_free_agent_wears_no_team_and_search_ignores_accents(tmp_path):
    data = _data()
    data["players"][2]["off"] = "free agent"
    data["players"].append({"n": "Nikola Jokic", "bs": 47.1, "pos": "C", "sal": 59.0, "t25": "DEN"})
    data["alltime"] += [{"n": "Nikola Jokić", "yr": "2024-25", "bs": 51.7, "sal": 59.0, "tm": "DEN"},
                        {"n": "Alperen Şengün", "yr": "2025-26", "bs": 29.6, "sal": 30.0, "tm": "HOU"}]
    data["queries"] = ["jokic", "SENGUN", "jokić", "Şengün"]
    body = r"""
const o = {};
let pool = poolPanel();
o.faRow = pool.includes(`<tr data-pick="P2">`);
o.faTitle = pool.includes(`title="P2, free agent"`);
o.faTeam = teamOf(DATA.players[2]);
o.otherRow = pool.includes(`<tr data-pick="P1"${fillOf(DATA.players[1].t25)}>`);
const found = () => poolRows().map(r => r.p.n);
o.today = DATA.queries.map(q => { state.q = q; return found(); });
state.mode = "all"; syncRosters();
o.all = DATA.queries.map(q => { state.q = q; return found(); });
JSON.stringify(o);
"""
    got = _run(data, body, tmp_path, "fa_and_fold")
    assert got["faRow"] and got["faTitle"] and got["faTeam"] is None and got["otherRow"]
    assert got["today"] == [["Nikola Jokic"], [], ["Nikola Jokic"], []]
    assert got["all"] == [["Nikola Jokić"], ["Alperen Şengün"], ["Nikola Jokić"], ["Alperen Şengün"]]



def _family(hexv: str) -> str:
    import colorsys
    r, g, b = (int(hexv[i:i + 2], 16) / 255 for i in (1, 3, 5))
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    if s < .12:
        return "charcoal" if v < .3 else "grey"
    h *= 360
    for name, lo, hi in (("red", 340, 360), ("red", 0, 15), ("orange", 15, 40), ("gold", 40, 60),
                         ("green", 90, 160), ("teal", 160, 196), ("blue", 196, 236),
                         ("purple", 236, 300)):
        if lo <= h < hi or (hi == 360 and h >= lo):
            return name
    return f"other {h:.0f}"


def test_each_old_team_wears_its_own_colours():
    """The pairs checked against sources other than the Wikipedia module they
    came from (review, 2026-12-10). The Braves wore Columbia blue with black
    from 1973-74 (the module's black and orange was 1971-73), and the 1988-2002
    Hornets were teal and purple (the module's first colour is a royal blue)."""
    want = {"SEA": {"green", "gold"}, "NJN": {"blue", "red"}, "NYN": {"blue", "red"},
            "VAN": {"teal", "orange"}, "KCO": {"blue", "red"}, "KCK": {"blue", "red"},
            "BUF": {"blue", "charcoal"}, "SDC": {"blue", "orange"}, "NOJ": {"purple", "gold"},
            "NOH": {"teal", "gold"}, "NOK": {"teal", "gold"}, "CHB": {"orange", "blue"},
            "CHH": {"teal", "purple"}, "WSB": {"red", "blue"}, "CAP": {"red", "blue"}}
    got = {k: {_family(HIST_TEAM_HEX[k]), _family(HIST_TEAM_HEX_2[k])} for k in HIST_TEAM_HEX}
    assert got == want
