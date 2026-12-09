"""Every open seat on the Trade Machine is a 30-team grid.

Barrett, 2026-12-06, on the empty Trade Machine: "any way to make this page
more interesting?", then "do the bug fixes and the grid". An open seat draws
every team, grouped by conference and division as /Rosters' picker does, and
one click fills the seat. At first only the FIRST open seat did and the rest
kept a compact invitation; on 2026-12-07 he asked for the grid "on both options
to begin with", so the page opened on two grids side by side. On 2026-12-09 the
logos became names ("can you try using the names of teams instead of logos?"),
and the page now OPENS on one list of all 30 ("make the starting page just 1
list of all 30, then transition to the other one once one is selected"); the
seats, each open one a grid, appear once a team is picked.

THE JS IS RUN, NOT RE-IMPLEMENTED: gridSeat() and the helpers it calls are
lifted verbatim out of the template and executed in JavaScriptCore through
`osascript -l JavaScript` (the pattern of test_trade_vectors_js.py). Only
esc() is replaced, because the page's version needs a DOM; the stand-in
escapes the same three characters innerHTML does.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from utils import NBA_DIVISIONS, TEAM_HEX  # noqa: E402

TEMPLATE = ROOT / "templates" / "trade_machine.html"

NAMES = {
    "ATL": "Atlanta Hawks", "BKN": "Brooklyn Nets", "BOS": "Boston Celtics",
    "CHA": "Charlotte Hornets", "CHI": "Chicago Bulls", "CLE": "Cleveland Cavaliers",
    "DAL": "Dallas Mavericks", "DEN": "Denver Nuggets", "DET": "Detroit Pistons",
    "GSW": "Golden State Warriors", "HOU": "Houston Rockets", "IND": "Indiana Pacers",
    "LAC": "LA Clippers", "LAL": "Los Angeles Lakers", "MEM": "Memphis Grizzlies",
    "MIA": "Miami Heat", "MIL": "Milwaukee Bucks", "MIN": "Minnesota Timberwolves",
    "NOP": "New Orleans Pelicans", "NYK": "New York Knicks", "OKC": "Oklahoma City Thunder",
    "ORL": "Orlando Magic", "PHI": "Philadelphia 76ers", "PHX": "Phoenix Suns",
    "POR": "Portland Trail Blazers", "SAC": "Sacramento Kings", "SAS": "San Antonio Spurs",
    "TOR": "Toronto Raptors", "UTA": "Utah Jazz", "WAS": "Washington Wizards",
}
ORDER = [ab for divs in NBA_DIVISIONS.values() for abbrs in divs.values() for ab in abbrs]


def _lift(src: str, start: str, end: str) -> str:
    i = src.find(start)
    j = src.find(end, i) if i >= 0 else -1
    if i < 0 or j < 0:
        pytest.fail(f"could not find {start!r} .. {end!r} in "
                    "templates/trade_machine.html; if the code moved, repoint "
                    "this test, never skip it")
    return src[i:j + len(end)]


def _data():
    teams = {ab: {"name": NAMES[ab], "committed": 180.0, "hard_cap": None}
             for ab in ORDER}
    teams["GSW"].update(committed=221.024, hard_cap=221.686, hard_cap_label="2nd apron")
    teams["MEM"].update(committed=161.133)
    return {"teams": teams, "divs": NBA_DIVISIONS, "colors": dict(TEAM_HEX),
            "logos": {ab: f"https://cdn.nba.com/logos/nba/{i}/global/L/logo.svg"
                      for i, ab in enumerate(ORDER)}}


def _grid(state_teams: list, slot: int, tmp_path, rm: str = "", start: bool = False) -> str:
    src = TEMPLATE.read_text(encoding="utf-8")
    parts = [
        _lift(src, 'const FG_DARK="#12161d"', ";"),
        _lift(src, "function _lum(hex){", "\n}"),
        _lift(src, "function _ratio(a,b){", "\n}"),
        _lift(src, "function onColor(hex){", "\n}"),
        _lift(src, "function onColorBg(hex){", "\n}"),
        _lift(src, "function committedOf(T){", "}"),
        _lift(src, "const fmtM=", ";"),
        _lift(src, "const picked=()=>", ";"),
        _lift(src, "const GRID_NICK=", ";"),
        _lift(src, "function gridSeat(i, rm, start){", "\n}"),
    ]
    js = ("const DATA = " + json.dumps(_data()) + ";\n"
          "const TEAM_COLORS = DATA.colors || {};\n"
          "const state = " + json.dumps({"teams": state_teams}) + ";\n"
          'function esc(s){return String(s).replace(/&/g,"&amp;")'
          '.replace(/</g,"&lt;").replace(/>/g,"&gt;");}\n'
          + "\n".join(parts) + "\n"
          + f"gridSeat({slot}, {json.dumps(rm)}, {json.dumps(start)});\n")
    fp = tmp_path / "grid.js"
    fp.write_text(js, encoding="utf-8")
    r = subprocess.run(["osascript", "-l", "JavaScript", str(fp)],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, f"JavaScriptCore failed:\n{r.stderr[-1500:]}"
    return r.stdout.strip()


class _Tiles(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tiles, self.labels, self.inputs, self.imgs = [], [], [], 0
        self.texts, self.cities = [], []
        self._lbl = self._txt = self._city = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = (a.get("class") or "").split()
        if tag == "button" and "gtile" in cls:
            self.tiles.append(a)
            self._txt = []
        elif tag == "span" and "gcity" in cls:
            self._city = []
        elif tag == "div" and "gdivlbl" in cls:
            self._lbl = []
        elif tag == "input":
            self.inputs.append(a)
        elif tag == "img":
            self.imgs += 1

    def handle_data(self, data):
        if self._lbl is not None:
            self._lbl.append(data)
        if self._txt is not None:
            self._txt.append(data)
        if self._city is not None:
            self._city.append(data)

    def handle_endtag(self, tag):
        if tag == "div" and self._lbl is not None:
            self.labels.append("".join(self._lbl).strip())
            self._lbl = None
        elif tag == "span" and self._city is not None:
            self.cities.append("".join(self._city))
            self._city = None
        elif tag == "button" and self._txt is not None:
            self.texts.append("".join(self._txt).strip())
            self._txt = None


def _parse(html: str) -> _Tiles:
    p = _Tiles()
    p.feed(html)
    return p


def test_all_thirty_teams_in_division_order_each_filling_this_seat(tmp_path):
    p = _parse(_grid(["", ""], 0, tmp_path))
    assert [t["data-team"] for t in p.tiles] == ORDER
    assert {t["data-slot"] for t in p.tiles} == {"0"}
    assert p.labels[0] == "AtlanticEast" and p.labels[-1] == "SouthwestWest"
    assert len(p.labels) == 6
    assert [i.get("data-gfilter") for i in p.inputs] == ["0"]


def test_the_seat_index_is_the_one_it_was_drawn_for(tmp_path):
    p = _parse(_grid(["LAL", ""], 1, tmp_path))
    assert {t["data-slot"] for t in p.tiles} == {"1"}


def test_a_team_already_in_the_trade_is_dimmed_and_disabled(tmp_path):
    p = _parse(_grid(["LAL", "", "BOS"], 1, tmp_path))
    off = {t["data-team"] for t in p.tiles if "disabled" in t}
    assert off == {"LAL", "BOS"}
    for t in p.tiles:
        assert ("dis" in t["class"].split()) == (t["data-team"] in off)
    lal = next(t for t in p.tiles if t["data-team"] == "LAL")
    assert lal["title"].endswith("Already in this trade.")


def test_the_tooltip_is_committed_salary_and_the_hard_cap(tmp_path):
    tiles = {t["data-team"]: t for t in _parse(_grid(["", ""], 0, tmp_path)).tiles}
    assert tiles["GSW"]["title"] == (
        "Golden State Warriors: $221.0M committed, hard-capped at the 2nd apron")
    assert tiles["MEM"]["title"] == "Memphis Grizzlies: $161.1M committed"
    assert tiles["GSW"]["aria-label"] == "Golden State Warriors"


@pytest.mark.parametrize("teams, slot, heading", [
    (["", ""], 0, "Select a team"),
    (["", ""], 1, "Select a trade partner"),          # the page opens on these two
    (["", "NYK"], 0, "Select a trade partner"),       # the partner was picked first
    (["NYK", ""], 1, "Select a trade partner"),
    (["NYK", "", ""], 1, "Select a trade partner"),
    (["NYK", "", ""], 2, "Select another team"),
    (["NYK", "BOS", ""], 2, "Select another team"),
    (["", "", ""], 2, "Select another team"),
])
def test_the_heading_moves_on_with_the_trade(teams, slot, heading, tmp_path):
    """On a phone the grid sits above the first team's card once it is picked,
    and an unchanged "Select a team" read as if the tap had not registered. It
    counts the open seats before this one too, so the two grids the page opens
    on do not both say "Select a team"."""
    html = _grid(teams, slot, tmp_path)
    m = re.search(r'<div class="gridttl">([^<]*)</div>', html)
    assert m and m.group(1) == heading


def test_nothing_in_the_grid_is_a_card_tab(tmp_path):
    """wire() binds every [data-tab] as a card tab, so a stray one here would
    set state.tab[undefined] on click."""
    html = _grid(["", ""], 0, tmp_path, rm='<button class="prm slotrm" data-rm="0">x</button>')
    assert "data-tab" not in html
    assert 'data-rm="0"' in html           # the remove button rides in the head


def test_the_head_makes_room_for_the_remove_button_only_when_there_is_one(tmp_path):
    """The x sits top-right as on every other seat (.prm.slotrm); in flow it
    wrapped onto a line of its own at the far left in three- and four-seat
    layouts (review, 2026-12-07)."""
    rm = '<button class="prm slotrm" data-rm="2">x</button>'
    assert '<div class="gridhead hasrm">' in _grid(["NYK", "BOS", ""], 2, tmp_path, rm=rm)
    assert '<div class="gridhead">' in _grid(["", ""], 0, tmp_path)


def test_the_search_box_is_16px_on_touch_widths():
    """iOS zooms the page when a focused input computes under 16px and does
    not zoom back out; the template holds every text input to 16px at 760px
    and below, and the grid's box was the one left out (review, 2026-12-07)."""
    src = TEMPLATE.read_text(encoding="utf-8")
    m = re.search(r"@media\(max-width:760px\)\{\s*([^{]*)\{font-size:16px\}", src)
    assert m, "the touch-width 16px input rule moved; repoint this test"
    assert ".gfilter" in [x.strip() for x in m.group(1).split(",")]


def test_the_page_draws_the_grid_in_every_open_seat():
    """render() is DOM-bound, so its one branch is held by source: EVERY open
    seat is a grid (Barrett, 2026-12-07: "show up on both options to begin
    with"), the compact invitation is gone, and the pick handler covers grid
    tiles."""
    src = TEMPLATE.read_text(encoding="utf-8")
    assert "if(!a){ html+=gridSeat(i,rmBtn(\"\",i,\" slotrm\")); continue; }" in src
    assert "firstOpen" not in src
    assert "slotpick" not in src and "Its roster, picks and cap sheet load here." not in src
    assert re.search(r'root\.querySelectorAll\("\.topt,\.gtile"\)\.forEach', src)
    # Enter's pick re-renders the page; the keyboard moves to the next grid
    assert 'const nx=root.querySelector("[data-gfilter]"); if(nx) nx.focus();' in src


def test_every_team_is_shown_by_its_name(tmp_path):
    """Barrett, 2026-12-09: "can you try using the names of teams instead of
    logos?", and later "is there a way to also throw the logos in there?".
    Each tile reads the team's full name beside its logo, and the city sits in
    its own span so a narrow seat can drop it and keep the nickname (.gcity,
    hidden by a container query)."""
    p = _parse(_grid(["", ""], 0, tmp_path))
    assert p.imgs == 30
    assert p.texts == [NAMES[ab] for ab in ORDER]
    by = dict(zip(ORDER, zip(p.texts, p.cities)))
    assert by["POR"] == ("Portland Trail Blazers", "Portland ")      # two-word nickname
    assert by["MIN"] == ("Minnesota Timberwolves", "Minnesota ")
    assert by["LAC"] == ("LA Clippers", "LA ")
    assert by["PHI"] == ("Philadelphia 76ers", "Philadelphia ")
    assert len(p.cities) == 30


def test_a_narrow_seat_keeps_the_nickname_and_two_columns():
    """The rules that make names fit: the city drops below 420px of seat, and
    only a seat narrower than 250px stacks the two conferences."""
    src = TEMPLATE.read_text(encoding="utf-8")
    assert "@container (max-width:520px){.gtile .gcity{display:none}}" in src
    assert re.search(r"@container \(max-width:250px\)\{\.gconfs\{grid-template-columns:minmax\(0,1fr\)\}\}", src)
    assert "@container (max-width:520px){.gconfs" not in src


def test_the_starting_list_is_one_grid_of_all_thirty(tmp_path):
    """The start view (no team picked): ONE list, marked .gstart, filling the
    first seat, headed "Select a team", with no remove button."""
    html = _grid(["", ""], 0, tmp_path, start=True)
    assert '<div class="panel unset gridseat gstart">' in html
    p = _parse(html)
    assert [t["data-team"] for t in p.tiles] == ORDER
    assert {t["data-slot"] for t in p.tiles} == {"0"}
    assert re.search(r'<div class="gridttl">Select a team</div>', html)
    assert "data-rm" not in html and "hasrm" not in html
    # the header says what happens next, the search has its icon, and each
    # conference is titled (short form for phones alongside)
    assert "Its roster, picks and cap sheet open next, then you pick a trade partner." in html
    assert '<label class="gsearch"><svg' in html
    assert html.count('class="gconfhd"') == 2
    assert '<span class="gcfl">Eastern Conference</span>' in html
    assert '<span class="gcfl">Western Conference</span>' in html
    # tiles are numbered for the staggered fade-in, 0..29 in board order
    assert [int(re.search(r"--i:(\d+)", t["style"]).group(1)) for t in p.tiles] == list(range(30))
    # a seat's grid has no start header; it titles its conferences too, in the
    # short form (CSS), and keeps the plain heading and search box
    seat = _grid(["NYK", ""], 1, tmp_path)
    assert "gstart" not in seat and "gsub" not in seat and "gsearch" not in seat
    assert seat.count('class="gconfhd"') == 2
    src = TEMPLATE.read_text(encoding="utf-8")
    assert ".gridseat:not(.gstart) .gconfhd .gcfl{display:none}" in src


def test_the_page_opens_on_the_list_and_switches_to_the_seats():
    """render() is DOM-bound, so the switch is held by source: no team picked
    draws only the start list (and returns before any seat), "+ Add team"
    waits for a pick, and the view that appears after a switch fades in once."""
    src = TEMPLATE.read_text(encoding="utf-8")
    assert "const start=n===0;" in src
    assert "canAdd=slots<4&&!start;" in src
    assert ('html+=`<div class="startpick${enter?" enter":""}">${gridSeat(first,"",true)}</div>`;'
            in src)
    i = src.index('${gridSeat(first,"",true)}')
    assert "root.innerHTML=html; wire(); fitFrame(); syncParentURL(); return;" in src[i:i + 200]
    assert 'html+=`<div class="boards s${slots}${enter?" enter":""}">`;' in src
    assert "window.__tmStart!==undefined&&window.__tmStart!==start" in src


def test_the_start_screen_is_a_board_of_team_tiles():
    """Barrett, 2026-12-09: "make the starting page look better, it looks
    amateur and boring". The start screen is a card, not the dashed empty seat;
    two conference boards side by side with three division columns each,
    stacking under 1100px and turning into compact rows under 560px; every team
    a solid tile in its AA-safe colour with its abbreviation as a watermark;
    tiles fade in one after another, never under reduced motion; and a
    conference search hides stays hidden."""
    src = TEMPLATE.read_text(encoding="utf-8")
    assert ".panel.unset.gridseat.gstart{border:1px solid var(--line);background:var(--panel);" in src
    assert ".gstart .gconfs{grid-template-columns:minmax(0,1fr) minmax(0,1fr);" in src
    assert ".gstart .gconf{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));" in src
    assert "@container (max-width:1100px){.gstart .gconfs{grid-template-columns:minmax(0,1fr)}}" in src
    phone = src[src.index("@container (max-width:560px){"):]
    phone = phone[:phone.index("}}") + 2]
    for rule in (".gstart .gconf{display:flex;flex-direction:column;", ".gstart .gtile .gcity{display:none}",
                 ".gstart .glogo{width:18px;height:18px}"):
        assert rule in phone, rule
    tile = src[src.index(".gstart .gtile{min-height:56px;"):]
    tile = tile[:tile.index("}")]
    assert "animation:gtIn .38s ease-out backwards" in tile      # backwards: hover can still lift it
    assert ".panel.unset.gridseat{" in src and "border:1px solid var(--line);background:var(--panel);" in src
    assert ".gstart .glogo{width:40px;height:40px}" in src
    assert "@media (prefers-reduced-motion:reduce){.gstart .gtile{animation:none;transition:none}}" in src
    assert ".gstart .gconf[hidden]{display:none}" in src
    assert "@media (prefers-reduced-motion:reduce){.startpick.enter,.boards.enter{animation:none}}" in src


def test_each_team_row_carries_its_colour():
    """Barrett, 2026-12-09: "give some color to the teams", then "make the
    starting page look better, it looks amateur and boring". Every team tile,
    in the start screen and in a seat's partner list, is solid in its own
    colour: the AA-safe --tcb under a faint sheen, its label in --tfg, which
    gridSeat sets per team. Hover lifts it with a shadow in its own colour."""
    src = TEMPLATE.read_text(encoding="utf-8")
    rule = src[src.index(".gtile{position:relative;overflow:hidden;display:flex;"):]
    rule = rule[:rule.index("}")]
    assert "background-color:var(--tcb,var(--tc))" in rule
    assert "background-image:linear-gradient(135deg," in rule
    assert "color:var(--tfg,#fff)" in rule
    assert ".gtile:hover:not(.dis),.gtile:focus-visible{transform:translateY(-1px);" in src
    assert "box-shadow:0 10px 20px -11px var(--tc)" in src
    assert "gdot" not in src and "inset 4px 0 0 var(--tc)" not in src


def test_every_tile_carries_its_logo_on_a_disc(tmp_path):
    """The logo sits on a white disc (a logo on its own colour can vanish). It
    is decorative (the button has the team's name as its label), marks its disc
    .ok when it paints, and removes itself if the CDN fails, leaving the
    disc's abbreviation (::before) as the fallback."""
    html = _grid(["", ""], 0, tmp_path, start=True)
    discs = re.findall(r'<span class="glogo" data-ab="([A-Z]{3})" aria-hidden="true"><img src="([^"]+)" alt=""', html)
    assert [ab for ab, _ in discs] == ORDER
    assert all(src == _data()["logos"][ab] for ab, src in discs)
    assert html.count("onload=\"this.parentNode.classList.add('ok')\"") == 30
    assert html.count('onerror="this.remove()"') == 30
    src = TEMPLATE.read_text(encoding="utf-8")
    assert ".glogo::before{content:attr(data-ab);" in src and ".glogo.ok::before{display:none}" in src
    assert "background:#fff" in src[src.index(".glogo{"):src.index(".glogo{") + 200]


def test_a_seat_never_hides_its_logos():
    """At 250px inside and below a seat stacks into one column, so each tile is
    the seat's full width; above it, two columns still leave "Timberwolves" ~6px
    beside the 18px disc. A 12-09 rule hid seat logos at 250px on the belief the
    seat was still two columns there, which took the logos off the partner list
    of every 360px phone with 132px to spare. Measured on the live site."""
    src = TEMPLATE.read_text(encoding="utf-8")
    assert "@container (max-width:250px){.gconfs{grid-template-columns:minmax(0,1fr)}}" in src
    assert ".gridseat:not(.gstart) .glogo{display:none}" not in src
    css = src.split("<style>", 1)[1].split("</style>", 1)[0]
    hiders = [ln for ln in css.splitlines() if ".glogo{display:none}" in ln]
    assert hiders == ["@container (max-width:240px){.gstart .glogo{display:none}.gstart .gtile{gap:0}}"], hiders


def test_the_start_card_drops_the_logo_then_goes_to_one_column():
    """The start card keeps two columns on a phone. At 240px inside (a 360px
    phone is 232px) the disc steps aside so "Timberwolves" fits; below 200px (a
    320px phone is 192px, with 1.1px to spare; a 280px cover screen cuts it by
    19px) the list goes to one column and the logos come back. The one-column
    rule must follow the phone block and the 240px rule, or it loses to them."""
    src = TEMPLATE.read_text(encoding="utf-8")
    one_col = ("@container (max-width:200px){.gstart .gconfs{grid-template-columns:minmax(0,1fr)}\n"
               "  .gstart .glogo{display:grid}.gstart .gtile{gap:.28rem}}")
    assert one_col in src
    i560 = src.index("@container (max-width:560px){")
    i240 = src.index("@container (max-width:240px){.gstart .glogo{display:none}.gstart .gtile{gap:0}}")
    assert i560 < i240 < src.index(one_col)
