"""Shared logic + UI helpers for the HoopsValue Streamlit app.

╔══════════════════════════════════════════════════════════════════════════╗
║  TABLE OF CONTENTS                                                       ║
║                                                                          ║
║  1.  Configuration constants                                             ║
║      - CACHE_DIR, SEASONS, DEFAULT_MIN_THRESHOLD                         ║
║      - SALARY_CAP_M, cap_dollars()                                       ║
║      - Contract calibration: AGE / POSITION multipliers, thresholds      ║
║      - age_bucket()                                                      ║
║      - LEAGUE_PACE, pace_factor()                                        ║
║      - SALARY_SUPPLEMENT, HISTORICAL_SALARY_ESTIMATES (pre-1990, last)   ║
║      - SEASON_GAMES_LOOKUP                                               ║
║      - FORMULA_VERSION + PLAYOFF_VERSION (cache invalidation)            ║
║      - Logger                                                            ║
║                                                                          ║
║  2.  CSS + nav rendering                                                 ║
║      - COMMON_CSS                                                        ║
║      - _HIDE_BADGE_SCRIPT, render_page_chrome()                          ║
║      - render_nav(), render_playoff_toggle()                             ║
║      - render_barrett_score_explainer()                                  ║
║                                                                          ║
║  3.  Text + name normalization                                           ║
║      - normalize(), season_to_espn_year()                                ║
║                                                                          ║
║  4.  Scoring formula                                                     ║
║      - base_score(), availability_multiplier()                           ║
║                                                                          ║
║  5.  Formatting helpers                                                  ║
║      - _fmt_salary(), fmt_next_contract()                                ║
║      - color_rank_diff(), color_value_diff(), color_next_contract()      ║
║      - style_rookie_salary()                                             ║
║                                                                          ║
║  6.  Disk cache helpers                                                  ║
║      - _dc_path(), _dc_fresh(), _pkl_load(), _pkl_save()                 ║
║                                                                          ║
║  7.  Data sources (network scrapers)                                     ║
║      - NBA Stats API: fetch_league_stats(), fetch_dlebron(), …           ║
║      - BBRef: fetch_bref_player_stats(), fetch_bref_salaries(),          ║
║        fetch_playoff_rounds(), fetch_player_positions_detailed()         ║
║      - Spotrac/HoopsHype: fetch_next_year_contracts(),                   ║
║        fetch_hoopshype_salaries(), fetch_rookie_scale_players()          ║
║      - ESPN: fetch_bref_positions() (legacy coarse positions)            ║
║                                                                          ║
║  8.  Ranking pipeline                                                    ║
║      - build_raw(), raw per-season stats + Barrett Score                ║
║      - apply_rankings(), apply_projections()                             ║
║      - build_ranked_projected(), entry point used by every page         ║
║      - warm_all_seasons(), _bootstrap_warm()                             ║
║      - build_all_seasons_combined() (Legacy page)                        ║
║                                                                          ║
║  9.  Career / player lookup                                              ║
║      - get_all_player_names(), get_player_id_map()                       ║
║      - fetch_player_full_career(), fetch_career_trend()                  ║
║      - fetch_season_component_distribution()                             ║
║      - fetch_player_career_all_seasons(),                                ║
║        fetch_player_career_with_rank()                                   ║
║                                                                          ║
║  10. Splits + monthly                                                    ║
║      - fetch_player_season_splits(), fetch_monthly_scores()              ║
║      - build_splits_data(), load_splits_from_disk()                      ║
║                                                                          ║
║  11. Trades (page disabled but logic preserved)                          ║
║      - trade_side_summary(), HISTORICAL_TRADES                           ║
║                                                                          ║
║  12. Draft                                                               ║
║      - fetch_draft_classes()                                             ║
║                                                                          ║
║  CACHE STRATEGY                                                          ║
║                                                                          ║
║  Three layers of caching, in order from fastest to slowest:              ║
║                                                                          ║
║  a. @st.cache_data, in-memory per Streamlit session. Keyed by all       ║
║     function arguments. Use TTL for data that ages (current-season       ║
║     stats: 1h; historical: 24h+; truly static: no TTL).                  ║
║                                                                          ║
║  b. Disk cache (CACHE_DIR/*.{parquet,pkl}), survives process restart.   ║
║     Filenames carry a version suffix to invalidate on schema changes.    ║
║     Conventions:                                                         ║
║       raw_<season>_<FORMULA_VERSION>.parquet, main ranking output   ║
║       raw_<season>_playoff_<PLAYOFF_VERSION>_<FORMULA_VERSION>.parquet   ║
║       splits_<season>_<FORMULA_VERSION>.pkl                              ║
║       bref_positions_<year>_v<cache_v>.pkl, per-scraper cache_v   ║
║       positions_detailed_<year>_v<cache_v>.pkl                           ║
║       bref_salaries_<season>.pkl                                         ║
║                                                                          ║
║     Bump FORMULA_VERSION when base_score() weights change so stale       ║
║     ranks don't poison fresh ones. Bump per-scraper cache_v when         ║
║     that scraper's parser changes.                                       ║
║                                                                          ║
║  c. Network fetch (slow, last resort). Always behind @st.cache_data,     ║
║     always wrapped in try/except + logger.warning so failures surface.   ║
╚══════════════════════════════════════════════════════════════════════════╝
"""
import collections
import hashlib
import html
import csv
import datetime as _dt
import json
import logging
import math
import re
import time
import io
import os
import pickle
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from functools import lru_cache
import unicodedata
from pathlib import Path
import requests
import numpy as np
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from bs4 import BeautifulSoup


# ── Lazy nba_api modules ──────────────────────────────────────────────────────
# Importing nba_api.stats.endpoints costs ~1s locally (~3-4s on Render's
# half-CPU box) because the package __init__ pulls in EVERY endpoint module.
# Warm-parquet page loads never touch the API, so defer the import to first
# live use. The proxy swaps itself for the real module after that first touch,
# so steady-state access is native speed. (plotly.express was also imported
# here and never used: it dragged xarray in on every cold start, now gone.)
class _LazyModule:
    def __init__(self, path: str, alias: str):
        self._path, self._alias = path, alias

    def __getattr__(self, attr):
        import importlib
        mod = importlib.import_module(self._path)
        globals()[self._alias] = mod
        return getattr(mod, attr)


leaguedashplayerstats = _LazyModule("nba_api.stats.endpoints.leaguedashplayerstats", "leaguedashplayerstats")
playercareerstats     = _LazyModule("nba_api.stats.endpoints.playercareerstats", "playercareerstats")
playerindex           = _LazyModule("nba_api.stats.endpoints.playerindex", "playerindex")
nba_players_static    = _LazyModule("nba_api.stats.static.players", "nba_players_static")
nba_teams_static      = _LazyModule("nba_api.stats.static.teams", "nba_teams_static")


# ── Logging ──────────────────────────────────────────────────────────────────
# Centralized logger so cache misses, scrape failures, and parse errors don't
# silently disappear. View logs in `render logs` for the live app or in your
# terminal locally. Set HOOPSVALUE_LOG=DEBUG for verbose output.
logger = logging.getLogger("hoopsvalue")
if not logger.handlers:
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("[hoopsvalue] %(levelname)s %(message)s"))
    logger.addHandler(_h)
    logger.setLevel(os.environ.get("HOOPSVALUE_LOG", "WARNING").upper())

# CACHE_DIR — use Render's persistent disk if mounted, otherwise local fallback.
# On Render: attach a disk, set mount path to /data, size 1 GB.
# Locally or on ephemeral deploys: falls back to repo-root /cache (wiped on restart).
_RENDER_DISK = Path("/data/cache")
CACHE_DIR = _RENDER_DISK if _RENDER_DISK.parent.exists() else Path(__file__).parent / "cache"


def _on_render() -> bool:
    """True on the host whose cache is Render's disk, which cannot reach
    stats.nba.com. Each reader of that site asks this before its first request
    and, here, answers at once what it answers after its retries fail, so no
    visitor waits out timeouts for a frame that cannot come:
    _league_stats_live (fetch_league_stats, and the team totals with it),
    fetch_advanced_stats, fetch_monthly_scores and _player_season_splits_raw.
    Their retry loops cost 52 s, up to about 3 min, 48 s and 48 s, on request
    paths, once per hour's memo miss (review, 2026-12-23; Barrett: "fix all of
    those", 2026-12-24). fetch_rookie_scale_players too: its derive waited out
    a 15 s timeout for every season with no committed set (all but the two
    newest), once per season and day (second review, 2026-12-24)."""
    return CACHE_DIR == _RENDER_DISK


def _seed_disk_cache_from_repo() -> None:
    """Copy the cache committed in the repo (./cache, shipped in the deploy image)
    into the persistent disk for any files the disk doesn't already have.

    On Render CACHE_DIR is /data/cache; a fresh/empty disk would otherwise force
    the app to cold-fetch the entire NBA API on first load. Seeding it from the
    committed snapshot means it serves from local disk instead, seconds, not
    minutes. Gap-fill only (never clobbers fresher data the disk accumulated),
    runs once per process at import, and can never break the app: any failure
    just logs and the normal network fallback still works.
    """
    import shutil
    repo_cache = Path(__file__).parent / "cache"
    if CACHE_DIR == repo_cache or not repo_cache.is_dir():
        return  # local/dev already reads the repo cache directly — nothing to seed
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        have = set(os.listdir(CACHE_DIR))
        copied = 0
        for src in repo_cache.iterdir():
            if src.is_file() and src.name not in have:
                shutil.copy2(src, CACHE_DIR / src.name)
                copied += 1
        if copied:
            logger.info("seeded %d cache files from repo -> %s", copied, CACHE_DIR)
    except Exception as e:  # noqa: BLE001 — seeding is best-effort, never fatal
        logger.warning("disk-cache seed skipped: %s", e)


_seed_disk_cache_from_repo()

SEASONS = [
    # 2026-27 became the scored season on 2026-10-21, the morning after opening
    # night. Prepending it is the whole rollover: _HUB_SEASON, _NEXT_SEASON,
    # _FA_YEAR, which caches count as immutable and which cap prices a max
    # contract are all derived from SEASONS[0]. See docs/season_rollover.md.
    "2026-27",
    "2025-26", "2024-25", "2023-24", "2022-23", "2021-22", "2020-21", "2019-20",
    "2018-19", "2017-18", "2016-17", "2015-16", "2014-15", "2013-14", "2012-13",
    "2011-12", "2010-11", "2009-10", "2008-09", "2007-08", "2006-07",
    # ─── Pre-2006 era (no D-LEBRON; defensive rating falls back to 0) ───────
    "2005-06", "2004-05", "2003-04", "2002-03", "2001-02", "2000-01", "1999-00",
    # ─── Jordan-era Bulls + lockout (salary data scraped from BBRef teams) ──
    "1998-99", "1997-98", "1996-97",
    # ─── Pre-1996 era (BBRef per-game stats fallback; salaries from BBRef) ─
    # NBA Stats API returns nothing here — fetch_bref_player_stats provides
    # the per-game stats. D-LEBRON unavailable (set to 0). Salaries via BBRef
    # team pages. Covers Jordan's full Bulls run, all of Magic/Bird,
    # late Kareem, Dr. J, Moses Malone, prime Hakeem.
    "1995-96", "1994-95", "1993-94", "1992-93", "1991-92", "1990-91",
    "1989-90", "1988-89", "1987-88", "1986-87", "1985-86", "1984-85",
    # ─── 1970s / early-80s era (full counting stats: BLK, STL, TOV, OREB,
    # DREB all start 1973-74 — earlier seasons would need a different
    # formula). Salaries: Basketball-Reference's team pages hold two a season
    # from 1979-80 and none before; most of every season from 1984-85 but
    # 1986-87 and 1989-90, which no public source lists. Every other player
    # keeps his row at salary 0, unknown, and shows a dash
    # (keeps_unpriced_players, salary_coverage_note).
    # Covers: rookie Magic / Bird, Dr. J's full prime, Kareem at his peak,
    # Wilt's last year, Walt Frazier, Rick Barry, prime Moses Malone.
    # Playoff bracket sizes varied (8-12 teams) until 1983-84's 16-team
    # standard — round-credit math still works, just with fewer R1 teams.
    "1983-84", "1982-83", "1981-82", "1980-81", "1979-80",
    "1978-79", "1977-78", "1976-77", "1975-76", "1974-75", "1973-74",
]
DEFAULT_MIN_THRESHOLD = 500

# ── Salary cap by season ($M) ──────────────────────────────────────────────────
# NBA / Spotrac historical cap. Pre-1984 had no cap. Single source of truth
# for the analyzer scripts (analyze_accuracy.py, optimize_weights.py, etc.)
# and the Contract Predictor page. Update one place, every script picks it up.
SALARY_CAP_M = {
    "1984-85":   3.6,  "1985-86":   4.2,  "1986-87":   4.9,  "1987-88":   6.2,
    "1988-89":   7.2,  "1989-90":   9.8,  "1990-91":  11.9,  "1991-92":  12.5,
    "1992-93":  14.0,  "1993-94":  15.2,  "1994-95":  15.9,  "1995-96":  23.0,
    "1996-97":  24.4,  "1997-98":  26.9,  "1998-99":  30.0,  "1999-00":  34.0,
    "2000-01":  35.5,  "2001-02":  42.5,  "2002-03":  40.3,  "2003-04":  43.8,
    "2004-05":  43.9,  "2005-06":  49.5,  "2006-07":  53.1,  "2007-08":  55.6,
    "2008-09":  58.7,  "2009-10":  57.7,  "2010-11":  58.0,  "2011-12":  58.0,
    "2012-13":  58.0,  "2013-14":  58.7,  "2014-15":  63.1,  "2015-16":  70.0,
    "2016-17":  94.1,  "2017-18":  99.1,  "2018-19": 101.9,  "2019-20": 109.1,
    "2020-21": 109.1,  "2021-22": 112.4,  "2022-23": 123.7,  "2023-24": 136.0,
    "2024-25": 140.6,  "2025-26": 154.6,
    # 2026-27 is the season a new contract signed "today" would start —
    # NBA projection $165M (Shams/ESPN, ~$10M rise). Used to price the
    # Contract Predictor's output in next-season dollars.
    "2026-27": 165.0,
    # $176M, the league's September 2026 memo to teams (up from an earlier
    # $174M), a 6.7% rise on $164.96M, with a $213M tax line. NOT final until
    # June 2027. Present so the season rollover cannot silently misprice a
    # projected contract: the Contract Predictor and the FA board price every
    # deal against CONTRACT_SEASON, the season AFTER the one being played, and
    # all of them read this table through a .get() with a stale default. Once
    # SEASONS[0] becomes 2026-27 that key is "2027-28", so without this row
    # every projected deal would quietly be priced at THIS season's cap. Do not
    # assume 10% a year, which is what the 2025-26 jump was; growth has
    # slowed.
    "2027-28": 176.0,
}


def cap_dollars(season: str, fallback_M: float = 154.6) -> float:
    """Salary cap in actual dollars (not millions) for a season.
    Falls back to current-season cap if unknown (pre-1984)."""
    return SALARY_CAP_M.get(season, fallback_M) * 1_000_000


# ── Contract Predictor calibration constants ──────────────────────────────────
# Age multipliers — fit on 2014-22 real new contracts. A 33-year-old with the
# same Score as a 27-year-old signs for about 28% less.
CONTRACT_AGE_MULTIPLIERS = {
    "≤22":   0.890,
    "23-25": 0.971,
    "26-28": 1.000,
    "29-31": 1.000,
    "32-34": 0.723,
    "35+":   0.574,
}

# Position multipliers — Centers are systematically overprojected by the
# box-score-heavy Barrett Score (rebounds aren't paid like points).
CONTRACT_POSITION_MULTIPLIERS = {
    "Guard":   0.971,
    "Forward": 0.949,
    "Center":  0.810,
    "Unknown": 0.960,
}

# Out-of-sample median |error| on the new-contract test set is 1.8% of cap.
# Confidence band = ~2× median ≈ 3.6% of cap.
CONFIDENCE_BAND_PCT_OF_CAP = 0.036

# Filter thresholds — single source of truth across the analyzer scripts and
# the Contract Predictor page.
HEALTHY_SEASON_GP   = 40    # min GP for a season to count as "healthy"
NEW_CONTRACT_PCT    = 0.25  # ≥25% YoY salary change = "new deal" proxy
SUPERMAX_CAP_PCT    = 0.28  # base ≥ this fraction of cap → suppress pos mult
TOP_N_DIRECTIONAL   = 20    # top-N underpaid/overpaid calls per season

# Conference / division map. Lived privately in pages/Rosters.py until the Trade
# Machine's team menu needed the same split; one copy so the two can never drift.
NBA_DIVISIONS = {
    "East": {
        "Atlantic":  ["BOS", "BKN", "NYK", "PHI", "TOR"],
        "Central":   ["CHI", "CLE", "DET", "IND", "MIL"],
        "Southeast": ["ATL", "CHA", "MIA", "ORL", "WAS"],
    },
    "West": {
        "Northwest": ["DEN", "MIN", "OKC", "POR", "UTA"],
        "Pacific":   ["GSW", "LAC", "LAL", "PHX", "SAC"],
        "Southwest": ["DAL", "HOU", "MEM", "NOP", "SAS"],
    },
}
# abbr -> "East" / "West"
TEAM_CONFERENCE = {ab: conf
                   for conf, divs in NBA_DIVISIONS.items()
                   for abbrs in divs.values() for ab in abbrs}


def age_bucket(age) -> str:
    """Five-bucket age classification used by the contract calibration layer.
    Stays consistent across the Contract Predictor page and all analyzer
    scripts so a tweak here propagates everywhere.

    NOTE: kept for backward-compat with analyzer scripts that compare
    bucket-based calibration to the new tiered model. Production
    prediction now uses tiered_age_multiplier() below."""
    if pd.isna(age) if hasattr(pd, "isna") else age is None:
        return "UNK"
    try:
        age = int(age)
    except (TypeError, ValueError):
        return "UNK"
    if age <= 22: return "≤22"
    if age <= 25: return "23-25"
    if age <= 28: return "26-28"
    if age <= 31: return "29-31"
    if age <= 34: return "32-34"
    return "35+"


def tiered_age_multiplier(age, career_score: float,
                          current_rank: int | None = None) -> tuple[float, str]:
    """Tier-aware age decline curve. Returns (multiplier, tier_name).

    Three populations age very differently in real NBA contracts:

      ELITE, Top 30 by career-weighted score, OR career_score ≥ 28.
                  These guys (LeBron, Curry, KD, Harden) hold their
                  contract value until ~37 then decline slowly (1.5% / yr).
                  Their body fails before the market does.

      ROTATION, Top 100, OR career_score ≥ 18. Real NBA starters who
                  take moderate age discounts (~3% / yr past 28).

      DEPTH, Everyone else. Bench / role guys who get steeply
                  discounted past 28 (6% / yr), flooded out by younger
                  options at similar production.

    All tiers get an additional decline past age 35 (body fails). The
    floor is 0.40, a 40+ year-old depth player isn't completely
    worthless but is signing at vet-minimum tier.

    Replaces the bucket-based age multiplier (CONTRACT_AGE_MULTIPLIERS).
    Continuous (no discontinuities at bucket boundaries) and tier-aware
    (the average aging player and the aging star are different
    populations).
    """
    if age is None or (hasattr(pd, "isna") and pd.isna(age)):
        return 1.0, "Unknown"
    try:
        age = float(age)
    except (TypeError, ValueError):
        return 1.0, "Unknown"

    # No age penalty in prime years.
    if age <= 28:
        return 1.0, "Prime (≤28)"

    # Tier classification — production rank takes priority because it's
    # the freshest signal. Fall back to career-score threshold when rank
    # is unknown.
    score = float(career_score or 0)
    rank_ok = current_rank is not None and current_rank > 0
    if (rank_ok and current_rank <= 30) or score >= 28:
        tier = "Elite"
        decline_rate    = 0.015  # 1.5% per year past 28
        body_fail_rate  = 0.010  # extra 1% per year past 34
    elif (rank_ok and current_rank <= 100) or score >= 18:
        tier = "Rotation"
        decline_rate    = 0.030
        body_fail_rate  = 0.020
    else:
        tier = "Depth"
        decline_rate    = 0.060
        body_fail_rate  = 0.040

    base_decline  = decline_rate   * (age - 28)
    extra_decline = body_fail_rate * max(0.0, age - 34)
    multiplier = max(0.40, 1.0 - base_decline - extra_decline)
    return round(multiplier, 3), tier


def durability_multiplier(career_df, lookback_seasons: int = 3
                          ) -> tuple[float, str, float]:
    """Contract discount based on chronic availability.

    Real GMs separate two things when projecting contracts:
      1. Production rate (what you do when on the floor)  → rate score
      2. Durability     (how often you're actually on the floor) → THIS

    The rate-score input to the model treats Curry's one-anomaly 41-GP
    season the same as a healthy 75-GP year (he's elite either way).
    But the durability question is real for chronic cases, Embiid
    averaging 30 GP/yr over 3 years signals teams can't bank on him.
    That deserves its own multiplier separate from production.

    Computed on trailing N seasons (default 3). All seasons count toward
    the GP sum, including ones below the GP ≥ 40 "healthy" filter, we
    explicitly want to PENALIZE missing games here, not exclude them.

    Returns: (multiplier, tier_label, trailing_gp_ratio).

    Tiers:
        >= 0.85 trailing avail (~70 GP/yr): healthy   → ×1.00
        >= 0.70 (~58 GP/yr):                mild      → ×0.95
        >= 0.55 (~45 GP/yr):                moderate  → ×0.88
        >= 0.40 (~33 GP/yr):                chronic   → ×0.78
        < 0.40:                              severe    → ×0.65

    Rookies / players with <2 seasons: returns ×1.00 ("insufficient
    history") so we don't double-penalize them on top of the rookie
    scale lock.
    """
    if career_df.empty:
        return 1.0, "no career data", 0.0
    recent = career_df.tail(lookback_seasons)
    if len(recent) < 2:
        return 1.0, "insufficient history", 0.0

    total_gp = float(recent["GP"].sum())
    expected = len(recent) * 82  # max possible GP across the window
    avail = total_gp / expected if expected > 0 else 0.0

    if avail >= 0.85: return 1.00, "Healthy",  avail
    if avail >= 0.70: return 0.95, "Mild",     avail
    if avail >= 0.55: return 0.88, "Moderate", avail
    if avail >= 0.40: return 0.78, "Chronic",  avail
    return 0.65, "Severe", avail


def playoff_bonus_multiplier(playoff_career_df, lookback_seasons: int = 3
                              ) -> tuple[float, str, float, int]:
    """Bonus multiplier for proven recent playoff performers.

    Why one-way (bonus only, no penalty):
      - Lottery teams can't help that their team didn't make the playoffs.
        Penalizing a star on a 25-win team for "no playoff exposure" would
        confuse "playing for a bad team" with "underperforming under
        pressure." The market doesn't do that.
      - Players who DO make playoffs AND perform well get a real bump
        from GMs (Jokic, Tatum, SGA premium). We capture that.

    Why MOST RECENT (not 3-year trailing average):
      - GMs price the next contract off the freshest playoff impression.
        Bruce Brown after the 2023 BKN run, Wiggins after the 2022 title,
        Rui after the 2023 WCF run, all got paid off ONE playoff
        performance, not a smoothed multi-year average.
      - 3-year trailing dilutes a strong recent run with weak earlier
        cameos. Rui's 2024-25 playoff Barrett ~20 gets dragged toward
        ~14 by lower-role years on Washington.

    Requires ≥4 GP in the most recent playoff appearance (filters
    2-game cameos / DNP first-round sweeps that aren't representative
    of a real postseason role).

    Returns: (multiplier, tier_label, most_recent_playoff_barrett, gp).

    Tiers (most recent playoff Barrett, with availability):
        >= 31:  Elite playoff    → ×1.15   (Jokic Finals MVP tier)
        >= 24:  Strong playoff   → ×1.10   (SGA / Tatum)
        >= 16:  Solid playoff    → ×1.05   (Rui WCF / Bruce Brown BKN)
        < 16:   Average / role   → ×1.00

    Magnitudes calibrated to be meaningful without overwhelming the rate-
    score base. Real-world playoff signings (Bruce Brown +244%, Rui ~+200%)
    are outliers driven by free-agent market dynamics the model can't see;
    these multipliers capture the systematic playoff premium, not the
    breakout-event magnitude.
    """
    if playoff_career_df is None or playoff_career_df.empty:
        return 1.0, "No playoff data", 0.0, 0

    # Filter out cameo appearances (DNP, single-series sweeps where the
    # player barely contributed). ≥4 GP = at least one round played.
    healthy = playoff_career_df[playoff_career_df["GP"] >= 4]
    if healthy.empty:
        return 1.0, "No qualifying playoff data", 0.0, 0

    # Use the MOST RECENT qualifying playoff appearance as the tier
    # driver. This matches what GMs actually price off.
    most_recent = healthy.iloc[-1]
    gp = int(most_recent["GP"])
    playoff_barrett = float(most_recent["Barrett Score"])

    if playoff_barrett >= 31:
        return 1.15, "Elite playoff",   playoff_barrett, gp
    if playoff_barrett >= 24:
        return 1.10, "Strong playoff",  playoff_barrett, gp
    if playoff_barrett >= 16:
        return 1.05, "Solid playoff",   playoff_barrett, gp
    return 1.0, "Average playoff",  playoff_barrett, gp


# ── League-wide pace by season (possessions per 48 minutes) ────────────────────
# Source: Basketball Reference league-averages page. Used to era-adjust volume
# stats (PTS, AST, REB, BLK, STL, TOV, PF) so a 25 PPG game in 1985 (high-pace)
# is normalized against a 25 PPG game in 2003 (dead-ball). D-LEBRON and the
# TS% efficiency adjustment are already era-relative so they don't get scaled.
LEAGUE_PACE: dict[str, float] = {
    "2025-26": 99.0,   # in-progress estimate
    "2024-25": 99.1, "2023-24": 98.5, "2022-23": 99.2, "2021-22": 97.2,
    "2020-21": 99.2, "2019-20": 100.3, "2018-19": 100.0,
    "2017-18": 97.3, "2016-17": 96.4, "2015-16": 95.8, "2014-15": 93.9,
    "2013-14": 93.9, "2012-13": 92.0, "2011-12": 91.3, "2010-11": 92.1,
    "2009-10": 92.7, "2008-09": 91.7, "2007-08": 92.4, "2006-07": 91.9,
    "2005-06": 90.5, "2004-05": 90.9, "2003-04": 90.1, "2002-03": 91.0,
    "2001-02": 90.7, "2000-01": 91.3, "1999-00": 93.1, "1998-99": 88.9,
    "1997-98": 90.3, "1996-97": 90.1, "1995-96": 91.8, "1994-95": 92.9,
    "1993-94": 95.1, "1992-93": 96.8, "1991-92": 96.6, "1990-91": 97.8,
    "1989-90": 98.3, "1988-89": 100.6, "1987-88": 99.6, "1986-87": 100.8,
    "1985-86": 102.1, "1984-85": 102.1,
    # ─── 1970s / early-80s pace (high-pace, low-efficiency era) ───────────
    "1983-84": 101.4, "1982-83": 103.1, "1981-82": 100.9, "1980-81": 101.4,
    "1979-80": 103.1, "1978-79": 108.1, "1977-78": 107.8, "1976-77": 106.5,
    "1975-76": 105.5, "1974-75": 105.6, "1973-74": 107.8,
}
# Reference pace = roughly the average across all seasons we cover. Volume stats
# get scaled toward this number so dead-ball-era players get a boost and
# Showtime/modern-era players get a small haircut.
REFERENCE_PACE = 96.0


def pace_factor(season: str) -> float:
    """Multiplier to bring a season's volume stats onto a pace-neutral baseline.
    Returns 1.0 for unknown seasons (no adjustment)."""
    p = LEAGUE_PACE.get(season)
    if not p or p <= 0:
        return 1.0
    return REFERENCE_PACE / p


# Actual games played per season (shortened seasons due to lockout/COVID)
SEASON_GAMES_LOOKUP = {
    "2020-21": 72, "2019-20": 72, "2011-12": 66,
    "1998-99": 50,  # lockout-shortened
}

# ── Salary supplement ──────────────────────────────────────────────────────────
# ESPN's historical salary rankings omit players who exercised player options
# (they're listed as "cap holds" rather than active salaries in some years).
# This supplement covers confirmed gaps so those players still appear in rankings.
# ── Two-way scale ────────────────────────────────────────────────────────────
# The ESPN salary feed does not carry two-way contracts, and a player with no
# salary is DROPPED from the scored pool a few lines into _build_raw_live. So
# every two-way player on the board is priced from this table instead.
#
# SALARY_SUPPLEMENT below used to do this job by hand: 68 rows for 2025-26, one
# per player, "Without this they vanish from the Rankings". It is keyed by
# season, so the flip to 2026-27 emptied it, and on 2026-10-30 THIRTY two-way
# players had no Barrett Score anywhere on the site. Barrett found it by asking
# why Graham Ike's card said "no score". That is the hand-maintained-file
# failure this repo keeps paying for, so this replaces the name list with one
# number per season and takes the membership from master_roster's `kind`,
# which is already the only file in the repo that covers two-way deals at all.
# A two-way signed mid-season is picked up the moment that file names him.
#
# A season with no entry here is a FAILURE, not a default: scripts/
# check_season_surfaces.py fails when SEASONS[0] is missing, so the next
# rollover says so instead of quietly dropping thirty players again.
#
# Figures are the league two-way salary, half the rookie minimum:
#   2026-27  $678,882  (rookie min $1,357,763, cap $164,961,000) -- Hoops Rumors
#            cap-setting article, corroborated twice inside this repo by rows
#            Barrett verified independently: data/salary_supplement_2026_27.csv
#            (Amari Williams, Ryan Nembhard) and 15 master_roster rows at 0.68.
#   2025-26  $636,435  -- the figure the 2025-26 SALARY_SUPPLEMENT block used
#            for every two-way row it filled.
TWO_WAY_SALARY: dict[str, int] = {
    "2026-27": 678_882,
    "2025-26": 636_435,
}


# The CBA allows 15 standard contracts. A team may carry more in the roster file
# ONLY while a reported trade waits on that team's own roster moves, ONLY by a
# named number, and ONLY until a stated day; after it, the limit is 15 again and
# scripts/build_roster_spine.py refuses the roster as before. ONE rule, read by
# that builder, scripts/check_roster_invariants.py and tests/test_roster_spine.py.
#
# First used 2026-12-31 (Barrett: "Put it in now, Washington at 17") for the
# Anthony Davis trade, entered before it was official with WAS three-for-one
# at 17; deleted the same day when WAS waived Anthony Gill and Tristan
# Vukcevic and the league processed the trade. An entry looks like
#     "WAS": {"max_standard": 17, "until": "2027-01-14", "why": "..."}
ROSTER_LIMIT_ALLOWANCES: dict[str, dict] = {}
MAX_STANDARD_CONTRACTS = 15


def roster_max_standard(team: str, today: "_dt.date | None" = None) -> int:
    """The most standard contracts `team` may carry in the roster file on `today`:
    15, or a ROSTER_LIMIT_ALLOWANCES number up to and including its `until` day.
    Pass `today` in tests; the builder and the check use the wall clock."""
    a = ROSTER_LIMIT_ALLOWANCES.get(team)
    if not a:
        return MAX_STANDARD_CONTRACTS
    day = (today or _dt.date.today()).isoformat()
    return int(a["max_standard"]) if day <= a["until"] else MAX_STANDARD_CONTRACTS


@lru_cache(maxsize=1)
def two_way_players() -> tuple:
    """Spellings on a two-way deal, from data/master_roster.csv `kind`.

    Returns a tuple so the lru_cache is safe; callers wrap it in a NameIndex.
    Empty on any failure, which simply leaves those players unpriced exactly as
    they were before this existed, rather than mispricing anyone.
    """
    out = []
    try:
        fp = Path(__file__).resolve().parent / "data" / "master_roster.csv"
        with open(fp, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(l for l in fh if l.strip()
                                    and not l.lstrip().startswith("#")):
                if r.get("player") and (r.get("kind") or "").strip() == "two_way":
                    out.append(r["player"].strip())
    except Exception:
        logger.warning("master_roster.csv unreadable: two-way players will have "
                       "no salary and so no Barrett Score")
    return tuple(out)


def free_agent_rights_today() -> "NameIndex":
    """NameIndex of spelling -> team for every player data/master_roster.csv
    lists as a FREE AGENT today (the team is the one holding his rights), less
    anyone unavailable_players() says cannot be signed: the free agents the
    Teams page shows, as a lookup. A surface offering a team's own free agents
    asks this rather than a snapshot. The Trade Machine's sign-and-trade list
    read cache/fa_pool_v1.json alone, built in July, and on 2026-12-11 still
    offered Norchad Omier (a CLE two-way since November), Mason Plumlee (SAC)
    and six men who cannot be signed (abroad or in the G League)."""
    out = NameIndex()
    gone = NameIndex(unavailable_players())
    try:
        fp = Path(__file__).resolve().parent / "data" / "master_roster.csv"
        with open(fp, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(l for l in fh if l.strip()
                                    and not l.lstrip().startswith("#")):
                nm = (r.get("player") or "").strip()
                if (nm and (r.get("kind") or "").strip() == "free_agent"
                        and not gone.get(nm)):
                    out.add(nm, (r.get("team") or "").strip())
    except Exception:
        logger.warning("master_roster.csv unreadable: no free agent can be offered")
    return out


def _roster_salary_rows(fp) -> tuple:
    """The parse behind roster_salaries, split out so a test can run THIS code
    over a temp file instead of a reimplementation of it. A test that rewrites
    its subject's filter tests the rewrite; see tests/test_team_corrections.py,
    where reading a CSV the tolerant way hid the very bug the test was for.
    """
    out = []
    with open(fp, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(l for l in fh if l.strip()
                                and not l.lstrip().startswith("#")):
            n = (r.get("player") or "").strip()
            # The "player" guard is the broken-header case: a blank line above
            # the header empties every field name and delivers the real header
            # as a data row. data/team_corrections.csv carries the same guard.
            if not n or n == "player":
                continue
            if (r.get("kind") or "").strip() not in ("standard", "two_way"):
                continue
            try:
                m = float(r.get("salary_M") or 0)
            except (TypeError, ValueError):
                continue
            if m > 0:
                out.append((n, m * 1_000_000))
    return tuple(out)


@lru_cache(maxsize=1)
def roster_salaries() -> tuple:
    """((spelling, salary in dollars), ...) from data/master_roster.csv `salary_M`.

    THE LAST SALARY SOURCE, and the only one that can carry an in-season
    signing the same day Barrett verifies it. Every feed above it answers for
    the league as it stood when THAT feed was built, and a player none of them
    names is not shown roughly, he is deleted: dropna(subset=["salary"]) a few
    lines below drops him, and the blended board then falls back to his row
    from last season, on last season's team, at last season's salary.

    That is not hypothetical. On 2026-11-28 the stats feed carried Gabe Vincent
    (SAC, 1 GP, 3.2 MPG), signed 2026-11-23; ESPN's salary feed did not have
    him, Spotrac 403s this host, hoopshype is off limits by robots.txt, and the
    two-way scale does not reach a standard deal. He was dropped, the board
    published his 2025-26 ATL row at $11.5M instead, and data/
    team_corrections.csv had to carry a comment explaining why NOT to override
    a team that was only wrong because the player underneath it was missing.

    `kind` must be standard or two_way. A free_agent row's salary belongs to
    the rights holder, not to anyone on a roster; no free_agent row carries a
    figure today (118 rows, 0 priced), so the gate is for the day one does.

    THESE FIGURES ARE ROSTER-GRADE, NOT PAYROLL-GRADE. Measured against the 424
    board rows this file also names: 65 agree to the dollar, 401 agree within
    1%, and 12 are over 5% out -- Kenrich Williams by 30%, Isaiah Hartenstein
    $23.15M against the board's $28.5M. So this fills a BLANK and never
    overwrites a figure a salary feed gave, which is the whole reason it is
    safe: the worst it can do is price a player approximately instead of
    deleting him, and deleting him is what it replaces.

    Returns a tuple so the lru_cache is safe; callers wrap it in a NameIndex.
    """
    try:
        return _roster_salary_rows(
            Path(__file__).resolve().parent / "data" / "master_roster.csv")
    except Exception:
        logger.warning("master_roster.csv unreadable: an in-season signing that "
                       "no salary feed carries will be dropped from the board")
        return ()


@lru_cache(maxsize=1)
def tracked_players() -> tuple:
    """Spellings the site still tracks: ANY data/master_roster.csv row, minus
    anyone out of the league.

    The gate on the Barrett-Score fallback's deeper seasons; see
    build_ranked_blended for the measurement that chose it.

    Deliberately WIDER than the roster. A master_roster free_agent row is
    somebody the site still lists and prices, and the one-season-back step
    already carries 75 of them, so excluding them here would make the deeper
    seasons answer a different question than the shallow one.

    It is a POSITIVE test -- "is this somebody we track" -- not an absence
    test. Absence from a stats frame or a salary feed has repeatedly been
    mistaken for a fact about a player on this site; see
    out_of_league_players for the same lesson.

    Returns a tuple so the lru_cache is safe; callers wrap it in a NameIndex,
    because an exact-key miss would silently drop a player whose spelling
    differs between master_roster and a historical stats frame ("Nicolas
    Claxton" against "Nic Claxton" is exactly this file against that one).
    """
    try:
        gone = NameIndex(out_of_league_players())
    except Exception:                                   # never block the board
        gone = NameIndex()
    out = []
    try:
        fp = Path(__file__).resolve().parent / "data" / "master_roster.csv"
        with open(fp, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(l for l in fh if l.strip()
                                    and not l.lstrip().startswith("#")):
                n = (r.get("player") or "").strip()
                if n and n != "player" and gone.get(n) is None:
                    out.append(n)
    except Exception:
        logger.warning("master_roster.csv unreadable: the Barrett Score "
                       "fallback will not walk past one season")
    return tuple(out)


# ── Freshness stamps for the hand-maintained data files ──────────────────
# THREE GROUPS, BECAUSE THEY ARE VERIFIED ON THREE DIFFERENT CLOCKS. One date
# for all of them is how the home-page caption came to claim a re-check of 131
# signings and 45 option decisions that nobody performed; see app.py's
# _verified_as_of for that story.
#
#   offseason  pre-opener facts: who signed, which options were exercised,
#              which salaries were supplemented. FINAL once the season starts,
#              so 2026-10-19 is not a stale date for these, it is permanent.
#   roster     who is on which team and on what kind of contract. Moves all
#              season: trades, waivers, 10-days, two-way slots that turn over
#              every few days.
#   cap        the scaffolding the Trade Machine runs on. On 2026-11-19 its
#              OLDEST input was four months old (hard caps and the pick ledger,
#              2026-07-27) and no surface said so.
VERIFIED_GROUPS: dict[str, tuple] = {
    "offseason": ("real_signings_2026.csv", "option_decisions_2026.csv",
                  "salary_supplement_2026_27.csv"),
    "roster": ("master_roster.csv",),
    "cap": ("hard_caps_2026_27.csv", "trade_exceptions_2026_27.csv",
            "dead_money_2026_27.csv", "pick_ledger.csv", "trade_cash_2026_27.csv"),
}


@lru_cache(maxsize=None)
def verified_as_of(group: str, pick: str = "oldest") -> str:
    """"<Month> <D>, <YYYY>" for a VERIFIED_GROUPS key, or "" if undatable.

    TWO LEVELS, and they go opposite ways on purpose:

      WITHIN a file, the NEWEST dated comment wins. master_roster gains one
      "Re-verified" line per round and they are NOT in date order, so stopping
      at the first match would publish the oldest round.
      ACROSS the files of a group, the OLDEST wins by default, because a tool
      is only as fresh as its stalest input. Taking the newest would let
      dead_money's 2026-10-19 speak for hard caps last checked on 2026-07-27,
      which is the same overclaim one level up.

    ONLY COMMENT LINES ARE READ, and only those naming "verified" or "as_of".
    Scanning the whole file picks up DATA: trade_exceptions_2026_27.csv carries
    expiry dates, one of them in 2027, so a naive scan dated that file to the
    future.

    THERE IS NO MTIME FALLBACK. An undated file contributes nothing and is
    logged. mtime looks authoritative and is not: iCloud re-materialisation
    rewrites it on this machine, so a file nobody has checked since July can
    report today. No date is better than a wrong one that reads fresher.
    """
    import re as _re
    files = VERIFIED_GROUPS.get(group)
    if not files:
        logger.warning("verified_as_of: unknown group %r", group)
        return ""
    dates, undated = [], []
    for fn in files:
        newest = None
        try:
            with open(Path(__file__).resolve().parent / "data" / fn,
                      encoding="utf-8") as fh:
                for line in fh:
                    if not line.lstrip().startswith("#"):
                        break                     # the comment block is over
                    if "verified" not in line.lower() and "as_of" not in line.lower():
                        continue
                    m = _re.search(r"(\d{4}-\d{2}-\d{2})", line)
                    if not m:
                        continue
                    try:
                        d = _dt.date.fromisoformat(m.group(1))
                    except ValueError:
                        continue
                    if newest is None or d > newest:
                        newest = d
        except OSError:
            undated.append(fn)
            continue
        (dates.append(newest) if newest else undated.append(fn))
    if undated:
        logger.warning("verified_as_of(%r): no dated comment in %s, so they are "
                       "excluded from the stamp", group, ", ".join(undated))
    if not dates:
        return ""
    d = min(dates) if pick == "oldest" else max(dates)
    return f"{d.strftime('%B')} {d.day}, {d.year}"


SALARY_SUPPLEMENT: dict[str, dict[str, float]] = {
    # ── Current-season fill-ins ────────────────────────────────────────────
    # Players who played real minutes but are absent from the ESPN salary feed
    # (two-way deals, late-season conversions the feed hasn't caught), so they'd
    # otherwise be dropped for a missing salary. Without this they vanish from
    # the Rankings entirely.
    # ── Current-season fill-ins ────────────────────────────────────────────
    # Players who played real minutes but are absent from the ESPN salary feed
    # (two-ways, late-season conversions, 10-day deals), so they'd otherwise be
    # dropped for a missing salary and vanish from the Rankings. Salaries were
    # verified per player (Spotrac/HoopsHype/SalarySwish); sub-two-way prorated
    # figures floored to the $636,435 two-way scale for clean display. Nick Smith
    # Jr. (LAL) and Tolu Smith (DET) each replaced a waived player -- see
    # data/roster_corrections.csv.
    #
    # 2026-27, one row. _fill_salaries_from_roster fills a BLANK from
    # master_roster, but the live season's last-board carry runs first, and
    # the boards through r66 (the 2026-12-19 slate) carried Blake Wesley at
    # $14,077, one day of his LAC 10-day. IND signed him 2026-12-20, so the
    # carry would have priced his Pacers row at $14K ("Paid $0.0M") on every
    # nightly. This runs before the carry. $1,590,716 is master_roster's
    # figure, COMPUTED (the $2,449,421 one-year-minimum charge over 113 of 174
    # days; no source prints one), and tests/test_roster_salaries.py holds the
    # two equal. ESPN's own figure wins the day the feed lists him, as for
    # everyone here.
    "2026-27": {
        "blake wesley": 1_590_716,
    },
    "2025-26": {
        "nick smith jr.": 636_435,
        "tolu smith": 636_435,
        "aaron holiday": 3_080_921,
        "alijah martin": 636_435,
        "bez mbeng": 636_435,
        "blake hinson": 636_435,
        "branden carlson": 636_435,
        "brooks barnhizer": 636_435,
        "caleb love": 636_435,
        "chaney johnson": 636_435,
        "charles bassey": 2_296_274,
        "chris youngblood": 636_435,
        "christian koloko": 636_435,
        "cormac ryan": 636_435,
        "curtis jones": 636_435,
        "daeqwon plowden": 636_435,
        "dalen terry": 636_435,
        "david jones garcia": 636_435,
        "dejon jarreau": 2_296_274,
        "e.j. liddell": 636_435,
        "elijah harkless": 636_435,
        "ethan thompson": 636_435,
        "garrison mathews": 2_031_929,
        "isaiah crawford": 636_435,
        "isaiah livers": 636_435,
        "jahmai mashack": 636_435,
        "jahmir young": 636_435,
        "jalen slawson": 636_435,
        "jamal cain": 636_435,
        "javon small": 636_435,
        "javonte cooke": 636_435,
        "jeremiah robinson-earl": 636_435,
        "john poulakidas": 636_435,
        "johnny juzang": 636_435,
        "julian reese": 636_435,
        "kennedy chandler": 636_435,
        "kevin mccullar jr.": 636_435,
        "killian hayes": 3_018_158,
        "kj simpson": 636_435,
        "kobe sanders": 636_435,
        "koby brea": 636_435,
        "lachlan olbrich": 636_435,
        "leaky black": 636_435,
        "lj cryer": 636_435,
        "luke travers": 636_435,
        "mac mcclung": 2_378_870,
        "malachi smith": 636_435,
        "malevy leons": 636_435,
        "marjon beauchamp": 636_435,
        "max shulga": 636_435,
        "miles kelly": 636_435,
        "moussa cisse": 636_435,
        "nate williams": 636_435,
        "oscar tshiebwe": 636_435,
        "pete nance": 977_689,
        "pj hall": 636_435,
        "rayan rupert": 636_435,
        "rayj dennis": 636_435,
        "ron harper jr.": 636_435,
        "sharife cooper": 636_435,
        "taelon peter": 636_435,
        "tony bradley": 2_940_876,
        "trey jemison iii": 636_435,
        "tyler burton": 636_435,
        "tyrese martin": 2_191_897,
        "tyson etienne": 636_435,
        "tyty washington jr.": 636_435,
        "yuki kawamura": 636_435,
    },
    "2017-18": {
        "lebron james": 33_285_709,
        "kevin durant": 25_000_000,
    },
    "2015-16": {
        "lebron james": 22_970_500,
    },
    # ── Pre-2006 supplement ────────────────────────────────────────────────
    # ESPN's older salary pages cap around ~180 players and exclude many
    # rookie-scale contracts and veteran minimums. Fill in legends so they
    # show up in legacy career comparisons.
    "2005-06": {
        "lebron james":   4_621_800,   # rookie scale yr 3
    },
    "2004-05": {
        "lebron james":   4_320_360,   # rookie scale yr 2
    },
    "2003-04": {
        "lebron james":   4_018_920,   # rookie scale yr 1
        "carmelo anthony": 3_603_480,   # #3 pick
        "dwyane wade":    2_581_440,   # #5 pick
        "chris bosh":     3_036_240,   # #4 pick
    },
    "2002-03": {
        "michael jordan": 1_030_000,   # vet minimum, Wizards
    },
    "2001-02": {
        "michael jordan": 1_000_000,   # vet minimum, Wizards comeback
    },
}

# Hand-entered pre-1990 salaries with no source given per figure, described
# when they were added as "HISTORICAL APPROXIMATIONS ... drawn from
# contemporary newspaper reporting, biographies, and documented contract
# milestones; precise per-year figures sometimes vary between sources by
# ~5-15%". They fill a gap and never overrule a figure a source records:
# until 2026-12-11 they sat in SALARY_SUPPLEMENT, which _build_raw_live
# applies BEFORE Basketball-Reference, and 25 star seasons from 1984-85 to
# 1989-90 showed the estimate over the recorded figure. 1989-90 Patrick Ewing
# read $2.75M against Basketball-Reference's $3.75M (from the Orlando
# Sentinel's list of that season's million-dollar salaries); 1983-84 Magic
# Johnson read $1.2M against the $460,000 on the Lakers' own page. Applied
# after every recorded source, to a player alone under his name in the
# season.
HISTORICAL_SALARY_ESTIMATES: dict[str, dict[str, float]] = {
    "1989-90": {
        "magic johnson":    2_500_000,
        "larry bird":       3_600_000,
        "patrick ewing":    2_750_000,
        "michael jordan":   2_500_000,
        "hakeem olajuwon":  2_500_000,
        "david robinson":   2_500_000,   # rookie deal, big number
        "charles barkley":  2_000_000,
        "karl malone":      1_500_000,
        "isiah thomas":     1_500_000,
    },
    "1988-89": {
        "magic johnson":    2_500_000,
        "larry bird":       2_500_000,
        "michael jordan":   2_000_000,
        "hakeem olajuwon":  2_000_000,
        "patrick ewing":    1_700_000,
        "moses malone":     1_900_000,
        "isiah thomas":     1_500_000,
    },
    "1987-88": {
        "larry bird":       1_950_000,
        "magic johnson":    2_500_000,
        "michael jordan":   845_000,    # final year of rookie scale
        "kareem abdul-jabbar": 2_000_000,
        "hakeem olajuwon":  1_800_000,
        "moses malone":     1_800_000,
        "patrick ewing":    1_700_000,
    },
    "1986-87": {
        "larry bird":       1_800_000,
        "magic johnson":    2_500_000,
        "kareem abdul-jabbar": 2_000_000,
        "patrick ewing":    1_700_000,
        "moses malone":     1_800_000,
        "hakeem olajuwon":  1_500_000,
        "michael jordan":   630_000,    # rookie scale yr 3
    },
    "1985-86": {
        "patrick ewing":    1_700_000,   # 10-yr/$30M lifetime deal start
        "larry bird":       1_800_000,
        "magic johnson":    1_500_000,
        "kareem abdul-jabbar": 2_000_000,
        "hakeem olajuwon":  1_500_000,
        "moses malone":     1_800_000,
        "michael jordan":   630_000,    # rookie scale yr 2
    },
    "1984-85": {
        "kareem abdul-jabbar": 1_500_000,
        "magic johnson":    1_500_000,
        "larry bird":       1_800_000,
        "moses malone":     2_200_000,
        "michael jordan":   550_000,    # rookie scale yr 1
        "hakeem olajuwon":  1_500_000,  # rookie deal
    },
    "1983-84": {
        "moses malone":     2_200_000,   # 76ers post-championship
        "magic johnson":    1_200_000,
        "larry bird":       1_800_000,
        "kareem abdul-jabbar": 1_500_000,
        "julius erving":    800_000,
        "ralph sampson":    1_500_000,   # rookie deal
    },
    "1982-83": {
        "moses malone":     2_000_000,   # signed massive 76ers deal
        "magic johnson":    1_000_000,
        "larry bird":       1_500_000,
        "kareem abdul-jabbar": 1_500_000,
        "julius erving":    800_000,
    },
    "1981-82": {
        "magic johnson":    1_000_000,   # 25-yr/$25M deal averaged
        "larry bird":       1_000_000,
        "julius erving":    800_000,
        "moses malone":     900_000,
        "kareem abdul-jabbar": 1_000_000,
    },
    "1980-81": {
        "kareem abdul-jabbar": 1_000_000,
        "magic johnson":    1_000_000,
        "julius erving":    800_000,
        "larry bird":       800_000,
        "moses malone":     800_000,
    },
    "1979-80": {
        "kareem abdul-jabbar": 1_000_000,
        "magic johnson":    500_000,     # rookie deal
        "larry bird":       650_000,     # rookie deal (Celtics)
        "julius erving":    700_000,
        "moses malone":     500_000,
    },
    "1978-79": {
        "kareem abdul-jabbar": 600_000,
        "julius erving":    600_000,
        "george gervin":    400_000,
        "moses malone":     400_000,
    },
    "1977-78": {
        "kareem abdul-jabbar": 625_000,
        "julius erving":    600_000,
        "bill walton":      500_000,
        "pete maravich":    500_000,
        "george mcginnis":  500_000,
    },
    "1976-77": {
        "kareem abdul-jabbar": 625_000,
        "julius erving":    600_000,     # to 76ers post-ABA merger
        "pete maravich":    500_000,
        "bill walton":      250_000,
    },
    "1975-76": {
        "kareem abdul-jabbar": 625_000,  # Lakers signing
        "pete maravich":    500_000,
        "walt frazier":     400_000,
        "rick barry":       400_000,
    },
    "1974-75": {
        "kareem abdul-jabbar": 450_000,  # last Bucks year
        "walt frazier":     400_000,
        "rick barry":       250_000,     # returning from ABA
        "bob mcadoo":       350_000,
    },
    "1973-74": {
        "kareem abdul-jabbar": 350_000,
        "walt frazier":     350_000,
        "bob mcadoo":       300_000,
        "jerry west":       350_000,
    },
}


def salary_coverage_note(season: str, frame: pd.DataFrame):
    """The note a page shows over a FINISHED season's board when fewer than
    half of its players have a salary on record, else None.

    It replaced a note shown on every season before 1990, which said the
    figures came from a hand-curated list of the ~10 highest-paid players and
    that everyone else showed $0 salary: wrong on both counts by 2026-12-11,
    when Basketball-Reference priced 64% to 93% of every season from 1984-85
    except 1986-87 and 1989-90, and an unknown salary showed a dash. Counted
    from the board itself, so it holds for any season, and says how many of
    the figures are hand-entered estimates (the salary_estimate column the
    build writes for a season with HISTORICAL_SALARY_ESTIMATES)."""
    if frame is None or not len(frame) or "salary" not in frame.columns or season == SEASONS[0]:
        return None
    sal = pd.to_numeric(frame["salary"], errors="coerce").fillna(0)
    total, known = len(sal), int((sal > 0).sum())
    if known * 2 >= total:
        return None
    if not known:
        return (f"No player here has a salary on record for {season}; no public source "
                "lists them, so the salary columns are empty.")
    # the build marks the rows an estimate priced (_build_raw_live)
    n_est = (int((frame["salary_estimate"].fillna(False).astype(bool) & (sal > 0)).sum())
             if "salary_estimate" in frame.columns else 0)
    est = ""
    if n_est:
        est = (" (1 of them an estimate, not a recorded figure)" if n_est == 1 else
               f" ({n_est} of them estimates, not recorded figures)")
    return (f"Salaries are known for only {known} of the {total} players here in {season}"
            f"{est}; no public source lists the rest. Market value and the other salary "
            f"columns count those {known} alone.")


def season_runs(seasons) -> str:
    """"1973-74 to 1983-84, 1986-87 and 1989-90": seasons in order, a run of
    consecutive ones as its ends, the last joined with "and"."""
    ss = sorted(set(str(s) for s in seasons))
    runs, out = [], []
    for s in ss:
        if runs and int(s[:4]) == int(runs[-1][-1][:4]) + 1:
            runs[-1].append(s)
        else:
            runs.append([s])
    for r in runs:
        out.append(r[0] if len(r) == 1 else f"{r[0]} to {r[-1]}")
    if len(out) <= 1:
        return "".join(out)
    return ", ".join(out[:-1]) + " and " + out[-1]


# ════════════════════════════════════════════════════════════════════════════
#  THEME TOKENS  —  single source of truth for the light/dark system
# ════════════════════════════════════════════════════════════════════════════
# The DARK token values are chosen to *exactly equal* the colours that used to
# be hardcoded across the app, so rewriting `#fff` -> `var(--fg-1)` is a pixel
# no-op in dark mode. Light mode injects THEME_LIGHT_CSS, which redefines the
# same tokens with white-surface values. Accents mostly hold; teal/green/gold/
# value-tints nudge for legibility on white. inject_theme() (called by every
# page's chrome) emits the base + the light override when light is active.

#: Default theme. The design refresh ships LIGHT by default; dark is opt-in via
#: the nav toggle. (config.toml base is set to "light" to match, so iframe
#: components like the player searchbox — which CSS can't reach — render light.)
THEME_DEFAULT_DARK = False

THEME_BASE_CSS = """
<style>
    :root {
        /* surfaces */
        --app-bg:      #0a0a14;                     /* .stApp base (flat)       */
        --bg-base:     #0a0a14;
        --bg-nav:      #0a0a0a;
        --panel:       rgba(20, 20, 42, 0.55);      /* default card / strip     */
        --panel-solid: #15171d;                     /* opaque card              */
        --panel-2:     #1a1a2e;                      /* secondary dark panel     */
        --panel-hover: rgba(30, 30, 56, 0.85);
        --panel-line:  rgba(80, 80, 110, 0.35);     /* card hairline border     */
        --hairline:    rgba(255, 255, 255, 0.08);   /* divider                  */
        --hairline-soft:rgba(255, 255, 255, 0.04);  /* faint track              */
        --nav-border:  #222;
        --nav-divider: #4a4e5c;
        /* tinted value-card surfaces */
        --tint-good:   #1a2e1a;
        --tint-bad:    #2e1a1a;
        --tint-even:   #1a1a2e;
        /* text ramp */
        --fg-1: #ffffff;   /* headings / primary    */
        --fg-2: #cdcdd5;   /* body                  */
        --fg-3: #aaaaaa;   /* secondary / nav rest  */
        --fg-4: #8a8a93;   /* captions / eyebrows   */
        --fg-5: #777777;   /* faint meta            */
        --fg-6: #666666;   /* disabled / home-link  */
        /* brand accents */
        --accent-red:  #e63946;
        --accent-teal: #16d4c1;
        --value-good:  #2ecc71;
        --value-good-s:#a8e6a8;
        --value-bad:   #e74c3c;
        --value-bad-s: #f1a8a8;
        --gold:        #f1c40f;
        --blue:        #3498db;
        --orange:      #f39c12;
        --purple:      #9b59b6;
        --sky:         #7ec8e8;
        --amber:       #f0b35b;   /* caveat / model chips */
        /* logo metals (on dark) */
        --logo-copper: #b06a38;
        --logo-sage:   #4f8a68;
        --logo-tag:    #8a8d98;
        /* swoosh wordmark: navy reads as near-white on dark surfaces */
        --logo-navy:   #e2e9f8;
        --logo-orange: #f6863a;
        /* hero wordmark image, dark variant (navy recolored light) */
        --logo-img: url('/app/static/hoopsvalue_wordmark_dark_v2.png');
        /* elevation */
        --shadow-card: 0 4px 16px rgba(0, 0, 0, 0.35);
        /* table polish (zebra rows + in-cell score bars) */
        --row-tint: rgba(255, 255, 255, 0.025);
        --bar-tint: rgba(22, 212, 193, 0.16);
    }
    /* Paint the app surface + native text from tokens so every page follows the
       theme regardless of config.toml base (which can't flip at runtime).
       html/body too, so the dark Streamlit default never seams through below
       short pages or during overscroll. */
    html, body, .stApp { background: var(--app-bg) !important; }
    .stApp, body { color: var(--fg-2); }
    [data-testid="stHeading"] h1,
    [data-testid="stHeading"] h2,
    [data-testid="stHeading"] h3 { color: var(--fg-1) !important; }

    /* Native widget labels (selectbox / input / multiselect / slider / checkbox
       / radio) follow the token text colour. config.toml base can't flip at
       runtime, so without this they stay dark (black-on-dark) in dark mode. */
    [data-testid="stWidgetLabel"],
    [data-testid="stWidgetLabel"] p,
    [data-testid="stCheckbox"] label,
    [data-testid="stRadio"] label,
    .stCheckbox label, .stRadio label,
    [data-baseweb="form-control-label"],
    /* The option text itself. Streamlit renders it as a <p> INSIDE the label,
       and that p carries its own colour from the config.toml light base, so
       colouring the label alone left "Era-Adjusted (default)" at #14142a on a
       #0a0a14 background: present, correctly positioned, and invisible. */
    [data-testid="stRadio"] label p,
    [data-testid="stRadio"] label div,
    [data-testid="stCheckbox"] label p,
    .stRadio label p, .stCheckbox label p {
        color: var(--fg-2) !important;
    }

    /* Native Streamlit widgets painted from tokens so they follow BOTH themes.
       (config.toml base="light" handles iframe components like the searchbox,
       which CSS can't reach; these token rules handle the styleable widgets in
       light AND dark.) */
    [data-testid="stSelectbox"] div[data-baseweb="select"] > div,
    [data-testid="stMultiSelect"] div[data-baseweb="select"] > div,
    div[data-baseweb="select"] > div {
        background: var(--panel-solid) !important;
        border-color: var(--panel-line) !important;
        color: var(--fg-1) !important;
    }
    div[data-baseweb="select"] svg { fill: var(--fg-3) !important; }
    /* Dropdown option list (selectbox / multiselect popover). Target by ROLE,
       not just `ul li`, recent BaseWeb renders options as [role=option] that
       don't always match the `ul[menu] li` descendant selector, which left the
       option text near-black on the dark menu. Cover the container + the option
       text (and its inner nodes) so it follows the theme. */
    ul[data-baseweb="menu"], div[data-baseweb="popover"] ul,
    div[data-baseweb="popover"] [role="listbox"] {
        background: var(--panel-solid) !important;
    }
    [data-baseweb="popover"] [role="option"],
    [data-baseweb="popover"] [role="option"] *,
    ul[data-baseweb="menu"] [role="option"],
    ul[data-baseweb="menu"] li {
        color: var(--fg-2) !important;
    }
    [data-baseweb="popover"] [role="option"]:hover,
    ul[data-baseweb="menu"] [role="option"]:hover,
    ul[data-baseweb="menu"] li:hover {
        background: var(--panel-hover) !important;
    }
    [data-testid="stTextInput"] div[data-baseweb="input"],
    [data-testid="stNumberInput"] div[data-baseweb="input"],
    [data-testid="stTextInput"] div[data-baseweb="base-input"],
    div[data-baseweb="input"] {
        background: var(--panel-solid) !important;
        border-color: var(--panel-line) !important;
    }
    [data-testid="stTextInput"] input,
    [data-testid="stNumberInput"] input,
    div[data-baseweb="input"] input { color: var(--fg-1) !important; }
    /* Slider labels. The two testids below are the OLD names; Streamlit now
       emits stSliderTickBar with plain spans inside, so this rule had silently
       stopped matching and the min/max labels sat at the light theme's
       rgba(20,20,42,.6), a 1.09 contrast ratio on the dark page. Both spellings
       are kept so a rename in either direction cannot break it again. */
    [data-testid="stSlider"] [data-testid="stTickBarMin"],
    [data-testid="stSlider"] [data-testid="stTickBarMax"],
    [data-testid="stSliderTickBar"],
    [data-testid="stSliderTickBar"] span { color: var(--fg-4) !important; }
    /* The value bubble above the thumb was accent red painted ON the accent-red
       thumb: a contrast ratio of exactly 1.00, the number invisible against its
       own control. */
    [data-testid="stSliderThumbValue"] { color: var(--fg-1) !important; }

    /* Placeholders. config.toml's light base leaves these at rgba(20,20,42,.6),
       which is a 1.01 ratio on the dark page: "Type a name: LeBron, Jordan..."
       and "Select up to 10 players to compare" were both unreadable. */
    input::placeholder, textarea::placeholder { color: var(--fg-5) !important; }
    /* BaseWeb gives the placeholder no attribute of its own and only unstable
       emotion classes, so it is reached by depth: it is the innermost div of
       the select's value area. It exists ONLY when nothing is chosen, because
       chips replace it, so this cannot bleed into a selected chip's label. */
    div[data-baseweb="select"] > div > div > div,
    div[data-baseweb="select"] [data-baseweb="placeholder"] { color: var(--fg-5) !important; }

    /* Streamlit's own auto-generated sidebar nav, which this app replaces with
       its own top nav but never removes from the DOM. */
    [data-testid="stSidebarNavLink"] span,
    [data-testid="stSidebarCollapseButton"] span { color: var(--fg-3) !important; }
    [data-testid="stExpander"] details {
        background: var(--panel) !important;
        border-color: var(--panel-line) !important;
    }
    /* Default st.button / st.download_button: Streamlit's light-config white
       does not follow the runtime dark theme. Today that is the ✕ remove
       buttons; the Export CSV buttons this also named were removed on
       2026-11-01, and the stDownloadButton selectors are kept deliberately so
       a future download button is not born unstyled in dark mode.
       The brightness/theme button keeps its own chrome-stripped look via a
       higher-specificity rule in COMMON_CSS (loads after this). */
    [data-testid="stButton"] button, .stButton button,
    [data-testid="stDownloadButton"] button, .stDownloadButton button {
        background: var(--panel-solid) !important;
        border-color: var(--panel-line) !important;
        color: var(--fg-2) !important;
    }
    [data-testid="stButton"] button:hover, .stButton button:hover,
    [data-testid="stDownloadButton"] button:hover, .stDownloadButton button:hover {
        background: var(--panel-hover) !important;
        border-color: var(--fg-5) !important;
        color: var(--fg-1) !important;
    }
    /* st.spinner, the "Loading …" bar renders on a white track in light config. */
    [data-testid="stSpinner"] {
        color: var(--fg-3) !important;
        background: transparent !important;
    }
    [data-testid="stSpinner"] > div { background: transparent !important; }
    [data-testid="stSpinner"] i, [data-testid="stSpinner"] svg { border-color: var(--accent-teal) !important; }
</style>
"""

THEME_LIGHT_CSS = """
<style>
    :root {
        /* surfaces -> light */
        --app-bg:      linear-gradient(180deg, #fbfcfd 0%, #eef1f4 100%);
        --bg-base:     #f4f6f8;
        --bg-nav:      #ffffff;
        --panel:       #ffffff;
        --panel-solid: #ffffff;
        --panel-2:     #eef1f4;
        --panel-hover: #f1f3f6;
        --panel-line:  #e3e6eb;
        --hairline:    rgba(20, 22, 40, 0.10);
        --hairline-soft:rgba(20, 22, 40, 0.05);
        --nav-border:  #e3e6eb;
        --nav-divider: #c9ccd3;
        /* tinted value-card surfaces -> pale */
        --tint-good:   #eafaf1;
        --tint-bad:    #fdeceb;
        --tint-even:   #eef3f8;
        /* text ramp -> dark-on-light */
        --fg-1: #14142a;
        --fg-2: #3a3d48;
        --fg-3: #585c68;
        --fg-4: #71757f;
        --fg-5: #9aa0ab;
        --fg-6: #b3b8c2;
        /* accents nudged darker for white-bg contrast */
        --accent-teal: #0fae9d;
        --value-good:  #16a34a;
        --value-good-s:#2fbb6e;
        --value-bad:   #dc3a2c;
        --value-bad-s: #e7584b;
        --gold:        #9a6a00;   /* dark amber, not yellow, on white */
        --amber:       #a8730a;
        --orange:      #b45f06;
        --purple:      #7d3fa8;
        --blue:        #2471a3;   /* accent text: >= 4.5:1 on white/panel-2 */
        --sky:         #146c94;   /* player-name links + RFA chips, same hue */
        /* logo metals (on light) */
        --logo-copper: #985729;
        --logo-sage:   #3d6f52;
        --logo-tag:    #7a7d88;
        /* swoosh wordmark: reference navy + orange on light surfaces */
        --logo-navy:   #1c2c5b;
        --logo-orange: #f2711d;
        /* hero wordmark image, light variant (original navy + orange) */
        --logo-img: url('/app/static/hoopsvalue_wordmark_v2.png');
        /* elevation -> soft light card shadow */
        --shadow-card: 0 1px 2px rgba(20,22,40,.06), 0 4px 14px rgba(20,22,40,.07);
        /* table polish (zebra rows + in-cell score bars) */
        --row-tint: rgba(20, 22, 40, 0.028);
        --bar-tint: rgba(15, 174, 157, 0.15);
    }
</style>
"""


# Copies the active ?theme=... URL param onto every internal <a> link, so a
# full-reload page navigation (each tab is a fresh Streamlit session) carries
# the chosen theme. Runs in the components iframe; reaches the app via
# window.parent. Idempotent + re-runs on Streamlit re-renders (MutationObserver).
_THEME_PERSIST_SCRIPT = """
<script>
(function () {
    function sync() {
        try {
            var W = window.parent;
            var theme = new URLSearchParams(W.location.search).get('theme');
            if (theme !== 'dark' && theme !== 'light') return;
            W.document.querySelectorAll('a[href]').forEach(function (a) {
                var h = a.getAttribute('href');
                if (!h || h.charAt(0) === '#') return;
                var internal = h.charAt(0) === '/' || h.indexOf(W.location.origin) === 0;
                if (!internal) return;
                if (/[?&]theme=/.test(h)) {
                    a.setAttribute('href', h.replace(/([?&])theme=(dark|light)/, '$1theme=' + theme));
                } else {
                    a.setAttribute('href', h + (h.indexOf('?') === -1 ? '?' : '&') + 'theme=' + theme);
                }
            });
        } catch (e) {}
    }
    sync();
    try {
        new MutationObserver(sync).observe(
            window.parent.document.documentElement, { childList: true, subtree: true });
    } catch (e) {}
})();
</script>
"""


def inject_theme() -> None:
    """Emit the theme tokens (dark base + light override when active).

    Call once near the top of every page's chrome, BEFORE any CSS that
    references the tokens. The chosen theme persists across page navigations
    via the ?theme=... URL param: render_theme_toggle() writes it, this seeds
    st.session_state['theme_dark'] from it on a fresh session, and
    _THEME_PERSIST_SCRIPT copies it onto every internal link.
    """
    # Initialise the theme once per session (before the toggle widget claims the
    # key) from the URL ?theme=, else the default. Setting it here AND passing a
    # widget value= would make Streamlit warn, so render_theme_toggle() relies
    # purely on this session_state value (no value=).
    if "theme_dark" not in st.session_state:
        qp = st.query_params.get("theme")
        st.session_state["theme_dark"] = (
            (qp == "dark") if qp in ("dark", "light") else THEME_DEFAULT_DARK
        )
    st.markdown(THEME_BASE_CSS, unsafe_allow_html=True)
    if not st.session_state.get("theme_dark", THEME_DEFAULT_DARK):
        st.markdown(THEME_LIGHT_CSS, unsafe_allow_html=True)
    import streamlit.components.v1 as _components
    _components.html(_THEME_PERSIST_SCRIPT, height=0)


def is_phone(user_agent: str | None = None) -> bool:
    """True when the visitor's browser says it is a phone.

    For the few places CSS cannot reach: a Plotly figure's margins, ticks and
    legend are fixed when the figure is built, so a chart that is cramped at
    375px needs its phone layout chosen on the server. "Mobi" is in every
    iPhone and Android phone User-Agent and in no iPad or Android tablet one,
    so tablets and desktops keep the layout they had. Pass user_agent to test.
    """
    if user_agent is None:
        try:
            user_agent = st.context.headers.get("User-Agent", "")
        except (AttributeError, RuntimeError):     # no session (tests, scripts)
            user_agent = ""
    return "Mobi" in (user_agent or "")


def theme_fig(fig):
    """Make a Plotly figure follow the active theme.

    Charts render server-side and can't read CSS variables, so we set the
    transparent canvas + the axis font/grid colours from the current mode here.
    Call it inline at the plot site: ``st.plotly_chart(theme_fig(fig), ...)``.
    A no-op-equivalent in dark (same white/► values the charts already used);
    in light it swaps to dark-on-white axes + faint dark gridlines. Series and
    on-bar label colours are left to the chart (saturated accents read on both).
    """
    dark = st.session_state.get("theme_dark", THEME_DEFAULT_DARK)
    # Phones: a swipe that starts on a chart must scroll the PAGE. Plotly's
    # default dragmode ("zoom") cancels the touch, so a finger landing on any
    # full-width chart zoomed it instead, and with 16px of margin there was
    # nowhere else to put it. With dragmode off Plotly leaves the touch alone;
    # hover labels still work (a tap shows one). Desktop loses drag-to-zoom,
    # which none of these charts offered on purpose (the one chart with a
    # modebar keeps its zoom button). A figure that sets a dragmode keeps it.
    try:
        if fig.layout.dragmode is None:
            fig.update_layout(dragmode=False)
    except Exception:
        pass
    # Hover tooltip: Plotly's default is a light box with light text, which is
    # unreadable in dark mode. Pin an explicit, theme-matched hoverlabel in BOTH
    # modes (dark panel + light text on dark; light panel + dark text on light).
    try:
        if dark:
            fig.update_layout(hoverlabel=dict(
                bgcolor="#1a1a2e", bordercolor="#2c2c40",
                font=dict(color="#e8e8f0")))
        else:
            fig.update_layout(hoverlabel=dict(
                bgcolor="#ffffff", bordercolor="rgba(20,22,40,0.18)",
                font=dict(color="#14142a")))
    except Exception:
        pass
    if dark:
        # Charts are authored for the dark canvas, but a few don't set every text
        # colour (e.g. the Plotly title can render dark-on-dark — see the Team
        # Analysis bar). Force all chart text to a light colour so nothing is
        # invisible: global font, title, axis titles/ticks, legend, colorbar.
        _LT = "#e8e8f0"
        try:
            fig.update_layout(font_color=_LT,
                              legend_font_color=_LT, legend_title_font_color=_LT)
            # Only touch the title when one exists: setting title_font on a
            # title-less figure creates {font:...} with no text, which
            # plotly.js renders as the literal string "undefined".
            if getattr(fig.layout.title, "text", None):
                fig.update_layout(title_font_color=_LT)
            for axis in (fig.update_xaxes, fig.update_yaxes):
                axis(color=_LT, tickfont_color=_LT, title_font_color=_LT)
            # Colorbars live on each trace's marker (px.bar/px.scatter) — recolour
            # their tick + title text too.
            for tr in fig.data:
                try:
                    cb = getattr(getattr(tr, "marker", None), "colorbar", None)
                    # graph_objects materialize attributes on ASSIGNMENT, so only
                    # touch colorbars that already carry properties - writing to a
                    # pristine one creates it and a phantom colorbar renders.
                    if cb is not None and cb.to_plotly_json():
                        cb.tickfont = dict(color=_LT)
                        if getattr(cb, "title", None) is not None:
                            cb.title.font = dict(color=_LT)
                except Exception:
                    pass
            # Same trap: update_coloraxes on a figure with no coloraxis
            # CREATES one, conjuring a phantom default colorbar.
            if fig.layout.coloraxis.to_plotly_json():
                fig.update_coloraxes(colorbar_tickfont_color=_LT,
                                     colorbar_title_font_color=_LT)
            for ann in (fig.layout.annotations or []):
                try:
                    if ann.font is None or not ann.font.color:
                        ann.font.color = _LT
                except Exception:
                    pass
        except Exception:
            pass
        return fig
    font, grid = "#3a3d48", "rgba(20,22,40,0.10)"
    try:
        fig.update_layout(
            # paper stays transparent so the figure sits in the page, but the
            # PLOT area gets a hairline-weight tint. Fully transparent, the
            # chart had no edge at all on white: the marks floated on the page
            # with nothing saying where the data region stopped.
            paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(20,22,40,0.022)",
            font_color=font,
        )
        # color= retints the whole axis (line+ticks+labels); tickfont_color
        # beats any explicit light tick colour the chart baked in for dark.
        for axis in (fig.update_xaxes, fig.update_yaxes):
            axis(gridcolor=grid, zerolinecolor=grid, color=font,
                 tickfont_color=font, title_font_color=font)
        # Bright golds wash out on white — swap chart line/marker/annotation
        # yellows for a dark amber that reads on a light background.
        # (includes the CSS named "yellow", not just hex.)
        YELLOW = {"#f1c40f", "#ecbe1a", "#e3b121", "#f0b35b", "yellow"}
        GOLD_LT = "#a87400"
        # Dark marker outlines (picked for dark mode) read as black rings on
        # white — drop them to a white outline so the dots are clean.
        # (includes the CSS named "black", not just hex.)
        DARK_OUTLINE = {"#14142a", "#1a1a2e", "#0a0a14", "#15171d", "#2a2a2a",
                        "#000000", "#000", "black"}
        # Peak-season stars are authored white-fill-on-dark; on the pale canvas
        # a white star (whose outline we've also just whitened) disappears.
        # Invert them — dark navy fill + white outline — mirroring dark mode.
        WHITE_FILL = {"white", "#fff", "#ffffff"}
        STAR_FILL_LT = "#14142a"

        def _fix(c):
            if not isinstance(c, str):
                return c
            cl = c.lower().replace(" ", "")
            if cl in YELLOW:
                return GOLD_LT
            # rgb()/rgba() bright yellow (e.g. the translucent career-arc line)
            if "241,196,15" in cl:
                return "rgba(168,116,0,0.75)"
            return c

        def _ink(c):
            """A WHITE guide line or label, authored for the dark canvas, turned
            into dark ink at the same opacity.

            Only for layout SHAPES and ANNOTATION TEXT. Not for markers: a white
            marker outline is deliberate in light mode (see DARK_OUTLINE above),
            so a blanket white remap would undo the ring that separates
            overlapping dots.

            This is why the Rankings scatter's "fairly paid" diagonal and its
            label were invisible on white: both are rgba(255,255,255,0.5), and
            nothing in this function had ever looked at layout.shapes.
            """
            if not isinstance(c, str):
                return c
            cl = c.lower().replace(" ", "")
            if cl in ("white", "#fff", "#ffffff"):
                return "rgba(20,22,40,0.45)"
            if cl.startswith("rgba(255,255,255"):
                a = cl[cl.rfind(",") + 1:cl.rfind(")")]
                try:
                    a = min(1.0, float(a) * 0.9)
                except ValueError:
                    a = 0.45
                return f"rgba(20,22,40,{a:.3f})"
            if cl.startswith("rgb(255,255,255"):
                return "rgba(20,22,40,0.45)"
            return c

        for shp in (fig.layout.shapes or []):
            try:
                if getattr(shp, "line", None) is not None and getattr(shp.line, "color", None):
                    shp.line.color = _ink(_fix(shp.line.color))
                if getattr(shp, "fillcolor", None):
                    shp.fillcolor = _ink(shp.fillcolor)
            except Exception:
                pass
        for tr in fig.data:
            try:
                # isinstance(str), NOT truthiness. On a continuous-colour trace
                # marker.color is a numpy ARRAY of values, and `x is not None
                # and x` forces bool(array), which raises "truth value of an
                # array is ambiguous". The except below swallowed it, so for
                # every px.scatter(color=<numeric>) -- the whole of Graph mode
                # -- this entire per-trace pass silently did nothing: no yellow
                # remap, no outline flip, no star fix. Only a string ever needed
                # remapping anyway, so testing for one fixes it and removes the
                # trap at the same time.
                _lc = getattr(getattr(tr, "line", None), "color", None)
                if isinstance(_lc, str) and _lc:
                    tr.line.color = _fix(_lc)
                _mc = getattr(getattr(tr, "marker", None), "color", None)
                if isinstance(_mc, str) and _mc:
                    tr.marker.color = _fix(_mc)
                _ml = getattr(tr.marker, "line", None) if getattr(tr, "marker", None) is not None else None
                if _ml is not None and getattr(_ml, "color", None):
                    if str(_ml.color).lower().replace(" ", "") in DARK_OUTLINE:
                        _ml.color = "#ffffff"
                # A white-filled star marker would vanish on the light canvas
                # (its outline is now white too). Flip it to a dark navy fill so
                # the peak reads — the inverse of the dark-mode white star.
                _sym = getattr(tr.marker, "symbol", None) if getattr(tr, "marker", None) is not None else None
                if _sym is not None and "star" in str(_sym):
                    if str(getattr(tr.marker, "color", "")).lower().replace(" ", "") in WHITE_FILL:
                        tr.marker.color = STAR_FILL_LT
                    if _ml is not None:
                        _ml.color = "#ffffff"
                        if not getattr(_ml, "width", None):
                            _ml.width = 1.5
                if getattr(tr, "textfont", None) is not None and getattr(tr.textfont, "color", None):
                    tr.textfont.color = _fix(tr.textfont.color)
            except Exception:
                pass
        for ann in (fig.layout.annotations or []):
            try:
                if ann.font and ann.font.color:
                    ann.font.color = _ink(_fix(ann.font.color))
            except Exception:
                pass
    except Exception:
        pass
    return fig


def money_diverging_scale():
    """Plotly colorscale for a signed money axis: green under, red over, NEUTRAL
    at zero. Returns stops for the ACTIVE theme.

    Replaces RdYlGn_r, which fails twice on a light canvas:

    1. Its midpoint is PALE YELLOW (#ffffbf), contrast 1.03:1 on white. That is
       invisible, and the midpoint is where most of the league sits, so the
       densest part of every Delta-Market chart disappeared. The neutral here
       measures 2.63:1, and a diverging scale is supposed to have a neutral
       midpoint rather than a third hue anyway.

    2. Its two ends are nearly the same LIGHTNESS (L* 59.8 green, 57.5 red), so
       deuteranopia collapses them: OKLab dE 5.7, against a target of 8. Hue
       alone carried the meaning, and red/green is the one pair that costs.
       Darkening the overpaid end to #6e120c (L* 35.0) separates the poles by
       lightness as well as hue and lifts that to 15.0.

    Measured, not eyeballed. The good pole is the site's own --value-good token
    in both modes, so a green dot still means what green means everywhere else.
    Dark mode keeps today's ends and only swaps the yellow midpoint for grey,
    because nothing was wrong with it (pole separation there is 10.6).
    """
    dark = st.session_state.get("theme_dark", THEME_DEFAULT_DARK)
    if dark:
        stops = ["#1e8f54", "#2ecc71", "#6b7280", "#e74c3c", "#a02b1e"]
    else:
        stops = ["#0d7a37", "#16a34a", "#9aa0ab", "#c0392b", "#6e120c"]
    return [[i / (len(stops) - 1), c] for i, c in enumerate(stops)]


def magnitude_scale():
    """Sequential colorscale for a plain magnitude axis, for the active theme.

    Viridis tops out at bright yellow, which works on the dark canvas and
    vanishes on white, so a HIGH value read as nothing there. Light mode gets a
    single-hue ramp that runs light to dark instead, which is what a sequential
    scale is supposed to do on a pale surface.
    """
    dark = st.session_state.get("theme_dark", THEME_DEFAULT_DARK)
    return "Viridis" if dark else "Teal"


def value_color(v, vmin, vmax):
    """Red (career-low) → gold (mid) → green (career-high) for a score ``v``
    within ``[vmin, vmax]``. Returns a ``"rgb(r,g,b)"`` string."""
    if vmax <= vmin:
        return "#f1c40f"
    t = (v - vmin) / (vmax - vmin)
    if t < 0.5:
        (r1, g1, b1), (r2, g2, b2), f = (0xe7, 0x4c, 0x3c), (0xf1, 0xc4, 0x0f), t * 2
    else:
        (r1, g1, b1), (r2, g2, b2), f = (0xf1, 0xc4, 0x0f), (0x2e, 0xcc, 0x71), (t - 0.5) * 2
    return "rgb(%d,%d,%d)" % (
        int(r1 + (r2 - r1) * f), int(g1 + (g2 - g1) * f), int(b1 + (b2 - b1) * f))


# Absolute Barrett-Score tiers, one colour per 10-point band. Unlike
# value_color (relative to a single player's own range), these are fixed — so a
# 45 reads the same colour on every chart, making players comparable by colour.
_TIER_COLORS = [
    "#e74c3c",  # 0–10   red
    "#ef7e3b",  # 10–20  orange
    "#f0b429",  # 20–30  amber
    "#a3c644",  # 30–40  lime
    "#2ecc71",  # 40–50  green
    "#16a085",  # 50+    teal
]
_TIER_LABELS = ["0–10", "10–20", "20–30", "30–40", "40–50", "50+"]


def tier_color(score):
    """Absolute colour for a Barrett Score, bucketed into 10-point tiers
    (0–10, 10–20, … 50+). See ``_TIER_COLORS``."""
    try:
        idx = int(float(score) // 10)
    except (TypeError, ValueError):
        return _TIER_COLORS[0]
    return _TIER_COLORS[max(0, min(idx, len(_TIER_COLORS) - 1))]


def _rgb_tuple(c):
    """Parse ``"#rrggbb"`` or ``"rgb(r,g,b)"`` / ``"rgba(...)"`` → (r, g, b)."""
    c = str(c).strip()
    if c.startswith("#"):
        c = c[1:]
        return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))
    inside = c[c.find("(") + 1:c.find(")")]
    p = inside.split(",")
    return (int(float(p[0])), int(float(p[1])), int(float(p[2])))


def gradient_points(x_idx, y_vals, colors, sub=60):
    """Dense (xs, ys, css_colours) interpolating position *and* colour between
    each consecutive node, for drawing a gradient 'line' as a fine marker trace.

    A marker trace (not a line) is used on purpose: theme_fig leaves
    ``marker.color`` *arrays* untouched, so the value palette survives the
    light-mode yellow-swap (a single-colour line would get its gold rewritten).
    """
    xs, ys, cs = [], [], []
    n = len(x_idx)
    for i in range(n - 1):
        c0, c1 = _rgb_tuple(colors[i]), _rgb_tuple(colors[i + 1])
        last = i == n - 2
        for s in range(sub + (1 if last else 0)):
            t = s / sub
            xs.append(x_idx[i] + (x_idx[i + 1] - x_idx[i]) * t)
            ys.append(y_vals[i] + (y_vals[i + 1] - y_vals[i]) * t)
            cs.append("rgb(%d,%d,%d)" % (
                round(c0[0] + (c1[0] - c0[0]) * t),
                round(c0[1] + (c1[1] - c0[1]) * t),
                round(c0[2] + (c1[2] - c0[2]) * t)))
    return xs, ys, cs


def _toggle_theme() -> None:
    """Flip the active theme and mirror it into ?theme=... (survives navigation)."""
    new_dark = not st.session_state.get("theme_dark", THEME_DEFAULT_DARK)
    st.session_state["theme_dark"] = new_dark
    st.query_params["theme"] = "dark" if new_dark else "light"


def render_theme_toggle() -> bool:
    """Brightness button in the nav, backed by st.session_state['theme_dark']:
    a moon in light mode (click → dark) and a sun in dark mode (click → light).

    on_click mirrors the choice into ?theme=... so it persists when you navigate
    between tabs (each tab is a fresh full-reload session). inject_theme() has
    already initialised st.session_state['theme_dark']. Returns True when dark.
    """
    dark = st.session_state.get("theme_dark", THEME_DEFAULT_DARK)
    st.button(
        "",
        key="theme_btn",
        help="Switch between the light and dark themes.",
        on_click=_toggle_theme,
        icon=":material/light_mode:" if dark else ":material/dark_mode:",
    )
    return st.session_state.get("theme_dark", THEME_DEFAULT_DARK)


# ── Themed, sortable HTML table ─────────────────────────────────────────────
# Native st.dataframe is drawn on a canvas locked to config.toml's theme, so it
# can't follow the runtime light/dark toggle. html_table() renders a real HTML
# table that themes via the same tokens, with delegated JS click-to-sort.
HV_TABLE_CSS = """
<style>
/* Expandable row panel, html_table(detail=...). Lives beside the table's own
   styles rather than in COMMON_CSS, which does not carry .hv-table.

   The marker is drawn with borders, not content:"\25B8": that escape did not
   survive Streamlit's markdown and every row rendered a literal "B8". A CSS
   triangle has no glyph to mangle. No JS either -- <details> does the work. */
.hv-row-det>summary{list-style:none;cursor:pointer;display:inline-flex;
  align-items:center;gap:.4rem;}
.hv-row-det>summary::-webkit-details-marker{display:none;}
.hv-row-det>summary::before{content:"";flex:0 0 auto;width:0;height:0;
  border-left:4px solid var(--fg-5);border-top:3.5px solid transparent;
  border-bottom:3.5px solid transparent;transition:transform .12s ease;}
.hv-row-det[open]>summary::before{transform:rotate(90deg);}
.hv-row-det>summary:hover::before{border-left-color:var(--accent-red);}

/* The panel is a SIBLING ROW spanning every column, revealed with :has() when
   its summary is open. Nested inside the Player cell it was boxed into ~200px,
   so an open row was tall on the left and blank across the other twelve cells.
   :has() has been baseline in every engine since 2023 and needs no JS, which
   matters: this table renders through st.markdown, which strips scripts. */
.hv-det-row{display:none;}
.hv-det-row>td{padding:0 0 .45rem 0 !important;border-top:0 !important;}
tr:has(details.hv-row-det[open])+tr.hv-det-row{display:table-row;}
tr:has(details.hv-row-det[open]){border-bottom:0;}

/* Full width, so the bars run across the table instead of stacking. Each one
   claims at least 150px and the grid fits as many as the width allows, six
   across on a desktop and wrapping gracefully below that. */
.pbars{padding:.4rem .7rem .38rem .65rem;border-left:3px solid var(--tc);
  border-radius:0 5px 5px 0;background:var(--panel-2);}
/* Two explicit rows of five, so the columns line up between them instead of
   reflowing to whatever the width allows. */
.pbrow{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:0 1.1rem;}
.hv-det-pad{padding:0 !important;border-top:0 !important;background:none;}
/* Columns measured against their real content rather than guessed, so the bar
   can start as far left as the text actually allows.
   The value is LEFT-aligned and sits tight against its own label: a
   right-aligned number in a fixed cell pushes a short value like "1.0" away
   from the title it belongs to and strands the bar further right again.
   The two constraints were "PFPG", which needs 33px here and was overflowing
   a 28px cell, and the TS% value, which needed 41px only because it repeated
   the "%" its own label already carries. Dropping that suffix is what let the
   whole group move left instead of right. */
.bar{display:grid;grid-template-columns:33px 30px 1fr 30px;align-items:center;
  gap:.2rem;font-size:.72rem;font-variant-numeric:tabular-nums;line-height:1.6;}
.bar i{font-style:normal;color:var(--fg-5);font-size:.9em;letter-spacing:0;}
.bar b{font-weight:650;text-align:left;}
.bar u{text-decoration:none;color:var(--fg-5);font-size:.88em;text-align:right;}
.trk{height:4px;background:var(--panel-line);border-radius:2px;overflow:hidden;}
.fil{display:block;height:100%;background:var(--tc);border-radius:2px;}
.hv-table-wrap{overflow:auto;border:1px solid var(--panel-line);border-radius:10px;
  background:var(--panel-solid);box-shadow:var(--shadow-card);
  margin:0.7rem 0 1.7rem;display:block;}
table.hv-table{width:100%;border-collapse:collapse;font-size:0.85rem;
  font-variant-numeric:tabular-nums;}
.hv-table thead th{position:sticky;top:0;z-index:1;background:var(--panel-2);
  color:var(--fg-4);text-transform:uppercase;font-size:0.68rem;letter-spacing:0.04em;
  font-weight:700;padding:0.6rem 0.7rem;cursor:pointer;white-space:nowrap;
  border-bottom:2px solid var(--panel-line);user-select:none;}
.hv-table thead th:hover{color:var(--fg-2);}
.hv-table thead th:focus-visible{outline:2px solid var(--accent-red);outline-offset:-2px;}
.hv-table thead th .sort-ind{margin-left:0.15em;font-size:0.85em;color:var(--accent-red);}
.hv-table tbody td{padding:0.5rem 0.7rem;color:var(--fg-2);
  border-bottom:1px solid var(--hairline-soft);white-space:nowrap;}
/* Column alignment as classes (default left) so we don't stamp an inline
   text-align on all ~5k cells -- cuts the board payload by ~130KB. */
.hv-table td.tar,.hv-table th.tar{text-align:right;}
.hv-table td.tac,.hv-table th.tac{text-align:center;}
.hv-table tbody tr:nth-child(even) td{background:var(--row-tint);}
.hv-table tbody tr:hover td{background:var(--panel-hover);}  /* must follow zebra */
.hv-table tbody tr:last-child td{border-bottom:none;}
/* html_table(group_col=...): a rule above the first row of each group, e.g. each
   season on the Free Agent page when "Last played season matters" is on. */
.hv-table tbody tr.hv-grp-start:not(:first-child) td{border-top:2px solid var(--panel-line);}
/* Status / label chips inside table cells (and reused by page banners). */
.hv-chip{display:inline-block;padding:0.05rem 0.45rem;border-radius:999px;
  font-size:0.64rem;font-weight:800;letter-spacing:0.04em;border:1px solid currentColor;
  white-space:nowrap;vertical-align:middle;}
/* The season a Barrett Score came from, shown only on a row that fell back to
   an earlier season than the column header names. Muted on --fg5, the same
   token the Rosters depth chart uses for its own year tag, so it reads as an
   annotation rather than competing with the number. */
.hv-bsyr{margin-left:.25em;color:var(--fg5);font-weight:600;font-size:.82em}
.hv-chip.ufa{color:var(--gold);}
.hv-chip.rfa{color:var(--sky);}
.hv-chip.po{color:var(--purple);}
.hv-chip.to{color:var(--orange);}
/* Next $ cell: the TO/PO/RFA chip centred against the figure beside it.
   .hv-chip uses vertical-align:middle, which aligns the chip's box to the
   parent's BASELINE plus half an x-height -- not to the visual centre of the
   text. Measured on the live board, that put every chip 1.19px low against its
   own dollar figure. Flex centres the two boxes against each other, and it is
   scoped to this cell so the same chip elsewhere (Rosters, Trade Machine, the
   FA tabs) keeps the inline-baseline behaviour those layouts expect. */
.hv-table .hv-next{display:inline-flex;align-items:center;gap:0.3rem;}
.hv-chip.signed,.hv-chip.muted{color:var(--fg-5);border-color:var(--hairline);}
.hv-chip.max{color:var(--gold);border-radius:4px;font-size:0.6rem;
  padding:0 0.3rem;margin-right:0.35rem;}
/* Team-color dot (per-team background classes are emitted by the page). */
.tdot{display:inline-block;width:8px;height:8px;border-radius:50%;
  margin-right:0.4rem;background:var(--fg-5);vertical-align:baseline;}
/* Team abbreviation link to /team/<ABBR>: reads as plain text, reveals on hover. */
/* !important because Streamlit's own anchor rule outranks a bare class and
   painted these #0054a3, a light-theme link blue, inside table cells that were
   already the right colour. inherit is the intent: the team identity is carried
   by the coloured dot beside the name, not by the text. */
.hv-tlink{color:inherit !important;text-decoration:none;}
.hv-tlink:hover{color:var(--sky);text-decoration:underline;}
/* Phones. A wide table scrolls sideways inside its box, and on a 375px screen
   that put everything after the name off-screen with nothing to say whose row
   it was: the homepage board showed #, Player, Team, Pos and half the score,
   and Salary, Value and +/- sat 784px out. html_table() tags the table
   hv-sticky1 (its first column is the name) or hv-sticky2 ("#" then the name),
   and those columns stay frozen while the rest scrolls under them. Headers
   wrap, so a column is as wide as its numbers rather than its title ("2026-27
   BARRETT SCORE" took 150px over a five-character figure). The box is capped
   below the screen height, so a finger always has page to scroll with: at its
   desktop 760px the board was a scroll trap filling the whole phone. Frozen
   cells need an opaque fill (the zebra tint is translucent), so the tint is
   laid over the solid panel. Rank cells are a fixed width because the name
   column's left offset has to equal it. */
@media (max-width:760px){
  .hv-table-wrap{max-height:min(var(--hv-maxh,560px),70vh) !important;
    max-height:min(var(--hv-maxh,560px),70svh) !important;}
  .hv-table thead th{white-space:normal;vertical-align:bottom;line-height:1.2;
    padding:.5rem .5rem;}
  .hv-table tbody td{padding:.45rem .55rem;}
  .hv-sticky1 tr>:first-child:not([colspan]),
  .hv-sticky2 tr>:nth-child(-n+2):not([colspan]){position:sticky;z-index:2;}
  .hv-sticky1 tr>:first-child:not([colspan]),
  .hv-sticky2 tr>:first-child:not([colspan]){left:0;}
  .hv-sticky2 tr>:first-child:not([colspan]){box-sizing:border-box;width:2.6rem;
    min-width:2.6rem;max-width:2.6rem;padding-left:.4rem;padding-right:.35rem;}
  .hv-sticky2 tbody tr>td:first-child:not([colspan]){font-size:.78rem;}
  /* 1px under the rank cell's edge: the two frozen cells met at a fractional
     x (58.59px), and at 2x the seam left a one-device-pixel sliver of the
     scrolling columns showing through, a different glyph fragment per row */
  .hv-sticky2 tr>:nth-child(2):not([colspan]){left:calc(2.6rem - 1px);}
  .hv-sticky1 tbody tr>td:first-child:not([colspan]),
  .hv-sticky2 tbody tr>td:nth-child(2):not([colspan]){white-space:normal;
    min-width:6.5rem;box-shadow:inset -1px 0 0 var(--panel-line);}
  .hv-sticky-short.hv-sticky1 tbody tr>td:first-child:not([colspan]),
  .hv-sticky-short.hv-sticky2 tbody tr>td:nth-child(2):not([colspan]){min-width:0;
    white-space:nowrap;}
  .hv-sticky1 thead th:first-child,
  .hv-sticky2 thead th:nth-child(2){box-shadow:inset -1px 0 0 var(--panel-line);}
  .hv-sticky1 tbody tr:not(.hv-det-row)>td:first-child:not([colspan]),
  .hv-sticky2 tbody tr:not(.hv-det-row)>td:nth-child(-n+2):not([colspan]){
    background:var(--panel-solid);}
  .hv-sticky1 tbody tr:not(.hv-det-row):nth-child(even)>td:first-child:not([colspan]),
  .hv-sticky2 tbody tr:not(.hv-det-row):nth-child(even)>td:nth-child(-n+2):not([colspan]){
    background:linear-gradient(var(--row-tint),var(--row-tint)),var(--panel-solid);}
  .hv-sticky1 thead th:first-child,
  .hv-sticky2 thead th:nth-child(-n+2){z-index:3;}
}
/* The stat panel a tapped row opens (html_table(detail=...)) is a row spanning
   the whole table, two or three phone screens wide, with its ten bars five
   across that width, so a phone saw one or two of them. On a phone the panel
   is pinned to the visible part of the box, one screen wide, two bars across,
   beside the frozen rank column when there is one. (Its cell spans from the
   name column to the table's end, and a sticky box cannot leave its cell, so
   the lead cells stay: hidden, the cell stopped a column short and the panel
   slid off the screen once the table was swiped.) */
@media (max-width:760px){
  .hv-det-row>td>.pbars{position:sticky;left:0;box-sizing:border-box;
    width:calc(100vw - 2rem - 2px);}
  .hv-sticky2 .hv-det-row>td>.pbars{left:2.6rem;width:calc(100vw - 2rem - 2px - 2.6rem);}
  .pbrow{grid-template-columns:repeat(2,minmax(0,1fr));gap:.05rem .9rem;}
}
/* A phone on its side is wider than 760px but only ~390px tall, and there the
   board kept its 760px box: every swipe on it scrolled the table, not the
   page. The same cap, by height. */
@media (max-height:500px){
  .hv-table-wrap{max-height:min(var(--hv-maxh,560px),70vh) !important;
    max-height:min(var(--hv-maxh,560px),70svh) !important;}
}
</style>
"""

_HV_SORT_SCRIPT = """
<script>
(function () {
  var doc = window.parent.document;
  if (doc.__hvSortInit) return;
  doc.__hvSortInit = true;
  // One comparison for every sortable table, pure so the tests can run it. A
  // table built with html_table(group_col=...) passes its group values ga/gb:
  // groups always run newest first (descending), whatever the click, and the
  // clicked column only orders rows WITHIN a group. Without a group (ga is
  // undefined) this is the comparison every table always had.
  function hvCompare(av, bv, numeric, asc, ga, gb) {
    if (ga !== undefined && ga !== gb) return ga < gb ? 1 : -1;
    if (numeric) {
      av = parseFloat(av); bv = parseFloat(bv);
      /* An unknown (NaN, a blank) sorts LAST whichever way the column is
         clicked. As -Infinity it led every ascending sort, so a season's
         unpriced players topped "Most underpaid" on the first click. */
      if (isNaN(av) || isNaN(bv)) return isNaN(av) === isNaN(bv) ? 0 : (isNaN(av) ? 1 : -1);
      return asc ? av - bv : bv - av;
    }
    av = (av || '').toLowerCase(); bv = (bv || '').toLowerCase();
    /* an empty text cell (a dash: unknown) sorts last whichever way, too */
    if (!av || !bv) return !av === !bv ? 0 : (!av ? 1 : -1);
    return av < bv ? (asc ? -1 : 1) : av > bv ? (asc ? 1 : -1) : 0;
  }
  // Which rows start a group, given the group values in display order.
  function hvGroupStarts(vals) {
    return vals.map(function (v, i) { return i === 0 || v !== vals[i - 1]; });
  }
  function hvSort(th) {
    var tr = th.parentNode, table = th.closest('table'), tbody = table.querySelector('tbody');
    var idx = Array.prototype.indexOf.call(tr.children, th);
    var numeric = th.hasAttribute('data-num');
    var asc = th.getAttribute('data-dir') !== 'asc';
    var gattr = table.getAttribute('data-group');
    var gi = gattr === null ? -1 : parseInt(gattr, 10);
    Array.prototype.forEach.call(tr.children, function (o) {
      o.removeAttribute('data-dir');
      o.setAttribute('aria-sort', 'none');
      var s = o.querySelector('.sort-ind'); if (s) s.textContent = '';
    });
    th.setAttribute('data-dir', asc ? 'asc' : 'desc');
    th.setAttribute('aria-sort', asc ? 'ascending' : 'descending');
    var ind = th.querySelector('.sort-ind'); if (ind) ind.textContent = asc ? ' ▲' : ' ▼';
    // Expandable panels live in a sibling tr.hv-det-row. Sorting every tr
    // would scatter them away from their players and feed the comparator a
    // row whose cells carry no data-v, so each row is paired with its panel
    // first and the pair moves as one.
    var rows = Array.prototype.slice.call(
      tbody.querySelectorAll('tr:not(.hv-det-row)'));
    var pairs = rows.map(function (r) {
      var n = r.nextElementSibling;
      return [r, (n && n.className && n.className.indexOf('hv-det-row') >= 0) ? n : null];
    });
    function cellV(r, i) { var c = r.children[i]; return c ? c.getAttribute('data-v') : null; }
    pairs.sort(function (pa, pb) {
      var a = pa[0], b = pb[0];
      return hvCompare(cellV(a, idx), cellV(b, idx), numeric, asc,
                       gi >= 0 ? (cellV(a, gi) || '') : undefined,
                       gi >= 0 ? (cellV(b, gi) || '') : undefined);
    });
    pairs.forEach(function (pr) {
      tbody.appendChild(pr[0]);
      if (pr[1]) tbody.appendChild(pr[1]);
    });
    if (gi >= 0) {
      var starts = hvGroupStarts(pairs.map(function (pr) { return cellV(pr[0], gi) || ''; }));
      pairs.forEach(function (pr, i) { pr[0].classList.toggle('hv-grp-start', starts[i]); });
    }
  }
  doc.addEventListener('click', function (e) {
    var th = e.target.closest ? e.target.closest('.hv-table th[data-sortable]') : null;
    if (!th) return;
    hvSort(th);
  });
  doc.addEventListener('keydown', function (e) {
    if (e.key !== 'Enter' && e.key !== ' ' && e.key !== 'Spacebar') return;
    var th = e.target.closest ? e.target.closest('.hv-table th[data-sortable]') : null;
    if (!th) return;
    if (e.key !== 'Enter') e.preventDefault();  /* Space must not scroll the page */
    hvSort(th);
  });
})();
</script>
"""


_TEAM_PAGE_SET = None


def _team_page_set():
    """Set of current team abbreviations (from cache/team_pages.json), used to
    decide which team cells link to /Rosters. Cached; empty on any failure."""
    global _TEAM_PAGE_SET
    if _TEAM_PAGE_SET is None:
        import json
        try:
            p = Path(__file__).resolve().parent / "cache" / "team_pages.json"
            _TEAM_PAGE_SET = set(json.loads(p.read_text(encoding="utf-8"))["teams"].keys())
        except Exception:
            _TEAM_PAGE_SET = set()
    return _TEAM_PAGE_SET


def team_cell(v) -> str:
    """Team table cell: team-color dot + abbreviation, linked to that team's
    2026-27 roster. Points at /Rosters (a live page), not the PARKED
    /team/<ABBR> route, which 404s unless HV_TEAM_PAGES=1. Historical teams
    the roster page does not carry (NJN, SEA on the Legacy page) fall back to
    plain text. Returns raw HTML; use in a `raw` column."""
    ab = str(v)
    esc = html.escape(ab)
    escq = html.escape(ab, quote=True)
    dot = f'<span class="tdot tdot-{escq}"></span>'
    if ab in _team_page_set():
        return f'{dot}<a class="hv-tlink" href="/Rosters?team={escq}" target="_top">{esc}</a>'
    return f"{dot}{esc}"


def team_bar_color(team: str, lo: float = 0.22, hi: float = 0.48) -> str:
    """A team colour that stays visible on BOTH themes, hue preserved.

    Raw team colours cannot be used as a fill: LAL's purple sits at luminance
    0.049 and vanishes on the dark theme, Denver's gold at 0.611 and washes out
    on the light one. Blending toward white or black until the relative
    luminance lands between lo and hi keeps the colour recognisably the team's
    while guaranteeing it reads either way. One colour, not a per-theme pair,
    because the site's theme is a runtime toggle and the HTML is built once.
    """
    hexv = (TEAM_HEX.get(team) or "#888888").lstrip("#")
    if len(hexv) != 6:
        return "#888888"
    try:
        r, g, b = (int(hexv[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return "#888888"

    def _lum(rr, gg, bb):
        def ch(c):
            c = c / 255.0
            return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
        return 0.2126 * ch(rr) + 0.7152 * ch(gg) + 0.0722 * ch(bb)

    for _ in range(24):
        L = _lum(r, g, b)
        if L < lo:
            r, g, b = (round(c + (255 - c) * 0.12) for c in (r, g, b))
        elif L > hi:
            r, g, b = (round(c * 0.88) for c in (r, g, b))
        else:
            break
    return f"#{r:02x}{g:02x}{b:02x}"


def _css_len(v) -> str:
    """A max-height value for the table wrapper: px for a number, verbatim for a
    string. Only our own literals reach this, never a request value."""
    return v if isinstance(v, str) else f"{v}px"


# html_table: the column names that mark a row's identity, which a phone keeps
# frozen while the rest of a wide table scrolls, and the rank columns that may
# precede one. Lower-cased; matched against the column name, not the header.
_STICKY_NAMES = frozenset({"player", "team", "season", "name"})
_STICKY_RANKS = frozenset({"#", "rk", "rank"})


def html_table(df, *, formatters=None, styles=None, aligns=None,
               numeric=None, helps=None, height=560, row_style=None,
               max_rows=1000, raw=None, detail=None, detail_col=None,
               group_col=None, hidden=None):
    """Render a DataFrame as a themed, sortable HTML table (follows light/dark).

    formatters: {col: value -> display str}          (default str(value))
    styles:     {col: (value, row_dict) -> css str}  e.g. 'color:var(--value-good)'
    aligns:     {col: 'left'|'right'|'center'}        (default left)
    numeric:    iterable of cols sorted by raw numeric value
    helps:      {col: tooltip text}                   (header title=)
    row_style:  row_dict -> css str for the <tr> (e.g. peak-season highlight)
    group_col:  a column whose groups never mix under click-to-sort: rows stay
                in DESCENDING order of its sort value (newest season first)
                and the clicked column orders rows WITHIN each group, either
                direction. Pass df already in that order; a divider marks
                where each group starts. The Free Agent page's "Last played
                season matters" switch (Barrett, 2026-12-06).
    height:     the wrapper's CSS max-height. An int is pixels; a STRING is used
                verbatim, so a call site can pass "calc(100vh - 160px)" and get a
                box bounded by the SCREEN instead of by a row count. Prefer the
                string form for any table whose length varies with a filter: a
                pixel height derived from len(df) has to predict the rendered row
                height, and when it predicts low the box keeps a few pixels of
                scroll that serve no purpose. Left unbounded the header would
                stop sticking, because position:sticky resolves against this
                wrapper's scrollport and the wrapper needs overflow:auto for the
                wide tables to scroll sideways.
    max_rows:   cap rendered rows (native grids virtualise; raw HTML doesn't, so
                very long tables would bloat the DOM). A note row flags the cap.
    raw:        iterable of cols whose FORMATTED value is trusted HTML and rendered
                unescaped (e.g. an <a> player link built by our own formatter —
                never user input). All other columns stay escaped.
    detail:     row_dict -> trusted HTML, or None/"" for no panel. The cell named
                by detail_col becomes a <details> whose summary is that cell's
                normal content, so clicking the row opens the panel underneath it.
    detail_col: which column carries the disclosure (default: the first).
    hidden:     columns carried in the row dict `styles`, `formatters` and
                `detail` see, but never drawn (a row's PLAYER_ID, for a panel
                that has to tell two players of one name apart).

    The panel is plain <details>, deliberately. This table renders through
    st.markdown, which strips <script>, and a components.html iframe is not an
    option here: on a Render cold start the iframe serves the app HOMEPAGE
    instead of the component. <details> needs no JavaScript and no round trip,
    so the panel opens instantly instead of costing a rerun per click.
    """
    import html
    formatters = formatters or {}
    styles = styles or {}
    aligns = aligns or {}
    numeric = set(numeric or [])
    helps = helps or {}
    raw = set(raw or [])
    _hidden = set(hidden or ())
    cols = [c for c in df.columns if c not in _hidden]

    _acl = {"right": ' class="tar"', "center": ' class="tac"'}   # left is default
    # Which columns a phone keeps frozen while the rest scrolls (HV_TABLE_CSS,
    # max-width 760px): the row's NAME, and the "#" before it when there is one.
    # One class on the <table> rather than a class on ~5k cells.
    _lc = [str(c).strip().lower() for c in cols]
    _sticky = ""
    if _lc and _lc[0] in _STICKY_NAMES:
        _sticky = " hv-sticky1"
    elif len(_lc) > 1 and _lc[0] in _STICKY_RANKS and _lc[1] in _STICKY_NAMES:
        _sticky = " hv-sticky2"
    # a frozen team or season column is short text ("MEM", "2003-04"): it does
    # not need the name column's 6.5rem floor, which cost a phone ~50px
    if _sticky and _lc[0 if _sticky == " hv-sticky1" else 1] in ("team", "season"):
        _sticky += " hv-sticky-short"
    _gi = cols.index(group_col) if (group_col is not None and group_col in cols) else None
    _gattr = f' data-group="{_gi}"' if _gi is not None else ""
    _prev_group = object()
    head = []
    for c in cols:
        al = aligns.get(c, "left")
        num = ' data-num="1"' if c in numeric else ""
        # A tip may span lines, but the table goes out through st.markdown, where
        # a BLANK line ends a raw-HTML block: "\n\n" inside a title would cut the
        # table in two at that header. &#10; is the same line break to the
        # browser and is no line at all to the markdown parser.
        tip = (f' title="{html.escape(str(helps[c]), quote=True).replace(chr(10), "&#10;")}"'
               if c in helps else "")
        head.append(
            f'<th data-sortable="1" tabindex="0" scope="col" aria-sort="none"'
            f'{num}{tip}{_acl.get(al, "")}>'
            f'{html.escape(str(c))}<span class="sort-ind"></span></th>'
        )
    n_total = len(df)
    df_view = df.head(max_rows) if (max_rows and n_total > max_rows) else df
    rows_html = []
    _detail_html = ""
    for _, row in df_view.iterrows():
        rd = row.to_dict()
        tds = []
        for c in cols:
            v = rd[c]
            # NaN-/type-safe: a formatter raising on one cell (e.g. int(NaN) on
            # sparse historical data) must not blow up the whole table.
            if c in formatters:
                try:
                    _fmt = formatters[c]
                    # Row-aware formatters: a 2-arg callable gets (value, row_dict) —
                    # lets display text depend on other columns (e.g. "(Max)" prefix)
                    # without affecting the numeric sort value.
                    if getattr(_fmt, "__code__", None) is not None and _fmt.__code__.co_argcount >= 2:
                        disp = _fmt(v, rd)
                    else:
                        disp = _fmt(v)
                except Exception:
                    disp = ""
            elif v is None or (isinstance(v, float) and v != v):
                disp = ""
            else:
                disp = str(v)
            al = aligns.get(c, "left")
            stl = styles[c](v, rd) if c in styles else ""
            # Sort/filter key: raw numeric for numeric cols; plain TEXT for HTML
            # (raw) cols -- storing the full markup bloated data-v AND made the
            # column sort on its tags instead of the name.
            if c in numeric:
                # A cell that SHOWS a dash or nothing is unknown, and sorts
                # last like NaN (hvCompare): an unpriced salary is 0 in the
                # data, and as data-v 0 it led every ascending Salary sort.
                sv = "" if disp.strip() in ("", "—") else v
            elif c in raw:
                sv = re.sub(r"<[^>]+>", "", disp)
            else:
                sv = disp
            if c not in numeric and str(sv).strip() == "—":
                sv = ""                    # a text dash is unknown too: last both ways
            style_attr = f' style="{stl}"' if stl else ""
            cell = disp if c in raw else html.escape(disp)
            if detail is not None and c == (detail_col or cols[0]):
                try:
                    _detail_html = detail(rd)
                except Exception:
                    _detail_html = ""
                if _detail_html:
                    # The <details> holds ONLY the summary. Its body goes in a
                    # sibling <tr> spanning every column, revealed by :has().
                    # Nested in the cell it was confined to the Player column,
                    # about 200px, so an open row was tall on the left and
                    # empty across the other twelve cells.
                    cell = (f'<details class="hv-row-det"><summary>{cell}'
                            f'</summary></details>')
            tds.append(
                f'<td data-v="{html.escape(str(sv), quote=True)}"'
                f'{_acl.get(al, "")}{style_attr}>{cell}</td>'
            )
        rstyle = row_style(rd) if row_style else ""
        gcls = ""
        if _gi is not None:
            _g = str(rd.get(group_col))
            if _g != _prev_group:
                gcls = ' class="hv-grp-start"'
            _prev_group = _g
        tr_open = (f'<tr{gcls} style="{rstyle}">' if rstyle else f"<tr{gcls}>")
        rows_html.append(tr_open + "".join(tds) + "</tr>")
        if detail is not None and _detail_html:
            # Empty cells for every column BEFORE the disclosure, then one
            # spanning the rest. That aligns the panel with the player's name
            # whatever width the "#" column happens to take, rather than
            # guessing a padding value that drifts when the column resizes.
            _lead = cols.index(detail_col) if (detail_col in cols) else 0
            _pad = "".join('<td class="hv-det-pad"></td>' for _ in range(_lead))
            rows_html.append(
                f'<tr class="hv-det-row">{_pad}'
                f'<td colspan="{len(cols) - _lead}">{_detail_html}</td></tr>')
        _detail_html = ""
    if max_rows and n_total > max_rows:
        rows_html.append(
            f'<tr><td colspan="{len(cols)}" style="text-align:center;'
            f'color:var(--fg-5);font-style:italic;padding:0.6rem">'
            f'Showing top {max_rows:,} of {n_total:,} rows</td></tr>'
        )
    _table = (f'<div class="hv-table-wrap" style="max-height:{_css_len(height)};'
              f'--hv-maxh:{_css_len(height)}">'
              f'<table class="hv-table{_sticky}"{_gattr}><thead><tr>{"".join(head)}</tr></thead>'
              f'<tbody>{"".join(rows_html)}</tbody></table></div>')
    # A FRESH table whenever its content changes. The click-to-sort script moves
    # rows around in the page; Streamlit then patches the rows it remembers BY
    # POSITION, so a header click followed by any filter change left the new rows
    # scrambled (#1, #2, #4, #3, #10, #15 on the Free Agent class board, 12-06)
    # with a stale sort arrow. An element whose NAME carries the content's hash
    # is a different element to React once the content changes, so the old rows
    # are thrown away instead of patched; unchanged content keeps the same name,
    # so a sort survives reruns that change nothing. display:contents gives it no
    # box, and the wrap and table inside are exactly as before (app.py styles
    # `.hv-table-wrap > table`). The outer div keeps the markdown HTML block a
    # block: it must open with a known block tag.
    # A phone cannot hover a header, and a tap on one sorts the table, so the
    # column notes in `helps` never reached it. The same notes, as a short legend
    # under the table, shown only where there is no hover (.hv-touch-only);
    # a desktop keeps its header tooltips. Whitespace is collapsed because a
    # blank line would end this markdown HTML block, and a dollar sign becomes
    # an entity so nothing reads as math.
    _legend = ""
    _notes = [(c, " ".join(str(helps[c]).split())) for c in cols if c in helps]
    if _notes:
        _legend = ('<div class="hv-touch-only hv-board-legend hv-tbl-legend">'
                   + "<br>".join(f"<b>{html.escape(str(c))}</b>: "
                                 f"{html.escape(t).replace('$', '&#36;')}" for c, t in _notes)
                   + "</div>")
    _tag = "hv-t-" + hashlib.md5(_table.encode("utf-8")).hexdigest()[:12]
    st.markdown(f'<div class="hv-tbl-host"><{_tag} style="display:contents">{_table}</{_tag}>'
                f'{_legend}</div>',
                unsafe_allow_html=True)


def stat_cards(items):
    """Render a row of colour-accented summary stat cards (themed light/dark).

    items: list of (label, value, color_css[, sub]) tuples, where color_css is
    a token like 'var(--accent-teal)'. Optional 4th element is a small sub-line.
    """
    import html
    out = []
    for it in items:
        label, value, color = it[0], it[1], it[2]
        sub = it[3] if len(it) > 3 else ""
        sub_html = f'<div class="hv-stat-s">{html.escape(str(sub))}</div>' if sub else ""
        out.append(
            f'<div class="hv-stat" style="--c:{color}">'
            f'<div class="hv-stat-v">{html.escape(str(value))}</div>'
            f'<div class="hv-stat-l">{html.escape(str(label))}</div>{sub_html}</div>'
        )
    st.markdown(f'<div class="hv-stats">{"".join(out)}</div>', unsafe_allow_html=True)


COMMON_CSS = """

<style>
    /* Theme tokens (:root) are injected separately by inject_theme() so the
       home page (which doesn't use this stylesheet) shares one source of
       truth. COMMON_CSS just *references* the tokens (var(--...)). */

    /* Trim the page side padding. Streamlit's default is a hefty 5rem each
       side, which wastes width on wide screens; .main no longer matches the
       1.51 DOM, so target the testid too. (Top padding is handled below.) */
    .main .block-container,
    [data-testid="stMainBlockContainer"] {
        padding-left: 2.5rem !important;
        padding-right: 2.5rem !important;
        max-width: 100%;
    }
    /* iOS Safari enlarges text on its own when a phone turns sideways; pin it
       so a landscape phone reads the same sizes as a portrait one. */
    html { -webkit-text-size-adjust: 100%; text-size-adjust: 100%; }
    /* Phones. That 2.5rem gutter took 80px of a 375px screen, leaving every
       inner page 295px of content while the homepage (app.py, 1rem under
       900px) had 343. Streamlit's 2.75rem title ran "NBA Contract Value
       Rankings" to three lines and filled half the first screen, and the
       1.7rem stack gap below spaced a phone page out like a desktop one. */
    @media (max-width: 640px) {
        .main .block-container,
        [data-testid="stMainBlockContainer"] {
            padding-left: 1rem !important;
            padding-right: 1rem !important;
        }
        [data-testid="stHeading"] h1,
        [data-testid="stMarkdownContainer"] h1 {
            font-size: 2rem !important;
            line-height: 1.15 !important;
        }
        /* A spacer column ([1, 2.6, 1] around the homepage search) holds
           nothing, but stacked on a phone it still costs a row gap each. */
        [data-testid="stColumn"]:not(:has([data-testid="stElementContainer"])) {
            display: none;
        }
    }
    /* A touch more vertical breathing room between stacked elements (the
       toggle wrappers keep their own gap:0 !important and are unaffected). */
    [data-testid="stVerticalBlock"] { gap: 1.7rem; }
    /* Phones space a page tighter. This has to FOLLOW the rule above: placed
       in the phone block earlier in the sheet it lost to it at equal
       specificity and never applied (caught by the 2026-12-10 audit). */
    @media (max-width: 640px) {
        [data-testid="stVerticalBlock"] { gap: 1.15rem; }
    }
    /* The expander is a bordered "box" with no margin of its own, so whatever
       follows (e.g. the Season selector) sits flush against it. Give it clear
       separation below. */
    [data-testid="stExpander"] { margin-bottom: 1.6rem; }
    #MainMenu { visibility: hidden; }
    header { visibility: hidden; }
    footer { visibility: hidden; }
    [data-testid="stToolbar"]        { display: none !important; }
    [data-testid="stDecoration"]     { display: none !important; }
    [data-testid="stStatusWidget"]   { display: none !important; }
    [data-testid="stAppViewerBadge"] { display: none !important; }
    [data-testid="stBottom"]         { display: none !important; }
    [data-testid="stSidebarNav"]     { display: none !important; }
    [data-testid="stSidebar"]        { display: none !important; }
    section[data-testid="stSidebar"] { display: none !important; }

    /* Fixed top nav bar */
    .top-nav {
        position: fixed;
        top: 0; left: 0; right: 0;
        z-index: 9999;
        display: flex;
        align-items: center;
        gap: 0.25rem;
        padding: 0 1.5rem;
        height: 3rem;
        background: var(--bg-nav);
        border-bottom: 1px solid var(--nav-border);
        flex-wrap: nowrap;
    }
    .top-nav a {
        text-decoration: none;
        padding: 0.3rem 0.85rem;
        border-radius: 20px;
        font-size: 0.82rem;
        font-weight: 600;
        color: var(--fg-3);
        border: 1px solid transparent;
        transition: all 0.15s;
        white-space: nowrap;
    }
    .top-nav a:hover { border-color: var(--accent-red); color: var(--fg-1); text-decoration: none; }
    .top-nav a.active { background: var(--accent-red); border-color: var(--accent-red); color: #fff; }
    .top-nav .home-link {
        color: var(--fg-6);
        font-size: 0.82rem;
        font-weight: 500;
        padding: 0.3rem 0.7rem;
        margin-right: 0.25rem;
        border: none;
    }
    .top-nav .home-link:hover { color: var(--fg-1); border: none; }
    .top-nav .divider { color: var(--nav-divider); font-size: 0.75rem; margin: 0 0.1rem; user-select: none; }

    /* Player search: in the nav's own flex row, so it sits flush against the
       last section link. The dropdown is absolutely positioned off the box, so
       it overflows the bar instead of being clipped by it. */
    .hv-ns { position: relative; margin-left: 0.9rem; display: flex; }
    .hv-ns > input {
        width: 210px;
        background: var(--panel-solid);
        color: var(--fg-1);
        border: 1px solid var(--nav-border);
        border-radius: 20px;
        padding: 0.28rem 0.85rem;
        font-size: 0.8rem;
        font-family: inherit;
        transition: border-color 0.15s, width 0.15s;
    }
    .hv-ns > input::placeholder { color: var(--fg-6); }
    .hv-ns > input:focus { outline: none; border-color: var(--accent-red); width: 250px; }
    #hv-ns-list {
        position: absolute;
        top: calc(100% + 8px); left: 0;
        width: 310px;
        z-index: 10002;
        background: var(--panel-solid);
        border: 1px solid var(--panel-line);
        border-radius: 12px;
        box-shadow: 0 14px 38px rgba(0,0,0,0.28);
        padding: 0.3rem;
    }
    #hv-ns-list[hidden] { display: none; }
    /* the rows are anchors sitting inside .top-nav, and `.top-nav a` outranks a
       bare class, so these are scoped under the list id to win the cascade --
       otherwise the rows inherit the nav pill's padding, 20px radius and hover
       border */
    #hv-ns-list .hv-ns-row {
        display: flex; align-items: center; gap: 0.55rem;
        padding: 0.3rem 0.4rem;
        border: 1px solid transparent;
        border-left: 3px solid transparent;
        border-radius: 9px;
        color: var(--fg-1);
        font-size: 0.82rem;
        font-weight: 400;
        text-decoration: none !important;
        cursor: pointer;
        white-space: normal;
    }
    #hv-ns-list .hv-ns-row:hover, #hv-ns-list .hv-ns-row.on {
        background: var(--panel-hover);
        border-color: transparent;
        border-left-color: var(--tc, var(--accent-red));
    }
    .hv-ns-face {
        width: 30px; height: 30px; border-radius: 50%; flex: 0 0 30px;
        object-fit: cover; object-position: top; background: var(--panel-2);
    }
    .hv-ns-who { flex: 1; min-width: 0; }
    .hv-ns-nm {
        display: block; font-size: 0.82rem; font-weight: 700; color: var(--fg-1);
        white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
    }
    .hv-ns-sub {
        display: flex; align-items: center; gap: 0.3rem;
        font-size: 0.68rem; color: var(--fg-4); white-space: nowrap;
    }
    .hv-ns-team {
        font-size: 0.62rem; font-weight: 800; letter-spacing: 0.02em;
        padding: 0 0.3em; border-radius: 4px; color: #fff;
        background: var(--tc, var(--fg-4));
    }
    .hv-ns-score { flex: 0 0 auto; text-align: right; font-variant-numeric: tabular-nums; }
    .hv-ns-bs { display: block; font-size: 0.8rem; font-weight: 800; color: var(--fg-2); line-height: 1.1; }
    .hv-ns-rk { display: block; font-size: 0.62rem; color: var(--fg-5); }
    .hv-ns-none { padding: 0.45rem 0.5rem; font-size: 0.76rem; color: var(--fg-5); }
    /* Below 1000px the links are tight, so the box becomes a round search
       button in the bar and opens as a full-width bar under it when tapped.
       It used to be hidden here outright, which left the homepage as the only
       place a phone could look a player up. Pure CSS on the same input, so the
       handler (_NAV_SEARCH_HANDLER) is unchanged. It stays open while results
       show (the :has() rule), because on a phone tapping a result can blur
       the input before the tap lands, and a bar that closed on blur would
       move the result out from under the finger. 16px text: anything smaller
       makes iOS Safari zoom the page on focus. */
    @media (max-width: 1000px) {
        .hv-ns { margin-left: 0.35rem; flex: 0 0 auto; }
        .hv-ns > input {
            width: 2.25rem; height: 2.25rem; padding: 0;
            border-radius: 50%; font-size: 16px;
            color: transparent; caret-color: transparent; cursor: pointer;
            background: var(--panel-solid) url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%238b93a7' stroke-width='2.4' stroke-linecap='round'%3E%3Ccircle cx='10.5' cy='10.5' r='6.5'/%3E%3Cpath d='M15.5 15.5 21 21'/%3E%3C/svg%3E") no-repeat center / 1.05rem;
        }
        /* !important: the theme's global input::placeholder colour is
           !important, so without it "Search" printed over the icon */
        .hv-ns > input::placeholder { color: transparent !important; }
        .hv-ns > input::-webkit-search-cancel-button { display: none; }
        .hv-ns > input:focus,
        .hv-ns:has(#hv-ns-list:not([hidden])) > input {
            position: fixed; top: 3.35rem; left: 0.6rem; right: 0.6rem;
            z-index: 10003; width: calc(100% - 1.2rem); height: 2.75rem;
            border-radius: 12px; padding: 0 0.9rem 0 2.5rem;
            color: var(--fg-1); caret-color: auto; cursor: text;
            background-position: 0.85rem center;
            border-color: var(--accent-red);
            box-shadow: 0 10px 30px rgba(0,0,0,0.25);
        }
        .hv-ns > input:focus::placeholder { color: var(--fg-6) !important; }
        #hv-ns-list {
            position: fixed; top: 6.45rem; left: 0.6rem; right: 0.6rem;
            width: auto; max-height: calc(100vh - 7.5rem); overflow-y: auto;
        }
        #hv-ns-list .hv-ns-row { min-height: 2.75rem; }
    }

    /* Second nav row: the tabs within the current section. Underline tabs, not
       pills, so the two rows never read as the same level of navigation. */
    .sub-nav {
        position: fixed;
        top: 3rem; left: 0; right: 0;
        z-index: 9998;
        display: flex;
        align-items: stretch;
        gap: 0.15rem;
        padding: 0 1.5rem;
        height: 2.4rem;
        background: var(--bg-nav);
        border-bottom: 1px solid var(--nav-border);
    }
    .sub-nav a {
        display: flex;
        align-items: center;
        text-decoration: none;
        padding: 0 0.75rem;
        font-size: 0.79rem;
        font-weight: 600;
        color: var(--fg-4);
        border-bottom: 2px solid transparent;
        transition: color 0.15s, border-color 0.15s;
        white-space: nowrap;
    }
    .sub-nav a:hover { color: var(--fg-1); text-decoration: none; }
    .sub-nav a.active { color: var(--fg-1); border-bottom-color: var(--accent-red); }

    /* ── Cross-link to the WNBA site, right-aligned inside the nav ────────────
       In the FLOW, not a third pinned element. Two controls are already pinned
       top-right (the brightness button at right:1rem and the Barrett Score help
       at right:3.1rem), and that pair was tuned by measurement: at 375px the
       help label already collided with "Front Office" and had to collapse to a
       "?". Pinning a third thing there would mean redoing that math and getting
       it wrong on some width nobody checked.
       As a flex item with margin-left:auto it sits at the right end of the bar
       and CANNOT overlap the section links, because flex will not let it. All it
       needs is padding to clear the two pinned controls above it. */
    .top-nav .cross-site {
        margin-left: auto;
        white-space: nowrap;
        font-weight: 600;
        color: var(--accent-red);
        border: 1px solid transparent;
    }
    .top-nav .cross-site:hover {
        color: var(--fg-1);
        border-color: var(--accent-red);
        text-decoration: none;
    }
    .top-nav .cross-short { display: none; }
    /* Reserve the right edge only when the link is actually rendered: 3.1rem to
       the help control plus its ~150px label, rounded up. */
    .top-nav.has-cross { padding-right: 13rem; }
    @media (max-width: 900px) {
        /* The full sentence stops fitting here; keep the destination, drop the
           pitch. */
        .top-nav .cross-long { display: none; }
        .top-nav .cross-short { display: inline; }
    }
    @media (max-width: 460px) {
        /* Below this the help control collapses to a "?", so the reserved strip
           shrinks with it. */
        .top-nav.has-cross { padding-right: 5rem; }
    }

    /* ── Responsive nav: keep the links clear of the pinned brightness button ──
       Only the theme button is pinned (position:fixed) top-right; reserve its
       narrow width so the tabs don't slide under it, and shrink the tabs as the
       viewport narrows. Playoff mode is rendered in-page, not pinned here. */
    .top-nav { padding-right: 3.5rem; }
    @media (max-width: 1100px) {
        .top-nav a, .top-nav .home-link {
            padding-left: 0.5rem; padding-right: 0.5rem; font-size: 0.78rem;
        }
        .sub-nav a { padding-left: 0.55rem; padding-right: 0.55rem; font-size: 0.76rem; }
    }
    @media (max-width: 940px) {
        .top-nav .divider { display: none; }
        .top-nav a, .top-nav .home-link {
            padding-left: 0.4rem; padding-right: 0.4rem; font-size: 0.73rem;
        }
    }
    @media (max-width: 870px) {
        .top-nav a, .top-nav .home-link {
            padding-left: 0.3rem; padding-right: 0.3rem; font-size: 0.67rem;
        }
    }
    /* Below ~760px even the shrunken links overflow and the rightmost ones
       clipped under the fixed theme button. Let the bar scroll sideways
       (hidden scrollbar) instead; the flex end-spacer guarantees the last
       link can scroll clear of the toggle even where a scroll container's
       trailing padding isn't honoured. */
    @media (max-width: 760px) {
        .sub-nav {
            overflow-x: auto;
            overflow-y: hidden;
            -webkit-overflow-scrolling: touch;
            scrollbar-width: none;
        }
        .sub-nav::-webkit-scrollbar { display: none; }
        .sub-nav a { padding-left: 0.45rem; padding-right: 0.45rem; font-size: 0.72rem; }
        .top-nav {
            overflow-x: auto;
            overflow-y: hidden;
            -webkit-overflow-scrolling: touch;
            scrollbar-width: none;
            padding-right: 4rem;
        }
        .top-nav::-webkit-scrollbar { display: none; }
        /* clearance for BOTH pinned controls (theme toggle + the score-help
           text button), so the last link can scroll out from under them */
        .top-nav::after { content: ""; flex: 0 0 13rem; }
    }
    /* Under 460px the help label is a "?" (see .st-key-score_help_nav), so the
       pinned controls cover only the last ~76px. The 13rem spacer above then
       made the bar scroll 130px into empty space on every phone, with all
       four links already in view. 4rem of padding plus 1rem still clears the
       controls whenever the links do overflow. */
    @media (max-width: 460px) {
        .top-nav::after { flex-basis: 1rem; }
        .sub-nav .sn-x { display: none; }
    }
    /* Touch screens: the nav pills are about 29px tall in a 48px bar, so a tap
       on the strip above or below one did nothing. An invisible ::before
       stretches each link's tap area to ~45px without changing the pill.
       And 16px in the nav search at any width: an iPad in landscape is wider
       than 1000px, where the box is 12.8px, and Safari zoomed on focus. */
    @media (pointer: coarse) {
        /* "> a": the section links only. The search results are anchors
           inside .top-nav too, and they need no help. */
        .top-nav > a { position: relative; }
        .top-nav > a::before { content: ""; position: absolute; inset: -8px -2px; }
        .hv-ns > input { font-size: 16px; }
    }
    /* Phones and short screens: the two header rows (86px) slide away while
       you scroll down and come back as soon as you scroll up. A landscape
       phone shows about 340px of page, so a header that never moved took a
       quarter of it. _NAV_HIDE_HANDLER sets html.hv-nav-up; it never does so
       while the nav search or the help popover is open. The shown state has
       NO transform on purpose: a transformed .top-nav becomes the containing
       block of the nav search, whose open input and list are position:fixed
       inside it. */
    @media (max-width: 760px), (max-height: 500px) {
        .top-nav, .sub-nav, .st-key-theme_nav_toggle, .st-key-score_help_nav {
            transition: transform 0.2s ease;
        }
        html.hv-nav-up .top-nav, html.hv-nav-up .sub-nav,
        html.hv-nav-up .st-key-theme_nav_toggle, html.hv-nav-up .st-key-score_help_nav {
            transform: translateY(-5.6rem);
        }
    }
    @media (prefers-reduced-motion: reduce) {
        .top-nav, .sub-nav, .st-key-theme_nav_toggle, .st-key-score_help_nav {
            transition: none;
        }
    }

    /* Pin the playoff-mode toggle to the top-right of the nav, just left of the
       brightness button. Only rendered (in an st.container(key=...)) on pages
       where playoff mode changes the content, so it's out of the way but handy. */
    .st-key-playoff_nav_toggle {
        position: fixed !important;
        top: 0.5rem !important;
        right: 3.75rem !important;
        z-index: 10001 !important;
        margin: 0 !important;
        padding: 0 !important;
        width: auto !important;
        background: transparent !important;
    }
    .st-key-playoff_nav_toggle [data-testid="stToggle"] {
        background: transparent;
        padding: 0;
    }
    /* Toggle label colour to match nav text */
    .st-key-playoff_nav_toggle label p {
        color: var(--fg-3) !important;
        font-size: 0.78rem !important;
        font-weight: 600 !important;
        margin: 0 !important;
    }
    .st-key-playoff_nav_toggle:hover label p { color: var(--fg-1) !important; }

    /* Theme (brightness) button, pinned to the far top-right of the nav,
       vertically centered within the 3rem-tall bar. */
    .st-key-theme_nav_toggle {
        position: fixed !important;
        top: 0 !important;
        height: 3rem !important;
        right: 1rem !important;
        z-index: 10001 !important;
        margin: 0 !important;
        padding: 0 !important;
        width: auto !important;
        background: transparent !important;
        display: flex !important;
        align-items: center !important;
    }
    /* Brightness icon button (moon in light, sun in dark), strip Streamlit's
       button chrome down to just the icon. */
    .st-key-theme_nav_toggle button {
        background: transparent !important;
        border: none !important;
        box-shadow: none !important;
        padding: 0 0.3rem !important;
        /* Full nav height + flex-center the icon, so it's vertically centered
           regardless of the wrapper chain (container align-items alone left the
           glyph pinned to the top). */
        height: 3rem !important;
        min-height: 3rem !important;
        display: flex !important;
        align-items: center !important;
        justify-content: center !important;
        line-height: 1 !important;
        font-size: 1.3rem !important;
        color: var(--fg-3) !important;
    }
    .st-key-theme_nav_toggle button [data-testid="stIconMaterial"] {
        font-size: 1.3rem !important;
    }
    .st-key-theme_nav_toggle button:hover { color: var(--fg-1) !important; background: transparent !important; }
    .st-key-theme_nav_toggle button:active,
    .st-key-theme_nav_toggle button:focus,
    .st-key-theme_nav_toggle button:focus-visible {
        box-shadow: none !important; background: transparent !important; color: var(--fg-1) !important;
    }

    /* Barrett Score help popover, pinned just left of the theme button and
       styled to sit on the nav's baseline like another nav item. */
    .st-key-score_help_nav {
        position: fixed !important;
        top: 0 !important;
        height: 3rem !important;
        right: 3.1rem !important;
        z-index: 10001 !important;
        margin: 0 !important;
        padding: 0 !important;
        width: auto !important;
        background: transparent !important;
        display: flex !important;
        align-items: center !important;
    }
    /* Streamlit wraps the button in an extra popover div; make every layer of
       the chain full-height flex so the label centers on the 3rem bar. */
    .st-key-score_help_nav [data-testid="stPopover"] {
        height: 3rem !important;
        display: flex !important;
        align-items: center !important;
    }
    .st-key-score_help_nav button {
        background: transparent !important;
        border: none !important;
        border-radius: 20px !important;
        box-shadow: none !important;
        height: auto !important;
        min-height: 0 !important;
        padding: 0.3rem 0.85rem !important;
        display: flex !important;
        align-items: center !important;
        justify-content: center !important;
        line-height: 1.6 !important;
        color: var(--fg-3) !important;
    }
    .st-key-score_help_nav button p {
        font-size: 0.82rem !important;
        font-weight: 600 !important;
        line-height: 1.6 !important;
        white-space: nowrap !important;
    }
    /* Hide the popover button's dropdown caret (a raw svg, no testid); the
       label is the whole affordance. */
    .st-key-score_help_nav button svg,
    .st-key-score_help_nav button [data-testid="stIconMaterial"] { display: none !important; }
    .st-key-score_help_nav button:hover,
    .st-key-score_help_nav button:active,
    .st-key-score_help_nav button:focus,
    .st-key-score_help_nav button:focus-visible {
        box-shadow: none !important; background: transparent !important;
        color: var(--fg-1) !important;
    }
    .st-key-score_help_nav [data-testid="stPopoverBody"] { min-width: 320px; max-width: 380px; }
    /* Narrow desktop: shrink so the pinned label doesn't collide with the
       last nav links; under 760px the nav itself scrolls behind it. */
    @media (max-width: 1200px) {
        .st-key-score_help_nav button p { font-size: 0.72rem !important; }
        .st-key-score_help_nav { right: 2.8rem !important; }
    }
    /* Phones: the pinned label is ~150px wide and the nav links need ~229px,
       so under about 425px they overlap and "Front Office" renders straight
       through the help text. Measured: 375px and 390px collide, 430px clears
       by 5px. Collapse the label to a "?" rather than dropping the control,
       which keeps the explainer one tap away on every page. */
    @media (max-width: 460px) {
        /* 3.2rem, not 2.8: at 2.8 the "?" ended at x=330 and the theme
           button began at 329, so a thumb aimed at one hit the other */
        .st-key-score_help_nav { right: 3.2rem !important; }
        .st-key-score_help_nav button p { font-size: 0 !important; }
        .st-key-score_help_nav button p::after {
            content: "?"; font-size: 0.95rem; font-weight: 700; }
    }

    /* In-page Playoff-mode toggle (on the title row): push it to the right edge
       of its column so it lines up under the brightness button. The toggle's
       wrapper gets class .st-key-playoff_mode from its widget key. */
    .st-key-playoff_mode {
        display: flex !important;
        justify-content: flex-end !important;
    }

    /* Make the toggle's wrapper hierarchy vanish from layout entirely.
       display:contents removes an element from the box tree (its children
       render in its place); since our only child is position:fixed, no
       flow space is claimed. Apply to every ancestor that might wrap the
       keyed container so it doesn't matter which one Streamlit creates. */
    .element-container:has(.st-key-playoff_nav_toggle),
    [data-testid="element-container"]:has(.st-key-playoff_nav_toggle),
    [data-testid="stVerticalBlockBorderWrapper"]:has(.st-key-playoff_nav_toggle),
    [data-testid="stVerticalBlock"]:has(.st-key-playoff_nav_toggle):not(.st-key-playoff_nav_toggle),
    .element-container:has(.st-key-theme_nav_toggle),
    [data-testid="element-container"]:has(.st-key-theme_nav_toggle),
    [data-testid="stVerticalBlockBorderWrapper"]:has(.st-key-theme_nav_toggle),
    [data-testid="stVerticalBlock"]:has(.st-key-theme_nav_toggle):not(.st-key-theme_nav_toggle),
    .element-container:has(.st-key-score_help_nav),
    [data-testid="element-container"]:has(.st-key-score_help_nav),
    [data-testid="stVerticalBlockBorderWrapper"]:has(.st-key-score_help_nav),
    [data-testid="stVerticalBlock"]:has(.st-key-score_help_nav):not(.st-key-score_help_nav) {
        display: contents !important;
    }

    /* Belt-and-suspenders: zero out any remaining wrapper dimensions in
       case display:contents isn't enough on some browser. */
    .element-container:has(.st-key-playoff_nav_toggle),
    [data-testid="stVerticalBlockBorderWrapper"]:has(.st-key-playoff_nav_toggle),
    [data-testid="stVerticalBlock"]:has(.st-key-playoff_nav_toggle):not(.st-key-playoff_nav_toggle),
    .element-container:has(.st-key-theme_nav_toggle),
    [data-testid="stVerticalBlockBorderWrapper"]:has(.st-key-theme_nav_toggle),
    [data-testid="stVerticalBlock"]:has(.st-key-theme_nav_toggle):not(.st-key-theme_nav_toggle) {
        min-height: 0 !important;
        height: 0 !important;
        margin: 0 !important;
        padding: 0 !important;
        gap: 0 !important;
    }

    /* Page block-container top padding, clearing the fixed nav bar. Tuned by
       MEASURING the gap from the bar's bottom edge to the title's glyph tops,
       not by arithmetic: Streamlit's block offsets differ between one-row and
       two-row pages, so matching the padding does NOT match the visible gap.
       5.2rem lands 23px of clearance, the same as app.py's homepage and the
       same as render_nav()'s 8.6rem sub-nav override. Was 5.5rem (28px), which
       left section pages looking tighter than the rest of the site by
       comparison. Change these three together. */
    .main .block-container,
    section.main > .block-container,
    [data-testid="stMain"] .block-container,
    [data-testid="stMainBlockContainer"] {
        padding-top: 5.2rem !important;
    }

    /* Same trick for the components.html hide-badge iframe, height=0 in
       the call but Streamlit's component wrapper still claims default
       space. Narrow these selectors to height="0" iframes only so other
       components.html embeds (like the Search "Share this view" widget)
       still render. */
    [data-testid="stCustomComponentV1"]:has(iframe[height="0"]),
    [data-testid="stCustomComponentV1"] iframe[height="0"],
    [data-testid="stIFrame"] iframe[height="0"] {
        display: none !important;
    }
    .element-container:has(iframe[height="0"]) {
        display: contents !important;
        height: 0 !important;
        margin: 0 !important;
        padding: 0 !important;
    }

    /* ── Global typographic rhythm ────────────────────────────────────────
       Adds consistent breathing room sitewide between page titles, their
       captions, and the content blocks below. Without these, st.title sits
       flush against the next widget/section and st.caption sits flush
       against the title above it. */
    [data-testid="stHeading"]:has(h1) {
        margin-bottom: 0.85rem !important;
    }
    [data-testid="stCaptionContainer"],
    [data-testid="stCaption"] {
        margin-top: 0.45rem !important;
        margin-bottom: 0.7rem !important;
    }
    /* If a caption sits directly above a divider, tighten the gap below
       the caption so the divider hugs the line above it (not the section
       below). */
    [data-testid="stCaptionContainer"] + hr,
    [data-testid="stCaption"]          + hr {
        margin-top: 0.35rem !important;
    }
    /* Info / success / warning / error alerts get a touch of breathing
       room from whatever widget they sit beneath (e.g. the "X players
       indexed..." info box below the player multiselect on Search). */
    [data-testid="stAlert"],
    [data-testid="stAlertContainer"] {
        margin-top: 0.85rem !important;
    }

    /* Colour-accented stat cards (utils.stat_cards), themed summary metrics. */
    .hv-stats { display:flex; gap:0.7rem; flex-wrap:wrap; margin:0.3rem 0 0; padding:1rem 0 1.7rem; }
    .hv-stat {
        flex:1 1 0; min-width:120px; background:var(--panel-solid);
        border:1px solid var(--panel-line); border-top:3px solid var(--c);
        border-radius:10px; padding:0.85rem 0.7rem 0.75rem; text-align:center;
        box-shadow:var(--shadow-card); transition:transform .12s ease;
    }
    .hv-stat:hover { transform:translateY(-2px); }
    .hv-stat-v { font-size:1.7rem; font-weight:800; line-height:1.05; color:var(--c); }
    .hv-stat-l { font-size:0.68rem; text-transform:uppercase; letter-spacing:0.05em;
                 color:var(--fg-4); margin-top:0.4rem; font-weight:600; }
    .hv-stat-s { font-size:0.7rem; color:var(--fg-5); margin-top:0.2rem; }

    /* st.tabs labels, Streamlit's default inactive colour is a faint grey that
       disappears on the dark background. Bind to theme tokens so the inactive
       tabs stay legible (mid-grey) and the active one takes the brand red on
       both themes. Targets the tab buttons + their inner text node. */
    .stTabs [data-baseweb="tab-list"] button[role="tab"],
    .stTabs [data-baseweb="tab-list"] button[role="tab"] p {
        color: var(--fg-3) !important;
        font-weight: 600 !important;
    }
    .stTabs [data-baseweb="tab-list"] button[role="tab"]:hover,
    .stTabs [data-baseweb="tab-list"] button[role="tab"]:hover p {
        color: var(--fg-1) !important;
    }
    .stTabs [data-baseweb="tab-list"] button[role="tab"][aria-selected="true"],
    .stTabs [data-baseweb="tab-list"] button[role="tab"][aria-selected="true"] p {
        color: var(--accent-red) !important;
    }
    /* The active-tab underline highlight follows the brand red too. */
    .stTabs [data-baseweb="tab-highlight"] { background-color: var(--accent-red) !important; }
</style>
"""

# The nav is two rows: three sections across the top, and that section's own
# tabs underneath. Nine flat tabs had outgrown the bar (they overflowed below
# ~1100px), and "Rosters" next to "Rankings" told you nothing about which was
# about a team and which was about a player.
#
# Each section is (label, landing page, [(tab label, url), ...]). The landing
# page is where clicking the section header goes: the first tab.
# The words a phone drops from a sub-nav label (.sn-x, hidden under 460px). The
# Players row needed 414px, so on a 375px phone "Current Free Agents" was cut
# off and the row had to be swiped to find it; without these words all four
# fit. The full label stays the link's accessible name and the desktop text.
_SUB_NAV_DROP = {"Current Rankings": ("Current ", ""),
                 "Compare Players": ("", " Players"),
                 "Current Free Agents": ("Current ", "")}


def _sub_label(label: str) -> str:
    pre, post = _SUB_NAV_DROP.get(label, ("", ""))
    if not (pre or post):
        return label
    core = label[len(pre):len(label) - len(post)]
    # ONE inline wrapper: the sub-nav links are flex boxes, and a flex box makes
    # each run of text its own item and trims the spaces at its edges, so
    # without it the desktop read "CurrentRankings" and "ComparePlayers".
    return ('<span class="sn-l">' + (f'<span class="sn-x">{pre}</span>' if pre else "")
            + core + (f'<span class="sn-x">{post}</span>' if post else "") + "</span>")


_NAV_GROUPS = [
    ("Players", "/Rankings", [
        ("Current Rankings",    "/Rankings"),
        ("Compare Players",     "/Search"),
        ("Legacy",              "/Legacy"),
        ("Current Free Agents", "/Free_Agent_Class"),
        # Track Record tab removed -- page lives at /Track_Record_disabled.py
        # (kept at repo root for easy revival). Restore by moving the file back
        # into pages/ as Track_Record.py and re-adding the tab below.
        # ("Track Record",      "/Track_Record"),
    ]),
    ("Teams", "/Rosters", [
        ("Rosters",             "/Rosters"),
        ("Team Analysis",       "/Team_Analysis"),
        # Team Builder (Front Office) removed from users' view -- page lives at
        # /Team_Builder_disabled.py; its model also lives inside Contract
        # Predictor's team mode.
        # ("Team Builder",      "/Team_Builder"),
    ]),
    ("Front Office", "/Trade_Machine", [
        ("Trade Machine",       "/Trade_Machine"),
        ("Contract Predictor",  "/Contract_Predictor"),
        ("Redraft",             "/Redraft"),
        # Trades tab removed -- page lives at /Trades_disabled.py, and a backup
        # of the verdict-aware version is in Trades_backup.py at repo root.
        # Free Agency Sim removed -- /Free_Agency_Simulation_disabled.py.
    ]),
]

# flat (label, url) list, in nav order -- what scripts/build_static.py mirrors
_NAV_PAGES = [tab for _name, _home, tabs in _NAV_GROUPS for tab in tabs]

_PLAYOFF_HELP = (
    "Replace regular-season stats with postseason stats for the selected "
    "season(s). Salaries stay the same (one annual contract). Defense uses "
    "box-score fallback. Availability is based on each team's depth-of-run, "
    "so Finals MVPs outrank first-round stars with similar per-game production."
)

# ══════════════════════════════════════════════════════════════════════════════
# STREAMLIT-INTERNALS SELECTOR INDEX — check these after any Streamlit upgrade.
# The site's chrome reaches into Streamlit's private DOM (built against 1.51);
# none of these are public API and any release can break them. One checklist:
#
#   1. stLayoutWrapper :has() container targeting (app.py) — the homepage hub
#      quadrants and board pills are styled via
#      [data-testid="stLayoutWrapper"]:has(> .st-key-hub_q*) and
#      [data-testid="stVerticalBlock"]:has(> [data-testid="stLayoutWrapper"]
#      .st-key-board_view); 1.51 nests columns/fragments under stLayoutWrapper,
#      so if that wrapper is renamed or the nesting changes, the hub cards and
#      pills-to-table spacing silently lose their styling.
#   2. button[kind="pillsActive"] (app.py) — the active board-view pill keys off
#      the private `kind` attribute Streamlit stamps on st.pills buttons.
#   3. The hidden "Made with Streamlit" badge hack — three layers must all keep
#      working: the COMMON_CSS display:none rules ([data-testid=
#      "stAppViewerBadge"] / stBottom / stToolbar / stDecoration / ...), the
#      _HIDE_BADGE_SCRIPT MutationObserver below (removes [class*="viewerBadge"]
#      nodes — HASHED CSS-module class names, matched by prefix only), and the
#      height-0 iframe collapse rules in COMMON_CSS ([data-testid=
#      "stCustomComponentV1"]:has(iframe[height="0"]) etc.) that keep the badge/
#      sort/face-guard component iframes from leaving visible gaps.
#   4. data-testid + .st-key-* hooks throughout THEME_BASE_CSS / COMMON_CSS —
#      stMainBlockContainer, stVerticalBlock, stSidebar, stWidgetLabel, the
#      baseweb select/input internals, stTabs internals, and the keyed-container
#      pinning (.st-key-theme_nav_toggle / .st-key-playoff_nav_toggle). The
#      st.container(key=...) class is stable API, but the wrapper chain these
#      rules style against is not.
#
# After upgrading Streamlit: load the homepage + one subpage and verify (a) no
# sidebar/toolbar/badge flash, (b) hub quadrant cards styled, (c) board pills
# styled + active pill highlighted, (d) theme + playoff toggles pinned top-right,
# (e) tables still click-to-sort, (f) no stray empty iframe gaps.
# ══════════════════════════════════════════════════════════════════════════════
_HIDE_BADGE_SCRIPT = """
<script>
    function hideBadge() {
        try {
            const doc = window.parent.document;
            [
                '[data-testid="stAppViewerBadge"]',
                '[data-testid="stBottom"]',
                '[data-testid="stToolbar"]',
                '[data-testid="stStatusWidget"]',
                '[class*="viewerBadge"]',
                '[class*="ViewerBadge"]',
            ].forEach(sel => doc.querySelectorAll(sel).forEach(el => el.remove()));
        } catch(e) {}
    }
    hideBadge();
    new MutationObserver(hideBadge).observe(document.documentElement, { childList: true, subtree: true });
</script>
"""


# ══════════════════════════════════════════════════════════════════════════════
# HV visual kit — shared by the homepage and all pages (rails, team colors,
# headshots, sparklines). Emitted site-wide by render_page_chrome().
# ══════════════════════════════════════════════════════════════════════════════

# Team accent colors: rails, dots, rings, and low-alpha washes ONLY (never text,
# never a full background). Brightest recognizable color per team so an 8px dot
# reads on both the dark and light panel surfaces (navy/black brands swapped for
# their secondary: BKN/SAS silver, DEN/IND/NOP/UTA gold, MIN lake blue).
TEAM_HEX = {
    "ATL": "#E03A3E", "BOS": "#007A33", "BKN": "#8A8D8F", "CHA": "#00788C", "CHI": "#CE1141",
    "CLE": "#A31D3C", "DAL": "#0064B1", "DEN": "#FEC524", "DET": "#C8102E", "GSW": "#1D428A",
    "HOU": "#CE1141", "IND": "#FDBB30", "LAC": "#C8102E", "LAL": "#552583", "MEM": "#5D76A9",
    "MIA": "#B62435", "MIL": "#1E7A44", "MIN": "#236192", "NOP": "#B4975A", "NYK": "#F58426",
    "OKC": "#007AC1", "ORL": "#0077C0", "PHI": "#006BB6", "PHX": "#E56020", "POR": "#E03A3E",
    "SAC": "#5A2D81", "SAS": "#8A8D8F", "TOR": "#CE1141", "UTA": "#F9A01B", "WAS": "#E31837",
}

# The other half of each team's pair, for surfaces that need a primary AND a
# secondary (the Rosters view toggle). Teams whose real second colour is black
# or white get a charcoal instead: a pure black fill disappears in dark mode and
# a white one disappears in light.
TEAM_HEX_2 = {
    "ATL": "#C1D32F", "BOS": "#BA9653", "BKN": "#3A3A3A", "CHA": "#1D1160", "CHI": "#2E2E2E",
    "CLE": "#FDBB30", "DAL": "#B8C4CA", "DEN": "#0E2240", "DET": "#1D42BA", "GSW": "#FFC72C",
    "HOU": "#2E2E2E", "IND": "#002D62", "LAC": "#1D428A", "LAL": "#FDB927", "MEM": "#12173F",
    "MIA": "#F9A01B", "MIL": "#C9B072", "MIN": "#78BE20", "NOP": "#0C2340", "NYK": "#006BB6",
    "OKC": "#EF3B24", "ORL": "#C4CED4", "PHI": "#ED174C", "PHX": "#1D1160", "POR": "#2E2E2E",
    "SAC": "#63727A", "SAS": "#2E2E2E", "TOR": "#2E2E2E", "UTA": "#002B5C", "WAS": "#002B5C",
}

# The teams a past season was played for that no longer exist under that name,
# for surfaces that colour a season by its team (the Redraft board's all-time
# pool). Keyed by the codes the pooled board and Basketball-Reference write,
# plus CHB for the 2004-14 Charlotte Bobcats, whom both also wrote CHA (see
# team_identity). Colours: Wikipedia's Module:Sports color/basketball, the
# palette its NBA navboxes use, read 2026-12-10: each entry's first and third
# values (its second and fourth are text colours); black becomes TEAM_HEX_2's
# charcoal. The Capital Bullets (1973-74) have no entry there and take the
# Washington Bullets' red and blue, which they wore too. Two entries were
# wrong for the seasons the board holds and were replaced after a review
# against other sources the same day:
#   - BUF: the module's black and orange is the Braves' 1971-73 look; from
#     1973-74 to the move they wore Columbia blue and white with black
#     accents (Wikipedia, "Buffalo Braves"), so Columbia blue, Pantone 292
#     (Wikipedia, "Columbia blue", which lists the Braves), and charcoal.
#   - CHH: the module's #283A97 is a royal blue; the 1988-2002 Hornets were
#     teal and purple (Wikipedia, "Charlotte Hornets"), so its teal and the
#     purple #280071 (teamcolorcodes.com, Hornets logo colours 1988-2002).
# A team that changed only its colours under the same name keeps today's: the
# identity is the city and the name, not the uniform.
HIST_TEAM_HEX = {
    "BUF": "#69B3E7", "CAP": "#EA2A33", "CHB": "#E75300", "CHH": "#0391AB", "KCK": "#1D3D92",
    "KCO": "#1D3D92", "NJN": "#00285E", "NOH": "#0093B1", "NOJ": "#4C3262", "NOK": "#0093B1",
    "NYN": "#0C479D", "SDC": "#3E8EDE", "SEA": "#005830", "VAN": "#00AFAA", "WSB": "#EA2A33",
}
HIST_TEAM_HEX_2 = {
    "BUF": "#2E2E2E", "CAP": "#174BAA", "CHB": "#3D6085", "CHH": "#280071", "KCK": "#CF321F",
    "KCO": "#CF321F", "NJN": "#CE1141", "NOH": "#FDB927", "NOJ": "#EFC33D", "NOK": "#FDB927",
    "NYN": "#FA002C", "SDC": "#E24301", "SEA": "#FEC222", "VAN": "#96694C", "WSB": "#174BAA",
}
HIST_TEAM_NAMES = {
    "BUF": "Buffalo Braves", "CAP": "Capital Bullets", "CHB": "Charlotte Bobcats",
    "CHH": "Charlotte Hornets", "KCK": "Kansas City Kings", "KCO": "Kansas City-Omaha Kings",
    "NJN": "New Jersey Nets", "NOH": "New Orleans Hornets",
    "NOJ": "New Orleans Jazz", "NOK": "New Orleans/Oklahoma City Hornets",
    "NYN": "New York Nets", "SDC": "San Diego Clippers", "SEA": "Seattle SuperSonics",
    "VAN": "Vancouver Grizzlies", "WSB": "Washington Bullets",
}


def team_identity(code, season: str):
    """The team a season was played for, as the key TEAM_HEX or HIST_TEAM_HEX
    colours it by: the city and name it played under THAT season.

    Basketball-Reference's spellings of today's teams fold into the NBA's (PHO,
    CHO, BRK). Two codes mean different teams in different seasons, and both
    feeds write them the same way, so the season decides:
      - CHA through 2013-14 is the Charlotte Bobcats (CHB here); from 2014-15
        it is the Hornets, today's team. The 1988-2002 Hornets are CHH, and a
        CHA for one of their seasons is read as CHH too.
      - WAS through 1996-97 is the Washington Bullets (WSB): the NBA's feed
        writes WAS for their last season, Basketball-Reference WSB. A WAS for
        1973-74 is the Capital Bullets (CAP).
    NOH is NOT folded into NOP, as BBREF_TO_NBA folds it for rosters: the New
    Orleans Hornets and the Pelicans are one franchise but two teams here.
    None for a blank or a traded player's combined tag (2TM, TOT): those name
    no team, and utils.primary_team picks one from the stints.
    """
    c = str(code if code is not None else "").strip().upper()
    if not c or c in ("NAN", "NONE") or is_combined_team_code(c):
        return None
    c = {"PHO": "PHX", "CHO": "CHA", "BRK": "BKN"}.get(c, c)
    if c == "CHA" and season <= "2013-14":
        return "CHH" if season <= "2001-02" else "CHB"
    if c == "WAS" and season <= "1996-97":
        return "CAP" if season <= "1973-74" else "WSB"
    return c


def primary_team(stints):
    """The team a traded player's season belongs to: the one he played the most
    games for, then the most minutes, then the later stint. `stints` are dicts
    with team, g and mp, in the order he played them (data/traded_stints.csv
    keeps Basketball-Reference's order). A team he played for twice counts
    once, with both stints summed. None for no stints."""
    tot = {}
    for i, s in enumerate(stints):
        g, mp, _ = tot.get(s["team"], (0, 0.0, -1))
        tot[s["team"]] = (g + int(s.get("g") or 0), mp + float(s.get("mp") or 0), i)
    return max(tot, key=lambda t: tot[t]) if tot else None


def hex_rgba(h: str, alpha: float) -> str:
    """'#RRGGBB' -> 'rgba(r,g,b,a)'. Plotly and per-player CSS can't read theme
    tokens, so team tints are computed server-side from TEAM_HEX."""
    h = h.lstrip("#")
    return f"rgba({int(h[0:2], 16)},{int(h[2:4], 16)},{int(h[4:6], 16)},{alpha})"


def hex_darken(h: str, f: float = 0.72) -> str:
    h = h.lstrip("#")
    return "#" + "".join(f"{int(int(h[i:i + 2], 16) * f):02x}" for i in (0, 2, 4))


def hex_is_light(h: str) -> bool:
    h = h.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (0.299 * r + 0.587 * g + 0.114 * b) > 175


@st.cache_data(show_spinner=False)
def _headshot_id_map() -> dict:
    """normalize(name) -> nba.com player id. nba_api's static players table is a
    bundled offline json (no network); active players win name collisions.

    That table is frozen at the installed nba_api release, so everyone who
    reached the league after it had no id and no picture: the whole 2026 draft
    class and the late two-way signings, 79 of the 506 players on the 2026-27
    board on 2027-01-01. Names it does not know are filled from the committed
    pooled board (all_seasons_path(0), rebuilt by every nightly), whose
    PLAYER_ID is the same nba.com id, the newest season winning. A name the
    bundled table knows is never overridden, and its entries go in first, so a
    name that resolved before resolves to the same id. Two kinds of pool id
    are left out: the negative placeholders for players with no nba.com id
    (the 1979-92 Cliff Robinson), and an id the bundled table already gives
    ANOTHER name. The second is how a wrong id would show: a row the stat feed
    has not published yet takes its id from nba_api's first SUBSTRING match
    (_merge_provisional_box_scores), so a new "Al Bridges" would carry Mikal
    Bridges' id, and with it his face."""
    m = {}
    try:
        from nba_api.stats.static import players as _np
        for p in _np.get_players():
            k = normalize(p["full_name"])
            if k not in m or p.get("is_active"):
                m[k] = p["id"]
    except Exception:
        pass
    bundled_ids = set(m.values())
    try:
        pool = pd.read_parquet(all_seasons_path(0), columns=["PLAYER_ID", "Player", "Season"])
        pool["PLAYER_ID"] = pd.to_numeric(pool["PLAYER_ID"], errors="coerce")
        pool = pool[pool["PLAYER_ID"] > 0].sort_values("Season", ascending=False, kind="stable")
        for name, pid in zip(pool["Player"].astype(str), pool["PLAYER_ID"]):
            k, pid = normalize(name), int(pid)
            if k and k not in m and pid not in bundled_ids:
                m[k] = pid
    except Exception:
        pass
    return m


@st.cache_resource(show_spinner=False)
def _headshot_key_map() -> dict:
    """_headshot_id_map() under every exact-key variant name_keys() gives
    (suffix- and punctuation-insensitive). cache_resource, not cache_data:
    face_img runs once per row of a table and a 10,000-key copy per call
    would be the cost of the lookup."""
    out: dict = {}
    for nm, pid in _headshot_id_map().items():
        for k in name_keys(nm):
            out.setdefault(k, pid)
    return out


def face_img(name: str, css_class: str) -> str:
    """Lazy circular headshot <img> from the NBA CDN, or '' when the id is
    unknown. 404s hide themselves via the capture-phase guard in the chrome
    (Streamlit strips inline onerror= attributes)."""
    # A career label ("Eddie Johnson (1981-99)") is its own player's face, by
    # his id; by the name, both Eddie Johnsons wore one face.
    _career = _career_by_label().get(str(name))
    if _career is not None:
        pid = _career[1] if _career[1] > 0 else None
        if not pid:
            return ""
        return (f'<img class="{css_class}" loading="lazy" decoding="async" '
                f'src="https://cdn.nba.com/headshots/nba/latest/260x190/{pid}.png" alt="">')
    key = normalize(str(name))
    pid = _headshot_id_map().get(key)
    if not pid:
        # "Bobby Portis Jr." and "Terrence Shannon Jr" against the league
        # table's "Bobby Portis" and "Terrence Shannon Jr.": the exact-key
        # stage of the repo's name matcher (suffix and punctuation tolerant),
        # never its first-name prefix stage, which picks a modern namesake for
        # a historical player on the surfaces this also draws (Legacy, Search).
        km = _headshot_key_map()
        pid = next((km[k] for k in name_keys(key) if k in km), None)
    if not pid:
        return ""
    return (f'<img class="{css_class}" loading="lazy" decoding="async" '
            f'src="https://cdn.nba.com/headshots/nba/latest/260x190/{pid}.png" alt="">')


def spark_svg(scores: list, w: int = 72, h: int = 20) -> str:
    """Tiny inline career-shape polyline."""
    if not scores or len(scores) < 2:
        return ""
    lo, hi = min(scores), max(scores)
    rng = (hi - lo) or 1.0
    pts = " ".join(f"{i / (len(scores) - 1) * (w - 2) + 1:.1f},"
                   f"{h - 2 - (s - lo) / rng * (h - 4):.1f}"
                   for i, s in enumerate(scores))
    return (f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" style="vertical-align:middle">'
            f'<polyline points="{pts}" fill="none" stroke="var(--logo-sage)" '
            f'stroke-width="1.5" stroke-linejoin="round"/></svg>')


def render_rail(kicker: str, title: str, count: str | None = None, meta: str | None = None) -> None:
    """Ruled section header: red bar + title + optional count pill + right meta.

    The uppercase eyebrow (kicker) is intentionally NOT rendered -- Barrett
    removed the labels site-wide (2026-07-15), keeping the red rail. The
    parameter stays so call sites keep their labels for an easy restore.
    """
    bits = []
    bits.append(f'<span class="t">{html.escape(title)}</span>')
    if count:
        bits.append(f'<span class="n">{html.escape(count)}</span>')
    if meta:
        bits.append(f'<span class="meta">{html.escape(meta)}</span>')
    st.markdown(f'<div class="hv-rail">{"".join(bits)}</div>', unsafe_allow_html=True)


# Rail headers, mini headshots, and the 30 team-dot colors, site-wide.
HV_KIT_CSS = ("""
<style>
.hv-rail{display:flex;align-items:center;gap:.65rem;margin:0;padding:1.6rem 0 .7rem;}
.hv-rail::before{content:"";width:4px;height:1.05em;background:var(--accent-red);
    border-radius:2px;flex:0 0 auto;}
.hv-rail .k{font-size:.64rem;font-weight:800;letter-spacing:.11em;
    text-transform:uppercase;color:var(--fg-4);white-space:nowrap;}
.hv-rail .t{font-size:1.02rem;font-weight:800;color:var(--fg-1);white-space:nowrap;}
.hv-rail .n{font-size:.72rem;font-weight:700;color:var(--fg-4);background:var(--panel-2);
    border:1px solid var(--panel-line);border-radius:99px;padding:.1rem .55rem;
    font-variant-numeric:tabular-nums;white-space:nowrap;}
.hv-rail .meta{font-size:.72rem;color:var(--fg-4);white-space:nowrap;order:10;}
/* A rail that does not fit WRAPS: its meta drops to a second line. It used to
   be one unbreakable row, so on a 375px phone "97 underpaid · 84 overpaid by
   $5M+ vs projection" ran to x=526 and the whole Rankings page scrolled
   sideways (Team Analysis to 562, Free Agents to 404). The hairline is
   flex:1 from a zero basis, so it never forces a wrap and keeps line one. */
.hv-rail{flex-wrap:wrap;row-gap:.3rem;}
/* Text that stands in for a hover tooltip: shown only on a screen that cannot
   hover (a phone or tablet), so a desktop keeps its tooltips and sees nothing
   new. */
.hv-touch-only{display:none;}
@media (hover:none){.hv-touch-only{display:block;}}
/* A radar (Plotly polar) cancels a touch on its main drag layer even with
   dragmode off (measured 2026-12-10: the cartesian layer obeys dragmode, the
   polar .maindrag does not), so a swipe across a radar could not scroll the
   page. On a screen without hover that one layer lets touches through; the
   spoke labels already print each percentile and value as text. !important:
   Plotly writes pointer-events:all inline on the layer. */
@media (hover:none){.js-plotly-plot .polarlayer .draglayer .maindrag{pointer-events:none !important;}}
.hv-board-legend{font-size:.78rem;line-height:1.5;color:var(--fg-4);margin:-.6rem 0 .6rem;}
.hv-board-legend b{color:var(--fg-3);font-weight:700;}
.hv-tbl-legend{margin:-1.2rem 0 1.4rem;}
.hv-rail .meta{white-space:normal;}
@media (max-width:640px){.hv-rail .t{white-space:normal;min-width:0;}}
.hv-rail::after{content:"";flex:1;height:1px;background:var(--hairline);order:9;}
[data-testid="stMarkdownContainer"]:has(.hv-rail){margin-bottom:0 !important;}
.hv-mini-wrap{display:inline-block;width:24px;height:24px;border-radius:50%;
    background:var(--panel-2);margin-right:0.45rem;vertical-align:middle;
    overflow:hidden;flex:0 0 auto;}
img.hv-mini-face{width:24px;height:24px;border-radius:50%;object-fit:cover;
    object-position:center 15%;display:block;}
"""
    + "".join(f".tdot.tdot-{k}{{background:{v}}}" for k, v in TEAM_HEX.items())
    + "</style>")


# Hide headshots whose CDN image 404s. Runs from a components iframe as a
# capture-phase listener on the parent document (img error events don't bubble).
FACE_GUARD_SCRIPT = """
<script>
(function () {
    var doc = window.parent.document;
    if (doc.__hvFaceGuard) return;
    doc.__hvFaceGuard = true;
    doc.addEventListener('error', function (e) {
        var t = e.target;
        if (t && t.tagName === 'IMG' &&
            (t.classList.contains('fp-face') || t.classList.contains('hub-face') ||
             t.classList.contains('hv-mini-face'))) {
            t.style.display = 'none';
        }
    }, true);
})();
</script>
"""


def render_page_chrome() -> None:
    """One-call page chrome: COMMON_CSS + the hide-badge MutationObserver.

    Call this once near the top of every page right after st.set_page_config.
    Replaces ~20 lines of identical components.html + st.markdown boilerplate
    that used to be copy-pasted into every page. Adding new pages? Just call
    render_page_chrome() and you're done, no need to remember which iframe
    script to copy.
    """
    import streamlit.components.v1 as _components
    inject_theme()                       # tokens first — COMMON_CSS references them
    st.markdown(COMMON_CSS, unsafe_allow_html=True)
    st.markdown(HV_TABLE_CSS, unsafe_allow_html=True)
    st.markdown(HV_KIT_CSS, unsafe_allow_html=True)  # rails, mini faces, team dots
    _components.html(_HIDE_BADGE_SCRIPT, height=0)
    _components.html(_HV_SORT_SCRIPT, height=0)      # delegated click-to-sort
    _components.html(FACE_GUARD_SCRIPT, height=0)    # hide 404 headshots


_NAV_ROWS = None


def _nav_search_rows() -> str:
    """The search index as a JSON string, read once per process.

    Precomputed by scripts/build_nav_search.py: name, team, position, Barrett
    Score, league rank, headshot id. The nav renders on every page, so this
    must never cost model work.
    """
    global _NAV_ROWS
    if _NAV_ROWS is None:
        try:
            p = Path(__file__).resolve().parent / "cache" / "nav_search_v1.json"
            _NAV_ROWS = json.dumps(json.loads(p.read_text(encoding="utf-8"))["players"],
                                   separators=(",", ":"))
        except Exception:                       # never break the nav over this
            _NAV_ROWS = ""
    return _NAV_ROWS


# The box and its dropdown are ordinary markup in the MAIN document, so they
# sit in the nav's own flex row (flush against the last section link) and the
# dropdown can overflow the bar. Only the behaviour needs a component iframe:
# st.markdown strips <script>, so the iframe injects the handler into
# parent.document, the same reach render_page_chrome already uses for the
# badge. That also fixes navigation -- a component iframe is sandboxed without
# allow-top-navigation, so a click inside one cannot open the player page,
# while a script running in the parent just sets location.
_NAV_SEARCH_MARKUP = (
    '<div class="hv-ns">'
    '<input id="hv-ns-input" type="search" placeholder="Search a player" '
    'autocomplete="off" spellcheck="false" aria-label="Search a player" '
    'role="combobox" aria-expanded="false" aria-controls="hv-ns-list">'
    '<div id="hv-ns-list" role="listbox" hidden></div>'
    "</div>")


_NAV_SEARCH_HANDLER = """
(function(){
  if (window.__hvNavSearchOn) return;
  window.__hvNavSearchOn = true;

  // Navigation bridge for component iframes. Streamlit sandboxes them without
  // allow-top-navigation, so a link inside a component cannot open a page even
  // with target="_top" -- the click just does nothing. The component posts the
  // path instead and this listener, which runs in the parent, navigates.
  // Same-origin relative paths only, so a component can never redirect off-site.
  window.addEventListener("message", function(ev){
    var d = ev.data;
    if (!d || d.hv !== "go" || typeof d.url !== "string") return;
    if (d.url.charAt(0) !== "/" || d.url.charAt(1) === "/") return;
    window.location.href = d.url;
  });
  const P = __ROWS__, MAX = 7;
  // iOS Smart Punctuation types a curly apostrophe: fold it, or "De\'Aaron" and
  // "O\'Neale" find nobody on an iPhone (utils.name_search_mask does the same)
  const fold = s => s.normalize("NFKD").replace(/[\\u0300-\\u036f]/g, "")
    .replace(/[\\u2018\\u2019\\u02bc]/g, "\'").toLowerCase();
  for (const p of P) p._k = fold(p.n);
  const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g,
    c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  let items = [], cursor = -1;
  const inp = () => document.getElementById("hv-ns-input");
  const list = () => document.getElementById("hv-ns-list");

  function match(q){
    const k = fold(q.trim());
    if (!k) return [];
    const starts = [], later = [], rest = [];
    for (const p of P){
      const i = p._k.indexOf(k);
      if (i < 0) continue;
      (i === 0 ? starts : p._k[i-1] === " " ? later : rest).push(p);
    }
    return starts.concat(later, rest).slice(0, MAX);
  }

  function draw(){
    const el = list(); if (!el) return;
    if (!items.length){
      const typed = (inp().value || "").trim();
      el.innerHTML = typed ? '<div class="hv-ns-none">No player by that name.</div>' : "";
      el.hidden = !typed;
    } else {
      el.innerHTML = items.map(function(p, i){
        return '<a class="hv-ns-row' + (i === cursor ? " on" : "") + '" data-i="' + i + '"'
          + ' href="/?player=' + encodeURIComponent(p.n) + '"'
          + (p.c ? ' style="--tc:' + p.c + '"' : "") + '>'
          + (p.h ? '<img class="hv-ns-face" loading="lazy" alt="" src="https://cdn.nba.com/headshots/nba/latest/260x190/' + p.h + '.png">'
                 : '<span class="hv-ns-face"></span>')
          + '<span class="hv-ns-who"><span class="hv-ns-nm">' + esc(p.n) + '</span>'
          + '<span class="hv-ns-sub">' + (p.t ? '<span class="hv-ns-team">' + esc(p.t) + '</span>' : "")
          + esc(p.p || "") + '</span></span>'
          + '<span class="hv-ns-score"><span class="hv-ns-bs">' + p.s.toFixed(1) + '</span>'
          + '<span class="hv-ns-rk">#' + p.r + '</span></span></a>';
      }).join("");
      el.hidden = false;
    }
    inp().setAttribute("aria-expanded", String(!el.hidden));
  }

  function paint(){
    list().querySelectorAll(".hv-ns-row").forEach(function(el, i){
      el.classList.toggle("on", i === cursor);
    });
  }
  function close(){ const el = list(); if (el) el.hidden = true; cursor = -1; }

  document.addEventListener("input", function(ev){
    if (ev.target.id !== "hv-ns-input") return;
    items = match(ev.target.value); cursor = items.length ? 0 : -1; draw();
  });
  document.addEventListener("keydown", function(ev){
    if (ev.target.id !== "hv-ns-input") return;
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp"){
      if (!items.length) return;
      ev.preventDefault();
      cursor = (cursor + (ev.key === "ArrowDown" ? 1 : items.length - 1)) % items.length;
      paint();
    } else if (ev.key === "Enter"){
      ev.preventDefault();
      const p = items[cursor >= 0 ? cursor : 0];
      if (p) location.href = "/?player=" + encodeURIComponent(p.n);
    } else if (ev.key === "Escape"){ close(); ev.target.blur(); }
  });
  // rows are real anchors, so a click needs no handler; this only closes the
  // list when the click lands anywhere else
  document.addEventListener("mousedown", function(ev){
    if (!(ev.target.closest && ev.target.closest(".hv-ns"))) close();
  });
  document.addEventListener("mouseover", function(ev){
    const row = ev.target.closest && ev.target.closest(".hv-ns-row");
    if (row){ cursor = +row.dataset.i; paint(); }
  });
})();
"""


def _nav_search_script(rows: str) -> str:
    """Iframe payload that installs the search handler in the PARENT page.

    It injects a real <script> element rather than attaching listeners across
    the frame boundary, and the difference is not cosmetic: a component iframe
    is sandboxed without allow-top-navigation, so a callback belonging to the
    iframe cannot open the player page even though it can read and write the
    parent's DOM. Injected as an element, the same code runs in the parent's
    own realm, where setting location is an ordinary navigation.
    """
    handler = _NAV_SEARCH_HANDLER.replace("__ROWS__", rows or "[]")
    return (
        "<script>(function(){"
        "  var D = window.parent.document;"
        "  if (window.parent.__hvNavSearchInstalled) return;"
        "  window.parent.__hvNavSearchInstalled = true;"
        "  var el = D.createElement('script');"
        f" el.textContent = {json.dumps(handler)};"
        "  D.head.appendChild(el);"
        "})();</script>")


# Phones and short screens (2026-12-10): the header slides away on a scroll
# down and back on a scroll up, through COMMON_CSS's html.hv-nav-up rules.
# Streamlit scrolls section[data-testid="stMain"], never the document, and a
# scroll event does not bubble, so this is a capture-phase listener on the
# document that picks that section out. It counts a run of scrolling in one
# direction, so a slow drag (a few px an event) still adds up, and the top
# 90px always shows the bar. It never hides the bar while the nav search or the
# help popover is open, and focus moving into the bar (a keyboard) brings it
# back. Installed into the parent like the search handler, so it outlives the
# component iframe.
_NAV_HIDE_HANDLER = """
(function(){
  if (window.__hvNavHideOn) return;
  window.__hvNavHideOn = true;
  var R = document.documentElement.classList;
  var mq = window.matchMedia("(max-width: 760px), (max-height: 500px)");
  var BAR = ".top-nav, .sub-nav, .st-key-theme_nav_toggle, .st-key-score_help_nav";
  var last = 0, run = 0;
  function show(){ run = 0; R.remove("hv-nav-up"); }
  function busy(){
    return document.querySelector(
      '.hv-ns:focus-within, #hv-ns-list:not([hidden]), [data-testid="stPopoverBody"]');
  }
  document.addEventListener("scroll", function(ev){
    var s = ev.target;
    if (!s || !s.matches || !s.matches('section[data-testid="stMain"]')) return;
    var y = s.scrollTop, dy = y - last;
    last = y;
    if (!mq.matches || y < 90){ show(); return; }
    if ((dy > 0) !== (run > 0)) run = 0;
    run += dy;
    if (run > 12){ if (!busy()) R.add("hv-nav-up"); }
    else if (run < -12) show();
  }, true);
  document.addEventListener("focusin", function(ev){
    if (ev.target.closest && ev.target.closest(BAR)) show();
  });
  if (mq.addEventListener) mq.addEventListener("change", show);
})();
"""


def _nav_hide_script() -> str:
    """Iframe payload that installs _NAV_HIDE_HANDLER in the PARENT page."""
    return (
        "<script>(function(){"
        "  var D = window.parent.document;"
        "  if (window.parent.__hvNavHideInstalled) return;"
        "  window.parent.__hvNavHideInstalled = true;"
        "  var el = D.createElement('script');"
        f" el.textContent = {json.dumps(_NAV_HIDE_HANDLER)};"
        "  D.head.appendChild(el);"
        "})();</script>")


# ── Cross-link to SwishValue, the WNBA site ──────────────────────────────────
# Empty by default, and that is the point: swishvalue.com does not exist yet, and
# a nav link to a domain that does not resolve is worse than no link. Unset, this
# renders nothing at all. Set SWISHVALUE_URL in the Render dashboard the day the
# site goes live and the link appears on the next restart, with no deploy and so
# none of the ~45s of downtime a deploy costs this service.
SWISHVALUE_URL = os.environ.get("SWISHVALUE_URL", "").strip()

# Two labels because the nav is tight. The long one shows on a normal screen; CSS
# swaps to the short one below 900px, where the full sentence would push the
# section links under the pinned controls.
SWISHVALUE_LABEL = os.environ.get("SWISHVALUE_LABEL", "Need more hoops? WNBA")
SWISHVALUE_LABEL_SHORT = os.environ.get("SWISHVALUE_LABEL_SHORT", "WNBA")


def _cross_site_link() -> str:
    """The SwishValue link for the nav, or "" when no URL is configured."""
    if not SWISHVALUE_URL:
        return ""
    return (
        f'<a class="cross-site" href="{html.escape(SWISHVALUE_URL, quote=True)}" '
        f'target="_top" rel="noopener">'
        f'<span class="cross-long">{html.escape(SWISHVALUE_LABEL)}</span>'
        f'<span class="cross-short">{html.escape(SWISHVALUE_LABEL_SHORT)}</span>'
        f'</a>')


def render_nav(current: str) -> None:
    """Render the top nav bar with the playoff toggle pinned right.

    The toggle widget is rendered inside an st.container(key=...) and CSS
    pulls the resulting `.st-key-playoff_nav_toggle` element into a
    position:fixed slot at the top-right of the viewport (same row as the
    nav links). State is shared via st.session_state.playoff_mode, so every
    page sees the change immediately on its next render.
    """
    group = next((g for g in _NAV_GROUPS
                  if any(label == current for label, _ in g[2])), None)
    links = '<a class="home-link" href="/" target="_top">Home</a><span class="divider">|</span>'
    for name, home, _tabs in _NAV_GROUPS:
        css_class = "active" if group and group[0] == name else ""
        links += f'<a class="{css_class}" href="{home}" target="_top">{name}</a>'
    rows = _nav_search_rows()
    search = _NAV_SEARCH_MARKUP if rows else ""
    cross = _cross_site_link()
    # `has-cross` reserves room on the right for the two pinned controls (the
    # brightness button and the Barrett Score help), which sit ON TOP of this bar
    # rather than in it. Without the extra padding the link slides underneath
    # them. The class only appears when the link does, so the layout of the bar
    # is untouched while SWISHVALUE_URL is unset.
    bar_class = "top-nav has-cross" if cross else "top-nav"
    st.markdown(f'<div class="{bar_class}">{links}{search}{cross}</div>',
                unsafe_allow_html=True)
    # One hidden iframe installs both nav behaviours in the parent page: the
    # search handler (only when the index loaded) and the phone auto-hide.
    import streamlit.components.v1 as _components
    _components.html((_nav_search_script(rows) if rows else "") + _nav_hide_script(),
                     height=0)

    # Second row: the tabs inside the section you are in. Home and About sit
    # outside the sections, so they get no second row -- and the extra top
    # padding ships with the row rather than in the global CSS, so those two
    # pages do not carry a gap for a bar that is not there.
    if group:
        tabs = "".join(
            f'<a class="{"active" if label == current else ""}" href="{url}" '
            f'target="_top">{_sub_label(label)}</a>'
            for label, url in group[2])
        # Tuned to land the SAME 23px between the sub-nav's bottom edge and the
        # title's glyph tops that COMMON_CSS's 5.2rem gives one-row pages. Was
        # 7.4rem, which left about 4px and read as the title touching the tabs.
        # Not 5.2 + the sub-nav's 2.4rem: Streamlit's block offset differs
        # between one-row and two-row pages, so this is measured, not derived.
        st.markdown(
            f'<div class="sub-nav">{tabs}</div>'
            '<style>.main .block-container,section.main > .block-container,'
            '[data-testid="stMain"] .block-container,'
            '[data-testid="stMainBlockContainer"]{padding-top:8.6rem !important}</style>',
            unsafe_allow_html=True)

    # Theme button — keyed container, pinned to the top-right via CSS. The
    # playoff toggle is NOT pinned here: it's rendered in-page (render_playoff_
    # toggle) only on pages where playoff mode actually changes the content.
    with st.container(key="theme_nav_toggle"):
        render_theme_toggle()

    # Help popover pinned just left of the theme button: the Barrett Score
    # explainer's permanent, site-wide home. The button reads like a nav item.
    with st.container(key="score_help_nav"):
        with st.popover("What is the Barrett Score?"):
            st.markdown(BARRETT_EXPLAINER_MD)


_FOOTER_X_PATH = ("M18.901 1.153h3.68l-8.04 9.19L24 22.846h-7.406l-5.8-7.584-6.638 7.584H.474l8.6-9.83"
                  "L0 1.154h7.594l5.243 6.932ZM17.61 20.644h2.039L6.486 3.24H4.298Z")

_FOOTER_HTML = f"""
<style>
.hv-footer {{ margin-top:3.5rem; padding-top:1.4rem; font-size:0.85rem; }}
.hv-foot-top {{ text-align:center; color:var(--fg-3); margin-bottom:0.5rem; }}
.hv-foot-top a {{ color:var(--amber); text-decoration:underline; font-weight:600; }}
.hv-foot-top a:hover {{ filter:brightness(1.12); }}
.hv-foot-disc {{ text-align:center; color:var(--fg-5); font-size:0.78rem; line-height:1.45;
    max-width:760px; margin:0 auto 1.2rem; }}
.hv-foot-rule {{ border-top:1px solid var(--panel-line); margin:0 0 1rem; }}
.hv-foot-bottom {{ display:flex; justify-content:space-between; align-items:center;
    flex-wrap:wrap; gap:0.5rem 1.1rem; color:var(--fg-5); }}
.hv-foot-bottom a {{ color:var(--fg-3); text-decoration:none; }}
.hv-foot-bottom a:hover {{ color:var(--fg-1); }}
/* wrap: the row carries a full email address, which overflowed the viewport
   by ~16px on a phone because this flex row could not break. */
.hv-foot-right {{ display:flex; align-items:center; gap:0.85rem;
    flex-wrap:wrap; justify-content:center; }}
.hv-foot-right .sep {{ color:var(--panel-line); }}
.hv-foot-ico {{ display:inline-flex; line-height:0; }}
.hv-foot-ico svg {{ width:15px; height:15px; fill:var(--fg-3); transition:fill .12s ease; }}
.hv-foot-ico:hover svg {{ fill:var(--fg-1); }}
/* Touch screens: the footer links were ~22px tall and the X icon a 15px
   target beside the @HoopsValue link. Padding grows the tap area; the
   negative margin keeps the row where it was. */
@media (pointer: coarse) {{
  .hv-foot-bottom a, .hv-foot-top a {{ display:inline-block; padding:0.55rem 0.2rem;
      margin:-0.55rem 0; }}
  .hv-foot-ico {{ padding:0.7rem; margin:-0.7rem; }}
}}
</style>
<div class="hv-footer">
  <div class="hv-foot-top">Enjoying HoopsValue? <a href="mailto:contact@hoopsvalue.com">Share feedback</a></div>
  <div class="hv-foot-disc">HoopsValue.com is an independent project and is not affiliated with,
    endorsed by, or sponsored by the National Basketball Association.</div>
  <div class="hv-foot-rule"></div>
  <div class="hv-foot-bottom">
    <div class="hv-foot-left">© 2026 HoopsValue.com. All rights reserved.</div>
    <div class="hv-foot-right">
      <a href="/About" target="_top">About</a>
      <span class="sep">|</span>
      <a href="mailto:contact@hoopsvalue.com">contact@hoopsvalue.com</a>
      <span class="sep">|</span>
      <a href="https://x.com/HoopsValue" target="_blank" rel="noopener">@HoopsValue</a>
      <a class="hv-foot-ico" href="https://x.com/HoopsValue" target="_blank" rel="noopener" aria-label="X">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="{_FOOTER_X_PATH}"/></svg></a>
    </div>
  </div>
</div>
"""


def render_footer() -> None:
    """Site-wide footer, call once at the very bottom of every page (and before
    any st.stop() that ends a normal page state, e.g. the Contract Predictor modes)."""
    st.markdown(_FOOTER_HTML, unsafe_allow_html=True)


def render_playoff_toggle() -> bool:
    """In-page playoff-mode toggle, backed by st.session_state.playoff_mode.

    Rendered near the top of the pages where playoff mode affects the content
    (Rankings, Team Analysis, Search, Legacy), NOT on pages it doesn't touch
    (Contract Predictor, Free Agents, Home). setdefault + no value= avoids the
    "set via Session State" warning. Returns True when playoff mode is on.
    """
    st.session_state.setdefault("playoff_mode", False)
    return st.toggle(
        "Playoff mode",
        key="playoff_mode",
        help=_PLAYOFF_HELP,
    )


BARRETT_EXPLAINER_MD = (
    "The Barrett Score combines scoring, playmaking, rebounding, defense, efficiency, "
    "and availability into one player value metric. Each player's score is compared "
    "against real NBA contracts by matching the highest scores with the highest "
    "salaries, creating an estimated contract value for every player. The result "
    "shows who is underpaid, overpaid, or being paid roughly in line with their "
    "on-court value."
)


def render_barrett_score_explainer() -> None:
    """Drop-in "What is the Barrett Score?" expander.

    The explainer's permanent home is now the header help popover
    (render_nav); this stays for any page that wants an inline copy too.
    """
    with st.expander("What is the Barrett Score?"):
        st.markdown(BARRETT_EXPLAINER_MD)


# ── Name matching ──────────────────────────────────────────────────────────────

def normalize(name: str) -> str:
    nfkd = unicodedata.normalize("NFKD", name)
    return "".join(c for c in nfkd if not unicodedata.combining(c)).lower().strip()


# ── Name matching ──────────────────────────────────────────────────────────────
# The feeds spell the same player several ways: "C.J. McCollum" vs "CJ McCollum",
# "Jimmy Butler" vs "Jimmy Butler III", "Nic Claxton" vs "Nicolas Claxton". Exact
# normalize() keys miss all three, which is how offseason movers ended up with no
# score, no market value and no headshot on their new team.
_NAME_SUF = re.compile(r"\s+(jr|sr|ii|iii|iv|v)$")
_NAME_PUNC = re.compile(r"[^a-z0-9 ]")


# A typed name search. iOS Smart Punctuation turns ' into a curly quote, so on
# an iPhone "O'Neale" or "De'Aaron" found nothing; and an accent-blind search
# ("Jokic") missed "Jokić". Both sides fold the same way, and the match is
# LITERAL: raw user text as a regex took a page down on "(" (Legacy, until
# 2026-12-10). Every name filter on the site goes through this.
_QUOTE_FOLD = str.maketrans({chr(0x2019): "'", chr(0x2018): "'", chr(0x201C): '"', chr(0x201D): '"'})


def name_search_mask(names, query):
    """Boolean mask over `names` (a Series) for rows matching the typed `query`."""
    q = normalize(str(query).translate(_QUOTE_FOLD))
    keys = names.astype(str).map(lambda n: normalize(n.translate(_QUOTE_FOLD)))
    return keys.str.contains(q, regex=False, na=False)


def name_keys(name: str) -> list:
    """Exact-match key variants for an already-normalize()d name."""
    out = []
    for base in (name, _NAME_SUF.sub("", name)):
        flat = " ".join(_NAME_PUNC.sub("", base).split())
        for k in (base, flat, _NAME_SUF.sub("", flat)):
            if k and k not in out:
                out.append(k)
    return out


def first_per_name(rows, name_of) -> list:
    """`rows` with one row per player, in their original order: the first
    whose IDENTITY key has not been seen. The key is the letters and digits of
    the normalize()d name (`name_of(row)`), so "C.J. Example" and "CJ Example",
    or a hyphen and a space, are one player; a suffix stays in it, so a father
    and a son ("Joe Example", "Joe Example Jr.") stay two."""
    seen: set = set()
    out = []
    for r in rows:
        k = re.sub(r"[^a-z0-9]", "", normalize(str(name_of(r))))
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out


def name_split(name: str):
    """(given name, surname) from the flattened, suffix-stripped name."""
    parts = " ".join(_NAME_PUNC.sub("", _NAME_SUF.sub("", name)).split()).split()
    return (parts[0], " ".join(parts[1:])) if len(parts) >= 2 else (None, None)


def script_json(payload: str) -> str:
    """Make a JSON string safe to inline inside a <script> block.

    json.dumps escapes quotes and backslashes but NOT "<", so any value spliced
    into a component payload can close the script tag and open a new one:
    ?team=</script><script src=evil> ran attacker JS on our own origin, because
    a Streamlit components.html iframe is srcdoc + allow-same-origin +
    allow-scripts. Escaping "<" (plus the two line separators that are literal
    newlines to a JS parser but legal inside a JSON string) closes that off.
    Validate the value as well: this is the belt, not the braces.
    """
    return (payload.replace("<", "\\u003c")
                   .replace("\u2028", "\\u2028")
                   .replace("\u2029", "\\u2029"))


class NameIndex:
    """Lookup keyed by player name, tolerant of the spellings above.

    Exact (punctuation- and suffix-insensitive) keys resolve first. A short given
    name then matches a longer one -- "Nic"/"Nicolas", "Herb"/"Herbert" -- but ONLY
    when the surname matches, one name is a prefix of the other, and exactly one
    player fits: that prefix test is what keeps Baba Miller off Brandon Miller.
    First value added for a key wins, so callers should add their best source first.
    """

    def __init__(self, items=None):
        self._k, self._s = {}, {}
        for n, v in (items or {}).items():
            self.add(n, v)

    def add(self, name, value):
        n = normalize(str(name))
        for k in name_keys(n):
            self._k.setdefault(k, value)
        given, sur = name_split(n)
        if sur and not any(g == given for g, _ in self._s.setdefault(sur, [])):
            self._s[sur].append((given, value))

    def get(self, name, default=None):
        n = normalize(str(name))
        for k in name_keys(n):
            if k in self._k:
                return self._k[k]
        given, sur = name_split(n)
        if given:
            hit = [v for g, v in self._s.get(sur, ())
                   if min(len(given), len(g)) >= 3
                   and (given.startswith(g) or g.startswith(given))]
            if len(hit) == 1:
                return hit[0]
        return default

    def __contains__(self, name):
        return self.get(name, _MISS) is not _MISS


_MISS = object()


def season_to_espn_year(season: str) -> int:
    return int(season.split("-")[0]) + 1


# ── Score calculation ──────────────────────────────────────────────────────────

def base_score(row) -> float:
    d_lebron = row["d_lebron"] if "d_lebron" in row.index else 0
    return (
        row["PTS"]
        + row["AST"] * 1.5
        + row["OREB"] / 2
        + row["DREB"] / 3
        + row["BLK"] / 2
        + row["STL"] / 1.5
        - row["TOV"] / 1.5
        - row["PF"] / 3
        + d_lebron * defense_weight(
            row["Season"] if "Season" in getattr(row, "index", ()) else None)
    )


# ── A team's games, as the stat frame's own source counts them ───────────────
# A stat frame has no row for a team, so for years a team's games were read off
# its players: the most games any one of them had played. That is the team's
# count only while somebody on it has played every game, and on 2026-12-22
# Cleveland, Indiana and Orlando had nobody who had (_provisional_blocks_in_feed
# tells the rest). Both sources can say the count outright, and the code that
# fetches each frame now writes it onto every row as TEAM_GP:
#   the NBA feed (_league_stats_live): the stats site's own team totals, read
#     just before and just after the player table and kept only when the two
#     reads agree (_attach_team_gp);
#   Basketball-Reference (_bref_per_game_by_name): games started over five.
#     Five men start every game, and a traded player's per-team rows carry his
#     starts for each team, so the figure is exact and comes off the same page
#     as everything else in the frame (_bref_team_games).
# A frame without the column (an old cache, totals left off) is read off its
# players: by the merge and the nightly through _team_gp_floor, which leaves the
# NBA feed's traded players out; by the availability denominator
# (team_games_played) off its busiest row, traded players included, as always.
TEAM_GP_COL = "TEAM_GP"


def _team_gp_floor(rows: "pd.DataFrame") -> float:
    """A team's games read off its own players, for a frame that carries no
    TEAM_GP: the most games any one of them has played. Short whenever nobody
    on the team has played every game, which is why TEAM_GP exists.

    A player the NBA feed lists as having played for more than one team
    (TEAM_COUNT 2 or more) is left out: it files him under his newest team
    with his games for all of them, which put Philadelphia at 84 through
    Buddy Hield in 2023-24. Basketball-Reference files such a player under
    2TM, which is not a team.

    IT CAN STILL READ HIGH, as it always could. The NBA feed also files a
    player under a team he has not played for yet, with TEAM_COUNT 1 and his
    old team's games: Zeke Nnaji under the Clippers on 2026-12-22 (7 games,
    2-5, all for Denver), Kentavious Caldwell-Pope under Memphis (77 games,
    Orlando's 38-39) and Brandon Ingram under Toronto (18, New Orleans's 5-13)
    in 2024-25. Nothing in the frame tells such a row apart, so this is only
    a fallback, and nothing here is allowed to overrule a team's TEAM_GP or
    to judge it. For the same reason W and L are not read: they would add one
    team's wins to another team's losses (review, 2026-12-22).
    """
    if "TEAM_COUNT" in rows.columns:
        tc = pd.to_numeric(rows["TEAM_COUNT"], errors="coerce")
        rows = rows[tc.isna() | (tc <= 1)]
    if rows.empty or "GP" not in rows.columns:
        return 0.0
    best = pd.to_numeric(rows["GP"], errors="coerce").max()
    return 0.0 if best != best else float(best)


def feed_team_games(stats: "pd.DataFrame | None") -> dict:
    """{team code as the frame spells it: (games, exact)} for every team in a
    stat frame. `exact` is True when the frame's source said how many games
    the team has played (TEAM_GP: one whole number, at least 1, for the whole
    team), and then `games` is that figure. Otherwise `games` is
    _team_gp_floor and `exact` is False. A combined code (2TM, TOT) is not a
    team and is left out.

    THE ONE PLACE a team's games are read off a frame. The provisional merge
    (_provisional_blocks_in_feed) and the nightly's choice of dates to fetch
    box scores for read it whole. The availability denominator
    (team_games_played) takes only its exact counts and otherwise keeps its
    own busiest row, traded players included, as it always has. So without
    TEAM_GP a team with a traded player can read higher there than here:
    Philadelphia 31 there, through a traded player's games for two teams,
    against 29 here (pinned by tests/test_team_games_count.py).

    TEAM_GP IS NEVER CHECKED AGAINST THE PLAYERS. A player above it does not
    prove it wrong: he can be filed under a team he has not played for yet
    (see _team_gp_floor), and after the merge every player in a folded game
    sits a game above it, which is what the merge is for. A first version
    discarded TEAM_GP whenever a player read above it, and the review that
    caught it refiled one player that way in the real 2026-12-22 feed:
    Sacramento then read 33 games against a true 28, an unpublished game was
    hidden, and every Sacramento player's availability was cut.
    """
    out: dict = {}
    if (stats is None or getattr(stats, "empty", True)
            or "TEAM_ABBREVIATION" not in stats.columns or "GP" not in stats.columns):
        return out
    has_count = TEAM_GP_COL in stats.columns
    for team, rows in stats.groupby(stats["TEAM_ABBREVIATION"].astype(str)):
        if not team or team in ("nan", "None") or re.match(COMBINED_TEAM_RE, team):
            continue
        exact = None
        if has_count:
            vals = pd.to_numeric(rows[TEAM_GP_COL], errors="coerce").dropna().unique()
            if len(vals) == 1 and float(vals[0]).is_integer() and vals[0] >= 1:
                exact = int(vals[0])
        out[team] = ((exact, True) if exact is not None
                     else (int(_team_gp_floor(rows)), False))
    return out


def team_games_played(season: str, stats: "pd.DataFrame | None" = None) -> dict:
    """{team abbreviation: games that team has played} for a LIVE season.

    Early in a season teams are not on the same game count, and judging
    availability against the LEAGUE leader punishes a player for his team's
    schedule. On 2026-10-23 OKC and PHI had played twice and everyone else
    once, so Paolo Banchero played all 41 minutes of Orlando's only game and
    was scored 0.874 available, while SGA got 1.000 for the same thing across
    two. Across the board that was 292 players held to another team's pace.

    The count comes from the stat frame being scored rather than a separate
    feed, which keeps it consistent by construction: whatever the source says
    (including a provisional box score folded in by hand) defines both the
    numerator and the denominator, so they can never disagree.

    It is the source's own count where the frame carries one (TEAM_GP, via
    feed_team_games), otherwise the busiest player's GP, either way raised
    to the newest game number in the provisional file. The busiest player
    alone is NOT the team's count: at least one player appears in every
    game, but not always the same one. On 2026-12-22 Cleveland, Indiana and
    Orlando had nobody who had played every game and read 29, 28 and 27
    against 30, 29 and 28, so every player on them was judged against a game
    too few. A double count had hidden it until that day (see
    _provisional_blocks_in_feed). Every block in the provisional file is a
    game the team has played that the frame reflects, because the feed has
    it or the merge folded it in, and its team_gp_after is ESPN's count after
    that game, so the newest one is a floor: it is what carries a folded
    game, never the players. Read off the players, a traded player's first
    game for his new team, folded into the Basketball-Reference row still
    filed under his OLD team, lifted the old team a game (review,
    2026-12-22). A combined code (2TM) keeps its busiest player, as it
    always has.

    It is cached to disk as its own small artifact so the number is
    inspectable rather than implied, which is what you want when a score moves
    and nobody can say why.
    """
    if stats is None or stats.empty or "TEAM_ABBREVIATION" not in stats.columns:
        try:
            return json.loads(_dc_path(f"team_games_{season}.json").read_text())
        except Exception:
            return {}
    gp = pd.to_numeric(stats["GP"], errors="coerce")
    out = {str(t): int(v) for t, v in
           gp.groupby(stats["TEAM_ABBREVIATION"]).max().dropna().items()}
    out.update({t: n for t, (n, exact) in feed_team_games(stats).items()
                if exact and t in out})
    codes = stats["TEAM_ABBREVIATION"].dropna().unique()
    for r in _provisional_rows(season):
        try:
            g = int(float(r.get("team_gp_after") or 0))
        except ValueError:
            continue
        t = resolve_team_code((r.get("team") or "").strip(), codes)
        if t in out and g > out[t]:
            out[t] = g
    try:
        _dc_path(f"team_games_{season}.json").write_text(
            json.dumps(dict(sorted(out.items())), indent=1))
    except Exception:
        pass
    return out


def availability_multiplier(gp: float, total_min: float, season_games: int = 82) -> float:
    """Availability multiplier, punishes missed games + light minutes.

    Range: 0.30 → 1.00. Sqrt curve so missing 20% of the season costs ~10%
    rather than a linear 20%, but missing 80% costs much more than the
    previous v4 formula (0.30 floor instead of 0.75). An 18-game season
    at 30 MPG now lands ~0.62 instead of ~0.80.

    Inputs:
      gp:           games played
      total_min:    total minutes played
      season_games: games in this season (66 for 2011-12 lockout,
                    72 for COVID years, 82 otherwise)
    """
    min_cap = season_games * (2500 / 82)
    return 0.30 + 0.70 * math.sqrt(min(total_min / min_cap, 1.0))


# ── Salary formatting ──────────────────────────────────────────────────────────

def _fmt_salary(player_name: str, salary_dollars: float) -> str:
    """Format salary as '$X.XXM'."""
    return f"${salary_dollars / 1_000_000:.2f}M"


def salary_cell(millions, *, places: int = 2) -> str:
    """A table cell for a salary already in $M: '$X.XXM', or a dash when no
    source records one. A finished season keeps a player nobody priced at
    salary 0 (keeps_unpriced_players), which is "unknown", never "$0.00M".
    `places` is keyword-only: html_table hands a two-argument formatter the
    row as its second argument."""
    try:
        v = float(millions)
    except (TypeError, ValueError):
        return "—"
    return f"${v:.{places}f}M" if v == v and v > 0 else "—"


def money_cell(millions, *, places: int = 2, sign: bool = False) -> str:
    """A table cell for a market value or a pay difference in $M, a dash when
    it is unknown (NaN: apply_projections leaves an unpriced player's
    value_diff unknown). 0 is a real difference and prints."""
    try:
        v = float(millions)
    except (TypeError, ValueError):
        return "—"
    if v != v:
        return "—"
    return f"${v:+.{places}f}M" if sign else f"${v:.{places}f}M"


def fmt_next_contract(player_name: str, next_contracts: dict) -> str:
    # NOTE: classify_fa_status is coupled to this exact output format. Its
    # primary path uses this formatter as a consistency check (structured feed
    # fields are only trusted when they re-format to the caller's string), and
    # its fallback path PARSES these strings ("—" / "RFA" / trailing " PO" /
    # " TO"). Change the format here and that fallback parser together.
    info = next_contracts.get(normalize(player_name))
    if info is None:
        return "—"
    if info["type"] == "rfa":
        return "RFA"
    sal_m = info["salary"] / 1_000_000
    if info["type"] == "team_option":
        return f"${sal_m:.1f}M TO"
    if info["type"] == "player_option":
        return f"${sal_m:.1f}M PO"
    return f"${sal_m:.1f}M"


# ── Player-option decision model ─────────────────────────────────────────────
OPTION_OPT_IN_THRESHOLD = 0.5


def option_opt_in_prob(option_M: float, market_M: float, age) -> float:
    """Probability a player EXERCISES (opts into) his player option instead of
    declining it to sign a new deal. The dominant driver is how much more the
    option pays than his projected market value, a player keeps a $30M option
    rather than sign for $17M, with age breaking gray-zone ties (older players
    take the guaranteed money; younger ones bet on a longer deal). Returns 0–1.

    Rule-based / economic, not a trained classifier: there's no labelled history
    of opt-in/out decisions to fit, but the option-vs-market surplus IS the real
    driver and this captures the clear cases transparently.
    """
    if not option_M or option_M <= 0:
        return 0.0
    a = float(age) if age is not None else 28.0
    surplus = (option_M - market_M) / option_M          # premium the option pays over the market
    z = max(-30.0, min(30.0, 9.0 * surplus + 0.16 * (a - 28.0)))
    return 1.0 / (1.0 + math.exp(-z))


# ── Styling helpers ────────────────────────────────────────────────────────────

def color_rank_diff(val):
    try:
        n = int(str(val).replace("+", ""))
    except ValueError:
        return ""
    if n > 20:   return "color: #2ecc71; font-weight: bold"
    if n > 0:    return "color: #a8e6a8"
    if n < -20:  return "color: #e74c3c; font-weight: bold"
    if n < 0:    return "color: #f1a8a8"
    return ""


def color_value_diff(val):
    try:
        n = float(val)
    except (ValueError, TypeError):
        return ""
    if n > 20:   return "color: #e74c3c; font-weight: bold"
    if n > 5:    return "color: #f1a8a8"
    if n < -20:  return "color: #2ecc71; font-weight: bold"
    if n < -5:   return "color: #a8e6a8"
    return ""


def color_next_contract(val):
    s = str(val)
    if s == "—":
        return "color: #555555"
    if " TO" in s:
        return "color: #f39c12; font-weight: bold"
    if " PO" in s:
        return "color: #3498db; font-weight: bold"
    return ""


_OPTION_STATUS_CACHE: dict = {}          # cur_season -> options dict


def _load_option_status(cur_season: str) -> dict:
    """Precomputed {normalized_name: {'type': player_option|team_option}} for the
    offseason that FOLLOWS `cur_season`, built offline from the contract scraper
    (scripts/build_option_status.py).

    SEASON-SCOPED BY FILENAME AND BY ITS OWN METADATA, and both are checked,
    because an option is a fact about ONE season and this artifact silently
    outlived its own. Until 2026-11-20 this loader read
    cache/option_status_2026.json no matter which season was asked for. That file
    says {"season": "2025-26", "upcoming": "2026-27"} and every one of its 72
    entries carries end_season 2026-27: all of those option decisions had already
    been made. It published 12 players on the 2027 Free Agent Board as option
    holders, Victor Wembanyama at number one, four months into a deal that runs to
    2031-32. classify_fa_status consults this FIRST and returns on a hit, so the
    correct data behind it never got a say.

    The page's sibling artifact was fixed this way on 2026-10-22
    (option_decisions_{_FA_YEAR}.csv in pages/Free_Agent_Class.py). This was the
    same mistake in the classifier and it was missed; keep the two in step.

    An empty dict is SAFE here, not merely tolerated, which is why a stale file is
    ignored rather than used: as of 2026-11-20 the next-year salary feed labels
    2027-28 options correctly (90 of 90 team options and 33 of 33 player options
    agree with data/contract_years_2026_27.csv, and NO option reads as
    'guaranteed'), and a player the feed omits falls through to the _missing()
    cross-check. That was NOT true when this cache was added, which is the whole
    reason it exists -- so re-check it before deleting the mechanism.
    """
    try:
        board_year = int(str(cur_season)[:4]) + 1
    except (TypeError, ValueError):
        return {}
    hit = _OPTION_STATUS_CACHE.get(cur_season)
    if hit is not None:
        return hit

    import json
    upcoming = f"{board_year}-{(board_year + 1) % 100:02d}"
    cache_dir = Path(__file__).parent / "cache"
    path = cache_dir / f"option_status_{board_year}.json"
    out: dict = {}
    try:
        d = json.loads(path.read_text())
    except Exception:
        d = None
    if d is None:
        # Name the stale siblings: this is the signal that the artifact needs a
        # rebuild at a season flip, and nothing in the nightly rebuilds it.
        others = sorted(q.name for q in cache_dir.glob("option_status_*.json"))
        logger.warning(
            "no cache/option_status_%s.json for the %s offseason%s. Option status "
            "falls to the salary feed and the contract-end cross-check; rebuild "
            "with scripts/build_option_status.py.",
            board_year, upcoming,
            f" (found {', '.join(others)})" if others else "")
    else:
        said = (d.get("upcoming") or "").strip()
        if said and said != upcoming:
            logger.warning(
                "%s describes the %s offseason, not %s -- IGNORING it. Those "
                "option decisions are already closed, and reusing them publishes "
                "players who are under contract as free agents.",
                path.name, said, upcoming)
        else:
            out = d.get("options", {}) or {}
    _OPTION_STATUS_CACHE[cur_season] = out
    return out


# classify_fa_status resolves status PRIMARILY from this memoized structured
# feed, not from the display string. Memoized per process because per-player
# classification must never turn into per-player pkl reads — or, when the feed
# is in its degraded uncached state (partial scrape, nothing written to disk),
# per-player live scrapes.
_NEXT_FEED_MEMO: dict = {}          # espn_year -> (monotonic read time, feed dict | None)
_NEXT_FEED_TTL = 300                # seconds between disk-cache re-reads


def _next_year_feed(cur_season: str) -> dict | None:
    """The structured next-year salary feed for `cur_season`'s offseason
    ({normalized_name: {"salary": float, "type": ...}} from
    fetch_next_year_contracts), or None when it can't be read. Bounded: at most
    one fetch call per _NEXT_FEED_TTL per season per process (normally a fresh
    disk-cache hit, since every caller fetches the same feed just before
    classifying), and a failed refresh keeps serving the last good feed
    (stale-beats-empty)."""
    try:
        yr = season_to_espn_year(cur_season)
    except Exception:
        return None
    now = time.monotonic()
    hit = _NEXT_FEED_MEMO.get(yr)
    if hit is not None and (now - hit[0]) < _NEXT_FEED_TTL:
        return hit[1]
    try:
        feed = fetch_next_year_contracts(yr, cache_v=7) or None
    except Exception:
        feed = None
    if feed is None and hit is not None:
        feed = hit[1]               # keep the last good feed on a failed refresh
    _NEXT_FEED_MEMO[yr] = (now, feed)
    return feed


_CONTRACT_YEAR_FLAGS: dict | None = None


def _contract_year_flags() -> dict:
    """{normalized name: {season_year_str: flag}} from
    data/contract_years_2026_27.csv. Flags: G guaranteed, N non-guaranteed,
    T team option, P player option, M mutual option, W two-way."""
    global _CONTRACT_YEAR_FLAGS
    if _CONTRACT_YEAR_FLAGS is None:
        out = {}
        try:
            path = Path(__file__).parent / "data" / "contract_years_2026_27.csv"
            with path.open() as fh:
                import csv as _c
                for r in _c.DictReader(l for l in fh
                                       if l.strip() and not l.lstrip().startswith("#")):
                    if r.get("player"):
                        out[normalize(r["player"])] = dict(
                            x.split(":", 1) for x in (r.get("seasons") or "").split("|")
                            if ":" in x)
        except Exception:
            out = {}
        _CONTRACT_YEAR_FLAGS = out
    return _CONTRACT_YEAR_FLAGS


_ACCURACY_TRACKER = None


def tracked_signings(refresh: bool = False) -> dict:
    """Every real signing the accuracy tracker holds, keyed by normalized name.

    EVERY signing, not just the ones the model could score. This exists as ONE
    implementation because it had been three: the Free Agent Class page, the
    board-membership test and app.py each built this dict themselves, and the
    first two filtered it to `model_M is not None`.

    That filter is the ACCURACY TRACKER's membership test, not a test of
    whether the man signed. 20 of the 131 signings carry no projection, and on
    2026-11-21 ten of them were rows on the free-agent board, every one on a
    2026-27 roster, reported by the Outcome column and the Show filter as still
    on the market. A caller that genuinely wants the scored subset should say
    so at its own call site; the accuracy percentage has its own denominator in
    the tracker's `scorecard`.

    Returns {} when the cache is missing or unreadable, which reads as "no
    signings are tracked". That is the same VALUE every caller produced before
    this was consolidated, and on 2026-11-21 it was briefly not the same
    LIFETIME: the empty dict was cached, so one unreadable read made the board
    say "nobody signed" until the process restarted. A failure is no longer
    cached -- see accuracy_tracker.
    """
    return {normalize(s["player"]): s
            for s in (accuracy_tracker(refresh) or {}).get("signings", [])}


def accuracy_tracker(refresh: bool = False) -> dict:
    """The accuracy tracker payload: {"season", "scorecard", "signings"}.

    ONE read of the file per process, so a caller showing the scorecard and a
    caller showing the signings cannot describe two different versions of it.
    The page did exactly that between 2026-11-21 03:09 and this fix: it read
    the file itself for the scorecard and took the signings from here, and the
    caption printed one number from each.

    A FAILED READ IS NOT CACHED. The global stays None so the next rerun tries
    again, because the alternative is a board that claims nobody signed for the
    life of the process with nothing in the log. `scripts/build_accuracy_tracker.py`
    wrote this file with a non-atomic `write_text` until 2026-12-24 (now a temp
    file and os.replace), and an iCloud-dataless file on the dev machine still
    fails a read (errno 11), so a failed read is a thing that happens.
    """
    global _ACCURACY_TRACKER
    if _ACCURACY_TRACKER is not None and not refresh:
        return _ACCURACY_TRACKER
    import json as _j
    src = Path(__file__).parent / "cache" / "accuracy_tracker_v1.json"
    try:
        raw = src.read_text(encoding="utf-8")
    except Exception:
        logger.warning("accuracy_tracker: cannot read %s, not caching the failure",
                       src.name, exc_info=True)
        return {}
    # PARSED AND SHAPE-CHECKED OUTSIDE THE try. A tracker whose keys moved must
    # raise here, not be swallowed into "nobody signed": that is the shape drift
    # a season-rollover rebuild causes, and it is silent in every other direction.
    d = _j.loads(raw)
    if not isinstance(d, dict):
        raise TypeError(f"{src.name}: expected an object, got {type(d).__name__}")
    for s in d.get("signings", []):
        s["player"]                      # KeyError here beats a silent empty board
    _ACCURACY_TRACKER = d
    return _ACCURACY_TRACKER


def signed_through_season(name: str, year: int,
                          fallback_years: int | None = None) -> bool:
    """Is this player under contract FOR `year`'s season, and therefore not a
    free agent in that offseason?

    An OPTION year (team, player or mutual) counts as NOT under contract: the
    player can reach the market, which is the whole reason a free-agent board
    carries him. Only G (guaranteed) and N (non-guaranteed, still owed) hold.

    `fallback_years` is the length of a signing we know about, used when the
    contract file has no row: a multi-year deal covers `year` unless an option
    says otherwise, and with no row there is no option to read. That is why
    data/contract_years_2026_27.csv asks for a missing option structure to be
    TRANSCRIBED from a source we hold rather than guessed.

    Lives here rather than in the page because the Free Agent Class board and
    anything else deciding board membership must give the same answer, and
    because a test that reimplements this tests its own copy.
    """
    flags = _contract_year_flags().get(normalize(name))
    if flags is not None:
        return flags.get(str(year)) in ("G", "N")
    try:
        return int(fallback_years or 0) > 1
    except (TypeError, ValueError):
        return False


_ROOKIE_DECISIONS: dict = {}


def rookie_option_decisions(cur_season: str) -> dict:
    """{normalize(player): "exercised" | "declined" | "waived"} for the
    rookie-scale team options on the season AFTER `cur_season`, from
    data/rookie_option_decisions_<board year>.csv: Hoops Rumors' tracker for
    that fall's deadline (Nov 2, 2026 for the 2027-28 options), every decision
    with its source. An absent file changes nothing, so a season nobody has
    recorded reads exactly as before. Memoized on the file's mtime and size;
    an unreadable file costs the declines, never the page.
    """
    try:
        board_year = int(str(cur_season)[:4]) + 1
    except ValueError:
        return {}
    path = Path(__file__).parent / "data" / f"rookie_option_decisions_{board_year}.csv"
    try:
        st = path.stat()
        stamp = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    hit = _ROOKIE_DECISIONS.get(board_year)
    if hit and hit[0] == stamp:
        return hit[1]
    out: dict = {}
    try:
        with open(path, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(l for l in fh if l.strip()
                                    and not l.lstrip().startswith("#")):
                nm = (r.get("player") or "").strip()
                dec = (r.get("decision") or "").strip().lower()
                if nm and dec:
                    out[normalize(nm)] = dec
    except (OSError, UnicodeDecodeError, csv.Error) as e:
        logger.warning("rookie_option_decisions unreadable (%s: %s)", type(e).__name__, e)
        return {}
    _ROOKIE_DECISIONS[board_year] = (stamp, out)
    return out


def _fa_status_from_sources(name: str, next_contract_str: str, rookie_set: set,
                            cur_season: str, cross_check: bool = True,
                            contract_end_map: dict | None = None) -> str | None:
    """Resolve status from the sources, in precedence order. The rookie-scale
    option gate lives in classify_fa_status, which wraps this, so that it applies
    to EVERY source rather than to whichever one happened to answer.

    A player's free-agency status THIS offseason: 'UFA' / 'RFA' /
    'Player Option' / 'Team Option', or None when he is NOT a free agent
    (still under contract). THE single source of truth — used by the Free Agent
    Class page, the home-page FA summary, the Contract Predictor FA toggle, and
    scripts/build_fa_board.py, so a player's status can never disagree across
    them.

    PRIMARY PATH: status comes from the salary feed's STRUCTURED fields
    (fetch_next_year_contracts -> {"salary", "type"}), fetched internally via
    _next_year_feed — so a copy tweak to fmt_next_contract's wording can't
    silently reclassify players. `next_contract_str` (fmt_next_contract's
    display string) still matters two ways:
      - consistency gate: the structured fields are trusted only when they
        re-format to exactly the string the caller is displaying, so the
        classification can never disagree with what's on screen; and
      - FALLBACK source: when the feed is unreadable here or the caller worked
        from a different snapshot, the string itself is parsed (that parser is
        coupled to fmt_next_contract's exact output format — see the note
        there).

    The salary feed OMITS some players who hold options or are signed (2nd-round
    rookies, two-ways, certain option years) — they read as missing/'—'. For
    those, cross-check the contract-end scraper (get_player_contract_info):
      - deal ends this season             -> UFA (a genuine expiring free agent)
      - option on the upcoming season      -> Player/Team Option
      - signed beyond the upcoming season  -> None (under contract; not an FA)
    e.g. Austin Reaves' player option and Will Richard's rookie deal are both
    missing from the salary feed; the cross-check classifies the first as a
    Player Option and drops the second. cross_check=False skips the scraper
    (use for non-current seasons, where today's contract data wouldn't apply).

    contract_end_map: optional precomputed contract-end dict (same shape as
    fetch_contract_end_years' result, e.g. the player-hub build cache's
    contract_end key). When given, the cross-check reads it INSTEAD of
    get_player_contract_info, so request-path callers can never fall through
    to the live ~30-page BBRef scrape on a lapsed pkl TTL."""
    # Option sources before the salary feed, because the feed still reads some
    # options as 'guaranteed' and a player read as guaranteed is dropped as
    # "under contract". On 2026-11-20, measured against the feed actually served
    # (_rev_path picks the DATA_REV copy, r49): SIX options read as guaranteed --
    # Al Horford and Collin Sexton's player options, Zach Collins, Jay Huff,
    # Scotty Pippen Jr. and Mo Bamba's team options. That is the whole reason an
    # option source sits in front of the feed, and it is still earning its keep.
    #
    # Both sources below are keyed to the season being decided, which is the bug
    # that put Wembanyama on the 2027 board: see _load_option_status.
    if cross_check:
        _board_year = int(str(cur_season)[:4]) + 1
        _opt = _load_option_status(cur_season).get(normalize(name))
        if _opt:
            if _opt.get("type") == "player_option":
                return "Player Option"
            if _opt.get("type") == "team_option":
                return "Team Option"
        # data/contract_years_2026_27.csv carries a flag PER SEASON, so it answers
        # about the season being decided and cannot inherit a closed offseason the
        # way a single-offseason snapshot can. It is also the source that survives
        # a season flip without a rebuild, which the option-status cache did not.
        # A MUTUAL option (M) reads as a player option: the distinction is that the
        # team must agree too, but what matters to a free-agent board is that the
        # player can decline and reach the market, and the board has no third
        # bucket. Two players on 2026-11-20 (Keon Ellis, Moritz Wagner), both of
        # whom the feed reads as guaranteed.
        _flag = _contract_year_flags().get(normalize(name), {}).get(str(_board_year))
        if _flag in ("P", "M"):
            return "Player Option"
        if _flag == "T":
            return "Team Option"
        if _flag in ("G", "N"):
            # On the books for that season, so not a free agent by expiry. N is
            # non-guaranteed money that is still owed unless he is waived, and
            # utils.signed_through_season already treats G and N alike for the
            # board's rescue gate -- this is the same rule, not a new one.
            #
            # It matters only where the contract-end scraper disagrees about the
            # TERM: on 2026-11-20 four players (Quenton Jackson, Dylan Cardwell,
            # Johni Broome, Micah Peavy) carry 2026:G|2027:N here while that
            # scraper says the deal ends 2026-27, and the feed omits all four, so
            # they were reaching the board as UFAs. All four are 2025 second-round
            # picks, which classify_fa_status already documents as the class the
            # feed omits. A G flag changes nothing on its own: those players
            # already resolve to None through the feed.
            return None

    def _missing() -> str | None:
        # No feed entry for the player: rookie-scale -> RFA; otherwise cross-check
        # the contract-end scraper for feed-omitted option-holders / signed players.
        if normalize(name) in rookie_set:
            # A DECLINED rookie-scale option ends the deal before its scale runs
            # out, and the player reaches UNRESTRICTED free agency (Hoops Rumors'
            # recap, 2026-11-03). Only a deal that runs its full four years ends
            # in restricted free agency. Labelled RFA until 2026-12-27: Nikola
            # Topic and DaRon Holmes II live, AJ Johnson and Pacome Dadiet next.
            if rookie_option_decisions(cur_season).get(normalize(name)) == "declined":
                return "UFA"
            return "RFA"
        if cross_check:
            _cs = int(cur_season[:4]) + 1
            _contract_season = f"{_cs}-{(_cs + 1) % 100:02d}"   # upcoming season
            ci = (contract_end_map.get(normalize(name))
                  if contract_end_map is not None
                  else get_player_contract_info(name)) or {}
            end, last = ci.get("end_season"), ci.get("last_year_type")
            if end and end > cur_season:
                if end == _contract_season and last == "player_option":
                    return "Player Option"
                if end == _contract_season and last == "team_option":
                    return "Team Option"
                return None        # signed beyond this offseason -> not an FA
        return "UFA"

    s = next_contract_str
    # PRIMARY: the feed's structured fields — but only when they re-format to
    # the exact string the caller passed (same snapshot), so status and the
    # displayed string can never disagree.
    feed = _next_year_feed(cur_season)
    if feed is not None and fmt_next_contract(name, feed) == s:
        info = feed.get(normalize(name))
        if info is None:
            return _missing()
        t = info.get("type")
        if t == "rfa":
            return "RFA"
        if t == "player_option":
            return "Player Option"
        if t == "team_option":
            return "Team Option"
        return None                # "guaranteed" -> under contract, not an FA
    # FALLBACK: parse the display string (feed unreadable, or the caller's
    # snapshot differs). Coupled to fmt_next_contract's exact output format.
    if s == "RFA":
        return "RFA"
    if s == "—":
        return _missing()
    if " PO" in s:
        return "Player Option"
    if " TO" in s:
        return "Team Option"
    if not re.fullmatch(r"\$\d+(\.\d+)?M", s or ""):
        # Not a string fmt_next_contract produces — a format drift would land
        # here and silently read as "under contract", so make it loud.
        logger.warning("classify_fa_status: unrecognized next-contract string %r "
                       "for %s — treating as under contract", s, name)
    return None


def classify_fa_status(name: str, next_contract_str: str, rookie_set: set,
                       cur_season: str, cross_check: bool = True,
                       include_rookie_options: bool = False,
                       contract_end_map: dict | None = None) -> str | None:
    """A player's free-agency status THIS offseason: 'UFA' / 'RFA' / 'Player
    Option' / 'Team Option', or None when he is NOT a free agent. THE single
    source of truth -- the Free Agent Class page, the home-page FA summary, the
    Contract Predictor FA toggle, scripts/build_fa_board.py,
    build_ensemble_pool.py and build_missing_fas.py all come through here, so a
    player's status can never disagree across them.

    _fa_status_from_sources does the resolving. This adds the one rule that has
    to outrank every source:

    ROOKIE-SCALE OPTION YEARS ARE NOT FREE AGENCY. A rookie deal's year-3/4 team
    option is an auto-exercised formality (Cooper Flagg, Dylan Harper, Stephon
    Castle), so the player is not available and is dropped unless the caller asks
    for them -- the board's "Include rookie-scale options" checkbox.

    THIS GATE USED TO LIVE INSIDE THE OPTION-CACHE BRANCH, which made it fire
    only for players who happened to be in that cache. On 2026-11-20 that meant
    it suppressed 17 players it should not have -- 2023 first-rounders whose
    rookie deal ENDS this season, so for the 2027 board they are genuine RFAs
    (Anthony Black, Scoot Henderson, Gradey Dick) -- while never reaching the
    2027-28 rookie options it exists to hide, which are not in a 2026 snapshot.
    It is applied to the resolved status here so the source cannot change the
    answer.

    RFA IS DELIBERATELY NOT SUPPRESSED. A rookie contract expiring is genuine
    restricted free agency; only an OPTION year is the formality.
    """
    status = _fa_status_from_sources(name, next_contract_str, rookie_set,
                                     cur_season, cross_check, contract_end_map)
    if (status in ("Player Option", "Team Option")
            and not include_rookie_options
            and normalize(name) in rookie_set):
        return None
    return status


# ── Not an NBA free agent ─────────────────────────────────────────────────────
# One file for every reason a man on the board is NOT somebody a team could sign
# off it, because the free-agent surfaces ask ONE question and it is not "is he
# unsigned". Three reasons so far and they are not interchangeable in the world,
# only in their effect here:
#
#   retired      announced it. Permanent until he un-retires, and the row goes.
#   g_league     on a G League roster or affiliate deal. Nominally signable, so
#                this is the subtle one: no NBA contract means every feed reads
#                him as a free agent, and he floats to the top of a board sorted
#                by last season's NBA rate. Kennedy Chandler led it on 11 games
#                of two 10-day deals while playing for the Valley Suns.
#   overseas     under contract abroad. Not signable without a buyout.
#   nba_contract under an NBA deal (standard, two-way or 10-day) that
#                master_roster does not carry a row for. master_roster's `kind`
#                is the better place to say this and says it first; this reason
#                exists only for the players it has never heard of, and it
#                deliberately does NOT touch roster counts, which is why it is
#                here rather than as an invented master_roster row.
#
# Nothing else in the repo can say any of it. `kind` in master_roster cannot:
# free_agent is still TRUE of all three, because none of them holds an NBA roster
# spot. The salary feed cannot: it has no NBA contract for them, which it reports
# as free agency. And it cannot live as a note in master_roster, which was the
# first design and was wrong — MEASURED before trusting it, five of the 35 free
# agents on the board have no master_roster row at all. A player who has left the
# NBA is exactly the player who has fallen out of the roster files, so keying
# this off roster membership gets the dependency backwards.
#
# since + source are REQUIRED. Without them a row is an assertion with no
# provenance, and "he has not played in a while" is how a man who is simply
# unsigned ends up labelled gone from the league on a public page.
UNAVAILABLE_PATH = Path(__file__).resolve().parent / "data" / "unavailable_players.csv"
UNAVAILABLE_REASONS = ("retired", "g_league", "overseas", "nba_contract")

# "UNAVAILABLE" ANSWERS "COULD A TEAM SIGN HIM TODAY". THAT IS NOT THE SAME
# QUESTION AS "IS HE IN THE LEAGUE", and conflating the two gets a surface
# wrong in one direction or the other.
#
# `nba_contract` is the odd reason out: a player on an NBA deal cannot be
# signed, so a FREE AGENT board must exclude him, but he is very much in the
# league and belongs anywhere the question is who could be drafted or rostered.
# Every other reason means he is not in the NBA at all.
#
# scripts/build_redraft_pool.py had NO filter, so the Redraft board offered 38
# men who are not in the league -- Russell Westbrook, Chris Paul, Kyle Lowry
# and Garrett Temple all retired and all draftable at about $3.9M, plus 20
# overseas and 14 in the G League. Copying build_fa_board's filter would have
# fixed those and wrongly dropped the two who ARE on NBA contracts.
IN_LEAGUE_UNAVAILABLE_REASONS = ("nba_contract",)
# Derived, not retyped, so a NEW reason added to UNAVAILABLE_REASONS counts as
# out-of-league until somebody classifies it. That is the safe default here:
# wrongly omitting one fringe player costs a row, wrongly offering a retired
# player as draftable is the bug this exists to prevent.
OUT_OF_LEAGUE_REASONS = tuple(r for r in UNAVAILABLE_REASONS
                              if r not in IN_LEAGUE_UNAVAILABLE_REASONS)


def out_of_league_players(path: "Path | None" = None) -> dict:
    """unavailable_players() restricted to men who are NOT IN THE NBA.

    For the "who could be drafted or rostered" question. Use
    unavailable_players() itself for "could a team sign him today", which is a
    strictly larger set because it also excludes players under NBA contract.

    Returns spellings, not normalized keys, for the same reason
    unavailable_players does: every caller must join through NameIndex, because
    an exact-key miss here fails OPEN and publishes a man who left the league.
    """
    return {n: v for n, v in unavailable_players(path).items()
            if (v.get("reason") or "") in OUT_OF_LEAGUE_REASONS}


def unavailable_players(path: "Path | None" = None) -> dict:
    """{spelling: {"reason", "since", "source", "note"}} for players who are not
    NBA free agents, whatever the salary feed says about them.

    THE one reader. Seven surfaces ask "could a team sign him today" and the
    last time that test got hand-copied instead of shared, a fix landed on the
    home page card alone and left the tab wrong.

    Spellings, not normalized keys, because every caller joins through
    NameIndex: the file writes "K.J. Simpson" where the board writes "KJ
    Simpson", and an exact-key miss here fails OPEN — it publishes a man who
    left the league as the best available free agent, which is the whole
    failure this exists to prevent.

    A row with an unknown reason, no date or no source is DROPPED and logged,
    never honoured.
    """
    out = {}
    try:
        import csv as _csv_mod
        src = Path(path) if path else UNAVAILABLE_PATH
        if not src.exists():
            return out
        with open(src) as fh:
            for r in _csv_mod.DictReader(l for l in fh if l.strip()
                                         and not l.lstrip().startswith("#")):
                name = (r.get("player") or "").strip()
                reason = (r.get("reason") or "").strip().lower()
                since = (r.get("since") or "").strip()
                source = (r.get("source") or "").strip()
                if not name:
                    continue
                if (reason not in UNAVAILABLE_REASONS
                        or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", since)
                        or not source):
                    logger.warning(
                        "unavailable_players.csv: dropping %r — needs a reason in "
                        "%s, a YYYY-MM-DD date and a source; got %r / %r / %r",
                        name, UNAVAILABLE_REASONS, reason, since, source)
                    continue
                out[name] = {"reason": reason, "since": since,
                             "source": source, "note": (r.get("note") or "").strip()}
    except Exception:
        logger.warning("unavailable_players.csv unreadable: everyone reads as available")
    return out


# ── Who can a team sign TODAY ─────────────────────────────────────────────────
# ONE rule for every surface that claims a player can be signed now: the home
# page's FA Watch card, its board's "Free agents" pill and the player hub's
# verdict line (app.py), and the Free Agent page's "Available now" view. It
# lived in app.py as module-level sets until 2026-12-06, when the Free Agent
# page needed it (Barrett: "its call current free agents, but there's no way to
# see current free agents right now, like bruce brown"). Moved, not re-derived:
# the last hand-copied version of this test is how a fix landed on the card and
# left the tab wrong. The reasoning for each clause moved with it.
FA_STATUSES = frozenset({"UFA", "RFA", "Player Option", "Team Option"})
_ON_WAIVERS_RE = re.compile(r"on waivers until (\d{4}-\d{2}-\d{2})", re.I)


@st.cache_data(ttl=3600, show_spinner=False)
def master_roster_kinds() -> dict:
    """{spelling: kind} from data/master_roster.csv, kind being standard,
    two_way or free_agent.

    `kind` is a ROSTER fact and that is exactly why it is read here. standard or
    two_way means the player occupies a roster spot and cannot be signed.
    free_agent means he is on the market, and the file's team column is then
    the rights holder rather than an employer.

    It is deliberately NOT a payment fact. A waived player keeps his guaranteed
    money as his old team's dead money and still reads free_agent here, which is
    how Gary Harris and D'Angelo Russell are both PAID an option they exercised
    in June and free to sign anywhere. A guard built on `kind` therefore cannot
    blank out a correct salary, which is what the reverted dead-money gate did.

    It is also the only file in the repo that covers two-way deals at all: the
    scraped salary feed omits them, so classify_fa_status falls through to a bare
    "UFA" and players like Javon Small and Cormac Ryan reached the board as free
    agents while under contract.

    Empty dict on any failure, which collapses the roster clause in fa_market so
    the board degrades to the signings and option-decision guards rather than to
    a blank list."""
    out = {}
    try:
        with open(Path(__file__).parent / "data" / "master_roster.csv") as fh:
            for r in csv.DictReader(l for l in fh if l.strip()
                                    and not l.lstrip().startswith("#")):
                if r.get("player"):
                    out[r["player"]] = (r.get("kind") or "standard").strip()
    except Exception:
        logger.warning("master_roster.csv unreadable: FA availability falls back "
                       "to the signings and option-decision guards only")
    return out


@st.cache_data(ttl=3600, show_spinner=False)
def master_roster_notes() -> dict:
    """{spelling: notes} from master_roster, for the markers carried in prose."""
    out = {}
    try:
        with open(Path(__file__).parent / "data" / "master_roster.csv") as fh:
            for r in csv.DictReader(l for l in fh if l.strip()
                                    and not l.lstrip().startswith("#")):
                if r.get("player"):
                    out[r["player"]] = r.get("notes") or ""
    except Exception:
        pass
    return out


@st.cache_data(ttl=3600, show_spinner=False)
def option_decisions(year: int) -> dict:
    """{norm: (decision, figure_M)} from data/option_decisions_<year>.csv."""
    out = {}
    name = f"option_decisions_{year}.csv"
    try:
        with open(Path(__file__).parent / "data" / name) as fh:
            for r in csv.DictReader(l for l in fh if l.strip() and not l.lstrip().startswith("#")):
                if r.get("player"):
                    try:
                        fig = float(r.get("figure_M") or 0) or None
                    except ValueError:
                        logger.warning("%s: unparseable figure_M %r for player %s",
                                       name, r.get("figure_M"), r["player"])
                        fig = None
                    out[normalize(r["player"])] = ((r.get("decision") or "").strip(), fig)
    except Exception:
        pass
    return out


@st.cache_data(ttl=3600, show_spinner=False)
def on_waivers_norms(today: str) -> frozenset:
    """Players master_roster says are STILL ON WAIVERS on `today` (YYYY-MM-DD).

    A waived player is not signable until he clears, which is 4pm Central two
    days after the release. Until then another team may only CLAIM him, so
    calling him "best available free agent right now" is wrong in exactly the
    way the card has been wrong three times before. Kevin Porter Jr. was
    headlining it the morning after being cut, with his claim window still open.

    The marker carries its own expiry date, so it clears itself and nobody has
    to remember to come back and remove it. `today` is an argument so the cache
    turns over with the date."""
    out = set()
    for nm, note in master_roster_notes().items():
        m = _ON_WAIVERS_RE.search(note or "")
        if m and today < m.group(1):
            out.add(normalize(nm))
    return frozenset(out)


@dataclass(frozen=True)
class FaMarket:
    """Who is off the market and why, for one set of board players. Build it
    with fa_market(); ask it in_class() / available_now() / mask()."""
    market: frozenset          # master_roster calls him a free agent
    off_market: frozenset      # under contract, or signed / opted in and not since freed
    unavail: frozenset         # retired, G League or overseas
    unavail_reason: dict       # norm -> "retired" / "g_league" / "overseas"
    waivers: frozenset         # still on waivers today: claimable, not signable
    status: dict = field(default_factory=dict)   # roster_status(): who holds no roster spot

    def in_class(self, norm: str, status) -> bool:
        """He reaches the market this cycle. WITHOUT the waivers exclusion: the
        hub line only says he gets there, and being cut is how he got there, so
        the claim holds while his claim window is still open. Retirement IS
        excluded, and the difference is not an inconsistency. Waivers are a date
        he passes through on his way onto the market; retirement means he never
        arrives on it."""
        return ((status in FA_STATUSES or norm in self.market)
                and norm not in self.off_market and norm not in self.unavail)

    def available_now(self, norm: str, status) -> bool:
        """A team could sign him today: in_class and not still on waivers."""
        return self.in_class(norm, status) and norm not in self.waivers

    def off_roster(self, norm: str) -> str | None:
        """roster_status() for one board player: "free agent", "on waivers" or
        "retired" when he holds no NBA roster spot today, else None."""
        return self.status.get(norm)

    def mask(self, df, norm_col: str = "norm", status_col: str = "Status"):
        """available_now over a frame, as a boolean Series aligned to df."""
        norms = df[norm_col]
        return ((df[status_col].isin(FA_STATUSES) | norms.isin(self.market))
                & ~norms.isin(self.off_market)
                & ~norms.isin(self.waivers)
                & ~norms.isin(self.unavail))


def season_line(prior: dict | None, cur: dict | None, bs_yr, prior_tag: str) -> dict:
    """The per-game line a player card prints beside its Barrett Score.

    ONE rule for every page that prints one (Trade Machine, Rosters): the line
    is the season the SCORE is on. `cur` is the player's current-season line
    and is used only when the score is the current season (bs_yr falsy);
    otherwise, or when there is no current line, the card shows the prior
    season's line and `box_yr` carries `prior_tag` (in the page's own tag
    format) so the line says which season it is. D-LEBRON is a full-season
    third-party metric with no current-season values, so `dl` always comes
    from the prior line.

    Rosters printed the PRIOR season's line for everybody until 2026-12-10,
    next to current-season scores and with no tag: 414 players showed last
    season's points beside this season's score, and 72 who had played (mostly
    rookies) showed no line at all. The Trade Machine had this rule in its
    own copy; both now call this one.
    """
    prior = prior or {}
    cur = None if bs_yr else cur
    line = cur or prior
    if not line:
        return {}
    out = {"ppg": line["ppg"], "apg": line["apg"], "rpg": line["rpg"],
           "dl": prior.get("dl")}
    if cur is None:
        out["box_yr"] = prior_tag
    return out


def redraft_today(players: list, blend, box_prior, box_cur, season: str,
                  prior_tag: str) -> list:
    """The Redraft board's "Today" numbers, from the sources every other page
    reads, laid over the pool's player list.

    cache/redraft_pool_v1.json carries 2025-26 numbers (its builder scores
    VALUE_SEASON), so the board showed last season's Barrett Score beside a
    Trade Machine and a Teams page that show this season's: Wembanyama 38.0
    against 52.8 (Barrett, 2026-12-10: "The numbers again should be from the
    same source as everything else, as they are currently from last year").

    `blend` is build_ranked_blended(season), the frame team_pages.json is built
    from: a player who has played this season carries this season's row, one
    who has not carries his last season's, and `score_season` says which. The
    WHOLE row moves together, so the score, TS% and DEF are always one
    season's. DEF is the row's d_lebron column, which is what the Rankings
    panel prints as DEF (for a live season it holds the defence blend).
    Points, rebounds and assists come from utils.season_line, the rule the
    Trade Machine and Teams cards use, so the line is the score's season.

    `bsyr` is set only when the numbers are NOT this season's, so the board can
    say which. A player the blend has never scored keeps the pool's row as it
    was (it has no numbers either). The list comes back sorted by score, best
    first, because auto-fill walks it in order and takes the first man free.
    """
    rows = NameIndex()
    for r in blend.itertuples():
        rows.add(str(r.Player), r)

    def num(v, k=1, scale=1.0):
        return None if v is None or v != v else round(float(v) * scale, k)

    out = []
    for p in players:
        q = dict(p)
        q["bsyr"] = None
        r = rows.get(p["n"])
        if r is not None:
            yr = getattr(r, "score_season", None) or season
            q["bsyr"] = None if yr == season else str(yr)
            q["bs"] = num(r.barrett_score)
            q["ts"] = num(getattr(r, "ts_pct", None), 1, 100.0)
            q["dleb"] = num(getattr(r, "d_lebron", None))
            gp, mpg = getattr(r, "GP", None), getattr(r, "MPG", None)
            q["gp"] = None if gp is None or gp != gp else int(gp)
            q["mpg"] = num(mpg)
            line = season_line(box_prior.get(p["n"]), box_cur.get(p["n"]),
                               q["bsyr"], prior_tag)
            q["pts"], q["reb"], q["ast"] = line.get("ppg"), line.get("rpg"), line.get("apg")
        else:
            # Never scored: no score to follow, so his line is the one /Rosters
            # and the Trade Machine print for him (season_line with no score
            # season), and bsyr carries its season when it is not this one, so
            # the board tags it as they do (Sean Pedulla's 2025-26 line was
            # shown untagged here and "(25-26)" there).
            line = season_line(box_prior.get(p["n"]), box_cur.get(p["n"]), None, prior_tag)
            if line:
                q["pts"], q["reb"], q["ast"] = line.get("ppg"), line.get("rpg"), line.get("apg")
                if line.get("box_yr"):
                    q["bsyr"] = line["box_yr"]
        out.append(q)
    out.sort(key=lambda q: (q.get("bs") is None, -(q.get("bs") or 0.0)))
    return out


def redraft_current_alltime(players: list, season: str, ladder: list,
                            per_season: int = 40) -> list:
    """The season being played, as All-time seasons (Barrett, 2026-12-12:
    "include current seasons in all time"). cache/redraft_alltime_v1.json stops
    at its ladder season because this season's ranks move every night and the
    file is built by hand, so these are made at request time.

    `players` are the Today rows (redraft_today, then positions and display
    names), so a 2026-27 season shows exactly the numbers Today shows for him.
    Only a player who has played this season counts (`bsyr` unset, a score).
    They are ranked by Barrett Score and the best `per_season` kept, as the
    file keeps its seasons, and each is paid what his rank earns on the same
    salary `ladder` ($M, richest first) every other season is priced by. The
    position is the first spot his Today position names ("PG/SG" is PG), as
    the file takes Basketball-Reference's first listing. `tm` is the team he
    plays for, or, unsigned now, the one he last played for."""
    played = [p for p in players if p.get("bsyr") is None and p.get("bs") is not None]
    played.sort(key=lambda p: -p["bs"])
    out = []
    for rank, p in enumerate(played[:per_season], 1):
        if rank > len(ladder):
            break
        pos = (p.get("pos") or "").split("/")[0].strip() or None
        out.append({"n": p["n"], "yr": season, "rank": rank, "sal": ladder[rank - 1],
                    "bs": p["bs"], "pts": p.get("pts"), "reb": p.get("reb"),
                    "ast": p.get("ast"), "ts": p.get("ts"), "dleb": p.get("dleb"),
                    "gp": p.get("gp"), "mpg": p.get("mpg"), "pid": p.get("pid"),
                    "tm": p.get("t25"), "pos": pos if pos in ("PG", "SG", "SF", "PF", "C") else None})
    return out


def master_roster_pos_rows(path=None) -> list:
    """[(display spelling, pos)] from data/master_roster.csv, in file order:
    the RAW position string, exactly what /Rosters hands display_position
    ("PG/SG", "G", "").

    Not team_suitors.roster_position_index(), which widens a bare group label
    ("G", "F") through group_flex, so the same function over it would answer
    differently for those rows. Comment and blank lines are dropped the way
    /Rosters' reader drops them (a blank left above the header makes
    DictReader read the blank AS the header).
    """
    p = Path(path) if path else Path(__file__).parent / "data" / "master_roster.csv"
    if not p.exists():
        return []
    lines = [ln for ln in p.read_text(encoding="utf-8").splitlines()
             if ln.strip() and not ln.lstrip().startswith("#")]
    return [((r.get("player") or "").strip(), (r.get("pos") or "").strip())
            for r in csv.DictReader(lines) if (r.get("player") or "").strip()]


def master_roster_positions(path=None) -> "NameIndex":
    """master_roster_pos_rows() behind the repo's name matcher. The first row
    of a name wins, as in scripts/build_redraft_pool.py."""
    idx = NameIndex()
    for nm, pos in master_roster_pos_rows(path):
        idx.add(nm, pos)
    return idx


def redraft_positions(players: list, overrides=None, roster=None) -> list:
    """The Redraft board's Today positions, as the Teams page and the Trade
    Machine show them: utils.display_position, the hand-set
    data/position_overrides.csv first, then the row's own `pos`.

    The pool copies `pos` from master_roster.csv when it is built
    (scripts/build_redraft_pool.py), which is the fallback /Rosters gives
    display_position too, but it never applied the overrides. So on 2026-12-10
    80 of 553 players read one position on Redraft and another on Teams and the
    Trade Machine: Luka Doncic PG/SG against PG, Kevin Durant SG/SF against
    PF/SF, Jaren Jackson Jr. C/PF against PF/C (Barrett: "the positions in
    redraft should also match everything else, remember to use the same source
    for as much as possible").

    `overrides` is position_override_index(), read where /Rosters reads it.
    `roster` is master_roster_positions(), the live file /Rosters reads, so a
    roster edit shows here when it shows there rather than after the nightly
    rebuilds the pool; the row's own `pos` (the pool's copy of the same
    column) is only the fallback for a name the file no longer has.
    Returns new rows; the input is not changed.
    """
    idx = position_override_index() if overrides is None else overrides
    return [{**q, "pos": display_position(
                q["n"], (roster.get(q["n"]) if roster is not None else None) or q.get("pos"), idx)}
            for q in players]


def free_agent_value(board_row, note: str = ""):
    """An unsigned player's estimated value in $M: THE rule /Rosters prices a
    free agent by and Redraft drafts him at. The free-agent board's value
    (`board_row`, his row of cache/fa_pool_v1.json) first; then the roster
    note's "est value $X.XM" phrase; None when neither says.

    Anchored on the PHRASE, never on any dollar figure in the note. The notes
    are prose and quote other money. /Rosters searched for a bare $N.NM and
    priced Haywood Highsmith at $7.9M, which is Phoenix's room under its hard
    cap ("PHX dropped to $7.9M ... est value $2.9M"), while Redraft had $2.9M;
    scripts/build_redraft_pool.py had already recorded the same failure
    (Cam Whitmore at Cleveland's dead money, John Konchar, Taj Gibson).
    """
    v = (board_row or {}).get("value")
    if v is not None:
        return float(v)
    m = re.search(r"est\s+value\s*\$([0-9.]+)M", note or "", re.I)
    return float(m.group(1)) if m else None


def redraft_fa_values(players: list, fa_values) -> list:
    """A Today free agent's price, as the Teams page prices him: the
    free-agent board's value (cache/fa_pool_v1.json) first, and the roster
    file's "est value $X.XM" note only where the board has none.

    The pool reads the note alone (scripts/build_redraft_pool.py), and the
    notes are written once, when a player is waived, while the board is
    rebuilt with the model. On 2026-12-10 two of the 27 differed: Killian Hayes
    was $6.2M here and $8.3M on Teams, Pat Connaughton $2.4M against $3.9M.

    Only rows the pool already prices from an estimate (`proj`) change; a
    signed salary is a contract, not an estimate. `fa_values` is a NameIndex
    of the board's rows (dicts with a "value" in $M), as /Rosters builds it.
    The pool priced the row by free_agent_value when it was built; this only
    re-reads the board, so the two pages agree the day the board changes.
    Returns new rows; the input is not changed.
    """
    out = []
    for q in players:
        v = free_agent_value(fa_values.get(q["n"])) if q.get("proj") else None
        out.append({**q, "sal": round(float(v), 2)} if v is not None else dict(q))
    return out


def roster_status(players, today: str | None = None) -> dict:
    """{norm: "free agent" / "on waivers" / "retired"} for the board players
    (spellings as the board writes them) who hold no NBA roster spot today.
    Everyone else, rostered or unknown, is absent.

    The board row still carries a player's LAST team and salary, which is right
    for the score it came from and wrong for anything that says he is on that
    team or under contract NOW. Until 2026-12-07 four surfaces said exactly
    that: Tony Bradley, waived by Utah on 11-30, kept a player page "Current
    deal runs through 2026-27", a Google preview and Person memberOf calling him
    a Jazz player paid $2.4M, and a search label. The player page (through
    FaMarket.off_roster), the SEO records (scripts/build_share_meta.py) and
    through them the search index all answer from THIS function.

    Two sources, joined through NameIndex as fa_market joins them:
      - master_roster `kind`: standard or two_way holds a spot, whatever else
        says; free_agent holds none.
      - data/unavailable_players.csv: retired, G League or overseas. It also
        covers players master_roster has NO row for at all (Nicolas Batum,
        retired; Kennedy Chandler, in the G League after a 10-day tag that
        conveyed no rights): without it those kept their last team everywhere.
    Retired outranks the rest (his row reads free_agent, correctly, and "free
    agent" is still the wrong thing to print about Chris Paul); then "on
    waivers", from the dated marker on_waivers_norms reads (his contract is
    still claimable, so he is not a free agent yet); G League and overseas
    players are "free agent", since no NBA team holds them.

    Deliberately reads no signing or option file: none decides a roster spot,
    and the nightly's fatal share_meta step must not fail over the accuracy
    tracker, whose reader raises on a torn file (review, 2026-12-07)."""
    kinds = NameIndex(master_roster_kinds())
    gone = NameIndex(unavailable_players())
    waivers = on_waivers_norms(today or _dt.date.today().isoformat())
    out = {}
    for p in (str(x) for x in players):
        k = kinds.get(p) or ""
        if k in ("standard", "two_way"):
            continue
        hit = gone.get(p)
        reason = hit.get("reason") if hit else None
        if k != "free_agent" and not reason:
            continue                     # the roster says nothing, nobody says he left
        n = normalize(p)
        out[n] = ("retired" if reason == "retired"
                  else "on waivers" if n in waivers
                  else "free agent")
    return out


def fa_market(players, today: str | None = None) -> FaMarket:
    """The off-market sets for these board players (spellings as the board
    writes them). Three sources, each answering only what it can, plus
    retirement and waivers:

    1. A tracked signing beats a stale feed status (the FA Watch card headlined
       James Harden hours after his 3yr/$97M).
    2. A RESOLVED option is off the market too, and the signings guard cannot
       see it, because an option exercise is deliberately NOT a tracked signing:
       the salary was set years ago, so scoring the model against it is not a
       fair test. Without this the card called Kevin Porter Jr. the best
       available free agent while he was under contract to Milwaukee on the
       $5.39M option he had exercised. po_in/to_in only: opting OUT, or having
       an option declined, genuinely does put a player on the market. The file
       is the offseason that set THIS season's contracts, SEASONS[0]'s year.
    3. Roster truth, the only source that can retire an option at all. The
       scraped feed records that an option EXISTS, never whether it was
       exercised. It is also the only source that reaches two-way deals and the
       exercises nobody wrote into the decisions file (DeAndre Ayton, Pat
       Connaughton, Jamaree Bouyea, Daeqwon Plowden, Olivier-Maxence Prosper).
       Joined through NameIndex, never a bare normalize() key: the roster spells
       him "L.J. Cryer", "P.J. Hall", "K.J. Simpson" where the pool says "LJ
       Cryer", "PJ Hall", "KJ Simpson", and an exact key reads all three as
       unmentioned, which here would mean available.

    A master_roster free_agent row OVERRIDES BOTH a tracked signing and an
    exercised option, and that ordering is load-bearing. Both of those record a
    PAST event; `kind` records the roster today, so when they disagree the
    roster is simply the more recent fact.
      - options: Gary Harris and D'Angelo Russell opted in in June and were
        waived in September. They are paid that money AND free to sign.
      - signings: Haywood Highsmith re-signed with PHX on 8/17, which is a
        tracked row, and PHX waived him again on 10/17. The signings guard alone
        kept him off the board as though the August deal still stood.
    Only an EXPLICIT free_agent row overrides, so a tracked signing still wins
    for a player master_roster does not mention. An EMPTY kind means master_roster
    says nothing, never "under contract": Kennedy Chandler and Nicolas Batum have
    no row in any contract file here, so absence has to mean show him.

    4. Retirement, which no other clause can express. A retired player's row
       still reads free_agent, correctly (he occupies nobody's roster spot), so
       he lands in `market` and the feed goes on calling him a UFA forever. Both
       are true and both are beside the point: "can be signed today" is false.
       Westbrook was headlining the card. Resolved through NameIndex against the
       BOARD's spelling: unavailable_players.csv writes "K.J. Simpson" where the
       board writes "KJ Simpson", and a missed key fails OPEN.
    5. Waivers: see on_waivers_norms."""
    players = [str(p) for p in players]
    kinds = NameIndex(master_roster_kinds())
    kind_by_norm = {normalize(p): (kinds.get(p) or "") for p in players}
    signed = set(tracked_signings())
    resolved = {k for k, (d, _f) in option_decisions(int(SEASONS[0][:4])).items()
                if d in ("po_in", "to_in")}
    contracted = {n for n, k in kind_by_norm.items() if k in ("standard", "two_way")}
    market = {n for n, k in kind_by_norm.items() if k == "free_agent"}
    off_market = ((signed | resolved) - market) | contracted
    gone = NameIndex(unavailable_players())
    reason = {}
    for p in players:
        hit = gone.get(p)
        if hit:
            reason[normalize(p)] = hit.get("reason")
    waivers = on_waivers_norms(today or _dt.date.today().isoformat())
    return FaMarket(market=frozenset(market), off_market=frozenset(off_market),
                    unavail=frozenset(reason), unavail_reason=reason,
                    waivers=frozenset(waivers),
                    status=roster_status(players, today))


def hub_market_clause(fm: FaMarket, norm: str, status, fa_year: int) -> str | None:
    """The player panel's verdict clause about free agency, or None.

    A player who holds no roster spot is ON the market already (or about to be,
    once he clears waivers), so "hits the market in 2027" was wrong for him:
    Tony Bradley's panel said it the week Utah waived him, beside a Free agents
    pill listing him as signable today. Retired, G League and overseas players
    get no clause, as before (FaMarket.in_class drops them too)."""
    off = fm.off_roster(norm)
    if off == "on waivers":
        return "on waivers now"
    if off == "free agent" and norm not in fm.unavail:
        return "a free agent now"
    # Every other off-roster player is retired, in the G League or overseas,
    # and in_class already says no to all three.
    if fm.in_class(norm, status):
        return f"hits the market in {fa_year}"
    return None


_OFF_ROSTER_NOTE = {
    "free agent": "Free agent · no current NBA contract.",
    # still under contract until he clears: a claiming team takes the deal over
    "on waivers": "On waivers · another team can claim his contract until he clears.",
    "retired": "Retired · no current NBA contract.",
}


def hub_deal_note(off: str | None, signed_M, contract_end: dict) -> str:
    """The player panel's one-line deal note, as HTML.

    off: FaMarket.off_roster for him (roster_status). It comes FIRST: a player
    who holds no roster spot has no deal running anywhere, whatever the
    contract-end map still holds. BBRef keeps a waived player's old contract
    and build_player_hub copies that map whole, so Tony Bradley's page read
    "Current deal runs through 2026-27" after Utah waived him, and Nicolas
    Batum's said the same under his RETIRED chip. It also outranks a tracked
    signing, the fa_market doctrine: Haywood Highsmith re-signed in August and
    was waived in October, and the roster is the later fact.

    signed_M: his tracked 2026 signing's first-year figure, if any. A player
    who has already signed must not also be told his "current deal runs
    through 2027-28": the contract-end scraper still carries his OLD deal, and
    the two lines contradicted each other.

    contract_end: his entry in the contract-end map ({} when he has none)."""
    if off:
        return f'<div class="hub-note">{_OFF_ROSTER_NOTE.get(off, _OFF_ROSTER_NOTE["free agent"])}</div>'
    if signed_M is not None:
        return ('<div class="hub-note">Signed a new deal this offseason'
                f' · <b>${signed_M:.1f}M</b> in 2026-27.</div>')
    if contract_end.get("end_season"):
        return (f'<div class="hub-note">Current deal runs through '
                f'<b>{html.escape(str(contract_end["end_season"]))}</b>'
                f' · next contract window '
                f'<b>{html.escape(str(contract_end.get("signing_season") or "now"))}</b>.</div>')
    return '<div class="hub-note">No future salary on the books · signing his next deal now.</div>'


def style_rookie_salary(row, rookie_scale: set):
    """Color the Salary cell purple for rookie-scale players."""
    result = pd.Series('', index=row.index)
    if 'Player' in row.index and normalize(str(row['Player'])) in rookie_scale:
        if 'Salary' in row.index:
            result['Salary'] = 'color: #a855f7; font-weight: bold'
    return result


# ── Data fetching ──────────────────────────────────────────────────────────────

# ── Generic disk-cache helpers (pickle for dicts/sets, parquet for DataFrames) ─
def _dc_path(name: str) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CACHE_DIR / name


# ── DATA_REV — the escape hatch for a cache file that is WRONG on production ──
# Render's /data disk seeds a repo cache file only when that FILENAME is
# missing, so re-committing a corrected file under the same name never reaches
# the live site: the first copy the disk ever saw wins forever. (The career
# loader in app.py already carries a scar from this rule.) Renaming is the only
# way through. Bump this token to reseed the caches that carry the CURRENT
# season, and commit files under the new name in the SAME change — a bump
# without the files leaves production with nothing on disk and nothing in the
# repo, and it rebuilds from the network on a request path.
#
#   r2 (2026-08-23): the disk's 2025-26 parquet was a mid-season snapshot. It
#   was missing 28 players outright (Moussa Diabaté, Dennis Schröder, ...), so
#   the site had no current-season score for them and fell back to their
#   2024-25 numbers -- visible as stale (24-25) tags on the depth chart and as
#   a 494-player board where the shipped data holds 522.
# r3 (2026-10-22): the live season was serving opening-night numbers two days
# on. The 30-day BBRef TTL that froze it is fixed above, but /data still held a
# raw parquet built from the frozen data, and seeding never overwrites an
# existing file, so production could not pick the fix up. A DATA_REV bump is
# the documented remedy and touches ONLY the current season: _raw_disk_path
# applies _rev_path solely when season == SEASONS[0], so the ~50 historical
# parquets keep their names and are never orphaned into a rebuild.
#   r4 (2026-10-22): the r3 parquet was rebuilt from BBRef HTML that requests
#   had decoded as latin-1, because BBRef sends a bare "text/html" with no
#   charset. Fifteen players arrived as mojibake ("Luka DonÄ\x8diÄ\x87"), their
#   names missed the salary join, and _build_raw_live's dropna dropped them from
#   the pool: Luka Doncic was simply absent from the Lakers' rankings. Fixed at
#   the source by utils._html_text, so this bump ships a parquet whose names
#   decode correctly: 297 players against r3's 284, the thirteen gained being
#   exactly the accented names, none lost. The two still absent, Chris Manon
#   and David Jones Garcia, are two-ways, which the ESPN salary feed omits for
#   unrelated and already-known reasons.
#   Checked and NOT the same bug as r2: the 2025-26 parquets carry 19 accented
#   names with zero mojibake, Diabate and Schroder among them, so r2 really was
#   the stale snapshot it says it was. They appear in both lists only because a
#   28-player gap was bound to include some accented names.
#   r5 (2026-10-23): the Oct 22 games were final on ESPN while stats.nba.com
#   timed out every data endpoint and Basketball-Reference still 404'd both box
#   scores, so they were hand-entered via data/provisional_box_scores.csv and
#   the pool went 297 -> 313. Shipping the rebuilt parquet is what puts them on
#   the site tonight; without the bump /data keeps the r4 copy forever.
#   NOTE: a bump moves EVERY _rev_path consumer, not just the one being fixed.
#   all_seasons_{0,500}_v7 resolve through it too, and _rev_path falls back to
#   the UNSUFFIXED name when the new one is missing, which on Render is the
#   original mojibake copy. So the all_seasons files are re-copied under r5
#   here, and check_season_surfaces.py now fails if any of them is missing.
#   r6 (2026-10-23): r5 shipped a pool with WASHINGTON MISSING. ESPN's salary
#   scrape came back short during that build, _build_raw_live drops any player
#   without a salary, and the board went out at 313 players with all ten
#   Washington names gone, Anthony Davis among them. Nothing raised. The cause
#   is fixed in fetch_salaries (stale beats partial) and check_season_surfaces
#   now fails when a team in the stat source is missing from the pool; this
#   bump is what gets the corrected 319-player file onto /data. It also carries
#   the first per-team availability pool.
#   r7 (2026-10-23): Basketball-Reference published the Oct 22 games, so the
#   provisional rows superseded themselves exactly as designed and the file is
#   retired. This ships the pool built purely from the real feed: 317 players,
#   every score within 0.02 of the hand-entered version, which is a decent
#   after-the-fact check on that transcription. The residual delta is pool
#   composition moving league-average TS, not a data disagreement.
#   r8 (2026-10-24): the Oct 23 slate, twelve games and twenty-four teams,
#   final on ESPN and not yet on BBRef. Ingested through the new
#   scripts/fetch_provisional_box_scores.py rather than by hand, because
#   twenty-four box scores is about three hundred players and transcription
#   does not scale. Pool 317 -> 344; 26 of 30 teams now on two games.
DATA_REV = "r75"  # 2026-10-27 slate (4 games)


def _rev_path(name: str) -> Path:
    """Cache path for a file whose contents include the CURRENT season.

    Prefers the DATA_REV copy, and falls back to the pre-revision name when
    only that exists, so a failed seed degrades to stale-but-present data
    rather than a network rebuild on a request path. When neither exists the
    revisioned path is returned, so writes always land on the current name.
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    stem, _, ext = name.rpartition(".")
    revved = CACHE_DIR / f"{stem}_{DATA_REV}.{ext}"
    if revved.exists():
        return revved
    legacy = CACHE_DIR / name
    return legacy if legacy.exists() else revved


@st.cache_data(ttl=3600, show_spinner=False)
def sparse_salary_seasons(playoffs: bool = False) -> frozenset:
    """The finished seasons of the pooled board where fewer than half the
    players have a salary on record (salary_coverage_note's test), read from
    the committed pool; empty when it cannot be read."""
    try:
        df = pd.read_parquet(all_seasons_path(0, playoffs=playoffs), columns=["Season", "salary"])
    except Exception:
        return frozenset()
    known = pd.to_numeric(df["salary"], errors="coerce").fillna(0) > 0
    share = known.groupby(df["Season"]).mean()
    return frozenset(s for s, v in share.items() if v < 0.5 and s != SEASONS[0])


def all_seasons_path(min_threshold: int = 0, playoffs: bool = False) -> Path:
    """The pooled all-seasons parquet. Public so callers outside this module
    (app.py's career loader) resolve the same revisioned file rather than
    hardcoding a version that silently drifts."""
    if playoffs:
        return _rev_path(f"all_seasons_{min_threshold}_playoff_"
                         f"{PLAYOFF_VERSION}_{FORMULA_VERSION}.parquet")
    return _rev_path(f"all_seasons_{min_threshold}_{FORMULA_VERSION}.parquet")

def season_is_live(season: str) -> bool:
    """True while `season` is still being PLAYED, roughly Oct 1 to Jun 30.

    The season the site SCORES (SEASONS[0]) is not always the season being
    played, and on 2026-10-20 those diverged for the first time: the board still
    scored 2025-26 while 2026-27 tipped off. _dc_fresh used to ask only whether
    the calendar month was outside (7, 8, 9), which is a proxy for "offseason"
    that silently breaks the moment the two disagree. It was therefore treating
    FINAL 2025-26 stats as live and queueing a background refetch every hour,
    forever, for numbers that cannot change again.

    Deriving it from the season label instead of a hand-set flag means the
    rollover cannot forget to update it: prepending a season to SEASONS is
    enough, and the old (7, 8, 9) behaviour still falls out of this for a season
    in its own summer.
    """
    start = int(season[:4])
    t = time.localtime()
    if t.tm_year == start and t.tm_mon >= 10:
        return True                      # tipped off, same calendar year
    if t.tm_year == start + 1 and t.tm_mon <= 6:
        return True                      # Jan through the June finals
    return False


def last_completed_season(season: str) -> str:
    """The most recent season actually PLAYED OUT, at or before `season`.

    End-of-season inputs -- All-NBA teams, award shares, anything voted on in
    May -- exist only for a season that has finished. A season still in progress
    has no such rows at all, so a lookup anchored on it does not return a
    partial answer, it returns nothing, and the caller cannot tell the
    difference between "no selections" and "not voted yet".

    Callers used to pass SEASONS[0] straight through, which was right only
    while SEASONS[0] WAS the last complete season. Those diverged on
    2026-10-20 (see season_is_live), and that is the whole bug class this
    helper exists to close.
    """
    if season_is_live(season):
        y = int(season[:4]) - 1
        return f"{y}-{(y + 1) % 100:02d}"
    return season


def live_min_threshold(season: str, games_played: int, playoff_mode: bool = False,
                       base: int | None = None) -> tuple[int, int, int]:
    """(default, slider_max, step) for a "minimum total minutes" control.

    DEFAULT_MIN_THRESHOLD is a floor for a COMPLETE season. Applied to a
    season three days old it does not filter noise, it empties the page: on
    2026-10-22 the whole league topped out at 41 total minutes, so Team
    Analysis filtered 297 players down to zero and then reported "salary
    coverage 0%" about the empty frame. The salaries were 100% present.

    So the floor scales with games played while a season is live and snaps
    back to the full value once it is complete. One game in, that is 6
    minutes; at 82 games it is 500 again.

    This lives in utils because the same control exists on several pages and
    the scaled version was written on only one of them. That is the same decay
    that left nine HTML fetches decoding as latin-1 while three carried a
    hand-written fix, and the cure is the same: one implementation, used
    everywhere, with a check that fails when a page stops using it.
    """
    # STEP 1, on every one of these. Barrett asked for it in as many words
    # after the step had been 50 (six positions across 0 to 305, with a default
    # of 61 that was not one of them) and then 10. One value for all three
    # branches, because the thing that made the old behaviour infuriating was
    # the step CHANGING under you: it keyed on the default, so it flipped from
    # 1 to 50 the week the default crossed 50. A step of 1 is also the only one
    # that can never put the default off its own grid.
    floor = DEFAULT_MIN_THRESHOLD if base is None else base
    if playoff_mode:
        return 100, 600, 1
    if season_is_live(season) and 0 < games_played < 82:
        default = max(1, round(floor * games_played / 82))
        return default, max(50, default * 5), 1
    return floor, 1500, 1


def _dc_fresh(path: Path, season: str | None = None, ttl: int | None = None) -> bool:
    if not path.exists():
        return False
    # Historical seasons are immutable — trust the committed disk cache for a
    # month so the live site never re-scrapes old Basketball-Reference pages
    # (a version bump changes the filename, so it still busts when data changes).
    # Current season auto-refreshes hourly DURING the season; in the offseason
    # (Jul–Sep) its stats are final too, so treat it as immutable — the hourly
    # "refresh" was pure churn that forced live NBA-API calls at request time.
    if ttl is not None:
        effective_ttl = ttl
    elif season is not None and not season_is_live(season):
        # The season is OVER, so its stats are final and the cache is immutable,
        # whether it is an ancient season or the one we currently score. A
        # version bump changes the filename, so this still busts when the data
        # itself changes. Keying on "is it being played" rather than on
        # "season != SEASONS[0]" is what fixes the 2026-10-20 divergence: with
        # the old test, FINAL 2025-26 was the scored season and so counted as
        # mutable, and every cache older than its TTL queued a refetch forever.
        return True
    elif season is not None:
        effective_ttl = 3600            # in progress: new box scores every night
    else:
        effective_ttl = 2_592_000       # caller named no season
    return (time.time() - path.stat().st_mtime) < effective_ttl

def _pkl_load(path: Path):
    return pickle.loads(path.read_bytes())

def _pkl_save(path: Path, obj) -> None:
    # Atomic write (tmp sibling + os.replace), mirroring _atomic_to_parquet:
    # a writer killed mid-write (deploy SIGTERM) would otherwise leave a
    # truncated pkl whose fresh mtime makes stale-beats-empty trust it.
    tmp = path.with_suffix(path.suffix + f".tmp{os.getpid()}-{threading.get_ident()}")
    try:
        tmp.write_bytes(pickle.dumps(obj))
        os.replace(tmp, path)
    except Exception as e:
        # A full/unwritable cache disk silently degrades every scraper to
        # "never caches" — surface it in the logs rather than failing silently.
        logger.warning("cache write failed for %s: %s", path, e)
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _atomic_to_parquet(df: pd.DataFrame, path: Path) -> None:
    """Write a parquet atomically (tmp file + os.replace, same filesystem).

    pyarrow writes in place, so a writer killed mid-write (deploy SIGTERM
    killing daemon threads, a one-shot script exiting) would otherwise leave a
    truncated file whose fresh mtime makes it look valid. With the tmp+replace
    dance, readers only ever see the old-complete or new-complete file and a
    kill just abandons the tmp file.
    """
    tmp = path.with_suffix(path.suffix + f".tmp{os.getpid()}-{threading.get_ident()}")
    df.to_parquet(tmp, index=False)
    os.replace(tmp, path)


# ── never block a visitor request on the network ──────────────────────────────
# A request must never wait on stats.nba.com. Its retry loops are 3 attempts at
# a 15s timeout, which is exactly where the 45 seconds a visitor saw came from,
# and they end by serving the same stale parquet the request already had in
# hand. So the request path returns what is on disk and any refresh happens on a
# daemon thread.
#
# File mtime cannot be trusted as the freshness signal here. Render's /data copy
# is seeded once with shutil.copy2, which PRESERVES mtime, and the seed is
# gap-fill only so it never overwrites. That copy is therefore permanently old
# however recent the committed file is, which is why raising a TTL looked right
# locally and changed nothing in production.
# _refresh_in_background() below already does exactly this; these fetchers had
# simply never been wired to it.


def _league_team_gp_live(season: str, season_type: str, attempts: int = 2,
                         timeout: int = 15) -> dict | None:
    """{TEAM_ID: games played} from the stats site's team totals
    (LeagueDashTeamStats), or None when it cannot be read."""
    delay = 1
    for i in range(attempts):
        try:
            from nba_api.stats.endpoints import leaguedashteamstats as _ldts
            d = _ldts.LeagueDashTeamStats(
                season=season, season_type_all_star=season_type,
                per_mode_detailed="PerGame", timeout=timeout).get_data_frames()[0]
            out = {}
            for t, g in zip(pd.to_numeric(d["TEAM_ID"], errors="coerce"),
                            pd.to_numeric(d["GP"], errors="coerce")):
                if t == t and g == g:
                    out[int(t)] = int(g)
            return out or None
        except Exception:
            if i + 1 < attempts:
                time.sleep(delay)
                delay = min(delay * 2, 8)
    return None


def _attach_team_gp(df: "pd.DataFrame", before: dict | None,
                    after: dict | None) -> "pd.DataFrame":
    """The NBA feed's player table with TEAM_GP on every row (its team's
    games, from the stats site's team totals), or the table untouched, with
    the reason logged, when the totals were not read twice alike: once just
    before the player table and once just after it. Two reads that differ
    mean a game went final while the table was being read, so which side of
    it the table is on cannot be known. A team the totals do not list gets
    no figure, and the reader falls back to its players for that team alone.

    NOT CHECKED AGAINST THE PLAYERS. A first version refused the totals for
    all 30 teams when any team's total sat below one of its own players, on
    the idea that only stale totals could do that. A player filed under a
    team he has not played for yet can do it too, carrying his old team's
    games: Zeke Nnaji, listed under the Clippers with 7 of Denver's games on
    2026-12-22, shows the filing, though his 7 sat well below the Clippers'
    28 (see _team_gp_floor). So one such row could switch the totals off
    league-wide, and the check could not see the stale totals it was for, on
    a team with no every-game player (review, 2026-12-22).

    What two reads alike cannot rule out is the stats site serving the
    totals from a different moment than the player table, for example from
    a cache. Totals a game OLDER fold a published game in a second time,
    which the nightly's provisional line counts (players carrying a game the
    feed has not published; 0 on a morning run). Totals a game NEWER are
    quieter. The game reads as published, so the nightly's step 2 does not
    fetch its box score, the merge settles both teams' blocks by their own
    counts if the blocks exist, and the availability denominator counts the
    game. Both teams' players then sit a game short and are judged against
    it, in the per-game panel and the defensive blend the nightly commits,
    until the next nightly, and no VERIFY line shows it (review, 2026-12-23).
    Neither has been seen. Both need a game to go final around the moment
    of the fetch. A morning run is usually hours past the last game, but a
    run on a day with afternoon games (weekends, Christmas) can land near one.
    """
    if not before or not after:
        logger.warning("team games: the stats site's team totals were not read; the "
                       "provisional merge reads each team's games off its players")
        return df
    if before != after:
        moved = sorted(t for t in set(before) | set(after) if before.get(t) != after.get(t))
        logger.warning("team games: the team totals changed while the player table was "
                       "read (%d team(s)); not attached", len(moved))
        return df
    if "TEAM_ID" not in df.columns:
        logger.warning("team games: the player table has no TEAM_ID; not attached")
        return df
    out = df.copy()
    tid = pd.to_numeric(out["TEAM_ID"], errors="coerce")
    out[TEAM_GP_COL] = pd.to_numeric(
        tid.map(lambda t: before.get(int(t)) if t == t else None), errors="coerce")
    return out


def _league_stats_live(season: str, season_type: str, path):
    """The blocking NBA-API fetch. Only called with no cache on disk, or from a
    background thread.

    For the live regular season, the one frame the provisional merge reads,
    the stats site's team totals are read just before and just after the
    player table and written onto it as TEAM_GP (_attach_team_gp).

    NOTHING ON RENDER: None at once, what three failed tries return. It cannot
    reach the stats site, and this ran there on visitor request paths
    (_bootstrap_warm after every deploy, Search and the Contract Predictor
    whenever the hour's memo of fetch_league_stats lapsed) for ~52 s of
    timeouts and back-off, for a frame that never came (review, 2026-12-23).
    Every caller already reads the empty frame fetch_league_stats makes of
    None as "use Basketball-Reference's table", which is what Render's
    frames are, carrying their own team count (_bref_team_games)."""
    if _on_render():
        return None
    time.sleep(0.5)
    bracket = season == SEASONS[0] and season_type == "Regular Season"
    before = _league_team_gp_live(season, season_type) if bracket else None
    result = None
    delay = 1
    for _ in range(3):
        try:
            result = leaguedashplayerstats.LeagueDashPlayerStats(
                season=season,
                per_mode_detailed="PerGame",
                season_type_all_star=season_type,
                timeout=15,
            )
            break
        except Exception:
            time.sleep(delay)
            delay = min(delay * 2, 15)
    if result is None:
        return None
    df = result.get_data_frames()[0]
    if bracket:
        try:
            after = _league_team_gp_live(season, season_type) if before else None
            df = _attach_team_gp(df, before, after)
        except Exception as e:                                   # noqa: BLE001
            logger.warning("team games: not attached (%s: %s)", type(e).__name__, e)
    try:
        _atomic_to_parquet(df, path)
    except Exception:
        pass
    return df


# League-stats files known to be WRONG on disk. fetch_league_stats answers an
# empty frame for them, which every consumer already reads as "use
# Basketball-Reference's table" (build_raw, the career fast path, the component
# distribution), so the fix needs no second code path. Measured, not suspected:
# tests/test_history_and_availability.py holds each entry to its evidence.
UNTRUSTED_LEAGUE_FEEDS = {
    # 2003-04 playoffs: most teams carry about a third of their real minutes
    # (Steve Francis 14.2 a game against Basketball-Reference's 44.4; Houston's
    # players add up to 31% of five 48-minute games) and 19 players are
    # missing, Kobe Bryant, Reggie Miller, Jermaine O'Neal and Richard Hamilton
    # among them. Found 2026-12-11 when scripts/rebuild_history.py refused the
    # board it built from this file.
    ("2003-04", "Playoffs"),
    # 2025-26 playoffs: saved on 2026-06-04, between Games 1 and 2 of the
    # Finals, so every Knicks and Spurs player is up to four games short (New
    # York's most-used player 15 games of 19, San Antonio's 19 of 23;
    # Wembanyama 18 of 22). Found 2026-12-11 by review, against the series
    # totals in data/playoff_rounds.json.
    ("2025-26", "Playoffs"),
}


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_league_stats(season: str, season_type: str = "Regular Season") -> pd.DataFrame:
    """Per-game player stats for one season.

    season_type controls regular season vs playoffs, accepts NBA Stats API's
    own values: "Regular Season" (default) or "Playoffs". Each variant gets
    its own disk cache so the two modes don't clobber each other.
    """
    if (season, season_type) in UNTRUSTED_LEAGUE_FEEDS:
        return pd.DataFrame()
    suffix = "_playoff" if season_type == "Playoffs" else ""
    path = _dc_path(f"league_stats_{season.replace('-','_')}{suffix}.parquet")
    # A FINISHED season with no feed on disk and a Basketball-Reference table
    # that is: the table is what its board was built from (the 2022-23 to
    # 2024-25 postseasons), and asking the NBA instead blocked a request path
    # for up to ~50 s a season on Render, which cannot reach it (review,
    # 2026-12-11: every Contract Predictor run asks for a playoff career).
    if (not path.exists() and season != SEASONS[0]
            and bref_stats_path(season, season_type == "Playoffs").exists()):
        return pd.DataFrame()
    stale = None
    if path.exists():
        try:
            stale = pd.read_parquet(path)
        except Exception:
            stale = None
    # ORDER MATTERS. The freshness gate comes first and is authoritative,
    # because an EMPTY parquet is a legitimate answer: every season before
    # 1996-97 has a league-stats file with zero rows, and _dc_fresh treats
    # historical seasons as immutable so those return instantly. Gating on
    # len(stale) instead sent all of them to the network, and since
    # fetch_player_full_career calls this once PER SEASON, loading Michael
    # Jordan's career meant a dozen blocking fetches back to back.
    if stale is not None and _dc_fresh(path, season=season):
        return stale
    # Stale but readable and non-empty: serve it now and refresh behind the
    # visitor. This is the hub's stat line path (_hub_counting), the one that
    # made SELECTING a player hang while the site itself stayed fast.
    if stale is not None and len(stale):
        _refresh_in_background(
            str(path), lambda: _league_stats_live(season, season_type, path))
        return stale
    # Nothing on disk at all. This one has to block; there is nothing to serve.
    # Except on Render, where _league_stats_live answers None at once: there
    # it is the expected answer, not a failure worth a warning every hour.
    df = _league_stats_live(season, season_type, path)
    if df is None:
        if not _on_render():
            logger.warning("league stats fetch failed for %s and no cache on disk", season)
        return pd.DataFrame()
    return df


@st.cache_data(ttl=3600, show_spinner="Fetching advanced stats...")
def fetch_advanced_stats(season: str, season_type: str = "Regular Season",
                         _force: bool = False) -> pd.DataFrame:
    """Per-game ADVANCED player stats for one season (NBA Stats API
    MeasureType=Advanced). Returns USG_PCT, TS_PCT, PIE, AST_PCT, REB_PCT,
    OREB_PCT, DREB_PCT, OFF_RATING, DEF_RATING, NET_RATING, EFG_PCT, AST_TO,
    AST_RATIO, TM_TOV_PCT, PACE alongside PLAYER_ID/PLAYER_NAME.

    Available back to 1996-97. Disk-cached per season+type. These are the
    possession- and team-context metrics that can't be derived from the
    box score alone (usage rate, on/off ratings, impact estimate)."""
    suffix = "_playoff" if season_type == "Playoffs" else ""
    path = _dc_path(f"adv_stats_{season.replace('-','_')}{suffix}.parquet")
    stale = None
    if path.exists():
        try:
            stale = pd.read_parquet(path)
        except Exception:
            stale = None
    # Freshness gate FIRST and authoritative: an empty frame is a legitimate
    # answer for a season the API has no advanced stats for, and gating on
    # len() instead would send every one of those to the network. That is the
    # exact mistake that made Compare Players crawl earlier today.
    if not _force and stale is not None and _dc_fresh(path, season=season):
        return stale
    # Render cannot reach the stats site (_on_render): what the loop below ends
    # in, at once. With nothing on disk, the live season there, that loop is
    # EIGHT tries at 15 s with back-off, about 3 min, and it ran inside the
    # Contract Predictor's request (get_player_features) on each hour's memo
    # miss, to hand back an empty frame (Barrett: "fix all of those", 2026-12-24).
    if _on_render():
        return stale if stale is not None else pd.DataFrame()
    if not _force and stale is not None and len(stale):
        _refresh_in_background(str(path), lambda: fetch_advanced_stats.__wrapped__(
            season, season_type, True))
        return stale
    from nba_api.stats.endpoints import leaguedashplayerstats as _ldps
    time.sleep(0.5)
    result = None
    delay = 1
    attempts = 0
    # Bounded + fail-fast (timeout=15); a stale parquet always beats blocking the
    # request — same stale-while-error treatment as fetch_league_stats.
    while result is None and attempts < (3 if stale is not None else 8):
        try:
            result = _ldps.LeagueDashPlayerStats(
                season=season,
                per_mode_detailed="PerGame",
                season_type_all_star=season_type,
                measure_type_detailed_defense="Advanced",
                timeout=15,
            )
        except Exception:
            attempts += 1
            time.sleep(delay)
            delay = min(delay * 2, 15)
    if result is None:
        if stale is not None:
            logger.warning("advanced stats refresh failed for %s — serving stale parquet", season)
            return stale
        return pd.DataFrame()
    df = result.get_data_frames()[0]
    try:
        _atomic_to_parquet(df, path)
    except Exception:
        pass
    return df


# ── HTML decoding ────────────────────────────────────────────────────────────
# requests guesses a response's encoding from the HTTP Content-Type header, and
# when a server sends no charset there it falls back to ISO-8859-1, because RFC
# 2616 said to. Basketball-Reference sends a bare "text/html" and a document
# that declares <meta charset="utf-8">, so r.text silently decoded every UTF-8
# name as latin-1: "Luka Dončić" arrived as "Luka DonÄ\x8diÄ\x87".
#
# That is not a cosmetic bug. normalize() folds accents, so a correctly decoded
# "Dončić" matches ESPN's ASCII "Doncic" and the salary join succeeds. Mojibake
# normalizes to "dona\x8dia\x87", the join misses, and _build_raw_live's
# dropna(subset=["salary"]) removes the player from the pool entirely. On
# 2026-10-22 that is why Luka Dončić was missing from the Lakers' rankings,
# along with fourteen other players with accented names.
#
# This was already diagnosed and hand-patched at five call sites with a local
# r.encoding = "utf-8", and the sites added later missed it. One helper, used
# everywhere, is the only version of this fix that stays fixed; the companion
# check is scripts/check_html_decoding.py.
#
# The rule is what a browser does: an explicit charset in the HTTP header wins,
# otherwise the document's own <meta charset> decides, otherwise UTF-8. Never
# blanket-force UTF-8, because ESPN's salary pages DO declare iso-8859-1 and
# overriding a server that was explicit is how you create the mirror of this
# bug in the other direction.
_META_CHARSET_RE = re.compile(rb"""<meta[^>]+charset=["']?\s*([a-zA-Z0-9_-]+)""", re.I)


def _html_text(r: requests.Response) -> str:
    """A response's body decoded the way a browser would decode it.

    Use this instead of r.text anywhere the result is parsed as HTML.
    """
    if "charset" in (r.headers.get("Content-Type") or "").lower():
        return r.text                      # the server was explicit; honour it
    m = _META_CHARSET_RE.search(r.content[:4096])
    if m:
        try:
            enc = m.group(1).decode("ascii", "ignore").strip().lower()
            "".encode(enc)                 # reject a charset Python cannot use
            r.encoding = enc
            return r.text
        except (LookupError, UnicodeError):
            pass
    r.encoding = "utf-8"
    return r.text


@st.cache_data(ttl=86400)
@st.cache_data(ttl=3600, show_spinner="Fetching salary data...")
def _salary_cache_path(espn_year: int) -> Path:
    """Last COMPLETE ESPN salary scrape for a season. See fetch_salaries."""
    return _dc_path(f"espn_salaries_v1_{espn_year}.parquet")


# ESPN's salary pages begin with 1999-2000 (espn_year 2000). For an earlier
# year ESPN does not say so: it serves its DEFAULT page, the current season's
# salaries, under the old year's URL. Fifteen such pages were cached locally as
# espn_salaries_v1_1985 ... _1999, byte-identical copies of the 2025-26 list
# (Stephen Curry at $62.6M), and _build_raw_live joins them by exact name, so a
# rebuilt 1990s season would have paid anyone sharing a current player's name
# that player's salary. Found 2026-12-11; no saved season carried one yet.
ESPN_FIRST_SALARY_YEAR = 2000


def fetch_salaries(espn_year: int) -> pd.DataFrame:
    if int(espn_year) < ESPN_FIRST_SALARY_YEAR:
        return pd.DataFrame(columns=["name", "salary"])
    rows = []
    truncated = False
    for page in range(1, 15):
        url = f"https://www.espn.com/nba/salaries/_/year/{espn_year}/page/{page}"
        r = None
        for _attempt in range(2):     # one retry: a single flaky page used to
            try:                      # truncate the whole salary list silently
                r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
                break
            except Exception:
                r = None
                time.sleep(1.0)
        if r is None:
            truncated = True
            break
        soup = BeautifulSoup(_html_text(r), "html.parser")
        tables = soup.find_all("table")
        if not tables:
            # No table can mean "past the last page", which is normal, or a
            # bad response, which is not. Treat a FIRST-page miss as a failure
            # and anything later as the end of the list.
            if page == 1:
                truncated = True
            break
        df = pd.read_html(io.StringIO(str(tables[0])))[0]
        data = df[df[0] != "RK"]
        if data.empty:
            break
        rows.append(data)
    if not rows:
        # Nothing came back: an outage, a blocked request, or no network. That
        # is not "this year has no salaries", so serve the last complete scrape
        # when there is one (stale beats empty, the doctrine below). A rebuild
        # of a finished season otherwise lost every ESPN-priced player.
        try:
            prev = pd.read_parquet(_salary_cache_path(espn_year))
            if len(prev):
                logger.warning("ESPN salaries for %s: fetch returned nothing - "
                               "serving the cached copy (%d rows)", espn_year, len(prev))
                return prev
        except Exception:
            pass
        return pd.DataFrame(columns=["name", "salary"])
    combined = pd.concat(rows, ignore_index=True)
    combined.columns = ["rank", "name_pos", "team", "salary"]
    combined["name"] = combined["name_pos"].str.replace(r",\s*\w+$", "", regex=True).str.strip()
    combined["salary"] = combined["salary"].str.replace(r"[\$,]", "", regex=True).astype(float)
    out = combined[["name", "salary"]]

    # STALE BEATS PARTIAL. A short read here does not look like an error
    # anywhere downstream: _build_raw_live does dropna(subset=["salary"]), so
    # every player this scrape happened to miss is silently DELETED from the
    # board. On 2026-10-23 two rebuilds twenty minutes apart lost ten entirely
    # different players each, and one of them dropped Washington's whole roster
    # including Anthony Davis, who had been sixth on the board that morning.
    # Nothing raised and the page looked normal with 313 players instead of 319.
    #
    # So the last complete scrape is kept on disk and a materially smaller one
    # is refused in its favour. Same doctrine as the other fetchers: serve the
    # stale thing rather than publish a confidently wrong one.
    try:
        prev = pd.read_parquet(_salary_cache_path(espn_year))
    except Exception:
        prev = None
    if prev is not None and len(prev) and len(out) < 0.9 * len(prev):
        logger.warning(
            "ESPN salaries for %s came back short (%d rows vs %d cached%s) - "
            "serving the cached copy so players are not dropped from the pool",
            espn_year, len(out), len(prev), ", scrape truncated" if truncated else "")
        return prev
    if len(out) >= 50:
        try:
            _atomic_to_parquet(out, _salary_cache_path(espn_year))
        except Exception:
            pass
    return out


@st.cache_data(ttl=86400, show_spinner=False)
def fetch_hoopshype_salaries(season: str) -> dict:
    """Fallback salary source from HoopsHype. Returns {normalized_name: salary}."""
    start_year = season.split("-")[0]
    end_year = str(int(start_year) + 1)
    urls_to_try = [
        f"https://hoopshype.com/salaries/players/{start_year}-{end_year}/",
        f"https://hoopshype.com/salaries/players/{start_year}-{end_year[-2:]}/",
    ]
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
    }
    for url in urls_to_try:
        try:
            r = requests.get(url, headers=headers, timeout=10)
            if r.status_code != 200:
                continue
            soup = BeautifulSoup(_html_text(r), "html.parser")
            table = (
                soup.find("table", {"class": lambda c: c and "hh-salaries" in c})
                or soup.find("table", class_="hh-salaries-table")
                or soup.find("table")
            )
            if not table:
                continue
            result = {}
            for row in table.find_all("tr")[1:]:
                cols = row.find_all("td")
                if len(cols) < 2:
                    continue
                name = cols[1].get_text(strip=True)
                if not name:
                    continue
                for col_idx in (2, 3):
                    if col_idx >= len(cols):
                        break
                    sal_text = cols[col_idx].get_text(strip=True).replace("$", "").replace(",", "")
                    try:
                        result[normalize(name)] = float(sal_text)
                        break
                    except ValueError:
                        continue
            if result:
                return result
        except Exception:
            continue
    return {}


# ── Basketball Reference team-page salary scraper ─────────────────────────────
# For seasons before 1999-2000 ESPN's salary pages don't exist. BBRef has
# salary tables on each team's season page (hidden inside HTML comments to
# defeat scrapers — we extract them anyway). One season costs ~30 HTTP
# requests so the result is cached aggressively to disk.

_BREF_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36"
)


def _bref_team_abbrs(end_year: int) -> list[str]:
    """All NBA team abbreviations active in the given season (end-year).
    Raises on rate-limit so the caller can back off instead of caching empty.
    """
    url = f"https://www.basketball-reference.com/leagues/NBA_{end_year}.html"
    r = requests.get(url, headers={"User-Agent": _BREF_UA}, timeout=15)
    if r.status_code == 429:
        raise RuntimeError(f"BBRef rate-limited on {url}")
    if r.status_code != 200:
        return []
    return sorted(set(re.findall(rf"/teams/([A-Z]{{3}})/{end_year}\.html", _html_text(r))))


def _bref_team_salaries(team_abbr: str, end_year: int):
    """One team's salary table (hidden in an HTML comment on BBRef), as
    (player, salary, Basketball-Reference player id) rows.

    [] when the page answered and has no salary table: Basketball-Reference
    has no record for that team-season (1986-87 Golden State, Clippers,
    Milwaukee, Portland, Sacramento and Seattle; 1989-90 Indiana, Minnesota and
    Orlando; its player pages skip the same seasons). None when the page did
    not answer, which a later try can fix. Raises on rate-limit so the caller
    can back off.

    The player id is the name cell's own (data-append-csv, "jonesch02"): two
    players of one name on one page are two rows (1988-89 Washington paid one
    Charles Jones $300,000 and the other $100,000), and only the id says whose
    figure is whose.
    """
    url = f"https://www.basketball-reference.com/teams/{team_abbr}/{end_year}.html"
    try:
        r = requests.get(url, headers={"User-Agent": _BREF_UA}, timeout=15)
        if r.status_code == 429:
            raise RuntimeError(f"BBRef rate-limited on {url}")
        if r.status_code != 200:
            return None
        from bs4 import Comment
        soup = BeautifulSoup(_html_text(r), "html.parser")
        for comment in soup.find_all(string=lambda x: isinstance(x, Comment)):
            if 'id="salaries2"' not in comment:
                continue
            inner = BeautifulSoup(comment, "html.parser")
            tbl = inner.find("table", id="salaries2")
            if tbl is None or tbl.find("tbody") is None:
                continue
            rows = []
            for tr in tbl.find("tbody").find_all("tr"):
                cells = tr.find_all(["th", "td"])
                if len(cells) < 3:
                    continue
                player = cells[1].get_text(strip=True)
                sal_txt = cells[2].get_text(strip=True)
                if not player or not sal_txt:
                    continue
                bid = cells[1].get("data-append-csv")
                if not bid:
                    a = cells[1].find("a", href=True)
                    m = re.search(r"/players/[a-z]/([a-z0-9]+)\.html", a["href"]) if a else None
                    bid = m.group(1) if m else None
                # a player id is letters then two digits; the cell also says
                # "multiple" (1986-87 New York's Gerald Henderson), whose figure
                # then filed under one shared key
                if bid and not re.fullmatch(r"[a-z]+\d{2}", str(bid)):
                    bid = None
                try:
                    salary = float(re.sub(r"[\$,]", "", sal_txt))
                    rows.append((player, salary, bid))
                except ValueError:
                    continue
            return rows
        return []
    except RuntimeError:
        # The rate limit, raised above. It used to be swallowed by the line
        # below, so a 429 read as "this team has no salaries": the scraper
        # kept going at full speed, every later team came back empty, and the
        # partial table was cached as complete (1998-99 kept 246 salaries,
        # 2003-04 173, 1990-91 53), which is how whole seasons lost players.
        raise
    except Exception:
        return None


@st.cache_data(ttl=30 * 86_400, show_spinner=False)
def fetch_bref_salaries(season: str) -> dict:
    """Aggregated salary lookup from BBRef team pages.

    Returns {normalized_name: salary}. The fallback for a season ESPN does not
    cover (before 1999-2000) or covers only in part, which for a FINISHED
    season is any gap at all (see _build_raw_live). Cached in Streamlit and on
    disk, and on disk only when every team's page answered.
    """
    disk_path = _dc_path(f"bref_salaries_{season}.pkl")
    if _dc_fresh(disk_path, ttl=30 * 86_400):
        try:
            return _pkl_load(disk_path)
        except Exception:
            pass

    try:
        prev = _pkl_load(disk_path) if disk_path.exists() else {}
    except Exception:
        prev = {}
    try:
        result, missing = scrape_bref_salaries(season)
    except BrefRateLimited as e:
        # Rate-limited partway: the teams answered before the 429 still serve
        # this build, laid over what an earlier run kept. Nothing is written.
        return {**prev, **e.table}
    except RuntimeError:
        # Rate-limited before any team page (the team list itself).
        return dict(prev)
    # Cache a table only when EVERY team's page gave salaries. A partial one
    # looks fresh for 30 days and silently prices only part of the league;
    # see _bref_team_salaries. A partial scrape still serves this build, laid
    # over what an earlier run kept.
    if result and not missing:
        try:
            _pkl_save(disk_path, result)
        except Exception:
            pass
        return result
    return {**prev, **result}


# Basketball-Reference allows about 20 requests a minute and jails an IP that
# goes faster; this repo's own rule is one request every 3.5 seconds.
BREF_REQUEST_GAP_S = 3.5


class BrefRateLimited(RuntimeError):
    """Basketball-Reference answered 429 partway through a season's team pages.
    Carries what the pages before it gave (`rows_by_team`, and `table` built
    from them) and the teams still unread (`missing`), so a caller that can
    use part of a season is not handed nothing. Still a RuntimeError: a
    caller that must stop on a rate limit stops."""

    def __init__(self, message: str, rows_by_team=None, missing=None):
        super().__init__(message)
        self.rows_by_team = dict(rows_by_team or {})
        self.missing = list(missing or [])

    @property
    def table(self) -> dict:
        return bref_salary_table(self.rows_by_team)


def scrape_bref_team_rows(season: str, abbrs=None) -> tuple:
    """({team: [(player, salary, bref id), ...]}, [teams whose page did not
    answer]) for one season, one Basketball-Reference team page every
    BREF_REQUEST_GAP_S. A team whose page answered with no salary table is in
    the first, with no rows: Basketball-Reference has no record for it, and
    asking again changes nothing (1986-87 has six such teams, 1989-90 three).
    Only a page that did not answer is missing. `abbrs` reads just those
    teams (a retry) without asking for the team list. Raises BrefRateLimited
    on a 429, carrying the teams read before it. No cache."""
    end_year = season_to_espn_year(season)
    if abbrs is None:
        abbrs = _bref_team_abbrs(end_year)
        if not abbrs:
            return {}, ["(team list)"]
    abbrs = list(abbrs)
    rows_by_team: dict = {}
    missing: list = []
    for i, abbr in enumerate(abbrs):
        time.sleep(BREF_REQUEST_GAP_S)       # after the team-list request too
        try:
            rows = _bref_team_salaries(abbr, end_year)
        except RuntimeError as e:
            raise BrefRateLimited(str(e), rows_by_team, missing + abbrs[i:]) from e
        if rows is None:
            missing.append(abbr)
        else:
            rows_by_team[abbr] = rows
    return rows_by_team, missing


# A bref_salary_table key holding ONE player's pages, by Basketball-Reference's
# id for him ("bref:jonesch02"); every other key is a normalized name. No
# normalize()d name contains a colon.
BREF_SALARY_ID_KEY = "bref:"


def bref_salary_table(rows_by_team: dict) -> dict:
    """{normalized name: {team: salary}} from scrape_bref_team_rows' per-team
    rows, and {"bref:<id>": {team: salary}} for every row that carries
    Basketball-Reference's player id; bref_salary_lookup decides which page
    prices which player.

    Keyed by the name alone, the last team page read won: 1998-99 has two
    Charles Smiths on Basketball-Reference's pages, the Clipper who played
    (PLAYER_ID 1520, $677,080) and the Spur who did not ($4,375,143), and the
    Clipper was paid the Spur's salary; 2012-13's two Chris Johnsons (MIN and
    MEM) were both paid one of them. Two of one name on ONE page make the
    name's figure for that team unknown (NaN): 1988-89 Washington lists two
    Charles Joneses, at $300,000 and $100,000, and the name alone cannot say
    which is which; the id entries can. Tables saved before 2026-12-11 hold a
    bare number where the pages agreed, and none hold ids; the lookup reads
    those too."""
    seen: dict = {}
    by_id: dict = {}
    for abbr in sorted(rows_by_team):
        for row in rows_by_team[abbr]:
            player, salary = row[0], float(row[1])
            bid = row[2] if len(row) > 2 else None
            # A page that lists a player at $0 (a two-way deal, a camp cut)
            # says nothing about his pay: kept, the $0 on his own team's page
            # outranked the real figure on another (2017-18 Joel Bolomboy: MIL
            # $0, UTA $1,312,611).
            if not salary > 0:
                continue
            if bid:
                by_id.setdefault(BREF_SALARY_ID_KEY + str(bid), {})[abbr] = salary
            by_team = seen.setdefault(normalize(str(player)), {})
            if abbr in by_team and by_team[abbr] != salary:
                by_team[abbr] = float("nan")       # two of this name on one page
            else:
                by_team[abbr] = salary
    # Every name keeps its teams, even one page's or several that agree: a
    # bare number cannot say whose it is when two players share the name
    # (2008-09's two Marcus Williamses, 2013-14's two Tony Mitchells, one page
    # each, were both paid that page's figure). bref_salary_lookup collapses.
    return {**{name: dict(by_team) for name, by_team in seen.items()},
            **{k: dict(v) for k, v in by_id.items()}}


def scrape_bref_salaries(season: str) -> tuple:
    """(bref_salary_table, [teams whose page gave no salaries]) for one
    season, from every team's Basketball-Reference page, BREF_REQUEST_GAP_S
    apart. Raises BrefRateLimited (a RuntimeError) when Basketball-Reference
    rate-limits. No cache: fetch_bref_salaries decides what is kept, and
    scripts/rebuild_history.py replaces a partial table with it.

    A finished season's page with no salary table is Basketball-Reference
    having no record (scrape_bref_team_rows), so only an unanswered page is
    missing. The LIVE season's pages all carry a table, so there a page
    without one is missing too: a page that failed to render must not be
    cached for 30 days as a team nobody is paid on."""
    rows_by_team, missing = scrape_bref_team_rows(season)
    if season == SEASONS[0]:
        missing = list(missing) + [t for t, rows in rows_by_team.items() if not rows]
    return bref_salary_table(rows_by_team), missing


# ── BBRef playoff round scraper ───────────────────────────────────────────────
# Maps each postseason team to the deepest round they reached. Used by
# build_raw's playoff branch to weight availability by depth-of-run rather
# than raw GP — so a 7-game first-round loss and a 4-game first-round sweep
# both count as "1 round played", and the four Finals teams (champion +
# Finals loser per year) all land at round 4 even when their GP differs.
# fetch_playoff_rounds carries no in-process memo on purpose: a finished
# postseason is an lru-cached file read, and a 30-day memo would pin a live
# postseason's first answer (or its failure) past the 12-hour disk cache.
#
# Round names on Basketball-Reference's playoff pages, deepest first: a
# conference round has to match before the bare "Finals" it contains.
def _playoff_round_for(text: str):
    t = str(text).strip().lower()
    if ("conference final" in t or "eastern final" in t or "east finals" in t
            or "western final" in t or "west finals" in t):
        return 3
    if "semifinal" in t or "conference semi" in t or "second round" in t:
        return 2
    if "first round" in t or "conference quarter" in t or "quarterfinal" in t:
        return 1
    if "final" in t:  # bare "Finals" or "NBA Finals": round 4
        return 4
    return None


def parse_bref_playoff_rounds(html_text: str, end_year: int) -> dict:
    """{team code: deepest round} from a Basketball-Reference playoffs page
    (/playoffs/NBA_<end_year>.html), in the site's own codes (PHO, BRK).

    The page lists every series in one table, id "all_playoffs": a row whose
    first cell names the round ("Eastern Conference Semifinals") and links
    both teams, then a hidden row of its games. Until 2026-12-11 this read
    <h2>/<h3> round headings, which the page stopped carrying; it found no
    round anywhere, so every playoff board from 1973-74 on was built with the
    games-played fallback and the round credit p4 describes never ran. The
    headings are still tried when the table is missing."""
    content = str(html_text).replace("<!--", "").replace("-->", "")
    team_link_re = re.compile(rf"/teams/([A-Z]{{3}})/{int(end_year)}[/.]")
    rounds: dict = {}
    soup = BeautifulSoup(content, "html.parser")
    table = soup.find("table", id="all_playoffs")
    if table is not None:
        for tr in table.find_all("tr"):
            if {"toggleable", "thead"} & set(tr.get("class") or []):
                continue
            tds = tr.find_all("td")
            if not tds:
                continue
            rn = _playoff_round_for(tds[0].get_text(" ", strip=True))
            if rn is None:
                continue                   # a game row: "Game 1", a date
            for team in set(team_link_re.findall(str(tr))):
                rounds[team] = max(rounds.get(team, 0), rn)
    if rounds:
        return rounds
    header_re = re.compile(r"<h[23][^>]*>([^<]+)</h[23]>", re.IGNORECASE)
    markers = sorted((m.start(), rn) for m in header_re.finditer(content)
                     if (rn := _playoff_round_for(m.group(1))) is not None)
    for i, (pos, rn) in enumerate(markers):
        end = markers[i + 1][0] if i + 1 < len(markers) else len(content)
        for team in set(team_link_re.findall(content[pos:end])):
            rounds[team] = max(rounds.get(team, 0), rn)
    return rounds


def parse_bref_playoff_games(html_text: str, end_year: int) -> dict:
    """{team code: playoff games played} from the same page: the sum of each
    of its series' results, "(4-1)" being five games. A board's iron man plays
    them all, so a team whose most-used player has fewer was built from a feed
    saved mid-series (2025-26: saved between Finals Games 1 and 2)."""
    content = str(html_text).replace("<!--", "").replace("-->", "")
    team_link_re = re.compile(rf"/teams/([A-Z]{{3}})/{int(end_year)}[/.]")
    score_re = re.compile(r"\((\d+)-(\d+)\)")
    games: dict = {}
    table = BeautifulSoup(content, "html.parser").find("table", id="all_playoffs")
    if table is None:
        return games
    for tr in table.find_all("tr"):
        if {"toggleable", "thead"} & set(tr.get("class") or []):
            continue
        tds = tr.find_all("td")
        if len(tds) < 2 or _playoff_round_for(tds[0].get_text(" ", strip=True)) is None:
            continue
        m = score_re.search(tds[1].get_text(" ", strip=True))
        if not m:
            continue
        n = int(m.group(1)) + int(m.group(2))
        for team in set(team_link_re.findall(str(tr))):
            games[team] = games.get(team, 0) + n
    return games


PLAYOFF_ROUNDS_FILE = Path(__file__).parent / "data" / "playoff_rounds.json"


@lru_cache(maxsize=1)
def _committed_playoff_rounds() -> dict:
    """data/playoff_rounds.json: {season: {team: round}} for every finished
    postseason, from scripts/build_playoff_rounds.py."""
    try:
        d = json.loads(PLAYOFF_ROUNDS_FILE.read_text())
        return {str(k): {str(t): int(r) for t, r in v.items()}
                for k, v in (d.get("seasons") or {}).items()}
    except Exception:
        return {}


def fetch_playoff_rounds(season: str) -> dict:
    """Returns {team_abbr: rounds_played} for one postseason.

    rounds_played is 1-4:
      1 = first-round exit
      2 = conf semis exit
      3 = conf finals exit
      4 = Finals (winner OR loser)

    A finished postseason is read from data/playoff_rounds.json and never
    fetched. Any other is scraped from Basketball-Reference's playoff summary
    page and cached to disk: for 12 hours while the season is being played,
    since a series ends most nights, and 30 days otherwise. Empty dict if the
    page returns nothing (network failure / 429); callers fall back to the
    GP-only heuristic. Codes are the page's own (PHO, BRK): the caller puts
    them in its frame's dialect.
    """
    committed = _committed_playoff_rounds().get(season)
    if committed:
        return dict(committed)
    end_year = season_to_espn_year(season)
    disk_path = _dc_path(f"bref_playoff_rounds_{season}.pkl")
    if _dc_fresh(disk_path, ttl=(43_200 if season_is_live(season) else 30 * 86_400)):
        try:
            return _pkl_load(disk_path)
        except Exception:
            pass

    def _stale() -> dict:
        # Stale beats empty: a refresh that fails mid-postseason keeps the last
        # rounds it had, rather than building the board on the games-played
        # fallback twice a day for as long as the site is unreachable.
        try:
            old = _pkl_load(disk_path) if disk_path.exists() else {}
        except Exception:
            old = {}
        if old:
            logger.warning("playoff rounds for %s: refresh failed, keeping the saved copy", season)
        return old

    url = f"https://www.basketball-reference.com/playoffs/NBA_{end_year}.html"
    try:
        r = requests.get(url, headers={"User-Agent": _BREF_UA}, timeout=15)
    except Exception as e:
        logger.warning("BBRef GET failed for %s: %s", url, e)
        return _stale()
    # Retry once after a backoff if we hit BBRef's rate limit
    if r.status_code == 429:
        wait = int(r.headers.get("Retry-After", 60))
        time.sleep(wait)
        try:
            r = requests.get(url, headers={"User-Agent": _BREF_UA}, timeout=15)
        except Exception as e:
            logger.warning("BBRef retry GET failed for %s: %s", url, e)
            return _stale()
    if r.status_code != 200:
        return _stale()

    team_rounds = parse_bref_playoff_rounds(_html_text(r), end_year)
    if not team_rounds:
        return _stale()
    try:
        _pkl_save(disk_path, team_rounds)
    except Exception:
        pass
    return team_rounds


def playoff_rounds_by_team(season: str, teams) -> dict:
    """fetch_playoff_rounds for `season`, keyed the way `teams` (a board's own
    team codes) spells them. The page writes PHO and BRK where a board built
    from the league's feed writes PHX and BKN, and WSB where it writes WAS;
    looked up raw, those teams found no round and took the first-round
    default."""
    known = {str(t) for t in teams if str(t)}
    return {_feed_team_code(str(t), known): int(r)
            for t, r in fetch_playoff_rounds(season).items()}


# ── BBRef per-game stats scraper ─────────────────────────────────────────────
# NBA Stats API returns empty for 1995-96 and earlier. For pre-1996 seasons we
# fall back to Basketball Reference's per-game stats table. Output schema
# matches fetch_league_stats so this is a drop-in replacement upstream of
# build_raw's formula.
# Basketball-Reference's per-game tables on disk. v4 (2026-12-11) keeps one
# row per PLAYER, keyed by the site's own player id; v3 kept one per NAME, so
# two players of one name in a season were one row (the 1985-86 Kings' Eddie
# Johnson, 18.7 points a game, had no row: the Hawks' Eddie Johnson's stood
# for both). A new name, not a re-commit, because Render seeds a file only
# when its NAME is missing (see DATA_REV).
BREF_STATS_REV = "v4"


def bref_stats_path(season: str, playoffs: bool = False) -> Path:
    """Where `season`'s per-game table lives: BREF_STATS_REV for a FINISHED
    season; v3 for the season in progress, the file the nightly refreshes and
    stages, read the old way (_bref_per_game_by_name)."""
    rev = "v3" if season == SEASONS[0] else BREF_STATS_REV
    return _dc_path(f"bref_stats_{rev}_{season}{'_playoff' if playoffs else ''}.parquet")


def _bref_table_on_disk(season: str, playoffs: bool = False) -> Path:
    """bref_stats_path, or the v3 file when that is missing and the v3 one is
    not: the season that has just rolled over has only the v3 table the
    nightly kept while it was live, and stale beats empty (Search reads it on
    a request path). docs/season_rollover.md builds its v4 table."""
    p = bref_stats_path(season, playoffs)
    if p.exists():
        return p
    old = _dc_path(f"bref_stats_v3_{season}{'_playoff' if playoffs else ''}.parquet")
    return old if old.exists() else p


# per-game page cells -> fetch_league_stats' columns; the 2024 layout's
# data-stat names first (season pages), the older ones after (playoff pages)
_BREF_PER_GAME_CELLS = {
    "TEAM_ABBREVIATION": ("team_name_abbr", "team_id"),
    "GP": ("games", "g"),
    "MIN": ("mp_per_g",), "FGA": ("fga_per_g",), "FTA": ("fta_per_g",),
    "OREB": ("orb_per_g",), "DREB": ("drb_per_g",), "TRB": ("trb_per_g",),
    "AST": ("ast_per_g",), "STL": ("stl_per_g",), "BLK": ("blk_per_g",),
    "TOV": ("tov_per_g",), "PF": ("pf_per_g",), "PTS": ("pts_per_g",),
}


def parse_bref_per_game(html: str) -> pd.DataFrame:
    """One row per PLAYER of a Basketball-Reference per-game page (a season's
    or a postseason's), keyed by the site's own player id (BREF_ID,
    "johnsed03"), with fetch_league_stats' columns (PLAYER_NAME,
    TEAM_ABBREVIATION, GP, MIN, FGA, FTA, OREB, DREB, AST, STL, BLK, TOV, PF,
    PTS per game) and no PLAYER_ID (bref_table_identities gives it).

    A traded player keeps his combined row (TOT, 2TM, 3TM), else his one row.
    Keyed by the NAME until 2026-12-11, the second player of a name in a
    season was taken for the first one's team row and dropped: 27 player-
    seasons from 1973-74 to 1995-96, among them the 1985-86 Kings' Eddie
    Johnson, one of 1988-89 Washington's two Charles Joneses, and the
    Clippers' Charles Smith's namesake on the 1989-90 Celtics.

    Empty when the page has no per-game table. Raises ValueError on a player
    with several rows and no combined one: a layout that no longer marks the
    combined row would otherwise keep one team's part of his season."""
    from bs4 import Comment
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table", id="per_game_stats")
    if table is None:            # sometimes served inside an HTML comment
        for c in soup.find_all(string=lambda x: isinstance(x, Comment)):
            if 'id="per_game_stats"' in c:
                table = BeautifulSoup(c, "html.parser").find("table", id="per_game_stats")
                if table is not None:
                    break
    if table is None or table.find("tbody") is None:
        return pd.DataFrame()
    recs = []
    for tr in table.find("tbody").find_all("tr"):
        if "thead" in (tr.get("class") or []):
            continue
        cells = {c.get("data-stat"): c for c in tr.find_all(["th", "td"])}
        who = cells.get("name_display") or cells.get("player")
        if who is None or not who.get("data-append-csv"):
            continue                 # League Average, spacer rows
        rec = {"BREF_ID": str(who["data-append-csv"]),
               "PLAYER_NAME": who.get_text(strip=True).rstrip("*").strip()}
        for col, stats in _BREF_PER_GAME_CELLS.items():
            c = next((cells[s] for s in stats if s in cells), None)
            rec[col] = c.get_text(strip=True) if c is not None else None
        recs.append(rec)
    if not recs:
        return pd.DataFrame()
    df = pd.DataFrame(recs)
    keep = []
    for bid, rows in df.groupby("BREF_ID", sort=False):
        combined = rows[rows["TEAM_ABBREVIATION"].astype(str).str.match(COMBINED_TEAM_RE, na=False)]
        if len(rows) > 1 and combined.empty:
            raise ValueError(f"Basketball-Reference per-game page: {bid} has {len(rows)} "
                             f"rows and no combined one")
        keep.append((combined if len(combined) else rows).iloc[0])
    df = pd.DataFrame(keep).reset_index(drop=True)
    for c in ("GP", "MIN", "FGA", "FTA", "PTS", "AST", "OREB", "DREB", "TRB",
              "BLK", "STL", "TOV", "PF"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    # Fill missing stats with 0 (TOV pre-1977, BLK/STL pre-1973): those
    # components just contribute 0. Before 1973-74 only TRB exists: split it
    # 30/70 (rough league average) so the formula does not double-credit it.
    # A stat the league did not keep yet, recorded for fewer than half the
    # season's players, counts for nobody: Basketball-Reference has 1973-74's
    # and 1974-75's turnovers for Seattle's players alone, and charged to 13
    # Sonics and no one else they cost Spencer Haywood 2.2 points against a
    # league that was never charged any.
    for c in ("TOV", "BLK", "STL", "OREB", "DREB", "PF"):
        if df[c].notna().mean() < 0.5:
            df[c] = 0.0
        df[c] = df[c].fillna(0)
    if df["OREB"].sum() == 0 and df["DREB"].sum() == 0:
        trb = df["TRB"].fillna(0)
        df["OREB"] = (trb * 0.30).round(2)
        df["DREB"] = (trb * 0.70).round(2)
    df = df.dropna(subset=["GP", "MIN", "PTS"])
    cols = ["BREF_ID", "PLAYER_NAME", "TEAM_ABBREVIATION", "GP", "MIN", "PTS", "AST",
            "OREB", "DREB", "BLK", "STL", "TOV", "PF", "FGA", "FTA"]
    return df[cols].reset_index(drop=True)


def _bref_per_game_by_name(html: str) -> pd.DataFrame:
    """The LIVE season's Basketball-Reference per-game table, one row per
    NAME, Basketball-Reference's spellings and team codes, PLAYER_ID from the
    name (bref_player_id): the v3 reading, kept for the season in progress
    because its readers expect exactly that. The provisional box scores check
    their team codes against this frame's (BRK, not BKN), and the defense and
    per-game builds join it by name. Finished seasons read
    parse_bref_per_game, one row per player."""
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table", id="per_game_stats")
    if table is None:
        # Fallback — sometimes BBRef hides the per_game table inside a comment
        from bs4 import Comment
        for c in soup.find_all(string=lambda x: isinstance(x, Comment)):
            if 'id="per_game_stats"' in c:
                inner = BeautifulSoup(c, "html.parser")
                table = inner.find("table", id="per_game_stats")
                if table is not None:
                    break
    if table is None:
        return pd.DataFrame()

    df = pd.read_html(io.StringIO(str(table)))[0]

    # BBRef sprinkles repeated header rows through the table — drop those
    if "Player" in df.columns:
        df = df[df["Player"] != "Player"].reset_index(drop=True)

    # For traded players BBRef shows a TOT/2TM row + per-team rows. Keep the
    # combined row (TOT, 2TM, 3TM, ...) when present, otherwise the single row.
    team_col = "Team" if "Team" in df.columns else ("Tm" if "Tm" in df.columns else None)
    # Each team's games, counted BEFORE the per-team rows go: they carry a
    # traded player's starts for each team. See TEAM_GP_COL. Never allowed to
    # cost the table itself: this is Render's only stat source.
    try:
        team_games = _bref_team_games(df, team_col)
    except Exception as e:                                       # noqa: BLE001
        logger.warning("team games: starts not counted (%s: %s)", type(e).__name__, e)
        team_games = {}
    keep = []
    for player in df["Player"].dropna().unique():
        rows = df[df["Player"] == player]
        if len(rows) > 1 and team_col:
            # Combined-team rows historically labeled TOT, but newer BBRef uses
            # 2TM / 3TM / 4TM tags depending on stints.
            mask = rows[team_col].astype(str).str.match(COMBINED_TEAM_RE, na=False)
            combined = rows[mask]
            keep.append(combined.iloc[0] if not combined.empty else rows.iloc[0])
        else:
            keep.append(rows.iloc[0])
    df = pd.DataFrame(keep).reset_index(drop=True)

    # Flatten multi-level column headers if pd.read_html returned them
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [c[-1] if isinstance(c, tuple) else c for c in df.columns]

    # Rename to NBA Stats API schema. BBRef has used both "Tm" and "Team" over
    # time, so accept either. Build the rename map only for columns that exist.
    rename_map: dict[str, str] = {}
    for src, dst in [
        ("Player",  "PLAYER_NAME"),
        ("Team",    "TEAM_ABBREVIATION"),  # current BBRef column name
        ("Tm",      "TEAM_ABBREVIATION"),  # legacy column name
        ("G",       "GP"),
        ("MP",      "MIN"),
        ("ORB",     "OREB"),
        ("DRB",     "DREB"),
    ]:
        if src in df.columns:
            rename_map[src] = dst
    df = df.rename(columns=rename_map)

    # Strip BBRef's Hall-of-Fame marker (trailing '*' on enshrined players,
    # e.g. "Michael Jordan*"). Otherwise normalize() doesn't match modern
    # NBA Stats API names and the same player gets two entries across data
    # sources.
    if "PLAYER_NAME" in df.columns:
        df["PLAYER_NAME"] = df["PLAYER_NAME"].astype(str).str.rstrip("*").str.strip()

    # Coerce numerics — BBRef returns strings
    numeric_cols = ["GP", "MIN", "FGA", "FTA", "PTS", "AST", "OREB", "DREB",
                    "BLK", "STL", "TOV", "PF"]
    for c in numeric_cols:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")

    # Fill missing stats with 0 (TOV pre-1977, BLK/STL pre-1973). Formula
    # tolerates this — those components just contribute 0.
    for c in ["TOV", "BLK", "STL", "OREB", "DREB", "PF"]:
        if c not in df.columns:
            df[c] = 0
        else:
            df[c] = df[c].fillna(0)

    # Pre-1973 OREB/DREB weren't tracked separately — only TRB. Split it 30/70
    # (rough league average) so the formula doesn't double-credit total rebounds.
    if "TRB" in df.columns and df["OREB"].sum() == 0 and df["DREB"].sum() == 0:
        df["TRB"] = pd.to_numeric(df["TRB"], errors="coerce").fillna(0)
        df["OREB"] = (df["TRB"] * 0.30).round(2)
        df["DREB"] = (df["TRB"] * 0.70).round(2)

    df["PLAYER_ID"] = df["PLAYER_NAME"].apply(bref_player_id)
    if team_games and "TEAM_ABBREVIATION" in df.columns:
        # A combined row (2TM) is no team's, so it gets no figure.
        df[TEAM_GP_COL] = pd.to_numeric(
            df["TEAM_ABBREVIATION"].astype(str).map(team_games), errors="coerce")

    # Final column set + dropna on the essentials
    df = df.dropna(subset=["GP", "MIN", "PTS"])
    keep_cols = ["PLAYER_ID", "PLAYER_NAME", "TEAM_ABBREVIATION", "GP", "MIN",
                 "PTS", "AST", "OREB", "DREB", "BLK", "STL", "TOV", "PF",
                 "FGA", "FTA", TEAM_GP_COL]
    df = df[[c for c in keep_cols if c in df.columns]].reset_index(drop=True)

    return df


def _bref_team_games(df: "pd.DataFrame", team_col: str | None) -> dict:
    """{team: games played} from a Basketball-Reference per-game table that
    still holds a traded player's per-team rows: each team's games started,
    over five. Five men start every game, so the identity is exact, and it
    comes off the same page as every other figure in the frame, so it
    describes the same moment. On 2026-12-23 it gave all 30 teams exactly the
    lineup feed's count, Cleveland, Indiana and Orlando included, whose
    busiest players read a game short.

    A team is left out (and read off its players instead) unless every one of
    its rows carries a starts figure, they divide by five, and the result is
    no lower than the most games any one of its rows shows.
    """
    if team_col is None or "GS" not in df.columns or "G" not in df.columns:
        return {}
    teams = df[team_col].astype(str).str.strip()
    single = df[df[team_col].notna() & ~teams.isin(["", "nan", "None"])
                & ~teams.str.match(COMBINED_TEAM_RE, na=False)]
    out: dict = {}
    for team, rows in single.groupby(single[team_col].astype(str).str.strip()):
        gs = pd.to_numeric(rows["GS"], errors="coerce")
        g = pd.to_numeric(rows["G"], errors="coerce")
        if gs.isna().any() or g.isna().all():
            continue
        total = int(round(float(gs.sum())))
        if total <= 0 or total % 5 or total // 5 < g.max():
            continue
        out[team] = total // 5
    return out


@lru_cache(maxsize=1)
def bref_player_id_decisions() -> dict:
    """{Basketball-Reference id: PLAYER_ID} from data/bref_player_ids.csv: the
    decided id of each player who shares his name with another player of
    Basketball-Reference's era (1973-74 to 1995-96). The name alone gave all
    of them one id, the first the NBA's player list holds for it, so Larry
    Johnson's career (913) included the 1977-78 season of a different Larry
    Johnson, and the hub, which keys a career on the id, showed it."""
    out: dict = {}
    try:
        fp = Path(__file__).resolve().parent / "data" / "bref_player_ids.csv"
        with open(fp, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(l for l in fh if l.strip() and not l.lstrip().startswith("#")):
                if r.get("bref_id") and str(r.get("player_id", "")).strip().lstrip("-").isdigit():
                    out[r["bref_id"].strip()] = int(r["player_id"])
    except Exception:
        return {}
    return out


def _season_feed(season: str) -> pd.DataFrame:
    """`season`'s regular-season league feed from disk (never fetched): empty
    before 1996-97, and when the file is missing or unreadable."""
    path = _dc_path(f"league_stats_{season.replace('-', '_')}.parquet")
    try:
        feed = pd.read_parquet(path) if path.exists() else pd.DataFrame()
    except Exception:
        return pd.DataFrame()
    return feed if {"PLAYER_ID", "PLAYER_NAME"} <= set(feed.columns) else pd.DataFrame()


def bref_table_identities(df: pd.DataFrame, season: str) -> tuple:
    """(PLAYER_IDs, names) for the rows of a Basketball-Reference per-game
    table (parse_bref_per_game), in order:
      1. data/bref_player_ids.csv, by Basketball-Reference id: the decisions
         for a player of its era (1973-74 to 1995-96) who shares his name, or
         whom the NBA lists under another spelling (bref_player_id_decisions);
      2. `season`'s own regular-season league feed (1996-97 on): its player of
         that name, matched the way NameIndex matches (accents, punctuation
         and suffixes aside: "A.J. Green" is the feed's AJ Green, "Jimmy
         Butler" its Jimmy Butler III), on the same team (in either code
         dialect; a combined 2TM row names none), the only one: the NBA's id
         AND its spelling, so a postseason built from Basketball-Reference
         reads as the season does. Without it the static list missed every
         player the decisions respell, and the 2003-04 postseason gave Slava
         Medvedenko, Steven Smith, Michael Sweetney, Clarence Weatherspoon and
         Wang Zhi-zhi ids no other season of theirs carries;
      3. bref_player_id(name), under Basketball-Reference's spelling."""
    decided = bref_player_id_decisions()
    feed = _season_feed(season)
    canon = _name_canon_map()
    by_name: dict = {}
    if not feed.empty:
        teams = (feed["TEAM_ABBREVIATION"] if "TEAM_ABBREVIATION" in feed.columns
                 else pd.Series([None] * len(feed)))
        for pid, nm, tm in zip(feed["PLAYER_ID"], feed["PLAYER_NAME"], teams):
            by_name.setdefault(canon.get(str(nm), str(nm)), []).append((int(pid), str(nm), tm))
    index = NameIndex({k: k for k in by_name}) if by_name else None
    ids, names = [], []
    for bid, nm, tm in zip(df["BREF_ID"] if "BREF_ID" in df.columns else [None] * len(df),
                           df["PLAYER_NAME"], df["TEAM_ABBREVIATION"]):
        nm = str(nm)
        if bid is not None and str(bid) in decided:
            ids.append(decided[str(bid)]); names.append(nm)
            continue
        hit = index.get(canon.get(nm, nm)) if index is not None else None
        cands = by_name.get(hit, []) if hit else []
        if cands and tm is not None and not is_combined_team_code(tm):
            code = _feed_team_code(str(tm), {c[2] for c in cands if c[2]})
            cands = [c for c in cands if c[2] == code]
        if len({c[0] for c in cands}) == 1:
            ids.append(cands[0][0]); names.append(cands[0][1])
            continue
        ids.append(bref_player_id(nm)); names.append(nm)
    return ids, names


def _feed_team_code(code: str, known) -> str:
    """`code` as a season's feed (`known`) writes it: resolve_team_code's
    dialects (BRK/BKN, PHO/PHX), and Washington, which is WSB on
    Basketball-Reference through 1996-97 and WAS in the feed
    (_SALARY_TEAM_ALIASES)."""
    c = resolve_team_code(str(code), known)
    if c in known:
        return c
    return next((alt for alt in _SALARY_TEAM_ALIASES.get(str(code), ()) if alt in known), c)


def bref_table_teams(df: pd.DataFrame, season: str) -> list:
    """TEAM_ABBREVIATION for each row of a Basketball-Reference per-game
    table, spelled as `season`'s own regular-season league feed spells it
    (BRK is the feed's BKN, PHO its PHX); a combined 2TM row, and every row
    of a season without a feed (before 1996-97), as written. Season by
    season, not BBREF_TO_NBA: 2003-04's feed spells New Orleans NOH, and the
    map would make it NOP."""
    feed = _season_feed(season)
    if feed.empty or "TEAM_ABBREVIATION" not in feed.columns:
        return [str(t) for t in df["TEAM_ABBREVIATION"]]
    known = {str(t) for t in feed["TEAM_ABBREVIATION"].dropna()}
    return [str(t) if is_combined_team_code(t) else _feed_team_code(str(t), known)
            for t in df["TEAM_ABBREVIATION"]]


def bref_table_player_ids(df: pd.DataFrame, season: str) -> list:
    """PLAYER_ID for each row of a Basketball-Reference per-game table
    (bref_table_identities, ids only)."""
    return bref_table_identities(df, season)[0]


def bref_player_id(name: str) -> int:
    """The NBA Stats player id for a Basketball-Reference box-score name, from
    the static player list (most players, pre-1996 included) when a player of
    exactly that name is in it, or of that name but for a suffix (Walter
    Clayton Jr.), else a deterministic synthetic NEGATIVE id from the name."""
    try:
        # A REGEX search, so its first hit can be another man whose name holds
        # this one: "Ron Williams" found Aaron Williams and "Ron Davis" Baron
        # Davis, and their 1970s seasons sat in those careers. Only a full name
        # that IS this one, accents aside, counts.
        key = normalize(name)
        hits = nba_players_static.find_players_by_full_name(name)
        results = [p for p in hits if normalize(p["full_name"]) == key]
        if not results:
            # A suffix is the same man: the list writes "Walter Clayton Jr."
            # and "Robert Williams III" where Basketball-Reference writes
            # neither (the live season's own table), and the old first-hit
            # rule found them. name_keys drops suffixes and punctuation only,
            # so Aaron Williams stays somebody else.
            mine = set(name_keys(key))
            results = [p for p in hits if mine & set(name_keys(normalize(p["full_name"])))]
        if results:
            return int(results[0]["id"])
    except Exception:
        pass
    # Deterministic, NOT hash(): Python salts string hashing per process, so
    # this drew a different id on every build. Harmless for scoring, which
    # never reads the id, but it churned the parquet on every rebuild and made
    # the id useless as a cross-build key for exactly the players new enough
    # to need one.
    return -(int(hashlib.md5(name.encode('utf-8')).hexdigest()[:12], 16) % (10 ** 9))


def _repair_synthetic_ids(df: pd.DataFrame) -> pd.DataFrame:
    """A synthetic (negative) PLAYER_ID on an ACCENTED name, re-resolved from
    the name as it now reads, in place. Boards built from Basketball-Reference
    tables while their names were mojibake got an id hashed from the garbled
    spelling, so one career sat under two ids and the hub's id-keyed career
    list showed Drazen Petrovic twice (1989-90 is still served from such a
    board). Accented names only: a plain name can belong to two players, and
    the static list would hand both the first one's id."""
    if "PLAYER_ID" not in df.columns or "Player" not in df.columns:
        return df
    ids = pd.to_numeric(df["PLAYER_ID"], errors="coerce")
    syn = (ids < 0) & ~df["Player"].astype(str).map(str.isascii)
    if syn.any():
        df.loc[syn, "PLAYER_ID"] = df.loc[syn, "Player"].map(bref_player_id)
    return df


def undo_latin1_mojibake(name) -> str:
    """`name` as it was written, if it reached us as UTF-8 bytes read as
    latin-1 ("PÃ©tur GuÃ°mundsson" for "Pétur Guðmundsson"); otherwise
    unchanged. Only a string whose latin-1 bytes are valid UTF-8 changes, so a
    correctly decoded name ("José", "Đurišić") and plain ASCII pass through."""
    s = str(name)
    try:
        return s.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return s


def bref_names_repaired(df: pd.DataFrame) -> pd.DataFrame:
    """The player names of a Basketball-Reference box-score table on disk,
    repaired (undo_latin1_mojibake). Those tables were scraped before
    utils._html_text existed, while requests decoded Basketball-Reference's
    charset-less pages as latin-1, and 53 names in 22 of them (1981-82 to
    1995-96) are mojibake: Dražen Petrović, Šarūnas Marčiulionis, Toni Kukoč.
    Repaired on READ, so a copy Render seeded earlier is repaired too; the
    rebuilt boards refused them as players who had vanished (2026-12-11)."""
    for col in ("PLAYER_NAME", "Player"):
        if col in df.columns:
            fixed = df[col].map(undo_latin1_mojibake)
            changed = fixed != df[col].astype(str)
            df[col] = fixed
            # The id was resolved from the garbled name, so the player list
            # never found him and he got a synthetic one: Toni Kukoc's three
            # seasons before 1996-97 sat under -801548394 while his other ten
            # are 389, and the hub's id-keyed career list showed him twice.
            if "PLAYER_ID" in df.columns and changed.any():
                df.loc[changed, "PLAYER_ID"] = df.loc[changed, col].map(bref_player_id)
    return df


def bref_box_scores_on_disk(season: str, playoffs: bool = False) -> pd.DataFrame:
    """Basketball-Reference's per-game table for `season`, from the disk cache
    ONLY (empty when there is none). The league's own feed is empty before
    1996-97, so these are the only box scores for 23 seasons; a request path
    must read them without the scrape fetch_bref_player_stats falls back to.
    Same columns as the feed (PTS, AST, OREB, DREB, STL, BLK, TOV, PF per
    game, no REB), one row per player, a traded player's as his total. Names
    are repaired (bref_names_repaired)."""
    path = _bref_table_on_disk(season, playoffs)
    try:
        return bref_names_repaired(pd.read_parquet(path)) if path.exists() else pd.DataFrame()
    except Exception:
        return pd.DataFrame()


def live_per_game_table(season: str) -> pd.DataFrame:
    """The season in progress, per game, from the COMMITTED per_game artifact
    (scripts/build_per_game.py, rebuilt by every nightly): one row per player
    under the feed's own column names (PLAYER_NAME, GP, MIN, PTS, AST, REB,
    OREB, DREB, STL, BLK, TOV, PF and the shooting columns), spelled as the
    feed spells them. Empty for any other season, or when the file is missing
    or unreadable.

    Request paths read the live season from here first. On Render the feed is
    always empty for it (stats.nba.com is unreachable) and the
    Basketball-Reference table on its disk is the opening-night seed of
    2026-10-21 (_bref_stats_for_build), so Search's 2026-27 row showed that
    night's line for six teams' players and 0.0 points, assists and rebounds
    for everyone else, and its career averages counted those zeros (review,
    2026-12-27). The artifact ships with every push and is built from the same
    merged frame as the board, so its games agree with the board's; the hub,
    Rankings, Rosters, the Trade Machine and Redraft read it already.
    """
    if season != SEASONS[0]:
        return pd.DataFrame()
    art = _dc_path(f"per_game_{season.replace('-', '_')}_v66.json")
    try:
        values = json.loads(art.read_text(encoding="utf-8")).get("values") or {}
    except Exception:
        return pd.DataFrame()
    return pd.DataFrame([{"PLAYER_NAME": n, **row} for n, row in values.items()
                         if isinstance(row, dict)])


@st.cache_data(ttl=30 * 86_400, show_spinner=False)
def fetch_bref_player_stats(season: str, playoffs: bool = False) -> pd.DataFrame:
    """Per-game player stats from BBRef. Returns DataFrame with the same
    columns the NBA Stats API would return (PLAYER_ID, PLAYER_NAME,
    TEAM_ABBREVIATION, GP, MIN, PTS, AST, OREB, DREB, BLK, STL, TOV, PF,
    FGA, FTA), plus BREF_ID, Basketball-Reference's id for the player. Used as
    a fallback when NBA API has no data.

    playoffs=True pulls postseason per-game stats from BBRef's playoff
    page, used for pre-1996 playoff seasons since the NBA Stats API
    doesn't return playoff data either for those years.

    A FINISHED season: one row per PLAYER (parse_bref_per_game), with his own
    PLAYER_ID, and the season's league feed's spelling and team codes where
    it has one (bref_table_identities, bref_table_teams); cached as
    bref_stats_v4_<season>.parquet. The season in progress keeps the v3 file
    and reading (_bref_per_game_by_name; see bref_stats_path).
    """
    end_year = season_to_espn_year(season)
    # v2: cache filename bumped 2026-04-30 to orphan v1 parquets that were
    #     written without TEAM_ABBREVIATION (rename map missed BBRef's "Team"
    #     column). v2 files are guaranteed to have the right schema.
    # v3: bumped 2026-05-09 to orphan v2 parquets that kept BBRef's Hall-of-
    #     Fame asterisk in player names ("Michael Jordan*"). v3 strips it.
    # v4: bumped 2026-12-11; one row per player, not per name (BREF_STATS_REV).
    disk_path = _bref_table_on_disk(season, playoffs)
    # SEASON-AWARE, not a flat 30 days. This started life as the pre-1996
    # fallback, where a month was generous for stats that had been final for
    # decades. It is now also the fallback for the CURRENT season whenever the
    # NBA API comes back empty, and a 30-day TTL froze 2026-27 solid: on
    # 2026-10-22 it served 68 players from a day-old cache, in 0s without a
    # request, while Basketball-Reference had 323 across 28 teams. The live
    # board sat two nights behind and nothing looked broken.
    # season= gives a finished season TRUE (immutable, better than 30 days,
    # since it never refetches) and a season in progress an hour.
    if _dc_fresh(disk_path, season=season):
        try:
            cached = pd.read_parquet(disk_path)
            required = {"PLAYER_NAME", "TEAM_ABBREVIATION", "GP", "PTS"}
            if required.issubset(cached.columns):
                return bref_names_repaired(cached)
            # Silently fall through and re-fetch if cache somehow lacks columns
        except Exception:
            pass

    if playoffs:
        url = f"https://www.basketball-reference.com/playoffs/NBA_{end_year}_per_game.html"
    else:
        url = f"https://www.basketball-reference.com/leagues/NBA_{end_year}_per_game.html"
    r = requests.get(url, headers={"User-Agent": _BREF_UA}, timeout=15)
    # Rate-limited? Wait and retry once before giving up — BBRef caps at
    # roughly 20 req/min, and the seed script can blow through that on
    # pre-1996 seasons. The Retry-After header isn't always populated, so
    # default to 60 seconds (BBRef's typical penalty).
    if r.status_code == 429:
        wait = int(r.headers.get("Retry-After", 60))
        time.sleep(wait)
        r = requests.get(url, headers={"User-Agent": _BREF_UA}, timeout=15)
        if r.status_code == 429:
            raise RuntimeError(f"BBRef rate-limited on {url} (retry also failed)")
    if r.status_code != 200:
        return pd.DataFrame()

    if season == SEASONS[0]:
        df = _bref_per_game_by_name(_html_text(r))
    else:
        df = parse_bref_per_game(_html_text(r))
        if df.empty:
            return df
        ids, names = bref_table_identities(df, season)
        df.insert(0, "PLAYER_ID", ids)
        df["BREF_NAME"] = df["PLAYER_NAME"]
        df["PLAYER_NAME"] = names
        df["BREF_TEAM"] = df["TEAM_ABBREVIATION"]
        df["TEAM_ABBREVIATION"] = bref_table_teams(df, season)

    if len(df) > 50:
        try:
            _atomic_to_parquet(df, disk_path)
        except Exception:
            pass
    return df


@st.cache_data(ttl=3600, show_spinner="Fetching player splits...")
def fetch_player_season_splits(player_id: int, season: str,
                                d_lebron_val: float = 0.0,
                                league_avg_ts: float = 0.57,
                                season_games: int = 82) -> pd.DataFrame:
    return _player_season_splits_raw(player_id, season, d_lebron_val, league_avg_ts, season_games)


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_monthly_scores(player_id: int, season: str,
                          d_lebron_val: float = 0.0,
                          league_avg_ts_val: float = 0.57) -> pd.DataFrame:
    """Cumulative season-to-date Barrett Score at the end of each calendar month.

    Each row represents all games played from opening night through the last
    game of that month, so January's score includes Oct + Nov + Dec + Jan.
    Availability multiplier uses team games played through that month (not 82)
    so a player who misses no games in the first 30 gets full credit.

    Empty at once on Render, which cannot reach the stats site (_on_render):
    the three tries below cost a Rankings visitor ~48 s there for the same
    empty frame, once per player and hour.
    """
    if _on_render():
        return pd.DataFrame()
    from nba_api.stats.endpoints import playergamelog, teamgamelog

    # ── Player game log ───────────────────────────────────────────────────────
    # Bounded — a dead stats API must not hang the page. stats.nba.com 403s for
    # cloud IPs under load; the old `while gl is None` retried forever, leaking a
    # Streamlit script thread per visitor and holding the cache lock behind it.
    gl = None
    delay = 1
    for _ in range(3):
        try:
            gl = playergamelog.PlayerGameLog(player_id=player_id, season=season, timeout=15)
            break
        except Exception:
            time.sleep(delay)
            delay = min(delay * 2, 8)
    if gl is None:
        logger.warning("player game log unavailable for %s %s", player_id, season)
        return pd.DataFrame()

    pdf = gl.get_data_frames()[0]
    if pdf.empty:
        return pd.DataFrame()

    pdf["GAME_DATE"] = pd.to_datetime(pdf["GAME_DATE"])
    pdf = pdf.sort_values("GAME_DATE").reset_index(drop=True)

    # MIN arrives as "36:24" strings in some seasons — convert to decimal
    if pdf["MIN"].dtype == object:
        def _parse_min(m):
            try:
                parts = str(m).split(":")
                return float(parts[0]) + (float(parts[1]) / 60 if len(parts) > 1 else 0)
            except Exception:
                return 0.0
        pdf["MIN"] = pdf["MIN"].apply(_parse_min)
    pdf["MIN"] = pd.to_numeric(pdf["MIN"], errors="coerce").fillna(0.0)

    # ── Team game log (to know how many games the team has played each month) ─
    # PlayerGameLog has no Team_ID column — derive team from MATCHUP field
    # e.g. "LAL vs. GSW" or "LAL @ GSW" — the player's team is always first.
    team_dates = pd.Series(dtype="datetime64[ns]")
    try:
        team_abbr = pdf["MATCHUP"].iloc[0].split()[0]
        _teams    = {t["abbreviation"]: t["id"] for t in nba_teams_static.get_teams()}
        team_id   = _teams.get(team_abbr)
        if team_id:
            tgl = None
            delay = 1
            # Bounded, and with the timeout this call was missing entirely — it
            # was the only nba_api endpoint in the file without one, so a hung
            # socket here had no bound at all.
            for _ in range(3):
                try:
                    tgl = teamgamelog.TeamGameLog(team_id=team_id, season=season,
                                                  timeout=15)
                    break
                except Exception:
                    time.sleep(delay)
                    delay = min(delay * 2, 8)
            if tgl is None:
                raise RuntimeError("team game log unavailable")
            tdf = tgl.get_data_frames()[0]
            tdf["GAME_DATE"] = pd.to_datetime(tdf["GAME_DATE"])
            team_dates = tdf["GAME_DATE"].sort_values().reset_index(drop=True)
    except Exception:
        pass

    months = sorted(pdf["GAME_DATE"].dt.to_period("M").unique())
    rows = []

    for month in months:
        cutoff = month.to_timestamp(how="end")

        # Player's cumulative games through month end
        sub = pdf[pdf["GAME_DATE"] <= cutoff]
        gp = len(sub)
        if gp < 3:
            continue

        # Team games played through month end (for accurate avail multiplier)
        if not team_dates.empty:
            team_gp = int((team_dates <= cutoff).sum())
        else:
            team_gp = SEASON_GAMES_LOOKUP.get(season, 82)  # fallback to season max

        total_min = float(sub["MIN"].sum())

        # Cumulative per-game averages
        pts  = sub["PTS"].sum()  / gp
        ast  = sub["AST"].sum()  / gp
        oreb = sub["OREB"].sum() / gp
        dreb = sub["DREB"].sum() / gp
        blk  = sub["BLK"].sum()  / gp
        stl  = sub["STL"].sum()  / gp
        tov  = sub["TOV"].sum()  / gp
        pf   = sub["PF"].sum()   / gp

        total_fga = sub["FGA"].sum()
        total_fta = sub["FTA"].sum()
        denom = 2 * (total_fga + 0.44 * total_fta)
        ts_pct = sub["PTS"].sum() / denom if denom > 0 else float("nan")

        eff_adj = 0.0
        if (total_fga / gp) >= 2.0 and not pd.isna(ts_pct):
            eff_adj = float(min(max(0.15 * (ts_pct - league_avg_ts_val) * 100, -6), 6))

        bs = (pts + ast * 1.5 + oreb / 2 + dreb / 3 + blk / 2 + stl / 1.5
              - tov / 1.5 - pf / 3 + d_lebron_val * defense_weight(season)
              + eff_adj * 2)

        # avail_mult uses team_gp as the season-games denominator so that
        # appearing in 30/30 team games = full availability, not 30/82.
        # v5 formula: 0.30 floor, sqrt of total_min/cap only.
        min_cap = team_gp * (2500 / 82)
        avail = 0.30 + 0.70 * math.sqrt(min(total_min / min_cap, 1.0))
        barrett = bs * avail

        rows.append({
            "Month":         month.strftime("%b '%y"),
            "month_order":   str(month),
            "GP":            gp,
            "team_GP":       team_gp,
            "base_score":    round(bs, 2),
            "avail_mult":    round(avail, 3),
            "barrett_score": round(barrett, 2),
        })

    return pd.DataFrame(rows)


@st.cache_data(ttl=3600, show_spinner=False)
def trade_side_summary(player_names: tuple[str, ...], season: str,
                       playoffs: bool = False) -> dict:
    """Summarize a list of players in a given season, their Barrett Scores
    and salaries. Used by the Trades page. Player names matched by normalize().
    Returns dict with: rows (DataFrame), found (list), missing (list),
    barrett_total (float), salary_total (float).

    playoffs=True uses postseason scores instead of regular-season.
    """
    if not _raw_disk_exists(season, playoffs):
        # Don't trigger fresh build_raw on view-time requests
        return {"rows": pd.DataFrame(), "found": [], "missing": list(player_names),
                "barrett_total": 0.0, "salary_total": 0.0}

    try:
        df = apply_projections(apply_rankings(build_raw(season, playoffs)))
    except Exception:
        return {"rows": pd.DataFrame(), "found": [], "missing": list(player_names),
                "barrett_total": 0.0, "salary_total": 0.0}

    if df.empty:
        return {"rows": pd.DataFrame(), "found": [], "missing": list(player_names),
                "barrett_total": 0.0, "salary_total": 0.0}

    name_norms = {normalize(n) for n in player_names}
    matched = df[df["Player"].apply(lambda n: normalize(n) in name_norms)].copy()
    found_norms = {normalize(n) for n in matched["Player"]}
    missing = [n for n in player_names if normalize(n) not in found_norms]

    return {
        "rows":          matched.reset_index(drop=True),
        "found":         list(matched["Player"]),
        "missing":       missing,
        "barrett_total": float(matched["barrett_score"].sum()) if not matched.empty else 0.0,
        "salary_total":  float(matched["salary"].sum())        if not matched.empty else 0.0,
    }


# ── Historical trades preloaded for the Trades page ───────────────────────────
# season = the season the trade ENDED (i.e., where most of the players land
# post-trade). year_after = next season, used to show how each side did after.
# Keep names exactly as they appear in NBA Stats data so normalize() matches.
HISTORICAL_TRADES = [
    {
        "name":        "Kevin Garnett to Boston (2007)",
        "season":      "2007-08",
        "year_after":  "2008-09",
        "side_a_team": "Boston Celtics",
        "side_a":      ["Kevin Garnett"],
        "side_b_team": "Minnesota Timberwolves",
        "side_b":      ["Al Jefferson", "Ryan Gomes", "Sebastian Telfair", "Gerald Green", "Theo Ratliff"],
        "side_a_picks": "Plus Boston's 2009 + 2012 firsts",
        "side_b_picks": "Picks landed at #5 (Jonny Flynn) and #20 (Wayne Ellington)",
        "winner":      "side_a",
        "verdict":     "Celtics. Garnett anchored the historic Big Three defense and won the 2008 title in his first year. Minnesota got volume, no stars.",
        "key_points": [
            "Boston won the 2007-08 championship in Garnett's first year",
            "Big Three made the Finals twice (won 2008, lost 2010)",
            "Minnesota missed the playoffs every year of the rebuild window",
        ],
    },
    {
        "name":        "Pau Gasol to Lakers (2008)",
        "season":      "2007-08",
        "year_after":  "2008-09",
        "side_a_team": "Los Angeles Lakers",
        "side_a":      ["Pau Gasol"],
        "side_b_team": "Memphis Grizzlies",
        "side_b":      ["Kwame Brown", "Javaris Crittenton", "Aaron McKie"],
        "side_a_picks": "Plus Marc Gasol's draft rights, became multi-time All-Star",
        "side_b_picks": "Lakers 2008 + 2010 first-round picks",
        "winner":      "side_a",
        "verdict":     "Lakers. Three Finals in three years, two titles, generational frontcourt. One of the most lopsided trades in NBA history at the time it was made.",
        "key_points": [
            "Lakers made the Finals 3 straight years (2008, 2009, 2010)",
            "Won championships in 2008-09 and 2009-10",
            "Memphis eventually got Marc Gasol back too, but won zero playoff series with the original return",
        ],
    },
    {
        "name":        "James Harden to Houston (2012)",
        "season":      "2012-13",
        "year_after":  "2013-14",
        "side_a_team": "Houston Rockets",
        "side_a":      ["James Harden", "Cole Aldrich", "Daequan Cook", "Lazar Hayward"],
        "side_b_team": "Oklahoma City Thunder",
        "side_b":      ["Kevin Martin", "Jeremy Lamb"],
        "side_a_picks": "—",
        "side_b_picks": "Two firsts + a second from Houston (landed Steven Adams, Mitch McGary, Alex Abrines)",
        "winner":      "side_a",
        "verdict":     "Houston, by a mile. Harden became MVP and the franchise centerpiece for nearly a decade. Adams was nice; not nearly enough.",
        "key_points": [
            "Harden won 2017-18 MVP in Houston",
            "Rockets made the Western Finals twice (2015, 2018) with Harden as #1 option",
            "OKC's return: zero deep playoff runs traceable to this trade's assets",
        ],
    },
    {
        "name":        "Kawhi Leonard to Toronto (2018)",
        "season":      "2018-19",
        "year_after":  "2019-20",
        "side_a_team": "Toronto Raptors",
        "side_a":      ["Kawhi Leonard", "Danny Green"],
        "side_b_team": "San Antonio Spurs",
        "side_b":      ["DeMar DeRozan", "Jakob Poeltl"],
        "side_a_picks": "—",
        "side_b_picks": "Protected 2019 Raptors first (landed at #29, Keldon Johnson)",
        "winner":      "side_a",
        "verdict":     "Toronto. Won the 2019 title, the only championship in franchise history, even though Kawhi left in free agency that summer. Worth it any day.",
        "key_points": [
            "Raptors won the 2018-19 championship in Kawhi's only season",
            "Kawhi was Finals MVP",
            "DeRozan + Poeltl gave SAS playoff appearances but no second-round wins",
        ],
    },
    {
        "name":        "Anthony Davis to Lakers (2019)",
        "season":      "2019-20",
        "year_after":  "2020-21",
        "side_a_team": "Los Angeles Lakers",
        "side_a":      ["Anthony Davis"],
        "side_b_team": "New Orleans Pelicans",
        "side_b":      ["Lonzo Ball", "Brandon Ingram", "Josh Hart"],
        "side_a_picks": "—",
        "side_b_picks": "Three firsts (became Trey Murphy III, Dyson Daniels) + pick swaps",
        "winner":      "side_a",
        "verdict":     "Lakers. Won the 2020 title in year one with AD as Finals co-MVP-caliber force. Picks may bear long-term fruit for NOP, but a ring beats potential.",
        "key_points": [
            "Lakers won the 2019-20 championship, Bubble title",
            "AD was a top-3 player on a Finals team alongside prime LeBron",
            "Pelicans rebuild produced Murphy + Daniels but zero playoff series wins from this haul",
        ],
    },
    {
        "name":        "Kyrie Irving to Boston (2017)",
        "season":      "2017-18",
        "year_after":  "2018-19",
        "side_a_team": "Boston Celtics",
        "side_a":      ["Kyrie Irving"],
        "side_b_team": "Cleveland Cavaliers",
        "side_b":      ["Isaiah Thomas", "Jae Crowder", "Ante Zizic"],
        "side_a_picks": "—",
        "side_b_picks": "Unprotected 2018 Nets pick (became Collin Sexton, #8)",
        "winner":      "wash",
        "verdict":     "Wash. Boston got two seasons of Kyrie (no Finals, weird locker room). Cleveland got Sexton from the Nets pick but made the Finals once more before LeBron left and the wheels came off.",
        "key_points": [
            "Cavaliers made the 2018 Finals (lost to GSW), final LeBron Finals run",
            "Boston went to the Eastern Finals in 2018 (Kyrie injured) and 2019 (Kyrie disgruntled), no Finals",
            "Kyrie left for Brooklyn in 2019; Sexton was traded to Utah in 2022",
        ],
    },
    {
        "name":        "Pierce/Garnett to Brooklyn (2013)",
        "season":      "2013-14",
        "year_after":  "2014-15",
        "side_a_team": "Brooklyn Nets",
        "side_a":      ["Paul Pierce", "Kevin Garnett", "Jason Terry"],
        "side_b_team": "Boston Celtics",
        "side_b":      ["Gerald Wallace", "Kris Humphries", "Marshon Brooks", "Keith Bogans"],
        "side_a_picks": "—",
        "side_b_picks": "Three unprotected firsts + pick swap (became Jaylen Brown, Jayson Tatum via swap, others)",
        "winner":      "side_b",
        "verdict":     "Celtics. Possibly the worst trade of the modern era for the receiving star team. Nets cratered for half a decade and handed Boston their next dynasty's foundation (Brown + Tatum).",
        "key_points": [
            "Boston used the picks to draft Jaylen Brown (#3, 2016) and acquire Jayson Tatum (#3, 2017)",
            "Tatum + Brown won the 2023-24 championship",
            "Nets won zero playoff series with Pierce + Garnett, missed playoffs three of next five years",
        ],
    },
    {
        "name":        "Jimmy Butler to Philadelphia (2018)",
        "season":      "2018-19",
        "year_after":  "2019-20",
        "side_a_team": "Philadelphia 76ers",
        "side_a":      ["Jimmy Butler", "Justin Patton"],
        "side_b_team": "Minnesota Timberwolves",
        "side_b":      ["Robert Covington", "Dario Šarić", "Jerryd Bayless"],
        "side_a_picks": "—",
        "side_b_picks": "Protected 2022 Sixers first",
        "winner":      "wash",
        "verdict":     "Wash, leaning Philly. Sixers got a heroic Kawhi-game-7 playoff run from Butler before he bolted to Miami. Wolves got rotation pieces who left within a year.",
        "key_points": [
            "Butler walked to Miami via sign-and-trade summer 2019",
            "Sixers lost in 7 to eventual champion Raptors (Kawhi's Game 7 dagger)",
            "Covington + Šarić were both traded out of Minnesota within a year",
        ],
    },
    {
        "name":        "Allen Iverson to Detroit (2008)",
        "season":      "2008-09",
        "year_after":  "2009-10",
        "side_a_team": "Detroit Pistons",
        "side_a":      ["Allen Iverson"],
        "side_b_team": "Denver Nuggets",
        "side_b":      ["Chauncey Billups", "Antonio McDyess", "Cheikh Samb"],
        "side_a_picks": "—",
        "side_b_picks": "—",
        "winner":      "side_b",
        "verdict":     "Denver, decisively. Billups led Nuggets to their first Western Finals in 24 years. Detroit's veteran core fell apart immediately; AI played 54 games and was waived.",
        "key_points": [
            "Denver made the 2008-09 Western Conference Finals (lost to Lakers)",
            "Iverson lasted 54 games in Detroit, fit was a disaster",
            "Pistons missed the playoffs the following year for the first time in 8 seasons",
        ],
    },
]


# ── Careers that share a name ──────────────────────────────────────────────────
# PLAYER_ID tells two players of one name apart: the two Eddie Johnsons, Mike
# Dunleavy and his son, three George Johnsons; 29 names and 60 careers from
# 1973-74 on. The pages that build a CAREER found it by name, so Search read
# Dunleavy's as one career from 1976 to 2017, Legacy averaged the Eddie
# Johnsons into one player, and the Rankings compare box drew one man's arc for
# both. Such a career is shown, and looked up, under a label carrying its
# years: "Eddie Johnson (1977-87)", "Eddie Johnson (1981-99)". Every other
# player keeps his name, so nothing changes for the 4,000 names only one player
# has carried.
_CAREER_LABEL_RE = re.compile(
    r"^(?P<name>.+?) \((?P<first>\d{4})-(?P<last>\d{2}|\d{4})(?:, (?P<team>[A-Z0-9]{2,4}))?\)$")


def _career_span(first: int, last_end: int) -> str:
    """1977, 1987 -> '1977-87'; 1997, 2003 -> '1997-2003'; 1985, 1986 -> '1985-86'."""
    if first // 100 == last_end // 100:
        return f"{first}-{last_end % 100:02d}"
    return f"{first}-{last_end}"


@st.cache_resource(ttl=3600, show_spinner=False)
def _career_records() -> list:
    """One record per player whose name another player in the pool also
    carries: pid, name (his last season's spelling), norm, first and last
    season start years, last team, and the label. Reads the committed
    regular-season pool and never builds it. Every player with a playoff row
    has a regular one, so its ids label both modes."""
    try:
        pool = pd.read_parquet(all_seasons_path(0),
                               columns=["PLAYER_ID", "Player", "Season", "Team", "GP"])
    except Exception:
        return []
    pool = _apply_name_canon(pool)
    pool["PLAYER_ID"] = pd.to_numeric(pool["PLAYER_ID"], errors="coerce")
    pool = pool.dropna(subset=["PLAYER_ID"])
    pool["PLAYER_ID"] = pool["PLAYER_ID"].astype("int64")
    pool["_y"] = pd.to_numeric(pool["Season"].astype(str).str[:4], errors="coerce")
    pool = pool.dropna(subset=["_y"])
    pool["_norm"] = pool["Player"].astype(str).map(normalize)
    ids_per_name = pool.groupby("_norm")["PLAYER_ID"].nunique()
    shared = set(ids_per_name[ids_per_name > 1].index)
    recs = []
    for norm, grp in pool[pool["_norm"].isin(shared)].sort_values("_y").groupby("_norm"):
        mine = []
        for pid, g in grp.groupby("PLAYER_ID"):
            last = g.iloc[-1]
            first_y, last_y = int(g["_y"].min()), int(g["_y"].max())
            mine.append({"pid": int(pid), "name": str(last["Player"]), "norm": norm,
                         "first": first_y, "last": last_y, "team": str(last["Team"]),
                         "games": int(pd.to_numeric(g["GP"], errors="coerce").fillna(0).sum()),
                         "label": f"{last['Player']} ({_career_span(first_y, last_y + 1)})"})
        # Two careers over the same years (2013-14's two Tony Mitchells) take
        # their last team too, and never share a label after that.
        seen = collections.Counter(r["label"] for r in mine)
        for r in mine:
            if seen[r["label"]] > 1:
                r["label"] = (f"{r['name']} ({_career_span(r['first'], r['last'] + 1)}, "
                              f"{r['team']})")
        seen = collections.Counter(r["label"] for r in mine)
        for r in mine:
            if seen[r["label"]] > 1:
                r["label"] = f"{r['label']} #{r['pid']}"
        recs.extend(sorted(mine, key=lambda r: (r["first"], r["pid"])))
    return recs


@st.cache_resource(ttl=3600, show_spinner=False)
def _career_by_label() -> dict:
    """{label: (name, PLAYER_ID)}, one shared dict (read-only)."""
    return {r["label"]: (r["name"], r["pid"]) for r in _career_records()}


def career_labels() -> dict:
    """{PLAYER_ID: label} for every player whose name another player in the
    pool carries (see _career_records). A name one player has carried is not
    in it."""
    return {r["pid"]: r["label"] for r in _career_records()}


def career_label(name, player_id=None) -> str:
    """The name a career is shown under: its label when another player shares
    the name, else the name itself."""
    try:
        pid = int(player_id)
    except (TypeError, ValueError):
        return str(name)
    return career_labels().get(pid, str(name))


def label_careers(df: pd.DataFrame, col: str = "Player") -> pd.Series:
    """df[col] with every shared name's rows put under their career's label,
    by PLAYER_ID; every other row as it was."""
    labels = career_labels()
    if not labels or "PLAYER_ID" not in df.columns or col not in df.columns:
        return df[col] if col in df.columns else pd.Series(dtype=object)
    ids = pd.to_numeric(df["PLAYER_ID"], errors="coerce")
    mapped = ids.map(lambda x: labels.get(int(x)) if x == x else None)
    return mapped.where(mapped.notna(), df[col])


def careers_named(name) -> list:
    """The labels of every career a name stands for, oldest first, when more
    than one player has carried it; [] otherwise (and for a label)."""
    k = normalize(str(name))
    return [r["label"] for r in _career_records() if r["norm"] == k]


def career_of(text):
    """(name, PLAYER_ID) of the career a label names, or None for anything
    else (a plain name included). Matched on the label, then on the name and
    first year (and the team, when the label carries one): a career still
    being played ends a year later each season, and a link shared under last
    season's label must still find him."""
    s = str(text or "").strip()
    exact = _career_by_label().get(s)
    if exact is not None:
        return exact
    m = _CAREER_LABEL_RE.match(s)
    if not m:
        return None
    k, first, team = normalize(m.group("name")), int(m.group("first")), m.group("team")
    hits = [r for r in _career_records() if r["norm"] == k and r["first"] == first
            and (team is None or r["team"] == team)]
    return (hits[0]["name"], hits[0]["pid"]) if len(hits) == 1 else None


def principal_career(name):
    """The label of the career a plain shared name most likely means: the one
    with the most games ("Patrick Ewing" is the Knick, not his son's one
    2010-11 season). None when one player has carried the name. Search opens
    it for a link or a home-page pick that names no career; the other career
    is one pick away in the same box."""
    k = normalize(str(name))
    mine = [r for r in _career_records() if r["norm"] == k]
    if not mine:
        return None
    return max(mine, key=lambda r: (r.get("games", 0), r["last"]))["label"]


def latest_career(name):
    """(name, PLAYER_ID) of the most recent of the careers a shared name stands
    for, or None when one player has carried it. A page that names a player in
    the present tense means him: the Contract Predictor asked for "Brandon
    Williams" counted the 1997-2003 Brandon Williams' seasons as the current
    one's years of service."""
    k = normalize(str(name))
    mine = [r for r in _career_records() if r["norm"] == k]
    if not mine:
        return None
    r = max(mine, key=lambda r: (r["last"], r["first"]))
    return (r["name"], r["pid"])


NAMESAKE_DRAFT_GAP = 4      # seasons from a draft to a debut, at most


def namesake_draft_years(draft_df: pd.DataFrame) -> dict:
    """{PLAYER_ID: draft year} for the careers that share a name, from a draft
    table (fetch_draft_classes) that knows players by name alone. Each draft
    row of a shared name goes to the career that debuted soonest after it,
    within NAMESAKE_DRAFT_GAP seasons (or that starts in 1973-74, with the
    data): the 1977 Eddie Johnson to the Hawk who debuted in 1977-78, the 1981
    one to the King who debuted in 1981-82, the 1974 Bobby Jones to the one who
    reached the league in 1976. A row two careers fit equally (2013's two Tony
    Mitchells) goes to neither, and one no career fits (a 1976 Nate Williams
    who never played, 46 years before the other debuted) is nobody's. A career
    with several rows takes the earliest: Charles Jones was the 1979 pick, not
    one of two 1983 Charles Joneses who never played. A career with none has no
    draft class (undrafted, or not decidable by name)."""
    recs = _career_records()
    if not recs or draft_df is None or draft_df.empty:
        return {}
    by_norm = collections.defaultdict(list)
    for r in recs:
        by_norm[r["norm"]].append(r)
    pool_start = min(r["first"] for r in recs)
    rows: dict = collections.defaultdict(list)
    norms = draft_df["player_norm"] if "player_norm" in draft_df.columns else draft_df["Player"].map(normalize)
    for norm, year in zip(norms, pd.to_numeric(draft_df["draft_year"], errors="coerce")):
        if norm not in by_norm or year != year:
            continue
        y = int(year)
        # A career a draft row can belong to: debuted at most four seasons
        # after it, or starts with the data itself (1973-74), whose players
        # may have debuted years earlier.
        near = [r for r in by_norm[norm] if r["first"] >= y
                and (r["first"] - y <= NAMESAKE_DRAFT_GAP or r["first"] == pool_start)]
        if not near:
            continue
        gap = min(r["first"] - y for r in near)
        best = [r for r in near if r["first"] - y == gap]
        if len(best) == 1:          # two careers debuting the same season: whose? nobody's
            rows[best[0]["pid"]].append(y)
    # several rows for one career: his first draft (Charles Jones, 1979, not the
    # two 1983 Charles Joneses who never played)
    return {pid: min(ys) for pid, ys in rows.items()}


@st.cache_data(ttl=3600, show_spinner=False)
def get_all_player_names(min_seasons: int = 1, careers: bool = False) -> list[str]:
    """All player names that appear in any season, sorted by career-average
    Barrett Score (highest first, GP-weighted). Used to populate autocomplete
    dropdowns. Includes EVERY player who appeared in a game, including
    bench players, two-way contracts, and cameo seasons (Bronny, etc.)."""
    try:
        # Pass min_threshold=0 so even players with <500 total minutes show up.
        # Sorts by career-avg Barrett, so legends still rise to the top —
        # bench players just settle to the bottom of the list.
        all_seasons = build_all_seasons_combined(min_threshold=0)
        if all_seasons.empty:
            return []
        if careers:
            # one entry per career: a shared name's players under their labels
            all_seasons = all_seasons.assign(Player=label_careers(all_seasons))
        # GP-weighted career average — so a 17-game cameo doesn't drag a
        # legend's career avg down to a role-player level.
        career = (
            all_seasons.groupby("Player")
            .apply(lambda g: pd.Series({
                "avg_score": (g["barrett_score"] * g["GP"]).sum() / g["GP"].sum()
                             if g["GP"].sum() > 0 else g["barrett_score"].mean(),
                "n_seasons": g["Season"].nunique(),
            }))
            .reset_index()
        )
        career = career[career["n_seasons"] >= min_seasons]
        career = career.sort_values("avg_score", ascending=False)
        return career["Player"].tolist()
    except Exception:
        return []


def _own_stat_row(stats: pd.DataFrame, mask, player_id=None):
    """The box-score row of `stats` that `mask` (rows with the player's name)
    selects, or None. Where the name has two rows (two players of one name in
    a season: 1985-86's Eddie Johnsons, 2007-08's Marcus Williamses) the one
    with the board row's PLAYER_ID; the first of them only when no id says.
    The first alone gave one of the two the other's points."""
    rows = stats[mask]
    if rows.empty:
        return None
    if len(rows) > 1 and player_id is not None and "PLAYER_ID" in rows.columns:
        pid = pd.to_numeric(pd.Series([player_id]), errors="coerce").iloc[0]
        mine = rows[pd.to_numeric(rows["PLAYER_ID"], errors="coerce") == pid]
        if len(mine):
            return mine.iloc[0]
    return rows.iloc[0]


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_player_full_career(player_name: str, playoffs: bool = False) -> pd.DataFrame:
    """Full per-season career stats for one player: raw counting stats from
    fetch_league_stats joined with Barrett Score / rank from build_raw +
    apply_rankings. One row per season the player appeared in.

    playoffs=True uses postseason data, pulls from the playoff-cached
    league_stats and raw parquets. Pre-1996 playoff data isn't seeded yet
    (different BBRef URL), so those seasons just won't appear.

    Only reads seasons that are already on disk, view-time requests must
    NEVER trigger fresh BBRef scrapes. seed_cache.py populates the disk."""
    # A career label ("Mike Dunleavy (2002-17)") is one player, found by id:
    # by the name, Search read the father's and the son's seasons as one
    # career from 1976 to 2017. A plain name two players carry is the latest
    # of them (latest_career): Search never asks with one, the Contract
    # Predictor means the player active now.
    _career = career_of(player_name) or latest_career(player_name)
    _career_pid = _career[1] if _career else None
    if _career:
        player_name = _career[0]
    name_norm = normalize(player_name)
    season_type = "Playoffs" if playoffs else "Regular Season"

    # FAST PATH: the combined all-seasons frame already holds every season's ranked
    # output (barrett, rank, salary, ts/d-lebron/avail...) as ONE memoized parquet
    # read. The legacy loop below re-ranked all ~53 seasons at request time —
    # ~minutes of CPU on Render's half-core box for the FIRST prediction after
    # every deploy (the "contract predictor takes forever" reports). Counting
    # stats (PTS/AST/...) come from the per-season stats parquets, which are
    # plain cached reads — no ranking work. Falls back to the loop on any gap.
    try:
        # Direct read-only load of the persisted combined parquet. Never call the
        # builder here: it may decide to REBUILD all ~53 seasons (and even hit the
        # live stats API for missing ones) inside the user's prediction — the
        # profiled cause of multi-minute predictions. Boot (serve.py) owns rebuilds.
        if playoffs:
            _cpath = all_seasons_path(0, playoffs=True)
        else:
            _cpath = all_seasons_path(0)
        # name_canon on read, as build_raw applies it (see app._hub_career)
        combined = (_apply_name_canon(pd.read_parquet(_cpath)) if _cpath.exists()
                    else pd.DataFrame())
        need = {"Player", "Season", "barrett_score", "score_rank", "GP", "MPG",
                "Team", "avail_mult", "ts_pct", "d_lebron", "efficiency_adj", "salary"}
        if len(combined) and need.issubset(combined.columns):
            if _career_pid is not None and "PLAYER_ID" in combined.columns:
                mask = pd.to_numeric(combined["PLAYER_ID"], errors="coerce") == _career_pid
            else:
                mask = combined["Player"].astype(str).apply(normalize) == name_norm
            mine = combined[mask]
            if len(mine):
                season_sizes = combined["Season"].value_counts()
                fast_rows: list[dict] = []
                for _, br in mine.iterrows():
                    season = br["Season"]
                    stat_row = None
                    try:
                        # The feed is NOT canonicalised; the name it is matched against is (Bobby
                        # Portis Jr., Terrence Shannon Jr.: data/name_canon.csv), so the decisions
                        # go on this copy too, or a respelled player loses every earlier season.
                        # The season in progress reads the committed artifact
                        # first (live_per_game_table): its feed is empty on
                        # Render.
                        stats = (live_per_game_table(season) if not playoffs
                                 else pd.DataFrame())
                        if stats.empty or "PLAYER_NAME" not in stats.columns:
                            stats = fetch_league_stats(season, season_type)
                        if ((stats.empty or "PLAYER_NAME" not in stats.columns)
                                and season != SEASONS[0]):
                            # Before 1996-97 the feed is empty: Basketball-
                            # Reference's table, from disk only. Search read
                            # 0.0 points for every such season (Gary Payton's
                            # career, 10.4 PPG) until 2026-12-11. Never for
                            # the season in progress: on Render that table is
                            # the opening-night seed (2026-12-27).
                            stats = bref_box_scores_on_disk(season, playoffs)
                        stats = _apply_name_canon(stats.copy())
                        if not stats.empty and "PLAYER_NAME" in stats.columns:
                            m2 = (stats["PLAYER_NAME"].apply(normalize)
                                  == normalize(str(br["Player"])))
                            stat_row = _own_stat_row(stats, m2, br.get("PLAYER_ID"))
                    except Exception:
                        stat_row = None
                    _g = (lambda k, d=0.0: float(stat_row.get(k, d)) if stat_row is not None else d)
                    # The source's own REB where it has one (the feed, the
                    # artifact): its two parts are rounded per game, so their
                    # sum can miss by 0.1, as it did against the hub for 116
                    # of 505 players in 2026-27 (Wembanyama 12.6, hub 12.7;
                    # review, 2026-12-27). Basketball-Reference's tables carry
                    # no REB, so they keep the sum.
                    _reb = (float(stat_row["REB"]) if stat_row is not None
                            and pd.notna(stat_row.get("REB"))
                            else _g("OREB") + _g("DREB"))
                    barrett_canonical = float(br["barrett_score"])
                    barrett_raw = float(br.get("barrett_score_raw", barrett_canonical))
                    fast_rows.append({
                        "Season":        season,
                        "Team":          br["Team"],
                        "GP":            int(br["GP"]),
                        "MPG":           float(br["MPG"]),
                        "PTS":           _g("PTS"), "AST": _g("AST"),
                        "OREB":          _g("OREB"), "DREB": _g("DREB"),
                        "REB":           _reb,
                        "STL":           _g("STL"), "BLK": _g("BLK"),
                        "TOV":           _g("TOV"), "PF": _g("PF"),
                        "TS%":           float(br.get("ts_pct", 0) or 0) * 100,
                        # Search multiplies this by defense_weight to rebuild
                        # the Defense component, so it must stay on the internal
                        # scale or the breakdown stops reconciling with the
                        # score it breaks down.
                        "Defense":       float(br.get("d_lebron", 0) or 0),
                        "EffAdj":        float(br.get("efficiency_adj", 0) or 0),
                        "Avail":         float(br.get("avail_mult", 1.0) or 1.0),
                        "Barrett Score": barrett_canonical,
                        "Barrett (Raw)": barrett_raw,
                        "Score Rank":    int(br["score_rank"]),
                        "Total Players": int(season_sizes.get(season, 0)),
                        "Salary":        float(br.get("salary", 0) or 0),
                    })
                if fast_rows:
                    result = pd.DataFrame(fast_rows)
                    result["_year"] = result["Season"].apply(lambda s: int(s.split("-")[0]))
                    return (result.sort_values("_year").drop(columns=["_year"])
                            .reset_index(drop=True))
    except Exception as e:
        logger.warning("full-career fast path failed for %s (%s) — using legacy loop",
                       player_name, e)

    rows: list[dict] = []
    for season in SEASONS:
        if not _raw_disk_exists(season, playoffs):
            continue
        try:
            # the season in progress: the committed artifact first, as above
            stats = (live_per_game_table(season) if not playoffs
                     else pd.DataFrame())
            if stats.empty or "PLAYER_NAME" not in stats.columns:
                stats = fetch_league_stats(season, season_type)
            # Pre-1996 fallback — pulls per-game stats from BBRef. Same path
            # works for both regular season and playoffs (different URLs).
            # Not for the season in progress: there it is a network read from
            # a visitor's request, which on Render never lands (2026-12-27).
            if ((stats.empty or "PLAYER_NAME" not in stats.columns)
                    and season != SEASONS[0]):
                try:
                    stats = fetch_bref_player_stats(season, playoffs=playoffs)
                except Exception:
                    stats = pd.DataFrame()
            if stats.empty or "PLAYER_NAME" not in stats.columns:
                continue
            # The feed is NOT canonicalised; the name it is matched against is (Bobby
            # Portis Jr., Terrence Shannon Jr.: data/name_canon.csv), so the decisions
            # go on this copy too, or a respelled player loses every earlier season.
            stats = _apply_name_canon(stats.copy())
            mask = stats["PLAYER_NAME"].apply(normalize) == name_norm
            if not mask.any():
                continue

            ranked = apply_rankings(build_raw(season, playoffs))
            if ranked.empty:
                continue
            mask2 = ranked["Player"].apply(normalize) == name_norm
            if _career_pid is not None and "PLAYER_ID" in ranked.columns:
                # a career label: his row, never his namesake's
                mask2 &= pd.to_numeric(ranked["PLAYER_ID"], errors="coerce") == _career_pid
            if not mask2.any():
                continue
            br_row = ranked[mask2].iloc[0]
            raw_row = _own_stat_row(stats, mask, br_row.get("PLAYER_ID"))
            if raw_row is None:
                continue

            # In v6+ the canonical barrett_score is already pace-adjusted.
            # Fall back gracefully if older caches lack barrett_score_raw.
            barrett_canonical = float(br_row["barrett_score"])
            barrett_raw = float(br_row.get("barrett_score_raw", barrett_canonical))
            rows.append({
                "Season":         season,
                # the artifact carries no team: the board row's then
                "Team":           (raw_row["TEAM_ABBREVIATION"]
                                   if "TEAM_ABBREVIATION" in raw_row.index
                                   else br_row["Team"]),
                "GP":             int(raw_row["GP"]),
                "MPG":            float(raw_row["MIN"]),
                "PTS":            float(raw_row["PTS"]),
                "AST":            float(raw_row["AST"]),
                "OREB":           float(raw_row.get("OREB", 0)),
                "DREB":           float(raw_row.get("DREB", 0)),
                # the source's own REB where it has one, as in the fast path
                "REB":            (float(raw_row["REB"]) if pd.notna(raw_row.get("REB"))
                                   else float(raw_row.get("OREB", 0)) + float(raw_row.get("DREB", 0))),
                "STL":            float(raw_row["STL"]),
                "BLK":            float(raw_row["BLK"]),
                "TOV":            float(raw_row["TOV"]),
                "PF":             float(raw_row.get("PF", 0)),
                "TS%":            float(br_row.get("ts_pct", 0)) * 100,
                # Raw component pieces — used by the "Score Breakdown" view on Search.
                # All season-level (not per-game) so the breakdown matches the
                # base-score arithmetic exactly.
                "Defense":        float(br_row.get("d_lebron", 0) or 0),  # raw, see above
                "EffAdj":         float(br_row.get("efficiency_adj", 0) or 0),
                "Avail":          float(br_row.get("avail_mult", 1.0) or 1.0),
                "Barrett Score":  barrett_canonical,  # pace-adjusted (v6+)
                "Barrett (Raw)":  barrett_raw,         # un-adjusted, for Search toggle
                "Score Rank":     int(br_row["score_rank"]),
                "Total Players":  int(len(ranked)),
                "Salary":         float(br_row.get("salary", 0) or 0),
            })
        except Exception:
            pass

    if not rows:
        return pd.DataFrame()

    result = pd.DataFrame(rows)
    result["_year"] = result["Season"].apply(lambda s: int(s.split("-")[0]))
    result = result.sort_values("_year").drop(columns=["_year"]).reset_index(drop=True)
    return result


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_season_component_distribution(season: str, playoffs: bool = False) -> pd.DataFrame:
    """Per-player six-component breakdown for one season.

    Returns one row per player who appears in the rankings pool, with
    columns:
      PLAYER_ID, Player, Scoring, Playmaking, Rebounding, Defense,
      Efficiency, Availability

    Each column is computed using the same formula as utils.base_score:
      Scoring     = PTS (per-game)
      Playmaking  = AST × 1.5 − TOV / 1.5
      Rebounding  = OREB / 2 + DREB / 3
      Defense     = BLK / 2 + STL / 1.5 − PF / 3 + Defense × 1.75 this season
      Efficiency  = efficiency_adj × 2 (signed; TS%-based)
      Availability = avail_mult (0.30 → 1.00 multiplier)

    Used by the Score Breakdown section on Search to convert one
    player's components into percentile ranks against the rest of the
    league for that same season.
    """
    season_type = "Playoffs" if playoffs else "Regular Season"
    # The season in progress reads the committed artifact first
    # (live_per_game_table). Its feed is empty on Render, and the read below
    # never lands there, so Search's breakdown for 2026-27 said "No league-wide
    # component data on disk" for the newest season of all (2026-12-27).
    raw_stats = live_per_game_table(season) if not playoffs else pd.DataFrame()
    if raw_stats.empty or "PLAYER_NAME" not in raw_stats.columns:
        raw_stats = fetch_league_stats(season, season_type)
    if ((raw_stats.empty or "PLAYER_NAME" not in raw_stats.columns)
            and season != SEASONS[0]):
        # Pre-1996 fallback — BBRef per-game stats (NBA Stats API doesn't
        # cover these years for some endpoints). Not for the season in
        # progress: a network read from a visitor's request.
        try:
            raw_stats = fetch_bref_player_stats(season, playoffs=playoffs)
        except Exception:
            raw_stats = pd.DataFrame()
    if raw_stats.empty or "PLAYER_NAME" not in raw_stats.columns:
        return pd.DataFrame()
    # build_raw (below) applies data/name_canon.csv on read and the feed does
    # not: without this, a respelled player (Bobby Portis Jr.) drops out of
    # the merge for every season the feed spells him the old way.
    raw_stats = _apply_name_canon(raw_stats.copy())

    ranked = apply_rankings(build_raw(season, playoffs))
    if ranked.empty:
        return pd.DataFrame()

    # Need a name key on both sides. raw_stats has PLAYER_NAME; ranked has Player.
    raw_keep = raw_stats[["PLAYER_NAME", "PTS", "AST",
                          "OREB", "DREB", "BLK", "STL", "TOV", "PF"]].copy()
    raw_keep["_key"] = raw_keep["PLAYER_NAME"].apply(normalize)
    ranked2 = ranked.copy()
    ranked2["_key"] = ranked2["Player"].apply(normalize)
    # Two players of one name are told apart by id: on the name alone each
    # met both box scores, and the season's distribution counted them twice.
    if "PLAYER_ID" in raw_stats.columns and "PLAYER_ID" in ranked2.columns:
        rep = (set(raw_keep["_key"][raw_keep["_key"].duplicated()])
               | set(ranked2["_key"][ranked2["_key"].duplicated()]))
        if rep:
            for f, ids in ((raw_keep, raw_stats["PLAYER_ID"]), (ranked2, ranked2["PLAYER_ID"])):
                pid = pd.to_numeric(ids, errors="coerce").astype("Int64").astype(str)
                f["_key"] = f["_key"].where(~f["_key"].isin(rep), f["_key"] + "#" + pid)

    merged = ranked2.merge(raw_keep, on="_key", how="inner", suffixes=("", "_raw"))
    if merged.empty:
        return pd.DataFrame()

    # All fields are per-game from fetch_league_stats. d_lebron, eff_adj,
    # avail_mult are season-level from build_raw.
    out = pd.DataFrame({
        "PLAYER_ID":   merged["PLAYER_ID"].values,
        "Player":      merged["Player"].values,
        "Scoring":     merged["PTS"].astype(float).values,
        "Playmaking":  (merged["AST"].astype(float) * 1.5
                        - merged["TOV"].astype(float) / 1.5).values,
        "Rebounding":  (merged["OREB"].astype(float) / 2
                        + merged["DREB"].astype(float) / 3).values,
        "Defense":     (merged["BLK"].astype(float) / 2
                        + merged["STL"].astype(float) / 1.5
                        - merged["PF"].astype(float) / 3
                        + merged.get("d_lebron", 0).astype(float)
                        * defense_weight(season)).values,
        "Efficiency":  (merged.get("efficiency_adj", 0).astype(float) * 2).values,
        "Availability": merged.get("avail_mult", 1.0).astype(float).values,
    })
    return out


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_position_peer_distribution(
    season: str,
    position: str,
    n_seasons_back: int = 1,
    playoffs: bool = False,
) -> pd.DataFrame:
    """Component breakdown for a single primary position (PG/SG/SF/PF/C),
    pooled across the current season + N prior seasons for a smoother sample.

    Used by the Search page's "position peer" Score Breakdown view so users
    can see how a Guard's scoring stacks up against other Guards, not
    against the whole league (where Centers monopolize rebounds and Guards
    monopolize playmaking).

    `position` is a 5-bucket value (PG/SG/SF/PF/C). For each pooled season,
    we cross-reference fetch_player_positions_detailed and keep only
    players whose primary position matches. Players who appear in
    multiple pooled seasons appear multiple times (one row each) so the
    percentile reflects the full pool of qualifying player-seasons.

    Returns the same 6-component schema as
    fetch_season_component_distribution but filtered + pooled.
    """
    if position not in {"PG", "SG", "SF", "PF", "C"}:
        return pd.DataFrame()

    # Build the list of seasons to pool (current + N back), staying within SEASONS.
    if season not in SEASONS:
        return pd.DataFrame()
    base_idx = SEASONS.index(season)
    pool_seasons = SEASONS[base_idx : base_idx + 1 + n_seasons_back]

    frames: list[pd.DataFrame] = []
    for s in pool_seasons:
        dist = fetch_season_component_distribution(s, playoffs=playoffs)
        if dist.empty:
            continue
        # Pull the position lookup for this season; gracefully fall back
        # if the scrape failed for that year.
        try:
            pos_lookup = fetch_player_positions_detailed(s, cache_v=3)
        except Exception:
            pos_lookup = {}
        if not pos_lookup:
            continue

        # Filter to same-position players (primary position from BBRef).
        dist_pos = dist.copy()
        dist_pos["_pos"] = dist_pos["Player"].apply(
            lambda n: pos_lookup.get(normalize(n), "")
        )
        dist_pos = dist_pos[dist_pos["_pos"] == position]
        if not dist_pos.empty:
            frames.append(dist_pos)

    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_career_trend(player_id: int, num_seasons: int = 5,
                       playoffs: bool = False) -> pd.DataFrame:
    """Barrett Score per season pulled directly from build_raw, guaranteed to
    match the stat panel since both use the same LeagueDashPlayerStats source.

    Pass playoffs=True for postseason scores (uses the separate playoff
    parquet cache; seasons without playoff data on disk are skipped).

    IMPORTANT: only reads seasons that are already on disk. View-time requests
    must NEVER trigger fresh BBRef scrapes (those take ~50s each and would
    block home-page rendering). Cache-population is seed_cache.py's job.
    """
    # A player whose name another carries is found by his id: by the name
    # (taken from nba_api's table), comparing either Eddie Johnson drew the
    # Hawk's arc, and a player that table lacks drew nothing at all.
    by_id = int(player_id) in career_labels()
    player_info = nba_players_static.find_player_by_id(player_id)
    if not player_info and not by_id:
        return pd.DataFrame()
    name_norm = normalize(player_info["full_name"]) if player_info else ""

    rows = []
    for season in SEASONS:
        if not _raw_disk_exists(season, playoffs):
            # Season not yet seeded — skip rather than trigger a fresh fetch
            # that would hang this request for tens of seconds.
            continue
        try:
            raw = build_raw(season, playoffs)
            if raw.empty:
                continue
            if by_id and "PLAYER_ID" in raw.columns:
                mask = pd.to_numeric(raw["PLAYER_ID"], errors="coerce") == int(player_id)
            else:
                mask = raw["Player"].apply(normalize) == name_norm
            if not mask.any():
                continue
            r = raw[mask].iloc[0]
            rows.append({
                "Season":        season,
                "GP":            int(r["GP"]),
                "MPG":           float(r["MPG"]),
                "total_min":     int(r["total_min"]),
                "base_score":    float(r["base_score"]),
                "avail_mult":    float(r["avail_mult"]),
                "barrett_score": float(r["barrett_score"]),
            })
        except Exception:
            pass

    if not rows:
        return pd.DataFrame()

    result = pd.DataFrame(rows)
    result["_year"] = result["Season"].apply(lambda s: int(s.split("-")[0]))
    result = result.sort_values("_year").drop(columns=["_year"]).reset_index(drop=True)
    return result.tail(num_seasons).reset_index(drop=True)


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_player_career_with_rank(player_id: int, playoffs: bool = False) -> list[dict]:
    """Career trajectory with score + season-rank for SVG hover tooltips.

    Returns sorted list of {'season', 'score', 'rank', 'total'} for every
    season on disk where the player appears. Disk-only, never triggers a
    fresh API hit at view time. playoffs=True reads postseason caches.
    """
    info = nba_players_static.find_player_by_id(player_id)
    if not info:
        return []
    name_norm = normalize(info["full_name"])
    out: list[dict] = []
    for season in SEASONS:
        if not _raw_disk_exists(season, playoffs):
            continue
        try:
            ranked = apply_rankings(build_raw(season, playoffs))
            if ranked.empty:
                continue
            mask = ranked["Player"].apply(normalize) == name_norm
            if not mask.any():
                continue
            r = ranked[mask].iloc[0]
            out.append({
                "season": season,
                "score":  float(r["barrett_score"]),
                "rank":   int(r["score_rank"]),
                "total":  int(len(ranked)),
            })
        except Exception:
            continue
    out.sort(key=lambda d: int(d["season"].split("-")[0]))
    return out


def _player_season_splits_raw(player_id: int, season: str,
                               d_lebron_val: float = 0.0,
                               league_avg_ts: float = 0.57,
                               season_games: int = 82) -> pd.DataFrame:
    # Render cannot reach the stats site (_on_render): the empty frame the
    # tries below end in there, without their ~48 s on the splits panel.
    if _on_render():
        return pd.DataFrame()
    career = None
    delay = 1
    # Bounded — see the note on fetch_monthly_scores. The splits panel reaches
    # here on a live request, so an unreachable stats API must degrade to an
    # empty frame (the caller checks .empty) rather than spin forever.
    for _ in range(3):
        try:
            career = playercareerstats.PlayerCareerStats(player_id=player_id, timeout=15)
            break
        except Exception:
            time.sleep(delay)
            delay = min(delay * 2, 8)
    if career is None:
        logger.warning("career stats unavailable for %s", player_id)
        return pd.DataFrame()
    df = career.get_data_frames()[0]
    rows = df[df["SEASON_ID"] == season].copy()
    if rows.empty:
        return pd.DataFrame()

    for col in ["PTS", "AST", "OREB", "DREB", "REB", "BLK", "STL", "TOV", "PF", "MIN", "FGA", "FTA"]:
        rows[col] = rows[col] / rows["GP"]

    rows["d_lebron"] = d_lebron_val
    rows["ts_pct"] = rows["PTS"] / (2 * (rows["FGA"] + 0.44 * rows["FTA"])).replace(0, float("nan"))

    # Vectorised per-stint pipeline (was three apply-axis-1 loops). Same
    # math as build_raw above; clipped at ±4 here vs ±6 in build_raw — that's
    # intentional, not a typo: stints use a tighter band since they're a
    # subset of a season's data.
    _eff = (0.15 * (rows["ts_pct"] - league_avg_ts) * 100).clip(-4, 4)
    _eligible = (rows["FGA"] >= 2.0) & rows["ts_pct"].notna()
    rows["efficiency_adj"] = _eff.where(_eligible, 0.0).astype(float)

    rows["total_min"] = (rows["MIN"] * rows["GP"]).round(0).astype(int)
    rows["base_score"] = (
        rows["PTS"]
        + rows["AST"] * 1.5
        + rows["OREB"] / 2
        + rows["DREB"] / 3
        + rows["BLK"] / 2
        + rows["STL"] / 1.5
        - rows["TOV"] / 1.5
        - rows["PF"] / 3
        + rows["d_lebron"] * defense_weight(season)
        + rows["efficiency_adj"] * 2
    )

    _min_cap = season_games * (2500 / 82)
    _ratio   = (rows["total_min"] / max(_min_cap, 1)).clip(0, 1)
    rows["avail_mult"] = 0.30 + 0.70 * np.sqrt(_ratio)
    rows["barrett_score"] = rows["base_score"] * rows["avail_mult"]

    return rows[["TEAM_ABBREVIATION", "GP", "MIN", "total_min",
                 "PTS", "AST", "OREB", "DREB", "BLK", "STL", "TOV", "PF",
                 "d_lebron", "ts_pct", "efficiency_adj",
                 "base_score", "avail_mult", "barrett_score"]].rename(columns={
        "TEAM_ABBREVIATION": "Team",
        "MIN": "MPG",
    })


@st.cache_data(ttl=3600, show_spinner="Building splits table, loading once, fast for everyone after…")
def build_splits_data_live(season: str, salary_lookup: tuple) -> pd.DataFrame:
    sal_dict = dict(salary_lookup)

    TOTALS_COLS = ["GP", "MIN", "PTS", "AST", "OREB", "DREB", "BLK", "STL", "TOV", "PF"]

    def _fetch_team(team: dict):
        delay = 1
        for _attempt in range(3):     # bounded — a dead stats API must not hang the page
            try:
                ep = leaguedashplayerstats.LeagueDashPlayerStats(
                    season=season,
                    per_mode_detailed="Totals",
                    team_id_nullable=team["id"],
                    timeout=15,
                )
                df = ep.get_data_frames()[0]
                if df.empty:
                    return None
                df = df.copy()
                df["TEAM_ABBREVIATION"] = team["abbreviation"]
                return df
            except Exception:
                time.sleep(delay)
                delay = min(delay * 2, 30)

    teams = nba_teams_static.get_teams()
    all_rows = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(_fetch_team, t): t for t in teams}
        for future in as_completed(futures):
            result = future.result()
            if result is not None:
                all_rows.append(result)

    if not all_rows:
        return pd.DataFrame()

    combined = pd.concat(all_rows, ignore_index=True)

    combined["salary"] = combined["PLAYER_NAME"].apply(
        lambda n: sal_dict.get(normalize(n))
    )
    combined = combined.dropna(subset=["salary"])

    season_games = int(combined["GP"].max())

    player_counts = combined.groupby("PLAYER_ID").size()
    traded_ids = set(player_counts[player_counts > 1].index)

    tot_rows = []
    for pid in traded_ids:
        prows = combined[combined["PLAYER_ID"] == pid]
        tot = prows.iloc[0].copy()
        for col in TOTALS_COLS:
            if col in prows.columns:
                tot[col] = prows[col].sum()
        tot["TEAM_ABBREVIATION"] = "TOT"
        tot_rows.append(tot)

    if tot_rows:
        combined = pd.concat([combined, pd.DataFrame(tot_rows)], ignore_index=True)

    pg_cols = ["MIN", "PTS", "AST", "OREB", "DREB", "BLK", "STL", "TOV", "PF"]
    for col in pg_cols:
        combined[col] = combined[col] / combined["GP"]

    combined["total_min"]     = (combined["MIN"] * combined["GP"]).round(0).astype(int)
    combined["base_score"]    = combined.apply(base_score, axis=1)
    combined["avail_mult"]    = combined.apply(
        lambda r: availability_multiplier(r["GP"], r["total_min"], season_games), axis=1
    )
    combined["barrett_score"] = combined["base_score"] * combined["avail_mult"]

    non_traded_mask = ~combined["PLAYER_ID"].isin(traded_ids)
    non_traded = combined[non_traded_mask].drop_duplicates(subset=["PLAYER_ID"])
    traded     = combined[combined["PLAYER_ID"].isin(traded_ids)]
    combined   = pd.concat([non_traded, traded], ignore_index=True)

    combined = combined.rename(columns={"PLAYER_NAME": "Player", "TEAM_ABBREVIATION": "Team", "MIN": "MPG"})
    combined["score_rank"]  = combined["barrett_score"].rank(ascending=False, method="min").astype(int)
    combined["salary_rank"] = combined["salary"].rank(ascending=False, method="min").astype(int)
    combined["rank_diff"]   = combined["salary_rank"] - combined["score_rank"]

    return combined[["Player", "Team", "GP", "MPG", "total_min",
                      "base_score", "avail_mult", "barrett_score",
                      "salary", "score_rank", "salary_rank", "rank_diff"]]


@st.cache_data(ttl=3600)
def load_splits_from_disk(season: str) -> pd.DataFrame | None:
    # Splits cache also contains barrett_score values so it's formula-dependent.
    # Same versioning rationale as the combined-seasons parquet above.
    #
    # Through _rev_path, not CACHE_DIR directly, for the reason DATA_REV exists:
    # Render's /data disk seeds a repo cache file only when that FILENAME is
    # missing, so a splits file re-committed under one fixed name would reach
    # production once and never update again. The revisioned name changes every
    # night, and _rev_path still falls back to the un-revisioned one.
    path = _rev_path(f"splits_{season.replace('-', '_')}_{FORMULA_VERSION}.pkl")
    if not path.exists():
        # Seventeen finished seasons carry cache/splits_<season>.pkl, committed
        # on 2026-06-04 under "Ship precomputed cache so deploys load from
        # disk, not the NBA API" -- shipped for exactly this reader and never
        # once opened by it, because the name in the code carries a
        # FORMULA_VERSION the files never got. The alternative to reading them
        # is the live NBA API, which Render cannot reach at all, so this is a
        # fallback to real data rather than to nothing. Scores shown come from
        # the board anyway for every untraded player; only a traded player's
        # stint rows use the artifact's own base_score, which is why
        # scripts/build_splits.py rebuilds these seasons at the current
        # FORMULA_VERSION and this path is the floor under that.
        legacy = CACHE_DIR / f"splits_{season.replace('-', '_')}.pkl"
        if not legacy.exists():
            return None
        path = legacy
    with open(path, "rb") as f:
        cached = pickle.load(f)
    return cached["data"]


def build_splits_data(season: str, salary_lookup: tuple) -> pd.DataFrame | None:
    """The per-stint frame from disk, or None when there is no artifact.

    DISK ONLY. This used to fall back to build_splits_data_live, which is
    thirty LeagueDashPlayerStats calls, one per team, each with three attempts
    and exponential backoff -- on a REQUEST PATH. On Render that fallback could
    never succeed, because the stats API is unreachable from there: it returned
    a bare pd.DataFrame() with no columns, the caller indexed ["total_min"],
    and the page died with the KeyError production showed as "this app has
    encountered an error". Where it CAN succeed it is worse in a different way,
    because a visitor on a season with no artifact waits minutes for it.

    So the live builder is now a batch concern only, called by
    scripts/build_splits.py, which has the patience and the retries for it.
    A missing artifact means None, the caller says so, and nothing hangs.

    salary_lookup is kept in the signature: it is what the live builder needs
    to price a stint, and build_splits.py assembles it the same way.
    """
    return load_splits_from_disk(season)


@st.cache_data(ttl=86400)
def get_player_id_map() -> dict:
    return {p["full_name"]: p["id"] for p in nba_players_static.get_players()}


@st.cache_data(ttl=86400, show_spinner=False)
def fetch_bref_positions(espn_year: int, cache_v: int = 3, _force: bool = False) -> dict:
    """Returns {normalized_name: "Guard"|"Forward"|"Center"} from ESPN salary pages."""
    # ESPN's salary pages start with 1999-2000 and serve the CURRENT list for
    # any earlier year (see ESPN_FIRST_SALARY_YEAR): the saved 1989-1999 tables
    # are 2026's players, and the empty 1974-1988 ones read as "no cache", so a
    # Rankings or Team Analysis visit to those seasons scraped ESPN on the
    # request path and saved today's list under that year. Nothing to fetch.
    if int(espn_year) < ESPN_FIRST_SALARY_YEAR:
        return {}
    path = _dc_path(f"bref_positions_{espn_year}_v{cache_v}.pkl")
    # Serve whatever is on disk and refresh behind the visitor. A request must
    # never wait on a scrape: these loops retry with 10-15s timeouts, and on
    # Render the /data copy of this file is seeded once with shutil.copy2
    # (mtime preserved, gap-fill only never overwrites), so mtime says "stale"
    # forever and every cold in-memory cache fell through to the network.
    # _force is how the background thread gets past this gate; Streamlit
    # ignores leading-underscore params when hashing the cache key.
    if not _force and path.exists():
        try:
            cached = _pkl_load(path)
            if cached:
                if not _dc_fresh(path, ttl=86400):
                    _refresh_in_background(str(path), lambda: fetch_bref_positions.__wrapped__(
                        espn_year, cache_v, True))
                return cached
        except Exception:
            pass
    _pos_map = {"G": "Guard", "F": "Forward", "C": "Center"}
    result: dict = {}
    try:
        for page in range(1, 15):
            url = f"https://www.espn.com/nba/salaries/_/year/{espn_year}/page/{page}"
            r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
            soup = BeautifulSoup(_html_text(r), "html.parser")
            tables = soup.find_all("table")
            if not tables:
                break
            df = pd.read_html(io.StringIO(str(tables[0])))[0]
            data = df[df[0] != "RK"]
            if data.empty:
                break
            data.columns = ["rank", "name_pos", "team", "salary"]
            for name_pos in data["name_pos"]:
                s = str(name_pos)
                if ", " not in s:
                    continue
                name, pos = s.rsplit(", ", 1)
                mapped = _pos_map.get(pos.strip().upper())
                if mapped:
                    result[normalize(name.strip())] = mapped
    except Exception as e:
        logger.warning("fetch_bref_positions(espn_year=%s) scrape failed: %s",
                       espn_year, e)
    # A failed or short scrape never replaces what the disk holds. It used to:
    # the background refresh saved its empty result over the file, and an
    # empty file reads as "no cache", so every later request scraped on the
    # request path (two tracked seasons were blanked this way by a local run
    # with the network off, 2026-12-11).
    try:
        prev = _pkl_load(path) if path.exists() else {}
    except Exception:
        prev = {}
    if result and len(result) >= 0.9 * len(prev or {}):
        _pkl_save(path, result)
        return result
    if prev:
        logger.warning("fetch_bref_positions(espn_year=%s): scrape gave %d of %d; "
                       "keeping the saved copy", espn_year, len(result), len(prev))
        return prev
    return result


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_injuries(cache_v: int = 1, _force: bool = False) -> dict:
    """Current injury designations, {ESPN spelling: {status, ret, comment}}.

    Keyed by the name ESPN prints, NOT by a normalized key, because the caller
    must resolve it through NameIndex: ESPN says "Jimmy Butler III" where the
    roster says "Jimmy Butler", and a bare normalize() key silently reports a
    player with a torn ACL as healthy. Same class of miss as the offseason
    movers that lost their scores.

    No team column is extracted on purpose. The page groups by team but the
    tables do not carry it, and the caller already knows every player's team
    from master_roster, so matching on name alone removes a whole parsing
    dependency on ESPN's layout.

    Serve-then-refresh on a 4h TTL, which is the right cadence for something
    that moves on game days without being minute-to-minute. A request path must
    never wait on this scrape; _force is how the background thread gets past
    the gate, and Streamlit ignores leading-underscore params when hashing.

    SANITY FLOOR: a league-wide page under 20 players is a failed or changed
    scrape, not a healthy league, so the stale copy is kept instead. Writing a
    partial result would be worse than serving an old one, which is the lesson
    from the empty-set caches that broke RFA classification page-wide."""
    path = _dc_path(f"injuries_v{cache_v}.pkl")
    if not _force and path.exists():
        try:
            cached = _pkl_load(path)
            if cached:
                if not _dc_fresh(path, ttl=14400):
                    _refresh_in_background(
                        str(path), lambda: fetch_injuries.__wrapped__(cache_v, True))
                return cached
        except Exception:
            pass
    result: dict = {}
    try:
        r = requests.get("https://www.espn.com/nba/injuries",
                         headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        soup = BeautifulSoup(_html_text(r), "html.parser")
        for tb in soup.find_all("table"):
            try:
                df = pd.read_html(io.StringIO(str(tb)))[0]
            except Exception:
                continue
            cols = {str(c).strip().upper(): c for c in df.columns}
            if "NAME" not in cols or "STATUS" not in cols:
                continue
            for _, row in df.iterrows():
                nm = str(row[cols["NAME"]]).strip()
                st_ = str(row[cols["STATUS"]]).strip()
                if not nm or nm.lower() == "nan" or not st_ or st_.lower() == "nan":
                    continue
                ret = ""
                if "EST. RETURN DATE" in cols:
                    ret = str(row[cols["EST. RETURN DATE"]]).strip()
                    if ret.lower() == "nan":
                        ret = ""
                cmt = ""
                if "COMMENT" in cols:
                    cmt = str(row[cols["COMMENT"]]).strip()
                    if cmt.lower() == "nan":
                        cmt = ""
                result[nm] = {"status": st_, "ret": ret, "comment": cmt[:300]}
    except Exception as e:                                    # noqa: BLE001
        logger.warning("fetch_injuries scrape failed: %s", e)
    if len(result) < 20:
        logger.warning("fetch_injuries got only %d players, keeping the stale copy",
                       len(result))
        if path.exists():
            try:
                return _pkl_load(path) or {}
            except Exception:
                pass
        return {}
    _pkl_save(path, result)
    return result


def injury_is_out(status: str) -> bool:
    """True only for a designation that takes a player OUT of the rotation.

    Day-to-day and game-time decisions deliberately do NOT count. On the
    morning of the 2026-27 opener ESPN had Stephen Curry day-to-day with an
    ankle and expected to play, so sorting every listed injury to the bottom of
    the depth chart would have put him below healthy bench players. Only a real
    absence changes the rotation."""
    s = (status or "").strip().lower()
    return s.startswith("out") or "season" in s


def alt_condition_holds(dep: str, is_out) -> bool:
    """Whether a position_overrides row's `alt_when_out` holds today.

    One name, or several joined by ";" that must ALL be listed OUT: "while
    Scottie and Kawhi are out move Quickley to SG/PG" (Barrett, 2026-12-21) is
    `Scottie Barnes; Kawhi Leonard`, and with only one of them out the row says
    nothing. A cell with no name in it never holds. `is_out(name) -> bool`
    answers from the injury feed."""
    names = [n.strip() for n in (dep or "").split(";") if n.strip()]
    return bool(names) and all(is_out(n) for n in names)


@st.cache_data(ttl=3600, show_spinner=False)
def position_overrides() -> dict:
    """{display spelling: position} from data/position_overrides.csv.

    THE hand-set position file, and it outranks every scraped position. The
    rows are EDITORIAL, a judgement about the role a player actually fills,
    which is why they live outside master_roster (whose `pos` a verification
    round re-scrapes) and why every surface that shows a position has to apply
    them. That had stopped being true: on 2026-11-13 the board and the Rosters
    depth chart applied this file and the Rankings, Free Agent Class and Team
    Analysis pages did not, so 39 of 45 overridden players read one position on
    the board and another on Rankings. Kevin Durant was PF/SF on one and SG/SF
    on the other; Jaren Jackson Jr. was PF/C against C/PF, which reverses which
    depth column he belongs in - the thing the file's own header says these
    rows exist to decide.

    A row carrying alt_pos + alt_when_out swaps only while the named player is
    listed OUT (or, for several names joined by ";", while ALL of them are:
    alt_condition_holds), resolved against the injury feed so it reverts by
    itself the day he is back. The feed is served from disk here, never scraped in a
    request, and is resolved through NameIndex because ESPN prints "Jimmy
    Butler III" where the roster says "Jimmy Butler".

    Returns a plain dict, keyed by the file's DISPLAY spelling, so the caller
    wraps it in NameIndex: st.cache_data pickles what it stores, and a dict is
    the shape every existing caller already built.
    """
    try:
        inj = NameIndex(fetch_injuries())
    except Exception:
        inj = NameIndex()
    out: dict = {}
    try:
        with open(Path(__file__).parent / "data" / "position_overrides.csv") as fh:
            for r in csv.DictReader(l for l in fh if l.strip()
                                    and not l.lstrip().startswith("#")):
                nm = (r.get("player") or "").strip()
                pos = (r.get("pos") or "").strip()
                if not nm or not pos:
                    continue
                alt = (r.get("alt_pos") or "").strip()
                dep = (r.get("alt_when_out") or "").strip()
                if alt and dep and alt_condition_holds(
                        dep, lambda n: bool((d := inj.get(n))
                                            and injury_is_out(d.get("status", "")))):
                    pos = alt
                out.setdefault(nm, pos)
    except Exception:
        pass
    return out


def position_override_index() -> "NameIndex":
    """position_overrides() behind the repo's name matcher, ready to .get()."""
    return NameIndex(position_overrides())


def depth_pins(rows, is_out) -> dict:
    """{team: NameIndex(player -> (rank, note))} from data/depth_order.csv rows.

    A row may name a teammate in `when_out` or `when_active`. It then applies
    only while he is (when_out) or is not (when_active) listed OUT, and while
    it applies it REPLACES the player's plain row; while it does not, the plain
    row (if any) stands. So "start Scotty Pippen Jr. when Ty Jerome is out"
    (Barrett, 2026-12-21) is a plain PG2 row and a when_out PG1 row: the
    column's pins are absolute slots, and with Jerome's PG1 pin set aside for
    the injury, a plain PG2 would have left Pippen second behind whoever
    scored best. A row naming BOTH conditions is ambiguous and skipped.

    `is_out(name) -> bool` must answer from the injury feed the column itself
    reads (pages/Rosters.py's iout), so a pin and the OUT partition can never
    disagree about who is in the rotation.
    """
    plain, cond = {}, {}
    for r in rows:
        tm = (r.get("team") or "").strip()
        nm = (r.get("player") or "").strip()
        try:
            rk = int((r.get("rank") or "").strip())
        except ValueError:
            continue
        if not (tm and nm):
            continue
        wo = (r.get("when_out") or "").strip()
        wa = (r.get("when_active") or "").strip()
        val = (rk, (r.get("note") or "").strip())
        if wo and wa:
            continue
        if wo or wa:
            if (is_out(wo) if wo else not is_out(wa)):
                cond[(tm, nm)] = val
            continue
        plain[(tm, nm)] = val
    out: dict = {}
    for (tm, nm), val in {**plain, **cond}.items():
        out.setdefault(tm, NameIndex()).add(nm, val)
    return out


_CURRENT_NAMES: tuple = ((None, None, None), None)


def current_name_index() -> "NameIndex":
    """NameIndex over the current board's spellings: cache/share_meta.json's
    "n" for every hub player, the population build_ranked_blended(SEASONS[0])
    scores (rebuilt nightly, step 5d). A page that never builds the board (the
    Trade Machine, Teams) can still print the board's spelling. Memoized on
    the file's mtime and size, published as one rebind (see
    team_suitors.roster_position_index for why)."""
    global _CURRENT_NAMES
    fp = Path(__file__).parent / "cache" / "share_meta.json"
    try:
        _st = fp.stat()
        stamp = (str(fp), _st.st_mtime_ns, _st.st_size)
    except OSError:
        stamp = (str(fp), None, None)
    memo = _CURRENT_NAMES
    if memo[0] == stamp and memo[1] is not None:
        return memo[1]
    idx = NameIndex()
    try:
        for rec in json.loads(fp.read_text(encoding="utf-8")).values():
            nm = rec.get("n") if isinstance(rec, dict) else None
            if nm:
                idx.add(nm, nm)
    except Exception:
        pass
    _CURRENT_NAMES = (stamp, idx)
    return idx


_CANON_MEMO: tuple = ((None, None, None), None)


def _name_canon_memo() -> dict:
    """_name_canon_map(), re-read only when data/name_canon.csv changes:
    display_name runs once per player a page emits."""
    global _CANON_MEMO
    fp = Path(__file__).resolve().parent / "data" / "name_canon.csv"
    try:
        _st = fp.stat()
        stamp = (str(fp), _st.st_mtime_ns, _st.st_size)
    except OSError:
        stamp = (str(fp), None, None)
    memo = _CANON_MEMO
    if memo[0] == stamp and memo[1] is not None:
        return memo[1]
    if hasattr(_name_canon_map, "cache_clear"):
        _name_canon_map.cache_clear()     # it is lru_cached: really re-read
    m = _name_canon_map()
    _CANON_MEMO = (stamp, m)
    return m


# Letters NFKD cannot take apart, as English text spells them in plain ASCII
# (Đurišić is "Djurisic"). templates/rosters.html's fold does the same.
_PLAIN_LETTERS = str.maketrans({"\u0110": "Dj", "\u0111": "dj", "\u0141": "L", "\u0142": "l",
                                "\u00d8": "O", "\u00f8": "o", "\u0131": "i", "\u00df": "ss",
                                "\u00c6": "Ae", "\u00e6": "ae"})


def plain_spelling(word: str) -> str:
    """`word` in plain ASCII letters, the way an English feed writes it."""
    w = str(word or "").translate(_PLAIN_LETTERS)
    return "".join(c for c in unicodedata.normalize("NFKD", w) if not unicodedata.combining(c))


def respell_own_name(text, shown_name, others=None) -> str:
    """`text` with the player's OWN name spelled as the site shows it.

    ESPN's injury comments write names in plain ASCII ("Porzingis announced on
    his social media" on Kristaps Porziņģis' card). This restores the accented
    words of `shown_name` (what display_name gives) wherever `text` has their
    plain form as a whole word, and changes nothing else: another player the
    comment mentions, and every other word, stay as the source wrote them.
    "Another player" means the word before and this one make the full name of
    someone else on data/master_roster.csv (`others`, normalized plain-letter
    full names, defaults to that file): "Brook Lopez" stays on Karim López's
    card, "If Lopez can't go" does not.
    """
    if not text:
        return text or ""
    out = str(text)
    words = str(shown_name or "").split()
    others = _other_full_names(shown_name) if others is None else others
    for w in words:
        plain = plain_spelling(w)
        if plain == w or len(plain) < 3:
            continue
        pieces, last = [], 0
        for m in re.finditer(r"\b" + re.escape(plain) + r"\b", out):
            # Another player's name when the word before it and this one make
            # a CURRENT player's full name that is not this player's: "Brook
            # Lopez" on Karim López's card, "N'Faly Dante" on Danté Exum's.
            # Any other capitalized word ("If Lopez can't go", "When Doncic
            # returns", "Tuesday Doncic") is just English and gets respelled.
            prev = re.search(r"(\S+) $", out[:m.start()])
            pair = f"{prev.group(1)} {plain}" if prev else ""
            other = bool(pair) and normalize(plain_spelling(pair)) in others
            pieces += [out[last:m.start()], m.group(0) if other else w]
            last = m.end()
        out = "".join(pieces) + out[last:]
    return out


def _other_full_names(shown_name) -> frozenset:
    """normalize()d plain-letter full names of every player on
    data/master_roster.csv except `shown_name`'s own."""
    own = normalize(plain_spelling(str(shown_name or "")))
    return frozenset(n for n in _roster_plain_names() if n != own)


_ROSTER_PLAIN_MEMO: tuple = (None, frozenset())
_ROSTER_FILE = Path(__file__).resolve().parent / "data" / "master_roster.csv"


def _roster_plain_names() -> frozenset:
    """The players on data/master_roster.csv, normalize()d in plain letters,
    with the display spellings the decisions give them. Read from the file
    itself and re-read whenever its stamp changes: master_roster_kinds() is
    cached for an hour, so a memo filled from it after an edit kept the old
    roster under the new stamp."""
    global _ROSTER_PLAIN_MEMO
    try:
        st_ = _ROSTER_FILE.stat()
        stamp = (str(_ROSTER_FILE), st_.st_mtime_ns, st_.st_size)
    except OSError:
        return frozenset()
    if _ROSTER_PLAIN_MEMO[0] == stamp:
        return _ROSTER_PLAIN_MEMO[1]
    names = set()
    try:
        with open(_ROSTER_FILE, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(l for l in fh if l.strip() and not l.lstrip().startswith("#")):
                n = (r.get("player") or "").strip()
                if n:
                    for v in (n, _name_canon_memo().get(n, n)):
                        names.add(normalize(plain_spelling(v)))
    except Exception:
        return frozenset()
    _ROSTER_PLAIN_MEMO = (stamp, frozenset(names))
    return _ROSTER_PLAIN_MEMO[1]


def display_name(name) -> str:
    """The spelling to SHOW for a current player, on every page.

    Barrett, 2026-12-10: "use accurate spelling for everything". Teams, the
    Trade Machine and Redraft printed data/master_roster.csv's spelling
    (Spotrac's: "Nikola Jokic", "C.J. McCollum", "Herb Jones") while Rankings,
    the homepage and the player pages printed the board's ("Nikola Jokić",
    "CJ McCollum", "Herbert Jones"): 39 players read two ways.

    In order:
      1. data/name_canon.csv, where every spelling DECISION is recorded (the
         accented form is canonical, Barrett 2026-10-22; the league's official
         form of a name; standard punctuation). It also holds the players only
         the roster file knows ("Tre Scott" is "Trevon Scott").
      2. The current board's spelling, through NameIndex (accents, dotted
         initials, suffixes, Nic/Nicolas), with step 1 applied to the hit: the
         same join that already attaches each roster card's score and value.
      3. The name as given.

    For CURRENT players only: step 2 matches a short first name to a longer
    one by design, which on a historical surface picks a namesake. Display
    only: every join keeps the spelling its file uses, so call this where a
    name is EMITTED, after the lookups. Also resolves a ?player= link made
    with another spelling (normalize(display_name(q))).
    """
    nm = str(name if name is not None else "").strip()
    if not nm:
        return nm
    canon = _name_canon_memo()
    if nm in canon:
        return canon[nm]
    hit = current_name_index().get(nm)
    if hit:
        return canon.get(hit, hit)
    return nm


def player_param_key(q, known_keys) -> str:
    """The normalize() key a ?player= link names.

    The name itself whenever it is ANY player the site knows (`known_keys`:
    normalize() of every name it can show, history included), so the 1990s
    Gary Payton a Career Twins list links to stays himself. display_name is
    only for a name the site knows no player by, such as a roster spelling
    from before 2026-12-11 ("C.J. McCollum") or a respelled one ("Terrence
    Shannon Jr"). In that order, because display_name's matcher ignores
    suffixes and stretches short first names: through it, "Gary Payton" is
    Gary Payton II and "Rob Williams" is Robert Williams III (review,
    2026-12-11, ten historical players).
    """
    k = normalize(str(q if q is not None else ""))
    return k if k in known_keys else normalize(display_name(q))


def display_position(name: str, fallback, index: "NameIndex | None" = None) -> str:
    """The position to SHOW for `name`: the hand-set file first, else fallback.

    ONE FUNCTION, so every surface resolves a position the same way. They did
    not. On 2026-11-13 the board and /Rosters applied position_overrides.csv
    while Rankings, Free Agent Class and Team Analysis did not, and 39 of 45
    overridden players read one position on the board and another on Rankings.
    On 2026-12-01 the Trade Machine was found taking its position from
    cache/team_pages.json alone -- an artifact that IS built with this file
    applied, but only once a night, so a change was instant on /Rosters and a
    day late there. Barrett, who had asked for this more than once: "everything
    should have the same source so that it's consistent across the entire site".

    `fallback` is whatever the caller already had: a roster row's scraped
    position, or a prebuilt artifact's. It is a DEFAULT and never a winner.
    The em dash and stray punctuation some feeds pad an empty cell with are
    stripped, because "—" is a sentinel elsewhere in this repo and must not
    reach a position chip.

    Returns the FULL "PG/SG" string. The caller splits for a column, since the
    first position is what decides one -- see data/position_overrides.csv.
    """
    idx = position_override_index() if index is None else index
    hit = idx.get(name)
    return str(hit or fallback or "").strip().strip("—- ").strip()


@st.cache_data(ttl=3600, show_spinner=False)
def team_corrections() -> dict:
    """{normalized name: NBA 3-letter code} from data/team_corrections.csv.

    THE hand-set team file, and the sibling of position_overrides(): both are
    EDITORIAL, both outrank what the feeds say, and both live outside
    master_roster so a verification round that re-scrapes cannot erase them.

    The file has existed, header-only, since 2026-06-17, and four offseason
    scripts already read it (build_fa_board, export_fa_spreadsheet,
    build_ensemble_pool, dump_current_teams). It was never wired to the board,
    which is why Kevin Porter Jr. read "MIL" on his own player page for three
    days after Orlando announced him.

    WHY THE BOARD NEEDS IT AT ALL. build_ranked_blended carries a player who
    has not played this season on the last season he did, and a whole row moves
    together. That row's Team is therefore the team he played for THEN. For
    almost everyone that is also where he is now; for a player who changed
    teams without yet appearing in a game it is simply wrong, and no feed can
    say otherwise, because the stats feed has no row for him to be fresh about.

    KEYED BY normalize(), NOT NameIndex, and that is load-bearing. NameIndex
    matches on surname first, so NameIndex({"Kevin Porter Jr.": "ORL"}) answers
    "ORL" for the 1970s Kevin Porter, who has nine seasons on disk from 1973-74
    CAP to 1982-83 WSB. normalize() keys "kevin porter jr." and "kevin porter"
    apart. The four existing readers all key by normalize() too, so this stays
    one vocabulary rather than two.

    Returns a plain dict: st.cache_data pickles what it stores.
    """
    out: dict = {}
    try:
        with open(Path(__file__).parent / "data" / "team_corrections.csv") as fh:
            for r in csv.DictReader(l for l in fh if l.strip()
                                    and not l.lstrip().startswith("#")):
                nm = (r.get("player") or "").strip()
                tm = (r.get("team") or "").strip().upper()
                if not nm or not tm:
                    continue
                out.setdefault(normalize(nm), BBREF_TO_NBA.get(tm, tm))
    except Exception:
        pass
    return out


def apply_team_corrections(df: "pd.DataFrame", season: str) -> "pd.DataFrame":
    """Rewrite Team from data/team_corrections.csv. CURRENT SEASON ONLY.

    The season gate is not decoration. build_raw is called once per season by
    build_all_seasons_combined, so an override applied without it would assert
    on /Legacy and /Search that a player spent his whole career on the team he
    signed with last week. A correction is a claim about NOW.

    Applied to the WHOLE current-season frame rather than only to carried rows,
    because the file's own header says it is for when BOTH the contract feed
    and the stats feed are wrong, and its four existing readers apply it that
    way. The cost of that choice is that a row does not expire by itself once
    the player debuts, so scripts/check_board_teams.py flags any override whose
    player now has a current-season stats row: at that point the feed has an
    opinion again and a human decides whether the row is still needed.
    """
    if (df is None or not len(df) or season != SEASONS[0]
            or "Team" not in df.columns or "Player" not in df.columns):
        return df
    corr = team_corrections()
    if not corr:
        return df
    hits = df["Player"].astype(str).map(normalize).map(corr)
    if not hits.notna().any():
        return df
    codes = set(df["Team"].dropna().astype(str))
    df = df.copy()
    df.loc[hits.notna(), "Team"] = [resolve_team_code(t, codes)
                                    for t in hits[hits.notna()]]
    return df


# A FINISHED season's teams, where the league feed gave a player the team he
# was on when it was downloaded rather than the last one he played for: 2024-25
# put Desmond Bane at Orlando from a June 2025 trade. Built and checked by
# scripts/check_season_teams.py from Basketball-Reference's per-game tables;
# keyed by PLAYER_ID, so a respelling cannot detach a row.
SEASON_TEAM_CORRECTIONS_FILE = Path(__file__).parent / "data" / "season_team_corrections.csv"


@lru_cache(maxsize=1)
def season_team_corrections() -> dict:
    """{(season, season_type): {PLAYER_ID: team}} from
    data/season_team_corrections.csv."""
    out: dict = {}
    try:
        with SEASON_TEAM_CORRECTIONS_FILE.open(newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                try:
                    pid = int(r["player_id"])
                except (KeyError, TypeError, ValueError):
                    continue
                team = str(r.get("team") or "").strip()
                if team:
                    out.setdefault((str(r["season"]).strip(), str(r["season_type"]).strip()),
                                   {})[pid] = team
    except Exception:
        return {}
    return out


def apply_season_team_corrections(stats: "pd.DataFrame", season: str,
                                  playoffs: bool = False) -> "pd.DataFrame":
    """A finished season's feed frame (TEAM_ABBREVIATION, PLAYER_ID) with each
    corrected player on the last team he played for. Never the season being
    scored or one still being played: there the feed's team is the right one,
    and data/team_corrections.csv covers what it misses. _build_raw_live runs
    it after the salaries and before the availability multiplier: a playoff
    run is credited by the team's round, while a salary gap is still looked
    for on the feed team's page first, as it always was."""
    if (stats is None or not len(stats) or season == SEASONS[0] or season_is_live(season)
            or "TEAM_ABBREVIATION" not in stats.columns or "PLAYER_ID" not in stats.columns):
        return stats
    corr = season_team_corrections().get((season, "Playoffs" if playoffs else "Regular Season"))
    if not corr:
        return stats
    ids = pd.to_numeric(stats["PLAYER_ID"], errors="coerce")
    hits = ids.map(lambda x: corr.get(int(x)) if x == x else None)
    mask = hits.notna()
    if not mask.any():
        return stats
    stats = stats.copy()
    stats.loc[mask, "TEAM_ABBREVIATION"] = hits[mask].values
    logger.info("season teams for %s%s: %d corrected from data/season_team_corrections.csv",
                season, " playoffs" if playoffs else "", int(mask.sum()))
    return stats


def position_layers(season: str, roster_first: bool = True):
    """(first_layer, roster_index) for `season`: the two CURRENT-ROSTER
    position layers, or empty ones for any other season. The first layer is
    current_position_index(): data/position_overrides.csv, then the roster
    file's own position where it names real spots (since 2026-12-10). That is
    a DISPLAY rule. A model input (scripts/build_static.py's suitor rosters)
    passes roster_first=False and gets the hand-set file alone, as before, so
    the model's positions stay the curated 2K / reviewed / manual ones.

    Both layers describe the roster as it is NOW. data/position_overrides.csv
    is an editorial judgement about the role a player fills this season, and
    two of its rows swap on tonight's injury feed; master_roster.csv is the
    2026-27 roster. Neither says anything about 1999-00.

    The gate exists because applying them to a historical board is not merely
    anachronistic, it names the WRONG PERSON. NameIndex is suffix-insensitive
    and matches a short given name to a longer one, by design, so a retired
    player resolves to his modern namesake's row: 1983-84 Rob Williams, a 6'1"
    point guard, took Robert Williams III's "C"; 1997-98 Jaren Jackson took his
    son's editorial "PF/C"; 2000-01 Gary Payton took Gary Payton II's "SF/SG".
    Every historical row either layer touched was a wrong-person match.

    So this is ONE gate in ONE place, and every surface that shows a position
    goes through it, rather than each page remembering to check its own season
    picker. Returning None for the roster index is what switches the layer off
    inside team_suitors.resolve_position; an empty NameIndex does the same for
    the overrides, since .get() then misses and the caller falls through.

    The curated 2K / reviewed / override trio is NOT gated here. It is applied
    to every season today, which has the same anachronism without the
    wrong-person failure (it is keyed by exact normalized name, so a suffix
    difference misses rather than mismatching). Changing that is a separate
    decision about historical boards, not part of this gate.
    """
    if season != SEASONS[0]:
        return NameIndex(), None
    import team_suitors as _ts          # lazy: team_suitors must stay importable
    first = current_position_index() if roster_first else position_override_index()
    return first, _ts.roster_position_index()


def current_position_index() -> "NameIndex":
    """The first layer of position_layers() for the current season: the
    hand-set data/position_overrides.csv, then the roster file's own position
    wherever it names real spots.

    Barrett, 2026-12-10, on Rankings, the homepage, Free Agent Class and Team
    Analysis reading positions differently from Teams and the Trade Machine
    (21 players): have them "read the roster file first", as those two do.
    They had the roster BELOW the curated 2K / reviewed / manual files and
    Basketball-Reference, so C.J. McCollum read SG/PG on Rankings and PG/SG on
    Teams, Rui Hachimura SF/PF against PF/SF. With this layer, every player the
    roster file gives a specific position reads exactly what /Rosters shows
    (display_position over the same raw string).

    A label naming only a GROUP ("G", "F"), or a blank, is left out, so those
    pages still resolve it to real spots through the curated files, Basketball-
    Reference and the roster layer's group widening, as before: their position
    filter matches on spots, and "G" would drop the player from every guard
    filter. That was the last difference from Teams, seven fringe players (Omier
    "F", four free agents at "G", Sochan and Brea blank), until 2026-12-11, when
    the roster file was given the positions their Wikipedia pages list; none is
    left, and a future bare "G" falls back the same way.
    The 2K / reviewed / manual files remain the model's positions
    (team_suitors), and the display answer for anyone the roster file does
    not list.
    """
    import team_suitors as _ts          # lazy: team_suitors must stay importable
    idx = NameIndex()
    for nm, pos in position_overrides().items():        # the hand-set file wins
        idx.add(nm, pos)
    for nm, pos in master_roster_pos_rows():
        shown = pos.strip().strip("—- ").strip()         # as display_position strips it
        if _ts._spot_parts(shown):                       # names real spots only
            idx.add(nm, shown)
    return idx


def fetch_player_positions_detailed(season: str, cache_v: int = 3,
                                    _force: bool = False) -> dict:
    """Returns {normalized_name: "PG"|"SG"|"SF"|"PF"|"C"} from BBRef
    per-game stats. Much better coverage than the ESPN-salary-page scrape
    in fetch_bref_positions, and gives 5-bucket positions instead of 3.

    For hyphenated positions like "PG-SG" we take the primary (first) listing.
    Disk-cached for 1 day per season.

    cache_v=3: switched from the short "Mozilla/5.0" UA to _BREF_UA (the
    same UA the other working BBRef scrapers use). Short UA was getting
    blocked, returning empty responses → 0 players in the lookup → every
    player falling through to the coarse Guard/Forward/Center labels.
    """
    year = season_to_espn_year(season)
    path = _dc_path(f"positions_detailed_{year}_v{cache_v}.pkl")
    # Serve what is on disk, refresh behind the visitor. See fetch_bref_positions
    # for why mtime cannot gate this in production.
    if not _force and path.exists():
        try:
            cached = _pkl_load(path)
            if cached:  # don't trust empty cache files
                if not _dc_fresh(path, ttl=86400):
                    # no @st.cache_data on this one, so call it directly:
                    # there is no __wrapped__ to reach past.
                    _refresh_in_background(
                        str(path),
                        lambda: fetch_player_positions_detailed(season, cache_v, True))
                return cached
        except Exception:
            pass

    result: dict = {}
    try:
        url = f"https://www.basketball-reference.com/leagues/NBA_{year}_per_game.html"
        time.sleep(0.6)  # be polite to BBRef
        r = requests.get(url, headers={"User-Agent": _BREF_UA}, timeout=15)
        if r.status_code == 429:
            time.sleep(15)
            r = requests.get(url, headers={"User-Agent": _BREF_UA}, timeout=15)
        soup = BeautifulSoup(_html_text(r), "html.parser")

        # Two layouts: BBRef sometimes serves the per-game table inline,
        # other times it wraps the table HTML inside a comment (anti-scraper
        # measure for current-season pages). Try inline first, then comments,
        # then any table with Player + Pos headers.
        table = soup.find("table", id="per_game_stats")

        if table is None:
            try:
                from bs4 import Comment
                for c in soup.find_all(string=lambda t: isinstance(t, Comment)):
                    txt = str(c)
                    if 'id="per_game_stats"' in txt or 'id="per_game"' in txt:
                        inner_soup = BeautifulSoup(txt, "html.parser")
                        candidate = (
                            inner_soup.find("table", id="per_game_stats")
                            or inner_soup.find("table", id="per_game")
                        )
                        if candidate is not None:
                            table = candidate
                            break
            except Exception:
                pass

        if table is None:
            # Last-ditch fallback: any table with Player + Pos column headers.
            for t in soup.find_all("table"):
                headers = [th.get_text(strip=True) for th in t.find_all("th")]
                if "Player" in headers and "Pos" in headers:
                    table = t
                    break

        if table is not None:
            df = pd.read_html(io.StringIO(str(table)))[0]
            # Repeated header rows show up periodically in BBRef tables.
            if "Player" in df.columns:
                df = df[df["Player"].astype(str) != "Player"]
            if "Pos" not in df.columns or "Player" not in df.columns:
                raise RuntimeError("Missing Player/Pos columns")
            df = df[df["Pos"].notna() & df["Player"].notna()]
            for _, row in df.iterrows():
                name = str(row["Player"]).strip().rstrip("*").strip()
                pos_raw = str(row["Pos"]).strip().upper()
                primary = pos_raw.split("-")[0].strip()
                if primary in {"PG", "SG", "SF", "PF", "C"}:
                    # Multi-team players appear once per stint plus a TOT row.
                    # First occurrence wins; later identical entries are no-ops.
                    result.setdefault(normalize(name), primary)
    except Exception as e:
        logger.warning("fetch_player_positions_detailed(season=%s) scrape "
                       "failed (will fall back to ESPN coarse positions): %s",
                       season, e)

    if result:
        _pkl_save(path, result)
    return result


def position_to_bucket(detailed_pos: str) -> str:
    """PG/SG → Guard, SF/PF → Forward, C → Center. Used to roll up
    5-bucket BBRef positions to the 3-bucket scheme the contract
    multipliers were fit against."""
    if detailed_pos in ("PG", "SG"):
        return "Guard"
    if detailed_pos in ("SF", "PF"):
        return "Forward"
    if detailed_pos == "C":
        return "Center"
    return "Unknown"


@st.cache_data(ttl=86400, show_spinner=False)
def fetch_rookie_scale_players(season: str, cache_v: int = 3) -> set:
    """Returns a set of normalized names for first-round picks currently
    inside their rookie scale contract (years 1-4 post-draft).

    For season "2025-26": the most recent draft was Summer 2025 (rookies).
    Year-4 players were drafted Summer 2022. Range: 2022-2025.

    cache_v=2: fixes a year-range bug in v1 that missed year-4 rookies
    (e.g. 2022 draftees in the 2025-26 season, Jalen Duren, Tari Eason).
    cache_v=3: excludes draft-window players whose rookie deal ENDED EARLY —
    a rookie contract can't run past draft_year+4, so a current deal ending
    beyond that horizon means a NEW contract (e.g. Jake LaRavia: 2022 pick,
    option declined, re-signed with LAL through 2026-27 — not rookie scale).
    """
    path = _dc_path(f"rookie_scale_{season.replace('-','_')}_v{cache_v}.pkl")
    stale: set | None = None
    if path.exists():
        try:
            stale = _pkl_load(path)
        except Exception:
            stale = None
    if stale and _dc_fresh(path, ttl=86400):
        return stale
    # Render cannot reach the stats site (_on_render), so the derive below only
    # waits out its 15 s timeout there, on the request thread when no set is on
    # disk: every season but the two whose v3 set is committed, so a Rankings
    # visitor picking 2024-25 waited for an empty set (second review,
    # 2026-12-24). Serve what is on disk, or the empty set the derive ends in.
    if _on_render():
        return stale or set()
    # Stale but present: serve it now, refresh behind. The derive makes a live
    # PlayerIndex request (up to 15s) and chains into the contract fetch, so it
    # has no business inside a page rerun when yesterday's set is on disk.
    if stale:
        _refresh_in_background(path.name,
                               lambda: _derive_rookie_scale_players(season, path, None))
        return stale
    return _derive_rookie_scale_players(season, path, stale)


def _derive_rookie_scale_players(season: str, path, stale: set | None) -> set:
    """The live derivation. Blocking; background-thread or first-run only."""
    try:
        end_year = int(season.split("-")[0]) + 1  # "2025-26" → 2026

        # Rookie scale spans years 1-4. For season ending in end_year,
        # year-4 players were drafted (end_year - 4), year-1 rookies drafted
        # (end_year - 1). Range: end_year-4 inclusive, end_year exclusive.
        rookie_draft_years = set(range(end_year - 4, end_year))

        idx = playerindex.PlayerIndex(season=season, timeout=15)
        df_idx = idx.get_data_frames()[0]

        draft_year_by: dict[str, int] = {}
        for _, row in df_idx.iterrows():
            try:
                draft_year  = int(row["DRAFT_YEAR"])
                draft_round = int(row["DRAFT_ROUND"])
            except (ValueError, TypeError):
                continue
            if draft_year in rookie_draft_years and draft_round == 1:
                full_name = f"{row['PLAYER_FIRST_NAME']} {row['PLAYER_LAST_NAME']}".strip()
                draft_year_by[normalize(full_name)] = draft_year

        # Contract-horizon filter: a rookie deal can't extend past draft_year+4, so a
        # current contract ending beyond that horizon means the player re-signed a NEW
        # deal (option declined then re-signed, or extended) and is NOT on rookie scale.
        contracts = fetch_contract_end_years()
        rookies: set = set()
        for nm, dy in draft_year_by.items():
            ci = contracts.get(nm)
            if ci and ci.get("end_season"):
                try:
                    end_year = int(str(ci["end_season"])[:4]) + 1   # "2026-27" -> 2027
                    if end_year > dy + 4:
                        continue                                    # new deal — not rookie scale
                except (ValueError, TypeError):
                    pass
            rookies.add(nm)
        # Sanity floor: 4 draft classes × 30 first-rounders ≈ 100+. A tiny result
        # means the API answered with partial data — treat it as a failure rather
        # than letting it poison the cache (an EMPTY set here made Wembanyama & co
        # show up as free agents and broke RFA classification page-wide).
        if len(rookies) < 50:
            raise ValueError(f"suspiciously small rookie-scale set ({len(rookies)})")
        _pkl_save(path, rookies)
        return rookies
    except Exception as e:
        if stale:
            logger.warning("rookie-scale refresh failed (%s) — serving stale pkl (%d players)", e, len(stale))
            return stale
        return set()


# Spotrac's per-team slugs. ONE copy, imported by scripts/build_next_contracts.py
# rather than pasted there, because a 30-entry map in two places is a map that
# drifts. Note la-clippers, which is not los-angeles-clippers; that typo cost a
# whole team on the first run of the next-contracts builder.
SPOTRAC_SLUG = {
    "ATL": "atlanta-hawks", "BOS": "boston-celtics", "BKN": "brooklyn-nets",
    "CHA": "charlotte-hornets", "CHI": "chicago-bulls", "CLE": "cleveland-cavaliers",
    "DAL": "dallas-mavericks", "DEN": "denver-nuggets", "DET": "detroit-pistons",
    "GSW": "golden-state-warriors", "HOU": "houston-rockets", "IND": "indiana-pacers",
    "LAC": "la-clippers", "LAL": "los-angeles-lakers", "MEM": "memphis-grizzlies",
    "MIA": "miami-heat", "MIL": "milwaukee-bucks", "MIN": "minnesota-timberwolves",
    "NOP": "new-orleans-pelicans", "NYK": "new-york-knicks", "OKC": "oklahoma-city-thunder",
    "ORL": "orlando-magic", "PHI": "philadelphia-76ers", "PHX": "phoenix-suns",
    "POR": "portland-trail-blazers", "SAC": "sacramento-kings", "SAS": "san-antonio-spurs",
    "TOR": "toronto-raptors", "UTA": "utah-jazz", "WAS": "washington-wizards",
}

# Spotrac glues the cap percentage onto the money with no separator
# ("$30,000,00018.2%"), so the comma grouping is the delimiter: take $ plus up
# to three digits plus as many ",ddd" groups as follow. Stripping a trailing
# percentage instead eats back into the salary, which turned Jokic into $0.1M
# on the first pass of the next-contracts builder.
_SPOTRAC_MONEY = re.compile(r"\$(\d{1,3}(?:,\d{3})*)")


def _last_known_salaries(season: str, playoffs: bool = False) -> dict:
    """{normalized name: salary} from the newest raw board already on disk.

    Salaries barely move in-season, so the last board we built is a better
    answer than nothing by a wide margin: _build_raw_live DROPS a player with
    no salary, which is how a dead source deletes a roster rather than
    degrading. Tried before any live second source so that an outage changes
    WHICH players are priced, never what the priced ones are worth. A basis
    swap in the middle of a season is a decision, not a fallback.
    """
    try:
        base = _raw_disk_path(season, playoffs).name.split(f"_{DATA_REV}")[0]
        for cand in sorted(CACHE_DIR.glob(base + "*.parquet"),
                           key=lambda f: f.stat().st_mtime, reverse=True):
            d = pd.read_parquet(cand)
            if "salary" not in d.columns or "Player" not in d.columns or len(d) < 50:
                continue
            out = {normalize(str(n)): float(v)
                   for n, v in zip(d["Player"], d["salary"])
                   if v is not None and v == v and float(v) > 0}
            if out:
                logger.info("salaries: %d carried from %s", len(out), cand.name)
                return out
    except Exception as e:
        logger.warning("last-known salaries unavailable: %s", type(e).__name__)
    return {}


def fetch_spotrac_salaries(season: str, cache_v: int = 1) -> dict:
    """{normalized name: salary} for `season`, from Spotrac's per-team pages.

    A SECOND current-season salary source, because ESPN is a single point of
    failure that has now taken the board down twice. On 2026-10-23 a short
    scrape deleted ten Washington players; on 2026-10-28 the endpoint began
    answering 202 with an empty body and deleted all twelve, and neither
    hoopshype (0 entries) nor SALARY_SUPPLEMENT (empty) could cover it. A real
    browser loads the same ESPN page fine, so the block is on this client's
    signature and retrying it harder would not have helped.

    Used only when the primary chain leaves rows unpriced, and cached on disk,
    because this is 30 requests and must never sit on a request path warm.
    Stale beats empty: a scrape that returns too little is discarded rather
    than cached, exactly like fetch_next_year_contracts.
    """
    label = season if "-" in season else None
    if label is None:
        return {}
    path = _dc_path(f"spotrac_salaries_{season.replace('-', '_')}_v{cache_v}.pkl")
    stale = None
    if path.exists():
        try:
            stale = _pkl_load(path)
        except Exception:
            stale = None
    if stale and _dc_fresh(path, ttl=86400):
        return stale

    out: dict = {}
    hdrs = {"User-Agent": _BREF_UA if "_BREF_UA" in globals() else
            ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
             "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9"}
    failed = []
    for abbr, slug in SPOTRAC_SLUG.items():
        try:
            r = requests.get(f"https://www.spotrac.com/nba/{slug}/yearly/",
                             headers=hdrs, timeout=25)
            r.raise_for_status()
            tables = pd.read_html(io.StringIO(_html_text(r)))
            seen_active = False
            for t in tables:
                cols = {str(c).strip(): c for c in t.columns}
                if label not in cols:
                    continue
                # The FIRST table with a season column is the active roster;
                # Dead Money and Cap Hold follow it and owe nobody anything.
                if seen_active:
                    break
                seen_active = True
                for _, row in t.iterrows():
                    disp = re.split(r"\s{2,}", str(row[t.columns[0]]).strip())[-1]
                    disp = " ".join(disp.split())
                    if not disp or disp.lower().startswith("incomplete roster"):
                        continue
                    cell = " ".join(str(row[cols[label]] or "").split())
                    up = cell.upper()
                    # "UFA / $31.5M" and "RFA / $15.1M" are CAP HOLDS, not pay.
                    if not cell or up.startswith("UFA") or up.startswith("RFA") \
                            or "two-way" in cell.lower():
                        continue
                    m = _SPOTRAC_MONEY.search(cell)
                    if m:
                        out.setdefault(normalize(disp),
                                       float(m.group(1).replace(",", "")))
            time.sleep(0.3)
        except Exception as e:
            failed.append(abbr)
            logger.warning("spotrac salaries: %s failed (%s)", abbr, type(e).__name__)

    # A partial scrape is how a roster disappears, which is the whole reason
    # this exists. Refuse it rather than cache it.
    if failed or len(out) < 300:
        logger.error("spotrac salaries: %d players, %d team page(s) failed %s "
                     "-- discarding, serving what was cached", len(out), len(failed), failed)
        return stale or {}
    _pkl_save(path, out)
    logger.info("spotrac salaries: %d players across %d teams", len(out), len(SPOTRAC_SLUG))
    return out


# ── Hand-verified contract rows, laid over Next $ ───────────────────────────
# The per-season markers of data/contract_years_<season>.csv in the four-type
# vocabulary Next $ speaks. ONE copy: scripts/build_next_contracts.py reads it
# as its TYPE_OF, so a marker cannot mean one thing to the builder and another
# to the request path. N is non-guaranteed money, M a MUTUAL option, and Q is
# undocumented in the CSV's legend (checked against Spotrac: ordinary salaries,
# McDaniels $28,006,898, Proctor $2,525,901). All three render as plain money,
# because the TO and PO chips would assert a mechanism the contract does not have.
CONTRACT_MARK_TYPE = {"G": "guaranteed", "N": "guaranteed", "M": "guaranteed",
                      "Q": "guaranteed", "T": "team_option", "P": "player_option"}

# Hand-verified contract rows that OUTRANK every scrape. A module global so a
# test can point it at a planted file; every production caller reads this one.
CONTRACT_OVERRIDES = Path(__file__).parent / "data" / "contract_years_overrides.csv"


@st.cache_data(ttl=3600, show_spinner=False)
def _contract_override_types(mark: str, path: str) -> dict:
    out: dict = {}
    try:
        with open(path, newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(l for l in fh if l.strip()
                                       and not l.lstrip().startswith("#")))
    except FileNotFoundError:
        return out
    except (OSError, UnicodeDecodeError, csv.Error) as e:
        # A hand-edited file on the REQUEST PATH: Rankings, Free Agent Class and
        # the homepage all read Next $ through here, at module level. One
        # non-UTF-8 byte (an Excel round-trip of the quoted `source` text) must
        # cost the override types, never the page. check_contract_years still
        # reports any type this leaves wrong.
        logger.warning("contract_years_overrides unreadable (%s: %s); "
                       "serving Next $ without its hand-verified types",
                       type(e).__name__, e)
        return out
    for r in rows:
        name = (r.get("player") or "").strip()
        flags = dict(q.split(":", 1) for q in (r.get("seasons") or "").split("|")
                     if ":" in q)
        t = CONTRACT_MARK_TYPE.get((flags.get(mark) or "").strip())
        if name and t:
            out[name] = t
    return out


def contract_override_types(mark, path=None) -> dict:
    """{player as data/contract_years_overrides.csv spells him: his type in the
    season `mark` names ("2027" is 2027-28)}, for every hand-verified row that
    states a flag for that season. A row with no flag for it (a team-only
    correction, a deal that ends sooner) or a two-way W says nothing here.

    WHY. That file OUTRANKS every scrape; its header says so and
    scripts/build_contract_years.py applies it, so the Trade Machine's chip was
    right. Next $ was not: its builder lets a source that carries an option type
    beat the CSV (the CSV is a snapshot that cannot see an option decided after
    it was compiled), and Basketball Reference DROPS option marks, right money
    with no PO/TO class on the cell. On 2026-12-03 four hand-verified 2027-28
    options read on Rankings as plain guaranteed money while the Trade Machine
    showed the option: Al Horford PO, Collin Sexton PO, Mo Bamba TO, Zach
    Collins TO.
    """
    return _contract_override_types(str(mark), str(path or CONTRACT_OVERRIDES))


def apply_contract_override_types(contracts: dict, mark, path=None) -> dict:
    """`contracts` (the Next $ dict) with every hand-verified type laid over it.

    THE ONE PLACE THIS RULE LIVES. scripts/build_next_contracts.py applies it
    when it builds, so the committed artifact is right; fetch_next_year_contracts
    applies it on every read, so a row added today is served on the next deploy
    rather than after the nightly has minted a new DATA_REV file (Render seeds a
    cache file once per filename, so re-committing the same revision never
    reaches the live site); scripts/check_contract_years.py compares what this
    returns, which is what production serves.

    Only a PRICED record moves (salary > 0, not an `rfa` cap hold): an override
    names the option on money that exists and has no figure of its own to
    invent one. Keys are matched with NameIndex against the override's spelling,
    the same matching build_contract_years uses for the same file, so a
    board-spelling alias ("bobby portis" and "bobby portis jr.") moves with its
    record. The input is never mutated, because the request path hands out a
    cached object; the SAME dict comes back when nothing changes.
    """
    # The CURRENT artifact only. An override row describes the deal a player is
    # on NOW, so laid over last season's artifact it pairs this deal's flag with
    # the old deal's figure: Al Horford's 2025-26 view held his old $5,969,250
    # player option, and the new deal's "2026:G" turned it into plain money.
    if str(mark) != str(season_to_espn_year(SEASONS[0])):
        return contracts
    ov = contract_override_types(mark, path)
    ends = _contract_override_ends(str(mark), str(path or CONTRACT_OVERRIDES))
    if (not ov and not ends) or not contracts:
        return contracts
    out = None
    # A hand-verified row whose deal ENDS before that season drops the record:
    # the source still prices the year it no longer has. A declined rookie
    # option keeps its salary on Basketball Reference (AJ Johnson's $5,493,394,
    # 2026-12-27), and retyping cannot help a row with no flag for the season.
    # Exact keys only, never NameIndex (this removes, it does not retype), and
    # every alias key sharing the record goes with it.
    if ends:
        gone = {id(contracts[k]) for k in ends if k in contracts}
        if gone:
            out = {k: v for k, v in contracts.items() if id(v) not in gone}
    if ov:
        idx = NameIndex(ov)
        for k, rec in list((out if out is not None else contracts).items()):
            t = idx.get(k)
            if (t is None or not isinstance(rec, dict)
                    or rec.get("type") in ("rfa", t)
                    or not (rec.get("salary") or 0) > 0):
                continue
            if out is None:
                out = dict(contracts)
            out[k] = {**rec, "type": t}
    return contracts if out is None else out


_OVERRIDE_ROWS: dict = {}


def _override_rows(path) -> list:
    """data/contract_years_overrides.csv's data rows, parsed once per (path,
    mtime, size): get_player_contract_info lays them over one player at a
    time, so an unmemoized read would open the file once per player on the
    free-agent pages. Raises what open() and csv raise; callers decide."""
    p = str(path)
    st_ = Path(p).stat()
    stamp = (st_.st_mtime_ns, st_.st_size)
    hit = _OVERRIDE_ROWS.get(p)
    if hit and hit[0] == stamp:
        return hit[1]
    with open(p, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(l for l in fh if l.strip()
                                   and not l.lstrip().startswith("#")))
    _OVERRIDE_ROWS[p] = (stamp, rows)
    return rows


def _contract_override_ends(mark: str, path: str) -> set:
    """normalize()d names of every current-season row in
    data/contract_years_overrides.csv whose deal ends BEFORE the season `mark`
    names ("2027" is 2027-28). Rows pin their season, as
    scripts/build_contract_years.py reads them, so a row written for an
    earlier season says nothing. Unreadable or malformed rows are skipped:
    this runs on the request path, under Next $."""
    out: set = set()
    try:
        start = int(SEASONS[0][:4])
        rows = _override_rows(path)
    except FileNotFoundError:
        return out
    except (OSError, UnicodeDecodeError, csv.Error, ValueError) as e:
        logger.warning("contract_years_overrides unreadable (%s: %s); no deal ends dropped",
                       type(e).__name__, e)
        return out
    for r in rows:
        try:
            first = int((r.get("seasons") or "").split("|")[0].split(":")[0])
            end = int((r.get("end_season") or "")[:4])
        except ValueError:
            continue
        name = (r.get("player") or "").strip()
        if name and first == start and end < int(mark):
            out.add(normalize(name))
    return out


def apply_contract_end_overrides(contract_end: dict, path=None) -> list:
    """Lay every hand-verified row of data/contract_years_overrides.csv over a
    contract-end map (fetch_contract_end_years' shape, the player hub's
    `contract_end`) IN PLACE, and return the keys it changed.

    That file outranks every scrape, and the contract file and Next $ already
    take it; the hub's contract-end map, scraped from the same Basketball
    Reference pages, never did. On 2026-12-27 it disagreed with 22 of 37 rows.
    It matters because cache/option_status_<year>.json is BUILT from this map and
    classify_fa_status reads that cache FIRST: six 2024 first-rounders whose
    2027-28 option was exercised in October still read as team-option holders,
    and AJ Johnson and Pacome Dadiet, whose options were DECLINED, could never
    reach the 2027 board as free agents.

    Keyed by normalize(), never NameIndex, which matches surname-first. A row
    whose seasons start before the season being scored is skipped, as
    scripts/build_contract_years.py skips it: override rows pin their season.
    """
    start = int(SEASONS[0][:4])
    changed = []
    # A hand-edited file read by a FATAL nightly step (build_player_hub, 5c):
    # one bad byte or row must cost that row, never the night (review,
    # 2026-12-27). Bad rows are skipped and named.
    try:
        rows = _override_rows(path or CONTRACT_OVERRIDES)
    except FileNotFoundError:
        return changed
    except (OSError, UnicodeDecodeError, csv.Error) as e:
        logger.warning("contract_years_overrides unreadable (%s: %s); contract_end left "
                       "as scraped", type(e).__name__, e)
        return changed
    for r in rows:
        name = (r.get("player") or "").strip()
        end = (r.get("end_season") or "").strip()
        seasons = [q.split(":", 1)[0] for q in (r.get("seasons") or "").split("|") if ":" in q]
        try:
            if not name or not end or not seasons or int(seasons[0]) != start:
                continue
            nxt = int(end[:4]) + 1
            years = int(r.get("years_left") or 0)
        except ValueError:
            logger.warning("contract_years_overrides: skipped a row that does not parse: %r",
                           {k: r.get(k) for k in ("player", "end_season", "seasons", "years_left")})
            continue
        rec = {"end_season": end,
               "last_year_type": (r.get("last_year_type") or "").strip(),
               "signing_season": f"{nxt}-{(nxt + 1) % 100:02d}",
               "years_remaining": years}
        key = normalize(name)
        old = contract_end.get(key) or {}
        # The row's team wins, as the rest of the row does, written in the map's
        # own dialect: the map speaks Basketball Reference's codes (BRK, CHO,
        # PHO), the overrides file ours, and a mixed map would read Brooklyn
        # as two teams.
        team = (r.get("team") or "").strip()
        rec["current_team"] = {"BKN": "BRK", "CHA": "CHO", "PHX": "PHO"}.get(team, team)
        if any(old.get(k) != v for k, v in rec.items()):
            contract_end[key] = {**old, **rec}
            changed.append(key)
    return changed


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_next_year_contracts(espn_year: int, cache_v: int = 7) -> dict:
    """
    Returns {normalized_name: {"salary": float, "type": str}} for next season.
    type is one of: "guaranteed", "team_option", "player_option", "rfa".

    Every reader of Next $ comes through here (Rankings, Free Agent Class, the
    hub panel, classify_fa_status), so this is where the hand-verified rows of
    data/contract_years_overrides.csv are laid over the artifact.
    """
    return apply_contract_override_types(
        _load_next_year_contracts(espn_year, cache_v), espn_year)


def _load_next_year_contracts(espn_year: int, cache_v: int = 7) -> dict:
    """The artifact as committed, or as last re-derived, before overrides."""
    # _rev_path, not _dc_path. Render's /data seeds a cache file only when its
    # FILENAME is missing, so this artifact -- which scripts/build_next_contracts.py
    # now rebuilds every night as step 3b of the nightly -- would have been
    # committed nightly and ignored by production forever under a fixed name:
    # the copy seeded after 2026-10-27 would win for the rest of the season.
    # _rev_path puts DATA_REV in the name and falls back to the un-revisioned
    # floor when the new one has not landed, so a failed seed degrades to
    # stale-but-present rather than to a column of dashes.
    path = _rev_path(f"next_contracts_{espn_year}_v{cache_v}.pkl")
    stale = None
    if path.exists():
        try:
            stale = _pkl_load(path)
        except Exception:
            stale = None
    if stale and _dc_fresh(path, ttl=86400):
        return stale
    # Stale but present: serve it now, refresh behind -- the derive hits ESPN
    # and Spotrac with 15s timeouts, request paths do not wait for that.
    if stale:
        # Pass the REAL stale dict, not None. The sanity gate below needs it for
        # the "stale had option flags and this scrape has none" test, and with
        # None that test silently cannot fire -- so a scrape that returned 400
        # guaranteed salaries and zero options would overwrite a good file. The
        # len < 200 floor happens to catch today's failure mode, but it would
        # not catch that one.
        _refresh_in_background(path.name,
                               lambda: _derive_next_year_contracts(espn_year, path, stale))
        return stale
    return _derive_next_year_contracts(espn_year, path, stale)


def _derive_next_year_contracts(espn_year: int, path, stale: dict | None) -> dict:
    """The live ESPN + Spotrac derivation. Blocking; background or first run."""
    next_year = espn_year + 1
    contracts: dict = {}
    _hdrs = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
    }

    try:
        sal_df = fetch_salaries(next_year)
        for _, row in sal_df.iterrows():
            contracts[normalize(row["name"])] = {"salary": row["salary"], "type": "guaranteed"}
    except Exception:
        pass

    try:
        r = requests.get(
            "https://www.spotrac.com/nba/free-agents/",
            headers=_hdrs, timeout=15,
        )
        if r.status_code == 200:
            soup = BeautifulSoup(_html_text(r), "html.parser")
            tables = soup.find_all("table")
            fa_table = tables[1] if len(tables) >= 2 else (tables[0] if tables else None)
            if fa_table is not None:
                tdf = pd.read_html(io.StringIO(str(fa_table)))[0]
                cols_lower = {str(c).lower().strip(): c for c in tdf.columns}
                name_col  = tdf.columns[0]
                type_col  = cols_lower.get("type")
                if type_col is not None:
                    for _, row in tdf.iterrows():
                        norm = normalize(str(row[name_col]))
                        t = str(row[type_col]).upper().strip()
                        if t.startswith("PLAYER"):
                            if norm in contracts:
                                contracts[norm]["type"] = "player_option"
                        elif t.startswith("CLUB") or t.startswith("TEAM"):
                            if norm in contracts:
                                contracts[norm]["type"] = "team_option"
                        elif t.startswith("RFA"):
                            contracts.setdefault(norm, {"salary": 0.0, "type": "rfa"})
    except Exception:
        pass

    # Sanity before caching: a failed ESPN scrape gives a near-empty dict, and a
    # failed Spotrac scrape strips EVERY option/RFA flag — both poisoned the cache
    # for a day and made the FA feed flap (options appearing/vanishing between
    # renders). A stale-but-complete dict always beats a fresh-but-partial one.
    has_flags = any(v.get("type") != "guaranteed" for v in contracts.values())
    stale_flags = any(v.get("type") != "guaranteed" for v in (stale or {}).values())
    if len(contracts) < 200 or (stale_flags and not has_flags):
        if stale:
            logger.warning("next-year contracts refresh looked partial (%d entries, flags=%s) — serving stale",
                           len(contracts), has_flags)
            return stale
        return contracts          # nothing better available; do NOT cache it
    _pkl_save(path, contracts)
    return contracts


@st.cache_data(ttl=3600, show_spinner="Fetching D-LEBRON defensive ratings...")
def fetch_dlebron_all() -> pd.DataFrame:
    """Fetches all D-LEBRON data in one call, every player, every season back to 2009-10."""
    path = _dc_path("dlebron_all.parquet")
    stale = None
    if path.exists():
        try:
            stale = pd.read_parquet(path)
        except Exception:
            stale = None
    if stale is not None and len(stale) and _dc_fresh(path, season=SEASONS[0]):
        return stale
    try:
        r = requests.post(
            "https://fanspo.com/bbi-role-explorer/api/lebron_dashboard_data",
            headers={
                "User-Agent": "Mozilla/5.0",
                "Referer": "https://www.bball-index.com/",
                "Content-Type": "application/json",
            },
            json={},
            timeout=15,
        )
        df = pd.DataFrame(r.json()["players"])
        df = df[["nba_id", "Season", "D-LEBRON"]].dropna()
        try:
            _atomic_to_parquet(df, path)
        except Exception:
            pass
        return df
    except Exception as e:
        if stale is not None and len(stale):
            logger.warning("D-LEBRON refresh failed (%s) — serving stale parquet", e)
            return stale
        return pd.DataFrame(columns=["nba_id", "Season", "D-LEBRON"])


def fetch_dlebron(season: str) -> dict:
    """Returns {player_id (int): d_lebron (float)} for a single season."""
    df = fetch_dlebron_all()
    if df.empty:
        return {}
    season_df = df[df["Season"] == season]
    return {int(row["nba_id"]): float(row["D-LEBRON"]) for _, row in season_df.iterrows()}


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_defense_blend(season: str) -> dict:
    """The precomputed defensive blend for a season with no published D-LEBRON.

    0.60 * z(DBPM) + 0.30 * z(BLK/36 + DREB/36) + 0.10 * z(the old on/off
    blend), shrunk by min/(min+150) and then stretched piecewise about zero
    onto [-4, +6] by scripts/build_defense_blend.py. base_score multiplies it
    by defense_weight(season), which is 1.75 for the live season.

    NOT on D-LEBRON's scale: the stretch pins the endpoints, so this season's
    values are wider than any finished season's real D-LEBRON. The artifact's
    _meta carries the warning and the D-LEBRON mean and sd it would otherwise
    have used.

    Built offline and committed because it needs the pbpstats lineup cache and
    the ESPN rebuilds, which cannot live on Render. It is therefore only as
    fresh as the last push, and COVERAGE IS PARTIAL: players below the
    possession floor are absent and keep the box proxy.
    """
    # The version climbs every time the VALUES change, because /data seeds a
    # repo cache only when the FILENAME is missing: v1 D-LEBRON-scaled,
    # v2 [-6, +6], v3 [-4, +6]. Re-committing under an old name would leave
    # production on the previous numbers with the code reading correctly.
    path = _dc_path(f"defense_blend_{season.replace('-', '_')}_v65.json")
    if not path.exists():
        return {}
    try:
        d = json.loads(path.read_text())
        return {str(k): float(v) for k, v in (d.get("values") or {}).items()}
    except Exception as e:
        logger.warning("defense blend unreadable (%s) -- falling back to the proxy", e)
        return {}


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_defense_blend_meta(season: str) -> dict:
    """The blend artifact's own _meta block: endpoints, coverage, provenance.

    Exists so user-facing copy can DERIVE what the metric is rather than
    restate it. The Rankings notice twice described a scale the code had
    already stopped using -- once saying "no on/off" after the blend went live,
    once saying "rescaled to D-LEBRON's own range" after it was stretched to
    [-6, +6]. Copy that reads the artifact cannot drift from it.
    """
    path = _dc_path(f"defense_blend_{season.replace('-', '_')}_v65.json")
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text()).get("_meta") or {}
    except Exception:
        return {}


# ── D-LEBRON proxy for pre-2009 seasons ────────────────────────────────────
# Real D-LEBRON (from BBall-Index) only goes back to 2009-10. For older
# eras, the defensive component of Barrett Score would otherwise be 0 —
# heavily penalizing defensive specialists (Olajuwon, Mutombo, Pippen,
# Bruce Bowen, etc.) in pre-2009 contract validation.
#
# Coefficients fit via OLS on the 2009-2025 sample (n=9,649 player-seasons
# with MPG ≥ 10). Inputs are per-game stats from fetch_league_stats.
#
# Final fit: R² = 0.594, MAE = 0.52 (D-LEBRON units).
#
# Tried adding per-minute stats, MPG, position dummies, and position
# interactions — all gave ≤+0.05pp R² improvement at the cost of model
# complexity. The simple per-game form is the right tradeoff.
#
# Limitations:
#   - Per-game box stats explain ~60% of D-LEBRON variance. Real D-LEBRON
#     uses play-by-play impact data the box score genuinely can't see
#     (on/off splits, matchup difficulty, lineup effects).
#   - For pre-1973 (no STL/BLK), this proxy degenerates further.
#
# Used by build_raw when fetch_dlebron returns 0 for a player.

# The defensive term's weight in base_score. It lived as a bare "* 2" in SEVEN
# places including twice inside the pace adjustment, which is how a single rule
# drifts: change six and the Score Breakdown stops reconciling with the score
# it breaks down.
# They diverge, which is why this is a function. LEGACY scores finished seasons
# off real D-LEBRON; LIVE scores the season in progress off the blend, and the
# blend is stretched to fixed endpoints, so the two are not the same quantity.
#
# Why LIVE is 1.75, restored 2026-11-01 along with the stretch:
#
#   The stretch pins the live blend at exactly [-4, +6], so the weight alone
#   fixes the defensive term's range in base_score. 1.75 gives -7.00 .. +10.50,
#   which is precisely what the board carried from 2026-10-25 until the
#   composite rebuild. 2.00 gives -8.00 .. +12.00, wider than the board has
#   ever run. Endpoints are what a stretch exists to pin, so endpoints decide.
#
#   Measured, not assumed, and the two criteria disagree: on SPREAD rather than
#   range, 2.00 is the closer match (term sd 2.99 against the pre-rebuild
#   3.06; 1.75 gives 2.62). They disagree because this composite's z is
#   left-skewed (-4.11 .. +3.14) where the old on/off blend's was near
#   symmetric, so the same stretch lands differently on it. See the cost noted
#   in scripts/build_defense_blend.py: the stretch now shifts the pool mean to
#   about +0.37, worth roughly +0.58 base score to every covered live player
#   against the pre-rebuild board. That is a CROSS-SEASON effect only -- it is
#   uniform within the live season, so it moves no rank on the live board, and
#   it lands entirely on the all-time pool, where it compounds the structural
#   advantage the stretch was already known to give current players.
#
#   What 2.00 was: set 2026-11-01 when the rebuild put the blend on D-LEBRON's
#   own narrower scale. The comment then claimed it "restored the swing"; it
#   did not (0.72x the pre-rebuild term sd, top end +6.90 against +10.50). Its
#   real motive was like-for-like comparability with finished seasons, which
#   the stretch gives up by design.
DEFENSE_WEIGHT_LIVE = 1.75    # the season being played, scored by the blend
DEFENSE_WEIGHT_LEGACY = 2.00  # every finished season, unchanged since v1


def defense_weight(season=None):
    """How heavily base_score counts the defensive term, by season.

    Season-aware rather than one constant because the weight changed for the
    LIVE season only. Flipping it globally restates every historical score,
    which needs FORMULA_VERSION bumped and all ~160 parquets rebuilt and
    committed -- and that rebuild currently yields EMPTY frames for 1996-97,
    1997-98 and 1998-99, reproducibly, so history stays on its v7 caches until
    that source problem is understood.

    A bare constant would also have applied 1.75 silently the first time any
    old season happened to rebuild, which is the sort of drift nobody notices
    until two pages disagree.
    """
    return (DEFENSE_WEIGHT_LIVE if season and str(season) == SEASONS[0]
            else DEFENSE_WEIGHT_LEGACY)

_DLEBRON_PROXY_COEFS = {
    "intercept": -1.355138,
    "STL":       +0.932316,
    "BLK":       +1.436954,
    "DREB":      +0.089358,
    "PF":        -0.164789,
}



# ── Build raw data ─────────────────────────────────────────────────────────────

# Bump this when the Barrett Score formula changes — old parquet caches with
# previous formula values are then ignored and rebuilt on demand.
#   v1: AST × 2, TS efficiency cap ±4 (original formula)
#   v2: AST × 1.5, TS efficiency cap ±6 (rebalanced 2026-04)
#   v3: Box Score Defense fallback for pre-2009 seasons (BLK*1.5 + STL*1.5
#       + DREB*0.15 - PF*0.4, centered on league avg, clipped to [-5, 6])
#   v4: Pre-1996 seasons keep all players (salary filled with 0 instead of
#       dropna), so MJ's pre-96 ranks are out of full league not just the
#       ~50 players with matched salary data.
#   v5: Availability multiplier rebalanced — floor dropped from 0.75 to 0.30,
#       drops the GP factor (only total_min/cap matters), so an 18-game
#       season multiplier goes from 0.80 → 0.62. Injured stars score lower.
#   v6: Pace adjustment is now CANONICAL — applied to barrett_score in
#       build_raw so every page (Rankings, Legacy, Trades, Search, all-time
#       lists) gets era-normalized scores by default. Old un-adjusted view
#       still available as `barrett_score_raw` for the Search toggle.
# Stays v7. The defensive blend changes scores ONLY where there is no published
# D-LEBRON *and* a blend file exists, which today is the live season alone --
# every historical season still takes the box proxy and its v7 cache is still
# correct. Bumping this invalidates all ~160 committed parquets back to 1973-74
# at once and ships none, which leaves production rebuilding every season from
# the network on a request path. That is what emptied the 2026-27 Rankings page
# at 14:29Z on 2026-10-25. Reseed the CURRENT season through DATA_REV instead.
# Stays v7. The 1.75 weight applies to the LIVE season only, so no historical
# score changes and no historical cache is stale. A v10 bump was built and
# abandoned: rebuilding all 54 seasons produced EMPTY frames for 1996-97,
# 1997-98 and 1998-99 on three consecutive attempts each, so the source for
# those years is broken NOW and the v7 caches predate it. Shipping v10 would
# have deleted three seasons from Legacy and the all-time pool.
FORMULA_VERSION = "v7"

# Separate version tag for playoff caches so playoff-formula tweaks invalidate
# only playoff parquets, leaving the regular-season caches valid.
#   p1: initial Stage 1 (team-max GP, min/total_min cap)
#   p2: league-max GP, min/total_min cap (depth-of-run signal)
#   p3: GP-only ratio (drops the min cap so playoff stars at 38-42 MPG
#       don't all max out the multiplier)
#   p4: round × engagement — uses BBRef's actual round outcomes (via
#       fetch_playoff_rounds) so Finals teams hit 1.00 regardless of GP,
#       and 4-game vs 7-game first-round series both count as 1 round.
PLAYOFF_VERSION = "p4"


# ── BOARD_REV — DATA_REV's equivalent for a FINISHED season's board ──────────
# Historical boards are immutable, so they carry no DATA_REV and keep one
# filename forever. That is right for the data and wrong for Render, because
# /data seeds a repo file only when its NAME is missing: whatever copy the disk
# saw first wins for good.
#
# Measured 2026-11-07. Production's 2025-26 board served 347 players where the
# repo's parquet has 379. It was not a stale commit -- no committed version has
# ever said 347; the versions say 365 (2026-06-04) then 379 (2026-06-14). It is
# a board RENDER BUILT ITSELF, early, while 2025-26 was still the live season
# and the repo had no copy to seed, with Render's thinner salary coverage baked
# in. Every re-commit since has been ignored, and nothing on the site could show
# it: a player the board cannot price is absent, not blank. It surfaced only
# because Splits View joined an artifact built HERE onto that board.
#
# Bump this and ship a `<name>_<BOARD_REV>.parquet` beside the plain file for
# any finished season whose live board is wrong. A season with no such copy
# falls back to the plain name, so this never orphans the ~100 historical
# parquets into a network rebuild.
#
# AT EVERY SEASON ROLLOVER: the season just finished stops using _rev_path and
# starts using the plain name, which is the exact moment this trap re-arms. Ship
# a BOARD_REV copy for it. See docs/season_rollover.md.
#
# b2, 2026-12-11: scripts/rebuild_history.py rebuilt every finished season from
# 1996-97 that had lost players for want of a salary (2,338 player-seasons;
# see keeps_unpriced_players) and ships them as b2. 2025-26's b1 copy is
# superseded by its b2; a season with no b2 reads its plain file, as before.
#
# b3, 2026-12-11: every playoff board, rebuilt with the round credit p4 always
# described (fetch_playoff_rounds had found no round since Basketball-Reference
# dropped the headings it read, so all of them ran the games-played fallback),
# and the regular boards whose feed named a team the player had not last played
# for (data/season_team_corrections.csv). Every other board is its b2, carried
# forward byte for byte (scripts/rebuild_history.carry_forward).
BOARD_REV = "b3"


def _raw_disk_path(season: str, playoffs: bool = False) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    if playoffs:
        name = (f"raw_{season.replace('-', '_')}_playoff_"
                f"{PLAYOFF_VERSION}_{FORMULA_VERSION}.parquet")
    else:
        name = f"raw_{season.replace('-', '_')}_{FORMULA_VERSION}.parquet"
    # Only the CURRENT season's data can change, and only it went stale on the
    # disk; the ~50 historical parquets are immutable and keep their names, so
    # a DATA_REV bump never orphans them into a network rebuild.
    if season == SEASONS[0]:
        return _rev_path(name)
    stem, _, ext = name.rpartition(".")
    revved = CACHE_DIR / f"{stem}_{BOARD_REV}.{ext}"
    return revved if revved.exists() else CACHE_DIR / name

def _raw_disk_fresh(season: str, playoffs: bool = False) -> bool:
    """True if the on-disk parquet exists AND is within its TTL.

    Used by **write-side** decisions: `build_raw` calls this to decide
    whether to load the cached parquet or rebuild from APIs. Returning
    False here triggers a network rebuild, which is expensive, so we
    only do it when the cache is genuinely stale.

    Use `_raw_disk_exists()` for view-time reads instead, those should
    serve cached data even when slightly stale (don't drop a season from
    a player's career arc just because the cache hasn't been touched in
    a few hours).
    """
    p = _raw_disk_path(season, playoffs)
    if not p.exists():
        return False
    # Historical seasons are IMMUTABLE — a finished season's stats never change, and
    # cache_v/FORMULA_VERSION filename bumps handle real invalidation. The old 30-day
    # TTL meant a long-lived /data disk "expired" all ~52 history parquets at once and
    # mass-refetched them (2026-07-02: the boot warm hit exactly that and deploys
    # ground for so long the old container never handed over). Current season:
    # hourly during the season, monthly in the offseason (stats are final in July).
    if season != SEASONS[0]:
        return True
    # season_is_live, not the calendar month. This was the second copy of the
    # month heuristic that _dc_fresh used to carry, and it fails the same way:
    # the month is only a proxy for "in season" while the season being SCORED
    # is also the one being PLAYED. Those diverged for the first time on
    # 2026-10-20, and between then and the rollover a FINISHED 2025-26 counted
    # as live and refetched hourly forever.
    ttl = 3600 if season_is_live(season) else 30 * 86_400
    return (time.time() - p.stat().st_mtime) < ttl


def _raw_disk_exists(season: str, playoffs: bool = False) -> bool:
    """True if the on-disk parquet exists, regardless of TTL.

    Use this in view-time read paths (player career arcs, position-peer
    distributions, etc.) where serving slightly-stale cache is better
    than silently dropping the season entirely. The freshness check is
    for write-side decisions about when to refresh, not read-side gating.
    """
    return _raw_disk_path(season, playoffs).exists()

# ── Stale-while-revalidate plumbing for the raw-frame disk cache ──────────────
# At most one background rebuild per (season, playoffs) so a burst of visitors
# hitting a stale cache kicks off a single refresh, not one rebuild per request.
_raw_refresh_inflight = set()
_raw_refresh_lock = threading.Lock()


def _record_refresh(season: str, playoffs: bool, outcome: str, rows: int,
                    secs: float, detail: str = "") -> None:
    """Append the result of a background rebuild to cache/refresh_log.json.

    Written because the refresh path had no evidence trail at all. When the
    live season froze, the only observable was that numbers stopped moving,
    which is indistinguishable from a quiet night in the NBA. Keeping the last
    few attempts on disk means the next person can ask "did it run, and what
    did it say" instead of guessing.

    Best-effort and never raises: a diagnostic that can break a refresh is
    worse than no diagnostic.
    """
    try:
        fp = CACHE_DIR / "refresh_log.json"
        try:
            hist = json.loads(fp.read_text())
            if not isinstance(hist, list):
                hist = []
        except Exception:
            hist = []
        hist.append({
            "at": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "season": season, "playoffs": bool(playoffs),
            "outcome": outcome, "rows": int(rows), "secs": secs,
            "detail": detail[:300],
        })
        fp.write_text(json.dumps(hist[-25:], indent=1))
    except Exception:
        pass


def _spawn_raw_refresh(season: str, playoffs: bool = False) -> None:
    """Rebuild a stale raw parquet in a background thread so the foreground
    request serves the cached copy without blocking on the ~20s rebuild."""
    key = (season, playoffs)
    with _raw_refresh_lock:
        if key in _raw_refresh_inflight:
            return
        _raw_refresh_inflight.add(key)

    def _job() -> None:
        outcome, rows, detail, refused = "failed", 0, "", ""
        t0 = time.time()
        try:
            # background=True: this hourly rebuild is the one build that reads
            # Basketball-Reference past its memo (_bref_stats_for_build)
            out = _build_raw_live(season, playoffs, background=True)
            rows = 0 if out is None else len(out)
            refused = "" if out is None else str(out.attrs.get("refused") or "")
        except Exception as e:                                       # noqa: BLE001
            detail = f"{type(e).__name__}: {e}"
            logger.warning("background raw refresh FAILED for %s", key, exc_info=True)
        else:
            if rows and refused:
                # The build was refused (_persist_raw_frame) and nothing on
                # disk changed, so the memos are left as they are. Logged as
                # such: until 2026-12-27 a refusal went down as "ok".
                outcome, detail = "refused", refused
            elif rows:
                outcome = "ok"
                # Make the fresh parquet visible now: the in-memory memos still
                # hold the stale frame for up to another hour. Clearing them
                # means the next request re-reads the disk (~0.1s), not the old
                # memo. Full clear (not per-args): callers reach these with
                # mixed call shapes, and a re-read per season is cheap.
                try:
                    build_raw.clear()
                    build_ranked_projected.clear()
                except Exception:
                    pass
            else:
                # An EMPTY rebuild is a failure, not a success. _build_raw_live
                # returns an empty frame and writes nothing whenever both stat
                # sources come back empty, and the old code treated that as a
                # win: it cleared the memos, the next request re-read the same
                # stale parquet, and the cycle repeated forever with the site
                # frozen and nothing in the logs. The live season sat two days
                # behind twice in October 2026 and each time it was "fixed" by
                # shipping a file, which is what kept this hidden.
                outcome = "empty"
                detail = "both stat sources returned nothing; nothing was written"
                logger.warning(
                    "background raw refresh for %s produced NO ROWS - the cached "
                    "parquet is unchanged and the site will keep serving stale "
                    "data until a source answers. Memos deliberately NOT cleared.",
                    key)
        finally:
            _record_refresh(season, playoffs, outcome, rows,
                            round(time.time() - t0, 1), detail)
            with _raw_refresh_lock:
                _raw_refresh_inflight.discard(key)

    try:
        threading.Thread(target=_job, daemon=True).start()
    except Exception as e:
        # Thread exhaustion: undo the claim so a later request can retry,
        # and let the caller serve the stale frame as usual.
        with _raw_refresh_lock:
            _raw_refresh_inflight.discard(key)
        logger.warning("could not start raw refresh thread for %s: %s", key, e)


@lru_cache(maxsize=1)
def _name_canon_map() -> dict:
    """variant spelling -> canonical spelling, from data/name_canon.csv.

    A player can arrive under two spellings because the source changes with
    the era: BBRef carries diacritics, the NBA Stats API spells the 1990s
    imports in plain ASCII. Legacy groups by the raw Player string, so an
    unresolved pair splits a career in half.
    """
    out: dict[str, str] = {}
    try:
        fp = Path(__file__).resolve().parent / "data" / "name_canon.csv"
        with open(fp, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(
                    l for l in fh if l.strip() and not l.lstrip().startswith("#")):
                v = (row.get("variant") or "").strip()
                c = (row.get("canonical") or "").strip()
                if v and c and v != c:
                    out[v] = c
    except Exception:                       # a missing map must never break a build
        return {}
    return out


def _apply_name_canon(df: "pd.DataFrame") -> "pd.DataFrame":
    """Fold variant spellings onto the canonical one, in place.

    Applied on the cache READ path as well as the live build, so a parquet
    written before a row existed is corrected on read and never has to be
    rewritten. Cheap enough to run every time: one dict lookup per row.
    """
    m = _name_canon_map()
    if not m:
        return df
    for col in ("Player", "PLAYER_NAME"):
        if col in df.columns:
            df[col] = df[col].astype(str).replace(m)
    return df


@st.cache_data(ttl=3600, show_spinner="Building rankings...")
def build_raw(season: str, playoffs: bool = False) -> pd.DataFrame:
    """Serve the raw Barrett-score frame, stale-while-revalidate.

    Inside the Streamlit server: a readable parquet is returned immediately;
    if it is past its TTL a single deduped background thread rebuilds it and
    then clears the in-memory memos, so the next request picks up the fresh
    file. In bare mode (seed_cache.py, scripts/build_*.py) a stale parquet
    rebuilds synchronously instead — publishing pipelines need fresh-or-block
    semantics, and daemon threads would be killed at script exit anyway.
    Only a missing or unreadable parquet rebuilds synchronously on the
    request path.
    """
    if _raw_disk_exists(season, playoffs):
        try:
            cached = pd.read_parquet(_raw_disk_path(season, playoffs))
            # Sanitize old caches that captured BBRef's Hall-of-Fame asterisk
            # in player names ("Michael Jordan*").
            if "Player" in cached.columns:
                cached["Player"] = cached["Player"].astype(str).str.rstrip("*").str.strip()
            # Fold variant spellings (Toni Kukoc -> Toni Kukoc with its accent)
            # on READ, so a parquet written before data/name_canon.csv gained a
            # row is corrected without being rebuilt.
            _apply_name_canon(cached)
            _repair_synthetic_ids(cached)
        except Exception as e:
            # Corrupted file — fall through to a live rebuild (which also
            # rewrites it). Spawning happens only after a successful read, so
            # a corrupt+stale file can't trigger two racing rebuilds.
            logger.warning("raw cache unreadable for %s (playoffs=%s), rebuilding: %s",
                           season, playoffs, e)
        else:
            if not _raw_disk_fresh(season, playoffs):
                from streamlit import runtime as _st_runtime
                if _st_runtime.exists():
                    _spawn_raw_refresh(season, playoffs)
                else:
                    return _build_raw_live(season, playoffs)
            return cached
    return _build_raw_live(season, playoffs)


# ── Provisional box scores ───────────────────────────────────────────────────
# A hand-entered stopgap for games that have been PLAYED but that neither
# source has published yet. On 2026-10-23 at 1am the Oct 22 games (CLE at PHI,
# DEN at OKC) were final on ESPN while stats.nba.com was throttling this host
# and Basketball-Reference still 404'd both box scores, so the site could not
# show them by any normal route. Barrett asked for them in by hand, explicitly
# as a temporary measure until the real feed confirms.
#
# It SUPERSEDES ITSELF. Each team carries the games it will have played once
# that box score counts (team_gp_after), and the whole team's provisional block
# is skipped the moment the authoritative source reports that many games or
# more. Nothing has to be remembered or cleaned up: the raw parquet rebuilds
# hourly while a season is live, so the first rebuild after BBRef publishes
# drops these rows on its own.
#
# It is deliberately NOT written into the BBRef cache. That file stays a pure
# record of what the source said, so "what did the feed actually have" is
# always answerable.
@lru_cache(maxsize=4)
def _provisional_rows(season: str) -> tuple:
    try:
        fp = Path(__file__).resolve().parent / "data" / "provisional_box_scores.csv"
        with open(fp, newline="", encoding="utf-8") as fh:
            rows = [r for r in csv.DictReader(
                l for l in fh if l.strip() and not l.lstrip().startswith("#"))
                if (r.get("season") or "").strip() == season]
        return tuple(rows)
    except Exception:
        return ()


# per-game columns combined when a provisional game is folded in
# REB belongs here even though OREB and DREB are already in it. The provisional
# file has always carried a `reb` column; leaving it out meant a merged player's
# OREB and DREB moved while his REB did not, so REB stopped equalling their sum
# for 213 of 413 players and the panel's RPG went stale for every one of them.
# Derived totals do not come along for free just because their parts do.
_PROV_COLS = (("MIN", "min"), ("PTS", "pts"), ("AST", "ast"), ("REB", "reb"),
              ("OREB", "oreb"), ("DREB", "dreb"), ("BLK", "blk"), ("STL", "stl"),
              ("TOV", "tov"), ("PF", "pf"), ("FGA", "fga"), ("FTA", "fta"))


def _provisional_blocks_in_feed(stats: "pd.DataFrame", by_team: dict) -> dict:
    """Which provisional blocks the stat feed has already published.

    `by_team` is {(team, game_date): rows}, as _merge_provisional_box_scores
    groups the file. Returns {(team, game_date): why} for every block the feed
    already counts. A block missing from the result is a game the feed has not
    published yet, and the merge folds it in. `why` is one of:
      "own"         the team's own count reaches the block's team_gp_after;
      "opponent"    the other team's count shows the same game;
      "later game"  a later game of the same team is published, and a team's
                    games reach the feed in the order they were played.

    A TEAM'S COUNT comes from feed_team_games: the frame's source's own
    figure for the team where the frame carries one (TEAM_GP: the stats
    site's team totals on the NBA feed, games started over five on
    Basketball-Reference), and otherwise the floor its players show.

    WHY THE OPPONENT AND THE LATER GAME (2026-12-22). Until the frames
    carried TEAM_GP, a team's count was read off its players alone: the most
    games any one of them had played. That equals the team's count only
    while somebody on the team has played every game. Cleveland, Indiana and
    Orlando had nobody who had, so each read one game short, its newest game
    looked unpublished, and the merge folded that game in a SECOND time. 32
    players came out a game over both the stat feed and Basketball-Reference
    (Mitchell 30 against 29, Siakam 29 against 28, Wesley 5 against 4), and
    the board before had done the same to 29. scripts/check_board_gp.py reads
    a team the same way and fails only a team ABOVE its schedule, so it
    passed. A game is one event with two teams in it: the opponent's count
    settles it, and once a game is settled, every earlier game of both teams
    is settled too.

    A TEAM WITH TEAM_GP IS DECIDED BY TEAM_GP: its own, or the other team's
    when that team has one too. The later-game rule, and an opponent without
    TEAM_GP, settle only a team without one, for which the other team's count
    is the best evidence there is. Let a floor overrule an exact count and a
    floor that reads high (below) would settle a game the source has not
    got. Two exact counts come from one snapshot of the source, so when the
    other team's shows the game, only ESPN's numbering of this side can be
    off, and the game is settled (review, 2026-12-23: the first version
    folded it in a second time). Against an opponent without TEAM_GP, an
    exact team still trusts ESPN's numbering of its own side. On 2026-12-22
    ESPN's numbers matched the lineup feed and Basketball-Reference for all
    30 teams.

    What still folds in a published game, where a frame has no TEAM_GP (an
    old cache, the NBA team totals left off, a team whose starts did not
    add up): a game between two teams whose floors BOTH read short, when no
    later game of either team is settled. Off players alone that was rare in
    December (3 teams of 30 lacked an every-game player on 2026-12-22) and
    common by spring (13 of 30 by the end of 2025-26, 22 of 30 in 2024-25).

    A COUNT THAT READS HIGH is the opposite failure: it settles the team's
    real, unpublished game, then the opponent's side of it, then earlier
    games through "later game". TEAM_GP cannot read high off a player. It
    can if the stats site served its totals newer than the player table
    (see _attach_team_gp): the team's unpublished game then settles by its
    own count, and nothing here can tell. Without TEAM_GP, a traded
    player's games for two teams no longer read high (Buddy Hield read 84
    for PHI in 2023-24; the floor leaves TEAM_COUNT 2+ out), but a player
    the NBA feed files under a team he has not played for yet still can, up
    to his old team's count, as before (Zeke Nnaji under LAC on 2026-12-22;
    see _team_gp_floor). Basketball-Reference files players by the teams
    they played for, so its frames do neither.

    A team_gp_after of 0 or blank (the fetcher writes 0 when ESPN gives no
    record) never settles the other team's block.

    Counts are read off the frame as the feed delivered it, before anything is
    folded in, because the question is what the FEED has.
    """
    codes = stats["TEAM_ABBREVIATION"].dropna().unique()
    counts = feed_team_games(stats)
    blocks: dict = {}
    for (team, gdate), grp in by_team.items():
        try:
            gp_after = int(float(grp[0].get("team_gp_after") or 0))
        except ValueError:
            continue
        blocks[(team, gdate)] = (gp_after, (grp[0].get("opponent") or "").strip())

    own: dict = {}
    exact: dict = {}
    for team in {t for t, _ in blocks}:
        n, x = counts.get(resolve_team_code(team, codes), (0, False))
        own[team], exact[team] = float(n), x
    known = dict(own)            # the most games the feed is known to hold, by team

    why: dict = {}
    changed = True
    while changed:
        changed = False
        for key, (gp_after, opp) in blocks.items():
            if key in why:
                continue
            team, gdate = key
            mirror = blocks.get((opp, gdate))
            if own[team] >= gp_after:
                reason = "own"
            elif exact[team]:
                # Its source's own count says not yet. Only the other team's
                # exact count, from the same snapshot, can say otherwise.
                if not (mirror is not None and mirror[1] == team and mirror[0] > 0
                        and exact.get(opp, False) and own.get(opp, 0.0) >= mirror[0]):
                    continue
                reason = "opponent"
            elif known[team] >= gp_after:
                reason = "later game"
            elif (mirror is not None and mirror[1] == team and mirror[0] > 0
                  and known.get(opp, 0.0) >= mirror[0]):
                reason = "opponent"
            else:
                continue
            why[key] = reason
            known[team] = max(known[team], float(gp_after))
            changed = True
    return why


def _merge_provisional_box_scores(stats: "pd.DataFrame", season: str) -> "pd.DataFrame":
    """Fold hand-entered games into a per-game stat frame, where the real feed
    has not caught up yet. Returns the frame unchanged when it has."""
    rows = _provisional_rows(season)
    if not rows or stats.empty or "TEAM_ABBREVIATION" not in stats.columns:
        return stats

    # Keyed by (team, GAME DATE), not team alone. Keying on team put every
    # date's rows in one list, took the supersede threshold from whichever row
    # happened to be first, and then applied them ALL or none: with blocks for
    # two dates a player gained a game twice and GP went 2 -> 4. It only ever
    # worked because the fetcher overwrote the file and the file only ever held
    # one date, so fixing that overwrite is what exposed this.
    by_team: dict = {}
    for r in rows:
        key = ((r.get("team") or "").strip(), (r.get("game_date") or "").strip())
        by_team.setdefault(key, []).append(r)

    def _pid(name):
        try:
            hit = nba_players_static.find_players_by_full_name(name)
            if hit:
                return int(hit[0]["id"])
        except Exception:
            pass
        # Deterministic, NOT hash(): Python salts string hashing per
        # process, so this drew a different id on every build. Harmless
        # for scoring, which never reads the id, but it churned the
        # parquet on every rebuild and made the id useless as a
        # cross-build key for exactly the players new enough to need one.
        return -(int(hashlib.md5(name.encode('utf-8')).hexdigest()[:12], 16)
                 % (10 ** 9))

    idx = {normalize(str(n)): i for i, n in stats["PLAYER_NAME"].items()}
    # Rows for players the stat feed has never heard of, keyed so a SECOND
    # block for the same player accumulates into the row the first one made.
    # Without this, idx never learns about what was just added, and a player
    # absent from the feed who appears on two dates got two rows of GP 1 rather
    # than one row of GP 2. Five players were doubled on 2026-10-29 (Bobby
    # Portis, Mo Bamba, Taurean Prince, Meleek Thomas, Terrence Shannon Jr.),
    # each with half his stats twice, and because duplicate names break
    # Series.map the Rankings page raised InvalidIndexError the moment the
    # minutes floor dropped far enough to show them.
    pending: dict = {}
    added = []
    # Settled once, against the feed as delivered, before anything is folded
    # in. See _provisional_blocks_in_feed for why a team's own count is not
    # enough on its own.
    in_feed = _provisional_blocks_in_feed(stats, by_team)
    # A team's games played after a game identify that game. Two blocks of one
    # team with the same count are one game filed under two dates, and must
    # fold in once. Until 2026-12-22 the threshold was re-read from the frame
    # after each block, which caught a repeat only when the team had an
    # every-game player who played in it.
    folded: set = set()
    # Oldest block first, so a team's blocks apply in the order they were played.
    for (team, gdate), grp in sorted(by_team.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        try:
            gp_after = int(float(grp[0].get("team_gp_after") or 0))
        except ValueError:
            continue
        block = (team, gdate)
        # The provisional file is written in BBRef codes; this frame may be in
        # either dialect. Resolve before looking up, or the three mismatched
        # teams silently double count. See resolve_team_code.
        team = resolve_team_code(team, stats["TEAM_ABBREVIATION"].dropna().unique())
        if block in in_feed:
            logger.info("provisional: %s %s superseded by the feed (%s count, game %s)",
                        team, gdate, in_feed[block], gp_after)
            continue                      # the real feed has this game already
        if (team, gp_after) in folded:
            logger.warning("provisional: %s %s repeats game %s of a block already "
                           "folded in; skipped", team, gdate, gp_after)
            continue
        folded.add((team, gp_after))
        for r in grp:
            name = (r.get("player") or "").strip()
            # player=TEAM is the published-totals checksum row that
            # check_provisional.py validates against. It is not a person.
            if not name or name.upper() == "TEAM":
                continue
            key = normalize(name)
            try:
                game = {dst: float(r.get(dst) or 0) for _, dst in _PROV_COLS}
            except ValueError:
                continue
            i = idx.get(key)
            if i is not None:
                old_gp = float(pd.to_numeric(stats.at[i, "GP"], errors="coerce") or 0)
                new_gp = old_gp + 1
                for col, dst in _PROV_COLS:
                    if col in stats.columns:
                        old = float(pd.to_numeric(stats.at[i, col], errors="coerce") or 0)
                        stats.at[i, col] = round((old * old_gp + game[dst]) / new_gp, 3)
                stats.at[i, "GP"] = new_gp
            elif key in pending:
                row = pending[key]
                old_gp = float(row["GP"])
                new_gp = old_gp + 1
                for col, dst in _PROV_COLS:
                    row[col] = round((float(row.get(col, 0.0)) * old_gp
                                      + game[dst]) / new_gp, 3)
                row["GP"] = new_gp
            else:
                row = {"PLAYER_ID": _pid(name), "PLAYER_NAME": name,
                       "TEAM_ABBREVIATION": team, "GP": 1.0}
                for col, dst in _PROV_COLS:
                    row[col] = round(game[dst], 3)
                pending[key] = row
                added.append(row)
    if added:
        stats = pd.concat([stats, pd.DataFrame(added)], ignore_index=True)
    # Duplicate names are not a cosmetic problem here: Rankings maps a
    # per-player Series onto the board, and pandas raises InvalidIndexError on
    # a non-unique index, so one doubled player takes the whole page down.
    _dups = stats["PLAYER_NAME"].astype(str).str.strip()
    _dups = sorted(_dups[_dups.duplicated()].unique())
    if _dups:
        logger.error("provisional: %d duplicated player name(s) after the merge: "
                     "%s -- the page that maps by name will raise on this",
                     len(_dups), _dups[:8])
    logger.info("provisional: merged %d team block(s), %d new player rows",
                len(by_team), len(added))
    return stats


def _fill_salaries_from_roster(stats: "pd.DataFrame", season: str) -> "pd.DataFrame":
    """Fill a BLANK salary from data/master_roster.csv. Never overwrites one.

    THE LAST SALARY SOURCE, and the only one that can carry an in-season
    signing the same day Barrett verifies it. Every feed ahead of it answers
    for the league as it stood when THAT feed was built, and a player none of
    them names is not shown roughly, he is deleted: the dropna a few lines
    below removes him, and the blended board then falls back to his row from
    last season, on last season's team, at last season's salary.

    That is not hypothetical. On 2026-11-28 the stats feed carried Gabe Vincent
    (SAC, 1 GP, 3.2 MPG), signed 2026-11-23; ESPN's salary feed did not have
    him, Spotrac answers 403 to this host, hoopshype is off limits by
    robots.txt, and the two-way scale does not reach a standard deal. He was
    dropped, the board published his 2025-26 ATL row at $11.5M instead, and
    data/team_corrections.csv had to carry a comment explaining why NOT to
    override a team that was only wrong because the row under it was gone.

    CURRENT SEASON ONLY. master_roster is a snapshot of today's rosters, so
    ungated this would pay every 2019-20 player this year's money, and
    build_all_seasons_combined walks every season through here.

    Fills blanks ONLY. That is the load-bearing half, because the figures are
    roster-grade and not payroll-grade: of the 424 board rows master_roster
    also names, 65 agree to the dollar, 401 agree within 1%, and 12 are over 5%
    out -- Kenrich Williams by 30%, Isaiah Hartenstein $23.15M against the
    board's $28.5M. Never touching a figure a salary feed gave is what keeps
    that acceptable: the worst this can do is price a player approximately
    instead of deleting him, and deleting him is what it replaces.
    """
    if (season != SEASONS[0] or stats is None or "salary" not in stats.columns
            or "PLAYER_NAME" not in stats.columns
            or not stats["salary"].isna().any()):
        return stats
    rows = roster_salaries()
    if not rows:
        return stats
    # NameIndex, not a bare dict, for the same reason the two sources above use
    # one: master_roster spells a player the way Barrett verified him and the
    # stat frame spells him the way the feed does.
    ni = NameIndex()
    for _n, _v in rows:                             # first spelling wins
        ni.add(_n, _v)
    missing = stats["salary"].isna()
    filled = stats.loc[missing, "PLAYER_NAME"].apply(lambda n: ni.get(str(n)))
    stats.loc[missing, "salary"] = pd.to_numeric(filled, errors="coerce")
    got = filled[filled.notna()]
    # Named, not counted. A roster-grade figure standing in for a salary feed
    # is exactly the kind of substitution that should never be invisible.
    if len(got):
        logger.info("salaries: master_roster priced %d of %d still missing, with "
                    "ROSTER-GRADE figures: %s", len(got), int(missing.sum()),
                    ", ".join(f"{stats.at[_i, 'PLAYER_NAME']} ${float(_v):,.0f}"
                              for _i, _v in got.items()))
    return stats


def keeps_unpriced_players(season: str) -> bool:
    """Whether `season`'s board keeps a player no salary source priced, at
    salary 0, meaning UNKNOWN, instead of dropping him.

    Every FINISHED season does. History is a record of who played: dropping
    the unpriced cut 2,338 player-seasons from 1996-97 to 2024-25, 760 of
    them over 500 minutes, among them Tim Duncan, Grant Hill and Chris
    Webber's 1999-00 and Amar'e Stoudemire's and Gilbert Arenas' 2003-04
    (found 2026-12-11). Seasons before 2000 always did, for want of a source.
    The LIVE season does not: its board is value against contract, and a
    player it cannot price is dropped rather than shown at $0; so is a
    finished season's unpriced row that build_ranked_blended would carry
    onto it.

    What keeps a 0 reading as unknown downstream: apply_projections leaves
    such a player off the salary ladder and his value_diff NaN, so sums,
    idxmin and "underpaid" counts skip him; salary_cell and money_cell print
    a dash for him; Team Analysis counts him in Players and Avg Score only.
    A new reader of a finished season's salary must do the same.
    """
    return season != SEASONS[0] or int(season.split("-")[0]) < 2000


def wants_bref_salaries(season: str, missing_share: float) -> bool:
    """Whether to fill salaries from Basketball-Reference's team pages: when
    most of a season is unpriced (ESPN does not cover it), and for any gap in
    a finished season. The live season leans on ESPN, the last board and
    Spotrac, and goes to Basketball-Reference only when they mostly failed."""
    return missing_share > 0.5 or (missing_share > 0 and season != SEASONS[0])


def salary_canon_keys() -> dict:
    """normalize(variant) -> normalize(canonical) for every data/name_canon.csv
    decision that is more than accents, so a salary source that spells a player
    one way prices the stats feed that spells him another. Both sides of a
    salary join go through it (salary_name_key).

    The decisions were applied only after pricing, so a restored season kept a
    player at "no salary" while the table on disk held his: the feed's Steven
    Smith against Basketball-Reference's and ESPN's Steve Smith, its "Clar."
    Weatherspoon against Clarence, its Nene against Nene Hilario (found
    2026-12-11; 34 player-seasons on the boards rebuilt that day)."""
    out: dict = {}
    for variant, canonical in _name_canon_map().items():
        nv, nc = normalize(variant), normalize(canonical)
        if nv != nc:
            out[nv] = nc
    return out


def salary_name_key(name, keys: dict | None = None) -> str:
    """The key a salary join matches `name` on: normalize(), then the
    spelling decision (salary_canon_keys, or the `keys` given)."""
    k = normalize(str(name))
    keys = salary_canon_keys() if keys is None else keys
    return keys.get(k, k)


# Team codes the NBA's feed and Basketball-Reference's salary pages spell
# differently for one franchise in one season, beyond BBREF_TO_NBA (which also
# folds rosters and must stay as it is): Washington was the Bullets, "WSB", on
# Basketball-Reference's pages through 1996-97, and is "WAS" in the feed.
_SALARY_TEAM_ALIASES = {"WAS": ("WSB",), "WSB": ("WAS",)}


def bref_salary_lookup(table: dict):
    """(name, team=None, sole=False, teams=None, bref_id=None) -> salary from a
    fetch_bref_salaries table, matching the way utils.name_keys does after the
    spelling decisions (salary_name_key): punctuation and Jr./Sr./II/III
    ignored, a first name never stretched (a prefix match inside one season's
    table could pay Chris Johnson Christian Johnson's salary). An exact
    spelling outranks a stripped one, so "Gary Trent" never reads "Gary Trent
    Jr."'s salary.

    `bref_id`, Basketball-Reference's id for the player (a box-score row from
    its tables carries one), outranks the name: the table's entry for that id
    holds HIS pages only (bref_salary_table), so a namesake can never price
    him. Those pages are read by the same three rules as a name's, and need
    no `sole`: 1991-92 Bob Thornton played for Utah, whose page does not list
    him, and Minnesota's, the one page that does, pays him $335,000 (rule 3).

    A name the table holds PER TEAM (two team pages, two salaries; see
    bref_salary_table) is priced, in order:
      1. through `team`, his team on the stats row, in either code dialect;
      2. when he is the only player of that name in the season (`sole`),
         through `teams`, the teams he played for (traded_stint_teams; a
         combined 2TM/TOT row names no team): the larger of those pages, his
         biggest contract that year;
      3. when every page gives the same figure.
    Otherwise unknown (None). Pages that disagree and are none of his teams'
    could be a namesake's who did not play: 1997-98's Clipper Charles Smith
    was on no page, and the larger figure was the Spur's $3,957,143. With
    two of that name on the floor only his own team's page can say, and two
    of the name on that one page (NaN) leave it unknown. A $0 on any page is
    no figure at all (a two-way listing)."""
    ck = salary_canon_keys()
    by_id = {str(k)[len(BREF_SALARY_ID_KEY):]: v for k, v in table.items()
             if str(k).startswith(BREF_SALARY_ID_KEY)}
    names = [(salary_name_key(nm, ck), sal) for nm, sal in table.items()
             if not str(nm).startswith(BREF_SALARY_ID_KEY)]
    keyed: dict = {}
    for base, sal in names:                       # exact spellings first
        keyed.setdefault(base, sal)
    for base, sal in names:
        for k in name_keys(base)[1:]:
            keyed.setdefault(k, sal)

    def codes(t, paid):
        t = str(t)
        return (t, resolve_team_code(t, paid.keys()), *_SALARY_TEAM_ALIASES.get(t, ()))

    def at(name, team=None, sole=False, teams=None, bref_id=None):
        own = by_id.get(str(bref_id)) if bref_id is not None and str(bref_id) else None
        if own is not None:
            # the rules below, with no `sole` to ask: these pages are his
            paid = {t: v for t, v in own.items() if v and v > 0}
            if not paid:
                return None
            if team and not is_combined_team_code(team):
                hit = next((paid[c] for c in codes(team, paid) if c in paid), None)
                if hit is not None:                # 1. his own team's page
                    return hit
            mine = {paid[c] for t in (teams or ()) for c in codes(t, paid) if c in paid}
            if mine:                               # 2. the teams he played for
                return max(mine)
            if len(set(paid.values())) == 1:       # 3. every page of his agrees
                return next(iter(paid.values()))
            return None
        sal = next((keyed[k] for k in name_keys(salary_name_key(name, ck)) if k in keyed), None)
        if not isinstance(sal, dict):
            # a bare number (a table saved before names kept their teams) is
            # nobody's in particular: only the sole player of the name gets it
            return sal if sal is not None and sal > 0 and sole else None
        # $0 entries carry no pay (tables saved before bref_salary_table
        # dropped them still hold some), and NaN is two of the name on one
        # page: what is left decides.
        paid = {t: v for t, v in sal.items() if v and v > 0}
        if not paid:
            return None
        if team:                                   # 1. his own team's page
            for code in codes(team, paid):
                if code in paid:
                    return paid[code]
            if any(c in sal and sal[c] != sal[c] for c in codes(team, sal)):
                return None                        # his page names two of him (NaN)
        if not sole:                               # two of that name on the floor
            return None
        mine = {paid[c] for t in (teams or ()) for c in codes(t, paid) if c in paid}
        if mine:                                   # 2. the teams he played for (a trade)
            return max(mine)
        if len(set(paid.values())) == 1:           # 3. every page agrees
            return next(iter(paid.values()))
        return None                                # pages that disagree, none of them his
    return at


@lru_cache(maxsize=64)
def traded_stint_teams(season: str) -> dict:
    """salary_name_key -> the team codes a traded player played for in
    `season`, from data/traded_stints.csv (Basketball-Reference, every
    season). Only players who played for two teams or more are in it."""
    out: dict = {}
    ck = salary_canon_keys()
    try:
        fp = Path(__file__).resolve().parent / "data" / "traded_stints.csv"
        with open(fp, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(l for l in fh if l.strip() and not l.lstrip().startswith("#")):
                if r.get("season") == season and r.get("team"):
                    out.setdefault(salary_name_key(r["player"], ck), set()).add(r["team"].strip())
    except Exception:
        return {}
    return {k: frozenset(v) for k, v in out.items()}


def _bref_stats_for_build(season: str, playoffs: bool = False,
                          background: bool = False) -> pd.DataFrame:
    """Basketball-Reference's table, for a raw build that falls back to it.

    A FINISHED season reads fetch_bref_player_stats as before: its table is
    final, and the 30-day memo may keep it. So does a build on a REQUEST path
    (`background` False: build_raw with no parquet, as for the live season's
    playoff board before April, or a script): it runs inside a visitor's
    request, where the memo's first read answers at once.

    The hourly rebuild (_spawn_raw_refresh, `background` True) reads a season
    IN PROGRESS past that memo, which would hand every rebuild in a process
    the process's FIRST read (review, 2026-12-23; Barrett: "fix all of those",
    2026-12-24). Render cannot reach stats.nba.com, so this table is the only
    source its hourly rebuild has.

    NO READ ON RENDER HAS LANDED A TABLE THIS SEASON (review, 2026-12-27).
    Its disk still holds the 68-row table seeded on opening night
    (2026-10-21), which any read of a whole table would have replaced: that
    table plus the provisional file reproduces, to the game, all 335 players
    of the board Render rebuilt by 2026-12-27. So on Render the hourly rebuild
    ends empty and the board moves only with a push; the board the 12-18 to
    12-20 gap froze was simply the last one pushed.

    The function under the memo keeps the table's own freshness: it asks
    Basketball-Reference only when the copy on disk is over an hour old
    (_dc_fresh), and writes what it gets. When that leaves this hour's table
    on disk, the season's memo entries are dropped under both call shapes the
    memo keys apart, (season,) and (season, playoffs=...), and the return
    refills the build's shape from disk. So the request paths that read the
    memo (Search's score breakdown, the career fallback) serve the frame the
    board was built from, and never fetch it themselves.

    A read that lands nothing never touches the memo and is never repeated in
    the same build (second review, 2026-12-24: an empty memo would fetch again,
    and sleep a second minute under a 429).

    A READ THAT LEAVES NO FRESH TABLE BUILDS NOTHING. It hands back its own
    rows when they are a whole table (over 50, the size the function itself
    keeps on disk), and otherwise an empty frame, which _build_raw_live answers
    by writing nothing: the board keeps its last build, as it did before
    2026-12-24. From 12-24 to 12-27 a failed read handed back the table on disk
    instead. On Render that is the opening-night table above (a deploy seeds a
    file only when its NAME is missing, so the table the nightly commits never
    replaces it), and an old table builds an old board: on 2026-12-27 the live
    board counted fewer games than the one the 12-24 push shipped, for 302 of
    its 335 players (_games_behind).
    """
    if not (background and season_is_live(season)):
        return fetch_bref_player_stats(season, playoffs=playoffs)
    raw = getattr(fetch_bref_player_stats, "__wrapped__", None)
    if raw is None:
        return fetch_bref_player_stats(season, playoffs=playoffs)
    try:
        got = raw(season, playoffs)
    except Exception as e:                                           # noqa: BLE001
        logger.warning("Basketball-Reference read for %s failed (%s: %s); no "
                       "rebuild this hour, the board keeps its last build",
                       season, type(e).__name__, e)
        return pd.DataFrame()
    if _dc_fresh(_bref_table_on_disk(season, playoffs), season=season):
        fetch_bref_player_stats.clear(season, playoffs=playoffs)
        if not playoffs:
            fetch_bref_player_stats.clear(season)
        return fetch_bref_player_stats(season, playoffs=playoffs)
    if isinstance(got, pd.DataFrame) and len(got) > 50:
        return got
    logger.warning("Basketball-Reference left no table for %s (%d rows); no "
                   "rebuild this hour, the board keeps its last build", season,
                   len(got) if isinstance(got, pd.DataFrame) else 0)
    return pd.DataFrame()


def _build_raw_live(season: str, playoffs: bool = False,
                    background: bool = False) -> pd.DataFrame:
    """Fetch from the APIs, compute the Barrett-score frame, and persist it to
    disk. The expensive path; build_raw only calls this on a true cache miss or
    from a background refresh. `background` is True only from that refresh
    (_spawn_raw_refresh), the one caller that reads Basketball-Reference past
    its memo (_bref_stats_for_build)."""
    season_type = "Playoffs" if playoffs else "Regular Season"

    # Fetch stats + salaries in parallel — saves ~5s on cold cache misses.
    # Salaries are always regular-season (one annual salary applies to the
    # whole year, including the postseason).
    with ThreadPoolExecutor(max_workers=2) as _pool:
        _stats_f = _pool.submit(fetch_league_stats, season, season_type)
        _sal_f   = _pool.submit(fetch_salaries, season_to_espn_year(season))
        stats    = _stats_f.result().copy()
        salaries = _sal_f.result()

    # Pre-1996 fallback: NBA Stats API returns empty for those years, so
    # scrape per-game stats from BBRef instead. This unlocks Magic, Bird,
    # prime Jordan, and full Kareem. Both regular season AND playoffs are
    # supported (different BBRef URLs). And the live season on Render, where
    # this table is the board's only source: the hourly rebuild reads it past
    # the memo (_bref_stats_for_build).
    if stats.empty:
        try:
            stats = _bref_stats_for_build(season, playoffs, background).copy()
        except Exception:
            stats = pd.DataFrame()
        if stats.empty:
            return pd.DataFrame()

    # Hand-entered games the feed has not published yet. Folded in BEFORE the
    # salary join so a player entering the pool this way is priced like any
    # other. Self-superseding; see _merge_provisional_box_scores.
    #
    # REGULAR SEASON ONLY. The file holds regular-season games (its fetcher
    # keeps regular_season_event games only) filed under the season's name,
    # with no column for the season type. A playoff frame's counts run to a
    # couple of dozen games against the file's 82, so nearly every block would
    # read as unpublished and the regular season would fold into the playoff
    # board, the first time a playoff build ran with this file in place
    # (April 2027). Found 2026-12-22, before it could happen.
    if not playoffs:
        stats = _merge_provisional_box_scores(stats, season)

    # Keyed through the spelling decisions on both sides (salary_name_key):
    # ESPN's "Steve Smith" and "Nene Hilario" are the feed's Steven Smith and
    # Nene.
    _skeys = salary_canon_keys()
    sal_lookup = ({salary_name_key(n, _skeys): s
                   for n, s in zip(salaries["name"], salaries["salary"])}
                  if not salaries.empty and "name" in salaries.columns else {})
    # ESPN's list has no team, so two players of one name in a FINISHED season
    # would both take whichever row came last (2007-08: both Marcus Williamses
    # at $50,254; 2013-14: both Tony Mitchells at $500,000). Leave them to
    # Basketball-Reference's per-team pages, which every gap in a finished
    # season reaches (wants_bref_salaries). The live season keeps ESPN for
    # them: its Basketball-Reference fallback is only for a collapse.
    _name_count = stats["PLAYER_NAME"].map(lambda n: salary_name_key(n, _skeys)).value_counts()
    stats["salary"] = stats["PLAYER_NAME"].apply(
        lambda n: sal_lookup.get(salary_name_key(n, _skeys))
        if season == SEASONS[0] or _name_count.get(salary_name_key(n, _skeys), 0) < 2 else None)

    supplement = SALARY_SUPPLEMENT.get(season, {})
    if supplement:
        missing_mask = stats["salary"].isna()
        stats.loc[missing_mask, "salary"] = stats.loc[missing_mask, "PLAYER_NAME"].apply(
            lambda n: supplement.get(normalize(n), float("nan"))
        )

    missing_mask = stats["salary"].isna()
    if missing_mask.any():
        hh_lookup = fetch_hoopshype_salaries(season)
        if hh_lookup:
            stats.loc[missing_mask, "salary"] = stats.loc[missing_mask, "PLAYER_NAME"].apply(
                lambda n: hh_lookup.get(normalize(n), float("nan"))
            )

    # Live season only, and only once the sources above have had their turn.
    # ESPN is a single point of failure that has taken the board down twice: a
    # short scrape on 2026-10-23 and a 202-with-empty-body on 2026-10-28, each
    # time deleting a whole roster because a player with no salary is dropped
    # rather than shown. Carry the last board's salaries first, so an outage
    # changes which players are priced and never what the priced ones are
    # worth, then let Spotrac price anyone genuinely new.
    if season == SEASONS[0] and stats["salary"].isna().any():
        for _src, _label in ((_last_known_salaries(season, playoffs), "last board"),
                             (fetch_spotrac_salaries(season), "spotrac")):
            if not _src:
                continue
            _missing = stats["salary"].isna()
            if not _missing.any():
                break
            # NameIndex, not a bare dict: these feeds spell "C.J. McCollum" and
            # "Nic Claxton" differently from the stat frame, and an exact-key
            # join left 17 players unpriced in testing, which is 17 players
            # deleted from the board.
            _ni = NameIndex(dict(_src))
            _filled = stats.loc[_missing, "PLAYER_NAME"].apply(
                lambda n: _ni.get(str(n)))
            stats.loc[_missing, "salary"] = pd.to_numeric(_filled, errors="coerce")
            logger.info("salaries: %s covered %d of %d missing",
                        _label, int(_filled.notna().sum()), int(_missing.sum()))

    # Basketball-Reference's team pages: for a season ESPN does not cover
    # (before 1999-2000), and for any gap at all in a FINISHED season, whose
    # salaries can no longer change (see wants_bref_salaries).
    if wants_bref_salaries(season, float(stats["salary"].isna().mean())):
        bref_lookup = fetch_bref_salaries(season)
        if bref_lookup:
            still_missing = stats["salary"].isna()
            _bref_at = bref_salary_lookup(bref_lookup)
            # With the team, and whether he is the only player of that name in
            # the season: a name two team pages price differently is a
            # namesake pair or a player who moved (bref_salary_lookup).
            _teams = (stats.loc[still_missing, "TEAM_ABBREVIATION"]
                      if "TEAM_ABBREVIATION" in stats.columns
                      else pd.Series(None, index=stats.index[still_missing]))
            _keys = stats["PLAYER_NAME"].map(lambda n: salary_name_key(n, _skeys))
            _count = _keys.value_counts()
            _stints = traded_stint_teams(season)
            # Basketball-Reference's own id for the player, on a row from its
            # tables (fetch_bref_player_stats): the table's entry for that id
            # is his pages alone, which is what prices one of two namesakes.
            _bids = (stats.loc[still_missing, "BREF_ID"] if "BREF_ID" in stats.columns
                     else pd.Series(None, index=stats.index[still_missing], dtype=object))
            stats.loc[still_missing, "salary"] = pd.to_numeric(pd.Series(
                [_bref_at(n, t, sole=_count.get(k, 0) == 1, teams=_stints.get(k),
                          bref_id=(b if isinstance(b, str) and b else None))
                 for n, t, k, b in zip(stats.loc[still_missing, "PLAYER_NAME"], _teams,
                                       _keys[still_missing], _bids)],
                index=stats.index[still_missing], dtype=object), errors="coerce")

    # Hand-entered estimates last among the figures, and only for a player
    # alone under his name: they fill a gap and never overrule what a source
    # records (HISTORICAL_SALARY_ESTIMATES).
    _est = HISTORICAL_SALARY_ESTIMATES.get(season, {})
    if _est:
        stats["salary_estimate"] = False
    if _est and stats["salary"].isna().any():
        _ekeys = stats["PLAYER_NAME"].map(normalize)
        _ecount = _ekeys.value_counts()
        _missing = stats["salary"].isna() & _ekeys.map(lambda k: _ecount.get(k, 0) == 1)
        stats.loc[_missing, "salary"] = pd.to_numeric(
            _ekeys[_missing].map(lambda k: _est.get(k, float("nan"))), errors="coerce")
        # which rows the estimates priced, for salary_coverage_note: a value
        # equal to an estimate can be a recorded one (1989-90 Michael Jordan's
        # $2.5M is on Chicago's page and in the estimates alike)
        stats.loc[_missing, "salary_estimate"] = stats.loc[_missing, "salary"].notna()

    # Seasons with no reliable salary source keep every player with valid stats
    # and fill the missing salary with 0, already documented as "salary
    # unavailable" in the UI. Dropping salary-less rows there would leave ~50
    # players and bogus "1/50" ranks for legends like MJ. Since 2026-12-11 every
    # FINISHED season does the same (keeps_unpriced_players); only the live
    # board drops a player it cannot price.
    #
    # The cutoff was 1996 while the reason given for it, ESPN's coverage
    # starting around 2000, extends to 1999-2000. That three-season gap was not
    # theoretical: 1996-97, 1997-98 and 1998-99 have ESPN missing by era,
    # HoopsHype answering 402, and BBRef team pages as the ONLY source. When
    # that scrape came back empty on 2026-10-25, every row lost its salary and
    # dropna deleted the entire season: 0, 1 and 1 rows against 390, 401 and
    # 229 in the caches built in July. The rebuild then cached the wreckage.
    # Two-way deals, last: every source above gets first refusal, so a player
    # whose two-way was converted to a standard contract keeps the real figure
    # the feed gave him. Only a player master_roster still calls two_way, and
    # whom nothing else priced, is filled from the scale. See TWO_WAY_SALARY.
    _tw_scale = TWO_WAY_SALARY.get(season)
    if _tw_scale and stats["salary"].isna().any():
        _tw_ni = NameIndex({_n: _tw_scale for _n in two_way_players()})
        _missing = stats["salary"].isna()
        _filled = stats.loc[_missing, "PLAYER_NAME"].apply(lambda n: _tw_ni.get(str(n)))
        stats.loc[_missing, "salary"] = pd.to_numeric(_filled, errors="coerce")
        logger.info("salaries: two-way scale covered %d of %d missing",
                    int(_filled.notna().sum()), int(_missing.sum()))

    # master_roster LAST. See _fill_salaries_from_roster.
    stats = _fill_salaries_from_roster(stats, season)

    # numeric before the fill: the joins above leave an object column, and
    # filling one is a dtype pandas has said it will stop inferring
    stats["salary"] = pd.to_numeric(stats["salary"], errors="coerce")
    if keeps_unpriced_players(season):
        stats["salary"] = stats["salary"].fillna(0)
    else:
        # a $0 from any source is no price either: the live board shows only
        # what it can price (and apply_rankings gives a $0 row a NaN rank)
        stats = stats[pd.to_numeric(stats["salary"], errors="coerce").fillna(0) > 0]

    # D-LEBRON: only available for regular-season. For playoffs we always
    # fall through to the box-score defense estimate (same formula already
    # used for pre-2009-10 seasons).
    if playoffs:
        dlebron = {}
        stats["d_lebron"] = 0.0
    else:
        dlebron = fetch_dlebron(season)
        stats["d_lebron"] = stats["PLAYER_ID"].map(dlebron).fillna(0)

    # A finished season's player on the last team he played for, where the
    # feed was downloaded after he moved (scripts/check_season_teams.py). AFTER
    # the salaries, on purpose: a gap is priced from the feed team's page first,
    # as it always was, and only the label and the playoff credit below take
    # the team he played for. Ahead of them, Okaro White's 2017-18 (Miami, where
    # its salary page does not list him) lost his figure, and Ray McCallum's
    # 2015-16 traded the Spurs' $947,276 for a Memphis 10-day's $111,444.
    stats = apply_season_team_corrections(stats, season, playoffs)

    # ── D-LEBRON proxy fallback ──────────────────────────────────────────────
    # When fetch_dlebron returns no data (pre-2009-10 or playoffs), fall back
    # to the box-score-fit proxy. Replaces the earlier hand-tuned composite
    # (BLK*1.5 + STL*1.5 + DREB*0.15 - PF*0.4) with regression coefficients
    # fit on the 2009-2025 sample. R² = 0.594, MAE = 0.52 (D-LEBRON units).
    # See _DLEBRON_PROXY_COEFS above.
    if not dlebron:
        _proxy = (
            _DLEBRON_PROXY_COEFS["intercept"]
            + _DLEBRON_PROXY_COEFS["STL"]  * stats["STL"]
            + _DLEBRON_PROXY_COEFS["BLK"]  * stats["BLK"]
            + _DLEBRON_PROXY_COEFS["DREB"] * stats["DREB"]
            + _DLEBRON_PROXY_COEFS["PF"]   * stats["PF"]
        ).clip(-5, 6)
        # The on/off blend where we have it, the box proxy for everyone else.
        # Joined through NameIndex, not a bare normalize(): the blend's names
        # come from pbpstats and the stat frame's from BBRef, and the two
        # disagree on suffixes, transliterations and nicknames. A bare key
        # silently drops those players onto the proxy instead.
        _blend = fetch_defense_blend(season)
        if _blend:
            _ni = NameIndex(_blend)
            _v = stats["PLAYER_NAME"].map(lambda n: _ni.get(str(n)))
            _hit = _v.notna()
            stats["d_lebron"] = np.where(_hit, pd.to_numeric(_v, errors="coerce"), _proxy)
            logger.info("defense: blend on %d of %d players, box proxy on %d",
                        int(_hit.sum()), len(stats), int((~_hit).sum()))
        elif season == SEASONS[0]:
            # ABSENCE MUST SHOW. For a pre-2009 season the proxy IS the answer,
            # but for the season being scored a missing blend means the whole
            # league just silently changed defensive metric. That happened on
            # 2026-10-25: the board was rebuilt BEFORE build_defense_blend
            # wrote the new version, fetch_defense_blend returned {}, and the
            # live site scored 362 players off the box proxy -- 63 of them
            # moved by more than 2 points, Kris Dunn by -4.5 -- with nothing
            # anywhere saying so. An artifact this load-bearing cannot go
            # missing quietly.
            logger.warning(
                "DEFENSE: no blend artifact for %s -- the ENTIRE board is falling "
                "back to the box proxy. Build it (scripts/build_defense_blend.py) "
                "BEFORE rebuilding the board, or bump DATA_REV and rebuild once it "
                "exists. See scripts/refresh_live_season.py, which orders this.",
                season)
            stats["d_lebron"] = _proxy
        else:
            stats["d_lebron"] = _proxy

    stats["ts_pct"] = stats["PTS"] / (2 * (stats["FGA"] + 0.44 * stats["FTA"])).replace(0, float("nan"))
    league_avg_ts = (stats["ts_pct"] * stats["GP"]).sum() / stats["GP"].sum()
    K_EFF = 0.15
    MIN_FGA = 2.0

    # ── Vectorised efficiency adjustment ──────────────────────────────────────
    # Previously per-row apply (lambda row -> python conditional). Same logic
    # expressed as column arithmetic + np.where is ~50× faster on hundreds
    # of rows because pandas/numpy never drops into Python for the iteration.
    _eff = K_EFF * (stats["ts_pct"] - league_avg_ts) * 100
    _eff = _eff.clip(-6, 6)
    _eligible = (stats["FGA"] >= MIN_FGA) & stats["ts_pct"].notna()
    stats["efficiency_adj"] = _eff.where(_eligible, 0.0).astype(float)

    stats["total_min"] = (stats["MIN"] * stats["GP"]).round(0).astype(int)

    # ── Vectorised base_score ─────────────────────────────────────────────────
    # Was: stats.apply(base_score, axis=1) → per-row Python loop. The function
    # is just column arithmetic so column ops are equivalent.
    _d_lebron = stats["d_lebron"] if "d_lebron" in stats.columns else 0
    stats["base_score"] = (
        stats["PTS"]
        + stats["AST"] * 1.5
        + stats["OREB"] / 2
        + stats["DREB"] / 3
        + stats["BLK"] / 2
        + stats["STL"] / 1.5
        - stats["TOV"] / 1.5
        - stats["PF"] / 3
        + _d_lebron * defense_weight(season)
        + stats["efficiency_adj"] * 2
    )

    season_games = int(stats["GP"].max())
    if playoffs:
        # Playoff availability — round × engagement.
        #   round_credit = team's deepest round / 4   (R1=0.25, F=1.00)
        #   gp_factor    = player's GP / team's max GP (their share of the run)
        #   mult         = 0.30 + 0.70 × √(round_credit × gp_factor)
        # So Finals teams' iron-men land at 1.00, conf finals exits ~0.91,
        # conf semis ~0.78, R1 exits ~0.65 (regardless of whether the series
        # was a 4-game sweep or a 7-game battle). A player who missed games
        # within their team's run gets a proportional haircut on top.
        # Falls back to GP-only formula if BBRef rounds data is missing.
        rounds_lookup = playoff_rounds_by_team(season, stats["TEAM_ABBREVIATION"].dropna().unique())
        team_max_gp = stats.groupby("TEAM_ABBREVIATION")["GP"].max()
        if rounds_lookup:
            _no_round = sorted(set(stats["TEAM_ABBREVIATION"].astype(str)) - set(rounds_lookup))
            if _no_round:
                logger.warning("playoff rounds for %s: no round for %s; counted as "
                               "first-round exits", season, _no_round)
            stats["_team_rounds"] = (
                stats["TEAM_ABBREVIATION"].map(rounds_lookup).fillna(1).astype(int)
            )
            round_credit = stats["_team_rounds"] / 4.0
            denom        = stats["TEAM_ABBREVIATION"].map(team_max_gp).clip(lower=1)
            gp_factor    = (stats["GP"] / denom).clip(upper=1.0)
            engagement   = (round_credit * gp_factor).clip(lower=0, upper=1)
            stats["avail_mult"] = (0.30 + 0.70 * engagement.pow(0.5)).clip(0.30, 1.0)
            stats = stats.drop(columns=["_team_rounds"])
        else:
            # Heuristic fallback: GP-only ratio against league max
            gp_ratio = (stats["GP"] / max(season_games, 1)).clip(0, 1)
            stats["avail_mult"] = (0.30 + 0.70 * gp_ratio.pow(0.5)).clip(0.30, 1.0)
    else:
        # Regular season: GP × MPG via total_min / 2500-cap.
        #
        # The denominator is PER TEAM while the season is live, because teams
        # are not on the same game count and a league-wide one charges a player
        # for his team's schedule. A FINISHED season keeps the scheduled total,
        # deliberately: every team played 82 (or the lockout figure), and
        # switching history to per-team maxima would quietly re-score every
        # season on disk whenever a team's iron-man happened to miss a night.
        #
        # The playoff branch above has always done this, with team_max_gp. The
        # regular-season branch never did.
        if season_is_live(season):
            _tg = team_games_played(season, stats)
            _denom = (stats["TEAM_ABBREVIATION"].map(_tg)
                      .fillna(season_games).clip(lower=1))
            logger.info("availability: per-team games for %s -> %s",
                        season, dict(sorted(_tg.items())))
        else:
            _denom = float(max(season_games, 1))
        _min_cap = _denom * (2500 / 82)
        _ratio = (stats["total_min"] / _min_cap).clip(0, 1)
        stats["avail_mult"] = 0.30 + 0.70 * np.sqrt(_ratio)
    # Canonical Barrett Score is now PACE-ADJUSTED — applies across the whole
    # site (Rankings, Legacy, Trades, Search, etc.) so cross-era comparisons
    # are honest by default. Volume stats (PTS, AST, REB, BLK, STL, TOV, PF)
    # get scaled by season pace; D-LEBRON and the TS% efficiency adjustment
    # are already era-relative so they're left alone.
    pf = pace_factor(season)
    _dw = defense_weight(season)
    volume_part = (stats["base_score"] - stats["d_lebron"] * _dw
                   - stats["efficiency_adj"] * 2)
    stats["base_score_pace"] = (volume_part * pf + stats["d_lebron"] * _dw
                                + stats["efficiency_adj"] * 2)
    stats["barrett_score"]     = stats["base_score_pace"] * stats["avail_mult"]
    stats["barrett_score_raw"] = stats["base_score"]      * stats["avail_mult"]

    result = stats[[
        "PLAYER_ID", "PLAYER_NAME", "TEAM_ABBREVIATION", "GP", "MIN", "total_min",
        "base_score", "base_score_pace", "avail_mult",
        "barrett_score", "barrett_score_raw", "salary",
        "d_lebron", "ts_pct", "efficiency_adj",
    ] + (["salary_estimate"] if "salary_estimate" in stats.columns else [])].rename(columns={
        "PLAYER_NAME": "Player",
        "TEAM_ABBREVIATION": "Team",
        "MIN": "MPG",
    })

    # Fold variant spellings before persisting, so the parquet is written
    # canonical and the read path's pass becomes a no-op for it.
    _apply_name_canon(result)

    return _persist_raw_frame(result, season, playoffs, background)


def _games_behind(new: pd.DataFrame, board: pd.DataFrame) -> str | None:
    """Why `new`, a rebuild of a season in progress, counts fewer games than
    `board`, the build it would replace; None when it does not.

    A player's games only go up while a season is live: a game once played
    stays played, and a traded player carries his total. A rebuild from an
    older table puts many players back at once, and the other guards in
    _persist_raw_frame cannot see it, since no row, team or salary goes
    missing. On 2026-12-27 the live board on Render counted fewer games than
    the board the 12-24 push shipped, for 302 of its 335 players, one to four
    games each: the hourly rebuild had rebuilt it from a table older than the
    one that board was built from (_bref_stats_for_build; Barrett: "update
    games").

    A source does correct a box score now and then, so up to max(3, 1%) of
    the players in both frames may count fewer. More than that is an older
    table. A genuine correction of more players (the provisional double count
    of 2026-12-22 took a game off 32) waits for the next push, which ships the
    nightly's own board.

    Players are paired by PLAYER_ID, then by name where the ids differ: a frame
    built from Basketball-Reference's table numbers the players it cannot match
    to the league's ids itself (78 of 496 on 2026-12-24), so pairing by id
    alone would leave them out.
    """
    if (new is None or board is None
            or "GP" not in new.columns or "GP" not in board.columns):
        return None

    def _side(df: pd.DataFrame) -> pd.DataFrame:
        blank = pd.Series(pd.NA, index=df.index, dtype=object)
        return pd.DataFrame({
            "pid": df["PLAYER_ID"] if "PLAYER_ID" in df.columns else blank,
            "name": (df["Player"].astype(str).map(normalize)
                     if "Player" in df.columns else blank),
            "gp": pd.to_numeric(df["GP"], errors="coerce"),
        }).dropna(subset=["gp"])

    def _once(df: pd.DataFrame, col: str) -> pd.DataFrame:
        # a key two rows share pairs nobody: it cannot say which is which
        return df.dropna(subset=[col]).drop_duplicates(col, keep=False)

    was, now = _side(board), _side(new)
    by_id = _once(was, "pid").merge(_once(now, "pid"), on="pid",
                                    suffixes=("_was", "_now"))
    by_name = _once(was[~was["pid"].isin(by_id["pid"])], "name").merge(
        _once(now[~now["pid"].isin(by_id["pid"])], "name"), on="name",
        suffixes=("_was", "_now"))
    gp_was = pd.concat([by_id["gp_was"], by_name["gp_was"]], ignore_index=True)
    gp_now = pd.concat([by_id["gp_now"], by_name["gp_now"]], ignore_index=True)
    fewer = gp_now < gp_was
    allowed = max(3, len(gp_was) // 100)
    if int(fewer.sum()) <= allowed:
        return None
    return (f"{int(fewer.sum())} of {len(gp_was)} players count fewer games than "
            f"the board it would replace ({int((gp_was - gp_now)[fewer].sum())} "
            f"games in all; up to {allowed} may)")


def _persist_raw_frame(result: pd.DataFrame, season: str, playoffs: bool = False,
                       background: bool = False) -> pd.DataFrame:
    """Write a rebuilt raw frame to its parquet unless that would make the board
    worse, and return what the board holds now: the frame, or on a refusal the
    build kept, marked attrs["refused"] with the reason (_spawn_raw_refresh
    logs it). The tail of _build_raw_live until 2026-12-27, a function of its
    own so the refusals can be tested on real files: a test cannot run the
    live build itself, which rewrites the committed board.

    The hourly rebuild (`background`) of a season in progress also refuses a
    frame that counts fewer games than the board on disk (_games_behind). The
    nightly's own builds are not held to that: a human reads their checks."""
    # ── Persist to disk so future cold-starts skip the API entirely ───────────
    try:
        # A rebuild that collapses must not overwrite a healthy cache. The
        # 1996-99 seasons above lost their only salary source and rebuilt to a
        # single row, and nothing objected: the file was written, every deploy
        # check passed, and three seasons would have vanished from Legacy and
        # the all-time pool. Stale-but-complete beats fresh-but-empty, and the
        # refusal is logged so it cannot pass as success.
        _prev_path = _raw_disk_path(season, playoffs)
        _prev = None
        # Compare against the newest revision that ACTUALLY EXISTS, not just
        # the path we are about to write. A DATA_REV bump invents a filename
        # nothing has yet, so _prev_path.exists() was False on every refresh and
        # this whole guard silently did nothing at exactly the moment it was
        # needed. On 2026-10-28 ESPN's salary endpoint answered 202 with an
        # empty body, the rebuild dropped all twelve Washington players, and the
        # only reason it did not ship is that a human noticed the row count.
        for _cand in sorted(
                CACHE_DIR.glob(_prev_path.name.split(f"_{DATA_REV}")[0] + "*.parquet"),
                key=lambda f: f.stat().st_mtime, reverse=True):
            try:
                _prev = pd.read_parquet(_cand)
                if len(_prev) >= 50:
                    break
            except Exception:
                _prev = None
        if _prev is not None and len(_prev) >= 50:
            _n_now, _n_was = len(result), len(_prev)
            # Row count AND salary coverage, because the two fail differently.
            # 1997-98 lost its whole season to a row collapse; it ALSO rebuilds
            # today with 183 real salaries against the 401 cached in July, which
            # no row-count check would catch since the row count went UP.
            _sal_now = int((pd.to_numeric(result.get("salary"), errors="coerce")
                            .fillna(0) > 0).sum()) if "salary" in result else _n_now
            _sal_was = int((pd.to_numeric(_prev.get("salary"), errors="coerce")
                            .fillna(0) > 0).sum()) if "salary" in _prev else _n_was
            _why = None
            # A TEAM going missing is the shape this actually fails in, and it
            # is nowhere near a 50% collapse: losing all of Washington is 12 of
            # 372 rows, about 3%. Both ratio tests below passed on that build.
            _t_now = set(result["Team"].dropna().unique()) if "Team" in result else set()
            _t_was = set(_prev["Team"].dropna().unique()) if "Team" in _prev else set()
            _gone = sorted(_t_was - _t_now)
            if _n_now < 0.5 * _n_was:
                _why = f"rows collapsed to {_n_now} against {_n_was} cached"
            elif _gone:
                _why = (f"team(s) {_gone} present in the cached board and absent "
                        f"from the rebuild, on {_n_now} rows against {_n_was}")
            elif _sal_was >= 50 and _sal_now < 0.5 * _sal_was:
                _why = (f"salary coverage fell to {_sal_now} against {_sal_was} "
                        f"cached, on {_n_now} rows")
            if _why:
                logger.error("raw rebuild for %s: %s - REFUSING to overwrite; "
                             "serving the existing cache", season, _why)
                _prev.attrs["refused"] = _why
                return _prev
        # NEVER BACKWARDS, for the hourly rebuild of a season in progress:
        # against the board it would replace, the file at this very path,
        # which is what visitors are served (_games_behind, 2026-12-27).
        if background and season_is_live(season):
            _board = None
            if _prev_path.exists():
                try:
                    _board = pd.read_parquet(_prev_path)
                except Exception:
                    _board = None
            if _board is None:
                _board = _prev
            _behind = _games_behind(result, _board) if _board is not None else None
            if _behind:
                logger.error("hourly rebuild for %s: %s - REFUSING to overwrite; "
                             "the board keeps its last build", season, _behind)
                _board.attrs["refused"] = _behind
                return _board
        _atomic_to_parquet(result, _prev_path)
    except Exception as e:
        # A failed persist means the parquet never freshens and the hourly
        # background rebuild keeps recomputing for nothing — surface it.
        logger.warning("raw cache write failed for %s (playoffs=%s): %s",
                       season, playoffs, e)

    return result


def warm_all_seasons() -> None:
    """Background-warm historical seasons. Current season is already warmed
    synchronously by _bootstrap_warm, so we skip it here to avoid duplicate work.
    """
    def _warm(s: str) -> None:
        try:
            build_raw(s)
            fetch_bref_positions(season_to_espn_year(s), cache_v=3)
            fetch_next_year_contracts(season_to_espn_year(s), cache_v=7)
            fetch_rookie_scale_players(s)
        except Exception:
            pass

    def _run_pool() -> None:
        # Eager historical warming is OFF by default. This background build_raw
        # barrage across 52 seasons contended badly with real page loads on
        # Render's 0.5-CPU box: a cold Contract Predictor view measured ~11s with
        # it off vs ~43s with it on (GIL + CPU contention with the page's own
        # build_raw calls). Season parquets now ship on disk, so each page warms
        # lazily from disk on first visit instead — no background thread fighting
        # the request. Set HOOPSVALUE_WARM=1 to opt back into eager warming.
        if os.environ.get("HOOPSVALUE_WARM") != "1":
            return
        time.sleep(float(os.environ.get("HOOPSVALUE_WARM_DELAY", "20")))
        historical = SEASONS[1:]  # current season already warm
        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.map(_warm, historical)
        # After all individual seasons are warm, pre-build the combined legacy dataset
        try:
            build_all_seasons_combined()
        except Exception:
            pass
        try:
            fetch_draft_classes()
        except Exception:
            pass

    threading.Thread(target=_run_pool, daemon=True).start()


@st.cache_resource
def _bootstrap_warm() -> None:
    """Fires once per server process. Current season is warmed synchronously so
    the first user never hits a cold build_raw. Historical seasons warm in a
    background thread so startup doesn't block.
    """
    # Warm current season + its supporting data synchronously — eliminates
    # the race condition where background threads haven't finished when the
    # first user hits the Rankings page.
    try:
        build_ranked_projected(SEASONS[0])
        fetch_bref_positions(season_to_espn_year(SEASONS[0]), cache_v=3)
        fetch_next_year_contracts(season_to_espn_year(SEASONS[0]), cache_v=7)
        fetch_rookie_scale_players(SEASONS[0])
        fetch_dlebron(SEASONS[0])
        # The hub's per-game stat line reads this through _hub_counting(), and
        # nothing was priming it either.
        fetch_league_stats(SEASONS[0])
        # Draft classes are only ever touched when a visitor SELECTS a player,
        # so unlike everything above this one had nothing priming it: the warm
        # session and the homepage both go their whole lives without needing it,
        # and the first person to click a player paid for the cold miss.
        fetch_draft_classes()
    except Exception:
        pass
    # Remaining seasons in the background
    warm_all_seasons()


@st.cache_resource(ttl=3600, show_spinner=False)
def build_all_seasons_combined(min_threshold: int = DEFAULT_MIN_THRESHOLD,
                               playoffs: bool = False) -> pd.DataFrame:
    """Load every season, apply per-season rankings + projections, and concatenate.

    Rankings/projections are applied *within* each season so score_rank and
    value_diff are always comparable within a year.  The Season column is added
    so cross-season analysis can group/filter by year.

    playoffs=True builds a separate combined dataset from postseason caches.
    Different parquet on disk so the two modes don't clobber each other.

    NOTE: Uses @st.cache_resource (singleton, no copy on hit) instead of
    @st.cache_data. Callers MUST .copy() before mutating columns.
    """
    # Include FORMULA_VERSION + mode (and PLAYOFF_VERSION for playoff
    # variants) so formula bumps and mode switches both invalidate.
    if playoffs:
        path = all_seasons_path(min_threshold, playoffs=True)
    else:
        path = all_seasons_path(min_threshold)
    # Season-aware freshness: rebuilding means re-ranking all ~53 seasons — hourly
    # was pure churn (and in the offseason the data cannot change at all).
    if _dc_fresh(path, season=SEASONS[0]):
        try:
            # Canonicalise on read: this path returns the pooled parquet
            # WITHOUT going through build_raw, so it needs its own pass or a
            # cached pool keeps a split career alive until the next rebuild.
            return _apply_name_canon(pd.read_parquet(path))
        except Exception:
            pass

    frames: list[pd.DataFrame] = []
    for season in SEASONS:
        try:
            raw      = build_raw(season, playoffs)
            if raw.empty:
                continue
            ranked   = apply_rankings(raw)
            projected = apply_projections(ranked)
            filt     = projected[projected["total_min"] >= min_threshold].copy()
            filt["Season"] = season
            frames.append(filt)
        except Exception:
            pass

    if not frames:
        return pd.DataFrame()

    combined = pd.concat(frames, ignore_index=True)
    try:
        _atomic_to_parquet(combined, path)
    except Exception:
        pass
    return combined


# The committed draft table. _v2 since 2027-01-01, when the 2026 draft was
# added: Render's /data disk seeds a repo cache file only when its NAME is
# missing, so the plain draft_history.parquet it seeded in June 2026 would have
# gone on serving a table with no 2026 class forever, and every 2026 rookie's
# page read "Undrafted". A table with a new class is committed under a new name.
DRAFT_HISTORY_FILE = "draft_history_v2.parquet"


def _draft_frame(df: pd.DataFrame) -> pd.DataFrame:
    """The NBA's DraftHistory frame in this module's schema."""
    keep = [c for c in ["PLAYER_NAME", "SEASON", "ROUND_NUMBER", "ROUND_PICK",
                        "OVERALL_PICK"] if c in df.columns]
    df = df[keep].copy().rename(columns={"PLAYER_NAME": "Player", "SEASON": "draft_year"})
    df["draft_year"] = pd.to_numeric(df["draft_year"], errors="coerce")
    df = df.dropna(subset=["draft_year"])
    df["draft_year"] = df["draft_year"].astype(int)
    df["player_norm"] = df["Player"].apply(normalize)
    return df


def _draft_history_path() -> Path:
    """The draft table to READ: DRAFT_HISTORY_FILE, or the pre-_v2 name when
    only that exists (the fallback _rev_path gives revisioned files). A seed
    that failed to copy the new file onto Render's disk then serves the table
    through 2025 instead of an empty one that makes every player "Undrafted"."""
    path = _dc_path(DRAFT_HISTORY_FILE)
    if path.exists():
        return path
    legacy = _dc_path("draft_history.parquet")
    return legacy if legacy.exists() else path


def _draft_pick_keys(df: pd.DataFrame) -> list:
    return list(zip(pd.to_numeric(df["draft_year"], errors="coerce").fillna(0).astype(int),
                    pd.to_numeric(df["OVERALL_PICK"], errors="coerce").fillna(0).astype(int)))


def _draft_classes_live():
    """Blocking NBA-API draft-history fetch, for the background refresh only.

    It ADDS picks the table lacks in its newest draft year and any later one,
    and changes nothing else. It used to replace the whole file with the NBA's
    copy, and the NBA respells old rows from time to time: the refresh of
    2027-01-01 turned "Terrence Shannon Jr." into "Terrence Shannon Jr" (a
    different lookup key, so his page would have read "Undrafted") and moved
    accents on six other names, all on a tracked file the nightly never stages.
    The committed rows are the reviewed ones, so they stay as they are. Picks
    are matched by (year, overall pick), not by year alone, so a class first
    fetched between the two nights of a draft is completed by a later refresh.
    With nothing to add, the file is only touched, which restarts
    fetch_draft_classes' 30-day clock without changing a byte."""
    from nba_api.stats.endpoints import drafthistory
    path = _dc_path(DRAFT_HISTORY_FILE)
    time.sleep(0.6)
    df = _draft_frame(drafthistory.DraftHistory(timeout=15).get_data_frames()[0])
    src = _draft_history_path()
    have = None
    if src.exists():
        try:
            have = pd.read_parquet(src)
        except Exception:
            have = None
    if have is None or have.empty:
        _atomic_to_parquet(df, path)
        return df
    newest = int(pd.to_numeric(have["draft_year"], errors="coerce").max())
    held = set(_draft_pick_keys(have[have["draft_year"] >= newest]))
    cand = df[df["draft_year"] >= newest]
    new = cand[[k not in held for k in _draft_pick_keys(cand)]]
    if new.empty:
        os.utime(src)
        return have
    merged = pd.concat([new[list(have.columns)], have], ignore_index=True)
    merged = merged.sort_values("draft_year", ascending=False, kind="stable").reset_index(drop=True)
    _atomic_to_parquet(merged, path)
    return merged


@st.cache_data(ttl=86400, show_spinner=False)
def fetch_draft_classes() -> pd.DataFrame:
    """Draft history from the NBA: Player, draft_year (int), round, pick."""
    path = _draft_history_path()
    stale = None
    if path.exists():
        try:
            stale = pd.read_parquet(path)
        except Exception:
            stale = None
    # 30 days, not 24 hours. The draft happens once a year in late June, so a
    # committed parquet is correct for months; at ttl=86400 the shipped file was
    # judged stale within a day of every deploy and EVERY cold in-memory cache
    # fell through to the live NBA API below. That call is not fast from a cloud
    # IP: measured at a full 15s timeout even from a residential one, and with
    # nba_api's retries it read as roughly 45 seconds of the page hanging. It
    # then fell back to this same stale parquet anyway, so the wait bought
    # nothing. Rebuilding the file and committing it is the real refresh path.
    # Same rule as league stats: if we hold it, serve it and refresh behind the
    # visitor. The TTL below is now only about WHEN to refresh, never about
    # whether to make someone wait.
    if stale is not None and len(stale):
        if not _dc_fresh(path, ttl=30 * 86_400):
            _refresh_in_background("draft_history", _draft_classes_live)
        return stale
    try:
        from nba_api.stats.endpoints import drafthistory
        time.sleep(0.6)
        df = _draft_frame(drafthistory.DraftHistory(timeout=15).get_data_frames()[0])
        try:
            _atomic_to_parquet(df, _dc_path(DRAFT_HISTORY_FILE))
        except Exception:
            pass
        return df
    except Exception as e:
        # Stale-beats-empty: an empty frame here makes EVERY player "Undrafted" and
        # silently degrades the model's draft-tier features (July-1 outage lesson).
        if stale is not None and len(stale):
            logger.warning("draft classes refresh failed (%s) — serving stale parquet", e)
            return stale
        return pd.DataFrame(columns=["Player", "draft_year", "player_norm",
                                     "ROUND_NUMBER", "ROUND_PICK", "OVERALL_PICK"])


# ── Draft-tier classification ─────────────────────────────────────────────
# Used by the Contract Predictor to weight comparables by draft pedigree.
# Lottery picks earn on pedigree even when production drops; 2nd-round /
# undrafted developers stay on minimums until they prove out. Matching a
# late-round developer against a lottery-pick comp (or vice versa) biases
# the market view, so the comp-matching distance penalizes tier mismatch.
#
# Tiers are ordinal — adjacent tiers are penalized less than far ones.
DRAFT_TIERS = ["Lottery", "Mid-1st", "Late-1st", "2nd", "Undrafted"]
DRAFT_TIER_ORDINAL = {t: i for i, t in enumerate(DRAFT_TIERS)}


def _pick_to_tier(overall_pick, round_number=None) -> str:
    """Map an overall draft pick to one of five tiers. Returns 'Undrafted'
    for None / NaN / 0 / negative inputs. ROUND_NUMBER is a fallback when
    OVERALL_PICK is missing."""
    try:
        p = int(overall_pick) if overall_pick is not None else 0
    except (TypeError, ValueError):
        p = 0
    if p <= 0:
        # Fall back to round_number if overall pick is unknown but round is.
        try:
            r = int(round_number) if round_number is not None else 0
        except (TypeError, ValueError):
            r = 0
        if r == 1:
            return "Late-1st"   # conservative — no pick number, assume late
        if r == 2:
            return "2nd"
        return "Undrafted"
    if p <= 14:
        return "Lottery"
    if p <= 22:
        return "Mid-1st"
    if p <= 30:
        return "Late-1st"
    return "2nd"  # 31-60 (and any 61+ historical noise)


def get_player_draft_info(player_name: str) -> dict:
    """Return draft tier + overall pick for one player. Uses fetch_draft_classes
    which is cached for the day. Players with no draft record (undrafted FAs,
    international signings, etc.) return tier='Undrafted', pick=None."""
    try:
        df = fetch_draft_classes()
        if df.empty:
            return {"draft_tier": "Undrafted", "draft_pick": None, "draft_year": None}
        name_norm = normalize(player_name)
        mask = df["player_norm"] == name_norm
        if not mask.any():
            return {"draft_tier": "Undrafted", "draft_pick": None, "draft_year": None}
        row = df[mask].iloc[0]
        overall = row.get("OVERALL_PICK")
        rnd     = row.get("ROUND_NUMBER")
        try:
            pick_int = int(overall) if overall is not None and not pd.isna(overall) else None
        except (TypeError, ValueError):
            pick_int = None
        return {
            "draft_tier": _pick_to_tier(overall, rnd),
            "draft_pick": pick_int,
            "draft_year": int(row["draft_year"]) if not pd.isna(row.get("draft_year")) else None,
        }
    except Exception:
        return {"draft_tier": "Undrafted", "draft_pick": None, "draft_year": None}


def build_draft_tier_lookup() -> dict:
    """Bulk lookup: normalized name -> {tier, pick, year}. Used by
    load_historical_signings to avoid one fetch_draft_classes per row."""
    try:
        df = fetch_draft_classes()
        if df.empty:
            return {}
        out: dict = {}
        for _, r in df.iterrows():
            out[r["player_norm"]] = {
                "draft_tier": _pick_to_tier(r.get("OVERALL_PICK"), r.get("ROUND_NUMBER")),
                "draft_pick": int(r["OVERALL_PICK"]) if pd.notna(r.get("OVERALL_PICK")) else None,
                "draft_year": int(r["draft_year"]) if pd.notna(r.get("draft_year")) else None,
            }
        return out
    except Exception:
        return {}


# ── All-NBA selections ─────────────────────────────────────────────────────
# Used by the Contract Predictor for supermax / designated-vet eligibility.
# Scraped from BBRef awards page — one row per (season × 1st/2nd/3rd team)
# with 5 player columns each ending in a position letter (e.g. "Nikola JokićC").

@st.cache_data(ttl=86400, show_spinner=False)
def fetch_all_nba_selections(cache_v: int = 1, _force: bool = False) -> dict:
    """Returns {normalized_name: [{"season": "YYYY-YY", "team": 1|2|3}, ...]}.

    Disk-cached for 1 day. On scrape failure returns whatever was cached
    previously, or an empty dict if no cache exists.
    """
    path = _dc_path(f"all_nba_selections_v{cache_v}.pkl")
    # Serve whatever is on disk and refresh behind the visitor. A request must
    # never wait on a scrape: these loops retry with 10-15s timeouts, and on
    # Render the /data copy of this file is seeded once with shutil.copy2
    # (mtime preserved, gap-fill only never overwrites), so mtime says "stale"
    # forever and every cold in-memory cache fell through to the network.
    # _force is how the background thread gets past this gate; Streamlit
    # ignores leading-underscore params when hashing the cache key.
    if not _force and path.exists():
        try:
            cached = _pkl_load(path)
            if cached:
                if not _dc_fresh(path, ttl=86400):
                    _refresh_in_background(str(path), lambda: fetch_all_nba_selections.__wrapped__(
                        cache_v, True))
                return cached
        except Exception:
            pass

    out: dict = {}
    try:
        url = "https://www.basketball-reference.com/awards/all_league.html"
        time.sleep(0.6)  # be polite to BBRef
        r = requests.get(url, headers={"User-Agent": _BREF_UA}, timeout=15)
        if r.status_code == 429:
            # BBRef rate limit — wait and retry once.
            time.sleep(15)
            r = requests.get(url, headers={"User-Agent": _BREF_UA}, timeout=15)
        soup = BeautifulSoup(_html_text(r), "html.parser")
        table = soup.find("table", id="awards_all_league")
        if table is None:
            # Fall back to comment-wrapped (BBRef pattern for some pages).
            from bs4 import Comment as _Comment
            for c in soup.find_all(string=lambda t: isinstance(t, _Comment)):
                if 'id="awards_all_league"' in str(c):
                    inner = BeautifulSoup(str(c), "html.parser")
                    table = inner.find("table", id="awards_all_league")
                    if table:
                        break

        if table is None:
            raise RuntimeError("awards_all_league table not found")

        team_map = {"1st": 1, "2nd": 2, "3rd": 3}
        for tr in table.find_all("tr"):
            cells = tr.find_all(["th", "td"])
            if not cells or len(cells) < 5:
                continue
            # Skip header rows (Season cell is literal "Season").
            season_text = cells[0].get_text(strip=True)
            if not season_text or season_text == "Season":
                continue
            tm_text = cells[2].get_text(strip=True) if len(cells) > 2 else ""
            team_level = team_map.get(tm_text)
            # Only collect All-NBA (NBA league) — skip ABA + All-Defensive.
            lg_text = cells[1].get_text(strip=True) if len(cells) > 1 else ""
            if lg_text != "NBA" or team_level is None:
                continue
            # Player cells start at index 4 (after Season/Lg/Tm/Voting).
            for cell in cells[4:]:
                name_with_pos = cell.get_text(strip=True)
                if not name_with_pos:
                    continue
                # Trailing position letter (G/F/C). Strip it.
                if name_with_pos[-1] in ("G", "F", "C"):
                    name = name_with_pos[:-1]
                else:
                    name = name_with_pos
                nm = normalize(name)
                out.setdefault(nm, []).append({
                    "season": season_text,
                    "team": team_level,
                })

        _pkl_save(path, out)
        return out
    except Exception as e:
        logger.warning("fetch_all_nba_selections scrape failed: %s", e)
        # Try to return any older cache as fallback.
        try:
            return _pkl_load(path) or {}
        except Exception:
            return {}


def get_all_nba_in_window(player_name: str, current_season: str,
                          window_seasons: int = 3) -> list[dict]:
    """Return All-NBA selections for `player_name` within the most recent
    `window_seasons` seasons ending at `current_season`. Used by supermax
    eligibility checks (Designated Veteran Extension requires 1 All-NBA
    in immediately prior season OR 2 in past 3 seasons)."""
    selections = fetch_all_nba_selections().get(normalize(player_name), [])
    if not selections:
        return []
    # Build the set of allowed season strings.
    try:
        end_year = int(current_season.split("-")[0])
    except Exception:
        return selections
    allowed = {f"{end_year - i}-{str(end_year - i + 1)[-2:]}"
               for i in range(window_seasons)}
    return [s for s in selections if s["season"] in allowed]


# ── Contract end years (multi-year contracts) ──────────────────────────────
# Scraped from BBRef per-team contracts pages. Each player row has y1-y6
# columns showing salaries for next 6 seasons; empty cells indicate the
# contract has expired. CSS class flags:
#   class="right"           → guaranteed salary
#   class="right salary-pl" → player option (player can opt in/out)
#   class="right salary-tm" → team option
#   class="right salary-et" → early termination option
#   class="right iz"        → empty (contract has ended by this season)
#
# We use this to project a player's NEXT signing year (when does their
# current deal expire?). Critical for stars locked into supermax / max
# deals like Luka (signed through 2028-29 PO) — predicting their "next
# contract today" with current cap is misleading.

_BBREF_TEAMS = [
    "ATL", "BOS", "BRK", "CHO", "CHI", "CLE", "DAL", "DEN", "DET", "GSW",
    "HOU", "IND", "LAC", "LAL", "MEM", "MIA", "MIL", "MIN", "NOP", "NYK",
    "OKC", "ORL", "PHI", "PHO", "POR", "SAC", "SAS", "TOR", "UTA", "WAS",
]

# Three franchises are spelled differently by BBRef and by the NBA feed, and a
# frame can arrive in EITHER vocabulary: fetch_league_stats returns NBA codes,
# fetch_bref_player_stats returns BBRef codes, and which one build_raw gets
# depends on whether stats.nba.com is reachable -- it is locally and is blocked
# on Render. So a team code alone does not identify a column value; it has to
# be resolved against the frame in hand. Getting that wrong is not a cosmetic
# mismatch: on 2026-10-25 the provisional merge looked up BBRef codes in an
# NBA-coded frame, found no rows, read that as "the feed does not have this
# game yet", and folded already-counted games in a second time. Charlotte
# showed 5 games played on a night it had played 3.
BBREF_TO_NBA = {"PHO": "PHX", "CHO": "CHA", "BRK": "BKN", "NOH": "NOP"}
NBA_TO_BBREF = {v: k for k, v in BBREF_TO_NBA.items()}

# A traded player's COMBINED season row: TOT in older BBRef pulls, 2TM / 3TM /
# 4TM in newer ones. The scraper keeps that row, so the pooled seasons carry
# these codes in the Team column, and they are not teams. One pattern for the
# scraper and every franchise picker.
COMBINED_TEAM_RE = r"^(TOT|\dTM)$"


def is_combined_team_code(code) -> bool:
    """True for a traded player's combined-season tag (TOT, 2TM, 3TM, ...)."""
    return re.match(COMBINED_TEAM_RE, str(code)) is not None


def franchise_codes(teams) -> list:
    """The distinct team codes in `teams` that name a franchise, sorted: no
    blanks, no combined-season tags. For any picker that asks for a team."""
    return sorted(t for t in pd.Series(teams).dropna().astype(str).unique()
                  if t.strip() and not is_combined_team_code(t))


def resolve_team_code(team: str, known) -> str:
    """Spell `team` the way `known` spells it, whichever vocabulary that is.

    Falls back to matching the vocabulary of the codes in `known` when the team
    appears under neither name, so a team the frame has no rows for at all
    still lands under a code the rest of the pipeline agrees with.
    """
    team = (team or "").strip()
    known = set(known)
    if team in known:
        return team
    for alt in (BBREF_TO_NBA.get(team), NBA_TO_BBREF.get(team)):
        if alt and alt in known:
            return alt
    # No rows under either name. Match the frame's dialect instead of guessing.
    frame_is_bref = bool(known & set(BBREF_TO_NBA))
    if frame_is_bref:
        return NBA_TO_BBREF.get(team, team)
    return BBREF_TO_NBA.get(team, team)


# One background refresh per cache key at a time, per process. Request-path
# fetchers serve their stale disk cache immediately and hand the real work to
# this instead of ever waiting on the network -- the /data seed preserves
# mtimes (shutil.copy2), so committed caches arrive pre-aged and every TTL
# fetcher would otherwise run its network derive inside whichever page rerun
# crossed the boundary first.
_BG_REFRESH_LOCK = threading.Lock()
_BG_REFRESHING: set = set()


def _refresh_in_background(key: str, work) -> None:
    """Run work() once on a daemon thread; coalesce repeat requests for key."""
    with _BG_REFRESH_LOCK:
        if key in _BG_REFRESHING:
            return
        _BG_REFRESHING.add(key)

    def _run() -> None:
        try:
            work()
        except Exception as e:
            logger.warning("background refresh %s failed: %s", key, e)
        finally:
            with _BG_REFRESH_LOCK:
                _BG_REFRESHING.discard(key)

    threading.Thread(target=_run, daemon=True, name=f"bg-refresh-{key}").start()


@st.cache_data(ttl=86400, show_spinner=False)
def fetch_contract_end_years(cache_v: int = 2, block: bool = False) -> dict:
    """Returns {normalized_player_name: contract_info} for every player
    with an active multi-year contract.

    contract_info = {
        "end_season":      "YYYY-YY",
        "last_year_type":  "guaranteed" | "player_option" | "team_option" | "et_option",
        "signing_season":  "YYYY-YY", projected season player signs NEXT deal,
        "years_remaining": int, how many seasons (including current) until end,
        "current_team":    "LAL",
    }

    For free agents this season (no future salaries), the player simply
    doesn't appear in the dict. The caller treats absence as "signing now."

    NEVER blocks a request path on the network. A stale-but-present cache is
    served immediately and a single daemon thread refreshes it behind the
    scenes -- the earlier once-a-day design still put a live 30-page BBRef
    scrape inside whichever page rerun happened to cross the TTL, ~45s for the
    user who drew the short straw, every single day (the /data seed preserves
    mtimes, so the committed cache arrives pre-aged). Only two callers may
    wait: a truly empty cache (first run in dev, nothing to serve), and the
    refresh script via block=True.
    """
    path = _dc_path(f"contract_end_years_v{cache_v}.pkl")
    if _dc_fresh(path, ttl=86400):
        try:
            cached = _pkl_load(path)
            if cached:
                return cached
        except Exception:
            pass

    stale: dict = {}
    try:
        stale = _pkl_load(path) or {}
    except Exception:
        stale = {}

    if stale and not block:
        _refresh_in_background(path.name, lambda: _scrape_contract_end_years(path))
        return stale

    return _scrape_contract_end_years(path)


def _scrape_contract_end_years(path) -> dict:
    """The actual BBRef scrape. Blocking; call from a background thread or a
    script, never directly from a page rerun with data already on disk."""
    out: dict = {}
    # Read what we already have BEFORE going near the network, so a failed
    # scrape always has something to fall back on.
    try:
        prior: dict = _pkl_load(path) or {}
    except Exception:
        prior = {}
    base_url = "https://www.basketball-reference.com/contracts"

    # Pull the index page once to discover the season header → year mapping.
    # We don't strictly need this (BBRef columns are always y1=current),
    # but reading the season labels keeps the function robust if BBRef
    # ever rearranges columns.
    try:
        time.sleep(0.6)
        r = requests.get(f"{base_url}/", headers={"User-Agent": _BREF_UA}, timeout=15)
        if r.status_code == 429:
            time.sleep(15)
            r = requests.get(f"{base_url}/", headers={"User-Agent": _BREF_UA}, timeout=15)
        soup = BeautifulSoup(_html_text(r), "html.parser")
        # Map y1, y2, etc. to season strings from the column headers.
        year_map: dict[str, str] = {}
        for th in soup.find_all("th", attrs={"data-stat": True}):
            ds = th.get("data-stat", "")
            if ds.startswith("y") and ds[1:].isdigit():
                lbl = th.get("aria-label") or th.get_text(strip=True)
                if lbl and "-" in lbl and len(lbl) == 7:
                    year_map[ds] = lbl
    except Exception as e:
        logger.warning("fetch_contract_end_years index fetch failed: %s", e)
        year_map = {}

    if not year_map:
        # Fall back to a hard-coded assumption: y1 is current season.
        # Determine current season from latest known cap year.
        cur = SEASONS[0]
        cur_year = int(cur.split("-")[0])
        for i in range(1, 7):
            yr = cur_year + (i - 1)
            year_map[f"y{i}"] = f"{yr}-{str(yr + 1)[-2:]}"

    # Now iterate each team's contracts page and parse player rows.
    # Any team that comes back empty is recorded rather than shrugged off: a
    # partial scrape used to be saved straight over a complete cache, and
    # because the teams are walked alphabetically the casualty was always
    # Washington -- the cache silently lost a whole roster.
    failed_teams: list[str] = []
    for team in _BBREF_TEAMS:
        url = f"{base_url}/{team}.html"
        soup = None
        # Two quick attempts, short waits. This function runs INSIDE page reruns
        # (fetch_rookie_scale_players -> here), so patient multi-minute backoff
        # is an outage, not robustness: with BBRef rate-limiting the whole site
        # sat behind a retry ladder. scripts/refresh_contract_years.py is the
        # place to be patient -- it waits for BBRef to answer 200 BEFORE it
        # starts. Here we fail fast and lean on the carry-forward below.
        for attempt in range(2):
            try:
                time.sleep(1.5 if attempt == 0 else 8.0)
                r = requests.get(url, headers={"User-Agent": _BREF_UA}, timeout=15)
                if r.status_code == 429:          # rate limited: one short retry
                    logger.warning("contracts 429 for %s (attempt %d)", team, attempt + 1)
                    continue
                r.raise_for_status()
                soup = BeautifulSoup(_html_text(r), "html.parser")
                break
            except Exception as e:
                logger.warning("contracts fetch failed for %s (attempt %d): %s",
                               team, attempt + 1, e)
        if soup is None:
            failed_teams.append(team)
            continue
        before = len(out)

        # Player rows are <tr> with a <th data-stat="player"> child that
        # contains the player's link. Skip "notes" rows (which have
        # data-stat="notes" instead of y1-y6).
        for tr in soup.find_all("tr"):
            player_th = tr.find("th", attrs={"data-stat": "player"})
            if player_th is None:
                continue
            # Notes rows don't have csk attribute on player_th.
            if not player_th.get("csk"):
                continue
            link = player_th.find("a")
            if link is None:
                continue
            name = link.get_text(strip=True)
            if not name:
                continue

            # Walk y1 through y6 in order. Track the latest filled cell.
            last_filled_year: str | None = None
            last_filled_type = "guaranteed"
            for i in range(1, 7):
                cell = tr.find("td", attrs={"data-stat": f"y{i}"})
                if cell is None:
                    continue
                cls = cell.get("class", []) or []
                # Empty cell — "iz" class signals contract has ended.
                if "iz" in cls:
                    continue
                # This cell has a salary. Update tracker.
                year_label = year_map.get(f"y{i}", "")
                last_filled_year = year_label
                if "salary-pl" in cls:
                    last_filled_type = "player_option"
                elif "salary-tm" in cls:
                    last_filled_type = "team_option"
                elif "salary-et" in cls:
                    last_filled_type = "et_option"
                else:
                    last_filled_type = "guaranteed"

            if not last_filled_year:
                continue

            # Compute signing year. For guaranteed deals: signing season =
            # year after the last year. For options, assume exercised
            # (most options are taken when they're meaningful money — and
            # for non-meaningful, the player would still rather have an
            # extra year of guaranteed cap hit than be a FA at minimum).
            end_year_int = int(last_filled_year.split("-")[0])
            signing_year_int = end_year_int + 1
            signing_season = f"{signing_year_int}-{str(signing_year_int + 1)[-2:]}"
            years_remaining = end_year_int - int(SEASONS[0].split("-")[0]) + 1

            out[normalize(name)] = {
                "end_season":      last_filled_year,
                "last_year_type":  last_filled_type,
                "signing_season":  signing_season,
                "years_remaining": max(1, years_remaining),
                "current_team":    team,
            }

        if len(out) == before:                    # page loaded but parsed to nothing
            failed_teams.append(team)

    # Stale beats empty. Carry the previous cache's rows for any team we could
    # not read this time, so one bad night never deletes a roster, and never
    # save a cache that is missing teams outright.
    if failed_teams:
        logger.warning("contract scrape incomplete for %s; keeping prior rows for them",
                       ",".join(failed_teams))
        carried = 0
        for k, v in prior.items():
            if v.get("current_team") in failed_teams and k not in out:
                out[k] = v
                carried += 1
        logger.warning("carried %d prior rows for %d unreadable team(s)",
                       carried, len(failed_teams))
        # Still short a team after falling back, or the scrape returned less than
        # we already had? Keep what we have and leave the file alone. A thin
        # scrape must never be the thing that deletes a roster.
        still_missing = [t for t in failed_teams
                         if not any(v.get("current_team") == t for v in out.values())]
        if prior and (still_missing or len(out) < len(prior)):
            logger.error("contract scrape would shrink the cache (%d -> %d, missing %s); "
                         "keeping the existing cache and re-arming its TTL",
                         len(prior), len(out), ",".join(still_missing) or "none")
            _pkl_save(path, prior)
            return prior

    _pkl_save(path, out)
    return out


def get_player_contract_info(player_name: str) -> dict | None:
    """Single-player lookup wrapping the bulk fetch. Returns None for
    free agents (no active multi-year contract on file).

    The hand-verified rows of data/contract_years_overrides.csv are laid over
    the scraped entry (apply_contract_end_overrides, on a one-player copy, so
    the cached bulk dict is never mutated): the Contract Predictor's "Current
    deal" line read the raw scrape and still said AJ Johnson's deal ran
    "through 2027-28 (team option)" after his option was declined, while the
    player hub, which takes the rows, said 2026-27 (review, 2026-12-27)."""
    try:
        key = normalize(player_name)
        one = {}
        hit = fetch_contract_end_years().get(key)
        if hit is not None:
            one[key] = dict(hit)
        apply_contract_end_overrides(one)
        return one.get(key)
    except Exception:
        return None


# project_contract_inputs / CAP_GROWTH_RATE were removed when we reverted
# the forward-projection experiment (see commit 76560d3). The predictor
# now answers "what would a GM pay TODAY" — no future cap / age / tenure
# projection. If we want to bring forward projection back as an opt-in
# toggle, the logic is recoverable from git history.


# ── Service years + team tenure ────────────────────────────────────────────
# Used by the Contract Predictor for max-contract tier eligibility (7+/10+
# years of service unlock higher max % under the CBA) and for Bird-rights
# proxy (consecutive seasons with current team).

def get_player_service_info(player_name: str) -> dict:
    """Derive service years + current-team tenure from career data.

    Returns:
        {
            "service_years": int, count of NBA seasons appeared in,
            "current_team": str, most recent season's team abbreviation,
            "team_tenure":  int, consecutive most-recent seasons on current team,
        }

    Note: "service years" here counts SEASONS in NBA data, which approximates
    the CBA definition. The CBA's "years of service" rule has nuances (a year
    on a two-way contract counts; rookie year counts even if mid-season call-up)
    that we don't try to model, close enough for a market signal.
    """
    try:
        career = fetch_player_full_career(player_name)
    except Exception:
        return {"service_years": 0, "current_team": "", "team_tenure": 0}
    if career.empty:
        return {"service_years": 0, "current_team": "", "team_tenure": 0}

    # Sort by season ascending (career data should already be sorted but be defensive).
    career = career.sort_values("Season").reset_index(drop=True)
    service = len(career)

    # Most recent season's team. If multi-team (TOT), use that as-is.
    last_team = str(career.iloc[-1]["Team"])

    # Tenure: walk backward, count consecutive seasons on last_team.
    tenure = 0
    for _, row in career.iloc[::-1].iterrows():
        if str(row["Team"]) == last_team:
            tenure += 1
        else:
            break

    return {
        "service_years": int(service),
        "current_team": last_team,
        "team_tenure": int(tenure),
    }


# ── Max-contract + supermax eligibility ────────────────────────────────────
# CBA-based max contract percentages by years of service, plus the
# "Designated" bumps that elite players unlock via All-NBA selections.

def get_max_contract_eligibility(player_name: str, current_season: str) -> dict:
    """Compute a player's CBA max-contract percentage and supermax eligibility.

    Standard max % by years of service:
        0-6 years:   25% of cap
        7-9 years:   30% of cap
        10+ years:   35% of cap

    Designated bumps (require qualifying All-NBA + tenure with current team):
        Designated Rookie Extension: 25% → 30% (for players entering year 5
            who've made All-NBA / DPOY / MVP recently AND are with the
            team that drafted them).
        Designated Veteran Extension (supermax): 30% → 35% (for vets with
            7+ years service who've made All-NBA recently AND are tenured
            with their team).

    Qualifying All-NBA = 1 selection in immediately preceding season
    OR 2 selections in the past 3 seasons. Both windows are measured from the
    last season actually PLAYED, which is not always `current_season` -- see
    last_completed_season.

    Returns:
        {
            "service_years":    int,
            "team_tenure":      int,
            "current_team":     str,
            "recent_all_nba":   list[dict] of selections in last 3 seasons,
            "qualifying":       bool, has qualifying All-NBA performance,
            "max_pct":          float, final % of cap they can earn,
            "supermax_tier":    str, "Designated Vet (35%)" / "Designated Rookie (30%)"
                                / "Max 35%" / "Max 30%" / "Max 25%",
        }
    """
    info = get_player_service_info(player_name)
    # get_all_nba_in_window's window INCLUDES the season it is anchored on, so
    # the anchor has to be the last season actually played. The CBA criteria
    # read "the most recent season", and the season being played has no All-NBA
    # teams to read: they are announced in May.
    #
    # Passing current_season straight through was correct only while SEASONS[0]
    # was the last complete season. They diverged on 2026-10-20, and from that
    # morning this asked about the UNPLAYED season and dropped the most recent
    # real one off the back of the 3-season window. Four players lost a 2025-26
    # All-NBA selection and with it the designated-rookie bump -- Duren,
    # Holmgren, Jalen Johnson, Wembanyama, each quietly 25% instead of 30% --
    # and Edwards and Maxey lost the Designated Vet 35%. Nothing raised: the
    # window simply came back empty, which is indistinguishable here from a
    # player who was never selected.
    anchor = last_completed_season(current_season)
    recent = get_all_nba_in_window(player_name, anchor, 3)
    immediate = get_all_nba_in_window(player_name, anchor, 1)
    qualifying = (len(immediate) >= 1) or (len(recent) >= 2)

    service = info["service_years"]
    tenure = info["team_tenure"]

    # Standard max % by service tier.
    if service <= 6:
        base_max = 0.25
        base_tier = "Max 25%"
    elif service <= 9:
        base_max = 0.30
        base_tier = "Max 30%"
    else:
        base_max = 0.35
        base_tier = "Max 35%"

    # Designated bumps require qualifying All-NBA + tenure with team.
    # Two cases to handle:
    #   - Young player still on rookie scale (Wemby year 3, tenure 3): only
    #     needs to have been with their drafting team since draft (tenure == service).
    #   - Older player (7+ yrs): needs tenure ≥ 4 as proxy for "tenured
    #     enough with current team" to qualify for Designated Vet.
    max_pct = base_max
    supermax_tier = base_tier
    if qualifying:
        # Designated Rookie path: under 7 yrs service AND with drafting team.
        # tenure ≥ min(service, 4) catches both "drafted-team rookies" and
        # "extension-year veterans (year 4-5) tenured with drafting team."
        if service <= 6 and tenure >= min(service, 4):
            max_pct = 0.30
            supermax_tier = "Designated Rookie (30%)"
        # Designated Vet path: 7+ yrs service AND tenured with current team.
        elif service >= 7 and tenure >= 4:
            max_pct = 0.35
            supermax_tier = "Designated Vet (35%)"

    return {
        "service_years":  service,
        "team_tenure":    tenure,
        "current_team":   info["current_team"],
        "recent_all_nba": recent,
        "qualifying":     qualifying,
        "max_pct":        max_pct,
        "supermax_tier":  supermax_tier,
    }


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_player_career_all_seasons(player_name: str, playoffs: bool = False) -> pd.DataFrame:
    """Return every season a player appears in raw data, regardless of minutes played.

    Uses per-season apply_rankings so score_rank reflects their true league rank
    that year.  No minutes threshold, injury years, cameo seasons all included.
    playoffs=True reads postseason caches instead of regular season.
    """
    # A career label ("Eddie Johnson (1981-99)") is one player, by his id; a
    # plain name two players carry, the latest of them.
    _career = career_of(player_name) or latest_career(player_name)
    if _career:
        player_name = _career[0]
    name_norm = normalize(player_name)
    frames: list[pd.DataFrame] = []
    for season in SEASONS:
        try:
            raw  = build_raw(season, playoffs)
            if raw.empty:
                continue
            if _career and "PLAYER_ID" in raw.columns:
                mask = pd.to_numeric(raw["PLAYER_ID"], errors="coerce") == _career[1]
            else:
                mask = raw["Player"].apply(normalize) == name_norm
            if not mask.any():
                continue
            ranked = apply_rankings(raw)
            row    = ranked[mask].copy()
            row["Season"] = season
            frames.append(row)
        except Exception:
            pass
    if not frames:
        return pd.DataFrame()
    combined = pd.concat(frames, ignore_index=True)
    combined["_season_year"] = combined["Season"].apply(lambda s: int(s.split("-")[0]))
    combined = combined.sort_values("_season_year").reset_index(drop=True)
    return combined


@st.cache_resource(ttl=3600, show_spinner=False)
def build_ranked_projected(season: str, playoffs: bool = False) -> pd.DataFrame:
    """Full pipeline, build_raw + apply_rankings + apply_projections, cached.

    Pass playoffs=True for postseason data (separate cache entry, separate
    on-disk parquet).

    NOTE: Uses @st.cache_resource (singleton, no copy on hit) instead of
    @st.cache_data. Callers MUST .copy() before mutating columns.
    """
    df = apply_projections(apply_rankings(build_raw(season, playoffs)))
    # data/team_corrections.csv, for the CURRENT regular season (gated inside).
    # Until 2026-12-03 only build_ranked_blended applied it, which was enough
    # while every correction was a zero-games player: such a man has no row in
    # this frame at all. Dejounte Murray and Jalen Green, traded for each other
    # on 2026-12-02, are the first LIVE rows corrected, and the stats feed keeps
    # their old teams until the league processes the trade. Without this,
    # Rankings, Team Analysis, Free Agent Class and the Contract Predictor (its
    # header, its suitors' incumbent and their payroll frame) put each man on
    # his old team while the homepage, the share card, /Rosters and the Trade
    # Machine said the new one. Applied AFTER rankings and projections, so only
    # the label moves; a playoff frame is history and is left alone.
    return df if playoffs else apply_team_corrections(df, season)


# How many minutes a player must have logged in the CURRENT season before the
# hub shows his current-season line instead of his last complete one.
#
# 0 means the hub is the current season: everyone who has played is on this
# season's numbers, and the handful who have not yet played keep their last
# season's row, visibly tagged with its year. Barrett set this on 2026-10-29
# after being shown the trade-off, which is real and worth restating: five
# games in, a per-game rate is a small sample, so the top of the board moves a
# lot from night to night. Raise this number to damp that; 500 restores the
# old behaviour of holding everyone on the last complete season until roughly
# mid-December.
#
# One knob, in one place, because the alternative is a season literal scattered
# across a dozen files, which is how this site has been bitten repeatedly.
BLEND_MIN_MINUTES = 0

# How many seasons the fallback above may walk back looking for one the player
# actually played. Four covers a player who missed three consecutive seasons,
# which is already past any real case, and bounds how many parquets a request
# can open. The walk is bounded by tracked_players() rather than by this
# number; see build_ranked_blended.
BLEND_WALKBACK_SEASONS = 4


def build_ranked_blended(season: str, min_minutes: int | None = None) -> pd.DataFrame:
    """The scored pool for a season too young to stand on its own.

    Early in a season a per-game rate over a handful of games is not a rating,
    it is noise. One game into 2026-27, on 2026-10-21, the current-season frame
    held 61 of ~524 players and its score range, -8.5 to 57.0, was WIDER than a
    whole 2025-26 season at -4.0 to 48.5, because the Barrett Score is
    calibrated to season-scale minutes. Paul George led the league at 57.0 on a
    single 38-point game, and Jokic, Doncic, Antetokounmpo, Curry and Durant
    were absent from the board entirely because their teams had not played.

    So a player carries his CURRENT-season row only once he clears
    min_minutes; until then he keeps the most recent season where he did, and
    `score_season` records which. Nobody disappears, and players graduate to
    live numbers on their own as minutes accumulate, with no second flip to
    remember.

    min_minutes defaults to BLEND_MIN_MINUTES, which Barrett set to 0 on
    2026-10-29: the hub is the current season, and only a player who has not
    played at all falls back. The paragraph above is still the argument for a
    HIGHER threshold, kept because it is the reason the knob exists and the
    thing to read before changing it back.

    A whole ROW moves together, score and salary, so each row stays internally
    consistent rather than pricing one season's production against another's
    salary. Ranks are then computed across the blended set.

    Names are matched through NameIndex, not a bare key: the current frame can
    come from BBRef while the prior one came from the NBA API, and those spell
    players differently ("Nicolas Claxton" against "Nic Claxton"). An exact
    match would list such a player TWICE, once from each season.
    """
    min_minutes = BLEND_MIN_MINUTES if min_minutes is None else min_minutes
    cur = build_raw(season)
    idx = SEASONS.index(season) if season in SEASONS else -1
    prior = SEASONS[idx + 1] if 0 <= idx < len(SEASONS) - 1 else None

    if not len(cur) and prior is None:
        return apply_projections(apply_rankings(cur))

    live = cur[cur["total_min"] >= min_minutes].copy() if len(cur) else cur.copy()
    if len(live):
        live["score_season"] = season
    frames = [live]

    # THE LAST SEASON HE ACTUALLY PLAYED, not "one season back".
    #
    # Barrett, 2026-11-19: "use current season data unless they literally
    # haven't played a single minute. In that case, use the last season where
    # they did play."
    #
    # This stopped at ONE season back, and the reason was sound as far as it
    # went: an unbounded walk padded the board with men whose last game was
    # years ago and who are mostly out of the league. Measured on 2026-11-19
    # against the committed frames, walking four seasons back UNGATED adds 271
    # rows (57 + 63 + 76 + 75) to a 471-row board, and 45 of the first 57 are
    # players this site has no record of at all.
    #
    # So the walk is GATED, not shortened. Gated on tracked_players() the same
    # walk adds ELEVEN rows and then terminates on its own: 2024-25 contributes
    # 11 (Ben Simmons and Orlando Robinson, both on rosters today, plus nine
    # free agents the site tracks) and 2023-24 and earlier contribute nothing.
    # Ben Simmons is the case that matters -- a rostered player, 51 games and
    # 22.0 MPG in 2024-25, who carried no score anywhere on the site.
    #
    # The FIRST season back is deliberately NOT gated. That is the shipped
    # "last complete season" basis the whole site is built around, and the FA
    # board needs those rows: 75 of the 128 it adds are free agents. Only the
    # deeper seasons are new, and only they need bounding.
    taken = NameIndex({n: True for n in live["Player"]}) if len(live) else NameIndex()
    tracked = None
    for depth, back in enumerate(
            SEASONS[idx + 1:idx + 1 + BLEND_WALKBACK_SEASONS] if idx >= 0 else []):
        # Never rebuild a fallback season on the request path. A historical
        # parquet is immutable, so build_raw just reads it; a MISSING one falls
        # through to a live network rebuild, and on Render /data need not hold
        # all 54 of them. The first season back keeps its old unconditional
        # call, so this change cannot alter what already ships.
        if depth and not _raw_disk_exists(back):
            continue
        try:
            old = build_raw(back)
        except Exception:                                    # never block
            continue
        if not len(old):
            continue
        fresh = [taken.get(n) is None for n in old["Player"]]
        if depth:
            if tracked is None:
                tracked = NameIndex({n: True for n in tracked_players()})
            fresh = [f and tracked.get(n) is not None
                     for f, n in zip(fresh, old["Player"])]
        # PRICED rows only. A finished season keeps a player no source priced,
        # at salary 0 (keeps_unpriced_players), and this board is value against
        # contract: it drops a player it cannot price, as the live season's own
        # build does. Carried, 2025-26's rebuilt board put 29 men on the
        # homepage at "$0.00M" and read each as a bargain (2026-12-11). Such a
        # player is not marked taken, so an older season that priced him can
        # still carry him, which is what happened before his row existed.
        fresh = [f and s > 0 for f, s in
                 zip(fresh, pd.to_numeric(old["salary"], errors="coerce").fillna(0))]
        keep = old[fresh].copy()
        if not len(keep):
            continue
        keep["score_season"] = back
        frames.append(keep)
        for n in keep["Player"]:
            taken.add(n, True)

    blended = pd.concat([f for f in frames if len(f)], ignore_index=True)
    # A carried row brings the team he played for THEN. Where that is no longer
    # where he plays, data/team_corrections.csv is the only source that can say
    # so, because the stats feed has no row for him to be fresh about. Applied
    # here, after the concat, so one call covers the live rows and every
    # fallback depth; gated to SEASONS[0] inside.
    blended = apply_team_corrections(blended, season)
    if not len(blended):
        return apply_projections(apply_rankings(blended))
    return apply_projections(apply_rankings(blended))


def apply_rankings(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    # Empty input (e.g. playoff data missing for a season) — return early
    # with the expected columns so downstream code (apply_projections,
    # apply_rankings consumers) can handle gracefully without KeyErrors.
    if df.empty:
        for col in ("score_rank", "salary_rank", "rank_diff"):
            df[col] = pd.Series(dtype=int)
        return df
    df["score_rank"]  = df["barrett_score"].rank(ascending=False, method="min").astype(int)
    salary = pd.to_numeric(df["salary"], errors="coerce")
    priced = salary.fillna(0) > 0
    if priced.all():
        df["salary_rank"] = salary.rank(ascending=False, method="min").astype(int)
        df["rank_diff"]   = df["salary_rank"] - df["score_rank"]
        return df
    # A finished season keeps players no source priced, at salary 0 = unknown
    # (keeps_unpriced_players). Their salary rank and rank gap are unknown
    # (NaN), and a priced player's gap compares him with the PRICED players
    # only, as apply_projections' ladder does. Ranked over everyone, the gap
    # counted every unpriced player above him: 1990-91's Duane Ferrell read
    # -174 ("overpaid", bold red) beside a market gap of -$0.40M (underpaid).
    df["salary_rank"] = salary.where(priced).rank(ascending=False, method="min")
    df["rank_diff"]   = df["salary_rank"] - df["barrett_score"].where(priced).rank(
        ascending=False, method="min")
    return df


def apply_projections(df: pd.DataFrame) -> pd.DataFrame:
    """Projected salary = the actual salary of whoever holds the same rank
    position by salary: the k-th best score is worth the k-th highest pay.

    Only PRICED players (salary > 0) make the ladder and are counted for k. A
    finished season keeps a player no source priced at salary 0
    (keeps_unpriced_players), and on the ladder those zeros were read as real
    pay: the bottom ranks of a season were "worth" $0, so Gordon Hayward's
    2017-18 read $29.7M overpaid and Dorian Finney-Smith's 2025-26 $12.7M
    (2026-12-11). An unpriced player still gets the market value of his score,
    but his value_diff is unknown (NaN), never a bargain he did not have:
    aggregates skip it, comparisons exclude it, and pages print a dash.

    With every row priced this is exactly the old rule, rank for rank.
    """
    df = df.copy()
    if df.empty:
        df["projected_salary"] = pd.Series(dtype=float)
        df["value_diff"]       = pd.Series(dtype=float)
        return df
    salary = pd.to_numeric(df["salary"], errors="coerce")
    priced = salary.fillna(0) > 0
    ladder = np.sort(salary[priced].to_numpy(dtype=float))[::-1]
    if not len(ladder):
        df["projected_salary"] = np.nan
        df["value_diff"] = np.nan
        return df
    # How many PRICED players score strictly higher: the rank among the priced
    # (method="min", as apply_rankings ranks), and for an unpriced player the
    # rung he would stand on.
    priced_scores = np.sort(df.loc[priced, "barrett_score"].to_numpy(dtype=float))
    above = len(priced_scores) - np.searchsorted(
        priced_scores, df["barrett_score"].to_numpy(dtype=float), side="right")
    df["projected_salary"] = ladder[np.minimum(above, len(ladder) - 1)].astype(float)
    df["value_diff"] = (salary - df["projected_salary"]).where(priced)  # positive = overpaid
    return df


def pick_is_tradeable(pk: dict) -> bool:
    """Can this ledger pick be put into a trade?

    Lives here, not in pages/Trade_Machine.py, because a predicate inside that
    page can only be tested by reading its source text -- and a source-text
    test passes on code that cannot execute. This one is imported and run.

    A pick is untradeable when it is FROZEN: the team keeps it (and it still
    covers that team's Stepien year) but cannot move it until the freeze lifts.

    This used to be decided by scanning the row's `notes` prose for the words
    frozen / untradeable / untradable, which made an English sentence
    load-bearing and inverted two Suns picks for months: PHX 2032 is frozen per
    two trackers but had no row at all, so it was offered as a clean own pick,
    while PHX 2033 -- clean, and held by Charlotte -- was dropped from
    Charlotte's tradeable list because its notes MENTIONED the 2032 freeze. A
    remark about one pick disabled a different one. The flag is now a column,
    so prose can describe a freeze without enforcing one, and a freeze has to
    be declared to be enforced.

    Forfeited picks never reach here: the builder leaves them out of `controls`
    entirely, because they are not picks anybody holds.
    """
    return not pk.get("frozen")


def pick_guarantee(pk: dict):
    """Does THIS pick reach whoever holds it as a first of its own, in every
    branch? Tri-state.

    True / False when the ledger declares an answer, None when it does not and
    the caller should fall back to inferring from `protection`.

    A question about the ROW, not the team (2026-12-02). The Stepien check
    counts covering firsts per year (`covered_count`), so a yes adds one first
    to its year. Never answer yes because the holder ends the draft with some
    OTHER first: a protected pick that may not convey stays a no even when its
    holder keeps its own first, or the count holds two firsts where one is
    certain and a trade that can leave the team empty reads as legal.

    IT RETURNS A REAL TRI-STATE, NOT THE RAW COLUMN, because the raw column is
    a string and the browser is the second consumer: "0" is TRUTHY in
    JavaScript. Handing the CSV value straight through would make every
    explicit zero read as a guarantee on the client while reading as a denial
    on the server -- the two halves of the Stepien check disagreeing, silently,
    in the direction that permits an illegal trade.

    Shared rather than duplicated because there are three call sites now (the
    builder's coverage pass, the Trade Machine payload, and the JS port via
    that payload) and the previous shared-rule bug in this codebase was exactly
    this shape: two readers of one fact, agreeing on most inputs.
    """
    v = (pk.get("guaranteed_first") or "")
    v = v.strip().lower() if isinstance(v, str) else v
    if v in (True, "1", "true", "yes"):
        return True
    if v in (False, "0", "false", "no") and v != "":
        return False
    return None


def held_swap_rights(ledger_teams: dict) -> list:
    """Every first-round swap right in the pick ledger, as (holder, pick) pairs.

    `ledger_teams` is cache/pick_ledger.json's "teams" mapping. `pick` is the
    SWAPPED pick's row (its origin is the team whose first the holder can take).

    swap_with names the COUNTERPARTY, not the holder: two-team swaps are often
    recorded on both origins' rows, and reading swap_with as the holder once
    flipped the Kessler swaps. Resolution order: an explicit swap_holder wins;
    a single-sided swap_with means that team holds the right; a reciprocal
    recording with no explicit holder yields nothing. A holder equal to the
    pick's own origin is that team holding a right over OTHER picks, recorded
    on its own row, and is not a right over itself.

    Lives here rather than in pages/Trade_Machine.py so tests can call the
    same code the page runs instead of re-implementing it.
    """
    codes = set(ledger_teams)
    rows = [p for led in ledger_teams.values() for p in led.get("controls", [])]
    recorded = {(p["origin"], p["year"]): (p.get("swap_with") or "").strip()
                for p in rows
                if p.get("round", 1) == 1 and p["controlled_by"] == p["origin"]}
    out = []
    for p in rows:
        if p["controlled_by"] != p["origin"] or p.get("round", 1) != 1:
            continue
        sw = (p.get("swap_with") or "").strip()
        holder = (p.get("swap_holder") or "").strip()
        if not holder and sw in codes and sw != p["origin"]:
            holder = "" if recorded.get((sw, p["year"])) == p["origin"] else sw
        if holder in codes and holder != p["origin"]:
            out.append((holder, p))
    return out


def swap_right_folds(ledger_teams: dict, holder: str, year) -> bool:
    """Is a swap right held by `holder` in `year` part of the holder's own pick?

    A team holding the right to swap its first for another team's does not
    own two assets: it will make ONE pick, the better of the two. Barrett
    (2026-12-02): "it doesn't really make sense to have 2 objects representing
    the same asset", after the Trade Machine showed San Antonio a "2028 BOS
    swap" card beside its own 2028 first. So whenever the holder still
    controls a tradeable first of its own that year, the right is folded into
    that card (titled by every team in its terms, "2028 BOS/SAS 1st Swap
    (Best)"; before 2026-12-02 by the counterparty alone) and no
    separate swap-right card is emitted. Only a holder WITHOUT its own pick
    that year still gets a standalone swap-right card.
    """
    return any(
        p["origin"] == holder and p.get("round", 1) == 1
        and str(p["year"]) == str(year) and pick_is_tradeable(p)
        for p in ledger_teams.get(holder, {}).get("controls", []))


def fold_pick_debts(picks: list) -> list:
    """One card per ROLLING DEBT instead of one per year it might convey in.

    Denver owes OKC two firsts, each top-5 protected and rolling forward a year
    when protected, so the ledger holds four year-slots (2027-2030) for two
    assets. Shown one card per slot, a mock trader could trade the same debt
    twice and could not tell what OKC is actually owed (Barrett, 2026-12-02:
    "the conditional stuff isn't clear"). Rows sharing a `debt` id collapse into
    the one row that carries a `span`, which gains `years`: every year-slot it
    stands for, so an old share link naming any of them still finds it.
    """
    groups: dict = {}
    for p in picks:
        d = (p.get("debt") or "").strip()
        if d:
            groups.setdefault(d, []).append(p)
    out = []
    for p in picks:
        d = (p.get("debt") or "").strip()
        if not d:
            out.append(p)
        elif (p.get("span") or "").strip():
            out.append(dict(p, years=sorted(int(x["year"]) for x in groups[d])))
    return out


def trade_signing(row: dict) -> tuple:
    """(signed_date, signed_via) for the Trade Machine's recently-signed rule,
    from one data/real_signings_2026.csv row; (None, "standard") when the row
    puts no free-agent wait on the player.

    signed_date there is the MONTH a deal was reported (YYYY-MM); the engine
    needs a day, so a month becomes its 1st. A free-agent signing (resign,
    ufa, rfa, new, unknown) waits for the later of Dec 15 and three months
    after signing, and a re-signing goes through Bird rights. An EXTENSION is
    not a free-agent signing: it was signed while the old deal still ran, so
    the Dec 15 rule never applies. Until 2026-12-03 four June extensions were
    typed "resign" here (Zach Collins, Robert Williams III, Kristaps
    Porzingis, Julian Champagnie) and the site refused to trade any of them
    until Dec 15 (Barrett: "double check this", on Collins' card). An
    extension that breaks the extend-and-trade limits waits six months
    instead, and this row type cannot say so: that player's day comes from
    data/special_trade_dates_2026_27.csv (special_trade_dates), whose row
    outranks this one on the page.
    """
    t = (row.get("type") or "").strip().lower()
    d = (row.get("signed_date") or "").strip()
    if not d or t == "extension":
        return None, "standard"
    return (d + "-01" if len(d) == 7 else d), ("bird_resign" if t == "resign" else "standard")


def today_et(now=None) -> str:
    """Today on the NBA's calendar (US Eastern), as YYYY-MM-DD.

    The league's dates are Eastern: the Dec 15 and Jan 15 trade dates open at
    midnight in New York. Render runs on UTC, where the date turns over at
    7 PM Eastern in winter, so date.today() there treats a Dec 14 evening trade
    as a Dec 15 one. Call it per request: a module-level value read inside a
    st.cache_data function is frozen for the life of the server process,
    because the cache keys on the function's source and its arguments, never
    on the globals it reads. Pass the date in as an argument instead. `now` is
    for tests: an aware datetime.
    """
    from zoneinfo import ZoneInfo
    now = now or _dt.datetime.now(_dt.timezone.utc)
    return now.astimezone(ZoneInfo("America/New_York")).date().isoformat()


def trade_exception_live(expires, today: str) -> bool:
    """Whether a traded-player exception can still be used on `today`.

    An exception lasts one year from the trade that created it. The `expires`
    column of data/trade_exceptions_2026_27.csv is that anniversary, and the
    exception counts as usable through it; a row with no expiry is kept.
    /Rosters always applied this. The Trade Machine applied no expiry at all
    until 2026-12-06: ATL's $4.50M Kobe Bufkin exception expired 2026-09-16,
    and the engine still let Atlanta absorb salary into it.
    """
    exp = (expires or "").strip()
    return not exp or exp >= today


def roster_money(rows, dead=()) -> dict:
    """A team's money totals for /Rosters, each summed ONCE from unrounded parts.

    `rows` is one (kind, salary_M, value_M or None) per roster row, as read:
    the master roster's salary and the model value, before any rounding for
    display. `dead` is the team's dead-money charges in $M, as
    data/dead_money_<season>.csv writes them. Only standard contracts count
    toward signed salary and the surplus. A standard contract the model cannot
    price stays out of BOTH sides of the surplus (pages/Rosters.py says why).

    Nothing is rounded but the results, and those only to six places ($1), the
    Trade Machine's `committed` convention, so the page rounds once, for
    display. It used to round each part to $0.1M and then add the rounded
    parts. Portland's $193.36M on the roster plus $0.27M dead printed $193.7M
    against a real $193.63M (2026-12-27), and every verdict read off payroll
    (over the cap, the tax line, an apron, a hard-cap conflict) compared a
    number rounded to $0.1M with lines the CBA sets to the thousand ($200.428M).
    """
    std = [(float(s or 0.0), v) for k, s, v in rows if k == "standard"]
    signed = sum(s for s, _ in std)
    dead_total = sum(float(d or 0.0) for d in dead)
    priced = [(s, float(v)) for s, v in std if v is not None]
    pay_priced = sum(s for s, _ in priced)
    value_total = sum(v for _, v in priced)
    unpriced = [s for s, v in std if v is None]

    def dollar(v):
        return round(v, 6)

    return {
        "payroll": dollar(signed + dead_total),
        "pay_signed": dollar(signed),
        "dead": dollar(dead_total),
        "value_total": dollar(value_total),
        "pay_priced": dollar(pay_priced),
        "surplus": dollar(value_total - pay_priced),
        "unpriced_n": len(unpriced),
        "unpriced_salary": dollar(sum(unpriced)),
    }


def js_tenths(v) -> str:
    """`v` to one decimal place, exactly as JavaScript's toFixed(1) prints it.

    For server-rendered text that sits beside a component formatting with
    toFixed, so the two never disagree. Python's own "{:.1f}" rounds a tie to
    even and toFixed rounds it up, both on the float's exact binary value:
    a payroll of exactly $165.25M prints 165.2 in Python and 165.3 in the
    browser. Decimal(v) is that exact binary value, so ROUND_HALF_UP on it is
    toFixed: a tie goes away from zero, for negatives too, because toFixed
    rounds the magnitude and then prints the sign.
    """
    from decimal import Decimal, ROUND_HALF_UP
    return str(Decimal(float(v)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


# The CBA's January 15 trade rule, for the contract season the Trade Machine
# runs on (see jan15_raises). A season file: data/real_signings_2026.csv's
# counterpart.
JAN15_RULE_CSV = "jan15_trade_rule_2026_27.csv"

# Players acquired by trade in the league year the Trade Machine runs on, with
# each trade's official date: the engine's two-month aggregation freeze
# (trade_rules._frozen_at / _match_plan). Another league-year file:
# docs/season_rollover.md says what the next one starts with.
TRADE_ACQUISITIONS_CSV = "trade_acquisitions_2026_27.csv"

# Hoops Rumors' "Special Trade Eligibility Dates" for the league year the Trade
# Machine runs on: the players whose first trade date the signings file cannot
# be counted on for (see special_trade_dates). Another league-year file.
SPECIAL_TRADE_DATES_CSV = "special_trade_dates_2026_27.csv"

# a row's `kind` -> the engine's signed_via (trade_rules._tradeable_from)
_SPECIAL_KINDS = {"extension": "extension", "signing": "standard"}


def special_trade_dates(rows) -> dict:
    """{team: NameIndex(player -> {"date": ISO day signed, "via": signed_via})}
    from data/special_trade_dates_2026_27.csv, for the Trade Machine.

    data/real_signings_2026.csv is the free-agency accuracy file. It cannot
    date a VETERAN EXTENSION over the extend-and-trade limits, which bars a
    trade for six months from the day it is signed (kind `extension`; spec
    7.7(c); trade_signing gives an extension no date), and it does not carry
    every free agent signed in season, whose three months run past Dec 15
    (kind `signing`; it dates Porter Jr., Vincent, Thomas, and since
    2026-12-21 Peterson and Wesley, not Jaden Bradley's conversion; a row here
    outranks it either way). Until 2026-12-21 the extension rule
    was in neither engine, and the site called Saddiq Bey to the Lakers a
    trade that works (Barrett, with Hoops Rumors' date: he cannot be traded
    until 2027-03-17). The file is Hoops Rumors' list, each row with the exact
    day signed, from which the engine computes the date, and `until`, the day
    it must reach: Hoops Rumors' own where it prints one, else the CBA's from
    `signed` (tests/test_special_trade_dates.py holds the engine to every
    `until` and pins which rows are which). A listed player's row outranks his
    real_signings row on the page.

    Read newest row first, because NameIndex keeps the first value it is given;
    a row of another kind, or whose day is not ISO (the browser compares dates
    as text), is skipped, and the tests fail on either.
    """
    out: dict = {}
    for r in reversed(list(rows)):
        team, name = (r.get("team") or "").strip(), (r.get("player") or "").strip()
        via = _SPECIAL_KINDS.get((r.get("kind") or "").strip().lower())
        when = (r.get("signed") or "").strip()
        if not (team and name and via and when):
            continue
        try:
            if _dt.date.fromisoformat(when).isoformat() != when:
                continue
        except ValueError:
            continue
        out.setdefault(team, NameIndex()).add(name, {"date": when, "via": via})
    return out


# Players no trade may send in the league year the Trade Machine runs on: a
# league ruling, not a date (see untradeable_players). Another league-year file.
UNTRADEABLE_CSV = "untradeable_2026_27.csv"


def untradeable_players(rows) -> dict:
    """{team: NameIndex(player -> cite)} from data/untradeable_2026_27.csv: the
    players the Trade Machine refuses to send in any trade this season, each
    with the line printed under the refusal (TradePlayer.untradeable; spec 7.9).

    A league ruling, which no date lifts. The NBA's 2026-12-19 ruling bars
    Milwaukee from trading Gary Trent Jr.'s amended contract at all, yet he is
    on the Jan 15 list, so until 2026-12-24 both engines offered him from
    2027-01-15 (Barrett: "fix all of those"). A row without a team, player or
    cite is skipped, and tests/test_untradeable.py fails on one.
    """
    out: dict = {}
    for r in rows:
        team, name = (r.get("team") or "").strip(), (r.get("player") or "").strip()
        cite = (r.get("cite") or "").strip()
        if team and name and cite:
            out.setdefault(team, NameIndex()).add(name, cite)
    return out


def jan15_raises(rule_rows, signing_rows) -> dict:
    """{team: NameIndex(player -> first-year raise in percent)} for every
    player under the CBA's January 15 trade rule (Art. VII 8(d)(iii)).

    A re-signed player waits until the later of three months and Jan 15,
    instead of Dec 15, when ALL hold: he re-signed with his previous team;
    the team was over the cap afterwards and used Bird or Early Bird rights;
    the salary is above the minimum; the first-year raise is above 20%.
    real_signings cannot see the first three, so `rule_rows`
    (data/jan15_trade_rule_2026_27.csv) is the Hoops Rumors list of who meets
    them. Each row carries the player's 2025-26 salary (prior_M), and the raise
    is computed from it and real_signings' yr1_M, so the engine gets a real
    number. Until 2026-12-06 the page sent no raise at all, and
    trade_rules.check_player_eligibility's Jan 15 branch could never fire.

    A row whose player has no signing row for the same team, or whose prior
    salary is missing, yields nothing. tests/test_trade_machine_dates.py fails
    on that, and on any raise of 20% or less, because either means the file
    and the signings disagree.
    """
    yr1: dict = {}
    for r in signing_rows:
        team, name = (r.get("team") or "").strip(), (r.get("player") or "").strip()
        if team and name and (r.get("yr1_M") or "").strip():
            yr1.setdefault(team, NameIndex()).add(name, float(r["yr1_M"]))
    out: dict = {}
    for r in rule_rows:
        team, name = (r.get("team") or "").strip(), (r.get("player") or "").strip()
        y = (yr1.get(team) or NameIndex()).get(name)
        prior = float((r.get("prior_M") or "0").strip() or 0)
        if y is not None and prior > 0:
            out.setdefault(team, NameIndex()).add(name, round((y / prior - 1) * 100, 1))
    return out


def pick_card_order(p: dict) -> tuple:
    """Sort key for a team's tradeable pick cards on the Trade Machine: by
    year, firsts before seconds within a year, then team code. Barrett,
    2026-12-02: "a 2027 1st round pick should always be first, then 27 2nds,
    then 28 1sts, then 28 2nds". The key used to be (year, team, round), so
    the Knicks showed "2028 BOS 2nd" above their own 2028 first. A rolling
    debt sorts by its first year; a missing round is a first."""
    return (int(p["year"]), int(p.get("round") or 1), p["origin"])


def owed_cards(ledger_teams: dict) -> dict:
    """{team: [locked card, ...]} for picks a team keeps only if protected.

    A protected pick is listed under its RECIPIENT (Barrett's convention A), so
    the team that keeps it inside the protected range saw nothing at all:
    Denver's panel showed no 2027-2030 firsts and no reason. Each row with a
    `keeper` now also yields a locked card on that team's panel, "Owed to
    <holder>", worded from the keeper's side. A rolling debt yields one card,
    from the row that stands for it. These cards cannot be traded.
    """
    out: dict = {}
    for led in ledger_teams.values():
        for p in led.get("controls", []):
            keeper = (p.get("keeper") or "").strip()
            if not keeper or not pick_is_tradeable(p):
                continue
            if (p.get("debt") or "").strip() and not (p.get("span") or "").strip():
                continue
            out.setdefault(keeper, []).append({
                "year": p["year"], "origin": p["origin"], "round": p.get("round", 1),
                "owed_to": p["controlled_by"], "card": (p.get("owed") or "").strip(),
                "span": (p.get("span") or "").strip()})
    for cards in out.values():
        cards.sort(key=lambda c: (int(c["year"]), c.get("round", 1), c["origin"]))
    return out


_CLAIM_CLAUSE = re.compile(r"^to ([A-Z]{3}) ((?:if|at) .+)$")
# "else LAL 2027 2nd", or a list, "else MEM 2029 2nd and BKN 2031 2nd": a
# protected pick can be backed by more than one pick (BKN keeps the NYK 2027
# 1st at 1-16 and sends NOP both, Hoops Rumors 2026-12-11). The old reader
# took only the first, which would leave the second as a claim card of its
# own beside the card that already promises it.
_ELSE_LIST = re.compile(r"\belse ([A-Z]{3} \d{4} (?:1st|2nd)(?: and [A-Z]{3} \d{4} (?:1st|2nd))*)\b")


def else_picks(card: str) -> list:
    """[(origin, year, round), ...] every pick a card's "else" clauses name."""
    return [(m.group(1), int(m.group(2)), _rnd(m.group(3)))
            for lst in _ELSE_LIST.finditer(card or "")
            for m in re.finditer(r"([A-Z]{3}) (\d{4}) (1st|2nd)", lst.group(1))]
_LANDS_PICK = re.compile(r"\b([A-Z]{3}) (\d{4}) (1st|2nd) lands\b")
_AT_RANGE = re.compile(r"^at (\d+)-(\d+)$")


def _rnd(word: str) -> int:
    return 1 if word == "1st" else 2


def _kept_range(cond: str, rnd: int) -> str:
    """The slots a claim's HOLDER keeps, when the claim is a range at one end
    of the round: "at 17-30" on a first gives "1-16", "at 56-60" on a second
    gives "31-55". That kept range IS the pick's protection, seen from the team
    that gets the pick everywhere else. "" when the condition is about another
    pick ("if SAS 2027 1st lands 1-16"), or the claim is the whole round or its
    middle (what the holder keeps would then be nothing, or two ranges)."""
    m = _AT_RANGE.match(cond.strip())
    if not m:
        return ""
    lo, hi = int(m.group(1)), int(m.group(2))
    first, last = (1, 30) if rnd == 1 else (31, 60)
    if not first <= lo <= hi <= last or (lo, hi) == (first, last):
        return ""
    if hi == last:
        a, b = first, lo - 1
    elif lo == first:
        a, b = hi + 1, last
    else:
        return ""
    return f"No. {a}" if a == b else f"{a}-{b}"


def all_claims(ledger_teams: dict) -> dict:
    """{team: [claim, ...]}: every pick a team gets only in some branch while
    ANOTHER team holds it today, read off the holder's uniform card.

    A contingent transfer stays with its present holder (OKC is owed San
    Antonio's 2027 first if it lands 17-30, but Sacramento holds the row), so
    the claim lives only in the holder's card: a clause "to OKC at 17-30". The
    rows of a folded debt and the pick's own origin are skipped: the origin
    getting its pick back is what its "Owed to" card already says.
    """
    out: dict = {}
    for led in ledger_teams.values():
        for p in led.get("controls", []):
            if not pick_is_tradeable(p) or (p.get("debt") or "").strip():
                continue
            for clause in (p.get("card") or "").split("; "):
                m = _CLAIM_CLAUSE.match(clause.strip())
                if not m:
                    continue
                team = m.group(1)
                if team in (p["controlled_by"], p["origin"]):
                    continue
                out.setdefault(team, []).append({
                    "year": p["year"], "origin": p["origin"], "round": p.get("round", 1),
                    "from": p["controlled_by"], "cond": m.group(2),
                    "card": f"from {p['controlled_by']} {m.group(2)}"})
    for cards in out.values():
        cards.sort(key=lambda c: (int(c["year"]), c.get("round", 1), c["origin"]))
    return out


def claim_cards(ledger_teams: dict) -> dict:
    """{team: [pick entry, ...]}: the claims a team can TRADE.

    Barrett, 2026-12-02: "you cant trade claims?" In the NBA a claim is an
    asset, but most of ours are not separate ones: they are the BACKUP half of
    a protected pick the claimant already holds (Memphis gets the Lakers' 2027
    2nd only if the Lakers' 1st lands 1-4, and its "2027 LAL 1st" card says
    "else LAL 2027 2nd"). A backup moves with that card, so it gets no card of
    its own. Backups of another claim (OKC's two 2027 2nds if San Antonio's
    first lands 1-16) are folded into that claim's line. What is left stands
    alone and is tradeable like any pick, never Stepien credit (it may never
    convey).

    It is also WORDED like any pick (Barrett, 2026-12-02: "isn't protected more
    accurate than claim?"). A claim on a range at one end of the pick's own
    round is a protected pick seen from the claimant, so it reads the way every
    protected card reads: OKC's "2027 SAS 1st (Protected) / protected 1-16;
    else CHA 2027 2nd and SAC 2027 2nd" (Sacramento holds it and keeps 1-16);
    LAC's "2030 DET 2nd (Protected) / protected 31-55" (the source's own words:
    "top-55 protected"). Anything else is kind conditional and names the
    holder ("from MIA at 5-10"). There is no "(Claim)" tag.
    """
    raw = all_claims(ledger_teams)
    out: dict = {}
    for team, claims in raw.items():
        promised = {k for p in fold_pick_debts(ledger_teams.get(team, {}).get("controls", []))
                    for k in else_picks(p.get("card"))}
        mine = {(c["origin"], int(c["year"]), c["round"]) for c in claims}
        mains, backups = [], {}
        for c in claims:
            key = (c["origin"], int(c["year"]), c["round"])
            if key in promised:
                continue                                  # rides on a card it holds
            ref = _LANDS_PICK.search(c["cond"])
            rk = (ref.group(1), int(ref.group(2)), _rnd(ref.group(3))) if ref else None
            if rk and rk != key and rk in mine:
                backups.setdefault(rk, []).append(c)      # rides on another claim
                continue
            mains.append(c)
        for c in mains:
            key = (c["origin"], int(c["year"]), c["round"])
            kept = _kept_range(c["cond"], c["round"])
            line = f"protected {kept}" if kept else c["card"]
            extra = sorted(backups.get(key, []), key=lambda b: (b["origin"], int(b["year"])))
            if extra:
                line += "; else " + " and ".join(
                    f"{b['origin']} {b['year']} {'1st' if b['round'] == 1 else '2nd'}" for b in extra)
            out.setdefault(team, []).append({
                "year": c["year"], "origin": c["origin"], "round": c["round"],
                "from": c["from"], "card": line, "protection": line,
                "kind": "protected" if kept else "conditional",
                "claim": True, "guaranteed": False})
    return out
