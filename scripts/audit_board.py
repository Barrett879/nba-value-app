"""Invariant sweep of the pre-computed Front Office board (cache/fa_board_v1.json):
re-sign cap plan, best-fits, pursue, and text hygiene across all 30 teams. Pure
JSON checks, so it's fast and re-runnable.

READ-ONLY, and that is load-bearing. The board is a DELIBERATELY FROZEN
projection: cache/fa_board_v1.json holds what the model predicted for the 2026
offseason, and data/real_signings_2026.csv records what actually happened so the
two can be scored against each other. Rebuilding the board to make this sweep
pass would delete the prediction and silently improve our own accuracy. If a
check fires, fix the builder or the check -- never regenerate the artifact to
make the red go away.

Usage:  /opt/anaconda3/bin/python3 -u scripts/audit_board.py [board.json]

The optional path exists so the checks can be mutation-tested against a COPY.
Never point a test at the real artifact and never let a test write to it.

2026-11-29: THIS SCRIPT HAD NOT RUN SINCE JULY. It died on
`abs(run - k["running_M"])` with a TypeError against None, and `grep -c
audit_board` returned 0 for both scripts/nightly.py and
scripts/refresh_live_season.py, so nothing noticed for four and a half months.
The crash was the FIRST of five disagreements with the builder, not the only
one -- see the re-sign block below. It is wired into refresh_live_season.py now.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
BOARD = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "cache" / "fa_board_v1.json"
d = json.loads(BOARD.read_text())
T = d["teams"]

K = ["MISSING_FIELD", "RESIGN_RUNNING", "RESIGN_ZONE", "RESIGN_KEEP", "RESIGN_ALLIN",
     "RESIGN_COST", "RESIGN_ORDER", "RESIGN_WALK", "RESIGN_BARRETT_JOIN",
     "BESTFIT_GRADE", "BESTFIT_DUP_POS", "BESTFIT_DUP_NAME",
     "PURSUE_OVER_VALUE", "PURSUE_DUP", "EMDASH", "COMMITTED_LOW"]
issues = {k: [] for k in K}

# Coverage, printed whether or not anything fires. A team with no resign_plan is
# skipped by every check below, and "skipped" must never look like "passed":
# NOP once sat at a bare "none" for ten weeks because every test filtered to the
# populated rows first.
no_plan = []


def primary(pos):
    return str(pos).split("/")[0]


def expected_zone(k, p):
    """The zone the builder would have written for this row.

    resign_plan in scripts/build_fa_board.py produces exactly four row states,
    and each one pins the zone. Verified against all 26 populated plans on
    2026-11-29 (51 + 15 + 14 + 2 = 82 rows, every zone accounted for):

        worth=False                    -> "walk"    (15)  running_M is None,
                                                          cost NOT in the total,
                                                          and no `afford` key
        worth, not afford              -> "over"    (14)
        worth, afford, keep            -> "ok"/"tax" by the thresholds  (51)
        worth, afford, NOT keep        -> "noroom"  (2)   squeezed out by the
                                                          15-man limit AFTER the
                                                          plan was costed, so he
                                                          is affordable and
                                                          still does not fit

    The old single formula knew only ok/tax/over, so it would have reported all
    31 walk/over/noroom rows as wrong the moment it stopped crashing.
    """
    if not k.get("worth"):
        return "walk"
    if not k.get("afford"):
        return "over"
    if not k.get("keep"):
        return "noroom"
    r = k["running_M"]
    return "ok" if r < p["tax_M"] else "tax" if r < p["apron2_M"] else "over"


for ab, b in T.items():
    for f in ("name", "timeline", "needs", "best_fits", "resign", "pursue"):
        if f not in b:
            issues["MISSING_FIELD"].append(f"{ab}: missing {f}")

    # ── best fits: valid grade, deduped by primary position + by name ───────────
    seen_pos, seen_name = set(), set()
    for f in b.get("best_fits", []):
        if f["grade"] not in ("A+", "A", "A-", "B+", "B"):
            issues["BESTFIT_GRADE"].append(f"{ab}: {f['name']} grade '{f['grade']}'")
        pp = primary(f["pos"])
        if pp in seen_pos:
            issues["BESTFIT_DUP_POS"].append(f"{ab}: two best fits at {pp} ({f['name']})")
        if f["name"] in seen_name:
            issues["BESTFIT_DUP_NAME"].append(f"{ab}: {f['name']} listed twice")
        seen_pos.add(pp)
        seen_name.add(f["name"])

    # ── pursue: offer never exceeds market value; no dup players ────────────────
    pnames = [x["name"] for x in b["pursue"]]
    if len(pnames) != len(set(pnames)):
        issues["PURSUE_DUP"].append(f"{ab}: duplicate in pursue")
    for x in b["pursue"]:
        if x["offer_M"] > x["value_M"] + 0.6:
            issues["PURSUE_OVER_VALUE"].append(
                f"{ab}: {x['name']} offer ${x['offer_M']}M > value ${x['value_M']}M")

    # ── re-sign: cost == market value (Bird rights pay full value) ──────────────
    for x in b["resign"]:
        if abs(x["offer_M"] - x["value_M"]) > 0.6:
            issues["RESIGN_COST"].append(
                f"{ab}: {x['name']} keep ${x['offer_M']}M != value ${x['value_M']}M")

    # ── re-sign cap plan: running total, zones, keep flag, ordering ─────────────
    p = b.get("resign_plan")
    if not p:
        no_plan.append((ab, len(b.get("resign") or []), b.get("committed_M")))
    else:
        if p["committed_M"] < 50:
            issues["COMMITTED_LOW"].append(f"{ab}: committed ${p['committed_M']}M (<50, should've been skipped)")
        # RESERVE counts. The builder opens with `running = committed + reserve`
        # (the rookie-scale money owed to the team's own first-round picks), so
        # starting from committed alone understates every row's expected total.
        run = p["committed_M"] + p.get("reserve_M", 0)
        last_barrett = None
        names = {x["name"]: x for x in b["resign"]}
        for k in p["keeps"]:
            if k.get("running_M") is None:
                # A WALK row: worth=False, so the builder `continue`d BEFORE
                # adding his cost. Adding it here is what made the old sweep
                # drift for every row after the first walk. He gets his own
                # invariants instead of being skipped silently.
                if k.get("worth") or k.get("keep") or k.get("zone") != "walk":
                    issues["RESIGN_WALK"].append(
                        f"{ab}: {k['name']} has no running total but "
                        f"worth={k.get('worth')} keep={k.get('keep')} "
                        f"zone={k.get('zone')!r}")
            else:
                run += k["cost_M"]
                if abs(run - k["running_M"]) > 1.1:
                    issues["RESIGN_RUNNING"].append(f"{ab}: {k['name']} running ${k['running_M']}M != ${round(run)}M")
                # keep implies affordable, and affordable is decided on the
                # ROUNDED displayed total, which is what running_M already is.
                if k.get("keep") and not k["running_M"] < p["apron2_M"]:
                    issues["RESIGN_KEEP"].append(
                        f"{ab}: {k['name']} keep=True but running ${k['running_M']}M "
                        f"is not under the apron ${p['apron2_M']}M")
                if k.get("keep") and not k.get("afford"):
                    issues["RESIGN_KEEP"].append(
                        f"{ab}: {k['name']} keep=True but afford={k.get('afford')}")
            ez = expected_zone(k, p)
            if k["zone"] != ez:
                issues["RESIGN_ZONE"].append(f"{ab}: {k['name']} zone '{k['zone']}' != '{ez}'")
            # The keeps row carries its own barrett AND the resign list carries
            # one; they describe the same player and must agree, or the ordering
            # check below is reading a different number than the page shows.
            br = names.get(k["name"], {}).get("barrett")
            if br is None:
                issues["RESIGN_BARRETT_JOIN"].append(
                    f"{ab}: {k['name']} is in resign_plan but not in resign")
            elif k.get("barrett") is not None and abs(br - k["barrett"]) > 1e-6:
                issues["RESIGN_BARRETT_JOIN"].append(
                    f"{ab}: {k['name']} barrett {k['barrett']} in the plan vs {br} in resign")
            if last_barrett is not None and br is not None and br > last_barrett + 1e-6:
                issues["RESIGN_ORDER"].append(f"{ab}: {k['name']} (barrett {br}) ranked below {last_barrett}")
            last_barrett = br if br is not None else last_barrett
        # all_in_M is committed + reserve + EVERY worth-keeping row's cost,
        # including the ones later marked over/noroom: the squeeze-out override
        # rewrites keep and zone, never the money.
        if abs(run - p["all_in_M"]) > 1.1:
            issues["RESIGN_ALLIN"].append(f"{ab}: all_in ${p['all_in_M']}M != ${round(run)}M")

    if "—" in json.dumps(b, ensure_ascii=False):
        issues["EMDASH"].append(f"{ab}: em dash in displayed text")

total = sum(len(v) for v in issues.values())
checked = len(T) - len(no_plan)
print(f"board audit · {len(T)} teams · {total} issues")
print(f"  season {d.get('season')} / contract_season {d.get('contract_season')} · "
      f"{d.get('n_free_agents')} free agents")
print(f"  re-sign plans checked: {checked} of {len(T)}")
if no_plan:
    # Not a failure: the builder returns None when a team has no own free agents
    # (or no plausible committed payroll). Named anyway, so "nobody to re-sign"
    # can never be confused with "the builder broke".
    print(f"  no resign_plan, so not plan-checked: "
          + ", ".join(f"{ab} ({n} own FAs, ${c}M committed)" for ab, n, c in no_plan))
print()
for k, v in issues.items():
    flag = "" if not v else "  <-- "
    print(f"=== {k}: {len(v)} ==={flag}")
    for line in v[:15]:
        print("  ", line)
    if len(v) > 15:
        print(f"   ... and {len(v) - 15} more")
sys.exit(1 if total else 0)
