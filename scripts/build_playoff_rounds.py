"""Write data/playoff_rounds.json: how deep every team went in every FINISHED
postseason, from Basketball-Reference's playoff summary pages.

    /opt/anaconda3/bin/python3 -u scripts/build_playoff_rounds.py                 # every finished season
    /opt/anaconda3/bin/python3 -u scripts/build_playoff_rounds.py --seasons 2026-27
    /opt/anaconda3/bin/python3 -u scripts/build_playoff_rounds.py --html-dir DIR  # pages saved as DIR/NBA_<year>.html

WHY. A playoff board's availability multiplier is round x engagement (utils,
PLAYOFF_VERSION p4): a team's deepest round over four, times a player's share
of his team's games. utils.fetch_playoff_rounds read the round names from the
page's <h2>/<h3> headings, which Basketball-Reference stopped printing, found
none, and every playoff board from 1973-74 to 2025-26 fell back to games played
against the league's most. The summary table still names every series, so the
parser reads that now (utils.parse_bref_playoff_rounds), and a finished
postseason, which can no longer change, is read from this file instead of the
network.

It also records each team's postseason GAMES, summed from its series
results ("(4-1)" is five), under "games". A board's iron man plays them all,
so tests hold every playoff board's most-used player to them: the 2025-26
feed, saved between Finals Games 1 and 2, had the Knicks' at 15 of 19.

CHECKED before anything is written: every season must have the field the
league actually had, by round. 8 teams in 1973-74 (no first round), 10 in
1974-75 and 1975-76, 12 from 1976-77 to 1982-83, 16 since; two teams at round
4, two at 3, four at 2 and the rest at 1. A season that does not add up is
reported and the file is not written.

Run it at the rollover, for the season just finished, BEFORE that season's
boards are rebuilt for good (docs/season_rollover.md). Network:
basketball-reference.com only, 3.5 s apart; the season the site scores and a
live one are refused.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def expected_counts(end_year: int) -> tuple:
    """(round 1, round 2, round 3, round 4) team counts for a postseason."""
    if end_year <= 1974:
        return (0, 4, 2, 2)
    if end_year <= 1976:
        return (2, 4, 2, 2)
    if end_year <= 1983:
        return (4, 4, 2, 2)
    return (8, 4, 2, 2)


def problems(rounds: dict, end_year: int) -> list:
    c = collections.Counter(rounds.values())
    got = tuple(c.get(k, 0) for k in (1, 2, 3, 4))
    want = expected_counts(end_year)
    return [] if got == want else [f"teams by round {got}, expected {want}"]


def main() -> int:
    import utils
    ap = argparse.ArgumentParser()
    ap.add_argument("--seasons", nargs="*", help="default: every finished season")
    ap.add_argument("--html-dir", type=Path, default=None,
                    help="read NBA_<end year>.html from here instead of the network")
    ap.add_argument("--no-write", action="store_true")
    args = ap.parse_args()

    for s in (args.seasons or []):
        if not re.fullmatch(r"\d{4}-\d{2}", s):
            raise SystemExit(f"not a season: {s!r}")
    seasons = args.seasons or [s for s in utils.SEASONS if s != utils.SEASONS[0]]
    live = [s for s in seasons if s == utils.SEASONS[0] or utils.season_is_live(s)]
    if live:
        raise SystemExit(f"refused: {live} is the season the site scores or one still being "
                         f"played; run this after the rollover, when it is SEASONS[1]")

    import requests
    out, out_games = {}, {}
    bad = []
    last = 0.0
    for season in sorted(seasons):
        end_year = utils.season_to_espn_year(season)
        if args.html_dir:
            page = args.html_dir / f"NBA_{end_year}.html"
            text = page.read_text(encoding="utf-8")
        else:
            time.sleep(max(0.0, utils.BREF_REQUEST_GAP_S - (time.time() - last)))
            last = time.time()
            url = f"https://www.basketball-reference.com/playoffs/NBA_{end_year}.html"
            r = requests.get(url, headers={"User-Agent": utils._BREF_UA}, timeout=30)
            if r.status_code != 200:
                print(f"[{season}] HTTP {r.status_code}: stopping", flush=True)
                return 1
            text = utils._html_text(r)
        rounds = utils.parse_bref_playoff_rounds(text, end_year)
        games = utils.parse_bref_playoff_games(text, end_year)
        why = problems(rounds, end_year)
        if set(games) != set(rounds) or any(n < 2 for n in games.values()):
            why.append(f"series games do not cover the field: {sorted(games.items())}")
        by_round = {k: sorted(t for t, r in rounds.items() if r == k) for k in (4, 3, 2, 1)}
        print(f"[{season}] {len(rounds)} teams  Finals {by_round[4]}  conf finals {by_round[3]}"
              f"{'  ' + '; '.join(why) if why else ''}", flush=True)
        if why:
            bad.append(season)
        out[season] = dict(sorted(rounds.items()))
        out_games[season] = dict(sorted(games.items()))

    if bad:
        print(f"NOT WRITTEN: {len(bad)} season(s) do not add up: {bad}", flush=True)
        return 1
    if args.no_write:
        return 0
    path = utils.PLAYOFF_ROUNDS_FILE
    have, have_games = {}, {}
    if path.exists():
        old = json.loads(path.read_text())
        have, have_games = (old.get("seasons") or {}), (old.get("games") or {})
    have.update(out)
    have_games.update(out_games)
    doc = {
        "_source": "Basketball-Reference playoff summary pages (/playoffs/NBA_<year>.html), "
                   "table all_playoffs; built by scripts/build_playoff_rounds.py",
        "_rounds": "1 = first-round exit, 2 = conference semifinals, "
                   "3 = conference finals, 4 = Finals (winner or loser)",
        "_codes": "Basketball-Reference's team codes (PHO, BRK, WSB); "
                  "utils.playoff_rounds_by_team puts them in a board's own",
        "seasons": dict(sorted(have.items())),
        "_games": "postseason games each team played, summed from its series results",
        "games": dict(sorted(have_games.items())),
    }
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, indent=1, sort_keys=False) + "\n")
    os.replace(tmp, path)
    print(f"wrote {path.relative_to(ROOT)}: {len(have)} postseasons", flush=True)
    return 0


if __name__ == "__main__":
    rc = main()
    sys.stdout.flush()
    os._exit(rc)
