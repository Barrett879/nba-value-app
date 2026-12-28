"""Hand-verified contract rows outrank the scrape in the player hub's contract-end
map too (2026-12-27).

data/contract_years_overrides.csv already outranked Basketball Reference in the
contract file and in Next $, but the hub's `contract_end` (scraped from the same
pages) never took it, and disagreed with 22 of its 37 rows. That map is what
scripts/build_option_status.py builds the option cache from, and
utils.classify_fa_status reads that cache FIRST: the 2027-28 rookie options
exercised in October still read as team options there, and AJ Johnson and
Pacome Dadiet, whose options were declined, could never reach the 2027 board as
free agents.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _commented(path):
    with open(path, newline="", encoding="utf-8") as fh:
        yield from csv.DictReader(l for l in fh if l.strip()
                                  and not l.lstrip().startswith("#"))


HEADER = "team,player,years_left,guaranteed_years,last_year_type,end_season,seasons,source\n"


def _plant(tmp_path, rows):
    fp = tmp_path / "ov.csv"
    fp.write_text("# planted\n" + HEADER + "".join(r + "\n" for r in rows), encoding="utf-8")
    return fp


def test_a_row_sets_term_and_type_and_keeps_the_maps_team_code(tmp_path):
    from utils import apply_contract_end_overrides
    ce = {"aj johnson": {"end_season": "2027-28", "last_year_type": "team_option",
                         "signing_season": "2028-29", "years_remaining": 2,
                         "current_team": "NOP"},
          "egor demin": {"end_season": "2028-29", "last_year_type": "team_option",
                         "signing_season": "2029-30", "years_remaining": 3,
                         "current_team": "BRK"}}
    fp = _plant(tmp_path, [
        "NOP,AJ Johnson,1,1,guaranteed,2026-27,2026:G,declined",
        # same term and type: only the team DIALECT differs, which is not a change
        "BKN,Egor Demin,3,1,team_option,2028-29,2026:G|2027:T|2028:T,x",
    ])
    changed = apply_contract_end_overrides(ce, fp)
    assert changed == ["aj johnson"]
    assert ce["aj johnson"] == {"end_season": "2026-27", "last_year_type": "guaranteed",
                                "signing_season": "2027-28", "years_remaining": 1,
                                "current_team": "NOP"}
    assert ce["egor demin"]["current_team"] == "BRK", "the map's own dialect is kept"
    assert apply_contract_end_overrides(ce, fp) == [], "a second pass changes nothing"


def test_a_new_entry_takes_the_maps_dialect(tmp_path):
    from utils import apply_contract_end_overrides
    ce = {}
    apply_contract_end_overrides(ce, _plant(tmp_path, [
        "PHX,Oso Ighodaro,4,4,guaranteed,2029-30,2026:G|2027:G|2028:G|2029:G,x"]))
    assert ce["oso ighodaro"]["current_team"] == "PHO"


def test_the_rows_team_wins_over_a_stale_one(tmp_path):
    """The map can hold the team a contract was scraped under; the hand-verified
    row's team wins, in the map's dialect."""
    from utils import apply_contract_end_overrides
    ce = {"danny wolf": {"end_season": "2028-29", "last_year_type": "team_option",
                         "signing_season": "2029-30", "years_remaining": 3,
                         "current_team": "MEM"}}
    changed = apply_contract_end_overrides(ce, _plant(tmp_path, [
        "BKN,Danny Wolf,3,1,team_option,2028-29,2026:G|2027:T|2028:T,x"]))
    assert changed == ["danny wolf"] and ce["danny wolf"]["current_team"] == "BRK"


def test_a_row_for_an_earlier_season_is_skipped(tmp_path):
    """Override rows pin their season, as scripts/build_contract_years.py
    reads them: a 2025-26 row says nothing about the 2026-27 map."""
    from utils import apply_contract_end_overrides
    ce = {"x y": {"end_season": "2026-27", "last_year_type": "guaranteed",
                  "signing_season": "2027-28", "years_remaining": 1, "current_team": "UTA"}}
    before = json.dumps(ce, sort_keys=True)
    assert apply_contract_end_overrides(ce, _plant(tmp_path, [
        "UTA,X Y,3,3,guaranteed,2027-28,2025:G|2026:G|2027:G,old"])) == []
    assert json.dumps(ce, sort_keys=True) == before


def test_the_committed_hub_agrees_with_every_override_row():
    from utils import SEASONS, normalize
    ce = json.loads((ROOT / "cache" / "player_hub_pcv_v2.json").read_text(encoding="utf-8"))["contract_end"]
    start = SEASONS[0][:4]
    bad = []
    for r in _commented(ROOT / "data" / "contract_years_overrides.csv"):
        if not (r.get("player") or "").strip() or not (r.get("seasons") or "").startswith(start + ":"):
            continue
        e = ce.get(normalize(r["player"])) or {}
        want = (r["end_season"], r["last_year_type"], int(r["years_left"]))
        have = (e.get("end_season"), e.get("last_year_type"), e.get("years_remaining"))
        if want != have:
            bad.append((r["player"], have, want))
    assert not bad, bad


def test_the_hub_builder_applies_the_overrides_after_the_dead_rows():
    src = (ROOT / "scripts" / "build_player_hub.py").read_text(encoding="utf-8")
    dead = src.index("_dead_rows = dead_money_contract_rows(contract_end)")
    ov = src.index("utils.apply_contract_end_overrides(contract_end)")
    assert dead < ov


def test_the_option_cache_holds_none_of_the_decided_2024_options():
    opts = json.loads((ROOT / "cache" / "option_status_2027.json").read_text(encoding="utf-8"))["options"]
    for n in ("aj johnson", "pacome dadiet", "baylor scheierman", "reed sheppard", "zach edey",
              "yves missi", "stephon castle", "ja'kobe walter"):
        assert n not in opts, n
    assert opts.get("al horford", {}).get("type") == "player_option", "an override option reaches it"
