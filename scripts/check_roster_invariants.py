"""Roster legality and integrity checks for data/master_roster.csv.

    /opt/anaconda3/bin/python3 -u scripts/check_roster_invariants.py

Read-only. Prints PASS/FAIL per check, exits non-zero on any failure.

RUN THIS EVERY VERIFICATION ROUND. On 2026-10-19 Barrett asked whether the
roster updates were actually right, and the answer was no: four teams carried 16
standard contracts, which the CBA never allows, one carried 13, and three
carried four two-ways against a maximum of three. Nothing in the repo would have
told us.

The cause is worth remembering. That round processed the five waivers that
created DEAD MONEY and skipped roughly a hundred Exhibit 10 camp cuts on the
grounds that they were cap-neutral. They are cap-neutral. They are not
ROSTER-neutral, and conflating those two is what left non-players on team
sheets. A cut always changes the roster even when it changes no money.

A missing row is as bad as a wrong one. app.py treats absence from this file as
"not under contract, so show him as available", so a two-way the file never knew
about is offered on the board as a free agent. Kevin McCullar Jr. was doing
exactly that.

Counts are checked against the CBA limits, which do not move. Comparing against
a published league-wide count (Hoops Rumors keeps one) catches the rest, but
that needs a human with a browser, so it is not automated here.
"""
from __future__ import annotations

import collections
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from utils import NameIndex, normalize  # noqa: E402

# CBA: 15 standard maximum, 14 minimum during the regular season (a team may sit
# at 13 for up to two weeks, and 28 days across a season, so 13 is a WARN not a
# FAIL). Two-ways cap at 3 and do not count toward the 15.
MAX_STD, MIN_STD, HARD_MIN_STD, MAX_TW = 15, 14, 13, 3

results: list[tuple[str, str, str]] = []


def record(state: str, name: str, detail: str) -> None:
    results.append((state, name, detail))


def rows_of(path) -> list:
    with open(path) as fh:
        return list(csv.DictReader(
            l for l in fh if l.strip() and not l.lstrip().startswith("#")))


def headers_of(path) -> list:
    """The field names DictReader will actually use.

    Worth its own helper because a broken header is invisible downstream: every
    row's `player` comes back blank, the `if not nm: continue` below skips all
    of them, and the check reports PASS having validated nothing. A blank line
    above the header of a comment-headed CSV does exactly this.
    """
    with open(path) as fh:
        rdr = csv.DictReader(
            l for l in fh if l.strip() and not l.lstrip().startswith("#"))
        return list(rdr.fieldnames or [])


with open(ROOT / "data" / "master_roster.csv") as fh:
    rows = list(csv.DictReader(
        l for l in fh if l.strip() and not l.lstrip().startswith("#")))

std, tw, fa = collections.Counter(), collections.Counter(), collections.Counter()
for r in rows:
    k = (r.get("kind") or "").strip()
    if k == "standard":
        std[r["team"]] += 1
    elif k == "two_way":
        tw[r["team"]] += 1
    elif k == "free_agent":
        fa[r["team"]] += 1

teams = sorted(set(std) | set(tw) | set(fa))

# ── 1. field widths ──────────────────────────────────────────────────────────
bad_width = [r.get("player") for r in rows if len(r) != 7]
record("FAIL" if bad_width else "PASS", "row widths",
       f"malformed: {bad_width}" if bad_width else f"all {len(rows)} rows have 7 fields")

# ── 2. thirty teams ──────────────────────────────────────────────────────────
record("PASS" if len(teams) == 30 else "FAIL", "team count",
       f"{len(teams)} distinct teams" + ("" if len(teams) == 30 else " (expected 30)"))

# ── 3. standard contracts within the CBA limits ──────────────────────────────
# Over 15 FAILS, except a team inside a dated utils.ROSTER_LIMIT_ALLOWANCES entry
# (a reported trade waiting on that team's own cuts), which WARNS until the day
# it ends and FAILS after it. The roster spine builder applies the same rule.
from utils import ROSTER_LIMIT_ALLOWANCES, roster_max_standard  # noqa: E402
over = {t: std[t] for t in teams if std[t] > roster_max_standard(t)}
allowed = {t: std[t] for t in teams if MAX_STD < std[t] <= roster_max_standard(t)}
under = {t: std[t] for t in teams if std[t] < HARD_MIN_STD}
at13 = {t: std[t] for t in teams if std[t] == HARD_MIN_STD}
if over:
    record("FAIL", f"standard <= {MAX_STD}",
           "OVER THE LIMIT, never legal: " + ", ".join(f"{t}={n}" for t, n in over.items()))
elif allowed:
    record("WARN", f"standard <= {MAX_STD}",
           "over, under a dated allowance: " + "; ".join(
               f"{t}={n} until {ROSTER_LIMIT_ALLOWANCES[t]['until']} "
               f"({ROSTER_LIMIT_ALLOWANCES[t]['why']})" for t, n in allowed.items()))
else:
    record("PASS", f"standard <= {MAX_STD}", "no team over the maximum")
if under:
    record("FAIL", f"standard >= {HARD_MIN_STD}",
           "below even the temporary floor: " + ", ".join(f"{t}={n}" for t, n in under.items()))
elif at13:
    record("WARN", f"standard >= {MIN_STD}",
           "at 13, legal only for two weeks: " + ", ".join(f"{t}={n}" for t, n in at13.items()))
else:
    record("PASS", f"standard >= {MIN_STD}", "every team at 14 or 15")

# ── 4. two-ways within the limit ─────────────────────────────────────────────
tw_over = {t: tw[t] for t in teams if tw[t] > MAX_TW}
record("FAIL" if tw_over else "PASS", f"two-way <= {MAX_TW}",
       ("OVER THE LIMIT: " + ", ".join(f"{t}={n}" for t, n in tw_over.items()))
       if tw_over else "no team over three two-ways")

# ── 5. a team with no two-ways at all is almost certainly missing rows ───────
# Not illegal, but every team normally fills all three slots, and 0 is what a
# wholesale gap looks like: NYK read 0 while carrying three.
tw_zero = [t for t in teams if tw[t] == 0]
record("WARN" if tw_zero else "PASS", "two-way coverage",
       (f"{tw_zero} carry none, which usually means rows are missing rather than empty slots")
       if tw_zero else "every team has at least one two-way on file")

# ── 6. nobody listed twice ───────────────────────────────────────────────────
seen = collections.Counter(normalize(r["player"]) for r in rows if r.get("player"))
dupes = {k: v for k, v in seen.items() if v > 1}
record("FAIL" if dupes else "PASS", "no duplicate players",
       f"{len(dupes)} duplicated: {list(dupes)[:6]}" if dupes else f"{len(seen)} distinct players")

# ── 7. a $0 free agent with no est value is DROPPED by build_redraft_pool ────
import re  # noqa: E402
missing_est = [r["player"] for r in rows
               if (r.get("kind") or "").strip() == "free_agent"
               and float(r.get("salary_M") or 0) <= 0
               and not re.search(r"est\s+value\s*\$([0-9.]+)M", r.get("notes") or "", re.I)]
record("WARN" if missing_est else "PASS", "free agents priced for the pool",
       (f"{len(missing_est)} have no 'est value' phrase, so build_redraft_pool drops them. "
        f"Fine for fringe players with no model value; add the model pcv for anyone who should "
        f"appear. e.g. {missing_est[:4]}")
       if missing_est else "every $0 free agent carries an est value")

# ── 8. a player cannot be under contract and a free agent at once ────────────
by_name: dict[str, set[str]] = collections.defaultdict(set)
for r in rows:
    by_name[normalize(r["player"])].add((r.get("kind") or "").strip())
both = [n for n, ks in by_name.items() if "free_agent" in ks and ks & {"standard", "two_way"}]
record("FAIL" if both else "PASS", "no player both signed and free",
       f"{both[:6]}" if both else "no contradictory rows")


# ── 8b. data/unavailable_players.csv ───────────────────────────────────────
# Two ways this file goes wrong, both silent. A row that fails validation (bad
# reason, no date, no source) is DROPPED by utils.unavailable_players, so the
# player goes on being offered as a free agent -- the exact failure the file
# exists to prevent. And a name nobody can resolve does nothing at all, which
# looks identical to the player being available.
from utils import unavailable_players, NameIndex, UNAVAILABLE_PATH  # noqa: E402
_gone = unavailable_players()
_raw = 0
if UNAVAILABLE_PATH.exists():
    with open(UNAVAILABLE_PATH) as fh:
        _raw = sum(1 for r in csv.DictReader(l for l in fh if l.strip()
                                             and not l.lstrip().startswith("#"))
                   if (r.get("player") or "").strip())
_by_reason = collections.Counter(v["reason"] for v in _gone.values())
record("FAIL" if _raw != len(_gone) else "PASS", "unavailable rows carry reason + date + source",
       (f"{_raw - len(_gone)} of {_raw} row(s) dropped as invalid, so they do nothing")
       if _raw != len(_gone)
       else (f"all {_raw} valid: " + ", ".join(f"{n} {r}" for r, n in sorted(_by_reason.items()))
             if _gone else "nobody listed"))

_mr_idx = NameIndex({r["player"]: True for r in rows})
_unresolved = [n for n in _gone if not _mr_idx.get(n)]
record("WARN" if _unresolved else "PASS", "unavailable names resolve against a roster row",
       (f"{len(_unresolved)} have no master_roster row: {_unresolved[:8]}. NOT an error by "
        f"itself -- a player who has left the NBA is exactly the one who falls out of the "
        f"roster files, and the free-agent surfaces join on the BOARD's names, not this "
        f"one. Check the spelling matches the board.")
       if _unresolved else f"all {len(_gone)} resolve")

_gone_rostered = [n for n in _gone
                  if by_name[normalize(n)] & {"standard", "two_way"}]
record("FAIL" if _gone_rostered else "PASS", "nobody unavailable and rostered",
       (f"{_gone_rostered} hold an NBA roster spot per master_roster, so one of the two "
        f"files is wrong") if _gone_rostered else "no contradictory rows")


# ── 9. the hand-set override files actually resolve ──────────────────────────
# A misspelled name in either file does NOTHING, silently: the lookup misses and
# the player keeps his scraped position or his score-ranked slot. Nobody would
# notice except by staring at the depth chart and wondering why an instruction
# did not take.
SLOT_FIRST = {"PG", "SG", "SF", "PF", "C", "G", "F"}
roster_idx = NameIndex({r["player"]: r for r in rows if r.get("player")})
for fname, poscol, must_have in (("position_overrides.csv", "pos", ("player", "pos")),
                                 ("depth_order.csv", None, ("player",))):
    fp = ROOT / "data" / fname
    if not fp.exists():
        record("WARN", f"{fname}", "absent")
        continue
    hdr = headers_of(fp)
    absent_cols = [c for c in must_have if c not in hdr]
    if absent_cols:
        record("FAIL", f"{fname} header",
               f"missing column(s) {absent_cols}; header reads {hdr}. Every row's "
               f"field would read blank and this check would skip all of them and "
               f"still report PASS, so the header is checked before the rows.")
        continue
    unresolved, badpos, badcond, checked = [], [], [], 0
    for r in rows_of(fp):
        nm = (r.get("player") or "").strip()
        if not nm:
            continue
        checked += 1
        if roster_idx.get(nm) is None:
            unresolved.append(nm)
        if poscol:
            first = ((r.get(poscol) or "").split("/")[0] or "").strip().upper()
            if first not in SLOT_FIRST:
                badpos.append(f"{nm}={r.get(poscol)!r}")
            alt = ((r.get("alt_pos") or "").split("/")[0] or "").strip().upper()
            if (r.get("alt_pos") or "").strip() and alt not in SLOT_FIRST:
                badpos.append(f"{nm} alt={r.get('alt_pos')!r}")
            # one name, or several joined by ";" (utils.alt_condition_holds):
            # each must resolve, or that condition can never hold
            for dep in (d.strip() for d in (r.get("alt_when_out") or "").split(";")):
                if dep and roster_idx.get(dep) is None:
                    unresolved.append(f"{dep} (alt_when_out for {nm})")
        # A conditional pin (since 2026-12-21) names a TEAMMATE. Misspelled, the
        # condition never holds and the pin silently never fires, which is this
        # check's whole reason to exist; on another team it means nothing.
        wo = (r.get("when_out") or "").strip()
        wa = (r.get("when_active") or "").strip()
        if wo and wa:
            badcond.append(f"{nm} names both when_out and when_active")
        for cond, col in ((wo, "when_out"), (wa, "when_active")):
            if not cond:
                continue
            hit = roster_idx.get(cond)
            if hit is None:
                unresolved.append(f"{cond} ({col} for {nm})")
            elif (hit.get("team") or "").strip() != (r.get("team") or "").strip():
                badcond.append(f"{cond} ({col} for {nm}) is not on {r.get('team')}")
    detail = []
    if badcond:
        detail.append("bad conditions: " + ", ".join(badcond[:5]))
    if unresolved:
        detail.append("unresolved names: " + ", ".join(unresolved[:5]))
    if badpos:
        detail.append("unmappable positions: " + ", ".join(badpos[:5]))
    if not checked:
        detail.append("validated ZERO rows, so a PASS here would mean nothing")
    record("FAIL" if detail else "PASS", f"{fname} resolves",
           "; ".join(detail) if detail else
           f"all {checked} rows in {fname} resolve against master_roster")


# ── 9b. data/team_corrections.csv ────────────────────────────────────────────
# The hand-set team file, wired into build_ranked_blended on 2026-11-28. A row
# here outranks the board's own Team, so a bad row publishes a wrong team on the
# homepage rather than doing nothing. It is checked harder than the position
# files for that reason: a free_agent row's team is the RIGHTS HOLDER, so an
# override copied from one would put Chris Paul on Toronto.
from utils import TEAM_HEX  # noqa: E402

_tcname = "team_corrections.csv"
_tcp = ROOT / "data" / _tcname
if not _tcp.exists():
    record("WARN", _tcname, "absent")
else:
    _hdr = headers_of(_tcp)
    _absent = [c for c in ("player", "team") if c not in _hdr]
    if _absent:
        record("FAIL", f"{_tcname} header",
               f"missing column(s) {_absent}; header reads {_hdr}")
    else:
        _bad, _n = [], 0
        _by_norm = {normalize(r["player"]): r for r in rows if r.get("player")}
        for r in rows_of(_tcp):
            nm = (r.get("player") or "").strip()
            tm = (r.get("team") or "").strip().upper()
            if not nm and not tm:
                continue
            _n += 1
            if not nm or not tm:
                _bad.append(f"{nm or '(no name)'}: incomplete row")
                continue
            m = _by_norm.get(normalize(nm))
            if m is None:
                _bad.append(f"{nm}: names nobody in master_roster.csv")
                continue
            if tm not in TEAM_HEX:
                _bad.append(f"{nm}: {tm!r} is not one of the 30 team codes")
                continue
            kind = (m.get("kind") or "").strip()
            if kind not in ("standard", "two_way"):
                _bad.append(f"{nm}: master_roster kind is {kind!r}, not standard/two_way "
                            f"(a free_agent row's team is the rights holder)")
                continue
            if (m.get("team") or "").strip() != tm:
                _bad.append(f"{nm}: says {tm} but master_roster says "
                            f"{(m.get('team') or '').strip()}")
        record("FAIL" if _bad else "PASS", f"{_tcname} resolves",
               "; ".join(_bad[:5]) if _bad else
               (f"all {_n} rows name a rostered master_roster player and agree with his team"
                if _n else "no rows to check (file is header-only)"))


# ── report ───────────────────────────────────────────────────────────────────
print()
print(f"  ROSTER INVARIANTS    {sum(std.values())} standard, {sum(tw.values())} two-way, "
      f"{sum(fa.values())} free agents, {len(rows)} rows")
print()
width = max(len(n) for _, n, _ in results)
for state, name, detail in results:
    print(f"  [{state:4}] {name:{width}}  {detail}")

print()
print("  per team (standard + two-way):")
line = []
for t in teams:
    mark = "!" if (std[t] > MAX_STD or std[t] < MIN_STD or tw[t] > MAX_TW) else " "
    line.append(f"{t} {std[t]:>2}+{tw[t]}{mark}")
for i in range(0, len(line), 6):
    print("    " + "   ".join(line[i:i + 6]))

fails = [r for r in results if r[0] == "FAIL"]
warns = [r for r in results if r[0] == "WARN"]
print()
if fails:
    print(f"  FAIL: {len(fails)} invariant(s) broken. The roster is not in a legal state.")
else:
    print(f"  PASS: every hard invariant holds" + (f", {len(warns)} warning(s)" if warns else ""))
print()
sys.exit(1 if fails else 0)
