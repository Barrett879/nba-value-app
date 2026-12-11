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

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from utils import NameIndex, TEAM_HEX, TEAM_HEX_2, redraft_today  # noqa: E402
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
    assert [q["n"] for q in out] == ["Nikola Jokic", "Live Guy", "Old Guy", "Nobody Scored"]


def test_the_page_lays_today_over_the_pool():
    src = PAGE.read_text(encoding="utf-8")
    assert "redraft_today(pool[\"players\"], build_ranked_blended(SEASONS[0])," in src
    assert '"players": players,' in src and '"players": pool["players"]' not in src
    assert '"colors2": {**{a: TEAM_HEX_2[a] for a in abbrs}, **HIST_TEAM_HEX_2},' in src
    # its per_game literal is registered, so a version bump moves it too
    nightly = (ROOT / "scripts" / "nightly.py").read_text(encoding="utf-8")
    assert '("pages/Redraft.py",' in nightly
    assert "per_game_{SEASONS[0].replace('-', '_')}_v54.json" in src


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


def _run(body: str, tmp_path, name: str):
    js = "const DATA = " + json.dumps(_data()) + ";\n" + _lift() + "\n" + body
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
