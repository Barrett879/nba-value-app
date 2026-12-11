"""Build data/traded_stints.csv: for every NBA season since 1973-74, each traded
player's stints, one row per team he played for, with games and minutes, from
Basketball-Reference's season totals pages.

Why it exists: the pooled board keeps ONE row per player-season, and for a
player who was traded that row cannot say which team the season belongs to.
Before 1996-97 (Basketball-Reference's era of the board) its Team reads 2TM or
3TM, no team at all; after it (the NBA feed's era) it reads the team he
FINISHED with, so Anthony Davis's 2024-25, 42 games a Laker and 9 a Maverick,
reads DAL. utils.primary_team reads these stints and picks the team he played
the most games for; scripts/build_redraft_alltime.py is the first reader (the
Redraft board's all-time pool colours each season by its team).

Every traded player is kept, not only the ones the all-time pool holds today,
so a rebuild of that pool with a different depth needs no new fetch.

One page per season, 3.5 seconds apart (Basketball-Reference blocks clients
past 20 requests a minute), with the User-Agent the site's other BBRef scrapers
send. A 429 stops the run at once rather than retrying into a longer block.
Nothing is written unless every requested season parsed.

Usage:
  python -u scripts/build_traded_stints.py                    # 1973-74 .. 2025-26
  python -u scripts/build_traded_stints.py --seasons 2026-27  # add or refresh seasons
"""
import argparse
import csv
import io
import re
import sys
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup, Comment

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from utils import _BREF_UA, _html_text, is_combined_team_code   # noqa: E402

OUT = ROOT / "data" / "traded_stints.csv"
FIRST, LAST = "1973-74", "2025-26"   # the all-time pool's seasons
COLS = ["season", "player", "bref_id", "stint", "team", "g", "mp"]
DELAY = 3.5


def season_range(first: str, last: str) -> list:
    a, b = int(first[:4]), int(last[:4])
    return [f"{y}-{str(y + 1)[-2:]}" for y in range(a, b + 1)]


def _cell(tr, *stats):
    for s in stats:
        c = tr.find(["td", "th"], attrs={"data-stat": s})
        if c is not None:
            return c
    return None


def parse_totals(html: str, season: str) -> list:
    """The stint rows of every traded player on one season totals page, in
    page order (Basketball-Reference lists a traded player's combined row,
    then one row per team in the order he played for them)."""
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table", id="totals_stats")
    if table is None:                       # sometimes served inside a comment
        for c in soup.find_all(string=lambda t: isinstance(t, Comment)):
            if 'id="totals_stats"' in str(c):
                table = BeautifulSoup(str(c), "html.parser").find("table", id="totals_stats")
                break
    if table is None:
        raise RuntimeError(f"{season}: no totals_stats table")
    rows, traded, seen = [], set(), 0
    for tr in table.find("tbody").find_all("tr"):
        if "thead" in (tr.get("class") or []):
            continue
        who = _cell(tr, "name_display", "player")
        team = _cell(tr, "team_name_abbr", "team_id")
        if who is None or team is None or not who.get("data-append-csv"):
            continue                        # League Average, spacer rows
        seen += 1
        pid, code = who["data-append-csv"], team.get_text(strip=True)
        if is_combined_team_code(code):
            traded.add(pid)
            continue
        g = _cell(tr, "games", "g")
        mp = _cell(tr, "mp")
        rows.append({"season": season, "player": who.get_text(strip=True).rstrip("*"),
                     "bref_id": pid, "team": code,
                     "g": int(g.get_text(strip=True) or 0) if g else 0,
                     "mp": int(float(mp.get_text(strip=True) or 0)) if mp else 0})
    if seen < 150:
        raise RuntimeError(f"{season}: only {seen} player rows, the page did not parse")
    out, stint = [], {}
    for r in rows:
        if r["bref_id"] in traded:
            stint[r["bref_id"]] = stint.get(r["bref_id"], 0) + 1
            out.append({**r, "stint": stint[r["bref_id"]]})
    lone = [p for p in traded if p not in stint]
    if lone:
        raise RuntimeError(f"{season}: combined rows with no team rows: {lone[:5]}")
    return out


def fetch(season: str) -> str:
    end_year = int(season[:4]) + 1
    url = f"https://www.basketball-reference.com/leagues/NBA_{end_year}_totals.html"
    r = requests.get(url, headers={"User-Agent": _BREF_UA}, timeout=20)
    if r.status_code == 429:
        raise SystemExit(f"Basketball-Reference rate-limited {url}: stopping, nothing written")
    if r.status_code != 200:
        raise RuntimeError(f"{season}: HTTP {r.status_code} for {url}")
    return _html_text(r)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seasons", help="comma-separated seasons to add or refresh "
                                      "(default: every season, rebuilt from scratch)")
    args = ap.parse_args()
    seasons = (args.seasons.split(",") if args.seasons else season_range(FIRST, LAST))
    # once each: a season named twice would be written twice, and its doubled
    # games would then fail the all-time builder's games check for everyone
    seasons = list(dict.fromkeys(s.strip() for s in seasons))
    for s in seasons:
        if not re.fullmatch(r"\d{4}-\d{2}", s):
            raise SystemExit(f"not a season: {s!r}")

    got = []
    for i, s in enumerate(seasons):
        if i:
            time.sleep(DELAY)
        part = parse_totals(fetch(s), s)
        print(f"  {s}: {len({r['bref_id'] for r in part})} traded players, "
              f"{len(part)} stints", flush=True)
        got += part

    keep = []
    if args.seasons and OUT.exists():           # refresh: keep the other seasons
        with OUT.open(newline="", encoding="utf-8") as f:
            keep = [r for r in csv.DictReader(f) if r["season"] not in set(seasons)]
    rows = keep + [{k: r[k] for k in COLS} for r in got]
    rows.sort(key=lambda r: (r["season"], r["bref_id"], int(r["stint"])))
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLS, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    tmp = OUT.with_suffix(".csv.tmp")
    tmp.write_text(buf.getvalue(), encoding="utf-8")
    tmp.replace(OUT)
    print(f"wrote {OUT.relative_to(ROOT)}: {len(rows)} stints, "
          f"{len({(r['season'], r['bref_id']) for r in rows})} traded player-seasons, "
          f"{len({r['season'] for r in rows})} seasons", flush=True)


if __name__ == "__main__":
    main()
