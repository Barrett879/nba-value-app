"""The Trade Machine's Receives box can be put in any order, and links keep it.

Barrett, 2026-12-04, on New Orleans receiving eight picks from Detroit: "can you
make it so i can reorder draft picks when trading them, like i want to be able
to move the celtics 2027 1st to the top". A team's received picks sit in its box
in state.moves order, which is also the order serialize() writes a share link
in, so the arrangement is stored by reordering state.moves itself (orderZone),
not in a side table a link would drop.

THE JS IS RUN, NOT RE-IMPLEMENTED: the box-order block, serialize(), restore()
and the lines they lean on are lifted verbatim out of the template and executed
in JavaScriptCore through `osascript -l JavaScript` (the pattern of
test_trade_vectors_js.py). Only base64 is stubbed: JavaScriptCore has no btoa,
and the encoding is not what is under test.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "templates" / "trade_machine.html"


def _lift(src: str, start: str, end: str) -> str:
    i = src.find(start)
    j = src.find(end, i) if i >= 0 else -1
    if i < 0 or j < 0:
        pytest.fail(f"could not find {start!r} .. {end!r} in "
                    "templates/trade_machine.html; if the code moved, repoint "
                    "this test, never skip it")
    return src[i:j + len(end)]


def _picks(*specs):
    return [{"year": y, "origin": o, "round": r} for y, o, r in specs]


DATA = {
    "teams": {
        "NOP": {"players": [{"n": "Zion Williamson"}],
                "picks": _picks((2027, "NOP", 1), (2029, "NOP", 2))},
        "DET": {"players": [{"n": "Cade Cunningham"}],
                "picks": _picks((2028, "DET", 1), (2031, "DET", 1), (2027, "BOS", 1),
                                (2033, "DET", 1), (2030, "DET", 1))},
        "CHI": {"players": [{"n": "Josh Giddey"}],
                "picks": _picks((2028, "CHI", 1))},
        # in the payload (DATA.teams holds all 30) but never put on the board
        "LAL": {"players": [{"n": "LeBron James"}],
                "picks": _picks((2027, "LAL", 1))},
    },
    "fas": {},
}

SCENARIO = r"""
const K=(t,i)=>"K|"+t+"|"+i, Z="P|NOP|Zion Williamson";
const out={};
state.teams=["NOP","DET"];
// Detroit sends New Orleans three picks one at a time, Zion going back between
placeMove(K("DET",0),"NOP");                     // 2028 DET 1st
placeMove(Z,"DET");
placeMove(K("DET",1),"NOP");                     // 2031 DET 1st
placeMove(K("DET",2),"NOP");                     // 2027 BOS 1st
out.start=zoneKeys("NOP");
// the 2027 BOS 1st dropped on the upper half of the TOP card goes first
out.top=dropInZone("NOP",K("DET",2),K("DET",0),false);
out.afterTop=zoneKeys("NOP");
out.afterTopAll=Object.keys(state.moves);
// the link carries the new order, and opening it shows that order
const tok=serialize();
out.linkIds=JSON.parse(b64uDec(tok)).m.map(x=>x[2]);
state.moves={}; state.order={}; state.tab={};
restore(tok);
out.restored=zoneKeys("NOP");
out.restoredAll=Object.keys(state.moves);
// the lower half of the LAST card puts a pick at the very end
out.bottom=dropInZone("NOP",K("DET",2),K("DET",1),true);
out.afterBottom=zoneKeys("NOP");
// a pick still on Detroit's Picks tab, dropped on a card, arrives at that spot
out.arrive=dropInZone("NOP",K("DET",3),K("DET",1),false);
out.afterArrive=zoneKeys("NOP");
out.arriveTab=state.tab.NOP;
// drops the box must handle itself: a player, a card on itself, a team's own
// pick coming home (Detroit's box holds New Orleans' 2027 1st for this one)
placeMove(K("NOP",0),"DET");
out.player=dropInZone("NOP","P|DET|Cade Cunningham",K("DET",1),false);
out.self=dropInZone("NOP",K("DET",1),K("DET",1),false);
out.home=dropInZone("DET",K("DET",1),K("NOP",0),false);
out.untouched=zoneKeys("NOP");
// a pick that changes boxes joins the END of its new one (a third team)
state.teams=["NOP","DET","CHI"];
placeMove(K("NOP",1),"CHI");
placeMove(K("DET",0),"CHI");
out.chi=zoneKeys("CHI");
out.nopAfterChi=zoneKeys("NOP");
// a swap staged by the swap button keeps being a swap wherever it is moved
state.moves[K("DET",4)]={to:"NOP",swap:true};
out.swapTop=dropInZone("NOP",K("DET",4),K("DET",3),false);
out.afterSwap=zoneKeys("NOP");
out.swapKept=state.moves[K("DET",4)].swap===true;
out.swapKind=JSON.parse(b64uDec(serialize())).m.find(x=>x[2]==="2030:DET:1")[0];
// anything but a rearrangement of exactly the box's picks changes nothing
const before=JSON.stringify(Object.keys(state.moves));
const zk=zoneKeys("NOP");
out.bad=[orderZone("NOP",zk.slice(1)),
         orderZone("NOP",[...zk.slice(1),zk[1]]),
         orderZone("NOP",[...zk.slice(0,-1),"K|CHI|0"])];
out.badUnchanged=JSON.stringify(Object.keys(state.moves))===before;
// a staged swap moved on to a third team's box is still a swap
placeMove(K("DET",4),"CHI");
out.swapMoved=[state.moves[K("DET",4)].swap,state.moves[K("DET",4)].to];
out.swapMovedKind=JSON.parse(b64uDec(serialize())).m.find(x=>x[2]==="2030:DET:1")[0];
out.chiAfterSwap=zoneKeys("CHI");
// a player New Orleans receives keeps his slot when its box is reordered, and a
// reorder inside one box leaves both teams on the tab they were showing
placeMove("P|DET|Cade Cunningham","NOP");
state.tab={NOP:"players",DET:"players"};
out.cadeDrop=dropInZone("NOP",K("DET",2),K("DET",3),false);
out.cadeAfter=Object.keys(state.moves);
out.tabAfterReorder=Object.assign({},state.tab);
// a pick dropped into the box it already sits in moves nothing and flips no tab
// (a reorder that misses every card ends here)
out.again=placeMove(K("DET",2),"NOP");
out.againOrder=zoneKeys("NOP");
out.tabAfterAgain=Object.assign({},state.tab);
// where a drop lands from its height: cards at 0-100, 110-210 and 220-320
const cs=[["A",0,100],["B",110,210],["C",220,320]];
out.slots=[-20,40,60,105,165,300,400].map(y=>zoneSlot(cs,y));
out.slotEmpty=zoneSlot([],50);
// anything that is not an asset on this board is refused and nothing is stored:
// a text selection, a dragged share link, a pick index or team not on the board
const snap=JSON.stringify(state.moves);
const junk=["DET would finish above the second apron","Payroll","K|DET|","K|DET|99",
            "K|DET|x","K|LAL|0","P|LAL|LeBron James","P|DET|Nobody","F|DET|Nobody",""];
out.junkAsset=junk.map(isAsset);
out.junkPlace=junk.map(k=>placeMove(k,"NOP"));
out.junkDrop=junk.map(k=>dropInZone("NOP",k,K("DET",1),false));
out.junkUntouched=JSON.stringify(state.moves)===snap;
out.realAsset=[K("DET",1),"P|NOP|Zion Williamson",K("CHI",0)].map(isAsset);
JSON.stringify(out);
"""


def _run(tmp_path) -> dict:
    src = TEMPLATE.read_text(encoding="utf-8")
    parts = [
        _lift(src, "const state={teams:", "tab:{}};"),
        _lift(src, "const picked=()=>", "filter(Boolean);"),
        _lift(src, "function isSwapMove(pk,mv){",
              "return !!(mv&&mv.swap)||!!pk.swap_right||!!pk.swap_only;\n}"),
        _lift(src, "function serialize(){",
              "return b64uEnc(JSON.stringify({v:1,t:picked(),m,c}));\n}"),
        # from linkKey: restore() finds a link's player through findNamed
        _lift(src, "const linkKey=",
              "}catch(e){/* bad token: start clean */}\n}"),
        _lift(src, "// ── the Receives box's order",
              "// ── end of the Receives box's order"),
    ]
    js = ("var window = {};\n"
          "const DATA = " + json.dumps(DATA) + ";\n"
          "const b64uEnc=s=>s, b64uDec=s=>s;\n"
          + "\n".join(parts) + "\n" + SCENARIO)
    fp = tmp_path / "pick_order.js"
    fp.write_text(js, encoding="utf-8")
    r = subprocess.run(["osascript", "-l", "JavaScript", str(fp)],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, f"JavaScriptCore failed:\n{r.stderr[-1500:]}"
    return json.loads(r.stdout.strip())


def K(t, i):
    return f"K|{t}|{i}"


def test_receives_box_order_moves_with_drags_and_rides_in_links(tmp_path):
    o = _run(tmp_path)
    Z = "P|NOP|Zion Williamson"
    assert o["start"] == [K("DET", 0), K("DET", 1), K("DET", 2)]

    # dropped on the top card's upper half: first
    assert o["top"] is True
    assert o["afterTop"] == [K("DET", 2), K("DET", 0), K("DET", 1)]
    # the picks traded places among their own slots; Zion kept his
    assert o["afterTopAll"] == [K("DET", 2), Z, K("DET", 0), K("DET", 1)]

    # the share link writes the new order, and opening it rebuilds it
    assert o["linkIds"] == ["2027:BOS:1", "Zion Williamson", "2028:DET:1", "2031:DET:1"]
    assert o["restored"] == o["afterTop"]
    assert o["restoredAll"] == o["afterTopAll"]

    # the last card's lower half reaches the very end
    assert o["bottom"] is True
    assert o["afterBottom"] == [K("DET", 0), K("DET", 1), K("DET", 2)]

    # a pick dropped in from the sender's Picks tab lands where it was dropped
    assert o["arrive"] is True
    assert o["afterArrive"] == [K("DET", 0), K("DET", 3), K("DET", 1), K("DET", 2)]
    assert o["arriveTab"] == "picks"

    # a player, a card on itself, and a pick going home are left to the box
    assert (o["player"], o["self"], o["home"]) == (False, False, False)
    assert o["untouched"] == o["afterArrive"]

    # a pick moved on to a third team goes to the END of that team's box
    assert o["chi"] == [K("NOP", 1), K("DET", 0)]
    assert o["nopAfterChi"] == [K("DET", 3), K("DET", 1), K("DET", 2)]

    # a staged swap stays a swap after it is reordered
    assert o["swapTop"] is True
    assert o["afterSwap"] == [K("DET", 4), K("DET", 3), K("DET", 1), K("DET", 2)]
    assert o["swapKept"] is True and o["swapKind"] == "S"

    # orderZone refuses anything but a rearrangement of exactly the box's picks
    assert o["bad"] == [False, False, False]
    assert o["badUnchanged"] is True

    # a staged swap moved on to a third team's box is still a swap, at the end
    assert o["swapMoved"] == [True, "CHI"] and o["swapMovedKind"] == "S"
    assert o["chiAfterSwap"] == [K("NOP", 1), K("DET", 0), K("DET", 4)]

    # a reorder keeps a player New Orleans receives in his slot (no lost or
    # "undefined" move) and leaves both teams on the tab they were showing
    assert o["cadeDrop"] is True
    assert o["cadeAfter"] == [Z, K("DET", 2), K("DET", 3), K("NOP", 0), K("NOP", 1),
                              K("DET", 0), K("DET", 1), K("DET", 4),
                              "P|DET|Cade Cunningham"]
    assert o["tabAfterReorder"] == {"NOP": "players", "DET": "players"}

    # dropping a pick into the box it already sits in changes nothing at all
    assert o["again"] is True
    assert o["againOrder"] == [K("DET", 2), K("DET", 3), K("DET", 1)]
    assert o["tabAfterAgain"] == {"NOP": "players", "DET": "players"}

    # the spot from the drop's height: above a card's middle lands before it,
    # below the last card's middle lands after it, the label above goes first
    assert o["slots"] == [["A", False], ["A", False], ["B", False], ["B", False],
                          ["C", False], ["C", True], ["C", True]]
    assert o["slotEmpty"] is None

    # text that is not an asset on this board never reaches state.moves
    assert o["junkAsset"] == [False] * 10
    assert o["junkPlace"] == [False] * 10
    assert o["junkDrop"] == [False] * 10
    assert o["junkUntouched"] is True
    assert o["realAsset"] == [True, True, True]


def test_the_box_and_the_drop_handler_use_the_shared_rules():
    """The renderer and the drop handler must use the same rules as the tested
    block, or the page could show or move a different set of picks than the
    test exercises."""
    src = TEMPLATE.read_text(encoding="utf-8")
    assert "if(isZoneKey(key)){" in src, (
        "the Receives box no longer decides what it shows with isZoneKey")
    assert "if(s&&dropInZone(a,key,s[0],s[1]))" in src, (
        "the box's drop handler no longer goes through dropInZone")
    assert "zoneSlot(boxCards().filter(c=>c.dataset.key!==key)" in src, (
        "the box's drop handler no longer finds the spot with zoneSlot, minus "
        "the dragged card")
    assert "placeMove(key,dest);" in _lift(src, "function moveTo(key,dest){", "render();\n}"), (
        "moveTo no longer routes through placeMove, so a pick changing boxes "
        "may not join the end of its new one")
