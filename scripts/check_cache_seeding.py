"""Will production find the caches it is about to go looking for?

    /opt/anaconda3/bin/python3 -u scripts/check_cache_seeding.py

Render's /data seeds a repo cache file only when that FILENAME is missing, and
it cannot rebuild from the network on a request path. So the moment
FORMULA_VERSION or DATA_REV changes, production starts asking for filenames
that may exist nowhere: not on its disk, because the name is new, and not in
the repo, if the rebuilt files were not committed in the same change.

That is not hypothetical. On 2026-10-25 a FORMULA_VERSION bump from v7 to v9
shipped with no v9 parquets, invalidating ~160 committed caches back to 1973-74
in one commit, and the live 2026-27 Rankings page served "No regular season
data" for twelve minutes.

Checks what is TRACKED IN GIT, not what is on disk. Local disk is exactly where
the missing files DO exist, because whoever bumped the version just built them,
which is why a gate that runs against the working tree cannot catch this.

Run it before any push that touches either constant. Exit code 1 on failure.
"""
from __future__ import annotations
import logging, re, subprocess, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
logging.disable(logging.WARNING)
import utils
logging.disable(logging.NOTSET)

FV, REV = utils.FORMULA_VERSION, utils.DATA_REV
LIVE = utils.SEASONS[0]


def tracked():
    out = subprocess.run(["git", "ls-files", "cache/"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    return {line.strip() for line in out.splitlines() if line.strip()}


# The two JSON artifacts are version-named by their OWN constants, not by
# FORMULA_VERSION or DATA_REV, and the readers spell that version as a literal.
# So the name production asks for lives in the READER, and the builder's
# constant only says what was last written. A bump to one and not the other is
# how the TOV and PF bars shipped empty on 2026-10-25: contents changed under a
# name production already had, so /data never reseeded.
ARTIFACTS = [
    # label, reader file, reader regex, builder file
    ("per_game", "pages/Rankings.py", r'per_game_\{season_key\.replace[^}]*\}_(v\d+)\.json',
     "scripts/build_per_game.py"),
    # Second reader of the SAME artifact: app.py's hub profile. It read the live
    # stats feed instead until 2026-10-30, which is blocked on Render, so five
    # of the seven profile rows were missing in production and present locally.
    ("per_game", "app.py", r'per_game_\{_HUB_SEASON\.replace[^}]*\}_(v\d+)\.json',
     "scripts/build_per_game.py"),
    # Third: utils.live_per_game_table, Search's 2026-27 row and its Score
    # Breakdown (2026-12-27; they read the feed, empty on Render, and then the
    # opening-night Basketball-Reference table on Render's disk).
    ("per_game", "utils.py", r'per_game_\{season\.replace[^}]*\}_(v\d+)\.json',
     "scripts/build_per_game.py"),
    ("defense_blend", "utils.py", r'defense_blend_\{season\.replace[^}]*\}_(v\d+)\.json',
     "scripts/build_defense_blend.py"),
]


def artifact_versions(label, reader, pattern, builder):
    """What the reader asks for, and what the builder last wrote."""
    hits = set(re.findall(pattern, (ROOT / reader).read_text()))
    built = re.search(r'^VERSION = "(v\d+)"', (ROOT / builder).read_text(), re.M)
    return hits, (built.group(1) if built else None)


def main():
    have = tracked()
    print(f"FORMULA_VERSION = {FV}   DATA_REV = {REV}   live season = {LIVE}\n")

    # The files that carry the CURRENT season, which _rev_path revisions.
    want = [f"cache/raw_{LIVE.replace('-', '_')}_{FV}_{REV}.parquet",
            f"cache/all_seasons_0_{FV}_{REV}.parquet",
            f"cache/all_seasons_500_{FV}_{REV}.parquet",
            # Splits View, added 2026-11-07 WITH the artifact it reads. Without
            # it this guard said "every cache production will look for is
            # committed" while the one file Splits View needs was not in the
            # list at all, and the page fell through to thirty live NBA stats
            # API calls that Render cannot make: a DataFrame with no columns,
            # then KeyError on ["total_min"], shown as "this app has
            # encountered an error". A reader this script does not know about
            # is a reader it cannot vouch for.
            f"cache/splits_{LIVE.replace('-', '_')}_{FV}_{REV}.pkl"]

    # The rookie-scale set, added 2026-11-20 after the live board proved it was
    # missing. Not revisioned by DATA_REV -- its name carries the season and the
    # reader's own cache_v -- so it was outside the list above and nothing
    # vouched for it. cache/rookie_scale_2026_27_v3.pkl had NEVER been
    # committed, and on Render the derive cannot run: it needs a live
    # PlayerIndex call. The failure path returns an EMPTY SET without saving,
    # so there was nothing on /data either and every page load re-tried and
    # re-failed. An empty rookie set is silent and wrong twice over: the Free
    # Agent Class page's "Include rookie-scale options" checkbox suppresses
    # nothing (57 rookie option years showed with the box unticked), and
    # _fa_status_from_sources' _missing() branch reads RFA off this set, so
    # four players (Olivier-Maxence Prosper, Kobe Brown, Jett Howard, Jordan
    # Hawkins) were published as UNRESTRICTED when they are restricted.
    #
    # cache_v comes from the reader's own signature, not a literal here: the
    # name production asks for lives in the reader, and a literal in this file
    # is one more thing that can drift out of step with it.
    import inspect
    _rs_v = (inspect.signature(utils.fetch_rookie_scale_players)
             .parameters["cache_v"].default)
    want += [f"cache/rookie_scale_{LIVE.replace('-', '_')}_v{_rs_v}.pkl"]

    # BOARD_REV copies of FINISHED seasons' boards. These exist because /data
    # seeds a filename once: production served a 2025-26 board of 347 players
    # that Render built itself, against the repo's 379, and no re-commit under
    # the same name could ever reach it. A copy that is written but not
    # TRACKED is the same bug wearing a new name, so the guard checks them.
    from utils import BOARD_REV
    want += sorted(f"cache/{f.name}" for f in
                   (ROOT / "cache").glob(f"raw_*_{BOARD_REV}.parquet"))

    # A league feed utils refuses (UNTRUSTED_LEAGUE_FEEDS) is replaced by
    # Basketball-Reference's table for the same season, and every reader of
    # that season goes to it: the career fast path, the legacy career loop,
    # the distributions. Missing on Render, fetch_bref_player_stats would
    # scrape Basketball-Reference on a request path (a 60-second sleep on a
    # 429) for any playoff career, where the refused feed had answered from
    # the repo (2003-04 playoffs, 2026-12-11).
    want += sorted(
        f"cache/{utils.bref_stats_path(season, kind == 'Playoffs').name}"
        for season, kind in utils.UNTRUSTED_LEAGUE_FEEDS)

    # The same for every finished season whose board is committed and whose
    # league feed is not: empty before 1996-97, absent for the 2022-23 to
    # 2024-25 postseasons (built from Basketball-Reference, 2026-12-11).
    # Search reads the table on a request path (utils.bref_box_scores_on_disk,
    # disk only) and shows 0.0 for every box score without it. One row per
    # PLAYER since v4 (utils.BREF_STATS_REV).
    import pandas as pd
    for f in sorted((ROOT / "cache").glob(f"raw_*_{FV}*.parquet")):
        m = re.match(rf"raw_(\d{{4}})_(\d{{2}})(_playoff_\w+?)?_{FV}(_\w+)?\.parquet$", f.name)
        if not m or f"cache/{f.name}" not in have:
            continue
        season, po = f"{m.group(1)}-{m.group(2)}", bool(m.group(3))
        if season == LIVE:
            continue
        feed = ROOT / "cache" / f"league_stats_{m.group(1)}_{m.group(2)}{'_playoff' if po else ''}.parquet"
        try:
            empty = (f"cache/{feed.name}" not in have) or pd.read_parquet(feed).empty
        except Exception:
            empty = True
        if empty:
            want.append(f"cache/{utils.bref_stats_path(season, po).name}")
    want = list(dict.fromkeys(want))

    bad = []
    print("files production will ask for once this lands:")
    for w in want:
        ok = w in have
        # _rev_path falls back to the unsuffixed name, so a missing revision
        # degrades to stale-but-present rather than to a rebuild -- as long as
        # that unsuffixed file is itself committed.
        legacy = w.replace(f"_{REV}.parquet", ".parquet")
        fb = (not ok) and legacy in have
        print(f"  {'ok  ' if ok else ('FALLS BACK' if fb else 'MISSING')}  {w}"
              + (f"   -> would serve stale {Path(legacy).name}" if fb else ""))
        if not ok and not fb:
            bad.append(w)

    print("\nversioned JSON artifacts (named by their own constant, not by DATA_REV):")
    for label, reader, pattern, builder in ARTIFACTS:
        asked, built = artifact_versions(label, reader, pattern, builder)
        if not asked:
            print(f"  CANNOT TELL  {label}: no version literal found in {reader}")
            bad.append(f"{label} version unreadable from {reader}")
            continue
        if len(asked) > 1:
            print(f"  INCONSISTENT  {label}: {reader} asks for {sorted(asked)}")
            bad.append(f"{label} readers disagree: {sorted(asked)}")
        for ver in sorted(asked):
            name = f"cache/{label}_{LIVE.replace('-', '_')}_{ver}.json"
            ok = name in have
            print(f"  {'ok  ' if ok else 'MISSING'}  {name}   <- {reader}")
            if not ok:
                bad.append(name)
        if built and built not in asked:
            # Half a bump. The builder wrote a name nothing reads, and the
            # readers keep asking for the old one, which production already has.
            print(f"  PARTIAL BUMP  {builder} writes {built} but {reader} "
                  f"reads {sorted(asked)}")
            bad.append(f"{label}: builder at {built}, reader at {sorted(asked)}")

    by_stem = {}
    for label, reader, pattern, builder in ARTIFACTS:
        asked, _ = artifact_versions(label, reader, pattern, builder)
        by_stem.setdefault(label, []).append((reader, sorted(asked)))
    for stem, readers in by_stem.items():
        vers = {tuple(v) for _, v in readers if v}
        if len(readers) > 1 and len(vers) > 1:
            detail = ", ".join(f"{r} asks {v}" for r, v in readers)
            print(f"  READERS DISAGREE  {stem}: {detail}")
            bad.append(f"{stem} readers disagree across files: {detail}")
        elif len(readers) > 1:
            print(f"  ok    {stem}: all {len(readers)} readers agree on "
                  f"{readers[0][1]}")

    # A formula bump also invalidates every historical season at once.
    hist = [f for f in have if f.startswith("cache/raw_") and f.endswith(".parquet")
            and f"_{FV}" in f and "playoff" not in f]
    print(f"\nhistorical caches committed at {FV}: {len(hist)}")
    if len(hist) < 20:
        print(f"  WARNING: only {len(hist)} seasons are committed at {FV}. A formula bump "
              f"invalidates every season, so each one production serves needs a {FV} file "
              f"in the repo or it will try to rebuild from the network.")
        bad.append(f"historical raw_*_{FV}.parquet set looks incomplete")

    if bad:
        print("\nFAIL: production would have nothing on disk and nothing in the repo for:")
        for b in bad:
            print(f"  {b}")
        print("\nBuild them locally and commit them IN THIS CHANGE, or revert the bump.")
        return 1
    print("\nPASS: every cache production will look for is committed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
