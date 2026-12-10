"""Make trade and its summary.

Barrett, 2026-12-09: "on the trade machine, i want there to be a trade button or
something that shows a summary of the trade and if its possible and stuff, like a
normal trade machine". The verdict used to sit under both full rosters, about two
screens down on a laptop. A live status and a "Make trade" button now sit above
the boards and under them; the button swaps the boards for a summary: the
verdict, why it fails with the closest salary fix, what to know, and each team's
side (what it receives and sends, salary in and out, payroll, where it lands
against the cap lines, hard cap, roster and market value).

THE JS IS RUN, NOT RE-IMPLEMENTED: the summary block (markers to markers), the
engine, buildTrade and the helpers they call are lifted verbatim out of the
template and executed in JavaScriptCore through `osascript -l JavaScript` (the
pattern of test_trade_vectors_js.py). Only esc() and avatar() are stood in,
because the page's versions need a DOM; the esc stand-in escapes the same three
characters innerHTML does.

What is held here:
- every asset of the trade lands in exactly one team's Receives list and exactly
  one team's Sends list, the ones the trade moves it between, cash included,
  and in a stable order;
- every figure is the engine's: payroll moves by salary in minus salary out,
  roster and two-way counts follow the engine's own counts;
- a "closest fix" is enough to clear its rule and no more than $0.1M too much,
  checked by actually changing the trade and asking the engine again;
- the HTML escapes names, carries the verdict and every message, and has no em
  dashes or emoji (house style);
- the colours the summary adds clear WCAG AA in both themes.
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
from utils import TEAM_HEX  # noqa: E402

TEMPLATE = ROOT / "templates" / "trade_machine.html"
PAGE = ROOT / "pages" / "Trade_Machine.py"
CFG_JSON = {k: v for k, v in json.loads(
    (ROOT / "data" / "cba_config_2026_27.json").read_text()).items()
    if not k.startswith("_")}


def _lift(src: str, start: str, end: str) -> str:
    i = src.find(start)
    j = src.find(end, i) if i >= 0 else -1
    if i < 0 or j < 0:
        pytest.fail(f"could not find {start!r} .. {end!r} in "
                    "templates/trade_machine.html; if the code moved, repoint "
                    "this test, never skip it")
    return src[i:j + len(end)]


def _lift_re(src: str, pattern: str) -> str:
    m = re.search(pattern, src, re.S)
    if not m:
        pytest.fail(f"could not find /{pattern}/ in templates/trade_machine.html; "
                    "repoint this test, never skip it")
    return m.group(1)


def _prelude() -> str:
    """The template's own code, in dependency order, with the two DOM stand-ins."""
    src = TEMPLATE.read_text(encoding="utf-8")
    parts = [
        'function esc(s){return String(s).replace(/&/g,"&amp;")'
        '.replace(/</g,"&lt;").replace(/>/g,"&gt;");}',
        'function avatar(url,name){return url?`<img src="${esc(url)}" alt="">`'
        ':`<div class="noimg">${esc(name)}</div>`;}',
        _lift(src, "function matchingLimit(out){",
              "return {legal:V.length===0,violations:V,notes:N,impact};\n}"),
        _lift(src, "const state={teams:", "};"),
        _lift(src, "const picked=()=>", ";"),
        _lift(src, "function committedOf(T){", "}"),
        _lift(src, "function buildTrade(){",
              "return {trade_date:DATA.today,teams:picked().map(a=>tt[a])};\n}"),
        _lift(src, "const fmtM=", ";"),
        _lift(src, "const OPT_ABBR=", "};"),
        _lift(src, "function yrsLabel(y){", "\n}"),
        _lift(src, "function isSwapMove(pk,mv){", "\n}"),
        _lift_re(src, r"(const PICK_TAG=\{.*?\};\s*function pickTitle\(.*?\n\})"),
        _lift_re(src, r"(function stagedSwapLine\(.*?\n\})"),
        _lift(src, "// ── the trade summary ─", "// ── end of the trade summary ─"),
    ]
    return "\n".join(parts) + "\n"


def _run(data: dict, body: str, tmp_path, name: str = "summary"):
    js = ("const DATA = " + json.dumps(data) + ";\nconst CFG = DATA.cfg;\n"
          "const TEAM_COLORS = DATA.colors || {};\n" + _prelude() + body)
    fp = tmp_path / f"{name}.js"
    fp.write_text(js, encoding="utf-8")
    r = subprocess.run(["osascript", "-l", "JavaScript", str(fp)],
                       capture_output=True, text=True, timeout=180)
    assert r.returncode == 0, f"JavaScriptCore failed:\n{r.stderr[-2000:]}"
    return json.loads(r.stdout.strip())


# ── a synthetic league ───────────────────────────────────────────────────────

def _player(n, salary, value=0.0, pos="SF", two_way=False, kind="standard"):
    yrs = ({"n": 1, "kind": "two_way", "seasons": "2026-27"} if two_way
           else {"n": 2, "kind": kind, "seasons": "2026-27,2027-28", "g": 2})
    return {"n": n, "salary": salary, "value": value, "pos": pos,
            "two_way": two_way, "yrs": yrs, "headshot": ""}


def _team(name, players, committed=150.0, std=14, tw=0, picks=(), hard_cap=None,
          label=""):
    return {"name": name, "committed": committed, "payroll": committed, "dead": 0,
            "size": std, "std_size": std, "two_way_size": tw,
            "covered": [], "covered_count": {}, "hard_cap": hard_cap,
            "hard_cap_label": label, "apron_salary": None, "tpes": [],
            "picks": list(picks), "players": players}


def _league():
    """Three teams and one of every kind of asset."""
    return {
        "cfg": CFG_JSON, "today": "2026-12-09",
        "colors": {"AAA": "#007A33", "BBB": "#0E2240", "CCC": "#CE1141"},
        "logos": {"AAA": "https://cdn.example/a.svg", "BBB": "https://cdn.example/b.svg",
                  "CCC": "https://cdn.example/c.svg"},
        "fas": {"CCC": [{"n": "Free Agent Guy", "value": 10.0, "pos": "PG", "headshot": ""}]},
        "teams": {
            "AAA": _team("Alpha City Aces", [
                _player("Alpha One", 20.0, 5.0),
                _player("Bad <b>Name</b> & Co", 3.0, -1.0),
            ], picks=[{"year": 2029, "origin": "AAA", "round": 1, "card": "draft pick"}]),
            "BBB": _team("Bravo Town Bears", [_player("Bravo Two", 25.0, 12.0, pos="C")],
                         picks=[{"year": 2028, "origin": "BBB", "round": 1, "card": "draft pick"}]),
            "CCC": _team("Charlie Cats", [_player("Two Way Kid", 0.68, 0.5, two_way=True)],
                         tw=1),
        },
    }


ALL_MOVES = {
    "P|AAA|Alpha One": {"to": "BBB"},
    "P|AAA|Bad <b>Name</b> & Co": {"to": "BBB"},
    "P|BBB|Bravo Two": {"to": "AAA"},
    "K|BBB|0": {"to": "CCC"},
    "F|CCC|Free Agent Guy": {"to": "AAA", "salary": 12.5},
    "P|CCC|Two Way Kid": {"to": "BBB"},
    "K|AAA|0": {"to": "BBB", "swap": True},
}


def _summary(tmp_path, data, teams, moves, cash=None, html=False):
    body = ("state.teams=" + json.dumps(teams) + ";\n"
            "state.moves=" + json.dumps(moves) + ";\n"
            "state.cash=" + json.dumps(cash or {}) + ";\n"
            "const trade=buildTrade(), res=validateTrade(trade);\n"
            "const S=tradeSummary(trade,res);\n"
            + ("JSON.stringify({S, res, html:summaryHTML(S,'https://x.test/Trade_Machine?trade=abc',false)});\n"
               if html else "JSON.stringify({S, res});\n"))
    return _run(data, body, tmp_path)


# ── what each team receives and sends ────────────────────────────────────────

def test_every_asset_lands_once_on_each_side(tmp_path):
    out = _summary(tmp_path, _league(), ["AAA", "BBB", "CCC"], ALL_MOVES, {"AAA": 2.0})
    S = out["S"]
    by = {t["abbr"]: t for t in S["teams"]}
    assert [t["abbr"] for t in S["teams"]] == ["AAA", "BBB", "CCC"]
    names = {"P|AAA|Alpha One": "Alpha One", "P|AAA|Bad <b>Name</b> & Co": "Bad <b>Name</b> & Co",
             "P|BBB|Bravo Two": "Bravo Two", "K|BBB|0": "2028 BBB 1st",
             "F|CCC|Free Agent Guy": "Free Agent Guy", "P|CCC|Two Way Kid": "Two Way Kid",
             "K|AAA|0": "2029 AAA/BBB 1st Swap (Best)"}
    for key, mv in ALL_MOVES.items():
        src, dest, nm = key.split("|")[1], mv["to"], names[key]
        for ab, t in by.items():
            got = [i["name"] for i in t["get"]].count(nm)
            sent = [i["name"] for i in t["send"]].count(nm)
            assert got == (1 if ab == dest else 0), (key, ab, t["get"])
            assert sent == (1 if ab == src else 0), (key, ab, t["send"])
    # cash goes where buildTrade sends it: the FIRST other team in the trade
    assert [i["name"] for i in by["BBB"]["get"] if i["kind"] == "cash"] == ["$2.0M cash"]
    assert [i["name"] for i in by["AAA"]["send"] if i["kind"] == "cash"] == ["$2.0M cash"]
    assert not any(i["kind"] == "cash" for i in by["CCC"]["get"] + by["CCC"]["send"])
    # players by salary (biggest first), then picks in box order, cash last
    assert [i["name"] for i in by["BBB"]["get"]] == [
        "Alpha One", "Bad <b>Name</b> & Co", "Two Way Kid",
        "2029 AAA/BBB 1st Swap (Best)", "$2.0M cash"]
    assert [i["name"] for i in by["AAA"]["get"]] == ["Bravo Two", "Free Agent Guy"]
    # a staged swap spells out both sides, as its card does
    swap = next(i for i in by["BBB"]["get"] if i["kind"] == "pick")
    assert swap["line"] == "best of AAA/BBB" and swap["swap"] is True
    plain = next(i for i in by["CCC"]["get"] if i["kind"] == "pick")
    assert plain["line"] == "draft pick" and plain["swap"] is False and plain["round"] == 1


def test_a_move_the_trade_does_not_carry_is_not_in_the_summary(tmp_path):
    """buildTrade drops a move whose team left the trade or never existed; the
    summary must drop the same ones, or it describes a different trade."""
    moves = {"P|AAA|Alpha One": {"to": "BBB"}, "P|BBB|Bravo Two": {"to": "AAA"},
             "P|CCC|Two Way Kid": {"to": "AAA"},          # CCC is not in this trade
             "P|AAA|Nobody Real": {"to": "BBB"},          # no such player
             "K|BBB|7": {"to": "AAA"},                    # no such pick
             "P|AAA|Stay Home": {"to": "AAA"}}            # "moved" to his own team
    data = _league()
    data["teams"]["AAA"]["players"].append(_player("Stay Home", 9.0, 2.0))
    S = _summary(tmp_path, data, ["AAA", "BBB"], moves)["S"]
    every = [i["name"] for t in S["teams"] for i in t["get"] + t["send"]]
    assert sorted(every) == sorted(["Alpha One", "Alpha One", "Bravo Two", "Bravo Two"])


# ── the figures are the engine's ─────────────────────────────────────────────

def test_every_figure_follows_the_engine(tmp_path):
    out = _summary(tmp_path, _league(), ["AAA", "BBB", "CCC"], ALL_MOVES, {"AAA": 2.0})
    S, res = out["S"], out["res"]
    by = {t["abbr"]: t for t in S["teams"]}
    imp = {x["abbr"]: x for x in res["impact"]}
    for ab, t in by.items():
        # one baseline, one after: the engine's impact row
        assert t["before"] == pytest.approx(imp[ab]["before"])
        assert t["after"] == pytest.approx(imp[ab]["after"])
        # the payroll moves by exactly salary in minus salary out
        assert t["after"] - t["before"] == pytest.approx(t["salIn"] - t["salOut"])
        assert t["rosterAfter"] == imp[ab]["roster"]
    # by hand: two-way pay never counts, a sign-and-trade never left CCC's books
    assert (by["AAA"]["salIn"], by["AAA"]["salOut"]) == (pytest.approx(37.5), pytest.approx(23.0))
    assert (by["BBB"]["salIn"], by["BBB"]["salOut"]) == (pytest.approx(23.0), pytest.approx(25.0))
    assert (by["CCC"]["salIn"], by["CCC"]["salOut"]) == (0, 0)
    assert [by[a]["rosterAfter"] for a in "AAA BBB CCC".split()] == [14, 15, 14]
    assert (by["BBB"]["twBefore"], by["BBB"]["twAfter"]) == (0, 1)
    assert (by["CCC"]["twBefore"], by["CCC"]["twAfter"]) == (1, 0)
    # market value: players only, in minus out, and it nets to zero
    assert [by[a]["value"] for a in "AAA BBB CCC".split()] == [
        pytest.approx(8.0), pytest.approx(-7.5), pytest.approx(-0.5)]
    # the verdict is the engine's, message for message
    assert S["legal"] is res["legal"] is False
    assert [v["message"] for v in S["violations"]] == [v["message"] for v in res["violations"]]
    assert [x["message"] for x in S["notes"]] == [x["message"] for x in res["notes"]]
    assert S["winner"] is None                    # no winner line on a trade that fails
    assert by["AAA"]["issues"] == sum(v["team"] == "AAA" for v in res["violations"]) >= 1


def test_a_legal_trade_names_its_winner(tmp_path):
    moves = {"P|AAA|Alpha One": {"to": "BBB"}, "P|BBB|Bravo Two": {"to": "AAA"}}
    S = _summary(tmp_path, _league(), ["AAA", "BBB"], moves)["S"]
    assert S["legal"] is True and S["violations"] == []
    assert S["winner"] == {"name": "Alpha City Aces", "value": pytest.approx(7.0)}


def test_cap_status_reads_the_engines_lines(tmp_path):
    c = CFG_JSON
    pts = {"cap": c["cap"], "tax": c["tax_line"], "a1": c["apron1"], "a2": c["apron2"]}
    body = ("const P=" + json.dumps(pts) + ";\n"
            "JSON.stringify(Object.fromEntries(Object.entries(P).flatMap(([k,v])=>"
            "[[k,capStatus(v)],[k+'+',capStatus(v+0.001)]])));\n")
    got = _run(_league(), body, tmp_path, "status")
    # AT a line is still under it; a thousandth above is over it (after>CFG.x)
    assert got["cap"].startswith("Under the cap, $0.0M of room")
    assert got["cap+"].startswith("Over the cap, ")
    assert got["tax"].startswith("Over the cap, $0.0M under the tax")
    assert got["tax+"].startswith("Over the tax, ")
    assert got["a1"].startswith("Over the tax, $0.0M under the first apron")
    assert got["a1+"].startswith("Over the first apron, ")
    assert got["a2"].startswith("Over the first apron, $0.0M under the second")
    assert got["a2+"] == "Over the second apron by $0.0M"


# ── the closest fix ──────────────────────────────────────────────────────────

FIX_BODY = r"""
const out=[];
const FAM=c=>/^MATCH_/.test(c)?["MATCH_APRON","MATCH_BELOW_APRON"]:[c];
function verdict(pay,outA,inA,hard,extraOut){
  DATA.teams.AAA.committed=pay; DATA.teams.AAA.payroll=pay; DATA.teams.AAA.hard_cap=hard;
  DATA.teams.AAA.players=[{n:"Out One",salary:outA,value:0,two_way:false}];
  if(extraOut>0) DATA.teams.AAA.players.push({n:"Out Two",salary:extraOut,value:0,two_way:false});
  DATA.teams.BBB.players=[{n:"In One",salary:inA,value:0,two_way:false}];
  state.teams=["AAA","BBB"]; state.cash={};
  state.moves={"P|AAA|Out One":{to:"BBB"},"P|BBB|In One":{to:"AAA"}};
  if(extraOut>0) state.moves["P|AAA|Out Two"]={to:"BBB"};
  const trade=buildTrade(); return {trade,res:validateTrade(trade)};
}
const breaks=(r,code)=>r.violations.some(v=>v.team==="AAA"&&FAM(code).includes(v.code));
for(const pay of PAYS) for(const outA of OUTS) for(const inA of INS) for(const hard of HARDS){
  const {trade,res}=verdict(pay,outA,inA,hard,0);
  const S=tradeSummary(trade,res);
  for(const v of S.violations.filter(v=>v.team==="AAA"&&SALARY_FIX.includes(v.code))){
    const row={pay,outA,inA,hard,code:v.code,fix:v.fix};
    const L=(v.fix.match(/takes back \$([\d.]+)M less/)||[])[1];
    const M=(v.fix.match(/sends out \$([\d.]+)M more/)||[])[1];
    if(L!==undefined){
      const l=Number(L); row.less=l;
      row.lessClears=!breaks(verdict(pay,outA,inA-l,hard,0).res,v.code);
      row.lessTight=l<0.2||breaks(verdict(pay,outA,inA-(l-0.1),hard,0).res,v.code);
    }
    if(M!==undefined){
      const m=Number(M); row.more=m;
      row.moreClears=!breaks(verdict(pay,outA,inA,hard,m).res,v.code);
      row.moreTight=m<0.2||breaks(verdict(pay,outA,inA,hard,m-0.1).res,v.code);
    }
    out.push(row);
  }
}
JSON.stringify(out);
"""


def test_the_closest_fix_clears_its_rule_and_is_no_bigger_than_it_must_be(tmp_path):
    """Across every matching regime and both hard caps: apply the fix to the
    REAL trade (shrink the incoming salary, or send another player out) and ask
    the engine again. Each amount clears the rule; $0.1M less does not."""
    c = CFG_JSON
    data = _league()
    pays = [120.0, 160.0, 190.0, 205.0, 212.0, 219.0, 230.0]
    outs = [4.0, 12.0, 30.0]
    ins = [10.0, 25.0, 50.0]
    hards = [None, c["apron1"], c["apron2"]]
    body = ("const PAYS=" + json.dumps(pays) + ",OUTS=" + json.dumps(outs)
            + ",INS=" + json.dumps(ins) + ",HARDS=" + json.dumps(hards) + ";\n" + FIX_BODY)
    rows = _run(data, body, tmp_path, "fix")
    codes = {r["code"] for r in rows}
    # the grid reaches every salary rule the summary sizes a fix for, but the
    # two sign-and-trade/exception ones, which need an S&T or a prior TPE
    assert {"MATCH_APRON", "MATCH_BELOW_APRON", "HARD_CAP_EXCEEDED"} <= codes, codes
    assert len(rows) > 40, len(rows)
    for r in rows:
        assert r["fix"], f"no fix offered for {r}"
        assert "more" in r, f"sending out more salary always clears these rules: {r}"
        assert r["moreClears"], f"the fix does not clear the rule: {r}"
        assert r["moreTight"], f"the fix asks for more than it must: {r}"
        if "less" in r:
            assert r["lessClears"], f"the fix does not clear the rule: {r}"
            assert r["lessTight"], f"the fix asks for more than it must: {r}"
            assert r["less"] <= r["inA"] + 1e-9


def test_rules_that_are_not_about_salary_get_no_fix(tmp_path):
    """A sign-and-trade in December cannot be fixed with money; no hint."""
    S = _summary(tmp_path, _league(), ["AAA", "BBB", "CCC"], ALL_MOVES)["S"]
    snt = [v for v in S["violations"] if v["code"] == "SNT_SEASON"]
    assert snt and all(v["fix"] == "" for v in snt)


# ── the HTML ─────────────────────────────────────────────────────────────────

class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.chunks, self.tags = [], []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_data(self, data):
        self.chunks.append(data)


def _parse(html: str) -> _Text:
    p = _Text()
    p.feed(html)
    return p


def test_the_summary_html_says_everything_and_escapes_names(tmp_path):
    out = _summary(tmp_path, _league(), ["AAA", "BBB", "CCC"], ALL_MOVES, {"AAA": 2.0},
                   html=True)
    html, res = out["html"], out["res"]
    p = _parse(html)
    text = " ".join(" ".join(p.chunks).split())
    assert "This trade doesn't work" in text and "Edit trade" in text
    assert "Rules checked as of December 9, 2026" in text
    for v in res["violations"]:
        assert " ".join(v["message"].split()) in text
    for x in res["notes"]:
        assert " ".join(x["message"].split()) in text
    for name in ("Alpha City Aces", "Bravo Town Bears", "Charlie Cats", "Alpha One",
                 "Bravo Two", "Free Agent Guy", "Two Way Kid", "2028 BBB 1st", "$2.0M cash"):
        assert name in text, name
    # a plain count of seasons is spelled out; a two-way says so
    assert "SF · $20.0M · 2 yrs" in text and "SF · $0.7M · two-way" in text
    assert "PG · $12.5M first year · sign-and-trade" in text
    # the name with markup in it is text, never a tag
    assert "Bad <b>Name</b> & Co" in text
    assert "<b>Name</b>" not in html and "&lt;b&gt;Name&lt;/b&gt; &amp; Co" in html
    # house style: no em or en dashes, no emoji
    assert "—" not in html and "–" not in html
    assert not re.search("[\U0001F000-\U0001FAFF☀-➿]", html)
    # the share link and the way back are both there
    tags = {(t, a.get("id")) for t, a in p.tags}
    assert ("button", "tsback") in tags and ("button", "sharebtn") in tags
    assert ("input", "shareurl") in tags


def test_a_legal_summary_reads_trade_works(tmp_path):
    moves = {"P|AAA|Alpha One": {"to": "BBB"}, "P|BBB|Bravo Two": {"to": "AAA"}}
    html = _summary(tmp_path, _league(), ["AAA", "BBB"], moves, html=True)["html"]
    text = " ".join(" ".join(_parse(html).chunks).split())
    assert "Trade works" in text and "doesn't work" not in text
    assert "Why it doesn't work" not in text
    assert "By HoopsValue market value, Alpha City Aces win this trade, adding $7.0M" in text
    assert "Under the cap" in text


def test_the_status_and_the_button(tmp_path):
    body = r"""
const ok={legal:true,violations:[]}, one={legal:false,violations:[{}]},
      two={legal:false,violations:[{},{}]};
JSON.stringify({idle:tradeStatus(null,false), ok:tradeStatus(ok,true),
  one:tradeStatus(one,true), two:tradeStatus(two,true),
  off:makeBtn(false,"top"), on:makeBtn(true,"bottom")});
"""
    got = _run(_league(), body, tmp_path, "status_btn")
    assert got["idle"] == ""
    assert "Trade works" in got["ok"] and 'class="tstat ok"' in got["ok"]
    assert "Doesn't work: 1 issue<" in got["one"] + "<"
    assert "Doesn't work: 2 issues" in got["two"]
    assert "disabled" in got["off"] and 'data-make="top"' in got["off"]
    assert "disabled" not in got["on"] and 'data-make="bottom"' in got["on"]


# ── wiring (source tripwires; the browser check is the real test) ───────────

def _render_src() -> str:
    src = TEMPLATE.read_text(encoding="utf-8")
    return _lift(src, "function render(){", "\n}\n")


def test_render_swaps_the_boards_for_the_summary():
    r = _render_src()
    i = r.index('if(tmView==="summary"){')
    assert "summaryHTML(tradeSummary(trade,res),shareURL(),enter)" in r[i:i + 200]
    assert r.index("return;", i) < r.index('<div class="boards'), (
        "the summary branch must return before the boards are drawn")
    # no summary without two teams and a move: the builder comes back
    assert 'if(tmView==="summary"&&!(n>=2&&anyMove)) tmView="build";' in r
    # the bar under the boards appears only once something moves
    assert re.search(r"if\(anyMove\)\s*html\+=`<div class=\"tradebar", r)
    # the old verdict block is gone, not duplicated beside the summary
    assert "impacts" not in r and "vband" not in r


def test_the_view_is_not_in_a_share_link():
    """A link restores a trade into the builder; the view lives outside state."""
    src = TEMPLATE.read_text(encoding="utf-8")
    state = _lift(src, "const state={teams:", "};")
    assert "view" not in state
    ser = _lift(src, "function serialize(){", "\n}")
    assert "tmView" not in ser


# ── colour: every pair the summary adds clears AA ────────────────────────────

def _rgb(h: str) -> list:
    h = h.lstrip("#")
    return [int(h[i:i + 2], 16) for i in (0, 2, 4)]


def _mix(a: list, b: list, p: float) -> list:
    """color-mix(in srgb, a p, b), which is also how a translucent layer
    composites over a colour."""
    return [p * x + (1 - p) * y for x, y in zip(a, b)]


def _ratio(a: list, b: list) -> float:
    def lum(c):
        f = [(v / 255) / 12.92 if v / 255 <= .04045 else (((v / 255) + .055) / 1.055) ** 2.4
             for v in c]
        return .2126 * f[0] + .7152 * f[1] + .0722 * f[2]
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + .05) / (lo + .05)


def _themes():
    page = PAGE.read_text(encoding="utf-8")
    for theme in ("_DARK", "_LIGHT"):
        block = page.split(f'{theme} = """', 1)[1].split('"""', 1)[0]
        tok = {k: _rgb(v) for k, v in re.findall(r"--([a-z0-9]+):(#[0-9a-fA-F]{6})", block)}
        for k, r, g, b, a in re.findall(
                r"--([a-z0-9]+):rgba\((\d+),(\d+),(\d+),([\d.]+)\)", block):
            tok[k] = ([int(r), int(g), int(b)], float(a))
        yield theme, tok


def _css_mix(src: str, selector: str) -> tuple:
    """(token, percent, into-token) of the colour:color-mix(...) in a rule."""
    i = src.index(selector + "{")
    rule = src[i:src.index("}", i)]
    m = re.search(r"color:color-mix\(in srgb,var\(--(\w+)\) (\d+)%,var\(--(\w+)\)\)", rule)
    assert m, f"{selector} lost its mixed text colour: {rule}"
    return m.group(1), int(m.group(2)) / 100, m.group(3)


def test_every_colour_the_summary_adds_reads_at_aa():
    src = TEMPLATE.read_text(encoding="utf-8")
    inks = {sel: _css_mix(src, sel) for sel in (
        ".tstat.ok", ".tstat.no", ".tsverdict.ok .tsvt", ".tsverdict.no .tsvt",
        ".tsum .gd", ".tsum .bd")}
    bad_chip = re.search(r"\.tsbad\{[^}]*color:color-mix\(in srgb,var\(--(\w+)\) (\d+)%,var\(--(\w+)\)\)",
                         src)
    assert bad_chip, ".tsbad lost its mixed ink"
    btn = re.search(r"\.maketrade,\.boardtools \.maketrade\{background:var\(--teal\);color:(#[0-9a-fA-F]{6})",
                    src)
    assert btn, "the Make trade button lost its ink"
    tint = re.search(r"\.tsteam\{[^}]*color-mix\(in srgb,var\(--tc,var\(--teal\)\) (\d+)%,var\(--panel\)\)",
                     src)
    assert tint, "the team card lost its tint"
    worst = []
    for theme, tok in _themes():
        panel = tok["panel"]
        tinted = {"ok": _mix(tok["tintg"][0], panel, tok["tintg"][1]),
                  "no": _mix(tok["tintb"][0], panel, tok["tintb"][1])}

        def ink(sel):
            a, p, b = inks[sel]
            return _mix(tok[a], tok[b], p)
        pairs = {
            # the status beside the buttons: on the panel and on the bar's tint
            "status ok on panel": (ink(".tstat.ok"), panel),
            "status ok on its bar": (ink(".tstat.ok"), tinted["ok"]),
            "status no on panel": (ink(".tstat.no"), panel),
            "status no on its bar": (ink(".tstat.no"), tinted["no"]),
            "verdict ok": (ink(".tsverdict.ok .tsvt"), tinted["ok"]),
            "verdict no": (ink(".tsverdict.no .tsvt"), tinted["no"]),
            "value up": (ink(".tsum .gd"), panel),
            "value down": (ink(".tsum .bd"), panel),
            "button": (_rgb(btn.group(1)), tok["teal"]),
            "figures label": (tok["fg4"], panel),
            "item line": (tok["fg2"], tok["card"]),
            "citation": (tok["fg4"], panel),
        }
        for ab, h in TEAM_HEX.items():
            top = _mix(_rgb(h), panel, int(tint.group(1)) / 100)   # the tint at its strongest
            pairs[f"label on {ab}"] = (tok["fg3"], top)
            pairs[f"issue chip on {ab}"] = (
                _mix(tok[bad_chip.group(1)], tok[bad_chip.group(3)], int(bad_chip.group(2)) / 100), top)
        for what, (fg, bg) in pairs.items():
            worst.append((round(_ratio(fg, bg), 2), theme, what))
    worst.sort()
    assert worst[0][0] >= 4.5, worst[:5]
