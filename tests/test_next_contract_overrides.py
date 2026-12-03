"""A hand-verified contract option outranks every scrape, in Next $ too.

WHAT WENT WRONG. data/contract_years_overrides.csv holds contract rows checked
by hand against a cited source, and its header says they OUTRANK every scrape.
scripts/build_contract_years.py honours that, so the Trade Machine's chip was
right. Next $ was not: scripts/build_next_contracts.py let a source that carries
an option type beat the CSV (the CSV is a snapshot that cannot see an option
decided after it was compiled), and Basketball Reference DROPS option marks:
right money, no PO/TO class on the cell. On 2026-12-03 four hand-verified
2027-28 options published on Rankings as plain guaranteed money while the Trade
Machine showed the option: Al Horford PO, Collin Sexton PO, Mo Bamba TO and
Zach Collins TO. The nightly log said so in a section nobody read.

THE RULE, in one place: utils.apply_contract_override_types. The builder
applies it, so the committed artifact is right; utils.fetch_next_year_contracts
applies it, so every Next $ reader (Rankings, Free Agent Class, the hub panel,
classify_fa_status) is right the moment a new override is deployed, even before
the next DATA_REV artifact exists; and scripts/check_contract_years.py compares
what is SERVED against contract_years for every player.

Every test here drives the production function on planted files. None reads
the live roster, so none of them expires when an override row is retired.
"""
from __future__ import annotations

import importlib.util
import os
import pickle
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import utils                                                    # noqa: E402
from utils import normalize                                     # noqa: E402

PY = "/opt/anaconda3/bin/python3"
HEADER = "team,player,years_left,guaranteed_years,last_year_type,end_season,seasons,source\n"


def _overrides(tmp_path, rows, name="contract_years_overrides.csv"):
    p = tmp_path / name
    p.write_text("# planted by a test\n" + HEADER + "".join(rows), encoding="utf-8")
    return p


@pytest.fixture(autouse=True)
def _no_cached_feed():
    """fetch_next_year_contracts and the override reader are st.cache_data. A
    planted feed left in either cache would be served to every later test in
    this process that reads the real one (test_fa_board_membership does)."""
    utils.fetch_next_year_contracts.clear()
    utils._contract_override_types.clear()
    yield
    utils.fetch_next_year_contracts.clear()
    utils._contract_override_types.clear()


# Every year below is DERIVED from SEASONS[0], as the builder derives its own:
# hard-coded, the suite would go red at the next season flip with no defect.
CUR = utils.season_to_espn_year(utils.SEASONS[0])      # the artifact's year: 2027 in 2026-27
NOW = CUR - 1                                          # the season being played
NEXT_LABEL = f"{CUR}-{str(CUR + 1)[-2:]}"              # "2027-28"
NOW_LABEL = f"{NOW}-{str(NOW + 1)[-2:]}"               # "2026-27"


def _row(team, name, kind, now, nxt):
    return f"{team},{name},2,1,{kind},{NEXT_LABEL},{NOW}:{now}|{CUR}:{nxt},test\n"


COLLINS = _row("CHI", "Zach Collins", "team_option", "G", "T")
HORFORD = _row("GSW", "Al Horford", "player_option", "G", "P")
PORTIS = _row("MIL", "Bobby Portis Jr.", "player_option", "G", "P")


# ── the file, read for one season ────────────────────────────────────────────

def test_the_override_file_is_read_for_the_season_asked(tmp_path):
    p = _overrides(tmp_path, [
        COLLINS, HORFORD,
        f"HOU,Isaiah Crawford,4,0,team_option,{CUR + 2}-{str(CUR + 3)[-2:]},"
        f"{NOW}:N|{CUR}:N|{CUR + 1}:N|{CUR + 2}:T,test\n",
        "PHX,Team Only,,,,,,a team-only correction says nothing about money\n",
        f"UTA,Two Way,1,0,two_way,{NOW_LABEL},{NOW}:W,test\n",
    ])
    assert utils.contract_override_types(CUR, p) == {
        "Zach Collins": "team_option", "Al Horford": "player_option",
        "Isaiah Crawford": "guaranteed"}
    now = utils.contract_override_types(NOW, p)
    assert now["Zach Collins"] == "guaranteed"
    assert "Two Way" not in now and "Team Only" not in now
    assert utils.contract_override_types(CUR + 2, p) == {"Isaiah Crawford": "team_option"}


def test_a_missing_override_file_is_no_overrides(tmp_path):
    assert utils.contract_override_types(CUR, tmp_path / "absent.csv") == {}


def test_one_bad_byte_costs_the_types_never_the_page(tmp_path):
    """The file is hand-edited and now read on the REQUEST PATH (Rankings, Free
    Agent Class and the homepage read Next $ at module level). One cp1252 byte
    from a spreadsheet round-trip must not raise."""
    p = tmp_path / "contract_years_overrides.csv"
    p.write_bytes(("# planted\n" + HEADER).encode() + COLLINS.encode()
                  + b"GSW,Al Horford,2,1,player_option,x,y,Barrett\x92s note\n")
    assert utils.contract_override_types(CUR, p) == {}
    feed = {"zach collins": {"salary": 8_707_317.0, "type": "guaranteed"}}
    assert utils.apply_contract_override_types(feed, CUR, p) is feed


def test_the_marker_vocabulary_has_one_copy():
    """The builder and the request path must read a marker the same way, and
    the builder's season must be the one these tests derive."""
    spec = importlib.util.spec_from_file_location(
        "bnc_vocab", ROOT / "scripts" / "build_next_contracts.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.TYPE_OF is utils.CONTRACT_MARK_TYPE
    assert mod.MARK == str(CUR), (mod.MARK, CUR)


# ── the rule, applied to a feed ──────────────────────────────────────────────

def test_an_override_corrects_a_priced_record_and_nothing_else(tmp_path):
    p = _overrides(tmp_path, [COLLINS, HORFORD, PORTIS])
    portis = {"salary": 15_597_074.0, "type": "guaranteed"}
    feed = {
        "zach collins": {"salary": 8_707_317.0, "type": "guaranteed"},
        # a board-spelling alias is a second KEY onto the same record
        "bobby portis": portis, "bobby portis jr.": portis,
        # an RFA cap hold is not money; an override cannot invent a figure
        "al horford": {"salary": 0.0, "type": "rfa"},
        "jalen green": {"salary": 36_000_000.0, "type": "player_option"},
    }
    snapshot = pickle.dumps(feed)
    out = utils.apply_contract_override_types(feed, CUR, p)
    assert out["zach collins"] == {"salary": 8_707_317.0, "type": "team_option"}
    assert out["bobby portis"]["type"] == out["bobby portis jr."]["type"] == "player_option"
    assert out["al horford"] == {"salary": 0.0, "type": "rfa"}
    assert out["jalen green"] is feed["jalen green"]
    assert pickle.dumps(feed) == snapshot, (
        "the input was mutated, and the request path hands out a cached object")
    assert utils.apply_contract_override_types(out, CUR, p) is out, (
        "nothing left to change should cost nothing")


def test_last_seasons_artifact_is_history_and_is_left_alone(tmp_path):
    """The second review's case. An override row describes the deal a player is
    on NOW. Laid over LAST season's artifact (Rankings lets a reader pick
    2025-26), its flag for the season being played met the OLD deal's figure:
    Al Horford's 2025-26 Next $ held his old $5,969,250 player option, and the
    new deal's guaranteed first year turned it into plain money."""
    p = _overrides(tmp_path, [HORFORD])
    old = {"al horford": {"salary": 5_969_250.0, "type": "player_option"}}
    assert utils.apply_contract_override_types(old, NOW, p) is old
    assert utils.fmt_next_contract("Al Horford",
                                   utils.apply_contract_override_types(old, NOW, p)) == "$6.0M PO"


# ── production's reader ──────────────────────────────────────────────────────

def test_the_served_feed_carries_the_override(tmp_path, monkeypatch):
    """Through utils.fetch_next_year_contracts, the one function every Next $
    reader calls, on a planted artifact in a planted cache directory."""
    p = _overrides(tmp_path, [COLLINS])
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(utils, "CACHE_DIR", cache)
    monkeypatch.setattr(utils, "CONTRACT_OVERRIDES", p)
    calls = []
    monkeypatch.setattr(utils, "_refresh_in_background",
                        lambda *a, **k: calls.append(a))   # never the network
    raw = {"zach collins": {"salary": 8_707_317.0, "type": "guaranteed"},
           "jalen green": {"salary": 36_000_000.0, "type": "player_option"}}
    art = cache / f"next_contracts_{CUR}_v7_{utils.DATA_REV}.pkl"
    utils._pkl_save(art, raw)
    served = utils.fetch_next_year_contracts(CUR, cache_v=7)
    assert served["zach collins"]["type"] == "team_option"
    assert utils.fmt_next_contract("Zach Collins", served) == "$8.7M TO"
    assert utils.fmt_next_contract("Jalen Green", served) == "$36.0M PO"
    assert utils._pkl_load(art)["zach collins"]["type"] == "guaranteed", (
        "reading must never rewrite the artifact")
    # the stale-but-present path is served through the same rule
    old = time.time() - 3 * 86400
    os.utime(art, (old, old))
    utils.fetch_next_year_contracts.clear()    # or the first answer comes back
    stale = utils.fetch_next_year_contracts(CUR, cache_v=7)
    assert stale["zach collins"]["type"] == "team_option"
    assert calls, "the stale path no longer schedules its refresh"


# ── the builder, end to end and offline ─────────────────────────────────────

def _bnc():
    spec = importlib.util.spec_from_file_location(
        "bnc_under_test", ROOT / "scripts" / "build_next_contracts.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_builder_writes_the_override_over_the_source(tmp_path, monkeypatch, capsys):
    """main() with the scrape faked and every path planted. Collins: the source
    says guaranteed, a hand-verified row says team option, the override wins.
    Exercised Option: the CSV snapshot says team option and the source says
    guaranteed, with NO override, so the source still wins. That is the rule
    the source precedence exists for: the CSV cannot see an option exercised
    after it was compiled."""
    bnc = _bnc()
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(utils, "CACHE_DIR", cache)
    monkeypatch.setattr(utils, "CONTRACT_OVERRIDES", _overrides(tmp_path, [COLLINS]))
    csv_path = tmp_path / "contract_years.csv"
    csv_path.write_text(
        "team,player,years_left,guaranteed_years,last_year_type,end_season,seasons,spotrac_player\n"
        f"CHI,Zach Collins,2,1,team_option,{NEXT_LABEL},{NOW}:G|{CUR}:T,Zach Collins\n"
        f"DET,Exercised Option,2,1,team_option,{NEXT_LABEL},{NOW}:G|{CUR}:T,Exercised Option\n",
        encoding="utf-8")
    monkeypatch.setattr(bnc, "CSV", csv_path)
    monkeypatch.setattr(bnc, "SUP", tmp_path / "no_supplement.csv")
    league = {"zach collins": ("active", "CHI", "Zach Collins", 8_707_317.0, None),
              "exercised option": ("active", "DET", "Exercised Option", 9_000_000.0, None)}
    src_types = {"zach collins": "guaranteed", "exercised option": "guaranteed"}
    for i in range(205):                       # the builder refuses under 200
        k = f"filler player {i:03d}"
        league[k] = ("active", "ATL", f"Filler Player {i:03d}", 2_000_000.0, None)
    monkeypatch.setattr(bnc, "scrape_league",
                        lambda: (league, src_types, "planted source", 0))
    assert bnc.main(write=True) == 0, capsys.readouterr().out[-2000:]
    out = capsys.readouterr().out
    built = utils._pkl_load(cache / f"next_contracts_{CUR}_v7_{utils.DATA_REV}.pkl")
    assert built["zach collins"]["type"] == "team_option", built["zach collins"]
    assert built["exercised option"]["type"] == "guaranteed", built["exercised option"]
    assert "HAND-VERIFIED" in out and "Zach Collins" in out, out[-2500:]


# ── the check that keeps the two artifacts honest ────────────────────────────

CY_HEADER = ("team,player,years_left,guaranteed_years,last_year_type,"
             "end_season,seasons,spotrac_player\n")


def _check(tmp_path, cy_rows, feed, ov_rows):
    cy = tmp_path / "contract_years.csv"
    cy.write_text(CY_HEADER + "".join(cy_rows), encoding="utf-8")
    fp = tmp_path / "feed.pkl"
    fp.write_bytes(pickle.dumps(feed))
    ov = _overrides(tmp_path, ov_rows, name="ov.csv")
    return subprocess.run(
        [PY, "-I", str(ROOT / "scripts" / "check_contract_years.py"), utils.SEASONS[0],
         f"--csv={cy}", f"--feed={fp}", f"--overrides={ov}"],
        cwd=ROOT, capture_output=True, text=True)


def _cy(team, name, kind, nxt):
    return f"{team},{name},2,1,{kind},{NEXT_LABEL},{NOW}:G|{CUR}:{nxt},{name}\n"


ROWS = [_cy("CHI", "Zach Collins", "team_option", "T"),
        _cy("XXX", "Big Option", "player_option", "P")]


def test_the_check_reads_the_served_feed_not_the_raw_one(tmp_path):
    """The raw artifact still says guaranteed for Collins (it predates the
    override row); what production SERVES says team option, which agrees."""
    r = _check(tmp_path, ROWS,
               {"zach collins": {"salary": 8_707_317.0, "type": "guaranteed"},
                "big option": {"salary": 30_000_000.0, "type": "player_option"}},
               [COLLINS])
    assert r.returncode == 0, r.stdout[-2000:]


def test_the_check_fails_a_big_option_published_as_guaranteed(tmp_path):
    r = _check(tmp_path, ROWS,
               {"zach collins": {"salary": 8_707_317.0, "type": "team_option"},
                "big option": {"salary": 30_000_000.0, "type": "guaranteed"}},
               [])
    assert r.returncode == 1, r.stdout[-2000:]
    assert "Big Option" in r.stdout, r.stdout[-1500:]


def test_many_small_type_disagreements_hit_the_ceiling(tmp_path):
    rows, feed = [], {}
    for i in range(10):
        nm = f"Small Option {i}"
        rows.append(_cy("XXX", nm, "team_option", "T"))
        feed[normalize(nm)] = {"salary": 2_000_000.0, "type": "guaranteed"}
    r = _check(tmp_path, rows, feed, [])
    assert r.returncode == 1, r.stdout[-2000:]
    assert "ceiling" in r.stdout, r.stdout[-1500:]
