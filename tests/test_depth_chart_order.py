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
# Every test below that reads utils imports it inside the test. Without this
# line they passed only when an earlier test file had put the repo on sys.path,
# so this file run alone failed 31 of them (found 2026-12-31).
sys.path.insert(0, str(ROOT))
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

REQUEST_PATH = ["pages/Rosters.py", "pages/Trade_Machine.py", "pages/Rankings.py",
                "app.py", "utils.py"]


@pytest.mark.parametrize("rel", REQUEST_PATH)
def test_no_undefined_names_on_a_request_path(rel):
    """THE TEST THAT SHOULD HAVE EXISTED FIRST, and the reason it does now.

    The gp_cur loader shipped calling normalize(), which pages/Rosters.py does
    NOT import. It raised NameError, the loader's own `except Exception`
    swallowed it, gp_cur stayed empty, and because the template reads an absent
    gp_cur as "played" the whole rule silently did nothing. It went out to
    production that way.

    The test meant to cover it asserted the SOURCE TEXT contained "gp_cur" and
    never ran the loader, so it passed on code that could not work. A broad
    except around a request path turns a NameError into silence, which is
    exactly when a static check earns its place: pyflakes named it in one line,
    at the right line number, in under a second.
    """
    import subprocess
    # sys.executable, not a hardcoded path: this file had no PY constant and
    # the first version of this very test died on "NameError: name 'PY' is not
    # defined", which is the bug it exists to catch, one level up. It failed
    # LOUDLY though, where the original was swallowed by a bare except on a
    # request path -- which is the whole difference.
    r = subprocess.run([sys.executable, "-m", "pyflakes", str(ROOT / rel)],
                       capture_output=True, text=True, timeout=120)
    if r.returncode and not r.stdout:
        pytest.fail(f"pyflakes did not run: {r.stderr[-400:]}")
    bad = [l for l in r.stdout.splitlines() if "undefined name" in l]
    assert not bad, "\n".join(bad)


def test_the_games_loader_actually_returns_rows():
    """Runs the loader's real body against the real artifact, because the
    source-text test above it could not tell working code from a NameError."""
    import json as _j
    from utils import NameIndex as _NI, SEASONS as _S
    art = ROOT / "cache" / f"per_game_{_S[0].replace('-', '_')}_v48.json"
    assert art.exists(), f"{art.name} is missing; the loader has nothing to read"
    gp = {n: int(d.get("GP") or 0)
          for n, d in (_j.loads(art.read_text()).get("values") or {}).items()}
    assert len(gp) > 300, f"only {len(gp)} rows"
    idx = _NI(gp)
    # the display spelling must resolve, which is the whole reason the loader
    # keys on it and lets NameIndex normalise rather than doing it by hand
    assert idx.get("Stephen Curry") is not None
    assert idx.get("Cormac Ryan") is None, (
        "Cormac Ryan has 2026-27 games now; the rule's example has moved on")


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
             ("pages/Rosters.py", r"per_game_\{_CUR\.replace\('-', '_'\)\}_v(\d+)\.json"),
             ("utils.py", r"per_game_\{season\.replace\('-', '_'\)\}_v(\d+)\.json")]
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


def _conditional(r) -> bool:
    return bool((r.get("when_out") or "").strip() or (r.get("when_active") or "").strip())


@pytest.fixture(scope="module")
def pins():
    """PLAIN pins only. A conditional row (when_out / when_active, since
    2026-12-21) can hold a second rank for a player who also has a plain one,
    so one dict would let it shadow the plain rank. Conditional rows have their
    own fixture and are judged through utils.depth_pins."""
    return {(r["team"], r["player"]): int(r["rank"]) for r in _commented(PINS)
            if not _conditional(r)}


@pytest.fixture(scope="module")
def cond_pins():
    return {(r["team"], r["player"]): (int(r["rank"]), (r.get("when_out") or "").strip(),
                                       (r.get("when_active") or "").strip())
            for r in _commented(PINS) if _conditional(r)}


def test_the_two_guards_swap_columns(posov):
    """The FIRST position decides the column, so this is the swap itself."""
    assert posov["Mikel Brown Jr."] == "PG/SG"
    assert posov["Drake Powell"] == "SG/PG"


@pytest.mark.parametrize("team,player,rank", [
    ("BKN", "Mikel Brown Jr.", 1),      # started, and his pin followed him to PG
    ("BKN", "Egor Demin", 2),
    ("BKN", "Nolan Traore", 3),
    ("BKN", "Julius Randle", 1),        # Nets PFs, descending printed score
    # ("BKN", "Danny Wolf", 2): removed 2026-12-27, he plays SF now, and the
    # two behind him closed up so the 11-30 order still holds
    ("BKN", "Noah Clowney", 2),
    ("BKN", "Grant Nelson", 3),
    # ("BKN", "Joshua Jefferson", 5): removed 2026-12-21, he plays C now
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
    held it and had to move to 2, and Traore from 2 to 3.

    A player with no position_overrides row takes his column from
    master_roster, and he is checked too. Until 2026-12-27 he was skipped,
    which made "start Yves Missi" uncheckable: Missi and Derik Queen both
    have master positions only, so leaving Queen at C1 beside Missi's new C1
    would have passed."""
    import collections
    posov = {r["player"]: r["pos"] for r in _commented(POSOV)}
    roster_pos = {}
    for r in _commented(ROOT / "data" / "master_roster.csv"):
        p = (r.get("player") or "").strip()
        if p:
            roster_pos[p] = (r.get("pos") or "").strip()
    seen = collections.defaultdict(list)
    for (team, player), rank in pins.items():
        if rank == 99:
            continue                      # the documented "last" convention
        pos = posov.get(player) or roster_pos.get(player) or ""
        assert pos, f"{team} {player}: pinned, but no position anywhere"
        seen[(team, pos.split("/")[0], rank)].append(player)
    clashes = {k: v for k, v in seen.items() if len(v) > 1}
    assert not clashes, f"two pins on one slot: {clashes}"


# ── the 2026-11-30 second batch ──────────────────────────────────────────────

@pytest.mark.parametrize("player,pos", [
    ("Damian Lillard", "SG/PG"), ("Sidy Cissoko", "SF/SG"),
    ("Ryan Dunn", "PF/SF"), ("Jordan Goodwin", "SF/SG"),
    ("Derrick Jones Jr.", "SF/PF"), ("Ajay Mitchell", "SG/PG"),
    ("Nique Clifford", "SF/SG"), ("Brandon Ingram", "SG/SF"),
    ("Kobe Sanders", "SF/SG"), ("Max Strus", "PF/SF"),
    ("Jake LaRavia", "PF/SF"), ("Ziaire Williams", "SF/PF"),
])
def test_the_second_batch_positions(posov, player, pos):
    assert posov.get(player) == pos, f"{player}: {posov.get(player)}"


@pytest.mark.parametrize("player,normal,alt", [
    ("Franz Wagner", "SF/PF", "PF/SF"),
    ("Desmond Bane", "SG/SF", "SF/SG"),
    ("Anthony Black", "PG/SG", "SG/PG"),
])
def test_the_orlando_swaps_are_conditional_on_paolo(player, normal, alt):
    """Barrett asked for these only "when Paolo is out", so they are
    alt_pos + alt_when_out rows, resolved against the injury feed, and they
    revert by themselves the day he is back. A flat position change would have
    been wrong the moment he returned and nothing would have said so."""
    row = next(r for r in _commented(POSOV) if r["player"] == player)
    assert row["pos"] == normal
    assert row["alt_pos"] == alt
    assert row["alt_when_out"] == "Paolo Banchero"


def test_the_conditional_rows_actually_resolve():
    """The mechanism, not just the spelling: utils resolves alt_when_out
    through the injury feed by NameIndex, and a name it cannot find silently
    leaves the normal position in place."""
    from utils import position_overrides
    ov = position_overrides()
    for player in ("Franz Wagner", "Desmond Bane", "Anthony Black"):
        assert player in ov, f"{player} did not survive the loader"


@pytest.mark.parametrize("team,player,rank,why", [
    ("ORL", "Jalen Suggs", 1, "force start"),
    ("OKC", "Micah Peavy", 1, "force start"),
    ("LAC", "Brandon Ingram", 1, "force start"),
    ("PHX", "Oso Ighodaro", 1, "force start"),
    ("UTA", "Jaxson Hayes", 2, "asked for C2 specifically"),
    # the incumbents each had to move down, or two pins would share one slot
    # (Kris Dunn LAC SG2 was one until LAC traded him to DEN on 2026-12-16; see
    # test_a_pin_leaves_with_the_player)
    ("PHX", "Khaman Maluach", 2, "was C1 before Ighodaro"),
    ("LAL", "Ziaire Williams", 2, "moved to SF where Thybulle is already 1"),
    # 2026-12-01
    ("OKC", "Ajay Mitchell", 1, "force start at SG"),
    ("OKC", "Jared McCain", 2, "was SG1 before Mitchell"),
    ("OKC", "Cason Wallace", 3, "moved down one; he is OUT so it asserts on his return"),
])
def test_the_second_batch_pins(pins, team, player, rank, why):
    assert pins.get((team, player)) == rank, (
        f"{team} {player} ({why}): {pins.get((team, player))}")


@pytest.mark.parametrize("team,col,order", [
    # descending PRINTED Barrett Score, read off the live render 2026-11-30
    ("CHA", "PF", ["Naz Reid", "Grant Williams", "Tidjane Salaun", "Hannes Steinbach"]),
    ("MIA", "PG", ["Davion Mitchell", "Ryan Conwell", "Dru Smith", "Tre Donaldson"]),
    # Mason Plumlee was C4 until SAC waived him 2026-12-07; his pin went with him
    ("SAC", "C", ["Domantas Sabonis", "Maxime Raynaud", "Dylan Cardwell"]),
    ("GSW", "PG", ["Stephen Curry", "De'Anthony Melton", "Brandon Williams", "L.J. Cryer"]),
    ("PHX", "PF", ["Miles Bridges", "Ryan Dunn", "Drew Timme", "Koa Peat", "Rasheer Fleming"]),
    ("MEM", "PF", ["Cameron Boozer", "Taylor Hendricks", "G.G. Jackson",
                   "Olivier-Maxence Prosper"]),
])
def test_a_resorted_column_is_pinned_in_order(pins, team, col, order):
    got = [pins.get((team, n)) for n in order]
    assert got == list(range(1, len(order) + 1)), f"{team} {col}: {dict(zip(order, got))}"


@pytest.mark.parametrize("team,player,gone", [
    ("LAC", "Kris Dunn", "traded to DEN 2026-12-16"),
    ("SAC", "Mason Plumlee", "waived 2026-12-07"),
])
def test_a_pin_leaves_with_the_player(pins, team, player, gone):
    """A pin is removed in the round that moves the player, as Orlando
    Robinson's CHI C3 was on 2026-11-28. One left behind after a WAIVER is
    invisible to test_every_pinned_player_is_on_that_roster, because a waived
    player keeps a free_agent row under the team that cut him (Plumlee, SAC);
    one left behind after a trade fails there too (Dunn has no LAC row), and
    is listed here so the two removals read together."""
    assert (team, player) not in pins, f"{team} {player} is still pinned ({gone})"


def test_the_suns_resort_overwrote_the_force_last(pins):
    """Drew Timme was pinned 99, force LAST, on 2026-10-24. A resort is an
    instruction about the whole column, and this file has overwritten force
    orders that way before. He has no 2026-27 games, so orderD still puts him
    last today; rank 3 is what he gets when he plays."""
    assert pins.get(("PHX", "Drew Timme")) == 3


def test_no_force_start_was_silently_revoked(pins):
    """Every resort this round was checked against the force starts already in
    the column. Two were overwritten ON PURPOSE and are named in the file;
    these are the ones that had to SURVIVE."""
    assert pins.get(("MIA", "Klay Thompson")) == 1
    assert pins.get(("SAC", "Darius Acuff Jr.")) == 1
    assert pins.get(("MEM", "Cameron Boozer")) == 1
    assert pins.get(("LAL", "Matisse Thybulle")) == 1


def test_the_cissoko_pin_is_gone(pins, posov, tmp_path):
    """DROPPED 2026-12-01 at Barrett's direction, and the reason is the one
    case where "a pin follows the player, not the column" gets it wrong on its
    own. His force start was set on 11-23 at SHOOTING guard, where a weak
    column made him its best man; moving him to SF on 11-30 carried that start
    into a column he does not lead, putting him above Deni Avdija at 38.2
    against his 12.0.

    The position change STAYS. Only the pin went. On 2026-12-21 Barrett asked
    for a CONDITIONAL start instead, SG1 only while Damian Lillard is out (the
    West batch below); `pins` reads plain rows, so this still holds."""
    assert posov.get("Sidy Cissoko") == "SF/SG"
    assert pins.get(("POR", "Sidy Cissoko")) is None
    assert not [k for k in pins if k[0] == "POR"], (
        "POR has a PLAIN pin again; only the Lillard-out row is meant to be there")
    # and automatic order really does put Avdija first
    out = run_order([
        P("Deni Avdija", bs=38.2, ord=38.2, gp=19),
        P("Sidy Cissoko", bs=12.0, ord=5.3, gp=19),
        P("Chris Youngblood", bs=2.8, ord=1.4, iout=True, gp=19),
    ], tmp_path)
    assert out == ["Deni Avdija", "Sidy Cissoko", "Chris Youngblood"], out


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


# ── the 2026-12-10 batch ─────────────────────────────────────────────────────

@pytest.mark.parametrize("team,player,rank,said", [
    ("BOS", "Neemias Queta", 1, "Queta over Mitch"),
    ("BOS", "Mitchell Robinson", 2, "Queta over Mitch: his 10/24 force start moves down"),
    ("NYK", "Josh Hart", 1, "Hart over Shamet"),
    ("MIL", "Ousmane Dieng", 3, "Dieng above Nance"),
    ("LAL", "Jake LaRavia", 1, "start Jake over Mamu"),
    ("MEM", "Zach Edey", 1, "EDEY OVER STEWART"),
    # ("NOP", "Saddiq Bey", 2, "Bey over Mathurin"): superseded 2026-12-21 by the
    # resort of every NOP column, which pins him SF2 again on printed score
    # (test_the_reset_columns_are_resorted)
])
def test_the_december_10_pins(pins, team, player, rank, said):
    assert pins.get((team, player)) == rank, (
        f"{team} {player} ({said}): {pins.get((team, player))}")


def test_the_men_they_pass_stay_unpinned(pins):
    """Each instruction was "X over Y". Y fills in behind X on score, so no pin
    freezes a player nobody asked about."""
    for key in (("NYK", "Landry Shamet"), ("MIL", "Pete Nance"),
                ("LAL", "Sandro Mamukelashvili"), ("MEM", "Isaiah Stewart"),
                ("NOP", "Trey Murphy III")):
        assert key not in pins, key
    # Bennedict Mathurin left this list on 2026-12-21: Barrett asked for every NOP
    # column to be resorted, which pins the whole column, him included


# Each column as the live render showed it on 2026-12-10 BEFORE this batch:
# `ord` values chosen to reproduce that order (the sort key is not the printed
# score, which is why Mamukelashvili led LaRavia at 10.9 against 11.3), the
# pins read from the REAL file. The page's own orderD must give Barrett's order.
DEC10 = [
    ("BOS", [("Mitchell Robinson", 7.4), ("Neemias Queta", 17.5), ("Luka Garza", 3.8),
             ("Amari Williams", 1.1)],
     ["Neemias Queta", "Mitchell Robinson", "Luka Garza", "Amari Williams"]),
    ("NYK", [("Landry Shamet", 15.3), ("Josh Hart", 14.4), ("Pacome Dadiet", 0.8),
             ("Tyler Nickel", -0.8)],
     ["Josh Hart", "Landry Shamet", "Pacome Dadiet", "Tyler Nickel"]),
    ("MIL", [("Kyle Kuzma", 13.8), ("Nate Ament", 1.8), ("Pete Nance", 3.9),
             ("Ousmane Dieng", 6.4), ("Bogoljub Markovic", -0.3)],
     ["Kyle Kuzma", "Nate Ament", "Ousmane Dieng", "Pete Nance", "Bogoljub Markovic"]),
    ("LAL", [("Sandro Mamukelashvili", 12.0), ("Jake LaRavia", 9.0), ("Adou Thiero", 1.2),
             ("Arthur Kaluma", None)],
     ["Jake LaRavia", "Sandro Mamukelashvili", "Adou Thiero", "Arthur Kaluma"]),
    ("MEM", [("Isaiah Stewart", 12.0), ("Zach Edey", 9.0), ("Quinten Post", -0.3)],
     ["Zach Edey", "Isaiah Stewart", "Quinten Post"]),
    # NOP SF left this list on 2026-12-21: "reset all Pelicans" made it automatic
]


@pytest.mark.parametrize("team,col,want", DEC10, ids=[c[0] for c in DEC10])
def test_the_december_10_columns_come_out_as_asked(pins, tmp_path, team, col, want):
    players = [P(n, bs=o, ord=o, dord=pins.get((team, n)), gp=10) for n, o in col]
    assert run_order(players, tmp_path) == want


def test_barlow_plays_small_forward_while_jaylen_brown_is_out():
    """"when Jaylen Brown is injured make Barlow a SF/PF": conditional on the
    injury feed, so it reverts the day Brown is back."""
    row = {r["player"]: r for r in _commented(POSOV)}["Dominick Barlow"]
    assert (row["pos"], row["alt_pos"], row["alt_when_out"]) == (
        "PF/C", "SF/PF", "Jaylen Brown")
    from utils import position_overrides
    assert "Dominick Barlow" in position_overrides(), "the row did not survive the loader"


def test_keegan_murray_shows_this_season():
    """"why does Keegan Murray's stats only show for 24-25": a 2024-25 season
    override written when he had 23 games in 2025-26. It is gone, so his card
    shows the current season like everyone else's."""
    rows = list(_commented(ROOT / "data" / "score_season_override.csv"))
    assert not [r for r in rows if (r.get("player") or "").strip() == "Keegan Murray"]


# ── the 2026-12-21 West batch ────────────────────────────────────────────────

@pytest.mark.parametrize("player,pos", [
    ("Kris Dunn", "PG/SG"), ("Julian Strawther", "SG/SF"), ("Ace Bailey", "SG/SF"),
    ("Devin Booker", "SG/PG"), ("Dejounte Murray", "PG/SG"), ("Kris Murray", "PF/SF"),
])
def test_the_west_batch_positions(posov, player, pos):
    assert posov.get(player) == pos, (player, posov.get(player))


@pytest.mark.parametrize("player,row", [
    # "if Lillard is out move Sidy Cissoko to SG/SF"
    ("Sidy Cissoko", ("SF/SG", "SG/SF", "Damian Lillard")),
    # Draymond Green's row ("when Steph Curry is active make Draymond Green a
    # C/PF") left with him in the Anthony Davis trade, 2026-12-31: see
    # test_draymonds_curry_rows_left_gsw_with_him
])
def test_the_west_batch_conditional_positions(player, row):
    r = {x["player"]: x for x in _commented(POSOV)}[player]
    assert (r["pos"], r["alt_pos"], r["alt_when_out"]) == row


@pytest.mark.parametrize("team,player,rank,said", [
    ("DEN", "Cameron Johnson", 1, "start Cam Johnson"),
    ("OKC", "Isaiah Hartenstein", 1, "start Isaiah Hartenstein"),
    ("PHX", "Dejounte Murray", 1, "Dejounte Murray a PG/SG and start him"),
    ("MEM", "Ty Jerome", 1, "unchanged: his force start of 2026-10-20"),
    ("MEM", "Scotty Pippen Jr.", 2, "unchanged plain row, behind Jerome"),
    ("UTA", "Jaren Jackson Jr.", 1, "UTA PF closes up behind Ace Bailey's move"),
    ("UTA", "Brice Sensabaugh", 2, "UTA PF closes up"),
    ("UTA", "Kyle Filipowski", 3, "UTA PF closes up"),
    ("UTA", "Darryn Peterson", 1, "the SG1 pin Bailey's would have collided with"),
])
def test_the_west_batch_pins(pins, team, player, rank, said):
    assert pins.get((team, player)) == rank, (
        f"{team} {player} ({said}): {pins.get((team, player))}")


def test_the_west_batch_removals(pins, cond_pins):
    """Ace Bailey's PF1 pin, which would have followed him to SG and shared slot
    1 with Darryn Peterson's. ("reset Clippers PGs" and "reset all Pelicans" were
    first read as clearing pins; Barrett meant RESORT, which pins them in full:
    test_the_reset_columns_are_resorted.)"""
    assert ("UTA", "Ace Bailey") not in pins
    assert not [k for k in cond_pins if k[0] == "NOP"], "NOP has no conditional pin"


# "when i say reset i mean resort" (Barrett, 2026-12-21): every column he said to
# reset, pinned in full in descending PRINTED Barrett Score as read off the live
# render that night, the 11-23 convention.
# The Pelicans columns as revised 2026-12-27: AJ Johnson moved SG -> PG and Karlo
# Matkovic PF -> C, each pin moving with him, and Yves Missi starts at C (the
# 12-21 order was Queen, Missi, Jordan). See test_the_1227_pelicans_columns.
RESORTED_1221 = [
    ("LAC", "PG", ["Darius Garland", "Keaton Wagler", "Jalen Pickett"]),
    ("NOP", "PG", ["Jeremiah Fears", "AJ Johnson"]),
    ("NOP", "SG", ["Jalen Green", "Bryce McGowens", "Herb Jones", "Terance Mann",
                   "Jaron Pierre Jr."]),
    ("NOP", "SF", ["Michael Porter Jr.", "Saddiq Bey", "Bennedict Mathurin"]),
    ("NOP", "PF", ["Zion Williamson", "Trendon Watford", "Julian Reese", "Malik Dia"]),
    ("NOP", "C", ["Yves Missi", "Derik Queen", "Karlo Matkovic", "DeAndre Jordan"]),
    ("BOS", "PG", ["Derrick White", "Payton Pritchard", "Mike Conley", "Devin Carter"]),
]


@pytest.mark.parametrize("team,col,order", RESORTED_1221,
                         ids=[f"{t}-{c}" for t, c, _ in RESORTED_1221])
def test_the_reset_columns_are_resorted(pins, team, col, order):
    got = [pins.get((team, n)) for n in order]
    assert got == list(range(1, len(order) + 1)), f"{team} {col}: {dict(zip(order, got))}"


def test_every_pelicans_player_is_pinned(pins):
    """"reset all Pelicans" means the whole team, so nobody on a NOP standard or
    two-way deal is left to the automatic order."""
    rostered = [r["player"] for r in _commented(ROOT / "data" / "master_roster.csv")
                if r["team"] == "NOP" and r["kind"] in ("standard", "two_way")]
    assert rostered, "no NOP rows read"
    assert not [n for n in rostered if ("NOP", n) not in pins], (
        [n for n in rostered if ("NOP", n) not in pins])


def test_the_resorted_columns_render_in_printed_score_order(pins, tmp_path):
    """The point of a resort: `ord` (the sort key) had put Julian Reese (0.1)
    second at NOP PF and Devin Carter (-0.2) above Mike Conley (10.2) at BOS PG.
    The ord values below are the ones that produced those orders. (Karlo
    Matkovic was in this PF column until he moved to C on 2026-12-27.)"""
    pf = [P("Zion Williamson", ord=34.8, dord=pins.get(("NOP", "Zion Williamson")), gp=20),
          P("Julian Reese", ord=9.0, dord=pins.get(("NOP", "Julian Reese")), gp=20),
          P("Trendon Watford", ord=8.3, dord=pins.get(("NOP", "Trendon Watford")), gp=20),
          P("Malik Dia", ord=-2.0, dord=pins.get(("NOP", "Malik Dia")), gp=20)]
    assert run_order(pf, tmp_path) == [
        "Zion Williamson", "Trendon Watford", "Julian Reese", "Malik Dia"]
    pg = [P("Derrick White", ord=22.0, dord=pins.get(("BOS", "Derrick White")), gp=25),
          P("Payton Pritchard", ord=15.8, dord=pins.get(("BOS", "Payton Pritchard")), gp=25),
          P("Devin Carter", ord=3.0, dord=pins.get(("BOS", "Devin Carter")), gp=10),
          P("Mike Conley", ord=1.0, dord=pins.get(("BOS", "Mike Conley")), gp=15)]
    assert run_order(pg, tmp_path) == [
        "Derrick White", "Payton Pritchard", "Mike Conley", "Devin Carter"]


@pytest.mark.parametrize("team,player,want", [
    ("POR", "Sidy Cissoko", (1, "Damian Lillard", "")),
    ("MEM", "Scotty Pippen Jr.", (1, "Ty Jerome", "")),
])
def test_the_west_batch_conditional_pins(cond_pins, team, player, want):
    assert cond_pins.get((team, player)) == want


def _real_pins(out_names):
    """utils.depth_pins over the REAL file, with who is OUT planted rather than
    read from the injury feed, which would make these assertions change with
    the news."""
    from utils import depth_pins
    return depth_pins(list(_commented(PINS)), lambda n: n in out_names)


def _rank_of(out_names, team, player):
    from utils import NameIndex
    hit = (_real_pins(out_names).get(team) or NameIndex()).get(player)
    return hit[0] if hit else None


@pytest.mark.parametrize("out,team,player,rank", [
    (set(), "MEM", "Scotty Pippen Jr.", 2),
    ({"Ty Jerome"}, "MEM", "Scotty Pippen Jr.", 1),
    (set(), "POR", "Sidy Cissoko", None),
    ({"Damian Lillard"}, "POR", "Sidy Cissoko", 1),
    ({"Stephen Curry", "Ty Jerome", "Damian Lillard"}, "DEN", "Cameron Johnson", 1),
])
def test_a_conditional_pin_follows_its_teammate(out, team, player, rank):
    assert _rank_of(out, team, player) == rank, (team, player, sorted(out))


def test_a_row_naming_both_conditions_is_skipped():
    from utils import depth_pins
    row = {"team": "AAA", "player": "X", "rank": "1", "note": "",
           "when_out": "Y", "when_active": "Z"}
    assert depth_pins([row], lambda n: True) == {}
    assert depth_pins([row], lambda n: False) == {}


def test_the_page_reads_its_pins_through_depth_pins():
    src = (ROOT / "pages" / "Rosters.py").read_text(encoding="utf-8")
    assert "_pin = depth_pins(" in src, (
        "pages/Rosters.py reads depth_order.csv without its conditions again")


def _mem_pg(out_names):
    from utils import NameIndex
    pins = _real_pins(out_names).get("MEM") or NameIndex()

    def d(n):
        hit = pins.get(n)
        return hit[0] if hit else None
    return [P("Ty Jerome", bs=24.6, ord=24.6, dord=d("Ty Jerome"),
              iout="Ty Jerome" in out_names, gp=20),
            P("Javon Small", bs=10.6, ord=10.6, dord=d("Javon Small"), gp=20),
            P("Scotty Pippen Jr.", bs=5.3, ord=5.3, dord=d("Scotty Pippen Jr."), gp=20)]


def test_pippen_starts_only_while_jerome_is_out(tmp_path):
    """"start Scotty Pippen Jr. when Ty Jerome is out", through the page's own
    orderD and the real file's rows."""
    assert run_order(_mem_pg(set()), tmp_path) == [
        "Ty Jerome", "Scotty Pippen Jr.", "Javon Small"]
    assert run_order(_mem_pg({"Ty Jerome"}), tmp_path) == [
        "Scotty Pippen Jr.", "Javon Small", "Ty Jerome"]
    # why a plain row could not say it: Jerome's pin is set aside while he is
    # out, and a plain PG2 leaves slot 1 to the best unpinned guard
    plain = [P("Ty Jerome", ord=24.6, dord=1, iout=True, gp=20),
             P("Javon Small", ord=10.6, gp=20),
             P("Scotty Pippen Jr.", ord=5.3, dord=2, gp=20)]
    assert run_order(plain, tmp_path) == ["Javon Small", "Scotty Pippen Jr.", "Ty Jerome"]


def test_cissoko_starts_over_holiday_while_lillard_is_out(tmp_path):
    from utils import NameIndex
    pins = _real_pins({"Damian Lillard"}).get("POR") or NameIndex()
    hit = pins.get("Sidy Cissoko")
    col = [P("Jrue Holiday", ord=20.5, gp=20),
           P("Sidy Cissoko", ord=11.3, dord=hit[0] if hit else None, gp=20),
           P("John Tonje", ord=-1.1, gp=5),
           P("Damian Lillard", ord=24.5, iout=True, gp=10)]
    assert run_order(col, tmp_path) == [
        "Sidy Cissoko", "Jrue Holiday", "John Tonje", "Damian Lillard"]


def test_draymonds_curry_rows_left_gsw_with_him(posov, pins, cond_pins):
    """The Anthony Davis trade (agreed 2026-12-29, entered 2026-12-31 before
    it is official, at Barrett's request) sends Draymond Green to WAS. His position row (C/PF, PF/C while Curry is
    out) and his start at C while Curry is active were Barrett's GSW directions,
    keyed to Curry, so both left with him; at WAS he reads his roster PF/C."""
    assert "Draymond Green" not in posov
    assert not [k for k in list(pins) + list(cond_pins) if k[1] == "Draymond Green"]


def test_after_the_davis_trade_gsw_centers_go_by_score(tmp_path):
    """With Green's conditional start gone, Golden State's centres carry no pin
    and order by score (r74 board: Bassey 13.19, Horford 3.87)."""
    from utils import NameIndex
    pins = _real_pins(set()).get("GSW") or NameIndex()
    assert pins.get("Charles Bassey") is None and pins.get("Al Horford") is None
    col = [P("Al Horford", ord=3.87, gp=29), P("Charles Bassey", ord=13.19, gp=32)]
    assert run_order(col, tmp_path) == ["Charles Bassey", "Al Horford"]


@pytest.mark.parametrize("out,rank", [(set(), 1), ({"Planted Star"}, None),
                                      ({"Someone Else"}, 1)])
def test_a_when_active_pin_holds_only_while_its_teammate_plays(out, rank):
    """The file's only when_active row (Green's) left with him in the Davis
    trade, so the rule is driven both ways on a planted row: pinned while the
    named teammate plays, no pin while he is OUT, and nobody else's absence
    matters."""
    from utils import NameIndex, depth_pins
    row = {"team": "AAA", "player": "Planted Big", "rank": "1", "note": "",
           "when_out": "", "when_active": "Planted Star"}
    hit = (depth_pins([row], lambda n: n in out).get("AAA") or NameIndex()).get("Planted Big")
    assert (hit[0] if hit else None) == rank


# ── the 2026-12-21 East batch ────────────────────────────────────────────────

def test_jefferson_plays_center_and_his_pf_pin_is_gone(posov, pins):
    assert posov.get("Joshua Jefferson") == "C/PF"
    assert ("BKN", "Joshua Jefferson") not in pins


@pytest.mark.parametrize("player,row", [
    ("Immanuel Quickley", ("PG/SG", "SG/PG", "Scottie Barnes; Kawhi Leonard")),
    ("RJ Barrett", ("SG/SF", "SF/SG", "Scottie Barnes; Kawhi Leonard")),
    ("Andrew Nembhard", ("SG/PG", "PG/SG", "Tyrese Haliburton")),
    ("Aaron Nesmith", ("SF/SG", "SG/SF", "Tyrese Haliburton")),
    ("Tristan Da Silva", ("SF/PF", "PF/SF", "Franz Wagner; Paolo Banchero")),
])
def test_the_east_batch_conditional_positions(player, row):
    r = {x["player"]: x for x in _commented(POSOV)}[player]
    assert (r["pos"], r["alt_pos"], r["alt_when_out"]) == row


@pytest.mark.parametrize("dep,out,holds", [
    # "while scottie and kawhi are out": BOTH, so one of them is not enough
    ("Scottie Barnes; Kawhi Leonard", {"Scottie Barnes", "Kawhi Leonard"}, True),
    ("Scottie Barnes; Kawhi Leonard", {"Kawhi Leonard"}, False),
    ("Scottie Barnes; Kawhi Leonard", {"Scottie Barnes"}, False),
    ("Scottie Barnes; Kawhi Leonard", set(), False),
    ("Tyrese Haliburton", {"Tyrese Haliburton"}, True),
    ("Tyrese Haliburton", set(), False),
    (" ; ", {"anyone"}, False),
    ("", set(), False),
])
def test_a_two_player_condition_needs_every_name_out(dep, out, holds):
    from utils import alt_condition_holds
    assert alt_condition_holds(dep, lambda n: n in out) is holds


def test_the_position_loader_uses_that_rule():
    src = (ROOT / "utils.py").read_text(encoding="utf-8")
    body = src.split("def position_overrides(", 1)[1].split("\ndef ", 1)[0]
    assert "alt_condition_holds(" in body, (
        "utils.position_overrides reads alt_when_out as one name again")


@pytest.mark.parametrize("team,player,want", [
    ("BKN", "Egor Demin", (1, "Mikel Brown Jr.", "")),
    ("IND", "T.J. McConnell", (2, "Quenton Jackson", "")),
])
def test_the_east_batch_conditional_pins(cond_pins, team, player, want):
    assert cond_pins.get((team, player)) == want


@pytest.mark.parametrize("team,player,rank", [
    ("BKN", "Mikel Brown Jr.", 1), ("BKN", "Egor Demin", 2),
    ("IND", "Tyrese Haliburton", 1), ("IND", "Quenton Jackson", 2),
    ("IND", "T.J. McConnell", 3), ("IND", "Aaron Nesmith", 1),
])
def test_the_east_batch_leaves_the_plain_pins(pins, team, player, rank):
    assert pins.get((team, player)) == rank


def test_the_men_they_pass_get_no_pin(pins, cond_pins):
    """"Demin over Poole" and "McConnell above Blake": as on 2026-12-10, the
    man passed fills in on score, so nobody is frozen who was not asked about."""
    for key in (("BKN", "Jordan Poole"), ("IND", "Blake Wesley")):
        assert key not in pins and key not in cond_pins, key


def _dord(out_names, team):
    from utils import NameIndex
    pins = _real_pins(out_names).get(team) or NameIndex()

    def d(n):
        hit = pins.get(n)
        return hit[0] if hit else None
    return d


def test_demin_starts_over_poole_while_brown_is_out(tmp_path):
    def col(out):
        d = _dord(out, "BKN")
        return [P("Jordan Poole", ord=14.4, dord=d("Jordan Poole"), gp=20),
                P("Egor Demin", ord=10.6, dord=d("Egor Demin"), gp=20),
                P("Mikel Brown Jr.", ord=14.8, dord=d("Mikel Brown Jr."),
                  iout="Mikel Brown Jr." in out, gp=20),
                P("Nolan Traore", ord=13.2, dord=d("Nolan Traore"),
                  iout="Nolan Traore" in out, gp=20)]
    both_out = {"Mikel Brown Jr.", "Nolan Traore"}
    assert run_order(col(both_out), tmp_path) == [
        "Egor Demin", "Jordan Poole", "Mikel Brown Jr.", "Nolan Traore"]
    assert run_order(col({"Nolan Traore"}), tmp_path) == [
        "Mikel Brown Jr.", "Egor Demin", "Jordan Poole", "Nolan Traore"]


@pytest.mark.parametrize("out,want", [
    # Haliburton, Jackson and Smith out (2026-12-21), McConnell back: Nembhard
    # plays PG on the Haliburton conditional and starts there on score
    ({"Tyrese Haliburton", "Quenton Jackson", "Braden Smith"},
     ["Andrew Nembhard", "T.J. McConnell", "Blake Wesley",
      "Tyrese Haliburton", "Quenton Jackson", "Braden Smith"]),
    # Haliburton back, Jackson still out
    ({"Quenton Jackson"},
     ["Tyrese Haliburton", "T.J. McConnell", "Blake Wesley", "Braden Smith",
      "Quenton Jackson"]),
    # everyone healthy
    (set(),
     ["Tyrese Haliburton", "Quenton Jackson", "T.J. McConnell", "Braden Smith",
      "Blake Wesley"]),
])
def test_mcconnell_stays_above_wesley(tmp_path, out, want):
    d = _dord(out, "IND")
    col = [P("Tyrese Haliburton", ord=23.3, dord=d("Tyrese Haliburton"),
             iout="Tyrese Haliburton" in out, gp=10),
           P("Quenton Jackson", ord=13.5, dord=d("Quenton Jackson"),
             iout="Quenton Jackson" in out, gp=10),
           P("T.J. McConnell", ord=10.2, dord=d("T.J. McConnell"), gp=20),
           P("Braden Smith", ord=3.7, dord=d("Braden Smith"),
             iout="Braden Smith" in out, gp=10),
           P("Blake Wesley", ord=-4.3, dord=d("Blake Wesley"), gp=2)]
    if "Tyrese Haliburton" in out:
        col.append(P("Andrew Nembhard", ord=19.8, dord=d("Andrew Nembhard"), gp=25))
    got = run_order(col, tmp_path)
    assert got == want, got


# ── the 2026-12-27 batch ─────────────────────────────────────────────────────
# Barrett: "Aaron Wiggins SG/SF, Corey Kispert SF/SG, Trey Murphy SG/SF, Danny
# Wolf SF/SG, Jaden Bradley a PG/SG, resort Bulls SFs, Jalen Sawson SF/PF, resort
# Wizards PFs and Nuggets PGs and Timberwolves Cs, start Yves Missi, AJ Johnson a
# PG/SG, Karlo Matkovic a C/PF, Carter Bryant a SF/PF, when De'Arron Fox is out
# Steph Castle a PG/SG and Dylan Harper a SG/PG and Julian Champgnie a PF/SF and
# Devin Vassell a SF/PF". The roster spells Slawson, De'Aaron, Stephon and
# Champagnie, and those are the spellings in both files.

FOX = "De'Aaron Fox"


@pytest.mark.parametrize("player,pos", [
    ("Aaron Wiggins", "SG/SF"), ("Corey Kispert", "SF/SG"), ("Trey Murphy III", "SG/SF"),
    ("Danny Wolf", "SF/SG"), ("Jaden Bradley", "PG/SG"), ("Jalen Slawson", "SF/PF"),
    ("AJ Johnson", "PG/SG"), ("Karlo Matkovic", "C/PF"), ("Carter Bryant", "SF/PF"),
])
def test_the_1227_positions(posov, player, pos):
    assert posov.get(player) == pos, (player, posov.get(player))


@pytest.mark.parametrize("player,row", [
    ("Stephon Castle", ("SG/PG", "PG/SG", FOX)),
    ("Dylan Harper", ("SF/SG", "SG/PG", FOX)),
    ("Julian Champagnie", ("SF/PF", "PF/SF", FOX)),
    ("Devin Vassell", ("PF/SF", "SF/PF", FOX)),
    # his base moved; the 2026-11-23 swap on Harper's absence was not touched
    ("Carter Bryant", ("SF/PF", "SG/SF", "Dylan Harper")),
])
def test_the_1227_conditional_positions(player, row):
    r = {x["player"]: x for x in _commented(POSOV)}[player]
    assert (r["pos"], r["alt_pos"], r["alt_when_out"]) == row


RESORTED_1227 = [
    ("CHI", "SF", ["Matas Buzelis", "Isaac Okoro", "Leonard Miller", "Dailyn Swain"]),
    ("DEN", "PG", ["Jamal Murray", "Kris Dunn", "Ryan Nembhard", "Tyus Jones"]),
    ("MIN", "C", ["Rudy Gobert", "Joan Beringer", "Johni Broome", "Rocco Zikarsky"]),
]


@pytest.mark.parametrize("team,col,order", RESORTED_1227,
                         ids=[f"{t}-{c}" for t, c, _ in RESORTED_1227])
def test_the_1227_resorts_are_pinned_in_printed_score_order(pins, team, col, order):
    """Descending PRINTED Barrett Score as read off the live render on
    2026-12-27, every player in the column pinned (the 11-23 convention)."""
    got = [pins.get((team, n)) for n in order]
    assert got == list(range(1, len(order) + 1)), f"{team} {col}: {dict(zip(order, got))}"


def test_the_1227_resorts_render_in_printed_score_order(pins, tmp_path):
    """Why each column needed it, with the ord values of 2026-12-27: Will Riley
    (4.6) sat last at WAS PF behind Middleton (0.8) and Gill (-0.3); Tyus
    Jones (-2.5) held DEN PG2 on a force order from 2026-10-20; Zikarsky
    (-1.0) sat above Broome (-0.2) at MIN C; and at CHI SF the 11-23 pins held
    Okoro, Miller and Swain above Buzelis (21.3), who had none. WAS PF lost
    its PF1 (Davis) in the Davis trade on 2026-12-31: see
    test_after_the_davis_trade_was_pf_keeps_its_pins_and_green_fills_slot_one."""
    def d(team, n):
        return pins.get((team, n))
    den = [P("Jamal Murray", ord=42.6, dord=d("DEN", "Jamal Murray"), gp=28),
           P("Tyus Jones", ord=1.6, dord=d("DEN", "Tyus Jones"), gp=21),
           P("Kris Dunn", ord=15.9, dord=d("DEN", "Kris Dunn"), gp=29),
           P("Ryan Nembhard", ord=6.8, dord=d("DEN", "Ryan Nembhard"), gp=14)]
    assert run_order(den, tmp_path) == [
        "Jamal Murray", "Kris Dunn", "Ryan Nembhard", "Tyus Jones"]
    chi = [P("Isaac Okoro", ord=7.9, dord=d("CHI", "Isaac Okoro"), gp=31),
           P("Leonard Miller", ord=6.1, dord=d("CHI", "Leonard Miller"), gp=18),
           P("Dailyn Swain", ord=0.6, dord=d("CHI", "Dailyn Swain"), gp=10),
           P("Matas Buzelis", ord=21.3, dord=d("CHI", "Matas Buzelis"), gp=31)]
    assert run_order(chi, tmp_path) == [
        "Matas Buzelis", "Isaac Okoro", "Leonard Miller", "Dailyn Swain"]

    def minc(beringer_out):
        return [P("Rudy Gobert", ord=19.2, dord=d("MIN", "Rudy Gobert"), gp=30),
                P("Joan Beringer", ord=10.1, dord=d("MIN", "Joan Beringer"),
                  iout=beringer_out, gp=25),
                P("Rocco Zikarsky", ord=1.7, dord=d("MIN", "Rocco Zikarsky"), gp=2),
                P("Johni Broome", ord=-4.0, dord=d("MIN", "Johni Broome"), gp=8)]
    # Beringer is OUT on 2026-12-27; his C2 waits for his return
    assert run_order(minc(True), tmp_path) == [
        "Rudy Gobert", "Johni Broome", "Rocco Zikarsky", "Joan Beringer"]
    assert run_order(minc(False), tmp_path) == [
        "Rudy Gobert", "Joan Beringer", "Johni Broome", "Rocco Zikarsky"]


def test_after_the_davis_trade_was_pf_keeps_its_pins_and_green_fills_slot_one(pins, tmp_path):
    """The Anthony Davis trade (agreed 2026-12-29, entered 2026-12-31 before
    it is official, at Barrett's request): Davis's WAS PF1 pin left with him.
    Riley 2 and Middleton 3 stay pinned (Gill's PF4 left with him on 12/31);
    slot 1 is free, and
    Draymond Green, the only unpinned WAS PF, fills it (9.73 on the r74 board,
    above Riley's 4.65), so the 12-27 column still reads in printed-score
    order. No pin was added for him."""
    assert ("WAS", "Anthony Davis") not in pins and ("WAS", "Draymond Green") not in pins
    # Gill's PF4 pin left with him when WAS waived him to complete the trade (12/31)
    assert ("WAS", "Anthony Gill") not in pins
    assert [pins.get(("WAS", n)) for n in ("Will Riley", "Khris Middleton")] == [2, 3]

    def d(n):
        return pins.get(("WAS", n))
    was = [P("Khris Middleton", ord=0.84, dord=d("Khris Middleton"), gp=23),
           P("Draymond Green", ord=9.73, dord=d("Draymond Green"), gp=24),
           P("Will Riley", ord=4.65, dord=d("Will Riley"), gp=30)]
    assert run_order(was, tmp_path) == ["Draymond Green", "Will Riley", "Khris Middleton"]


def test_the_1227_pelicans_columns(pins, posov, tmp_path):
    """"start Yves Missi", "AJ Johnson a PG/SG", "Karlo Matkovic a C/PF". Each
    pin moves with its player (AJ Johnson SG6 -> PG2; Matkovic PF3 -> C3, by
    printed score between Queen and Jordan), Queen steps down to C2 so two
    pins never share slot 1, and NOP PF closes up behind Matkovic."""
    assert posov["AJ Johnson"].split("/")[0] == "PG"
    assert posov["Karlo Matkovic"].split("/")[0] == "C"

    def d(n):
        return pins.get(("NOP", n))
    c = [P("Derik Queen", ord=17.6, dord=d("Derik Queen"), gp=33),
         P("Karlo Matkovic", ord=8.9, dord=d("Karlo Matkovic"), gp=20),
         P("Yves Missi", ord=8.1, dord=d("Yves Missi"), gp=21),
         P("DeAndre Jordan", ord=5.1, dord=d("DeAndre Jordan"), gp=10)]
    assert run_order(c, tmp_path) == [
        "Yves Missi", "Derik Queen", "Karlo Matkovic", "DeAndre Jordan"]
    pg = [P("Jeremiah Fears", ord=20.1, dord=d("Jeremiah Fears"), gp=33),
          P("AJ Johnson", ord=-0.2, dord=d("AJ Johnson"), gp=7)]
    assert run_order(pg, tmp_path) == ["Jeremiah Fears", "AJ Johnson"]


def test_wolf_plays_small_forward_and_his_pf_pin_is_gone(pins, posov, tmp_path):
    """"Danny Wolf SF/SG". His BKN PF2 pin went: it would have followed him to
    SF at slot 2 and left Josh Minott starting over him. BKN PF closed up
    behind Randle, or Tyler Bilodeau (unpinned) would have filled the empty
    slot 2 above Noah Clowney."""
    assert posov["Danny Wolf"] == "SF/SG"
    assert ("BKN", "Danny Wolf") not in pins

    def sf(wolf_pin):
        return [P("Josh Minott", ord=9.3, gp=15), P("Chaney Johnson", ord=7.7, gp=19),
                P("Danny Wolf", ord=11.9, dord=wolf_pin, gp=26)]
    assert run_order(sf(pins.get(("BKN", "Danny Wolf"))), tmp_path) == [
        "Danny Wolf", "Josh Minott", "Chaney Johnson"]
    assert run_order(sf(2), tmp_path)[0] == "Josh Minott", "the pin that had to go"

    def d(n):
        return pins.get(("BKN", n))
    pf = [P("Julius Randle", ord=29.5, dord=d("Julius Randle"), gp=31),
          P("Noah Clowney", ord=8.9, dord=d("Noah Clowney"), gp=31),
          P("Grant Nelson", ord=5.1, dord=d("Grant Nelson"), gp=15),
          P("Tyler Bilodeau", ord=4.7, dord=d("Tyler Bilodeau"), gp=6)]
    assert run_order(pf, tmp_path) == [
        "Julius Randle", "Noah Clowney", "Grant Nelson", "Tyler Bilodeau"]


def test_the_champagnie_start_is_conditional_on_fox(cond_pins, pins):
    """The one row Barrett did not ask for in words: while Fox is out, Devin
    Vassell moves to SF and takes his force start with him, and Champagnie
    takes the PF start Vassell leaves. Harper's and Vassell's own force starts
    are plain rows that follow them into SG and SF."""
    assert cond_pins.get(("SAS", "Julian Champagnie")) == (1, FOX, "")
    assert ("SAS", "Julian Champagnie") not in pins
    assert pins.get(("SAS", "Dylan Harper")) == 1
    assert pins.get(("SAS", "Devin Vassell")) == 1


# ord values from the live payload, 2026-12-27
_SAS_ORD = {"De'Aaron Fox": 19.3, "Stephon Castle": 30.9, "Dylan Harper": 23.8,
            "Devin Vassell": 22.6, "Julian Champagnie": 15.2, "Tobias Harris": 16.7,
            "Harrison Barnes": 12.4, "Carter Bryant": 2.4, "Jordan McLaughlin": 1.9,
            "David Jones Garcia": 2.3, "Ja'Kobi Gillespie": 0.8, "Maliq Brown": -0.6,
            "Keldon Johnson": 6.2}


def _sas_columns(out_names, tmp_path, monkeypatch, drop_cond_pin=False):
    """SAS's four outside columns through the REAL loaders: positions from
    utils.position_overrides (past st.cache_data) with the injury feed
    planted, pins from utils.depth_pins on the same planted list, and the
    column order from the template's own orderD."""
    import utils
    monkeypatch.setattr(utils, "fetch_injuries",
                        lambda *a, **k: {n: {"status": "Out"} for n in out_names})
    idx = utils.NameIndex(utils.position_overrides.__wrapped__())
    master = {r["player"]: r["pos"] for r in _commented(ROOT / "data" / "master_roster.csv")
              if r["team"] == "SAS"}
    d = _dord(out_names, "SAS")
    players = []
    for n, o in _SAS_ORD.items():
        slot = utils.display_position(n, master[n], idx).split("/")[0]
        rank = d(n)
        if drop_cond_pin and n == "Julian Champagnie" and FOX in out_names:
            rank = None
        players.append({**P(n, ord=o, dord=rank, iout=n in out_names, gp=20), "slot": slot})
    return {c: run_order([p for p in players if p["slot"] == c], tmp_path)
            for c in ("PG", "SG", "SF", "PF")}


def test_while_fox_is_out_the_spurs_shift_one_place(tmp_path, monkeypatch):
    """Castle to PG, Harper to SG, Vassell to SF and Champagnie to PF, each
    starting, the way Barrett listed them. Keldon Johnson is OUT too, as he
    was on 2026-12-27."""
    cols = _sas_columns({FOX, "Keldon Johnson"}, tmp_path, monkeypatch)
    assert cols == {
        "PG": ["Stephon Castle", "Jordan McLaughlin", FOX],
        "SG": ["Dylan Harper", "David Jones Garcia", "Ja'Kobi Gillespie", "Keldon Johnson"],
        "SF": ["Devin Vassell", "Carter Bryant"],
        "PF": ["Julian Champagnie", "Tobias Harris", "Harrison Barnes", "Maliq Brown"],
    }, cols


def test_with_fox_back_the_spurs_return(tmp_path, monkeypatch):
    cols = _sas_columns({"Keldon Johnson"}, tmp_path, monkeypatch)
    assert cols == {
        "PG": [FOX, "Jordan McLaughlin"],
        "SG": ["Stephon Castle", "David Jones Garcia", "Ja'Kobi Gillespie", "Keldon Johnson"],
        "SF": ["Dylan Harper", "Julian Champagnie", "Carter Bryant"],
        "PF": ["Devin Vassell", "Tobias Harris", "Harrison Barnes", "Maliq Brown"],
    }, cols


def test_without_the_conditional_pin_harris_would_start(tmp_path, monkeypatch):
    """Why the Champagnie row exists: the column sorts on ord, and Tobias
    Harris's is last season's 16.7 (he has 6 games this one, printing 8.7)."""
    cols = _sas_columns({FOX, "Keldon Johnson"}, tmp_path, monkeypatch,
                        drop_cond_pin=True)
    assert cols["PF"][:2] == ["Tobias Harris", "Julian Champagnie"], cols["PF"]
