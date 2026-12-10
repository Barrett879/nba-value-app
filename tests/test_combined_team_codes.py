"""Combined-season team codes (TOT, 2TM, 3TM, 4TM) are not teams.

2026-12-10: Legacy's Team Legacy tab opened on "2TM". The pooled seasons keep a
traded player's COMBINED row (the BBRef scraper prefers it), so 2TM / 3TM / 4TM
sit in the Team column, and sorted they come before ATL. The tab's default view
was the top seasons of players traded mid-year, titled "2TM · All-Time Top 4"
as if that were a franchise.

utils.COMBINED_TEAM_RE is now the one pattern for the scraper and for
utils.franchise_codes, which the Team Legacy picker calls.
"""
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import utils  # noqa: E402


@pytest.mark.parametrize("code,combined", [
    ("TOT", True), ("2TM", True), ("3TM", True), ("4TM", True),
    ("ATL", False), ("BKN", False), ("NJN", False), ("SEA", False), ("TOR", False),
    ("", False), (None, False), ("12TM", False), ("2TMX", False), ("tot", False),
])
def test_a_combined_tag_is_told_apart_from_a_team(code, combined):
    assert utils.is_combined_team_code(code) is combined


def test_franchise_codes_drops_tags_and_blanks_and_sorts():
    teams = pd.Series(["LAL", "2TM", "BOS", None, "3TM", "LAL", "TOT", " ", "ATL"])
    assert utils.franchise_codes(teams) == ["ATL", "BOS", "LAL"]


def test_the_team_legacy_picker_opens_on_a_franchise():
    # the pooled file Legacy reads (DEFAULT_MIN_THRESHOLD, regular season)
    p = utils.all_seasons_path(utils.DEFAULT_MIN_THRESHOLD)
    if not p.exists():
        pytest.skip(f"{p.name} not on disk")
    teams = pd.read_parquet(p, columns=["Team"])["Team"]
    assert teams.astype(str).map(utils.is_combined_team_code).any(), \
        "the control: the pooled seasons carry combined tags"
    codes = utils.franchise_codes(teams)
    assert codes and not any(utils.is_combined_team_code(c) for c in codes)
    assert codes[0] == "ATL"


def test_the_scraper_and_the_picker_share_one_pattern():
    src = (ROOT / "utils.py").read_text(encoding="utf-8")
    assert src.count('r"^(TOT|\\dTM)$"') == 1                    # defined once
    assert ".str.match(COMBINED_TEAM_RE, na=False)" in src         # the scraper
    leg = (ROOT / "pages" / "Legacy.py").read_text(encoding="utf-8")
    assert 'teams_list = franchise_codes(all_df["Team"])' in leg   # the picker
