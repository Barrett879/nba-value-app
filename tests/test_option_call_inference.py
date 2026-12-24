"""A signed player's 2026 deal does not decide his 2027 option.

Found by review of 900f93c, 2026-11-21. pages/Free_Agent_Class.py inferred an
option decision from mere membership of the tracked-signings dict:

    if not dec and signed:                   # "signed players reveal their call"
        if status == "Player Option": dec = "po_out"
        elif status == "Team Option": dec = "to_out"

True on the 2026 board: a player holding a 2026-27 option who signed a new 2026
deal must have opted out to reach the market. BACKWARDS on the 2027 board, where
the 2026 signing IS the contract containing the 2027-28 option. 21 live rows
published "PO Opt Out" or "TO Declined"; data/contract_years_2026_27.csv shows a
live 2027-28 option on 17 of them, and every one of those 17 is a two-year 2026
deal whose SECOND YEAR IS THAT OPTION. Each row contradicted itself, Status
"Player Option" beside Outcome "PO Opt Out", while
data/option_decisions_2027.csv says in its header that no 2027 decision exists.

THIRD INSTANCE OF ONE BUG CLASS IN THIS FILE inside 36 hours -- the _miss rescue
clause, the model_M filter, and this -- so these tests exist to make the fourth
one fail a test instead of reaching the live board.

THE PAGE'S OWN SOURCE IS THE SUBJECT. A Streamlit page cannot be imported, and
the previous two bugs both survived tests that reimplemented the logic they were
checking, so these tests lift the real _fa_outcome and the real gate expression
out of the page file with ast and execute THOSE. Change the page and the test
runs the change.
"""
from __future__ import annotations
import ast
import csv
import json
import logging
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

logging.disable(logging.WARNING)
import utils  # noqa: E402
from utils import normalize  # noqa: E402
logging.disable(logging.NOTSET)

PAGE = ROOT / "pages" / "Free_Agent_Class.py"
CY = ROOT / "data" / "contract_years_2026_27.csv"
BOARD_YEAR = int(utils.SEASONS[0][:4]) + 1
OPTION_FLAGS = {"P", "T", "M"}


def _page_tree():
    return ast.parse(PAGE.read_text(encoding="utf-8"))


def _lift(names, extra_globals):
    """Execute the page's OWN definitions of `names` in a controlled namespace.

    Not a copy of the logic: the nodes come from the page file as it stands on
    disk, so a change to _fa_outcome or to the gate is a change to what runs
    here. Anything the lifted code needs that is not lifted comes in through
    extra_globals, which is what lets a test vary one input at a time.
    """
    tree = _page_tree()
    wanted, found = list(names), {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in wanted:
            found[node.name] = node
        elif isinstance(node, (ast.Assign, ast.Try)):
            tgts = [t.id for n in ast.walk(node) if isinstance(n, ast.Assign)
                    for t in n.targets if isinstance(t, ast.Name)]
            for w in wanted:
                if w in tgts:
                    found[w] = node
    missing = [w for w in wanted if w not in found]
    assert not missing, (
        f"{PAGE.name} no longer defines {missing} at module level, so this test "
        "is no longer reading the page's own logic. Re-point it, do not delete it.")
    ns = dict(extra_globals)
    mod = ast.Module(body=[found[w] for w in wanted], type_ignores=[])
    exec(compile(ast.fix_missing_locations(mod), str(PAGE), "exec"), ns)  # noqa: S102
    return ns


def _flags():
    rows = list(csv.DictReader(
        l for l in CY.read_text(encoding="utf-8").splitlines()
        if l.strip() and not l.lstrip().startswith("#")))
    out = {}
    for r in rows:
        if r.get("player"):
            out[normalize(r["player"])] = next(
                (x.split(":")[1] for x in (r.get("seasons") or "").split("|")
                 if x.startswith(str(BOARD_YEAR))), None)
    assert out, f"{CY.name} parsed to nothing"
    return out


def _outcome_ns(season, decisions=None, signed=None):
    """The page's _fa_outcome, with the tracker's season as the only variable.
    Its signings-of-this-class set comes from the page's own _class_signings,
    reading the class year's real file (data/real_signings_<board year>.csv)."""
    return _lift(
        ["_INFER_OPTION_CALL", "_class_signings", "_class_signed", "_fa_outcome"],
        {"_acc": {"season": season}, "_FA_YEAR": BOARD_YEAR,
         "normalize": normalize, "_Path": Path, "_csv": csv, "__file__": str(PAGE),
         "_decisions": decisions or {},
         "_signed": signed if signed is not None else utils.tracked_signings(),
         "_OUTCOME_LABEL": {"po_in": "PO Opt In", "po_out": "PO Opt Out",
                            "to_in": "TO Picked Up", "to_out": "TO Declined"},
         "_gone_label": lambda name: None})


# --- the gate itself -------------------------------------------------------

def test_the_inference_is_off_while_the_board_outlives_the_signings_class():
    """Production values, not a constructed case: tracker season vs board year."""
    acc = utils.accuracy_tracker(refresh=True)
    assert acc, "the accuracy tracker read as empty, so this proves nothing"
    season = acc.get("season")
    assert season is not None, (
        "the tracker has no 'season', so nothing can say which class its "
        "signings belong to and the gate has no basis to be on")
    ns = _lift(["_INFER_OPTION_CALL"], {"_acc": acc, "_FA_YEAR": BOARD_YEAR})
    assert ns["_INFER_OPTION_CALL"] is (int(season) == BOARD_YEAR)
    if int(season) != BOARD_YEAR:
        assert ns["_INFER_OPTION_CALL"] is False, (
            f"the tracker holds the {season} class and the board is {BOARD_YEAR}, "
            "so a 2026 signing cannot reveal a 2027 option decision")


def test_the_inference_still_fires_on_the_signings_own_board():
    """POSITIVE CONTROL. A gate hardwired to False would pass every test above."""
    ns = _outcome_ns(str(BOARD_YEAR))
    assert ns["_INFER_OPTION_CALL"] is True
    name = next(iter(utils.tracked_signings()))
    sample = [s["player"] for s in utils.accuracy_tracker()["signings"]][:1]
    assert sample, "no signings to test with"
    got = ns["_fa_outcome"](sample[0], "Player Option", "$9.9M")
    assert "PO Opt Out" in got, (
        "on a board showing the signings' OWN class the inference must still "
        f"fire; got {got!r} for {sample[0]!r}")
    assert name  # the dict is keyed, not a list


def test_a_missing_or_unparseable_season_does_not_infer():
    """Fail SAFE: no basis means no claim."""
    for season in (None, "", "not-a-year", {}):
        ns = _lift(["_INFER_OPTION_CALL"],
                   {"_acc": {"season": season}, "_FA_YEAR": BOARD_YEAR})
        assert ns["_INFER_OPTION_CALL"] is False, f"season={season!r} inferred anyway"
    ns = _lift(["_INFER_OPTION_CALL"], {"_acc": None, "_FA_YEAR": BOARD_YEAR})
    assert ns["_INFER_OPTION_CALL"] is False, "an absent tracker inferred anyway"


# --- the published string --------------------------------------------------

def test_a_live_option_is_never_published_as_already_decided():
    """The 17 rows the bug was wrong about, named, against our own contract data.

    Every one is a two-year 2026 deal whose second year IS the option, so
    "he signed, therefore he declined it" is self-contradictory.
    """
    acc = utils.accuracy_tracker(refresh=True)
    ns = _outcome_ns(acc.get("season"))
    flags = _flags()
    signed = utils.tracked_signings()
    checked = []
    for n, s in signed.items():
        flag = flags.get(n)
        if flag not in OPTION_FLAGS:
            continue
        status = {"P": "Player Option", "T": "Team Option",
                  "M": "Player Option"}[flag]
        got = ns["_fa_outcome"](s["player"], status, "$9.9M")
        checked.append(s["player"])
        assert "Declined" not in got and "Opt Out" not in got, (
            f"{s['player']} holds a live {BOARD_YEAR}-{str(BOARD_YEAR+1)[2:]} "
            f"{status} in {CY.name} and no decision is recorded, but the board "
            f"publishes {got!r}")
        # His 2026 signing is the deal that made him a 2027 free agent, not what
        # happened to him in 2027 (Barrett, 2026-12-06: "fix the outcome", with
        # LeBron James reading "Signed" on the 2027 board). Only a signing in the
        # class year's own file may say so.
        assert ("Signed" in got) == (normalize(s["player"]) in ns["_class_signed"]), (
            f"{s['player']}: Outcome {got!r} does not match whether he signed for "
            f"the {BOARD_YEAR} class")
    assert len(checked) >= 15, (
        f"only {len(checked)} tracked signings resolved to a live option flag; "
        "this test has stopped covering the rows the bug was about")


def test_a_recorded_decision_is_published_whatever_the_gate_says():
    """The gate suppresses an INFERENCE. Sourced data is not an inference."""
    acc = utils.accuracy_tracker(refresh=True)
    name = next(s["player"] for s in acc["signings"])
    n = normalize(name)
    for dec, label in (("po_out", "PO Opt Out"), ("to_out", "TO Declined"),
                       ("po_in", "PO Opt In"), ("to_in", "TO Picked Up")):
        ns = _outcome_ns(acc.get("season"), decisions={n: (dec, 9.9)})
        got = ns["_fa_outcome"](name, "Player Option", "$1.1M")
        assert label in got, (
            f"a recorded {dec} for {name} was not published; got {got!r}. The "
            "gate must only stop the inference, never a sourced decision.")


def test_nothing_resolved_reads_as_a_dash_not_a_pending_figure():
    """A pending option figure is not an outcome. It used to fill this column
    ("$62.8M PO"); it now sits beside the option in the Status column."""
    acc = utils.accuracy_tracker(refresh=True)
    ns = _outcome_ns(acc.get("season"), signed={})
    assert ns["_fa_outcome"]("Nobody At All", "Player Option", "$7.7M PO") == "—"
    assert ns["_fa_outcome"]("Nobody At All", "UFA", "—") == "—"


def test_a_2026_signing_is_not_a_2027_outcome(tmp_path):
    """The screenshot's case: LeBron James, on the 2027 board because his 2026
    deal ends this season, read "Signed". With no 2027 signing for him, the
    column must say nothing has happened."""
    acc = utils.accuracy_tracker(refresh=True)
    if int(acc.get("season")) == BOARD_YEAR:
        pytest.skip("the tracker has moved to the board's class; the case no longer arises")
    ns = _outcome_ns(acc.get("season"))
    empty = tmp_path / "real_signings.csv"
    empty.write_text("# planted: the class has no signings yet\nplayer,team,years\n")
    ns["_class_signed"] = ns["_class_signings"](empty)
    tracked = [s["player"] for s in acc["signings"]]
    assert tracked, "no tracked signings to test with"
    for name in tracked:
        got = ns["_fa_outcome"](name, "Player Option", "$9.9M PO")
        assert got == "—" or got in ("Retired", "G League", "Overseas"), (
            f"{name}'s 2026 signing reads {got!r} on the {BOARD_YEAR} board")


def test_a_signing_for_this_class_does_show(tmp_path):
    """POSITIVE CONTROL for the gate above: a row in the class year's own file
    is a real outcome and must read Signed."""
    acc = utils.accuracy_tracker(refresh=True)
    ns = _outcome_ns(acc.get("season"))
    planted = tmp_path / "real_signings.csv"
    planted.write_text("# planted\nplayer,team,years\nTest Player,NYK,2\n")
    ns["_class_signed"] = ns["_class_signings"](planted)
    if not ns["_INFER_OPTION_CALL"]:
        assert ns["_class_signed"] == {normalize("Test Player")}
    assert "Signed" in ns["_fa_outcome"]("Test Player", "UFA", "—")


def test_only_retirement_or_this_offseason_counts_as_gone():
    """data/unavailable_players.csv says where a player is NOW. On a later
    class's board an October 2026 two-way deal or G League stint is not what
    happened to him in that class's offseason; retirement is for good."""
    entries = {
        "Retired Guy": {"reason": "retired", "since": "2026-09-01"},
        "Two Way Guy": {"reason": "nba_contract", "since": "2026-10-19"},
        "G League Guy": {"reason": "g_league", "since": "2026-11-02"},
        "Summer Guy": {"reason": "overseas", "since": f"{BOARD_YEAR}-07-15"},
    }
    ns = _lift(["_GONE_LABEL", "_CLASS_OFFSEASON_START", "_gone_label"],
               {"_FA_YEAR": BOARD_YEAR, "_gone_idx": utils.NameIndex(entries)})
    got = {n: ns["_gone_label"](n) for n in entries}
    assert got == {"Retired Guy": "Retired", "Two Way Guy": None,
                   "G League Guy": None, "Summer Guy": "Overseas"}, got
    assert ns["_gone_label"]("Nobody") is None


# --- the homepage's player panel (app.py) ----------------------------------
# Second review, 2026-12-24: app.py's _hub_outcome made the same guess with no
# gate at all. Syncing the tracker added Cam Thomas and Drew Peterson, two-year
# minimum deals signed in November and December whose 2027-28 year is a team
# option, and their banners read "TEAM OPTION · TO Declined" for a decision
# nobody has made; 18 tracked signings already read that way. The panel now
# asks what the Free Agent page asks: do the signings belong to the offseason
# whose option `status` names? Lifted out of app.py the same way, and run.

APP = ROOT / "app.py"
APP_FA_YEAR = int(utils.SEASONS[0][:4]) + 1          # app.py's _FA_YEAR, derived the same way


class _NoStreamlit:
    """st.cache_data as a pass-through, so a lifted decorated def is the def."""
    @staticmethod
    def cache_data(*a, **k):
        return lambda f: f


def _lift_app(names, extra_globals):
    tree = ast.parse(APP.read_text(encoding="utf-8"))
    found = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            found[node.name] = node
        elif isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id in names for t in node.targets):
            found[next(t.id for t in node.targets if isinstance(t, ast.Name) and t.id in names)] = node
    missing = [n for n in names if n not in found]
    assert not missing, (f"app.py no longer defines {missing} at module level; re-point "
                         "this test, do not delete it")
    ns = dict(extra_globals)
    mod = ast.Module(body=[found[n] for n in names], type_ignores=[])
    exec(compile(ast.fix_missing_locations(mod), str(APP), "exec"), ns)  # noqa: S102
    return ns


def _hub_ns(tracker_season, signings, decisions=None):
    return _lift_app(["_OUTCOME_LABEL", "_hub_outcome"], {
        "_hub_signings": lambda: signings,
        "_hub_decisions": lambda: decisions or {},
        "_hub_tracker_season": lambda: tracker_season,
        "_FA_YEAR": APP_FA_YEAR})


THOMAS = {normalize("Cam Thomas"): {"player": "Cam Thomas", "actual_M": 2.2}}


def test_the_homepage_does_not_guess_an_option_call_on_a_later_board():
    season = int(utils.accuracy_tracker(refresh=True)["season"])
    if season == APP_FA_YEAR:
        pytest.skip("the tracker has moved to the board's class; the guess is right again")
    ns = _hub_ns(season, THOMAS)
    n = normalize("Cam Thomas")
    assert ns["_hub_outcome"](n, "Team Option") == "Signed $2.2M"
    assert ns["_hub_outcome"](n, "Player Option") == "Signed $2.2M"


def test_the_homepage_still_guesses_on_the_signings_own_board():
    """POSITIVE CONTROL: a gate hardwired off would pass the test above."""
    ns = _hub_ns(APP_FA_YEAR, THOMAS)
    n = normalize("Cam Thomas")
    assert ns["_hub_outcome"](n, "Team Option") == "TO Declined · Signed $2.2M"
    assert ns["_hub_outcome"](n, "Player Option") == "PO Opt Out · Signed $2.2M"
    assert ns["_hub_outcome"](n, "UFA") == "Signed $2.2M"


def test_the_homepage_publishes_a_recorded_decision_whatever_the_gate_says():
    n = normalize("Cam Thomas")
    for season in (APP_FA_YEAR - 1, APP_FA_YEAR, None):
        ns = _hub_ns(season, THOMAS, {n: ("to_in", 3.2)})
        assert ns["_hub_outcome"](n, "Team Option") == "TO Picked Up · $3.2M · Signed $2.2M", season
    ns = _hub_ns(None, THOMAS)
    assert ns["_hub_outcome"](n, "Team Option") == "Signed $2.2M", "no season, no guess"


def test_no_tracked_signing_reads_as_a_decision_nobody_recorded():
    """Production values throughout: the real tracker, its season, and the
    option decisions the panel reads (utils.option_decisions of the scored
    season's year). Whatever option a tracked signing holds, the banner may
    say he declined one only where a decision is on file."""
    acc = utils.accuracy_tracker(refresh=True)
    signings = {normalize(s["player"]): s for s in acc["signings"]}
    decisions = utils.option_decisions(int(utils.SEASONS[0][:4]))
    ns = _hub_ns(int(acc["season"]), signings, decisions)
    if int(acc["season"]) == APP_FA_YEAR:
        pytest.skip("the tracker has moved to the board's class")
    bad = []
    for n in signings:
        for status in ("Player Option", "Team Option"):
            got = ns["_hub_outcome"](n, status) or ""
            rec = (decisions.get(n) or (None,))[0]
            if ("Declined" in got or "Opt Out" in got) and rec not in ("po_out", "to_out"):
                bad.append((n, status, got))
    assert not bad, bad[:5]
    assert {"cam thomas", "drew peterson"} <= set(signings), "the two the review named are tracked"


def test_the_panel_reads_the_trackers_season(tmp_path):
    """_hub_tracker_season, lifted and run: the real file gives the tracker's
    season; a missing or garbled one gives None, and None never guesses."""
    ns = _lift_app(["_hub_tracker_season"], {"st": _NoStreamlit, "_json": json, "Path": Path,
                                             "__file__": str(APP)})
    assert ns["_hub_tracker_season"]() == int(utils.accuracy_tracker(refresh=True)["season"])
    for content in (None, "{not json", json.dumps({"season": "soon", "signings": []})):
        fake = tmp_path / "app.py"
        (tmp_path / "cache").mkdir(exist_ok=True)
        f = tmp_path / "cache" / "accuracy_tracker_v1.json"
        if content is None:
            f.unlink(missing_ok=True)
        else:
            f.write_text(content)
        ns = _lift_app(["_hub_tracker_season"], {"st": _NoStreamlit, "_json": json,
                                                 "Path": Path, "__file__": str(fake)})
        assert ns["_hub_tracker_season"]() is None, content
