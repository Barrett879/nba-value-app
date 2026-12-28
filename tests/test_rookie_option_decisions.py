"""The 2027-28 rookie-scale option decisions, due by the Nov 2, 2026 deadline, as made.

A live check on 2026-12-27 found notes still calling the 2027-28 options "due" two
months later, and the contract file marking every such season a team option, as
Basketball Reference does after an exercise (the Ighodaro case, 2026-12-22). The
first fix reached 22 players; its review found Hoops Rumors' tracker lists 59
decisions (48 exercised, 7 declined, 4 voided by a waiver), that a declined player
read "RFA" where the recap says he reaches UNRESTRICTED free agency, and that the
declines stayed priced in Next $ in production and would return at the nightly.

data/rookie_option_decisions_2027.csv now records all 59 with their source, and
these tests hold the contract file, the overrides, the notes, the option cache,
Next $ and the free-agent status to it, over EVERY decision, not a name list.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TRACKER = "https://www.hoopsrumors.com/2026/09/decisions-on-2027-28-rookie-scale-team-options.html"


def _commented(path):
    with open(path, newline="", encoding="utf-8") as fh:
        yield from csv.DictReader(l for l in fh if l.strip()
                                  and not l.lstrip().startswith("#"))


DECISIONS = list(_commented(ROOT / "data" / "rookie_option_decisions_2027.csv"))


def _by(decision, year=None):
    return [d for d in DECISIONS if d["decision"] == decision
            and (year is None or d["option_year"] == year)]


@pytest.fixture(scope="module")
def committed():
    return {r["player"]: r for r in _commented(ROOT / "data" / "contract_years_2026_27.csv")}


@pytest.fixture(scope="module")
def overrides():
    return {r["player"]: r for r in _commented(ROOT / "data" / "contract_years_overrides.csv")}


def test_the_file_is_the_whole_tracker():
    assert len(DECISIONS) == 59
    assert (len(_by("exercised")), len(_by("declined")), len(_by("waived"))) == (48, 7, 4)
    assert all(TRACKER in d["source"] for d in DECISIONS)
    assert len({d["player"] for d in DECISIONS}) == 59


THIRD = ("3", "2", "team_option", "2028-29", "2026:G|2027:G|2028:T")
FOURTH = ("2", "2", "guaranteed", "2027-28", "2026:G|2027:G")
GONE = ("1", "1", "guaranteed", "2026-27", "2026:G")
FIELDS = ("years_left", "guaranteed_years", "last_year_type", "end_season", "seasons")


@pytest.mark.parametrize("d", DECISIONS, ids=[d["player"] for d in DECISIONS])
def test_every_contract_row_says_what_was_decided(committed, d):
    r = committed.get(d["player"])
    if d["decision"] == "waived":
        # the waiver voided the option: whatever row he has now, no 2027-28 option
        assert r is None or "2027:T" not in r["seasons"], (d["player"], r and r["seasons"])
        return
    assert r is not None, f"{d['player']} has no contract row"
    want = (GONE if d["decision"] == "declined"
            else THIRD if d["option_year"] == "third" else FOURTH)
    assert tuple(r[f] for f in FIELDS) == want, (d["player"], [r[f] for f in FIELDS])


@pytest.mark.parametrize("d", _by("exercised"), ids=[d["player"] for d in _by("exercised")])
def test_every_exercise_is_a_sourced_override(overrides, committed, d):
    """Basketball Reference keeps the team-option mark after an exercise, so
    without the row the nightly's rebuild puts the option back."""
    o = overrides.get(d["player"])
    assert o is not None, d["player"]
    assert tuple(o[f] for f in FIELDS) == tuple(committed[d["player"]][f] for f in FIELDS)
    assert TRACKER in o["source"] and "Exercised" in o["source"]


def test_no_note_still_calls_a_decided_option_open():
    rows = list(_commented(ROOT / "data" / "master_roster.csv"))
    assert not [r["player"] for r in rows if "due 10/31" in r["notes"]]
    decided = {d["player"]: d["decision"] for d in DECISIONS if d["decision"] != "waived"}
    for r in rows:
        if r["player"] not in decided or r["kind"] != "standard":
            continue
        word = "exercised" if decided[r["player"]] == "exercised" else "declined"
        assert f"2027-28 team option {word}" in r["notes"] or f"2027-28 club option {word}" in r["notes"], (
            r["player"], r["notes"][-120:])
        for stale in ("TO 2027-28", "TO decision"):
            assert stale not in r["notes"], (r["player"], stale)
        if word == "declined":
            assert "unrestricted free agent in 2027" in r["notes"], r["player"]


def test_the_option_cache_holds_no_decided_option():
    """utils.classify_fa_status reads this cache FIRST."""
    from utils import normalize
    opts = json.loads((ROOT / "cache" / "option_status_2027.json").read_text(encoding="utf-8"))["options"]
    held = [d["player"] for d in DECISIONS if normalize(d["player"]) in opts]
    assert not held, held


def test_next_dollar_drops_a_deal_that_has_ended():
    """A current-season override row ending the deal before 2027-28 drops the
    record on every read (utils.apply_contract_override_types), so production
    drops it with this push and the nightly's build cannot re-add it. An
    exercised option is retyped as guaranteed money; an alias goes with its
    record."""
    from utils import apply_contract_override_types
    shared = {"salary": 5493394.0, "type": "team_option"}
    planted = {"aj johnson": shared, "a.j. johnson": shared,
               "tidjane salaun": {"salary": 10445632.0, "type": "team_option"},
               "gary trent jr.": {"salary": 16400000.0, "type": "guaranteed"},
               "cooper flagg": {"salary": 15208680.0, "type": "team_option"},
               # a 2024 pick whose deal now ENDS in 2027-28 is kept: it ends in, not before
               "yves missi": {"salary": 5595827.0, "type": "team_option"},
               "nobody listed": {"salary": 1.0, "type": "guaranteed"}}
    got = apply_contract_override_types(planted, 2027)
    assert set(got) == {"cooper flagg", "yves missi", "nobody listed"}, sorted(got)
    assert got["cooper flagg"]["type"] == "guaranteed" and got["yves missi"]["type"] == "guaranteed"
    assert planted["aj johnson"] is shared and len(planted) == 7, "the input is never mutated"


def test_a_row_for_an_earlier_season_drops_nothing(tmp_path):
    """Rows pin their season: one written for last season says nothing about
    this season's Next $, however its deal ended."""
    from utils import SEASONS, apply_contract_override_types
    y = int(SEASONS[0][:4])
    fp = tmp_path / "ov.csv"
    fp.write_text("team,player,years_left,guaranteed_years,last_year_type,end_season,seasons,source\n"
                  f"UTA,Old Row,1,1,guaranteed,{y - 1}-{y % 100:02d},{y - 1}:G,last season\n"
                  f"UTA,This Row,1,1,guaranteed,{y}-{(y + 1) % 100:02d},{y}:G,this season\n",
                  encoding="utf-8")
    got = apply_contract_override_types({"old row": {"salary": 1.0, "type": "guaranteed"},
                                         "this row": {"salary": 1.0, "type": "guaranteed"}},
                                        y + 1, path=fp)
    assert set(got) == {"old row"}, sorted(got)


def test_the_served_next_dollar_has_no_declined_option():
    """What a request gets, not the file on disk: the drop applies on read."""
    from utils import fetch_next_year_contracts, normalize
    served = fetch_next_year_contracts(2027)
    assert served, "the Next $ artifact did not load"
    priced = [d["player"] for d in _by("declined") if normalize(d["player"]) in served]
    assert not priced, priced
    assert "gary trent jr." not in served, "his ended Milwaukee year is priced again"


@pytest.mark.parametrize("d", _by("declined"), ids=[d["player"] for d in _by("declined")])
def test_a_declined_option_reaches_unrestricted_free_agency(d):
    """Hoops Rumors' recap: a player whose option was declined "will now be on
    track to reach unrestricted free agency". A rookie-scale deal ends in RFA
    only after its fourth year. Planted rookie set, so the rookie-scale cache on
    disk cannot decide this."""
    import utils
    ce = json.loads((ROOT / "cache" / "player_hub_pcv_v2.json").read_text(encoding="utf-8"))["contract_end"]
    rookies = {utils.normalize(d["player"]), "planted rookie"}
    feed = utils.fetch_next_year_contracts(2027)
    s = utils.fmt_next_contract(d["player"], feed)
    for include in (False, True):
        assert utils.classify_fa_status(d["player"], s, rookies, "2026-27", cross_check=True,
                                        include_rookie_options=include,
                                        contract_end_map=ce) == "UFA", (d["player"], include)
    # the control: a rookie-scale player with no decision on file still reads RFA
    assert utils.classify_fa_status("Planted Rookie", "\u2014", rookies, "2026-27", cross_check=True,
                                    contract_end_map=ce) == "RFA"
