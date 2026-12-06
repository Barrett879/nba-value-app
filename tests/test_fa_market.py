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
