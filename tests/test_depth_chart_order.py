"""The depth chart: who is listed where, and the 2026-27 games rule.

Written 2026-11-30 at Barrett's direction, after he pointed at a card reading
"Cormac Ryan / 10.4 BS (25-26) / Two-way" sitting THIRD in Milwaukee's shooting
guard column, above two men playing every night. He has not appeared in a
2026-27 game.

THE RULE: a player with no games this season is not in the rotation, so he
sorts to the end of his column whatever his pin says, on the same principle
that already applied to an injury. His pin STAYS, exactly as an OUT player's
does, so it reasserts itself the day he plays.

THE SIGNAL IS GAMES, NOT THE "(25-26)" TAG ON THE CARD, and that distinction is
load-bearing. pages/Rosters.py's score_of falls back to the prior season BEFORE
a below-floor current score, so a player with a handful of 2026-27 minutes
still prints a prior-season tag. 29 players carry that tag today and some of
them have played. Keying on the tag would bench them.

THE JS IS RUN, NOT RE-IMPLEMENTED. orderD lives in templates/rosters.html and
there is no node here, so these tests lift the real source out of the template
and execute it in JavaScriptCore through `osascript -l JavaScript`. A Python
port of a sort is a test of the port.
"""
from __future__ import annotations
import csv
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TPL = ROOT / "templates" / "rosters.html"
PINS = ROOT / "data" / "depth_order.csv"
POSOV = ROOT / "data" / "position_overrides.csv"


def _commented(path):
    with open(path, newline="", encoding="utf-8") as fh:
        yield from csv.DictReader(l for l in fh if l.strip()
                                  and not l.lstrip().startswith("#"))


# ── run the template's own ordering code ─────────────────────────────────────

def _order_js() -> str:
    """ordOf + cmpD + orderD, lifted verbatim from the template."""
    src = TPL.read_text().split("\n")
    try:
        a = next(i for i, l in enumerate(src) if "const ordOf = p =>" in l)
        b = next(i for i, l in enumerate(src) if "return out.concat(rest, unplayed, sidelined);" in l)
    except StopIteration:
        pytest.fail("could not find orderD in templates/rosters.html; if it was "
                    "renamed or the unplayed partition removed, these tests are "
                    "reading the wrong thing and must be repointed, not skipped")
    return "\n".join(src[a:b + 2])


def run_order(players: list, tmp_path) -> list:
    """Column order, as the browser would compute it. Returns the names."""
    js = (_order_js()
          + "\nvar LIST = " + json.dumps(players) + ";\n"
          + "JSON.stringify(orderD(LIST).map(function(p){return p.n;}));\n")
    fp = tmp_path / "order.js"
    fp.write_text(js)
    r = subprocess.run(["osascript", "-l", "JavaScript", str(fp)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, f"JavaScriptCore failed:\n{r.stderr[-1500:]}"
    return json.loads(r.stdout.strip())


def P(n, *, bs=None, ord=None, dord=None, iout=False, gp=None, salary=1.0):
    p = {"n": n, "barrett": bs, "ord": ord, "dord": dord, "iout": iout,
         "salary": salary}
    if gp is not None:
        p["gp_cur"] = gp
    return p


def test_the_harness_runs_the_real_file(tmp_path):
    """The control for every test below: if the extraction silently produced
    something that is not orderD, they would all pass on nothing."""
    js = _order_js()
    assert "gp_cur" in js and "unplayed" in js and "const orderD" in js
    assert run_order([P("A", ord=1), P("B", ord=9)], tmp_path) == ["B", "A"]


# ── the rule Barrett asked for ───────────────────────────────────────────────

def test_a_player_with_no_games_this_season_goes_to_the_end(tmp_path):
    """Milwaukee's SG column, as it stood: Ryan pinned third on a 2025-26 score
    with no 2026-27 games, ahead of a man who plays every night."""
    out = run_order([
        P("Tyler Herro", bs=30.3, ord=30.3, dord=1, gp=19),
        P("Cormac Ryan", bs=10.4, ord=10.4, dord=3, gp=0),
        P("Gary Trent Jr.", bs=-2.0, ord=-2.0, dord=4, gp=19),
    ], tmp_path)
    assert out == ["Tyler Herro", "Gary Trent Jr.", "Cormac Ryan"], out


def test_his_pin_is_kept_so_it_returns_when_he_plays(tmp_path):
    """The pin is not deleted, the same way an OUT player keeps his. One game
    and the column goes back to what the pin says."""
    col = lambda gp: [
        P("Tyler Herro", bs=30.3, ord=30.3, dord=1, gp=19),
        P("Cormac Ryan", bs=10.4, ord=10.4, dord=3, gp=gp),
        P("Gary Trent Jr.", bs=-2.0, ord=-2.0, dord=4, gp=19),
    ]
    assert run_order(col(0), tmp_path) == [
        "Tyler Herro", "Gary Trent Jr.", "Cormac Ryan"]
    # ONE GAME AND HE IS BACK AHEAD OF TRENT. His pin is rank 3 against Trent's
    # 4, and with nobody to fill slot 2 it collapses to second -- which is the
    # pin doing its job, not a bug. The first version of this test asserted the
    # benched order here and failed; the code was right and the expectation was
    # wrong.
    assert run_order(col(1), tmp_path) == [
        "Tyler Herro", "Cormac Ryan", "Gary Trent Jr."]


def test_the_pin_asserts_itself_once_he_plays(tmp_path):
    col = lambda gp: [
        P("Starter", ord=30.0, dord=1, gp=19),
        P("Pinned Second", ord=1.0, dord=2, gp=gp),
        P("Unpinned", ord=20.0, gp=19),
    ]
    assert run_order(col(0), tmp_path) == ["Starter", "Unpinned", "Pinned Second"]
    assert run_order(col(5), tmp_path) == ["Starter", "Pinned Second", "Unpinned"]


def test_out_still_goes_last_and_below_the_unplayed(tmp_path):
    """An injury is the stronger statement about today, so OUT sits below a
    healthy man who simply has not been used."""
    out = run_order([
        P("Played", ord=5.0, gp=19),
        P("Never Played", ord=50.0, gp=0),
        P("Injured", ord=99.0, iout=True, gp=19),
    ], tmp_path)
    assert out == ["Played", "Never Played", "Injured"], out


def test_a_man_who_is_both_appears_once(tmp_path):
    out = run_order([
        P("Played", ord=5.0, gp=19),
        P("Out And Unplayed", ord=50.0, iout=True, gp=0),
    ], tmp_path)
    assert out == ["Played", "Out And Unplayed"]
    assert len(out) == 2


# ── the failure mode that would reorder all thirty charts ────────────────────

def test_a_missing_artifact_changes_nothing(tmp_path):
    """gp_cur ABSENT means the server could not load the per-game artifact. If
    that read as "has not played", one failed file read would bench the entire
    league at once. It reads as played instead, so the page degrades to exactly
    the old order."""
    out = run_order([
        P("Top", ord=30.0, dord=1), P("Mid", ord=10.0), P("Low", ord=1.0),
    ], tmp_path)
    assert out == ["Top", "Mid", "Low"]


def test_the_template_treats_absent_as_played(tmp_path):
    js = _order_js()
    assert "p.gp_cur == null || p.gp_cur > 0" in js, (
        "the absent-means-played guard is what stops one failed artifact read "
        "reordering every depth chart in the league")


# ── the server has to emit it, and the nightly has to know ───────────────────

def test_rosters_emits_current_season_games():
    src = (ROOT / "pages" / "Rosters.py").read_text()
    assert "gp_cur" in src
    assert re.search(r"per_game_\{_CUR\.replace\('-', '_'\)\}_v\d+\.json", src), (
        "Rosters must read the COMMITTED per-game artifact; league_stats for "
        "the live season does not exist on Render")
    assert '**({"gp_cur": (gp_idx.get(name) or 0)} if gp_idx else {})' in src, (
        "the key must be OMITTED when the artifact did not load, not set to "
        "null, or the template cannot tell 'no games' from 'no data'")


def test_the_nightly_knows_about_the_new_reader():
    """A per-game literal the nightly does not know about is a reader that
    silently stops opening anything the next time the builder moves. This one
    fails quietly in particular: the loader swallows the error and every chart
    reverts to the old order without raising."""
    src = (ROOT / "scripts" / "nightly.py").read_text()
    assert "pages/Rosters.py" in src
    assert r"per_game_\{_CUR\.replace\('-', '_'\)\}_v(\d+)\.json" in src


def test_every_per_game_reader_is_on_the_same_version():
    sites = [("scripts/build_per_game.py", r'^VERSION = "v(\d+)"'),
             ("pages/Rankings.py", r"per_game_\{season_key\.replace\('-', '_'\)\}_v(\d+)\.json"),
             ("app.py", r"per_game_\{_HUB_SEASON\.replace\('-', '_'\)\}_v(\d+)\.json"),
             ("pages/Trade_Machine.py", r"per_game_\{SEASONS\[0\]\.replace\('-', '_'\)\}_v(\d+)\.json"),
             ("pages/Rosters.py", r"per_game_\{_CUR\.replace\('-', '_'\)\}_v(\d+)\.json")]
    vals = set()
    for rel, pat in sites:
        hits = re.findall(pat, (ROOT / rel).read_text(), re.M)
        assert hits, f"no per_game version literal in {rel}"
        vals |= set(hits)
    assert len(vals) == 1, f"readers disagree on the per_game version: {vals}"


# ── what Barrett actually asked for, row by row ──────────────────────────────

@pytest.fixture(scope="module")
def posov():
    return {r["player"]: r["pos"] for r in _commented(POSOV)}


@pytest.fixture(scope="module")
def pins():
    return {(r["team"], r["player"]): int(r["rank"]) for r in _commented(PINS)}


def test_the_two_guards_swap_columns(posov):
    """The FIRST position decides the column, so this is the swap itself."""
    assert posov["Mikel Brown Jr."] == "PG/SG"
    assert posov["Drake Powell"] == "SG/PG"


@pytest.mark.parametrize("team,player,rank", [
    ("BKN", "Mikel Brown Jr.", 1),      # started, and his pin followed him to PG
    ("BKN", "Egor Demin", 2),
    ("BKN", "Nolan Traore", 3),
    ("BKN", "Julius Randle", 1),        # Nets PFs, descending printed score
    ("BKN", "Danny Wolf", 2),
    ("BKN", "Noah Clowney", 3),
    ("BKN", "Grant Nelson", 4),
    ("BKN", "Joshua Jefferson", 5),
    ("CHI", "Josh Giddey", 1),          # started
    ("DET", "Isaiah Joe", 2),           # Pistons SGs, Joe passed Green
    ("DET", "Javonte Green", 3),
    ("IND", "Tyrese Haliburton", 1),    # Pacers PGs, descending printed score
    ("IND", "Quenton Jackson", 2),
    ("IND", "T.J. McConnell", 3),
    ("IND", "Braden Smith", 4),
    ("MIL", "Bogoljub Markovic", 99),   # last PF; 99 is the convention
])
def test_the_pins_are_what_was_asked_for(pins, team, player, rank):
    assert pins.get((team, player)) == rank, (
        f"{team} {player}: {pins.get((team, player))}")


def test_no_two_players_hold_the_same_slot_in_a_column(pins):
    """Two pins on the same rank is not an error the loader raises, it is two
    cards next to each other in whichever order the sort happened to leave
    them. Brown taking PG1 is exactly how that nearly happened here: Demin
    held it and had to move to 2, and Traore from 2 to 3."""
    import collections
    posov = {r["player"]: r["pos"] for r in _commented(POSOV)}
    roster = {}
    for r in _commented(ROOT / "data" / "master_roster.csv"):
        p = (r.get("player") or "").strip()
        if p:
            roster[p] = (r.get("team") or "").strip()
    seen = collections.defaultdict(list)
    for (team, player), rank in pins.items():
        if rank == 99:
            continue                      # the documented "last" convention
        pos = posov.get(player) or ""
        if not pos:
            continue                      # column comes from master_roster
        seen[(team, pos.split("/")[0], rank)].append(player)
    clashes = {k: v for k, v in seen.items() if len(v) > 1}
    assert not clashes, f"two pins on one slot: {clashes}"


def test_every_pinned_player_is_on_that_roster(pins):
    """A pin is keyed by team and name and matched against the master-roster
    spelling. A misspelling does not raise, it just never fires."""
    from utils import NameIndex
    by_team = {}
    for r in _commented(ROOT / "data" / "master_roster.csv"):
        p = (r.get("player") or "").strip()
        if p:
            by_team.setdefault((r.get("team") or "").strip(), NameIndex()).add(p, p)
    missing = [f"{t} {n}" for (t, n) in pins
               if t in by_team and by_team[t].get(n) is None]
    assert not missing, f"pinned but not on that roster: {missing}"
