"""The Redraft board, as Barrett reworked it on 2026-12-10:

- "The numbers again should be from the same source as everything else, as
  they are currently from last year": utils.redraft_today lays this season's
  numbers (the blend team_pages.json is built from) over the pool's 2025-26.
- "Instead of D-Lebron it should be DEF, Instead of This League it should say
  Today".
- "The player card should be colored from their original teams, but once
  drafted to a new team, it should be colored by their new team": the Trade
  Machine's own wash, copied verbatim.
- "i should be able to select teams to draft to, as well as their order":
  state.order replaces the old team COUNT.
- "For All time, make one season per player optional. Also, make salaries,
  aprons, and contracts in general optional."

The board's own logic runs in JavaScriptCore, lifted from the template.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import utils  # noqa: E402
from utils import (NameIndex, TEAM_HEX, TEAM_HEX_2, display_position,  # noqa: E402
                   free_agent_value, master_roster_positions, position_override_index,
                   position_overrides, redraft_fa_values, redraft_positions, redraft_today)
import test_trade_machine_summary as tms  # noqa: E402

RD = ROOT / "templates" / "redraft.html"
TM = ROOT / "templates" / "trade_machine.html"
PAGE = ROOT / "pages" / "Redraft.py"


# ── "Today": the blend, not last season ──────────────────────────────────────

def _blend():
    return pd.DataFrame([
        {"Player": "Live Guy", "barrett_score": 30.04, "ts_pct": 0.6123, "d_lebron": 1.234,
         "GP": 20, "MPG": 30.14, "score_season": "2026-27"},
        {"Player": "Old Guy", "barrett_score": 20.0, "ts_pct": 0.55, "d_lebron": -0.5,
         "GP": 60, "MPG": 25.0, "score_season": "2025-26"},
        {"Player": "Nikola Jokić", "barrett_score": 47.1, "ts_pct": float("nan"),
         "d_lebron": 3.1, "GP": 18, "MPG": 34.0, "score_season": "2026-27"},
    ])


def test_today_numbers_come_from_the_blend():
    players = [
        {"n": "Old Guy", "bs": 99.0, "pts": 1.0, "reb": 1.0, "ast": 1.0, "ts": 1.0, "dleb": 9.9,
         "t25": "BOS", "sal": 10.0},
        {"n": "Live Guy", "bs": 5.0, "pts": 1.0, "reb": 1.0, "ast": 1.0, "ts": 1.0, "dleb": 9.9,
         "t25": "LAL", "sal": 20.0},
        {"n": "Nobody Scored", "bs": None, "pts": None, "reb": None, "ast": None, "ts": None,
         "dleb": None, "t25": "", "sal": 1.1},
        {"n": "Unscored Vet", "bs": None, "pts": 1.9, "reb": 0.4, "ast": 0.7, "ts": None,
         "dleb": None, "t25": "SAC", "sal": 0.68},
        {"n": "Nikola Jokic", "bs": 48.4, "pts": 27.7, "reb": 12.9, "ast": 10.7, "ts": 67.1,
         "dleb": 1.1, "t25": "DEN", "sal": 59.0},
    ]
    prior, cur = NameIndex(), NameIndex()
    prior.add("Old Guy", {"ppg": 11.0, "apg": 2.0, "rpg": 3.0})
    prior.add("Live Guy", {"ppg": 1.0, "apg": 1.0, "rpg": 1.0})
    cur.add("Live Guy", {"ppg": 22.0, "apg": 5.0, "rpg": 6.0})
    cur.add("Nikola Jokic", {"ppg": 24.3, "apg": 9.0, "rpg": 11.2})
    # a few games this season, too few to be scored on: his line stays the
    # score's season (utils.season_line), not these
    cur.add("Old Guy", {"ppg": 3.0, "apg": 0.5, "rpg": 1.0})
    # never scored, last season's line only: tagged, as the cards tag it
    prior.add("Unscored Vet", {"ppg": 1.9, "apg": 0.7, "rpg": 0.4})
    out = redraft_today(players, _blend(), prior, cur, "2026-27", "2025-26")
    by = {q["n"]: q for q in out}
    live = by["Live Guy"]
    # this season's row, whole: score, TS%, DEF, and this season's line
    assert (live["bs"], live["bsyr"], live["ts"], live["dleb"]) == (30.0, None, 61.2, 1.2)
    assert (live["pts"], live["reb"], live["ast"]) == (22.0, 6.0, 5.0)
    assert (live["gp"], live["mpg"]) == (20, 30.1)
    # has not played this season: last season's row, said so
    old = by["Old Guy"]
    assert (old["bs"], old["bsyr"], old["pts"], old["dleb"]) == (20.0, "2025-26", 11.0, -0.5)
    # spelled differently by the feed, matched anyway (NameIndex, not a key)
    jok = by["Nikola Jokic"]
    assert (jok["bs"], jok["bsyr"], jok["pts"], jok["ts"]) == (47.1, None, 24.3, None)
    # never scored anywhere: the pool's row as it was
    assert by["Nobody Scored"]["bs"] is None and by["Nobody Scored"]["bsyr"] is None
    # salary and team untouched; the list comes back best first, for auto-fill
    assert (live["sal"], live["t25"]) == (20.0, "LAL")
    vet = by["Unscored Vet"]
    assert (vet["bs"], vet["bsyr"], vet["pts"], vet["reb"], vet["ast"]) == (None, "2025-26", 1.9, 0.4, 0.7)
    assert [q["n"] for q in out][:3] == ["Nikola Jokic", "Live Guy", "Old Guy"]


def test_the_page_lays_today_over_the_pool():
    src = PAGE.read_text(encoding="utf-8")
    assert "redraft_today(pool[\"players\"], build_ranked_blended(SEASONS[0])," in src
    assert '"players": players,' in src and '"players": pool["players"]' not in src
    assert '"colors2": {**{a: TEAM_HEX_2[a] for a in abbrs}, **HIST_TEAM_HEX_2},' in src
    # its per_game literal is registered, so a version bump moves it too
    nightly = (ROOT / "scripts" / "nightly.py").read_text(encoding="utf-8")
    assert '("pages/Redraft.py",' in nightly
    # the version the nightly last bumped to, read where Rankings names it: a
    # literal here went stale the first night it moved (v54 -> v55, 2026-12-11)
    import re
    rk = (ROOT / "pages" / "Rankings.py").read_text(encoding="utf-8")
    ver = re.search(r"per_game_\{season_key\.replace\('-', '_'\)\}_v(\d+)\.json", rk).group(1)
    assert f"per_game_{{SEASONS[0].replace('-', '_')}}_v{ver}.json" in src


# ── the labels ────────────────────────────────────────────────────────────────

def test_today_and_def():
    src = RD.read_text(encoding="utf-8")
    assert 'data-mode="cur">Today</button>' in src and "This league" not in src
    assert '["dleb","DEF"]' in src and '"D-LEB"' not in src
    # nothing a reader sees says D-LEBRON or this league (comments may)
    shown = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("//"))
    assert "D-LEB" not in shown and "this league" not in shown.lower()
    assert 'id="nteams"' not in src and "Teams drafting" not in src


# ── the colours ──────────────────────────────────────────────────────────────

def _block(src, start, end="\n}\n"):
    i = src.index(start)
    return src[i:src.index(end, i) + len(end)]


def test_the_wash_is_the_trade_machines_own():
    rd, tm = RD.read_text(encoding="utf-8"), TM.read_text(encoding="utf-8")
    assert _block(rd, "const WASH_A=") == _block(tm, "const WASH_A=")
    assert _block(rd, "function _lum(hex){") == _block(tm, "function _lum(hex){")
    for line in (":root{--sheen:12%;--sheen-mid:6%}", "body.light{--sheen:60%;--sheen-mid:32%}"):
        assert line in rd and line in tm
    # the pool wears the ORIGINAL team (today's, or in all-time the team of
    # that season: tests/test_redraft_alltime_teams.py), a drafted slot the NEW one
    # (a Today player with no roster spot wears none: test_redraft_alltime_teams)
    assert "const teamOf = p => p.yr ? p.tm : (p.off ? null : p.t25);" in rd
    assert "${fillOf(teamOf(p))}>" in rd
    assert '<div class="slot${k}"${fillOf(state.order[tm])}' in rd


def _redraft_tokens(name):
    page = PAGE.read_text(encoding="utf-8")
    block = page.split(f'{name} = """', 1)[1].split('"""', 1)[0]
    return {k: tms._rgb(v) for k, v in re.findall(r"--([a-z0-9]+):(#[0-9a-fA-F]{6})", block)}


def test_text_on_team_colours_reads_at_aa(tmp_path):
    """Every team's wash (both ends, each theme's sheen) over the panel and
    the card, and a phone's solid tint, against the inks that sit on them:
    --fg1 for names and numbers, --fg2 for the small print."""
    src = RD.read_text(encoding="utf-8")
    for rule in (".ptable .proj{color:var(--fg2)", ".ptable .tw{color:var(--fg2)",
                 ".ptable .lyr{flex:0 0 auto;color:var(--fg2)",
                 ".slot[data-id] .no,.slot[data-id] .sub,.slot[data-id] .drop{color:var(--fg2)}"):
        assert rule in src, rule
    assert "color-mix(in srgb, ${dark} 26%, var(--panel))" in src
    washes, sheen = tms._all_washes(tmp_path), tms._sheen(src)
    worst = []
    for theme in ("_DARK", "_LIGHT"):
        tok = _redraft_tokens(theme)
        for ab, css in washes.items():
            bgs = []
            for under in ("panel", "card"):
                bgs += tms._wash_backdrops(css, tok[under], sheen[theme])
            c1, c2 = tms._rgb(TEAM_HEX[ab]), tms._rgb(TEAM_HEX_2[ab])
            dark = c1 if tms._ratio(c1, [0, 0, 0]) <= tms._ratio(c2, [0, 0, 0]) else c2
            bgs.append(tms._mix(dark, tok["panel"], .26))
            for bg in bgs:
                for ink in ("fg1", "fg2"):
                    worst.append((round(tms._ratio(tok[ink], bg), 2), theme, ab, ink))
    worst.sort()
    assert worst[0][0] >= 4.5, worst[:5]


# ── the board's logic, in JavaScriptCore ─────────────────────────────────────

def _lift():
    # everything up to render() builds strings from state; render() and wire()
    # are the DOM
    src = RD.read_text(encoding="utf-8")
    return "\n".join([
        src[src.index("const CFG = DATA.cfg"):src.index("function render(){")],
        src[src.index("function draftBest(i, spent){"):src.index("function wire(){")],
    ])


def _data():
    abbrs = sorted(TEAM_HEX)
    cur = [{"n": f"P{i}", "bs": 50.0 - i, "pos": "SF", "sal": 10.0, "t25": abbrs[i % 30]}
           for i in range(40)]
    cur[3]["bsyr"] = "2025-26"          # has not played this season
    cur[4]["proj"] = True               # salary is the model's estimate
    alltime = [{"n": "MJ", "yr": "1990-91", "bs": 60.0, "sal": 59.0, "tm": "CHI"},
               {"n": "MJ", "yr": "1995-96", "bs": 58.0, "sal": 59.0, "tm": "CHI"},
               {"n": "Bird", "yr": "1985-86", "bs": 55.0, "sal": 50.0, "tm": "BOS"}]
    return {"cfg": {"min_team_salary": 1, "cap": 2, "tax_line": 3, "apron1": 4, "apron2": 5},
            "abbrs": abbrs, "colors": dict(TEAM_HEX), "colors2": dict(TEAM_HEX_2),
            "names": {a: a for a in abbrs}, "players": cur, "alltime": alltime}


def _run(body: str, tmp_path, name: str, data=None):
    js = "const DATA = " + json.dumps(data or _data()) + ";\n" + _lift() + "\n" + body
    fp = tmp_path / f"{name}.js"
    fp.write_text(js, encoding="utf-8")
    r = subprocess.run(["osascript", "-l", "JavaScript", str(fp)],
                       capture_output=True, text=True, timeout=180)
    assert r.returncode == 0, f"JavaScriptCore failed:\n{r.stderr[-2000:]}"
    return json.loads(r.stdout.strip())


def test_the_teams_and_their_order_move_their_rosters(tmp_path):
    body = r"""
const o = {start: state.order.slice()};
state.rosters[0][0] = "P5";                     // ATL drafts P5
addTeam("LAL"); addTeam("LAL");                 // a second add is a no-op
o.added = state.order.slice();
for (let i = state.order.indexOf("LAL"); i > 0; i--) moveTeam(i, -1);
o.lalFirst = state.order.slice();
o.atlRoster = state.rosters[state.order.indexOf("ATL")][0];   // P5 moved with ATL
state.active = 1; dropTeam(0);                  // LAL out; the active team follows
o.afterDrop = state.order.slice(); o.active = state.active;
o.lengths = [state.rostersBy.cur.length, state.rostersBy.all.length, state.teams];
while (state.order.length > 1) dropTeam(0); dropTeam(0);      // never fewer than one
o.last = state.order.slice();
JSON.stringify(o);
"""
    got = _run(body, tmp_path, "order")
    assert got["start"] == ["ATL", "BKN", "BOS", "CHA", "CHI", "CLE"]
    assert got["added"] == got["start"] + ["LAL"]
    assert got["lalFirst"] == ["LAL"] + got["start"]
    assert got["atlRoster"] == "P5"
    assert got["afterDrop"] == got["start"] and got["active"] == 0
    assert got["lengths"] == [6, 6, 6]
    assert len(got["last"]) == 1


def test_auto_fill_drafts_in_the_chosen_order(tmp_path):
    body = r"""
state.order = ["SAS", "LAL"]; syncRosters();
state.slots = 2; for (const m of ["cur","all"]) state.rostersBy[m] = state.rostersBy[m].map(fit);
autoFillAll();
JSON.stringify(Object.fromEntries(state.order.map((ab, i) => [ab, state.rosters[i]])));
"""
    # round by round in the chosen order: SAS picks first in each round
    assert _run(body, tmp_path, "fill") == {"SAS": ["P0", "P2"], "LAL": ["P1", "P3"]}


def test_one_season_per_player_is_a_choice(tmp_path):
    body = r"""
state.mode = "all"; syncRosters();
const shown = () => poolRows().map(r => r.p.n + " " + r.p.yr);
const o = {};
state.rosters[0][0] = "MJ|1990-91";
o.onePer = shown();                             // his name is spent
state.onePer = false;
o.seasons = shown();                            // only that season is
state.rosters[1][0] = "MJ|1995-96";
o.both = shown();
state.rosters[0][0] = null; state.rosters[1][0] = null;
autoFillAll();
o.filled = state.rosters.map(r => r.filter(Boolean)).flat().slice(0, 3);
JSON.stringify(o);
"""
    got = _run(body, tmp_path, "oneper")
    assert got["onePer"] == ["Bird 1985-86"]
    assert got["seasons"] == ["MJ 1995-96", "Bird 1985-86"]
    assert got["both"] == ["Bird 1985-86"]
    # off, auto-fill may take the same man twice, best seasons first
    assert got["filled"] == ["MJ|1990-91", "MJ|1995-96", "Bird|1985-86"]


def test_salaries_off_drops_the_salary_sort(tmp_path):
    body = r"""
state.sort = "sal";
const on = [sortKey(), sortsShown().map(s => s[0])];
state.money = false;
JSON.stringify({on, off: [sortKey(), sortsShown().map(s => s[0])]});
"""
    got = _run(body, tmp_path, "money")
    assert got["on"] == ["sal", ["bs", "pts", "reb", "ast", "ts", "dleb", "sal"]]
    assert got["off"] == ["bs", ["bs", "pts", "reb", "ast", "ts", "dleb"]]



def test_salaries_off_hides_every_figure(tmp_path):
    body = r"""
state.rosters[0][0] = "P0"; state.rosters[1][0] = "P1";
const views = () => {
  const one = [teamPanel(), poolPanel(), leagueStrip()].join("\n");
  state.view = "all"; const board = boardPanel() + poolPanel(); state.view = "one";
  return one + board;
};
const on = views();
state.money = false;
JSON.stringify({on, off: views()});
"""
    got = _run(body, tmp_path, "money_views")
    marks = ('class="payline"', 'class="capwrap"', 'class="capbar"', "boardlegend",
             'class="minibar"', '<span class="money">', '<span class="pay ',
             'data-sort="sal"', ">est</span>")
    for m in marks:
        assert m in got["on"], m
        assert m not in got["off"], m
    assert "$" in got["on"] and "$" not in got["off"]


def test_cards_wear_the_original_team_then_the_new_one(tmp_path):
    body = r"""
const o = {};
state.rosters[0][0] = "P5";                    // a CLE player, drafted by ATL
const slot = teamPanel();
o.slotNew = slot.includes(`data-id="P5"`) && slot.includes(fillOf("ATL") + ` data-team="0"`);
o.slotOld = slot.includes(`--pw:${teamWash("CLE")}`);
const pool = poolPanel();
o.poolOwn = pool.includes(`<tr data-pick="P6"${fillOf(DATA.players[6].t25)}>`);
o.lyr = /<span class="lyr"[^>]*>2025-26<\/span>/.test(pool);
o.lyrOnce = (pool.match(/class="lyr"/g) || []).length;
state.mode = "all"; syncRosters();
o.allTimeWash = poolPanel().includes(`<tr data-pick="Bird|1985-86"${fillOf("BOS")}>`);
JSON.stringify(o);
"""
    got = _run(body, tmp_path, "cards")
    # all-time: the team he played that season for (Barrett, 2026-12-10)
    assert got == {"slotNew": True, "slotOld": False, "poolOwn": True, "lyr": True,
                   "lyrOnce": 1, "allTimeWash": True}


def test_the_picker_lists_the_order_and_the_rest(tmp_path):
    body = r"""
state.order = ["SAS", "LAL"]; syncRosters();
const two = pickerPanel();
state.order = ["SAS"]; syncRosters();
const one = pickerPanel();
for (const ab of ABBRS) addTeam(ab);
JSON.stringify({two, one, all: pickerPanel(), n: state.teams});
"""
    got = _run(body, tmp_path, "picker")
    two = got["two"]
    assert re.findall(r'class="no">(\d+)</span><span class="ab">(\w+)', two) == [("1", "SAS"), ("2", "LAL")]
    assert len(re.findall(r'data-add="', two)) == 28
    assert 'data-add="SAS"' not in two and 'data-add="LAL"' not in two
    # the first cannot move earlier, the last cannot move later
    assert re.search(r'data-mv="0:-1"[^>]*disabled', two)
    assert re.search(r'data-mv="1:1"[^>]*disabled', two)
    assert not re.search(r'data-mv="0:1"[^>]*disabled', two)
    assert not re.search(r'data-rm="0"[^>]*disabled', two)
    # nobody can take the last team out
    assert re.search(r'data-rm="0"[^>]*disabled', got["one"])
    # All 30 leaves nothing to add
    assert got["n"] == 30 and "data-add=" not in got["all"]


def test_auto_fill_honours_a_chosen_season(tmp_path):
    """With one season per player, a season the drafter picked for a player
    is the one auto-fill takes; with it off every season is its own entry,
    so auto-fill simply takes the best free ones."""
    body = r"""
state.mode = "all"; syncRosters();
state.pick["MJ"] = "1995-96";
autoFill(0);
const on = state.rosters[0].filter(Boolean);
state.rosters[0] = blank(); state.onePer = false;
autoFill(0);
JSON.stringify({on, off: state.rosters[0].filter(Boolean)});
"""
    got = _run(body, tmp_path, "pick")
    assert got["on"] == ["MJ|1995-96", "Bird|1985-86"]
    assert got["off"] == ["MJ|1990-91", "MJ|1995-96", "Bird|1985-86"]


# ── positions: the same rule as Teams and the Trade Machine ──────────────────

def _roster_rows():
    # read as /Rosters reads it: comment lines out, then a header row
    import csv
    lines = [l for l in (ROOT / "data" / "master_roster.csv").read_text(encoding="utf-8").splitlines()
             if not l.lstrip().startswith("#")]
    return list(csv.DictReader(lines))


@pytest.fixture
def quiet_injuries(monkeypatch):
    """position_overrides() resolves its alt rows on fetch_injuries, which
    refreshes from ESPN on a background thread and saves over the tracked
    cache/injuries_v1.pkl (tests/test_trade_machine_dates.py has the same
    stub). No injuries: no swaps, on both sides of every comparison."""
    cached = utils.position_overrides
    monkeypatch.setattr(utils, "fetch_injuries", lambda *a, **k: {})
    cached.clear()
    yield
    cached.clear()


def test_today_positions_match_teams_and_the_trade_machine(quiet_injuries):
    """Barrett, 2026-12-10: "the positions in redraft should also match
    everything else, remember to use the same source for as much as possible".
    The pool never applied data/position_overrides.csv, so 80 of 553 players
    read differently here than on Teams and the Trade Machine. Computed with
    the page's own inputs (the override index and the live roster file)."""
    pool = json.loads((ROOT / "cache" / "redraft_pool_v1.json").read_text())["players"]
    before = json.dumps(pool)
    got = {q["n"]: q["pos"] for q in redraft_positions(pool, position_override_index(),
                                                          master_roster_positions())}
    assert json.dumps(pool) == before                      # rows are copied, not changed
    idx = position_override_index()
    # Teams: display_position over the roster file's own pos, row by row
    teams = NameIndex()
    for r in _roster_rows():
        if (r.get("player") or "").strip():
            teams.add(r["player"].strip(), display_position(r["player"].strip(), r.get("pos"), idx))
    missing = [n for n in got if teams.get(n) is None]
    assert not missing, missing[:10]
    differ = [(n, got[n], teams.get(n)) for n in got if got[n] != teams.get(n)]
    assert not differ, differ[:10]
    # every hand-set row in the pool is shown exactly as the file says
    over = {n: p for n, p in position_overrides().items()}
    pool_names = NameIndex({n: n for n in got})
    hits = [(n, p) for n, p in over.items() if pool_names.get(n)]
    assert len(hits) >= 40
    assert all(got[pool_names.get(n)] == p for n, p in hits), [
        (n, p, got[pool_names.get(n)]) for n, p in hits if got[pool_names.get(n)] != p][:10]
    # the Trade Machine shows the first position of the same resolution, from
    # the live roster file first (pages/Trade_Machine.py's _rpos), so a
    # corrected position does not wait for the nightly's team_pages.json
    tm, live = NameIndex(), master_roster_positions()
    for t in json.loads((ROOT / "cache" / "team_pages.json").read_text())["teams"].values():
        for p in t.get("players", []):
            tm.add(p["n"], display_position(p["n"], live.get(p["n"]) or p.get("pos"), idx).split("/")[0])
    tm_src = (ROOT / "pages" / "Trade_Machine.py").read_text(encoding="utf-8")
    assert tm_src.count('display_position(p["n"], _rpos.get(p["n"]) or p.get("pos"),') == 1
    assert tm_src.count('display_position(f["n"], _rpos.get(f["n"]) or f.get("pos"),') == 1
    both = [n for n in got if tm.get(n) is not None]
    assert len(both) > 450
    assert [n for n in both if tm.get(n) != got[n].split("/")[0]] == []


def test_the_page_reads_positions_where_teams_does():
    """Inside the date-keyed payload, as /Rosters and the Trade Machine read
    theirs, so all three change together."""
    src = (ROOT / "pages" / "Redraft.py").read_text(encoding="utf-8")
    assert ("players = redraft_positions(players, position_override_index(),\n"
            "                                master_roster_positions())") in src
    assert "@st.cache_data(show_spinner=False, max_entries=2)\ndef _payload(today: str) -> str:" in src
    assert "script_json(_payload(today_et()))" in src
    for page in ("Rosters.py", "Trade_Machine.py"):        # the pages it keeps pace with
        other = (ROOT / "pages" / page).read_text(encoding="utf-8")
        assert "def _payload(today: str) -> str:" in other and "today_et()" in other


def test_the_live_roster_wins_over_the_pools_copy():
    rows = [{"n": "Edited Guy", "pos": "PG"}, {"n": "Gone Guy", "pos": "SF"}]
    roster = NameIndex({"Edited Guy": "SG/PG", "Other": "C"})
    got = redraft_positions(rows, NameIndex(), roster)
    assert [q["pos"] for q in got] == ["SG/PG", "SF"]



def test_the_roster_layer_keeps_the_raw_string(tmp_path):
    """As /Rosters shows it: not reordered, a bare G kept as G. Planted, so a
    corrected live row (Max Shulga was "G" until 2026-12-11) cannot void it."""
    f = tmp_path / "master_roster.csv"
    f.write_text("asof,team,player,salary_M,kind,pos,notes\n"
                 ",BOS,Bare Guard,0,free_agent,G,x\n,BOS,Two Spot,0,standard,SG/PG,x\n",
                 encoding="utf-8")
    idx = master_roster_positions(f)
    assert idx.get("Bare Guard") == "G" and idx.get("Two Spot") == "SG/PG"



def test_a_bare_g_or_f_counts_for_both_spots(tmp_path):
    data = _data()
    data["players"] = [
        {"n": "Guard", "pos": "G", "bs": 10.0, "sal": 1.0, "t25": "ATL"},
        {"n": "Fwd", "pos": "F", "bs": 9.0, "sal": 1.0, "t25": "ATL"},
        {"n": "Combo", "pos": "PG/SG", "bs": 8.0, "sal": 1.0, "t25": "ATL"},
        {"n": "Big", "pos": "C", "bs": 7.0, "sal": 1.0, "t25": "ATL"},
        {"n": "Blank", "pos": "", "bs": 6.0, "sal": 1.0, "t25": "ATL"},
    ]
    body = r"""
const o = {};
for (const pos of ["PG", "SG", "SF", "PF", "C", ""]) { state.pos = pos; o[pos || "all"] = poolRows().map(r => r.p.n); }
JSON.stringify(o);
"""
    got = _run(body, tmp_path, "posfilter", data)
    assert got == {"PG": ["Guard", "Combo"], "SG": ["Guard", "Combo"], "SF": ["Fwd"],
                   "PF": ["Fwd"], "C": ["Big"], "all": ["Guard", "Fwd", "Combo", "Big", "Blank"]}


# ── a free agent's estimate: the same as the Teams page ──────────────────────

def test_one_rule_prices_a_free_agent():
    # the board first; the note's PHRASE second, never another dollar figure
    assert free_agent_value({"value": 8.33}, "est value $6.2M") == 8.33
    note = "PHX dropped to $7.9M under its second-apron hard cap. est value $2.9M"
    assert free_agent_value(None, note) == 2.9 and free_agent_value({}, note) == 2.9
    assert free_agent_value(None, "WAIVED; $1.819M dead money") is None
    assert free_agent_value(None, "") is None and free_agent_value({"value": None}, "") is None
    # and every page that prices one calls it: Teams, the pool builder, Redraft
    for path in ("pages/Rosters.py", "scripts/build_redraft_pool.py"):
        src = (ROOT / path).read_text(encoding="utf-8")
        assert "free_agent_value(" in src, path
        assert 're.search(r"\\$([0-9.]+)M"' not in src, path
    assert "v = free_agent_value(fa_values.get(q[\"n\"])) if q.get(\"proj\") else None" in (
        ROOT / "utils.py").read_text(encoding="utf-8")


def test_a_free_agent_is_priced_like_the_teams_page():
    fa = NameIndex()
    fa.add("Killian Hayes", {"n": "Killian Hayes", "value": 8.33})
    fa.add("Signed Guy", {"n": "Signed Guy", "value": 30.0})
    rows = [{"n": "Killian Hayes", "sal": 6.2, "proj": True},
            {"n": "No Board", "sal": 1.5, "proj": True},
            {"n": "Signed Guy", "sal": 12.0, "proj": False}]
    before = json.dumps(rows)
    got = redraft_fa_values(rows, fa)
    assert json.dumps(rows) == before
    # the board first; the note where it has none; a contract is never re-priced
    assert [q["sal"] for q in got] == [8.33, 1.5, 12.0]


def test_every_estimate_matches_the_teams_page():
    """Each Today estimate against the price /Rosters gives the same free
    agent: its own inputs (master_roster's free_agent rows and notes, its
    board index with the team pages' unsigned names) through the rule it
    calls. Before the shared rule, Teams read Haywood Highsmith at $7.9M."""
    import csv
    pool = json.loads((ROOT / "cache" / "redraft_pool_v1.json").read_text())["players"]
    fa = NameIndex()
    for f in json.loads((ROOT / "cache" / "fa_pool_v1.json").read_text())["fas"]:
        if f.get("n"):
            fa.add(f["n"], f)
    for t in json.loads((ROOT / "cache" / "team_pages.json").read_text())["teams"].values():
        for u in t.get("unsigned", []):
            if u.get("n"):
                fa.add(u["n"], {"barrett": u.get("barrett")})
    lines = [l for l in (ROOT / "data" / "master_roster.csv").read_text(encoding="utf-8").splitlines()
             if l.strip() and not l.lstrip().startswith("#")]
    teams = NameIndex()
    for r in csv.DictReader(lines):
        if (r.get("kind") or "").strip() == "free_agent" and (r.get("player") or "").strip():
            teams.add(r["player"].strip(), free_agent_value(fa.get(r["player"].strip()),
                                                            (r.get("notes") or "").strip()))
    got = redraft_fa_values(pool, fa)
    est = [q for q in got if q.get("proj")]
    assert len(est) >= 20
    differ = [(q["n"], q["sal"], teams.get(q["n"])) for q in est
              if teams.get(q["n"]) is not None and abs(q["sal"] - teams.get(q["n"])) > 0.005]
    assert not differ, differ
    src = (ROOT / "pages" / "Redraft.py").read_text(encoding="utf-8")
    assert "players = redraft_fa_values(players, _fa)" in src
    assert '_fp = _ROOT / "cache" / "fa_pool_v1.json"' in src


def test_money_prints_as_teams_prints_it():
    """The SAME fmtM in both templates, statement for statement, apart from
    what each prints for a missing figure (Redraft's sentinel). Since
    2026-12-27 the sign follows the rounded figure (tests/test_rosters_money.py),
    so a tiny negative prints "$0.0M" on both pages rather than "-$0.0M"."""
    def fmtm(path):
        src = path.read_text(encoding="utf-8")
        i = src.find("const fmtM = v => {")
        j = src.find("\n};", i)
        assert i >= 0 and j > i, f"no block fmtM in {path.name}; repoint this test"
        return src[i:j + 3]
    rd, ro = fmtm(RD), fmtm(ROOT / "templates" / "rosters.html")
    assert 'if (v == null) return "—";' in rd and 'if (v == null) return "";' in ro
    assert rd.replace('return "—";', 'return "";') == ro, (rd, ro)
    assert "Math.round(v * 10)" not in RD.read_text(encoding="utf-8")



def test_the_pool_builder_prices_as_teams_does():
    """scripts/build_redraft_pool.py is never run from a test (it rewrites the
    live pool); its pricing is checked where it is written. A free agent takes
    the board first (Rob Dillingham and Gary Harris were priced on Teams and
    not draftable here), and a two-way the season's scale."""
    src = (ROOT / "scripts" / "build_redraft_pool.py").read_text(encoding="utf-8")
    assert 'est = free_agent_value(fa_board.get(name) if kind == "free_agent" else None, note)' in src
    assert "two_way = round(TWO_WAY_SALARY[SEASONS[0]] / 1e6, 2)" in src
    assert "0.679" not in src
    assert src.index("fa_board = NameIndex()") < src.index("for r in master:")


# ── All-time positions and decades (Barrett, 2026-12-12) ─────────────────────
# "why no positions? Also, add a decade filter, so 74-79, 80-89, 90-99, etc."

def _decade_data():
    d = _data()
    d["alltime"] = [
        {"n": "MJ", "yr": "1990-91", "bs": 60.0, "sal": 59.0, "tm": "CHI", "pos": "SG"},
        {"n": "MJ", "yr": "1995-96", "bs": 58.0, "sal": 59.0, "tm": "CHI", "pos": "SG"},
        {"n": "Kareem", "yr": "1975-76", "bs": 59.0, "sal": 59.0, "tm": "LAL", "pos": "C"},
        {"n": "Kareem", "yr": "1985-86", "bs": 40.0, "sal": 30.0, "tm": "LAL", "pos": "C"},
        {"n": "Bird", "yr": "1985-86", "bs": 55.0, "sal": 50.0, "tm": "BOS", "pos": "SF"},
        {"n": "Magic", "yr": "1979-80", "bs": 45.0, "sal": 40.0, "tm": "LAL", "pos": "PG"},
        # his comeback: Basketball-Reference lists him at PF that season
        {"n": "Magic", "yr": "1995-96", "bs": 30.0, "sal": 20.0, "tm": "LAL", "pos": "PF"},
        {"n": "Jokic", "yr": "2025-26", "bs": 57.0, "sal": 59.0, "tm": "DEN", "pos": "C"},
        {"n": "Nobody Knows", "yr": "1984-85", "bs": 30.0, "sal": 10.0, "tm": "UTA", "pos": None},
    ]
    return d


def test_all_time_filters_by_decade_and_position(tmp_path):
    body = r"""
state.mode = "all"; syncRosters();
const shown = () => poolRows().map(r => r.p.n + " " + r.p.yr);
const o = {decades: DECADES.map(x => [x.d, x.label, x.title]),
           ends: ["1973-74","1979-80","1988-89","1989-90","1999-00"].map(decadeOf)};
o.all = shown();
state.dec = "1980"; o.eighties = shown();       // 1979-80 to 1988-89
state.dec = "1990"; o.nineties = shown();
state.dec = ""; state.pos = "PF"; o.forwards = shown();   // per SEASON, not his best's
state.pos = "C"; o.centers = shown();
state.dec = "1980"; o.eightiesCenters = shown();   // Kareem's best that fits
o.hint = poolPanel().includes("best season that fits the filters");
o.selects = [poolPanel().includes('id="pos"'), poolPanel().includes('id="dec"')];
state.mode = "cur"; syncRosters();
o.todaySelects = [poolPanel().includes('id="pos"'), poolPanel().includes('id="dec"')];
JSON.stringify(o);
"""
    got = _run(body, tmp_path, "decades", _decade_data())
    # by the year a season ENDS, labelled as Barrett wrote them, the first and
    # last from the pool's own seasons (here 1975-76; the real pool's are below)
    assert got["decades"] == [[1970, "76-79", "1975-76 to 1978-79"],
                              [1980, "80-89", "1979-80 to 1988-89"],
                              [1990, "90-99", "1989-90 to 1998-99"],
                              [2000, "00-09", "1999-00 to 2008-09"],
                              [2010, "10-19", "2009-10 to 2018-19"],
                              [2020, "20-26", "2019-20 to 2025-26"]]
    assert got["ends"] == [1970, 1980, 1980, 1990, 2000]
    assert got["all"] == ["MJ 1990-91", "Kareem 1975-76", "Jokic 2025-26", "Bird 1985-86",
                          "Magic 1979-80", "Nobody Knows 1984-85"]
    assert got["eighties"] == ["Bird 1985-86", "Magic 1979-80", "Kareem 1985-86",
                               "Nobody Knows 1984-85"]
    assert got["nineties"] == ["MJ 1990-91", "Magic 1995-96"]
    # a position counts season by season: Magic's 1995-96 is a PF's
    assert got["forwards"] == ["Magic 1995-96"]
    # a season with no position fits no position filter
    assert got["centers"] == ["Kareem 1975-76", "Jokic 2025-26"]
    assert got["eightiesCenters"] == ["Kareem 1985-86"]
    assert got["hint"] is True
    assert got["selects"] == [True, True] and got["todaySelects"] == [True, False]


def test_all_time_shows_each_seasons_position(tmp_path):
    body = r"""
state.mode = "all"; syncRosters();
state.rosters[0][0] = "Bird|1985-86";
const pool = poolPanel(), team = teamPanel();
JSON.stringify({head: (pool.match(/<thead>[\s\S]*?<\/thead>/) || [""])[0].replace(/\s+/g, " "),
                at: pool.includes('class="ptable at"'),
                mjRow: (pool.match(/data-pick="MJ\|1990-91"[\s\S]*?<\/tr>/) || [""])[0],
                slot: team.includes("1985-86 · SF")});
"""
    got = _run(body, tmp_path, "atpos", _decade_data())
    assert "<th>Player</th><th>Season</th><th>Pos</th>" in got["head"]
    assert got["at"] is True
    assert "<td>1990-91</td><td>SG</td>" in got["mjRow"]
    assert got["slot"] is True


def test_every_all_time_season_carries_a_position():
    """scripts/build_redraft_alltime.py writes `pos` from Basketball-Reference's
    per-game table, by season. A name two players share in one season gets none
    rather than the other man's (1983-85 Eddie Johnson, 1989-90 Charles Smith)."""
    pool = json.loads((ROOT / "cache" / "redraft_alltime_v1.json").read_text(encoding="utf-8"))["players"]
    assert all("pos" in p for p in pool)
    assert {p["pos"] for p in pool} <= {"PG", "SG", "SF", "PF", "C", None}
    missing = [f"{p['n']} {p['yr']}" for p in pool if p["pos"] is None]
    assert len(missing) <= 5, missing
    # the real pool runs 1973-74 to 2025-26, so the page offers 74-79 ... 20-26
    assert min(p["yr"] for p in pool) == "1973-74" and max(p["yr"] for p in pool) == "2025-26"
    got = {(p["n"], p["yr"]): p["pos"] for p in pool}
    assert got[("Michael Jordan", "1987-88")] == "SG"
    assert got[("Magic Johnson", "1986-87")] == "PG"
    assert got[("Kareem Abdul-Jabbar", "1975-76")] == "C"
    # two players of one name in a season: no guess (the positions file holds one)
    assert [got[("Eddie Johnson", "1983-84")], got[("Eddie Johnson", "1984-85")],
            got[("Charles Smith", "1989-90")]] == [None, None, None]


# ── The season being played, in All-time (Barrett, 2026-12-12) ──────────────
# "include current seasons in all time"

def test_the_season_being_played_joins_all_time():
    ladder = [59.61, 55.2, 54.7, 50.0]
    today = [
        {"n": "Played A", "bs": 50.0, "bsyr": None, "pos": "PG/SG", "t25": "DEN", "pid": 1,
         "pts": 30.1, "reb": 5.0, "ast": 9.0, "ts": 61.0, "dleb": 1.2, "gp": 24, "mpg": 34.0},
        {"n": "Last Year Only", "bs": 60.0, "bsyr": "2025-26", "pos": "C", "t25": "LAL"},
        {"n": "Never Scored", "bs": None, "bsyr": None, "pos": "SF", "t25": "BOS"},
        {"n": "Played B", "bs": 52.0, "bsyr": None, "pos": "C", "t25": "SAS", "pid": 2},
        {"n": "Played C", "bs": 40.0, "bsyr": None, "pos": "G", "t25": "NYK", "off": "free agent"},
    ]
    got = utils.redraft_current_alltime(today, "2026-27", ladder, per_season=2)
    # only those who have played THIS season, best first, the best `per_season`
    assert [(p["n"], p["rank"], p["sal"]) for p in got] == [("Played B", 1, 59.61),
                                                         ("Played A", 2, 55.2)]
    a = got[1]
    assert a["yr"] == "2026-27" and a["tm"] == "DEN" and a["pid"] == 1
    assert (a["bs"], a["pts"], a["reb"], a["ast"], a["ts"], a["dleb"], a["gp"], a["mpg"]) == \
           (50.0, 30.1, 5.0, 9.0, 61.0, 1.2, 24, 34.0)
    # the first spot his Today position names; a bare group is no spot
    assert a["pos"] == "PG"
    c = utils.redraft_current_alltime(today, "2026-27", ladder)[2]
    assert c["n"] == "Played C" and c["pos"] is None and c["tm"] == "NYK"
    # never past the ladder
    assert len(utils.redraft_current_alltime(today, "2026-27", ladder[:1])) == 1


def test_the_page_adds_the_season_being_played_from_todays_rows():
    src = PAGE.read_text(encoding="utf-8")
    assert "redraft_current_alltime(players, SEASONS[0], _atj[\"ladder\"])" in src
    # only once the file stops before it, and back in score order for auto-fill
    assert 'SEASONS[0] > _atj.get("ladder_season", "")' in src
    assert "key=lambda p: -(p.get(\"bs\") or 0.0))" in src


def test_the_all_time_file_ships_the_ladder_it_priced_by():
    d = json.loads((ROOT / "cache" / "redraft_alltime_v1.json").read_text(encoding="utf-8"))
    ladder = d["ladder"]
    assert ladder == sorted(ladder, reverse=True) and len(ladder) >= 40
    assert all(abs(ladder[p["rank"] - 1] - p["sal"]) < 0.006 for p in d["players"])


def test_a_season_being_played_ends_the_decade_list(tmp_path):
    data = _decade_data()
    data["alltime"].append({"n": "Shai", "yr": "2026-27", "bs": 56.0, "sal": 55.2, "tm": "OKC",
                            "pos": "PG"})
    body = r"""
state.mode = "all"; syncRosters(); state.dec = "2020";
JSON.stringify({last: DECADES[DECADES.length - 1], shown: poolRows().map(r => r.p.n + " " + r.p.yr)});
"""
    got = _run(body, tmp_path, "curdec", data)
    assert got["last"] == {"d": 2020, "label": "20-27", "title": "2019-20 to 2026-27"}
    assert got["shown"] == ["Jokic 2025-26", "Shai 2026-27"]


def test_the_fields_stand_as_tall_as_the_buttons():
    """Barrett, 2026-12-12, "fix the spacing": the selects (position, decade,
    roster spots) and the search box were 16px type, 35px and 33px tall,
    beside 28px buttons."""
    src = RD.read_text(encoding="utf-8")
    assert ("select,input[type=text]{background:var(--card);color:var(--fg1);box-sizing:border-box;\n"
            "  border:1px solid var(--line);border-radius:9px;padding:0 .55rem;font-size:.8rem;height:28px}") in src
    # a touch screen zooms into a field under 16px
    assert "@media (pointer:coarse){select,input[type=text]{font-size:16px;height:36px}}" in src
    assert ".panel > .hint:last-child{margin:.9rem 0 0}" in src
