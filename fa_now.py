"""The Free Agent page's "Available now" view: the players a team could sign TODAY.

Barrett, 2026-12-06: "its call current free agents, but there's no way to see
current free agents right now, like bruce brown". The page listed only next
summer's class, players UNDER contract whose deals end this season. A player
like Bruce Brown, cut from an NYK camp deal and unsigned since, has no
2026-27 salary or stats row, so he could never appear on it.

Membership is utils.fa_market, the ONE rule the home page's FA Watch card and
board pill already use, applied to the same board (build_ranked_blended), so
the two pages always name the same people. A player who has not played this
season is scored on the last season he did, and the table says which season.

select_available_now() is pure and tested; render_available_now() draws it.
"""
from __future__ import annotations

import html

import pandas as pd
import streamlit as st

from utils import fa_market, html_table, normalize, render_rail

POSITIONS = ["All", "PG", "SG", "SF", "PF", "C"]


def select_available_now(board: pd.DataFrame, status_of, fm=None) -> pd.DataFrame:
    """The rows of `board` a team could sign today, best Barrett Score first.

    `board` is build_ranked_blended's frame (Player, Team, score_season,
    barrett_score, ...). `status_of(name)` returns the feed's free-agency
    status or None. It is only asked about players the roster, a signing or an
    option has not already decided, which is the one case the rule reads it for
    (a player master_roster has no row for), so the classifier runs on a few
    rows instead of six hundred. `fm` defaults to fa_market over the board."""
    if board.empty:
        return board.copy()
    out = board.copy()
    out["norm"] = out["Player"].astype(str).map(normalize)
    fm = fm or fa_market(out["Player"])
    undecided = ~out["norm"].isin(fm.market) & ~out["norm"].isin(fm.off_market)
    out["Status"] = "—"
    out.loc[undecided, "Status"] = [status_of(n) or "—" for n in out.loc[undecided, "Player"]]
    out = out[fm.mask(out)]
    return out.sort_values("barrett_score", ascending=False).reset_index(drop=True)


TWO_WAY = "Two-Way"


def apply_roster_kinds(rows: pd.DataFrame, kind_of, today: str, fa_year: int) -> pd.DataFrame:
    """The class board's two rules from master_roster `kind`. `kind_of(name)` is
    the caller's NameIndex lookup (standard / two_way / free_agent, or None).

    UNSIGNED PLAYERS ARE NOT IN THE CLASS. The class is the contracts that END
    this season. A player cut during it has none: he is a free agent now, and
    Available now is where he belongs. The classifier still typed Tristan
    Enaruna, Riley Minix, Dalen Terry and Blake Wesley as 2027 UFAs, because
    each played this season and no feed holds a contract for him (Barrett,
    2026-12-06: remove unsigned players from the 2027 class). This applies only
    BEFORE the class's own offseason (June 1 of `fa_year`). From then on every
    expired deal in the class reads free_agent, and this board is where those
    players are followed.

    TWO-WAY IS ITS OWN STATUS. The salary feed omits two-way deals, so the
    classifier read the 68 on the board as 59 UFAs, 7 RFAs and 2 stray Team
    Options, Pete Nance and Cam Christie (Barrett, 2026-12-06: "just make a two
    way category"). The LENGTH of each deal is deliberately not tracked: on the
    Hoops Rumors tracker of 2026-11-21, 8 of the 68 were in year one of two,
    and a per-player file would need upkeep with every two-way move."""
    kinds = [(kind_of(p) or "") for p in rows["Player"]]
    drop_unsigned = today < f"{fa_year}-06-01"
    keep = [i for i, k in enumerate(kinds) if not (drop_unsigned and k == "free_agent")]
    out = rows.iloc[keep].copy()
    two_way = [j for j, i in enumerate(keep) if kinds[i] == "two_way"]
    if two_way:
        out.iloc[two_way, out.columns.get_loc("Status")] = TWO_WAY
    return out


def status_label(status, board_year_flag, fig=None) -> str:
    """The class board's Status cell text. A MUTUAL option is filed as a Player
    Option (utils._fa_status_from_sources: the player can decline and reach the
    market, which is what the board sorts and filters on), but it is not one,
    and the cell said it was for Moritz Wagner and Keon Ellis (Barrett,
    2026-12-06). `board_year_flag` is data/contract_years_2026_27.csv's flag for
    the board year, the same flag the classifier read; `fig` the option year's
    salary, when known."""
    label = ("Mutual Option" if status == "Player Option" and board_year_flag == "M"
             else str(status))
    return f"{label} · {fig}" if fig else label


def order_available_now(rows: pd.DataFrame, by_season: bool) -> pd.DataFrame:
    """The table's starting order. With `by_season` (the "Last played season
    matters" switch, Barrett 2026-12-06) the newest season comes first, then the
    one before, and Barrett Score orders players WITHIN a season; without it,
    Barrett Score alone. The table's click-to-sort keeps the same season grouping
    (html_table group_col), so any column the user clicks sorts within seasons."""
    if not by_season or rows.empty:
        return rows.sort_values("barrett_score", ascending=False, kind="mergesort")
    return rows.sort_values(["score_season", "barrett_score"], ascending=[False, False],
                            kind="mergesort")


def render_available_now(board: pd.DataFrame, *, status_of, position_of, predicted,
                         max_norms=frozenset(), fa_year: int, fm=None,
                         show_predicted: bool = True) -> None:
    """Draw the view: caption, a position filter, the table, the legend.
    `show_predicted=False` leaves the Predicted column and its legend line out
    (hidden until after the trade deadline, Barrett 2026-12-06)."""
    rows = select_available_now(board, status_of, fm)
    rows["Pos"] = rows["Player"].map(position_of)

    st.caption(
        "Unsigned players any team can sign today, ranked by Barrett Score. "
        f"Players under contract whose deals end this season are in the {fa_year} class."
    )
    c_pos, c_season = st.columns([1, 2], vertical_alignment="bottom")
    with c_pos:
        pos = st.selectbox("Position", POSITIONS, key="fa_now_pos")
    with c_season:
        by_season = st.toggle(
            "Last played season matters", key="fa_now_by_season",
            help="Does the last season he played matter to you? When on, the most "
                 "recent season stays on top, then the one before, whatever column "
                 "you sort by. Within each season, the column you click sets the order.")
    shown = rows
    if pos != "All":
        shown = rows[rows["Pos"].astype(str).str.contains(pos, regex=False, na=False)]
    shown = order_available_now(shown, by_season)

    render_rail("Right now", "Available free agents", count=f"{len(shown)} players",
                meta=("newest season first" if by_season else "best Barrett Score first"))

    table = pd.DataFrame({
        "#": range(1, len(shown) + 1),
        "Player": shown["Player"].values,
        "Last Team": shown["Team"].values,
        "Pos": shown["Pos"].values,
        "Season": shown["score_season"].astype(str).values,
        "GP": pd.to_numeric(shown.get("GP"), errors="coerce").fillna(0).astype(int).values
              if "GP" in shown else 0,
        "Barrett Score": shown["barrett_score"].astype(float).values,
        "Proj. Value": (pd.to_numeric(shown.get("projected_salary"), errors="coerce") / 1e6).values
                       if "projected_salary" in shown else float("nan"),
        "Predicted": [predicted(n) for n in shown["Player"]],
    })
    if not show_predicted:
        table = table.drop(columns=["Predicted"])

    hi = float(table["Barrett Score"].max()) if len(table) else 1.0

    def _sty_score(v, _row):
        try:
            pct = max(2.0, min(100.0, float(v) / (hi or 1.0) * 100))
        except (TypeError, ValueError):
            return ""
        if pct != pct:
            return ""
        return f"background:linear-gradient(90deg,var(--bar-tint) {pct:.0f}%,transparent 0)"

    def _fmt_money(v):
        try:
            f = float(v)
        except (TypeError, ValueError):
            return "—"
        return "—" if f != f else f"${f:.2f}M"

    def _fmt_predicted(v, row):
        try:
            f = float(v)
        except (TypeError, ValueError):
            return "—"
        if f != f:
            return "—"
        chip = ('<span class="hv-chip max">MAX</span>'
                if normalize(str(row.get("Player", ""))) in max_norms else "")
        return f"{chip}${f:.1f}M"

    if table.empty:
        st.info("No unsigned free agents match this filter.")
    else:
        html_table(
            table,
            formatters={
                "Last Team": lambda v: (f'<span class="tdot tdot-{html.escape(str(v), quote=True)}"></span>'
                                        f'{html.escape(str(v))}'),
                "Barrett Score": lambda v: f"{v:.2f}",
                "Proj. Value": _fmt_money,
                "Predicted": _fmt_predicted,
            },
            raw={"Last Team", "Predicted"},
            styles={"Barrett Score": _sty_score,
                    "Predicted": lambda v, _r: ("color:var(--fg-6)" if v is None or v != v
                                                else "color:var(--accent-teal)")},
            aligns={"#": "right", "GP": "right", "Barrett Score": "right",
                    "Proj. Value": "right", "Predicted": "right"},
            numeric={"#", "GP", "Barrett Score", "Proj. Value", "Predicted"},
            helps={
                "Last Team": "The team he played his last scored season for. He is signed by nobody today.",
                "Season": "The last season he played. His Barrett Score and GP come from it.",
                "Barrett Score": "Base Score × Availability Multiplier, from the season shown. Higher = more valuable.",
                "Proj. Value": "What he would earn if paid by his Barrett Score rank, a market-rate anchor.",
                "Predicted": "The Contract Predictor's projection of his next deal. “—” = not precomputed for this player.",
            },
            height=min(820, max(220, len(table) * 38 + 46)),
            group_col="Season" if by_season else None,
        )

    n = len(shown)
    # One term per line, each line starting with the bold word it defines, the
    # house legend style (markdown hard breaks, never blank lines).
    st.caption(
        f"**{n}** free agent{'' if n == 1 else 's'} a team can sign today.  \n"
        "**Season** = the last season he played; his Barrett Score and GP come from it.  \n"
        "**Proj. Value** = salary of the player at the same Barrett Score rank, "
        "a market-rate anchor for what he should cost.  \n"
        + ("**Predicted** = the Contract Predictor's projection of his next deal.  \n"
           if show_predicted else "")
        + ("**Grouped by season**: the newest season stays on top; clicking a column "
           "sorts within each season.  \n" if by_season else "")
        +
        "**Not listed**: retired players, players in the G League or overseas, and anyone "
        "still on waivers (until he clears, a team can only claim him)."
    )
