"""Rebuild FINISHED seasons whose saved board lost players, as BOARD_REV copies.

    /opt/anaconda3/bin/python3 -u scripts/rebuild_history.py --dry-run
    /opt/anaconda3/bin/python3 -u scripts/rebuild_history.py --seasons 1999-00 2003-04
    /opt/anaconda3/bin/python3 -u scripts/rebuild_history.py            # every season with a gap

    # the salary tables alone (an hour for every season), then the boards from them
    ... rebuild_history.py --salaries-only --partial-dir DIR --seasons 1984-85 ... 2025-26
    ... rebuild_history.py --reuse-salaries --partial-dir DIR --seasons 1984-85 ... 2025-26
    # a postseason never built here (no board to compare with)
    ... rebuild_history.py --new-boards --playoffs-only --seasons 2022-23

WHY. Until 2026-12-11 a finished season from 2000-01 on dropped every player
no salary source priced, and the Basketball-Reference salary scrape that
should have priced them swallowed its own rate-limit error, so a throttled
run cached a partial table as complete (1998-99 kept 246 salaries, 2003-04
173, 1999-00 none). Measured against the league's own stats feed, 2,338
player-seasons from 1996-97 to 2024-25 were missing, 760 of them over 500
minutes: Tim Duncan, Grant Hill and Chris Webber's 1999-00, Amar'e
Stoudemire's and Gilbert Arenas' 2003-04, Aaron Gordon's and JJ Redick's
2017-18. The playoff boards had the same gap. utils now keeps an unpriced
player in a finished season (keeps_unpriced_players) and never caches a
partial salary table (scrape_bref_salaries); this script applies that to the
seasons already saved.

WHAT IT DOES, per season, regular season and playoffs:
  1. scrapes every team's Basketball-Reference salary table, 3.5 s apart, and
     saves it when every team answered (a table still short goes to
     --partial-dir, never the cache). A name two team pages price differently
     is kept per team (utils.bref_salary_table). A 429 stops the whole run:
     the site jails an IP for about an hour.
  2. rebuilds the season with utils._build_raw_live. The network is limited to
     basketball-reference.com at the socket: ESPN is read from its cached copy
     (utils.fetch_salaries serves the cache when a fetch returns nothing), and
     HoopsHype and Spotrac are never called.
  3. compares the rebuild with the board production serves now, and refuses
     to write it unless nobody vanished, the rows and priced rows did not
     fall, and no player present in both moved by more than MAX_SCORE_MOVE.
     The one league-relative input to a Barrett Score is the season's
     games-weighted TS%, so restoring players moves the others a little and
     never much.
  4. writes raw_<season>_[playoff_p4_]v7_<BOARD_REV>.parquet beside the plain
     file. utils._raw_disk_path prefers it, and Render seeds it because the
     name is new (it seeds a file only when its NAME is missing).

It never touches the live season, a DATA_REV file or the pooled parquets: the
pool picks the copies up on its next rebuild (build_all_seasons_combined).
Snapshot cache/ and data/ before a run and compare after, as for any builder.
"""
from __future__ import annotations

import argparse
import os
import socket
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

ALLOWED_HOSTS = {"www.basketball-reference.com", "basketball-reference.com",
                 "localhost", "127.0.0.1", "::1"}
REFUSED: set = set()
FIRST = "1996-97"          # the default run: earlier seasons come from
                           # Basketball-Reference's per-game tables and were
                           # never short of players (name them with --seasons)
MAX_SCORE_MOVE = 0.75      # Barrett Score points, for a player in both boards


def restrict_network() -> None:
    """Refuse every host but Basketball-Reference, before anything can call out."""
    for var in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy", "ALL_PROXY", "all_proxy"):
        os.environ.pop(var, None)
    real = socket.getaddrinfo

    def guarded(host, *a, **k):
        h = (host.decode() if isinstance(host, bytes) else str(host or "")).lower().rstrip(".")
        if h in ALLOWED_HOSTS:
            return real(host, *a, **k)
        REFUSED.add(h)
        raise OSError(f"rebuild_history: network to {h!r} refused")
    socket.getaddrinfo = guarded


import pandas as pd  # noqa: E402

import utils  # noqa: E402


def lock_down() -> None:
    """The run's network policy, applied in main() and never at import, so a
    test can import this module without its process losing the network or two
    of utils' fetchers."""
    restrict_network()
    utils.fetch_hoopshype_salaries = lambda season: {}      # never; robots.txt
    utils.fetch_spotrac_salaries = lambda season: {}        # live season only anyway


def season_list() -> list:
    return sorted(s for s in utils.SEASONS if s >= FIRST and s != utils.SEASONS[0])


def plain_path(season: str, playoffs: bool) -> Path:
    key = season.replace("-", "_")
    if playoffs:
        return utils.CACHE_DIR / f"raw_{key}_playoff_{utils.PLAYOFF_VERSION}_{utils.FORMULA_VERSION}.parquet"
    return utils.CACHE_DIR / f"raw_{key}_{utils.FORMULA_VERSION}.parquet"


def rev_path(season: str, playoffs: bool, rev: str) -> Path:
    p = plain_path(season, playoffs)
    return p.with_name(f"{p.stem}_{rev}{p.suffix}")


def served_board(season: str, playoffs: bool):
    """(path, frame) of the board production serves today: the newest BOARD_REV
    copy that exists (b2 over b1), else the plain file."""
    for n in range(int(utils.BOARD_REV.lstrip("b")), 0, -1):
        p = rev_path(season, playoffs, f"b{n}")
        if p.exists():
            return p, pd.read_parquet(p)
    p = plain_path(season, playoffs)
    return (p, pd.read_parquet(p)) if p.exists() else (None, None)


def feed(season: str, playoffs: bool) -> pd.DataFrame:
    tag = "_playoff" if playoffs else ""
    f = utils.CACHE_DIR / f"league_stats_{season.replace('-', '_')}{tag}.parquet"
    return pd.read_parquet(f) if f.exists() else pd.DataFrame()


def keys(names) -> set:
    out = set()
    for n in names:
        out.update(utils.name_keys(utils.normalize(str(n))))
    return out


def gap(season: str, playoffs: bool) -> int:
    """Players in the league's feed with no row on the served board."""
    f = feed(season, playoffs)
    _, board = served_board(season, playoffs)
    if f.empty or board is None:
        return 0
    have = keys(utils._apply_name_canon(board.copy())["Player"])
    canon = utils._name_canon_map()
    return int(sum(1 for n in f["PLAYER_NAME"]
                   if not set(utils.name_keys(utils.normalize(canon.get(str(n), str(n))))) & have))


def salary_table(season: str, partial_dir: Path | None = None) -> tuple:
    """(table, teams whose page never answered) from Basketball-Reference's
    team pages, one retry for the teams that did not answer. Saved to
    bref_salaries_<season>.pkl when every team answered, even a team whose
    page has no salary table (Basketball-Reference has no record for it, and
    asking again changes nothing: utils.scrape_bref_team_rows); a table still
    short goes to `partial_dir` (never the cache) for --reuse-salaries, laid
    over what the cache kept. A 429 raises utils.BrefRateLimited and stops the
    run."""
    time.sleep(utils.BREF_REQUEST_GAP_S)          # after the previous season's last request
    rows, missing = utils.scrape_bref_team_rows(season)
    if missing and missing != ["(team list)"]:
        time.sleep(30)
        more, missing = utils.scrape_bref_team_rows(season, abbrs=missing)
        rows.update(more)
    no_table = sorted(t for t, r in rows.items() if not r)
    if no_table:
        print(f"[{season}] Basketball-Reference has no salary table for "
              f"{', '.join(no_table)} (their pages answered)", flush=True)
    table = utils.bref_salary_table(rows)
    path = utils._dc_path(f"bref_salaries_{season}.pkl")
    if rows and not missing:
        utils._pkl_save(path, table)
        _record(partial_dir, season, "complete", missing, path, no_table)
        return table, missing
    try:
        prev = utils._pkl_load(path) if path.exists() else {}
    except Exception:
        prev = {}
    table = {**prev, **table}
    if partial_dir is not None and table:
        partial_dir.mkdir(parents=True, exist_ok=True)
        utils._pkl_save(partial_dir / f"bref_salaries_{season}.pkl", table)
        _record(partial_dir, season, "partial", missing, partial_dir / f"bref_salaries_{season}.pkl",
                no_table)
    return table, missing


def _sha1(path: Path) -> str:
    import hashlib
    return hashlib.sha1(path.read_bytes()).hexdigest()


def _record(partial_dir: Path | None, season: str, kind: str, missing: list, path: Path,
            no_table: list = ()) -> None:
    """Note in `partial_dir`/manifest.json which table THIS scrape saved for
    `season`, with its content hash, so --reuse-salaries reuses only that
    table: never one that merely looks recent, or was put back over it."""
    if partial_dir is None:
        return
    import json
    partial_dir.mkdir(parents=True, exist_ok=True)
    f = partial_dir / "manifest.json"
    try:
        m = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except Exception:
        m = {}
    m[season] = {"kind": kind, "missing": list(missing), "no_table": list(no_table),
                 "at": time.time(), "sha1": _sha1(path)}
    f.write_text(json.dumps(m, indent=1, sort_keys=True), encoding="utf-8")


def saved_table(season: str, partial_dir: Path | None):
    """The table a --salaries-only run recorded for `season` in
    `partial_dir`/manifest.json in the last 24 hours: the cache's complete
    one, or the partial one in `partial_dir`. None otherwise. A table's age
    alone proves nothing: the cache held tables from 02:24 the same morning,
    scraped before names were kept per team, that would have priced the
    1998-99 Clipper with the Spur's salary again."""
    import json
    if partial_dir is None:
        return None
    f = partial_dir / "manifest.json"
    try:
        entry = json.loads(f.read_text(encoding="utf-8")).get(season) if f.exists() else None
    except Exception:
        entry = None
    if not entry or time.time() - float(entry.get("at", 0)) > 86_400:
        return None
    path = (utils._dc_path(f"bref_salaries_{season}.pkl") if entry.get("kind") == "complete"
            else partial_dir / f"bref_salaries_{season}.pkl")
    if not path.exists() or _sha1(path) != entry.get("sha1"):
        return None                    # not the bytes the scrape recorded (replaced, restored)
    return utils._pkl_load(path), list(entry.get("missing") or [])


def rebuild(season: str, playoffs: bool, table: dict) -> pd.DataFrame:
    """_build_raw_live with its write captured and this season's salary table
    handed in, so nothing is written before the comparison."""
    captured = {}
    real_write, real_bref = utils._atomic_to_parquet, utils.fetch_bref_salaries

    def capture(df, path):
        if Path(path).name.startswith("raw_"):
            captured["df"] = df.copy()
            return None
        return real_write(df, path)
    utils._atomic_to_parquet = capture
    utils.fetch_bref_salaries = lambda s: dict(table) if s == season else real_bref(s)
    try:
        out = utils._build_raw_live(season, playoffs)
    finally:
        utils._atomic_to_parquet, utils.fetch_bref_salaries = real_write, real_bref
    return captured.get("df", out)


def _keyed(df: pd.DataFrame, repeated=None, on_one_team=None) -> pd.DataFrame:
    """A row key: the name, or name and team where a name repeats in the season
    (2007-08 had two Marcus Williams; joined on the name alone, each was
    compared with the other and read as a 5.5-point move). `repeated` names
    repeat in EITHER board: a board whose namesakes were one row (Basketball-
    Reference's tables before v4) keys its one row by team too, so it meets
    the rebuild's row for the same man and the other reads as added.
    `on_one_team` names repeat on one team in either board (1988-89
    Washington's two Charles Joneses), and add the games played: the merged
    row's games are one man's, so it meets him and not the other."""
    dup = df["Player"].duplicated(keep=False)
    if repeated is not None:
        dup = dup | df["Player"].isin(repeated)
    team = df["Team"].astype(str) if "Team" in df else pd.Series("", index=df.index)
    key = df["Player"] + " | " + team
    if on_one_team and "GP" in df:
        gp = pd.to_numeric(df["GP"], errors="coerce").fillna(-1).astype(int).astype(str)
        key = key.where(~df["Player"].isin(on_one_team), key + " | " + gp + " games")
    return df.assign(_k=df["Player"].where(~dup, key))


def _pairs_on_one_team(*frames) -> set:
    """Names that two rows of one board give the same team."""
    out = set()
    for f in frames:
        if f is not None and "Team" in f:
            k = f["Player"].astype(str) + " | " + f["Team"].astype(str)
            out |= set(f.loc[k.duplicated(keep=False), "Player"])
    return out


def compare(old: pd.DataFrame | None, new: pd.DataFrame) -> dict:
    """What the rebuild changes against the served board. `old` None is a
    season with no board yet (a postseason never built here): only the
    rebuild's own shape is measured. A rebuild that returned nothing (the
    feed and Basketball-Reference both empty) is reported, never compared."""
    if new is None or not len(new) or "Player" not in new.columns:
        return {"empty": True, "rows": (0 if old is None else len(old), 0), "priced": (0, 0),
                "vanished": [], "added": 0, "max_move": 0.0, "worst": None, "salary_changed": 0}
    if old is not None:
        # names repaired first: the boards built from Basketball-Reference before
        # utils._html_text spell Gheorghe Muresan "MureÈ\x99an", and the rebuild,
        # which reads the repaired table, is the same player, not a stranger
        old = utils._apply_name_canon(utils.bref_names_repaired(old.copy()))
        repeated = (set(old["Player"][old["Player"].duplicated()])
                    | set(new["Player"][new["Player"].duplicated()]))
        pairs = _pairs_on_one_team(old, new)
        old = _keyed(old, repeated, pairs)
        new = _keyed(new, repeated, pairs)
    else:
        new = _keyed(new)
    priced_new = int((pd.to_numeric(new["salary"], errors="coerce").fillna(0) > 0).sum())
    if old is None:
        return {"empty": False, "new_board": True, "rows": (0, len(new)), "priced": (0, priced_new),
                "vanished": [], "added": len(new), "max_move": 0.0, "worst": None,
                "salary_changed": 0, "teams": int(new["Team"].nunique()) if "Team" in new else 0}
    o, n = set(old["_k"]), set(new["_k"])
    both = old.merge(new, on="_k", suffixes=("_o", "_n"))
    move = (both["barrett_score_n"] - both["barrett_score_o"]).abs()
    sal_o = pd.to_numeric(both["salary_o"], errors="coerce").fillna(0)
    sal_n = pd.to_numeric(both["salary_n"], errors="coerce").fillna(0)
    return {
        "empty": False,
        "rows": (len(old), len(new)),
        "priced": (int((pd.to_numeric(old["salary"], errors="coerce").fillna(0) > 0).sum()),
                   priced_new),
        "vanished": sorted(o - n),
        "added": len(n - o),
        "max_move": float(move.max()) if len(move) else 0.0,
        "worst": (both.loc[move.idxmax(), "_k"] if len(move) else None),
        "salary_changed": int(((sal_o > 0) & ((sal_n - sal_o).abs() > 1)).sum()),
        # priced on the served board, unknown on the rebuild: a COUNT of priced
        # rows can rise while a player loses his salary
        "lost_price": sorted(both.loc[(sal_o > 0) & (sal_n <= 0), "_k"]),
        # a player whose id the rebuild changes: expected for namesakes given
        # their own ids (data/bref_player_ids.csv), a finding anywhere else
        "id_changed": (sorted(f"{k} {int(a)}->{int(b)}" for k, a, b in
                              zip(both["_k"], both["PLAYER_ID_o"], both["PLAYER_ID_n"])
                              if pd.notna(a) and pd.notna(b) and int(a) != int(b))
                       if {"PLAYER_ID_o", "PLAYER_ID_n"} <= set(both.columns) else []),
        "salary_moves": (sorted(f"{k} {a:,.0f}->{b:,.0f}" for k, a, b in zip(both["_k"], sal_o, sal_n)
                                if a > 0 and b > 0 and abs(a - b) > 1)),
    }


def verdict(c: dict) -> list:
    why = []
    if c.get("empty"):
        return ["the rebuild returned no players (feed and Basketball-Reference both empty)"]
    if c.get("new_board"):
        # No board to compare with: hold a new postseason to its own shape.
        if c["rows"][1] < 150 or c.get("teams", 0) != 16:
            why.append(f"a new postseason board of {c['rows'][1]} rows and {c.get('teams')} teams")
        return why
    if c["vanished"]:
        why.append(f"{len(c['vanished'])} vanished: {c['vanished'][:5]}")
    if c["rows"][1] < c["rows"][0]:
        why.append(f"rows fell {c['rows'][0]} -> {c['rows'][1]}")
    if c["priced"][1] < c["priced"][0]:
        why.append(f"priced rows fell {c['priced'][0]} -> {c['priced'][1]}")
    if c.get("lost_price"):
        why.append(f"{len(c['lost_price'])} lost a salary: {c['lost_price'][:5]}")
    if c["max_move"] > MAX_SCORE_MOVE:
        why.append(f"{c['worst']} moved {c['max_move']:.2f} points")
    return why


def carry_forward() -> None:
    """A season with an older BOARD_REV copy and none under the current one
    would fall back to its PLAIN file, which for 2025-26 is the board Render
    built itself (347 players; see utils.BOARD_REV). Carry the newest older
    copy forward verbatim."""
    import shutil
    n = int(utils.BOARD_REV.lstrip("b"))
    for older in range(n - 1, 0, -1):
        for f in sorted(utils.CACHE_DIR.glob(f"raw_*_b{older}.parquet")):
            target = f.with_name(f.name.replace(f"_b{older}.parquet", f"_{utils.BOARD_REV}.parquet"))
            if not target.exists():
                shutil.copy2(f, target)
                print(f"carried {f.name} forward as {target.name}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seasons", nargs="*", help="default: every finished season from 1996-97 with a gap")
    ap.add_argument("--dry-run", action="store_true", help="measure the gaps only: no network, no writes")
    ap.add_argument("--no-write", action="store_true", help="rebuild and compare, write nothing")
    ap.add_argument("--regular-only", action="store_true")
    ap.add_argument("--playoffs-only", action="store_true")
    ap.add_argument("--salaries-only", action="store_true",
                    help="scrape and save the salary tables, rebuild nothing")
    ap.add_argument("--partial-dir", type=Path, default=None,
                    help="where a salary table some team never answered is kept for --reuse-salaries")
    ap.add_argument("--reuse-salaries", action="store_true",
                    help="use a salary table saved in the last 24 hours instead of re-scraping")
    ap.add_argument("--new-boards", action="store_true",
                    help="also build a listed season that has no board yet (a postseason never built here)")
    ap.add_argument("--force", action="store_true",
                    help="write a board the checks refused, AFTER reading why (logged as FORCED)")
    args = ap.parse_args()
    lock_down()
    import requests

    import re
    for s in (args.seasons or []):
        # one season per argument: a shell that does not split a variable
        # (zsh) hands every season over as ONE, which ran 1973-74 under a
        # 23-season name on 2026-12-11
        if not re.fullmatch(r"\d{4}-\d{2}", s):
            raise SystemExit(f"not a season: {s!r}")
    seasons = args.seasons or season_list()
    kinds = [False, True]
    if args.regular_only:
        kinds = [False]
    if args.playoffs_only:
        kinds = [True]
    if args.salaries_only:
        work = [(s, None) for s in seasons if s != utils.SEASONS[0]]
    else:
        work = [(s, p) for s in seasons for p in kinds
                if s != utils.SEASONS[0]
                and (plain_path(s, p).exists() or (args.new_boards and args.seasons))]
        if not args.seasons:
            work = [(s, p) for s, p in work if gap(s, p) > 0]
        print(f"BOARD_REV {utils.BOARD_REV}; {len(work)} boards to rebuild:", flush=True)
        for s, p in work:
            print(f"  {s}{' playoffs' if p else ''}: {gap(s, p)} feed players missing", flush=True)
    if args.dry_run:
        return 0

    tables: dict = {}
    failed = []
    partial: list = []
    try:
        for season, playoffs in work:
            label = f"{season}{' playoffs' if playoffs else ''}"
            try:
                if season not in tables:
                    saved = saved_table(season, args.partial_dir) if args.reuse_salaries else None
                    tables[season] = saved or salary_table(season, args.partial_dir)
                    t, miss = tables[season]
                    named = {k: v for k, v in t.items()
                             if not str(k).startswith(utils.BREF_SALARY_ID_KEY)}
                    n_ids = len(t) - len(named)
                    split = sum(1 for v in named.values()
                                if isinstance(v, dict) and len({x for x in v.values() if x > 0}) > 1)
                    print(f"[{season}] salaries: {len(named)} names from Basketball-Reference"
                          f"{f' ({n_ids} by player id)' if n_ids else ''}"
                          f"{', ' + str(split) + ' that team pages price differently' if split else ''}"
                          f"{'; no answer from ' + ', '.join(miss) if miss else ', every team answered'}",
                          flush=True)
                    if miss and playoffs is None:
                        partial.append((season, miss))
                if playoffs is None:
                    continue
                if tables[season][1] and not args.force:
                    # Render seeds a board's NAME once: one priced from a
                    # partial table could never be replaced by a fuller one
                    print(f"[{label}] NOT WRITTEN: salary table partial "
                          f"(no answer from {', '.join(tables[season][1])})", flush=True)
                    failed.append((label, "partial salary table"))
                    continue
                path, old = served_board(season, playoffs)
                time.sleep(utils.BREF_REQUEST_GAP_S)      # the playoff rounds page, if any
                new = rebuild(season, playoffs, tables[season][0])
            except (RuntimeError, requests.RequestException, OSError) as e:
                # A 429 (utils.BrefRateLimited is a RuntimeError) or the
                # network itself: Basketball-Reference jails an IP that keeps
                # going, so the run stops here.
                print(f"[{label}] STOPPED: {type(e).__name__}: {e}", flush=True)
                failed.append((label, f"stopped: {type(e).__name__}"))
                break
            c = compare(old, new)
            why = verdict(c)
            print(f"[{label}] rows {c['rows'][0]} -> {c['rows'][1]} (+{c['added']}), priced "
                  f"{c['priced'][0]} -> {c['priced'][1]}, largest move {c['max_move']:.2f} "
                  f"({c['worst']}), {c['salary_changed']} salaries changed, "
                  f"from {path.name if path else 'no board'}", flush=True)
            for line in c.get("id_changed", []):
                print(f"[{label}]   id: {line}", flush=True)
            for line in c.get("salary_moves", []):
                print(f"[{label}]   salary: {line}", flush=True)
            if why and (not args.force or c.get("empty")):
                print(f"[{label}] NOT WRITTEN: {'; '.join(why)}", flush=True)
                failed.append((label, why))
                continue
            if why:
                print(f"[{label}] FORCED past: {'; '.join(why)}", flush=True)
            if not args.no_write:
                out = rev_path(season, playoffs, utils.BOARD_REV)
                utils._atomic_to_parquet(new, out)
                print(f"[{label}] wrote {out.name}", flush=True)
    finally:
        if not args.no_write and not args.salaries_only:
            carry_forward()
        if REFUSED:
            print("hosts refused:", sorted(REFUSED), flush=True)
        print(f"done: {len(work) - len(failed) - len(partial)} of {len(work)} "
              f"{'seasons' if args.salaries_only else 'boards'} OK", flush=True)
        for season, miss in partial:
            print(f"  PARTIAL {season}: no answer from {', '.join(miss)} (kept in --partial-dir only)",
                  flush=True)
        for label, why in failed:
            print(f"  NOT DONE {label}: {why}", flush=True)
    return 1 if failed else (2 if partial else 0)


if __name__ == "__main__":
    sys.exit(main())
