"""cache/accuracy_tracker_v1.json mirrors data/real_signings_2026.csv.

The tracker is no display statistic: four pages read it on request, its
first-year salary outranks every other salary source on the board, and it is
the "Signed" flag (memory note accuracy-tracker-cache-is-load-bearing). It is
rebuilt by hand, and it fell behind: on 2026-12-23 the season-rollover
preflight found 131 rows against real_signings' 136 (Kevin Porter Jr., Gabe
Vincent, Cam Thomas, Drew Peterson, Blake Wesley missing), and 13 rows whose
deal real_signings had since corrected. Barrett, 2026-12-24: "fix all of
those". scripts/build_accuracy_tracker.py, whose default run is now the sync,
rebuilt it without re-projecting anyone; these tests hold the two files
together from now on. A second review the same day moved the new rows'
projections from today's model to the summer board's, and made a run that
would drop or double a held row stop instead of writing.
"""
from __future__ import annotations

import csv
import importlib.util
import json
import statistics
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from utils import NameIndex  # noqa: E402

TRACKER = ROOT / "cache" / "accuracy_tracker_v1.json"
SIGNINGS = ROOT / "data" / "real_signings_2026.csv"
CAP_M = 165.0


def _builder():
    spec = importlib.util.spec_from_file_location(
        "build_accuracy_tracker", ROOT / "scripts" / "build_accuracy_tracker.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)              # importing it runs nothing (full() is behind __main__)
    return mod


def _signings(path: Path = SIGNINGS) -> list:
    with path.open(encoding="utf-8") as fh:
        return [r for r in csv.DictReader(
            l for l in fh if l.strip() and not l.lstrip().startswith("#")) if r.get("player")]


def _deal(r: dict) -> dict:
    return {"team": r.get("team", ""), "deal": f"{r['years']}yr/${r['total_M']}M",
            "years": int(r["years"]), "total_M": float(r["total_M"]),
            "actual_M": round(float(r["yr1_M"]), 1), "type": r.get("type", ""),
            "date": r.get("signed_date", "")}


def test_every_signing_is_tracked_once_with_its_deal():
    """The invariant that broke: one tracker row per real_signings row, no
    other, and each row's deal exactly as real_signings now has it. A failure
    here is shipping-blocking: run scripts/build_accuracy_tracker.py (the
    sync; never --full in season)."""
    rows = _signings()
    held = json.loads(TRACKER.read_text())["signings"]
    assert len(held) == len(rows), (len(held), len(rows))
    by = {s["player"]: s for s in held}
    assert len(by) == len(held), "a player tracked twice"
    missing = [r["player"] for r in rows if r["player"] not in by]
    assert not missing, f"untracked signings: {missing}"
    stale = [(r["player"], {k: (by[r["player"]].get(k), v) for k, v in _deal(r).items()
                            if by[r["player"]].get(k) != v})
             for r in rows if any(by[r["player"]].get(k) != v for k, v in _deal(r).items())]
    assert not stale, f"deal fields behind real_signings: {stale}"


def test_the_scorecard_is_its_rows():
    """The published percentages are recomputed from the rows themselves, and
    each scored row's miss from its projection and real_signings' first year."""
    d = json.loads(TRACKER.read_text())
    yr1 = {r["player"]: float(r["yr1_M"]) for r in _signings()}
    scored = [s for s in d["signings"] if s.get("model_M") is not None]
    for s in scored:
        delta = round(s["model_M"] - yr1[s["player"]], 1)
        assert (s["delta_M"], s["in4"], s["in5cap"]) == (
            delta, abs(delta) <= 4, abs(delta) <= 0.05 * CAP_M), s["player"]
    n = len(scored)
    assert d["scorecard"] == {
        "n": n,
        "within_4M": round(100 * sum(s["in4"] for s in scored) / n),
        "within_5cap": round(100 * sum(s["in5cap"] for s in scored) / n),
        "median_err_M": round(statistics.median(abs(s["delta_M"]) for s in scored), 1),
        "bias_M": round(sum(s["delta_M"] for s in scored) / n, 1)}


def _write_csv(path: Path, rows: list) -> None:
    cols = ["player", "team", "years", "total_M", "yr1_M", "type", "signed_date", "source", "note"]
    with path.open("w", encoding="utf-8", newline="") as fh:
        fh.write("# a planted real_signings file\n")
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in cols})


@pytest.fixture
def planted(tmp_path):
    """A tracker that holds two signings, a real_signings file that corrects
    one of them and adds two, a summer free-agent board, and a Player Hub file.
    Both projection files disagree with the held projection on purpose: a sync
    that re-projected would show it. The board lists New Projected under two
    teams, as the real one lists a player, and never lists New Unknown; the
    hub has a value for New Unknown, which must stay unused (second review,
    2026-12-24: today's model prices a 2027-28 deal from his new salary)."""
    b = _builder()
    sign = [
        {"player": "Held Scored", "team": "BOS", "years": "2", "total_M": "20",
         "yr1_M": "9.5", "type": "ufa", "signed_date": "2026-07"},
        {"player": "Held Unscored", "team": "NYK", "years": "1", "total_M": "2.1",
         "yr1_M": "2.1", "type": "resign", "signed_date": "2026-08"},
        {"player": "New Projected", "team": "ORL", "years": "2", "total_M": "5.88",
         "yr1_M": "2.43", "type": "new", "signed_date": "2026-11-25"},
        {"player": "New Unknown", "team": "SAC", "years": "1", "total_M": "1.97",
         "yr1_M": "1.97", "type": "new", "signed_date": "2026-11-23"},
    ]
    _write_csv(tmp_path / "signings.csv", sign)
    held_scored = b.record(dict(sign[0], total_M="18", yr1_M="9.0"), (12.0, 8.0, 16.0))
    held_unscored = b.record(dict(sign[1], type="ufa"), None)
    (tmp_path / "tracker.json").write_text(json.dumps(
        {"season": "2026", "scorecard": None, "signings": [held_scored, held_unscored]}))
    (tmp_path / "board.json").write_text(json.dumps({"season": "2025-26", "teams": {
        "MIL": {"team": "MIL", "name": "Milwaukee Bucks",
                "resign": [{"name": "New Projected", "value_M": 20.7}],
                "roster": [{"name": "Held Scored", "salary_M": 30.0}]},
        "BOS": {"team": "BOS", "name": "Boston Celtics",
                "pursue": [{"name": "New Projected", "value_M": 20.7},
                           {"name": "Held Scored", "value_M": 30.0},
                           {"name": "Held Unscored", "value_M": 5.0}]}}}))
    (tmp_path / "hub.json").write_text(json.dumps({"players": {
        "new projected": {"player": "New Projected", "pcv_M": 10.2, "low_M": 3.2, "high_M": 17.2},
        "new unknown": {"player": "New Unknown", "pcv_M": 2.9, "low_M": 0.4, "high_M": 5.4}}}))
    return b, tmp_path


def _sync(b, tmp, **kw):
    rep = b.sync(signings=tmp / "signings.csv", tracker=tmp / "tracker.json",
                 board=tmp / "board.json", out_path=tmp / "out.json", **kw)
    out = json.loads((tmp / "out.json").read_text())
    return rep, out, {s["player"]: s for s in out["signings"]}


def test_sync_keeps_every_held_projection(planted):
    b, tmp = planted
    _rep, _out, by = _sync(b, tmp)
    assert (by["Held Scored"]["model_M"], by["Held Scored"]["low_M"],
            by["Held Scored"]["high_M"]) == (12.0, 8.0, 16.0), "re-projected from the board"
    assert by["Held Unscored"]["model_M"] is None, "an unscored signing was given a projection"


def test_sync_takes_every_deal_from_real_signings(planted):
    b, tmp = planted
    rep, _out, by = _sync(b, tmp)
    assert by["Held Scored"]["deal"] == "2yr/$20M" and by["Held Scored"]["actual_M"] == 9.5
    assert by["Held Scored"]["delta_M"] == 2.5             # 12.0 against the corrected 9.5
    assert by["Held Unscored"]["type"] == "resign"
    assert sorted(rep["changed"]) == ["Held Scored", "Held Unscored"]


def test_sync_scores_a_new_signing_on_the_summer_board(planted):
    """$20.7M from the summer board, with the Contract Predictor's own band
    around it ($8.5M half-width at $20.7M: 12.2 to 29.2), against his $2.43M:
    an $18.3M miss outside 5% of the cap. Today's hub said $10.2M, a $7.8M
    miss inside it: the number the first sync published."""
    b, tmp = planted
    rep, out, by = _sync(b, tmp)
    assert rep["added"] == ["New Projected", "New Unknown"]
    assert rep["unscored_added"] == ["New Unknown"]
    assert rep["dropped"] == []
    assert {k: by["New Projected"][k] for k in ("model_M", "low_M", "high_M", "delta_M",
                                                 "in4", "in5cap")} == {
        "model_M": 20.7, "low_M": 12.2, "high_M": 29.2, "delta_M": 18.3,
        "in4": False, "in5cap": False}
    half = b.band()(20.7e6) / 1e6
    assert (round(20.7 - half, 1), round(20.7 + half, 1)) == (12.2, 29.2), "the band is the page's"
    assert [s["player"] for s in out["signings"]] == [
        "New Projected", "New Unknown", "Held Unscored", "Held Scored"]   # newest first
    assert out["scorecard"]["n"] == 2


def test_a_new_signing_only_todays_model_knows_stays_unscored(planted):
    """New Unknown has a hub value and no summer one: he counts as signed,
    with no projection and no place in the scorecard."""
    b, tmp = planted
    _rep, out, by = _sync(b, tmp)
    assert by["New Unknown"]["model_M"] is None
    assert "delta_M" not in by["New Unknown"]
    assert by["New Unknown"]["actual_M"] == 2.0 and by["New Unknown"]["deal"] == "1yr/$1.97M"


def test_a_held_row_no_signing_claims_stops_the_run(planted):
    """Second review, 2026-12-24: renamed 'Moe Wagner' in real_signings,
    Moritz Wagner's frozen projection left the scorecard without a word and
    he came back as a new, unscored signing. Here Held Unscored is respelled
    past NameIndex: nothing is written, and the message names both."""
    b, tmp = planted
    rows = _signings(tmp / "signings.csv")
    rows[1]["player"] = "Helmut Unscored"
    _write_csv(tmp / "signings.csv", rows)
    with pytest.raises(SystemExit) as e:
        _sync(b, tmp)
    assert "Held Unscored" in str(e.value) and "Helmut Unscored" in str(e.value)
    assert not (tmp / "out.json").exists()
    rep, _out, by = _sync(b, tmp, allow_drop=True)                 # a drop that is meant
    assert rep["dropped"] == ["Held Unscored"] and "Helmut Unscored" in rep["added"]
    assert "Held Unscored" not in by


def test_a_held_row_two_signings_claim_stops_the_run(planted):
    """Two real_signings rows that NameIndex resolves to one held row (its
    given-name rule takes both "Nic" and "Nico" for "Nicolas"): refused, even
    with allow_drop, since one of the two would take the other's
    projection."""
    b, tmp = planted
    rows = _signings(tmp / "signings.csv")
    held = json.loads((tmp / "tracker.json").read_text())
    held["signings"][0]["player"] = "Nicolas Planted"
    (tmp / "tracker.json").write_text(json.dumps(held))
    rows[0]["player"] = "Nic Planted"
    rows.append(dict(rows[0], player="Nico Planted"))
    _write_csv(tmp / "signings.csv", rows)
    with pytest.raises(SystemExit) as e:
        _sync(b, tmp, allow_drop=True)
    assert "claimed by two signings" in str(e.value)
    assert not (tmp / "out.json").exists()


def test_a_board_with_two_values_for_one_player_stops_the_run(planted):
    b, tmp = planted
    board = json.loads((tmp / "board.json").read_text())
    board["teams"]["MIL"]["resign"][0]["value_M"] = 19.9
    (tmp / "board.json").write_text(json.dumps(board))
    with pytest.raises(SystemExit) as e:
        _sync(b, tmp)
    assert "New Projected" in str(e.value)
    assert not (tmp / "out.json").exists()


def test_sync_writes_atomically_and_reads_nothing_else(planted, monkeypatch):
    """No network, no builder: the run is three files in and one out. A
    tripwire on requests, and the scratch folder holds nothing but them (the
    planted hub file is there to prove it is never needed)."""
    import requests
    asked = []
    monkeypatch.setattr(requests.sessions.Session, "request",
                        lambda self, method, url, *a, **k: asked.append(url))
    b, tmp = planted
    _sync(b, tmp)
    assert asked == []
    assert sorted(p.name for p in tmp.iterdir()) == [
        "board.json", "hub.json", "out.json", "signings.csv", "tracker.json"]


def test_a_write_that_dies_halfway_leaves_the_old_file(planted, monkeypatch):
    """Four pages read the tracker on request. A write that dies halfway (a
    crash, a full disk) must leave the file they read whole and as it was,
    and no temporary file behind. A plain write_text to the tracker itself
    would leave half a file here."""
    b, tmp = planted
    out = tmp / "out.json"
    out.write_text(json.dumps({"season": "2026", "scorecard": None, "signings": ["OLD"]}))
    real = Path.write_text

    def dies_halfway(self, data, *a, **k):
        real(self, data[: len(data) // 2], *a, **k)
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(Path, "write_text", dies_halfway)
    with pytest.raises(OSError):
        b.sync(signings=tmp / "signings.csv", tracker=tmp / "tracker.json",
               board=tmp / "board.json", out_path=out)
    monkeypatch.setattr(Path, "write_text", real)
    assert json.loads(out.read_text())["signings"] == ["OLD"]
    assert sorted(p.name for p in tmp.iterdir()) == [
        "board.json", "hub.json", "out.json", "signings.csv", "tracker.json"]


def test_the_five_in_season_signings_carry_their_summer_projections():
    """The real file, as the corrected sync left it on 2026-12-24: Kevin
    Porter Jr., Gabe Vincent and Cam Thomas at the summer board's values,
    Drew Peterson and Blake Wesley unscored (not on it). A --full run in
    season would re-project them, and this would say so."""
    by = {s["player"]: s for s in json.loads(TRACKER.read_text())["signings"]}
    got = {n: by[n].get("model_M") for n in (
        "Kevin Porter Jr.", "Gabe Vincent", "Cam Thomas", "Drew Peterson", "Blake Wesley")}
    assert got == {"Kevin Porter Jr.": 20.7, "Gabe Vincent": 2.9, "Cam Thomas": 2.9,
                   "Drew Peterson": None, "Blake Wesley": None}
    summer = _builder().summer_projections()
    for n, v in got.items():
        assert summer.get(n) == v, n


def test_the_default_run_is_the_sync():
    """The bare command is what the preflight and the docs say to run. It
    used to be the full re-projection (second review, 2026-12-24)."""
    import ast
    tree = ast.parse((ROOT / "scripts" / "build_accuracy_tracker.py").read_text(encoding="utf-8"))
    main = [n for n in tree.body if isinstance(n, ast.If)]
    assert len(main) == 1
    assert ast.unparse(main[0].body[0]) == (
        "full() if '--full' in sys.argv else sync(allow_drop='--allow-drop' in sys.argv)")
    pre = (ROOT / "scripts" / "preflight_season_rollover.py").read_text(encoding="utf-8")
    assert "Rebuild build_accuracy_tracker.py" not in pre
    assert "never --full in season" in pre


def test_importing_the_builder_runs_nothing():
    """Its default run execs the Contract Predictor, which calls
    build_ranked_projected; that must stay behind __main__, or every import
    (these tests included) would rewrite the board. Module level may build
    paths and nothing else."""
    import ast
    tree = ast.parse((ROOT / "scripts" / "build_accuracy_tracker.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.Import, ast.ImportFrom)):
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue                                        # the docstring
        if isinstance(node, ast.If):
            assert ast.unparse(node.test) == "__name__ == '__main__'", ast.unparse(node.test)
            continue
        calls = {getattr(c.func, "id", None) or getattr(c.func, "attr", None)
                 for c in ast.walk(node) if isinstance(c, ast.Call)}
        assert calls <= {"Path"}, (ast.unparse(node)[:80], calls)
    assert NameIndex is not None
