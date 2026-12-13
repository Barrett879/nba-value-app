"""Phone layout, 2026-12-10. Barrett: "i want this site to work amazingly on
mobile, so do anything you can to make sure its just as good on mobile as on
computer".

Every behaviour here was checked in a browser at 375x812 with touch emulation
(the receipt has the numbers). What a test can hold is the contract each fix
depends on, so a later edit cannot quietly undo one:

- a wide table freezes the row's name on a phone (html_table tags the table)
- a section rail wraps instead of pushing the whole page sideways
- a chart leaves a phone's swipe to the page (theme_fig turns dragmode off)
- the Trade Machine moves a player by TAP on a phone, through moveTo()
- the Teams page shows a card's tooltip text on a tap
- iOS never zooms: the inputs a phone taps are 16px
"""
import re
import sys
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import utils  # noqa: E402

TM = (ROOT / "templates" / "trade_machine.html").read_text(encoding="utf-8")
RO = (ROOT / "templates" / "rosters.html").read_text(encoding="utf-8")


# ---------------------------------------------------------------- tables ----

def _table(monkeypatch, cols, **kw):
    out = []
    monkeypatch.setattr(utils.st, "markdown", lambda body, **k: out.append(body))
    utils.html_table(pd.DataFrame({c: [1, 2] for c in cols}), **kw)
    return out[0]


@pytest.mark.parametrize("cols,cls", [
    (["Player", "Team", "Salary"], "hv-table hv-sticky1"),
    (["#", "Player", "Team", "Salary"], "hv-table hv-sticky2"),
    (["#", "Team", "Players"], "hv-table hv-sticky2 hv-sticky-short"),   # Team Analysis
    (["Season", "Team", "GP"], "hv-table hv-sticky1 hv-sticky-short"),   # a career table
    (["Rk", "Name", "Pts"], "hv-table hv-sticky2"),
    (["Value", "Player"], "hv-table"),          # the name is not first: nothing freezes
    (["#", "Value", "Player"], "hv-table"),     # a rank before a non-name: nothing
])
def test_a_phone_freezes_the_rows_name(monkeypatch, cols, cls):
    assert f'<table class="{cls}">' in _table(monkeypatch, cols)


def test_the_table_box_carries_its_own_height_for_the_phone_cap(monkeypatch):
    body = _table(monkeypatch, ["Player", "X"], height=760)
    assert 'style="max-height:760px;--hv-maxh:760px"' in body
    body = _table(monkeypatch, ["Player", "X"], height="calc(100vh - 160px)")
    assert "max-height:calc(100vh - 160px);--hv-maxh:calc(100vh - 160px)" in body


def test_the_phone_table_rules_exist_and_close_the_seam():
    css = utils.HV_TABLE_CSS
    phone = css[css.index("@media (max-width:760px){"):]
    # the box stays shorter than the screen, so a finger has page to scroll with
    assert "max-height:min(var(--hv-maxh,560px),70vh) !important" in phone
    assert "position:sticky" in phone and ".hv-sticky1" in phone and ".hv-sticky2" in phone
    # the name column overlaps the rank cell by 1px; flush, a fractional seam
    # showed a sliver of the scrolling columns on every row
    assert ".hv-sticky2 tr>:nth-child(2):not([colspan]){left:calc(2.6rem - 1px);}" in phone
    assert "width:2.6rem;\n    min-width:2.6rem;max-width:2.6rem" in phone
    # frozen cells are opaque (the zebra tint alone is translucent)
    assert "background:var(--panel-solid)" in phone
    # detail rows and colspan notes never freeze
    assert "tr:not(.hv-det-row)" in phone and ":not([colspan])" in phone


# ----------------------------------------------------------- page chrome ----

def test_phone_gutters_and_titles():
    css = utils.COMMON_CSS
    m = re.search(r"@media \(max-width: 640px\) \{(.*?)\n    \}\n", css, re.S)
    assert m, "the phone block is gone"
    block = m.group(1)
    assert "padding-left: 1rem !important" in block
    assert "padding-right: 1rem !important" in block
    assert "font-size: 2rem !important" in block


def test_a_rail_wraps_instead_of_pushing_the_page_sideways():
    css = utils.HV_KIT_CSS
    nowrap = css.index(".hv-rail .meta{font-size:.72rem;color:var(--fg-4);white-space:nowrap")
    wrap = css.index(".hv-rail{flex-wrap:wrap;")
    normal = css.index(".hv-rail .meta{white-space:normal;}")
    # later in the sheet, so they win over the desktop rule
    assert nowrap < wrap and nowrap < normal


def test_the_nav_search_is_a_button_on_a_phone_not_hidden():
    css = utils.COMMON_CSS
    assert ".hv-ns { display: none; }" not in css
    m = re.search(r"@media \(max-width: 1000px\) \{\n        \.hv-ns \{(.*?)\n    \}\n", css, re.S)
    assert m, "the phone search block is gone"
    block = m.group(0)
    assert "font-size: 16px" in block                       # no iOS zoom on focus
    # !important: the theme's global placeholder colour is !important too
    assert ".hv-ns > input::placeholder { color: transparent !important; }" in block
    assert ":has(#hv-ns-list:not([hidden]))" in block       # stays open while results show
    assert "position: fixed" in block


def test_the_nav_spacer_shrinks_on_a_phone():
    css = utils.COMMON_CSS
    assert re.search(r"@media \(max-width: 460px\) \{\s*\.top-nav::after \{ flex-basis: 1rem; \}", css)


@pytest.mark.parametrize("label,html", [
    # one inline wrapper, or the flex link trims the space: "CurrentRankings"
    ("Current Rankings", '<span class="sn-l"><span class="sn-x">Current </span>Rankings</span>'),
    ("Compare Players", '<span class="sn-l">Compare<span class="sn-x"> Players</span></span>'),
    ("Current Free Agents", '<span class="sn-l"><span class="sn-x">Current </span>Free Agents</span>'),
    ("Legacy", "Legacy"),
    ("Team Analysis", "Team Analysis"),
])
def test_sub_nav_labels_shorten_on_a_phone_only(label, html):
    assert utils._sub_label(label) == html
    # the visible text on a desktop is the full label
    assert re.sub(r"<[^>]+>", "", utils._sub_label(label)) == label


# ---------------------------------------------------------------- charts ----

def test_a_chart_leaves_a_phone_swipe_to_the_page():
    fig = utils.theme_fig(go.Figure(go.Bar(x=[1, 2], y=[3, 4])))
    assert fig.layout.dragmode is False


def test_a_chart_that_chooses_a_dragmode_keeps_it():
    fig = go.Figure(go.Scatter(x=[1], y=[1]))
    fig.update_layout(dragmode="pan")
    assert utils.theme_fig(fig).layout.dragmode == "pan"


# --------------------------------------------------------- trade machine ----

def test_every_trade_machine_input_a_phone_taps_is_16px():
    rule = re.search(r"@media\(max-width:760px\)\{\n  ([^{]+)\{font-size:16px\}", TM)
    assert rule, "the iOS 16px rule is gone"
    sels = [s.strip() for s in rule.group(1).split(",")]
    # .gsearch .gfilter outranks a bare .gfilter, so it has to be named
    for s in (".tfilter", ".gfilter", ".gsearch .gfilter", ".fasal"):
        assert s in sels


def test_a_tap_moves_a_card_through_the_same_path_as_a_drop():
    # the card listener: touch or pen only, never on a control inside the card
    assert re.search(r'if\(c\.dataset\.key\) c\.addEventListener\("click",e=>\{\s*'
                     r'if\(!tapMode\(\)\|\|e\.target\.closest\("button,input,a,select,label,textarea"\)\) return;',
                     TM)
    assert 'return lastPointer==="touch"||lastPointer==="pen";' in TM
    sheet = TM[TM.index("function openMoveSheet(card){"):TM.index("function moveTo(key,dest){")]
    assert "if(!key||!isAsset(key)) return;" in sheet
    assert "const dests=picked().filter(t=>t!==at);" in sheet     # every other team, and home
    assert "moveTo(key,dest);" in sheet                           # placeMove's rules apply
    # a sign-and-trade card carries the typed salary, as a drag does
    assert 'card.querySelector("input.fasal")' in sheet and "state._faSal=" in sheet
    # a re-render replaces the cards a sheet points at
    assert re.search(r"function render\(\)\{\n  closeMoveSheet\(\);", TM)


def test_the_receive_box_names_the_gesture_the_device_has():
    assert '<span class="zl-d">Receives (drag players or picks here)</span>' in TM
    assert '<span class="zl-t">Receives (tap a player or pick to move it)</span>' in TM
    assert "@media (hover:none),(pointer:coarse){.zl .zl-d{display:none}.zl .zl-t{display:inline}}" in TM


def test_the_hard_cap_chip_leaves_a_phone_header():
    assert """hcChip.replace('class="hcap"','class="hcap dup"')""" in TM
    m = re.search(r"@media\(max-width:560px\)\{\n  \.phead \.hcap\{display:none\}", TM)
    assert m


# ------------------------------------------------------------ teams page ----

def test_the_depth_card_is_a_row_on_a_phone():
    m = re.search(r"@media\(max-width:620px\)\{\n  \.dcard\{display:grid;grid-template-columns:40px minmax\(0,1fr\) auto;", RO)
    assert m


def test_a_tap_shows_what_a_cards_tooltip_holds():
    js = RO[RO.index("// PHONES (2026-12-10). The depth card's tooltip"):RO.index("state.team = DATA.initial")]
    assert 'return lastPointer === "touch" || lastPointer === "pen";' in js
    assert 'split(" | ")' in js                     # the title's parts, one line each
    assert 'e.target.closest("a,button,input,select,label,textarea")' in js   # the name link keeps its job
    assert 'deal.classList.toggle("full")' in js


# ------------------------------------------------- second pass (audit) ----

APP = (ROOT / "app.py").read_text(encoding="utf-8")
RANK = (ROOT / "pages" / "Rankings.py").read_text(encoding="utf-8")


def test_the_phone_stack_gap_follows_the_desktop_gap():
    css = utils.COMMON_CSS
    desk = css.index('[data-testid="stVerticalBlock"] { gap: 1.7rem; }')
    phone = css.index('[data-testid="stVerticalBlock"] { gap: 1.15rem; }')
    # placed before, it lost at equal specificity and never applied
    assert desk < phone


def test_an_empty_spacer_column_takes_no_row_on_a_phone():
    m = re.search(r"@media \(max-width: 640px\) \{(.*?)\n    \}\n", utils.COMMON_CSS, re.S)
    assert '[data-testid="stColumn"]:not(:has([data-testid="stElementContainer"]))' in m.group(1)


def test_the_homepage_cards_swipe_on_a_phone():
    m = re.search(r"@media\(max-width:560px\)\{(.*?)\n    \}\n", APP, re.S)
    assert m, "the phone card strip is gone"
    block = m.group(1)
    assert "grid-auto-flow:column" in block and "grid-auto-columns:84%" in block
    assert "overflow-x:auto" in block and "scroll-snap-type:x mandatory" in block
    assert "a.fp-card{scroll-snap-align:start;}" in block


def test_a_long_name_fits_the_phone_banner():
    assert re.search(r"@media \(max-width: 480px\) \{\{\s*\.hub-banner \{\{ padding: 0\.7rem 0\.9rem; gap: 0\.8rem; \}\}"
                     r"\s*img\.hub-face \{\{ width: 52px; height: 52px; \}\}\s*\.hub-banner \.nm \{\{ font-size: 1\.35rem; \}\}", APP)


def test_the_board_legend_is_for_touch_screens_only():
    assert '<div class="hv-touch-only hv-board-legend">' in APP
    assert "off by &#36;5M or more." in APP            # an entity: no math, no stray backslash
    kit = utils.HV_KIT_CSS
    assert ".hv-touch-only{display:none;}" in kit
    assert "@media (hover:none){.hv-touch-only{display:block;}}" in kit


def test_the_stat_panel_stays_on_screen_when_the_table_swipes():
    css = utils.HV_TABLE_CSS
    assert ".hv-det-row>td>.pbars{position:sticky;left:0;" in css
    assert ".hv-sticky2 .hv-det-row>td>.pbars{left:2.6rem;" in css
    assert ".pbrow{grid-template-columns:repeat(2,minmax(0,1fr));" in css
    # the lead cells stay: hidden, the panel's cell stopped a column short
    assert "td.hv-det-pad{display:none" not in css


def test_a_landscape_phone_gets_the_short_table_box_too():
    css = utils.HV_TABLE_CSS
    m = re.search(r"@media \(max-height:500px\)\{\s*\.hv-table-wrap\{max-height:min\(var\(--hv-maxh,560px\),70vh\) !important;", css)
    assert m


def test_touch_screens_get_bigger_nav_targets_and_no_zoom():
    m = re.search(r"@media \(pointer: coarse\) \{(.*?)\n    \}\n", utils.COMMON_CSS, re.S)
    assert m
    block = m.group(1)
    assert '.top-nav > a::before { content: ""; position: absolute; inset: -8px -2px; }' in block
    assert ".hv-ns > input { font-size: 16px; }" in block      # iPads are wider than 1000px


def test_the_help_and_theme_buttons_do_not_touch_on_a_phone():
    m = re.search(r"@media \(max-width: 460px\) \{\s*/\*.*?\*/\s*\.st-key-score_help_nav \{ right: 3\.2rem !important; \}",
                  utils.COMMON_CSS, re.S)
    assert m


def test_the_top_10_fits_an_iphone_se():
    assert "@media (max-width:359px){.t10-track{display:none;}.t10-who{flex:1 1 auto;}" in RANK


def test_the_league_table_freezes_a_compact_team_column():
    m = re.search(r"@media\(max-width:620px\)\{\n  \.lteam b\{display:none\}\n  \.ltable td:first-child,\.ltable th:first-child\{position:sticky;left:0;", RO)
    assert m
    assert ".ltable td:first-child{background:var(--card)}" in RO


# -------------------------------------- third pass (components audit) ----

RD = (ROOT / "templates" / "redraft.html").read_text(encoding="utf-8")
ROSTERS_PY = (ROOT / "pages" / "Rosters.py").read_text(encoding="utf-8")


def test_the_frame_grows_to_hold_an_open_move_menu():
    fit = TM[TM.index("function fitFrame(){"):TM.index("function fitFrame(){") + 2600]
    assert 'for(const s of document.querySelectorAll(".mvsheet"))' in fit
    assert "if(open.length) fitFrame();" in TM                    # and shrinks back on close
    sheet = TM[TM.index("function openMoveSheet(card){"):TM.index("function moveTo(key,dest){")]
    assert "placeFloat(sheet,card);\n  card.classList.add(\"picked\");\n  fitFrame();" in sheet


def test_a_received_pick_reorders_by_tap():
    sheet = TM[TM.index("function openMoveSheet(card){"):TM.index("function moveTo(key,dest){")]
    assert "const box=at!==src&&isZoneKey(key)?zoneKeys(at):[];" in sheet
    assert 'data-mvord="-1">Move up</button>' in sheet and 'data-mvord="1">Move down</button>' in sheet
    assert "orderZone(at,ord);" in sheet                         # the box order the summary carries


def test_a_tap_does_not_raise_the_keyboard_over_a_list():
    assert 'if(f){f.value=""; if(!tapMode()) f.focus();}' in TM
    assert 'if(nx&&!tapMode()) nx.focus();' in TM


def _tm_phone_block():
    # the 560px block that holds the phone card rules (there is an older 560px
    # block for the trade bar earlier in the file)
    i = TM.index("  .card .sub{white-space:normal;overflow:visible;")
    start = TM.rindex("@media(max-width:560px){", 0, i)
    return TM[start:TM.index("\n}", i)]


def test_stacked_trade_cards_keep_their_whole_stat_line():
    block = _tm_phone_block()
    assert ".card .sub{white-space:normal;overflow:visible;text-overflow:clip" in block
    assert ".card:not(.pick){flex-wrap:wrap}" in block


def test_trade_machine_controls_are_thumb_sized_on_touch():
    m = re.search(r"@media \(pointer:coarse\)\{(.*?)\n\}", TM, re.S)
    assert m
    block = m.group(1)
    assert ".boardtools button:not(.maketrade){min-height:40px" in block
    assert ".gtile,.gstart .gtile{min-height:42px}" in block
    assert ".gsearch .gfilter" in block and "{font-size:16px}" in block


def test_a_team_page_folds_the_picker_on_a_phone():
    assert 'const folded = state.team && !state.pickerOpen;' in RO
    assert "@media(max-width:47em){\n  .pickbtn{display:inline-flex;align-items:center}\n  .striprow.folded .strip{display:none}\n}" in RO
    assert "state.pickerOpen = false; render();" in RO          # picking a team folds it again


def test_a_tap_shows_a_picks_terms_and_a_chips_meaning():
    js = RO[RO.index("// PHONES (2026-12-10). The depth card's tooltip"):RO.index("state.team = DATA.initial")]
    assert 'const pk = e.target.closest(".pk");' in js
    assert '.chip[title], .caplegend span[title], .optchip[title], .tpe .who[title]' in js
    assert 'd.className = "dtip free";' in js


def test_the_teams_page_prints_one_footer():
    assert len(re.findall(r"^render_footer\(\)", ROSTERS_PY, re.M)) == 1
    assert "@media(max-width:640px){.rw-grid{grid-template-columns:repeat(2,minmax(0,1fr))}" in ROSTERS_PY


def test_redraft_names_are_readable_and_frozen_on_a_phone():
    m = re.search(r"@media\(max-width:700px\)\{\n  \.ptable\{min-width:576px\}\n  \.ptable th:first-child,\.ptable td:first-child\{position:sticky;left:0;", RD)
    assert m
    # All-time's extra Pos column (2026-12-12) raises its floor by that column
    assert "@media(max-width:700px){.ptable.at{min-width:610px}}" in RD
    assert ".ptable.at th:nth-child(3),.ptable.at td:nth-child(3){width:34px;text-align:left}" in RD


def test_redraft_faces_are_the_small_headshot():
    assert "/headshots/nba/latest/260x190/" in RD
    assert "1040x760" not in RD                                  # 16x the pixels for a 26px circle


def test_redraft_folds_inactive_teams_and_sizes_its_x_for_touch():
    assert "@media(max-width:700px){.board .tcol:not(.on) .tslots{display:none}}" in RD
    assert ".slot .drop{min-width:40px;min-height:40px;" in RD


def test_a_note_that_says_hover_reads_tap_on_a_touch_screen():
    assert '<span class="hovonly">Hover a surplus for the exact split.</span><span class="tchonly">Open a team for the exact split.</span>' in RO
    assert "@media (hover:none){.hovonly{display:none}.tchonly{display:inline}}" in RO


def test_the_trade_machines_small_print_grows_on_a_phone():
    block = _tm_phone_block()
    assert ".zone .zl{font-size:.7rem" in block and ".capticks{font-size:.7rem}" in block
    assert ".mvsheet .mvt{font-size:.74rem}" in block


def test_a_short_frozen_column_drops_the_name_floor():
    css = utils.HV_TABLE_CSS
    assert ".hv-sticky-short.hv-sticky1 tbody tr>td:first-child:not([colspan])," in css
    # and stays on one line: shrunk to its content, the team dot and "MEM" stacked
    assert "{min-width:0;\n    white-space:nowrap;}" in css[css.index(".hv-sticky-short.hv-sticky1"):]


def test_column_notes_reach_a_touch_screen(monkeypatch):
    body = _table(monkeypatch, ["Player", "+/-"], helps={"+/-": "Salary minus Value. Negative = $ under.\n\nSecond line."})
    m = re.search(r'<div class="hv-touch-only hv-board-legend hv-tbl-legend">(.*?)</div>', body)
    assert m, "no touch legend under a table with column notes"
    assert "<b>+/-</b>: Salary minus Value. Negative = &#36; under. Second line." in m.group(1)
    assert "\n\n" not in body          # a blank line would end the markdown HTML block
    assert "hv-tbl-legend" not in _table(monkeypatch, ["Player", "X"])    # no notes, no legend


def test_a_typed_name_search_is_literal_and_forgiving():
    import pandas as pd
    s = pd.Series(["Royce O'Neale", "Nikola Joki" + chr(0x107), "Jalen (Test)"])
    assert list(utils.name_search_mask(s, "O" + chr(0x2019) + "Neale")) == [True, False, False]
    assert list(utils.name_search_mask(s, "jokic")) == [False, True, False]
    assert list(utils.name_search_mask(s, "(")) == [False, False, True]     # literal, no crash
    for q in ("*", "[", "+"):
        assert not utils.name_search_mask(s, q).any()


def test_every_name_filter_uses_the_forgiving_search():
    pages = ROOT / "pages"
    for name in ("Legacy.py", "Rankings.py", "Free_Agent_Class.py"):
        src = (pages / name).read_text(encoding="utf-8")
        assert '["Player"].str.contains(' not in src, name
        assert "name_search_mask(" in src, name


# ------------------------------------------ fourth pass (the skeptic) ----

def test_the_nav_search_folds_a_curly_apostrophe():
    # iOS Smart Punctuation types U+2019; the phone's search button must find "De'Aaron"
    handler = utils._NAV_SEARCH_HANDLER
    line = handler[handler.index("const fold = s =>"):handler.index(".toLowerCase();", handler.index("const fold = s =>"))]
    assert "u2019" in line and "u2018" in line


def test_a_stray_tap_does_not_wipe_a_trade_or_a_redraft():
    assert 'if(tapMode()&&!rst.dataset.armed){' in TM and 'rst.textContent="Tap again to reset";' in TM
    assert 'matchMedia("(hover: none)").matches && !rs.dataset.armed' in RD
    assert 'rs.textContent = "Tap again to start over";' in RD


# ------------------------- fifth pass: the polish items (12-10 afternoon) ----

LEG = (ROOT / "pages" / "Legacy.py").read_text(encoding="utf-8")
FA = (ROOT / "pages" / "Free_Agent_Class.py").read_text(encoding="utf-8")
CP = (ROOT / "pages" / "Contract_Predictor.py").read_text(encoding="utf-8")

_NAV_MQ = "(max-width: 760px), (max-height: 500px)"


def test_the_header_slides_away_on_a_phone_and_never_moves_when_shown():
    css = utils.COMMON_CSS
    start = css.index(f"@media {_NAV_MQ} {{")
    block = css[start:css.index("\n    }\n", start)]
    assert "transition: transform 0.2s ease;" in block
    assert "transform: translateY(-5.6rem);" in block
    # Only the HIDDEN state may carry a transform. A transformed .top-nav is the
    # containing block of the nav search's position:fixed input and list, so a
    # transform in the shown state would pin the open search inside the bar.
    moving = [sel for sel, body in re.findall(r"([^{}]*)\{([^{}]*)\}", block) if "transform:" in body]
    assert moving, "the hide rule is gone"
    for sel in moving:
        assert all(s.strip().startswith("html.hv-nav-up ") for s in sel.split(",")), sel
    for el in (".top-nav", ".sub-nav", ".st-key-theme_nav_toggle", ".st-key-score_help_nav"):
        assert f"html.hv-nav-up {el}" in block, el


def test_the_header_script_watches_streamlits_scroller_and_stays_out_of_the_way():
    h = utils._NAV_HIDE_HANDLER
    assert f'window.matchMedia("{_NAV_MQ}")' in h            # the same screens as the CSS
    # Streamlit scrolls section.stMain, never the document, and a scroll event
    # does not bubble: a capture-phase listener that picks that section out
    assert 'document.addEventListener("scroll", function(ev){' in h and "}, true);" in h
    assert "s.matches('section[data-testid=\"stMain\"]')" in h
    # never hidden over an open search or help popover, always shown at the top
    for busy in (".hv-ns:focus-within", "#hv-ns-list:not([hidden])", '[data-testid="stPopoverBody"]'):
        assert busy in h, busy
    assert "y < 90" in h
    # a run of scrolling adds up, so a slow drag (a few px an event) still counts
    assert "run += dy;" in h and "if (run > 12)" in h and "else if (run < -12) show();" in h


def test_every_page_installs_the_header_script_even_without_the_search_index(monkeypatch):
    import streamlit.components.v1 as components
    calls = []
    monkeypatch.setattr(components, "html", lambda body, **k: calls.append(body))
    monkeypatch.setattr(utils, "_nav_search_rows", lambda: "")
    utils.render_nav("Legacy")
    assert any("__hvNavHideInstalled" in c for c in calls)
    assert not any("__hvNavSearchInstalled" in c for c in calls)
    calls.clear()
    monkeypatch.setattr(utils, "_nav_search_rows", lambda: "[]")
    utils.render_nav("Legacy")
    assert len(calls) == 1                     # still ONE hidden iframe for both
    assert "__hvNavHideInstalled" in calls[0] and "__hvNavSearchInstalled" in calls[0]


@pytest.mark.parametrize("ua,phone", [
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
     "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1", True),
    ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
     "Chrome/125.0.0.0 Mobile Safari/537.36", True),
    # iPadOS asks for the desktop site, and an Android tablet has no "Mobile"
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
     "(KHTML, like Gecko) Version/17.5 Safari/605.1.15", False),
    ("Mozilla/5.0 (Linux; Android 14; SM-X710) AppleWebKit/537.36 (KHTML, like Gecko) "
     "Chrome/125.0.0.0 Safari/537.36", False),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
     "Chrome/125.0.0.0 Safari/537.36", False),
    ("", False),
])
def test_a_phone_is_told_apart_by_its_user_agent(ua, phone):
    assert utils.is_phone(ua) is phone


def test_no_session_means_the_desktop_layout():
    assert utils.is_phone() is False


def test_legacy_era_cards_swipe_on_a_phone():
    assert 'with st.container(key="era_cards"):' in LEG
    i = LEG.index('.st-key-era_cards [data-testid="stHorizontalBlock"] {')
    block = LEG[LEG.rindex("@media (max-width: 640px) {", 0, i):LEG.index("\n        }\n", i)]
    assert "flex-wrap:nowrap; overflow-x:auto; overflow-y:hidden;" in block
    assert "scroll-snap-type:x mandatory;" in block
    assert "flex:0 0 80%; min-width:80%; scroll-snap-align:start;" in block
    # without this each card hung 16px below its column, a 10px vertical
    # scroll inside a row that should only scroll sideways
    assert '.st-key-era_cards [data-testid="stMarkdownContainer"] { margin-bottom:0; }' in block


def test_legacy_charts_get_a_phone_layout_and_keep_the_desktop_one():
    assert "_PHONE = is_phone()" in LEG
    # Career Arc: the average's label inside the plot, so no 120px margin, and
    # at most 7 level season labels
    assert 'annotation_position="top left" if _PHONE else "right",' in LEG
    assert re.search(r"margin=\(dict\(t=40, b=40, r=10\) if _PHONE\s+else dict\(t=50, b=60, r=120\)\)", LEG)
    assert "_arc_step = max(1, -(-n_seasons // 7))" in LEG
    assert "tickangle=0 if _PHONE else -40," in LEG
    # Team Legacy: names inside the bars instead of a half-width axis
    assert '_rush_textpos, _rush_font = "inside", dict(color="#14142a", size=12)' in LEG
    assert '**({"showticklabels": False} if _PHONE else {})' in LEG
    # Draft Class: the legend under the chart, not in a 140px side margin
    assert 'dict(orientation="h", x=0, y=-0.2, yanchor="top", font_size=10)' in LEG
    assert '**({"nticks": 7} if _PHONE else {})' in LEG


def test_rankings_brings_the_board_up_on_a_phone():
    for key in ("rk_heroes", "rk_filters", "rk_toggles"):
        assert f'st.container(key="{key}")' in RANK, key
    i = RANK.index('.st-key-rk_heroes [data-testid="stHorizontalBlock"]{flex-wrap:nowrap;')
    block = RANK[RANK.rindex("@media (max-width:640px){", 0, i):RANK.index("\n}\n", i)]
    assert "overflow-x:auto;\n    overflow-y:hidden;" in block
    assert '.st-key-rk_heroes [data-testid="stColumn"]{flex:0 0 84%;min-width:84%;scroll-snap-align:start;}' in block
    assert '.st-key-rk_heroes [data-testid="stMarkdownContainer"]{margin-bottom:0;}' in block
    # the shorthand keeps the row's 0.9rem top margin (margin:0 -1rem zeroed it)
    assert "margin:.9rem -1rem 0;" in block
    # name and Sort keep a full row (the longest sort option cannot fit half);
    # Team and Position, and the view switches, go two to a row
    assert '.st-key-rk_filters [data-testid="stColumn"]:nth-child(-n+2){min-width:100%;}' in block
    assert ('.st-key-rk_toggles [data-testid="stColumn"]{min-width:calc(50% - .5rem);'
            'flex:1 1 calc(50% - .5rem);}') in block
    # on an iPhone SE half a row is 136px and "Advanced view" needs 139
    assert '@media (max-width:359px){.st-key-rk_toggles [data-testid="stColumn"]{min-width:100%;}}' in RANK


def test_free_agent_filters_go_two_by_two_on_a_phone():
    assert 'with st.container(key="fa_filters"):' in FA
    assert (".st-key-fa_filters [data-testid='stColumn']{min-width:calc(50% - .5rem);\"\n"
            "    \"flex:1 1 calc(50% - .5rem);}") in FA
    assert ".st-key-fa_filters [data-testid='stColumn']:first-child{min-width:100%;}" in FA
    # the desktop alignment spacer takes no row once the controls stack
    assert "<div class='fa-align' style='height:1.7rem'></div>" in FA
    assert "[data-testid='stElementContainer']:has(.fa-align){display:none;}}" in FA


def test_redraft_all_time_badge_leaves_the_name_its_own_line():
    i = RD.index(".ptable .pn:has(.yrs){display:grid;")
    block = RD[RD.rindex("@media(max-width:700px){", 0, i):RD.index("\n}", i)]
    assert "grid-template-columns:auto auto minmax(0,1fr);" in block
    assert ">.noimg{grid-row:span 2}" in block
    assert ".ptable .pn:has(.yrs)>.yrs{grid-column:3}" in block
    assert ".ptable .pn:has(.yrs)>.yrs{justify-self:start;margin-left:0;" in block
    # an invisible pad keeps the badge a thumb-sized target in a short row
    assert '.ptable .pn:has(.yrs)>.yrs::after{content:"";position:absolute;inset:-3px -12px -8px -8px}' in block


def test_contract_predictor_supermax_note_and_suitor_rows_on_a_phone():
    # the chip's tooltip text reaches a touch screen as text, dollar-safe
    assert '<div class="hv-touch-only" style="font-size:0.8rem; line-height:1.4; ' in CP
    assert '.replace("$", "&#36;")' in CP
    assert "{_caveat_chips_html}{_supermax_note}</div>" in CP
    # each suitor's reason takes its own full-width line on a phone
    assert '<div class="cp-sut" style="display:flex;' in CP
    assert '<span class="cp-sut-r" style="color:var(--fg-2); font-size:0.85rem;">' in CP
    assert ".cp-sut{flex-wrap:wrap; row-gap:0.1rem;}" in CP
    assert ".cp-sut-r{order:3; flex:1 0 100%;}" in CP
    assert ".cp-sut-card{padding:0.8rem 1rem !important;}}</style>" in CP
    assert "'<div class=\"cp-sut-card\" style=\"background:" in CP
