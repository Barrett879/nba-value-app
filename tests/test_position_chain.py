"""The position chain: what the site shows when no source knows the player.

group_flex("") returns SF/PF, because _norm5 falls back to a generic forward.
So before the roster layer, a player none of the curated files listed was
DISPLAYED at small forward with nothing marking it as a default: 60 players on
2026-11-13, among them Robert Williams, Tacko Fall, Felix Okpara and Graham Ike
(all centres) and six point guards.

These tests pin the three properties that fix depends on:

  * the roster layer replaces an INVENTED answer and never a real one, so a
    fallback naming a real spot still wins (the measurement that produced this
    rule: putting the roster above pos_detailed moved AJ Green from SG/PG to
    SF/PF, and 64 others);
  * a roster row with no position contributes NOTHING, or _norm5("") would put
    the invented SF/PF back in through the layer meant to remove it;
  * every request-path call site passes the layer, because one that forgets is
    a page quietly disagreeing with the others, which is the bug class this
    change exists to close.
"""
from __future__ import annotations
import ast
import csv
import pathlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import team_suitors as ts                                       # noqa: E402

SPOTS = {"PG", "SG", "SF", "PF", "C"}


# ───────────────────────────── the predicate ─────────────────────────────────
@pytest.mark.parametrize("label, parts", [
    ("C", ["C"]), ("PG", ["PG"]), ("C/PF", ["C", "PF"]), ("SG/SF", ["SG", "SF"]),
    ("c/pf", ["C", "PF"]), ("PF-C", ["PF", "C"]), ("SF|PF", ["SF", "PF"]),
    ("PG/PG", ["PG"]),                       # deduped
    # a GROUP or nothing names no spot, and that is what lets the chain tell a
    # real fallback from a guess
    ("G", []), ("F", []), ("Guard", []), ("Forward", []), ("Wing", []),
    ("Center", []), ("", []), ("   ", []), (None, []),
    ("PG/Forward", []),                      # mixed: not specific
])
def test_spot_parts(label, parts):
    assert ts._spot_parts(label) == parts


@pytest.mark.parametrize("raw, want", [
    ("C", "C"), ("C/PF", "C/PF"), ("PG", "PG"), ("SF/SG", "SF/SG"),
    ("PG/PF", "PG/PF"),
    # a group label is all the feed said, so expand it to the group
    ("G", "SG/PG"), ("F", "SF/PF"),
    # blank contributes nothing. _norm5("") is "SF", so a bug here would feed
    # the invented answer back in through the layer meant to remove it.
    ("", ""), ("   ", ""), (None, ""),
])
def test_canon_position(raw, want):
    assert ts._canon_position(raw) == want


def test_canon_never_loses_a_named_spot():
    """group_flex keeps only the PRIMARY, so it turns C/PF into C and SF/SG
    into SF/PF. _canon_position must not route a specific label through it."""
    assert ts.group_flex("C/PF") == "C"          # the trap, pinned
    assert ts.group_flex("SF/SG") == "SF/PF"
    assert ts._canon_position("C/PF") == "C/PF"
    assert ts._canon_position("SF/SG") == "SF/SG"


# ───────────────────────────── the roster layer ──────────────────────────────
def test_load_roster_positions_shape():
    items = ts.load_roster_positions()
    assert len(items) > 400, "master_roster should carry hundreds of positions"
    for name, pos in items.items():
        assert name.strip() == name and name, f"unkeyed name {name!r}"
        assert pos, f"{name}: empty position entered the map"
        for part in pos.split("/"):
            assert part in SPOTS, f"{name}: {pos!r} is not a 5-spot string"


def test_blank_roster_rows_are_absent(tmp_path):
    """Every row with a blank pos must be missing from the map, not present
    with a guessed value. Planted: the live file has had no blank row since
    2026-12-11, when the last sixteen were given their positions."""
    path = tmp_path / "master_roster.csv"
    path.write_text("asof,team,player,salary_M,kind,pos,notes\n"
                    ",PHX,Blank Guy,0,free_agent,,waived\n,PHX,Spot Guy,0,standard,SG,x\n",
                    encoding="utf-8")
    items = ts.load_roster_positions(path)
    assert items == {"Spot Guy": "SG"}, items
    # and the live file, whatever it holds today
    live = ROOT / "data" / "master_roster.csv"
    with open(live, encoding="utf-8") as fh:
        rows = list(csv.DictReader(l for l in fh if l.strip()
                                   and not l.lstrip().startswith("#")))
    blank = [(r.get("player") or "").strip() for r in rows
             if (r.get("player") or "").strip() and not (r.get("pos") or "").strip()]
    assert [n for n in blank if n in ts.load_roster_positions()] == []


def test_load_roster_positions_tolerates_a_missing_file(tmp_path):
    assert ts.load_roster_positions(tmp_path / "nope.csv") == {}


def test_load_roster_positions_tolerates_wrong_columns(tmp_path):
    p = tmp_path / "other.csv"
    p.write_text("name,positions\nSomeone,PG\n")
    assert ts.load_roster_positions(p) == {}


def test_index_resolves_spelling_variants():
    """The layer must go through the repo's one name matcher. master_roster
    says "C.J. McCollum" where the board says "CJ McCollum"; a bare normalize()
    key is what dropped seven players' next contracts and $95.5M in October."""
    idx = ts.roster_position_index()
    assert idx.get("CJ McCollum") == idx.get("C.J. McCollum") is not None
    assert idx.get("PJ Hall") == idx.get("P.J. Hall") is not None
    assert idx.get("A Player Who Does Not Exist") is None


def test_index_is_memoized(tmp_path):
    first = ts.roster_position_index()
    assert ts.roster_position_index() is first, "rebuilt per call: app.py "\
        "resolves a position inside a per-player loop"
    other = tmp_path / "roster.csv"
    other.write_text("player,pos\nMade Upperson,C\n")
    swapped = ts.roster_position_index(other)
    assert swapped is not first and swapped.get("Made Upperson") == "C"
    assert ts.roster_position_index() is not swapped


def test_memo_key_includes_the_path(tmp_path):
    """Two files of the same size and mtime must not share a cache entry.

    A memo keyed on (mtime, size) alone looks correct against master_roster
    because any other file differs in one of them; it fails only on a
    collision, which is exactly the case a test has to construct.
    """
    import os
    a, b = tmp_path / "a.csv", tmp_path / "b.csv"
    a.write_text("player,pos\nAaa Aaa,C\n")
    b.write_text("player,pos\nBbb Bbb,P\n")       # same byte length
    assert a.stat().st_size == b.stat().st_size, "fixture sizes drifted"
    st = a.stat()
    os.utime(b, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert b.stat().st_mtime_ns == st.st_mtime_ns
    assert ts.roster_position_index(a).get("Aaa Aaa") == "C"
    assert ts.roster_position_index(b).get("Bbb Bbb") is not None, \
        "served a's cached index for b: the memo key dropped the path"
    assert ts.roster_position_index(b).get("Aaa Aaa") is None


def test_exact_index_fallback_matches_the_nameindex_shape():
    """If utils cannot be imported the layer degrades to exact keys. It must
    still answer .get(display_name), and must return None rather than a wrong
    position when it misses."""
    shim = ts._ExactIndex({"Robert Williams": "C"})
    assert shim.get("Robert Williams") == "C"
    assert shim.get("robert williams") == "C"
    assert shim.get("Robert Williams III") is None
    assert shim.get("Nobody", "x") == "x"


# ───────────────────────────── the chain order ───────────────────────────────
def test_chain_without_a_roster_is_unchanged():
    """Every pre-existing caller passes three arguments and must resolve
    exactly as it did, including to the invented default."""
    assert ts.resolve_position("Robert Williams", "", {}) == "SF/PF"
    assert ts.resolve_position("Someone", "Guard", {}) == "SG/PG"
    assert ts.resolve_position("Someone", "SG", {"someone": "PG"}) == "PG"


def test_roster_replaces_the_invented_answer():
    idx = ts.roster_position_index()
    assert ts.resolve_position("Robert Williams", "", {}, idx) == "C"
    assert ts.resolve_position("Tacko Fall", "", {}, idx) == "C"
    assert ts.resolve_position("Braden Smith", "", {}, idx) == "PG"


def test_roster_beats_a_coarse_group_fallback():
    idx = ts.roster_position_index()
    # ESPN's feed only says Guard / Forward / Center
    assert ts.resolve_position("Tobe Awaka", "Forward", {}, idx) == "PF"
    assert ts.resolve_position("Braden Smith", "Guard", {}, idx) == "PG"


def test_a_specific_fallback_still_beats_the_roster():
    """The regression this ordering exists for. AJ Green's detailed feed says
    SG, which is right; master_roster says SF/PF, which is not. Putting the
    roster above a specific fallback moved him and 64 others."""
    idx = ts.roster_position_index()
    assert idx.get("A.J. Green") == "SF/PF", "fixture moved; pick another row"
    assert ts.resolve_position("A.J. Green", "SG", {}, idx) == "SG/PG"
    assert ts.resolve_position("A.J. Green", "PG/SG", {}, idx) == "PG/SG"


def test_curated_sources_still_win_over_the_roster():
    idx = ts.roster_position_index()
    assert ts.resolve_position("Robert Williams", "", {"robert williams": "PF"},
                               idx) == "PF"


def test_roster_misses_fall_through_exactly_as_before():
    idx = ts.roster_position_index()
    assert ts.resolve_position("Nobody At All", "", {}, idx) == "SF/PF"
    assert ts.resolve_position("Nobody At All", "Center", {}, idx) == "C"


# ──────────────────────── every call site passes it ──────────────────────────
# The comp gate is held back on purpose; see _curated_pos's docstring. Anything
# else that resolves a position on the request path must pass the layer, or it
# is a page quietly disagreeing with the others.
_EXEMPT = {("pages/Contract_Predictor.py", "_curated_pos_map")}
_REQUEST_PATH = ["app.py", "pages/Rankings.py", "pages/Team_Analysis.py",
                 "pages/Free_Agent_Class.py", "pages/Contract_Predictor.py",
                 "scripts/build_static.py"]


def _exempt_token(call) -> str | None:
    """The helper the call's POS_MAP argument (the 3rd) comes from.

    It has to be the third argument specifically, not the first identifier
    followed by "(" anywhere in the arguments: a call that merely MENTIONS
    _curated_pos_map() in some other slot, such as using it as the fallback,
    would otherwise inherit the comp gate's exemption and skip the check
    entirely while being wrong in production.
    """
    args = call.args
    if len(args) < 3:
        return None
    node = args[2]
    while isinstance(node, ast.Attribute):
        node = node.value
    if isinstance(node, ast.Call):
        f = node.func
        return f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
    return getattr(node, "id", None)


def _is_a_real_layer(node) -> bool:
    """Is this argument plausibly a live lookup, rather than something that
    silently switches the layer off?

    resolve_position treats None as "no layer" and an empty mapping as a miss,
    so counting arguments is not enough: `resolve_position(n, fb, pos_map,
    None)` has four positional arguments and no layer at all. A name, an
    attribute or a call is accepted; a constant or an empty literal is not.
    """
    if isinstance(node, ast.Constant):
        return False
    if isinstance(node, (ast.Dict, ast.Set, ast.List, ast.Tuple)):
        return bool(getattr(node, "elts", None) or getattr(node, "keys", None))
    return isinstance(node, (ast.Name, ast.Attribute, ast.Call, ast.Subscript,
                             ast.BoolOp, ast.IfExp))


def _resolve_calls(path: Path):
    """One record per resolve_position call: where it is, how many positional
    arguments it has, whether a roster was passed and whether that roster is a
    real lookup, which helper fed its pos_map, the enclosing expression's
    source, and the call node itself."""
    tree = ast.parse(path.read_text())
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
        if name != "resolve_position":
            continue
        kw = next((k.value for k in node.keywords if k.arg == "roster"), None)
        roster = node.args[3] if len(node.args) > 3 else kw
        out.append({
            "lineno": node.lineno,
            "n_pos": len(node.args),
            "roster": roster,
            "roster_is_real": roster is not None and _is_a_real_layer(roster),
            "token": _exempt_token(node),
            "src": ast.unparse(node),
            "node": node,
        })
    return out


def _enclosing_exprs(path: Path):
    """The source of every expression that CONTAINS a resolve_position call, so
    a test can ask whether the override is consulted in the same breath."""
    tree = ast.parse(path.read_text())
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.BoolOp, ast.IfExp, ast.Call, ast.Lambda)):
            continue
        src = ast.unparse(node)
        if "resolve_position" in src:
            out.append(src)
    return out


@pytest.mark.parametrize("rel", _REQUEST_PATH)
def test_every_request_path_call_passes_the_roster_layer(rel):
    calls = _resolve_calls(ROOT / rel)
    assert calls, f"{rel}: no resolve_position call found; did it move?"
    for c in calls:
        if any(rel == e[0] and c["token"] == e[1] for e in _EXEMPT):
            continue
        assert c["roster"] is not None, (
            f"{rel}:{c['lineno']} resolves a position without the roster layer "
            f"({c['src']}). A player no curated file lists will be shown at an "
            f"invented SF/PF. Pass the index from position_layers(), or add "
            f"the call to _EXEMPT with the reason.")
        assert c["roster_is_real"], (
            f"{rel}:{c['lineno']} passes {ast.unparse(c['roster'])!r} as the "
            f"roster layer, which resolve_position treats as no layer at all. "
            f"Counting arguments is not enough: None and {{}} both disable the "
            f"fix while looking like it is there.")


# data/position_overrides.csv is EDITORIAL and outranks every scraped position,
# so every surface that SHOWS a position has to apply it. Three pages did not,
# and read a different position from the board for 39 of 45 overridden players.
# pages/Trade_Machine.py joined on 2026-12-01. It was missing from this list
# AND from the override chain: it took its position from cache/team_pages.json,
# a nightly artifact, so a change was instant on /Rosters and a day late there.
# A surface absent from this list is a surface nothing checks.
_SHOWS_A_POSITION = ["app.py", "pages/Rosters.py", "pages/Rankings.py",
                     "pages/Free_Agent_Class.py", "pages/Team_Analysis.py",
                     "pages/Trade_Machine.py", "scripts/build_static.py"]
# The two that resolve a position WITHOUT resolve_position, so the AST walk
# below has nothing to anchor on and they are checked by call instead.
_BY_CALL = {"pages/Rosters.py", "pages/Trade_Machine.py"}
# What counts as consulting the hand-set file. _posov_model is scripts/
# build_static.py's suitor-model layer: position_layers(CUR, roster_first=
# False), the hand-set file without the roster-first display layer
# (test_the_static_suitor_model_keeps_its_own_positions pins where it comes from).
_CONSULTS = ("_posov_idx.get(", "_posov_model.get(")


@pytest.mark.parametrize("rel", _SHOWS_A_POSITION)
def test_every_displayed_position_applies_the_overrides(rel):
    """The override must be CONSULTED in the same expression as the resolve,
    not merely imported somewhere in the file.

    The first version of this test asserted only that the identifier appeared
    in the source. It passed with the consult surgically deleted from all five
    call sites, because the import line alone satisfied it: Kevin Durant read
    SG/SF on Rankings against PF/SF on the board and the suite was green.
    """
    if rel in _BY_CALL:
        # No resolve_position call to anchor on. Both now go through
        # utils.display_position, which is the ONE function that decides a
        # displayed position; it consults the override index itself and is
        # tested directly on a DISAGREEING artifact further down this file.
        # Before 2026-12-01 Rosters inlined `_posov.get(name) or ...` and the
        # Trade Machine did not consult the file at all.
        src = (ROOT / rel).read_text()
        assert ("display_position(" in src
                or "_posov.get(" in src or "_posov_idx.get(" in src), \
            f"{rel} no longer consults the override index"
        return
    exprs = _enclosing_exprs(ROOT / rel)
    assert exprs, f"{rel}: no expression contains a resolve_position call"
    unguarded = [e for e in exprs
                 if not any(g in e for g in _CONSULTS) and "_curated_pos_map(" not in e]
    # an enclosing Call node is reported as well as the BoolOp around it, so
    # only fail when NO expression at that site consults the override
    by_site = {}
    for c in _resolve_calls(ROOT / rel):
        if c["token"] in (e[1] for e in _EXEMPT):
            continue
        hits = [e for e in exprs if c["src"] in e]
        by_site[c["lineno"]] = any(g in h for g in _CONSULTS for h in hits)
    assert by_site, f"{rel}: every resolve_position call is exempt; check _EXEMPT"
    bad = [ln for ln, ok in by_site.items() if not ok]
    assert not bad, (
        f"{rel}: the resolve_position call(s) at line(s) {bad} do not consult "
        f"_posov_idx in the same expression. data/position_overrides.csv is "
        f"EDITORIAL and outranks every scraped position; a surface that skips "
        f"it reads a different position from the board (41 of 45 overridden "
        f"players, before 2026-11-13). Unguarded: {unguarded[:1]}")


# ── the gate: both layers describe the CURRENT roster ────────────────────────
def test_position_layers_are_empty_for_a_historical_season():
    import utils
    ov, rp = utils.position_layers(utils.SEASONS[0])
    assert ov.get("Kevin Durant") == "PF/SF" and rp is not None

    old_season = utils.SEASONS[-1]
    assert old_season != utils.SEASONS[0]
    ov_h, rp_h = utils.position_layers(old_season)
    assert rp_h is None, "the 2026-27 roster must not reach a historical board"
    assert ov_h.get("Kevin Durant") is None, \
        "a 2026-27 editorial position must not reach a historical board"


def test_the_namesake_regression_stays_fixed():
    """NameIndex is suffix-insensitive and matches a short given name to a
    longer one, BY DESIGN. Applied to a historical board that means the wrong
    person: 1983-84 Rob Williams, a 6'1" point guard, took Robert Williams
    III's "C"; 1997-98 Jaren Jackson took his son's editorial "PF/C"; 2000-01
    Gary Payton took Gary Payton II's "SF/SG"."""
    import utils
    live_ov, live_rp = utils.position_layers(utils.SEASONS[0])
    # the lookups DO match across the generations, which is the hazard
    assert live_rp.get("Rob Williams") == live_rp.get("Robert Williams")
    assert live_ov.get("Jaren Jackson") == live_ov.get("Jaren Jackson Jr.")
    # ...and the gate is what keeps them off a historical board
    old_ov, old_rp = utils.position_layers(utils.SEASONS[-1])
    assert old_rp is None
    for nm in ("Rob Williams", "Jaren Jackson", "Gary Payton", "Gary Trent",
               "Tim Hardaway", "Jabari Smith"):
        assert old_ov.get(nm) is None, f"{nm} still picks up a 2026-27 position"
        assert ts.resolve_position(nm, "", {}, old_rp) == "SF/PF", \
            f"{nm} still picks up a 2026-27 roster position"


_GATED = ["app.py", "pages/Rankings.py", "pages/Team_Analysis.py",
          "pages/Free_Agent_Class.py", "scripts/build_static.py"]


@pytest.mark.parametrize("rel", _GATED)
def test_display_surfaces_take_their_layers_from_the_one_gate(rel):
    """A page that builds the layers itself has its own answer to "which
    season is this", and that is how the historical boards broke."""
    src = (ROOT / rel).read_text()
    assert "position_layers(" in src, f"{rel} does not go through the gate"
    # ...and it has to be IMPORTED, not just called. Deleting the import line
    # while leaving the call is a module-level NameError on every page load,
    # and no test in this repo imports a page (they need a Streamlit runtime),
    # so nothing else would notice.
    tree = ast.parse(src)
    imported = {a.name or "" for n in ast.walk(tree)
                if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    assert "position_layers" in imported, (
        f"{rel} calls position_layers() without importing it: NameError on "
        f"every load")
    for direct in ("_ts.roster_position_index()", "position_override_index()"):
        assert direct not in src, (
            f"{rel} calls {direct} directly instead of position_layers(season). "
            f"Both layers describe the CURRENT roster; a surface with a season "
            f"picker must not apply them to a historical board.")


def test_the_memo_is_published_in_one_rebind():
    """A two-step publish (clear, then update) leaves a window where a
    concurrent reader finds the value gone and raises out of a module-scope
    binding nothing wraps in a try."""
    src = (ROOT / "team_suitors.py").read_text()
    fn = next(n for n in ast.walk(ast.parse(src))
              if isinstance(n, ast.FunctionDef) and n.name == "roster_position_index")
    calls = [ast.unparse(n) for n in ast.walk(fn) if isinstance(n, ast.Call)]
    for forbidden in (".clear(", ".update(", ".pop(", ".setdefault("):
        assert not any(forbidden in c for c in calls), (
            f"roster_position_index mutates its memo in place ({forbidden}); "
            f"publish the new (stamp, index) pair as a single rebind instead")


def test_the_overrides_reach_the_pages_through_one_loader():
    """Four copies of this loader is how three pages came to disagree with the
    board. utils.position_overrides is the one copy; a page must not grow its
    own reader of the CSV again."""
    import re as _re
    for rel in _SHOWS_A_POSITION:
        src = (ROOT / rel).read_text()
        reads = _re.findall(r'open\([^)]*position_overrides\.csv', src)
        reads += _re.findall(r'_read_csv\([^)]*position_overrides\.csv', src)
        assert not reads, (
            f"{rel} opens position_overrides.csv itself ({reads}); call "
            f"utils.position_override_index() instead")


def test_overrides_win_over_both_lower_layers():
    import utils
    idx = utils.position_override_index()
    assert idx.get("Kevin Durant") == "PF/SF"
    assert idx.get("Jaren Jackson Jr.") == "PF/C"
    # and the roster layer must not be what answers them
    rp = ts.roster_position_index()
    assert rp.get("Jaren Jackson Jr.") != "PF/C", \
        "fixture moved: pick an override that disagrees with master_roster"


def test_conditional_override_rows_resolve_against_the_injury_feed():
    """A row with alt_pos + alt_when_out must return one or the other, never
    the raw pair, and never blank."""
    import csv as _csv
    import utils
    path = ROOT / "data" / "position_overrides.csv"
    with open(path) as fh:
        rows = [r for r in _csv.DictReader(l for l in fh if l.strip()
                                           and not l.lstrip().startswith("#"))
                if (r.get("alt_pos") or "").strip()
                and (r.get("alt_when_out") or "").strip()]
    assert rows, "expected at least one conditional row to exercise this"

    # Drive the branch BOTH ways. Asserting only that the answer is one of the
    # two values is a tautology: it cannot tell "resolved against the feed"
    # from "feed ignored" or "feed read backwards", and inverting the test at
    # utils.py left 59 tests green while Draymond Green was listed at centre
    # whenever Porzingis was HEALTHY.
    raw = utils.position_overrides.__wrapped__          # past st.cache_data
    real = utils.fetch_injuries
    try:
        for r in rows:
            who, pos, alt, dep = (r["player"].strip(), r["pos"].strip(),
                                  r["alt_pos"].strip(), r["alt_when_out"].strip())
            # one name, or several joined by ";" that must ALL be out
            # (utils.alt_condition_holds, since 2026-12-21)
            names = [n.strip() for n in dep.split(";") if n.strip()]
            utils.fetch_injuries = lambda: {n: {"status": "Out"} for n in names}
            assert raw().get(who) == alt, (
                f"{who} should be {alt} while {dep} is OUT")
            if len(names) > 1:
                for one in names:
                    utils.fetch_injuries = lambda one=one: {one: {"status": "Out"}}
                    assert raw().get(who) == pos, (
                        f"{who} should stay {pos} with only {one} of {dep} out")
            utils.fetch_injuries = lambda: {n: {"status": "Day-To-Day"} for n in names}
            assert raw().get(who) == pos, (
                f"{who} should be {pos} while {dep} is only day-to-day: "
                f"injury_is_out deliberately does not count day-to-day")
            utils.fetch_injuries = lambda: {}
            assert raw().get(who) == pos, f"{who} should be {pos} with no feed"
            utils.fetch_injuries = lambda: (_ for _ in ()).throw(RuntimeError("feed down"))
            assert raw().get(who) == pos, (
                f"{who}: a broken feed must fall back to the normal position, "
                f"not drop the row")
    finally:
        utils.fetch_injuries = real


def test_an_unconditional_override_ignores_the_injury_feed():
    import utils
    raw = utils.position_overrides.__wrapped__
    real = utils.fetch_injuries
    try:
        utils.fetch_injuries = lambda: {"Kristaps Porzingis": {"status": "Out"},
                                        "Brandon Ingram": {"status": "Out"}}
        assert raw().get("Kevin Durant") == "PF/SF"
    finally:
        utils.fetch_injuries = real


def test_the_exemption_still_describes_something_real():
    """A whitelist that stops matching is a whitelist that hides the next
    regression. The exemption has to name a call that is STILL three-argument:
    if the comp gate ever gains the roster layer, this entry is dead weight
    pointing at nothing, and the next unguarded call site slips past it.
    """
    for rel, token in _EXEMPT:
        matched = [c for c in _resolve_calls(ROOT / rel) if c["token"] == token]
        assert matched, (
            f"{rel}: nothing calls resolve_position with {token}() as its "
            f"pos_map any more; drop it from _EXEMPT or point it at the new call")
        assert all(c["roster"] is None for c in matched), (
            f"{rel}: the {token}() calls now pass the roster layer, so the "
            f"_EXEMPT entry is dead. Remove it.")


# ─────────────── the reader under the hand-set files (2026-11-23) ────────────
# A blank line left between the comment block and the header silently emptied
# every depth pin: pages/Rosters.py:_read_csv stripped "#" lines but not blank
# ones, so csv.DictReader took the BLANK as the header, every field name came
# back empty, and the page rendered 48 pins as none. Nothing caught it --
# check_roster_invariants read the file with its own blank-tolerant reader and
# passed, and the page has no error state for "no pins", it just shows score
# order. These tests hold the two properties that failure needed.

_ROSTERS = ROOT / "pages" / "Rosters.py"


def _lift_rosters_read_csv():
    """The REAL _read_csv out of pages/Rosters.py, not a copy of it.

    A Streamlit page cannot be imported, so the function is lifted from the
    page's own source. Testing a reimplementation here would test the copy,
    and the copy is exactly what was already correct.
    """
    tree = ast.parse(_ROSTERS.read_text(encoding="utf-8"))
    fn = next((n for n in tree.body
               if isinstance(n, ast.FunctionDef) and n.name == "_read_csv"), None)
    assert fn is not None, "pages/Rosters.py no longer defines _read_csv"
    ns: dict = {"csv": csv, "Path": Path}
    exec(compile(ast.Module([fn], []), "<rosters>", "exec"), ns)
    return ns["_read_csv"]


@pytest.mark.parametrize("rel, fields", [
    ("data/depth_order.csv", ("team", "player", "rank")),
    ("data/position_overrides.csv", ("player", "pos")),
])
def test_the_hand_set_files_are_usable_through_the_page_reader(rel, fields):
    """Every row the page reads carries real field names and real values.

    The count is checked against the file's own data lines, because the
    failure mode is not an exception: it is the right NUMBER of rows with
    every value under an empty key.
    """
    read = _lift_rosters_read_csv()
    rows = read(ROOT / rel)
    raw = [ln for ln in (ROOT / rel).read_text(encoding="utf-8").splitlines()
           if ln.strip() and not ln.lstrip().startswith("#")]
    assert len(rows) == len(raw) - 1, (
        f"{rel}: page reader returned {len(rows)} rows for {len(raw) - 1} data "
        f"lines; a blank line above the header makes DictReader read the blank "
        f"as the header")
    assert rows, f"{rel}: no rows at all"
    for f in fields:
        missing = [r for r in rows if not (r.get(f) or "").strip()]
        assert not missing, (
            f"{rel}: {len(missing)} row(s) have no {f!r}. If every row is "
            f"missing it, the header line itself was not read as the header.")
    if "rank" in fields:
        assert all((r.get("rank") or "").strip().isdigit() for r in rows), (
            f"{rel}: a rank is not an integer, so the pin is dropped silently")


def test_a_blank_line_above_the_header_does_not_empty_the_file(tmp_path):
    """The exact 2026-11-23 shape: comment block, blank line, header, rows."""
    read = _lift_rosters_read_csv()
    good = tmp_path / "good.csv"
    good.write_text("# note\n# note\nteam,player,rank\nMEM,A B,1\n", encoding="utf-8")
    blank = tmp_path / "blank.csv"
    blank.write_text("# note\n# note\n\nteam,player,rank\nMEM,A B,1\n", encoding="utf-8")
    inner = tmp_path / "inner.csv"
    inner.write_text("# note\nteam,player,rank\nMEM,A B,1\n\nMEM,C D,2\n", encoding="utf-8")
    assert read(good) == [{"team": "MEM", "player": "A B", "rank": "1"}]
    assert read(blank) == read(good), (
        "a blank line between the comments and the header still changes what "
        "the page reads")
    assert read(inner) == [{"team": "MEM", "player": "A B", "rank": "1"},
                           {"team": "MEM", "player": "C D", "rank": "2"}], (
        "a blank line among the DATA rows still yields a phantom row")


def test_both_readers_of_the_comment_convention_agree(tmp_path):
    """The page reader and utils' override loader must read one file alike.

    They disagreed: utils.position_overrides() filtered blank lines from the
    start and the page's reader did not. Compared through PRODUCTION code on
    both sides, on the real file, so neither side is a copy.
    """
    import utils
    read = _lift_rosters_read_csv()
    rows = [r for r in read(ROOT / "data" / "position_overrides.csv")
            if (r.get("player") or "").strip() and (r.get("pos") or "").strip()]
    loaded = utils.position_overrides.__wrapped__()
    assert len(rows) == len(loaded), (
        f"page reader sees {len(rows)} override rows, utils sees {len(loaded)}")
    assert {r["player"] for r in rows} == set(loaded)


# ── one source for a position, on every surface that shows one ───────────────
# Added 2026-12-01 after Barrett sent a Trade Machine card reading "SG" for a
# player whose position_overrides row says PG/SG, with: "I feel like I've said
# this a million times, everything should have the same source so that it's
# consistent across the entire site". He is right, and it was not a missed
# edit. The Trade Machine never read the override file at all: it took its
# position from cache/team_pages.json, which IS built with overrides applied
# but only once a night. So Rosters showed the new position immediately and
# the Trade Machine showed the old one until the next rebuild, and that gap
# reopened on every position change.
#
# utils.position_overrides' own docstring records the same class of failure
# one round earlier: on 2026-11-13 the board and Rosters applied the file while
# Rankings, Free Agent Class and Team Analysis did not, and 39 of 45 overridden
# players read one position on the board and another on Rankings.

# DERIVED from _SHOWS_A_POSITION above, plus Contract_Predictor, which shows a
# position through its own suitor table. Two hand-kept lists of the same thing
# is the bug this whole section is about, one level up.
SHOWS_A_POSITION = ({pathlib.Path(r).name for r in _SHOWS_A_POSITION
                     if r.startswith("pages/")} | {"Contract_Predictor.py"})


def _renders_a_position(src: str) -> bool:
    """Does this page put a position in front of a reader?"""
    return '"pos"' in src or "resolve_position" in src


def test_every_page_that_shows_a_position_applies_the_override_file():
    """THE RULE: one file decides a position, everywhere, at request time.

    A page that reads a prebuilt artifact instead is not wrong once, it is
    wrong for as long as the artifact is old -- which is a different and worse
    thing than a stale number, because the reader cannot see it.
    """
    missing = []
    for f in sorted((ROOT / "pages").glob("*.py")):
        if f.name not in SHOWS_A_POSITION:
            continue
        if "position_override" not in f.read_text():
            missing.append(f.name)
    assert not missing, (
        "these pages show a position and never consult "
        f"data/position_overrides.csv: {missing}")


def test_the_list_of_position_surfaces_is_complete():
    """The other half, so a SEVENTH page cannot quietly join the first six.

    Without this the test above passes by shrinking its own list.
    """
    unlisted = [f.name for f in sorted((ROOT / "pages").glob("*.py"))
                if f.name not in SHOWS_A_POSITION and _renders_a_position(f.read_text())]
    assert not unlisted, (
        f"{unlisted} render a position but are not in SHOWS_A_POSITION, so "
        "nothing checks that they apply the override file")


def test_a_prebuilt_artifact_is_only_ever_a_default():
    """The Trade Machine may still READ team_pages.json -- that artifact
    carries salary, value and score too. What it must not do is take the
    position from it without letting the live file win."""
    src = (ROOT / "pages" / "Trade_Machine.py").read_text()
    assert "team_pages.json" in src, "fixture stale: it no longer reads that file"
    assert "position_override" in src, (
        "Trade_Machine reads the nightly team_pages.json artifact and must "
        "override its position from data/position_overrides.csv at request "
        "time, or a position change is a day late here and immediate on "
        "/Rosters")


# ── display_position: the one function, tested on the disagreement ──────────

def test_the_override_beats_a_stale_artifact():
    """THE PROPERTY THAT MATTERS, and the one the site got wrong.

    Checking that the two agree today proves nothing: cache/team_pages.json is
    built WITH the override file applied, so they agree for most of any day and
    disagree only between a position change and the next nightly. That window
    is exactly when the Trade Machine was wrong. So the test hands it a
    DISAGREEING pair, which is the state the bug lived in.
    """
    import utils
    idx = utils.NameIndex({"Mikel Brown Jr.": "PG/SG"})
    # "SG/PG" is literally what team_pages.json still carried for him while
    # /Rosters was already showing PG
    assert utils.display_position("Mikel Brown Jr.", "SG/PG", idx) == "PG/SG"
    assert utils.display_position("Mikel Brown Jr.", "SG/PG", idx).split("/")[0] == "PG"


def test_the_fallback_is_used_when_no_row_exists():
    """Most players have no override row, and they must keep their real
    position rather than being blanked by a lookup miss."""
    import utils
    idx = utils.NameIndex({"Someone Else": "C/PF"})
    assert utils.display_position("Unlisted Player", "SF/SG", idx) == "SF/SG"


def test_a_sentinel_never_reaches_a_position_chip():
    """Some feeds pad an empty cell with an em dash, and "—" is a sentinel
    elsewhere in this repo. The Trade Machine's free-agent path stripped it by
    hand; the shared function does it for every caller."""
    import utils
    idx = utils.NameIndex({})
    assert utils.display_position("X", "—", idx) == ""
    assert utils.display_position("X", "— ", idx) == ""
    assert utils.display_position("X", None, idx) == ""


def test_it_resolves_through_the_name_matcher():
    """Never a bare key: the files spell suffixes differently."""
    import utils
    idx = utils.NameIndex({"Bobby Portis Jr.": "PF/C"})
    assert utils.display_position("Bobby Portis", "SF", idx) == "PF/C"


def _pos_value_sources(path):
    """[(lineno, source of the expression behind a rendered "pos")].

    A card's position is a dict entry `"pos": <expr>`. When that expr is a bare
    name, the binding is followed, because `pos = display_position(...)` one
    line up is the same consult written differently.
    """
    tree = ast.parse(path.read_text())
    binds = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    binds[t.id] = ast.unparse(node.value)
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        for k, v in zip(node.keys, node.values):
            if isinstance(k, ast.Constant) and k.value == "pos":
                src = ast.unparse(v)
                if isinstance(v, ast.Name):
                    src = binds.get(v.id, src)
                out.append((getattr(v, "lineno", 0), src))
    return out


@pytest.mark.parametrize("rel", sorted(_BY_CALL))
def test_every_rendered_position_goes_through_the_shared_function(rel):
    """PER CALL SITE, not per file, and that distinction is the whole test.

    The first version asserted "display_position(" appeared somewhere in the
    source. Deleting the consult from the Trade Machine's ROSTER cards left it
    in the sign-and-trade path, so the string was still there and the suite
    stayed green with the bug back -- which is the identical failure the
    docstring of test_every_displayed_position_applies_the_overrides records
    for its own first version. Checking a file contains a word says nothing
    about the line that renders the card.
    """
    sites = _pos_value_sources(ROOT / rel)
    assert sites, f"{rel}: no rendered \"pos\" entry found; this test is blind"
    # An explicit empty LITERAL is exempt, and only that. Rosters appends a few
    # notable unsigned players with "pos": "" and "slot": "", which is a
    # deliberate "no position, no column" rather than a resolution that forgot
    # to consult the file. Exempting any constant would let "SF" through.
    bad = [(ln, src) for ln, src in sites
           if src not in ("''", '""') and "display_position" not in src]
    assert not bad, (
        f"{rel} renders a position without the shared resolver at: "
        + "; ".join(f"line {ln}: {src!r}" for ln, src in bad))


# ── the roster file first, on the board side too (Barrett, 2026-12-10) ───────
@pytest.fixture
def _no_injury_swaps(monkeypatch):
    """position_overrides() resolves its alt rows on fetch_injuries, which can
    refresh from ESPN and save over the tracked cache/injuries_v1.pkl."""
    import utils
    cached = utils.position_overrides          # the real one, which a test may patch over
    monkeypatch.setattr(utils, "fetch_injuries", lambda *a, **k: {})
    cached.clear()
    yield
    cached.clear()


def test_the_first_layer_is_the_hand_set_file_then_the_roster(monkeypatch, _no_injury_swaps):
    """A disagreement on purpose: the curated map, the roster file and the
    hand-set file each say something different, and the order is the rule."""
    import utils
    monkeypatch.setattr(utils, "position_overrides", lambda: {"Over Ridden": "PF/C"})
    monkeypatch.setattr(utils, "master_roster_pos_rows", lambda path=None: [
        ("Over Ridden", "C"), ("Roster Guy", "SF/SG"), ("Group Guard", "G"),
        ("Dash Guy", "—"), ("Blank Guy", "")])
    first = utils.current_position_index()
    assert first.get("Over Ridden") == "PF/C"           # the hand-set file wins
    assert first.get("Roster Guy") == "SF/SG"           # the roster's own order, raw
    for nm in ("Group Guard", "Dash Guy", "Blank Guy"):  # no real spot: left out
        assert first.get(nm) is None, nm
    # on a board page the roster now beats the curated 2K map...
    pos2k = {"roster guy": "PG", "group guard": "SG/PG"}
    pick = lambda n: first.get(n) or ts.resolve_position(n, "", pos2k, None)
    assert pick("Roster Guy") == "SF/SG"
    # ...and a group label still resolves through the curated files, to spots
    assert pick("Group Guard") == "SG/PG"


def test_the_board_pages_read_what_teams_shows(_no_injury_swaps):
    """Every player the roster file gives a specific position reads, through
    the gate the four board pages use, exactly what /Rosters shows him at.

    Looked up by the BOARD's spelling, the key those pages hold ("Herbert
    Jones", "CJ McCollum"), which reaches the roster's ("Herb Jones", "C.J.
    McCollum") only through the name matcher's punctuation and first-name
    stages. Looking up by the roster's own spelling cannot fail that way."""
    import utils
    first, _ = utils.position_layers(utils.SEASONS[0])
    idx = utils.position_override_index()
    board = utils.current_name_index()
    rows = utils.master_roster_pos_rows()
    assert len(rows) > 500
    checked, differ, renamed = 0, [], set()
    for nm, pos in rows:
        teams = utils.display_position(nm, pos, idx)
        if not ts._spot_parts(teams):
            continue                    # a bare G/F: the board resolves it to spots
        shown = board.get(nm)
        if not shown:
            continue                    # not on the board: no board page shows him
        checked += 1
        if shown != nm:
            renamed.add(shown)
        if first.get(shown) != teams:
            differ.append((nm, shown, teams, first.get(shown)))
    assert checked > 450
    assert not differ, differ[:10]
    # the matcher's first-name stage is among what was checked
    assert {"Herbert Jones", "Nic Claxton", "CJ McCollum"} <= renamed, sorted(renamed)[:20]
    # the examples from the audit that started this
    assert first.get("C.J. McCollum") == "PG/SG" and first.get("CJ McCollum") == "PG/SG"
    assert first.get("Rui Hachimura") == "PF/SF"


def test_the_static_suitor_model_keeps_its_own_positions(monkeypatch, _no_injury_swaps):
    """The roster-first layer is a DISPLAY rule. scripts/build_static.py feeds
    positions into the suitor model (every team's roster needs, and each free
    agent's fit), which the live Contract Predictor keeps on the curated
    files; reading the roster first there moved 21 suitor-model positions
    (review, 2026-12-11). It asks the gate for the hand-set layer alone."""
    import utils
    monkeypatch.setattr(utils, "position_overrides", lambda: {"Over Ridden": "PF/C"})
    monkeypatch.setattr(utils, "master_roster_pos_rows", lambda path=None: [
        ("Over Ridden", "C"), ("Roster Guy", "SF/SG")])
    shown, _ = utils.position_layers(utils.SEASONS[0])
    model, _ = utils.position_layers(utils.SEASONS[0], roster_first=False)
    assert shown.get("Roster Guy") == "SF/SG" and model.get("Roster Guy") is None
    assert shown.get("Over Ridden") == model.get("Over Ridden") == "PF/C"
    old, _ = utils.position_layers("1999-00", roster_first=False)
    assert old.get("Over Ridden") is None
    src = (ROOT / "scripts" / "build_static.py").read_text(encoding="utf-8")
    assert "_posov_model, _ = position_layers(CUR, roster_first=False)" in src
    assert "lambda n: _posov_model.get(str(n))" in src
    assert "_pos_ts = _posov_model.get(name) or _ts.resolve_position(" in src
    assert "_posov_idx.get(str(n))" not in src and "_pos_ts = _posov_idx" not in src
