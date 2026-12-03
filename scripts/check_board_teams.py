#!/usr/bin/env python3
"""Find players the board puts on the wrong team, and overrides that have gone stale.

WHY THIS EXISTS. Kevin Porter Jr. signed with Orlando on 2026-11-25 and his own
player page went on reading "MIL" for three days. Nothing could have caught it:
315 tests passed, every roster invariant passed, and the live FA surfaces were
correct. It was found only because a human happened to remember the signing.

build_ranked_blended carries a player who has not played this season on the last
season he DID play, and a whole row moves together, so that row names the team he
played for THEN. For almost everyone that is still where he is. For a player who
changed teams without yet appearing in a game it is wrong, and the stats feed
cannot say so, because it has no row for him at all.

THREE CHECKS:
  1. CARRIED ROW ON A STALE TEAM -- a carried row whose team disagrees with his
     master_roster standard/two_way row and that has no data/team_corrections.csv
     entry. Either a missing correction or a stale roster row.
  2. STALE CORRECTION -- a data/team_corrections.csv row whose player now HAS a
     current-season stats row. The feed has an opinion again, and an override
     that outranks a live value is the Walter Clayton Jr. / Micah Peavy failure
     waiting to happen. Delete the row, or confirm the feed is the wrong one.
  3. UNRESOLVABLE CORRECTION -- a row naming nobody in master_roster, or a team
     that is not one of the 30.

free_agent rows are EXCLUDED from check 1 on purpose: a master_roster free_agent
row is filed under the team that holds his RIGHTS, not where he plays, so reading
it would put Chris Paul on Toronto. 28 of today's 38 disagreements are that shape.

READ-ONLY, DELIBERATELY. It must never call build_raw, build_ranked_blended or
build_ranked_projected: in bare mode a parquet past its TTL makes build_raw fall
through to _build_raw_live, which REWRITES the committed cache (utils.py:7128).
This replays the blend from the committed parquets instead, the same way
scripts/check_board_gp.py reads them directly.

Usage:  /opt/anaconda3/bin/python3 scripts/check_board_teams.py
Exit 1 if any hard failure (check 3), 0 otherwise. Checks 1 and 2 are warnings:
both need a human to decide which of the two disagreeing sources is right.
"""
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd                                            # noqa: E402
import utils                                                   # noqa: E402
from utils import NameIndex, normalize                         # noqa: E402

SEASON = utils.SEASONS[0]
ROSTERED = ("standard", "two_way")


def _read_raw(season):
    """build_raw's READ path only, never its rebuild path."""
    path = utils._raw_disk_path(season)
    df = pd.read_parquet(path)
    df["Player"] = df["Player"].astype(str).str.rstrip("*").str.strip()
    utils._apply_name_canon(df)
    return df


def _replay_blend():
    """utils.build_ranked_blended's row set, without calling it."""
    cur = _read_raw(SEASON)
    live = cur[cur["total_min"] >= utils.BLEND_MIN_MINUTES].copy()
    live["score_season"] = SEASON
    frames, taken, tracked = [live], NameIndex({n: True for n in live["Player"]}), None
    back_seasons = utils.SEASONS[1:1 + utils.BLEND_WALKBACK_SEASONS]
    for depth, back in enumerate(back_seasons):
        if depth and not utils._raw_disk_exists(back):
            continue
        try:
            old = _read_raw(back)
        except Exception:
            continue
        fresh = [taken.get(n) is None for n in old["Player"]]
        if depth:
            if tracked is None:
                tracked = NameIndex({n: True for n in utils.tracked_players()})
            fresh = [f and tracked.get(n) is not None for f, n in zip(fresh, old["Player"])]
        keep = old[fresh].copy()
        if not len(keep):
            continue
        keep["score_season"] = back
        frames.append(keep)
        for n in keep["Player"]:
            taken.add(n, True)
    return pd.concat([f for f in frames if len(f)], ignore_index=True)


def _master_roster():
    rows = [l for l in (ROOT / "data" / "master_roster.csv").read_text().splitlines()
            if not l.lstrip().startswith("#")]
    out = {}
    for r in csv.DictReader(rows):
        if r.get("player") and r.get("team"):
            out[normalize(r["player"])] = (r["team"].strip(),
                                           (r.get("kind") or "").strip(),
                                           r["player"].strip())
    return out


def main() -> int:
    blended = _replay_blend()
    master = _master_roster()
    corr = utils.team_corrections.__wrapped__()
    codes = set(blended["Team"].dropna().astype(str))

    stats = pd.read_parquet(ROOT / "cache" / f"league_stats_{SEASON.replace('-', '_')}.parquet")
    played = {normalize(str(n)): str(t) for n, t in
              zip(stats["PLAYER_NAME"], stats["TEAM_ABBREVIATION"])}

    carried = blended[blended["score_season"] != SEASON]
    print(f"board {len(blended)} rows ({len(blended) - len(carried)} live, "
          f"{len(carried)} carried) | {len(corr)} correction(s) | season {SEASON}\n")

    # ---- check 1: a carried row on a stale team, with no correction ----
    missing, excluded_fa = [], 0
    for _, row in carried.iterrows():
        n = normalize(str(row["Player"]))
        m = master.get(n)
        if not m:
            continue
        mteam, kind, disp = m
        if kind not in ROSTERED:
            if mteam != str(row["Team"]):
                excluded_fa += 1
            continue
        if utils.resolve_team_code(mteam, codes) == str(row["Team"]):
            continue
        if n in corr:
            continue                                   # already corrected
        missing.append((disp, str(row["Team"]), mteam, kind,
                        str(row["score_season"]), n in played))

    # ---- check 2: a correction whose player has played again ----
    stale = [(nk, t, played[nk]) for nk, t in sorted(corr.items()) if nk in played]

    # ---- check 3: a correction that resolves to nobody / nowhere ----
    broken = []
    for nk, t in sorted(corr.items()):
        if nk not in master:
            broken.append((nk, t, "names nobody in master_roster.csv"))
        elif t not in utils.TEAM_HEX:
            broken.append((nk, t, "not one of the 30 team codes"))
        elif master[nk][1] not in ROSTERED:
            broken.append((nk, t, f"master_roster kind is {master[nk][1]!r}, not standard/two_way"))
        elif master[nk][0] != t:
            broken.append((nk, t, f"contradicts master_roster, which says {master[nk][0]}"))

    if missing:
        print(f"  [WARN] {len(missing)} carried row(s) on a team master_roster disagrees with, "
              f"and no data/team_corrections.csv row:")
        for disp, bteam, mteam, kind, ss, has_played in sorted(missing):
            # HAS PLAYED means the live stats frame has no row for a player the
            # feed does cover, and the first cause to check is a MISSING SALARY,
            # not missing stats: dropna(subset=["salary"]) in _build_raw_live
            # deletes an unpriced player and the blend then carries last
            # season's row. Gabe Vincent sat here for five days on exactly that,
            # under a note calling it a coverage bug. See
            # utils._fill_salaries_from_roster. A correction row would hide it.
            tag = ("  <-- HAS PLAYED: his live row was dropped, probably for a "
                   "missing salary. Fix the price, not the team") if has_played else ""
            print(f"           {disp:<24} board={bteam:<4} master={mteam:<4} "
                  f"({kind}, carried from {ss}){tag}")
    else:
        print("  [PASS] every carried row's team agrees with master_roster or is corrected")
    print(f"  [INFO] {excluded_fa} free_agent row(s) disagree and are EXCLUDED by design "
          f"(their team is the rights holder, not where they play)")

    if stale:
        print(f"  [WARN] {len(stale)} correction(s) whose player now HAS a current-season "
              f"stats row, so the feed can speak for itself again:")
        # "The feed agrees" is NOT enough to call a row redundant. The feed is
        # one parquet and the board is another: a player can have a stats row
        # whose live BOARD row was still dropped (a missing salary, or a raw
        # build older than his debut), and then the board carries last season's
        # row and THIS correction is what keeps its team right. On 2026-12-03
        # Kevin Porter Jr. read "agrees, so the row is redundant"; deleting the
        # row on that advice put him straight back on Milwaukee under check 1.
        carried_now = {normalize(str(p)) for p in carried["Player"]}
        for nk, t, feed in stale:
            if nk in carried_now:
                verdict = (f"feed says {feed}, but the board still CARRIES an old row "
                           f"for him, so this row is STILL IN USE: keep it")
            elif t == feed:
                verdict = "agrees, so the row is redundant"
            else:
                verdict = f"DISAGREES, feed says {feed}"
            print(f"           {nk:<24} correction={t:<4} {verdict}")
    else:
        print("  [PASS] no correction is outranking a live stats row")

    if broken:
        print(f"  [FAIL] {len(broken)} unusable correction(s):")
        for nk, t, why in broken:
            print(f"           {nk:<24} team={t:<4} {why}")
        print("\nFAIL: data/team_corrections.csv has a row that cannot be trusted.")
        return 1

    print("  [PASS] every correction resolves to a rostered master_roster player and a real team")
    n_warn = (1 if missing else 0) + (1 if stale else 0)
    print(f"\nPASS: no unusable corrections, {n_warn} warning(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
