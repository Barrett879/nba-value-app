"""Redraft: strip every team status off every player and rebuild rosters from
scratch under the real 2026-27 cap.

Every player in the league becomes available, his contract comes with him, and
you fill 5, 10 or 15 slots while the cap bar tracks you against all five lines
(floor, cap, tax, first apron, second apron). Pick the franchises drafting and
their order, and you can rebuild the whole league, one team at a time.

Every action is reachable by TAPPING. Dragging is an addition on top, built on
Pointer Events so it fires from touch, and it is never the only way to do
something. The Trade Machine's HTML5 drag-and-drop cannot fire from touch on
iOS, so a phone visitor cannot move a single asset there; this page must not
repeat that.

The player list is precomputed (cache/redraft_pool_v1.json via
scripts/build_redraft_pool.py). Its numbers are the builder's VALUE_SEASON, so
the "Today" board lays this season's over them at request time, from the same
sources every other page reads (utils.redraft_today).
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import json

import streamlit as st
import streamlit.components.v1 as components

from utils import (TEAM_HEX, TEAM_HEX_2, HIST_TEAM_HEX, HIST_TEAM_HEX_2,
                   HIST_TEAM_NAMES, SEASONS, NameIndex, build_ranked_blended,
                   display_name, master_roster_positions, normalize, position_override_index,
                   redraft_current_alltime, redraft_fa_values, redraft_positions,
                   redraft_today, render_nav,
                   render_page_chrome, roster_status, script_json, today_et,
                   _bootstrap_warm)

st.set_page_config(page_title="Redraft", page_icon="static/favicon.svg", layout="wide")
render_page_chrome()
_bootstrap_warm()
render_nav("Redraft")

_ROOT = Path(__file__).parent.parent

st.title("Redraft")
st.caption(
    "Every player in the league is available and his contract comes with him. "
    "Tap to draft, or drag a player straight into the slot you want, and watch "
    "the bar: floor, cap, tax, first apron, second apron. Choose 5, 10 or 15 "
    "roster spots and which teams draft, in your own order, to rebuild the whole "
    "league, or switch to all-time and draft any season since 1973 priced on one "
    "scale. Salaries can be switched off."
)


def _box_lines():
    """(last season's, this season's) per-game lines by name, for
    utils.season_line: the same two committed artifacts the Trade Machine's
    card reads, never fetch_league_stats, which is {} on Render for the live
    season. The per_game version literal is registered in nightly.py's
    VERSIONED, so a bump moves it here too."""
    import pandas as pd
    prior, cur = NameIndex(), NameIndex()
    try:
        _ls = pd.read_parquet(
            _ROOT / "cache" / f"league_stats_{SEASONS[1].replace('-', '_')}.parquet")
        for _r in _ls.itertuples():
            prior.add(_r.PLAYER_NAME, {"ppg": round(float(_r.PTS), 1),
                                       "apg": round(float(_r.AST), 1),
                                       "rpg": round(float(_r.REB), 1)})
    except Exception:
        pass
    try:
        _art = _ROOT / "cache" / f"per_game_{SEASONS[0].replace('-', '_')}_v58.json"
        for _nm, _d in (json.loads(_art.read_text()).get("values") or {}).items():
            if _d.get("PTS") is not None:
                cur.add(_nm, {"ppg": round(float(_d["PTS"]), 1),
                              "apg": round(float(_d["AST"]), 1),
                              "rpg": round(float(_d["REB"]), 1)})
    except Exception:
        pass
    return prior, cur


@st.cache_data(show_spinner=False, max_entries=2)
def _payload(today: str) -> str:
    """Keyed on the Eastern date (utils.today_et), exactly as /Rosters and
    the Trade Machine key theirs, and everything that can change in a day is
    read INSIDE it as they read it: who holds a roster spot, the live roster
    file's positions, and data/position_overrides.csv with its seven rows that
    swap on the injury feed. So the three pages change together, once a day
    (and on every deploy), never one of them an hour before the others.
    Two entries hold today and the day being replaced around midnight."""
    pool = json.loads((_ROOT / "cache" / "redraft_pool_v1.json").read_text())
    # "Today": this season's numbers over the pool's, the blend every other
    # page's scores come from (team_pages.json is built from it)
    _bp, _bc = _box_lines()
    players = redraft_today(pool["players"], build_ranked_blended(SEASONS[0]),
                            _bp, _bc, SEASONS[0], SEASONS[1])
    # A player with no NBA roster spot today (unsigned, on waivers, retired)
    # has no team to wear: the pool's t25 is only the team he LAST played for.
    # His row stays neutral and its tooltip says why (utils.roster_status,
    # the rule the player page and search use).
    _off = roster_status([q["n"] for q in players], today)
    for q in players:
        if normalize(q["n"]) in _off:
            q["off"] = _off[normalize(q["n"])]
    # Positions as Teams and the Trade Machine show them: the hand-set
    # overrides first, then the live roster file's (utils.redraft_positions).
    players = redraft_positions(players, position_override_index(),
                                master_roster_positions())
    # A free agent's estimate as the Teams page prices him: the free-agent
    # board first, the roster note only where it has none (the same file and
    # the same NameIndex /Rosters reads).
    _fa = NameIndex()
    _fp = _ROOT / "cache" / "fa_pool_v1.json"
    if _fp.exists():
        for _f in json.loads(_fp.read_text())["fas"]:
            if _f.get("n"):
                _fa.add(_f["n"], _f)
    players = redraft_fa_values(players, _fa)
    # The accurate spelling to SHOW (utils.display_name), applied last: every
    # step above joins on the roster file's own spelling.
    players = [{**q, "n": display_name(q["n"])} for q in players]
    # all-time is optional: if the cache has not been built the toggle simply
    # has nothing behind it and the page still works on this season alone
    _at = _ROOT / "cache" / "redraft_alltime_v1.json"
    _atj = json.loads(_at.read_text()) if _at.exists() else {}
    alltime = _atj.get("players", [])
    # ...and the season being played, from Today's own rows, priced on the same
    # ladder (utils.redraft_current_alltime); re-sorted, since auto-fill walks
    # the list in score order and takes the first man free
    if _atj.get("ladder") and SEASONS[0] > _atj.get("ladder_season", ""):
        alltime = sorted(alltime + redraft_current_alltime(players, SEASONS[0], _atj["ladder"]),
                         key=lambda p: -(p.get("bs") or 0.0))
    cfg = {k: v for k, v in json.loads(
        (_ROOT / "data" / "cba_config_2026_27.json").read_text()).items()
        if not k.startswith("_")}
    # full franchise names come from the roster board's cache, the same place
    # the Rosters page reads them, so the two pages can never disagree
    names = {a: t.get("name", a) for a, t in
             json.loads((_ROOT / "cache" / "team_pages.json").read_text())["teams"].items()}
    abbrs = sorted(TEAM_HEX)
    return json.dumps({
        "cfg": cfg,
        "players": players,
        "today_season": SEASONS[0],
        "alltime": alltime,
        "value_season": pool.get("value_season", ""),
        "abbrs": abbrs,
        # Today's 30, then the teams an all-time season may have been played
        # for that no longer exist by that name (SEA, NJN, the Bobcats as CHB:
        # utils.team_identity): every season is washed in its own team's
        # colours and named in its tooltip. colors2 is the wash's second colour.
        "colors": {**{a: TEAM_HEX[a] for a in abbrs}, **HIST_TEAM_HEX},
        "colors2": {**{a: TEAM_HEX_2[a] for a in abbrs}, **HIST_TEAM_HEX_2},
        "names": {**{a: names.get(a, a) for a in abbrs}, **HIST_TEAM_NAMES},
    }, separators=(",", ":"))


_DARK = """--panel:#141a24;--card:#1a212d;--line:#242c3a;--track:#212936;
--fg1:#e8ecf3;--fg2:#c2c9d6;--fg3:#98a1b2;--fg4:#7b8497;--fg5:#5d6678;
--teal:#16d4c1;--good:#2ecc71;--bad:#e74c3c;--amberc:#f0b35b;--blue:#4c8dff;
--tintg:rgba(22,212,193,.08);--tintb:rgba(231,76,60,.10);--tintz:rgba(255,255,255,.02);"""
_LIGHT = """--panel:#ffffff;--card:#f7f8fa;--line:#e3e6eb;--track:#eceef2;
--fg1:#16233f;--fg2:#3a4150;--fg3:#5b6472;--fg4:#6b7280;--fg5:#9aa0ac;
--teal:#0fae9d;--good:#16a34a;--bad:#e0483a;--amberc:#b97f24;--blue:#2563eb;
--tintg:rgba(15,174,157,.08);--tintb:rgba(224,72,58,.08);--tintz:rgba(22,35,63,.025);"""

# Both palettes ship in one byte-stable srcdoc and the component picks the
# active one at runtime; injecting only one would change the html on every
# theme toggle and force Streamlit to remount the iframe.
_html = ((_ROOT / "templates" / "redraft.html").read_text()
         .replace("__THEME__", _DARK)
         .replace("__THEME_LIGHT__", _LIGHT)
         .replace("__DATA__", script_json(_payload(today_et()))))
components.html(_html, height=980, scrolling=False)

from utils import render_footer  # noqa: E402
render_footer()
