"""utils.fa_market: who a team can sign TODAY, the ONE rule.

Moved out of app.py on 2026-12-06 so the Free Agent page's new "Available now"
view and the home page's FA Watch card / board pill / hub line cannot disagree
(Barrett: "its call current free agents, but there's no way to see current free
agents right now, like bruce brown"). On that day the moved code and the old
app.py code gave identical sets over the real 617-row board and agreed on
617 players x 6 statuses; these tests pin each clause on planted inputs, so
none of them reads live roster data or expires when a player moves.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import utils  # noqa: E402
import fa_now  # noqa: E402
from utils import normalize  # noqa: E402

KINDS = {
    "Bruce Brown": "free_agent",          # cut in camp, unsigned
    "Haywood Highsmith": "free_agent",    # tracked re-signing, waived again
    "Gary Harris": "free_agent",          # opted in, then waived
    "Jalen Brunson": "standard",          # under contract
    "Javon Small": "two_way",             # under contract on a two-way
    "Kevin Porter Jr.": "standard",       # exercised his option (and still rostered)
    "K.J. Simpson": "free_agent",         # retired below, roster spelling with dots
    "Chris Paul": "free_agent",           # retired below
    "Russell Westbrook": "free_agent",    # on waivers below
    "P.J. Hall": "standard",              # roster spells him with dots, the board does not
}
SIGNINGS = {"haywood highsmith": {}, "james harden": {}}
DECISIONS = {"gary harris": ("po_in", 9.0), "kevin porter jr.": ("po_in", 5.39),
             "cam johnson": ("po_out", None), "tyus jones": ("po_in", 7.0)}
UNAVAILABLE = {"K.J. Simpson": {"reason": "g_league"}, "Chris Paul": {"reason": "retired"}}
BOARD = ["Bruce Brown", "Haywood Highsmith", "Gary Harris", "Jalen Brunson", "Javon Small",
         "Kevin Porter Jr.", "KJ Simpson", "Chris Paul", "Russell Westbrook",
         "James Harden", "Cam Johnson", "Kennedy Chandler", "Tyus Jones", "PJ Hall"]


@pytest.fixture
def planted(monkeypatch):
    monkeypatch.setattr(utils, "master_roster_kinds", lambda: dict(KINDS))
    monkeypatch.setattr(utils, "tracked_signings", lambda *a, **k: dict(SIGNINGS))
    monkeypatch.setattr(utils, "option_decisions", lambda year: dict(DECISIONS))
    monkeypatch.setattr(utils, "unavailable_players", lambda *a, **k: dict(UNAVAILABLE))
    monkeypatch.setattr(utils, "on_waivers_norms", lambda today: frozenset({"russell westbrook"}))
    return utils.fa_market(BOARD, today="2026-12-06")


def now(fm, name, status="—"):
    return fm.available_now(normalize(name), status)


def test_the_roster_says_who_is_unsigned(planted):
    assert now(planted, "Bruce Brown")                     # no feed status needed
    assert not now(planted, "Jalen Brunson", "UFA")        # under contract beats the feed
    assert not now(planted, "Javon Small", "UFA")          # a two-way is a contract


def test_a_free_agent_row_overrides_a_past_signing_or_option(planted):
    assert now(planted, "Haywood Highsmith")               # signed in August, waived in October
    assert now(planted, "Gary Harris")                     # opted in in June, waived later
    assert not now(planted, "Kevin Porter Jr.", "Player Option")   # exercised, still rostered


def test_a_signing_or_option_holds_when_the_roster_says_nothing(planted):
    assert not now(planted, "James Harden", "UFA")         # tracked signing, no roster row
    assert now(planted, "Cam Johnson", "Player Option")    # opting OUT does free him


def test_an_exercised_option_holds_when_the_roster_says_nothing(planted):
    assert not now(planted, "Tyus Jones", "Player Option")


def test_the_roster_join_survives_spelling(planted):
    # an exact normalize() key would miss "P.J. Hall" and read "PJ Hall" as
    # unmentioned, which here would mean available
    assert not now(planted, "PJ Hall", "UFA")


def test_no_roster_row_means_the_feed_decides(planted):
    assert now(planted, "Kennedy Chandler", "UFA")
    assert not now(planted, "Kennedy Chandler", "—")


def test_retired_and_gone_players_are_never_available(planted):
    assert not now(planted, "Chris Paul")
    assert not now(planted, "KJ Simpson")                  # board spelling, roster has dots
    assert planted.unavail_reason == {"chris paul": "retired", "kj simpson": "g_league"}
    assert not planted.in_class("chris paul", "UFA")


def test_waivers_block_today_but_not_the_class(planted):
    assert not now(planted, "Russell Westbrook")           # can only be claimed yet
    assert planted.in_class("russell westbrook", "—")      # but he is reaching the market


def test_the_frame_mask_matches_the_scalar_rule(planted):
    statuses = ["—", "UFA", "Player Option", "—", "UFA", "Player Option", "—", "—", "—",
                "UFA", "Player Option", "UFA", "Player Option", "UFA"]
    df = pd.DataFrame({"norm": [normalize(p) for p in BOARD], "Status": statuses})
    want = [planted.available_now(n, s) for n, s in zip(df["norm"], df["Status"])]
    assert list(planted.mask(df)) == want
    assert sum(want) == 5     # Brown, Highsmith, Harris, Cam Johnson, Chandler


def test_the_waivers_marker_expires_by_its_own_date(monkeypatch):
    notes = {"Russell Westbrook": "waived 12/4; on waivers until 2026-12-07",
             "Bruce Brown": "on waivers until 2026-10-01, cleared",
             "Jalen Brunson": ""}
    monkeypatch.setattr(utils, "master_roster_notes", lambda: notes)
    fn = utils.on_waivers_norms.__wrapped__
    assert fn("2026-12-06") == frozenset({"russell westbrook"})
    assert fn("2026-12-07") == frozenset()                 # clears on the date itself


def test_available_now_view_lists_who_the_rule_admits(planted):
    board = pd.DataFrame({
        "Player": BOARD,
        "Team": ["DEN"] * len(BOARD),
        "score_season": ["2025-26"] * len(BOARD),
        "barrett_score": [9.25, 5.1, 4.0, 20.0, 1.0, 7.0, 3.0, 8.0, 6.0, 15.0, 6.5, 2.0, 11.0, 12.0],
    })
    asked = []

    def status_of(name):
        asked.append(name)
        return {"Cam Johnson": "Player Option", "Kennedy Chandler": "UFA",
                "Tyus Jones": "Player Option", "PJ Hall": "UFA"}.get(name)

    rows = fa_now.select_available_now(board, status_of, fm=planted)
    assert list(rows["Player"]) == ["Bruce Brown", "Cam Johnson", "Haywood Highsmith",
                                    "Gary Harris", "Kennedy Chandler"]   # best score first
    # the feed is consulted only where the roster, a signing and an option are all silent
    assert sorted(asked) == ["Cam Johnson", "Kennedy Chandler"]


def test_both_pages_ask_the_one_rule():
    """The home page and the Free Agent page must both come through fa_market,
    never a copy of it: three hand-copied masks is how a fix once landed on the
    FA Watch card and left the board tab wrong."""
    app = (ROOT / "app.py").read_text(encoding="utf-8")
    page = (ROOT / "pages" / "Free_Agent_Class.py").read_text(encoding="utf-8")
    assert "_FM = fa_market(" in app and "return df[_FM.mask(df)]" in app
    assert "_market_norms = {" not in app, "app.py builds its own market set again"
    assert "fa_now.render_available_now(" in page
    assert "fa_market(" in (ROOT / "fa_now.py").read_text(encoding="utf-8")


# ── roster_status / FaMarket.off_roster and the player panel's two lines ─────
# Barrett, 2026-12-07: "yes fix those as one round". Tony Bradley, waived by
# Utah on 11-30, was still described as a Jazz player on contract by four
# surfaces. The page side of that is these two helpers, both asking off_roster,
# which is utils.roster_status.

# Two players master_roster has NO row for, whom only unavailable_players.csv
# places (the review's finding: Nicolas Batum and the G League/overseas players
# kept their last team everywhere).
NO_ROW = {"Nicolas Batum": {"reason": "retired"}, "Tyler Burton": {"reason": "g_league"}}


@pytest.fixture
def planted_wide(monkeypatch):
    monkeypatch.setattr(utils, "master_roster_kinds", lambda: dict(KINDS))
    monkeypatch.setattr(utils, "tracked_signings", lambda *a, **k: dict(SIGNINGS))
    monkeypatch.setattr(utils, "option_decisions", lambda year: dict(DECISIONS))
    monkeypatch.setattr(utils, "unavailable_players",
                        lambda *a, **k: dict(UNAVAILABLE, **NO_ROW))
    monkeypatch.setattr(utils, "on_waivers_norms", lambda today: frozenset({"russell westbrook"}))
    return utils.fa_market(BOARD + list(NO_ROW), today="2026-12-06")


def test_off_roster_names_who_holds_no_roster_spot(planted_wide):
    off = planted_wide.off_roster
    assert off("bruce brown") == "free agent"
    assert off("haywood highsmith") == "free agent"     # tracked signing, waived later
    assert off("russell westbrook") == "on waivers"     # claimable, not a free agent yet
    assert off("kj simpson") == "free agent"            # G League: no NBA team holds him
    assert off("chris paul") == "retired"               # retired outranks free agent
    assert off("nicolas batum") == "retired"            # no roster row; the file says retired
    assert off("tyler burton") == "free agent"          # no roster row; in the G League
    assert off("jalen brunson") is None                 # under contract
    assert off("javon small") is None                   # a two-way is a contract
    assert off("kennedy chandler") is None              # no row and nobody says he left
    assert off("james harden") is None                  # tracked signing, no roster row


def test_a_roster_spot_outranks_the_unavailable_file(monkeypatch):
    """A rostered player the file also lists (a G League assignment, say)
    still holds his spot. None exists today; the order is pinned anyway."""
    monkeypatch.setattr(utils, "master_roster_kinds",
                        lambda: {"P.J. Hall": "standard", "Javon Small": "two_way"})
    monkeypatch.setattr(utils, "unavailable_players", lambda *a, **k: {
        "PJ Hall": {"reason": "g_league"}, "Javon Small": {"reason": "retired"}})
    monkeypatch.setattr(utils, "on_waivers_norms", lambda today: frozenset())
    assert utils.roster_status(["PJ Hall", "Javon Small"], today="2026-12-06") == {}


def test_roster_status_reads_no_signing_file(monkeypatch):
    """The nightly's share_meta step is fatal, and the accuracy tracker's
    reader raises on a torn file by design: roster_status must not reach it."""
    def boom(*a, **k):
        raise AssertionError("roster_status read a signing/option file")
    monkeypatch.setattr(utils, "master_roster_kinds", lambda: dict(KINDS))
    monkeypatch.setattr(utils, "unavailable_players", lambda *a, **k: dict(UNAVAILABLE))
    monkeypatch.setattr(utils, "on_waivers_norms", lambda today: frozenset())
    for name in ("tracked_signings", "accuracy_tracker", "option_decisions"):
        monkeypatch.setattr(utils, name, boom)
    assert utils.roster_status(["Bruce Brown", "Chris Paul"]) == {
        "bruce brown": "free agent", "chris paul": "retired"}


@pytest.mark.parametrize("name, status, want", [
    ("Bruce Brown", "UFA", "a free agent now"),          # NOT "hits the market in 2027"
    ("Haywood Highsmith", "—", "a free agent now"),
    ("Russell Westbrook", "—", "on waivers now"),
    ("Chris Paul", "UFA", None),                         # retired: no clause, as before
    ("KJ Simpson", "UFA", None),                         # G League: no clause, as before
    ("Nicolas Batum", "UFA", None),                      # retired, no roster row
    ("Tyler Burton", "UFA", None),                       # G League, no roster row
    ("Jalen Brunson", "UFA", None),                      # under contract beats the feed
    ("Kennedy Chandler", "UFA", "hits the market in 2027"),   # the feed decides here
    ("Cam Johnson", "Player Option", "hits the market in 2027"),
    ("Kennedy Chandler", "—", None),
])
def test_the_market_clause(planted_wide, name, status, want):
    assert utils.hub_market_clause(planted_wide, normalize(name), status, 2027) == want


LEFTOVER = {"end_season": "2026-27", "signing_season": "2027-28"}


@pytest.mark.parametrize("off, signed, ce, want", [
    # the roster first: BBRef's waived leftover must not read as a running deal
    ("free agent", None, LEFTOVER, "Free agent · no current NBA contract."),
    # still under contract while claimable, so not "no contract"
    ("on waivers", None, LEFTOVER,
     "On waivers · another team can claim his contract until he clears."),
    ("retired", None, LEFTOVER, "Retired · no current NBA contract."),
    ("free agent", 0.8, {}, "Free agent · no current NBA contract."),   # signed, then waived
    # unchanged for everyone else
    (None, 3.9, LEFTOVER, "Signed a new deal this offseason · <b>$3.9M</b> in 2026-27."),
    (None, None, LEFTOVER,
     "Current deal runs through <b>2026-27</b> · next contract window <b>2027-28</b>."),
    (None, None, {"end_season": "2028-29"},
     "Current deal runs through <b>2028-29</b> · next contract window <b>now</b>."),
    (None, None, {}, "No future salary on the books · signing his next deal now."),
])
def test_the_deal_note(off, signed, ce, want):
    assert utils.hub_deal_note(off, signed, ce) == f'<div class="hub-note">{want}</div>'


def test_the_deal_note_escapes_what_it_prints():
    out = utils.hub_deal_note(None, None, {"end_season": "<b>x</b>"})
    assert "&lt;b&gt;x&lt;/b&gt;" in out and "<b><b>" not in out


def test_the_panel_asks_the_helpers_and_keeps_no_copy():
    """app.py's verdict and deal line come from these helpers, never a second
    copy of the branches: the old inline deal line is how a waived player read
    "Current deal runs through 2026-27"."""
    app = (ROOT / "app.py").read_text(encoding="utf-8")
    assert "hub_market_clause(_FM, _sel[\"norm\"]," in app
    assert "_deal_line = hub_deal_note(_FM.off_roster(_n), _act_M," in app
    # the HTML, not the words: a comment may quote the old line
    assert 'hub-note">Current deal runs through' not in app
    assert 'append(f"hits the market in' not in app
