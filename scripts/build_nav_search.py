#!/usr/bin/env python3
"""Precompute the nav search index: cache/nav_search_v1.json.

The search box renders on every page, so it cannot afford model work on the
request path. This bakes everything a result row shows -- name, team, position,
Barrett Score, league rank, headshot id -- into one small file the nav just
reads.

    python scripts/build_nav_search.py

BUILT FROM cache/share_meta.json SINCE 2026-12-07, and run by the nightly right
after it (step 5d). Until then this script built its own board with
build_ranked_projected and was in no nightly at all, so the committed file was
still the 2025-26 build two months into 2026-27: last season's scores and
ranks, and 116 of 524 team labels that no longer held (LeBron James LAL, Tony
Bradley ATL while he played for Utah). Five rows had been patched by hand.

share_meta is the right source because it is already the hub's population
(build_ranked_blended), with the hub's ranks and scores, rebuilt every night:
the search row and the page it opens can no longer disagree. It needs no board
build either, so this script reads four local files and is safe to run by hand.

A player who holds no NBA roster spot (share_meta's "st", from
utils.roster_status) is labelled FA, Waivers or Retired, in a neutral chip
rather than with his last team's code and colour.
"""
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from utils import NameIndex, TEAM_HEX, _headshot_id_map  # noqa: E402

SRC = ROOT / "cache" / "share_meta.json"
OUT = ROOT / "cache" / "nav_search_v1.json"
# share_meta itself refuses below 98% of the board; this only catches a file
# that is not a full build at all (a stub, a truncated write).
MIN_PLAYERS = 300
STATUS_LABEL = {"free agent": "FA", "on waivers": "Waivers", "retired": "Retired"}


def rows_from(meta: dict, heads: NameIndex, master: NameIndex, pos: NameIndex) -> list:
    """One search row per share_meta record, best rank first."""
    recs = [v for k, v in meta.items()
            if not k.startswith("_") and isinstance(v, dict) and v.get("n")]
    recs.sort(key=lambda v: (int(v["r"]), v["n"]))
    rows = []
    for v in recs:
        name = str(v["n"])
        st = v.get("st")
        team = STATUS_LABEL.get(st, "FA") if st else str(v.get("tm") or "")
        rows.append({
            "n": name,
            "t": team,
            "c": "" if st else TEAM_HEX.get(team, ""),
            "p": (master.get(name) or pos.get(name) or ""),
            "s": round(float(v["s"]), 1),
            "r": int(v["r"]),
            "h": heads.get(name) or None,
        })
    return rows


def main() -> None:
    meta = json.loads(SRC.read_text(encoding="utf-8"))
    season = str((meta.get("_meta") or {}).get("season") or "")
    heads = NameIndex(_headshot_id_map())

    # position comes from the master roster first (hand-verified, and the same
    # label the Rosters page shows), then the team pages
    pos = NameIndex()
    try:
        board = json.loads((ROOT / "cache" / "team_pages.json").read_text())["teams"]
        for t in board.values():
            for p in t["players"]:
                if p.get("pos"):
                    pos.add(p["n"], p["pos"])
    except Exception:
        pass
    master = NameIndex()
    try:
        lines = [l for l in (ROOT / "data" / "master_roster.csv").read_text().splitlines()
                 if l.strip() and not l.lstrip().startswith("#")]
        for r in csv.DictReader(lines):
            if r.get("player") and r.get("pos"):
                master.add(r["player"], r["pos"].strip())
    except Exception:
        pass

    rows = rows_from(meta, heads, master, pos)
    if not season or len(rows) < MIN_PLAYERS:
        raise SystemExit(f"FAIL: {SRC.name} gave {len(rows)} players and season "
                         f"{season!r}; refusing to replace the search index")
    OUT.write_text(json.dumps({"season": season, "players": rows},
                              separators=(",", ":")))
    kb = round(OUT.stat().st_size / 1024)
    print(f"wrote {OUT.name}: {len(rows)} players for {season}, {kb}KB, "
          f"{sum(1 for x in rows if x['t'] in STATUS_LABEL.values())} labelled "
          f"FA/Waivers/Retired")
    for x in rows[:5]:
        print(f"  #{x['r']:<3} {x['n']:24} {x['t']:4} {x['p']:8} {x['s']}")


if __name__ == "__main__":
    main()
