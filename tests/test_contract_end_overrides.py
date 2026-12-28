"""Hand-verified contract rows outrank the scrape in the contract-end map too
(2026-12-27).

data/contract_years_overrides.csv already outranked Basketball Reference in the
contract file and in Next $, but the player hub's `contract_end` (scraped from
the same pages) never took it, and disagreed with 22 of its 37 rows.
scripts/build_option_status.py builds the option cache from that map and
utils.classify_fa_status reads the cache FIRST. The Contract Predictor read the
raw map through get_player_contract_info and said a declined option's deal ran
"through 2027-28 (team option)".

Planted rows take their seasons from SEASONS[0], so these tests survive the
season flip (a review found the first version would have failed there).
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


def _y():
    from utils import SEASONS
    return int(SEASONS[0][:4])


def _season(y):
    return f"{y}-{(y + 1) % 100:02d}"


def _plant(tmp_path, rows, raw: bytes | None = None):
    fp = tmp_path / "ov.csv"
    if raw is not None:
        fp.write_bytes(raw)
    else:
        fp.write_text("# planted\n" + HEADER + "".join(r + "\n" for r in rows), encoding="utf-8")
    return fp


def test_a_row_sets_term_and_type_and_keeps_the_maps_team_code(tmp_path):
    from utils import apply_contract_end_overrides
    y = _y()
    ce = {"aj johnson": {"end_season": _season(y + 1), "last_year_type": "team_option",
                         "signing_season": _season(y + 2), "years_remaining": 2,
                         "current_team": "NOP"},
          "egor demin": {"end_season": _season(y + 2), "last_year_type": "team_option",
                         "signing_season": _season(y + 3), "years_remaining": 3,
                         "current_team": "BRK"}}
    fp = _plant(tmp_path, [
        f"NOP,AJ Johnson,1,1,guaranteed,{_season(y)},{y}:G,declined",
        # same term and type: only the team DIALECT differs, which is not a change
        f"BKN,Egor Demin,3,1,team_option,{_season(y + 2)},{y}:G|{y + 1}:T|{y + 2}:T,x",
    ])
    changed = apply_contract_end_overrides(ce, fp)
    assert changed == ["aj johnson"]
    assert ce["aj johnson"] == {"end_season": _season(y), "last_year_type": "guaranteed",
                                "signing_season": _season(y + 1), "years_remaining": 1,
                                "current_team": "NOP"}
    assert ce["egor demin"]["current_team"] == "BRK", "the map's own dialect is kept"
    assert apply_contract_end_overrides(ce, fp) == [], "a second pass changes nothing"


def test_a_new_entry_takes_the_maps_dialect(tmp_path):
    from utils import apply_contract_end_overrides
    y = _y()
    ce = {}
    apply_contract_end_overrides(ce, _plant(tmp_path, [
        f"PHX,Oso Ighodaro,4,4,guaranteed,{_season(y + 3)},{y}:G|{y + 1}:G|{y + 2}:G|{y + 3}:G,x"]))
    assert ce["oso ighodaro"]["current_team"] == "PHO"


def test_the_rows_team_wins_over_a_stale_one(tmp_path):
    from utils import apply_contract_end_overrides
    y = _y()
    ce = {"danny wolf": {"end_season": _season(y + 2), "last_year_type": "team_option",
                         "signing_season": _season(y + 3), "years_remaining": 3,
                         "current_team": "MEM"}}
    changed = apply_contract_end_overrides(ce, _plant(tmp_path, [
        f"BKN,Danny Wolf,3,1,team_option,{_season(y + 2)},{y}:G|{y + 1}:T|{y + 2}:T,x"]))
    assert changed == ["danny wolf"] and ce["danny wolf"]["current_team"] == "BRK"


def test_a_row_for_an_earlier_season_is_skipped(tmp_path):
    """Override rows pin their season, as scripts/build_contract_years.py reads them."""
    from utils import apply_contract_end_overrides
    y = _y()
    ce = {"x y": {"end_season": _season(y), "last_year_type": "guaranteed",
                  "signing_season": _season(y + 1), "years_remaining": 1, "current_team": "UTA"}}
    before = json.dumps(ce, sort_keys=True)
    assert apply_contract_end_overrides(ce, _plant(tmp_path, [
        f"UTA,X Y,3,3,guaranteed,{_season(y + 1)},{y - 1}:G|{y}:G|{y + 1}:G,old"])) == []
    assert json.dumps(ce, sort_keys=True) == before


def test_a_bad_row_or_byte_costs_the_row_not_the_night(tmp_path):
    """build_player_hub is a FATAL nightly step, so the hand-edited file it now
    reads must never raise out of here (review, 2026-12-27)."""
    from utils import apply_contract_end_overrides
    y = _y()
    ce = {}
    assert apply_contract_end_overrides(ce, _plant(tmp_path, [
        f"UTA,Bad Years,1.0,1,guaranteed,{_season(y)},{y}:G,x",
        f"UTA,Bad Season,1,1,guaranteed,{_season(y)},2O26:G,x",
        f"UTA,Good Row,1,1,guaranteed,{_season(y)},{y}:G,x"])) == ["good row"]
    bad = ("# planted\n" + HEADER).encode() + b"UTA,Caf\xe9,1,1,guaranteed,x,2026:G,x\n"
    assert apply_contract_end_overrides({}, _plant(tmp_path, [], raw=bad)) == []


def test_the_committed_hub_is_what_the_builder_makes_of_it():
    """The builder's two steps, overrides then dead money, change nothing in the
    committed map: every hand-verified row is in it, and no team's dead money
    reads as a contract (Rob Dillingham's override ends a deal Charlotte now
    carries as dead money, so he has no entry at all)."""
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    from build_next_contracts import dead_money_contract_rows
    from utils import apply_contract_end_overrides
    ce = json.loads((ROOT / "cache" / "player_hub_pcv_v2.json").read_text(encoding="utf-8"))["contract_end"]
    again = json.loads(json.dumps(ce))
    apply_contract_end_overrides(again)
    for k in dead_money_contract_rows(again):
        again.pop(k, None)
    assert again == ce, sorted(k for k in set(again) | set(ce) if again.get(k) != ce.get(k))
    # not vacuous: a declined option's row is in, and a waived player is out
    assert ce["aj johnson"]["end_season"] == "2026-27"
    assert "rob dillingham" not in ce


def test_the_hub_builder_drops_dead_rows_after_the_overrides():
    """The dead-money rule has the last word: an override that ends a waived
    player's deal must not put him back under contract (Rob Dillingham)."""
    src = (ROOT / "scripts" / "build_player_hub.py").read_text(encoding="utf-8")
    assert (src.index("utils.apply_contract_end_overrides(contract_end)")
            < src.index("_dead_rows = dead_money_contract_rows(contract_end)"))


def test_the_contract_predictor_reads_the_rows_too(monkeypatch):
    """get_player_contract_info is what the Contract Predictor's "Current deal"
    line and the free-agent cross-check read; it lays the row over the scrape,
    on a copy. The scrape is PLANTED: the real one refreshes from Basketball
    Reference in the background once its cache is a day old."""
    import utils
    y = _y()
    raw = {"aj johnson": {"end_season": _season(y + 1), "last_year_type": "team_option",
                          "signing_season": _season(y + 2), "years_remaining": 2,
                          "current_team": "NOP"},
           "stephon castle": {"end_season": _season(y + 1), "last_year_type": "team_option",
                              "signing_season": _season(y + 2), "years_remaining": 2,
                              "current_team": "SAS"}}
    before = json.dumps(raw, sort_keys=True)
    monkeypatch.setattr(utils, "fetch_contract_end_years", lambda *a, **k: raw)
    aj = utils.get_player_contract_info("AJ Johnson")
    assert aj["end_season"] == "2026-27" and aj["last_year_type"] == "guaranteed", aj
    assert utils.get_player_contract_info("Stephon Castle")["last_year_type"] == "guaranteed"
    assert utils.get_player_contract_info("Nobody Here") is None
    assert json.dumps(raw, sort_keys=True) == before, "the cached scrape was mutated"
