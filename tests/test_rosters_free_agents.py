"""/Rosters: a free agent's card carries no contract years.

Found 2026-12-07: Tony Bradley's free-agent card on Utah's page, the week Utah
waived him, ended its hover text "1 season on the books from 2026-27, all
guaranteed". data/contract_years_<season>.csv deliberately keeps a waived
player's old row (what is left of it is dead money, listed with the team's
dead money), and Rosters.py attached it whatever the roster kind.

Held by SHAPE: Rosters._payload calls build_raw, so it is never run from a
test (see tests/test_trade_machine_dates.py). The template side is held by
running its own yrsTitle in JavaScriptCore.
"""
from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _yrs_value() -> ast.expr:
    tree = ast.parse((ROOT / "pages" / "Rosters.py").read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "_payload")
    hits = [v for d in ast.walk(fn) if isinstance(d, ast.Dict)
            for k, v in zip(d.keys, d.values)
            if isinstance(k, ast.Constant) and k.value == "yrs"]
    assert len(hits) == 1, "expected one 'yrs' entry in Rosters._payload; repoint this test"
    return hits[0]


def test_a_free_agent_row_sends_no_contract_years():
    v = _yrs_value()
    assert isinstance(v, ast.IfExp), ast.unparse(v)
    assert isinstance(v.body, ast.Constant) and v.body.value is None, ast.unparse(v)
    assert ast.unparse(v.test) == "kind == 'free_agent'", ast.unparse(v)
    # and everyone else still gets his row
    assert "years.get(abbr)" in ast.unparse(v.orelse)


def _js(expr: str, tmp_path) -> str:
    src = (ROOT / "templates" / "rosters.html").read_text(encoding="utf-8")
    parts = []
    for start, end in (("const OPT_ABBR = {", "};"), ("const OPT_WORD = {", "};"),
                       ("function yrsTitle(y){", "\n}")):
        i = src.find(start)
        j = src.find(end, i)
        if i < 0 or j < 0:
            pytest.fail(f"could not find {start!r} in templates/rosters.html; repoint this test")
        parts.append(src[i:j + len(end)])
    fp = tmp_path / "yrs.js"
    fp.write_text("\n".join(parts) + f"\nJSON.stringify({expr});\n", encoding="utf-8")
    r = subprocess.run(["osascript", "-l", "JavaScript", str(fp)],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-800:]
    return json.loads(r.stdout.strip())


def test_no_contract_years_means_no_tooltip_tail(tmp_path):
    """What the card prints for the payload above: yrsTitle(null) is empty, so
    the hover text is the roster note alone. The control shows the stale row's
    own wording, the line Bradley's card carried."""
    assert _js("yrsTitle(null)", tmp_path) == ""
    assert _js('yrsTitle({n: 1, kind: "", g: null, seasons: "2026:G"})', tmp_path) == (
        "1 season on the books from 2026-27, all guaranteed")
