"""Build Basketball-Reference's per-game tables on disk, one row per PLAYER:
cache/bref_stats_v4_<season>[_playoff].parquet (utils.BREF_STATS_REV).

    /opt/anaconda3/bin/python3 -u scripts/build_bref_box_scores.py --seasons 1985-86 1986-87
    ... build_bref_box_scores.py --playoffs-only --seasons 2022-23 2023-24 2024-25
    ... build_bref_box_scores.py --html-dir DIR --seasons ...   # pages saved earlier, no network

WHY. These tables are the only box scores for every season before 1996-97,
and the source for a postseason whose league feed is refused or absent
(2003-04; 2022-23 to 2024-25). The v3 tables kept one row per NAME, so the
second player of a name in a season was dropped: 27 player-seasons from
1973-74 to 1995-96, among them the 1985-86 Kings' Eddie Johnson (18.7 points a
game). v4 keys a row by Basketball-Reference's own player id
(utils.parse_bref_per_game) and gives each player his own PLAYER_ID
(utils.bref_table_player_ids, data/bref_player_ids.csv).

WHAT IT DOES, per season and kind:
  1. reads the per-game page: from --html-dir (reg_<end year>.html or
     po_<end year>.html), else from Basketball-Reference, one page every 3.5
     seconds, the network limited to that site at the socket. A 429 stops the
     run at once.
  2. parses it and resolves every PLAYER_ID.
  3. compares it with the v3 table when there is one, and refuses to write
     unless every v3 row (name after the mojibake repair, team, games,
     points) is in it; prints each row it adds and each id that changes.
  4. writes the v4 parquet. A new NAME, so Render seeds it (it seeds a file
     only when its name is missing).
Nothing else is touched: the boards are rebuilt from these tables by
scripts/rebuild_history.py.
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
DELAY = 3.5


def restrict_network() -> None:
    """Refuse every host but Basketball-Reference, before anything can call out."""
    for var in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy", "ALL_PROXY", "all_proxy"):
        os.environ.pop(var, None)
    real = socket.getaddrinfo

    def guarded(host, *a, **k):
        h = (host.decode() if isinstance(host, bytes) else str(host or "")).lower().rstrip(".")
        if h in ALLOWED_HOSTS:
            return real(host, *a, **k)
        raise OSError(f"build_bref_box_scores: network to {h!r} refused")
    socket.getaddrinfo = guarded


import pandas as pd  # noqa: E402

import utils  # noqa: E402


def page_url(season: str, playoffs: bool) -> str:
    end_year = int(season[:4]) + 1
    kind = "playoffs" if playoffs else "leagues"
    return f"https://www.basketball-reference.com/{kind}/NBA_{end_year}_per_game.html"


def page_html(season: str, playoffs: bool, html_dir: Path | None) -> str:
    end_year = int(season[:4]) + 1
    if html_dir is not None:
        f = html_dir / f"{'po' if playoffs else 'reg'}_{end_year}.html"
        if not f.exists():
            raise FileNotFoundError(f"{season}{' playoffs' if playoffs else ''}: no saved page {f}")
        return f.read_text(encoding="utf-8")
    import requests
    r = requests.get(page_url(season, playoffs), headers={"User-Agent": utils._BREF_UA}, timeout=25)
    if r.status_code == 429:
        raise SystemExit(f"Basketball-Reference rate-limited {page_url(season, playoffs)}: stopping")
    if r.status_code != 200:
        raise RuntimeError(f"{season}: HTTP {r.status_code} for {page_url(season, playoffs)}")
    return utils._html_text(r)


def v3_table(season: str, playoffs: bool) -> pd.DataFrame:
    f = utils.CACHE_DIR / f"bref_stats_v3_{season}{'_playoff' if playoffs else ''}.parquet"
    return utils.bref_names_repaired(pd.read_parquet(f)) if f.exists() else pd.DataFrame()


def row_keys(df: pd.DataFrame) -> list:
    """(name and team as Basketball-Reference writes them, games, points) per row."""
    names = df["BREF_NAME"] if "BREF_NAME" in df.columns else df["PLAYER_NAME"]
    teams = df["BREF_TEAM"] if "BREF_TEAM" in df.columns else df["TEAM_ABBREVIATION"]
    return [(str(n), str(t), int(g), round(float(p), 1)) for n, t, g, p in
            zip(names, teams, df["GP"], df["PTS"])]


def build(season: str, playoffs: bool, html: str) -> tuple:
    """(table, report) for one season and kind; `report` lists what refuses
    the write under "refuse"."""
    new = utils.parse_bref_per_game(html)
    report = {"refuse": [], "added": [], "ids": [], "respelled": []}
    if new.empty:
        report["refuse"].append("the page has no per-game table")
        return new, report
    ids, names = utils.bref_table_identities(new, season)
    new.insert(0, "PLAYER_ID", ids)
    new["BREF_NAME"] = new["PLAYER_NAME"]
    new["PLAYER_NAME"] = names
    new["BREF_TEAM"] = new["TEAM_ABBREVIATION"]
    new["TEAM_ABBREVIATION"] = utils.bref_table_teams(new, season)
    report["respelled"] = [f"{a} -> {b}" for a, b in zip(new["BREF_NAME"], new["PLAYER_NAME"]) if a != b]
    if new["BREF_ID"].duplicated().any():
        report["refuse"].append("a player id appears twice")
    old = v3_table(season, playoffs)
    if len(old):
        have = set(row_keys(new))
        lost = [k for k in row_keys(old) if k not in have]
        if lost:
            report["refuse"].append(f"{len(lost)} v3 rows not in the new table: {lost[:5]}")
        was = set(row_keys(old))
        report["added"] = [k for k in row_keys(new) if k not in was]
        old_ids = {k: int(i) for k, i in zip(row_keys(old), old["PLAYER_ID"])}
        report["ids"] = [f"{k[0]} ({k[1]}) {old_ids[k]} -> {int(i)}"
                         for k, i in zip(row_keys(new), new["PLAYER_ID"])
                         if k in old_ids and old_ids[k] != int(i)]
    return new, report


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seasons", nargs="+", required=True)
    ap.add_argument("--regular-only", action="store_true")
    ap.add_argument("--playoffs-only", action="store_true")
    ap.add_argument("--html-dir", type=Path, default=None,
                    help="read pages saved earlier (reg_<end year>.html, po_<end year>.html), no network")
    ap.add_argument("--no-write", action="store_true")
    args = ap.parse_args()
    import re
    for s in (args.seasons or []):
        # one season per argument: a shell that does not split a variable
        # (zsh) hands every season over as ONE, which ran 1973-74 under a
        # 23-season name on 2026-12-11
        if not re.fullmatch(r"\d{4}-\d{2}", s):
            raise SystemExit(f"not a season: {s!r}")
    if utils.SEASONS[0] in args.seasons:
        # its table is the v3 file the nightly stages, read by name with
        # Basketball-Reference's codes (utils.bref_stats_path); this script
        # writes the finished seasons' v4 tables only
        raise SystemExit(f"{utils.SEASONS[0]} is the live season: its table is the nightly's")
    restrict_network()
    kinds = [False, True]
    if args.regular_only:
        kinds = [False]
    if args.playoffs_only:
        kinds = [True]
    work = [(s, p) for s in args.seasons for p in kinds]
    failed, fetched = [], 0
    for season, playoffs in work:
        label = f"{season}{' playoffs' if playoffs else ''}"
        if args.html_dir is None and fetched:
            time.sleep(DELAY)
        try:
            html = page_html(season, playoffs, args.html_dir)
            fetched += args.html_dir is None
            new, rep = build(season, playoffs, html)
        except (RuntimeError, ValueError, FileNotFoundError, OSError) as e:
            print(f"[{label}] FAILED: {type(e).__name__}: {e}", flush=True)
            failed.append(label)
            continue
        print(f"[{label}] {len(new)} players"
              + (f", {len(rep['added'])} not in v3" if rep["added"] else "")
              + (f", {len(rep['ids'])} ids changed" if rep["ids"] else ""), flush=True)
        for k in rep["added"]:
            print(f"[{label}]   added: {k}", flush=True)
        for line in rep["ids"]:
            print(f"[{label}]   id: {line}", flush=True)
        for line in rep["respelled"]:
            print(f"[{label}]   spelled as the season's league feed does: {line}", flush=True)
        recoded = sorted({f"{a}->{b}" for a, b in zip(new.get("BREF_TEAM", []), new["TEAM_ABBREVIATION"])
                          if a != b}) if "BREF_TEAM" in new.columns else []
        if recoded:
            print(f"[{label}]   team codes as the season's league feed writes them: {', '.join(recoded)}",
                  flush=True)
        if rep["refuse"]:
            print(f"[{label}] NOT WRITTEN: {'; '.join(rep['refuse'])}", flush=True)
            failed.append(label)
            continue
        if not args.no_write:
            out = utils.bref_stats_path(season, playoffs)
            utils._atomic_to_parquet(new, out)
            print(f"[{label}] wrote {out.name}", flush=True)
    print(f"done: {len(work) - len(failed)} of {len(work)} tables"
          + (f"; NOT DONE: {', '.join(failed)}" if failed else ""), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
