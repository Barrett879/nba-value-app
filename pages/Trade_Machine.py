"""Trade Machine: Fanspo-style interactive trade builder.

Pick teams, see full rosters as cards, and drag players/picks between teams
(or use the arrow buttons -- also the touch path). Verdicts render instantly:
the 2023-CBA rules engine runs IN THE BROWSER as a line-for-line JS port of
trade_rules.py. Parity vectors exported from the verified Python engine
(scripts/export_trade_vectors.py) execute on every load; any divergence shows
a loud red banner instead of silently wrong verdicts.

All data is precomputed JSON injected at render -- no request-path model work.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import csv
import datetime as _dt
import json
import re

import streamlit as st
import streamlit.components.v1 as components

from utils import (NameIndex, SEASONS, TEAM_CONFERENCE, TEAM_HEX, TEAM_HEX_2,
                   NBA_DIVISIONS, JAN15_RULE_CSV, TRADE_ACQUISITIONS_CSV,
                   SPECIAL_TRADE_DATES_CSV, special_trade_dates, season_line,
                   UNTRADEABLE_CSV, untradeable_players,
                   _headshot_id_map, fetch_dlebron,
                   display_name, display_position, position_override_index, render_nav,
                   render_page_chrome, script_json, _bootstrap_warm,
                   pick_is_tradeable, pick_guarantee, held_swap_rights,
                   swap_right_folds, fold_pick_debts, owed_cards,
                   claim_cards, pick_card_order, trade_signing,
                   today_et, trade_exception_live, jan15_raises,
                   free_agent_rights_today, master_roster_positions)

st.set_page_config(page_title="Trade Machine", page_icon="static/favicon.svg", layout="wide")
render_page_chrome()
_bootstrap_warm()
render_nav("Trade Machine")

_ROOT = Path(__file__).parent.parent
# The engine's ONLY clock. A frozen literal here meant every trade was judged as
# if it were July: the offseason roster limit (21) applied all season instead of
# 15, sign-and-trades never closed, and the Dec-15 / Jan-15 freezes never bound.
# It is read per request and handed to _payload() as an ARGUMENT. Until
# 2026-12-06 the cached _payload() read this global instead, and st.cache_data
# keys on a function's source and arguments, never on the globals it reads, so
# the date froze at whatever day the server process started: a night without
# a push would have held the Dec 15 unlock back a day. Eastern, not the
# server's UTC (utils.today_et).
_TODAY = today_et()

st.title("Trade Machine")
# No "(on a phone, tap one)" after "between them": Barrett had it removed on
# 2026-12-10. Tapping a card on a phone still opens its move menu.
st.caption(
    "Pick two to four teams, then drag players and picks between them to "
    "simulate potential trades. Rosters are the real 2026-27 books."
)


# Keyed on the date, so each day builds its own payload once; two entries hold
# today and the day being replaced while requests straddle midnight.
@st.cache_data(show_spinner=False, max_entries=2)
def _payload(today: str) -> str:
    teams_raw = json.loads((_ROOT / "cache" / "team_pages.json").read_text())["teams"]
    # ONE FILE DECIDES A POSITION, AND IT IS READ HERE, NOT BAKED IN.
    #
    # team_pages.json IS built with data/position_overrides.csv applied -- but
    # only once a night. This page read the baked value and nothing else, so
    # after a position change /Rosters showed the new column immediately and
    # this page showed the old one until the next rebuild. Barrett found it on
    # a card reading "SG" for Mikel Brown Jr. the day his row was set to PG/SG,
    # and it would have reopened on every position change.
    #
    # utils.position_overrides' own docstring records the same failure one
    # round earlier: on 2026-11-13 the board and Rosters applied the file while
    # Rankings, Free Agent Class and Team Analysis did not, and 39 of 45
    # overridden players read one position on the board and another on
    # Rankings. The artifact's value is a DEFAULT; the live file always wins.
    _posov = position_override_index()
    # Positions from the LIVE roster file, as /Rosters and Redraft read them,
    # not team_pages.json's nightly copy: a corrected position reached the
    # Trade Machine a night after the other two (2026-12-11, sixteen rows).
    _rpos = master_roster_positions()
    ledger = json.loads((_ROOT / "cache" / "pick_ledger.json").read_text())["teams"]
    vectors = json.loads((_ROOT / "cache" / "trade_vectors.json").read_text())
    cfg = {k: v for k, v in json.loads(
        (_ROOT / "data" / "cba_config_2026_27.json").read_text()).items()
        if not k.startswith("_")}
    # name-tolerant lookups: the roster feed and the stats feed disagree on
    # "C.J." vs "CJ", "Nic" vs "Nicolas", "Jimmy Butler" vs "Jimmy Butler III",
    # which otherwise costs those players their headshot and their box line
    heads = NameIndex(_headshot_id_map())
    # The per-game line + D-LEBRON shown on cards in 2- and 3-team trades.
    #
    # The line follows the SAME season as the Barrett score beside it: the
    # current one for anyone who has played, his last complete season for
    # anyone who has not, tagged with the year. That is the BLEND_MIN_MINUTES
    # = 0 rule Barrett set on 2026-10-29, and the decision is read from
    # team_pages' own bs_yr rather than taken again here, so one card can
    # never show a current score next to a prior-season stat line.
    #
    # It used to be SEASONS[1] for everybody. "Put the whole site on the
    # current season" (19a2973) rewrote the caption on this page and missed
    # the line the caption describes, so a card carried a 2026-27 salary and
    # score against a 2025-26 stat line with nothing saying so.
    import pandas as pd
    _PRIOR = SEASONS[1]                           # derived: the last complete season
    _box_prior, _box_cur = NameIndex(), NameIndex()
    try:
        _ls = pd.read_parquet(
            _ROOT / "cache" / f"league_stats_{_PRIOR.replace('-', '_')}.parquet")
        _dl = fetch_dlebron(_PRIOR)
        for _r in _ls.itertuples():
            _box_prior.add(_r.PLAYER_NAME, {
                "ppg": round(float(_r.PTS), 1), "apg": round(float(_r.AST), 1),
                "rpg": round(float(_r.REB), 1),
                "dl": (round(float(_dl[_r.PLAYER_ID]), 1)
                       if _dl.get(_r.PLAYER_ID) else None)})
    except Exception:
        pass
    # Current season from the COMMITTED artifact, never fetch_league_stats:
    # this is a request path, and on Render the live season is exactly the one
    # with no league_stats parquet, so the live call returns {} and the line
    # silently disappears. The version literal below is registered in
    # nightly.py's VERSIONED under per_game, which is what stops the next
    # bump leaving this reader opening a file nobody writes any more.
    try:
        _art = _ROOT / "cache" / f"per_game_{SEASONS[0].replace('-', '_')}_v61.json"
        for _nm, _d in (json.loads(_art.read_text()).get("values") or {}).items():
            _box_cur.add(_nm, {"ppg": round(float(_d["PTS"]), 1),
                               "apg": round(float(_d["AST"]), 1),
                               "rpg": round(float(_d["REB"]), 1)})
    except Exception:
        pass

    def _card_line(name: str, bs_yr) -> dict:
        """ppg/apg/rpg for the season this card's score is on, plus D-LEBRON.

        bs_yr is team_pages' tag: None means the blend scored him on the
        current season, anything else names the season he fell back to.

        D-LEBRON is a full-season third-party metric with no current-season
        values at all (fetch_dlebron returns 0 entries for a live season), so
        it is always the prior season for everybody. A constant true of all
        400 cards is said once in the page caption instead of tagged on each.

        The rule itself is utils.season_line, shared with Rosters since
        2026-12-10 (Rosters had printed last season's line for everybody).
        """
        return season_line(_box_prior.get(name), _box_cur.get(name), bs_yr, _PRIOR)
    # verified master list of 2026-27 hard caps (apron caps triggered by
    # offseason mechanics); missing file or team = not hard-capped
    hard_caps = {}
    hc_path = _ROOT / "data" / "hard_caps_2026_27.csv"
    if hc_path.exists():
        with hc_path.open() as f:
            for r in csv.DictReader(x for x in f if not x.lstrip().startswith("#")):
                if r.get("team") and r.get("cap", "").strip() in ("apron1", "apron2"):
                    hard_caps[r["team"].strip()] = {
                        "cap": r["cap"].strip(),
                        "why": (r.get("trigger") or "").strip()}
    # Published apron-basis team salary where a source gives one. READ AS TEXT
    # ONLY: the apron-2 note text in the engine, and the trade summary's
    # "Apron basis" line and verdict wording. Never summed into
    # payroll/committed and never compared against a hard cap --
    # data/apron_salaries_2026_27.csv says at length why.
    apron_sal = {}
    ap_path = _ROOT / "data" / "apron_salaries_2026_27.csv"
    if ap_path.exists():
        with ap_path.open() as f:
            for r in csv.DictReader(x for x in f if not x.lstrip().startswith("#")):
                try:
                    apron_sal[r["team"].strip()] = float(r["apron_M"])
                except (KeyError, TypeError, ValueError):
                    continue
    # Cash already sent and received in trades this league year, two separate
    # $8.495M limits (CBA Art. VII 8(a)); kept by hand from Hoops Rumors'
    # tracker. Missing file or team = none. Until 2026-12-15 the page started
    # every team at $0 sent and the engine never checked the receiving side.
    cash_ytd = {}
    cash_path = _ROOT / "data" / "trade_cash_2026_27.csv"
    if cash_path.exists():
        with cash_path.open(encoding="utf-8") as f:
            for r in csv.DictReader(x for x in f if not x.lstrip().startswith("#")):
                try:
                    cash_ytd[r["team"].strip()] = (float(r["sent_M"]), float(r["received_M"]))
                except (KeyError, TypeError, ValueError, AttributeError):
                    continue
    # picks each team keeps only inside a protected range, listed under the
    # recipient in the ledger: shown to the keeper as locked "Owed to" cards
    owed = owed_cards(ledger)
    # ...and the mirror: claims a team can trade, picks it gets only in some
    # branch while another team holds them today (utils.claim_cards). Backup
    # claims ride on the protected pick they back up and get no card.
    claims = claim_cards(ledger)
    # verified master list of outstanding traded-player exceptions; shown as
    # info on team panels (verdicts do not model TPE absorption yet)
    tpes = {}
    tpe_path = _ROOT / "data" / "trade_exceptions_2026_27.csv"
    if tpe_path.exists():
        with tpe_path.open() as f:
            for r in csv.DictReader(x for x in f if not x.lstrip().startswith("#")):
                # An expired exception is gone (utils.trade_exception_live, the
                # rule /Rosters applies). Without this the engine absorbed salary
                # into ATL's Bufkin exception months after it lapsed, and the
                # team's TE tab still listed it.
                if not trade_exception_live(r.get("expires"), today):
                    continue
                if r.get("team") and r.get("amount_M"):
                    created = (r.get("created") or "").strip()
                    tpes.setdefault(r["team"].strip(), []).append({
                        "amt": float(r["amount_M"]),
                        "player": display_name((r.get("player") or "").strip()),
                        "expires": (r.get("expires") or "").strip(),
                        # created before this league year (or unknown, taken
                        # conservatively) = prior-season -> apron-1 trigger
                        "prior": not created or created < f"{SEASONS[0][:4]}-07",
                        # generated by signing-and-trading a player AWAY: CBA
                        # row J bars a second-apron team from absorbing into
                        # it. Denver's $10.23M Watson exception is one, and
                        # our ledger said so in prose nothing parsed.
                        "snt": (r.get("snt") or "").strip() in ("1", "true", "yes")})
    for v in tpes.values():
        v.sort(key=lambda x: -x["amt"])
    # When each offseason signing may be traded (utils.trade_signing): a
    # free-agent deal waits for Dec 15, and an extension row there gives no
    # wait (one inside the extend-and-trade limits has none; one over them
    # waits six months, and its day comes from the special dates below).
    # NameIndex, not a bare normalize() key: the Jan 15 raise below is joined
    # that way, and the rule needs BOTH lookups to hit, so a respelt name (a
    # suffix added or dropped) would have dropped the date and with it every
    # wait. NameIndex keeps the FIRST value added for a name, so the rows go in
    # last-first: a player listed twice keeps his latest row, as the old dict
    # did.
    signings = NameIndex()
    with (_ROOT / "data" / "real_signings_2026.csv").open() as f:
        sign_rows = list(csv.DictReader(
            x for x in f if x.strip() and not x.lstrip().startswith("#")))
    for r in reversed(sign_rows):
        if r.get("player") and r.get("signed_date"):
            date, via = trade_signing(r)
            signings.add(r["player"], {"date": date, "via": via})
    # The Jan 15 rule (utils.jan15_raises): {team: NameIndex(player -> raise %)}.
    # A listed player is a Bird re-signing whatever real_signings typed him: an
    # RFA his own team kept (Eason, Clark, Mark Williams) is typed "rfa" there.
    # A missing file means no Jan 15 players, like the optional files above;
    # tests/test_trade_machine_dates.py fails if it ever drops out of git.
    jan15 = {}
    j15_path = _ROOT / "data" / JAN15_RULE_CSV
    if j15_path.exists():
        with j15_path.open() as f:
            jan15 = jan15_raises(
                csv.DictReader(x for x in f if x.strip() and not x.lstrip().startswith("#")),
                sign_rows)
    # Hoops Rumors' special trade-eligibility dates (utils.special_trade_dates):
    # {team: NameIndex(player -> {"date", "via"})}. An extension over the
    # extend-and-trade limits waits six months from the day it was signed, and
    # an in-season signing its three months. real_signings cannot date the
    # first and does not carry every one of the second, so until 2026-12-21
    # the page let Saddiq Bey (NOP extension, 2026-09-17, tradeable
    # 2027-03-17) be traded. A listed player's row decides his date over his
    # real_signings row (tests/test_trade_machine_dates.py plants rows that
    # disagree). Optional like the Jan 15 file; tests/test_special_trade_dates.py
    # fails if it ever drops out of git.
    special = {}
    sp_path = _ROOT / "data" / SPECIAL_TRADE_DATES_CSV
    if sp_path.exists():
        with sp_path.open(encoding="utf-8") as f:
            special = special_trade_dates(csv.DictReader(
                x for x in f if x.strip() and not x.lstrip().startswith("#")))
    # Players no trade may send this season (utils.untradeable_players):
    # {team: NameIndex(player -> cite)}. A league ruling, not a date: Gary
    # Trent Jr. is on the Jan 15 list, so until 2026-12-24 the page offered
    # him from Jan 15 although the NBA's 2026-12-19 ruling bars Milwaukee from
    # trading him at all. Optional like the files above;
    # tests/test_untradeable.py fails if it ever drops out of git.
    untradeable = {}
    un_path = _ROOT / "data" / UNTRADEABLE_CSV
    if un_path.exists():
        with un_path.open(encoding="utf-8") as f:
            untradeable = untradeable_players(csv.DictReader(
                x for x in f if x.strip() and not x.lstrip().startswith("#")))
    # Years left + option type per contract, joined per team with NameIndex --
    # the roster carries same-surname pairs and a bare name key is how players
    # quietly lose data. On a trade card this is core information: what you
    # acquire is the CONTRACT, not the season.
    years: dict[str, NameIndex] = {}
    for r in csv.DictReader(
            ln for ln in (_ROOT / "data" / "contract_years_2026_27.csv")
            .read_text(encoding="utf-8").splitlines()
            if not ln.lstrip().startswith("#")):
        if r.get("player") and r.get("years_left"):
            years.setdefault(r["team"].strip(), NameIndex()).add(
                r["player"], {
                    "n": int(r["years_left"]),
                    "g": int(r.get("guaranteed_years") or 0),
                    "kind": (r.get("last_year_type") or "guaranteed").strip(),
                    "seasons": (r.get("seasons") or "").strip(),
                })

    # Players acquired BY TRADE this cap year, with the official date: the
    # engine's two-month aggregation freeze (trade_rules._frozen_at and
    # _match_plan) needs it, and every card carried null until 2026-12-11, so
    # the rule never fired. Joined per team with NameIndex, like the years
    # above; a `room` row (absorbed into cap space) is not frozen. Read last
    # row first, because NameIndex keeps the first value it is given and the
    # newest trade is the one that counts (a room row then holds None, so an
    # older row cannot speak for him); a date that is not ISO is dropped
    # rather than handed to the browser, whose engine compares dates as text
    # (tests/test_aggregation_wait.py fails on either).
    acquired: dict[str, NameIndex] = {}
    acq_path = _ROOT / "data" / TRADE_ACQUISITIONS_CSV
    if acq_path.exists():
        with acq_path.open(encoding="utf-8") as f:
            acq_rows = list(csv.DictReader(
                x for x in f if x.strip() and not x.lstrip().startswith("#")))
        for r in reversed(acq_rows):
            when = (r.get("acquired") or "").strip()
            if not (r.get("player") and r.get("team") and when):
                continue
            try:
                if _dt.date.fromisoformat(when).isoformat() != when:
                    continue
            except ValueError:
                continue
            acquired.setdefault(r["team"].strip(), NameIndex()).add(
                r["player"], None if (r.get("via") or "").strip() == "room" else when)

    teams = {}
    for abbr, t in teams_raw.items():
        players = []
        for p in t["players"]:
            # `role == "Draft pick"` used to mean "drafted, not signed yet",
            # which in July was a fair proxy for "cannot be traded". It stopped
            # being true the moment they signed, and because nothing rebuilt
            # the roster spine the label never changed: on 2026-11-19 all
            # TWENTY of those rows were signed standard contracts in
            # master_roster, on the right team, at $1.4M to $8.8M -- hidden
            # from every trade card while their money stayed inside the team's
            # payroll. The spine now carries only signed contracts, so
            # signedness is not a question this filter has to answer.
            if not p.get("real", True) or p.get("salary") is None:
                continue
            # a special-dates row outranks the signings row (see `special`)
            sig = (special.get(abbr) or NameIndex()).get(p["n"]) or signings.get(p["n"])
            raise_pct = (jan15.get(abbr) or NameIndex()).get(p["n"])
            pid = heads.get(p["n"])
            # master_roster decides whether a man is on a two-way, so the CHIP
            # follows master_roster and not contract_years, which is scraped
            # and goes stale. Testing only for a MISSING row was not enough:
            # Cam Christie's stale LAC row is the $2.30M team-option deal his
            # two-way replaced, so the join HIT and his card rendered "2NG",
            # a standard multi-year contract, while the engine traded him as a
            # two-way. The card and the verdict must not disagree.
            if p.get("two_way"):
                _yrs = {"n": 1, "g": 0, "kind": "two_way", "seasons": ""}
            else:
                _yrs = (years.get(abbr) or NameIndex()).get(p["n"])
            players.append({
                # The accurate spelling (utils.display_name); `a` keeps the
                # roster file's, because a move is keyed by the name and every
                # trade link shared before 2026-12-11 carries that spelling:
                # restore() takes either, so those links keep their players.
                "n": display_name(p["n"]),
                **({"a": p["n"]} if display_name(p["n"]) != p["n"] else {}),
                "salary": float(p["salary"]),
                "pos": display_position(p["n"], _rpos.get(p["n"]) or p.get("pos"),
                                        _posov).split("/")[0],
                "value": p.get("value"), "barrett": p.get("barrett"),
                "bs_yr": p.get("bs_yr"),
                **_card_line(p["n"], p.get("bs_yr")),
                "yrs": _yrs,
                # A two-way is invisible to salary matching (CBA 1.8) and to
                # the 15-man limit, and trade_rules models all of it behind
                # TradePlayer.two_way -- salary_out, matching_out, salary_in,
                # matchable_in, counted_out and the roster delta all skip it,
                # and check_player_eligibility exempts it from the Dec-15
                # restriction. None of that had ever fired, because the JS
                # port hardcoded two_way:false for every player. Kaluma's
                # $0.7M was being matched like a standard contract.
                "two_way": bool(p.get("two_way")),
                "headshot": (f"https://cdn.nba.com/headshots/nba/latest/260x190/{pid}.png"
                             if pid else None),
                "signed_date": (sig or {}).get("date"),
                "signed_via": ("bird_resign" if raise_pct is not None
                               else (sig or {}).get("via") or "standard"),
                # only on the Jan 15 players, so 500-odd cards do not carry a null
                **({"raise_pct": raise_pct} if raise_pct is not None else {}),
                # only on a player acquired by trade this cap year, likewise
                **({"acquired_date": _acq} if (_acq := (acquired.get(abbr) or NameIndex()).get(p["n"])) else {}),
                # only on a player no trade may send (a league ruling): the
                # line printed under the engine's refusal
                **({"untradeable": _bar} if (_bar := (untradeable.get(abbr) or NameIndex()).get(p["n"])) else {}),
            })
        players.sort(key=lambda x: -x["salary"])
        picks = []
        # one card per rolling debt (utils.fold_pick_debts), not per year-slot
        for pk in fold_pick_debts(ledger.get(abbr, {}).get("controls", [])):
            # A FROZEN pick is retained but cannot be traded. This used to
            # keyword-scan `notes` for frozen/untradeable/untradable, which
            # made a SENTENCE load-bearing: PHX 2033 (clean, held by CHA) was
            # dropped from Charlotte's tradeable list for merely MENTIONING
            # that PHX 2032 was frozen, while PHX 2032 itself -- having no row
            # -- was offered as clean. The flag is now a column in
            # data/pick_ledger.csv, so prose can describe a freeze without
            # enforcing one, and a freeze must be declared to be enforced.
            if not pick_is_tradeable(pk):
                continue
            # A team that HOLDS the swap right on its own pick is the WINNING side:
            # it keeps its pick plus the upgrade, so it is not "worst pick ... moves
            # only as a swap". Eleven rows encoded that by naming themselves in
            # swap_with, which rendered "worst pick between SAS and SAS".
            swap_only = (bool(pk.get("swap_with")) and pk["origin"] == abbr
                         and (pk.get("swap_holder") or "").strip() != pk["origin"])
            entry = {"year": pk["year"], "origin": pk["origin"],
                     "round": pk.get("round", 1),
                     "protection": pk.get("protection", ""),
                     # tri-state, NOT the raw column: "0" is truthy in JS, so
                     # passing the string would make the client read every
                     # explicit denial as a guarantee.
                     "guaranteed": pick_guarantee(pk),
                     # display only: the uniform descriptor, the title tag,
                     # and for a swap the end this team holds plus the teams
                     # whose picks it can swap into (badge and logo; the title
                     # names every team in the terms: "2028 BOS/SAS 1st Swap (Best)")
                     "card": pk.get("card", ""), "kind": pk.get("kind", ""),
                     "end": pk.get("end", ""), "cpty": pk.get("cpty", ""),
                     "span": pk.get("span", "")}
            if pk.get("years"):
                entry["years"] = pk["years"]
            if swap_only:
                # a swap-encumbered own pick is the residual (worse of the
                # two); it can move, but ONLY as a further swap right so the
                # year stays Stepien-covered
                entry["swap_only"] = True
                entry["swap_with"] = pk.get("swap_with", "").strip()
            picks.append(entry)
        # standalone claims trade like any pick and read like one: `kind` is
        # protected or conditional from utils.claim_cards, never a "(Claim)"
        # tag; `guaranteed` is False because a claim may never convey, so it
        # never counts for the Stepien rule
        for c in claims.get(abbr, []):
            picks.append({"year": c["year"], "origin": c["origin"], "round": c["round"],
                          "protection": c["protection"], "guaranteed": False,
                          "card": c["card"], "kind": c["kind"], "claim": True,
                          "end": "", "cpty": "", "span": ""})
        hc = hard_caps.get(abbr)
        teams[abbr] = {"name": t["name"], "payroll": t["payroll"], "size": t["size"],
                       # Salary still owed to players who are NOT on the
                       # roster, so it is in no card on this page and was in
                       # no number on it either: $145.4M across 18 teams, and
                       # it counts against the cap, the tax and both aprons in
                       # full. Without it the engine handed Memphis $40.6M of
                       # headroom that does not exist, and read Phoenix two
                       # regimes below where it actually sits. The engine adds
                       # it to the baseline; the card shows it separately so
                       # the header still adds up from the players underneath.
                       "dead": round(float(t.get("dead") or 0.0), 1),
                       # The baseline the ENGINE tests, exact and summed once
                       # upstream. `payroll` and `dead` are each rounded to
                       # $0.1M for the card, and adding those two rounded
                       # numbers rounds a third time on the figure every apron
                       # and hard-cap test reads: Cleveland showed $0.115M of
                       # room against a real $0.023M, enough to return
                       # legal=True on a trade that breaks its hard cap. The
                       # card still renders payroll and dead separately so the
                       # header adds up from the player rows beneath it.
                       "committed": (round(float(t["committed"]), 6)
                                     if t.get("committed") is not None else None),
                       # STANDARD contracts only -- what the 15-man limit
                       # counts. `size` includes two-ways, so feeding it to
                       # the engine said LAL had 16 standard contracts and
                       # tripped a phantom ROSTER_MAX on any Lakers trade.
                       # TWELVE teams were over the limit before any trade on
                       # 2026-11-19; ten of them purely from this miscount.
                       "std_size": t.get("std_size", t["size"]),
                       # Nothing else bounds the two-way count once two-ways
                       # are invisible to the 15-man limit.
                       "two_way_size": t.get("two_way_size", 0),
                       "covered": ledger.get(abbr, {}).get("covered", []),
                       # {year: covering firsts held}: lets the Stepien check
                       # keep a year the team still holds another first in
                       "covered_count": ledger.get(abbr, {}).get("covered_count", {}),
                       "players": players, "picks": picks,
                       "hard_cap": (cfg["apron1"] if hc["cap"] == "apron1"
                                    else cfg["apron2"]) if hc else None,
                       "hard_cap_label": ({"apron1": "1st apron",
                                           "apron2": "2nd apron"}[hc["cap"]]
                                          if hc else None),
                       "hard_cap_why": hc["why"] if hc else None,
                       "apron_salary": apron_sal.get(abbr),
                       "cash_sent": cash_ytd.get(abbr, (0.0, 0.0))[0],
                       "cash_received": cash_ytd.get(abbr, (0.0, 0.0))[1],
                       "tpes": tpes.get(abbr, []),
                       # locked "Owed to <holder>" cards: picks this team keeps
                       # only inside a protected range; never tradeable here
                       "owed": owed.get(abbr, [])}
    # held SWAP RIGHTS. A right to swap a first for another team's is not a
    # second asset: the holder still makes ONE pick, the better of the two.
    # Barrett, 2026-12-02, looking at San Antonio's "2028 BOS swap" card beside
    # its own 2028 first: "it doesn't really make sense to have 2 objects
    # representing the same asset". So a right whose holder still controls a
    # tradeable first of its own that year is FOLDED into that card (its
    # ledger row carries end="best" and the counterparty in cpty, and the
    # title reads "2028 BOS/SAS 1st Swap (Best)"); only a holder without its own
    # pick that year still gets a separate swap-right card. Which team holds a
    # right is resolved in utils.held_swap_rights, the same code the tests run.
    for holder, pk in held_swap_rights(ledger):
        if holder not in teams or swap_right_folds(ledger, holder, pk["year"]):
            continue
        teams[holder]["picks"].append({
            "year": pk["year"], "origin": pk["origin"], "round": 1,
            "protection": pk.get("protection", ""), "swap_right": True,
            "card": "", "kind": "swap", "end": "best", "cpty": pk["origin"]})
    # year, then firsts before seconds, then team (utils.pick_card_order)
    for t in teams.values():
        t["picks"].sort(key=pick_card_order)
    # free agents each team can sign-and-trade (its OWN FAs; est value seeds
    # the editable starting salary, minimum-level guys default to the vet min)
    fas = {}
    fa_path = _ROOT / "cache" / "fa_pool_v1.json"
    # The pool is a July snapshot. Offer a player only while the roster TODAY
    # still lists him as THIS team's free agent and he can be signed, the rule
    # the Teams page shows (utils.free_agent_rights_today).
    _rights = free_agent_rights_today()
    if fa_path.exists():
        for f in json.loads(fa_path.read_text())["fas"]:
            ab = f.get("team", "")
            if ab not in teams or not f.get("n"):
                continue
            if _rights.get(f["n"]) != ab:
                continue
            pid = heads.get(f["n"])
            fas.setdefault(ab, []).append({
                "n": display_name(f["n"]),
                **({"a": f["n"]} if display_name(f["n"]) != f["n"] else {}),
                "pos": display_position(f["n"], _rpos.get(f["n"]) or f.get("pos"),
                                        _posov).split("/")[0],
                "value": round(f.get("value") or 2.1, 1),
                # the market value itself, or None: `value` above doubles as
                # the starting salary and is seeded at 2.1 when there is none,
                # so the summary's market-value total reads this instead
                "mv": round(f["value"], 1) if f.get("value") else None,
                "barrett": f.get("barrett"), "bs_yr": f.get("bs_yr"),
                # Same rule as a roster card: fa_pool carries its own bs_yr,
                # so a sign-and-trade candidate's line names the season his
                # score is on too.
                **_card_line(f["n"], f.get("bs_yr")),
                "headshot": (f"https://cdn.nba.com/headshots/nba/latest/260x190/{pid}.png"
                             if pid else None)})
        for v in fas.values():
            v.sort(key=lambda x: -x["value"])
    from nba_api.stats.static import teams as _nbat
    logos = {t["abbreviation"]:
             f"https://cdn.nba.com/logos/nba/{t['id']}/global/L/logo.svg"
             for t in _nbat.get_teams()}
    return json.dumps({
        "abbrs": sorted(teams), "teams": teams, "cfg": cfg, "vectors": vectors,
        "conf": {ab: TEAM_CONFERENCE.get(ab, "West") for ab in teams},
        "logos": logos, "fas": fas, "today": today,
        # conference -> division -> five teams, for the open seat's team grid
        # (the same split /Rosters' picker draws, from the same constant)
        "divs": NBA_DIVISIONS,
        # Ship the real colour tables instead of letting the template keep its
        # own copy. The copy had drifted on 8 of 30 primaries, and on Minnesota
        # it had drifted onto the secondary -- so both ends of that team's
        # hover ramp were the same green and every Wolves player washed
        # identically, whatever position he played.
        "colors": dict(TEAM_HEX), "colors2": dict(TEAM_HEX_2),
        "default_teams": ["LAL", "BKN"],
    }, separators=(",", ":"))


_TOKEN_OK = re.compile(r"[A-Za-z0-9_=-]{0,6000}\Z")


def _payload_with_request_state() -> str:
    """Splice per-request fields (share token from the URL, share base) into
    the cached static payload without reparsing it.

    The token is base64url, so anything outside that alphabet is not a trade
    link and is dropped before it reaches the <script> block; script_json()
    escaping is the second lock.
    """
    token = st.query_params.get("trade", "")
    if not _TOKEN_OK.match(token or ""):
        token = ""
    extras = (',"initial":' + json.dumps(token or None)
              + ',"share_base":"https://hoopsvalue.com/Trade_Machine"}')
    return _payload(_TODAY)[:-1] + extras


_DARK = """--panel:#15171d;--card:#1b1f28;--line:#262a33;--track:#242833;
--fg1:#e6e9f2;--fg2:#c3c8d4;--fg3:#a7adbb;--fg4:#8a8f9c;--fg5:#6b7079;
--teal:#16d4c1;--good:#2ecc71;--bad:#e74c3c;--amberc:#f0b35b;--blue:#4c8dff;
--tintg:rgba(22,212,193,.08);--tintb:rgba(231,76,60,.10);--tintz:rgba(255,255,255,.02);
--tinta:rgba(240,179,91,.10);"""
_LIGHT = """--panel:#ffffff;--card:#f7f8fa;--line:#e3e6eb;--track:#eceef2;
--fg1:#16233f;--fg2:#3a4150;--fg3:#5b6472;--fg4:#6b7280;--fg5:#9aa0ac;
--teal:#0fae9d;--good:#16a34a;--bad:#e0483a;--amberc:#b97f24;--blue:#2563eb;
--tintg:rgba(15,174,157,.08);--tintb:rgba(224,72,58,.08);--tintz:rgba(22,35,63,.025);
--tinta:rgba(185,127,36,.08);"""

# BOTH palettes ship in one byte-stable srcdoc and the component detects the
# parent's theme at runtime. Injecting only the active palette made the html
# change on every theme toggle, which forced Streamlit to remount the iframe;
# racing remounts during quick light/dark cycling could leave it blank.
_html = ((_ROOT / "templates" / "trade_machine.html").read_text()
         .replace("__THEME__", _DARK)
         .replace("__THEME_LIGHT__", _LIGHT)
         .replace("__DATA__", script_json(_payload_with_request_state())))
# Initial height only: the component resizes its own frame to fit the full
# rosters (window.frameElement, same-origin srcdoc), so nothing scrolls inside.
components.html(_html, height=1000, scrolling=False)

# Seasons come from the payload, not from a literal. The caption used to claim
# "2026-27 market values" while team_pages.json carried value_season 2025-26:
# the CONTRACTS are 2026-27 but the values are graded off the last complete
# season, and the copy had quietly drifted from the data it describes. Reading
# the same field the builder writes means changing the basis moves the sentence
# with it.
# The explanatory caption that stood here was REMOVED on 2026-12-01 at
# Barrett's request. It described the CBA basis, the engine's self-check, which
# season every figure is on, the prior-season fallback and the D-LEBRON season.
# None of those facts changed; only the paragraph went. The two it documented
# that a reader can still see on a card are the "(YY-YY)" tag beside a
# prior-season score and the year on the D-LEBRON line.

# Freshness stamp for the hand-maintained CAP files this page runs on, as
# distinct from the roster. They move on different clocks and the cap group is
# the stalest data on the site: utils.verified_as_of("cap") reports the OLDEST
# of hard_caps, trade_exceptions, dead_money and the pick ledger, because a cap
# tool is only as fresh as its weakest input. On 2026-11-19 that was four
# months old and no surface said so.
# The freshness stamp was REMOVED on 2026-12-01 at Barrett's request, and the
# cost is worth writing down rather than leaving for someone to rediscover:
# nothing on this page now says how old the cap data is. The comment above
# records why it was added -- the cap group is the stalest data on the site and
# on 2026-11-19 it was four months old with no surface saying so. That is the
# state this returns to. utils.verified_as_of("cap") still answers the
# question for anyone who asks it; the page simply no longer volunteers it.
