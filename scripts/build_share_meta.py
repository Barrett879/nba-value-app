"""Precompute per-player SEO + share metadata (title, description, numbers).

A /?player=X URL is a real landing page: it has to unfurl in iMessage/Slack/X
with THAT player's Barrett Score, and it has to give Google a title, a
description, a crawlable body and Person structured data that all agree with
each other. serve.py / seo_selfheal.py read cache/share_meta.json and inject
per request (no model work on the request path).

Output: cache/share_meta.json = {normalized_name: record}, where a record is
    n   display name (accents intact) -- the CANONICAL ?player= value
    tm  team code
    s   barrett score            r   value rank
    pd  salary $M                w   market value $M
    vd  value_diff $M (>0 overpaid, <0 underpaid)
    pcv predicted next contract $M, or absent
    st  "free agent", "on waivers" or "retired" when he holds no NBA roster
        spot today (utils.roster_status), else absent
    t   <title>                  d   meta description
plus a "_meta" key with the build stamp and the population it was built from.

`st` exists because `tm` is his LAST team, which is right for the score and
wrong for a sentence about today. Until 2026-12-07 every board player who holds
no roster spot, 102 of 618, was published as a member of that team: Tony
Bradley, waived by Utah on 11-30, read "Tony Bradley (UTA) ... Paid $2.4M" with
Person memberOf Utah Jazz, and Terry Rozier "Paid $24.9M" on a contract that
ended in June. A record with `st` names that status instead of the team and
states no salary, and seo_selfheal drops the memberOf, the salary line and the
verdict for it.

    python scripts/build_share_meta.py             # the nightly's step 5d
    python scripts/build_share_meta.py --rerender  # re-word the committed file,
                                                   # then rebuild the search index

--rerender rebuilds only the wording and `st` from the numbers already stored,
with no board build, so a roster change (a waiver, a signing) can reach the
previews between nightlies. The prose is derived from the stored rounded
values, the same ones a full build writes, so re-rendering an unchanged roster
reproduces every record byte for byte; only `_meta.rerendered_at` moves
(tests/test_seo_surfaces.py holds that). It then runs
scripts/build_nav_search.py, because the search index is built from this file
and would otherwise keep the old labels until the nightly.

The structured fields exist so seo_selfheal can render a body and JSON-LD
without re-deriving anything, and so the sitemap can emit the display-name URL
(the normalized keys cannot be turned back into "Nikola Vucevic").

WHY THIS IS IN THE NIGHTLY (added 2026-11-12): it was not, and the committed
file sat at its 2026-07-14 build for four months while the board moved under
it. Measured the day it was found: 388 of 388 players' numbers disagreed with
the live board, 73 board players had no entry at all, and 136 entries were for
players no longer on the board. Vucevic's public page advertised "BOS, 19.7
Barrett Score, ranked #80, paid $21.5M" against a board that said
"ORL, -1.1, #423, $2.4M". Every one of those pages is what Google reads.

NOT subject to the Render /data seeding trap: seo_selfheal reads
Path(__file__).parent/"cache"/..., the REPO cache in the deploy image, not
utils.CACHE_DIR (/data/cache on Render). A re-commit under the same filename
does take effect here, unlike a utils cache artifact.
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import utils  # noqa: E402

OUT = ROOT / "cache" / "share_meta.json"
# Refuse to publish a file that covers less of the board than this. A thin
# write is worse than a stale one: a player with no record falls back to the
# generic homepage card, and seo_selfheal has no way to tell "not a player"
# from "the build dropped him".
MIN_COVERAGE = 0.98


def _f(x, default=0.0):
    """$M at ONE decimal, the same precision the prose prints.

    Stored at two decimals, $2,449,421 became 2.45 in the record and "$2.5M" in
    the crawlable body while the meta description, formatted from the raw
    number, said "$2.4M". One page, one number, two values. Rounding once here
    and deriving both from it makes that impossible rather than unlikely."""
    try:
        return round(float(x) / 1e6, 1)
    except Exception:
        return default


def _record(name: str, team: str, score: float, rank: int, pdm: float, wm: float,
            vdm: float, syr: str, season: str, pcvm, status) -> dict:
    """One player's record. Every number arrives ROUNDED ONCE (see _f), and both
    the prose and the stored field derive from it, so a full build and a
    --rerender of the stored values cannot word the same player two ways.

    status: None for a player on a roster (or one nothing says has left), else
    "free agent" / "on waivers" / "retired" from utils.roster_status. With a
    status the description names it in place of the team and states no
    salary: "Paid $24.9M" in the present tense is false for a free agent, and
    so is the over/underpaid gap, which is measured against that salary."""
    worth = f"${wm:.1f}M"
    # A fallback row's score is LAST season's. The hub tags that rather
    # than showing it as this year's, so the description has to as well:
    # otherwise 134 pages state a number for a season the player has not
    # played. Blank for a current-season row.
    when = f" in {syr}, his most recent season," if syr and syr != season else ""
    if status == "retired":
        tail = " See the full value breakdown on HoopsValue."
    else:
        tail = (f" HoopsValue projects his next contract at ${pcvm:.1f}M."
                if pcvm is not None else " See the full value breakdown on HoopsValue.")
    if status:
        money = f"His production is worth {worth} a year."
        who = f"{name} ({status})"
    else:
        gap = ""
        if vdm <= -2:
            gap = f", underpaid by ${-vdm:.1f}M"
        elif vdm >= 2:
            gap = f", overpaid by ${vdm:.1f}M"
        money = f"Paid ${pdm:.1f}M, worth {worth}{gap}."
        who = f"{name} ({team})"
    desc = (f"{who}: {score:.1f} Barrett Score{when} ranked #{rank} "
            f"in the NBA by value. {money}{tail}"
            if when else
            f"{who}: {score:.1f} Barrett Score, ranked #{rank} in the NBA by value. "
            f"{money}{tail}")
    rec = {
        "n": name, "tm": team,
        "s": round(score, 1), "r": rank,
        "pd": pdm, "w": wm, "vd": vdm,
        "t": f"{name} - NBA Value & Contract Prediction | HoopsValue", "d": desc,
    }
    if syr and syr != season:
        rec["sy"] = syr   # the season this score came from, when not the current one
    if pcvm is not None:
        rec["pcv"] = pcvm
    if status:
        rec["st"] = status
    return rec


def _statuses(names) -> dict:
    """{normalized name: "free agent" / "on waivers" / "retired"} for the
    players who hold no roster spot today: utils.roster_status, over the SAME
    population the hub panel builds it from (app.py, the blended board), so the
    page and its preview answer from one rule. It reads no signing file, so a
    torn accuracy tracker cannot fail this fatal nightly step."""
    return utils.roster_status([str(n) for n in names])


def _rebuild_nav_search() -> None:
    """The search index is built from share_meta.json; after a --rerender it
    would keep the old labels until the nightly without this."""
    import subprocess
    subprocess.run([sys.executable, "-u", str(ROOT / "scripts" / "build_nav_search.py")],
                   cwd=ROOT, check=True)


def rerender() -> None:
    """Re-word the committed file from its own stored numbers (see the module
    docstring). Refuses a file with no season stamp: it cannot tell a fallback
    score from a current one without it."""
    meta = json.loads(OUT.read_text(encoding="utf-8"))
    season = str((meta.get("_meta") or {}).get("season") or "")
    if not season:
        raise SystemExit("FAIL: share_meta.json has no _meta.season; run a full build")
    recs = {k: v for k, v in meta.items() if not k.startswith("_") and isinstance(v, dict)}
    # A spelling decision made since the last full build (data/name_canon.csv)
    # reaches the previews and the search index here too, under the key a full
    # build gives it: the board applies the decisions on read, so a full build
    # already writes "Terrence Shannon Jr.", and a re-render kept "Terrence
    # Shannon Jr" until the nightly. Never onto another record's key.
    canon = utils._name_canon_map()
    named = {k: canon.get(str(v["n"]), str(v["n"])) for k, v in recs.items()}
    for k, v in recs.items():
        # Never onto another record's key: such a record keeps its own name.
        if utils.normalize(named[k]) != k and utils.normalize(named[k]) in recs:
            named[k] = str(v["n"])
    # Statuses for the names the records END with. Asked for the canonical
    # names only, a record kept under its stored name found no status, so a
    # waived free agent read "Paid $X.XM" as if still under contract.
    status = _statuses(list(named.values()))
    # A team correction made since the last full build (data/team_corrections.
    # csv) reaches the previews too, as build_ranked_blended applies it to a
    # full build: the current season's only. Sean Pedulla, carried on his
    # 2025-26 LAC row with a SAC two-way, read "Sean Pedulla (LAC)" until the
    # nightly.
    corr = utils.team_corrections() if season == utils.SEASONS[0] else {}
    out = {}
    for k, v in recs.items():
        n = named[k]
        nk = utils.normalize(n)
        if nk != k and nk in recs:
            n, nk = str(v["n"]), k
        out[nk] = _record(n, corr.get(nk) or v["tm"], float(v["s"]), int(v["r"]), v["pd"], v["w"],
                          v["vd"], str(v.get("sy") or ""), season, v.get("pcv"),
                          status.get(utils.normalize(n)))
    changed = sorted(k for k in out if out[k] != recs.get(k))
    out["_meta"] = dict(meta["_meta"], rerendered_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    OUT.write_text(json.dumps(out, separators=(",", ":")))
    print(f"re-rendered {OUT.name}: {len(recs)} records, {len(changed)} reworded, "
          f"{sum(1 for v in out.values() if isinstance(v, dict) and v.get('st'))} "
          f"with a roster status")
    for k in changed[:8]:
        print(f"  {out[k]['d'][:140]}")


def main() -> None:
    if "--rerender" in sys.argv:
        rerender()
        _rebuild_nav_search()
        return
    # build_ranked_BLENDED, not build_ranked_projected, because the hub panel a
    # /?player= URL actually opens is built from the blended frame (app.py:850).
    # The projected frame holds 461 current-season rows; the blended frame holds
    # those plus 134 players whose score falls back to the previous season, so
    # ranks are computed over a different pool: the same Vucevic was #423 in one
    # and #552 in the other. Titling a page with a rank the page itself does not
    # show is the stale-metadata bug again, just faster. Same scores, superset
    # population, matching ranks, and 134 more real landing pages.
    season = utils.SEASONS[0]
    df = utils.build_ranked_blended(season)
    # predicted next contract per player (normalized-name -> pcv $M)
    pcv = {}
    try:
        players = json.loads((ROOT / "cache" / "player_hub_pcv_v2.json").read_text()).get("players", {})
        src = players.values() if isinstance(players, dict) else players
        for rec in src:
            nm = rec.get("player")
            if nm and rec.get("pcv_M") is not None:
                pcv[utils.normalize(str(nm))] = float(rec["pcv_M"])
    except Exception as e:
        print("warn: no pcv cache:", e)
    status = _statuses(df["Player"])

    meta = {}
    for _, r in df.iterrows():
        name = str(r["Player"])
        n = utils.normalize(name)
        p = pcv.get(n)
        # One rounded value per number, then BOTH the prose and the stored
        # field derive from it, so the description and the page body can never
        # print the same dollar figure two ways.
        meta[n] = _record(name, str(r["Team"]), float(r["barrett_score"]),
                          int(r["score_rank"]), _f(r["salary"]),
                          _f(r["projected_salary"]),
                          _f(r["value_diff"]),  # salary - market value; >0 overpaid
                          str(r.get("score_season") or ""), season,
                          round(float(p), 1) if p is not None else None,
                          status.get(n))

    # ---- guards: a partial write is a published defect, not a smaller file ---
    board = {utils.normalize(str(p)) for p in df["Player"]}
    covered = len(board & set(meta))
    frac = covered / max(len(board), 1)
    print(f"board {len(board)} players, records {len(meta)}, "
          f"coverage {covered}/{len(board)} = {frac:.3%}")
    if frac < MIN_COVERAGE:
        missing = sorted(board - set(meta))[:10]
        raise SystemExit(f"FAIL: coverage {frac:.1%} < {MIN_COVERAGE:.0%}; "
                         f"refusing to write. missing e.g. {missing}")
    bad = [k for k, v in meta.items()
           if not v.get("n") or not v.get("t") or not v.get("d")
           or v.get("r") is None or v.get("s") is None]
    if bad:
        raise SystemExit(f"FAIL: {len(bad)} record(s) missing a required field, "
                         f"e.g. {bad[:5]}; refusing to write.")

    meta["_meta"] = {
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "season": season,
        "players": len(board),
        "formula_version": getattr(utils, "FORMULA_VERSION", ""),
    }
    OUT.write_text(json.dumps(meta, separators=(",", ":")))
    print(f"wrote {OUT.name}  ({len(board)} players, {OUT.stat().st_size // 1024}KB)")
    for probe in ("nikola jokic", "lebron james", "victor wembanyama"):
        if probe in meta:
            print(f"  {probe}: {meta[probe]['d'][:120]}")


if __name__ == "__main__":
    main()
