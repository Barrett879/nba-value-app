"""The 2027-28 rookie-scale option decisions, due October 31, 2026, as made.

A live check on 2026-12-27 found Pelicans notes still saying "2027-28 club option
due 10/31/26" two months after the deadline; 22 notes across the league did. The
contract file still marked 2027-28 a team option for all 22, as Basketball
Reference does after an option is exercised (the Ighodaro case, 2026-12-22).
Hoops Rumors' decisions tracker and each team's story settle every one: 20
exercised, and two DECLINED, AJ Johnson (New Orleans) and Pacome Dadiet (New
York), whose deals now end this season, so each is an unrestricted free agent
in 2027. Each decision is an override row (so the nightly's rebuild cannot put
the old mark back) plus the same row in the committed contract file.
"""
from __future__ import annotations

import csv
import pickle
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TRACKER = "https://www.hoopsrumors.com/2026/09/decisions-on-2027-28-rookie-scale-team-options.html"

THIRD = ["Egor Demin", "Nolan Traore", "Drake Powell", "Ben Saraf", "Danny Wolf", "Hugo Gonzalez",
         "Cooper Flagg", "Cedric Coward", "Jeremiah Fears", "Derik Queen", "VJ Edgecombe",
         "Dylan Harper", "Carter Bryant", "Collin Murray-Boyles"]          # 2025 picks, exercised
FOURTH = ["Baylor Scheierman", "Reed Sheppard", "Zach Edey", "Yves Missi", "Stephon Castle",
          "Ja'Kobe Walter"]                                                  # 2024 picks, exercised
DECLINED = ["AJ Johnson", "Pacome Dadiet"]
WANT = ({p: ("3", "2", "team_option", "2028-29", "2026:G|2027:G|2028:T") for p in THIRD}
        | {p: ("2", "2", "guaranteed", "2027-28", "2026:G|2027:G") for p in FOURTH}
        | {p: ("1", "1", "guaranteed", "2026-27", "2026:G") for p in DECLINED})
FIELDS = ("years_left", "guaranteed_years", "last_year_type", "end_season", "seasons")


def _commented(path):
    with open(path, newline="", encoding="utf-8") as fh:
        yield from csv.DictReader(l for l in fh if l.strip()
                                  and not l.lstrip().startswith("#"))


@pytest.fixture(scope="module")
def committed():
    return {r["player"]: r for r in _commented(ROOT / "data" / "contract_years_2026_27.csv")}


@pytest.fixture(scope="module")
def overrides():
    return {r["player"]: r for r in _commented(ROOT / "data" / "contract_years_overrides.csv")}


@pytest.mark.parametrize("player", sorted(WANT))
def test_the_contract_row_is_the_decision(committed, player):
    r = committed[player]
    assert tuple(r[f] for f in FIELDS) == WANT[player], (player, [r[f] for f in FIELDS])


@pytest.mark.parametrize("player", sorted(WANT))
def test_each_decision_is_a_sourced_override(overrides, player):
    """Without the row, the nightly's Basketball Reference rebuild puts the team
    option back (its cell keeps the salary-tm mark after an exercise)."""
    o = overrides[player]
    assert tuple(o[f] for f in FIELDS) == WANT[player], player
    assert TRACKER in o["source"] and "hoopsrumors.com/2026/" in o["source"].split(TRACKER, 1)[1]
    word = "Declined" if player in DECLINED else "Exercised"
    assert f"): {word}'" in o["source"], o["source"][:160]


def test_no_note_still_calls_the_decision_due():
    rows = list(_commented(ROOT / "data" / "master_roster.csv"))
    due = [(r["team"], r["player"]) for r in rows
           if "due 10/31/26" in r["notes"] or "due 10/31/2026" in r["notes"]]
    assert not due, due
    notes = {r["player"]: r["notes"] for r in rows if r["kind"] == "standard"}
    for p in THIRD + FOURTH:
        assert "2027-28 club option exercised, reported" in notes[p], (p, notes[p][-90:])
    for p in DECLINED:
        assert "2027-28 club option declined, reported" in notes[p], (p, notes[p][-120:])
        assert "unrestricted free agent in 2027" in notes[p], p


def test_a_declined_option_no_longer_prices_next_season():
    """The committed Next $ artifact drops the declined options by hand, as its
    builder will at the next nightly; the 20 exercised ones keep their figures
    and read as guaranteed on every request (utils.apply_contract_override_types)."""
    nc = pickle.loads((ROOT / "cache" / "next_contracts_2027_v7_r71.pkl").read_bytes())
    assert "aj johnson" not in nc and "pacome dadiet" not in nc
    assert nc["cooper flagg"]["salary"] > 0 and nc["yves missi"]["salary"] > 0
