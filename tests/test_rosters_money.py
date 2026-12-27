"""/Rosters team money: every total is summed ONCE, from unrounded parts.

Found 2026-12-27 while checking Gary Trent Jr.'s move on the live site: Portland
read $193.7M on /Rosters and $193.6M on the Trade Machine. The page rounded the
signed total to $0.1M ($193.36M to $193.4M), added dead money rounded the same
way ($0.268M to $0.3M), and rounded again. The real figure is $193.62833M, which
is what the Trade Machine's exact `committed` already carried. Every verdict
read off payroll (over the cap, the tax line, an apron, a hard-cap conflict)
compared that twice-rounded number with lines the CBA sets to the thousand.

The review of the fix (same day) added the display rules that exact totals
need: a split that adds up on screen, no "$0.0M" figure or chip, a surplus
whose sign follows the printed figure, strict "over" at a line, and a
server-rendered list rounded the way the browser rounds.

Held four ways, because Rosters._payload calls build_raw and is never run from
a test (see tests/test_rosters_free_agents.py): utils.roster_money and
utils.js_tenths on planted values; the page's SHAPE (it calls the helper, and
rounds nothing on the way in); and the template's own display code, run in
JavaScriptCore.
"""
from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "pages" / "Rosters.py"
TPL = ROOT / "templates" / "rosters.html"
MONEY_KEYS = ("payroll", "pay_signed", "value_total", "pay_priced", "surplus")


def _money(rows, dead=()):
    from utils import roster_money
    return roster_money(rows, dead)


def _old_payroll(rows, dead):
    """The formula this replaced, kept to show what it printed."""
    pay_signed = round(sum(round(s, 2) for k, s, _ in rows if k == "standard"), 1)
    dead_tot = round(sum(round(d, 2) for d in dead), 1)
    return round(pay_signed + dead_tot, 1)


def _osa(js: str, tmp_path, name: str):
    fp = tmp_path / name
    fp.write_text(js, encoding="utf-8")
    r = subprocess.run(["osascript", "-l", "JavaScript", str(fp)],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-800:]
    return json.loads(r.stdout.strip())


# ── the helper ────────────────────────────────────────────────────────────────

# Portland on 2026-12-27, in two rows that add to its real signed total
PORTLAND = [("standard", 100.04, 101.0), ("standard", 93.32033, 113.23967),
            ("two_way", 0.6, 3.0), ("free_agent", 0.0, 5.0)]


def test_portland_adds_up_to_the_dollar():
    m = _money(PORTLAND, [0.268])
    assert m["pay_signed"] == 193.36033
    assert m["dead"] == 0.268
    assert m["payroll"] == 193.62833
    assert f"{m['payroll']:.1f}" == "193.6"
    assert _old_payroll(PORTLAND, [0.268]) == 193.7, "the double rounding this replaced"


def test_rounding_each_salary_first_no_longer_drifts():
    rows = [("standard", 1.004, None)] * 15
    m = _money(rows)
    assert m["pay_signed"] == 15.06, m
    assert _old_payroll(rows, ()) == 15.0, "fifteen 2-dp roundings lost $0.06M"


def test_the_value_side_is_summed_unrounded_too():
    """The old page summed card VALUES already rounded to $0.1M. Off-grid
    figures, so rounding any part or any total of the value side shows."""
    rows = [("standard", 1.004, 1.043)] * 15 + [("standard", 0.334, None)]
    m = _money(rows)
    assert m["pay_signed"] == 15.394
    assert m["value_total"] == 15.645
    assert m["pay_priced"] == 15.06
    assert m["surplus"] == 0.585
    assert (m["unpriced_n"], m["unpriced_salary"]) == (1, 0.334)


def test_dead_money_sums_the_files_own_figures():
    """data/dead_money_2026_27.csv writes up to six places (Taj Gibson's
    0.148828), and the page used to round each row to two first."""
    m = _money([], [22.516, 5.3907, 0.148828])
    assert m["dead"] == 28.055528
    assert m["payroll"] == 28.055528


@pytest.mark.parametrize("line,label", [(200.428, "2026-27 tax line"),
                                        (209.015, "2026-27 first apron")])
def test_a_team_just_over_a_line_reads_over_it(line, label):
    """$12K over the line: the old figure, rounded to $0.1M, sat UNDER it."""
    m = _money([("standard", line + 0.012, 1.0)])
    assert m["payroll"] > line, (label, m["payroll"])
    assert round(m["payroll"], 1) < line, f"{label}: the band the old rounding got wrong"


def test_an_unpriced_contract_stays_out_of_both_sides_of_the_surplus():
    rows = [("standard", 10.0, 12.5), ("standard", 49.0, None),
            ("two_way", 0.5, 3.0), ("free_agent", 0.0, 9.0)]
    m = _money(rows)
    assert m["pay_signed"] == 59.0
    assert (m["value_total"], m["pay_priced"], m["surplus"]) == (12.5, 10.0, 2.5)
    assert (m["unpriced_n"], m["unpriced_salary"]) == (1, 49.0)


def test_only_standard_contracts_count():
    m = _money([("two_way", 0.6, 2.0), ("free_agent", 0.0, 4.0)], [1.5])
    assert (m["pay_signed"], m["payroll"], m["value_total"], m["pay_priced"]) == (
        0.0, 1.5, 0.0, 0.0)


def test_results_carry_six_places_and_no_float_noise():
    m = _money([("standard", 0.1, 0.2), ("standard", 0.2, 0.1)], [0.1234567])
    assert m["pay_signed"] == 0.3            # not 0.30000000000000004
    assert m["dead"] == 0.123457
    assert m["payroll"] == 0.423457


def test_an_empty_team_is_all_zeros():
    m = _money([])
    assert m == {"payroll": 0.0, "pay_signed": 0.0, "dead": 0.0, "value_total": 0.0,
                 "pay_priced": 0.0, "surplus": 0.0, "unpriced_n": 0,
                 "unpriced_salary": 0.0}


# Every tie and near-tie the browser and Python's own "{:.1f}" disagree on, and
# the figures this fix is about. 165.25 is the tie: Python prints 165.2.
TENTHS = [165.25, 165.75, -165.25, 166.45, 17.745, 2.15, 2.150917, 0.05, 0.049,
          -0.03, 0.0, 193.62833, 208.992, 220.487, 1e-7, 99.95, 100.05]


def test_the_server_list_rounds_as_the_browser_does(tmp_path):
    from utils import js_tenths
    browser = _osa("JSON.stringify(" + json.dumps(TENTHS) + ".map(function(v){"
                   "return v.toFixed(1);}));", tmp_path, "tenths.js")
    assert [js_tenths(v) for v in TENTHS] == browser
    assert f"{165.25:.1f}" == "165.2" and js_tenths(165.25) == "165.3", (
        "the tie Python's own format gets wrong")


# ── the page's shape ──────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def payload_fn() -> ast.FunctionDef:
    tree = ast.parse(PAGE.read_text(encoding="utf-8"))
    return next(n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == "_payload")


def _calls(node, name):
    return [c for c in ast.walk(node) if isinstance(c, ast.Call)
            and isinstance(c.func, ast.Name) and c.func.id == name]


def test_the_page_sums_through_the_helper(payload_fn):
    calls = _calls(payload_fn, "roster_money")
    assert len(calls) == 1, "Rosters._payload should call utils.roster_money once per team"
    assert ast.unparse(calls[0]) == "roster_money(exact, dead_exact.get(abbr, ()))"


def test_the_page_rounds_no_sum_of_its_own(payload_fn):
    """round(sum(...)) is the shape of the bug; the helper is the one place a
    team total is summed and rounded."""
    bad = [ast.unparse(c) for c in _calls(payload_fn, "round")
           if c.args and isinstance(c.args[0], ast.Call)
           and isinstance(c.args[0].func, ast.Name) and c.args[0].func.id == "sum"]
    assert not bad, f"a total rounded inside Rosters._payload again: {bad}"


def test_every_team_total_comes_from_the_helper(payload_fn):
    got = {}
    for d in ast.walk(payload_fn):
        if isinstance(d, ast.Dict):
            for k, v in zip(d.keys, d.values):
                if isinstance(k, ast.Constant) and k.value in (
                        *MONEY_KEYS, "total", "salary", "hard_cap_conflict"):
                    got.setdefault(k.value, []).append(ast.unparse(v))
    want = {"payroll": "money['payroll']", "pay_signed": "money['pay_signed']",
            "value_total": "money['value_total']", "pay_priced": "money['pay_priced']",
            "surplus": "money['surplus']", "total": "money['dead']"}
    for k, v in want.items():
        assert got.get(k) == [v], (k, got.get(k))
    assert "money['unpriced_salary']" in got.get("salary", []), got.get("salary")
    assert any("money['payroll']" in s for s in got.get("hard_cap_conflict", [])), (
        got.get("hard_cap_conflict"))


def test_nothing_is_rounded_on_the_way_in_or_rewritten_after(payload_fn):
    """The two ways the bug could come back past the tests above: rounding a
    card's salary or value where it is read, before the exact parts are
    recorded, or rewriting a team total after the helper set it."""
    for node in ast.walk(payload_fn):
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = {t.id for t in targets if isinstance(t, ast.Name)}
            if names & {"sal", "value"} and node.value is not None:
                assert not _calls(node.value, "round"), (
                    f"rounded on the way in: {ast.unparse(node)}")
            for t in targets:
                if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant):
                    assert t.slice.value not in MONEY_KEYS, (
                        f"a team total rewritten after the helper: {ast.unparse(node)}")


def test_the_exact_parts_are_recorded_beside_each_card(payload_fn):
    """The helper needs the salary and value BEFORE the card rounds them, for
    exactly the rows that became cards: the append sits right after
    players.append in the same loop, after every `continue`."""
    loop = next(n for n in ast.walk(payload_fn) if isinstance(n, ast.For)
                and ast.unparse(n.target) == "r" and ast.unparse(n.iter) == "rows")
    body = [ast.unparse(s) for s in loop.body]
    i = next(i for i, s in enumerate(body) if s.startswith("players.append("))
    assert body[i + 1] == "exact.append((kind, sal, value))", body[i + 1]
    dead_adds = [ast.unparse(c) for c in ast.walk(payload_fn) if isinstance(c, ast.Call)
                 and ast.unparse(c.func).startswith("dead_exact.setdefault(")]
    assert dead_adds == ["dead_exact.setdefault(r['team'].strip(), []).append("
                         "float(r['amount_M']))"], dead_adds


def test_rows_carry_the_files_figures(payload_fn):
    """A dead-money or exception row rounded to two places, then by the
    template, rounded twice: Caldwell-Pope's 17.745 printed $17.8M, and the
    league table sums a team's exceptions."""
    amts = [ast.unparse(v) for d in ast.walk(payload_fn) if isinstance(d, ast.Dict)
            for k, v in zip(d.keys, d.values)
            if isinstance(k, ast.Constant) and k.value == "amt"]
    assert amts == ["round(float(r['amount_M']), 6)"] * 2, amts


def test_the_server_list_uses_the_browsers_rounding():
    src = PAGE.read_text(encoding="utf-8")
    assert "{js_tenths(t[\"payroll\"])}M" in src
    assert "payroll\"]:.1f}" not in src, "Python's tie-to-even format is back in the list"


# ── the template ──────────────────────────────────────────────────────────────

def _block(src: str, start: str, end: str) -> str:
    i = src.find(start)
    j = src.find(end, i)
    if i < 0 or j < 0:
        pytest.fail(f"could not find {start!r} in templates/rosters.html; repoint this test")
    return src[i:j + len(end)]


def _js(expr: str, tmp_path, cfg=None):
    src = TPL.read_text(encoding="utf-8")
    # fmtM through the end of rosterShown: the display rules, one run of the
    # template's own lines
    i = src.find("const fmtM = v => {")
    j = src.find("const rosterShown = t =>", i)
    k = src.find(";\n", j)
    if min(i, j, k) < 0:
        pytest.fail("could not find fmtM..rosterShown in templates/rosters.html; repoint this test")
    code = src[i:k + 1] + "\n" + _block(src, "function capState(pay){", "\n}")
    return _osa(f"var CFG = {json.dumps(cfg or {})};\n{code}\nJSON.stringify({expr});\n",
                tmp_path, "money.js")


def test_the_page_rounds_once_for_display(tmp_path):
    got = _js("[fmtM(193.62833), fmtM(-0.03), fmtM(-0.06), fmtM(-1.24), fmtM(0),"
              " fmtM(null), fmtM(208.992), fmtM(2.15), fmtM(17.745)]", tmp_path)
    assert got == ["$193.6M", "$0.0M", "-$0.1M", "-$1.2M", "$0.0M", "", "$209.0M",
                   "$2.1M", "$17.7M"], got


# exact figures for the six teams whose printed split did not add up after the
# first version of this fix (2026-12-27): payroll, on the roster, dead money
SPLITS = {"POR": (193.62833, 193.36033, 0.268), "CHA": (170.750237, 161.71, 9.040237),
          "CHI": (167.525018, 166.450018, 1.075), "CLE": (208.992, 206.748, 2.244),
          "LAC": (192.836202, 190.685285, 2.150917), "MEM": (161.1327, 120.57, 40.5627)}


def test_the_printed_split_adds_up(tmp_path):
    teams = {ab: {"payroll": p, "dead": {"total": d}} for ab, (p, s, d) in SPLITS.items()}
    got = _js("(function(T){var o={};for(var k in T){var t=T[k];"
              "o[k]=[fmtM(t.payroll), fmtM(rosterShown(t)), fmtM(t.dead.total)];}"
              "return o;})(" + json.dumps(teams) + ")", tmp_path)

    def num(s):
        return float(s.strip("$M"))
    for ab, (total, roster, dead) in got.items():
        assert round(num(roster) + num(dead), 1) == num(total), (ab, total, roster, dead)
        assert abs(num(roster) - SPLITS[ab][1]) < 0.1, (ab, roster, SPLITS[ab][1])


def test_a_figure_that_prints_as_zero_reads_as_zero(tmp_path):
    got = _js("[fmtGap(0.03), fmtGap(0.06), shownSign(-0.03), shownSign(-0.06),"
              " shownSign(0.03), shownSign(2), deadShown({dead: {total: 0.015}}),"
              " deadShown({dead: {total: 0.05}}), deadShown({}),"
              " deadShown({dead: {total: 0}})]", tmp_path)
    assert got == ["less than $0.1M", "$0.1M", 0, -1, 0, 1, False, True, False, False], got


def test_on_a_line_is_not_over_it(tmp_path):
    """Strict, as hard_cap_conflict and the Trade Machine's engine read a
    line. With exact payrolls a team can sit exactly on one."""
    cfg = {"tax_line": 200.428, "apron2": 221.686}
    assert _js("[capState(200.428), capState(200.429), capState(200.44), capState(200.4),"
               " capState(221.686), capState(221.69)]", tmp_path, cfg) == [
        "under", "tax", "tax", "under", "tax", "apron"]


def test_every_display_site_reads_the_printed_figure():
    """Each rule above, at every site it governs: no line test with >= left,
    both surplus cells, and the four dead-money displays."""
    src = TPL.read_text(encoding="utf-8")
    for line in ("cap", "tax_line", "apron1", "apron2"):
        assert f">= CFG.{line}" not in src, f">= against CFG.{line} again"
    assert "pay >= v" not in src
    assert src.count("shownSign(surplus) >= 0") == 2       # the rail's class and sign
    assert src.count("shownSign(t.surplus) >= 0") == 2     # the league table's
    assert src.count("deadShown(t)") >= 5, src.count("deadShown(t)")
    assert "(t.dead || {}).total" not in src and "if (dead.total)" not in src
    assert "t.pay_signed" not in src, "the split's printed roster figure is rosterShown(t)"
    for chip in ("Under the cap by\n       <b>${fmtGap(room)}", "<b>${fmtGap(-room)}",
                 "Over the tax by <b>${fmtGap("):
        assert chip in src, chip
