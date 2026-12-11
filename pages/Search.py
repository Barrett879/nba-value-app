import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import html
import math

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
import plotly.graph_objects as go
from utils import (
    COMMON_CSS,
    normalize,
    player_param_key,
    get_all_player_names, fetch_player_full_career,
    career_of, careers_named, principal_career,
    fetch_season_component_distribution, fetch_position_peer_distribution,
    fetch_player_positions_detailed, position_to_bucket,
    render_nav, render_page_chrome, html_table, stat_cards,
    theme_fig, render_playoff_toggle, render_barrett_score_explainer, _bootstrap_warm,
    tier_color, gradient_points,
    render_rail, face_img, TEAM_HEX, hex_rgba,
    sparse_salary_seasons,
    season_runs,
    _team_page_set,
)
from urllib.parse import quote

st.set_page_config(page_title="Compare Players", page_icon="static/favicon.svg", layout="wide")
render_page_chrome()
_bootstrap_warm()
render_nav("Compare Players")

# Playoff toggle sits on the title row, right-aligned (in-page, not the nav bar)
playoff_mode = bool(st.session_state.get("playoff_mode", False))
_tcol, _pcol = st.columns([5, 1], vertical_alignment="center")
with _tcol:
    st.title("Compare Players (Playoff Mode)" if playoff_mode else "Compare Players")
with _pcol:
    render_playoff_toggle()
if playoff_mode:
    st.caption("Career arcs and per-season stats from postseason data only. Salaries reflect regular-season contracts.")
else:
    st.caption("Find any player who's appeared in the league: career arcs, season-by-season stats, peak years. Add up to 10 players to compare careers head-to-head.")


# ── Search box ─────────────────────────────────────────────────────────────────
# One option per CAREER: a name two players carry is offered once per player,
# under a label with his years ("Eddie Johnson (1977-87)"), so neither is read
# as the other's seasons (utils.career_labels).
all_names = get_all_player_names(careers=True)
if not all_names:
    st.error("Player database not yet loaded. Try again in a moment.")
    st.stop()

# Pre-select if we arrived here from one of three sources, in priority order:
#   1. session_state hand-off from the home-page search bar — an explicit
#      pick beats whatever ?player= happens to linger in the URL
#   2. ?player=Name (or ?player=A&player=B...) query-string deep link — used
#      for sharing direct URLs (e.g. /Search?player=Jok%C4%87)
#   3. nothing — empty state
_default: list[str] = []

_qs_players = st.query_params.get_all("player") if hasattr(st.query_params, "get_all") else (
    [st.query_params["player"]] if "player" in st.query_params else []
)

# Case-insensitive resolve so /Search?player=jokic still finds "Nikola Jokić".
def _resolve_qs_name(qs_name: str) -> list[str]:
    """The options a link's ?player= names. A career label is one; a name two
    players carry is the career with the most games (utils.principal_career:
    the home page's search box and older links name no career, and "Patrick
    Ewing" means the Knick, not his son's one season; the other career is
    one pick away in the box); a label with last season's years is the
    career it named (utils.career_of)."""
    if qs_name in all_names:
        return [qs_name]
    main = principal_career(qs_name)
    if main and main in all_names:
        return [main]
    hit = career_of(qs_name)
    if hit is not None:
        return [o for o in careers_named(hit[0]) if career_of(o) == hit][:1]
    # the named player, or a current player's other spelling ("C.J.
    # McCollum"), never a historical player's modern namesake: the rule the
    # homepage and the Contract Predictor use, utils.player_param_key
    target = player_param_key(qs_name, {normalize(n) for n in all_names})
    found = next((full for full in all_names if normalize(full) == target), None)
    return [found] if found else []

# Home-page hand-off wins over the query string: a stale ?player= can
# linger in the URL, and letting it beat an explicit pick would show the
# wrong player. Pop the hand-off so it can't replay on later reruns, and
# point the URL at the player actually shown.
_handed_off = st.session_state.pop("search_player", None)
_handed = _resolve_qs_name(_handed_off) if _handed_off else []
if _handed:
    _default = _handed[:10]
    st.query_params["player"] = _default
else:
    for _qsp in _qs_players[:10]:
        for _resolved in _resolve_qs_name(_qsp):
            if _resolved not in _default and len(_default) < 10:
                _default.append(_resolved)

selected = st.multiselect(
    "Type a player name…  (add up to 10 to compare)",
    options=all_names,
    default=_default,
    max_selections=10,
    placeholder="Try LeBron James, Michael Jordan, Nikola Jokić…",
    key="player_search_multiselect",
)

# Mirror the current selection back into the URL so the address bar
# always reflects what's on screen. Triggers a no-op rerun if a user
# pasted a URL, then immediately changed the selection — that's fine.
_current_qs = st.query_params.get_all("player") if hasattr(st.query_params, "get_all") else (
    [st.query_params["player"]] if "player" in st.query_params else []
)
if list(selected) != list(_current_qs):
    if selected:
        st.query_params["player"] = selected
    elif "player" in st.query_params:
        del st.query_params["player"]

if not selected:
    st.info(
        f"**{len(all_names):,} players** indexed across "
        f"every season we have data for. Names are sorted by career-average "
        "Barrett Score, so the legends rise to the top. "
        "Add a second player to overlay career arcs side by side."
    )
    st.stop()


# ── Shareable link ───────────────────────────────────────────────────────────
# Rendered via components.html (iframe) instead of st.markdown so the inline
# onclick handler isn't stripped by Streamlit's HTML sanitizer. We also build
# the absolute URL inside the iframe's JS from window.parent.location.origin
# so it works on both the deployed Render URL and on localhost.
_share_path = "/Search?" + "&".join(f"player={quote(p)}" for p in selected)

# Two fallbacks for clipboard access in case navigator.clipboard isn't
# available (Safari private mode, older browsers, or iframe permission
# quirks): try navigator.clipboard first, then execCommand('copy') on a
# temporary textarea. Either way the user sees the "✓ Copied" flash.
# The widget is an IFRAME, and CSS custom properties do not cross that
# boundary: every var(--fg-2) / var(--hairline) / var(--accent-red) below
# resolved to nothing and fell back to black, which on the dark theme is
# invisible against the page. "Copy link" only survived because its colour is
# the literal white. So the tokens are defined HERE, inside the frame, in both
# palettes, and the theme is sampled from the parent at runtime, the same shape
# the redraft and rosters components already use.
#
# --label replaces the old color:var(--panel) on the heading. --panel is a
# BACKGROUND token, so that label was unreadable in light mode too (near-white
# on white); it simply took a dark background for anyone to notice.
_share_widget = f"""
<style>
  :root {{
    --label: #7b8497; --fg-2: #cdcdd5;
    --hairline: #242c3a; --hairline-soft: #1a212d; --accent-red: #e74c3c;
  }}
  body.light {{
    --label: #6b7280; --fg-2: #3a3d48;
    --hairline: #e3e6eb; --hairline-soft: #f2f4f7; --accent-red: #e0483a;
  }}
  body {{ background: transparent; margin: 0; }}
</style>
<script>
  (function () {{
    // Sample the PARENT's text colour: light text means a dark page.
    try {{
      var m = getComputedStyle(window.parent.document.body).color.match(/[0-9]+/g);
      if (m && m.length >= 3) {{
        var lum = 0.299 * m[0] + 0.587 * m[1] + 0.114 * m[2];
        document.body.classList.toggle("light", lum <= 128);
      }}
    }} catch (e) {{}}
  }})();
</script>
<!-- ONE row: in this 58px frame a wrapped row put the Copy link button on a
     third line outside it, so on a phone the button was gone (2026-12-10).
     The URL shrinks instead; its ellipsis was already there. -->
<div style="display:flex; align-items:center; gap:0.6rem;
            margin: 0; flex-wrap:nowrap; font-family: 'Source Sans Pro',
            -apple-system, BlinkMacSystemFont, sans-serif;">
  <span style="font-size:0.78rem; color:var(--label);
               letter-spacing:0.02em; text-transform:uppercase;
               font-weight:600; flex:0 0 auto; white-space:nowrap;">Share this view</span>
  <code id="share-url" style="background:var(--hairline-soft);
                              border:1px solid var(--hairline);
                              border-radius:6px; padding:0.25rem 0.6rem;
                              font-size:0.82rem; color:var(--fg-2);
                              max-width:520px; overflow:hidden;
                              text-overflow:ellipsis; white-space:nowrap;
                              flex:1 1 auto; min-width:0;">
    {_share_path}
  </code>
  <button id="share-btn" type="button"
          style="flex:0 0 auto; white-space:nowrap;
                 background:var(--accent-red); color:white; border:none;
                 border-radius:6px; padding:0.3rem 0.85rem; font-size:0.8rem;
                 font-weight:600; cursor:pointer; transition:opacity 0.15s;
                 font-family:inherit;">
    Copy link
  </button>
</div>
<script>
  (function() {{
    const sharePath = {repr(_share_path)};
    const btn = document.getElementById("share-btn");
    if (!btn) return;

    // Resolve the absolute URL using the *parent* window's origin so the
    // link points at hoopsvalue.onrender.com (or wherever the app lives),
    // not the iframe's component-asset URL.
    function getFullUrl() {{
      try {{
        return window.parent.location.origin + sharePath;
      }} catch (e) {{
        return window.location.origin + sharePath;
      }}
    }}

    function flashCopied() {{
      btn.innerText = "✓ Copied";
      btn.style.background = "#2ecc71";
      setTimeout(() => {{
        btn.innerText = "Copy link";
        btn.style.background = "#e63946";
      }}, 1500);
    }}

    function fallbackCopy(text) {{
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      try {{ document.execCommand("copy"); flashCopied(); }}
      catch (e) {{ console.error(e); }}
      document.body.removeChild(ta);
    }}

    btn.addEventListener("click", function() {{
      const url = getFullUrl();
      if (navigator.clipboard && window.isSecureContext) {{
        navigator.clipboard.writeText(url).then(flashCopied)
          .catch(() => fallbackCopy(url));
      }} else {{
        fallbackCopy(url);
      }}
    }});

    btn.addEventListener("mouseover", () => btn.style.opacity = "0.85");
    btn.addEventListener("mouseout",  () => btn.style.opacity = "1");
  }})();
</script>
"""
components.html(_share_widget, height=58)


# ── Era-adjustment toggle ────────────────────────────────────────────────────
# Pace-adjusted is now the canonical Barrett Score across the whole site
# (Rankings, Legacy, Trades, all-time lists). Toggle off to see the original
# unadjusted scoring for diagnostic / nostalgic purposes.
era_mode = st.radio(
    "Score mode",
    options=["Era-Adjusted (default)", "Raw / un-adjusted"],
    horizontal=True,
    index=0,
    help=(
        "Era-Adjusted scales volume stats (PTS, AST, REB, BLK, STL, TOV, PF) "
        "by pace, normalizing high-pace eras down and dead-ball eras up. "
        "This is the canonical Barrett Score everywhere on the site. "
        "Toggle to Raw to see the un-adjusted version for that season."
    ),
    key="search_era_mode",
)
SCORE_COL   = "Barrett Score" if era_mode.startswith("Era") else "Barrett (Raw)"
SCORE_LABEL = "Barrett Score" if era_mode.startswith("Era") else "Raw Barrett"


# ── Helper: load + cache one player's full career ─────────────────────────────
@st.cache_data(ttl=3600, show_spinner=False)
def _load_career(name: str, playoffs: bool = False) -> pd.DataFrame:
    """Wraps fetch_player_full_career so each player is cached independently
    per (name, mode). Playoff and regular-season careers each get their
    own cache entry."""
    return fetch_player_full_career(name, playoffs=playoffs)


# ── Color palette for multi-player overlays ──────────────────────────────────
# 10 distinct colors so up to 10 selected players each get their own line.
# Colours the chart lines AND the player-name text in the headers, so the light
# ones (gold / sky / lime) get a darker swap on a white background — otherwise
# they're unreadable yellow letters in light mode.
_pal_dark = st.session_state.get("theme_dark", False)
_PALETTE = [
    "#f1c40f" if _pal_dark else "#a87400",  # gold  -> dark gold on light
    "#e74c3c",  # red
    "#3498db",  # blue
    "#2ecc71",  # green
    "#9b59b6",  # purple
    "#e67e22",  # orange
    "#1abc9c",  # teal
    "#ec407a",  # pink
    "#7ec8e8" if _pal_dark else "#2b8fc7",  # sky   -> deeper blue on light
    "#c8d75e" if _pal_dark else "#7a8a1a",  # lime  -> olive on light
]


# Fixed radar vertex order (matches the single-player Score Breakdown DNA).
_RADAR_ORDER = ["Scoring", "Playmaking", "Rebounding", "Defense",
                "Efficiency", "Availability"]


def _name_of(option: str) -> str:
    """The player's name behind a Search option: a career label's name, else
    the option itself."""
    hit = career_of(option)
    return hit[0] if hit else option


def _rows_for(frame, option):
    """`frame`'s rows (Player, and PLAYER_ID where it has one) for one Search
    option. A career label is matched on its player id: on the name, a season
    the two Eddie Johnsons both played gave each the other's line."""
    hit = career_of(option)
    if hit is not None and "PLAYER_ID" in frame.columns:
        return frame[pd.to_numeric(frame["PLAYER_ID"], errors="coerce") == hit[1]]
    return frame[frame["Player"].apply(normalize) == normalize(_name_of(option))]


def _peak_components(name, season):
    """Six-component percentiles for a player in one season, ranked vs that
    season's whole league (era-fair). None if the season's distribution isn't
    on disk or the player isn't in it."""
    try:
        dist = fetch_season_component_distribution(season, playoffs=playoff_mode)
    except Exception:
        return None
    if dist is None or dist.empty:
        return None
    row = _rows_for(dist, name)
    if row.empty:
        return None
    r = row.iloc[0]
    out = {}
    for lab in _RADAR_ORDER:
        if lab not in dist.columns:
            return None
        vals = dist[lab].astype(float).values
        if len(vals) == 0:
            return None
        v = float(r[lab])
        out[lab] = ((vals < v).sum() + 0.5 * (vals == v).sum()) / len(vals) * 100
    return out


def _cmp_radar_html(entries, dark):
    """Overlay radar: one polygon per player (peak-season component
    percentiles) + a colored legend. Hovering a legend name isolates that
    player's shape (pure CSS :has, no JS)."""
    R, cx, cy = 115.0, 190.0, 180.0
    order = _RADAR_ORDER
    n = len(order)

    def _pt(i, frac):
        ang = math.radians(-90 + 360.0 / n * i)
        return (cx + frac * R * math.cos(ang), cy + frac * R * math.sin(ang))

    _grid = "rgba(255,255,255,0.13)" if dark else "rgba(20,22,40,0.13)"
    _lbl = "#cdcdd5" if dark else "#3a3d48"
    _svg = []
    for frac in (0.25, 0.5, 0.75, 1.0):
        pts = " ".join(f"{_pt(i, frac)[0]:.1f},{_pt(i, frac)[1]:.1f}" for i in range(n))
        _svg.append(f'<polygon points="{pts}" fill="none" stroke="{_grid}" stroke-width="1"/>')
    for i in range(n):
        x, y = _pt(i, 1.0)
        _svg.append(f'<line x1="{cx}" y1="{cy}" x2="{x:.1f}" y2="{y:.1f}" stroke="{_grid}" stroke-width="1"/>')
    for i, lab in enumerate(order):
        lx, ly = _pt(i, 1.17)
        anc = "middle" if abs(lx - cx) < 6 else ("end" if lx < cx else "start")
        _svg.append(f'<text x="{lx:.1f}" y="{ly:.1f}" fill="{_lbl}" font-size="10.5" '
                    f'font-weight="700" text-anchor="{anc}" dominant-baseline="middle">'
                    f'{html.escape(lab)}</text>')
    for idx, e in enumerate(entries):
        pts = " ".join(
            "{:.1f},{:.1f}".format(*_pt(i, max(0.0, e["pcts"].get(lab, 0)) / 100.0))
            for i, lab in enumerate(order))
        _svg.append(f'<polygon class="rpoly rp-{idx}" points="{pts}" fill="{e["color"]}" '
                    f'fill-opacity="0.06" stroke="{e["color"]}" stroke-width="2" '
                    f'stroke-linejoin="round"/>')
    _legend = "".join(
        f'<div class="rleg rp-{idx}"><span class="rsw" style="background:{e["color"]}"></span>'
        f'<span class="rln">{html.escape(e["name"])}'
        f'<span class="rss">{html.escape(e["season"])}</span></span></div>'
        for idx, e in enumerate(entries))
    _hover = "".join(
        f'.rcmp:has(.rleg.rp-{i}:hover) .rpoly:not(.rp-{i}){{opacity:.07}}'
        f'.rcmp:has(.rleg.rp-{i}:hover) .rpoly.rp-{i}{{opacity:1;stroke-width:3.2;fill-opacity:.16}}'
        f'.rcmp:has(.rleg.rp-{i}:hover) .rleg:not(.rp-{i}){{opacity:.4}}'
        for i in range(len(entries)))
    _css = ("<style>"
            ".rcmp{display:flex;gap:1.4rem;align-items:center;flex-wrap:wrap;margin:.3rem 0 .2rem}"
            ".rsvg{width:380px;height:360px;max-width:100%;flex:0 0 auto}"
            ".rpoly{opacity:.5;transition:opacity .12s,stroke-width .12s,fill-opacity .12s}"
            ".rlegwrap{display:flex;flex-direction:column;gap:.4rem;min-width:150px}"
            ".rleg{display:flex;align-items:center;gap:.55rem;cursor:default;transition:opacity .12s}"
            ".rsw{width:12px;height:12px;border-radius:3px;flex:0 0 auto}"
            ".rln{font-size:.86rem;font-weight:700;color:var(--fg-1)}"
            ".rss{font-size:.7rem;color:var(--fg-4);margin-left:.4rem;font-weight:600}"
            + _hover + "</style>")
    return (_css + '<div class="rcmp"><svg viewBox="0 0 380 360" class="rsvg">'
            + "".join(_svg) + '</svg><div class="rlegwrap">' + _legend + "</div></div>")


# ── Career-average helper (games-weighted, like real stat sites) ─────────────
# Simple per-season .mean() weights every season equally — so a 17-game
# 1994-95 MJ cameo contributes the same as an 82-game peak season, dragging
# career PPG below the canonical 30.1. GP-weighted means match BBRef numbers.
def _gp_weighted(career: pd.DataFrame, col: str) -> float:
    gp = career["GP"]
    total_gp = gp.sum()
    if total_gp <= 0:
        return float(career[col].mean()) if len(career) else 0.0
    return float((career[col] * gp).sum() / total_gp)


# ── HV-kit table-cell helpers ─────────────────────────────────────────────────
def _team_cell(v) -> str:
    """Team abbrev with its team-color dot, linked to that team's roster.

    This page keeps its own cell rather than using utils.team_cell because it
    renders historical teams too, and only current ones have a roster to point
    at; the rest stay plain text.
    """
    t = str(v)
    cls = f" tdot-{t}" if t in TEAM_HEX else ""
    dot = f'<span class="tdot{cls}"></span>'
    if t in _team_page_set():
        q = html.escape(t, quote=True)
        return (f'{dot}<a class="hv-tlink" href="/Rosters?team={q}" '
                f'target="_top">{html.escape(t)}</a>')
    return f'{dot}{html.escape(t)}'


def _score_bar_style(vmax: float):
    """In-cell bar for a Barrett-Score column, scaled 0 -> visible max."""
    def _style(v, _row, _mx=vmax):
        try:
            f = float(v)
        except (TypeError, ValueError):
            return ""
        if f != f or _mx != _mx or _mx <= 0:   # NaN guards
            return ""
        pct = max(0.0, min(100.0, f / _mx * 100))
        return f"background:linear-gradient(90deg,var(--bar-tint) {pct:.0f}%,transparent 0)"
    return _style


# ══════════════════════════════════════════════════════════════════════════════
# SINGLE-PLAYER VIEW — full career detail
# ══════════════════════════════════════════════════════════════════════════════
if len(selected) == 1:
    player_name = selected[0]
    with st.spinner(f"Loading {player_name}'s career…"):
        career = _load_career(player_name, playoffs=playoff_mode)

    if career.empty:
        st.warning(f"No career data found for {player_name}.")
        st.stop()

    # ── Header summary ─────────────────────────────────────────────────────────
    n_seasons   = len(career)
    first_yr    = career["Season"].iloc[0].split("-")[0]
    last_yr_end = career["Season"].iloc[-1].split("-")[1]
    career_yrs  = f"{first_yr} – 20{last_yr_end}" if int(last_yr_end) < 50 else f"{first_yr} – 19{last_yr_end}"
    teams       = list(dict.fromkeys(career["Team"]))   # preserve order, dedup

    # Seasons of his where fewer than half the league has a salary on record
    # (before 1984-85, and 1986-87 and 1989-90), counted from the pooled board.
    _sparse = [s for s in career["Season"] if s in sparse_salary_seasons(playoff_mode)]
    if _sparse:
        st.caption(f"Most salaries from {season_runs(_sparse)} are not on record: "
                   "a dash in those seasons means no public source lists the figure.")

    best_season_idx = career[SCORE_COL].idxmax()
    best_season     = career.loc[best_season_idx]

    career_avg_score = _gp_weighted(career, SCORE_COL)
    career_avg_pts   = _gp_weighted(career, "PTS")
    career_avg_ast   = _gp_weighted(career, "AST")
    career_avg_reb   = _gp_weighted(career, "REB")
    total_games      = int(career["GP"].sum())

    # ── Masthead: headshot + name + meta, team-color rail (hub-banner style) ──
    _cur_team = str(teams[-1]) if teams else ""
    _thx = TEAM_HEX.get(_cur_team, "")
    _wash = hex_rgba(_thx, 0.08) if _thx else "transparent"
    _team_css = f"--team:{_thx};" if _thx else ""

    def _team_bit(t) -> str:
        t = str(t)
        cls = f" tdot-{t}" if t in TEAM_HEX else ""
        return f'<span class="tdot{cls}"></span>{html.escape(t)}'

    _teams_html = " → ".join(_team_bit(t) for t in teams)
    _mast_meta = (f"{html.escape(career_yrs)} · {n_seasons} seasons · "
                  f"{total_games:,} games · {_teams_html}")

    st.markdown(f"""
<style>
.sp-mast {{ display: flex; align-items: center; gap: 1rem;
  background: linear-gradient(90deg, {_wash}, transparent 45%), var(--panel-solid);
  border: 1px solid var(--panel-line);
  border-left: 4px solid var(--team, var(--accent-teal));
  border-radius: 14px; padding: 0.8rem 1.2rem; box-shadow: var(--shadow-card);
  margin-bottom: 0.8rem; }}
.sp-mast img.hub-face {{ width: 60px; height: 60px; border-radius: 50%;
  object-fit: cover; object-position: center 12%; background: var(--panel-2);
  border: 2px solid var(--team, var(--panel-line)); flex: 0 0 auto; }}
.sp-mast .nm {{ display: block; font-size: 1.6rem; font-weight: 800;
  letter-spacing: -0.01em; color: var(--fg-1); line-height: 1.15; }}
.sp-mast .meta {{ color: var(--fg-3); font-size: 0.85rem; }}
.sp-mast .meta .tdot {{ margin-right: 0.28rem; }}
</style>
<div class="sp-mast" style="{_team_css}">
  {face_img(player_name, "hub-face")}
  <span style="min-width:0">
    <span class="nm">{html.escape(player_name)}</span>
    <span class="meta">{_mast_meta}</span>
  </span>
</div>
""", unsafe_allow_html=True)

    stat_cards([
        (f"Career Avg {SCORE_LABEL}", f"{career_avg_score:.1f}", "var(--accent-teal)"),
        ("Career PPG", f"{career_avg_pts:.1f}", "var(--accent-red)"),
        ("Career APG", f"{career_avg_ast:.1f}", "var(--orange)"),
        ("Career RPG", f"{career_avg_reb:.1f}", "var(--blue)"),
        (f"Peak Season · {best_season['Season']}", f"{best_season[SCORE_COL]:.1f}", "var(--gold)"),
    ])

    st.divider()

    # ── Career arc chart ───────────────────────────────────────────────────────
    render_rail("Career arc", f"{SCORE_LABEL} by season", count=f"{n_seasons} seasons")
    fig = go.Figure()

    # Color points by absolute Barrett-Score tier (0–10, 10–20, … 50+), so the
    # same score is the same colour across players. vmin/vmax drive the y-range.
    vmin, vmax = career[SCORE_COL].min(), career[SCORE_COL].max()
    dot_colors = [tier_color(v) for v in career[SCORE_COL]]

    seasons = list(career["Season"])
    x_idx = list(range(len(seasons)))
    y_vals = list(career[SCORE_COL])

    # Gradient connecting "line": fades from one dot's value-colour into the
    # next (see utils.gradient_points for why it's a marker trace, not a line).
    if len(x_idx) >= 2:
        gx, gy, gc = gradient_points(x_idx, y_vals, dot_colors)
        fig.add_trace(go.Scatter(
            x=gx, y=gy, mode="markers",
            marker=dict(size=4, color=gc, line=dict(width=0)),
            hoverinfo="skip", showlegend=False,
        ))

    fig.add_trace(go.Scatter(
        x=x_idx, y=career[SCORE_COL],
        mode="markers",
        marker=dict(size=10, color=dot_colors,
                    line=dict(color="#14142a", width=1.5)),
        customdata=career[["PTS", "AST", "REB", "Score Rank",
                           "Total Players", "Season", "Team"]].values,
        hovertemplate=(
            "<b>%{customdata[5]}</b> · %{customdata[6]}<br>"
            f"{SCORE_LABEL}: " "%{y:.2f}<br>"
            "PTS %{customdata[0]:.1f} · AST %{customdata[1]:.1f} · REB %{customdata[2]:.1f}<br>"
            "Rank %{customdata[3]} / %{customdata[4]} that season"
            "<extra></extra>"
        ),
        showlegend=False,
    ))

    # Mark peak season
    _peak_x = seasons.index(best_season["Season"]) if best_season["Season"] in seasons else 0
    fig.add_trace(go.Scatter(
        x=[_peak_x], y=[best_season[SCORE_COL]],
        mode="markers",
        marker=dict(size=18, symbol="star", color="white",
                    line=dict(width=1.5, color="#1a1a2e")),
        name="Peak season",
        hoverinfo="skip",
        showlegend=False,
    ))

    fig.update_layout(
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0.15)",
        font_color="white",
        height=400,
        margin=dict(l=50, r=30, t=20, b=50),
        xaxis=dict(gridcolor="rgba(255,255,255,0.06)", title="",
                   tickmode="array", tickvals=x_idx, ticktext=seasons),
        # Baseline at 0 → this player's peak (a little headroom for the star).
        yaxis=dict(gridcolor="rgba(255,255,255,0.08)", title=SCORE_LABEL,
                   tickformat=".1f", range=[min(0, vmin), vmax * 1.08]),
        hovermode="closest",
    )
    st.plotly_chart(theme_fig(fig), use_container_width=True, config={"displayModeBar": False})
    st.caption("★ = peak career season · color = Barrett Score tier in 10s "
               "(red 0–10 · orange 10–20 · amber 20–30 · lime 30–40 · green 40–50 · teal 50+)")

    st.divider()

    # ── Score Breakdown — what's driving the Barrett Score this season? ─────
    # Decomposes the score into its 6 inputs (scoring / playmaking / rebounding
    # / defense / efficiency / availability) so users can see *why* a player
    # ranks where they do, rather than just trusting the final number.
    render_rail("The formula", "Score Breakdown")

    _peak_season = best_season["Season"]
    _bd_seasons = career["Season"].tolist()
    _bd_default_idx = _bd_seasons.index(_peak_season) if _peak_season in _bd_seasons else len(_bd_seasons) - 1
    _bd_col_l, _bd_col_r = st.columns([1, 3])
    with _bd_col_l:
        _bd_season = st.selectbox(
            "Season",
            _bd_seasons,
            index=_bd_default_idx,
            key=f"breakdown_season_{player_name}",
            help="What was driving the Barrett Score this season? Defaults to the peak.",
        )

    _bd_row = career[career["Season"] == _bd_season].iloc[0]

    # Pull the full league-wide distribution for this season so we can rank
    # this player's component values against everyone else — a 95th-percentile
    # scorer in 2007-08 means "Kobe was a top-5% scorer that year."
    _dist = fetch_season_component_distribution(_bd_season, playoffs=playoff_mode)

    _components = [
        ("Scoring",      "#e63946", "PTS"),
        ("Playmaking",   "#f39c12", "AST × 1.5 − TOV / 1.5"),
        ("Rebounding",   "#16d4c1", "OREB / 2 + DREB / 3"),
        ("Defense",      "#3498db", "BLK / 2 + STL / 1.5 − PF / 3 + defensive impact × 1.75"),
        ("Efficiency",   "#9b59b6", "TS% vs league avg"),
        ("Availability", "#2ecc71", "GP × MPG vs 82-game cap"),
    ]

    def _component_radar(by_label, fmt_value, dark, hover_prefix):
        """Six-component percentile radar (player DNA). Vertices in a FIXED
        order so the polygon shape is comparable across players; single accent
        polygon (the rainbow bars were the thing to kill)."""
        _order = [c[0] for c in _components]
        _rr = [by_label[l] for l in _order if l in by_label]
        _theta = [r["label"] for r in _rr] + [_rr[0]["label"]]      # close loop
        _rvals = [r["pct"] for r in _rr] + [_rr[0]["pct"]]
        _cd = [[r["value"], r["formula"], fmt_value(r["label"], r["value"])] for r in _rr]
        _cd = _cd + _cd[:1]
        if dark:
            _line, _fill, _grid = "#16d4c1", "rgba(22,212,193,0.22)", "rgba(255,255,255,0.11)"
            _catc, _rtick, _txt = "#cdcdd5", "#8a8a93", "#e8e8f0"
            _hl = dict(bgcolor="#1a1a2e", bordercolor="#2c2c40", font=dict(color="#e8e8f0"))
        else:
            _line, _fill, _grid = "#0fae9d", "rgba(15,174,157,0.15)", "rgba(20,22,40,0.12)"
            _catc, _rtick, _txt = "#3a3d48", "#71757f", "#14142a"
            _hl = dict(bgcolor="#ffffff", bordercolor="rgba(20,22,40,0.18)", font=dict(color="#14142a"))
        _fig = go.Figure()
        _fig.add_trace(go.Scatterpolar(
            r=_rvals, theta=_theta, mode="lines+markers",
            fill="toself", fillcolor=_fill,
            line=dict(color=_line, width=2.5, shape="linear"),
            marker=dict(color=_line, size=7, line=dict(color=_txt, width=1)),
            customdata=_cd,
            hovertemplate=("<b>%{theta}</b><br>" + hover_prefix +
                           ": <b>%{r:.0f}th</b><br>%{customdata[2]}<br>"
                           "<i>%{customdata[1]}</i><extra></extra>"),
            showlegend=False,
        ))
        # Percentile labels pulled just inside each vertex (never collide with
        # the rim axis labels).
        _fig.add_trace(go.Scatterpolar(
            r=[max(9.0, v * 0.86) for v in _rvals], theta=_theta,
            mode="text", text=[f"{v:.0f}" for v in _rvals],
            textfont=dict(color=_txt, size=12), hoverinfo="skip",
            showlegend=False, cliponaxis=False,
        ))
        _fig.update_layout(
            height=440, margin=dict(l=70, r=70, t=40, b=40),
            paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
            hoverlabel=_hl,
            # These radars skip theme_fig, so they kept Plotly's drag: a swipe
            # starting on one (most of a phone's width) rotated or zoomed it
            # instead of scrolling the page. Hover and tap labels still work.
            dragmode=False,
            polar=dict(
                bgcolor="rgba(0,0,0,0)",
                radialaxis=dict(range=[0, 100], tickvals=[25, 50, 75, 100],
                                ticktext=["25", "50", "75", ""], angle=90,
                                tickfont=dict(color=_rtick, size=9),
                                gridcolor=_grid, linecolor=_grid),
                angularaxis=dict(rotation=90, direction="clockwise",
                                 tickfont=dict(color=_catc, size=13),
                                 gridcolor=_grid, linecolor=_grid),
            ),
        )
        return _fig

    if _dist.empty:
        st.info(
            f"No league-wide component data on disk for {_bd_season} yet, "
            "the percentile bars need that. Try a more recent season."
        )
    else:
        # Resolve this player's row in the distribution by PLAYER_ID first
        # (most reliable) and fall back to normalized name.
        _this_row = _rows_for(_dist, player_name)
        if _this_row.empty:
            st.info("This player isn't in the season's ranking pool (minute-threshold).")
        else:
            _this = _this_row.iloc[0]
            _rows = []
            for label, color, formula in _components:
                vals = _dist[label].astype(float).values
                my_val = float(_this[label])
                # Percentile rank: % of league at or below this value. Higher = better.
                # Uses average rank for ties so duplicates don't artificially deflate.
                pct = (vals < my_val).sum() + 0.5 * (vals == my_val).sum()
                pct = (pct / len(vals)) * 100 if len(vals) else 0
                _rows.append({
                    "label":   label,
                    "color":   color,
                    "pct":     pct,
                    "value":   my_val,
                    "formula": formula,
                })
            _rows.sort(key=lambda r: r["pct"], reverse=True)

            def _fmt_value(label: str, value: float) -> str:
                if label == "Availability":
                    return f"{value * 100:.0f}%"
                if label == "Efficiency":
                    return f"{value:+.1f} pts"
                return f"{value:.1f}"

            _labels  = [r["label"] for r in _rows]
            _pcts    = [r["pct"] for r in _rows]
            _colors  = [r["color"] for r in _rows]
            _values  = [r["value"] for r in _rows]
            _formulas = [r["formula"] for r in _rows]
            _texts   = [
                f"<b>{r['pct']:.0f}th</b> · {_fmt_value(r['label'], r['value'])}"
                for r in _rows
            ]

            _bd_by = {r["label"]: r for r in _rows}
            st.plotly_chart(
                _component_radar(_bd_by, _fmt_value, _pal_dark,
                                 "Percentile vs. all qualifying players"),
                use_container_width=True, config={"displayModeBar": False})

            # Summary strip: Base × Avail = Barrett Score for transparency.
            _bs = float(_bd_row["Barrett Score"])
            _av = float(_bd_row.get("Avail", 1.0))
            _base_score = _bs / _av if _av > 0 else _bs
            _avail_color = ("#2ecc71" if _av >= 0.85
                            else ("#f39c12" if _av >= 0.7 else "#e63946"))

            _eq_html = f"""
            <div style="display:flex; flex-wrap:wrap; align-items:center; gap:0.5rem;
                        margin-top:0.5rem; padding:0.85rem 1rem;
                        background:var(--hairline-soft);
                        border:1px solid var(--hairline); border-radius:8px;">
                <span style="color:var(--fg-2); font-size:0.9rem;">
                    <b style="color:var(--fg-1); font-size:1.05rem;">{_base_score:.1f}</b>
                    <span style="color:var(--fg-4); font-size:0.78rem; text-transform:uppercase;
                                 letter-spacing:0.04em; margin-left:0.3rem;">Base Score</span>
                </span>
                <span style="color:var(--fg-6);">×</span>
                <span style="color:{_avail_color}; font-size:0.9rem;">
                    <b style="font-size:1.05rem;">{_av * 100:.0f}%</b>
                    <span style="color:var(--fg-4); font-size:0.78rem; text-transform:uppercase;
                                 letter-spacing:0.04em; margin-left:0.3rem;">Availability</span>
                </span>
                <span style="color:var(--fg-6);">=</span>
                <span style="color:var(--fg-1); font-size:0.9rem;">
                    <b style="font-size:1.15rem;">{_bs:.1f}</b>
                    <span style="color:var(--fg-4); font-size:0.78rem; text-transform:uppercase;
                                 letter-spacing:0.04em; margin-left:0.3rem;">Barrett Score</span>
                </span>
                <span style="margin-left:auto; color:var(--fg-4); font-size:0.75rem;">
                    {_bd_season} · {int(_bd_row['GP'])} GP · {_bd_row['MPG']:.1f} MPG
                </span>
            </div>
            """
            st.markdown(_eq_html, unsafe_allow_html=True)
            st.caption(
                "Each spoke shows where this player ranked among all qualifying players "
                f"in {_bd_season}, 90th percentile = better than 90% of the league. "
                "On a computer, hover any point for the underlying formula and raw value."
            )

    # ── Position-peer Score Breakdown ─────────────────────────────────────────
    # Same 6 components, but ranked against same-position peers only
    # (pooled across current + previous season for a smoother pool). A
    # PG scoring 18 ppg looks merely good vs the whole league but
    # elite vs other PGs; this view makes that legible.
    _peer_pos_lookup = {}
    try:
        _peer_pos_lookup = fetch_player_positions_detailed(_bd_season, cache_v=3)
    except Exception:
        pass
    _peer_pos = _peer_pos_lookup.get(normalize(_name_of(player_name)))

    if _peer_pos and _peer_pos in {"PG", "SG", "SF", "PF", "C"}:
        st.markdown("")  # small visual gap
        render_rail("Peer group", f"vs. position peers ({_peer_pos})")

        _peer_dist = fetch_position_peer_distribution(
            _bd_season, _peer_pos, n_seasons_back=1,
            playoffs=playoff_mode,
        )

        if _peer_dist.empty or len(_peer_dist) < 20:
            st.info(
                f"Not enough {_peer_pos} comparables on disk to compute "
                f"position-peer percentiles (need ≥20, have {len(_peer_dist)})."
            )
        else:
            _peer_row = _rows_for(_peer_dist, player_name)
            # If the player isn't in the pooled distribution (e.g. fell
            # below the minute threshold one season), still compute
            # percentiles vs the pool using the snapshot from `_this`.
            _ref = _peer_row.iloc[0] if not _peer_row.empty else _this

            _prows = []
            for label, color, formula in _components:
                vals = _peer_dist[label].astype(float).values
                my_val = float(_ref[label])
                pct = (vals < my_val).sum() + 0.5 * (vals == my_val).sum()
                pct = (pct / len(vals)) * 100 if len(vals) else 0
                _prows.append({
                    "label":   label,
                    "color":   color,
                    "pct":     pct,
                    "value":   my_val,
                    "formula": formula,
                })
            _prows.sort(key=lambda r: r["pct"], reverse=True)

            _p_labels  = [r["label"] for r in _prows]
            _p_pcts    = [r["pct"] for r in _prows]
            _p_colors  = [r["color"] for r in _prows]
            _p_values  = [r["value"] for r in _prows]
            _p_formulas = [r["formula"] for r in _prows]
            _p_texts   = [
                f"<b>{r['pct']:.0f}th</b> · {_fmt_value(r['label'], r['value'])}"
                for r in _prows
            ]

            _peer_by = {r["label"]: r for r in _prows}
            st.plotly_chart(
                _component_radar(_peer_by, _fmt_value, _pal_dark,
                                 f"Percentile vs {_peer_pos}"),
                use_container_width=True, config={"displayModeBar": False})

            _peer_n = len(_peer_dist)
            st.caption(
                f"Same components, ranked only against other {_peer_pos}s "
                f"({_peer_n} qualifying player-seasons pooled across "
                f"{_bd_season} + the previous season). A PG/SG playmaking "
                f"at the 95th percentile of guards is different, usually "
                f"more elite, than 95th vs the whole league, since "
                f"Centers don't compete for that crown."
            )

    st.divider()

    # ── Season-by-season table ─────────────────────────────────────────────────
    render_rail("The log", "Season by Season", count=f"{n_seasons} seasons")

    tbl = career[[
        "Season", "Team", "GP", "MPG", "PTS", "AST", "REB", "STL", "BLK", "TOV",
        "TS%", "Barrett Score", "Barrett (Raw)", "Score Rank", "Total Players", "Salary",
    ]].copy()
    tbl["Salary $M"] = (tbl["Salary"] / 1_000_000).round(2)
    tbl = tbl.drop(columns=["Salary"])
    tbl["Rank"] = tbl.apply(lambda r: f"{int(r['Score Rank'])}/{int(r['Total Players'])}", axis=1)
    tbl = tbl.drop(columns=["Score Rank", "Total Players"])

    def _peak_row(rd):
        if rd.get("Season") == best_season["Season"]:
            return "background:rgba(241,196,15,0.18);font-weight:600"
        return ""

    html_table(
        tbl,
        formatters={
            "Team": _team_cell,
            "GP": lambda v: str(int(v)),
            "MPG": lambda v: f"{v:.1f}", "PTS": lambda v: f"{v:.1f}",
            "AST": lambda v: f"{v:.1f}", "REB": lambda v: f"{v:.1f}",
            "STL": lambda v: f"{v:.2f}", "BLK": lambda v: f"{v:.2f}",
            "TOV": lambda v: f"{v:.2f}", "TS%": lambda v: f"{v:.1f}%",
            "Barrett Score": lambda v: f"{v:.2f}", "Barrett (Raw)": lambda v: f"{v:.2f}",
            # 0 is "no source records it" (utils.keeps_unpriced_players), not $0
            "Salary $M": lambda v: f"${v:.2f}M" if v and v > 0 else "\u2014",
        },
        raw={"Team"},
        styles={SCORE_COL: _score_bar_style(float(tbl[SCORE_COL].max()))},
        aligns={c: "right" for c in ["GP", "MPG", "PTS", "AST", "REB", "STL", "BLK",
                                     "TOV", "TS%", "Barrett Score", "Barrett (Raw)", "Salary $M"]},
        numeric={"GP", "MPG", "PTS", "AST", "REB", "STL", "BLK", "TOV", "TS%",
                 "Barrett Score", "Barrett (Raw)", "Salary $M"},
        helps={
            "Salary $M": "Salary that season ($M). A dash means no source records it.",
            "Barrett Score": "Era-adjusted via pace. The canonical Barrett Score.",
            "Barrett (Raw)": "Un-adjusted version for that season.",
            "Rank": "Score rank that season (era-adjusted Barrett Score).",
            "TS%": "True Shooting %.",
        },
        row_style=_peak_row,
        height=min(700, max(140, len(tbl) * 38 + 46)),
    )
    st.caption(f"Highlighted row = peak season ({best_season['Season']}). "
               "Use the Legacy page for cross-player comparisons.")


# ══════════════════════════════════════════════════════════════════════════════
# COMPARISON VIEW — 2+ players overlaid
# ══════════════════════════════════════════════════════════════════════════════
else:
    careers: dict[str, pd.DataFrame] = {}
    with st.spinner(f"Loading {len(selected)} careers…"):
        for name in selected:
            c = _load_career(name, playoffs=playoff_mode)
            if not c.empty:
                careers[name] = c

    if not careers:
        st.warning("No career data found for any of the selected players.")
        st.stop()

    # Drop any selected player whose career came back empty (rare)
    valid_selected = [n for n in selected if n in careers]
    if len(valid_selected) < len(selected):
        missing = [n for n in selected if n not in careers]
        st.caption(f"⚠️ No data found for: {', '.join(missing)}")

    # ── Mode selector ─────────────────────────────────────────────────────────
    st.markdown(
        f"### Comparing {len(valid_selected)} players: "
        + " · ".join(f"<span style='color:{_PALETTE[i]}'>{n}</span>"
                     for i, n in enumerate(valid_selected)),
        unsafe_allow_html=True,
    )

    align_mode = st.radio(
        "Align by",
        options=["Career year (Year 1 = rookie season)", "Actual season (1973-74 → today)"],
        horizontal=True,
        help="Career year aligns peaks for direct comparison. Actual season shows era context.",
        key="search_align_mode",
    )
    use_career_year = align_mode.startswith("Career year")

    st.divider()

    # ── Summary metrics — one row per player ──────────────────────────────────
    render_rail("Head to head", "Career Averages", count=f"{len(valid_selected)} players")
    rows = []
    for name in valid_selected:
        c = careers[name]
        peak_idx = c[SCORE_COL].idxmax()
        peak    = c.loc[peak_idx]
        n_seasons = len(c)
        first_yr  = c["Season"].iloc[0].split("-")[0]
        last_yr_e = c["Season"].iloc[-1].split("-")[1]
        career_yrs = (
            f"{first_yr} – 20{last_yr_e}" if int(last_yr_e) < 50
            else f"{first_yr} – 19{last_yr_e}"
        )
        rows.append({
            "Player":          name,
            "Career":          career_yrs,
            "Seasons":         n_seasons,
            "Games":           int(c["GP"].sum()),
            f"Avg {SCORE_LABEL}":  _gp_weighted(c, SCORE_COL),
            f"Peak {SCORE_LABEL}": float(peak[SCORE_COL]),
            "Peak Season":     peak["Season"],
            "PPG":             _gp_weighted(c, "PTS"),
            "APG":             _gp_weighted(c, "AST"),
            "RPG":             _gp_weighted(c, "REB"),
        })
    summary = pd.DataFrame(rows)

    # Avg-score bars: careers cluster in a narrow band, so scale 15-100 against
    # the visible min-max instead of 0-max (keeps the differences legible).
    _avg_col = f"Avg {SCORE_LABEL}"
    _avg_min = float(summary[_avg_col].min())
    _avg_max = float(summary[_avg_col].max())

    def _avg_bar(v, _row, _lo=_avg_min, _hi=_avg_max):
        try:
            f = float(v)
        except (TypeError, ValueError):
            return ""
        if f != f or _hi != _hi:   # NaN guards
            return ""
        pct = max(2.0, min(100.0, f / (_hi or 1.0) * 100)) if _hi else 100.0
        return f"background:linear-gradient(90deg,var(--bar-tint) {pct:.0f}%,transparent 0)"

    def _player_cell(v):
        n = str(v)
        return (f'<span class="hv-mini-wrap">{face_img(n, "hv-mini-face")}</span>'
                f'{html.escape(n)}')

    html_table(
        summary,
        formatters={
            "Player": _player_cell,
            f"Avg {SCORE_LABEL}":  lambda v: f"{v:.2f}",
            f"Peak {SCORE_LABEL}": lambda v: f"{v:.2f}",
            "PPG": lambda v: f"{v:.1f}", "APG": lambda v: f"{v:.1f}",
            "RPG": lambda v: f"{v:.1f}", "Games": lambda v: str(int(v)),
            "Seasons": lambda v: str(int(v)),
        },
        raw={"Player"},
        styles={_avg_col: _avg_bar},
        aligns={c: "right" for c in ["Seasons", "Games", f"Avg {SCORE_LABEL}",
                                     f"Peak {SCORE_LABEL}", "PPG", "APG", "RPG"]},
        numeric={"Seasons", "Games", f"Avg {SCORE_LABEL}", f"Peak {SCORE_LABEL}",
                 "PPG", "APG", "RPG"},
        height=min(560, max(140, len(summary) * 38 + 46)),
    )

    st.divider()

    # ── Skill radar (player DNA overlay) ──────────────────────────────────────
    render_rail("Player DNA", "Skill radar", count=f"{len(valid_selected)} players")
    _radar_entries = []
    for _ri, _rname in enumerate(valid_selected):
        _rc = careers[_rname]
        _rpk = _rc.loc[_rc[SCORE_COL].idxmax(), "Season"]
        _rpc = _peak_components(_rname, _rpk)
        if _rpc:
            _radar_entries.append({"name": _rname, "season": _rpk,
                                   "color": _PALETTE[_ri % len(_PALETTE)], "pcts": _rpc})
    if _radar_entries:
        st.markdown(_cmp_radar_html(_radar_entries, _pal_dark), unsafe_allow_html=True)
        st.caption(
            "Each player at their PEAK season, ranked in the six Barrett Score "
            "components vs that season's whole league (era-fair). Hover a name "
            "to light up their shape and dim the rest. Bigger hexagon = more "
            "complete player."
        )
        _radar_missing = [n for n in valid_selected
                          if n not in {e["name"] for e in _radar_entries}]
        if _radar_missing:
            st.caption("No component data on disk yet for: " + ", ".join(_radar_missing) + ".")
    else:
        st.caption("Component data isn't on disk for these players' peak seasons yet.")

    st.divider()

    # ── Overlaid career arc chart ─────────────────────────────────────────────
    render_rail("The overlay", f"{SCORE_LABEL} career arcs",
                count=f"{len(valid_selected)} players")

    fig = go.Figure()
    all_x_vals: list = []

    for i, name in enumerate(valid_selected):
        c = careers[name].copy()
        color = _PALETTE[i % len(_PALETTE)]

        if use_career_year:
            c["x"] = list(range(1, len(c) + 1))
        else:
            c["x"] = c["Season"]

        all_x_vals.extend(c["x"].tolist())

        fig.add_trace(go.Scatter(
            x=c["x"], y=c[SCORE_COL],
            mode="lines+markers",
            name=name,
            line=dict(color=color, width=2.6),
            marker=dict(size=8, color=color, line=dict(color="#14142a", width=1.2)),
            text=c["Season"] + " · " + c["Team"],
            customdata=c[["PTS", "AST", "REB", "Score Rank", "Total Players"]].values,
            hovertemplate=(
                f"<b>{name}</b><br>"
                "%{text}<br>"
                f"{SCORE_LABEL}: " "%{y:.2f}<br>"
                "PTS %{customdata[0]:.1f} · AST %{customdata[1]:.1f} · REB %{customdata[2]:.1f}<br>"
                "Rank %{customdata[3]} / %{customdata[4]} that season"
                "<extra></extra>"
            ),
        ))

        # Star at each player's peak
        peak_idx = c[SCORE_COL].idxmax()
        peak     = c.loc[peak_idx]
        fig.add_trace(go.Scatter(
            x=[peak["x"]], y=[peak[SCORE_COL]],
            mode="markers",
            marker=dict(size=16, symbol="star", color=color,
                        line=dict(width=1.5, color="white")),
            hoverinfo="skip",
            showlegend=False,
        ))

    if use_career_year:
        x_title = "Career year (Year 1 = first NBA season in our data)"
        x_type  = "linear"
        # Lock the x-axis to 1 → longest career across the selected players
        # (shorter careers' lines just stop earlier rather than each chart
        # auto-fitting to its own range — keeps the canvas constant).
        max_career_year = max(
            (len(c) for c in careers.values() if not c.empty),
            default=1,
        )
        x_kwargs = dict(
            dtick=1 if max_career_year <= 25 else 2,
            range=[0.5, max_career_year + 0.5],
        )
    else:
        x_title = ""
        x_type  = "category"
        # Sort seasons chronologically across all players
        sorted_seasons = sorted(
            set(all_x_vals),
            key=lambda s: int(s.split("-")[0]) if isinstance(s, str) else s,
        )
        x_kwargs = dict(categoryorder="array", categoryarray=sorted_seasons)

    # Shared y-axis: 0 → the tallest peak across the compared players (with a
    # little headroom), so the group is fairly comparable on one scale.
    _grp_max = max((careers[n][SCORE_COL].max() for n in valid_selected
                    if not careers[n].empty), default=1)
    _grp_min = min((careers[n][SCORE_COL].min() for n in valid_selected
                    if not careers[n].empty), default=0)

    fig.update_layout(
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0.15)",
        font_color="white",
        height=460,
        margin=dict(l=50, r=30, t=20, b=70),
        xaxis=dict(gridcolor="rgba(255,255,255,0.06)", title=x_title,
                   type=x_type, **x_kwargs),
        yaxis=dict(gridcolor="rgba(255,255,255,0.08)", title=SCORE_LABEL,
                   tickformat=".1f", range=[min(0, _grp_min), _grp_max * 1.08]),
        hovermode="closest",
        legend=dict(orientation="h", x=0.5, xanchor="center", y=-0.18, yanchor="top",
                    bgcolor="rgba(0,0,0,0)"),
    )
    st.plotly_chart(theme_fig(fig), use_container_width=True, config={"displayModeBar": False})
    st.caption(
        "★ = each player's peak season. "
        "Tap or hover on any point for the actual season + raw stats."
    )

    st.divider()

    # ── Side-by-side season tables ────────────────────────────────────────────
    render_rail("The logs", "Season by Season")
    cols = st.columns(len(valid_selected))
    for col, name in zip(cols, valid_selected):
        with col:
            color = _PALETTE[valid_selected.index(name) % len(_PALETTE)]
            st.markdown(
                f"<div style='display:flex; align-items:center; "
                f"border-left:3px solid {color}; padding-left:0.5rem; "
                f"font-weight:700; margin-bottom:0.4rem;'>"
                f'<span class="hv-mini-wrap">{face_img(name, "hv-mini-face")}</span>'
                f"{html.escape(name)}</div>",
                unsafe_allow_html=True,
            )
            c = careers[name]
            tbl = c[["Season", "Team", "GP", "PTS", "AST", "REB", SCORE_COL]].copy()
            peak_season = c.loc[c[SCORE_COL].idxmax(), "Season"]

            def _peak3(rd, _ps=peak_season):
                return ("background:rgba(241,196,15,0.18);font-weight:600"
                        if rd.get("Season") == _ps else "")

            html_table(
                tbl,
                formatters={
                    "Team": _team_cell,
                    "GP": lambda v: str(int(v)),
                    "PTS": lambda v: f"{v:.1f}", "AST": lambda v: f"{v:.1f}",
                    "REB": lambda v: f"{v:.1f}", SCORE_COL: lambda v: f"{v:.2f}",
                },
                raw={"Team"},
                styles={SCORE_COL: _score_bar_style(float(tbl[SCORE_COL].max()))},
                aligns={c: "right" for c in ["GP", "PTS", "AST", "REB", SCORE_COL]},
                numeric={"GP", "PTS", "AST", "REB", SCORE_COL},
                row_style=_peak3,
                height=min(600, max(140, len(tbl) * 38 + 46)),
            )
    st.caption("Highlighted row = each player's peak season.")


from utils import render_footer
render_footer()
