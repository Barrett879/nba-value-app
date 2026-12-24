"""Build cache/accuracy_tracker_v1.json: the model's projection vs the ACTUAL deal
for every real 2026 signing (data/real_signings_2026.csv). The live Accuracy
Tracker page reads this cache. Run after adding a signing.

Usage:  python -u scripts/build_accuracy_tracker.py           # sync: see sync()
        python -u scripts/build_accuracy_tracker.py --full    # re-project every signing

The default is the sync, safe at any time of year. It was the other way round
until 2026-12-24, and the season-rollover preflight's "Rebuild
build_accuracy_tracker.py" then meant the full run (second review, 2026-12-24).

--full re-projects every signing through the Contract Predictor, which calls
build_ranked_projected and get_all_player_names: those rebuild and rewrite
committed caches, so snapshot cache/ around it. It also scores every signing
against the model as it stands TODAY, which is right only while the class is
signing, in the summer. After opening night it is the wrong question for a
summer deal: the projection would include games played after he signed.
"""
import csv
import json
import os
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
OUT = ROOT / "cache" / "accuracy_tracker_v1.json"
SIGNINGS = ROOT / "data" / "real_signings_2026.csv"
BOARD = ROOT / "cache" / "fa_board_v1.json"
PAGE = ROOT / "pages" / "Contract_Predictor.py"
CAP_M = 165.0
ALIASES = {"CJ McCollum": ["CJ McCollum", "C.J. McCollum"]}   # full() only: gpf takes exact names


def signing_rows(path: Path = SIGNINGS) -> list:
    with open(path, encoding="utf-8") as fh:
        return [r for r in csv.DictReader(
            l for l in fh if l.strip() and not l.lstrip().startswith("#")) if r.get("player")]


def record(r: dict, model) -> dict:
    """One signing's record: the deal from its real_signings row, and `model`
    (projection, low, high, all $M) or None when the model has none for him."""
    actual = float(r["yr1_M"])
    rec = {"player": r["player"], "team": r.get("team", ""),
           "deal": f"{r['years']}yr/${r['total_M']}M", "years": int(r["years"]),
           "total_M": float(r["total_M"]), "actual_M": round(actual, 1),
           "type": r.get("type", ""), "date": r.get("signed_date", "")}
    if model is None or model[0] is None:
        rec.update(model_M=None)
    else:
        v, lo, hi = model
        d = round(v - actual, 1)
        rec.update(model_M=v, low_M=lo, high_M=hi, delta_M=d,
                   in4=bool(abs(d) <= 4), in5cap=bool(abs(d) <= 0.05 * CAP_M))
    return rec


def scorecard(out: list) -> dict | None:
    errs = [(abs(r["delta_M"]), r["delta_M"], r["in4"], r["in5cap"])
            for r in out if r.get("model_M") is not None]
    n = len(errs)
    if not n:
        return None
    return {"n": n,
            "within_4M": round(100 * sum(e[2] for e in errs) / n),
            "within_5cap": round(100 * sum(e[3] for e in errs) / n),
            "median_err_M": round(statistics.median(e[0] for e in errs), 1),
            "bias_M": round(sum(e[1] for e in errs) / n, 1)}


def write(out: list, path: Path = OUT) -> dict | None:
    """Newest signing first, the scorecard beside them. ATOMIC: four pages read
    this file on request (utils.accuracy_tracker), and a torn read of a plain
    write_text is a thing that happens. A write that fails leaves the old file
    as it was and no temporary file behind."""
    out.sort(key=lambda x: (x.get("date") or ""), reverse=True)
    score = scorecard(out)
    tmp = path.with_suffix(path.suffix + f".tmp{os.getpid()}")
    try:
        tmp.write_text(json.dumps({"season": "2026", "scorecard": score, "signings": out}, indent=1))
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    print(f"wrote {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}  "
          f"({len(out)} signings)", flush=True)
    if score:
        print(f"  {score['within_4M']}% within $4M | {score['within_5cap']}% within 5% cap | "
              f"median ${score['median_err_M']}M | bias ${score['bias_M']:+}M", flush=True)
    return score


def full() -> None:
    """Every signing re-projected through the Contract Predictor, as it stands.
    The summer run (see the module docstring); never after opening night."""
    import socket
    socket.setdefaulttimeout(45)   # bound every network read so a throttled scrape can't hang forever
    src = PAGE.read_text().splitlines(keepends=True)
    cut = next(i for i, l in enumerate(src) if l.startswith("_sb_col, _fa_col = st.columns("))
    ns = {"__name__": "cp", "__file__": str(PAGE.resolve())}
    exec(compile("".join(src[:cut]), "cp", "exec"), ns)
    gpf = ns["get_player_features"]
    pcv = ns["projected_contract_value"]      # displayed projection (raw model now that the blend is off)
    band_fn = ns["_relative_band_dollars"]

    def proj(name):
        for n in ALIASES.get(name, [name]):
            f = gpf(n)
            if f:
                v = pcv(f) / 1e6
                b = band_fn(v * 1e6) / 1e6
                return round(v, 1), round(max(0.0, v - b), 1), round(v + b, 1)
        return None

    write([record(r, proj(r["player"])) for r in signing_rows()])


def _name_index():
    sys.path.insert(0, str(ROOT))
    from utils import NameIndex                 # noqa: E402 -- no builder runs
    return NameIndex()


def band():
    """The Contract Predictor's own band, _relative_band_dollars, lifted out of
    the page with ast and run alone: running the page runs builders."""
    import ast
    import numpy as np
    tree = ast.parse(PAGE.read_text(encoding="utf-8"))
    node = next(n for n in tree.body
                if isinstance(n, ast.FunctionDef) and n.name == "_relative_band_dollars")
    ns = {"np": np}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(PAGE), "exec"), ns)  # noqa: S102
    return ns["_relative_band_dollars"]


def summer_projections(board: Path = BOARD):
    """{player: value_M} from the summer free-agent board, through NameIndex. A
    player listed under several teams carries one value there; two values
    would be a board this script does not understand, so it refuses."""
    vals: dict = {}

    def walk(o):
        if isinstance(o, dict):
            if o.get("name") and o.get("value_M") is not None:
                vals.setdefault(o["name"], set()).add(float(o["value_M"]))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(json.loads(board.read_text()))
    two = {k: sorted(v) for k, v in vals.items() if len(v) > 1}
    if two:
        raise SystemExit(f"{board.name}: players with two values, nothing written: {two}")
    idx = _name_index()
    for k, v in vals.items():
        idx.add(k, next(iter(v)))
    return idx


def sync(signings: Path = SIGNINGS, tracker: Path = OUT, board: Path = BOARD,
         out_path: Path = OUT, allow_drop: bool = False) -> dict:
    """The tracker made to match data/real_signings_2026.csv again, rebuilding
    nothing and fetching nothing.

    Every row's DEAL comes from real_signings, the file the tracker mirrors: its
    team, years, total, first-year salary, type and date. Four pages read those
    here (the first-year salary outranks every other salary source on the
    board), so a correction made there after the last build was wrong on the
    site until this ran: 13 rows on 2026-12-24.

    A signing the tracker already holds keeps its PROJECTION, None included.
    It was made when he signed, or before opening night, and re-projecting a
    summer deal in December would score the model on games played after it
    (Barrett: "fix all of those", 2026-12-24).

    A signing it lacks is scored against the projection the site published
    BEFORE he signed: the summer free-agent board (cache/fa_board_v1.json,
    scripts/build_fa_board.py, 2026-07-14), whose value_M is the same formula,
    round(projected_contract_value / 1e6, 1), here with the Contract
    Predictor's own band around it. Not today's model (the Player Hub): since
    the rollover that prices a 2027-28 deal from inputs holding his new salary
    and the games he played after signing. Kevin Porter Jr. read a $7.8M miss
    against today's $10.2M where the summer board said $20.7M, and on the 101
    summer deals both cover, today's values score 62% within $4M against the
    held projections' 78% (second review, 2026-12-24). Not on the summer
    board: no projection. He counts as signed and stays out of the scorecard.

    Every held row must be claimed by exactly one signing. A held row no
    signing claims is DROPPED with its projection, and if its signing was only
    respelled past NameIndex ("Moe" for "Moritz") it comes back as a new one
    with no held projection. So the run refuses to write unless `allow_drop`
    (--allow-drop) says the drop is meant. A held row two signings claim is
    refused always.

    Returns {"added", "changed", "unscored_added", "dropped"}.
    """
    held_rows = json.loads(tracker.read_text()).get("signings", [])
    held = _name_index()
    for s in held_rows:
        held.add(s["player"], s)
    summer = summer_projections(board)
    band_fn = None
    out, added, changed, unscored, claimed = [], [], [], [], {}
    for r in signing_rows(signings):
        old = held.get(r["player"])
        if old is not None:
            if id(old) in claimed:
                raise SystemExit(f"held row {old['player']!r} is claimed by two signings, "
                                 f"{claimed[id(old)]!r} and {r['player']!r}; nothing written")
            claimed[id(old)] = r["player"]
            model = (None if old.get("model_M") is None
                     else (old["model_M"], old["low_M"], old["high_M"]))
            rec = record(r, model)
            if rec != old:
                changed.append(r["player"])
        else:
            v = summer.get(r["player"])
            if v is None:
                model = None
                unscored.append(r["player"])
            else:
                band_fn = band_fn or band()
                b = band_fn(v * 1e6) / 1e6
                model = (v, round(max(0.0, v - b), 1), round(v + b, 1))
            rec = record(r, model)
            added.append(r["player"])
        out.append(rec)
    dropped = [s["player"] for s in held_rows if id(s) not in claimed]
    if dropped and not allow_drop:
        raise SystemExit(
            f"{len(dropped)} held row(s) no signing claims: {', '.join(dropped)}. Each would "
            f"lose its projection (added this run: {', '.join(added) or '-'}). Nothing "
            f"written; re-run with --allow-drop if the drop is meant.")
    write(out, out_path)
    print(f"  added {len(added)}: {', '.join(added) or '-'}", flush=True)
    print(f"  deal fields refreshed on {len(changed)}: {', '.join(changed) or '-'}", flush=True)
    if unscored:
        print(f"  not on the summer board, so unscored: {', '.join(unscored)}", flush=True)
    if dropped:
        print(f"  dropped (--allow-drop): {', '.join(dropped)}", flush=True)
    return {"added": added, "changed": changed, "unscored_added": unscored,
            "dropped": dropped}


if __name__ == "__main__":
    full() if "--full" in sys.argv else sync(allow_drop="--allow-drop" in sys.argv)
