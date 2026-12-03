#!/usr/bin/env python3
"""The two contract artifacts must agree about who is paid NEXT season.

    /opt/anaconda3/bin/python3 -u scripts/check_contract_years.py [season]

WHY THIS EXISTS. HoopsValue holds the same fact in two files built by different
scripts on different schedules:

    data/contract_years_<season>.csv   how many seasons a deal runs.
                                       Read by the Trade Machine and /Rosters
                                       for the contract-length chip.
    cache/next_contracts_<yr>_v7.pkl   what a player is owed next season.
                                       Read by Rankings for the Next $ column.

Only the second was rebuilt nightly. The first was built from Spotrac, Spotrac
began answering 403 on 2026-11-18, and nothing noticed, because NOTHING HAD EVER
COMPARED THEM. By 2026-11-30 they disagreed about 17 players, and the site
published both answers at once: the Trade Machine showed Stephen Curry on an
expiring deal while Rankings showed him $55.7M for 2027-28. Kawhi Leonard was
the same, at $56.1M, and still on the Clippers four months after he was traded.

THE INVARIANT. A player with money next season has a contract that runs into
next season. Stated over the two files: if next_contracts prices him, then
contract_years must not say his deal ends this season, and the other way round.

Both directions are checked, because they fail differently. The first catches a
STALE contract_years (an extension it never saw). The second catches a stale or
over-long contract_years, which reads as a trade asset that does not exist.

Known and allowed, so they do not drown the signal:
  * TWO-WAY contracts. next_contracts deliberately skips them (SKIP_MARK) and
    they carry no next-season cap money, so a two-way row is exempt.
  * RFA cap holds. An `rfa` record carries no salary; it exists for the chip.

THE OPTION TYPE TOO (2026-12-03). Both files can agree that a player is paid
next season and still publish two different contracts: the Trade Machine's chip
read Zach Collins' 2027-28 as a team option while Rankings showed it as plain
guaranteed money, and Al Horford, Collin Sexton and Mo Bamba the same way, for
as long as nothing compared the type. It is compared now, on the feed as
PRODUCTION SERVES IT (utils.apply_contract_override_types over the artifact,
which is what utils.fetch_next_year_contracts returns), and it counts toward the
same ceiling and the same big-money floor as everything else here.
"""
from __future__ import annotations
import csv
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
logging.disable(logging.WARNING)
import utils                                          # noqa: E402
from utils import normalize, NameIndex                # noqa: E402
logging.disable(logging.NOTSET)

# How many disagreements are tolerated before this fails. NOT zero: the two
# sources are scraped from different sites and a handful of genuine edge cases
# live here permanently (a contract signed between the two builds, a player
# one source spells so differently that NameIndex cannot bridge him). It was 17
# when nothing was watching and 2 after the 2026-11-30 rebuild, so this is slack
# above the real floor, not a measurement of it.
MAX_DISAGREEMENTS = 8

# A COUNT ALONE CANNOT CATCH THE CASE THIS CHECK EXISTS FOR. Putting Stephen
# Curry's stale row back took the total from 6 to 7, under the ceiling, so the
# check named him and passed. One wrong contract on a $55.7M player is worth
# more than five on minimum-salary fringe players, and for a tool that prices
# trades the magnitude IS the severity. So any single player priced above this
# whose contract is said to expire fails on his own. Curry and Kawhi Leonard,
# the two that started this, were $55.7M and $56.1M; the survivors today are
# $2.06M and below.
BIG_MONEY = 10_000_000


def _commented(path):
    with open(path, newline="", encoding="utf-8") as fh:
        yield from csv.DictReader(l for l in fh if l.strip()
                                  and not l.lstrip().startswith("#"))


def main(season: str, csv_override: str | None = None,
         feed_override: str | None = None, ov_override: str | None = None) -> int:
    nxt = int(season.split("-")[0]) + 1
    next_label = f"{nxt}-{str(nxt + 1)[-2:]}"
    # --csv=PATH exists for the TESTS, not for production. Without it, the only
    # way to prove this check fails on bad data was to overwrite the real
    # committed file and restore it in a `finally` -- which survives an
    # exception but not a killed process (a `timeout` wrapper, a sleeping Mac,
    # two suites racing on the same file). A stale copy left behind would then
    # be staged by the nightly, which ships data/contract_years_*.csv
    # explicitly. The tests now plant their bad data in a temp file and point
    # here; every production caller passes no flag and reads the real file.
    csv_path = (Path(csv_override) if csv_override
                else ROOT / "data" / f"contract_years_{season.replace('-', '_')}.csv")
    if not csv_path.exists():
        print(f"FAIL: {csv_path.name} does not exist. The Trade Machine reads it "
              f"for every contract chip. See docs/season_rollover.md.")
        return 1
    rows = [r for r in _commented(csv_path) if (r.get("player") or "").strip()]
    # --feed= and --overrides= are test hooks too, like --csv=: production
    # passes neither, and reads the served artifact and the committed rows.
    feed_path = (Path(feed_override) if feed_override else utils._rev_path(
        f"next_contracts_{utils.season_to_espn_year(season)}_v7.pkl"))
    raw = utils._pkl_load(feed_path) if feed_path.exists() else {}
    # What production SERVES, not the raw file: fetch_next_year_contracts lays
    # the hand-verified rows over the artifact, so a row added after the
    # artifact was built is already live and must not read as a disagreement.
    feed = utils.apply_contract_override_types(raw or {}, nxt, ov_override)
    print(f"{season} contracts vs {next_label} money")
    print(f"  contract_years rows  {len(rows)}")
    print(f"  next_contracts keys  {len(feed)}")
    if not rows or not feed:
        print("\nFAIL: one of the two artifacts is empty, so nothing is being "
              "compared. That is the state this check exists to make visible.")
        return 1

    # ONE JOIN, USED BOTH WAYS. The first version indexed the contracts with
    # NameIndex and the feed with a bare name_keys lookup, so "Herb Jones" found
    # "Herbert Jones" going one direction and missed it going the other. A check
    # whose two halves disagree about who the same player is manufactures its
    # own findings.
    idx = NameIndex({r["player"]: r for r in rows})
    fidx = NameIndex({k: v for k, v in feed.items()})
    paid_not_signed, signed_not_paid = [], []

    # --- a player PRICED next season whose contract is said to end now -------
    for key, rec in sorted(feed.items()):
        if not isinstance(rec, dict) or (rec.get("type") == "rfa"):
            continue
        if not (rec.get("salary") or 0) > 0:
            continue
        r = idx.get(key)
        if r is None:
            continue                      # absent is check_next_contracts' job
        if (r.get("last_year_type") or "").strip() == "two_way":
            continue
        if (r.get("end_season") or "").strip() == season:
            paid_not_signed.append((r.get("team"), r["player"],
                                    rec["salary"], rec.get("type")))

    # --- a contract said to RUN ON for a player nobody prices ---------------
    for r in rows:
        if (r.get("last_year_type") or "").strip() == "two_way":
            continue
        end = (r.get("end_season") or "").strip()
        if not end or end == season:
            continue                      # expiring: correctly unpriced
        hit = fidx.get(r["player"])
        if hit is None or not (hit.get("salary") or 0) > 0:
            if hit is not None and hit.get("type") == "rfa":
                continue
            signed_not_paid.append((r.get("team"), r["player"], end,
                                    r.get("seasons")))

    # --- the same contract published as two different deals -----------------
    mark = str(nxt)
    type_disagree = []
    for r in rows:
        if (r.get("last_year_type") or "").strip() == "two_way":
            continue
        flags = dict(q.split(":", 1) for q in (r.get("seasons") or "").split("|")
                     if ":" in q)
        want = utils.CONTRACT_MARK_TYPE.get((flags.get(mark) or "").strip())
        if want is None:
            continue
        hit = fidx.get(r["player"])
        if (not isinstance(hit, dict) or hit.get("type") == "rfa"
                or not (hit.get("salary") or 0) > 0):
            continue
        if hit.get("type") != want:
            type_disagree.append((r.get("team"), r["player"], want,
                                  hit.get("type"), float(hit["salary"])))

    total = len(paid_not_signed) + len(signed_not_paid) + len(type_disagree)
    print(f"\n  PRICED next season but contract_years says it ends now: "
          f"{len(paid_not_signed)}")
    for t, p, sal, kind in paid_not_signed[:25]:
        print(f"     {t:4s} {p:26s} ${sal:>12,.0f} {kind}")
    print(f"  contract_years runs past this season but nobody prices him: "
          f"{len(signed_not_paid)}")
    for t, p, end, seasons in signed_not_paid[:25]:
        print(f"     {t:4s} {p:26s} ends {end}  {seasons}")
    print(f"  {next_label} option type differs between the two: {len(type_disagree)}")
    for t, p, want, got, sal in type_disagree[:25]:
        print(f"     {t:4s} {p:26s} contract_years {want:13s} next_contracts "
              f"{got:13s} ${sal:>12,.0f}")

    big = [x for x in paid_not_signed if x[2] >= BIG_MONEY]
    if big:
        print(f"\nFAIL: {len(big)} player(s) priced over ${BIG_MONEY:,} next "
              f"season whose contract is published as expiring. A trade tool "
              f"calling one of these an expiring deal is wrong about the asset, "
              f"not about a detail:")
        for t, p, sal, kind in big:
            print(f"     {t:4s} {p:26s} ${sal:>12,.0f} {kind}")
        print(f"  /opt/anaconda3/bin/python3 -u scripts/build_contract_years.py --write")
        return 1
    big_t = [x for x in type_disagree if x[4] >= BIG_MONEY]
    if big_t:
        print(f"\nFAIL: {len(big_t)} contract(s) over ${BIG_MONEY:,} that the "
              f"Trade Machine and Rankings publish as different deals, an option "
              f"on one and something else on the other:")
        for t, p, want, got, sal in big_t:
            print(f"     {t:4s} {p:26s} contract_years {want}  next_contracts "
                  f"{got}  ${sal:,.0f}")
        print("  A hand-verified answer belongs in data/contract_years_overrides.csv, "
              "which both of them honour.")
        return 1
    if total > MAX_DISAGREEMENTS:
        print(f"\nFAIL: {total} disagreements, over the {MAX_DISAGREEMENTS} "
              f"ceiling. The Trade Machine and Rankings are publishing different "
              f"contracts for the same players. Rebuild the stale one:")
        print(f"  /opt/anaconda3/bin/python3 -u scripts/build_contract_years.py --write")
        print(f"  /opt/anaconda3/bin/python3 -u scripts/build_next_contracts.py --write")
        return 1
    print(f"\nPASS: {total} disagreement(s), within the {MAX_DISAGREEMENTS} "
          f"ceiling and none over ${BIG_MONEY:,}, across {len(rows)} contracts "
          f"and {len(feed)} priced players.")
    return 0


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    def _flag(name):
        return next((a.split("=", 1)[1] for a in sys.argv[1:]
                     if a.startswith(f"--{name}=")), None)
    sys.exit(main(args[0] if args else utils.SEASONS[0], _flag("csv"),
                  _flag("feed"), _flag("overrides")))
