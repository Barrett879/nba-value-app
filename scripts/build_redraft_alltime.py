"""Build cache/redraft_alltime_v1.json: every notable player-season since
1973-74, priced on one era-neutral scale.

Points, rebounds and assists are carried separately, not summed into a PRA.

The pricing is the whole idea. A player's contract is thrown away and replaced
by the salary belonging to HIS RANK. Rank the league by Barrett Score inside a
player's own season, take that ordinal, and pay him whatever the player at that
same ordinal on the 2025-26 salary ladder is paid. Michael Jordan was the best
player in 1990-91, so he is paid what the best-paid player of 2025-26 is paid;
so is LeBron in 2012-13; so is Jokic in 2025-26. Eras stop arguing about
inflation and a 1991 pick costs what it was worth.

Each season also carries `tm`, the team it was played for (utils.team_identity:
the city and name of THAT season, so a 1995-96 Sonic is SEA, not OKC), which the
board colours it by. A traded player's season belongs to the team he played the
most games for (utils.primary_team), read from data/traded_stints.csv
(scripts/build_traded_stints.py): the pooled board's own Team cannot say, as it
reads 2TM before 1996-97 and the team he finished with after.

Usage:  python -u scripts/build_redraft_alltime.py
"""
import csv
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from utils import (all_seasons_path, NameIndex, _headshot_id_map, bref_box_scores_on_disk,   # noqa: E402
                   normalize, primary_team, team_identity, _apply_name_canon, name_keys,
                   _pkl_load)

LADDER_SEASON = "2025-26"
PER_SEASON = 40           # deep enough for a 30-team draft, small enough to ship
OUT = ROOT / "cache" / "redraft_alltime_v1.json"
STINTS = ROOT / "data" / "traded_stints.csv"
AMBIGUOUS = "ambiguous"


def load_stints() -> dict:
    """season -> NameIndex(name -> that player's stints, in the order he played
    them) for every traded player in data/traded_stints.csv. Two traded players
    sharing a name in one season map to AMBIGUOUS rather than to either."""
    if not STINTS.exists():
        return {}
    by = {}
    with STINTS.open(newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            by.setdefault(r["season"], {}).setdefault(r["bref_id"], []).append(r)
    out = {}
    for season, players in by.items():
        named = {}
        for st in players.values():
            st.sort(key=lambda r: int(r["stint"]))
            named.setdefault(normalize(st[0]["player"]), []).append(st)
        ix = NameIndex()
        for group in named.values():
            ix.add(group[0][0]["player"], group[0] if len(group) == 1 else AMBIGUOUS)
        out[season] = ix
    return out


def season_positions(season: str) -> "NameIndex":
    """name -> "PG" | "SG" | "SF" | "PF" | "C" for one season: the first
    position Basketball-Reference's per-game table lists for him, as
    utils.fetch_player_positions_detailed caches it (positions_detailed_<the
    season's end year>_v3, else _v2). Read from disk ONLY: this builder never
    fetches, and a season with neither file gets no positions. Barrett,
    2026-12-12, of the all-time pool: "why no positions?"."""
    year = int(season[:4]) + 1
    ix = NameIndex()
    for v in (3, 2):
        p = ROOT / "cache" / f"positions_detailed_{year}_v{v}.pkl"
        if p.exists():
            d = _pkl_load(p)
            if d:
                for nm, pos in d.items():
                    ix.add(nm, pos)
                return ix
    return ix


def season_team(name: str, season: str, board_team, board_gp, stints: dict):
    """(tm, how) for one player-season: the stints' main team when he was
    traded, else the board's Team. how is "board", "stints", or why neither.

    Stints found by NAME must add up to the board's games for that season,
    which is what stops a namesake's trade from recolouring a man who stayed
    put; when they do not, the board's Team stands and the reason is printed."""
    st = stints.get(season)
    mine = st.get(name) if st is not None else None
    if mine == AMBIGUOUS:
        return team_identity(board_team, season), "ambiguous name in the stints"
    if mine:
        if sum(int(r["g"]) for r in mine) != int(board_gp):
            return team_identity(board_team, season), "stints disagree with the board's games"
        return team_identity(primary_team(mine), season), "stints"
    tm = team_identity(board_team, season)
    if tm is None:
        return None, ("no stints for this season" if st is None
                      else "traded, but no stints under this name")
    return tm, "board"


def headshot_finder(ids: dict, pool_names):
    """head_of(name) -> the league's player id for a photo, or None.

    `ids` is the league's player table ({normalized name: id}); `pool_names`
    every name in the all-time pool, which is what tells a namesake apart.
    """
    id_keys: dict = {}
    for nm, pid in ids.items():
        for k in name_keys(nm):
            id_keys.setdefault(k, pid)
    id_owner = {}
    for nm, pid in ids.items():
        id_owner.setdefault(pid, nm)
    fuzzy = NameIndex(ids)
    pool_keys = {k for nm in pool_names for k in name_keys(normalize(str(nm)))}

    def head_of(name: str):
        key = normalize(name)
        pid = ids.get(key) or next((id_keys[k] for k in name_keys(key) if k in id_keys), None)
        if pid:
            return pid
        pid = fuzzy.get(name)
        owner = id_owner.get(pid)
        if pid and owner and not set(name_keys(key)) & set(name_keys(owner)) \
                and set(name_keys(owner)) & pool_keys:
            return None                  # a different pool player's photo
        return pid
    return head_of


def main():
    # data/name_canon.csv applied on read, as build_raw applies it: the parquet
    # holds the spelling of the night it was built, and a spelling decision
    # (Bobby Portis Jr., Terrence Shannon Jr., Dario Šarić) must reach this
    # board without waiting for a rebuild of the pool.
    df = _apply_name_canon(pd.read_parquet(all_seasons_path(500)))
    df = df[df["score_rank"].notna() & df["barrett_score"].notna()]
    # Complete seasons only, through the ladder season. The board also holds
    # the season being played, whose ranks move every night, and this file is
    # not rebuilt nightly: it would freeze one night's half-season.
    df = df[df["Season"] <= LADDER_SEASON]

    # the ladder: 2025-26 salaries, richest first. Rank r is paid ladder[r-1].
    cur = df[df["Season"] == LADDER_SEASON]
    ladder = sorted((float(s) for s in cur["salary"].dropna() if float(s) > 0), reverse=True)
    if not ladder:
        raise SystemExit(f"no {LADDER_SEASON} salaries to build the ladder from")
    print(f"  ladder: {len(ladder)} salaries, top ${ladder[0]/1e6:.1f}M, "
          f"floor ${ladder[-1]/1e6:.2f}M", flush=True)

    # Headshots: the league's player table by exact key first (suffix and
    # punctuation tolerant), then the name matcher's first-name prefix stage,
    # which is what finds "Clar. Weatherspoon", "Garfield Heard" and "Steven
    # Smith" for the pool's Clarence Weatherspoon, Gar Heard and Steve Smith.
    # That stage also finds NAMESAKES on seasons back to 1973-74: it gave
    # 1981-82 Cliff Robinson the photo of Clifford Robinson (1989-2007). A
    # prefix match is refused when the player it lands on is in the pool under
    # his own name, because then he is somebody else.
    # (headshot_finder, above main, so tests/test_display_names.py can run it)
    head_of = headshot_finder(_headshot_id_map(), df["Player"].astype(str))

    # Per-game points, rebounds and assists, kept SEPARATE rather than summed
    # into a PRA: the sum hid which of the three a player actually produced.
    # Read STRAIGHT off the cached league-stats parquets rather
    # than through a fetcher. Only 23 of the 53 seasons have a bref_stats cache,
    # so the fetch path went to Basketball-Reference for the other 30 and sat
    # there being rate-limited; these files cover every season and are local.
    box_by_season, missing = {}, []
    for season in sorted(df["Season"].unique()):
        # Two caches, and the split is real: the NBA-API league-stats files
        # exist for every season but are EMPTY before 1996-97, which is why a
        # file-exists check was not enough -- 23 seasons read as zero rows and
        # silently lost their PRA. Basketball-Reference covers exactly those.
        box = None
        f = ROOT / "cache" / f"league_stats_{season.replace('-', '_')}.parquet"
        if f.exists():
            b = pd.read_parquet(f)
            if len(b):
                box = b
        if box is None:
            b = bref_box_scores_on_disk(season)        # the one disk-only reader
            if len(b):
                box = b
        if box is None:
            missing.append(season)
            continue
        # Two shapes live under this name: the NBA-API era carries REB, the
        # older Basketball-Reference era carries OREB and DREB and no REB at
        # all. Reading only REB silently dropped every season before 1996-97.
        cols = set(box.columns)
        if "REB" in cols:
            reb = lambda r: float(r["REB"])
        elif {"OREB", "DREB"} <= cols:
            reb = lambda r: float(r["OREB"]) + float(r["DREB"])
        else:
            missing.append(season); continue
        # By the player's id first: two players of one name in a season are
        # two rows (Basketball-Reference's tables since v4: 1985-86's Eddie
        # Johnsons), and by name the first one added answered for both.
        idx, by_id = NameIndex(), {}
        for _, r in box.iterrows():
            try:
                rec = {
                    "pts": round(float(r["PTS"]), 1),
                    "reb": round(reb(r), 1),
                    "ast": round(float(r["AST"]), 1),
                }
            except Exception:
                continue
            idx.add(str(r["PLAYER_NAME"]), rec)
            pid = pd.to_numeric(pd.Series([r.get("PLAYER_ID")]), errors="coerce").iloc[0]
            if pd.notna(pid):
                by_id.setdefault(int(pid), rec)
        box_by_season[season] = (idx, by_id)
    if missing:
        print(f"  no box scores cached for {len(missing)} season(s): "
              f"{', '.join(missing[:6])}", flush=True)

    stints = load_stints()
    missing_stints = sorted(set(df["Season"]) - set(stints))
    if missing_stints:
        print(f"  WARNING: no traded stints for {len(missing_stints)} season(s) "
              f"({', '.join(missing_stints[:6])}): a traded player there keeps the "
              f"board's team. Run scripts/build_traded_stints.py --seasons ...", flush=True)

    out, how, no_pos = [], {}, []
    for season, grp in df.groupby("Season"):
        # The positions file keys a player by NAME, one entry per name, so two
        # players of one name in a season would share whichever was listed
        # first: such a name gets none rather than possibly the other man's.
        shared = {k for k, n in grp["Player"].astype(str).map(normalize).value_counts().items()
                  if n > 1}
        positions = season_positions(season)
        grp = grp.nsmallest(PER_SEASON, "score_rank")
        bx = box_by_season.get(season)
        for r in grp.itertuples():
            rank = int(r.score_rank)
            if rank > len(ladder):
                continue                       # deeper than the league pays
            name = str(r.Player)
            pid = pd.to_numeric(pd.Series([getattr(r, "PLAYER_ID", None)]), errors="coerce").iloc[0]
            b = ((bx[1].get(int(pid)) if bx and pd.notna(pid) else None)
                 or (bx[0].get(name) if bx else None) or {})
            tm, why = season_team(name, season, r.Team, r.GP, stints)
            how.setdefault(why, []).append(f"{name} {season}")
            pos = None if normalize(name) in shared else positions.get(name)
            if pos is None:
                no_pos.append(f"{name} {season}")
            out.append({
                "n": name,
                "yr": season,
                "rank": rank,
                "sal": round(ladder[rank - 1] / 1e6, 2),
                "bs": round(float(r.barrett_score), 1),
                "pts": b.get("pts"), "reb": b.get("reb"), "ast": b.get("ast"),
                "ts": (None if r.ts_pct != r.ts_pct else round(float(r.ts_pct) * 100, 1)),
                "dleb": (None if r.d_lebron != r.d_lebron else round(float(r.d_lebron), 1)),
                "gp": int(r.GP), "mpg": round(float(r.MPG), 1),
                # the row's own NBA id when it has one: by name, the 1979-81
                # Hawks' Eddie Johnson showed the Kings' Eddie Johnson's photo
                "pid": (int(pid) if pd.notna(pid) and int(pid) > 0 else head_of(name)),
                "tm": tm,
                "pos": pos,
            })

    out.sort(key=lambda p: -p["bs"])
    # The ladder itself ships too ($M, richest first): the page prices the
    # season being played by it at request time (utils.redraft_current_alltime),
    # since that season's ranks move every night and this file is built by hand.
    OUT.write_text(json.dumps({"ladder_season": LADDER_SEASON,
                               "ladder": [round(x / 1e6, 2) for x in ladder],
                               "players": out},
                              separators=(",", ":")))
    seasons = len({p["yr"] for p in out})
    kb = OUT.stat().st_size / 1024
    print(f"wrote {OUT.relative_to(ROOT)}  ({len(out)} player-seasons across "
          f"{seasons} seasons, {sum(1 for p in out if p['pts'] is not None)} with a box score, "
          f"{kb:.0f}KB)", flush=True)
    for p in out[:3]:
        print(f"    {p['n']} {p['yr']}  rank {p['rank']} -> ${p['sal']}M", flush=True)
    print(f"  position for {len(out) - len(no_pos)} of {len(out)} player-seasons"
          + (f"; none for {', '.join(no_pos[:12])}" if no_pos else ""), flush=True)
    for why, who in sorted(how.items()):
        print(f"  team from {why}: {len(who)}"
              + ("" if why in ("board", "stints") else f"  ({', '.join(who[:8])})"), flush=True)


if __name__ == "__main__":
    main()
