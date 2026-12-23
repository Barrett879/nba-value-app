#!/usr/bin/env python3
"""Rebuild data/contract_years_<season>.csv from Basketball Reference's PER-TEAM
contract pages.

    /opt/anaconda3/bin/python3 -u scripts/build_contract_years.py [--write]

WHY THIS REPLACES THE SPOTRAC BUILDER, AND WHY THAT REVERSAL IS EVIDENCE-BASED.
scripts/scrape_contract_years.py built this file from spotrac.com, and justified
the choice in its own docstring: "BBRef's contract tables are a season behind for
anyone who signed in the 2026 offseason (Trae Young still shows the $49M option
he declined, not the 4yr/$212M he signed)". Both halves of that have since
flipped:

  * Spotrac has answered 403 to this machine on every path since 2026-11-18, so
    the builder cannot run at all. Nothing else rebuilds this file, and nothing
    noticed: on 2026-11-30 it still described the league as of its last Spotrac
    pull, three months stale.
  * Basketball Reference has caught up. Checked against the very example that
    docstring picked: /contracts/WAS.html now carries Trae Young at four seasons
    ending 2029-30 with a player option, which IS the deal it was said to be
    missing.

WHAT THE STALENESS COST. 129 of 404 live rows (32%) disagreed with Basketball
Reference, 30 players had no row at all, and the Trade Machine renders its
contract-length chip straight off this file. Stephen Curry read "1", an expiring
deal, against three seasons ending 2028-29 with a player option -- while the
Rankings page, which reads the nightly-rebuilt next_contracts artifact, showed
him $55.7M for 2027-28. One site, two pages, opposite claims about the same
contract.

THIS IS A MERGE, NOT A REPLACEMENT, and that is deliberate. Neither source is
uniformly right:

  * Basketball Reference's per-team pages carry a team's STRETCHED DEAD MONEY as
    an ordinary contract row, marked salary-tm -- Cam Whitmore appears on
    Cleveland at $1,819,437 for three seasons, which is the waiver annuity, not
    a deal. 23 of its 457 rows are dead money. They are excluded here by the
    SAME classify_row that scripts/build_next_contracts.py uses, so one rule
    covers both builders and they cannot drift apart.
  * It omits two-way contracts almost entirely (1 of 71). master_roster is the
    only source for those and stays authoritative.
  * It has no vocabulary for a mutual option or a partly guaranteed year, which
    this file does express (6 rows). Those are preserved rather than flattened.
  * It is missing players it should have: Kevin Porter Jr. appears only as
    Milwaukee dead money although Orlando employs him, so a wholesale rebuild
    would have deleted him. Rows Basketball Reference lacks are CARRIED FORWARD
    from the committed file and reported, never silently dropped.

Nothing is written without --write, and every row that changes is printed.
"""
from __future__ import annotations
import argparse
import csv
import logging
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
logging.disable(logging.WARNING)
import requests                                              # noqa: E402
import utils                                                 # noqa: E402
from utils import NameIndex, normalize, _BREF_UA, _html_text  # noqa: E402
from bs4 import BeautifulSoup, Comment                       # noqa: E402
import build_next_contracts as bnc                           # noqa: E402
logging.disable(logging.NOTSET)

CUR_SEASON = utils.SEASONS[0]
START = int(CUR_SEASON.split("-")[0])
CSV = ROOT / "data" / f"contract_years_{CUR_SEASON.replace('-', '_')}.csv"
ROSTER = ROOT / "data" / "master_roster.csv"
OVERRIDES = ROOT / "data" / "contract_years_overrides.csv"
BASE = "https://www.basketball-reference.com/contracts"

# basketball-reference.com/robots.txt asks for Crawl-delay: 3. 3.5s is inside it
# with margin; 30 pages is about 105 seconds.
PACE = 3.5
MIN_PAGE = 50_000          # a page this short is an error page, not a roster

MARK_OF = {"salary-tm": "T", "salary-pl": "P", "salary-et": "E"}
TYPE_OF_MARK = {"G": "guaranteed", "T": "team_option", "P": "player_option",
                "E": "et_option", "N": "non_guaranteed", "W": "two_way",
                "M": "mutual_option"}
# What this file can say that a Basketball Reference cell cannot. Its legend has
# exactly three marks (player option, team option, italic = not fully
# guaranteed), so a mutual option and a partly guaranteed year have nowhere to
# land and would silently flatten to something more confident than the truth.
UNEXPRESSIBLE = {"mutual_option", "partly_guaranteed"}

FIELDS = ["team", "player", "years_left", "guaranteed_years", "last_year_type",
          "end_season", "seasons", "spotrac_player"]


def _commented_csv(path):
    with open(path, newline="", encoding="utf-8") as fh:
        yield from csv.DictReader(l for l in fh if l.strip()
                                  and not l.lstrip().startswith("#"))


def fetch_pages(from_dir: Path | None = None) -> dict:
    """{BBRef team code: page html} for all 30, or REFUSE.

    A partial scrape is the failure mode that matters: this file decides who is
    under contract, so a team that comes back empty does not lose a chip, it
    turns a whole roster into free agents. utils._scrape_contract_end_years
    learned the same lesson the hard way and its comment names the casualty --
    Washington, every time, because the teams are walked alphabetically.
    """
    out, failed = {}, []
    teams = list(utils._BBREF_TEAMS)
    for i, t in enumerate(teams, 1):
        if from_dir is not None:
            f = from_dir / f"{t}.html"
            if f.exists() and len(f.read_text()) >= MIN_PAGE:
                out[t] = f.read_text()
            else:
                failed.append((t, "not in --from-dir"))
            continue
        try:
            time.sleep(PACE)
            r = requests.get(f"{BASE}/{t}.html",
                             headers={"User-Agent": _BREF_UA}, timeout=25)
            r.raise_for_status()
            txt = _html_text(r)
            if len(txt) < MIN_PAGE:
                raise ValueError(f"page is {len(txt)} bytes, under {MIN_PAGE}")
            out[t] = txt
        except Exception as e:
            failed.append((t, f"{type(e).__name__}: {str(e)[:60]}"))
        if i % 10 == 0:
            print(f"  [{i}/{len(teams)}] ok={len(out)} failed={len(failed)}")
    if failed:
        print(f"\nREFUSING: {len(failed)} team page(s) did not come back:")
        for t, e in failed:
            print(f"   {t}  {e}")
        print("A partial scrape turns whole rosters into free agents here. "
              "The committed file stays as it is.")
        return {}
    return out


LEFTOVER_EVENTS = ("Waived", "Ended")


def leftover_notes(soup) -> dict:
    """{normalized name: latest event} for every player this page says it no
    longer employs: his newest payroll note reads "Waived ..." (a release or a
    buyout) or "Ended ..." (a two-way that ran out).

    The notes table (id="payroll-notes") is shipped INSIDE AN HTML COMMENT, so
    BeautifulSoup sees none of it as markup; every one of the 30 pages carried
    it on 2026-11-30. Each player's notes list his events newest first, so the
    FIRST bullet is where he stands: Pat Connaughton's reads "Waived October
    16, 2026." while his old $3,815,861 deal still sits in Charlotte's table.
    """
    out: dict = {}
    # Commented copies first, then any live table: if the site ever ships the
    # table as plain markup this guard must not quietly switch itself off.
    tables = [BeautifulSoup(str(c), "html.parser")
              for c in soup.find_all(string=lambda t: isinstance(t, Comment))
              if "payroll-notes" in c]
    tables += soup.find_all("table", attrs={"id": "payroll-notes"})
    for tbl in tables:
        for tr in tbl.find_all("tr"):
            th = tr.find("th")
            td = tr.find("td", attrs={"data-stat": "notes"})
            li = td.find("li") if td is not None else None
            if th is None or li is None:
                continue
            event = li.get_text(" ", strip=True)
            if event.startswith(LEFTOVER_EVENTS):
                out[normalize(th.get_text(strip=True))] = event
    return out


def parse_page(team_bref: str, html: str) -> list:
    """Contract rows from one team page, in this file's schema.

    Walks y1..y6 in order. A cell's CLASS carries the option kind and an <em>
    marks an amount that is not fully guaranteed; "iz" is an empty season, which
    is how the end of a contract is spelled here.
    """
    soup = BeautifulSoup(html, "html.parser")
    ymap = {}
    for th in soup.find_all("th", attrs={"data-stat": True}):
        ds = th.get("data-stat", "")
        if ds.startswith("y") and ds[1:].isdigit():
            lbl = th.get("aria-label") or th.get_text(strip=True)
            if lbl and "-" in lbl and len(lbl) == 7:
                ymap[ds] = lbl
    if not ymap:
        return []
    team = utils.resolve_team_code(team_bref, bnc.SLUG)
    gone = leftover_notes(soup)
    rows, both = [], 0
    for tr in soup.find_all("tr"):
        th = tr.find("th", attrs={"data-stat": "player"})
        if th is None or not th.get("csk"):
            continue                      # a notes row, not a player row
        a = th.find("a")
        if a is None:
            continue
        name = a.get_text(strip=True)
        if not name:
            continue
        seasons, now = [], None
        for i in range(1, 7):
            c = tr.find("td", attrs={"data-stat": f"y{i}"})
            if c is None:
                continue
            cls = c.get("class", []) or []
            if "iz" in cls or not c.get_text(strip=True):
                continue
            opt = next((MARK_OF[x] for x in cls if x in MARK_OF), None)
            em = bool(c.find("em"))
            yr0 = int(ymap.get(f"y{i}", "0-0").split("-")[0])
            if opt and yr0 == START:
                # AN OPTION ON THE SEASON ALREADY BEING PLAYED IS HISTORY, NOT
                # A CHOICE. Basketball Reference keeps marking a rookie-scale
                # fourth year as a team option after it has been exercised, so
                # 81 of 462 rows arrive with an option on the current season --
                # Zaccharie Risacher, Matas Buzelis, Dereck Lively II, every
                # 2023 first-rounder being paid right now. The money is
                # committed, and this file has always recorded it as
                # guaranteed. Measured, not assumed: honouring the marker put
                # exact agreement with the committed file at 277 of 418 rows,
                # and treating it as history puts it at 331.
                opt = None
            if opt and em:
                # An option year that is also not fully guaranteed. The option
                # is the stronger statement about what the team controls, so it
                # wins the single marker this schema allows; counted and
                # reported rather than resolved silently.
                both += 1
            mark = opt or ("N" if em else "G")
            yr = int(ymap.get(f"y{i}", "0-0").split("-")[0])
            seasons.append((yr, mark))
            if yr == START:
                # This season's figure, for live_rows only (never written): it
                # is how a TRADED contract is told from an older deal's leftover.
                _m = re.search(r"\$([\d,]+)", c.get_text(strip=True))
                now = float(_m.group(1).replace(",", "")) if _m else None
        if not seasons:
            continue
        gtd = 0
        for _, m in seasons:
            if m != "G":
                break
            gtd += 1
        end_yr = seasons[-1][0]
        rows.append({
            "team": team, "player": name,
            "years_left": str(len(seasons)), "guaranteed_years": str(gtd),
            "last_year_type": TYPE_OF_MARK[seasons[-1][1]],
            "end_season": f"{end_yr}-{str(end_yr + 1)[-2:]}",
            "seasons": "|".join(f"{y}:{m}" for y, m in seasons),
            "spotrac_player": "",
            "_now": now,
            "_gone": gone.get(normalize(name)),
        })
    if both:
        print(f"  note: {team} had {both} cell(s) both optioned and "
              f"not-fully-guaranteed; the option marker won")
    return rows


def two_way_players() -> dict:
    """{normalized name: team} for every two-way contract, from master_roster.

    master_roster is the ONLY source for these and it outranks both this file
    and Basketball Reference, which lists 1 of 71. The failure it prevents is
    already written into pages/Trade_Machine.py: Cam Christie's stale row here
    is the $2.30M team-option deal his two-way replaced, so the join HIT and his
    card rendered "2NG", a standard multi-year contract, while the engine traded
    him as a two-way. The card and the verdict must not disagree.
    """
    out = {}
    for r in _commented_csv(ROSTER):
        p = (r.get("player") or "").strip()
        if p and (r.get("kind") or "").strip() == "two_way":
            out[normalize(p)] = utils.resolve_team_code(
                (r.get("team") or "").strip(), bnc.SLUG)
    return out


def employer_salaries() -> dict:
    """{name key: this season's salary in dollars} for every STANDARD contract
    in master_roster, keyed exactly as bnc.employers() keys the team."""
    out: dict = {}
    for r in _commented_csv(ROSTER):
        player = (r.get("player") or "").strip()
        if not player or (r.get("kind") or "").strip() != "standard":
            continue
        try:
            sal = float(r.get("salary_M") or 0) * 1_000_000
        except ValueError:
            continue
        if sal > 0:
            for k in utils.name_keys(normalize(player)):
                out.setdefault(k, sal)
    return out


def same_contract(page_now, roster_sal) -> bool:
    """Is this season's figure on the page the deal master_roster records? The
    SECOND guard: leftover_notes is the first. A trade moves a contract
    unchanged, so its money matches to within cap-hit noise: Murray's page reads
    $32,785,071 against 32.79 and Green's $36,251,166 against 36.25, but
    master_roster books likely incentives in the cap hit, which put 17 standard
    deals 2.8% to 6.5% off the page on 2026-12-03 (Keldon Johnson $17.5M against
    18.00, Dillon Brooks $19.99M against 20.99), hence 10%. Money alone cannot
    tell one minimum deal from another, which is why it is not the first guard."""
    if page_now is None or roster_sal is None:
        return False
    return abs(page_now - roster_sal) <= max(250_000, 0.10 * roster_sal)


def follow_report(live: dict, rows: list) -> list:
    """Report lines for every row live_rows moved, or declined to move, read
    off the FINAL rows. Built after merge on purpose: its override pass copies
    an override row's team, so a hand-verified row can put a traded player back
    on his old team, and a list printed before it would claim a move the file
    does not contain (merge's own report is rebuilt after the overrides for the
    same reason)."""
    # NameIndex, as merge matches: merge writes THIS repo's spelling ("Herb
    # Jones") over the page's ("Herbert Jones"), so a bare key would miss.
    final = NameIndex({r["player"]: r["team"] for r in rows})
    out = []
    moved = sorted((r for r in live.values() if r.get("bref_team")),
                   key=lambda r: r["player"])
    held = [r for r in moved if final.get(r["player"]) != r["team"]]
    went = [r for r in moved if final.get(r["player"]) == r["team"]]
    if went:
        out.append("  FOLLOWED master_roster: the same contract, still on the old "
                   "team's page (a trade Basketball Reference has not posted):")
        out += [f"     {r['player']:24s} page {r['bref_team']} -> {r['team']}"
                for r in went]
    if held:
        out.append("  OVERRIDE PINS AN OLD TEAM: data/contract_years_overrides.csv "
                   "sets a team master_roster no longer employs him at. Fix the "
                   "override row's team:")
        out += [f"     {r['player']:24s} written "
                f"{final.get(r['player'])}, employed at {r['team']}"
                for r in held]
    kept = sorted((r for r in live.values() if r.get("unfollowed")),
                  key=lambda r: r["player"])
    if kept:
        out.append("  NOT FOLLOWED, the page's row is not the deal master_roster "
                   "records, so it was not moved to his employer:")
        for r in kept:
            u = r["unfollowed"]
            fmt = lambda v: f"${v / 1e6:.2f}M" if v is not None else "none"
            why = (f"the page says {u['gone']!r}" if u.get("gone")
                   else f"page {fmt(u['now'])} against master_roster {fmt(u['sal'])}")
            out.append(f"     {r['player']:24s} written {final.get(r['player'])}, "
                       f"employed at {u['emp']}: {why}")
    return out


def live_rows(bref_rows: list, charges: dict, roster: dict,
              salaries: dict | None = None) -> tuple:
    """(one live row per player, dead rows, unresolved duplicates).

    A player can legitimately appear on two team pages -- Bradley Beal is a LIVE
    Clippers contract and a STRETCHED Phoenix annuity at the same time. Dropping
    the dead rows first usually leaves exactly one, and when it does not the
    employer breaks the tie. Anything still ambiguous is reported, never guessed.

    A single live row on a team that is NOT his employer takes the EMPLOYER's
    team when it is the SAME CONTRACT, and keeps the page it came from as
    `bref_team` for the report. That is a trade Basketball Reference has not
    posted yet (Dejounte Murray and Jalen Green, agreed 2026-12-02, were still
    on their old pages the night after). The row's only readers, the Trade
    Machine and /Rosters, join this file on (team, player) against a roster
    BUILT FROM master_roster, so a traded contract left on the old team is a
    chip that silently disappears. Kawhi Leonard sat on the Clippers here for
    four months after his trade.

    "Same contract" is the guard, and it is not optional. The pages also keep a
    WAIVED player's old deal on the waiving team with no dead-money charge
    when nothing was owed (Pat Connaughton on Charlotte, $3,815,861, "Waived
    October 16, 2026"), so once he signs elsewhere a lone row off the employer's
    team can be the OLD deal; moving it would put the deal he was cut from on
    his new team's card. Two guards, in order:
      1. the page's own notes (leftover_notes): a row whose newest event is
         "Waived" or "Ended" never moves. Money cannot make this call for a
         minimum player, because the minimums sit within a few percent of each
         other (a $3.82M leftover against a $3.88M new veteran minimum).
      2. same_contract: this season's figure must match master_roster's.
    Anything that fails either keeps the page's team, which is the old behaviour
    (no chip, never a wrong one), and is tagged `unfollowed` for the report.
    Without `salaries` nothing moves.
    """
    by_name: dict = {}
    for r in bref_rows:
        by_name.setdefault(normalize(r["player"]), []).append(r)
    live, dead, dup = {}, [], []
    for n, rs in by_name.items():
        kept = []
        for r in rs:
            verdict, charge, employer = bnc.classify_row(n, r["team"], charges, roster)
            if verdict == "dead":
                dead.append((r, charge, employer))
            else:
                kept.append(r)
        if not kept:
            continue
        emp = next((roster[k] for k in utils.name_keys(n) if k in roster), None)
        if len(kept) > 1:
            match = [r for r in kept if r["team"] == emp]
            if len(match) == 1:
                live[n] = match[0]
                continue
            dup.append((n, [r["team"] for r in kept]))
            continue
        row = kept[0]
        if emp and row["team"] != emp:
            sal = next((salaries[k] for k in utils.name_keys(n)
                        if k in salaries), None) if salaries else None
            if not row.get("_gone") and same_contract(row.get("_now"), sal):
                row = {**row, "team": emp, "bref_team": row["team"]}
            else:
                row = {**row, "unfollowed": {"emp": emp, "now": row.get("_now"),
                                             "sal": sal, "gone": row.get("_gone")}}
        live[n] = row
    return live, dead, dup


GUARANTEE = {"G", "N", "Q"}


def keep_guarantee(old_seasons: str, new_seasons: str) -> str:
    """The scrape's SHAPE with the committed file's GUARANTEE DETAIL.

    The two sources are good at different halves of the same row, and that is
    measured rather than assumed.

    Basketball Reference is better on shape. It carries the September 2026
    extensions the committed file never saw, and six adjudications against ESPN
    and NBA.com went 5-1 its way on length and option kind.

    It is WORSE on whether money is guaranteed. Its only mark for that is an
    italic, it drops a non-guaranteed tail outright (Isaiah Crawford's four
    years publish as two), and where the two differ on nothing else the flips
    run 22 N->G against 7 G->N, overwhelmingly on minimum-salary fringe players
    whose deals are non-guaranteed until January. Those 22 are far more likely
    to be a missing italic than 22 contracts quietly becoming guaranteed.

    So a year the scrape and the file both carry keeps the FILE's marker when
    both are guarantee marks and they disagree. An option marker always wins,
    because that is the half the scrape is good at, and a year only the scrape
    has is taken whole.
    """
    old_by_year = dict(p.split(":", 1) for p in old_seasons.split("|") if ":" in p)
    out = []
    for part in new_seasons.split("|"):
        if ":" not in part:
            continue
        yr, mark = part.split(":", 1)
        prev = old_by_year.get(yr)
        if prev in GUARANTEE and mark in GUARANTEE and prev != mark:
            mark = prev
        out.append(f"{yr}:{mark}")
    return "|".join(out)


def _derive(seasons: str, fallback_type: str = "guaranteed") -> tuple:
    """(years_left, guaranteed_years, last_year_type, end_season) from markers.

    A final marker this file cannot name falls back to the label the committed
    row already carried rather than being invented. "Q" is the case in point:
    it is undocumented in the CSV's own legend, it reaches three rows, and
    scripts/build_next_contracts.py resolved it to plain money by checking the
    source directly -- but PJ Washington's row calls his Q years
    partly_guaranteed, which is a finer statement than "plain" and not mine to
    discard on a merge.
    """
    parts = [p.split(":", 1) for p in seasons.split("|") if ":" in p]
    gtd = 0
    for _, m in parts:
        if m != "G":
            break
        gtd += 1
    end = int(parts[-1][0])
    return (str(len(parts)), str(gtd),
            TYPE_OF_MARK.get(parts[-1][1], fallback_type),
            f"{end}-{str(end + 1)[-2:]}")


def _first_season(seasons) -> int | None:
    """The first season year of a seasons string ("2026:G|2027:T" -> 2026), or
    None when it has none."""
    head = (seasons or "").split("|")[0].split(":")[0].strip()
    try:
        return int(head) if head else None
    except ValueError:
        return None


def merge(live: dict, existing: list, two_way: dict) -> tuple:
    """(rows in file order, report). Precedence is explicit and in one place."""
    idx = NameIndex({r["player"]: n for n, r in live.items()})
    rep = {"changed": [], "added": [], "carried": [], "two_way": [], "kept_vocab": [],
           "shrunk": [], "overridden": [], "kept_guarantee": [], "stale_override": []}
    out, claimed = [], set()

    def _tw(team, player, old):
        row = {"team": team, "player": player, "years_left": "1",
               "guaranteed_years": "0", "last_year_type": "two_way",
               "end_season": CUR_SEASON, "seasons": f"{START}:W",
               "spotrac_player": (old or {}).get("spotrac_player", "")}
        return row

    for old in existing:
        n = normalize(old["player"])
        if n in two_way:
            row = _tw(two_way[n], old["player"], old)
            if any((old.get(f) or "") != row[f] for f in FIELDS):
                rep["two_way"].append((old, row))
            out.append(row)
            continue
        hit = idx.get(old["player"])
        if hit is None:
            rep["carried"].append(old)
            out.append(dict(old))
            continue
        claimed.add(hit)
        b = dict(live[hit])
        b["spotrac_player"] = old.get("spotrac_player", "") or ""
        # KEEP THE SPELLING THIS REPO ALREADY USES. NameIndex bridged
        # "C.J. McCollum" to "CJ McCollum" and "Herb Jones" to "Herbert
        # Jones" to find the row, but writing the source's spelling back
        # would rename 20-odd players in a file other readers join against --
        # and not all of them use NameIndex. The contract fields are what this
        # build is for; the name is not.
        b["player"] = old["player"]
        merged = keep_guarantee(old.get("seasons") or "", b["seasons"])
        if merged and merged != b["seasons"]:
            rep["kept_guarantee"].append((old, dict(b), merged))
            b["seasons"] = merged
            (b["years_left"], b["guaranteed_years"],
             b["last_year_type"], b["end_season"]) = _derive(
                 merged, (old.get("last_year_type") or "guaranteed").strip())
        # A mutual option or a partly guaranteed final year has no mark on a
        # Basketball Reference cell, so when the two agree on the SHAPE of the
        # contract the richer label is kept rather than flattened to the
        # poorer one the page can spell.
        if ((old.get("last_year_type") or "").strip() in UNEXPRESSIBLE
                and old.get("years_left") == b["years_left"]
                and old.get("end_season") == b["end_season"]):
            b["last_year_type"] = old["last_year_type"]
            b["seasons"] = old.get("seasons") or b["seasons"]
            rep["kept_vocab"].append((old, b))
        # A CONTRACT GETTING SHORTER IS SUSPICIOUS AND IS NEVER SILENT. The
        # only lawful way a deal loses a season is a waiver, and waived players
        # are already excluded above as dead money. So a shorter row is either a
        # declined option, which is real (Nikola Topic, 2026-10-31), or the
        # source truncating a non-guaranteed tail, which is not (Isaiah
        # Crawford, four years published as two). Nothing here can tell those
        # apart, so both are reported for a human and
        # data/contract_years_overrides.csv is where the answer gets recorded.
        try:
            if int(b["years_left"]) < int(old.get("years_left") or 0):
                rep["shrunk"].append((old, b))
        except (TypeError, ValueError):
            pass
        if any((old.get(f) or "") != b[f] for f in FIELDS):
            rep["changed"].append((old, b))
        out.append(b)

    # Players Basketball Reference has and this file never did. Inserted at the
    # end of their own team's block, because the file is grouped by team and a
    # tail of strays would read as a different file.
    for n, b in sorted(live.items(), key=lambda kv: (kv[1]["team"], kv[1]["player"])):
        if n in claimed or n in two_way:
            continue
        rep["added"].append(b)
        last = max((i for i, r in enumerate(out) if r["team"] == b["team"]), default=None)
        out.insert(len(out) if last is None else last + 1, dict(b))
    # Hand-verified rows outrank everything above, including the scrape.
    if OVERRIDES.exists():
        ov = {normalize(r["player"]): r for r in _commented_csv(OVERRIDES)
              if (r.get("player") or "").strip()}
        oidx = NameIndex({r["player"]: n for n, r in ov.items()})
        for i, row in enumerate(out):
            hit = oidx.get(row["player"])
            if hit is None:
                continue
            o = ov[hit]
            # An override pins the shape of the season it was written in: its
            # seasons list starts there. After a season flip that shape is a
            # year stale (Oso Ighodaro's 2026:G..2030:G would write five
            # seasons into 2027-28's file), so it is reported, never applied,
            # until someone re-adjudicates it (review, 2026-12-23).
            first = _first_season(o.get("seasons"))
            if first is not None and first < START:
                rep["stale_override"].append((row, o))
                continue
            new = dict(row)
            for f in FIELDS:
                if f in o and (o.get(f) or "").strip():
                    new[f] = o[f].strip()
            new["player"] = row["player"]          # keep this repo's spelling
            if any(new[f] != row[f] for f in FIELDS):
                rep["overridden"].append((row, new, (o.get("source") or "")[:70]))
            out[i] = new
    # The report is rebuilt here, AFTER the overrides, so a line can never
    # describe a row that no longer exists. The first version listed Isaiah
    # Crawford as changed to two years and then listed the override restoring
    # him to four, which is two true statements adding up to a false one.
    by_name = {normalize(r["player"]): r for r in existing}
    rep["changed"] = [(by_name[normalize(r["player"])], r) for r in out
                      if normalize(r["player"]) in by_name
                      and any((by_name[normalize(r["player"])].get(f) or "") != r[f]
                              for f in FIELDS)]
    return out, rep


PREAMBLE = f"""\
# Years remaining on every contract on the {CUR_SEASON} books, per player.
#
# SOURCE: basketball-reference.com/contracts/<TEAM>.html, the PER-TEAM pages,
#   rebuilt by scripts/build_contract_years.py. Never the league-wide
#   /contracts/players.html, which SUMS every team paying a player.
#
# This file was built from spotrac.com until 2026-11-30. Spotrac has answered
#   403 to this machine since 2026-11-18, so its builder could not run, and
#   nothing else rebuilt the file: 129 of 404 live rows had gone stale and 30
#   players had no row at all. The old builder preferred Spotrac because BBRef
#   "still show[s] pre-2026-offseason deals"; that is no longer true, checked
#   against its own example (Trae Young now reads 4 seasons to 2029-30 with a
#   player option, the deal it was said to be missing).
#
# years_left counts seasons from {CUR_SEASON} forward that still owe money;
#   guaranteed_years is how many LEADING seasons the team is committed to;
#   last_year_type is what the FINAL of those seasons is, so a label reads
#   '2' for two guaranteed years and '1+TO' for one guaranteed year followed
#   by a team option.
# seasons: per-year detail -- G guaranteed, T team option, P player option,
#   M mutual option, N not fully guaranteed, W two-way.
#
# THREE THINGS THE SOURCE CANNOT BE TRUSTED FOR, all handled by the builder:
#   * a team's STRETCHED DEAD MONEY renders as an ordinary contract row, marked
#     as a team option. Those rows are excluded by the same classify_row that
#     scripts/build_next_contracts.py uses, so the two builders cannot drift.
#   * TWO-WAY contracts are almost entirely absent (1 of 71). master_roster.csv
#     is authoritative for those and overrides both this file and the source.
#   * a MUTUAL option and a PARTLY GUARANTEED year have no mark in its legend.
#     Where the two agree on the shape of a contract, the richer label is kept.
# A player the source has no row for is CARRIED FORWARD from the previous
#   build and reported, never silently dropped: Kevin Porter Jr. appears there
#   only as Milwaukee dead money although Orlando employs him.
"""


def write_csv(rows: list, path: Path) -> None:
    """Comment lines LF, data lines CRLF, matching the file as committed.

    Not cosmetic. Rewriting 536 line endings would put every line in the diff
    and bury the rows that actually changed, which is the only thing a reviewer
    of this file needs to see.
    """
    buf = bytearray()
    for line in PREAMBLE.splitlines():
        buf += line.encode("utf-8") + b"\n"
    buf += ",".join(FIELDS).encode("utf-8") + b"\r\n"
    for r in rows:
        cells = []
        for f in FIELDS:
            v = str(r.get(f, "") or "")
            cells.append(f'"{v}"' if ("," in v or '"' in v) else v)
        buf += ",".join(cells).encode("utf-8") + b"\r\n"
    path.write_bytes(bytes(buf))


def main(write: bool, from_dir: Path | None) -> int:
    print(f"season {CUR_SEASON}, rebuilding {CSV.name}")
    existing = [r for r in _commented_csv(CSV) if (r.get("player") or "").strip()]
    print(f"committed file: {len(existing)} rows")
    try:
        charges, roster = bnc.dead_money_charges(), bnc.employers()
    except Exception as e:
        print(f"REFUSING: cannot read the dead-money ledger or master_roster "
              f"({type(e).__name__}: {e}). Without them a stretched waiver is "
              f"indistinguishable from a contract on these pages.")
        return 1
    two_way = two_way_players()
    print(f"dead-money pairs {len(charges)}, employers {len(roster)}, "
          f"two-way contracts {len(two_way)}")

    print(f"\nfetching 30 team pages at {PACE}s apart "
          f"(basketball-reference asks for Crawl-delay: 3)")
    pages = fetch_pages(from_dir)
    if not pages:
        return 1
    bref_rows = []
    for t, html in pages.items():
        bref_rows.extend(parse_page(t, html))
    print(f"parsed {len(bref_rows)} contract rows from {len(pages)} pages")

    live, dead, dup = live_rows(bref_rows, charges, roster, employer_salaries())
    print(f"  live {len(live)}   dead money excluded {len(dead)}   ambiguous {len(dup)}")
    if dead:
        print("  EXCLUDED as dead money, a waiving team's annuity not a contract:")
        for r, charge, emp in sorted(dead, key=lambda x: -int(x[0]['years_left'])):
            print(f"     {r['player']:24s} {r['team']} {r['years_left']}y "
                  f"{r['seasons']:34s} ledger ${charge}M employer {emp or '-'}")
    if dup:
        print("  AMBIGUOUS, on two team pages with no employer to break the tie:")
        for n, teams in dup:
            print(f"     {n}  {'/'.join(teams)}")
    rows, rep = merge(live, existing, two_way)
    for line in follow_report(live, rows):
        print(line)

    # ---- sanity, before anything is written -------------------------------
    teams = {r["team"] for r in rows}
    if len(rows) < len(existing) * 0.9:
        print(f"\nREFUSING: {len(rows)} rows against {len(existing)} committed, "
              f"a drop of more than 10%. That is a scrape failure, not a league "
              f"of free agents.")
        return 1
    if len(teams) < 30:
        print(f"\nREFUSING: only {len(teams)} teams in the output. "
              f"Missing: {sorted(set(bnc.SLUG) - teams)}")
        return 1

    print(f"\n=== {len(rows)} rows, {len(teams)} teams ===")
    print(f"  changed {len(rep['changed'])}   added {len(rep['added'])}   "
          f"carried forward {len(rep['carried'])}   two-way corrected "
          f"{len(rep['two_way'])}   richer label kept {len(rep['kept_vocab'])}")
    for label, key in (("CHANGED", "changed"), ("TWO-WAY CORRECTED", "two_way")):
        if not rep[key]:
            continue
        print(f"\n-- {label} ({len(rep[key])}) --")
        for old, new in rep[key][:400]:
            # NAME THE FIELDS THAT MOVED. A line reading "2y 2026:G|2027:P ->
            # 2y 2026:G|2027:P" looks like a no-op and is not: the change was
            # the team, or guaranteed_years. A report nobody can act on is the
            # same as no report.
            moved = [f for f in FIELDS if (old.get(f) or "") != new[f]]
            extra = ""
            if (old.get("team") or "") != new["team"]:
                extra += f"  [{old.get('team')} -> {new['team']}]"
            if moved == ["guaranteed_years"] or "guaranteed_years" in moved:
                extra += f"  [gtd {old.get('guaranteed_years')} -> {new['guaranteed_years']}]"
            print(f"   {new['player']:24s} {new['team']:4s} "
                  f"{old.get('years_left')}y {old.get('seasons') or '-':30s} -> "
                  f"{new['years_left']}y {new['seasons']}{extra}")
    if rep["added"]:
        print(f"\n-- ADDED, no row in the committed file ({len(rep['added'])}) --")
        for b in rep["added"]:
            print(f"   {b['player']:24s} {b['team']:4s} {b['years_left']}y {b['seasons']}")
    if rep["carried"]:
        print(f"\n-- CARRIED FORWARD, the source has no live row ({len(rep['carried'])}) --")
        for o in rep["carried"][:80]:
            print(f"   {o['player']:24s} {o.get('team'):4s} {o.get('seasons')}")
    if rep["kept_guarantee"]:
        print(f"\n-- GUARANTEE MARKER KEPT from the committed file "
              f"({len(rep['kept_guarantee'])}) --")
        print("   The scrape marks non-guaranteed money with an italic and is "
              "demonstrably weak at it; shape is taken from the scrape, "
              "guarantee detail is not.")
        for old, b, merged in rep["kept_guarantee"][:60]:
            print(f"   {old['player']:24s} scrape {b['seasons']:30s} kept {merged}")
    if rep["shrunk"]:
        print(f"\n-- SHORTER THAN THE COMMITTED FILE, CHECK THESE ({len(rep['shrunk'])}) --")
        print("   A deal only loses a season by waiver, and waived players are "
              "already excluded as dead money.")
        print("   So each of these is either a declined option (real) or a "
              "truncated non-guaranteed tail (not).")
        for old, new in rep["shrunk"]:
            print(f"   {new['player']:24s} {new['team']:4s} committed "
                  f"{old.get('years_left')}y {old.get('seasons'):30s} -> "
                  f"source {new['years_left']}y {new['seasons']}")
    if rep["overridden"]:
        print(f"\n-- HAND-VERIFIED OVERRIDE APPLIED ({len(rep['overridden'])}) --")
        for old, new, src in rep["overridden"]:
            print(f"   {new['player']:24s} {new['team']:4s} {new['years_left']}y "
                  f"{new['seasons']}\n      {src}...")
    if rep["stale_override"]:
        print(f"\n-- OVERRIDE FOR AN EARLIER SEASON, NOT APPLIED "
              f"({len(rep['stale_override'])}) --")
        print(f"   data/contract_years_overrides.csv pins these to a season before "
              f"{CUR_SEASON}. Re-adjudicate each for this season (a seasons list "
              f"from {START}) or delete it:")
        for row, o in rep["stale_override"]:
            print(f"   {row['player']:24s} {row['team']:4s} override {o.get('seasons')}")
    if rep["kept_vocab"]:
        print(f"\n-- RICHER LABEL KEPT, the source cannot spell it ({len(rep['kept_vocab'])}) --")
        for old, new in rep["kept_vocab"]:
            print(f"   {new['player']:24s} {old['last_year_type']}")

    if not write:
        print(f"\ndry run, nothing written. Pass --write to save {CSV.name}.")
        return 0
    write_csv(rows, CSV)
    print(f"\nwrote {CSV.relative_to(ROOT)} ({len(rows)} rows)")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--from-dir", type=Path, default=None,
                    help="parse already-saved team pages instead of fetching")
    a = ap.parse_args()
    sys.exit(main(a.write, a.from_dir))
