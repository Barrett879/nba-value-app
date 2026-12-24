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
- a "closest fix" is enough to clear its rule, breaks no rule the trade did not
  already break, and is no more than $0.1M too much, checked by actually
  changing the trade and asking the engine again; a prior-season exception
  also offers matching instead;
- the card's hard cap is the one in force AFTER the trade (a cap the trade
  creates binds, the lowest wins), a published apron-basis salary above the
  second apron is said beside the tax-basis figures, and a sign-and-trade
  carries its market value;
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
from utils import TEAM_HEX, TEAM_HEX_2  # noqa: E402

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
        _lift(src, "const WASH_A=", "\n}\n"),
        _lift(src, "function _lum(hex){", "\n}"),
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
          "const TEAM_COLORS = DATA.colors || {};\n"
          "const TEAM_COLORS_2 = DATA.colors2 || {};\n" + _prelude() + body)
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
        "fas": {"CCC": [{"n": "Free Agent Guy", "value": 10.0, "mv": 10.0, "pos": "PG",
                          "headshot": ""}]},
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
    # a sign-and-trade is salary sent out but never left CCC's payroll; below
    # the cap base year compensation does not shrink its matching credit
    assert (by["CCC"]["sntOut"], by["CCC"]["sntCredit"]) == (pytest.approx(12.5),
                                                             pytest.approx(12.5))
    assert by["AAA"]["sntOut"] == by["BBB"]["sntOut"] == 0
    # market value: what a team gets minus what it sends, the signed-and-traded
    # free agent included (he was counted 0, which credited the team that gave
    # him up), and it nets to zero
    assert [by[a]["value"] for a in "AAA BBB CCC".split()] == [
        pytest.approx(18.0), pytest.approx(-7.5), pytest.approx(-10.5)]
    assert sum(by[a]["value"] for a in by) == pytest.approx(0)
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


# ── the closest fix ──────────────────────────────────────────────────────────

FIX_BODY = r"""
const out=[];
const KEY=c=>/^MATCH_/.test(c)?"MATCH":c;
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
const codes=r=>new Set(r.violations.filter(v=>v.team==="AAA").map(v=>KEY(v.code)));
// a fix fails if its rule is still broken OR the fixed trade breaks anything
// the staged trade did not (above the second apron a second outgoing contract
// cleared MATCH_APRON and failed APRON2_AGGREGATION)
const breaks=(r,code,base)=>{const c=codes(r); return c.has(KEY(code))||[...c].some(x=>!base.has(x));};
for(const pay of PAYS) for(const outA of OUTS) for(const inA of INS) for(const hard of HARDS){
  const {trade,res}=verdict(pay,outA,inA,hard,0);
  const base=codes(res);
  const S=tradeSummary(trade,res);
  for(const v of S.violations.filter(v=>v.team==="AAA"&&SALARY_FIX.includes(v.code))){
    const row={pay,outA,inA,hard,code:v.code,fix:v.fix};
    const L=(v.fix.match(/takes back \$([\d.]+)M less/)||[])[1];
    const M=(v.fix.match(/sends out \$([\d.]+)M more/)||[])[1];
    if(L!==undefined){
      const l=Number(L); row.less=l;
      row.lessClears=!breaks(verdict(pay,outA,inA-l,hard,0).res,v.code,base);
      row.lessTight=l<0.2||breaks(verdict(pay,outA,inA-(l-0.1),hard,0).res,v.code,base);
    }
    if(M!==undefined){
      const m=Number(M); row.more=m;
      const fixed=verdict(pay,outA,inA,hard,m);
      row.moreClears=!breaks(fixed.res,v.code,base);
      row.moreTight=m<0.2||breaks(verdict(pay,outA,inA,hard,m-0.1).res,v.code,base);
      row.one=/ in one contract/.test(v.fix);
      row.aboveA2=payAfter(fixed.trade.teams[0])>CFG.apron2+1e-9;
      row.newCodes=[...codes(fixed.res)].filter(x=>!base.has(x));
    }
    out.push(row);
  }
}
JSON.stringify(out);
"""


def test_the_closest_fix_clears_its_rule_and_is_no_bigger_than_it_must_be(tmp_path):
    """Across every matching regime and both hard caps: apply the fix to the
    REAL trade (shrink the incoming salary, or send another player out) and ask
    the engine again. Each amount clears the rule and breaks nothing the trade
    did not already break; $0.1M less does not clear it."""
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
    # (test_a_prior_season_exception_offers_matching_instead has that one)
    assert {"MATCH_APRON", "MATCH_BELOW_APRON", "HARD_CAP_EXCEEDED"} <= codes, codes
    assert len(rows) > 40, len(rows)
    for r in rows:
        assert r["fix"], f"no fix offered for {r}"
        assert "more" in r, f"sending out more salary always clears these rules: {r}"
        assert r["moreClears"], f"the fix does not clear the rule: {r}"
        assert not r["newCodes"], f"the fix breaks another rule: {r}"
        assert r["moreTight"], f"the fix asks for more than it must: {r}"
        # still above the second apron after it, the added salary must be ONE
        # contract (the team cannot aggregate), and the hint says so; never
        # otherwise
        assert r["one"] == r["aboveA2"], r
        if "less" in r:
            assert r["lessClears"], f"the fix does not clear the rule: {r}"
            assert r["lessTight"], f"the fix asks for more than it must: {r}"
            assert r["less"] <= r["inA"] + 1e-9
    # the case the review found: above the second apron, $6.0M more as a second
    # contract (out $4M, in $10M) cleared matching and failed aggregation
    worst = [r for r in rows if r["pay"] == 230.0 and r["outA"] == 4.0 and r["inA"] == 10.0
             and r["hard"] is None and r["code"] == "MATCH_APRON"]
    assert worst and worst[0]["more"] == pytest.approx(10.0) and worst[0]["one"], worst
    assert any(r["one"] for r in rows) and not all(r["one"] for r in rows)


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


class _Cards(HTMLParser):
    """Each team card's figures as {label: value}, in order (the "?" a label
    carries for its tooltip dropped)."""
    def __init__(self):
        super().__init__()
        self.cards, self._in, self._key, self._buf = [], None, None, []

    def handle_starttag(self, tag, attrs):
        cls = dict(attrs).get("class") or ""
        if tag == "dl" and "tsnums" in cls.split():
            self.cards.append({})
        elif tag in ("dt", "dd") and self.cards:
            self._in, self._buf = tag, []
        elif tag == "sup" and self._in == "dt":
            self._in = "sup"

    def handle_endtag(self, tag):
        if tag == "sup" and self._in == "sup":
            self._in = "dt"
        elif tag in ("dt", "dd") and self._in == tag:
            txt = " ".join("".join(self._buf).split())
            if tag == "dt":
                self._key = txt
            else:
                self.cards[-1][self._key] = txt
            self._in = None

    def handle_data(self, data):
        if self._in in ("dt", "dd"):
            self._buf.append(data)


def _card_rows(html: str) -> list:
    p = _Cards()
    p.feed(html)
    return p.cards


def test_the_summary_html_says_everything_and_escapes_names(tmp_path):
    out = _summary(tmp_path, _league(), ["AAA", "BBB", "CCC"], ALL_MOVES, {"AAA": 2.0},
                   html=True)
    html, res = out["html"], out["res"]
    p = _parse(html)
    text = " ".join(" ".join(p.chunks).split())
    assert "This trade doesn't work" in text and "Edit trade" in text
    # a count of violations, worded like the status beside the button
    k = len(res["violations"])
    assert k >= 1 and f"It has {k} issue{'s' if k > 1 else ''}, listed below." in text
    assert "rules of the 2023 CBA" not in text
    # the sign-and-trade's salary is shown going out, with why payroll ignores it
    assert "Sign-and-trade out $12.5M, not on the payroll" in text
    # SYMMETRY: every card carries the same rows in the same order; the row
    # only CCC has a value for reads "None" on the others, and so does a
    # missing hard cap
    cards = _card_rows(html)
    assert len(cards) == 3 and all(list(c) == list(cards[0]) for c in cards), cards
    # no "After the trade" and no "Hard cap" (Barrett, 2026-12-10: "get rid of
    # these for the number line")
    assert list(cards[0]) == ["Salary in", "Salary out", "Sign-and-trade out", "Payroll",
                              "Roster", "Market value"]
    assert "After the trade" not in text and "Hard cap" not in text
    assert [c["Sign-and-trade out"] for c in cards] == [
        "None", "None", "$12.5M, not on the payroll"]
    # AAA takes the sign-and-trade, which hard-caps it at the first apron: told
    # in Good to know, by the engine's own note
    assert any(x["code"] == "HARDCAP_APRON1_SNT" and x["team"] == "AAA" for x in res["notes"])
    # the payroll's change and only that (Barrett, 2026-12-10: "just keep the
    # +-"): AAA takes on $14.5M (red), BBB sheds $2.0M (green), CCC's payroll
    # does not move ("$0.0M", uncoloured, as Market value prints it)
    assert [c["Payroll"] for c in cards] == ["+$14.5M", "-$2.0M", "$0.0M"]
    assert '<dt>Payroll</dt><dd class="bd">+$14.5M</dd>' in html
    assert '<dt>Payroll</dt><dd class="gd">-$2.0M</dd>' in html
    assert '<dt>Payroll</dt><dd class="">$0.0M</dd>' in html
    # Barrett had the "Rules checked as of" date removed (2026-12-10)
    assert "Rules checked" not in text
    for v in res["violations"]:
        assert " ".join(v["message"].split()) in text
    for x in res["notes"]:
        assert " ".join(x["message"].split()) in text
    for name in ("Alpha City Aces", "Bravo Town Bears", "Charlie Cats", "Alpha One",
                 "Bravo Two", "Free Agent Guy", "Two Way Kid", "2028 BBB 1st", "$2.0M cash"):
        assert name in text, name
    # a plain count of seasons is spelled out; a two-way says so
    assert "SF $20.0M · 2 yrs" in text and "SF $0.7M · two-way" in text
    assert "PG $12.5M first year · sign-and-trade" in text
    # the position is the board's own chip (Barrett, 2026-12-10: "i like the
    # white box"), never plain text; picks and cash carry none
    assert '<div class="tsis"><span class="poschip">SF</span>$20.0M · 2 yrs' in html
    assert '<div class="tsis"><span class="poschip">PG</span>$12.5M first year' in html
    assert html.count('class="poschip"') == 5     # four players and the sign-and-trade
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
    # Edit trade at the top AND at the foot: on a phone a three-team summary
    # runs past two screens and Back leaves the page
    backs = [a for t, a in p.tags if t == "button" and "tsback" in (a.get("class") or "")]
    assert len(backs) == 2, backs
    # Barrett: "the restictions should be at the bottom instead of the top":
    # the verdict, then the teams, then why (issues, then notes), then the link
    order = [html.index(x) for x in ('id="tsumttl"', 'class="tsteams"',
                                     '<div class="tsh">Why it doesn\'t work</div>',
                                     '<div class="tsh">Good to know</div>', 'class="sharerow"')]
    assert order == sorted(order), order


def test_each_card_reads_name_what_it_gets_then_figures(tmp_path):
    """Name, Receives, Sends, then the figures at the foot of cards stretched
    to the same height, so the figures line up across a row. 2c7c82c put the
    figures straight under the name with unstretched cards (no blank band in
    a shorter card); Barrett, 2026-12-10: "i like it better the other way
    round, still not sure about what to do with the empty space though"."""
    html = _summary(tmp_path, _league(), ["AAA", "BBB", "CCC"], ALL_MOVES, {"AAA": 2.0},
                    html=True)["html"]
    cards = html.split('<div class="tsteam" ')[1:]
    assert len(cards) == 3
    for c in cards:
        assert (c.index('class="tsth"') < c.index('<div class="tslbl">Receives</div>')
                < c.index('<div class="tsfill"') < c.index('class="tsnums"'))
    src = TEMPLATE.read_text(encoding="utf-8")
    grid = src[src.index(".tsteams{"):src.index("}", src.index(".tsteams{"))]
    assert "align-items" not in grid, "the cards stretch, so the figures line up"
    # the band between Sends and the figures is the filler's, not .tstop's
    assert ".tsfill{flex:1 1 auto" in src and ".tstop{min-width:0}" in src


def test_the_blank_band_carries_the_team_logo(tmp_path):
    """Barrett, 2026-12-10, on the band a shorter card has under Sends: "try
    the faint logo". Each card's filler carries ITS team's logo, faint, and
    only a plain https address reaches the CSS."""
    data = _league()
    data["logos"]["CCC"] = "https://cdn.example/c.svg') ; background:red; x:url('"
    html = _summary(tmp_path, data, ["AAA", "BBB", "CCC"], ALL_MOVES, {"AAA": 2.0},
                    html=True)["html"]
    fills = re.findall(r'<div class="tsfill"[^>]*></div>', html)
    assert fills == ['<div class="tsfill" style="--tlogo:url(\'https://cdn.example/a.svg\')"></div>',
                     '<div class="tsfill" style="--tlogo:url(\'https://cdn.example/b.svg\')"></div>',
                     '<div class="tsfill"></div>']
    # the bad address never reaches a style (it is inert text in the header's
    # <img src>, which takes no CSS)
    assert not re.search(r'style="[^"]*background:red', html)
    src = TEMPLATE.read_text(encoding="utf-8")
    rule = src[src.index(".tsfill::before{"):src.index("}", src.index(".tsfill::before{"))]
    opacity = float(re.search(r"opacity:([\d.]+)", rule).group(1))
    assert 0 < opacity <= .15, "faint, never a second header"
    assert "max-width:150px" in rule and "contain" in rule
    # hidden in a band too short to show it at a readable size
    assert re.search(r"@container \(max-height:\d+px\)\{\.tsfill::before\{display:none\}\}", src)


def test_each_player_carries_his_barrett_score(tmp_path):
    """Barrett, 2026-12-10: "include Score for this season for each player".
    As his board card prints it: this season's score, or for a player who has
    not played this season his last one, tagged with that season."""
    data = _league()
    data["teams"]["AAA"]["players"][0]["barrett"] = 12.34              # Alpha One
    data["teams"]["BBB"]["players"][0].update(barrett=8.04, bs_yr="2025-26")
    data["teams"]["CCC"]["players"][0]["barrett"] = None             # Two Way Kid
    data["fas"]["CCC"][0]["barrett"] = 5.56                          # sign-and-trade
    text = _text(_summary(tmp_path, data, ["AAA", "BBB", "CCC"], ALL_MOVES, {"AAA": 2.0},
                          html=True)["html"])
    assert "SF $20.0M · 2 yrs · 12.3 BS · from AAA" in text
    assert "C $25.0M · 2 yrs · 8.0 BS (2025-26) · from BBB" in text
    assert "PG $12.5M first year · 5.6 BS · sign-and-trade · from CCC" in text
    # no score on file: nothing, never "null BS" or "NaN"
    assert "SF $0.7M · two-way · from CCC" in text
    assert "null" not in text and "NaN" not in text and "undefined" not in text


def test_a_legal_summary_reads_trade_works(tmp_path):
    moves = {"P|AAA|Alpha One": {"to": "BBB"}, "P|BBB|Bravo Two": {"to": "AAA"}}
    html = _summary(tmp_path, _league(), ["AAA", "BBB"], moves, html=True)["html"]
    text = " ".join(" ".join(_parse(html).chunks).split())
    assert "Trade works" in text and "doesn't work" not in text
    assert "Why it doesn't work" not in text
    assert ("By HoopsValue market value, Alpha City Aces win this trade, coming out "
            "$7.0M ahead.") in text
    assert "surplus" not in text
    assert ("It passes every rule HoopsValue checks: salary matching, the aprons, hard "
            "caps, roster limits, the pick rules and trade dates.") in text
    # AAA takes on $5.0M, BBB sheds it
    assert '<dt>Payroll</dt><dd class="bd">+$5.0M</dd>' in html
    assert '<dt>Payroll</dt><dd class="gd">-$5.0M</dd>' in html


def test_receives_items_wear_the_board_colours(tmp_path):
    """Barrett, 2026-12-10: "lets get some color in there". A player (or a
    sign-and-trade) keeps the wash of the team he comes FROM, exactly the
    board's teamWash for that team, as his card does in a Receives box; picks
    and cash stay plain, as pick cards do on the board."""
    data = _league()
    data["colors2"] = {"AAA": "#BA9653", "BBB": "#FEC524", "CCC": "#000000"}
    body = ("state.teams=['AAA','BBB','CCC'];state.cash={AAA:2.0};state.moves="
            + json.dumps(ALL_MOVES) + ";\n"
            "const trade=buildTrade(), res=validateTrade(trade), S=tradeSummary(trade,res);\n"
            "JSON.stringify({html:summaryHTML(S,'u',false), "
            "wash:{AAA:teamWash('AAA'),BBB:teamWash('BBB'),CCC:teamWash('CCC')}});\n")
    out = _run(data, body, tmp_path, "wash")
    html, wash = out["html"], out["wash"]
    assert all(w.startswith("linear-gradient(") for w in wash.values()), wash
    items = {}
    for m in re.finditer(r'<div class="tsi((?: \w+)*)"(?: style="--pw:([^"]*)")?>.*?'
                         r'<div class="tsin">(.*?)</div>', html, re.S):
        items[m.group(3)] = (m.group(1).strip(), m.group(2))
    assert items["Bravo Two"] == ("", wash["BBB"])
    assert items["Alpha One"] == ("", wash["AAA"])
    assert items["Bad &lt;b&gt;Name&lt;/b&gt; &amp; Co"] == ("", wash["AAA"])
    assert items["Two Way Kid"] == ("", wash["CCC"])
    assert items["Free Agent Guy"] == ("", wash["CCC"])      # sign-and-trade, from CCC
    plain = {k: v for k, v in items.items() if v[1] is None}
    assert sorted(v[0] for v in plain.values()) == ["cash", "pick", "pick"], plain
    # no wash without both team colours: the board's rule, not a half gradient
    out = _run(_league(), body, tmp_path, "wash_none")
    assert "--pw:" not in out["html"] and set(out["wash"].values()) == {""}
    # the rule that paints it: the board's wash and green incoming edge, and
    # background-COLOR, since the shorthand would reset the image and wipe it
    src = TEMPLATE.read_text(encoding="utf-8")
    rule = src[src.index(".tsi{"):src.index("}", src.index(".tsi{"))]
    assert "background-image:var(--pw,none)" in rule
    assert "border-left:3px solid var(--good)" in rule
    assert "background:" not in rule.replace("background-color:", "").replace(
        "background-image:", "")

def test_the_status_and_the_button(tmp_path):
    body = r"""
const ok={legal:true,violations:[]}, one={legal:false,violations:[{}]},
      two={legal:false,violations:[{},{}]};
JSON.stringify({idle:tradeStatus(null,false), ok:tradeStatus(ok,true),
  one:tradeStatus(one,true), two:tradeStatus(two,true),
  wait:tradeStatus(one,true,{waive:[],from:"2026-12-15"}),
  wait2:tradeStatus(one,true,{waive:[],from:"2027-01-15"}),
  roster:tradeStatus(one,true,{waive:[{abbr:"DAL",two_way:false,n:1}],from:null}),
  roster2:tradeStatus(one,true,{waive:[{abbr:"DAL",two_way:false,n:1},{abbr:"LAL",two_way:true,n:1}],from:null}),
  both:tradeStatus(one,true,{waive:[{abbr:"DAL",two_way:false,n:2}],from:"2026-12-15"}),
  off:makeBtn(false,"top"), on:makeBtn(true,"bottom")});
"""
    got = _run(_league(), body, tmp_path, "status_btn")
    assert got["idle"] == ""
    assert "Trade works" in got["ok"] and 'class="tstat ok"' in got["ok"]
    assert "Doesn't work: 1 issue<" in got["one"] + "<"
    assert "Doesn't work: 2 issues" in got["two"]
    # a trade held up only by soft issues is amber and says what it takes (the
    # year only when it is not this year's; the league's "today" is 2026-12-09)
    assert 'class="tstat soft"' in got["wait"] and got["wait"].endswith("Works from Dec 15</span>")
    assert got["wait2"].endswith("Works from Jan 15, 2027</span>")
    assert 'class="tstat soft"' in got["roster"]
    assert got["roster"].endswith("Works once DAL waives a player</span>")
    assert got["roster2"].endswith("Works with roster moves</span>")
    assert got["both"].endswith("Works from Dec 15 with a roster move</span>")
    assert "disabled" in got["off"] and 'data-make="top"' in got["off"]
    assert "disabled" not in got["on"] and 'data-make="bottom"' in got["on"]


# ── what the review of 8397426 found (2026-12-10) ───────────────────────────

def _text(html: str) -> str:
    return " ".join(" ".join(_parse(html).chunks).split())


def _hc_case(tmp_path, committed, hard, label, outs, ins):
    data = _league()
    data["teams"]["AAA"] = _team("Alpha City Aces",
                                 [_player(f"Out {i}", x) for i, x in enumerate(outs)],
                                 committed=committed, hard_cap=hard, label=label)
    data["teams"]["BBB"]["players"] = [_player(f"In {i}", x) for i, x in enumerate(ins)]
    moves = {f"P|AAA|Out {i}": {"to": "BBB"} for i in range(len(outs))}
    moves.update({f"P|BBB|In {i}": {"to": "AAA"} for i in range(len(ins))})
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves, html=True)
    aaa = next(t for t in out["S"]["teams"] if t["abbr"] == "AAA")
    return out, aaa, _text(out["html"])


def test_a_hard_cap_the_trade_creates_is_told_in_good_to_know(tmp_path):
    """The cards carried a "Hard cap" row until 2026-12-10, when Barrett asked
    to "get rid of these for the number line". A cap the trade itself creates
    still reaches the reader, as the engine's HARDCAP_* note in Good to know,
    and a trade that breaks a hard cap still says so in its issues."""
    c = CFG_JSON
    # HOU-like: capped at the second apron, takes back more than it sends,
    # which caps it at the FIRST apron
    out, aaa, text = _hc_case(tmp_path, 200.414, c["apron2"], "2nd apron", [7.0], [11.8])
    assert out["S"]["legal"]
    notes = [x for x in out["res"]["notes"] if x["code"] == "HARDCAP_APRON1"]
    assert notes and all(" ".join(x["message"].split()) in text for x in notes)
    assert text.index("Good to know") < text.index(" ".join(notes[0]["message"].split()))
    assert "Hard cap" not in text and "hardCap" not in aaa
    # uncapped, combines two salaries under the second apron: capped there now
    out, aaa, text = _hc_case(tmp_path, 218.137, None, "", [5.0, 5.0], [10.0])
    notes = [x for x in out["res"]["notes"] if x["code"] == "HARDCAP_APRON2_AGG"]
    assert out["S"]["legal"] and notes
    assert all(" ".join(x["message"].split()) in text for x in notes)
    # over a hard cap: an issue with its rule, and the plural
    out, aaa, text = _hc_case(tmp_path, 198.658, c["apron1"], "1st apron", [5.0], [15.4])
    over = [v for v in out["res"]["violations"] if v["code"] == "HARD_CAP_EXCEEDED"]
    assert over and " ".join(over[0]["message"].split()) in text
    assert len(out["res"]["violations"]) == 2 and "It has 2 issues, listed below." in text


def test_a_team_published_above_the_second_apron_is_told_so(tmp_path):
    """DEN: $218.1M on the tax basis the site prices on, $224.8M on the apron
    basis it published. The summary said "It clears ... the aprons" and "$3.5M
    under the second" above a note saying the trade is prohibited outright on
    that published basis. TEXT ONLY: no room figure is derived from it."""
    data = _league()
    data["teams"]["AAA"] = _team("Alpha City Aces", [
        _player("Five A", 5.0), _player("Five B", 5.0), _player("Twelve", 12.0)],
        committed=218.137)
    data["teams"]["AAA"]["apron_salary"] = 224.8
    data["teams"]["BBB"]["players"] = [_player("Ten", 10.0, 8.0), _player("Twelve B", 12.0)]
    agg = {"P|AAA|Five A": {"to": "BBB"}, "P|AAA|Five B": {"to": "BBB"},
           "P|BBB|Ten": {"to": "AAA"}}
    out = _summary(tmp_path, data, ["AAA", "BBB"], agg, html=True)
    text = _text(out["html"])
    assert out["S"]["legal"] and out["S"]["apronBlocked"] == ["AAA"]
    assert any("prohibited outright" in x["message"] for x in out["res"]["notes"])
    assert ("It works on the tax-basis salary HoopsValue uses. On AAA's published "
            "apron-basis salary it would be prohibited outright; see Good to know.") in text
    assert "It passes every rule" not in text
    assert "$224.8M published, over the second apron before the trade" in text
    h = out["html"]
    assert (h.index('class="tsteams"') < h.index('class="winline"')
            < h.index('<div class="tsh">Good to know</div>') < h.index('class="sharerow"'))
    # symmetry: the partner's card carries the row too, with nothing to flag
    cards = _card_rows(out["html"])
    assert list(cards[0]) == list(cards[1]) and "Apron basis" in cards[1]
    assert [c["Apron basis"] for c in cards] == [
        "$224.8M published, over the second apron before the trade", "—"]
    # a one-for-one has no apron-2 note: the plain verdict, the row stays
    one = {"P|AAA|Twelve": {"to": "BBB"}, "P|BBB|Twelve B": {"to": "AAA"}}
    out = _summary(tmp_path, data, ["AAA", "BBB"], one, html=True)
    text = _text(out["html"])
    assert out["S"]["legal"] and out["S"]["apronBlocked"] == []
    assert "It passes every rule HoopsValue checks" in text
    assert "$224.8M published, over the second apron before the trade" in text
    # published in the same band as the tax basis: no row, no caveat
    data["teams"]["AAA"]["apron_salary"] = 219.0
    out = _summary(tmp_path, data, ["AAA", "BBB"], agg, html=True)
    assert out["S"]["apronBlocked"] == []
    assert all(t["apronBasis"] == "" for t in out["S"]["teams"])
    assert "Apron basis" not in out["html"]


def test_a_sign_and_trade_carries_his_market_value(tmp_path):
    """The free agent counted $0, so the winner line could name the team that
    gave him up. Offseason (sign-and-trades are legal), $20.0M of market value
    for a $20.0M player worth $5.0M."""
    data = _league()
    data["today"] = "2026-08-01"
    data["fas"] = {"CCC": [{"n": "Star Free Agent", "value": 20.0, "mv": 20.0, "pos": "SG",
                            "headshot": ""}]}
    data["teams"]["AAA"]["players"] = [_player("Role Twenty", 20.0, 5.0)]
    moves = {"F|CCC|Star Free Agent": {"to": "AAA", "salary": 20.0},
             "P|AAA|Role Twenty": {"to": "CCC"}}
    S = _summary(tmp_path, data, ["AAA", "CCC"], moves)["S"]
    by = {t["abbr"]: t for t in S["teams"]}
    assert S["legal"] is True, S["violations"]
    assert (by["AAA"]["value"], by["CCC"]["value"]) == (pytest.approx(15.0), pytest.approx(-15.0))
    assert S["winner"] == {"name": "Alpha City Aces", "value": pytest.approx(15.0)}
    # no market value: he counts nothing, NOT the $2.1M his salary is seeded at
    data["fas"]["CCC"][0].update({"value": 2.1, "mv": None})
    S = _summary(tmp_path, data, ["AAA", "CCC"], moves)["S"]
    by = {t["abbr"]: t for t in S["teams"]}
    assert by["AAA"]["value"] == pytest.approx(-5.0)


def test_the_page_ships_the_free_agents_market_value_apart_from_his_salary():
    """`value` seeds the editable starting salary (2.1 when there is none), so
    the market value rides in its own key, None when there is none."""
    src = PAGE.read_text(encoding="utf-8")
    assert '"value": round(f.get("value") or 2.1, 1),' in src
    assert '"mv": round(f["value"], 1) if f.get("value") else None,' in src


def test_cash_with_no_partner_yet_does_not_break_the_board(tmp_path):
    """One team picked, cash typed: buildTrade threw on tt[undefined] and every
    later render (tabs, + Add team, the x) threw with it."""
    body = r"""
state.teams=["AAA",""]; state.moves={}; state.cash={AAA:"2"};
const a=buildTrade();
state.teams=["AAA","",""];
const b=buildTrade();
state.teams=["AAA","BBB"];
const c=buildTrade();
JSON.stringify({a:a.teams.map(t=>[t.abbr,t.cash_out,t.cash_to||null]), b:b.teams.length,
  c:c.teams.map(t=>[t.abbr,t.cash_out,t.cash_in,t.cash_to||null])});
"""
    got = _run(_league(), body, tmp_path, "cash_one")
    assert got["a"] == [["AAA", 0, None]]
    assert got["b"] == 1
    # with a partner the same cash goes to it
    assert got["c"] == [["AAA", 2, 0, "BBB"], ["BBB", 0, 2, None]]
    # and a lone team never gets a status or a Make trade button
    r = _render_src()
    assert r.index("if(n<2){") < r.index('<div class="tradebar')


TPE_PRIOR_BODY = r"""
function go(moves){ state.teams=["AAA","BBB"]; state.cash={}; state.moves=moves;
  const trade=buildTrade(), res=validateTrade(trade); return {trade,res,S:tradeSummary(trade,res)}; }
const aaa=r=>r.violations.filter(v=>v.team==="AAA").map(v=>v.code).sort();
const fixOf=r=>(r.S.violations.find(v=>v.code==="TPE_PRIOR_APRON1")||{}).fix;
const out={};
// absorbs $6.9M into last season's $7.0M exception, sends nothing back
let r=go({"P|BBB|Absorbed":{to:"AAA",tpe:true}});
out.solo={codes:aaa(r.res),fix:fixOf(r)};
const m=Number((out.solo.fix.match(/sending out \$([\d.]+)M more/)||[])[1]);
out.m=m;
// do what it says: turn the exception off, send that much out, ask again
DATA.teams.AAA.players.push({n:"Extra",salary:m,value:0,two_way:false});
out.applied=aaa(go({"P|BBB|Absorbed":{to:"AAA"},"P|AAA|Extra":{to:"BBB"}}).res);
DATA.teams.AAA.players.push({n:"Short",salary:Math.round((m-0.1)*10)/10,value:0,two_way:false});
out.short=aaa(go({"P|BBB|Absorbed":{to:"AAA"},"P|AAA|Short":{to:"BBB"}}).res);
// one for one: the $7.6M going out already matches the $6.9M coming in
r=go({"P|BBB|Absorbed":{to:"AAA",tpe:true},"P|AAA|Out One":{to:"BBB"}});
out.pair={codes:aaa(r.res),fix:fixOf(r)};
out.pairApplied=aaa(go({"P|BBB|Absorbed":{to:"AAA"},"P|AAA|Out One":{to:"BBB"}}).res);
JSON.stringify(out);
"""


def test_a_prior_season_exception_offers_matching_instead(tmp_path):
    """The only salary fix for TPE_PRIOR_APRON1 is getting under the first
    apron: it asked ORL for $18.2M where matching the player needed $6.9M,
    and for $10.6M on a trade that already matched with the toggle off."""
    data = _league()
    data["teams"]["AAA"] = _team("Alpha City Aces", [_player("Out One", 7.6)], committed=220.0)
    data["teams"]["AAA"]["tpes"] = [{"amt": 7.0, "player": "Old Guy", "prior": True, "snt": False}]
    data["teams"]["BBB"]["players"] = [_player("Absorbed", 6.9)]
    got = _run(data, TPE_PRIOR_BODY, tmp_path, "tpe_prior")
    assert got["solo"]["codes"] == ["TPE_PRIOR_APRON1"]
    assert got["solo"]["fix"] == (
        "To clear this, AAA sends out $17.9M more salary. Or turn off via TPE and match "
        "the salary instead, sending out $6.9M more.")
    assert got["applied"] == [], "the matching route it names does not work"
    assert got["short"] == ["MATCH_APRON"], "the matching route asks for more than it must"
    assert got["pair"]["codes"] == ["TPE_PRIOR_APRON1"]
    assert got["pair"]["fix"] == (
        "To clear this, AAA sends out $10.3M more salary. Or turn off via TPE and match "
        "the salary instead: what AAA sends out already covers it.")
    assert got["pairApplied"] == []
    # just over the first apron the salary fix is the SMALLER one, and the
    # matching route is not offered ($3.4M to match against $2.9M to get under)
    data["teams"]["AAA"]["committed"] = data["teams"]["AAA"]["payroll"] = 205.0
    got = _run(data, TPE_PRIOR_BODY, tmp_path, "tpe_prior_205")
    assert got["solo"]["fix"] == (
        "To clear this, AAA takes back $2.9M less salary or sends out $2.9M more."), got["solo"]


def test_a_matching_fix_says_matched_salary_when_some_goes_into_an_exception(tmp_path):
    """Cutting the player absorbed into an exception never helps matching; the
    hint is sized on matched salary and now says so. AAA also finishes at 15
    standard contracts, so the 'less' ghost must not read as a 16th."""
    data = _league()
    data["teams"]["AAA"] = _team("Alpha City Aces", [_player("Five", 5.0)], committed=195.0)
    data["teams"]["AAA"]["tpes"] = [{"amt": 15.0, "player": "New Guy", "prior": False,
                                     "snt": False}]
    data["teams"]["BBB"]["players"] = [_player("Absorbed", 15.0), _player("Matched", 12.0)]
    moves = {"P|BBB|Absorbed": {"to": "AAA", "tpe": True}, "P|BBB|Matched": {"to": "AAA"},
             "P|AAA|Five": {"to": "BBB"}}
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves)
    assert next(t for t in out["S"]["teams"] if t["abbr"] == "AAA")["rosterAfter"] == 15
    v = next(v for v in out["S"]["violations"] if v["code"] == "MATCH_APRON")
    assert v["fix"] == (
        "To clear this, AAA takes back $7.0M less matched salary (salary going into a "
        "trade exception does not count) or sends out $7.0M more.")
    # without an exception in the trade, the plain words
    moves["P|BBB|Absorbed"] = {"to": "AAA"}
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves)
    v = next(v for v in out["S"]["violations"] if v["code"] == "MATCH_APRON")
    assert "less salary" in v["fix"] and "matched salary" not in v["fix"]


def test_an_open_summary_survives_a_remount_of_the_frame():
    """A theme toggle mounts a new frame document; the open summary is parked
    on the parent window, keyed by the trade, and taken back at load."""
    src = TEMPLATE.read_text(encoding="utf-8")
    st = _lift(src, "function stashSummary(open){", "\n}")
    assert "window.parent.__tmSummary={tok:serialize(),scroll:tmScroll,opener:tmOpener}" in st
    assert "delete window.parent.__tmSummary" in st
    assert "stashSummary(true)" in _lift(src, "function openSummary(){", "\n}")
    assert "stashSummary(false)" in _lift(src, "function closeSummary(){", "\n}")
    tail = src[src.index("if(DATA.initial) restore(DATA.initial);"):]
    i = tail.index("s.tok===serialize()")
    assert i < tail.index("render();"), "the summary must be taken back BEFORE the first render"


def _wait_league(today, signed="2026-07-10", via="standard", raise_pct=None):
    data = _league()
    data["today"] = today
    fresh = _player("Fresh Signing", 10.0, 3.0)
    fresh.update({"signed_date": signed, "signed_via": via})
    if raise_pct is not None:
        fresh["raise_pct"] = raise_pct
    data["teams"]["AAA"] = _team("Alpha City Aces", [fresh, _player("Big Salary", 30.0)],
                                 committed=200.0)
    data["teams"]["BBB"]["players"] = [_player("Ten Back", 10.0, 2.0),
                                       _player("Twenty Five", 25.0)]
    return data


ONE_FOR_ONE = {"P|AAA|Fresh Signing": {"to": "BBB"}, "P|BBB|Ten Back": {"to": "AAA"}}


def test_a_trade_that_only_has_to_wait_reads_amber_with_its_day(tmp_path):
    """Barrett, 2026-12-10, on a Lakers/Nets trade held up by the Dec 15 rule:
    "if theres a concern that revolves around time you can make it yellow
    instead of red. cause it's not that it doesnt work, it just doesnt work at
    the moment." The day is asked of the engine, never read out of a message."""
    out = _summary(tmp_path, _wait_league("2026-12-09"), ["AAA", "BBB"], ONE_FOR_ONE, html=True)
    S, html = out["S"], out["html"]
    text = _text(html)
    assert [v["code"] for v in S["violations"]] == ["RECENTLY_SIGNED"]
    assert S["plan"] == {"waive": [], "from": "2026-12-15", "day": "2026-12-15"}
    # Barrett, 2026-12-10: "the 12/15 and waive should be bottom text and top
    # text should be conditional works", worded "After December 15th; ..."
    assert 'class="tsverdict soft"' in html
    assert '<h2 class="tsvt" id="tsumttl" tabindex="-1">Works with conditions</h2>' in html
    assert '<div class="tsvs">After December 15th.</div>' in html
    assert "This trade doesn't work" not in text and "Why it doesn't work" not in text
    assert "Why it has to wait" in text and "Nothing else stands" not in text
    assert html.count('class="vio soft"') == 1
    # no amber "Not yet" chip (Barrett: "get rid of this"), and no red count
    assert "tsbad" not in html and "Not yet" not in text
    # the engine agrees: the day before, still the rule; that day, a legal trade
    body = ("state.teams=['AAA','BBB'];state.cash={};state.moves=" + json.dumps(ONE_FOR_ONE)
            + ";const t=buildTrade();JSON.stringify(['2026-12-14','2026-12-15']"
            ".map(d=>validateTrade({trade_date:d,teams:t.teams}).legal));")
    assert _run(_wait_league("2026-12-09"), body, tmp_path, "wait_days") == [False, True]
    # the Jan 15 rule (a Bird re-signing with a raise over 20%): next year's day
    out = _summary(tmp_path, _wait_league("2026-12-09", via="bird_resign", raise_pct=25.0),
                   ["AAA", "BBB"], ONE_FOR_ONE, html=True)
    assert out["S"]["plan"] == {"waive": [], "from": "2027-01-15", "day": "2027-01-15"}
    assert '<div class="tsvs">After January 15th, 2027.</div>' in out["html"]


def test_the_conditions_read_after_the_day_then_each_waiver(tmp_path):
    """Barrett, 2026-12-10: "do After December 15th; CHA waives 2 players"."""
    body = r"""
const w=(from,waive)=>planWhen({from,waive},"2026-12-09");
const days=[1,2,3,4,11,12,13,21,22,23,31].map(d=>planWhen({from:"2027-01-"+String(d).padStart(2,"0"),waive:[]},"2027-01-01"));
JSON.stringify({days, both:w("2026-12-15",[{abbr:"CHA",two_way:false,n:2}]),
  day:w("2026-12-15",[]), year:w("2027-01-15",[]),
  two:w(null,[{abbr:"DAL",two_way:false,n:1},{abbr:"LAL",two_way:true,n:1}]),
  three:w("2026-12-15",[{abbr:"DAL",two_way:false,n:1},{abbr:"LAL",two_way:true,n:2}])});
"""
    got = _run(_league(), body, tmp_path, "when")
    assert got["days"] == [f"After January {d}" for d in (
        "1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "23rd", "31st")]
    assert got["both"] == "After December 15th; CHA waives 2 players"
    assert got["day"] == "After December 15th"
    assert got["year"] == "After January 15th, 2027"
    assert got["two"] == "DAL waives a player; LAL waives a two-way player"
    assert got["three"] == "After December 15th; DAL waives a player; LAL waives 2 two-way players"

def test_a_wait_beside_a_real_problem_stays_red_but_the_wait_is_amber(tmp_path):
    mixed = {"P|AAA|Fresh Signing": {"to": "BBB"}, "P|BBB|Twenty Five": {"to": "AAA"}}
    out = _summary(tmp_path, _wait_league("2026-12-09"), ["AAA", "BBB"], mixed, html=True)
    S, html = out["S"], out["html"]
    assert sorted(v["code"] for v in S["violations"]) == ["MATCH_APRON", "RECENTLY_SIGNED"]
    assert S["plan"] is None
    assert 'class="tsverdict no"' in html and "This trade doesn't work" in _text(html)
    assert html.count('class="vio soft"') == 1 and html.count('class="vio"') == 1
    assert 'class="tsbad">2 issues<' in html


def test_a_wait_that_ends_after_a_window_closes_stays_red(tmp_path):
    """October 1, a sign-and-trade plus a player who can be traded from Dec 20:
    by Dec 20 the regular season has started and sign-and-trades are over, so
    waiting does not make this trade work."""
    data = _wait_league("2026-10-01", signed="2026-09-20")
    moves = {"F|CCC|Free Agent Guy": {"to": "AAA", "salary": 10.0},
             "P|AAA|Fresh Signing": {"to": "CCC"}}
    out = _summary(tmp_path, data, ["AAA", "CCC"], moves, html=True)
    S = out["S"]
    assert [v["code"] for v in S["violations"]] == ["RECENTLY_SIGNED"]
    assert S["plan"] is None
    assert 'class="tsverdict no"' in out["html"]
    # the wait itself is still a wait
    assert out["html"].count('class="vio soft"') == 1
    # and the red verdict says why waiting does not fix it, dated (review,
    # 2026-12-11: it listed only the amber wait under "doesn't work")
    assert [(v["code"], v["message"]) for v in S["later"]] == [
        ("SNT_SEASON", "On Dec 20: Sign-and-trades are only allowed before the regular season starts.")]
    text = _text(out["html"])
    assert "Why waiting does not fix it" in text
    assert text.index("Why it doesn't work") < text.index("Why waiting does not fix it")
    # a wait is no red chip on its team's card, and a later issue is not today's
    assert "tsbad" not in out["html"]


def test_a_rule_that_changes_with_the_season_is_not_a_wait(tmp_path):
    """June 30, a team taking two players for one goes to 16 contracts: illegal
    in season, legal the next morning when the offseason limit (21) starts.
    That is not a waiting period on the trade: it reads as the roster move it
    is ("Works once AAA waives a player"), never "Works from July 1"."""
    data = _league()
    data["today"] = "2027-06-30"
    data["teams"]["AAA"] = _team("Alpha City Aces", [_player("Solo", 6.0)], std=15)
    data["teams"]["BBB"]["players"] = [_player("Three A", 3.0), _player("Three B", 3.0)]
    moves = {"P|AAA|Solo": {"to": "BBB"}, "P|BBB|Three A": {"to": "AAA"},
             "P|BBB|Three B": {"to": "AAA"}}
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves, html=True)
    assert [v["code"] for v in out["S"]["violations"]] == ["ROSTER_MAX"]
    assert out["S"]["plan"] == {"waive": [{"abbr": "AAA", "two_way": False, "n": 1}],
                                "from": None, "day": None}
    text = _text(out["html"])
    assert '<div class="tsvs">AAA waives a player.</div>' in out["html"] and "July" not in text


def test_a_wait_past_the_trade_deadline_works_after_the_season(tmp_path):
    """Review, 2026-12-11: Cam Thomas (signed 2026-11-30) in any trade read
    "Works from Feb 28, 2027", and the deadline is Feb 11: no trade can be made
    that day. A wait that ends after the deadline is a trade for after the
    season. No team can trade until the regular season is over (TRADE_WINDOW,
    a wait), so the waits are over on Apr 12, the first day a team whose
    season is over can trade, and the engine is asked about that day; Good to
    know says a team still playing cannot (2026-12-15: it was asked about June
    30, on the belief that nobody traded until the Finals ended)."""
    out = _summary(tmp_path, _wait_league("2026-12-11", signed="2026-11-30"),
                   ["AAA", "BBB"], ONE_FOR_ONE, html=True)
    S, html = out["S"], out["html"]
    assert [v["code"] for v in S["violations"]] == ["RECENTLY_SIGNED"]
    assert S["plan"] == {"waive": [], "from": "2027-04-12", "day": "2027-04-12", "late": True}
    assert '<div class="tsvs">After the season.</div>' in html
    assert [n["code"] for n in S["notes"] if not n["team"]] == ["TRADE_AFTER_SEASON"]
    assert "a team still in the play-in or the playoffs cannot until it is eliminated" in _text(html)
    # no day on which no trade can be made; the rule's own sentence keeps its date
    assert "February 28" not in _text(html) and "Feb 28" not in _text(html)
    assert "cannot be traded until 2027-02-28" in _text(html)
    body = ("JSON.stringify([planTitle({waive:[],from:'2027-02-28',late:true},'2026-12-11'),"
            "planTitle({waive:[{abbr:'AAA',two_way:false,n:1}],from:'2027-02-28',late:true},'2026-12-11'),"
            "planWhen({waive:[{abbr:'AAA',two_way:false,n:1}],from:'2027-02-28',late:true},'2026-12-11')]);")
    assert _run(_league(), body, tmp_path, "late_words") == [
        "Works after the season", "Works after the season with a roster move",
        "After the season; AAA waives a player"]
    # the control: a wait that ends by the deadline keeps its day
    out = _summary(tmp_path, _wait_league("2026-12-11", signed="2026-11-10"),
                   ["AAA", "BBB"], ONE_FOR_ONE, html=True)
    assert out["S"]["plan"] == {"waive": [], "from": "2027-02-10", "day": "2027-02-10"}
    assert '<div class="tsvs">After February 10th, 2027.</div>' in out["html"]
    # the edge: a wait that ends ON deadline day is not late, and that day is
    # the only one, so neither line says "from" or "After" (review, 2026-12-11)
    out = _summary(tmp_path, _wait_league("2026-12-11", signed="2026-11-11"),
                   ["AAA", "BBB"], ONE_FOR_ONE, html=True)
    assert out["S"]["plan"] == {"waive": [], "from": "2027-02-11", "day": "2027-02-11"}
    assert '<div class="tsvs">On February 11th, 2027, deadline day.</div>' in out["html"]
    body = ("JSON.stringify([planTitle({waive:[],from:'2027-02-11'},'2026-12-11'),"
            "planTitle({waive:[{abbr:'AAA',two_way:false,n:1}],from:'2027-02-11'},'2026-12-11')]);")
    assert _run(_league(), body, tmp_path, "deadline_day") == [
        "Works on deadline day", "Works on deadline day with a roster move"]
    # a trade dated after the deadline: until 2026-12-15 it read "Works from
    # Feb 20", a day no team can trade (it was pinned here as NOT HANDLED)
    out = _summary(tmp_path, _wait_league("2027-02-12", signed="2026-11-20"),
                   ["AAA", "BBB"], ONE_FOR_ONE, html=True)
    assert [v["code"] for v in out["S"]["violations"]] == ["TRADE_WINDOW", "RECENTLY_SIGNED"]
    assert out["S"]["plan"] == {"waive": [], "from": "2027-04-12", "day": "2027-04-12", "late": True}
    assert '<div class="tsvs">After the season.</div>' in out["html"]
    assert "February 20" not in _text(out["html"]) and "Feb 20" not in _text(out["html"])


def test_an_extension_over_the_limits_waits_six_months(tmp_path):
    """Barrett, 2026-12-21: "fix saddiq". Saddiq Bey's veteran extension with
    New Orleans (2026-09-17) is over the extend-and-trade limits, so he cannot
    be traded for six months, until 2027-03-17 (spec 7.7(c)), and the site
    called him to the Lakers "Trade works". Six months from September is past
    the deadline: a trade for after the season, as for any late wait. One
    signed in July waits for its own day, and nothing holds an extension to
    Dec 15: signed in May, it is free in November."""
    out = _summary(tmp_path, _wait_league("2026-12-21", signed="2026-09-17", via="extension"),
                   ["AAA", "BBB"], ONE_FOR_ONE, html=True)
    S, html = out["S"], out["html"]
    assert [v["code"] for v in S["violations"]] == ["RECENTLY_SIGNED"]
    assert S["plan"] == {"waive": [], "from": "2027-04-12", "day": "2027-04-12", "late": True}
    assert '<div class="tsvs">After the season.</div>' in html
    assert ("Fresh Signing signed an extension on 2026-09-17 and cannot be traded "
            "until 2027-03-17.") in _text(html)
    out = _summary(tmp_path, _wait_league("2026-12-21", signed="2026-07-08", via="extension"),
                   ["AAA", "BBB"], ONE_FOR_ONE, html=True)
    assert out["S"]["plan"] == {"waive": [], "from": "2027-01-08", "day": "2027-01-08"}
    # the control: the same day signed as a free agent waits for Dec 15
    out = _summary(tmp_path, _wait_league("2026-11-25", signed="2026-05-20", via="extension"),
                   ["AAA", "BBB"], ONE_FOR_ONE)
    assert out["S"]["legal"] and out["S"]["plan"] is None
    out = _summary(tmp_path, _wait_league("2026-11-25", signed="2026-05-20"),
                   ["AAA", "BBB"], ONE_FOR_ONE)
    assert out["S"]["plan"] == {"waive": [], "from": "2026-12-15", "day": "2026-12-15"}


def test_good_to_know_describes_the_trade_on_the_day_it_works(tmp_path):
    """A frozen player (acquired 2026-12-11) and a teammate for one $55.0M
    player has to wait for his freeze, Feb 10. That day the two salaries are
    combined within 100%, a second-apron hard cap: Good to know says so, though
    today, while he cannot be combined, the engine reports no such note."""
    data = _league()
    data["today"] = "2026-12-20"
    frozen = _player("Frozen Forty", 40.81)
    frozen["acquired_date"] = "2026-12-11"
    data["teams"]["AAA"] = _team("Alpha City Aces", [frozen, _player("Jones", 14.9)], committed=195.119)
    data["teams"]["BBB"] = _team("Bravo Town Bears", [_player("Big Salary", 55.0)], committed=205.0)
    moves = {"P|AAA|Frozen Forty": {"to": "BBB"}, "P|AAA|Jones": {"to": "BBB"},
             "P|BBB|Big Salary": {"to": "AAA"}}
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves, html=True)
    S, res = out["S"], out["res"]
    assert [v["code"] for v in S["violations"]] == ["AGGREGATION_WAIT"]
    assert S["plan"] == {"waive": [], "from": "2027-02-10", "day": "2027-02-10"}
    today = {(n["code"], n["team"]) for n in res["notes"]}
    shown = {(n["code"], n["team"]) for n in S["notes"]}
    assert ("HARDCAP_APRON2_AGG", "AAA") not in today
    assert ("HARDCAP_APRON2_AGG", "AAA") in shown
    assert "Aggregating salaries hard-caps AAA at the second apron" in _text(out["html"])


def test_a_late_trade_is_described_as_made_after_the_season(tmp_path):
    """Review, 2026-12-11: a late plan's Good to know was computed on the day
    its waits end, inside the closed window. A player acquired 2027-01-20 is
    frozen until 2027-03-20, past the Feb 28 a signing waits for; when trading
    reopens on Apr 12 he is free, the side combines within 100% and the cap is
    the second apron, not the first."""
    data = _wait_league("2027-01-25", signed="2026-11-30")
    frozen = _player("Frozen Forty", 40.81)
    frozen["acquired_date"] = "2027-01-20"
    fresh = data["teams"]["AAA"]["players"][0]
    data["teams"]["AAA"] = _team("Alpha City Aces", [frozen, _player("Jones", 14.9), fresh],
                                 committed=195.119)
    data["teams"]["BBB"] = _team("Bravo Town Bears", [_player("Reaves Like", 41.24),
                                                      _player("Vanderbilt Like", 12.4)],
                                 committed=170.0, std=14)
    moves = {"P|AAA|Frozen Forty": {"to": "BBB"}, "P|AAA|Jones": {"to": "BBB"},
             "P|AAA|Fresh Signing": {"to": "BBB"}, "P|BBB|Reaves Like": {"to": "AAA"},
             "P|BBB|Vanderbilt Like": {"to": "AAA"}}
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves, html=True)
    S = out["S"]
    assert [v["code"] for v in S["violations"]] == ["RECENTLY_SIGNED"]
    assert S["plan"] == {"waive": [], "from": "2027-04-12", "day": "2027-04-12", "late": True}
    shown = {(n["code"], n["team"]) for n in S["notes"]}
    assert ("HARDCAP_APRON2_AGG", "AAA") in shown
    assert ("HARDCAP_APRON1_FREEZE", "AAA") not in shown
    # the control: on the day the waits end he is still frozen, the freeze note
    body = ("state.teams=['AAA','BBB'];state.cash={};state.moves=" + json.dumps(moves)
            + ";const t=buildTrade();JSON.stringify(validateTrade({trade_date:'2027-02-28',"
            "teams:t.teams}).notes.map(n=>n.code));")
    assert "HARDCAP_APRON1_FREEZE" in _run(data, body, tmp_path, "late_control")


def test_a_wait_that_outlasts_a_trade_exception_says_why_it_never_works(tmp_path):
    """Review, 2026-12-11: Porter Jr. and Herbert Jones to Boston, Jones into the
    $27.68M Anfernee Simons exception, read "Works from Feb 10, 2027", and Good
    to know said Jones fits into that exception. It expires Feb 5. The engine
    now knows each exception's last day: red, the wait still amber, and why."""
    data = _league()
    data["today"] = "2026-12-20"
    frozen = _player("Frozen Forty", 40.81)
    frozen["acquired_date"] = "2026-12-11"
    data["teams"]["AAA"] = _team("Alpha City Aces", [frozen, _player("Jones", 14.9)],
                                 committed=195.119)
    data["teams"]["BBB"] = _team("Bravo Town Bears", [_player("Big Salary", 55.0)],
                                 committed=190.0)
    data["teams"]["BBB"]["tpes"] = [{"amt": 27.68, "player": "Anfernee Simons", "prior": True,
                                     "expires": "2027-02-05", "snt": False}]
    moves = {"P|AAA|Frozen Forty": {"to": "BBB"}, "P|AAA|Jones": {"to": "BBB", "tpe": True},
             "P|BBB|Big Salary": {"to": "AAA"}}
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves, html=True)
    S, html, text = out["S"], out["html"], _text(out["html"])
    assert [v["code"] for v in S["violations"]] == ["AGGREGATION_WAIT"]
    assert S["plan"] is None and 'class="tsverdict no"' in html
    assert [(v["code"], v["message"]) for v in S["later"]] == [(
        "TPE_NONE", "On Feb 10, 2027: BBB has no outstanding trade exception to absorb Jones "
        "into. BBB's $27.68M Anfernee Simons exception (expired 2027-02-05) can no longer be used.")]
    assert "Why waiting does not fix it" in text and html.count('class="vio soft"') == 1
    assert "Works from" not in text
    # Good to know describes that day too: the exception it lacks is not
    # said to take him, and combining the two salaries is the second-apron cap
    shown = {(n["code"], n["team"]) for n in S["notes"]}
    assert ("TPE_ABSORB", "BBB") not in shown and ("HARDCAP_APRON2_AGG", "AAA") in shown
    assert ("TPE_ABSORB", "BBB") in {(n["code"], n["team"]) for n in out["res"]["notes"]}
    # the control: the same exception lasting to Feb 10 works that day, and
    # only that day: it lapses on the 11th (review, 2026-12-16: a plan said
    # "Works from" a day and never asked the engine about the days after it)
    data["teams"]["BBB"]["tpes"][0]["expires"] = "2027-02-10"
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves, html=True)
    assert out["S"]["plan"] == {"waive": [], "from": "2027-02-10", "day": "2027-02-10",
                                "until": "2027-02-10"}
    assert out["S"]["later"] == [] and "Why waiting" not in _text(out["html"])
    assert '<div class="tsvs">Only on February 10th, 2027.</div>' in out["html"]
    # lasting through deadline day, it works from Feb 10 with no end
    data["teams"]["BBB"]["tpes"][0]["expires"] = "2027-02-11"
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves, html=True)
    assert out["S"]["plan"] == {"waive": [], "from": "2027-02-10", "day": "2027-02-10"}
    assert '<div class="tsvs">After February 10th, 2027.</div>' in out["html"]


def _roster_league(std_bbb=15, tw_bbb=0, fresh=False):
    """Barrett's Lakers/Mavericks shape: AAA sends two players for one, and BBB,
    already at 15 standard contracts, would hold 16."""
    data = _wait_league("2026-12-09") if fresh else _league()
    center = _player("Center", 12.4)
    if fresh:   # signed July 10: tradeable from Dec 15
        center.update({"signed_date": "2026-07-10", "signed_via": "standard"})
    data["teams"]["AAA"] = _team("Alpha City Aces", [
        center, _player("Rookie", 2.1), _player("Spare", 1.0),
        _player("Two Way Guy", 0.6, two_way=True)], committed=200.9)
    data["teams"]["BBB"] = _team("Bravo Town Bears", [_player("Forward", 19.8),
                                                      _player("Big Contract", 40.0)],
                                 committed=188.0, std=std_bbb, tw=tw_bbb)
    return data


TWO_FOR_ONE = {"P|AAA|Center": {"to": "BBB"}, "P|AAA|Rookie": {"to": "BBB"},
               "P|BBB|Forward": {"to": "AAA"}}


def test_a_full_roster_is_a_roster_move_not_a_dead_trade(tmp_path):
    """Barrett, 2026-12-10, on LAL sending Vanderbilt and Thiero to Dallas for
    P.J. Washington ("DAL would have 16 standard contracts"): "same with this,
    waiving a player is easy". Amber, and it says who waives how many, sized
    by the engine and checked by making the waiver."""
    out = _summary(tmp_path, _roster_league(), ["AAA", "BBB"], TWO_FOR_ONE, html=True)
    S, html = out["S"], out["html"]
    text = _text(html)
    assert [v["code"] for v in S["violations"]] == ["ROSTER_MAX"]
    assert S["plan"] == {"waive": [{"abbr": "BBB", "two_way": False, "n": 1}], "from": None,
                         "day": None}
    assert 'class="tsverdict soft"' in html and "Works with conditions" in text
    assert '<div class="tsvs">BBB waives a player.</div>' in html
    assert "What it needs first" in text and "Why it doesn't work" not in text
    assert html.count('class="vio soft"') == 1
    assert "tsbad" not in html and "Roster move" not in text
    # the engine agrees: with one fewer contract on BBB's books, a legal trade
    data = _roster_league(std_bbb=14)
    assert _summary(tmp_path, data, ["AAA", "BBB"], TWO_FOR_ONE)["S"]["legal"] is True
    # three for one onto a full roster: two players
    three = dict(TWO_FOR_ONE, **{"P|AAA|Spare": {"to": "BBB"}})
    out = _summary(tmp_path, _roster_league(), ["AAA", "BBB"], three, html=True)
    assert out["S"]["plan"]["waive"] == [{"abbr": "BBB", "two_way": False, "n": 2}]
    assert '<div class="tsvs">BBB waives 2 players.</div>' in out["html"]


def test_a_full_set_of_two_ways_is_a_roster_move_too(tmp_path):
    moves = {"P|AAA|Two Way Guy": {"to": "BBB"}}
    out = _summary(tmp_path, _roster_league(tw_bbb=3), ["AAA", "BBB"], moves, html=True)
    assert [v["code"] for v in out["S"]["violations"]] == ["TWO_WAY_SLOTS"]
    assert out["S"]["plan"] == {"waive": [{"abbr": "BBB", "two_way": True, "n": 1}],
                                "from": None, "day": None}
    assert '<div class="tsvs">BBB waives a two-way player.</div>' in out["html"]


def test_a_wait_and_a_roster_move_together(tmp_path):
    out = _summary(tmp_path, _roster_league(fresh=True), ["AAA", "BBB"], TWO_FOR_ONE, html=True)
    S, html = out["S"], out["html"]
    text = _text(html)
    assert sorted(v["code"] for v in S["violations"]) == ["RECENTLY_SIGNED", "ROSTER_MAX"]
    assert S["plan"] == {"waive": [{"abbr": "BBB", "two_way": False, "n": 1}],
                         "from": "2026-12-15", "day": "2026-12-15"}
    assert "Works with conditions" in text
    assert '<div class="tsvs">After December 15th; BBB waives a player.</div>' in html
    assert "What it needs first" in text and html.count('class="vio soft"') == 2
    assert "tsbad" not in html


def test_a_roster_move_beside_a_real_problem_stays_red(tmp_path):
    """AAA at $205M would finish above the first apron taking back more than
    it sends ($19.8M for $14.5M): a real problem, so red; the full roster
    beside it is still a roster move, so that item stays amber."""
    data = _roster_league()
    data["teams"]["AAA"]["committed"] = data["teams"]["AAA"]["payroll"] = 205.0
    out = _summary(tmp_path, data, ["AAA", "BBB"], TWO_FOR_ONE, html=True)
    S, html = out["S"], out["html"]
    assert sorted(v["code"] for v in S["violations"]) == ["MATCH_APRON", "ROSTER_MAX"]
    assert S["plan"] is None and 'class="tsverdict no"' in html
    assert html.count('class="vio soft"') == 1 and html.count('class="vio"') == 1
    # the chips: AAA's real problem keeps its red count; BBB, held up only by
    # a roster move, gets none (Barrett, 2026-12-10: "get rid of this: Not yet
    # and Roster move"). Each has one issue, so a chip on BBB would make two.
    by = {t["abbr"]: t for t in S["teams"]}
    assert (by["AAA"]["softOnly"], by["BBB"]["softOnly"]) == (False, True)
    assert html.count('class="tsbad"') == 1 and 'class="tsbad">1 issue<' in html


def test_render_colours_the_bar_by_the_plan():
    r = _render_src()
    assert "const plan=res?softPlan(trade,res):null;" in r
    assert 'tradeStatus(res,anyMove,plan)' in r and 'tradeStatus(res,true,plan)' in r
    assert '<div class="tradebar ${res.legal?"ok":plan?"soft":"no"}">' in r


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


# ── the details under the boards (2026-12-10) ───────────────────────────────
# Barrett, on the bar under the boards reading only "Works from Dec 15": "bring
# the stuff at the bottom back too so i dont have to click make trade every
# time to see why something doesnt work". The Make trade summary (12-09) had
# taken the old verdict block off the board; boardDetailsHTML puts it back,
# drawn by the summary's own functions.

def _board(tmp_path, data, teams, moves, cash=None):
    body = ("state.teams=" + json.dumps(teams) + ";\n"
            "state.moves=" + json.dumps(moves) + ";\n"
            "state.cash=" + json.dumps(cash or {}) + ";\n"
            "const trade=buildTrade(), res=validateTrade(trade), S=tradeSummary(trade,res);\n"
            "const url='https://x.test/Trade_Machine?trade=abc';\n"
            "JSON.stringify({S, res, board:boardDetailsHTML(S,url), "
            "summary:summaryHTML(S,url,false)});\n")
    return _run(data, body, tmp_path, "board")


def test_the_board_says_why_without_make_trade(tmp_path):
    out = _board(tmp_path, _league(), ["AAA", "BBB", "CCC"], ALL_MOVES, {"AAA": 2.0})
    S, res, board, summ = out["S"], out["res"], out["board"], out["summary"]
    text = _text(board)
    assert res["violations"] and res["notes"]
    # every issue and every note, in the summary's own markup: one function
    # draws both
    rules = board[board.index('<div class="tsh">'):board.index('<div class="tsteams">')]
    assert rules and rules in summ
    for v in S["violations"]:
        assert " ".join(v["message"].split()) in text
    for x in res["notes"]:
        assert " ".join(x["message"].split()) in text
    # every team's figures, row for row the summary's (CCC's sign-and-trade
    # row appears on every card in both)
    nums = re.findall(r'<dl class="tsnums">.*?</dl>', board, re.S)
    assert len(nums) == 3 and nums == re.findall(r'<dl class="tsnums">.*?</dl>', summ, re.S)
    assert all("Sign-and-trade out" in x for x in nums)
    # the link to share it
    tags = {(t, a.get("id")) for t, a in _parse(board).tags}
    assert ("button", "sharebtn") in tags and ("input", "shareurl") in tags
    # why first, right under the status bar; then the figures; the link last
    order = [board.index(x) for x in ('<div class="tsh">Why it doesn\'t work</div>',
                                      '<div class="tsh">Good to know</div>',
                                      'class="tsteams"', 'class="sharerow"')]
    assert order == sorted(order), order
    # none of the summary's own parts: the boards above show what each team
    # gets, the bar above is the verdict, and there is nothing to go back to
    for part in ("tsback", "tsumttl", "tsverdict", 'class="tslbl"', 'class="tsget"',
                 "Edit trade", "Receives"):
        assert part not in board, part
    assert "<b>Name</b>" not in board
    assert "\u2014" not in board and "\u2013" not in board


def test_the_board_gives_the_closest_fix(tmp_path):
    # salary matching fails (red, with the amount that clears it) beside a
    # player who cannot be traded until Dec 15 (amber)
    mixed = {"P|AAA|Fresh Signing": {"to": "BBB"}, "P|BBB|Twenty Five": {"to": "AAA"}}
    out = _board(tmp_path, _wait_league("2026-12-09"), ["AAA", "BBB"], mixed)
    S, board = out["S"], out["board"]
    fixes = [v["fix"] for v in S["violations"] if v["fix"]]
    assert len(fixes) == 1 and fixes[0].startswith("To clear this, ")
    assert " ".join(fixes[0].split()) in _text(board)
    assert board.count('class="vio soft"') == 1 and board.count('class="vio"') == 1
    assert "Why it doesn't work" in _text(board)


def test_a_legal_trade_on_the_board_names_its_winner(tmp_path):
    moves = {"P|AAA|Alpha One": {"to": "BBB"}, "P|BBB|Bravo Two": {"to": "AAA"}}
    board = _board(tmp_path, _league(), ["AAA", "BBB"], moves)["board"]
    text = _text(board)
    assert ("By HoopsValue market value, Alpha City Aces win this trade, coming out "
            "$7.0M ahead.") in text
    assert 'class="vio' not in board and "Why it doesn't work" not in text
    assert len(re.findall(r'<dl class="tsnums">', board)) == 2


def test_a_trade_that_only_waits_says_so_on_the_board(tmp_path):
    board = _board(tmp_path, _wait_league("2026-12-09"), ["AAA", "BBB"], ONE_FOR_ONE)["board"]
    assert "Why it has to wait" in _text(board) and board.count('class="vio soft"') == 1
    assert "tsbad" not in board
    board = _board(tmp_path, _roster_league(), ["AAA", "BBB"], TWO_FOR_ONE)["board"]
    assert "What it needs first" in _text(board)
    assert "tsbad" not in board


def test_render_puts_the_details_under_the_bottom_bar():
    r = _render_src()
    call = "boardDetailsHTML(tradeSummary(trade,res),shareURL())"
    assert r.count("boardDetailsHTML(") == 1 and call in r
    # in the same if(anyMove) as the bar, straight after it: nothing under the
    # boards until a move is staged
    assert re.search(r"if\(anyMove\)\s*html\+=`<div class=\"tradebar[^\n]*\n\s*\+"
                     + re.escape(call), r)
    # the board only: the summary branch has returned before it
    i = r.index('if(tmView==="summary"){')
    assert r.index("return;", i) < r.index(call)


def test_the_round_badge_centres_its_digit():
    """Barrett, 2026-12-10: "the 2 isn't centered". The page is border-box, so
    the badge's 18px includes its border; a line box as tall as the whole
    badge overhung the space inside the border and set the digit 1.45px low.
    The line box must be exactly the inside height."""
    src = TEMPLATE.read_text(encoding="utf-8")
    assert "*{box-sizing:border-box" in src
    rule = src[src.index(".pkrnd{"):src.index("}", src.index(".pkrnd{"))]
    px = lambda prop: float(re.search(prop + r":([\d.]+)px", rule).group(1))
    border = float(re.search(r"border:([\d.]+)px solid", rule).group(1))
    assert px("width") == px("height")
    assert px("line-height") == px("height") - 2 * border, rule

def _all_washes(tmp_path) -> dict:
    """teamWash for all 30 teams, from the template's own code."""
    data = _league()
    data["colors"], data["colors2"] = dict(TEAM_HEX), dict(TEAM_HEX_2)
    body = "JSON.stringify(Object.fromEntries(Object.keys(DATA.colors).map(t=>[t,teamWash(t)])));\n"
    return _run(data, body, tmp_path, "washes")


def _sheen(src: str) -> dict:
    """The silver sheen's strength per theme, as the template sets it."""
    dark = re.search(r":root\{--sheen:([\d.]+%);--sheen-mid:([\d.]+%)\}", src)
    light = re.search(r"body\.light\{--sheen:([\d.]+%);--sheen-mid:([\d.]+%)\}", src)
    assert dark and light, "the sheen lost its theme values"
    return {"_DARK": {"sheen": dark.group(1), "sheen-mid": dark.group(2)},
            "_LIGHT": {"sheen": light.group(1), "sheen-mid": light.group(2)}}


def _wash_backdrops(css: str, card: list, sheen: dict) -> list:
    """Every colour a card's text can sit on under this wash: each stop of the
    bottom layer over the card, then each stop of the top layer over that."""
    for k, v in sheen.items():
        css = css.replace(f"var(--{k})", v)
    layers = re.findall(r"(?:linear|radial)-gradient\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)", css)
    assert layers, css

    def stops(layer):
        out = []
        for m in re.finditer(r"rgba\((\d+),(\d+),(\d+),([\d.]+)\)"
                             r"|color-mix\(in srgb, (#[0-9a-fA-F]{6}) ([\d.]+)%, transparent\)"
                             r"|transparent", layer):
            if m.group(1):
                out.append(([int(m.group(i)) for i in (1, 2, 3)], float(m.group(4))))
            elif m.group(5):
                out.append((_rgb(m.group(5)), float(m.group(6)) / 100))
            else:
                out.append(([0, 0, 0], 0.0))
        assert out, layer
        return out
    bases = [_mix(c, card, a) for c, a in stops(layers[-1])]
    if len(layers) == 1:
        return bases
    assert len(layers) == 2, css
    return bases + [_mix(c, b, a) for b in bases for c, a in stops(layers[0])]


def test_only_silver_teams_glow(tmp_path):
    """Barrett, 2026-12-10: "its just Orl and Dal, make those 2 glow". A silver
    colour washed at WASH_A comes out almost white and fades into the light
    card behind it, so a team with one glows instead: its darker colour across
    the card, the silver a sheen from the right. Picked by the colour, which
    today is exactly Dallas and Orlando; everyone else keeps the two-colour
    wash as it was."""
    washes = _all_washes(tmp_path)
    assert len(washes) == 30
    glow = sorted(t for t, css in washes.items() if css.startswith("radial-gradient("))
    assert glow == ["DAL", "ORL"], glow
    for t, css in washes.items():
        if t in glow:
            assert "var(--sheen)" in css and "var(--sheen-mid)" in css, css
            assert css.count("linear-gradient(90deg") == 1, css
        else:
            assert re.fullmatch(r"linear-gradient\(100deg, rgba\([\d,.]+\) 0%, rgba\([\d,.]+\) 100%\)",
                                css), (t, css)
    # strong on a light card, where the fade was; faint on a dark one, where
    # strong silver would leave light text unreadable
    sh = _sheen(TEMPLATE.read_text(encoding="utf-8"))
    assert float(sh["_LIGHT"]["sheen"][:-1]) > float(sh["_DARK"]["sheen"][:-1])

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


def test_every_colour_the_summary_adds_reads_at_aa(tmp_path):
    src = TEMPLATE.read_text(encoding="utf-8")
    inks = {sel: _css_mix(src, sel) for sel in (
        ".tstat.ok", ".tstat.no", ".tsverdict.ok .tsvt", ".tsverdict.no .tsvt",
        ".tsum .gd", ".tsum .bd", ".tstat.soft", ".tsverdict.soft .tsvt")}
    wicon = re.search(r"\.tsverdict\.soft \.tsicon\{background:var\(--amberc\);color:(#[0-9a-fA-F]{6})", src)
    assert wicon, "the amber icon lost its ink"
    bad_chip = re.search(r"\.tsbad\{[^}]*color:color-mix\(in srgb,var\(--(\w+)\) (\d+)%,var\(--(\w+)\)\)",
                         src)
    assert bad_chip, ".tsbad lost its mixed ink"
    btn = re.search(r"\.maketrade,\.boardtools \.maketrade\{background:var\(--teal\);color:(#[0-9a-fA-F]{6})",
                    src)
    assert btn, "the Make trade button lost its ink"
    tint = re.search(r"\.tsteam\{[^}]*color-mix\(in srgb,var\(--tc,var\(--teal\)\) (\d+)%,var\(--panel\)\)",
                     src)
    assert tint, "the team card lost its tint"
    # the WHOLE card is tinted (Barrett, 2026-12-10: "maybe tint the whole box
    # with the teams primary"), so everything on it is measured on the tint
    card_rule = src[src.index(".tsteam{"):src.index("}", src.index(".tsteam{"))]
    assert "linear-gradient" not in card_rule, "a fading band, not the whole card"
    # the team colour frames the whole card (Barrett, 2026-12-10: "make the
    # border around the top go all the way around the box"), softened after
    # 3px of the full colour ("maybe a little less harsh")
    frame = re.search(r"border:([\d.]+)px solid color-mix\(in srgb,var\(--tc,var\(--teal\)\) (\d+)%,"
                      r"var\(--panel\)\)", card_rule)
    assert frame, card_rule
    assert float(frame.group(1)) <= 2 and 40 <= int(frame.group(2)) <= 80
    assert "border-top" not in card_rule and "var(--line)" not in card_rule
    # the rule over the figures shows on every tint (Barrett: "this grey line
    # a little bolder, just tough with all the colors to see")
    nums = src[src.index(".tsnums{"):src.index("}", src.index(".tsnums{"))]
    rule = re.search(r"border-top:([\d.]+)px solid color-mix\(in srgb,var\(--fg1\) (\d+)%,transparent\)", nums)
    assert rule and float(rule.group(1)) >= 1.5 and int(rule.group(2)) >= 15, nums
    dt_ink = re.search(r"\.tsnums dt\{color:var\(--(\w+)\)", src)
    assert dt_ink, "the figure labels lost their ink"
    chip = re.search(r"\.poschip\{[^}]*background:var\(--(\w+)\);color:var\(--(\w+)\)", src)
    assert chip, "the position chip lost its fill or ink"
    # Copy trade link and the pick badges the summary shows (white on teal was
    # 1.9:1 dark, 2.8:1 light; white on grey and blue 3.2:1 dark)
    share = re.search(r"\.sharerow button\{background:var\(--teal\);color:(#[0-9a-fA-F]{6})", src)
    assert share, "Copy trade link lost its ink"
    rnd = re.search(r"\.pkrnd\{[^}]*background:var\(--teal\);color:(#[0-9a-fA-F]{6})", src)
    assert rnd, "the round badge lost its ink"
    r2 = re.search(r"\.pkrnd\.r2\{background:var\(--(\w+)\);color:var\(--(\w+)\)", src)
    sw = re.search(r"\.pkrnd\.sw\{background:var\(--(\w+)\);color:var\(--(\w+)\)", src)
    assert r2 and sw, "a pick badge lost its ink"
    washes, sheen = _all_washes(tmp_path), _sheen(src)
    assert ".tsin{" in src and "color" not in src[src.index(".tsin{"):src.index("}", src.index(".tsin{"))], (
        "an item name with its own colour needs its own pair here")
    worst = []
    for theme, tok in _themes():
        panel = tok["panel"]
        tinted = {"ok": _mix(tok["tintg"][0], panel, tok["tintg"][1]),
                  "no": _mix(tok["tintb"][0], panel, tok["tintb"][1]),
                  "soft": _mix(tok["tinta"][0], panel, tok["tinta"][1])}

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
            "status soft on panel": (ink(".tstat.soft"), panel),
            "status soft on its bar": (ink(".tstat.soft"), tinted["soft"]),
            "verdict soft": (ink(".tsverdict.soft .tsvt"), tinted["soft"]),
            "soft icon": (_rgb(wicon.group(1)), tok["amberc"]),
            "button": (_rgb(btn.group(1)), tok["teal"]),
            "figures label": (tok[dt_ink.group(1)], panel),
            "item line": (tok["fg2"], tok["card"]),
            "position chip": (tok[chip.group(2)], tok[chip.group(1)]),
            "citation": (tok["fg4"], panel),
            "copy link": (_rgb(share.group(1)), tok["teal"]),
            "round 1 badge": (_rgb(rnd.group(1)), tok["teal"]),
            "round 2 badge": (tok[r2.group(2)], tok[r2.group(1)]),
            "swap badge": (tok[sw.group(2)], tok[sw.group(1)]),
        }
        # a Receives item's name and line on the wash of the team it comes
        # from (the board's own pairs): every stop of teamWash's own output,
        # with this theme's silver sheen
        for ab, css in washes.items():
            for i, bg in enumerate(_wash_backdrops(css, tok["card"], sheen[theme])):
                pairs[f"item name on {ab} #{i}"] = (tok["fg1"], bg)
                pairs[f"item line on {ab} #{i}"] = (tok["fg2"], bg)
        for ab, h in TEAM_HEX.items():
            top = _mix(_rgb(h), panel, int(tint.group(1)) / 100)   # the card's tint
            pairs[f"label on {ab}"] = (tok["fg3"], top)
            pairs[f"figure label on {ab}"] = (tok[dt_ink.group(1)], top)
            pairs[f"figure on {ab}"] = (tok["fg1"], top)
            pairs[f"value up on {ab}"] = (ink(".tsum .gd"), top)
            pairs[f"value down on {ab}"] = (ink(".tsum .bd"), top)
            pairs[f"issue chip on {ab}"] = (
                _mix(tok[bad_chip.group(1)], tok[bad_chip.group(3)], int(bad_chip.group(2)) / 100), top)
        for what, (fg, bg) in pairs.items():
            worst.append((round(_ratio(fg, bg), 2), theme, what))
    worst.sort()
    assert worst[0][0] >= 4.5, worst[:5]


def test_a_fix_that_works_once_a_freeze_ends_is_offered_too(tmp_path):
    """Barrett, 2026-12-15 ("do all this"): the fix hint sized only what works
    TODAY, which must not need a frozen player combined, so it could ask far
    more than what works the day his freeze ends. Frozen Forty ($40.81M,
    acquired 2026-12-11) and Jones ($14.9M) for $75.0M: today the fix keeps him
    apart ($23.8M less), or gets AAA under the cap ($29.1M more); from Feb 10
    the two combine, and $5.2M less or $4.1M more does it.

    It also pins a fix-hint trap: "less" is a NEGATIVE item, and the search's
    largest-item shortcut once read the needed freeze as no match at all and
    offered the $5.2M as working today."""
    data = _league()
    data["today"] = "2026-12-20"
    frozen = _player("Frozen Forty", 40.81)
    frozen["acquired_date"] = "2026-12-11"
    data["teams"]["AAA"] = _team("Alpha City Aces", [frozen, _player("Jones", 14.9)], committed=175.0)
    data["teams"]["BBB"] = _team("Bravo Town Bears", [_player("Big Salary", 75.0)], committed=190.0)
    moves = {"P|AAA|Frozen Forty": {"to": "BBB"}, "P|AAA|Jones": {"to": "BBB"},
             "P|BBB|Big Salary": {"to": "AAA"}}
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves)
    fixes = [v["fix"] for v in out["S"]["violations"] if v["code"] == "MATCH_BELOW_APRON"]
    assert fixes == ["To clear this, AAA takes back $23.8M less salary or sends out $29.1M more. "
                     "From Feb 10, 2027, when Frozen Forty's salary can be combined, AAA could "
                     "take back $5.2M less or send out $4.1M more instead."]
    # the control: nobody frozen, no second sentence
    del data["teams"]["AAA"]["players"][0]["acquired_date"]
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves)
    fixes = [v["fix"] for v in out["S"]["violations"] if v["code"] == "MATCH_BELOW_APRON"]
    assert fixes == ["To clear this, AAA takes back $5.2M less salary or sends out $4.1M more."]


def test_the_cash_a_team_already_moved_reaches_both_limits(tmp_path):
    """data/trade_cash_2026_27.csv reaches buildTrade as cash_sent_ytd and
    cash_received_ytd (2026-12-15: every team started at $0 sent, and nothing
    knew what a team had received). AAA has sent $7.35M, so $1.5M more is past
    $8.495M; BBB has received $7.0M, so $2.0M more is past its own limit."""
    data = _league()
    data["teams"]["AAA"]["cash_sent"] = 7.35
    moves = {"P|AAA|Alpha One": {"to": "BBB"}, "P|BBB|Bravo Two": {"to": "AAA"}}
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves, {"AAA": 1.5})
    assert [(v["code"], v["message"]) for v in out["res"]["violations"]
            if v["code"].startswith("CASH")] == [
        ("CASH_LIMIT", "AAA would exceed the $8.495M annual limit on cash sent in trades "
                       "($7.35M already sent + $1.50M here).")]
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves, {"AAA": 1.0})
    assert not [v for v in out["res"]["violations"] if v["code"].startswith("CASH")]
    data["teams"]["AAA"]["cash_sent"] = 0.0
    data["teams"]["BBB"]["cash_received"] = 7.0
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves, {"AAA": 2.0})
    assert [v["code"] for v in out["res"]["violations"] if v["code"].startswith("CASH")] == \
        ["CASH_RECEIVE_LIMIT"]


def test_the_cash_box_says_what_is_left_once_some_was_sent():
    """Cleveland has $1.145M left to send; the cash box says so instead of
    letting a visitor find out from the violation. Nothing is said for a team
    that has sent none (the limit sits in the input's max). Three places, like
    the limit: at two, 8.495 - 7.35 = 1.1449999999999996 printed "$1.14M"."""
    r = _render_src()
    assert "const cashLeft=Math.max(0,CFG.cash_annual_limit-(T.cash_sent||0));" in r
    assert ('const leftTxt=(T.cash_sent||0)>0?`<span class="cashleft">$${cashLeft.toFixed(3)}M '
            'left this season</span>`:"";') in r
    assert "$M${leftTxt}</div>" in r


# ── after the deadline (2026-12-15) ──────────────────────────────────────────
# Barrett's reminder: "From Feb 12 until the Finals end no trade can be made".
# Hoops Rumors' 2026 deadline primer says otherwise: a team trades again once
# its own season is over (the Desmond Bane trade went official during the
# 2025 Finals). So no team can from Feb 12 through Apr 11, the regular
# season's last day, and from Apr 12 a team that is out can.

def test_a_trade_after_the_deadline_works_after_the_season(tmp_path):
    """Dated 2027-03-01, a trade that breaks nothing else waits for Apr 12:
    amber, "Works after the season", the window's own sentence under "Why it
    has to wait", and on Apr 12 Good to know says a team still playing cannot."""
    data = _wait_league("2027-03-01")
    out = _board(tmp_path, data, ["AAA", "BBB"], ONE_FOR_ONE)
    S, res, board = out["S"], out["res"], out["board"]
    assert [(v["code"], v["team"]) for v in res["violations"]] == [("TRADE_WINDOW", "")]
    assert S["plan"] == {"waive": [], "from": "2027-04-12", "day": "2027-04-12", "late": True}
    text = _text(board)
    assert ("No trade can be made after the trade deadline (2027-02-11) until the regular "
            "season is over. From 2027-04-12 a team can trade again once its own season ends.") in text
    assert "Why it has to wait" in text
    assert "a team still in the play-in or the playoffs cannot until it is eliminated" in text
    body = ("JSON.stringify(planTitle(" + json.dumps(S["plan"]) + ",'2027-03-01'));")
    assert _run(data, body, tmp_path, "window_title") == "Works after the season"


def test_the_window_closes_the_day_after_the_deadline_and_reopens_on_april_12(tmp_path):
    data = _wait_league("2027-02-11")
    def codes(day):
        data["today"] = day
        out = _summary(tmp_path, data, ["AAA", "BBB"], ONE_FOR_ONE)
        return ([v["code"] for v in out["res"]["violations"]],
                [n["code"] for n in out["res"]["notes"] if not n["team"]])
    assert codes("2027-02-11") == ([], [])                       # deadline day: open
    assert codes("2027-02-12") == (["TRADE_WINDOW"], [])
    assert codes("2027-04-11") == (["TRADE_WINDOW"], [])         # the regular season's last day
    assert codes("2027-04-12") == ([], ["TRADE_AFTER_SEASON"])
    assert codes("2027-05-15") == ([], ["TRADE_AFTER_SEASON"])   # inside any playoffs
    assert codes("2027-07-01") == ([], [])                       # the next league year
    # with no Finals date the note runs to the cap year's last day. On a copy:
    # the runbook sets finals_last_day once the NBA announces it, and a pin on
    # the live config broke that edit (review, 2026-12-16)
    data["cfg"] = dict(data["cfg"], finals_last_day=None)
    assert codes("2027-06-30") == ([], ["TRADE_AFTER_SEASON"])
    assert codes("2027-07-01") == ([], [])


def test_the_note_stops_when_the_finals_are_over(tmp_path):
    """Once the last possible Finals day is set, the note ends with it."""
    data = _wait_league("2027-06-20")
    data["cfg"] = dict(data["cfg"], finals_last_day="2027-06-19")
    out = _summary(tmp_path, data, ["AAA", "BBB"], ONE_FOR_ONE)
    assert not [n for n in out["res"]["notes"] if n["code"] == "TRADE_AFTER_SEASON"]
    data["today"] = "2027-06-19"
    out = _summary(tmp_path, data, ["AAA", "BBB"], ONE_FOR_ONE)
    assert [n["code"] for n in out["res"]["notes"] if not n["team"]] == ["TRADE_AFTER_SEASON"]


def test_a_wait_that_outlasts_the_window_keeps_its_own_day(tmp_path):
    """Signed 2027-02-01, a player cannot be traded until 2027-05-01. Dated
    Feb 20, inside the window, the waits are over on May 1, not Apr 12: the
    jump over the window lands on the reopening day and the count goes on
    from there."""
    out = _summary(tmp_path, _wait_league("2027-02-20", signed="2027-02-01"),
                   ["AAA", "BBB"], ONE_FOR_ONE)
    assert [v["code"] for v in out["S"]["violations"]] == ["TRADE_WINDOW", "RECENTLY_SIGNED"]
    assert out["S"]["plan"] == {"waive": [], "from": "2027-05-01", "day": "2027-05-01", "late": True}


def test_a_trade_after_reopening_names_its_day(tmp_path):
    """Looked at on Apr 20, a trade waiting for May 1 is not "after the
    season": trading is open for a team that is out, so the plan names the
    day."""
    out = _summary(tmp_path, _wait_league("2027-04-20", signed="2027-02-01"),
                   ["AAA", "BBB"], ONE_FOR_ONE)
    assert [v["code"] for v in out["S"]["violations"]] == ["RECENTLY_SIGNED"]
    assert out["S"]["plan"] == {"waive": [], "from": "2027-05-01", "day": "2027-05-01"}


def test_a_trade_that_breaks_a_rule_in_the_window_stays_red(tmp_path):
    """Waiting fixes only waits: in the window, a matching failure beside it
    is red, with both reasons."""
    mixed = {"P|AAA|Fresh Signing": {"to": "BBB"}, "P|BBB|Twenty Five": {"to": "AAA"}}
    out = _summary(tmp_path, _wait_league("2027-03-01"), ["AAA", "BBB"], mixed)
    codes = [v["code"] for v in out["S"]["violations"]]
    assert "TRADE_WINDOW" in codes and any(c.startswith("MATCH") for c in codes)
    assert out["S"]["plan"] is None


# ── third review (2026-12-16) ────────────────────────────────────────────────

def test_a_late_plan_names_its_day_when_it_is_not_the_reopening_day(tmp_path):
    """Review, 2026-12-16: signed 2027-02-01, a player cannot be traded until
    May 1, and the plan read "Works after the season", which a team out of the
    playoffs takes as Apr 12. The day is named when it is not that one."""
    def plan_words(today, signed):
        data = _wait_league(today, signed=signed)
        out = _summary(tmp_path, data, ["AAA", "BBB"], ONE_FOR_ONE, html=True)
        p = out["S"]["plan"]
        body = ("JSON.stringify([planTitle(" + json.dumps(p) + ",DATA.today),planWhen("
                + json.dumps(p) + ",DATA.today)]);")
        return p, _run(data, body, tmp_path, "late_day"), out["html"]
    p, words, html = plan_words("2027-02-05", "2027-02-01")
    assert p == {"waive": [], "from": "2027-05-01", "day": "2027-05-01", "late": True}
    assert words == ["Works after the season, from May 1", "After the season, from May 1st"]
    assert '<div class="tsvs">After the season, from May 1st.</div>' in html
    p, words, _ = plan_words("2027-03-05", "2027-03-01")     # inside the window
    assert p["from"] == "2027-06-01" and words[0] == "Works after the season, from Jun 1"
    # looked at in December, the year is said
    body = ("JSON.stringify(planTitle({waive:[],from:'2027-05-01',late:true},'2026-12-20'));")
    assert _run(_league(), body, tmp_path, "late_year") == "Works after the season, from May 1, 2027"
    # on the reopening day itself nothing is added (the control)
    body = ("JSON.stringify(planTitle({waive:[],from:'2027-04-12',late:true},'2027-02-20'));")
    assert _run(_league(), body, tmp_path, "late_reopen") == "Works after the season"


def test_a_plan_ends_when_a_trade_exception_it_uses_lapses(tmp_path):
    """Review, 2026-12-16: Murray to Boston, Brooks into the Simons exception,
    read "Works from Feb 3, 2027"; the exception lapses Feb 5, so the trade
    works Feb 3 to 5 only. A plan asks the engine about the day after each
    exception's last day, up to the deadline."""
    data = _league()
    data["today"] = "2026-12-20"
    frozen = _player("Frozen Green", 36.25)
    frozen["acquired_date"] = "2026-12-03"
    data["teams"]["AAA"] = _team("Alpha City Aces", [frozen, _player("Jones", 14.9)],
                                 committed=195.119)
    data["teams"]["BBB"] = _team("Bravo Town Bears", [_player("Big Salary", 50.0)], committed=190.0)
    data["teams"]["BBB"]["tpes"] = [{"amt": 27.68, "player": "Anfernee Simons", "prior": True,
                                     "expires": "2027-02-05", "snt": False}]
    moves = {"P|AAA|Frozen Green": {"to": "BBB"}, "P|AAA|Jones": {"to": "BBB", "tpe": True},
             "P|BBB|Big Salary": {"to": "AAA"}}
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves, html=True)
    S = out["S"]
    assert [v["code"] for v in S["violations"]] == ["AGGREGATION_WAIT"]
    assert S["plan"] == {"waive": [], "from": "2027-02-03", "day": "2027-02-03",
                         "until": "2027-02-05"}
    assert '<div class="tsvs">From February 3rd to February 5th, 2027.</div>' in out["html"]
    body = "JSON.stringify(planTitle(" + json.dumps(S["plan"]) + ",DATA.today));"
    assert _run(data, body, tmp_path, "span") == "Works Feb 3 to Feb 5, 2027"
    # the engine agrees: the 5th works, the 6th does not
    body = ("state.teams=['AAA','BBB'];state.cash={};state.moves=" + json.dumps(moves)
            + ";const t=buildTrade();JSON.stringify(['2027-02-05','2027-02-06']"
            ".map(d=>validateTrade({trade_date:d,teams:t.teams}).legal));")
    assert _run(data, body, tmp_path, "span_days") == [True, False]
    # the words for a late plan with an end, and for one day only
    body = ("JSON.stringify([planTitle({waive:[],from:'2027-05-01',until:'2027-05-20',late:true},'2027-02-20'),"
            "planWhen({waive:[],from:'2027-05-01',until:'2027-05-20',late:true},'2027-02-20'),"
            "planTitle({waive:[],from:'2027-04-12',until:'2027-05-20',late:true},'2027-02-20'),"
            "planWhen({waive:[],from:'2027-04-12',until:'2027-04-12',late:true},'2027-02-20'),"
            "planTitle({waive:[{abbr:'AAA',two_way:false,n:1}],from:'2027-02-03',until:'2027-02-03'},'2026-12-20')]);")
    assert _run(_league(), body, tmp_path, "span_words") == [
        "Works after the season, May 1 to May 20", "After the season, from May 1st to May 20th",
        "Works after the season, until May 20", "After the season, only on April 12th",
        "Works only on Feb 3, 2027 with a roster move"]



def test_a_sign_and_trade_plan_ends_when_the_season_starts(tmp_path):
    """The other day a plan can end: the regular season's first, when
    sign-and-trades stop. Summer Trade (acquired Jul 15) must be combined to
    take the $20.0M sign-and-trade, so the trade waits for Sep 15, and from
    Oct 21 it cannot be made at all."""
    data = _league()
    data["today"] = "2026-08-01"
    summer = _player("Summer Trade", 8.0)
    summer["acquired_date"] = "2026-07-15"
    data["teams"]["AAA"] = _team("Alpha City Aces", [summer, _player("Other Eight", 8.0)],
                                 committed=180.0, std=15)
    moves = {"P|AAA|Summer Trade": {"to": "CCC"}, "P|AAA|Other Eight": {"to": "CCC"},
             "F|CCC|Free Agent Guy": {"to": "AAA", "salary": 20.0}}
    out = _summary(tmp_path, data, ["AAA", "CCC"], moves, html=True)
    assert [v["code"] for v in out["S"]["violations"]] == ["AGGREGATION_WAIT"]
    assert out["S"]["plan"] == {"waive": [], "from": "2026-09-15", "day": "2026-09-15",
                                "until": "2026-10-20"}
    assert '<div class="tsvs">From September 15th to October 20th.</div>' in out["html"]

def test_an_offseason_wait_with_a_full_summer_roster_is_a_roster_move(tmp_path):
    """Review, 2026-12-16 (pre-existing): in August a team carries up to 21. A
    trade that only waits for Dec 15 read red, "Why waiting does not fix it",
    because on Dec 15 the limit is 15. Those are two waivers it must make by
    opening night anyway: a roster move, amber."""
    data = _wait_league("2026-08-20")
    data["teams"]["AAA"]["size"] = data["teams"]["AAA"]["std_size"] = 17
    out = _summary(tmp_path, data, ["AAA", "BBB"], ONE_FOR_ONE, html=True)
    S, html = out["S"], out["html"]
    assert [v["code"] for v in S["violations"]] == ["RECENTLY_SIGNED"]
    assert S["plan"] == {"waive": [{"abbr": "AAA", "two_way": False, "n": 2}],
                         "from": "2026-12-15", "day": "2026-12-15"}
    assert S["later"] == [] and 'class="tsverdict soft"' in html
    assert '<div class="tsvs">After December 15th; AAA waives 2 players.</div>' in html
    body = "JSON.stringify(planTitle(" + json.dumps(S["plan"]) + ",DATA.today));"
    assert _run(data, body, tmp_path, "summer") == "Works from Dec 15 with a roster move"
    # the control: what is left that day is not a roster move, so it stays red
    data = _wait_league("2026-10-01", signed="2026-09-20")
    moves = {"F|CCC|Free Agent Guy": {"to": "AAA", "salary": 10.0},
             "P|AAA|Fresh Signing": {"to": "CCC"}}
    out = _summary(tmp_path, data, ["AAA", "CCC"], moves)
    assert out["S"]["plan"] is None and out["S"]["later"]


def _frozen_fix_league(today, acquired, frozen2=None):
    data = _league()
    data["today"] = today
    frozen = _player("Frozen Forty", 40.81)
    frozen["acquired_date"] = acquired
    jones = _player("Jones", 14.9)
    if frozen2:
        jones["acquired_date"] = frozen2
    data["teams"]["AAA"] = _team("Alpha City Aces", [frozen, jones], committed=175.0)
    data["teams"]["BBB"] = _team("Bravo Town Bears", [_player("Big Salary", 75.0)], committed=190.0)
    return data


FROZEN_FIX = {"P|AAA|Frozen Forty": {"to": "BBB"}, "P|AAA|Jones": {"to": "BBB"},
              "P|BBB|Big Salary": {"to": "AAA"}}


def _match_fix(tmp_path, data, moves=FROZEN_FIX):
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves)
    return [v["fix"] for v in out["S"]["violations"] if v["code"].startswith("MATCH")]


def test_a_fix_for_after_a_freeze_says_which_day_and_never_one_inside_the_window(tmp_path):
    """Review, 2026-12-16: freedFix's guards were untested. A freeze that ends
    inside the closed weeks after the deadline (acquired Dec 20: Feb 20) gets
    no "From" sentence, since no trade can be made that day (the window is a
    wait, final check); with two frozen players the sentence names the LATER
    day and says "their salaries". After the regular season a team can trade
    again, so a freeze that ends then gets its sentence, as its plan gets its
    day (it was refused as past the deadline until the final check)."""
    assert _match_fix(tmp_path, _frozen_fix_league("2026-12-21", "2026-12-20")) == [
        "To clear this, AAA takes back $23.8M less salary or sends out $29.1M more."]
    assert _match_fix(tmp_path, _frozen_fix_league("2027-04-20", "2027-04-15")) == [
        "To clear this, AAA takes back $23.8M less salary or sends out $29.1M more. From Jun 15, "
        "when Frozen Forty's salary can be combined, AAA could take back $5.2M less or send out "
        "$4.1M more instead."]
    applied = _frozen_fix_league("2027-04-20", "2027-04-15")
    applied["teams"]["BBB"]["players"][0]["salary"] = 75.0 - 5.2
    assert _summary(tmp_path, applied, ["AAA", "BBB"], FROZEN_FIX)["S"]["plan"] == {
        "waive": [], "from": "2027-06-15", "day": "2027-06-15"}
    assert _match_fix(tmp_path, _frozen_fix_league("2026-12-20", "2026-12-11", "2026-12-03")) == [
        "To clear this, AAA takes back $23.8M less salary or sends out $29.1M more. From Feb 10, "
        "2027, when their salaries can be combined, AAA could take back $5.2M less or send out "
        "$4.1M more instead."]


def test_a_fix_for_after_a_freeze_must_not_break_what_today_does_not(tmp_path):
    """Review, 2026-12-16: the later-day fix was measured against that day's
    own failures, where AAA's prior-season exception (its last day Feb 5) has
    lapsed, so "$5.2M less from Feb 10" left TPE_NONE. Measured against what
    the trade breaks today, there is no such fix."""
    data = _frozen_fix_league("2026-12-20", "2026-12-11")
    data["teams"]["AAA"]["tpes"] = [{"amt": 5.0, "player": "Old Guy", "prior": True,
                                     "expires": "2027-02-05", "snt": False}]
    data["teams"]["BBB"]["players"].append(_player("Small Guy", 4.0))
    moves = dict(FROZEN_FIX, **{"P|BBB|Small Guy": {"to": "AAA", "tpe": True}})
    assert _match_fix(tmp_path, data, moves) == [
        "To clear this, AAA takes back $23.8M less matched salary (salary going into a trade "
        "exception does not count) or sends out $33.1M more."]


def test_in_the_closed_window_a_fix_is_sized_for_the_day_trading_reopens(tmp_path):
    """Review, 2026-12-16: on Mar 1 no trade can be made, and Frozen Forty's
    freeze (acquired Jan 20) is over on Mar 20, before trading reopens. The fix
    was sized for Mar 1, $23.8M less, where $5.2M works on Apr 12."""
    assert _match_fix(tmp_path, _frozen_fix_league("2027-03-01", "2027-01-20")) == [
        "To clear this, AAA takes back $5.2M less salary or sends out $4.1M more."]


def test_a_cut_that_only_works_from_one_player_names_him(tmp_path):
    """Review, 2026-12-16 (Sacramento's shape): matched in separate groups, the
    $12.6M "less" worked only as two players turned into one cheaper one; cut
    from the biggest incoming player it took $13.8M. When it matters where the
    cut lands, the fix is sized on a player and names him (the one whose own
    cut is smallest; Murray Like is the only one who can take it here)."""
    data = _league()
    data["today"] = "2026-12-16"
    data["teams"]["AAA"] = _team("Alpha City Aces", [_player("Hunter Like", 24.9),
                                                     _player("Plumlee Like", 2.1)],
                                 committed=180.0, hard_cap=209.0, label="first apron")
    data["teams"]["BBB"] = _team("Bravo Town Bears", [_player("Murray Like", 32.8),
                                                      _player("Gillespie Like", 10.7),
                                                      _player("Maluach Like", 6.3)], std=15)
    moves = {"P|AAA|Hunter Like": {"to": "BBB"}, "P|AAA|Plumlee Like": {"to": "BBB"},
             "P|BBB|Murray Like": {"to": "AAA"}, "P|BBB|Gillespie Like": {"to": "AAA"},
             "P|BBB|Maluach Like": {"to": "AAA"}}
    assert _match_fix(tmp_path, data, moves) == [
        "To clear this, AAA takes back a player $13.8M cheaper than Murray Like or sends out $6.3M more."]
    # the engine agrees: $13.7M off him is short, $13.8M clears
    for cut, ok in ((13.7, False), (13.8, True)):
        d = json.loads(json.dumps(data))
        d["teams"]["BBB"]["players"][0]["salary"] = round(32.8 - cut, 2)
        out = _summary(tmp_path, d, ["AAA", "BBB"], moves)
        assert out["res"]["legal"] is ok, cut
    # the control: one incoming player, nowhere else for the cut to land
    data["teams"]["BBB"]["players"] = [_player("Murray Like", 49.8)]
    moves = {k: v for k, v in moves.items() if "Gillespie" not in k and "Maluach" not in k}
    fixes = _match_fix(tmp_path, data, moves)
    assert len(fixes) == 1 and "less salary" in fixes[0] and "cheaper than" not in fixes[0]


def test_the_cash_left_text_reads_at_aa():
    """Review, 2026-12-16: --fg5 read 2.63:1 (light) and 3.60:1 (dark)."""
    src = TEMPLATE.read_text(encoding="utf-8")
    assert re.search(r"\.cashleft\{color:var\(--fg4\)\}", src)


# ── the fix check (2026-12-16) ───────────────────────────────────────────────
# A second pass over the third review's fixes: two hints still wrong in an
# edge, and visible words no test held (each found by breaking the code on
# purpose and watching every test pass).

def test_a_freed_day_fix_takes_the_season_roster_limit_as_a_roster_move(tmp_path):
    """In September a team carries up to 21. Frozen Forty (acquired Sep 1) is
    free on Nov 1, when the limit is 15, and AAA at 17 lost the "From Nov 1"
    fix: ROSTER_MAX read as a new failure that day. The plan calls it a roster
    move, and so does the hint now."""
    data = _frozen_fix_league("2026-09-05", "2026-09-01")
    data["teams"]["AAA"]["size"] = data["teams"]["AAA"]["std_size"] = 17
    said = ("To clear this, AAA takes back $23.8M less salary or sends out $29.1M more. From Nov 1, "
            "when Frozen Forty's salary can be combined, AAA could take back $5.2M less or send out "
            "$4.1M more instead.")
    assert _match_fix(tmp_path, data) == [said]
    # the other team over 15 that day (18) is a roster move too, not a failure
    data["teams"]["BBB"]["size"] = data["teams"]["BBB"]["std_size"] = 17
    assert _match_fix(tmp_path, data) == [said]
    data["teams"]["BBB"]["size"] = data["teams"]["BBB"]["std_size"] = 14
    # the cut applied: the trade waits for Nov 1 and AAA waives one, as it must anyway
    data["teams"]["BBB"]["players"][0]["salary"] = 69.8
    out = _summary(tmp_path, data, ["AAA", "BBB"], FROZEN_FIX)
    assert [v["code"] for v in out["res"]["violations"]] == ["AGGREGATION_WAIT"]
    assert out["S"]["plan"] == {"waive": [{"abbr": "AAA", "two_way": False, "n": 1}],
                                "from": "2026-11-01", "day": "2026-11-01"}


def test_a_freed_day_fix_is_not_offered_when_the_other_team_fails_that_day(tmp_path):
    """Small Guy goes into BBB's prior-season exception, whose last day is Feb
    5. On Feb 10, when Frozen Forty can be combined, BBB has no exception to
    take him, whatever AAA changes, and the hint's "From Feb 10" named a day
    the trade cannot be made. On the real books: Porter Jr. and Derik Queen to
    Boston, Queen into the Simons exception."""
    data = _frozen_fix_league("2026-12-20", "2026-12-11")
    data["teams"]["AAA"]["players"].append(_player("Small Guy", 4.0))
    data["teams"]["BBB"]["size"] = data["teams"]["BBB"]["std_size"] = 12
    data["teams"]["BBB"]["tpes"] = [{"amt": 5.0, "player": "Old Guy", "prior": True,
                                     "expires": "2027-02-05", "snt": False}]
    moves = dict(FROZEN_FIX, **{"P|AAA|Small Guy": {"to": "BBB", "tpe": True}})
    assert _match_fix(tmp_path, data, moves) == [
        "To clear this, AAA takes back $23.8M less salary or sends out $25.1M more."]
    # the control: the exception lasting through Feb 10, the sentence is offered
    data["teams"]["BBB"]["tpes"][0]["expires"] = "2027-02-11"
    assert _match_fix(tmp_path, data, moves) == [
        "To clear this, AAA takes back $23.8M less salary or sends out $25.1M more. From Feb 10, "
        "2027, when Frozen Forty's salary can be combined, AAA could take back $0.2M less or "
        "send out $0.1M more instead."]


def test_a_rule_gone_by_the_freed_day_gets_no_sentence(tmp_path):
    """Twelve Via fits no exception today (TPE_FIT); Nine Via fits last
    season's $10.0M, whose last day is Jan 15 (TPE_PRIOR_APRON1). By Feb 10,
    when Frozen Guy can be combined, that exception is gone and Nine Via fails
    TPE_FIT too: the rule is gone, and nothing new shows, since the trade
    already breaks TPE_FIT. Without its guard the hint offered "$0.1M less"
    from Feb 10 (that guard had been judged unreachable)."""
    data = _league()
    data["today"] = "2026-12-20"
    fg = _player("Frozen Guy", 2.0)
    fg["acquired_date"] = "2026-12-11"
    data["teams"]["AAA"] = _team("Alpha City Aces", [fg], committed=195.0, std=13)
    data["teams"]["AAA"]["tpes"] = [
        {"amt": 10.0, "player": "Lapsing", "prior": True, "expires": "2027-01-15", "snt": False},
        {"amt": 2.0, "player": "Small", "prior": True, "expires": None, "snt": False}]
    data["teams"]["BBB"] = _team("Bravo Town Bears", [_player("Nine Via", 9.0),
                                                      _player("Twelve Via", 12.0)])
    moves = {"P|AAA|Frozen Guy": {"to": "BBB"}, "P|BBB|Nine Via": {"to": "AAA", "tpe": True},
             "P|BBB|Twelve Via": {"to": "AAA", "tpe": True}}
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves)
    assert [v["code"] for v in out["res"]["violations"]] == ["TPE_FIT", "TPE_PRIOR_APRON1"]
    assert [v["fix"] for v in out["S"]["violations"] if v["code"] == "TPE_PRIOR_APRON1"] == [
        "To clear this, AAA takes back $5.0M less salary or sends out $5.0M more."]


def test_a_freed_day_fix_names_the_player_to_cut_too(tmp_path):
    """The Sacramento shape with Hunter Like frozen: from Feb 10 the cut must
    come off Murray Like, $13.8M; a bare "$12.6M less" fails that day."""
    data = _league()
    data["today"] = "2026-12-16"
    hunter = _player("Hunter Like", 24.9)
    hunter["acquired_date"] = "2026-12-11"
    data["teams"]["AAA"] = _team("Alpha City Aces", [hunter, _player("Plumlee Like", 2.1)],
                                 committed=180.0, hard_cap=209.0, label="first apron")
    data["teams"]["BBB"] = _team("Bravo Town Bears", [_player("Murray Like", 32.8),
                                                      _player("Gillespie Like", 10.7),
                                                      _player("Maluach Like", 6.3)], std=15)
    moves = {"P|AAA|Hunter Like": {"to": "BBB"}, "P|AAA|Plumlee Like": {"to": "BBB"},
             "P|BBB|Murray Like": {"to": "AAA"}, "P|BBB|Gillespie Like": {"to": "AAA"},
             "P|BBB|Maluach Like": {"to": "AAA"}}
    assert _match_fix(tmp_path, data, moves) == [
        "To clear this, AAA takes back a player $15.9M cheaper than Murray Like or sends out "
        "$6.3M more. From Feb 10, 2027, when Hunter Like's salary can be combined, AAA could "
        "take back a player $13.8M cheaper than Murray Like instead."]
    # where no player is big enough to take the cut alone, it stays a bare amount
    data = _league()
    data["today"] = "2026-12-16"
    data["teams"]["AAA"] = _team("Alpha City Aces", [_player("Twelve", 12.0), _player("One", 1.0)],
                                 committed=180.0)
    data["teams"]["BBB"] = _team("Bravo Town Bears", [_player("Big", 26.0), _player("Small", 2.0)])
    moves = {"P|AAA|Twelve": {"to": "BBB"}, "P|AAA|One": {"to": "BBB"},
             "P|BBB|Big": {"to": "AAA"}, "P|BBB|Small": {"to": "AAA"}}
    assert _match_fix(tmp_path, data, moves) == [
        "To clear this, AAA takes back $5.0M less salary or sends out $5.0M more."]


def test_a_cut_from_the_biggest_player_that_never_clears_tries_the_next(tmp_path):
    """Big TPE Guy fits no exception (TPE_FIT); cut, he fits last season's
    $15.0M and breaks TPE_PRIOR_APRON1, so a cut from him never clears the
    hard cap. The hint dropped "take back less" altogether; $12.4M off Small
    Guy does it."""
    data = _league()
    data["today"] = "2026-12-20"
    data["teams"]["AAA"] = _team("Alpha City Aces", [_player("One Out", 10.0)], committed=205.0,
                                 hard_cap=221.686, label="second apron")
    data["teams"]["AAA"]["tpes"] = [{"amt": 15.0, "player": "Old", "prior": True, "expires": None,
                                     "snt": False}]
    data["teams"]["BBB"] = _team("Bravo Town Bears", [_player("Big TPE Guy", 21.0),
                                                      _player("Small Guy", 18.0)])
    moves = {"P|AAA|One Out": {"to": "BBB"}, "P|BBB|Big TPE Guy": {"to": "AAA", "tpe": True},
             "P|BBB|Small Guy": {"to": "AAA"}}
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves)
    assert [v["fix"] for v in out["S"]["violations"] if v["code"] == "HARD_CAP_EXCEEDED"] == [
        "To clear this, AAA takes back a player $12.4M cheaper than Small Guy or sends out $12.4M more."]


def test_in_the_closed_window_matching_instead_is_sized_for_april_12(tmp_path):
    """On Mar 1 Frozen Ten (acquired Jan 20) cannot be combined; on Apr 12,
    when trading reopens, he can, and matching instead of last season's
    exception already works then."""
    data = _league()
    data["today"] = "2027-03-01"
    ft = _player("Frozen Ten", 10.0)
    ft["acquired_date"] = "2027-01-20"
    data["teams"]["AAA"] = _team("Alpha City Aces", [ft, _player("Other Ten", 10.0)], committed=215.0)
    data["teams"]["AAA"]["tpes"] = [{"amt": 20.0, "player": "Old Guy", "prior": True,
                                     "expires": "2027-06-30", "snt": False}]
    data["teams"]["BBB"] = _team("Bravo Town Bears", [_player("Guy", 19.0)], committed=150.0)
    moves = {"P|AAA|Frozen Ten": {"to": "BBB"}, "P|AAA|Other Ten": {"to": "BBB"},
             "P|BBB|Guy": {"to": "AAA", "tpe": True}}
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves)
    assert [v["fix"] for v in out["S"]["violations"] if v["code"] == "TPE_PRIOR_APRON1"] == [
        "To clear this, AAA takes back $5.0M less salary or sends out $5.0M more. Or turn off via "
        "TPE and match the salary instead: what AAA sends out already covers it."]


def test_plans_end_where_they_should_and_not_for_a_roster_move(tmp_path):
    """A late plan ends when its exception lapses before June 30; a plan that
    starts after June 30 ends when its exception lapses too (it looked only
    up to June 30 and read "Works from Jul 20"); and the season's roster limit
    on Oct 21 is a roster move, not an end."""
    def tpe_plan(today, signed, expires):
        data = _wait_league(today, signed=signed)
        data["teams"]["BBB"]["tpes"] = [{"amt": 12.0, "player": "Old", "prior": False,
                                         "expires": expires, "snt": False}]
        out = _summary(tmp_path, data, ["AAA", "BBB"],
                       {"P|AAA|Fresh Signing": {"to": "BBB", "tpe": True}}, html=True)
        return out["S"]["plan"], re.findall(r'<div class="tsvs">([^<]*)</div>', out["html"])
    assert tpe_plan("2027-03-01", "2027-02-27", "2027-06-10") == (
        {"waive": [], "from": "2027-05-27", "day": "2027-05-27", "late": True, "until": "2027-06-10"},
        ["After the season, from May 27th to June 10th."])
    assert tpe_plan("2027-05-10", "2027-04-20", "2027-07-25") == (
        {"waive": [], "from": "2027-07-20", "day": "2027-07-20", "until": "2027-07-25"},
        ["From July 20th to July 25th."])
    data = _league()
    data["today"] = "2026-08-01"
    summer = _player("Summer Trade", 8.0)
    summer["acquired_date"] = "2026-07-15"
    data["teams"]["AAA"] = _team("Alpha City Aces", [summer, _player("Other Eight", 8.0)],
                                 committed=180.0, std=15)
    data["teams"]["BBB"] = _team("Bravo Town Bears", [_player("Twenty", 20.0)], committed=170.0, std=15)
    moves = {"P|AAA|Summer Trade": {"to": "BBB"}, "P|AAA|Other Eight": {"to": "BBB"},
             "P|BBB|Twenty": {"to": "AAA"}}
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves)
    assert out["S"]["plan"] == {"waive": [], "from": "2026-09-15", "day": "2026-09-15"}
    # the engine on Oct 21: BBB at 16, a roster move and nothing else
    body = ("state.teams=['AAA','BBB'];state.cash={};state.moves=" + json.dumps(moves)
            + ";const t=buildTrade();JSON.stringify(validateTrade({trade_date:'2026-10-21',"
            "teams:t.teams}).violations.map(v=>v.team+':'+v.code));")
    assert _run(data, body, tmp_path, "oct21") == ["BBB:ROSTER_MAX"]


def test_a_late_trade_that_never_works_says_on_which_day(tmp_path):
    """A signing on Feb 1 cannot be traded until May 1, and BBB's exception
    lapses Apr 20: why waiting does not fix it is dated May 1, not "after the
    season", which a team out of the playoffs reads as Apr 12."""
    data = _wait_league("2027-02-05", signed="2027-02-01")
    data["teams"]["BBB"]["tpes"] = [{"amt": 12.0, "player": "Old", "prior": False,
                                     "expires": "2027-04-20", "snt": False}]
    out = _summary(tmp_path, data, ["AAA", "BBB"], {"P|AAA|Fresh Signing": {"to": "BBB", "tpe": True}})
    assert out["S"]["plan"] is None
    assert [v["message"] for v in out["S"]["later"]] == [
        "After the season, on May 1: BBB has no outstanding trade exception to absorb Fresh "
        "Signing into. BBB's $12.00M Old exception (expired 2027-04-20) can no longer be used."]


def test_waivers_today_and_on_the_later_day_add_up(tmp_path):
    """AAA at 21 takes two for one in August: one waiver today (22 is past
    21) and six more by Dec 15 (15), seven in all; a copy that kept only the
    later day's six left AAA at 16. A two-way waived today stays in the plan
    beside the later day's waivers."""
    data = _wait_league("2026-08-20")
    data["teams"]["AAA"]["size"] = data["teams"]["AAA"]["std_size"] = 21
    data["teams"]["BBB"]["players"] = [_player("Five A", 5.0), _player("Five B", 5.0),
                                       _player("Two Way Back", 0.6, two_way=True)]
    data["teams"]["BBB"]["two_way_size"] = 1
    moves = {"P|AAA|Fresh Signing": {"to": "BBB"}, "P|BBB|Five A": {"to": "AAA"},
             "P|BBB|Five B": {"to": "AAA"}}
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves, html=True)
    assert out["S"]["plan"] == {"waive": [{"abbr": "AAA", "two_way": False, "n": 7}],
                                "from": "2026-12-15", "day": "2026-12-15"}
    assert '<div class="tsvs">After December 15th; AAA waives 7 players.</div>' in out["html"]
    data["teams"]["AAA"]["size"] = data["teams"]["AAA"]["std_size"] = 17
    data["teams"]["AAA"]["two_way_size"] = 3
    moves = {"P|AAA|Fresh Signing": {"to": "BBB"}, "P|BBB|Five A": {"to": "AAA"},
             "P|BBB|Two Way Back": {"to": "AAA"}}
    out = _summary(tmp_path, data, ["AAA", "BBB"], moves, html=True)
    assert out["S"]["plan"] == {"waive": [{"abbr": "AAA", "two_way": True, "n": 1},
                                          {"abbr": "AAA", "two_way": False, "n": 2}],
                                "from": "2026-12-15", "day": "2026-12-15"}
    assert ('<div class="tsvs">After December 15th; AAA waives a two-way player; AAA waives 2 '
            'players.</div>') in out["html"]


# ── the final check (2026-12-16) ─────────────────────────────────────────────
# A last adversarial pass over the fix check's fixes. Each test below failed
# on the code before it, or holds a behaviour no test held.

def _two_via_tpe(today="2026-12-20"):
    """Frozen Forty and Jones for Big Salary ($78.0M), plus Small Guy ($4.0M)
    and Other Guy ($1.0M) into BBB's exceptions: last season's $4.0M (last day
    Feb 5) and this season's $0.5M, which holds neither."""
    d = _frozen_fix_league(today, "2026-12-11")
    d["teams"]["BBB"]["players"][0]["salary"] = 78.0
    d["teams"]["AAA"]["players"] += [_player("Small Guy", 4.0), _player("Other Guy", 1.0)]
    d["teams"]["BBB"]["size"] = d["teams"]["BBB"]["std_size"] = 11
    d["teams"]["BBB"]["tpes"] = [
        {"amt": 4.0, "player": "Old Guy", "prior": True, "expires": "2027-02-05", "snt": False},
        {"amt": 0.5, "player": "Tiny", "prior": False, "expires": None, "snt": False}]
    return d, dict(FROZEN_FIX, **{"P|AAA|Small Guy": {"to": "BBB", "tpe": True},
                                  "P|AAA|Other Guy": {"to": "BBB", "tpe": True}})


def test_a_second_failure_of_a_rule_the_other_team_breaks_is_new(tmp_path):
    """BBB fails TPE_FIT today for Other Guy; on Feb 10, its $4.0M exception
    gone, for Small Guy too. Compared by rule alone, nothing was new and the
    hint offered "From Feb 10 ... $1.9M less", a day the trade fails whatever
    AAA does."""
    d, mv = _two_via_tpe()
    assert _match_fix(tmp_path, d, mv) == [
        "To clear this, AAA takes back $26.8M less salary or sends out $27.1M more."]


def test_a_failure_the_other_team_only_keeps_leaves_the_freed_day_fix(tmp_path):
    """The control: BBB has no exception for Other Guy on either day, and
    nothing else changes for it, so the sentence is offered."""
    d = _frozen_fix_league("2026-12-20", "2026-12-11")
    d["teams"]["AAA"]["players"].append(_player("Other Guy", 1.0))
    d["teams"]["BBB"]["size"] = d["teams"]["BBB"]["std_size"] = 12
    mv = dict(FROZEN_FIX, **{"P|AAA|Other Guy": {"to": "BBB", "tpe": True}})
    assert _match_fix(tmp_path, d, mv) == [
        "To clear this, AAA takes back $23.8M less salary or sends out $28.1M more. From Feb 10, "
        "2027, when Frozen Forty's salary can be combined, AAA could take back $3.9M less or send "
        "out $3.1M more instead."]


def test_a_second_failure_of_its_own_is_no_fix_either(tmp_path):
    """The hinted team itself: AAA's TPE_FIT for Other Guy today, and for
    Small Guy too on Feb 10 (older than the fix check: the same comparison)."""
    d = _frozen_fix_league("2026-12-20", "2026-12-11")
    d["teams"]["BBB"]["players"] += [_player("Small Guy", 4.0), _player("Other Guy", 1.0)]
    d["teams"]["AAA"]["tpes"] = [
        {"amt": 4.0, "player": "Old Guy", "prior": True, "expires": "2027-02-05", "snt": False},
        {"amt": 0.5, "player": "Tiny", "prior": False, "expires": None, "snt": False}]
    mv = dict(FROZEN_FIX, **{"P|BBB|Small Guy": {"to": "AAA", "tpe": True},
                             "P|BBB|Other Guy": {"to": "AAA", "tpe": True}})
    assert _match_fix(tmp_path, d, mv) == [
        "To clear this, AAA takes back $23.8M less matched salary (salary going into a trade "
        "exception does not count) or sends out $34.1M more."]


def test_the_hinted_teams_new_rule_that_day_may_be_cleared_by_the_fix(tmp_path):
    """The control for the other teams' check, which must leave the hinted
    team to clearsRule: on Feb 10 AAA's current-season exception has lapsed
    and Small Guy lands in last season's (TPE_PRIOR_APRON1, new that day); the
    $1.3M that puts AAA under the first apron clears both."""
    d = _frozen_fix_league("2026-12-20", "2026-12-11")
    d["teams"]["AAA"]["committed"] = d["teams"]["AAA"]["payroll"] = 200.0
    d["teams"]["BBB"]["players"][0]["salary"] = 62.0
    d["teams"]["BBB"]["players"].append(_player("Small Guy", 4.0))
    d["teams"]["AAA"]["tpes"] = [
        {"amt": 5.0, "player": "This Year", "prior": False, "expires": "2027-01-31", "snt": False},
        {"amt": 5.0, "player": "Last Year", "prior": True, "expires": None, "snt": False}]
    mv = dict(FROZEN_FIX, **{"P|BBB|Small Guy": {"to": "AAA", "tpe": True}})
    assert _match_fix(tmp_path, d, mv) == [
        "To clear this, AAA takes back $10.8M less matched salary (salary going into a trade "
        "exception does not count) or sends out $34.5M more. From Feb 10, 2027, when Frozen "
        "Forty's salary can be combined, AAA could take back $1.3M less or send out $1.3M more "
        "instead."]


def test_a_freed_day_fix_is_not_offered_while_the_trade_still_waits_that_day(tmp_path):
    """Late Signing (signed Nov 30) cannot be traded until Feb 28, after the
    deadline, so on Feb 10 the trade still waits and "From Feb 10" named a day
    it cannot be made; applied, the page itself said "After the season". Live
    on the real books: Porter Jr. to Utah for Cam Thomas. The control: signed
    Oct 20, tradeable Jan 20, the sentence is offered."""
    d = _frozen_fix_league("2026-12-20", "2026-12-11")
    late = _player("Late Signing", 2.2)
    late["signed_date"] = "2026-11-30"
    d["teams"]["BBB"]["players"].append(late)
    mv = dict(FROZEN_FIX, **{"P|BBB|Late Signing": {"to": "AAA"}})
    assert _match_fix(tmp_path, d, mv) == [
        "To clear this, AAA takes back $23.8M less salary or sends out $31.3M more."]
    late["signed_date"] = "2026-10-20"
    assert _match_fix(tmp_path, d, mv) == [
        "To clear this, AAA takes back $23.8M less salary or sends out $31.3M more. From Feb 10, "
        "2027, when Frozen Forty's salary can be combined, AAA could take back $7.4M less or send "
        "out $5.9M more instead."]


def test_a_named_cut_is_the_smallest_one_player_takes(tmp_path):
    """Frozen Big must match alone. $7.9M off Thirty Six, the biggest, was
    named (with "From Feb 10 ... $4.1M"), where $2.6M off Seventeen makes the
    trade legal today."""
    d = _league()
    d["today"] = "2026-12-16"
    big = _player("Frozen Big", 37.12)
    big["acquired_date"] = "2026-12-15"
    d["teams"]["AAA"] = _team("Alpha City Aces", [_player("Seventeen", 17.87), _player("Thirty Six", 36.6),
                                                  _player("Five", 5.65)], committed=142.0, std=12)
    d["teams"]["BBB"] = _team("Bravo Town Bears", [big, _player("Seven", 7.51)], committed=157.6, std=13)
    mv = {"P|AAA|Seventeen": {"to": "BBB"}, "P|AAA|Thirty Six": {"to": "BBB"}, "P|AAA|Five": {"to": "BBB"},
          "P|BBB|Frozen Big": {"to": "AAA"}, "P|BBB|Seven": {"to": "AAA"}}
    assert _match_fix(tmp_path, d, mv) == [
        "To clear this, BBB takes back a player $2.6M cheaper than Seventeen or sends out $1.3M more."]
    for cut, ok in ((2.5, False), (2.6, True)):
        e = json.loads(json.dumps(d))
        e["teams"]["AAA"]["players"][0]["salary"] = round(17.87 - cut, 2)
        assert _summary(tmp_path, e, ["AAA", "BBB"], mv)["res"]["legal"] is ok, cut


def test_a_cut_that_moves_a_player_into_another_exception_is_offered(tmp_path):
    """Guy ($12.0M) fits only last season's $20.0M exception, which AAA,
    finishing above the first apron, may not use. $1.8M off him fits this
    season's $10.0M one. No bare amount gets AAA under the apron at $210.5M,
    and at $209.5M it took $11.5M: both hints offered only that, or nothing."""
    def fix(payroll):
        d = _league()
        d["today"] = "2026-12-20"
        d["teams"]["AAA"] = _team("Alpha City Aces", [_player("One", 1.0)], committed=payroll)
        d["teams"]["AAA"]["tpes"] = [
            {"amt": 20.0, "player": "Last Year", "prior": True, "expires": None, "snt": False},
            {"amt": 10.0, "player": "This Year", "prior": False, "expires": None, "snt": False}]
        d["teams"]["BBB"] = _team("Bravo Town Bears", [_player("Guy", 12.0)])
        mv = {"P|AAA|One": {"to": "BBB"}, "P|BBB|Guy": {"to": "AAA", "tpe": True}}
        out = _summary(tmp_path, d, ["AAA", "BBB"], mv)
        return [v["fix"] for v in out["S"]["violations"] if v["code"] == "TPE_PRIOR_APRON1"], d, mv
    got, d, mv = fix(210.5)
    assert got == ["To clear this, AAA takes back a player $1.8M cheaper than Guy or sends out $12.5M "
                   "more. Or turn off via TPE and match the salary instead, sending out $11.0M more."]
    assert fix(209.5)[0] == ["To clear this, AAA takes back a player $1.8M cheaper than Guy or sends "
                             "out $11.5M more. Or turn off via TPE and match the salary instead, "
                             "sending out $11.0M more."]
    # the engine agrees: $1.7M off him is short, $1.8M clears
    for cut, ok in ((1.7, False), (1.8, True)):
        e = json.loads(json.dumps(d))
        e["teams"]["BBB"]["players"][0]["salary"] = round(12.0 - cut, 2)
        assert _summary(tmp_path, e, ["AAA", "BBB"], mv)["res"]["legal"] is ok, cut


def test_a_plan_after_the_deadline_looks_a_year_ahead(tmp_path):
    """A plan after the deadline looked for its end only up to June 30, so a
    plan from June 30 had none where one from July 1 did. Now a year ahead
    from its first day, judged on these books all the same."""
    def tpe_plan(today, signed, expires):
        data = _wait_league(today, signed=signed)
        data["teams"]["BBB"]["tpes"] = [{"amt": 12.0, "player": "Old", "prior": False,
                                         "expires": expires, "snt": False}]
        out = _summary(tmp_path, data, ["AAA", "BBB"],
                       {"P|AAA|Fresh Signing": {"to": "BBB", "tpe": True}}, html=True)
        return out["S"]["plan"], re.findall(r'<div class="tsvs">([^<]*)</div>', out["html"])
    assert tpe_plan("2027-03-01", "2026-07-10", "2027-07-06") == (
        {"waive": [], "from": "2027-04-12", "day": "2027-04-12", "late": True, "until": "2027-07-06"},
        ["After the season, until July 6th."])
    assert tpe_plan("2027-04-15", "2027-03-30", "2027-07-05") == (
        {"waive": [], "from": "2027-06-30", "day": "2027-06-30", "until": "2027-07-05"},
        ["From June 30th to July 5th."])


# ── 2026-12-24: a player no trade may send (spec 7.9) ──────────────────────

def test_a_player_no_trade_may_send_reads_red_with_no_day(tmp_path):
    """Gary Trent Jr. (Barrett: "fix all of those"): the NBA's 2026-12-19
    ruling bars Milwaukee from trading him at all, and he is on the Jan 15
    list. With the ruling on his card the trade is red, "Doesn't work", with
    no plan and no day it works from, and the refusal carries its cite. The
    control is the same card without it: amber, "Works from Jan 15, 2027",
    which is what the page said until today."""
    cite = "NBA ruling, Dec 19, 2026 (salary-cap circumvention)"
    trent = dict(_player("Gary Trent Jr.", 15.2), signed_date="2026-07-01",
                 signed_via="bird_resign", raise_pct=31.4)
    moves = {"P|AAA|Gary Trent Jr.": {"to": "BBB"}, "P|BBB|Back Fifteen": {"to": "AAA"}}
    body = ("state.teams=[\"AAA\",\"BBB\"];\nstate.moves=" + json.dumps(moves) + ";\n"
            "const trade=buildTrade(), res=validateTrade(trade);\n"
            "const S=tradeSummary(trade,res), plan=softPlan(trade,res);\n"
            "JSON.stringify({codes:res.violations.map(v=>v.code), plan, later:S.later,"
            "vio:S.violations.map(v=>[v.message,v.cite,v.fix]),"
            "soft:res.violations.map(v=>[isWait(v),isSoft(v)]),"
            "cards:S.teams.map(t=>[t.abbr,t.issues,t.softOnly]),"
            "status:tradeStatus(res,true,plan)});\n")
    got = {}
    for label, extra in (("ruled", {"untradeable": cite}), ("before", {})):
        data = _league()
        data["teams"]["AAA"]["players"].append(dict(trent, **extra))
        data["teams"]["BBB"]["players"].append(_player("Back Fifteen", 15.0))
        got[label] = _run(data, body, tmp_path, f"untradeable_{label}")
    r = got["ruled"]
    assert r["codes"] == ["UNTRADEABLE"]
    assert r["plan"] is None and r["later"] == []
    assert r["vio"] == [["Gary Trent Jr. cannot be traded this season.", cite, ""]]
    assert "Doesn't work: 1 issue<" in r["status"] + "<" and 'class="tstat no"' in r["status"]
    # a refusal, not a wait and not a roster move: Milwaukee's card counts the
    # issue with its red chip, where a wait's card carries none
    assert r["soft"] == [[False, False]]
    assert r["cards"] == [["AAA", 1, False], ["BBB", 0, False]]
    b = got["before"]
    assert b["codes"] == ["RECENTLY_SIGNED"]
    assert b["plan"]["from"] == "2027-01-15"
    assert b["status"].endswith("Works from Jan 15, 2027</span>")
    assert b["soft"] == [[True, True]] and b["cards"][0] == ["AAA", 1, True]


def test_no_dated_fix_for_a_trade_no_day_allows(tmp_path):
    """Second review, 2026-12-24: the fix hint's dated sentence ("From Feb 10,
    when Frozen Forty's salary can be combined ...") was dropped only while
    the trade still WAITS on that day, and a player no trade may send is no
    wait. So once Gary Trent Jr.'s refusal replaced his Jan 15 wait, a trade
    sending him read "From Jan 8, 2027 ... OKC could take back $4.1M less",
    for a trade no day allows. The same freeze case as the test above, with
    Jones barred: the undated sentence stays (the rule it sizes is real), the
    dated one goes. The control is that test's case, Jones free."""
    cite = "NBA ruling, Dec 19, 2026 (salary-cap circumvention)"
    data = _league()
    data["today"] = "2026-12-20"
    frozen = _player("Frozen Forty", 40.81)
    frozen["acquired_date"] = "2026-12-11"
    moves = {"P|AAA|Frozen Forty": {"to": "BBB"}, "P|AAA|Jones": {"to": "BBB"},
             "P|BBB|Big Salary": {"to": "AAA"}}
    got = {}
    for label, extra in (("ruled", {"untradeable": cite}), ("free", {})):
        data["teams"]["AAA"] = _team("Alpha City Aces",
                                     [dict(frozen), dict(_player("Jones", 14.9), **extra)],
                                     committed=175.0)
        data["teams"]["BBB"] = _team("Bravo Town Bears", [_player("Big Salary", 75.0)],
                                     committed=190.0)
        out = _summary(tmp_path, data, ["AAA", "BBB"], moves)
        got[label] = (sorted(v["code"] for v in out["res"]["violations"]),
                      [v["fix"] for v in out["S"]["violations"] if v["code"] == "MATCH_BELOW_APRON"])
    assert got["ruled"] == (["MATCH_BELOW_APRON", "UNTRADEABLE"],
                            ["To clear this, AAA takes back $23.8M less salary or sends out $29.1M more."])
    assert got["free"] == (["MATCH_BELOW_APRON"],
                           ["To clear this, AAA takes back $23.8M less salary or sends out $29.1M more. "
                            "From Feb 10, 2027, when Frozen Forty's salary can be combined, AAA could "
                            "take back $5.2M less or send out $4.1M more instead."])
