"""The Front Office board's invariant sweep must run, and must still check things.

Written 2026-11-29. `scripts/audit_board.py` had not run since July. It died on

    abs(run - k["running_M"])        TypeError: unsupported operand ... 'NoneType'

and `grep -c audit_board` returned 0 for both scripts/nightly.py and
scripts/refresh_live_season.py, so nothing noticed for four and a half months.
The script last changed 2026-06-05 and cache/fa_board_v1.json last changed
2026-07-14, which is when the data moved into a shape the sweep could not read.

THE CRASH WAS THE FIRST OF FIVE disagreements with the builder, not the only
one. resign_plan in scripts/build_fa_board.py opens its running total at
`committed + reserve` and then `continue`s past a not-worth-keeping player
BEFORE adding his cost, while the sweep opened at `committed` alone and added
every row's cost unconditionally. It also knew only the ok/tax/over zones, so
the moment it stopped crashing it would have reported all 31 walk, over and
noroom rows as wrong, and its keep check would have failed the two affordable
players squeezed out by the 15-man limit.

So these tests pin TWO things, because either alone is worthless:

  THAT IT RUNS. A script that exits non-zero is a script that will be ignored
  again, and this time something fails the suite instead.

  THAT IT STILL CHECKS. A sweep reporting "0 issues" is indistinguishable from
  a sweep checking nothing, and this repo has been burned by exactly that: a
  CSV header test once read the file the tolerant way and so could not see the
  bug it was written for. The positive control below corrupts a COPY of the
  board and requires the sweep to catch it.

Nothing here may write to cache/fa_board_v1.json. It is a frozen prediction;
regenerating it to make a check pass would delete the prediction and quietly
improve our own accuracy number.
"""
from __future__ import annotations
import copy
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "audit_board.py"
BOARD = ROOT / "cache" / "fa_board_v1.json"
PY = "/opt/anaconda3/bin/python3"


def _run(board: Path | None = None):
    args = [PY, "-I", str(SCRIPT)] + ([str(board)] if board else [])
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True)


def _fired(stdout: str) -> dict:
    """{check name: count} for every check that reported a non-zero count."""
    return {k: int(n) for k, n in re.findall(r"=== (\w+): (\d+) ===", stdout)
            if int(n) > 0}


@pytest.fixture(scope="module")
def board() -> dict:
    return json.loads(BOARD.read_text())


# ── that it runs ──────────────────────────────────────────────────────────────

def test_the_sweep_exits_zero_on_the_committed_board():
    r = _run()
    assert r.returncode == 0, (
        f"audit_board exited {r.returncode}\n"
        f"--- stdout ---\n{r.stdout[-2500:]}\n--- stderr ---\n{r.stderr[-1500:]}")


def test_the_sweep_does_not_crash():
    """Distinct from the test above on purpose: a TypeError also exits non-zero,
    and the failure this file exists for was a crash, not a reported issue."""
    r = _run()
    assert "Traceback" not in r.stderr, r.stderr[-1500:]
    assert "board audit ·" in r.stdout, "the sweep produced no report at all"


def test_it_never_writes_to_the_board():
    before = hashlib.md5(BOARD.read_bytes()).hexdigest()
    _run()
    assert hashlib.md5(BOARD.read_bytes()).hexdigest() == before, (
        "audit_board modified cache/fa_board_v1.json, which is a frozen prediction")


# ── that it still checks ──────────────────────────────────────────────────────
# Each case corrupts a COPY and names the check that must catch it. Without
# these, the test above passes on a script whose every check is dead.

MUTATIONS = [
    ("RESIGN_RUNNING", "a kept player's running total is off by $9M",
     lambda d: _bump_running(d, 9)),
    ("RESIGN_RUNNING", "reserve_M dropped from the opening total, the exact bug "
                       "the old sweep had",
     lambda d: _zero_reserve(d)),
    ("RESIGN_ALLIN", "all_in_M disagrees with the summed costs",
     lambda d: _bump_allin(d, 9)),
    ("RESIGN_WALK", "a walk row with no running total is marked kept",
     lambda d: _keep_a_walk_row(d)),
    ("RESIGN_ZONE", "a zone label contradicts the row's state",
     lambda d: _flip_a_zone(d)),
    ("RESIGN_BARRETT_JOIN", "the plan names a player who is not in resign",
     lambda d: _rename_a_keep(d)),
    ("RESIGN_COST", "a Bird-rights keep cost diverges from market value",
     lambda d: _bump_resign_offer(d, 9)),
    ("PURSUE_OVER_VALUE", "a pursue offer exceeds the player's market value",
     lambda d: _overbid_pursue(d)),
    ("BESTFIT_GRADE", "a best-fit carries a grade outside A+..B",
     lambda d: _bad_grade(d)),
    ("EMDASH", "an em dash reached displayed text",
     lambda d: _inject_emdash(d)),
    ("MISSING_FIELD", "a team lost a required field",
     lambda d: _drop_needs(d)),
]


def _a_plan(d):
    for ab, b in d["teams"].items():
        if b.get("resign_plan"):
            return b["resign_plan"]
    pytest.skip("no populated resign_plan in the board")


def _bump_running(d, by):
    p = _a_plan(d)
    k = next(k for k in p["keeps"] if k["running_M"] is not None)
    k["running_M"] += by


def _zero_reserve(d):
    for b in d["teams"].values():
        p = b.get("resign_plan")
        if p and p.get("reserve_M"):
            p["reserve_M"] = 0
            return
    pytest.skip("no plan carries a reserve_M")


def _bump_allin(d, by):
    _a_plan(d)["all_in_M"] += by


def _keep_a_walk_row(d):
    for b in d["teams"].values():
        for k in (b.get("resign_plan") or {}).get("keeps", []):
            if k["running_M"] is None:
                k["keep"] = True
                return
    pytest.skip("no walk row in the board")


def _flip_a_zone(d):
    k = _a_plan(d)["keeps"][0]
    k["zone"] = "ok" if k["zone"] != "ok" else "tax"


def _rename_a_keep(d):
    _a_plan(d)["keeps"][0]["name"] = "Nobody At All"


def _bump_resign_offer(d, by):
    for b in d["teams"].values():
        if b.get("resign"):
            b["resign"][0]["offer_M"] += by
            return
    pytest.skip("no resign rows")


def _overbid_pursue(d):
    for b in d["teams"].values():
        if b.get("pursue"):
            b["pursue"][0]["offer_M"] = b["pursue"][0]["value_M"] + 9
            return
    pytest.skip("no pursue rows")


def _bad_grade(d):
    for b in d["teams"].values():
        if b.get("best_fits"):
            b["best_fits"][0]["grade"] = "C"
            return
    pytest.skip("no best_fits rows")


def _inject_emdash(d):
    next(iter(d["teams"].values()))["timeline"] = "win—now"


def _drop_needs(d):
    next(iter(d["teams"].values())).pop("needs", None)


@pytest.mark.parametrize("check,label,mutate",
                         MUTATIONS, ids=[f"{c}: {l}" for c, l, _ in MUTATIONS])
def test_a_corrupted_board_is_caught(check, label, mutate, board, tmp_path):
    d = copy.deepcopy(board)
    mutate(d)
    fp = tmp_path / "board.json"
    fp.write_text(json.dumps(d))
    r = _run(fp)
    assert r.returncode == 1, (
        f"the sweep PASSED a board where {label}\n{r.stdout[-1200:]}")
    assert check in _fired(r.stdout), (
        f"{label} did not fire {check}; fired {_fired(r.stdout)}")


def test_the_unmutated_copy_still_passes(board, tmp_path):
    """The control for the control. If a pristine copy failed, every case above
    would 'pass' for the wrong reason -- the path, not the corruption."""
    fp = tmp_path / "board.json"
    fp.write_text(json.dumps(board))
    r = _run(fp)
    assert r.returncode == 0, r.stdout[-1500:]
    assert not _fired(r.stdout), _fired(r.stdout)


# ── that skipped is never mistaken for passed ─────────────────────────────────

def test_it_reports_how_many_plans_it_checked():
    """Four teams have no resign_plan because they have no own free agents, and
    every plan check skips them. NOP once sat at a bare "none" for ten weeks
    because the tests filtered to the populated rows first, so the count and the
    skipped teams are printed whether or not anything fires."""
    out = _run().stdout
    m = re.search(r"re-sign plans checked: (\d+) of (\d+)", out)
    assert m, f"the sweep does not report its coverage:\n{out[:800]}"
    checked, total = int(m.group(1)), int(m.group(2))
    assert total == 30, f"expected 30 teams, got {total}"
    assert 0 < checked <= total
    if checked < total:
        assert "no resign_plan" in out, "skipped teams are not named"
        for ab in re.findall(r"([A-Z]{3}) \(\d+ own FAs", out):
            assert len(ab) == 3


# ── that it cannot silently rot again ─────────────────────────────────────────

def test_it_is_wired_into_the_refresh_pipeline():
    """The reason it went unrun for four and a half months: nothing called it."""
    src = (ROOT / "scripts" / "refresh_live_season.py").read_text()
    assert "scripts/audit_board.py" in src, (
        "audit_board.py is not called by refresh_live_season.py, which is how it "
        "rotted from 2026-07-14 to 2026-11-29 without anyone noticing")


def test_it_does_not_block_tonights_refresh():
    """Deliberately NON-blocking there. The board is not built by that pipeline,
    so a stale offseason artifact must not hold back a live data push -- this
    test is the hard gate instead. If someone folds it into `ok`, that is a real
    decision and it should fail here rather than surprise Barrett at 3am."""
    src = (ROOT / "scripts" / "refresh_live_season.py").read_text()
    m = re.search(r'^.*audit_board\.py.*$', src, re.M)
    assert m, "the audit_board call vanished"
    assert "and ok" not in m.group(0), (
        "audit_board was folded into the pass/fail gate; see the comment above "
        "its call for why it is non-blocking")
