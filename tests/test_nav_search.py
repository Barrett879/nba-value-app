"""The site search index, cache/nav_search_v1.json.

Found 2026-12-07: the committed index was still the 2025-26 build two months
into 2026-27. Its builder made its own board with build_ranked_projected and
was in no nightly, so every score and rank in the search box was last season's
and 116 of 524 team labels no longer held (LeBron James LAL, Tony Bradley ATL
while he played for Utah; then Utah waived him). It is now built FROM
share_meta.json, the hub's own population and numbers, right after share_meta
in the nightly, and a player no team holds is labelled FA or Retired.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from utils import NameIndex, TEAM_HEX  # noqa: E402

_spec = importlib.util.spec_from_file_location("build_nav_search",
                                               ROOT / "scripts" / "build_nav_search.py")
BNS = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(BNS)

META = {
    "cam thomas": {"n": "Cam Thomas", "tm": "UTA", "s": 4.8, "r": 339},
    "tony bradley": {"n": "Tony Bradley", "tm": "UTA", "s": 0.6, "r": 503, "st": "free agent"},
    "chris paul": {"n": "Chris Paul", "tm": "LAC", "s": 1.3, "r": 461, "st": "retired"},
    "gary harris": {"n": "Gary Harris", "tm": "MIL", "s": 3.8, "r": 363, "st": "on waivers"},
    "luka doncic": {"n": "Luka Dončić", "tm": "LAL", "s": 53.04, "r": 1},
    "_meta": {"season": "2026-27"},
}


def _rows():
    heads = NameIndex({"Luka Doncic": 1629029, "Cam Thomas": 1630560})
    master = NameIndex({"Tony Bradley": "C"})
    pos = NameIndex({"Cam Thomas": "SG", "Tony Bradley": "PF"})
    return BNS.rows_from(META, heads, master, pos)


def test_rows_follow_the_records_best_rank_first():
    rows = _rows()
    assert [r["n"] for r in rows] == ["Luka Dončić", "Cam Thomas", "Gary Harris", "Chris Paul",
                                      "Tony Bradley"]
    assert [r["r"] for r in rows] == [1, 339, 363, 461, 503]
    assert rows[0]["s"] == 53.0                       # one decimal, as the box prints it


def test_a_player_no_team_holds_gets_a_neutral_label():
    by = {r["n"]: r for r in _rows()}
    assert (by["Tony Bradley"]["t"], by["Tony Bradley"]["c"]) == ("FA", "")
    assert (by["Chris Paul"]["t"], by["Chris Paul"]["c"]) == ("Retired", "")
    assert (by["Gary Harris"]["t"], by["Gary Harris"]["c"]) == ("Waivers", "")
    assert (by["Cam Thomas"]["t"], by["Cam Thomas"]["c"]) == ("UTA", TEAM_HEX["UTA"])


def test_position_and_headshot_lookups():
    by = {r["n"]: r for r in _rows()}
    assert by["Tony Bradley"]["p"] == "C"             # master roster outranks team pages
    assert by["Cam Thomas"]["p"] == "SG"
    assert by["Chris Paul"]["p"] == ""
    assert by["Luka Dončić"]["h"] == 1629029           # NameIndex folds the accents
    assert by["Chris Paul"]["h"] is None


def test_the_builder_builds_no_board():
    """It reads share_meta. A board build in a bare script can refresh caches
    from the network and rewrite the committed board parquet, and building its
    own board is how this index came to describe a different season."""
    tree = ast.parse((ROOT / "scripts" / "build_nav_search.py").read_text(encoding="utf-8"))
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    names |= {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    assert not {x for x in names if x.startswith("build_")}, names


def test_the_nightly_rebuilds_it_after_share_meta_and_ships_it():
    src = (ROOT / "scripts" / "nightly.py").read_text(encoding="utf-8")
    sm = src.index('sh(["scripts/build_share_meta.py"]')
    ns = src.index('sh(["scripts/build_nav_search.py"]')
    assert sm < ns, "the index is built FROM share_meta, so it must run after it"
    assert '"cache/nav_search_v1.json"' in src[src.index("# ---- 6 SHIP"):]


@pytest.fixture(scope="module")
def committed():
    nav = json.loads((ROOT / "cache" / "nav_search_v1.json").read_text(encoding="utf-8"))
    sm = json.loads((ROOT / "cache" / "share_meta.json").read_text(encoding="utf-8"))
    return nav, sm


def test_the_committed_index_matches_the_committed_previews(committed):
    """The two committed artifacts describe the same players with the same
    numbers. A night whose index build failed (the step is non-fatal) fails
    here, and so does any return of a separately built index."""
    nav, sm = committed
    recs = {v["n"]: v for k, v in sm.items() if not k.startswith("_")}
    rows = {p["n"]: p for p in nav["players"]}
    assert nav["season"] == sm["_meta"]["season"]
    assert set(rows) == set(recs)
    bad = []
    for n, p in rows.items():
        v = recs[n]
        want_t = BNS.STATUS_LABEL[v["st"]] if v.get("st") else v["tm"]
        if (p["r"], p["s"], p["t"]) != (v["r"], round(float(v["s"]), 1), want_t):
            bad.append((n, (p["r"], p["s"], p["t"]), (v["r"], v["s"], want_t)))
    assert not bad, f"{len(bad)} search row(s) disagree with share_meta: {bad[:5]}"
