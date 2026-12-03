"""The Trade Machine's parity check, run in the suite instead of only on the page.

templates/trade_machine.html carries a JS port of trade_rules.py so verdicts
are instant. pages/Trade_Machine.py hands it cache/trade_vectors.json and the
page runs every vector through the port on load, showing a banner on any
disagreement. That banner can only fire AFTER a deploy, in a browser, and in
front of users. These tests run the same check before a push.

THE JS IS RUN, NOT RE-IMPLEMENTED: the engine block and the page's own parity
loop are lifted verbatim out of the template and executed in JavaScriptCore
through `osascript -l JavaScript` (the pattern of test_depth_chart_order.py).
A tampered vector rides along in the same run as the positive control, so a
parity loop that stopped comparing fails here instead of passing everything.

The second test re-validates every vector with the live Python engine, so a
vector file left stale after a trade_rules.py change fails too (the exporter's
own asserts only run when someone runs the exporter).

Added 2026-12-02 after an independent review of the Stepien sender-side fix
showed four JS mutants (dropping `round === 1` or `!swap` from either count
loop) passed all 35 vectors while disagreeing with Python on up to 1,367
real-ledger trades. The exporter now carries swap and second-round legs.
"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from trade_rules import (CBAConfig, Trade, TradeException, TradePick,  # noqa: E402
                         TradePlayer, TradeTeam, validate)

TEMPLATE = ROOT / "templates" / "trade_machine.html"
VECTORS = json.loads((ROOT / "cache" / "trade_vectors.json").read_text())
# the payload's cfg, built exactly as pages/Trade_Machine.py builds it
CFG_JSON = {k: v for k, v in json.loads(
    (ROOT / "data" / "cba_config_2026_27.json").read_text()).items()
    if not k.startswith("_")}


def _lift(src: str, start: str, end: str) -> str:
    i = src.find(start)
    j = src.find(end, i) if i >= 0 else -1
    if i < 0 or j < 0:
        pytest.fail(f"could not find {start!r} .. {end!r} in "
                    "templates/trade_machine.html; if the engine or the parity "
                    "loop moved, repoint this test, never skip it")
    return src[i:j + len(end)]


def _page_parity(vectors: list, tmp_path) -> dict:
    """window.__parity as the page computes it for these vectors."""
    src = TEMPLATE.read_text(encoding="utf-8")
    engine = _lift(src, "function matchingLimit(out){",
                   "return {legal:V.length===0,violations:V,notes:N,impact};\n}")
    parity = _lift(src, "(function(){\n  const fails=[];",
                   "window.__parity={total:DATA.vectors.length,fails};\n})();")
    js = ("var window = {};\n"
          "const DATA = " + json.dumps({"cfg": CFG_JSON, "vectors": vectors}) + ";\n"
          "const CFG = DATA.cfg;\n"
          + engine + "\n" + parity + "\n"
          "JSON.stringify(window.__parity);\n")
    fp = tmp_path / "parity.js"
    fp.write_text(js, encoding="utf-8")
    r = subprocess.run(["osascript", "-l", "JavaScript", str(fp)],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, f"JavaScriptCore failed:\n{r.stderr[-1500:]}"
    return json.loads(r.stdout.strip())


def test_page_parity_check_passes_in_javascriptcore(tmp_path):
    # Positive control: one vector with its recorded verdict flipped. The
    # page's loop must flag exactly that one.
    control = copy.deepcopy(next(v for v in VECTORS
                                 if v["violation_codes"] == ["STEPIEN"]))
    control["name"] = "CONTROL (recorded verdict flipped)"
    control["legal"], control["violation_codes"] = True, []
    out = _page_parity(VECTORS + [control], tmp_path)
    assert out["total"] == len(VECTORS) + 1
    flagged = [f for f in out["fails"] if f.startswith("CONTROL")]
    assert len(flagged) == 1, f"the parity loop did not flag the control: {out}"
    real = [f for f in out["fails"] if not f.startswith("CONTROL")]
    assert real == [], ("the JS engine disagrees with the recorded Python "
                        f"verdicts (the live page would show its banner): {real}")


def _team(d: dict) -> TradeTeam:
    d = dict(d)
    d["out_players"] = [TradePlayer(**p) for p in d["out_players"]]
    d["in_players"] = [TradePlayer(**p) for p in d["in_players"]]
    d["out_picks"] = [TradePick(**p) for p in d["out_picks"]]
    d["in_picks"] = [TradePick(**p) for p in d["in_picks"]]
    d["tpes"] = [TradeException(**x) for x in d["tpes"]]
    return TradeTeam(**d)


def test_vectors_match_the_live_python_engine():
    cfg = CBAConfig.load("2026-27")
    stale = []
    for v in VECTORS:
        t = Trade(teams=[_team(x) for x in v["trade"]["teams"]],
                  trade_date=v["trade"]["trade_date"])
        r = validate(t, cfg)
        got = (r.legal, sorted({x.code for x in r.violations}),
               sorted({x.code for x in r.notes}))
        if got != (v["legal"], v["violation_codes"], v["note_codes"]):
            stale.append((v["name"], got))
    assert not stale, ("cache/trade_vectors.json no longer matches trade_rules.py; "
                       f"re-run scripts/export_trade_vectors.py: {stale}")
