import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import html

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
import plotly.express as px
from utils import (
    COMMON_CSS, SEASONS, DEFAULT_MIN_THRESHOLD, live_min_threshold, season_is_live,
    normalize, season_to_espn_year,
    build_ranked_projected,
    fetch_bref_positions, render_nav, render_page_chrome,
    position_layers,
    theme_fig, html_table, render_playoff_toggle, money_diverging_scale,
    render_barrett_score_explainer, _bootstrap_warm,
    PRE_1990_SALARY_NOTE,
    render_rail, face_img, TEAM_HEX, hex_rgba,
    salary_cell, money_cell,
)

st.set_page_config(page_title="Team Analysis", page_icon="static/favicon.svg", layout="wide")

render_page_chrome()
_bootstrap_warm()
render_nav("Team Analysis")

# Playoff toggle sits on the title row, right-aligned (in-page, not the nav bar)
playoff_mode = bool(st.session_state.get("playoff_mode", False))
_tcol, _pcol = st.columns([5, 1], vertical_alignment="center")
with _tcol:
    st.title("Team Analysis (Playoffs)" if playoff_mode else "Team Analysis")
with _pcol:
    render_playoff_toggle()

st.caption(
    "Which front offices are getting the most value? "
    "Payroll efficiency = how much a team is over- or under-paying relative to what their "
    "players' Barrett Scores say they deserve. Negative = underpaying (efficient). "
    "Positive = overpaying (inefficient)."
)


# ── Season selector ────────────────────────────────────────────────────────────
ctrl_l, ctrl_mid, ctrl_r = st.columns([1, 1, 1])
with ctrl_l:
    season = st.selectbox("Season", SEASONS, index=0)

# ── Data loading ───────────────────────────────────────────────────────────────
# build_ranked_projected is @st.cache_resource (no copy on hit) — must copy before mutating
# The frame is loaded BEFORE the slider because the default threshold scales to
# games played, and that needs the data. A fixed 500 emptied this page three
# days into 2026-27: nobody in the league had 500 total minutes yet.
df_all = build_ranked_projected(season, playoffs=playoff_mode)
if df_all.empty:
    st.warning(
        f"No {'playoff' if playoff_mode else 'regular season'} data for {season} yet. "
        "Try a previous season or toggle Playoff mode off."
    )
    st.stop()

_season_gp = int(df_all["GP"].max() or 0)
default_threshold, slider_max, slider_step = live_min_threshold(
    season, _season_gp, playoff_mode)
with ctrl_r:
    min_threshold = st.slider(
        "Min total minutes", min_value=0, max_value=slider_max,
        value=default_threshold, step=slider_step,
        help=("Hides players below this threshold. Ranks are always computed on the "
              "full pool." + ("" if playoff_mode or not season_is_live(season) else
              f" Early in a season the default scales with games played "
              f"({_season_gp} game{'' if _season_gp == 1 else 's'} in, that is "
              f"{default_threshold}), reaching {DEFAULT_MIN_THRESHOLD} at 82.")),
    )
df = df_all[df_all["total_min"] >= min_threshold].copy()

_bref_positions = fetch_bref_positions(season_to_espn_year(season), cache_v=3)
import team_suitors as _ts
_pos2k = _ts.load_player_positions()
# Both layers describe the CURRENT roster, so they are taken through the one
# gate in utils.position_layers rather than applied to whatever season the
# picker is on. On a historical board they do not just read anachronistically,
# they name the WRONG PERSON: NameIndex is suffix-insensitive by design, so
# 1983-84 Rob Williams took Robert Williams III's "C" and 1997-98 Jaren Jackson
# took his son's editorial "PF/C".
#   position_overrides.csv  EDITORIAL, outranks every scraped position
#   master_roster pos       the last resort before group_flex INVENTS one:
#                           group_flex("") returns SF/PF, so a player no
#                           source knew was shown at small forward with
#                           nothing saying so (60 players on 2026-11-13,
#                           four centres and six point guards among them)
_posov_idx, _roster_pos = position_layers(season)
# Curated 2K position (primary + secondary, e.g. "PG/SG"), BBRef coarse fallback.
df["position"] = df["Player"].map(
    lambda n: _posov_idx.get(n) or _ts.resolve_position(
        n, _bref_positions.get(normalize(n), ""), _pos2k, _roster_pos))

# Warn when salary coverage is too sparse to make team-level totals meaningful
# (pre-1996 BBRef team pages miss most players, leaving many at $0).
_is_pre_1990 = int(season.split("-")[0]) < 1990
if _is_pre_1990:
    st.warning(PRE_1990_SALARY_NOTE, icon="📜")
# An empty frame is not a salary problem. Reporting "coverage 0%" about zero
# rows blamed the salary feed for a filter, and sent people to another page to
# solve something that was not wrong: on 2026-10-22 coverage was 100% at a
# threshold of 0 and the slider was simply set above the whole league.
if not len(df):
    st.info(
        f"No players clear {min_threshold} total minutes in {season} yet"
        + (f" (the league leader has {int(df_all['total_min'].max())})."
           if len(df_all) else ".")
        + " Lower the minutes filter to see the teams."
    )
elif not _is_pre_1990:
    _salary_coverage = (df["salary"] > 0).mean()
    if _salary_coverage < 0.5:
        st.warning(
            f"⚠️ Salary coverage for {season} is {_salary_coverage*100:.0f}%. "
            "Many players have no salary data on file. Team payroll totals below "
            "are unreliable for this season. Use the Rankings page for player-level analysis."
        )

# ══════════════════════════════════════════════════════════════════════════════
# Team Analysis content
# ══════════════════════════════════════════════════════════════════════════════

# The money columns count only players some source prices. A finished season
# keeps a player nobody priced, at salary 0 (utils.keeps_unpriced_players), and
# his value_diff is unknown (NaN), which sum() and idxmin() skip; his projected
# salary is left out the same way, so Actual - Projected = Net for every team.
# Summed as $0 against a full projection, 2014-15 Washington's best value was
# Nene at -$5.83M while the sources paid him $13.0M (2026-12-11).
_priced = df["salary"] > 0
_n_unpriced = int((~_priced).sum())
team_grp = df.assign(_proj_priced=df["projected_salary"].where(_priced),
                     _priced=_priced).groupby("Team").agg(
    players        = ("Player",           "count"),
    priced         = ("_priced",          "sum"),
    actual_payroll = ("salary",           "sum"),
    proj_payroll   = ("_proj_priced",     "sum"),
    net_delta      = ("value_diff",       "sum"),
    avg_score      = ("barrett_score",    "mean"),
).reset_index()

team_grp["actual_payroll"] /= 1e6
team_grp["proj_payroll"]   /= 1e6
team_grp["net_delta"]      /= 1e6
team_grp["avg_score"]       = team_grp["avg_score"].round(2)
# A team with NOBODY priced has an unknown payroll, not a $0.0M one that sorts
# as break-even (1994-95: 23 of 29 teams, before the salary tables were
# re-scraped; every season before 1984-85): dashes, the bottom of the table,
# and no bar.
_unpriced_team = team_grp["priced"] == 0
team_grp.loc[_unpriced_team, ["actual_payroll", "proj_payroll", "net_delta"]] = float("nan")

team_grp = team_grp.sort_values("net_delta", na_position="last")
_chart_grp = team_grp[~_unpriced_team.loc[team_grp.index]]

render_rail("League view", "Payroll Efficiency by Team",
            count=f"{len(team_grp)} teams",
            meta="negative = underpaying · positive = overpaying")

fig_teams = px.bar(
    _chart_grp,
    x="Team", y="net_delta",
    color="net_delta",
    # Same job as the Rankings scatter's Delta Market, so the same scale: green
    # underpaying, red overpaying, NEUTRAL at zero. RdYlGn_r put pale yellow at
    # the midpoint, which is 1.03:1 on white, so the teams nearest break-even
    # were the hardest bars to see on exactly the chart about break-even.
    color_continuous_scale=money_diverging_scale(),
    color_continuous_midpoint=0,
    labels={"net_delta": "Net Δ ($M)", "Team": ""},
    height=420,
    text=_chart_grp["net_delta"].apply(lambda v: f"${v:+.1f}M"),
)
fig_teams.update_traces(textposition="outside", textfont_size=10)
fig_teams.update_layout(
    paper_bgcolor="rgba(0,0,0,0)",
    plot_bgcolor="rgba(0,0,0,0.15)",
    font_color="white",
    coloraxis_showscale=False,
    # tickmode linear: every team gets its label. Left to Plotly, a phone
    # printed every other one, so half the bars had no name; Plotly only turns
    # them sideways when they collide, so a desktop keeps them level.
    xaxis=dict(gridcolor="rgba(255,255,255,0.05)", categoryorder="total ascending",
               tickmode="linear", dtick=1),
    # a value label too small to read is hidden rather than shrunk to ~6px
    uniformtext=dict(minsize=8, mode="hide"),
    yaxis=dict(gridcolor="rgba(255,255,255,0.08)", tickprefix="$", ticksuffix="M", tickformat=".1f"),
    margin=dict(t=20, b=20),
)
st.plotly_chart(theme_fig(fig_teams), use_container_width=True, config={"displayModeBar": False})

_valued = df[df["value_diff"].notna()]       # a team with nobody priced has neither
best_player  = _valued.loc[_valued.groupby("Team")["value_diff"].idxmin(), ["Team", "Player"]].set_index("Team")["Player"]
worst_player = _valued.loc[_valued.groupby("Team")["value_diff"].idxmax(), ["Team", "Player"]].set_index("Team")["Player"]

team_tbl = team_grp.drop(columns=["priced"]).copy()
team_tbl["Best Value"]  = team_tbl["Team"].map(best_player)
team_tbl["Worst Value"] = team_tbl["Team"].map(worst_player)
team_tbl.columns = ["Team", "Players", "Actual $M", "Proj. $M",
                     "Net Δ $M", "Avg Score", "Best Value", "Worst Value"]
team_tbl.insert(0, "#", range(1, len(team_tbl) + 1))


def _sty_net(v, _row):
    try:
        n = float(v)
    except (ValueError, TypeError):
        return ""
    if n < -20: return "color:var(--value-good);font-weight:700"
    if n < 0:   return "color:var(--value-good-s)"
    if n > 20:  return "color:var(--value-bad);font-weight:700"
    if n > 0:   return "color:var(--value-bad-s)"
    return ""


render_rail("The ledger", "Team-by-Team Value",
            count=f"{len(team_tbl)} teams",
            meta=f"{season} playoffs" if playoff_mode else season)

# Avg Score clusters tightly at team level: scale bars 15-100 across visible min-max.
_as_lo = float(team_tbl["Avg Score"].min())
_as_rng = (float(team_tbl["Avg Score"].max()) - _as_lo) or 1.0


def _face_cell(v):
    if not isinstance(v, str) or not v.strip():
        return "—"                    # nobody on the team is priced
    return (f'<span class="hv-mini-wrap">{face_img(v, "hv-mini-face")}</span>'
            f'{html.escape(v)}')


html_table(
    team_tbl,
    formatters={
        "Team": lambda v: (f'<span class="tdot tdot-{html.escape(str(v), quote=True)}"></span>'
                           f'{html.escape(str(v))}'),
        "Actual $M": lambda v: money_cell(v, places=1),
        "Proj. $M":  lambda v: money_cell(v, places=1),
        "Net Δ $M":  lambda v: money_cell(v, places=1),
        "Avg Score": lambda v: f"{v:.2f}",
        "Best Value": _face_cell,
        "Worst Value": _face_cell,
    },
    raw={"Team", "Best Value", "Worst Value"},
    styles={
        "Net Δ $M": _sty_net,
        "Avg Score": lambda v, _r: (
            f"background:linear-gradient(90deg,var(--bar-tint) "
            f"{max(2, min(100, float(v) / ((_as_lo + _as_rng) or 1) * 100)):.0f}%,transparent 0)"
            if v == v else ""),
    },
    aligns={"#": "right", "Players": "right", "Actual $M": "right",
            "Proj. $M": "right", "Net Δ $M": "right", "Avg Score": "right"},
    numeric={"#", "Players", "Actual $M", "Proj. $M", "Net Δ $M", "Avg Score"},
    helps={
        "Actual $M": "Sum of the qualifying players' actual salaries, where a source records one.",
        "Proj. $M": "Sum of what those same players would earn paid by Barrett Score rank.",
        "Net Δ $M": "Actual − Projected. Negative (green) = getting value; positive (red) = overpaying.",
        "Avg Score": "Average Barrett Score across qualifying players on the team.",
        "Best Value": "Most underpaid player (lowest Actual − Projected).",
        "Worst Value": "Most overpaid player (highest Actual − Projected).",
    },
    height=min(640, len(team_tbl) * 38 + 46),
)
st.caption(
    f"Based on **{len(df)}** players with ≥ {min_threshold} total minutes. "
    "Only players in the rankings pool are included; rookies on minimum deals may not appear."
    + ((" 1 of them has no salary on record, so he counts" if _n_unpriced == 1 else
        f" {_n_unpriced} of them have no salary on record, so they count")
       + " toward Players and Avg Score but not the money columns."
       if _n_unpriced and not _is_pre_1990 else "")
)

render_rail("Drill-down", "Team Roster Detail")
drill_team = st.selectbox("Pick a Team", [""] + sorted(df["Team"].unique().tolist()),
                          key="team_drill")
if drill_team:
    team_players = df[df["Team"] == drill_team].copy()
    team_players["salary"]           /= 1e6
    team_players["projected_salary"] /= 1e6
    team_players["value_diff"]       /= 1e6
    team_players = team_players.sort_values("value_diff")
    team_players = team_players[["Player", "barrett_score", "score_rank",
                                  "salary", "projected_salary", "value_diff"]].copy()
    team_players.columns = ["Player", "Barrett Score", "Score Rank",
                              "Salary $M", "Proj. $M", "Δ $M"]
    team_players.insert(0, "#", range(1, len(team_players) + 1))

    # Team-accent panel: left border wash + rail bar recolored to the picked team.
    _thx = TEAM_HEX.get(drill_team, "")
    if _thx:
        st.markdown(
            "<style>"
            f".st-key-hv_team_panel{{border-left:3px solid {hex_rgba(_thx, 0.55)};"
            "padding-left:1.1rem;}"
            f".st-key-hv_team_panel .hv-rail::before{{background:{_thx};}}"
            "</style>",
            unsafe_allow_html=True,
        )
    _ring = f' style="box-shadow:inset 0 0 0 2px {_thx}"' if _thx else ""
    _bs_lo = float(team_players["Barrett Score"].min())
    _bs_rng = (float(team_players["Barrett Score"].max()) - _bs_lo) or 1.0

    with st.container(key="hv_team_panel"):
        render_rail("The roster", f"{drill_team} Value Board",
                    count=f"{len(team_players)} players",
                    meta="sorted by value surplus")
        html_table(
            team_players,
            formatters={
                "Player": lambda v: (
                    f'<span class="hv-mini-wrap"{_ring}>{face_img(str(v), "hv-mini-face")}</span>'
                    f'{html.escape(str(v))}'),
                "Barrett Score": lambda v: f"{v:.2f}",
                "Salary $M":     salary_cell,
                "Proj. $M":      money_cell,
                "Δ $M":          money_cell,
            },
            raw={"Player"},
            styles={
                "Δ $M": _sty_net,
                "Barrett Score": lambda v, _r: (
                    f"background:linear-gradient(90deg,var(--bar-tint) "
                    f"{max(2, min(100, float(v) / ((_bs_lo + _bs_rng) or 1) * 100)):.0f}%,transparent 0)"
                    if v == v else ""),
            },
            aligns={"#": "right", "Barrett Score": "right", "Score Rank": "right",
                    "Salary $M": "right", "Proj. $M": "right", "Δ $M": "right"},
            numeric={"#", "Barrett Score", "Score Rank", "Salary $M", "Proj. $M", "Δ $M"},
            height=min(640, len(team_players) * 41 + 48),
        )


from utils import render_footer
from utils import verified_as_of as _verified_as_of
# Freshness stamp for the roster this page reads. It does not claim anything
# about the board's own numbers, which the nightly refresh rebuilds.
_ros_of = _verified_as_of("roster")
if _ros_of:
    st.caption(f"Rosters re-verified {_ros_of}.")

render_footer()
