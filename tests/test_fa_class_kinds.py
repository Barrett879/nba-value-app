"""The 2027 class board's roster rules and its Status labels (fa_now).

Barrett, 2026-12-06, on the class board:
  - remove unsigned players from the 2027 class (Tristan Enaruna, Riley Minix,
    Dalen Terry and Blake Wesley were typed 2027 UFAs while holding no contract);
  - "just make a two way category" (the feed omits two-way deals, so the 68 on
    the board read UFA, RFA or a stray Team Option);
  - Moritz Wagner and Keon Ellis hold MUTUAL options and were labelled Player
    Option.
Planted rows only: the real roster moves every week, and a test pinned to it
would fail on a date rather than on a bug.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import fa_now  # noqa: E402
from utils import NameIndex  # noqa: E402

KINDS = {"Std Guy": "standard", "Cut Guy": "free_agent", "Tw Guy": "two_way",
         "Tw Option": "two_way", "Cut Option": "free_agent"}


def _rows():
    return pd.DataFrame({
        "Player": ["Std Guy", "Cut Guy", "Tw Guy", "Tw Option", "No Row Guy", "Cut Option"],
        "Status": ["UFA", "UFA", "UFA", "Team Option", "RFA", "Player Option"],
        "barrett_score": [6.0, 5.0, 4.0, 3.0, 2.0, 1.0],
    })


def _apply(today, rows=None, kinds=KINDS):
    return fa_now.apply_roster_kinds(_rows() if rows is None else rows,
                                     NameIndex(kinds).get, today, 2027)


def test_unsigned_players_leave_the_class_and_two_ways_get_their_own_status():
    out = _apply("2026-12-06")
    assert list(out["Player"]) == ["Std Guy", "Tw Guy", "Tw Option", "No Row Guy"]
    assert list(out["Status"]) == ["UFA", fa_now.TWO_WAY, fa_now.TWO_WAY, "RFA"]
    # nothing else on a row changes
    assert list(out["barrett_score"]) == [6.0, 4.0, 3.0, 2.0]


def test_from_the_class_offseason_an_unsigned_player_stays():
    """From June 1 every expired deal in the class reads free_agent, and the
    board is where those players are followed, so the drop stops. Two-way stays
    a status."""
    before = _apply("2027-05-31")
    assert "Cut Guy" not in set(before["Player"]) and "Cut Option" not in set(before["Player"])
    out = _apply("2027-06-01")
    assert list(out["Player"]) == list(_rows()["Player"])
    assert list(out["Status"]) == ["UFA", "UFA", fa_now.TWO_WAY, fa_now.TWO_WAY, "RFA",
                                   "Player Option"]


def test_a_player_the_roster_does_not_mention_is_left_alone():
    """No master_roster row means the roster says nothing, never 'unsigned'
    (fa_market's rule): Kennedy Chandler and Nicolas Batum have no row."""
    out = _apply("2026-12-06", kinds={})
    assert list(out["Player"]) == list(_rows()["Player"])
    assert list(out["Status"]) == list(_rows()["Status"])


def test_kinds_join_through_nameindex_spellings():
    """master_roster writes 'P.J. Hall' where the board writes 'PJ Hall'; an
    exact key would miss him and leave him a UFA."""
    rows = pd.DataFrame({"Player": ["PJ Hall", "KJ Simpson"], "Status": ["UFA", "UFA"]})
    out = _apply("2026-12-06", rows=rows,
                 kinds={"P.J. Hall": "two_way", "K.J. Simpson": "free_agent"})
    assert list(out["Player"]) == ["PJ Hall"]
    assert list(out["Status"]) == [fa_now.TWO_WAY]


def test_labels_land_on_the_right_rows_whatever_the_index():
    rows = _rows()
    # duplicated, unsorted labels, each shared by a two-way and a row that is
    # NOT one, so labelling by index label instead of position shows up
    rows.index = [3, 7, 3, 7, 9, 1]
    out = _apply("2026-12-06", rows=rows)
    assert list(out["Player"]) == ["Std Guy", "Tw Guy", "Tw Option", "No Row Guy"]
    assert list(out["Status"]) == ["UFA", fa_now.TWO_WAY, fa_now.TWO_WAY, "RFA"]


def test_no_rows_in_no_rows_out():
    """The minutes slider can empty the board; the Status column must survive."""
    out = _apply("2026-12-06", rows=_rows().iloc[0:0])
    assert out.empty and list(out.columns) == ["Player", "Status", "barrett_score"]


def test_the_input_frame_is_not_modified():
    rows = _rows()
    _apply("2026-12-06", rows=rows)
    assert list(rows["Status"]) == ["UFA", "UFA", "UFA", "Team Option", "RFA", "Player Option"]


def test_a_mutual_option_says_so():
    assert fa_now.status_label("Player Option", "M", "$9.7M") == "Mutual Option · $9.7M"
    assert fa_now.status_label("Player Option", "M") == "Mutual Option"
    assert fa_now.status_label("Player Option", "P", "$9.7M") == "Player Option · $9.7M"
    assert fa_now.status_label("Player Option", None) == "Player Option"
    # only a Player Option is relabelled: the flag never rewrites another status
    assert fa_now.status_label("Team Option", "M", "$3.0M") == "Team Option · $3.0M"
    assert fa_now.status_label("UFA", "M") == "UFA"
    assert fa_now.status_label(fa_now.TWO_WAY, None) == "Two-Way"


def test_the_class_view_uses_both():
    src = (ROOT / "pages" / "Free_Agent_Class.py").read_text(encoding="utf-8")
    assert "fa_now.apply_roster_kinds(fa_df, NameIndex(master_roster_kinds()).get" in src
    assert "fa_now.status_label(v, _board_year_flag(p)" in src
    assert '"Team Option", fa_now.TWO_WAY]' in src            # the Status filter offers it
