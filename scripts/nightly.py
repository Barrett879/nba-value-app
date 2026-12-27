"""The whole nightly refresh, as one command.

    /opt/anaconda3/bin/python3 -u scripts/nightly.py              # build + verify, stop
    /opt/anaconda3/bin/python3 -u scripts/nightly.py --commit     # ... and commit
    /opt/anaconda3/bin/python3 -u scripts/nightly.py --commit --push

Barrett will run this most nights until June, so every step that used to be a
hand-typed decision is in here, and every failure stops the run instead of
shipping. The steps, in the order they depend on each other:

  1 INGEST       games ESPN has and the lineup feed does not, rebuilt from ESPN
                 and registered
  2 PROVISIONAL  box scores for the dates where the stat feed is behind
  3 BUMP         per_game, defense_blend and DATA_REV, plus the reader literals
                 that have to move with them
  3b PBPSTATS    refresh the live season's player totals, which is where the
                 blend's charge counts come from (non-fatal if the feed is down)
  3d CONTRACTS   rebuild data/contract_years from the team pages (non-fatal);
                 runs BEFORE 3c so Next $ reads tonight's file, not last night's
  3c NEXT $      rebuild next season's contracts from Spotrac (non-fatal).
                 BEFORE the checks, not after: step 4 fails when that artifact
                 goes stale, so a builder downstream of it could never heal it
  4 BUILD        refresh_live_season.py: artifacts BEFORE board, and its five
                 checks
  5 VERIFY       the new revision against the previous one; nobody may vanish
  5b TEAM PAGES  re-join tonight's scores onto the verified rosters, for the
                 Trade Machine, Rosters and Redraft
  5c PLAYER HUB  recompute the homepage's projected contracts and Max tier
  5d SHARE META  rebuild the per-player SEO/share metadata every /?player=
                 landing page is titled and described from, then the site
                 search index from it (the index is non-fatal)
  5e SPLITS      rebuild the per-stint artifact Splits View reads (non-fatal)
  5f REDRAFT     rebuild the Redraft board's player pool (non-fatal)

  6 SHIP         stage exactly what changed, commit, push

Anything that fails after step 3 rolls the version bumps back and deletes the
half-built artifacts, so a failed night leaves the tree exactly as it found it
and the live site untouched.

Why each guard is here, so nobody removes one as noise:

  Versions are bumped by this script because doing it by hand is five edits
  across four files and getting one wrong ships a file production will never
  read (/data seeds a cache only when the FILENAME is missing).

  The verify step compares against the previous revision because on 2026-10-28
  a blocked salary endpoint deleted all twelve Washington players and every
  automated check still passed. Row counts and team counts are the only things
  that noticed.

  Nothing is staged with `git add -A`. The repo carries ~240 churning cache
  files and an untracked 121MB pbpstats directory.
"""
from __future__ import annotations
import argparse, datetime as dt, json, re, shutil, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Every data check refresh_live_season runs EXCEPT check_cache_seeding, which
# cannot pass until the new files are staged. Kept in one place because the
# resume path and the did-only-seeding-fail gate both have to mean the same
# set, and they drifted apart once already.
DATA_CHECKS = (
    ("scripts/check_defense_source.py", "defence really is the blend"),
    ("scripts/check_board_gp.py", "games played vs the schedule"),
    ("scripts/check_next_contracts.py", "Next $ is populated"),
    ("scripts/check_season_surfaces.py", "no team dropped from the pool"),
    ("scripts/check_contract_years.py", "both contract artifacts agree"),
)
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
PY_ = sys.executable

# Files whose version literal has to move together. A bump that lands in the
# builder but not the reader writes a file nothing opens.
VERSIONED = {
    "per_game": [("scripts/build_per_game.py", r'^VERSION = "v(\d+)"'),
                 ("pages/Rankings.py",
                  r"per_game_\{season_key\.replace\('-', '_'\)\}_v(\d+)\.json"),
                 # app.py's hub reads the same artifact. Added 2026-10-30 WITH
                 # that reader: a literal this script does not know about is a
                 # reader that silently stops opening anything the next time the
                 # builder moves.
                 ("app.py",
                  r"per_game_\{_HUB_SEASON\.replace\('-', '_'\)\}_v(\d+)\.json"),
                 # The trade card's per-game line. Added 2026-11-02 WITH that
                 # reader, for the same reason app.py is here: a literal this
                 # script does not know about is a reader that silently stops
                 # opening anything the next time the builder moves, and the
                 # card would fall back to last season for the whole league
                 # without raising.
                 ("pages/Trade_Machine.py",
                  r"per_game_\{SEASONS\[0\]\.replace\('-', '_'\)\}_v(\d+)\.json"),
                 # The depth chart's "has he played this season" test. Added
                 # 2026-11-30 WITH that reader, same reason as the two above.
                 # This one fails QUIETLY in a particular way if it is missed:
                 # the loader swallows the error and emits no gp_cur at all, so
                 # every chart silently reverts to the old order instead of
                 # raising.
                 ("pages/Rosters.py",
                  r"per_game_\{_CUR\.replace\('-', '_'\)\}_v(\d+)\.json"),
                 # The Redraft board's "Today" per-game line. Added 2026-12-10
                 # WITH that reader, for the same reason as the rest.
                 ("pages/Redraft.py",
                  r"per_game_\{SEASONS\[0\]\.replace\('-', '_'\)\}_v(\d+)\.json"),
                 # utils.live_per_game_table: Search's 2026-27 row and its
                 # Score Breakdown. Added 2026-12-27 WITH that reader, for the
                 # same reason as the rest; missed, the next bump would send
                 # Search back to the feed, which is empty on Render.
                 ("utils.py",
                  r"per_game_\{season\.replace\('-', '_'\)\}_v(\d+)\.json")],
    "defense_blend": [("scripts/build_defense_blend.py", r'^VERSION = "v(\d+)"'),
                      ("utils.py",
                       r"defense_blend_\{season\.replace\('-', '_'\)\}_v(\d+)\.json")],
    "DATA_REV": [("utils.py", r'^DATA_REV = "r(\d+)"')],
}


def sh(args, label, check=True):
    print(f"\n--- {label} " + "-" * max(0, 58 - len(label)))
    r = subprocess.run([PY_, "-u", *args], cwd=ROOT)
    if check and r.returncode:
        raise RuntimeError(f"{label} exited {r.returncode}")
    return r.returncode == 0


def newest_revision(pattern_dir: Path, stem: str, exclude: Path | None = None):
    """(revision number, path) of the highest-numbered <stem>_r<N>.pkl, or None.

    Ordered by the NUMBER in the name, not by mtime: a git checkout or a
    shutil.copy2 can hand an old artifact a new timestamp, and r9 sorts after
    r40 as a string.
    """
    best = None
    rx = re.compile(re.escape(stem) + r"_r(\d+)\.pkl$")
    for f in pattern_dir.glob(f"{stem}_r*.pkl"):
        m = rx.search(f.name)
        if not m or (exclude is not None and f == exclude):
            continue
        n = int(m.group(1))
        if best is None or n > best[0]:
            best = (n, f)
    return best


def days_old(f: Path) -> float:
    try:
        return (dt.datetime.now() - dt.datetime.fromtimestamp(f.stat().st_mtime)).days
    except OSError:
        return -1.0


def read_versions() -> dict:
    out = {}
    for key, sites in VERSIONED.items():
        vals = set()
        for rel, pat in sites:
            txt = (ROOT / rel).read_text()
            hits = re.findall(pat, txt, re.M)
            if not hits:
                raise RuntimeError(f"no version literal for {key} in {rel}")
            vals |= set(hits)
        if len(vals) > 1:
            raise RuntimeError(f"{key} disagrees across files: {sorted(vals)}")
        out[key] = int(vals.pop())
    return out


def write_versions(target: dict) -> None:
    """Rewrite every site for every key. All or nothing per file."""
    for key, sites in VERSIONED.items():
        for rel, pat in sites:
            p = ROOT / rel
            txt = p.read_text()
            n = int(target[key])
            new = re.sub(pat,
                         lambda m: m.group(0).replace(m.group(1), str(n)),
                         txt, flags=re.M)
            if new != txt:
                p.write_text(new)


def board_summary(path: Path) -> dict | None:
    import pandas as pd
    if not path.exists():
        return None
    d = pd.read_parquet(path)
    # Players are compared through NameIndex, not as raw strings. A name is not
    # a player: on 2026-11-01 this gate rolled the night back reporting that
    # Bobby Portis, Terrence Shannon Jr., Bogoljub Markovic and Karim Lopez had
    # "vanished", when in fact the board had been carrying Portis and Shannon
    # TWICE each under two spellings with their games split across the rows
    # (Portis 3 GP + 3 GP, Shannon 3 GP + 4 GP), and the rebuild merged each
    # into one complete row -- 6 GP and 7 GP -- while Markovic and Lopez moved
    # off synthetic negative ids onto real ones with their diacritics restored.
    # Nobody was lost; duplicate PLAYER_IDs went 2 to 0. Comparing raw strings
    # makes every spelling repair look like a disappearance and blocks it.
    #
    # A genuinely dropped player still fires, because he matches nothing under
    # NameIndex either. The tolerance collapses spelling variants and nothing
    # else.
    from utils import NameIndex as _NI
    _idx = _NI({str(n): str(n) for n in d["Player"].dropna()})
    return {"rows": len(d), "teams": sorted(d["Team"].dropna().unique()),
            "players": set(d["Player"].dropna()), "_index": _idx,
            "salaries": {str(a): float(b) for a, b in zip(d["Player"], d["salary"])
                         if b is not None and b == b}}


def team_games_report(season: str) -> str:
    """Whether the feed the build read carried each team's own games count.

    The provisional merge reads a team's games off the stats site's team
    totals (TEAM_GP, written by utils._league_stats_live and checked by
    utils._attach_team_gp). When those totals fail their checks the column is
    left off, and so it is in a file written before the column existed. The
    merge then falls back to reading teams off their players, which can fold
    in a published game a second time between two teams that both lack an
    every-game player. This says which happened. It describes the file, not
    why: the fetch that wrote it logs that, and it may be a background
    refresh rather than the build. Read from the parquet on disk, like
    provisional_report, and for the same reason.
    """
    import pandas as pd
    import utils
    path = utils._dc_path(f"league_stats_{season.replace('-', '_')}.parquet")
    feed = pd.read_parquet(path) if path.exists() else None
    if feed is None or feed.empty:
        return "not measured: no stat feed on disk"
    counts = utils.feed_team_games(feed)
    exact = sorted(t for t, (_n, x) in counts.items() if x)
    if len(exact) == len(counts):
        return f"the stats site's own count for all {len(counts)} teams"
    if not exact:
        return (f"read off the players for all {len(counts)} teams: the feed on "
                f"disk carries no team totals (the fetch that wrote it predates "
                f"them, or logged why it left them off)")
    return (f"the stats site's own count for {len(exact)} of {len(counts)} teams; "
            f"players for " + ", ".join(sorted(set(counts) - set(exact))))


def bref_team_games_report(season: str) -> str:
    """Whether Basketball-Reference's table on disk carries each team's own
    games count (TEAM_GP: games started over five, utils._bref_team_games).

    Render cannot reach the stats site, so its live board merges against
    this table, fetched there with the same code, every time it rebuilds. A
    team without the count falls back to its players' floor and the opponent
    rule, and nothing else says so: _bref_team_games refuses a team in
    silence (a blank starts cell, starts that do not divide by five, a page
    whose layout changed). Read from the file the nightly refreshes and
    stages.
    """
    import pandas as pd
    import utils
    path = utils.bref_stats_path(season)
    table = pd.read_parquet(path) if path.exists() else None
    if table is None or table.empty:
        return "not measured: no Basketball-Reference table on disk"
    counts = utils.feed_team_games(table)
    exact = sorted(t for t, (_n, x) in counts.items() if x)
    if len(exact) == len(counts):
        return f"starts over five for all {len(counts)} teams"
    if not exact:
        return (f"read off the players for all {len(counts)} teams: the table on "
                f"disk carries no starts count (written before it existed, or "
                f"the page's starts did not add up)")
    return (f"starts over five for {len(exact)} of {len(counts)} teams; players for "
            + ", ".join(sorted(set(counts) - set(exact))))


def provisional_report(board: Path, season: str) -> str:
    """How many board players carry a game the stat feed has not published.

    Informational, never a gate. Late at night the feed really is behind, and
    this counts the night's provisional games. On a morning run, with the feed
    caught up, every player it counts has a game counted twice: a new fault,
    or, on a night the team totals were not attached (team_games_report), a
    game between two teams that both lack an every-game player, which the
    merge cannot settle off players alone (utils._provisional_blocks_in_feed).
    On 2026-12-22 it would have read 32 (CLE, IND and ORL, each player a game
    over a feed that had every one of those games): the double count that
    function fixed, which no check could see because every check read a
    team's games the way the merge did.

    It reads the feed's parquet from disk, never fetch_league_stats: that is
    memoised for an hour in this process, and step 2's call can hand back the
    copy from before the refresh the build itself read, which would count
    every player in the newly published games as unpublished.
    """
    import pandas as pd
    import utils
    path = utils._dc_path(f"league_stats_{season.replace('-', '_')}.parquet")
    feed = pd.read_parquet(path) if path.exists() else None
    if feed is None or feed.empty or "GP" not in feed.columns:
        return "not measured: no stat feed to compare against"
    have = dict(zip(feed["PLAYER_ID"], pd.to_numeric(feed["GP"], errors="coerce")))
    b = pd.read_parquet(board)
    teams: dict = {}
    for pid, team, gp in zip(b["PLAYER_ID"], b["Team"],
                             pd.to_numeric(b["GP"], errors="coerce")):
        h = have.get(pid)
        extra = gp - h if h is not None and h == h else gp   # unknown to the feed: all of them
        if extra == extra and extra > 0:
            teams[team] = teams.get(team, 0) + 1
    n = sum(teams.values())
    if not n:
        return "0 players carry a game the stat feed has not published"
    return (f"{n} player(s) carry a game the stat feed has not published: "
            + ", ".join(f"{t} {c}" for t, c in sorted(teams.items())))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--commit", action="store_true", help="stage and commit when every check passes")
    ap.add_argument("--push", action="store_true", help="push too (implies --commit)")
    ap.add_argument("--days", type=int, default=4, help="how far back to look for unpublished box scores")
    args = ap.parse_args()
    if args.push:
        args.commit = True

    import logging
    logging.disable(logging.WARNING)
    import utils
    import def_lib as L
    logging.disable(logging.NOTSET)
    season = utils.SEASONS[0]
    key = season.replace("-", "_")

    print(f"NIGHTLY  {season}   {dt.date.today().isoformat()}")

    # ---- 1 INGEST ------------------------------------------------------
    espn, feed, missing = L.feed_gap(season)
    print(f"\nESPN has {sum(espn.values()) // 2} completed games; "
          f"the lineup feed has {sum(feed.values()) // 2}")
    if missing:
        print(f"  {len(missing)} not in the lineup feed, rebuilding from ESPN")
        sh(["scripts/espn_lineupopp.py", "backfill"], "backfill lineups")
        import importlib
        importlib.reload(L)
        espn, feed, missing = L.feed_gap(season)
        if missing:
            print(f"\nSTOPPING: {len(missing)} game(s) still missing after the "
                  f"backfill: {missing[:6]}")
            return 1
    else:
        print("  lineup feed is complete")

    # The other direction, which nothing checked until 2026-11-20. `missing` is
    # a ONE-WAY set difference, so a feed holding MORE than ESPN never tripped
    # anything: eleven games sat in it twice for weeks while the line above
    # printed the symptom every night ("ESPN has 226 completed games; the
    # lineup feed has 233") and the blend logged "2-20 team games" for a league
    # whose busiest team had played 16. Fifteen of thirty teams carried an
    # inflated defensive sample, Houston's by 25%.
    surplus = L.feed_surplus(season)
    if surplus:
        print(f"\nSTOPPING: the lineup feed holds {len(surplus)} game(s) ESPN "
              f"does not report as completed: {surplus[:6]}")
        print("  That is a game counted TWICE in the defensive blend, a "
              "preseason or cancelled fixture, or a feed for the wrong season. "
              "d_lebron is 0.818 of the blend and barrett_score is built on it, "
              "so this is not cosmetic.")
        return 1
    print(f"  no surplus: every one of the {sum(espn.values()) // 2} feed games "
          f"is a completed ESPN game")

    # ---- 2 PROVISIONAL -------------------------------------------------
    # Only the dates where the stat feed is actually behind. The merge is
    # self-superseding, so an extra date is harmless, but a missed one means a
    # team's players sit a game short of every other surface on the page.
    # feed_gp comes from utils.feed_team_games, the reader the merge uses: the
    # stats site's own team count where the feed's parquet carries one. Until
    # 2026-12-22 this was each team's busiest player, so a team where nobody
    # had played every game always looked a game behind, and the merge folded
    # that game in a second time.
    import pandas as pd
    src = utils.fetch_league_stats(season)
    feed_gp = {t: n for t, (n, _exact) in utils.feed_team_games(src).items()}
    played = L.espn_completed(season)
    cutoff = (dt.date.today() - dt.timedelta(days=args.days)).strftime("%Y%m%d")
    behind = sorted({d for (a, h, _k), d in played.items() if d >= cutoff and (
        feed_gp.get(utils.resolve_team_code(a, set(feed_gp)), 0) < espn.get(a, 0)
        or feed_gp.get(utils.resolve_team_code(h, set(feed_gp)), 0) < espn.get(h, 0))})
    if behind:
        print(f"\nthe stat feed is behind on {len(behind)} date(s): {behind}")
        for d in behind:
            iso = f"{d[:4]}-{d[4:6]}-{d[6:]}"
            sh(["scripts/fetch_provisional_box_scores.py", iso, "--write"],
               f"provisional box scores {iso}")
    else:
        print("\nthe stat feed has every completed game; no provisional rows needed")

    # ---- 3 BUMP --------------------------------------------------------
    before = read_versions()

    # Re-running must not bump again. A nightly job gets re-run: the network
    # drops, something is inspected, the operator adds --commit. If THIS
    # round's artifacts are already built and not yet committed, the build has
    # happened and only the shipping is left.
    def built_and_unshipped(v: dict) -> bool:
        files = [ROOT / "cache" / f"raw_{key}_{utils.FORMULA_VERSION}_r{v['DATA_REV']}.parquet",
                 ROOT / "cache" / f"per_game_{key}_v{v['per_game']}.json",
                 ROOT / "cache" / f"defense_blend_{key}_v{v['defense_blend']}.json"]
        if not all(f.exists() for f in files):
            return False
        tracked = subprocess.run(
            ["git", "ls-files", "--error-unmatch", str(files[0].relative_to(ROOT))],
            cwd=ROOT, capture_output=True)
        return tracked.returncode != 0        # exists on disk, not yet committed

    resuming = built_and_unshipped(before)
    after = before if resuming else {k: v + 1 for k, v in before.items()}
    print("\n--- bump " + "-" * 54)
    if resuming:
        print(f"  this round is already built at per_game v{after['per_game']}, "
              f"defense_blend v{after['defense_blend']}, DATA_REV r{after['DATA_REV']}")
        print("  not bumping again; verifying and shipping what is on disk")
    else:
        for k in before:
            print(f"  {k:<14} {before[k]} -> {after[k]}")
    # The board to compare against is the newest COMMITTED one, which on a
    # resume is not the file _rev_path now resolves to.
    prev_board = None
    for cand in sorted((ROOT / "cache").glob(f"raw_{key}_{utils.FORMULA_VERSION}_r*.parquet"),
                       key=lambda f: int(re.search(r"_r(\d+)\.parquet$", f.name).group(1)),
                       reverse=True):
        if int(re.search(r"_r(\d+)\.parquet$", cand.name).group(1)) < int(after["DATA_REV"]):
            prev_board = cand
            break
    prev = board_summary(prev_board) if prev_board else None
    if prev_board:
        print(f"  comparing against {prev_board.name}")
    if not resuming:
        write_versions(after)

    new_files = [ROOT / "cache" / f"raw_{key}_{utils.FORMULA_VERSION}_r{after['DATA_REV']}.parquet",
                 ROOT / "cache" / f"all_seasons_0_{utils.FORMULA_VERSION}_r{after['DATA_REV']}.parquet",
                 ROOT / "cache" / f"all_seasons_500_{utils.FORMULA_VERSION}_r{after['DATA_REV']}.parquet",
                 ROOT / "cache" / f"per_game_{key}_v{after['per_game']}.json",
                 ROOT / "cache" / f"defense_blend_{key}_v{after['defense_blend']}.json"]

    def rollback(why: str) -> int:
        print(f"\nROLLING BACK: {why}")
        if resuming:
            print("  (resumed run: versions were already in place, leaving them)")
            return 1
        write_versions(before)
        for f in new_files:
            if f.exists():
                f.unlink()
                print(f"  removed {f.name}")
        print("  versions restored; the tree and the live site are untouched")
        return 1

    # ---- 3b PBPSTATS PLAYER TOTALS -------------------------------------
    # cache/pbpstats/player_<season>.json is where the defensive blend gets
    # "Charge Fouls Drawn", so it has to be refreshed BEFORE the build.
    #
    # It was not in this script until 2026-11-05, and its fetcher skipped any
    # season whose file already existed -- right for the ten finished seasons
    # it also caches, silently wrong for the live one. The file sat at its
    # 2026-10-24 state, TWO GAMES in, for twelve days: the league's charge total
    # read 23 all that time, and the blend's own damping took that as "nobody
    # draws charges" rather than "this file stopped counting".
    #
    # A failed refresh is NOT fatal. Stale beats empty here as everywhere else:
    # the old file still has real counts, and a night should not be lost
    # because one third-party endpoint was down.
    if not resuming:
        try:
            if not sh(["scripts/exp_pbp_seasons.py"], "pbpstats player totals",
                      check=False):
                print("  WARNING: the LIVE season's player totals did not refresh. "
                      "Charge counts will be whatever the last good fetch left.")
        except Exception as e:
            print(f"  WARNING: pbpstats player totals raised "
                  f"{type(e).__name__}: {e}; continuing on the existing file")

    # ---- 3d CONTRACT YEARS ---------------------------------------------
    # data/contract_years_<season>.csv is what the Trade Machine and /Rosters
    # read for every contract-length chip. It was built from Spotrac, Spotrac
    # began answering 403 on 2026-11-18, and NOTHING ELSE REBUILT IT: by
    # 2026-11-30 it disagreed with the nightly next_contracts artifact about 17
    # players, so the site showed Stephen Curry on an expiring deal while
    # Rankings showed him $55.7M for 2027-28, and still had Kawhi Leonard on the
    # Clippers four months after the trade. The rebuild lives here, upstream of
    # the check in DATA_CHECKS that compares the two, for the same reason 3c
    # sits upstream of check_next_contracts: a check whose repair step runs
    # after it can only ever report, never heal.
    #
    #
    # IT RUNS BEFORE 3c (moved 2026-12-03). check_contract_years compares the
    # OPTION TYPE of the two contract artifacts now, and 3c takes a type from
    # this file whenever its source carries none (every Spotrac build). Run
    # after 3c, Next $ read LAST night's file and this step then rewrote it
    # from tonight's pages, so a $10M+ option change landing between the two
    # would fail the check and roll the whole night back over a timing gap.
    # Nothing here reads the next_contracts artifact, so the order is free.
    #
    # NON-FATAL. It is a 30-page scrape of a site that can rate-limit, and the
    # committed file is stale-but-present rather than absent if it fails. The
    # check downstream is what decides whether tonight ships.
    try:
        if sh(["scripts/build_contract_years.py", "--write"],
              "contract years", check=False):
            print("  contract years rebuilt")
        else:
            print("  WARNING: contract years did not rebuild; the committed "
                  "file stands. check_contract_years decides from here.")
    except Exception as e:
        print(f"  WARNING: build_contract_years raised {type(e).__name__}: {e}")

    # ---- 3c NEXT CONTRACTS ----------------------------------------------
    # cache/next_contracts_<espn_year>_v7_<DATA_REV>.pkl is the Next $ column.
    # Its LIVE derivation cannot work during a season: it calls
    # fetch_salaries(espn_year + 1) and ESPN only publishes a season's salaries
    # once that season has begun, so from October to the following autumn it
    # returns zero rows. Every run of this script prints
    #
    #   next-year contracts refresh looked partial (4 entries, flags=True) ...
    #
    # which is not a fault; it is that derivation failing exactly as designed
    # while the stale-beats-empty guard holds the column up. The COMMITTED
    # artifact is the only real source, and nothing scheduled rebuilt it:
    # build_next_contracts.py existed from 2026-10-27 and was run by hand once,
    # while check_next_contracts.py ran nightly and only counted rows, so a
    # seventeen-day-old file passed every time.
    #
    # Seventeen days was enough to matter. The first rebuild dropped five
    # players whose team options had been DECLINED at the 2026-10-31 rookie
    # option deadline -- Nikola Topic was being advertised as owed $7.48M next
    # season while Spotrac's own page read "UFA / $7.5M", a cap hold on a free
    # agent -- and moved two more onto RFA holds.
    #
    # WHY HERE AND NOT AFTER VERIFY, where the other artifact builders live:
    # step 4 runs check_next_contracts, which now FAILS when this artifact's
    # rebuild stamp is older than a week. A builder placed after that check
    # could never clear a stale stamp, so the first night the gate fired the
    # nightly would roll back before reaching the one step that heals it, and
    # every night after would do the same. Forever. Unlike team_pages, the hub
    # and share_meta, this artifact is not scored off the board -- it comes
    # from Spotrac and a committed CSV -- so nothing ties it to verify, and a
    # rollback leaves behind a file that is independently correct.
    #
    # Non-fatal: it scrapes 30 Spotrac pages, the committed artifact stays
    # valid if that fails, and losing the whole refresh over it would be worse
    # than running a day behind. The builder refuses to write on any failed
    # team page, any implausibly small salary, fewer than 200 entries, or a pkl
    # that does not read back. The 7-day floor in check_next_contracts is what
    # catches the step going quiet, and with 3b upstream of it that floor can
    # always be cleared by the next run.
    # after['DATA_REV'], never utils.DATA_REV: step 3 rewrote utils.py on disk,
    # but this process imported utils BEFORE that, so the module constant here
    # is still the PREVIOUS revision. The builder runs as a subprocess and does
    # see the new value, so a stale name here would stage the wrong files and
    # ship a DATA_REV bump with nothing committed under the new name -- the
    # failure the bump comment in utils.py warns about in capitals.
    nc_year = utils.season_to_espn_year(season)
    nc_rev = f"r{after['DATA_REV']}"
    nc_paths = [utils.CACHE_DIR / f"next_contracts_{nc_year}_v7_{nc_rev}.pkl",
                utils.CACHE_DIR / f"next_contracts_{nc_year}_v7_{nc_rev}.stamp.json",
                utils.CACHE_DIR / f"next_contracts_{nc_year}_v7.pkl"]
    try:
        nc_built = sh(["scripts/build_next_contracts.py", "--write"],
                      "next contracts", check=False)
    except Exception as e:
        print(f"  WARNING: build_next_contracts raised {type(e).__name__}: {e}")
        nc_built = False
    if not nc_built and not nc_paths[0].exists():
        # check_next_contracts says, in its own words, that its 7-day threshold
        # is "deliberately loose" so "one night of Spotrac being down ages the
        # stamp without stopping anything". That intent was defeated by the
        # revisioned filename: when the scrape fails there is no stamp under
        # the NEW revision, and the check fails on ABSENCE on night one, long
        # before the age gate it was supposed to reach. On 2026-11-18 Spotrac
        # answered 403 on all 30 team pages and the whole refresh rolled back
        # over a column that was one day behind.
        #
        # The artifact already degrades, through _rev_path's un-revisioned
        # floor. The stamp had no floor. So carry BOTH forward, which keeps the
        # pair together: a stamp that ships without the artifact it names
        # asserts a freshness that is not on disk, and that is its own FAIL.
        #
        # built_at is COPIED UNCHANGED. It records when the builder RAN, and
        # re-dating it here would hand the age gate a fresh number for work
        # nobody did, turning the one check that measures staleness into a
        # check that manufactures the appearance of freshness. Only `artifact`
        # and `data_rev`, which name the file, are rewritten.
        # nc_prev, not prev: `prev` is the PREVIOUS BOARD SUMMARY, bound at the
        # top of main() and read by step 5 VERIFY to find dropped players.
        # Shadowing it here made that step raise TypeError on a tuple, after
        # the build had already written its artifacts and past the point
        # rollback() could undo them.
        nc_stem = f"next_contracts_{nc_year}_v7"
        nc_prev = newest_revision(utils.CACHE_DIR, nc_stem, exclude=nc_paths[0])
        nc_prev_stamp = (utils.CACHE_DIR / f"{nc_stem}_r{nc_prev[0]}.stamp.json"
                         if nc_prev else None)
        if nc_prev and nc_prev_stamp.exists():
            rev, src = nc_prev
            try:
                stamp = json.loads(nc_prev_stamp.read_text())
                stamp["artifact"] = nc_paths[0].name
                stamp["data_rev"] = nc_rev
                shutil.copyfile(src, nc_paths[0])
                nc_paths[1].write_text(json.dumps(stamp, indent=1, sort_keys=True))
                print(f"  next contracts did not rebuild; carried r{rev} forward "
                      f"to {nc_paths[0].name} (built_at {stamp.get('built_at')} "
                      f"kept, so the 7-day gate still measures the real build)")
            except Exception as e:
                print(f"  WARNING: could not carry r{nc_prev[0]} forward "
                      f"({type(e).__name__}: {e}); check_next_contracts will "
                      f"refuse the commit")
        else:
            print(f"  WARNING: next contracts did not rebuild and there is no "
                  f"previous revision with a stamp to carry forward. "
                  f"check_next_contracts will refuse the commit.")
    print(f"  (expecting {nc_paths[0].name})")

    # ---- 4 BUILD -------------------------------------------------------
    try:
        if resuming:
            print("\n--- build + checks " + "-" * 44)
            print("  already built; re-running the checks only")
            ok = all(sh([c], lbl, check=False) for c, lbl in DATA_CHECKS)
        else:
            ok = sh(["scripts/refresh_live_season.py"], "build + checks", check=False)
    except Exception as e:
        return rollback(f"build raised {type(e).__name__}: {e}")
    if not ok:
        # check_cache_seeding cannot pass until the new files are staged, so a
        # failure here is expected and is the ONLY one that is.
        #
        # Deciding that used to be a single re-run of check_defense_source: if
        # defence passed, the run concluded that seeding was the only failure
        # and shipped. That is a proxy that does not measure the thing it
        # gates. On 2026-10-31 check_board_gp FAILED, defence passed, and the
        # nightly committed and pushed while printing "the only failure was
        # check_cache_seeding". The board happened to be right and the
        # SCHEDULE was stale, so nothing bad shipped, which is luck and not a
        # design.
        #
        # So re-run every data check and require all of them. Slower by the
        # cost of four read-only scripts, on a path that only runs when
        # something has already failed.
        failed = [lbl for c, lbl in DATA_CHECKS
                  if subprocess.run([PY_, "-u", c], cwd=ROOT,
                                    capture_output=True).returncode != 0]
        if failed:
            return rollback("data check(s) failed: " + ", ".join(failed))
        print("\n  (the only failure was check_cache_seeding, which cannot pass "
              "until the new files are staged; every data check re-run and passed)")

    # ---- 5 VERIFY ------------------------------------------------------
    print("\n--- verify against the previous revision " + "-" * 22)
    new = board_summary(new_files[0])
    if new is None:
        return rollback("no board was written")
    if prev is None:
        print("  no previous revision to compare against")
    else:
        # Resolved through the NEW board's index, so a rename or a merge is not
        # a loss. See board_summary.
        gone_p = sorted(n for n in prev["players"] if new["_index"].get(n) is None)
        gone_t = sorted(set(prev["teams"]) - set(new["teams"]))
        moved = [(n, prev["salaries"][n], new["salaries"][n])
                 for n in prev["salaries"]
                 if n in new["salaries"]
                 and abs(prev["salaries"][n] - new["salaries"][n]) > 1]
        print(f"  rows      {prev['rows']} -> {new['rows']}  ({new['rows'] - prev['rows']:+d})")
        print(f"  teams     {len(prev['teams'])} -> {len(new['teams'])}")
        print(f"  dropped   {len(gone_p)} player(s), {len(gone_t)} team(s)")
        print(f"  salaries  {len(moved)} existing player(s) re-priced")
        if gone_t:
            return rollback(f"team(s) {gone_t} vanished from the board")
        if gone_p:
            print("            " + ", ".join(gone_p[:10]))
            return rollback(f"{len(gone_p)} player(s) vanished from the board")
        if moved:
            for n, a, b in sorted(moved, key=lambda x: -abs(x[1] - x[2]))[:5]:
                print(f"            {n}: {a:,.0f} -> {b:,.0f}")
    # Read it on a morning run: the feed is caught up then, so anything but 0
    # is a game counted twice. See provisional_report.
    try:
        print(f"  provisional  {provisional_report(new_files[0], season)}")
    except Exception as e:                                           # noqa: BLE001
        print(f"  provisional  not measured ({type(e).__name__}: {e})")
    # Anything short of all teams means the merge fell back to reading teams
    # off their players for this build. See team_games_report. The second
    # line is the same question for Basketball-Reference's table, the one
    # Render's live board merges against (bref_team_games_report).
    try:
        print(f"  team games   {team_games_report(season)}")
    except Exception as e:                                           # noqa: BLE001
        print(f"  team games   not measured ({type(e).__name__}: {e})")
    try:
        print(f"  bref games   {bref_team_games_report(season)}")
    except Exception as e:                                           # noqa: BLE001
        print(f"  bref games   not measured ({type(e).__name__}: {e})")

    # ---- 5a ROSTER SPINE -----------------------------------------------
    # cache/team_rosters_2627.json is the roster every team page and trade card
    # is built from, and until 2026-11-19 NOTHING REBUILT IT. It had a writer,
    # scripts/export_fa_spreadsheet.py, but that is an offseason tool that
    # fills roster slots from the free-agency SIMULATION and writes a workbook
    # to ~/Downloads, so it could never be the nightly's roster step. The
    # comment below used to say this script "does not regenerate the ROSTER",
    # which was true and was the defect.
    #
    # Found 2026-11-19 at twenty days old: TWENTY signed players invisible on
    # the Trade Machine (every "Draft pick" row was a signed standard contract
    # by then) while their money stayed inside the team's payroll, Mason
    # Plumlee and Orlando Robinson on no card at all, and Nique Clifford still
    # on Sacramento after a trade to Oklahoma City.
    #
    # It runs BEFORE 5b, which refuses to build on a spine older than 14 days.
    # That ordering is the whole point: a fatal check whose only remedy lives
    # DOWNSTREAM of it arms itself, rolling back every night forever once it
    # first fires. See the 3c next_contracts note for the same lesson.
    #
    # Non-fatal, because it is a hand-edited file and the builder REFUSES
    # rather than writing a bad roster. A single bad night leaves the previous
    # spine in place and 5b's age gate is what stops that becoming permanent.
    try:
        if not sh(["scripts/build_roster_spine.py"], "roster spine", check=False):
            print("  WARNING roster spine not rebuilt; 5b will use the "
                  "previous one and refuse if it is over 14 days old")
    except Exception as e:
        print(f"  WARNING build_roster_spine raised {type(e).__name__}: {e}")

    # ---- 5b TEAM PAGES -------------------------------------------------
    # team_pages.json joins tonight's blended scores and market values onto the
    # verified roster, and Trade Machine, Rosters and Redraft all read it.
    #
    # It was NOT in this script until 2026-11-02, so every refresh moved the
    # board and left those three surfaces behind. On that date it was three
    # days old and all 18 players sampled off a Trade Machine board carried a
    # wrong score (Reaves -5.5, Luka +5.2), with the in-browser verdict summing
    # market values that were out by up to $7.5M a player.
    #
    # It runs AFTER verify, not with the build: it is scored off the board, so
    # rebuilding it before a rollback would leave it keyed to artifacts this
    # run then deletes. The ROSTER it joins onto comes from
    # cache/team_rosters_2627.json, rebuilt by step 5a immediately above; this
    # step REFUSES if that file is over 14 days old.
    try:
        if not sh(["scripts/build_team_pages.py"], "team pages", check=False):
            return rollback("build_team_pages failed")
    except Exception as e:
        return rollback(f"build_team_pages raised {type(e).__name__}: {e}")

    # ---- 5c PLAYER HUB -------------------------------------------------
    # cache/player_hub_pcv_v2.json is the homepage's projected contracts and
    # the Max tier. Like team_pages it is scored off the board, so it belongs
    # here, after verify, for the same rollback reason.
    #
    # It was not in this script either. Found on 2026-11-05 stamped
    # season=2025-26, built_at=2026-07-30: three months old, priced at the
    # WRONG CAP YEAR, and contradicting the live Contract Predictor by $30M on
    # the player Barrett happened to ask about. 450 players in ~70s, which is
    # cheap enough to do every night and far cheaper than the next time someone
    # has to work out why two pages disagree.
    try:
        if not sh(["scripts/build_player_hub.py"], "player hub", check=False):
            return rollback("build_player_hub failed")
    except Exception as e:
        return rollback(f"build_player_hub raised {type(e).__name__}: {e}")

    # ---- 5d SHARE META --------------------------------------------------
    # cache/share_meta.json is the title, meta description, crawlable body and
    # Person structured data for every /?player= landing page, which is what
    # Google and every link unfurl read. It is scored off the board and reads
    # 5c's hub for the predicted contract, so it belongs here, after both.
    #
    # It was NOT in this script until 2026-11-12 and had not been rebuilt since
    # 2026-07-14. Measured that night: 388 of 388 players' numbers disagreed
    # with the live board, 73 board players had no record at all, and 136
    # records described players no longer on the board. The public page for
    # Vucevic advertised "BOS, 19.7 Barrett Score, ranked #80, paid $21.5M"
    # against a board that said "ORL, -1.1, #423, $2.4M". Four months of every
    # player page contradicting the page it was describing.
    #
    # Fatal, not best-effort: the builder refuses to write below 98% board
    # coverage, so a failure here means it declined to publish a thin file and
    # the committed one is still the better of the two.
    try:
        if not sh(["scripts/build_share_meta.py"], "share meta", check=False):
            return rollback("build_share_meta failed")
    except Exception as e:
        return rollback(f"build_share_meta raised {type(e).__name__}: {e}")

    # The search box's index, cache/nav_search_v1.json, is built FROM the file
    # just written, so it carries the same population, scores, ranks and
    # roster statuses as the pages it opens. It was in no nightly until
    # 2026-12-07 and was still the 2025-26 build two months into 2026-27 (116
    # of 524 team labels out of date, every score and rank last season's).
    # Non-fatal, like 5e and 5f: it feeds one box, and the committed index
    # still opens the right pages, so it is not worth a night of the board.
    try:
        if not sh(["scripts/build_nav_search.py"], "nav search", check=False):
            print("  WARNING: build_nav_search failed; the search box keeps the "
                  "committed index until a night that builds it")
    except Exception as e:
        print(f"  WARNING: build_nav_search raised {type(e).__name__}: {e}")

    # ---- 5e SPLITS ------------------------------------------------------
    # pages/Rankings.py's Splits View reads a committed pickle and otherwise
    # falls back to thirty live NBA stats API calls, one per team. That
    # fallback cannot work on Render, where the stats API is unreachable: every
    # fetch returned None, the live builder handed back a DataFrame with NO
    # COLUMNS, and the page raised KeyError on ["total_min"], which production
    # showed as "this app has encountered an error". Reader and writer had also
    # drifted -- load_splits_from_disk wanted splits_<season>_<FORMULA>.pkl
    # while every committed file was splits_<season>.pkl -- so the disk branch
    # had been dead for EVERY season since the pages were split out.
    #
    # Non-fatal, deliberately. _rev_path falls back to the un-revisioned floor
    # file, so a night where the stats API is down degrades to stale-but-
    # present splits; losing the whole refresh over one view would be worse.
    # build_splits.py refuses to write anything short of all 30 teams, which is
    # the guard that matters: a partial artifact would be SERVED, silently,
    # with whole teams missing from the view and no error anywhere.
    splits_stem = f"splits_{key}_{utils.FORMULA_VERSION}"
    splits_path = ROOT / "cache" / f"{splits_stem}_r{after['DATA_REV']}.pkl"
    try:
        built = sh(["scripts/build_splits.py"], "splits", check=False)
    except Exception as e:
        print(f"  WARNING: build_splits raised {type(e).__name__}: {e}")
        built = False
    if not built and not splits_path.exists():
        # The old warning here said Splits View would "serve the previous
        # artifact through _rev_path's fallback". That was not true, and the
        # gap is wider than it sounds. _rev_path prefers <name>_<DATA_REV> and
        # otherwise falls back to the UN-REVISIONED <name>; it does NOT walk
        # back to the previous revision. On 2026-11-14 that floor file was a
        # week old. On Render it is worse still: /data seeds a filename ONCE,
        # so the floor there is frozen at whatever was seeded first and no
        # re-commit of it ever lands.
        #
        # So carry the newest existing revision forward under TONIGHT's name.
        # A revisioned filename is new, which is exactly the kind Render does
        # seed, so this is what actually makes "serves the previous artifact"
        # true. Nothing is invented: the splits genuinely did not change this
        # revision, because they could not be rebuilt.
        carried = newest_revision(ROOT / "cache", splits_stem, exclude=splits_path)
        if carried:
            rev, src = carried
            shutil.copyfile(src, splits_path)      # not copy2: let the mtime
            print(f"  splits did not rebuild; carried r{rev} forward to "       # say when this copy was made
                  f"{splits_path.name} (from {src.name}, built "
                  f"{days_old(src):.0f} day(s) ago)")
        else:
            floor = ROOT / "cache" / f"{splits_stem}.pkl"
            print(f"  WARNING: splits did not rebuild and there is no previous "
                  f"revision to carry forward. Production will fall back to "
                  f"{floor.name}"
                  + (f", built {days_old(floor):.0f} day(s) ago"
                     if floor.exists() else ", WHICH DOES NOT EXIST")
                  + ". check_cache_seeding will refuse the commit.")

    # ---- 5f REDRAFT POOL ------------------------------------------------
    # cache/redraft_pool_v1.json is the whole-league pool the Redraft board
    # drafts from. pages/Redraft.py reads it straight out of the repo, not
    # through _dc_path, so what is committed is what production serves.
    #
    # IT WAS NOT IN THIS SCRIPT, the same gap as team_pages and the player hub
    # before it. Found on 2026-11-19 last rebuilt 2026-10-20, a month old: it
    # had none of that month's signings and still offered Russell Westbrook,
    # Chris Paul, Kyle Lowry and Garrett Temple, all retired, as draftable at
    # about $3.9M each. The missing out-of-league filter was one defect and is
    # fixed in the builder; having no scheduled builder at all was the other,
    # and a filter with nothing to run it just rots differently.
    #
    # Here rather than with team_pages because it is cheap and reads the
    # PREVIOUS season's board (VALUE_SEASON), which tonight's refresh does not
    # touch; it needs the current master_roster, which step 3 does not change.
    #
    # Non-fatal, like splits: it feeds one page, the committed pool stays
    # valid if the build fails, and losing the whole refresh over one board
    # would be worse. A failure is loud in the log and the artifact simply
    # does not move.
    try:
        if not sh(["scripts/build_redraft_pool.py"], "redraft pool", check=False):
            print("  WARNING: build_redraft_pool failed; the committed pool "
                  "stays as it is and the Redraft board runs a night behind")
    except Exception as e:
        print(f"  WARNING: build_redraft_pool raised {type(e).__name__}: {e}")

    # ---- 6 SHIP --------------------------------------------------------
    paths = [str(f.relative_to(ROOT)) for f in new_files]
    # DERIVED from VERSIONED, not typed out again. This was a second hand-kept
    # list of the same files, and on 2026-10-31 the two drifted exactly as you
    # would expect: app.py was added to VERSIONED on the 30th, so the nightly
    # BUMPED its per_game literal and never STAGED it. Production kept the old
    # literal while the repo shipped the new artifact, so the hub's ladder read
    # a file nobody was writing any more: Luka's card said 5 games in its
    # header and showed his 4-game averages underneath, for two refreshes.
    # A file this script edits is a file this script ships.
    paths += sorted({site for sites in VERSIONED.values() for site, _rx in sites})
    paths += ["data/provisional_box_scores.csv", "cache/team_pages.json",
              "cache/team_rosters_2627.json",
              "cache/player_hub_pcv_v2.json", "cache/share_meta.json",
              "cache/nav_search_v1.json", "cache/redraft_pool_v1.json"]
    # Step 3d REBUILDS this one, so by the rule four lines up it has to ship.
    # It did not on the 2026-12-01 run, the first with that step: the builder
    # rewrote the file and the commit left it in the working tree. That night
    # it happened to produce an identical file, so nothing was lost -- but the
    # next contract to move would have been rebuilt, left unstaged, and then
    # VOUCHED FOR by check_contract_years, which runs after the rebuild and
    # would have passed on data that never shipped.
    # .exists() because step 3d is non-fatal, the same guard as splits below.
    paths += [f"data/contract_years_{key}.csv"
              for f in [ROOT / "data" / f"contract_years_{key}.csv"] if f.exists()]
    # Only if it exists: step 5e is non-fatal, so a night the stats API was
    # down has no new splits file and `git add` on a missing path fails the
    # whole commit. The un-revisioned floor file is staged too, for the one
    # run that first creates it.
    paths += [str(f.relative_to(ROOT)) for f in
              (splits_path,
               ROOT / "cache" / f"splits_{key}_{utils.FORMULA_VERSION}.pkl")
              if f.exists()]
    # Same .exists() guard, same reason: step 3b is non-fatal. The revisioned
    # pkl, its stamp and the one-time floor copy all ship together: the stamp
    # is the evidence the build ran, and one that shipped without the artifact
    # it names would assert a freshness that is not on disk -- which is why
    # check_next_contracts compares stamp["artifact"] against the filename the
    # reader resolves.
    #
    # CACHE_DIR, not ROOT/"cache": they are the same directory here and would
    # NOT be on a host with /data, where the builder writes to the disk and a
    # hardcoded repo path would silently stage nothing behind the .exists()
    # guard.
    paths += [str(f.relative_to(ROOT)) for f in nc_paths
              if f.exists() and ROOT in f.parents]
    extra = subprocess.run(["git", "diff", "--name-only", "--",
                            "cache/bref_stats_v3_" + season + ".parquet"],
                           cwd=ROOT, capture_output=True, text=True).stdout.split()
    paths += extra
    print("\n--- to stage " + "-" * 50)
    for p in paths:
        print(f"  {p}")
    if not args.commit:
        print("\nBuilt and verified. Re-run with --commit (and --push) to ship.")
        return 0

    subprocess.run(["git", "add", "--"] + paths, cwd=ROOT, check=True)
    staged = subprocess.run(["git", "diff", "--cached", "--name-only"], cwd=ROOT,
                            capture_output=True, text=True).stdout
    # Belt and braces for the above: nothing this run EDITED may be left
    # behind. Deriving the list makes the drift impossible; this makes it
    # visible if the derivation is ever wrong again.
    left = [f for f in subprocess.run(
        ["git", "diff", "--name-only"], cwd=ROOT,
        capture_output=True, text=True).stdout.split()
        if f in {site for sites in VERSIONED.values() for site, _rx in sites}]
    if left:
        return rollback("version literals bumped but not staged: " + ", ".join(left))
    private = re.search(r"(^|/)(agency_db\.py|private_pages/|data/player_agents|"
                        r"data/agency_contacts|cache/agent_contracts|"
                        r"scripts/build_agent_db\.py|scripts/audit_agents\.py)",
                        staged, re.M)
    if private:
        subprocess.run(["git", "reset"], cwd=ROOT)
        print("\nSTOPPING: a private agency file was staged. Nothing committed.")
        return 1
    print("\n  agency guard: clean")

    # check_cache_seeding was excluded from the fatal set at step 4 because it
    # "cannot pass until the new files are staged". That excuse has a LIFETIME
    # and it has now expired: everything this run built is in the index, and
    # the check reads the index (git ls-files), not the working tree. So ask
    # it again, and this time mean it.
    #
    # This is the same hole as the 2026-10-31 incident recorded at step 4, one
    # level up. There, "the only failure was check_cache_seeding" was decided
    # by a proxy, and a real check_board_gp failure shipped; the fix was to
    # re-run every OTHER check. But the excused check itself was still never
    # re-asked, and on 2026-11-14 the nightly bumped DATA_REV to r41 and
    # committed with cache/splits_2026_27_v7_r41.pkl never built, because the
    # stats API returned nothing ten times running. The check named that file
    # correctly during the run and the blanket explanation swallowed it.
    #
    # A check whose failure is routinely explained away has stopped being a
    # check.
    seed = subprocess.run([PY_, "-u", "scripts/check_cache_seeding.py"],
                          cwd=ROOT, capture_output=True, text=True)
    if seed.returncode != 0:
        print(seed.stdout[-3000:])
        # Unstage first: rollback() deletes the new artifacts, and leaving
        # them staged-as-added-but-missing would hand the next run a broken
        # index rather than the clean tree it promises.
        subprocess.run(["git", "reset", "-q"], cwd=ROOT)
        return rollback("check_cache_seeding still fails with everything "
                        "staged: production would ask for a file that exists "
                        "nowhere")
    print("  cache seeding: every file production will ask for is in the index")

    msg = (f"Refresh {season} through the {behind[-1] if behind else 'current'} slate\n\n"
           f"{sum(espn.values()) // 2} games in the feed, nothing missing. "
           f"Board {prev['rows'] if prev else '?'} -> {new['rows']} players across "
           f"{len(new['teams'])} teams, nobody dropped.\n\n"
           f"per_game v{after['per_game']}, defense_blend v{after['defense_blend']}, "
           f"DATA_REV r{after['DATA_REV']}. Built by scripts/nightly.py; all checks pass.\n\n"
           f"Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>\n")
    subprocess.run(["git", "commit", "-q", "-m", msg], cwd=ROOT, check=True)
    print("  committed")
    if args.push:
        subprocess.run(["git", "push", "origin", "main"], cwd=ROOT, check=True)
        print("  pushed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
