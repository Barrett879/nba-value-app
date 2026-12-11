"""Check a FINISHED season's league feed teams against Basketball-Reference,
and write the disagreements to data/season_team_corrections.csv.

    /opt/anaconda3/bin/python3 -u scripts/check_season_teams.py                  # every finished feed season, report only
    /opt/anaconda3/bin/python3 -u scripts/check_season_teams.py --seasons 2026-27 --write
    ... --html-dir DIR      # DIR/reg/NBA_<year>_per_game.html and DIR/po_pg/NBA_<year>_per_game.html

WHY. The NBA's stats feed gives each player the team he is on WHEN IT IS
DOWNLOADED, not the team he played for. A season fetched after the offseason
moved players put them on their new teams: 2024-25 had Desmond Bane at
Orlando, Kentavious Caldwell-Pope and Cole Anthony at Memphis, all three from
a June 2025 trade, and 2020-21 had Al Horford and Moses Brown at Boston and
Kemba Walker at Oklahoma City from the June 2021 one. A player traded while
hurt is put on a team he never played for too (Brandon Ingram at Toronto in
2024-25). 80 player-seasons from 1996-97 to 2025-26 named a team the player
never played for that year.

THE RULE. Only a team he NEVER played for that season is corrected. It becomes
the team he played the postseason for, when he did, else the last team on
Basketball-Reference's per-game table. A feed team he DID play for is left
alone: that table lists each team once, in the order of his first stint with
it, so a player who went back to an earlier team cannot be told from one who
left it. A first version also "corrected" 31 such rows to the table's last
team, and review found at least five of them wrong: Greg Monroe's 2021-22
read Utah, though he went back to Minnesota and played its playoffs. The live
season is never checked: its feed's team is the right one while it is being
played, and data/team_corrections.csv covers it.

utils.apply_season_team_corrections applies the file when a finished season
is built (utils._build_raw_live): after its salaries are priced, which go on
looking for a player on the feed team's page first, and before the playoff
availability, which credits him with his team's round. A board already saved keeps its old team until it is rebuilt
(scripts/rebuild_history.py).

Run it for a season once it ends (docs/season_rollover.md). Network:
basketball-reference.com only, 3.5 s apart.
"""
from __future__ import annotations

import argparse
import collections
import csv
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

FIRST = "1996-97"          # the league feed starts here; earlier boards are
                           # built from Basketball-Reference's own tables
FIELDS = ["season", "season_type", "player_id", "player", "feed_team", "team",
          "bref_id", "bref_teams", "note"]


def stints(html_text: str):
    """{bref_id: (name, [team, ...] in the order played)} from a per-game page."""
    from bs4 import BeautifulSoup, Comment
    import utils
    soup = BeautifulSoup(html_text, "html.parser")
    table = soup.find("table", id="per_game_stats")
    if table is None:
        for c in soup.find_all(string=lambda t: isinstance(t, Comment)):
            if 'id="per_game_stats"' in c:
                table = BeautifulSoup(c, "html.parser").find("table", id="per_game_stats")
                break
    if table is None or table.find("tbody") is None:
        return {}
    out: dict = {}
    for tr in table.find("tbody").find_all("tr"):
        if "thead" in (tr.get("class") or []):
            continue
        cells = {c.get("data-stat"): c for c in tr.find_all(["th", "td"])}
        who = cells.get("name_display") or cells.get("player")
        if who is None or not who.get("data-append-csv"):
            continue
        team_cell = cells.get("team_name_abbr") or cells.get("team_id")
        team = team_cell.get_text(strip=True) if team_cell is not None else ""
        bid = str(who["data-append-csv"])
        name = who.get_text(strip=True).rstrip("*").strip()
        rec = out.setdefault(bid, (name, []))
        if team and not utils.is_combined_team_code(team):
            rec[1].append(team)
    return out


def check(season: str, playoffs: bool, page_text: str, post_teams: dict | None = None):
    """(corrections, unmatched names) for one season's feed. `post_teams` is
    {bref_id: team} from the season's postseason page: a regular-season player
    who played the playoffs finished with that team."""
    import utils
    stype = "Playoffs" if playoffs else "Regular Season"
    feed = utils.fetch_league_stats(season, stype)
    if feed is None or feed.empty or (season, stype) in utils.UNTRUSTED_LEAGUE_FEEDS:
        return None, []           # built from Basketball-Reference's table already
    known = {str(t) for t in feed["TEAM_ABBREVIATION"].dropna()}
    byname = collections.defaultdict(list)
    for bid, (name, teams) in stints(page_text).items():
        if teams:
            byname[name].append((bid, [utils._feed_team_code(t, known) for t in teams]))
    idx = utils.NameIndex(dict(byname))
    rows, unmatched = [], []
    for r in feed.itertuples(index=False):
        name, team = str(r.PLAYER_NAME), str(r.TEAM_ABBREVIATION)
        cands = idx.get(name)
        if not cands:
            unmatched.append(name)
            continue
        if len(cands) > 1:
            hit = [c for c in cands if team in c[1]]
            if len(hit) != 1:
                unmatched.append(f"{name} (two players of the name)")
                continue
            cands = hit
        bid, teams = cands[0]
        if team in teams:
            continue                # a team he played for: see THE RULE
        post = utils._feed_team_code(post_teams[bid], known) if post_teams and bid in post_teams else None
        to = post if post in teams else teams[-1]
        note = (f"never played for {team} in {season}; "
                + (f"played the postseason for {to}" if to == post else f"last listed team {to}"))
        rows.append({"season": season, "season_type": stype, "player_id": int(r.PLAYER_ID),
                     "player": name, "feed_team": team, "team": to, "bref_id": bid,
                     "bref_teams": "|".join(teams), "note": note})
    return rows, unmatched


def main() -> int:
    import utils
    ap = argparse.ArgumentParser()
    ap.add_argument("--seasons", nargs="*", help=f"default: every finished season from {FIRST}")
    ap.add_argument("--html-dir", type=Path, default=None)
    ap.add_argument("--write", action="store_true",
                    help="replace these seasons' rows in data/season_team_corrections.csv")
    args = ap.parse_args()
    for s in (args.seasons or []):
        if not re.fullmatch(r"\d{4}-\d{2}", s):
            raise SystemExit(f"not a season: {s!r}")
    seasons = args.seasons or [s for s in utils.SEASONS
                               if s != utils.SEASONS[0] and int(s[:4]) >= int(FIRST[:4])]
    live = [s for s in seasons if s == utils.SEASONS[0] or utils.season_is_live(s)]
    if live:
        raise SystemExit(f"refused: {live} is the season the site scores or one still being "
                         f"played; run this after the rollover, when it is SEASONS[1]")
    early = [s for s in seasons if int(s[:4]) < int(FIRST[:4])]
    if early:
        raise SystemExit(f"refused: {early} predates the league feed")

    import requests
    found, last = [], 0.0
    for season in sorted(seasons):
        y = utils.season_to_espn_year(season)
        post_teams: dict = {}
        for playoffs in (True, False):        # the postseason first: it decides a mover's team
            sub = "po_pg" if playoffs else "reg"
            if args.html_dir:
                page = args.html_dir / sub / f"NBA_{y}_per_game.html"
                if not page.exists():
                    print(f"[{season}{' PO' if playoffs else ''}] no saved page {page.name}", flush=True)
                    continue
                text = page.read_text(encoding="utf-8")
            else:
                time.sleep(max(0.0, utils.BREF_REQUEST_GAP_S - (time.time() - last)))
                last = time.time()
                url = (f"https://www.basketball-reference.com/"
                       f"{'playoffs' if playoffs else 'leagues'}/NBA_{y}_per_game.html")
                resp = requests.get(url, headers={"User-Agent": utils._BREF_UA}, timeout=30)
                if resp.status_code != 200:
                    print(f"[{season}] HTTP {resp.status_code}: stopping", flush=True)
                    return 1
                text = utils._html_text(resp)
            if playoffs:
                post_teams = {bid: teams[-1] for bid, (_n, teams) in stints(text).items() if teams}
            rows, unmatched = check(season, playoffs, text, None if playoffs else post_teams)
            if rows is None:
                continue
            found.extend(rows)
            print(f"[{season}{' PO' if playoffs else ''}] {len(rows)} to correct"
                  f"{f', {len(unmatched)} feed names not on the page: {unmatched[:4]}' if unmatched else ''}",
                  flush=True)
            for row in rows:
                print(f"    {row['player']:28s} {row['feed_team']} -> {row['team']}  "
                      f"({row['bref_teams']})", flush=True)
    print(f"{len(found)} corrections in {len(seasons)} season(s)", flush=True)
    if not args.write:
        return 0
    path = utils.SEASON_TEAM_CORRECTIONS_FILE
    kept = []
    if path.exists():
        with path.open(newline="", encoding="utf-8") as fh:
            kept = [r for r in csv.DictReader(fh) if r.get("season") not in set(seasons)]
    allrows = kept + [{k: str(v) for k, v in r.items()} for r in found]
    allrows.sort(key=lambda r: (r["season"], r["season_type"] != "Regular Season", r["player"]))
    tmp = path.with_suffix(".csv.tmp")
    with tmp.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(allrows)
    os.replace(tmp, path)
    print(f"wrote {path.relative_to(ROOT)}: {len(allrows)} rows", flush=True)
    return 0


if __name__ == "__main__":
    rc = main()
    sys.stdout.flush()
    os._exit(rc)
