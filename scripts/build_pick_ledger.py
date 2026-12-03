"""Build the engine-ready pick ledger from data/pick_ledger.csv.

The CSV holds ONLY deviations from default ownership (a team owning its own
unencumbered pick emits no row) for BOTH rounds; this script generates the
defaults, enforces the ledger invariants, computes each team's Stepien coverage
per the verified spec (firsts only -- seconds are Stepien-exempt), and writes
cache/pick_ledger.json for the trade machine.

Coverage semantics (docs/plan_trade_machine.md 5.1-5.5 + S9.15, conservative):
  - `guaranteed_first` column, if set       -> that answer, and nothing below
  - unprotected pick controlled by T        -> T covered for that year
  - own pick encumbered only by a swap      -> origin still covered (ends with
    the worse first); the swap HOLDER gains no coverage from the right
  - any protection/conditionality           -> NOBODY covered by that pick
    (possibility standard: it might convey, or might not)

The `guaranteed_first` override exists because `protection` was being asked to
mean two incompatible things: "might not convey to the holder at all" and "a
swap on a pick the origin keeps either way". Only the first should zero
coverage, but every protection string got that reading, so five teams showed no
guaranteed first in a year they are guaranteed one. Too little coverage makes
the tool REFUSE legal trades -- the failure nobody reports, because a refusal
looks like a rule working.

Three flags, all of them facts that previously lived in `notes`, which the
engine renders and never reads:
  - forfeited        pick extinguished by the league; reaches nobody, covers
                     nobody, but still occupies its origin-year slot
  - frozen           retained and Stepien-covering, but not tradeable
  - guaranteed_first explicit answer to "does THIS pick reach its holder as a
                     first of its own, in every branch?" (per row: coverage
                     is counted per year); blank means infer

Invariants enforced (build fails loudly):
  - every (origin, year) at most one row; abbrs valid; years 2027-2033
  - exactly 30 original firsts per draft year after defaults are generated

Run after editing data/pick_ledger.csv. Output: cache/pick_ledger.json
  { "asof": ..., "teams": { ABBR: { "covered": [years], "controls": [ {pick...} ] } } }
"""
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from utils import pick_guarantee                            # noqa: E402

SRC = ROOT / "data" / "pick_ledger.csv"
OUT = ROOT / "cache" / "pick_ledger.json"

TEAMS = ["ATL", "BKN", "BOS", "CHA", "CHI", "CLE", "DAL", "DEN", "DET", "GSW",
         "HOU", "IND", "LAC", "LAL", "MEM", "MIA", "MIL", "MIN", "NOP", "NYK",
         "OKC", "ORL", "PHI", "PHX", "POR", "SAC", "SAS", "TOR", "UTA", "WAS"]
YEARS = list(range(2027, 2034))


def main() -> None:
    rows = {}
    rows2 = {}            # round-2 picks: full league-wide coverage, Stepien-exempt
    # THE LEDGER'S asof IS THE LAST LEAGUE-WIDE VERIFICATION, and it comes from
    # an explicit header directive -- never from the rows.
    #
    # It used to be "whichever row carried an asof last wins", which meant that
    # adding ONE row dated today silently advanced the whole file's asof. On
    # 2026-12-01 a single new Suns row moved it from 2026-07-27 to 2026-12-01
    # and so claimed the entire ledger had been re-verified, when seven rows had
    # been. A row's asof is that ROW's provenance. Re-dating a file is not
    # re-verifying it, and the claim outlives whoever knew better.
    header = "".join(x for x in SRC.read_text().splitlines(keepends=True)
                     if x.lstrip().startswith("#"))
    m = re.search(r"^#\s*verified_asof:\s*(\d{4}-\d{2}-\d{2})\s*$",
                  header, re.M)
    assert m, ("data/pick_ledger.csv needs a '# verified_asof: YYYY-MM-DD' "
               "header line naming the last LEAGUE-WIDE verification")
    asof = m.group(1)
    edits = []
    with SRC.open() as f:
        for r in csv.DictReader(x for x in f if not x.lstrip().startswith("#")):
            if r.get("asof"):
                edits.append(r["asof"].strip())
            year, origin = int(r["year"]), r["origin"].strip()
            rnd = int(r.get("round") or 1)
            assert origin in TEAMS, f"bad origin {origin!r}"
            assert r["controlled_by"].strip() in TEAMS, f"bad controller in {r}"
            assert year in YEARS, f"year out of range in {r}"
            rec = {
                "year": year, "origin": origin, "round": rnd,
                "controlled_by": r["controlled_by"].strip(),
                "protection": r.get("protection", "").strip(),
                "swap_with": r.get("swap_with", "").strip(),
                # explicit right holder for two-sided swap recordings
                # (swap_with alone is the COUNTERPARTY, not the holder)
                "swap_holder": (r.get("swap_holder") or "").strip(),
                "notes": r.get("notes", "").strip(),
                # A pick the league has EXTINGUISHED. Not "owned by nobody":
                # it is never made, so the round has one fewer selection.
                # Added 2026-12-01: on 2026-09-02 the NBA stripped the Clippers
                # of five firsts (2029-2033) for cap circumvention, and this
                # file had no way to say so. Four of them were LAC's own, which
                # under the deviations-only rule meant NO ROW, which this file
                # reads as "clean and unencumbered" -- so the trade machine
                # offered five picks that do not exist.
                "forfeited": (r.get("forfeited") or "").strip().lower()
                             in ("1", "true", "yes"),
                # A pick the team KEEPS but cannot trade until a freeze lifts
                # (CBA pick-protection carry-over). Unlike forfeited, it still
                # covers its Stepien year -- the team owns a first that year,
                # it just cannot move it.
                # Added 2026-12-01. This was previously expressed ONLY as prose
                # in `notes`, which pages/Trade_Machine.py scanned for the
                # words frozen/untradeable/untradable. That mechanism inverted
                # two Suns picks: PHX 2032 IS frozen per two trackers but its
                # row had no row at all, so it was offered as clean; while PHX
                # 2033 (clean, held by CHA) was silently dropped from
                # Charlotte's tradeable list because its notes MENTIONED the
                # 2032 freeze. A sentence about one pick disabled another.
                "frozen": (r.get("frozen") or "").strip().lower()
                          in ("1", "true", "yes"),
                # Does THIS pick reach its holder as a first of its own, in
                # every branch? Blank means "infer from the columns" (the
                # historic behaviour). Set it only where the prose decides the
                # answer and the columns cannot. A per-ROW question since
                # covered_count (2026-12-02): each yes adds one first to the
                # year's count, so never a yes because the team holds some
                # other first that year.
                #
                # Added 2026-12-01. `protection` was carrying two different
                # meanings and the Stepien check could not separate them:
                #   (a) "might not convey to the holder at all" -> covers nobody
                #   (b) "a swap on a pick the origin keeps either way" -> still
                #       a first, so it DOES cover the year
                # Everything with a protection string was treated as (a), so
                # five teams showed no guaranteed first in a year they are in
                # fact guaranteed one (BOS 2028, LAC 2029, MIN 2030, NOP 2027,
                # ORL 2029 -- all swaps where two picks exist and each side
                # ends with one). Fewer covered years makes the tool MORE
                # restrictive, so this was refusing legal trades rather than
                # permitting illegal ones. PHI 2028 and UTA 2027 keep the
                # historic answer: those two really can lose the pick.
                "guaranteed_first": (r.get("guaranteed_first") or "").strip().lower(),
                # display only: the uniform descriptor, the title tag, and for
                # a swap the end this team holds and its counterparties
                "card": (r.get("card") or "").strip(),
                "kind": (r.get("kind") or "").strip(),
                "end": (r.get("end") or "").strip().lower(),
                "cpty": (r.get("cpty") or "").strip(),
                # display only: who keeps it inside the protected range and the
                # line on that team's locked "Owed to" card; a rolling debt's id
                # and, on the row that stands for it, the years it can convey in
                "keeper": (r.get("keeper") or "").strip(),
                "owed": (r.get("owed") or "").strip(),
                "debt": (r.get("debt") or "").strip(),
                "span": (r.get("span") or "").strip(),
            }
            key = (origin, year)
            bucket = rows2 if rnd == 2 else rows
            assert key not in bucket, f"duplicate ledger row for r{rnd} {key}"
            bucket[key] = rec

    # defaults: every unlisted (origin, year) pick -- first AND second -- is an
    # unencumbered own pick. The round-2 side of the CSV is verified league-wide
    # (2026-07-27 workflow), so like firsts it lists only deviations.
    all_picks = []
    for y in YEARS:
        for t in TEAMS:
            all_picks.append(rows.get((t, y)) or {
                "year": y, "origin": t, "controlled_by": t, "round": 1,
                "protection": "", "swap_with": "", "notes": "",
                "forfeited": False, "frozen": False,
                "guaranteed_first": "", "card": "", "kind": "", "end": "", "cpty": "",
                "keeper": "", "owed": "", "debt": "", "span": "",
            })
            all_picks.append(rows2.get((t, y)) or {
                "year": y, "origin": t, "controlled_by": t, "round": 2,
                "protection": "", "swap_with": "", "notes": "",
                "forfeited": False, "frozen": False,
                "guaranteed_first": "", "card": "", "kind": "", "end": "", "cpty": "",
                "keeper": "", "owed": "", "debt": "", "span": "",
            })
    for rnd in (1, 2):
        per_year = {y: sum(1 for p in all_picks
                           if p["year"] == y and p["round"] == rnd) for y in YEARS}
        assert all(n == 30 for n in per_year.values()), \
            f"round-{rnd} pick count broken: {per_year}"

    teams = {t: {"covered": [], "controls": []} for t in TEAMS}
    # How MANY covering firsts each team holds per year, not just whether it
    # holds one. A team that sends one of two 2029 firsts still has a 2029
    # first; with only a set of years, both trade engines dropped the whole
    # year on any outgoing first and refused legal trades (Barrett, 2026-12-02:
    # "fix the sender side too").
    counts = {t: {} for t in TEAMS}

    def cover(team, year):
        teams[team]["covered"].append(year)
        counts[team][year] = counts[team].get(year, 0) + 1
    forfeited = [p for p in all_picks if p.get("forfeited")]
    for p in all_picks:
        # A FORFEITED PICK REACHES NOBODY. It is left out of `controls`, so no
        # team can trade it, and out of `covered`, so Stepien sees the year as
        # having no first -- which is the real consequence and the one a trade
        # tool has to respect. It stays in all_picks above so the 30-per-year
        # invariant still counts the origin-year slot.
        if p.get("forfeited"):
            continue
        ctrl = p["controlled_by"]
        teams[ctrl]["controls"].append(p)
        if p.get("round", 1) == 2:
            continue                       # seconds: tradable, Stepien-exempt
        # an explicit answer outranks every inference below. Parsed by the
        # SHARED helper, which the Trade Machine payload also calls, so the
        # server baseline and the JS recomputation cannot drift apart.
        gf = pick_guarantee(p)
        if gf is True:
            cover(ctrl, p["year"])
            continue
        if gf is False:
            continue
        if p["protection"]:
            continue                       # protected: covers nobody (S9.15)
        if p["swap_with"] and ctrl == p["origin"]:
            cover(p["origin"], p["year"])  # worse-of still a first
        else:
            cover(ctrl, p["year"])
    for t in TEAMS:
        teams[t]["covered"] = sorted(set(teams[t]["covered"]))
        # JSON object keys are strings; readers convert back
        teams[t]["covered_count"] = {str(y): n for y, n in sorted(counts[t].items())}
        teams[t]["controls"].sort(key=lambda p: (p["year"], p["origin"]))

    # sanity: nobody can cover more years than exist, and a team with zero
    # coverage in consecutive years is worth flagging loudly (data smell)
    for t, d in teams.items():
        gaps = [y for y in YEARS if y not in d["covered"]]
        for a, b in zip(gaps, gaps[1:]):
            if b == a + 1:
                print(f"  note: {t} has no guaranteed first in {a}+{b} "
                      f"(legal only if pre-existing; new trades must not worsen it)")

    if forfeited:
        print(f"  {len(forfeited)} FORFEITED pick(s), controlled by nobody and "
              f"tradeable by nobody:")
        for p in sorted(forfeited, key=lambda x: (x["year"], x["origin"])):
            print(f"     {p['year']} {p['origin']} round {p['round']}")
    frozen = [p for p in all_picks if p.get("frozen")]
    if frozen:
        print(f"  {len(frozen)} FROZEN pick(s), retained (and Stepien-covering) "
              f"but NOT tradeable:")
        for p in sorted(frozen, key=lambda x: (x["year"], x["origin"])):
            print(f"     {p['year']} {p['origin']} round {p['round']} "
                  f"-> held by {p['controlled_by']}")
    OUT.write_text(json.dumps({"asof": asof,
                               # most recent individual row edit, which is NOT
                               # a verification date for anything but that row
                               "last_edit": max(edits) if edits else asof,
                               "teams": teams}, separators=(",", ":")))
    print(f"wrote {OUT.name}: 420 picks (210 firsts + 210 seconds), "
          f"{len(rows)} + {len(rows2)} encumbered, "
          f"{sum(len(d['covered']) for d in teams.values())} covered team-years")


if __name__ == "__main__":
    sys.exit(main())
