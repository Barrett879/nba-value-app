"""Trade-legality engine for the Trade Machine hub (2023 CBA).

Pure rules layer: no Streamlit, no network, no caches. The UI hands this module
plain data (teams, players, picks, cash) and gets back a verdict with
plain-English violations and per-team cap impact.

Every figure and rule implements docs/plan_trade_machine.md ("Verified 2023 CBA
rules spec" -- adversarially verified against the official 2023 CBA PDF).
Rule numbers in comments cite that spec. Where the spec's Section 9 lists an
unresolved edge, the conservative default it prescribes is implemented and
marked "S9.<n>". NO CBA figures live in this file: they load from
data/cba_config_<season>.json, and a missing key raises at load time.
"""
from __future__ import annotations

import itertools
import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _lsum(xs) -> float:
    """A plain left-to-right sum, the browser engine's reduce((a, b) => a + b).
    Python's sum() of floats is compensated since 3.12, so the two engines'
    totals differed in the last bit: an exact $68.45M here was $68.4499...
    there, and printed $68.5M against $68.4M (fuzz, 2026-12-15)."""
    total = 0.0
    for x in xs:
        total += x
    return total


def _fx(x: float, d: int) -> str:
    """`x` with `d` decimals exactly as the browser engine's Number.toFixed(d)
    prints it: the double's exact value, a tie going to the LARGER figure.
    Python's own format sends a tie to the even digit, so the two engines
    printed an exact $0.25M as $0.2M and $0.3M (the 2026-12-11 fuzz), and the
    sentence test caught $50.25M the same way (2026-12-15). toFixed rounds the
    size and then adds the sign, so a tie goes away from zero either way."""
    return str(Decimal(x).quantize(Decimal(1).scaleb(-d), rounding=ROUND_HALF_UP))


# ── Configuration ─────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class CBAConfig:
    season: str
    cap: float
    tax_line: float
    apron1: float
    apron2: float
    min_team_salary: float
    # Salary matching below the first apron (spec 1.1): incoming <= greater of
    # [lesser of (pct_high*out + cushion) and (out + flat_add)] and
    # [pct_low*out + cushion]. A FORMULA, not tiers.
    match_pct_high: float
    match_flat_add: float
    match_pct_low: float
    match_cushion: float
    room_buffer: float               # room-team absorption buffer over the cap (1.9)
    apron_match_pct: float           # at/above apron 1 post-trade: flat, NO cushion (1.2)
    cash_annual_limit: float         # 5.15% of cap (8.1)
    ntmle: float
    tmle: float
    bae: float
    two_way_salary: float
    snt_min_years_excl_options: int  # 6.2
    snt_max_years_incl_options: int
    recently_signed_months: int      # 7.1
    recently_signed_floor: str       # Dec 15 (ISO)
    jan15_floor: str                 # 7.2 (ISO)
    extension_wait_months: int       # 7.7(c): an extension over the extend-and-trade limits
    aggregation_wait_months: int     # 1.11
    aggregation_carveout_by: str     # 1.11 carve-out: acquired on/before (ISO, S9.8)
    trade_deadline: str              # 1.11 carve-out: the deadline it counts back from (ISO)
    trading_reopens: str             # first day after the deadline a team can trade again (ISO)
    finals_last_day: str | None      # the last possible Finals game (ISO); None = not announced
    draftee_wait_days: int           # 5.10
    pick_trade_horizon_drafts: int   # 5.4
    next_draft_year: int
    roster_max_offseason: int        # 8.4
    roster_max_inseason: int
    roster_min: int
    two_way_slots: int

    @classmethod
    def load(cls, season: str) -> "CBAConfig":
        p = ROOT / "data" / f"cba_config_{season.replace('-', '_')}.json"
        raw = {k: v for k, v in json.loads(p.read_text()).items()
               if not k.startswith("_")}
        return cls(**raw)  # missing/extra keys raise loudly by design

    def matching_limit(self, outgoing: float) -> float:
        """Spec 1.1: max incoming salary for OUTGOING under the expanded TPE
        (below-first-apron regime)."""
        expanded = min(self.match_pct_high * outgoing + self.match_cushion,
                       outgoing + self.match_flat_add)
        return max(expanded, self.match_pct_low * outgoing + self.match_cushion)


# ── Trade data model ──────────────────────────────────────────────────────────

@dataclass
class TradePlayer:
    name: str
    salary: float                    # $M current-year cap hit
    signed_date: str | None = None   # ISO, for eligibility timing
    signed_via: str = "standard"     # standard | bird_resign | sign_and_trade | min | draftee
                                     # | extension (over the extend-and-trade limits,
                                     # signed_date = the day he signed it; 7.7(c))
    raise_pct: float | None = None   # for the Jan-15 rule on Bird re-signs (7.2)
    acquired_date: str | None = None # for the 2-month aggregation freeze (1.11)
    consent_required: bool = False   # implicit veto / NTC (7.3-7.4)
    two_way: bool = False
    via_tpe: bool = False            # incoming: absorb into a trade exception (2.x)
    snt_out: bool = False            # outgoing: a NEW signing by this team being
                                     # signed-and-traded (never on its books)
    prior_salary: float | None = None  # last season's salary, for BYC (6.6);
                                       # None = unknown -> conservative BYC
    untradeable: str = ""            # 7.9: a league ruling bars ANY trade of
                                     # him this season; the text is the cite
                                     # printed under the refusal
                                     # (data/untradeable_2026_27.csv). "" = none


@dataclass
class TradeException:
    """An outstanding traded-player exception the receiving team holds."""
    amount: float                    # $M remaining on the exception
    label: str = ""                  # departed player it is named for
    prior_season: bool = True        # created before this league year; unknown
                                     # defaults conservative (hard-cap trigger)
    # ISO, the last day it can be used (the trade's one-year anniversary,
    # utils.trade_exception_live); None = no expiry known. The page drops an
    # exception that lapsed before TODAY, but a trade that waits (a freeze, a
    # signing) is asked about a later day: Boston's $27.68M Anfernee Simons
    # exception expires 2027-02-05, and a trade waiting for Feb 10 read
    # "Works from Feb 10" on an exception gone by then (review, 2026-12-11).
    expires: str | None = None
    snt: bool = False                # generated by signing-and-trading a player
                                     # AWAY. CBA row J forbids a second-apron
                                     # team from using one (spec 3.4). Denver
                                     # holds exactly such an exception, $10.23M
                                     # from Peyton Watson, and our own
                                     # trade_exceptions ledger calls it
                                     # "UNUSABLE while DEN is over the second
                                     # apron" -- in free text no code read.


@dataclass
class TradePick:
    year: int
    round: int                       # 1 | 2
    protection: str = ""             # non-empty = protected/conditional
    swap: bool = False               # swap right, not the pick itself (5.5)
    # Does whoever holds this pick end its draft with a first in EVERY branch?
    # True / False when the pick ledger declares it (utils.pick_guarantee),
    # None to infer from `protection`. A pool or swap share carries its terms
    # in `protection` ("best of BOS/SAS") yet always leaves its holder a first,
    # so `protection` alone cannot say whether an acquired first covers its
    # year. The browser engine read this flag from 2026-12-01; this engine did
    # not until 2026-12-02, so the two disagreed on 25 real picks.
    guaranteed: bool | None = None


def pick_covers_year(p: TradePick) -> bool:
    """Does an ACQUIRED first cover its year for the Stepien rule?

    The same rule as the browser's `guar` (templates/trade_machine.html) and
    the ledger builder's coverage pass: an explicit guarantee covers, an
    explicit denial never does, and an undeclared pick covers only when it
    carries no protection text (S9.15: it might not convey).
    """
    return p.guaranteed is True or (p.guaranteed is not False and not p.protection)


@dataclass
class TradeTeam:
    abbr: str
    # $M COMMITTED before the trade, which is roster salary PLUS DEAD MONEY --
    # salary still owed to players who are no longer on the roster. Dead money
    # counts against the cap, the tax line and both aprons in full and does not
    # move in a trade, so it is a constant inside this baseline rather than a
    # field of its own. The caller adds it: pages/Trade_Machine.py publishes
    # `payroll` and `dead` separately (so a card header stays addable from the
    # cards under it) and templates/trade_machine.html sums them when it builds
    # the engine's teams. Feeding roster salary alone here understates every
    # apron, tax and hard-cap test; on 2026-11-20 that was 18 teams and up to
    # $40.6M (Memphis).
    #
    # WHICH BASIS, stated here because this is where it is READ and the spec
    # said it only where it is specified (docs/plan_trade_machine.md 4c.3 and
    # 9.9 both call for apron-basis salary, implemented nowhere):
    # this is TAX-BASIS team salary. The CBA tests the aprons on APRON-basis
    # team salary, which additionally counts UNLIKELY incentives -- bonuses a
    # player did NOT achieve last season sit outside his cap hit but inside
    # his apron number. Measured against a publisher's figures on 2026-11-20,
    # the two bases are IDENTICAL for about half the league and differ by up
    # to $6.9M (New Orleans) and $6.6M (Toronto) for the rest.
    # The gap is therefore PERMISSIVE: where it exists, every check below
    # reads a team as further from its apron than it is.
    # NOT closed here, deliberately. Unlikely incentives are terms of a
    # contract, so they MOVE WITH THE PLAYER, and TradePlayer carries a single
    # `salary`; a per-team constant folded in at the app boundary -- the trick
    # that made dead money cheap -- is correct only for a no-op trade and
    # wrong for the acquirer of any incentive-carrying contract. The repo
    # holds exactly two unlikely-incentive figures, both in free-text notes
    # (SAC Sabonis $2.6M, TOR RJ Barrett $3.6M), and twelve teams have no
    # sourced apron figure at all. A modelled field built from that would
    # carry more authority than accuracy. The Trade Machine discloses the
    # basis on its "Room to first apron" row instead.
    payroll: float
    roster_size: int                 # standard contracts before the trade
    two_way_size: int = 0            # two-way contracts before the trade
    out_players: list[TradePlayer] = field(default_factory=list)
    in_players: list[TradePlayer] = field(default_factory=list)
    out_picks: list[TradePick] = field(default_factory=list)
    in_picks: list[TradePick] = field(default_factory=list)
    cash_out: float = 0.0
    cash_in: float = 0.0
    cash_sent_ytd: float = 0.0       # against the annual limit (8.1)
    cash_received_ytd: float = 0.0   # against the separate receiving limit (8.1)
    owned_future_firsts: list[int] = field(default_factory=list)  # draft years
    # {year: how many covering firsts the team holds}. With only the set of
    # years above, sending ANY first emptied its year, so a team that sends one
    # of two 2029 firsts was told it had none, and so was a team sending a pick
    # that never covered at all (a protected pick, a claim). Empty = unknown:
    # each owned year counts once, the old behaviour for covering picks.
    future_first_counts: dict[int, int] = field(default_factory=dict)
    hard_cap: float | None = None
    # PUBLISHED apron-basis team salary, where a source gives one. Read by
    # NOTHING but the apron-2 note TEXT below: it changes no verdict, no
    # violation and no note CODE, so the Python/JS parity vectors are
    # unaffected. It exists because the engine was telling a team that
    # aggregating "hard-caps you at the second apron" when its publisher says
    # it is already $3.2M ABOVE that line, and you cannot be hard-capped at a
    # level you exceed. Removing a false sentence is cheaper and more honest
    # than modelling a quantity we cannot attribute to players.
    # See data/apron_salaries_2026_27.csv, which explains at length why this
    # must not be pointed at check_hard_caps.
    apron_salary: float | None = None    # $M if already hard-capped this cap year
    tpes: list[TradeException] = field(default_factory=list)

    @property
    def salary_out(self) -> float:
        """Payroll actually leaving the books. Two-ways count $0 both
        directions (1.8); an snt_out player was NEVER on the books (he signs
        and is traded in one motion), so he vacates nothing."""
        return _lsum(p.salary for p in self.out_players
                   if not p.two_way and not p.snt_out)

    def out_credit(self, p: TradePlayer, cfg: "CBAConfig") -> float:
        """One outgoing player's matching credit. An snt_out player counts at
        his BYC number when base year compensation applies (6.6): the signing
        team is over the cap and the raise exceeds 20% (unknown prior salary
        is treated as triggering, conservatively)."""
        if (p.snt_out and self.payroll > cfg.cap
                and (p.prior_salary is None or p.salary > 1.2 * p.prior_salary)):
            return max(p.prior_salary or 0.0, 0.5 * p.salary)
        return p.salary

    def matching_out(self, cfg: "CBAConfig") -> float:
        """Outgoing salary credit available for matching."""
        return _lsum(self.out_credit(p, cfg) for p in self.out_players
                   if not p.two_way)

    @property
    def salary_in(self) -> float:
        return _lsum(p.salary for p in self.in_players if not p.two_way)

    def matchable_in(self) -> float:
        """Incoming that needs matching: min-exception arrivals need none (1.7);
        players absorbed into a trade exception need none either (2.x)."""
        return _lsum(p.salary for p in self.in_players
                   if not p.two_way and p.signed_via != "min" and not p.via_tpe)

    def payroll_after(self) -> float:
        return self.payroll - self.salary_out + self.salary_in

    def counted_out(self) -> list[TradePlayer]:
        return [p for p in self.out_players if not p.two_way]


@dataclass
class Trade:
    teams: list[TradeTeam]
    trade_date: str                  # ISO


# ── Verdict model ─────────────────────────────────────────────────────────────

@dataclass
class Violation:
    code: str
    team: str
    message: str
    rule_cite: str


@dataclass
class CapNote:
    """Non-blocking consequence or caveat the UI should surface."""
    code: str
    team: str
    message: str


@dataclass
class TeamImpact:
    abbr: str
    payroll_before: float
    payroll_after: float
    room_to_tax: float
    room_to_apron1: float
    room_to_apron2: float
    roster_after: int
    hard_cap_triggered: float | None


@dataclass
class TradeVerdict:
    legal: bool
    violations: list[Violation]
    notes: list[CapNote]
    impact: list[TeamImpact]


def _iso(d: str) -> date:
    return date.fromisoformat(d)


def _add_months(d: date, months: int) -> date:
    y, m = d.year, d.month + months
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    day = min(d.day, [31, 29 if y % 4 == 0 and (y % 100 != 0 or y % 400 == 0) else 28,
                      31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1])
    return date(y, m, day)


def _is_offseason(d: date) -> bool:
    # July through the (approximate) late-October season start
    return (d.month, d.day) >= (7, 1) and (d.month, d.day) < (10, 21)


# ── Rule checks ───────────────────────────────────────────────────────────────
# Each returns (violations, notes). validate() runs all of them so the UI can
# show EVERY broken rule, not just the first.

def check_balanced_legs(trade: Trade, cfg: CBAConfig):
    """Structural: every asset sent must arrive somewhere in this trade."""
    v, n = [], []
    out_names = sorted(p.name for t in trade.teams for p in t.out_players)
    in_names = sorted(p.name for t in trade.teams for p in t.in_players)
    if out_names != in_names:
        v.append(Violation("UNBALANCED_PLAYERS", "-",
                           "Every player sent out must be received by another team in this trade.",
                           "structural"))
    total_cash_out = _lsum(t.cash_out for t in trade.teams)
    total_cash_in = _lsum(t.cash_in for t in trade.teams)
    if round(total_cash_out - total_cash_in, 6) != 0:
        v.append(Violation("UNBALANCED_CASH", "-",
                           "Cash sent and cash received across the trade must balance.",
                           "structural"))
    out_picks = sorted((p.year, p.round, p.swap) for t in trade.teams for p in t.out_picks)
    in_picks = sorted((p.year, p.round, p.swap) for t in trade.teams for p in t.in_picks)
    if out_picks != in_picks:
        v.append(Violation("UNBALANCED_PICKS", "-",
                           "Every pick sent out must be received by another team in this trade.",
                           "structural"))
    return v, n


def _room_allow(t: TradeTeam, cfg: CBAConfig) -> float:
    """What a team may take back by absorbing salary into cap room (1.9): its
    room before the trade, the buffer, and what it sends out. Room is not a
    trade exception, so a team that matches this way combines nothing."""
    return max(0.0, cfg.cap - t.payroll) + cfg.room_buffer + t.salary_out


def _match_ceiling(t: TradeTeam, cfg: CBAConfig) -> float | None:
    """The most matchable salary this team may take back with everything it
    sends COMBINED, under the regime its POST-trade payroll puts it in (spec
    1.1-1.3), or None when it finishes under the cap and matches nothing (1.9).
    The matching check's own test, shared with _match_plan."""
    after = t.payroll_after()
    if after <= cfg.cap + cfg.room_buffer + 1e-9:
        return None
    out = t.matching_out(cfg)
    if after > cfg.apron1 + 1e-9:
        # at/above apron 1 post-trade: flat pct, NO cushion (1.2/1.3)
        return cfg.apron_match_pct * out
    # below apron 1: expanded formula, but a genuinely under-cap team can
    # also absorb into room -- allowance is the better of the two (1.1/1.9)
    return max(cfg.matching_limit(out), _room_allow(t, cfg))


def _already_capped(t: TradeTeam, cfg: CBAConfig, level: float) -> str:
    """Text only, for a hard-cap note: a team already hard-capped at or below
    the line the note names gains no new limit from it. New Orleans and the
    Lakers are both capped at the first apron this season, and every note told
    them the trade hard-caps them there, as if it set the limit (review,
    2026-12-11). Same codes, same verdict: the parity vectors are untouched."""
    if t.hard_cap is None or t.hard_cap > level + 1e-9:
        return ""
    at = (f"the first apron (${_fx(t.hard_cap, 1)}M)" if abs(t.hard_cap - cfg.apron1) < 1e-6
          else f"the second apron (${_fx(t.hard_cap, 1)}M)" if abs(t.hard_cap - cfg.apron2) < 1e-6
          else f"${_fx(t.hard_cap, 1)}M")
    return (f" {t.abbr} is already hard-capped at {at} this season, so this "
            f"adds no new limit.")


_SLIVER = (" (Within the $250K cushion this is contested; treated "
           "conservatively as a hard cap.)")


def check_salary_matching(trade: Trade, cfg: CBAConfig):
    """Spec 1.1/1.2/1.3/1.4/1.9: regime chosen by POST-trade payroll."""
    v, n = [], []
    td = _iso(trade.trade_date)
    for t in trade.teams:
        need = t.matchable_in()
        if need <= 0:
            continue
        limit = _match_ceiling(t, cfg)
        if limit is None:
            continue  # fits under the cap + room buffer: no matching needed (1.9)
        after = t.payroll_after()
        out = t.matching_out(cfg)
        if after > cfg.apron1 + 1e-9:
            if need > limit + 1e-9:
                which = "second apron" if after > cfg.apron2 + 1e-9 else "first apron"
                v.append(Violation(
                    "MATCH_APRON", t.abbr,
                    f"{t.abbr} would finish above the {which} and can take back at most "
                    f"100% of the salary it sends out (${_fx(limit, 1)}M); it is taking back "
                    f"${_fx(need, 1)}M.",
                    "CBA Art. VII 6(j)(1); 6(j)(3)"))
        else:
            # Spec 3.1: players matched separately are not an aggregation, so
            # below the first apron a side may also match with its outgoing
            # salaries in separate groups, each within ITS OWN allowance. The
            # formula's cushion and flat add come once per group, so a split can
            # take back more than everything combined: Brooklyn's Murphy III and
            # Clowney ($32.4M, up to $41.5M) for Maxey and Saraf ($3.0M, up to
            # $6.25M) for Simons, refused as $35.4M allowing $44.5M against
            # $46.8M until 2026-12-15. The freeze is not a matching question here
            # (a split that needs a frozen player combined is a WAIT, 1.11).
            split = need > limit + 1e-9 and _split_matches(t, cfg)
            if need > limit + 1e-9 and not split:
                v.append(Violation(
                    "MATCH_BELOW_APRON", t.abbr,
                    f"{t.abbr} sends out ${_fx(out, 1)}M, which allows taking back at most "
                    f"${_fx(limit, 1)}M; it is taking back ${_fx(need, 1)}M.",
                    "CBA Art. VII 6(j)(1)(iv)"))
            elif need > cfg.apron_match_pct * out + 1e-9:
                if split:
                    n.append(CapNote(
                        "MATCH_SPLIT", t.abbr,
                        f"Combined, the ${_fx(out, 1)}M {t.abbr} sends out allows taking back "
                        f"${_fx(limit, 1)}M, short of ${_fx(need, 1)}M, but matched in separate "
                        f"groups, each within its own allowance, it covers it."))
                # S9.4 conservative default: any take-back above 100% flat
                # hard-caps at the first apron; warn inside the $250K sliver,
                # read per matched group with the frozen players kept apart, as
                # the freeze note reads it (_within_cushion; everything combined
                # is one grouping it tries). On combined totals it called NOP's
                # frozen Porter Jr. ($40.81M alone for $41.24M) contested, and
                # two $10.0M for two $10.2M certain (review, 2026-12-16).
                sliver = _within_cushion(t, cfg, set(_frozen_at(t, cfg, td)))
                n.append(CapNote(
                    "HARDCAP_APRON1", t.abbr,
                    f"Taking back more salary than it sends hard-caps {t.abbr} at the "
                    f"first apron (${_fx(cfg.apron1, 1)}M) for the rest of the season."
                    + (_SLIVER if sliver else "") + _already_capped(t, cfg, cfg.apron1)))
            else:
                # Within 100% overall, yet a player under the two-month freeze
                # (1.11) may not be combined, and kept apart some salary has to
                # take back more than 100%: the expanded exception, 4a.5. Until
                # 2026-12-11 nothing said so; the trade read as no hard cap.
                frozen = _frozen_at(t, cfg, td)
                if frozen and _match_plan(t, cfg, set(frozen)) == "expand":
                    names = _release(t, cfg, frozen, "expand")[1]
                    n.append(_freeze_cap_note(t, cfg, frozen, names,
                                              _within_cushion(t, cfg, set(frozen))))
    return v, n


def _and(xs: list) -> str:
    """"A", "A and B", "A, B and C"."""
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def _freeze_cap_note(t: TradeTeam, cfg: CBAConfig, frozen: dict, names: list,
                     sliver: bool) -> CapNote:
    """Each named player with HIS day: Jalen Green's freeze ends 2027-02-03, and
    a sentence naming him beside Porter Jr. once gave them both Feb 10 (review,
    2026-12-11). Days in order; the players of one day in the order given."""
    by_day: dict = {}
    for name in names:
        by_day.setdefault(frozen[name][1], []).append(name)
    parts = []
    for i, day in enumerate(sorted(by_day)):
        ns = by_day[day]
        if i == 0:
            who = f"{ns[0]}'s salary" if len(ns) == 1 else "The salaries of " + _and(ns)
            parts.append(f"{who} cannot be combined with other salaries until {day.isoformat()}")
        else:
            who = f"{ns[0]}'s" if len(ns) == 1 else "those of " + _and(ns)
            parts.append(f"{who} until {day.isoformat()}")
    return CapNote(
        "HARDCAP_APRON1_FREEZE", t.abbr,
        _and(parts)
        + f", so part of this trade takes back more than 100% of the salary "
          f"{t.abbr} sends for it, which hard-caps {t.abbr} at the first apron "
          f"(${_fx(cfg.apron1, 1)}M) for the rest of the season."
        + (_SLIVER if sliver else "") + _already_capped(t, cfg, cfg.apron1))


def _aggregation_wait_until(acquired: str, cfg: CBAConfig) -> date:
    """Spec 1.11: when a player acquired with an exception may next have his
    salary aggregated. Two months from the acquisition; one acquired on or
    before the carve-out date (Dec 16) may also be aggregated on deadline day
    or the day before, in the same cap year. S9.8's default on both edges,
    which is Hoops Rumors' annual statement of the rule ("A player traded on
    or before December 16 can always be re-aggregated on the day before or
    the day of that season's trade deadline", Dec 2024 and Dec 2025); its
    2026-27 eligibility list gives players acquired Dec 11 to Dec 16 Feb 10."""
    acq = _iso(acquired)
    until = _add_months(acq, cfg.aggregation_wait_months)
    if acq <= _iso(cfg.aggregation_carveout_by):
        until = min(until, _iso(cfg.trade_deadline) - timedelta(days=1))
    return until


def _frozen_at(t: TradeTeam, cfg: CBAConfig, td: date) -> dict:
    """{name: (player, the day his freeze ends)} for this team's outgoing
    players still inside the two-month aggregation freeze on `td` (1.11). A
    two-way's salary never matches (1.8), so he is never the one combined."""
    out = {}
    for p in t.out_players:
        if p.acquired_date and not p.two_way:
            until = _aggregation_wait_until(p.acquired_date, cfg)
            if td < until:
                out[p.name] = (p, until)
    return out


# ── How a side is matched: combining, the freeze and the hard caps ──────────
# Spec 3.1: "Multiple players in a deal each matched separately (or absorbed
# into separate exceptions) is NOT aggregation." Whether a team COMBINES
# salaries is therefore a question about the ways its side can be matched, and
# four rules ask it: the second-apron ban (3.1) and hard cap (4b.2), the
# two-month freeze on a player acquired by trade (1.11), and the first-apron
# hard cap when the freeze leaves only a match above 100% (4a.5). One outgoing
# salary may take back several players: a throw-in beside it is not combined
# with it.
#
# Until 2026-12-11 the answer was a head count, then a flat 100% one-to-one
# pairing, then a best-fit packing that put incoming players into the frozen
# salaries first. Each was wrong somewhere real: the last told New Orleans that
# Jalen Green, Herbert Jones and Jeremiah Fears for Jalen Johnson, Dyson
# Daniels and Luguentz Dort had to wait for Green's freeze, though Green alone
# takes Daniels and Dort and Jones and Fears together take Johnson. Trades are
# a handful of players a side, so the search below is EXACT: every subset of
# the incoming salaries, and every grouping of the outgoing ones. Past the
# sizes here it falls back to best fit, which never claims a match that does
# not exist and can miss a cleverer one (strict there, never permissive).

_FIT_ITEMS = 9       # incoming salaries the exact search takes (3^9 steps each;
                     # 8 until 2026-12-15, when 9 cost the heaviest render ~20ms)
_FIT_GROUPS = 5      # outgoing salaries grouped every way (52 groupings)
_RELEASE_SETS = 8    # players freed on one day whose release sets _release
                     # searches (2^8 plans); past it, all of them are named


def _best_fit(bins: list, items: list) -> bool:
    """Best fit, largest item first: True only when it packs every item."""
    room = list(bins)
    for n in sorted(items, reverse=True):
        k = -1
        for j in range(len(room)):
            if room[j] + 1e-9 >= n and (k < 0 or room[j] < room[k]):
                k = j
        if k < 0:
            return False
        room[k] -= n
    return True


def _fits(bins: list, items: list) -> bool:
    """Can every incoming salary (items) go to one allowance (bins), an
    allowance taking several whose total fits it? Exact: the subsets of the
    items each allowance can take, one allowance at a time."""
    items = sorted(items, reverse=True)
    k = len(items)
    if k == 0:
        return True
    if _lsum(items) > _lsum(bins) + 1e-9:
        return False
    # two exact shortcuts before the search: the largest salary must fit some
    # allowance, and a packing best fit finds is a packing (review, 2026-12-11:
    # the search ran for every fix-hint step and a heavy trade took a second).
    # The first holds only when no item is NEGATIVE: the page's fix hints try
    # "take back $X less" as a negative item, which can share an allowance
    # with the largest and offset it (it read a needed freeze as no match and
    # offered a fix that only works once the freeze ends, 2026-12-15).
    if not bins or (items[-1] >= 0 and items[0] > max(bins) + 1e-9):
        return False
    if _best_fit(bins, items):
        return True
    if k > _FIT_ITEMS:
        return False
    full = (1 << k) - 1
    tot = [0.0] * (full + 1)
    for m in range(1, full + 1):
        low = m & -m
        tot[m] = tot[m ^ low] + items[low.bit_length() - 1]
    reach = [False] * (full + 1)
    reach[0] = True
    for cap in bins:
        nxt = reach[:]
        for m in range(full + 1):
            if reach[m]:
                rest = full ^ m
                s = rest
                while s:
                    if tot[s] <= cap + 1e-9:
                        nxt[m | s] = True
                    s = (s - 1) & rest
        reach = nxt
        if reach[full]:
            return True
    return False


def _groupings(xs: list) -> list:
    """Every way to split the outgoing salaries `xs` into groups (each set
    partition), as the groups' totals, each summed in the order given."""
    out, a = [], [0] * len(xs)

    def go(i, top):
        if i == len(xs):
            sums = [0.0] * (top + 1)
            for j, g in enumerate(a):
                sums[g] += xs[j]
            out.append(sums)
            return
        for g in range(top + 2):
            a[i] = g
            go(i + 1, max(top, g))
    go(0, -1)
    return out


def _greedy_groups(others: list, items: list, cover) -> list:
    """One more grouping past the exact sizes, built for THESE items: the
    largest item first takes the largest free salaries until its group covers
    it, and so on; what is left joins the last group. A seven-salary side that
    matched today only as {39.6, 4.9, 1.7, 2.9} for $57.6M and {6.5, 7.1} for
    $21.7M (review, 2026-12-11) read as a wait with only "all together" and
    "each alone" to try. Like them it is checked by _fits, never assumed."""
    free = sorted(others, reverse=True)
    groups = []
    for it in sorted(items, reverse=True):
        if not free:
            break
        g = [free.pop(0)]
        while free and cover(_lsum(g)) < it - 1e-9:
            g.append(free.pop(0))
        groups.append(g)
    if free:
        if groups:
            groups[-1].extend(free)
        else:
            groups.append(free)
    return [_lsum(g) for g in groups]


def _grouped_fits(fixed: list, others: list, items: list, cover) -> bool:
    """The `fixed` allowances (frozen salaries, each alone) and SOME grouping
    of `others` (combined among themselves any way) fit every item. Exact up to
    _FIT_GROUPS others; past it, all of them together, each alone, and one
    grouping built for the items (_greedy_groups, packed by best fit): strict,
    never permissive."""
    if len(others) <= _FIT_GROUPS:
        return any(_fits(fixed + [cover(s) for s in g], items) for g in _groupings(others))
    if any(_fits(fixed + [cover(s) for s in g], items)
           for g in ([_lsum(others)], list(others))):
        return True
    # the grouping built for the items is packed by best fit, which is what it
    # was built for: the exact search on it cost a heavy render 250ms more
    return _best_fit(fixed + [cover(s) for s in _greedy_groups(others, items, cover)], items)


def _side(t: TradeTeam, cfg: CBAConfig, frozen) -> tuple:
    """(need, outs, fro, oth): the incoming salaries that need matching, the
    outgoing players whose salaries count, and those players' credits frozen
    apart (in `frozen`) and free to combine."""
    need = [p.salary for p in t.in_players
            if not p.two_way and p.signed_via != "min" and not p.via_tpe]
    outs = t.counted_out()
    fro = [t.out_credit(p, cfg) for p in outs if p.name in frozen]
    oth = [t.out_credit(p, cfg) for p in outs if p.name not in frozen]
    return need, outs, fro, oth


def _within_cushion(t: TradeTeam, cfg: CBAConfig, frozen) -> bool:
    """S9.4's sliver for a side the freeze keeps apart: can it be matched with
    no group taking back more than 100% plus the $250K cushion? Then the hard
    cap is contested, as HARDCAP_APRON1 says of the same margin. Phoenix sending
    Dejounte Murray ($32.8M, frozen) for Tyler Herro ($33.0M) was told it was
    certain (review, 2026-12-11)."""
    need, _outs, fro, oth = _side(t, cfg, frozen)
    cush = lambda s: cfg.apron_match_pct * s + cfg.match_cushion
    return _grouped_fits([cush(x) for x in fro], oth, need, cush)


def _split_matches(t: TradeTeam, cfg: CBAConfig) -> bool:
    """Below the first apron, can this side be matched with its outgoing
    salaries grouped some way (everything combined is one way, tried first),
    each group taking back no more than its own matching_limit? Spec 3.1.
    The freeze is ignored: needing a frozen player combined is a wait."""
    need, _outs, fro, oth = _side(t, cfg, ())
    return _grouped_fits([], fro + oth, need, cfg.matching_limit)


def _match_plan(t: TradeTeam, cfg: CBAConfig, frozen=frozenset()) -> str | None:
    """How this team's side can be matched when the players named in `frozen`
    may not have their salaries combined with anyone's (1.11):

      None       nothing to say: no matching (it finishes under the cap, 1.9),
                 or every incoming salary fits ONE outgoing salary at 100% (one
                 may take back several), or no way at all (check_salary_matching
                 reports that);
      "combine"  only by combining salaries, the frozen ones kept apart, and
                 within 100%: hard-capped at the second apron (4b.2), refused
                 above it (3.1);
      "expand"   below the first apron, the frozen ones kept apart, only by
                 taking back more than 100% of some salary, the expanded
                 exception: hard-capped at the first apron (4a.5, S9.4);
      "wait"     only by combining a frozen salary: it waits for his freeze.

    100% is flat, as S9.4 reads the $250K cushion. Combining all of a team's
    other salaries does at 100% whatever any grouping of them does, so that
    question needs no search; above 100% each matched group earns its own
    cushion, and the groupings are searched, but only for a side the
    matching check passes (_split_matches: everything combined first, then
    separate groups, each within its own allowance, spec 3.1). A side it
    refuses gets no plan: one would say nothing true (with nothing frozen,
    "expand" is exactly its test).

    A team under the cap that takes back no more than its room allows
    (_room_allow, which _match_ceiling grants it) absorbs into room: no
    exception, nothing combined, nothing to wait for."""
    need, outs, fro, oth = _side(t, cfg, frozen)
    limit = _match_ceiling(t, cfg)
    if not need or limit is None or not outs:
        return None
    total, out = t.matchable_in(), t.matching_out(cfg)
    if (t.payroll < cfg.cap and t.payroll_after() <= cfg.apron1 + 1e-9
            and total <= _room_allow(t, cfg) + 1e-9):
        return None
    flat = lambda s: cfg.apron_match_pct * s
    if _fits([flat(t.out_credit(p, cfg)) for p in outs], need):
        return None
    if _fits([flat(x) for x in fro] + ([flat(_lsum(oth))] if oth else []), need):
        return "combine"
    if t.payroll_after() > cfg.apron1 + 1e-9:
        if not fro or total > flat(out) + 1e-9:
            return None
        # above the second apron no salary may be combined at all (3.1), so
        # waiting out a freeze changes nothing: it is the ban's case
        return "combine" if t.payroll_after() > cfg.apron2 + 1e-9 else "wait"
    # The matching check's own test (_split_matches, everything combined
    # first): a side it refuses is refused whatever the freeze, so neither
    # "expand" nor "wait" is said of it
    if not _grouped_fits([], fro + oth, need, cfg.matching_limit):
        return None
    if not fro or _grouped_fits([cfg.matching_limit(x) for x in fro], oth, need,
                                cfg.matching_limit):
        return "expand"
    return "wait"


def _release(t: TradeTeam, cfg: CBAConfig, frozen: dict, stuck: str) -> tuple:
    """(day, names): the first day a freeze ends on which this team's side is no
    longer `stuck` ("wait" or "expand"), and the frozen players whose release
    that needs. Where any one of several would do, those freed THAT day: one
    freed earlier did not do it alone, and naming him beside them gave him
    their later day (review, 2026-12-11). Freeing a player only ever adds ways
    to match, so the first such day is THE day.

    The side was still stuck the day before, so someone freed on `day` is
    always needed. When no one freed that day is needed ALONE, those of them
    whose release alone does it (beside everyone freed earlier) are named
    beside those who are, and any one of them would do: New Orleans' Jalen
    Green (Feb 3) with Porter Jr. or Mann (Feb 10) was named as Green alone,
    "until 2027-02-03", a week before it worked (review, 2026-12-16). One
    freed that day whose release does nothing alone is not named: a $2.0M
    player taking his own $2.4M back was listed as holding up a trade that
    either of two others could release (fix check, 2026-12-16). When none
    does it alone, those in some set of them that does it with no one to
    spare are named: any two of three $3.0M players with a $1.0M one take
    $9.0M, and a fourth frozen the same day, taking $8.0M back alone, was
    named beside them (final check, 2026-12-16). Past _RELEASE_SETS players
    freed that day, all of them are named."""
    for day in sorted({u for _p, u in frozen.values()}):
        free = [n for n, (_p, u) in frozen.items() if u <= day]
        still = {n for n in frozen if n not in free}
        if _match_plan(t, cfg, still) != stuck:
            need = [n for n in free if _match_plan(t, cfg, still | {n}) == stuck]
            if not any(frozen[n][1] == day for n in need):
                dayd = [n for n in free if frozen[n][1] == day and n not in need]
                ends = lambda s: _match_plan(t, cfg, still | (set(dayd) - set(s))) != stuck
                lone = [n for n in dayd if ends({n})]
                if not lone and len(dayd) <= _RELEASE_SETS:
                    sets = [set(s) for k in range(2, len(dayd) + 1)
                            for s in itertools.combinations(dayd, k) if ends(s)]
                    mins = [s for s in sets if not any(m < s for m in sets)]
                    lone = [n for n in dayd if any(n in s for s in mins)]
                need += lone or dayd
            return day, need
    return None, list(frozen)


def _aggregation_needed(t: TradeTeam, cfg: CBAConfig) -> bool:
    """The second-apron ban (3.1): must this team COMBINE outgoing salaries,
    at the flat 100% its post-trade payroll holds it to, to take salary back?

    Spec 3.1, verbatim: "Multiple players in a deal each matched separately
    (or absorbed into separate exceptions) is NOT aggregation." Confidence:
    high. The ban was nevertheless implemented as a head count --
    `len(counted_out()) >= 2 and matchable_in() > 0` -- which refuses a
    two-for-two above the second apron even when each incoming player is
    covered one-to-one by a single outgoing salary. Verified on 2026-11-20: a
    team at $230.0M sending $12.0M and $9.0M and receiving $11.0M and $8.5M
    was refused APRON2_AGGREGATION, and nothing in that trade is aggregated.
    Since 2026-12-11 one salary may also take back several players, and the
    packing is exact (_fits). One outgoing salary is never an aggregation."""
    need, outs, _fro, _oth = _side(t, cfg, ())
    if not need or _match_ceiling(t, cfg) is None or len(outs) < 2:
        return False
    return not _fits([cfg.apron_match_pct * t.out_credit(p, cfg) for p in outs], need)


def _tpe_live(tpe: TradeException, td: str) -> bool:
    """Usable on `td` (ISO): through its expiry day, as utils.trade_exception_live
    reads data/trade_exceptions_2026_27.csv for the page's own date."""
    return not tpe.expires or tpe.expires >= td


def _snt_tpes_used(t: TradeTeam, cfg: CBAConfig, td: str) -> list["TradeException"]:
    """The S&T-generated exceptions this trade would actually draw on."""
    if not any(p.via_tpe and not p.two_way for p in t.in_players):
        return []
    assign, _unfit = _assign_tpes(t, cfg, td)   # [(player, tpe_index), ...]
    return [t.tpes[i] for i in sorted({i for _p, i in assign}) if t.tpes[i].snt]


def _assign_tpes(t: TradeTeam, cfg: CBAConfig, td: str):
    """Deterministically assign via_tpe incoming players to the team's
    exceptions still live on `td`. Fit = exception amount + the $250K
    allowance, SHARED by every player absorbed into that exception. Players are
    placed largest-salary first into the exception that fits with, in order of
    preference, no prior-season hard-cap trigger, then the tightest remaining
    capacity. Mirrored line-for-line by the JS engine; keep both in sync."""
    flagged = sorted((p for p in t.in_players if p.via_tpe and not p.two_way),
                     key=lambda p: (-p.salary, p.name))
    cap = [tpe.amount + cfg.match_cushion for tpe in t.tpes]
    assign, unfit = [], []
    for p in flagged:
        best = -1
        for i, tpe in enumerate(t.tpes):
            if cap[i] + 1e-9 < p.salary or not _tpe_live(tpe, td):
                continue
            if best < 0 or ((tpe.prior_season, cap[i])
                            < (t.tpes[best].prior_season, cap[best])):
                best = i
        if best < 0:
            unfit.append(p)
        else:
            cap[best] -= p.salary
            assign.append((p, best))
    return assign, unfit


def _lapsed(t: TradeTeam, td: str, at_least: float) -> str:
    """Text only: the exceptions of at least `at_least` that this team holds
    but that are gone by `td`. A trade that waits is asked about a later day,
    and there "no exception" needs its reason: the one it was built on lapsed."""
    gone = [x for x in t.tpes if not _tpe_live(x, td) and x.amount >= at_least - 1e-9]
    if not gone:
        return ""
    return (f" {t.abbr}'s " + _and([f"${_fx(x.amount, 2)}M " + (f"{x.label} " if x.label else "")
                                    + f"exception (expired {x.expires})" for x in gone])
            + " can no longer be used.")


def check_tpe_usage(trade: Trade, cfg: CBAConfig):
    """Spec 2.x: an incoming player may be absorbed into an outstanding
    traded-player exception INSTEAD of salary matching. Using an exception
    created in a prior season hard-caps the team at the first apron, so a team
    finishing above it cannot use one at all (S9 conservative reading of
    Art. VII 2(e)(4) row F)."""
    v, n = [], []
    td = trade.trade_date
    for t in trade.teams:
        flagged = [p for p in t.in_players if p.via_tpe and not p.two_way]
        if not flagged:
            continue
        live = [tpe for tpe in t.tpes if _tpe_live(tpe, td)]
        if not live:
            v.append(Violation(
                "TPE_NONE", t.abbr,
                f"{t.abbr} has no outstanding trade exception to absorb "
                f"{flagged[0].name} into." + _lapsed(t, td, 0.0),
                "CBA Art. VII 6(j)(2)"))
            continue
        assign, unfit = _assign_tpes(t, cfg, td)
        for p in unfit:
            biggest = max(tpe.amount for tpe in live)
            v.append(Violation(
                "TPE_FIT", t.abbr,
                f"{p.name} (${_fx(p.salary, 1)}M) does not fit in {t.abbr}'s remaining "
                f"trade exceptions (largest: ${_fx(biggest, 2)}M plus the "
                f"${_fx(cfg.match_cushion, 2)}M allowance)."
                + _lapsed(t, td, p.salary - cfg.match_cushion),
                "CBA Art. VII 6(j)(2)"))
        used: dict[int, list[TradePlayer]] = {}
        for p, i in assign:
            used.setdefault(i, []).append(p)
        for i in sorted(used):
            tpe, ps = t.tpes[i], used[i]
            names = " and ".join(p.name for p in ps)
            total = _lsum(p.salary for p in ps)
            n.append(CapNote(
                "TPE_ABSORB", t.abbr,
                f"{names} (${_fx(total, 1)}M) fits into {t.abbr}'s ${_fx(tpe.amount, 2)}M "
                + (f"{tpe.label} " if tpe.label else "")
                + "trade exception, so no salary matching is needed there."))
        if any(t.tpes[i].prior_season for i in used):
            if t.payroll_after() > cfg.apron1 + 1e-9:
                v.append(Violation(
                    "TPE_PRIOR_APRON1", t.abbr,
                    f"{t.abbr} cannot use a trade exception created last season "
                    f"while finishing above the first apron (${_fx(cfg.apron1, 1)}M); "
                    f"this trade puts it at ${_fx(t.payroll_after(), 1)}M.",
                    "CBA Art. VII 2(e)(4) row F"))
            else:
                n.append(CapNote(
                    "HARDCAP_APRON1_TPE", t.abbr,
                    f"Using a trade exception created last season hard-caps "
                    f"{t.abbr} at the first apron (${_fx(cfg.apron1, 1)}M) for the "
                    f"rest of the season." + _already_capped(t, cfg, cfg.apron1)))
    return v, n


def check_apron2_restrictions(trade: Trade, cfg: CBAConfig):
    """Spec 3.1/3.2/3.4: post-trade second-apron teams cannot aggregate, send
    cash, or take salary back against a player they signed and traded away."""
    v, n = [], []
    td = _iso(trade.trade_date)
    for t in trade.teams:
        after = t.payroll_after()
        snt_tpes = _snt_tpes_used(t, cfg, trade.trade_date)
        if after > cfg.apron2 + 1e-9:
            if _aggregation_needed(t, cfg):
                v.append(Violation(
                    "APRON2_AGGREGATION", t.abbr,
                    f"{t.abbr} would finish above the second apron (${_fx(cfg.apron2, 1)}M) "
                    f"and cannot combine two or more outgoing salaries to take salary back.",
                    "CBA Art. VII 6(j)(1)(ii); 2(e)(4) row H"))
            if t.cash_out > 0:
                v.append(Violation(
                    "APRON2_CASH", t.abbr,
                    f"{t.abbr} would finish above the second apron and cannot send cash "
                    f"in a trade.",
                    "CBA Art. VII 2(e)(4) row I"))
            # Row J (spec 3.4), which was implemented in NEITHER engine: a
            # second-apron team may not take salary back against a contract it
            # signed and traded away. Verified live on 2026-11-20 at Denver's
            # own published figures -- absorbing $9.0M into its $10.23M Peyton
            # Watson S&T exception finished DEN at $227.1M, $5.45M above the
            # second apron on our TAX basis, and returned legal with no
            # violation. Our own trade_exceptions ledger already called that
            # exception "UNUSABLE while DEN is over the second apron", sourced
            # to three named reporters, and nothing read it.
            # NOT widened into a blanket S&T ban: spec section 9 item 7 says a
            # PURE outbound dump with nothing taken back is legal per the CBA
            # text and only contested in the media, so it stays allowed.
            for tpe in snt_tpes:
                v.append(Violation(
                    "APRON2_SNT_TPE", t.abbr,
                    f"{t.abbr} would finish above the second apron and cannot absorb "
                    f"salary into the ${_fx(tpe.amount, 2)}M "
                    f"{tpe.label + ' ' if tpe.label else ''}exception, which was "
                    f"generated by signing and trading a player away.",
                    "CBA Art. VII 2(e)(4) row J"))
            if t.matchable_in() > 0:
                for p in t.out_players:
                    if p.snt_out and not p.two_way:
                        v.append(Violation(
                            "APRON2_SNT_MATCH", t.abbr,
                            f"{t.abbr} would finish above the second apron and cannot "
                            f"use {p.name}'s outgoing salary as matching credit, because "
                            f"he was signed and traded.",
                            "CBA Art. VII 2(e)(4) row J"))
        else:
            # below apron 2 post-trade: these actions are legal but hard-cap (4b)
            # A team whose PUBLISHED apron-basis salary already exceeds the
            # second apron cannot be hard-capped at it, so say the true thing.
            # Text only: same codes, same verdict, parity untouched.
            over = (t.apron_salary is not None and t.apron_salary > cfg.apron2)
            why = (f" NOTE: {t.abbr}'s published apron-basis salary is "
                   f"${_fx(t.apron_salary, 1)}M, already above the second apron. "
                   f"On that basis this is prohibited outright rather than "
                   f"hard-capping. HoopsValue prices trades on tax-basis "
                   f"salary, which excludes unlikely incentives."
                   if over else "")
            # Only when combining is how the side is matched: a team that must
            # take back more than 100% somewhere is hard-capped at the FIRST
            # apron (HARDCAP_APRON1 or _FREEZE), which binds first, and one
            # waiting out a freeze is not combining yet (AGGREGATION_WAIT)
            if _match_plan(t, cfg, set(_frozen_at(t, cfg, td))) == "combine":
                n.append(CapNote(
                    "HARDCAP_APRON2_AGG", t.abbr,
                    f"Aggregating salaries hard-caps {t.abbr} at the second apron "
                    f"(${_fx(cfg.apron2, 1)}M) for the rest of the season."
                    + _already_capped(t, cfg, cfg.apron2) + why))
            if t.cash_out > 0:
                n.append(CapNote(
                    "HARDCAP_APRON2_CASH", t.abbr,
                    f"Sending cash hard-caps {t.abbr} at the second apron "
                    f"(${_fx(cfg.apron2, 1)}M) for the rest of the season."
                    + _already_capped(t, cfg, cfg.apron2) + why))
            # spec 4b.4: the same two row-J actions hard-cap below the line
            if snt_tpes or (t.matchable_in() > 0
                            and any(p.snt_out and not p.two_way for p in t.out_players)):
                n.append(CapNote(
                    "HARDCAP_APRON2_SNT", t.abbr,
                    f"Taking salary back against a signed-and-traded contract hard-caps "
                    f"{t.abbr} at the second apron (${_fx(cfg.apron2, 1)}M) for the rest of "
                    f"the season." + _already_capped(t, cfg, cfg.apron2)))
    return v, n


def check_hard_caps(trade: Trade, cfg: CBAConfig):
    """Spec 4c.1: an existing hard cap is an absolute ceiling."""
    v, n = [], []
    for t in trade.teams:
        if t.hard_cap is not None and t.payroll_after() > t.hard_cap + 1e-9:
            v.append(Violation(
                "HARD_CAP_EXCEEDED", t.abbr,
                f"{t.abbr} is hard-capped at ${_fx(t.hard_cap, 1)}M this season and this "
                f"trade would put it at ${_fx(t.payroll_after(), 1)}M. A hard cap cannot "
                f"be exceeded for any reason.",
                "CBA Art. VII 2(e)(2)"))
    return v, n


def check_stepien(trade: Trade, cfg: CBAConfig):
    """Spec 5.1-5.5 + S9.15: no two consecutive future drafts without a first;
    swaps keep the year covered; an incoming pick that might not convey does
    not cover its year (pick_covers_year); 7-draft horizon."""
    v, n = [], []
    horizon_last = cfg.next_draft_year + cfg.pick_trade_horizon_drafts - 1
    for t in trade.teams:
        for p in t.out_picks + t.in_picks:
            if p.year > horizon_last:
                v.append(Violation(
                    "PICK_HORIZON", t.abbr,
                    f"The {p.year} pick is beyond the seven-draft limit "
                    f"(latest tradable draft: {horizon_last}).",
                    "NBA By-Laws / CBA pick-trading horizon"))
        # The consecutive-gap test only applies to a team actually sending a
        # first out of this trade; without an ownership ledger an empty list
        # would falsely read as "owns no firsts anywhere".
        sends_first = any(p.round == 1 and not p.swap for p in t.out_picks)
        if not sends_first:
            continue
        if not t.owned_future_firsts:
            n.append(CapNote(
                "STEPIEN_UNKNOWN", t.abbr,
                f"{t.abbr}'s future first-round ownership is not loaded, so the "
                f"Stepien rule was not checked for this trade."))
            continue
        before = set(t.owned_future_firsts)
        counts = ({int(y): n for y, n in t.future_first_counts.items()}
                  if t.future_first_counts else {y: 1 for y in before})
        # Only a pick that COVERS its year changes coverage, in either
        # direction: sending a protected pick or a claim never took a first
        # away, and a team keeps a year while it still holds another covering
        # first in it. A swap keeps the year covered (5.5).
        for p in t.out_picks:
            if p.round == 1 and not p.swap and pick_covers_year(p):
                counts[p.year] = counts.get(p.year, 0) - 1
        for p in t.in_picks:
            if p.round == 1 and not p.swap and pick_covers_year(p):
                counts[p.year] = counts.get(p.year, 0) + 1   # might not convey: no cover (S9.15)
        covered = {y for y, n in counts.items() if n > 0}
        # The rule bars trades that CREATE a consecutive-gap pair. A team whose
        # ledger already shows a conservative gap (protection structures the
        # league approved) is not violated by unrelated pick trades -- only a
        # NEW consecutive pair introduced by this trade counts.
        years = range(cfg.next_draft_year, horizon_last + 1)

        def _pairs(cov):
            run = [y for y in years if y not in cov]
            return {(a, b) for a, b in zip(run, run[1:]) if b == a + 1}

        new_pairs = _pairs(covered) - _pairs(before)
        if new_pairs:
            a, b = sorted(new_pairs)[0]
            v.append(Violation(
                "STEPIEN", t.abbr,
                f"{t.abbr} could be left without a first-round pick in "
                f"{a} and {b}, two consecutive future drafts. Teams must keep a "
                f"first in at least every other future draft.",
                "NBA By-Laws sec. 7 (Stepien rule)"))
    return v, n


def check_sign_and_trade(trade: Trade, cfg: CBAConfig):
    """Spec 6.4/6.5: no S&T once the season starts; the acquiring team must
    finish below the first apron and is hard-capped there."""
    v, n = [], []
    td = _iso(trade.trade_date)
    for t in trade.teams:
        for p in t.out_players:
            if p.snt_out:
                credit = t.out_credit(p, cfg)
                n.append(CapNote(
                    "SNT_BUILDER", t.abbr,
                    f"{p.name} signs a new deal (${_fx(p.salary, 1)}M starting salary) "
                    f"with {t.abbr} and is traded immediately"
                    + (f"; base year compensation counts that as only "
                       f"${_fx(credit, 1)}M of outgoing salary for {t.abbr}'s "
                       f"matching." if credit < p.salary - 1e-9 else ".")))
        snt_in = [p for p in t.in_players if p.signed_via == "sign_and_trade"]
        if not snt_in:
            continue
        if not _is_offseason(td):
            v.append(Violation(
                "SNT_SEASON", t.abbr,
                "Sign-and-trades are only allowed before the regular season starts.",
                "CBA Art. VII 8(e)(1)(v)"))
        if t.payroll_after() > cfg.apron1 + 1e-9:
            v.append(Violation(
                "SNT_APRON1", t.abbr,
                f"{t.abbr} cannot finish a sign-and-trade above the first apron "
                f"(${_fx(cfg.apron1, 1)}M); this trade puts it at ${_fx(t.payroll_after(), 1)}M.",
                "CBA Art. VII 2(e)(4) row C"))
        else:
            n.append(CapNote(
                "HARDCAP_APRON1_SNT", t.abbr,
                f"Acquiring a sign-and-trade player hard-caps {t.abbr} at the first "
                f"apron (${_fx(cfg.apron1, 1)}M) for the rest of the season."
                + _already_capped(t, cfg, cfg.apron1)))
    return v, n


def _tradeable_from(p: TradePlayer, cfg: CBAConfig) -> tuple:
    """(the first day a signing lets `p` be traded, the rule's cite), or
    (None, "") when his signing puts no wait on him (spec 7.1, 7.2, 7.7, 5.10)."""
    if not p.signed_date:
        return None, ""
    sd = _iso(p.signed_date)
    if p.two_way or p.signed_via == "draftee":
        return sd.fromordinal(sd.toordinal() + cfg.draftee_wait_days), "CBA 30-day rule"
    # 7.7(c): a veteran extension over the extend-and-trade limits (CBA Art.
    # VII 8(e)(2), 7(a)(3)(iii)(B), 5(a)(4): five seasons with the current one,
    # a first year above the greater of 120% of the old salary and 120% of the
    # estimated average salary, or a later raise or cut over 5% of the first
    # year) "may not be traded before six (6) months following the date on
    # which such Extension ... was signed" (8(f)(i)). No Dec 15 floor: the
    # player was already under contract. Until 2026-12-21 neither engine had
    # it, and the page let Saddiq Bey, extended 2026-09-17, be traded
    # (Barrett: "fix saddiq").
    if p.signed_via == "extension":
        return (_add_months(sd, cfg.extension_wait_months),
                "CBA Art. VII 8(f)(i) (six-month extension rule)")
    if p.signed_via == "bird_resign" and (p.raise_pct or 0) > 20.0:   # S9.10: strictly >20%
        return (max(_add_months(sd, cfg.recently_signed_months), _iso(cfg.jan15_floor)),
                "CBA Art. VII 8(d)(iii) (Jan 15 rule)")
    if p.signed_via != "sign_and_trade":       # initial S&T leg exempt (6.8)
        return (max(_add_months(sd, cfg.recently_signed_months), _iso(cfg.recently_signed_floor)),
                "CBA Art. VII 8(d) (Dec 15 rule)")
    return None, ""


def check_player_eligibility(trade: Trade, cfg: CBAConfig):
    """Spec 7.1/7.2/7.3/7.9, 5.10, 1.11: signing-date freezes, league rulings,
    consent, aggregation wait."""
    v, n = [], []
    td = _iso(trade.trade_date)
    for t in trade.teams:
        for p in t.out_players:
            if p.untradeable:
                # 7.9: a league ruling, which no day lifts this season, so no
                # plan "works from" one; and the signing's wait is not
                # reported beside it (Gary Trent Jr. is on the Jan 15 list
                # too, and read "cannot be traded until 2027-01-15")
                v.append(Violation(
                    "UNTRADEABLE", t.abbr,
                    f"{p.name} cannot be traded this season.",
                    p.untradeable))
            elif p.signed_date:
                ok_from, cite = _tradeable_from(p, cfg)
                # no signing date in the text: most are a reported MONTH, which
                # printed as a day that never happened (the JS engine matches).
                # An extension's day is exact (data/special_trade_dates), and
                # "signed recently" would be wrong of a deal signed in
                # September that is waited out into March, so it says what.
                what = (f"signed an extension on {p.signed_date}"
                        if p.signed_via == "extension" else "signed recently")
                if ok_from and td < ok_from:
                    v.append(Violation(
                        "RECENTLY_SIGNED", t.abbr,
                        f"{p.name} {what} and cannot be traded "
                        f"until {ok_from.isoformat()}.",
                        cite))
            if p.consent_required:
                n.append(CapNote(
                    "CONSENT", t.abbr,
                    f"{p.name} must consent to this trade (no-trade rights)."))
        # 1.11: frozen players block the trade only when one of their salaries
        # has to be COMBINED with others' (spec 3.1); alone, each is tradeable.
        # Named: those whose freeze holds this side up (_release says who), so
        # the list never names a later day than the one the trade works from
        frozen = _frozen_at(t, cfg, td)
        if frozen and _match_plan(t, cfg, set(frozen)) == "wait":
            for name in _release(t, cfg, frozen, "wait")[1]:
                p, until = frozen[name]
                v.append(Violation(
                    "AGGREGATION_WAIT", t.abbr,
                    f"{p.name} was acquired on {p.acquired_date} and cannot be "
                    f"combined with other salaries until {until.isoformat()}.",
                    "CBA Art. VII 6(j)(4)(i)"))
    return v, n


def check_cash_and_roster(trade: Trade, cfg: CBAConfig):
    """Spec 8.1/8.4/8.5: annual cash limits; post-trade roster bounds."""
    v, n = [], []
    td = _iso(trade.trade_date)
    max_roster = cfg.roster_max_offseason if _is_offseason(td) else cfg.roster_max_inseason
    for t in trade.teams:
        # Sending and receiving are SEPARATE limits of the same size, each
        # counted over the league year (8.1). Until 2026-12-15 every team
        # started at $0 sent and nothing checked the receiving side: Cleveland,
        # with $7.35M already sent, could add $8.0M more.
        if t.cash_out > 0 and t.cash_sent_ytd + t.cash_out > cfg.cash_annual_limit + 1e-9:
            v.append(Violation(
                "CASH_LIMIT", t.abbr,
                f"{t.abbr} would exceed the ${_fx(cfg.cash_annual_limit, 3)}M annual "
                f"limit on cash sent in trades "
                f"(${_fx(t.cash_sent_ytd, 2)}M already sent + ${_fx(t.cash_out, 2)}M here).",
                "CBA Art. VII 8(a)"))
        if t.cash_in > 0 and t.cash_received_ytd + t.cash_in > cfg.cash_annual_limit + 1e-9:
            v.append(Violation(
                "CASH_RECEIVE_LIMIT", t.abbr,
                f"{t.abbr} would exceed the ${_fx(cfg.cash_annual_limit, 3)}M annual "
                f"limit on cash received in trades "
                f"(${_fx(t.cash_received_ytd, 2)}M already received + ${_fx(t.cash_in, 2)}M here).",
                "CBA Art. VII 8(a)"))
        std_delta = (len([p for p in t.in_players if not p.two_way])
                     - len([p for p in t.out_players
                            if not p.two_way and not p.snt_out]))
        roster_after = t.roster_size + std_delta
        if roster_after > max_roster:
            v.append(Violation(
                "ROSTER_MAX", t.abbr,
                f"{t.abbr} would have {roster_after} standard contracts; the limit is "
                f"{max_roster} {'in the offseason' if max_roster == cfg.roster_max_offseason else 'during the season'}. "
                f"Waive or include another player first.",
                "roster limits (15+3 in season, 21 offseason)"))
        if roster_after < cfg.roster_min:
            n.append(CapNote(
                "ROSTER_MIN", t.abbr,
                f"{t.abbr} drops to {roster_after} standard contracts; below "
                f"{cfg.roster_min} is only allowed for two weeks at a time."))
        # Two-way slots. Until 2026-11-19 nothing checked this, and nothing had
        # to: the page hardcoded two_way=false, so an incoming two-way counted
        # as a standard contract and ROSTER_MAX bounded it by accident. Making
        # two-ways invisible to the 15-man count REMOVED that accidental bound,
        # so a team could be told "TRADE WORKS" while ending up with four.
        # 29 of 30 teams carry exactly three, so it was reachable almost
        # anywhere. Taking a case out of one limit unbounds whatever else that
        # limit was quietly holding.
        tw_delta = (len([p for p in t.in_players if p.two_way])
                    - len([p for p in t.out_players if p.two_way and not p.snt_out]))
        tw_after = t.two_way_size + tw_delta
        if tw_after > cfg.two_way_slots:
            v.append(Violation(
                "TWO_WAY_SLOTS", t.abbr,
                f"{t.abbr} would hold {tw_after} two-way contracts; the limit "
                f"is {cfg.two_way_slots}. The receiving team needs an open "
                f"two-way slot, so send one back or convert one first.",
                "CBA Art. II 11(b) (two-way roster limit)"))
    return v, n


def _in_trade_window(td: date, cfg: CBAConfig) -> bool:
    """From the day after the trade deadline through the regular season's last
    day, no team can trade at all."""
    return _iso(cfg.trade_deadline) < td < _iso(cfg.trading_reopens)


def _season_over_by(cfg: CBAConfig) -> date:
    """The last day a team can still be playing: the last possible Finals game
    once the NBA announces it, else the cap year's last day."""
    if cfg.finals_last_day:
        return _iso(cfg.finals_last_day)
    return date(_iso(cfg.trade_deadline).year, 6, 30)


def check_trade_window(trade: Trade, cfg: CBAConfig):
    """After the deadline a team can trade again only once its own season is
    over (Hoops Rumors' 2026 deadline primer; the Desmond Bane trade went
    official during the 2025 Finals). So no team can trade from the day after
    the deadline through the regular season's last day (TRADE_WINDOW, which the
    page treats as a wait: "Works after the season"), and from `trading_reopens`
    until the Finals end only a team that is out can (TRADE_AFTER_SEASON, a
    note: nothing here knows who is still playing). Until 2026-12-15 neither
    engine knew any of it: a trade dated after the deadline read "Trade works",
    or "Works from" a day no trade could be made."""
    v, n = [], []
    td = _iso(trade.trade_date)
    if _in_trade_window(td, cfg):
        v.append(Violation(
            "TRADE_WINDOW", "",
            f"No trade can be made after the trade deadline ({cfg.trade_deadline}) until "
            f"the regular season is over. From {cfg.trading_reopens} a team can trade again "
            f"once its own season ends.",
            "NBA trade deadline (3:00 pm ET on deadline day)"))
    elif _iso(cfg.trading_reopens) <= td <= _season_over_by(cfg):
        n.append(CapNote(
            "TRADE_AFTER_SEASON", "",
            "Until the Finals end, a team can trade only once its own season is over: a "
            "team still in the play-in or the playoffs cannot until it is eliminated."))
    return v, n


def check_minimum_aggregation(trade: Trade, cfg: CBAConfig):
    """Spec 1.7 (CBA Art. VII 6(j)(4)(ii)), the anti-stuffing rule: outside
    December 15 to the trade deadline, a team combining three or more outgoing
    contracts to take back FEWER players may include at most ONE minimum
    contract among them (signed_via "min"). Between those dates it is
    suspended. Read conservatively: any such side that needs matching at all.
    In neither engine until 2026-12-15 (Barrett: "do all this"). An outgoing
    sign-and-trade contract counts among the three: spec 6.7 aggregates it
    "subject to ... minimum-contract anti-stuffing", and the second-apron ban
    counts it too (it was left out until 2026-12-16; it is never a minimum)."""
    v, n = [], []
    td = _iso(trade.trade_date)
    if _iso(cfg.recently_signed_floor) <= td <= _iso(cfg.trade_deadline):
        return v, n
    for t in trade.teams:
        outs = t.counted_out()
        back = [p for p in t.in_players if not p.two_way]
        if len(outs) < 3 or len(back) >= len(outs):
            continue
        if t.matchable_in() <= 0 or _match_ceiling(t, cfg) is None:
            continue
        mins = [p for p in outs if p.signed_via == "min"]
        if len(mins) > 1:
            v.append(Violation(
                "MIN_AGGREGATION", t.abbr,
                f"{t.abbr} sends {len(outs)} contracts for {len(back)}, and {len(mins)} of "
                f"them are minimum contracts. Outside December 15 to the trade deadline, a "
                f"team combining three or more salaries to take back fewer players may "
                f"include only one minimum contract.",
                "CBA Art. VII 6(j)(4)(ii)"))
    return v, n


CHECKS = [
    check_trade_window,
    check_balanced_legs,
    check_salary_matching,
    check_tpe_usage,
    check_apron2_restrictions,
    check_hard_caps,
    check_stepien,
    check_sign_and_trade,
    check_player_eligibility,
    check_cash_and_roster,
    check_minimum_aggregation,
]


def byc_outgoing(prior_salary: float, new_salary: float) -> float:
    """Spec 6.6: the sending team's matching number for a BYC sign-and-trade."""
    return max(prior_salary, 0.5 * new_salary)


def validate(trade: Trade, cfg: CBAConfig) -> TradeVerdict:
    violations: list[Violation] = []
    notes: list[CapNote] = []
    for chk in CHECKS:
        cv, cn = chk(trade, cfg)
        violations.extend(cv)
        notes.extend(cn)
    # the LOWER line where a team trips both: a first-apron hard cap binds
    # before a second-apron one (a dict built in note order kept the last)
    hardcap_notes: dict = {}
    for x in notes:
        if x.code.startswith("HARDCAP"):
            lvl = cfg.apron1 if "APRON1" in x.code else cfg.apron2
            hardcap_notes[x.team] = min(lvl, hardcap_notes.get(x.team, lvl))
    impact = [
        TeamImpact(
            abbr=t.abbr,
            payroll_before=round(t.payroll, 1),
            payroll_after=round(t.payroll_after(), 1),
            room_to_tax=round(cfg.tax_line - t.payroll_after(), 1),
            room_to_apron1=round(cfg.apron1 - t.payroll_after(), 1),
            room_to_apron2=round(cfg.apron2 - t.payroll_after(), 1),
            roster_after=t.roster_size
            + len([p for p in t.in_players if not p.two_way])
            - len([p for p in t.out_players if not p.two_way and not p.snt_out]),
            hard_cap_triggered=hardcap_notes.get(t.abbr),
        )
        for t in trade.teams
    ]
    return TradeVerdict(legal=not violations, violations=violations,
                        notes=notes, impact=impact)
