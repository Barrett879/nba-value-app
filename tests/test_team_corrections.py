"""data/team_corrections.csv: the hand-set team file, and the board wiring.

WHAT THIS FILE PINS, and why each property earned a test.

Kevin Porter Jr. signed with Orlando on 2026-11-25 and hoopsvalue.com went on
printing "MIL" on his own player page. build_ranked_blended carries a player who
has not played this season on the last season he DID play, a whole row moves
together, and that row names the team he played for THEN. The stats feed cannot
correct it because it has no row for him at all.

data/team_corrections.csv had existed, header-only, since 2026-06-17, read by
four offseason scripts and by nothing on a request path. It is now applied in
build_ranked_blended by utils.apply_team_corrections().

  * KEYED BY normalize(), NEVER NameIndex. NameIndex matches surname-first, so
    NameIndex({"Kevin Porter Jr.": "ORL"}).get("Kevin Porter") answers "ORL" --
    and the 1970s Kevin Porter has nine seasons on disk, 1973-74 CAP through
    1982-83 WSB. A NameIndex-keyed override would put a four-time assists leader
    on the Orlando Magic.
  * GATED TO SEASONS[0]. build_all_seasons_combined calls build_raw once per
    season, so an ungated override would assert on /Legacy and /Search that a
    player spent his whole career on the team he signed with last week.
  * ONLY the Team column moves. The row's score and salary are the season it
    came from, deliberately, and the override must not silently reprice anyone.
  * THE HEADER IS CHECKED BEFORE THE ROWS. A blank line above a comment-headed
    CSV's header empties every field name; every `player` then reads blank and a
    row loop that skips blanks validates nothing while reporting success.
"""
from __future__ import annotations
import csv
import re
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import utils                                                    # noqa: E402
from utils import NameIndex, normalize                          # noqa: E402

CSV_PATH = ROOT / "data" / "team_corrections.csv"
ROSTERED = ("standard", "two_way")


def _rows(path, strict=False):
    """strict=True reads the file the way the FOUR GRANDFATHERED CONSUMERS do.

    They filter comments but NOT blank lines:

        [l for l in _tc.read_text().splitlines() if not l.lstrip().startswith("#")]

    utils.team_corrections() also drops blank lines, so it survives a stray one
    and CANNOT see the bug. Measured: with a blank line above the header, the
    consumer filter yields fieldnames=[] and a first row of {None: [...]}, while
    the loader yields the correct three fields. Any test of the FILE must use
    the strict reader or it is testing the wrong thing.
    """
    text = path.read_text()
    keep = [l for l in text.splitlines()
            if not l.lstrip().startswith("#") and (strict or l.strip())]
    rdr = csv.DictReader(keep)
    return list(rdr.fieldnames or []), list(rdr)


def _master():
    rows = [l for l in (ROOT / "data" / "master_roster.csv").read_text().splitlines()
            if not l.lstrip().startswith("#")]
    return {normalize(r["player"]): r for r in csv.DictReader(rows) if r.get("player")}


def _frame(players_teams, season_col=None):
    df = pd.DataFrame({"Player": [p for p, _ in players_teams],
                       "Team": [t for _, t in players_teams],
                       "salary": [1.0] * len(players_teams),
                       "barrett_score": [1.0] * len(players_teams)})
    if season_col:
        df["score_season"] = season_col
    return df


# ── the file itself ──────────────────────────────────────────────────────────

def test_header_is_exact():
    """Read the way the strictest consumer reads it, which is the only way to
    see the bug: scripts/build_fa_board.py and three others filter comments but
    not blank lines, so a single blank line above the header empties every field
    name for them while utils.team_corrections() carries on fine."""
    fields, _ = _rows(CSV_PATH, strict=True)
    assert fields[:3] == ["player", "team", "note"], (
        f"header reads {fields}, expected player,team,note. If a blank line has "
        f"crept in above the header line, DictReader takes the blank line as the "
        f"header and every field name becomes empty.")


def test_every_row_names_a_rostered_player_on_the_team_master_roster_agrees_with():
    master = _master()
    _, rows = _rows(CSV_PATH)
    bad = []
    for r in rows:
        nm, tm = (r.get("player") or "").strip(), (r.get("team") or "").strip()
        m = master.get(normalize(nm))
        if m is None:
            bad.append(f"{nm}: names nobody in master_roster.csv")
        elif tm not in utils.TEAM_HEX:
            bad.append(f"{nm}: {tm!r} is not one of the 30 team codes")
        elif (m.get("kind") or "").strip() not in ROSTERED:
            bad.append(f"{nm}: master_roster kind is {(m.get('kind') or '').strip()!r}. "
                       f"A free_agent row's team is the RIGHTS HOLDER, not where he "
                       f"plays, so copying one here would put Chris Paul on Toronto.")
        elif (m.get("team") or "").strip() != tm:
            bad.append(f"{nm}: says {tm}, master_roster says {(m.get('team') or '').strip()}")
    assert not bad, "; ".join(bad)


def test_no_row_is_blank_or_half_filled():
    _, rows = _rows(CSV_PATH)
    for r in rows:
        nm, tm = (r.get("player") or "").strip(), (r.get("team") or "").strip()
        assert nm and tm, f"half-filled row: player={nm!r} team={tm!r}"


# ── the loader ───────────────────────────────────────────────────────────────

def test_loader_keys_by_normalize_not_nameindex():
    """The whole reason this file is not behind NameIndex."""
    corr = utils.team_corrections.__wrapped__()
    assert corr, "loader returned nothing; the file should have rows"
    for k in corr:
        assert k == normalize(k), f"key {k!r} is not a normalize() key"
    # the hazard this guards, stated as an executable fact
    assert NameIndex({"Kevin Porter Jr.": "ORL"}).get("Kevin Porter") == "ORL", (
        "NameIndex no longer matches surname-first. If that is a deliberate "
        "change, this file's normalize() keying can be revisited.")
    assert normalize("Kevin Porter") not in corr, (
        "the bare surname form is keyed, which would relabel the 1970s Kevin Porter")


def test_loader_uppercases_and_folds_bbref_codes(tmp_path, monkeypatch):
    f = tmp_path / "data"
    f.mkdir()
    (f / "team_corrections.csv").write_text(
        "# comment\nplayer,team,note\nSome Player,brk,x\nOther Guy,ORL,y\n")
    monkeypatch.setattr(utils, "__file__", str(tmp_path / "utils.py"))
    got = utils.team_corrections.__wrapped__()
    assert got == {"some player": "BKN", "other guy": "ORL"}, got


# ── the application ──────────────────────────────────────────────────────────

def test_apply_rewrites_only_listed_players_and_only_the_team_column(monkeypatch):
    monkeypatch.setattr(utils, "team_corrections", lambda: {"kevin porter jr.": "ORL"})
    df = _frame([("Kevin Porter Jr.", "MIL"), ("Franz Wagner", "ORL"),
                 ("Giannis Antetokounmpo", "MIL")])
    before = df.copy()
    out = utils.apply_team_corrections(df, utils.SEASONS[0])
    assert list(out["Team"]) == ["ORL", "ORL", "MIL"]
    assert len(out) == len(before)
    for col in ("Player", "salary", "barrett_score"):
        assert list(out[col]) == list(before[col]), f"{col} was touched"
    assert list(before["Team"]) == ["MIL", "ORL", "MIL"], "input frame mutated in place"


def test_apply_is_gated_to_the_current_season(monkeypatch):
    monkeypatch.setattr(utils, "team_corrections", lambda: {"kevin porter jr.": "ORL"})
    df = _frame([("Kevin Porter Jr.", "MIL")])
    for season in ("2025-26", "1995-96", "2024-25"):
        out = utils.apply_team_corrections(df.copy(), season)
        assert list(out["Team"]) == ["MIL"], (
            f"{season} was rewritten. build_all_seasons_combined calls build_raw "
            f"once per season, so an ungated override rewrites career history.")


def test_apply_never_touches_the_1970s_kevin_porter(monkeypatch):
    monkeypatch.setattr(utils, "team_corrections", lambda: {"kevin porter jr.": "ORL"})
    df = _frame([("Kevin Porter", "CAP"), ("Kevin Porter Jr.", "MIL")])
    out = utils.apply_team_corrections(df, utils.SEASONS[0])
    assert list(out["Team"]) == ["CAP", "ORL"]


def test_apply_spells_the_team_in_the_frames_own_dialect(monkeypatch):
    """A frame in BBRef codes must not gain a lone NBA code."""
    monkeypatch.setattr(utils, "team_corrections", lambda: {"some player": "BKN"})
    df = _frame([("Some Player", "CHO"), ("Other Guy", "BRK"), ("Third", "PHO")])
    out = utils.apply_team_corrections(df, utils.SEASONS[0])
    assert out.loc[0, "Team"] == "BRK", (
        f"got {out.loc[0, 'Team']!r}; the frame speaks BBRef, so BKN must land as BRK")


def test_apply_is_a_noop_on_an_empty_or_columnless_frame(monkeypatch):
    monkeypatch.setattr(utils, "team_corrections", lambda: {"x": "ORL"})
    assert utils.apply_team_corrections(pd.DataFrame(), utils.SEASONS[0]).empty
    noteam = pd.DataFrame({"Player": ["X"]})
    assert "Team" not in utils.apply_team_corrections(noteam, utils.SEASONS[0]).columns


# ── the wiring ───────────────────────────────────────────────────────────────

def test_build_ranked_blended_applies_the_corrections():
    """Asserted against the source, because CALLING build_ranked_blended in a
    test would run build_raw, and in bare mode a parquet past its TTL falls
    through to _build_raw_live, which REWRITES the committed cache."""
    src = (ROOT / "utils.py").read_text()
    body = src[src.index("def build_ranked_blended("):]
    body = body[:body.index("\ndef ")]
    assert "apply_team_corrections(" in body, (
        "build_ranked_blended no longer applies data/team_corrections.csv, so a "
        "player who changed teams without playing reads the old team on his own "
        "player page. That is the Kevin Porter Jr. bug this file exists for.")


def test_build_ranked_projected_applies_them_to_the_current_season(monkeypatch):
    """Rankings, Team Analysis, Free Agent Class and the Contract Predictor read
    build_ranked_projected, not the blended board. Until 2026-12-03 only the
    blended board applied this file, which was enough while every correction
    was a zero-games player with no row in this frame. Dejounte Murray is a LIVE
    row the stats feed still had on NOP after his trade to PHX.

    Driven through the REAL function with its inputs faked: __wrapped__ skips
    the cache (which would hand back a real board), and build_raw is replaced
    because calling it in a test can rewrite a committed cache."""
    frame = _frame([("Dejounte Murray", "NOP"), ("Zion Williamson", "NOP"),
                    ("Devin Booker", "PHX")])
    monkeypatch.setattr(utils, "build_raw", lambda season, playoffs=False: frame.copy())
    monkeypatch.setattr(utils, "apply_rankings", lambda df: df)
    monkeypatch.setattr(utils, "apply_projections", lambda df: df)
    monkeypatch.setattr(utils, "team_corrections",
                        lambda: {normalize("Dejounte Murray"): "PHX"})
    fn = utils.build_ranked_projected.__wrapped__

    def teams(df):
        return dict(zip(df["Player"], df["Team"]))

    cur = teams(fn(utils.SEASONS[0]))
    assert cur["Dejounte Murray"] == "PHX", cur
    assert cur["Zion Williamson"] == "NOP" and cur["Devin Booker"] == "PHX", cur
    # a playoff frame and any other season are history, and keep the feed's team
    assert teams(fn(utils.SEASONS[0], playoffs=True))["Dejounte Murray"] == "NOP"
    assert teams(fn(utils.SEASONS[1]))["Dejounte Murray"] == "NOP"


def test_no_request_path_file_grows_its_own_reader():
    """Four offseason scripts read this CSV directly and predate the loader.
    Nothing on a request path may join them: that is how three pages came to
    disagree with the board about positions."""
    grandfathered = {
        "scripts/build_fa_board.py", "scripts/export_fa_spreadsheet.py",
        "scripts/build_ensemble_pool.py", "scripts/dump_current_teams.py",
    }
    offenders = []
    for path in list(ROOT.glob("pages/*.py")) + [ROOT / "app.py", ROOT / "serve.py"]:
        if not path.exists():
            continue
        rel = str(path.relative_to(ROOT))
        if rel in grandfathered:
            continue
        if re.search(r'(open|_read_csv|read_text)\([^)]*team_corrections\.csv', path.read_text()):
            offenders.append(rel)
    assert not offenders, (
        f"{offenders} read team_corrections.csv directly; call "
        f"utils.team_corrections() so there stays one vocabulary")
