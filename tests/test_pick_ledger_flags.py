"""Three pick-ledger facts that used to live in prose, and now live in columns.

The Trade Machine reads `notes` for nothing. It renders them, and that is all.
So any FACT written only into that column is invisible to the engine, and three
separate obligations were being carried there.

1. FORFEITED. On 2026-09-02 the league stripped the Clippers of five firsts.
   Four were LAC's own, and under this file's deviations-only rule a retained
   own pick emits no row -- so "stripped" and "ordinary" looked identical, and
   the builder generated five clean default picks. The tool offered picks that
   will never be made.

2. FROZEN. A freeze was enforced by scanning `notes` for the words frozen /
   untradeable / untradable. That made an English sentence load-bearing, and it
   inverted both Suns picks for months:

       PHX 2032  frozen per two trackers, NO ROW AT ALL  -> offered as clean
       PHX 2033  clean, held by CHA, notes MENTIONED 2032 -> silently dropped

   A remark about one pick disabled a different one, and the pick the remark
   was about stayed tradeable. Both halves were wrong at once, in opposite
   directions, which is why neither showed up as a missing-pick complaint.

3. GUARANTEED-FIRST (Stepien coverage). `protection` was carrying two
   incompatible meanings: "might not convey to the holder at all" and "a swap
   on a pick the origin keeps either way". Everything with a protection string
   got the first reading, so five teams showed no guaranteed first in a year
   they are in fact guaranteed one. That direction makes the tool REFUSE legal
   trades, which is the quiet failure -- a refused trade looks like a rule
   working.

WHAT THESE TESTS DO NOT DO is read the committed CSV and check it still says
what it says. That is the shape that let four mutations survive earlier in this
work: a test that reads an already-correct artifact passes no matter what the
code does. Every test below either drives `build_pick_ledger.main()` over a
SYNTHETIC ledger it wrote itself, or calls `utils.pick_is_tradeable` directly.
The committed file is checked only by the guard at the bottom, whose whole job
is to find a fact recorded in prose and nowhere else.
"""
from __future__ import annotations
import csv
import importlib
import io
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

LEDGER = ROOT / "data" / "pick_ledger.csv"
FIELDS = ["asof", "year", "origin", "controlled_by", "protection", "swap_with",
          "notes", "source", "round", "swap_holder", "forfeited", "frozen",
          "guaranteed_first"]
KEYWORDS = ("frozen", "untradeable", "untradable")


def _committed():
    text = LEDGER.read_text(encoding="utf-8")
    body = "\n".join(l for l in text.splitlines()
                     if l.strip() and not l.lstrip().startswith("#"))
    return list(csv.DictReader(io.StringIO(body)))


def _build(tmp_path, rows, verified="2026-07-27"):
    """Run the REAL builder over a synthetic ledger and return its JSON.

    Monkeypatching module state rather than reimplementing the rules: the
    coverage and forfeit logic under test is the logic that ships.
    """
    src = tmp_path / "pick_ledger.csv"
    out = tmp_path / "pick_ledger.json"
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=FIELDS, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: r.get(k, "") for k in FIELDS})
    src.write_text(f"# synthetic\n# verified_asof: {verified}\n" + buf.getvalue(),
                   encoding="utf-8")

    mod = importlib.import_module("build_pick_ledger")
    importlib.reload(mod)
    mod.SRC, mod.OUT = src, out
    mod.main()
    return json.loads(out.read_text())["teams"]


def _row(year, origin, controlled_by, **kw):
    base = {"asof": "2026-12-01", "year": str(year), "origin": origin,
            "controlled_by": controlled_by, "round": "1"}
    base.update({k: str(v) for k, v in kw.items()})
    return base


# ── 1. forfeited ─────────────────────────────────────────────────────────────

def test_forfeited_pick_reaches_nobody(tmp_path):
    teams = _build(tmp_path, [_row(2030, "LAC", "LAC", forfeited=1)])
    holders = [t for t, v in teams.items()
               if any(p["year"] == 2030 and p["origin"] == "LAC"
                      and p.get("round", 1) == 1 for p in v["controls"])]
    assert holders == [], f"a forfeited pick is offered by {holders}"
    assert 2030 not in teams["LAC"]["covered"], \
        "a forfeited pick must not cover its Stepien year -- the team has no first"


def test_forfeited_pick_does_not_break_the_thirty_per_year_invariant(tmp_path):
    # the builder asserts exactly 30 firsts per draft year. A forfeited pick is
    # still an origin-year slot, so dropping it from `controls` must not drop it
    # from that count -- otherwise the invariant fires and nothing builds.
    _build(tmp_path, [_row(y, "LAC", "LAC", forfeited=1)
                      for y in (2030, 2031, 2032, 2033)])


def test_an_acquired_pick_can_be_forfeited_too(tmp_path):
    # IND 2029 had been recorded as controlled by LAC. Forfeiting it must
    # extinguish it, NOT hand it back to Indiana.
    teams = _build(tmp_path, [_row(2029, "IND", "IND", forfeited=1)])
    for t, v in teams.items():
        for p in v["controls"]:
            # round 1 only. The builder still generates the round-2 default for
            # this same (origin, year) -- forfeiting a first does not forfeit
            # the second, and an unfiltered assertion here fails on that
            # perfectly correct second rather than on anything under test.
            if p.get("round", 1) != 1:
                continue
            assert not (p["year"] == 2029 and p["origin"] == "IND"), \
                f"extinguished pick resurfaced under {t}"


def test_forfeit_flag_is_off_by_default(tmp_path):
    teams = _build(tmp_path, [_row(2030, "LAC", "LAC")])
    assert any(p["year"] == 2030 and p["origin"] == "LAC"
               for p in teams["LAC"]["controls"]), \
        "an ordinary row must stay tradeable; the flag has to be opt-in"


# ── 2. frozen ────────────────────────────────────────────────────────────────

def test_frozen_pick_is_kept_and_covers_but_cannot_be_traded(tmp_path):
    from utils import pick_is_tradeable
    teams = _build(tmp_path, [_row(2032, "PHX", "PHX", frozen=1)])
    held = [p for p in teams["PHX"]["controls"]
            if p["year"] == 2032 and p["origin"] == "PHX"]
    assert held, "a frozen pick is still OWNED; it must stay in controls"
    assert not pick_is_tradeable(held[0]), "a frozen pick must not be tradeable"
    assert 2032 in teams["PHX"]["covered"], \
        "a frozen pick still covers its Stepien year -- the team holds a first"


def test_prose_alone_cannot_freeze_a_pick():
    """The PHX 2033 half of the inversion, as an executable assertion."""
    from utils import pick_is_tradeable
    mentions = {"notes": "Note PHX 2032 own first is FROZEN (untradeable) "
                         "through 2027-28 - see caveats.", "frozen": False}
    assert pick_is_tradeable(mentions), (
        "a pick whose notes merely MENTION another pick's freeze must stay "
        "tradeable -- this exact sentence cost Charlotte a first for months")


def test_a_declared_freeze_does_not_need_prose_to_be_enforced():
    from utils import pick_is_tradeable
    assert not pick_is_tradeable({"notes": "", "frozen": True}), (
        "the column alone must enforce the freeze; PHX 2032 was offered as "
        "clean precisely because the only record of it was prose elsewhere")


@pytest.mark.parametrize("word", KEYWORDS)
def test_every_keyword_is_inert_without_the_column(word):
    from utils import pick_is_tradeable
    assert pick_is_tradeable({"notes": f"... {word} ...", "frozen": False})


# ── 3. guaranteed_first (Stepien coverage) ───────────────────────────────────

SWAP = "1 Own; 2-30 Own or SAS (SAS swap applies only if BOS lands 2-30)"


def test_protection_string_alone_still_zeroes_coverage(tmp_path):
    # the historic reading, preserved for rows that do not declare an answer
    teams = _build(tmp_path, [_row(2028, "BOS", "BOS", protection=SWAP)])
    assert 2028 not in teams["BOS"]["covered"]


def test_declared_guarantee_covers_despite_the_protection_string(tmp_path):
    teams = _build(tmp_path, [_row(2028, "BOS", "BOS", protection=SWAP,
                                   guaranteed_first=1)])
    assert 2028 in teams["BOS"]["covered"], (
        "a swap the origin always survives holding a first MUST cover its "
        "year; counting it as uncovered makes the tool refuse legal trades")


def test_declared_zero_withholds_coverage_from_an_otherwise_clean_pick(tmp_path):
    # PHI 2028 can join a pool and be lost outright even though the columns,
    # read mechanically, would call it covered. The 0 has to win.
    teams = _build(tmp_path, [_row(2028, "PHI", "PHI", guaranteed_first=0)])
    assert 2028 not in teams["PHI"]["covered"], \
        "an explicit 0 must outrank the mechanical inference"


def test_guarantee_credits_the_controller_not_the_origin(tmp_path):
    teams = _build(tmp_path, [_row(2029, "ORL", "MEM", protection="top-2",
                                   guaranteed_first=1)])
    assert 2029 in teams["MEM"]["covered"]
    assert 2029 not in teams["ORL"]["covered"], \
        "coverage follows whoever ends up holding the pick"


def test_blank_guarantee_leaves_the_swap_inference_intact(tmp_path):
    # own pick encumbered only by a swap, no protection string: the pre-existing
    # rule already covered it, and this column must not have disturbed that.
    teams = _build(tmp_path, [_row(2030, "MIN", "MIN", swap_with="SAS")])
    assert 2030 in teams["MIN"]["covered"]


# ── the guard: a fact recorded in prose and nowhere else ─────────────────────

def test_no_freeze_is_recorded_only_in_prose():
    """Catches BOTH directions of the Suns inversion, on the committed file.

    The rule is mechanical: if a row's notes use one of the freeze keywords,
    that row must declare the freeze in its column. A row that wants to
    DISCUSS a freeze -- a cross-reference, or a note explaining this very fix
    -- has to either set the flag or stop using the word. That is a real
    constraint on the prose, and it is the point: these three words decided
    whether a pick existed for months.
    """
    offenders = []
    for r in _committed():
        low = (r.get("notes") or "").lower()
        hits = [w for w in KEYWORDS if w in low]
        declared = (r.get("frozen") or "").strip().lower() in ("1", "true", "yes")
        if hits and not declared:
            offenders.append(
                f"{r['year']} {r['origin']} r{r.get('round') or '1'} "
                f"says {hits} but frozen column is {r.get('frozen')!r}")
    assert not offenders, (
        "a freeze described in prose but not declared in the column:\n  "
        + "\n  ".join(offenders))


def test_every_declared_freeze_is_sourced():
    for r in _committed():
        if (r.get("frozen") or "").strip().lower() in ("1", "true", "yes"):
            assert (r.get("source") or "").strip(), \
                f"{r['year']} {r['origin']} freezes a pick on no source"


def test_guaranteed_first_only_holds_values_the_builder_understands():
    # a typo here fails open: the builder's membership tests would silently
    # fall through to the historic inference and the declaration would do
    # nothing, looking exactly like a declaration that worked.
    ok = {"", "1", "0", "true", "false", "yes", "no"}
    for r in _committed():
        v = (r.get("guaranteed_first") or "").strip().lower()
        assert v in ok, f"{r['year']} {r['origin']}: unreadable value {v!r}"


# ── the server and the JS port have to give the same answer ──────────────────
#
# templates/trade_machine.html recomputes Stepien coverage in the browser when
# the user builds a trade. Before 2026-12-01 it used `!p.protection`, while the
# Python baseline had learned to count a swap the origin always survives. The
# same pick therefore covered its year while you held it and stopped covering
# the instant you acquired it -- and the disagreement ran in the permissive
# direction on the client, which is the dangerous one.

import re
import subprocess

TEMPLATE = ROOT / "templates" / "trade_machine.html"

# protection, guaranteed  ->  does an ACQUIRED first cover its year?
TRUTH = [
    ("",            None,  True),   # clean pick, no declaration
    ("top-5",       None,  False),  # protected, undeclared: might not convey
    ("swap vs SAS", True,  True),   # swap the holder always survives
    ("",            False, False),  # declared lost-able despite clean columns
    ("top-5",       False, False),
    ("",            True,  True),
]


def _js_guar(protection, guaranteed):
    """Run the REAL lambda out of the template under JavaScriptCore."""
    src = TEMPLATE.read_text(encoding="utf-8")
    m = re.search(r"const guar=(p=>[^;]+);", src)
    assert m, "the guar lambda moved or was renamed; this test must follow it"
    g = "null" if guaranteed is None else ("true" if guaranteed else "false")
    js = (f"const guar={m.group(1)};"
          f"guar({{protection:{protection!r}, guaranteed:{g}}}) ? 'T' : 'F'")
    out = subprocess.run(["osascript", "-l", "JavaScript", "-e", js],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout.strip() == "T"


@pytest.mark.parametrize("protection,guaranteed,expected", TRUTH)
def test_js_coverage_rule_matches_the_truth_table(protection, guaranteed, expected):
    assert _js_guar(protection, guaranteed) is expected


@pytest.mark.parametrize("protection,guaranteed,expected", TRUTH)
def test_python_coverage_rule_matches_the_same_truth_table(
        tmp_path, protection, guaranteed, expected):
    gf = "" if guaranteed is None else ("1" if guaranteed else "0")
    teams = _build(tmp_path, [
        _row(2029, "ORL", "MEM", protection=protection, guaranteed_first=gf),
        # MEM's OWN 2029 first has to be neutralised or it covers 2029 all by
        # itself. Without this row three of the six cases passed for a reason
        # that had nothing to do with the pick under test -- the builder
        # generates a clean default first for all 30 teams in every year, so
        # "is MEM covered in 2029" is True before the acquired pick is even
        # considered. The question is what THIS pick contributes.
        _row(2029, "MEM", "MEM", guaranteed_first="0"),
    ])
    assert (2029 in teams["MEM"]["covered"]) is expected


@pytest.mark.parametrize("protection,guaranteed,expected", TRUTH)
def test_trade_engine_coverage_rule_matches_the_same_truth_table(
        protection, guaranteed, expected):
    """trade_rules.py is the source of truth the browser engine is tested
    against, and until 2026-12-02 it ignored the flag: it judged an acquired
    "swap vs SAS" first with guaranteed=True as not covering its year while
    the browser said it did. Same table, third implementation."""
    from trade_rules import TradePick, pick_covers_year
    assert pick_covers_year(TradePick(2029, 1, protection=protection,
                                      guaranteed=guaranteed)) is expected


def test_the_string_zero_is_why_the_payload_must_convert():
    """Documents the trap, by proving the raw column breaks the client.

    `guaranteed_first` is a CSV column, so an explicit denial is the STRING
    "0" -- which is truthy in JavaScript. If the payload forwarded the column
    instead of a real tri-state, the client would read every denial as a
    guarantee while the server read it as a denial.
    """
    assert _js_guar("", False) is False, "a real boolean false must deny"
    src = TEMPLATE.read_text(encoding="utf-8")
    m = re.search(r"const guar=(p=>[^;]+);", src)
    js = (f"const guar={m.group(1)};"
          "guar({protection:'', guaranteed:'0'}) ? 'T' : 'F'")
    out = subprocess.run(["osascript", "-l", "JavaScript", "-e", js],
                         capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == "T", (
        "if this ever reports F, JS stopped treating '0' as truthy and this "
        "test's premise is gone -- but the conversion is still correct")


def test_payload_never_hands_the_browser_a_string_guarantee():
    from utils import pick_guarantee
    for raw in ("", "1", "0", "true", "false", "yes", "no", None):
        got = pick_guarantee({"guaranteed_first": raw})
        assert got is None or isinstance(got, bool), \
            f"{raw!r} produced {got!r}, which would reach JS as a string"


def test_pick_guarantee_truth_table():
    from utils import pick_guarantee
    assert pick_guarantee({"guaranteed_first": "1"}) is True
    assert pick_guarantee({"guaranteed_first": "yes"}) is True
    assert pick_guarantee({"guaranteed_first": "0"}) is False
    assert pick_guarantee({"guaranteed_first": "no"}) is False
    assert pick_guarantee({"guaranteed_first": ""}) is None
    assert pick_guarantee({}) is None, "a pick with no column must infer, not deny"


# ── the ledger's date is a claim, and it must not drift ──────────────────────

def test_a_newer_row_does_not_advance_the_ledgers_asof(tmp_path):
    """The bug this session's own edits introduced, as a test.

    `asof` used to be "whichever row carried one last wins". Adding a single
    row dated today therefore moved the whole file's date, asserting that all
    246 rows had been re-verified when seven had been. Nothing consumed the
    field yet, so it was a latent false claim rather than a live one -- the
    kind that is believed later, by someone with no way to know better.
    """
    _build(tmp_path, [
        _row(2030, "LAC", "LAC", asof="2026-12-01"),
        _row(2031, "LAC", "LAC", asof="2026-12-01"),
    ], verified="2026-07-27")
    data = json.loads((tmp_path / "pick_ledger.json").read_text())
    assert data["asof"] == "2026-07-27", \
        "a row edit advanced the ledger's league-wide verification date"
    assert data["last_edit"] == "2026-12-01", \
        "the newest row edit should still be reported, just not as `asof`"


def test_a_ledger_with_no_verified_asof_directive_fails_loudly(tmp_path):
    # failing open here would mean an undated ledger silently reads as current
    src = tmp_path / "pick_ledger.csv"
    src.write_text("# no directive\n" + ",".join(FIELDS) + "\n", encoding="utf-8")
    mod = importlib.import_module("build_pick_ledger")
    importlib.reload(mod)
    mod.SRC, mod.OUT = src, tmp_path / "out.json"
    with pytest.raises(AssertionError, match="verified_asof"):
        mod.main()


def test_the_committed_ledger_declares_its_verification_date():
    header = "".join(l + "\n" for l in LEDGER.read_text(encoding="utf-8").splitlines()
                     if l.lstrip().startswith("#"))
    assert re.search(r"^#\s*verified_asof:\s*\d{4}-\d{2}-\d{2}\s*$", header, re.M), \
        "the committed ledger must name its last league-wide verification"


# ── a protection string must say where the pick GOES ─────────────────────────

def test_no_protection_names_only_a_retained_range():
    """A protection of "31-55 Own" is worse than no protection at all.

    It states the range the team KEEPS and omits where the pick goes outside
    that range -- so it reads as a retained pick carrying a harmless
    annotation, when in fact it conveys. CHA 2030 r2 shipped exactly that for
    minutes on 2026-12-01, because the condition was lifted from the first
    clause of a source whose conveyance sat in the second.

    The rule: if a protection names a retained range, it must also name a
    recipient or an explicit consequence.
    """
    import re
    offenders = []
    for r in _committed():
        p = (r.get("protection") or "").strip()
        if not p:
            continue
        if re.fullmatch(r"[\d\s-]*own", p, re.I):
            offenders.append(f"{r['year']} {r['origin']} "
                             f"r{r.get('round') or '1'}: {p!r}")
    assert not offenders, (
        "protection names a retained range but no destination:\n  "
        + "\n  ".join(offenders))


# ── protected-pick convention: controlled_by NAMES THE RECIPIENT ─────────────
#
# A protected pick gives two teams a claim, and this file has one controlled_by
# field, so it must name one. Twelve rows share that shape and were split 9
# naming the recipient against 3 naming the origin -- identical law, opposite
# answers, and controlled_by is what decides whose list the Trade Machine will
# let the pick be traded from. Barrett settled it on 2026-12-01: THE RECIPIENT.
#
# An explicit map rather than a regex, because the twelve protection strings are
# worded twelve different ways ("1-5 Own; 6-30 to OKC", "Top-50 protected to
# MIN", "protected 31-50 (obligation to MEM extinguished ...)") and a pattern
# loose enough to catch all of them also catches conditional-BRANCH rows like
# SAC 2027 r2 ("To OKC if SAN 1-16"), which are a different thing and would
# fail wrongly. The staleness risk an explicit map carries is covered by
# test_no_unclassified_protected_pick_shape below.
PROTECTED_RECIPIENT = {
    ("2027", "ATL", "2"): "DAL", ("2027", "DAL", "1"): "CHA",
    ("2027", "LAL", "1"): "MEM", ("2027", "MIA", "1"): "CHA",
    ("2028", "DEN", "1"): "OKC", ("2028", "DEN", "2"): "WAS",
    ("2029", "DEN", "1"): "OKC", ("2030", "CHA", "2"): "BOS",
    ("2030", "DEN", "1"): "OKC", ("2030", "GSW", "1"): "MEM",
    ("2030", "MEM", "2"): "MIN", ("2032", "GSW", "2"): "MEM",
    # Added 2026-12-02 by the whole-pool review. Both already named their
    # recipient; the detector below caught that they were unregistered, which
    # is what it is for -- an unregistered row could drift back unnoticed.
    ("2028", "PHI", "1"): "BKN", ("2028", "DET", "2"): "PHI",
    # Added 2026-12-02 when the detector below learned the second wording of
    # the same shape, "Top-55 protected to BOS". HOU 2031 already named its
    # recipient.
    ("2031", "HOU", "2"): "BOS",
}

# Rows of the protected shape that Barrett ruled stay with their ORIGIN. The
# convention is a default, not a law of nature: name each exception and why.
KEPT_BY_ORIGIN = {
    # "2030 det 2nd is their own" (Barrett, 2026-12-02). Top-55 protected to
    # LAC, so DET keeps it unless it lands 56-60; its year is also disputed.
    ("2030", "DET", "2"): "Barrett 2026-12-02: '2030 det 2nd is their own'",
}


@pytest.mark.parametrize("key", sorted(KEPT_BY_ORIGIN))
def test_a_pick_ruled_the_origins_own_stays_with_the_origin(key):
    r = _by_key()[key]
    assert r["controlled_by"] == key[1], (
        f"{key} was ruled the origin's own pick ({KEPT_BY_ORIGIN[key]}) but is "
        f"listed under {r['controlled_by']}")
    assert key not in PROTECTED_RECIPIENT, "a row cannot be in both maps"


def _by_key():
    return {(r["year"], r["origin"], (r.get("round") or "1")): r
            for r in _committed()}


@pytest.mark.parametrize("key,recipient", sorted(PROTECTED_RECIPIENT.items()))
def test_protected_pick_is_controlled_by_its_recipient(key, recipient):
    row = _by_key().get(key)
    assert row is not None, f"{key} lost its ledger row"
    assert row["controlled_by"] == recipient, (
        f"{key[1]} {key[0]} r{key[2]} names {row['controlled_by']}, not the "
        f"recipient {recipient}. The convention is RECIPIENT, everywhere: "
        f"mixing the two let identical protected picks be traded by opposite "
        f"sides.")


@pytest.mark.parametrize("key,recipient", sorted(PROTECTED_RECIPIENT.items()))
def test_protected_pick_protection_names_that_recipient(key, recipient):
    """The map and the prose must agree, or one of them is lying."""
    row = _by_key().get(key)
    prot = (row or {}).get("protection") or ""
    assert recipient in prot, (
        f"{key} is mapped to {recipient} but its protection string never names "
        f"it: {prot[:140]!r}")


def test_no_unclassified_protected_pick_shape():
    """A NEW protected pick must be classified, not silently defaulted.

    Catches the canonical shape "<range> Own; <range> to <TEAM>". The map above
    is hand-maintained, so without this a future row of exactly the shape the
    convention exists for could land outside it and inherit whatever
    controlled_by its author happened to type.
    """
    import re
    shape = re.compile(r"^\s*[\d-]+\s+Own\s*;\s*[\d-]+\s+to\s+([A-Z]{3})\b")
    # the same shape in tracker wording. Missing it is how DET 2030 r2 ("Top-55
    # protected to LAC") sat under DET while its twins named the recipient.
    shape2 = re.compile(r"(?i)^\s*top-?(?:\d+)\s+protected\s+to\s+([A-Z]{3})\b")
    stray = []
    for r in _committed():
        key = (r["year"], r["origin"], (r.get("round") or "1"))
        prot = r.get("protection") or ""
        m = shape.match(prot) or shape2.match(prot)
        if m and key not in PROTECTED_RECIPIENT and key not in KEPT_BY_ORIGIN:
            stray.append(f"{key} -> protection conveys to {m.group(1)}")
    assert not stray, (
        "protected-pick shape found outside PROTECTED_RECIPIENT; add it and "
        "set controlled_by to the recipient:\n  " + "\n  ".join(stray))


# ── favourability pairs must never be invisible ──────────────────────────────
#
# When a source says "more favorable of A and B to T then the other to U", the
# A and B picks SPLIT: T ends with exactly one of them and U with the other.
#
# Twelve such pairs were recorded in `notes` and in no column the engine reads,
# and the consequence was a COUNT error rather than a label error: the ledger
# handed BOTH picks of a pair to the same team, so that team was offered a pick
# it can never receive while the other team was offered none. 2027 BKN r2 and
# 2027 DAL r2 were both controlled_by=WAS, and Washington receives one of them.
#
# This test does NOT assert who owns which. Which PHYSICAL pick lands where is
# set by the draft order, so asserting an owner per slot would encode a
# projection as a term -- an adjudicating agent flagged exactly that and
# refused to name one. What it does assert is that the PAIRING is declared in
# `protection`, which the engine renders, so the relationship can never again
# exist only in prose.
FAVOURABILITY_PAIRS = [
    (2027, 2, "BKN", "DAL"), (2027, 2, "BOS", "ORL"), (2027, 2, "GSW", "PHX"),
    (2027, 1, "MIL", "NOP"), (2027, 2, "NOP", "POR"), (2028, 2, "LAC", "CHA"),
    (2029, 2, "ATL", "MIA"), (2029, 2, "WAS", "IND"), (2031, 2, "CLE", "BOS"),
    (2031, 2, "GSW", "MIN"), (2031, 2, "NOP", "ORL"), (2032, 2, "HOU", "PHX"),
]


@pytest.mark.parametrize("year,rnd,a,b", FAVOURABILITY_PAIRS)
def test_both_halves_of_a_favourability_pair_declare_a_condition(year, rnd, a, b):
    by = _by_key()
    for origin in (a, b):
        row = by.get((str(year), origin, str(rnd)))
        assert row is not None, f"{year} {origin} r{rnd} lost its ledger row"
        prot = (row.get("protection") or "").strip()
        assert prot, (
            f"{year} {origin} r{rnd} is half of the {a}/{b} favourability pair "
            f"but its protection column is EMPTY, so the engine renders it as "
            f"an unconditional pick. The pairing has to be visible: when it "
            f"was not, both halves of this kind of pair were handed to one "
            f"team and the tool offered a pick that team can never receive.")


def test_no_team_is_handed_both_halves_without_the_pairing_being_stated():
    """The count error itself, stated as an assertion.

    If one team controls BOTH halves of a pair, at minimum both rows must say
    so in `protection` -- otherwise the ledger silently claims a team holds two
    picks where it holds one. Whether to split the ownership is a judgment
    call (the physical assignment depends on draft order), but it can never be
    silent.
    """
    by = _by_key()
    silent = []
    for year, rnd, a, b in FAVOURABILITY_PAIRS:
        ra = by.get((str(year), a, str(rnd))) or {}
        rb = by.get((str(year), b, str(rnd))) or {}
        ca, cb = ra.get("controlled_by"), rb.get("controlled_by")
        if ca and ca == cb:
            for origin, row in ((a, ra), (b, rb)):
                if not (row.get("protection") or "").strip():
                    silent.append(f"{year} {origin} r{rnd} -> {ca} "
                                  f"(holds both halves, says nothing)")
    assert not silent, (
        "a team holds both halves of a favourability pair with no condition "
        "stated:\n  " + "\n  ".join(silent))


def test_no_own_pick_names_itself_as_its_swap_partner_without_a_holder():
    """swap_with = the row's own team rendered 'worst pick between SAS and SAS'.

    Eleven rows wrote 'this team holds the favorable right' as prose in
    swap_with. The engine marks an own pick with a swap as the LOSING side
    unless swap_holder says the team holds it, so the holder must be a column.
    """
    import re
    bad = []
    for r in _committed():
        sw = (r.get("swap_with") or "").strip()
        if (sw and re.match(r"\s*" + r["origin"] + r"\b", sw)
                and r["controlled_by"] == r["origin"]
                and (r.get("swap_holder") or "").strip() != r["origin"]):
            bad.append(f"{r['year']} {r['origin']} r{r.get('round') or '1'}: {sw[:60]!r}")
    assert not bad, "own pick names itself as swap partner, no holder:\n  " + "\n  ".join(bad)


def test_engine_respects_swap_holder_for_own_picks():
    src = (ROOT / "pages" / "Trade_Machine.py").read_text()
    assert 'swap_holder") or "").strip() != pk["origin"]' in src


def test_no_swap_holder_without_a_swap_partner():
    """Seven second-round rows carried a swap_holder copied from the same
    team-year's FIRST-round row, with no swap partner of their own. Inert in
    the engine (holders are read for firsts only) but card text reads the
    column, so each would have become a false "swap right" card. A holder
    means nothing without swap_with; seconds never use the swap fields.
    """
    bad = [f"{r['year']} {r['origin']} r{r.get('round') or '1'} holder={r['swap_holder']!r}"
           for r in _committed()
           if (r.get("swap_holder") or "").strip()
           and (not (r.get("swap_with") or "").strip() or (r.get("round") or "1") == "2")]
    assert not bad, "swap_holder with no swap, or on a second:\n  " + "\n  ".join(bad)


def test_reciprocal_swaps_name_their_holder():
    """Portland and Milwaukee's 2028 and 2030 swaps were each recorded from both
    sides with no holder. Milwaukee's side was free text the engine cannot
    parse, Portland's was a bare MIL, so the engine took Milwaukee as the holder
    and showed the Lillard-trade swaps exactly inverted. When two own-pick rows
    in a year name each other, a holder must say who wins.
    """
    import re
    own = {(r["year"], r["origin"]): r for r in _committed()
           if (r.get("round") or "1") == "1" and r["controlled_by"] == r["origin"]}
    bad = []
    for (y, o), r in own.items():
        m = re.match(r"\s*([A-Z]{3})\b", r.get("swap_with") or "")
        if not m or m.group(1) == o:
            continue
        other = own.get((y, m.group(1)))
        if other and re.match(r"\s*" + o + r"\b", other.get("swap_with") or "") \
                and not (r.get("swap_holder") or "").strip() \
                and not (other.get("swap_holder") or "").strip():
            bad.append(f"{y} {o} <-> {m.group(1)}")
    assert not bad, "reciprocal swap with no holder (direction is a guess):\n  " + "\n  ".join(sorted(set(bad)))


def test_lillard_swaps_belong_to_portland():
    rows = {(r["year"], r["origin"], r.get("round") or "1"): r for r in _committed()}
    for y in ("2028", "2030"):
        assert rows[(y, "MIL", "1")]["swap_holder"] == "POR", y


def test_no_protection_was_cut_at_the_applier_limit():
    """The pool applier once stored protection[:500], cutting eight pool
    descriptions mid-sentence (up to 231 chars lost). A cut condition is a
    wrong condition; exactly 500 chars is that bug's signature.
    """
    cut = [f"{r['year']} {r['origin']} r{r.get('round') or '1'}" for r in _committed()
           if len(r.get("protection") or "") == 500]
    assert not cut, f"protection exactly 500 chars (truncated?): {cut}"


EM_DASH, EN_DASH = chr(0x2014), chr(0x2013)
CODES = set("ATL BKN BOS CHA CHI CLE DAL DEN DET GSW HOU IND LAC LAL MEM MIA MIL "
            "MIN NOP NYK OKC ORL PHI PHX POR SAC SAS TOR UTA WAS".split())
# Barrett, 2026-12-02: "Abbreviate every team name". Full names and nicknames
# a descriptor must never contain.
TEAM_WORDS = ("Atlanta Boston Brooklyn Charlotte Chicago Cleveland Dallas Denver "
              "Detroit Golden Houston Indiana Clippers Lakers Memphis Miami "
              "Milwaukee Minnesota Orleans Knicks Oklahoma Thunder Orlando "
              "Philadelphia Phoenix Portland Sacramento Antonio Spurs Toronto Utah "
              "Washington Hawks Celtics Nets Hornets Bulls Cavaliers Mavericks "
              "Nuggets Pistons Warriors Rockets Pacers Grizzlies Heat Bucks "
              "Timberwolves Pelicans Magic Sixers 76ers Suns Blazers Kings Raptors "
              "Jazz Wizards").split()


def _desc_problem(t):
    """Why a card descriptor breaks the uniform style, or "" when it is fine."""
    if len(t) > 90:
        return "over 90 chars"
    if EM_DASH in t or EN_DASH in t:
        return "em or en dash"
    if re.search(r"\byou\b", t, re.I):
        return "addresses the reader"
    if t[:1] != t[:1].lower():
        return "must start lowercase"
    if t.endswith("."):
        return "trailing period"
    for w in TEAM_WORDS:
        if re.search(rf"\b{w}\b", t):
            return f"team name {w!r} instead of a code"
    for c in re.findall(r"\b[A-Z]{3}\b", t):
        if c not in CODES:
            return f"unknown code {c}"
    for m in re.finditer(r"\bof ((?:[A-Z]{3}/)+[A-Z]{3})\b", t):
        if m.group(1).split("/") != sorted(m.group(1).split("/")):
            return f"set not alphabetical: {m.group(1)}"
    # A share that combines picks is written in steps ("worst of MIL/POR, or
    # MIA if better") or as a list ("worst of these 3: ..."), never joined with
    # "and" or bare commas: "best of MIA and worst of MIL/POR" read as two
    # picks (Barrett, 2026-12-02: "i dont understand what the bottom text ...
    # is conveying").
    if re.search(r" and (?:\d+(?:st|nd|rd|th)-)?(?:best|worst) of ", t):
        return "picks joined with 'and': write steps or a list"
    if (re.search(r"\bof [A-Z]{3}(?:/[A-Z]{3})*(?: \([^)]*\))?, (?:\d+(?:st|nd|rd|th)-)?(?:best|worst) of ", t)
            and not re.search(r"\bof these \d: ", t)):
        return "picks joined with commas: write steps or a list"
    return ""


def test_descriptor_style_check_catches_what_it_claims():
    # positive controls: the check must fire on each thing it bans
    assert _desc_problem("x" * 91) == "over 90 chars"
    assert _desc_problem("best of BOS" + EM_DASH + "SAS") == "em or en dash"
    assert _desc_problem("you get the best of BOS/SAS") == "addresses the reader"
    assert _desc_problem("Best of BOS/SAS") == "must start lowercase"
    assert _desc_problem("best of BOS/SAS.") == "trailing period"
    assert _desc_problem("best of Boston's and SAS's").startswith("team name")
    assert _desc_problem("worst of LAL and the Clippers").startswith("team name")
    assert _desc_problem("best of BOS/XYZ") == "unknown code XYZ"
    assert _desc_problem("best of SAS/BOS") == "set not alphabetical: SAS/BOS"
    # the old compound wordings, which read as two picks
    assert _desc_problem("best of MIA and worst of MIL/POR").startswith("picks joined with 'and'")
    assert _desc_problem("worst of PHI, best of GSW/PHX and best of HOU/IND/MIA/OKC").startswith(
        "picks joined with")
    assert _desc_problem("best of WAS, worst of BKN/PHI/PHX and worst of MIL/POR").startswith(
        "picks joined with")
    # and must pass the forms the vocabulary allows
    for ok in ("draft pick", "best of BOS/SAS (no swap if BOS No. 1)",
               "worst of DEN/LAC/OKC/TOR (DEN 1-5 protected)",
               "protected 1-4; else LAL 2027 2nd", "protected 31-55",
               "best of CLE/UTA, or LAL if worse",
               "best of DAL/SAS, or MIN if worse, then CHA if better (no swap if MIN No. 1)",
               "worst of these 3: PHI, best of GSW/PHX, best of HOU/IND/MIA/OKC",
               "best of these 3: WAS, worst of BKN/PHI/PHX (PHI 9-30 only), worst of MIL/POR",
               "protected 1-5; rolls to 2028-29; else DEN 2029 2nd; in 2027, 2nd-best of DEN/LAC/OKC",
               "to CHA if MIA 2027 1st lands 1-14"):
        assert _desc_problem(ok) == "", ok


def test_every_card_descriptor_is_uniform():
    """Clean picks read exactly "draft pick"; every other card, the vocabulary."""
    bad = []
    for r in _committed():
        key = f"{r['year']} {r['origin']} r{r.get('round') or '1'} ({r.get('kind')})"
        t = (r.get("card") or "").strip()
        kind = r.get("kind")
        if kind in ("forfeited", "frozen"):
            continue                        # never shown
        if kind == "clean":
            if t != "draft pick":
                bad.append(f"{key}: a clean pick must read 'draft pick', not {t!r}")
            continue
        if not t or t == "draft pick":
            bad.append(f"{key}: an encumbered pick needs its terms, got {t!r}")
            continue
        why = _desc_problem(t)
        if why:
            bad.append(f"{key} ({why}): {t!r}")
    assert not bad, "card descriptors breaking the uniform style:" + chr(10) + chr(10).join(bad)


def test_swap_end_and_counterparties_are_well_formed():
    bad = []
    for r in _committed():
        key = f"{r['year']} {r['origin']} r{r.get('round') or '1'}"
        end, cpty = (r.get("end") or ""), (r.get("cpty") or "")
        if end not in ("", "best", "worst"):
            bad.append(f"{key}: end {end!r}")
        if (end == "best") != bool(cpty):
            bad.append(f"{key}: cpty must be set exactly when end is best "
                       f"(end={end!r}, cpty={cpty!r})")
        if r.get("kind") == "clean" and end:
            bad.append(f"{key}: a clean pick cannot hold a swap end")
        if cpty:
            parts = cpty.split("/")
            if parts != sorted(set(parts)) or any(c not in CODES for c in parts):
                bad.append(f"{key}: cpty {cpty!r} must be sorted unique team codes")
            if r["controlled_by"] in parts:
                bad.append(f"{key}: cpty names the card's own team")
            for c in parts:
                if c not in (r.get("card") or ""):
                    bad.append(f"{key}: counterparty {c} is missing from the descriptor")
    assert not bad, chr(10).join(bad)


def test_every_held_swap_right_folds_into_its_holders_own_card():
    """One card per asset: no separate swap-right card while the holder has its pick.

    Barrett, 2026-12-02, on San Antonio showing "2028 BOS swap" beside its own
    2028 first: "it doesn't really make sense to have 2 objects representing
    the same asset". Runs utils.held_swap_rights and swap_right_folds, the code
    the page runs, over the committed payload input.
    """
    from utils import held_swap_rights, swap_right_folds
    teams = json.loads((ROOT / "cache" / "pick_ledger.json").read_text())["teams"]
    rights = held_swap_rights(teams)
    assert len(rights) >= 10, "the resolver stopped finding swap rights at all"
    rows = _by_key()
    bad = []
    for holder, pk in rights:
        if not swap_right_folds(teams, holder, pk["year"]):
            bad.append(f"{pk['year']} {holder} holds a right over {pk['origin']} "
                       f"but no own first to fold it into")
            continue
        own = rows.get((str(pk["year"]), holder, "1"))
        if not own or pk["origin"] not in (own.get("card") or ""):
            bad.append(f"{pk['year']} {holder}'s own card never mentions "
                       f"{pk['origin']}, whose pick it can swap for")
    assert not bad, chr(10).join(bad)


def test_a_holder_without_its_own_pick_keeps_a_separate_swap_card():
    from utils import held_swap_rights, swap_right_folds

    def pick(year, origin, ctrl, **kw):
        return {"year": year, "origin": origin, "controlled_by": ctrl, "round": 1,
                "swap_with": "", "swap_holder": "", **kw}
    bos = pick(2028, "BOS", "BOS", swap_with="SAS", swap_holder="SAS")
    cases = {
        "holder keeps its own pick": ({"SAS": [pick(2028, "SAS", "SAS")]}, True),
        "holder's own pick is frozen": ({"SAS": [pick(2028, "SAS", "SAS", frozen=True)]}, False),
        "holder traded its own pick": ({"SAS": [], "UTA": [pick(2028, "SAS", "UTA")]}, False),
        "holder kept a different year": ({"SAS": [pick(2029, "SAS", "SAS")]}, False),
    }
    for name, (extra, folds) in cases.items():
        teams = {"BOS": {"controls": [bos]}, "SAS": {"controls": []}, "UTA": {"controls": []}}
        for t, ps in extra.items():
            teams[t]["controls"] = ps
        assert [(h, p["origin"]) for h, p in held_swap_rights(teams)] == [("SAS", "BOS")], name
        assert swap_right_folds(teams, "SAS", 2028) is folds, name


_ORD = r"(best|worst|2nd-best|3rd-best|4th-best)"


def _repeated_pool_shares(rows):
    """Pool ordinals handed out twice. Each share of a pool exists once."""
    seen, bad = {}, []
    for r in rows:
        m = re.match(rf"^{_ORD} of ((?:[A-Z]{{3}}/)+[A-Z]{{3}})(?: \([^)]*\))?(?:;|$)",
                     r.get("card") or "")
        if not m:
            continue
        k = (r["year"], r.get("round") or "1", m.group(2), m.group(1))
        if k in seen:
            bad.append(f"{k[0]} r{k[1]}: '{k[3]} of {k[2]}' on both {seen[k]} and {r['origin']}")
        seen[k] = r["origin"]
    return bad


def test_pool_share_check_catches_a_repeat():
    rows = [{"year": "2028", "round": "2", "origin": "MIL", "card": "best of GSW/MIL/OKC"},
            {"year": "2028", "round": "2", "origin": "OKC", "card": "best of GSW/MIL/OKC"}]
    assert _repeated_pool_shares(rows), "a repeated share must be caught"
    rows[1]["card"] = "worst of GSW/MIL/OKC"
    assert not _repeated_pool_shares(rows)


def test_no_pool_share_is_handed_out_twice():
    bad = _repeated_pool_shares(_committed())
    assert not bad, chr(10).join(bad)


def test_two_team_swaps_mirror():
    """The best end on the holder means the worst end on the other team's pick."""
    rows = _by_key()
    bad = []
    for (y, o, rnd), r in rows.items():
        cpty = r.get("cpty") or ""
        if r.get("end") != "best" or not cpty or "/" in cpty:
            continue
        other = rows.get((y, cpty, rnd))
        if other is None or other["controlled_by"] != cpty:
            continue
        if other.get("end") == "worst":
            continue
        # A two-layer pick can sit on the worst end of this swap and the best
        # end of another: MIL 2030 is "worst of MIL/POR, or MIA if better",
        # titled by its outer step. Its descriptor must then state the worst-of.
        worst_sets = [set(m.group(1).split("/")) for m in re.finditer(
            r"\bworst of ((?:[A-Z]{3}/)*[A-Z]{3})\b", other.get("card") or "")]
        if not any({o, cpty} <= ws for ws in worst_sets):
            bad.append(f"{y} r{rnd}: {o} holds the best end against {cpty}, but "
                       f"{cpty}'s own card neither has end='worst' nor says "
                       f"'worst of' {o} and {cpty}: {other.get('card')!r}")
    assert not bad, chr(10).join(bad)


def _js_title(pk, src, in_zone=False, as_swap=False, dest=None):
    """Run the REAL pickTitle out of the template under JavaScriptCore."""
    html = TEMPLATE.read_text(encoding="utf-8")
    m = re.search(r"(const PICK_TAG=\{.*?\};\s*function pickTitle\(.*?\n\})", html, re.S)
    assert m, "pickTitle moved or was renamed; this test must follow it"
    js = (m.group(1) + f";pickTitle({json.dumps(pk)},{json.dumps(src)},"
          f"{json.dumps(in_zone)},{json.dumps(as_swap)},{json.dumps(dest)})")
    out = subprocess.run(["osascript", "-l", "JavaScript", "-e", js],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


TITLES = [
    # a swap card names EVERY team in its terms, so both sides of a swap match
    # (Barrett, 2026-12-02, choosing this for every swap card after San
    # Antonio's 2030 read "DAL/MIN" over "best of DAL/MIN/SAS")
    (dict(year=2028, origin="SAS", end="best", cpty="BOS", kind="swap",
          card="best of BOS/SAS (no swap if BOS No. 1)"), "SAS", False, False,
     "2028 BOS/SAS 1st Swap (Best)"),
    (dict(year=2028, origin="BOS", end="worst", kind="swap",
          card="worst of BOS/SAS (no swap if BOS No. 1); can swap up to LAC/PHI if LAC 1-16 (PHI 1-8 only)"),
     "BOS", False, False, "2028 BOS/SAS 1st Swap (Worst)"),
    (dict(year=2030, origin="SAS", end="best", cpty="DAL/MIN", kind="swap",
          card="best of DAL/MIN/SAS (MIN No. 1 protected)"), "SAS", False, False,
     "2030 DAL/MIN/SAS 1st Swap (Best)"),
    (dict(year=2028, origin="WAS", kind="swap",
          card="best of these 3: WAS, worst of BKN/PHI/PHX (PHI 9-30 only), worst of MIL/POR"),
     "WAS", False, False, "2028 BKN/MIL/PHI/PHX/POR/WAS 1st Swap"),
    # a swap card with no readable terms keeps the old forms: the other team(s)
    # on the best end, "own" on the worst end
    (dict(year=2028, origin="SAS", end="best", cpty="BOS", kind="swap"), "SAS", False, False,
     "2028 BOS 1st Swap (Best)"),
    (dict(year=2028, origin="BOS", end="worst", kind="swap"), "BOS", False, False,
     "2028 own 1st Swap (Worst)"),
    # the worst end staged as a swap is the RECEIVER's best end
    (dict(year=2028, origin="BOS", end="worst", kind="swap"), "BOS", True, True,
     "2028 BOS 1st Swap (Best)"),
    (dict(year=2030, origin="SAS", end="best", cpty="DAL/MIN", kind="swap"), "SAS", False, False,
     "2030 DAL/MIN 1st Swap (Best)"),
    (dict(year=2027, origin="ATL", kind="clean"), "SAS", False, False, "2027 ATL 1st"),
    (dict(year=2028, origin="SAS", kind="clean"), "SAS", False, False, "2028 own 1st"),
    (dict(year=2028, origin="SAS", kind="clean"), "SAS", True, False, "2028 SAS 1st"),
    # a pool share names its whole group and its rank, never "(Pool)" and
    # never the row's bookkeeping origin alone (Barrett: "idk what pool means")
    (dict(year=2028, origin="GSW", round=2, kind="pool", card="best of GSW/MIL/OKC"),
     "BOS", False, False, "2028 GSW/MIL/OKC 2nd (Best)"),
    (dict(year=2029, origin="MIA", round=2, kind="pool", card="worst of ATL/MIA"),
     "OKC", False, False, "2029 ATL/MIA 2nd (Worst)"),
    (dict(year=2027, origin="UTA", kind="pool", card="2nd-best of CLE/MIN/UTA"),
     "UTA", False, False, "2027 CLE/MIN/UTA 1st (2nd-best)"),
    # combined terms (steps or a list): every team named, and NO rank, since
    # the share is not simply the best or worst of everyone in the title
    (dict(year=2028, origin="NYK", round=2, kind="pool", card="worst of CHA/LAC, or NYK if better"),
     "DET", False, False, "2028 CHA/LAC/NYK 2nd"),
    (dict(year=2027, origin="PHX", round=2, kind="pool",
          card="worst of these 3: PHI, best of GSW/PHX, best of HOU/IND/MIA/OKC"),
     "PHI", False, False, "2027 GSW/HOU/IND/MIA/OKC/PHI/PHX 2nd"),
    (dict(year=2027, origin="LAC", kind="pool", end="best", cpty="DEN/OKC/TOR",
          card="worst of DEN/LAC/OKC (DEN 1-5 protected), or TOR if better"),
     "LAC", False, False, "2027 DEN/LAC/OKC/TOR 1st"),
    # a swap's combined terms: every team, "Swap", no rank (Milwaukee does not
    # simply get the best of the three)
    (dict(year=2030, origin="MIL", end="best", cpty="MIA/POR", kind="swap",
          card="worst of MIL/POR, or MIA if better"), "MIL", False, False,
     "2030 MIA/MIL/POR 1st Swap"),
    # member conditions in parentheses name no group member: the real card,
    # and one whose condition itself says "of" (DAL/SAS must stay out)
    (dict(year=2028, origin="LAC", round=2, kind="pool",
          card="worst of CHA/DET/LAC/MIA/NYK (DET if 31-55, MIA if DAL 2027 1st 3-30)"),
     "UTA", False, False, "2028 CHA/DET/LAC/MIA/NYK 2nd (Worst)"),
    (dict(year=2031, origin="ATL", round=2, kind="pool",
          card="best of ATL/HOU (HOU only if worst of DAL/SAS lands 31-55)"),
     "OKC", False, False, "2031 ATL/HOU 2nd (Best)"),
    # a pool share that is also a swap END is titled by its group too, so a
    # team's two shares of one group read as a pair (Barrett, on Detroit's
    # 2029 seconds: "does this mean the pistons are guaranteed the 2 best")
    (dict(year=2029, origin="HOU", kind="pool", end="best", cpty="DAL/PHX",
          card="best of DAL/HOU/PHX"), "HOU", False, False, "2029 DAL/HOU/PHX 1st (Best)"),
    (dict(year=2029, origin="DET", round=2, kind="pool", end="best", cpty="MIL/NYK",
          card="best of DET/MIL/NYK"), "DET", False, False, "2029 DET/MIL/NYK 2nd (Best)"),
    (dict(year=2029, origin="MIL", round=2, kind="pool", card="2nd-best of DET/MIL/NYK"),
     "DET", False, False, "2029 DET/MIL/NYK 2nd (2nd-best)"),
    # nor do terms after ";"
    (dict(year=2027, origin="MIL", kind="pool", card="worst of MIL/NOP; protected 1-4"),
     "ATL", True, False, "2027 MIL/NOP 1st (Worst)"),
    (dict(year=2027, origin="MIL", kind="pool", card="best of MIL/NOP; else worst of BOS/CHA"),
     "ATL", False, False, "2027 MIL/NOP 1st (Best)"),
    # never "(Pool)": a group with no rank word in front of it names the group
    # with no rank, and no terms at all fall back to the plain title
    (dict(year=2028, origin="GSW", round=2, kind="pool", card=""), "BOS", False, False,
     "2028 GSW 2nd"),
    (dict(year=2029, origin="MIA", round=2, kind="pool", card="either of ATL/MIA"), "OKC",
     False, False, "2029 ATL/MIA 2nd"),
    (dict(year=2027, origin="LAL", kind="protected", protection="1-4 Own"), "MEM", False, False,
     "2027 LAL 1st (Protected)"),
    (dict(year=2030, origin="IND", round=2, end="worst", kind="swap"), "IND", False, False,
     "2030 own 2nd Swap (Worst)"),
    # a standalone right (only when the holder has no own pick that year)
    (dict(year=2028, origin="BOS", swap_right=True, cpty="BOS", kind="swap"), "SAS", False, False,
     "2028 BOS 1st Swap (Best)"),
]


@pytest.mark.parametrize("pk,src,in_zone,as_swap,expected", TITLES)
def test_card_titles_follow_the_uniform_rule(pk, src, in_zone, as_swap, expected):
    assert _js_title(pk, src, in_zone, as_swap) == expected


def test_a_pick_staged_as_a_new_swap_names_both_teams():
    """In the receiver's zone a new swap reads like every other swap card:
    both teams in the title, matching the line under it ("best of BOS/SAS").
    Boston's worst end, sent to San Antonio as a swap."""
    pk = dict(year=2028, origin="BOS", end="worst", kind="swap",
              card="worst of BOS/SAS (no swap if BOS No. 1)")
    assert _js_title(pk, "BOS", True, True, "SAS") == "2028 BOS/SAS 1st Swap (Best)"
    assert _js_title(pk, "BOS", True, True, "BOS") == "2028 BOS 1st Swap (Best)"
    # with no receiver known it keeps the old form
    assert _js_title(pk, "BOS", True, True) == "2028 BOS 1st Swap (Best)"


def _js_staged_lines(pairs):
    """stagedSwapLine for many (pick, receiving team) pairs, one JSC run."""
    html = TEMPLATE.read_text(encoding="utf-8")
    m = re.search(r"(function stagedSwapLine\(.*?\n\})", html, re.S)
    assert m, "stagedSwapLine moved or was renamed; this test must follow it"
    js = (m.group(1) + f";JSON.stringify({json.dumps(pairs)}"
          ".map(a=>stagedSwapLine(a[0],a[1],a[2])))")
    out = subprocess.run(["osascript", "-l", "JavaScript", "-e", js],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip())


def test_a_staged_swap_spells_out_what_the_traded_pick_is():
    """Barrett, 2026-12-03, on Miami's "2030 MIA/MIL/POR 1st Swap (Worst)"
    sent to Chicago as a swap, which read only "best of CHI/MIA": the line must
    say that "MIA" there is the worst of MIA/MIL/POR."""
    got = _js_staged_lines([
        [dict(origin="MIA", card="worst of MIA/MIL/POR"), "CHI"],
        [dict(origin="ATL", card="draft pick"), "BOS"],      # a clean pick: no bullet
        [dict(origin="ATL"), "BOS"],
        [dict(origin="NYK", card="best of BKN/PHX, or NYK if worse; then BKN can swap"), "UTA"],
        # the receiver's own pick is the other side: spelled out when it has terms
        [dict(origin="MIA", card="worst of MIA/MIL/POR"), "POR",
         dict(origin="POR", card="best of MIL/POR")],
        [dict(origin="MIA", card="worst of MIA/MIL/POR"), "CHI",
         dict(origin="CHI", card="draft pick")],
        [dict(origin="ATL", card="draft pick"), "SAS",
         dict(origin="SAS", card="best of BOS/SAS (no swap if BOS No. 1)")],
    ])
    assert got == ["best of CHI/MIA • MIA = worst of MIA/MIL/POR",
                   "best of ATL/BOS", "best of ATL/BOS",
                   "best of NYK/UTA • NYK = best of BKN/PHX, or NYK if worse; then BKN can swap",
                   "best of MIA/POR • MIA = worst of MIA/MIL/POR • POR = best of MIL/POR",
                   "best of CHI/MIA • MIA = worst of MIA/MIL/POR",
                   "best of ATL/SAS • SAS = best of BOS/SAS (no swap if BOS No. 1)"]


def test_every_tradeable_first_staged_as_a_swap_says_what_it_is():
    """Every real first that can be sent as a swap (the page's swap buttons:
    round 1, not a standalone right, not a claim), to every other team: the
    receiver's line names both teams, and spells out after a bullet the terms
    of BOTH sides, the traded pick and the receiver's own pick that year,
    exactly when each has terms."""
    teams = json.loads((ROOT / "cache" / "pick_ledger.json").read_text())["teams"]
    picks = [p for led in teams.values() for p in led["controls"]
             if int(p.get("round", 1)) == 1 and p.get("kind") not in ("forfeited", "frozen")]
    own = {(t, int(p["year"])): p for t, led in teams.items() for p in led["controls"]
           if p["origin"] == t and int(p.get("round", 1)) == 1}
    pairs = [[{"origin": p["origin"], "card": p.get("card") or ""}, dest,
              {"origin": dest, "card": (own.get((dest, int(p["year"]))) or {}).get("card") or ""}]
             for p in picks for dest in sorted(teams) if dest != p["controlled_by"]]
    lines = _js_staged_lines(pairs)
    assert len(lines) == len(pairs) > 5000, "positive control: every pick to every team"
    traded_side = receiver_side = 0
    for (pk, dest, down), line in zip(pairs, lines):
        terms = {pk["origin"]: pk["card"]}
        if dest != pk["origin"]:
            terms[dest] = down["card"]
        terms = {t: c for t, c in terms.items() if c not in ("", "draft pick")} | \
                {t: "" for t, c in terms.items() if c in ("", "draft pick")}
        order = sorted(terms)
        want = "best of " + "/".join(order) + "".join(f" • {t} = {terms[t]}" for t in order if terms[t])
        assert line == want, (pk, dest, down, line)
        traded_side += bool(terms[pk["origin"]])
        receiver_side += bool(terms.get(dest))
    assert traded_side > 1000, f"positive control: only {traded_side} traded picks carry terms"
    assert receiver_side > 1000, f"positive control: only {receiver_side} receivers' own picks carry terms"


def _js_titles(cards):
    """pickTitle for many (pk, src) pairs in ONE JavaScriptCore run."""
    html = TEMPLATE.read_text(encoding="utf-8")
    m = re.search(r"(const PICK_TAG=\{.*?\};\s*function pickTitle\(.*?\n\})", html, re.S)
    assert m, "pickTitle moved or was renamed; this test must follow it"
    js = (m.group(1) + f";JSON.stringify({json.dumps(cards)}"
          ".map(a=>pickTitle(a[0],a[1],false,false)))")
    out = subprocess.run(["osascript", "-l", "JavaScript", "-e", js],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip())


def test_every_real_card_title_is_plain_english():
    """Every card on the page, titled by the page's own pickTitle: no "(Pool)"
    and no "(Claim)" anywhere, and every swap and pool card names exactly the
    teams in its terms (read here independently of the JS), "Swap" for a swap,
    and its rank only when the terms are a single rank of one group. So both
    sides of a swap always match ("2028 BOS/SAS 1st Swap (Best)" / "(Worst)")."""
    from utils import claim_cards
    teams = json.loads((ROOT / "cache" / "pick_ledger.json").read_text())["teams"]
    rows = [r for r in _committed() if r.get("kind") not in ("forfeited", "frozen")]
    cards = [[{"year": int(r["year"]), "origin": r["origin"], "round": int(r.get("round") or 1),
               "kind": r.get("kind") or "", "card": r.get("card") or "", "end": r.get("end") or "",
               "cpty": r.get("cpty") or "", "protection": r.get("protection") or ""},
              r["controlled_by"]] for r in rows]
    cards += [[dict(c), t] for t, cs in claim_cards(teams).items() for c in cs]
    titles = _js_titles(cards)
    assert len(titles) == len(cards) > 200, "positive control: every real card was titled"
    bad = [t for t in titles if "(Pool)" in t or "Claim" in t]
    assert not bad, bad
    checked = combined = swaps = 0
    for (pk, src), title in zip(cards, titles):
        if pk["kind"] not in ("pool", "swap"):
            continue
        terms = re.sub(r"\([^)]*\)", "", pk["card"].split(";")[0]).strip()
        group = sorted(set(re.findall(r"\b[A-Z]{3}\b", terms)))
        simple = re.fullmatch(r"(best|worst|\d+(?:st|nd|rd|th)-best) of [A-Z]{3}(?:/[A-Z]{3})+", terms)
        assert len(group) > 1, f"a {pk['kind']} card the title cannot read: {pk['card']!r}"
        rnd = "1st" if pk["round"] == 1 else "2nd"
        want = (f"{pk['year']} {'/'.join(group)} {rnd}" + (" Swap" if pk["kind"] == "swap" else "")
                + (f" ({simple.group(1)[0].upper()}{simple.group(1)[1:]})" if simple else ""))
        assert title == want, (src, pk["card"], title, want)
        checked += 1
        combined += not simple
        swaps += pk["kind"] == "swap"
    assert checked >= 100, f"positive control: only {checked} swap and pool cards checked"
    assert swaps >= 40, f"positive control: only {swaps} swap cards checked"
    assert combined >= 10, f"positive control: only {combined} combined cards"


# ── Stepien credit must match what a first can actually do ───────────────────
#
# A first covers its year for its holder, and for any team that ACQUIRES it,
# when guaranteed_first is "1", or when it is blank and `protection` is empty
# (builder coverage pass, the browser's guar(), trade_rules.pick_covers_year).
# The uniform `card` descriptor says in words whether the pick might not reach
# its holder ("protected 1-8", "only if ...", "to OKC at 17-30", "rolls to ...").
# The two must agree in both directions.
_UNCERTAIN = re.compile(r"(^|; )(protected \d|only if|to [A-Z]{3} (if|at)|rolls to)")


def _might_not_convey(card):
    """Does a uniform descriptor say this pick might not reach its holder?"""
    return bool(_UNCERTAIN.search(card or ""))


def _credited(r):
    """Does this first give its holder, and a team acquiring it, Stepien credit?"""
    gf = (r.get("guaranteed_first") or "").strip()
    return gf == "1" or (gf == "" and not (r.get("protection") or "").strip())


def test_uncertainty_reader_catches_what_it_claims():
    for c in ("protected 1-8; else PHI 2028 2nd", "worst of MIL/NOP; protected 1-4",
              "2nd-best of DEN/LAC/OKC; only if DEN 2027 1st lands 6-30",
              "to OKC at 17-30", "to CHA if MIA 2027 1st lands 1-14",
              "protected 1-5; rolls to 2029; only if DEN 2027 1st lands 1-5"):
        assert _might_not_convey(c), c
    # member conditions and further swap layers do not make a share uncertain:
    # the holder still ends the draft with exactly one first
    for c in ("draft pick", "best of BOS/SAS (no swap if BOS No. 1)",
              "worst of DEN/LAC/OKC/TOR (DEN 1-5 protected)",
              "worst of BOS/SAS (no swap if BOS No. 1); can swap up to LAC/PHI "
              "if LAC 1-16 (PHI 1-8 only)",
              "worst of MIL/POR; then WAS can swap"):
        assert not _might_not_convey(c), c


def _first_round_rows():
    return [r for r in _committed()
            if (r.get("round") or "1") == "1"
            and r.get("kind") not in ("forfeited", "frozen")]


def test_every_certain_first_carries_its_stepien_credit():
    """A first that always reaches its holder must cover its year.

    A pool or swap share keeps its terms in `protection`, which on its own reads
    as "might not convey". Without guaranteed_first=1 a team that ACQUIRES the
    share gets no Stepien coverage, and the tool refuses legal trades. Found
    2026-12-02 on Memphis's share of the 2027 CLE/MIN/UTA pool, whose two sibling
    shares already carried the flag. (The builder side of the same rule is
    driven by test_python_coverage_rule_matches_the_same_truth_table.)
    """
    missing = [f"{r['year']} {r['origin']} r1 -> {r['controlled_by']}: {r['card']!r}"
               for r in _first_round_rows()
               if not _might_not_convey(r.get("card")) and not _credited(r)]
    assert not missing, ("certain firsts without Stepien credit (set "
                         "guaranteed_first=1):" + chr(10) + chr(10).join(missing))


def test_no_first_that_might_not_convey_claims_stepien_credit():
    """The dangerous direction: credit on a pick that might never arrive lets
    the tool approve a trade the Stepien rule forbids."""
    risky = [f"{r['year']} {r['origin']} r1 -> {r['controlled_by']} "
             f"(guaranteed_first={r.get('guaranteed_first') or '-'}): {r['card']!r}"
             for r in _first_round_rows()
             if _might_not_convey(r.get("card")) and _credited(r)]
    assert not risky, ("firsts that might not convey yet count for Stepien:"
                       + chr(10) + chr(10).join(risky))


# ── who keeps a protected pick, and rolling debts as single assets ───────────
#
# Barrett, 2026-12-02: "the conditional stuff isn't clear (see Nuggets for
# example). Can the Nuggets trade those picks?" A protected pick is listed under
# its RECIPIENT, so the team that keeps it inside the protected range saw
# nothing; and Denver's two rolling debts to OKC showed as four year cards.
def _top_level_protected(card):
    return bool(re.search(r"(^|; )protected \d", card or ""))


def test_every_pick_held_under_protection_names_its_keeper():
    """The recipient's card says "protected 1-5": then some OTHER team keeps
    the pick in that range, and that team's panel must say so (a locked "Owed
    to" card). A debt's other year-slots ride on the row that stands for it."""
    rows = _committed()
    leads = {r["debt"]: r for r in rows if r.get("debt") and r.get("span")}
    missing = []
    for r in rows:
        if r.get("kind") in ("forfeited", "frozen") or not _top_level_protected(r.get("card")):
            continue
        src = leads.get(r["debt"], r) if r.get("debt") else r
        if not (src.get("keeper") and src.get("owed")):
            missing.append(f"{r['year']} {r['origin']} r{r.get('round') or '1'} -> "
                           f"{r['controlled_by']}: {r['card']!r}")
    assert not missing, ("protected picks whose keeper sees nothing:" + chr(10)
                         + chr(10).join(missing))


def test_keeper_and_owed_lines_are_well_formed():
    bad = []
    for r in _committed():
        key = f"{r['year']} {r['origin']} r{r.get('round') or '1'}"
        keeper, owed = (r.get("keeper") or ""), (r.get("owed") or "")
        if bool(keeper) != bool(owed):
            bad.append(f"{key}: keeper and owed come together ({keeper!r}, {owed!r})")
        if not keeper:
            continue
        if keeper not in CODES or keeper == r["controlled_by"]:
            bad.append(f"{key}: keeper {keeper!r} must be another team than {r['controlled_by']}")
        why = _desc_problem(owed)
        if why:
            bad.append(f"{key} owed ({why}): {owed!r}")
        if r["controlled_by"] not in owed:
            bad.append(f"{key}: the owed line never names {r['controlled_by']}, the team it is owed to")
    assert not bad, chr(10).join(bad)


def test_rolling_debts_are_whole():
    groups = {}
    for r in _committed():
        if r.get("debt"):
            groups.setdefault(r["debt"], []).append(r)
    assert groups, "positive control: Denver's debts to OKC exist"
    bad = []
    for d, rs in groups.items():
        leads = [r for r in rs if r.get("span")]
        if len(leads) != 1:
            bad.append(f"{d}: needs exactly one row with a span, has {len(leads)}")
            continue
        lead = leads[0]
        if len({(r["origin"], r.get("round") or "1", r["controlled_by"]) for r in rs}) != 1:
            bad.append(f"{d}: its year-slots disagree on origin, round or holder")
        m = re.fullmatch(r"(\d{4})-(\d{2})", lead["span"])
        years = [int(r["year"]) for r in rs]
        if not m:
            bad.append(f"{d}: span {lead['span']!r} is not YYYY-YY")
        elif not (int(m.group(1)) <= min(years) and max(years) <= 2000 + int(m.group(2))):
            bad.append(f"{d}: span {lead['span']} does not cover its years {sorted(years)}")
        if not (lead.get("card") and lead.get("keeper") and lead.get("owed")):
            bad.append(f"{d}: the row that stands for it needs card, keeper and owed")
    assert not bad, chr(10).join(bad)


def test_okc_shows_one_card_per_denver_debt():
    from utils import fold_pick_debts
    teams = json.loads((ROOT / "cache" / "pick_ledger.json").read_text())["teams"]
    shown = [p for p in fold_pick_debts(teams["OKC"]["controls"])
             if p["origin"] == "DEN" and p.get("round", 1) == 1]
    assert sorted(p.get("span") for p in shown) == ["2027-29", "2029-30"], shown
    # and no team shows two cards of one debt, or loses a pick that is no debt
    for t, led in teams.items():
        folded = fold_pick_debts(led["controls"])
        debts = [p["debt"] for p in folded if p.get("debt")]
        assert len(debts) == len(set(debts)), t
        assert [p for p in folded if not p.get("debt")] == \
               [p for p in led["controls"] if not p.get("debt")], t


def test_owed_cards_reach_the_keeper():
    from utils import owed_cards
    teams = json.loads((ROOT / "cache" / "pick_ledger.json").read_text())["teams"]
    owed = owed_cards(teams)
    den = [(c.get("span") or str(c["year"]), c["round"], c["owed_to"]) for c in owed["DEN"]]
    assert den == [("2027-29", 1, "OKC"), ("2028", 2, "WAS"), ("2029-30", 1, "OKC")], den
    # PHI keeps the Clippers' 2028 first at 1-16 although LAC is its origin
    assert ("LAC", "BOS") in [(c["origin"], c["owed_to"]) for c in owed["PHI"]]


def _js_owed_title(o, src):
    html = TEMPLATE.read_text(encoding="utf-8")
    m = re.search(r"(function owedTitle\(.*?\n\})", html, re.S)
    assert m, "owedTitle moved or was renamed; this test must follow it"
    js = m.group(1) + f";owedTitle({json.dumps(o)},{json.dumps(src)})"
    out = subprocess.run(["osascript", "-l", "JavaScript", "-e", js],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


@pytest.mark.parametrize("o,src,expected", [
    (dict(year=2027, span="2027-29", origin="DEN", round=1, owed_to="OKC"), "DEN",
     "2027-29 own 1st (Owed to OKC)"),
    (dict(year=2028, origin="DEN", round=2, owed_to="WAS"), "DEN", "2028 own 2nd (Owed to WAS)"),
    (dict(year=2028, origin="LAC", round=1, owed_to="BOS"), "PHI", "2028 LAC 1st (Owed to BOS)"),
])
def test_owed_card_titles(o, src, expected):
    assert _js_owed_title(o, src) == expected


def test_a_debt_card_title_shows_its_years():
    assert _js_title(dict(year=2027, span="2027-29", origin="DEN", kind="protected"),
                     "OKC") == "2027-29 DEN 1st (Protected)"


# ── claims: picks a team gets only in some branch while another holds them ───
def _claim_clauses(rows):
    """{(claimant, year, origin, round)} from every holder card clause
    "to X if ..." / "to X at ...", as utils.claim_cards should read them."""
    out = set()
    for r in rows:
        if r.get("kind") in ("forfeited", "frozen") or r.get("debt"):
            continue
        for c in (r.get("card") or "").split("; "):
            m = re.match(r"^to ([A-Z]{3}) (if|at) ", c)
            if m and m.group(1) not in (r["controlled_by"], r["origin"]):
                out.add((m.group(1), int(r["year"]), r["origin"], int(r.get("round") or 1)))
    return out


def test_claims_match_the_holders_cards_both_ways():
    from utils import all_claims
    teams = json.loads((ROOT / "cache" / "pick_ledger.json").read_text())["teams"]
    got = {(t, int(c["year"]), c["origin"], int(c["round"]))
           for t, cs in all_claims(teams).items() for c in cs}
    want = _claim_clauses(_committed())
    assert len(want) >= 10, "positive control: the ledger names claimants"
    assert got == want, (f"claims with no clause: {sorted(got - want)}; "
                         f"clauses with no claim: {sorted(want - got)}")


def test_claim_reader_on_a_synthetic_ledger():
    from utils import all_claims as claim_cards

    def pick(year, origin, ctrl, card, **kw):
        return {"year": year, "origin": origin, "controlled_by": ctrl, "round": 1,
                "card": card, **kw}
    teams = {"SAC": {"controls": [
        pick(2027, "SAS", "SAC", "to OKC at 17-30"),
        pick(2028, "SAC", "SAC", "to SAC if anything"),          # the holder itself
        pick(2029, "DEN", "OKC", "protected 1-5; to DEN if X"),     # nor the origin
        pick(2030, "DEN", "SAC", "to DEN if X", debt="D1"),        # a folded debt row
    ]}}
    cl = claim_cards(teams)
    assert list(cl) == ["OKC"]
    assert cl["OKC"][0]["card"] == "from SAC at 17-30"


def test_every_else_consequence_is_held_or_claimed():
    """"protected 1-4; else LAL 2027 2nd" promises MEM a pick: MEM must hold it
    or show a claim on it, so the two views of one fact cannot drift apart."""
    from utils import all_claims
    teams = json.loads((ROOT / "cache" / "pick_ledger.json").read_text())["teams"]
    claims = {(t, int(c["year"]), c["origin"], int(c["round"]))
              for t, cs in all_claims(teams).items() for c in cs}
    held = {(t, int(p["year"]), p["origin"], int(p.get("round", 1)))
            for t, led in teams.items() for p in led["controls"]}
    from utils import else_picks
    bad, named = [], 0
    for r in _committed():
        for origin, year, rnd in else_picks(r.get("card")):
            named += 1
            k = (r["controlled_by"], year, origin, rnd)
            if k not in claims and k not in held:
                bad.append(f"{r['year']} {r['origin']} -> {r['controlled_by']}: {r['card']!r} "
                           f"promises {origin} {year} {'1st' if rnd == 1 else '2nd'}, "
                           f"which {r['controlled_by']} neither holds nor claims")
    assert named >= 8, "positive control: the reader stopped finding else-picks"
    assert not bad, chr(10).join(bad)


def test_an_else_list_names_every_pick():
    """BKN keeps the NYK 2027 1st at 1-16 and then owes NOP two seconds
    (Hoops Rumors, 2026-12-11): "else MEM 2029 2nd and BKN 2031 2nd". Both
    are read, so neither shows as a claim card of its own."""
    from utils import else_picks
    assert else_picks("protected 1-16; else MEM 2029 2nd and BKN 2031 2nd") == \
        [("MEM", 2029, 2), ("BKN", 2031, 2)]
    assert else_picks("protected 1-4; else LAL 2027 2nd") == [("LAL", 2027, 2)]
    assert else_picks("protected 1-5; rolls to 2028-29; else DEN 2029 2nd; in 2027, "
                      "2nd-best of DEN/LAC/OKC") == [("DEN", 2029, 2)]
    assert else_picks("best of CLE/UTA, or LAL if worse") == []
    assert else_picks(None) == []


def test_claim_card_title():
    """A claim is titled like any pick, by the kind claim_cards gives it.
    Barrett, 2026-12-02: "isn't protected more accurate than claim?" There
    is no "(Claim)" tag."""
    for pk, src, zone, expected in [
            (dict(year=2027, origin="SAS", claim=True, kind="protected"), "OKC", False,
             "2027 SAS 1st (Protected)"),
            (dict(year=2030, origin="DET", round=2, claim=True, kind="protected"), "LAC", True,
             "2030 DET 2nd (Protected)"),
            (dict(year=2029, origin="MIA", claim=True, kind="conditional"), "CHA", False,
             "2029 MIA 1st (Conditional)")]:
        assert _js_title(pk, src, zone) == expected


def test_every_tradeable_claim_reads_like_any_pick():
    """The real cards, titled by the page's own pickTitle: a protected or
    conditional tag, never "(Claim)", and a second line in the one vocabulary."""
    from utils import claim_cards
    teams = json.loads((ROOT / "cache" / "pick_ledger.json").read_text())["teams"]
    cards = [(t, c) for t, cs in claim_cards(teams).items() for c in cs]
    assert cards, "positive control: the ledger has standalone claims"
    for t, c in cards:
        title = _js_title(dict(c), t)
        assert "Claim" not in title, title
        assert title.endswith((" (Protected)", " (Conditional)")), title
        assert _desc_problem(c["card"]) == "", (t, c["card"], _desc_problem(c["card"]))


def test_a_claim_on_its_own_slot_reads_as_protected():
    """"to OKC at 17-30" on San Antonio's first IS that pick protected 1-16,
    seen from OKC. Only a range at one END of the round converts. A condition
    on another pick, or the round's middle or whole, stays conditional and
    names the holder."""
    from utils import claim_cards

    def pick(year, origin, ctrl, card, rnd=1):
        return {"year": year, "origin": origin, "controlled_by": ctrl, "round": rnd,
                "card": card}
    teams = {"ANY": {"controls": [
        pick(2027, "SAS", "SAC", "to OKC at 17-30"),
        pick(2030, "DET", "DET", "to LAC at 56-60", 2),
        pick(2028, "NYK", "NYK", "to BOS at 1-10"),         # only if top 10
        pick(2031, "ATL", "ATL", "to SAS at 2-30"),         # keeps only No. 1
        pick(2029, "MIA", "MIA", "to CHA at 5-10"),         # middle: two kept ranges
        pick(2031, "PHX", "PHX", "to UTA at 1-30"),         # whole round: no protection
        pick(2032, "ORL", "ORL", "to MEM if ORL 2032 1st lands 1-2", 2),
    ]}}
    got = {(t, c["origin"]): (c["kind"], c["card"])
           for t, cs in claim_cards(teams).items() for c in cs}
    assert got == {
        ("OKC", "SAS"): ("protected", "protected 1-16"),
        ("LAC", "DET"): ("protected", "protected 31-55"),
        ("BOS", "NYK"): ("protected", "protected 11-30"),
        ("SAS", "ATL"): ("protected", "protected No. 1"),
        ("CHA", "MIA"): ("conditional", "from MIA at 5-10"),
        ("UTA", "PHX"): ("conditional", "from PHX at 1-30"),
        ("MEM", "ORL"): ("conditional", "from ORL if ORL 2032 1st lands 1-2"),
    }, got


def test_claim_protection_and_holder_range_split_the_round():
    """Two cards, one pick: OKC's says "protected 1-16", Sacramento's says
    "to OKC at 17-30". Together they must cover the round exactly once, or
    the two teams' cards disagree about who gets the pick."""
    from utils import claim_cards
    teams = json.loads((ROOT / "cache" / "pick_ledger.json").read_text())["teams"]
    held = {(int(p["year"]), p["origin"], int(p.get("round", 1))): p
            for led in teams.values() for p in led["controls"]}
    checked = 0
    for t, cs in claim_cards(teams).items():
        for c in cs:
            if c["kind"] != "protected":
                continue
            rng = set(range(1, 31)) if int(c["round"]) == 1 else set(range(31, 61))
            m = re.match(r"^protected (?:(\d+)-(\d+)|No\. (\d+))(?:;|$)", c["card"])
            assert m, (t, c["card"])
            a, b = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(3))
            kept = set(range(int(a), int(b) + 1))
            p = held[(int(c["year"]), c["origin"], int(c["round"]))]
            h = re.search(rf"(?:^|; )to {t} at (\d+)-(\d+)(?:;|$)", p.get("card") or "")
            assert h, (t, c["card"], p.get("card"))
            given = set(range(int(h.group(1)), int(h.group(2)) + 1))
            assert kept | given == rng and not kept & given, (t, c["card"], p["card"])
            checked += 1
    assert checked >= 2, "positive control: OKC's SAS 1st and LAC's DET 2nd"


def test_only_standalone_claims_are_tradeable():
    """Barrett: "you cant trade claims?" A claim is an asset, but most of ours
    are the BACKUP half of a protected pick the claimant already holds and move
    with that card. What stands alone trades like any pick."""
    from utils import claim_cards
    teams = json.loads((ROOT / "cache" / "pick_ledger.json").read_text())["teams"]
    cc = claim_cards(teams)
    got = {(t, int(c["year"]), c["origin"], int(c["round"])): c for t, cs in cc.items() for c in cs}
    assert set(got) == {("OKC", 2027, "SAS", 1), ("LAC", 2030, "DET", 2)}, sorted(got)
    assert got[("OKC", 2027, "SAS", 1)]["card"] == \
        "protected 1-16; else CHA 2027 2nd and SAC 2027 2nd"
    # the source's own words for this one: "top-55 protected"
    assert got[("LAC", 2030, "DET", 2)]["card"] == "protected 31-55"
    assert all(c["kind"] == "protected" for c in got.values())
    assert all(c["guaranteed"] is False and c["claim"] and c["protection"] for c in got.values()), \
        "a claim may never convey: it must never count for the Stepien rule"


def test_backup_claims_fold_on_a_synthetic_ledger():
    from utils import claim_cards

    def pick(year, origin, ctrl, card, rnd=1, **kw):
        return {"year": year, "origin": origin, "controlled_by": ctrl, "round": rnd,
                "card": card, **kw}
    teams = {
        # MEM holds LAL's 1st, whose card names the 2nd it gets instead
        "MEM": {"controls": [pick(2027, "LAL", "MEM", "protected 1-4; else LAL 2027 2nd")]},
        "BKN": {"controls": [pick(2027, "LAL", "BKN", "to MEM if LAL 2027 1st lands 1-4", 2)]},
        # OKC's claim on SAS's 1st, and two 2nds that back it up
        "SAC": {"controls": [pick(2027, "SAS", "SAC", "to OKC at 17-30"),
                             pick(2027, "SAC", "SAC", "to OKC if SAS 2027 1st lands 1-16", 2),
                             pick(2027, "CHA", "SAC", "to OKC if SAS 2027 1st lands 1-16", 2)]},
        "OKC": {"controls": []},
    }
    cc = claim_cards(teams)
    assert "MEM" not in cc, "a backup promised by MEM's own card must not trade on its own"
    assert [(c["origin"], c["card"]) for c in cc["OKC"]] == \
        [("SAS", "protected 1-16; else CHA 2027 2nd and SAC 2027 2nd")]
    # two backups named in the holder's own card: neither trades on its own
    teams = {
        "NOP": {"controls": [pick(2027, "NYK", "NOP", "protected 1-16; else MEM 2029 2nd and BKN 2031 2nd")]},
        "BKN": {"controls": [pick(2029, "MEM", "BKN", "to NOP if NYK 2027 1st lands 1-16", 2),
                             pick(2031, "BKN", "BKN", "to NOP if NYK 2027 1st lands 1-16", 2)]},
    }
    assert "NOP" not in claim_cards(teams)



# ── the terms on linked cards hand out every pick exactly once ───────────────
import itertools  # noqa: E402

_RANK = r"(best|worst|(\d)(?:st|nd|rd|th)-best)"
_GROUP = r"[A-Z]{3}(?:/[A-Z]{3})+"


def _rank_node(word, nth, legs):
    return (("best", legs) if word == "best" else ("worst", legs) if word == "worst"
            else ("nth", int(nth), legs))


def _formula(card, origin):
    """The pick a card's terms hand its holder, as a tree of best/worst/nth
    over team codes; None when the terms are not a pick formula (protected,
    conditional and the like). Reads the plain forms, the steps ("worst of
    MIL/POR, or MIA if better", later ", then X if ...") and the lists
    ("worst of these 3: PHI, best of GSW/PHX, best of HOU/IND/MIA/OKC").
    Parenthesised member conditions and clauses after ";" are not read."""
    s = re.sub(r" \([^)]*\)", "", (card or "").split("; ")[0]).strip()
    if s == "draft pick":
        return origin
    m = re.fullmatch(_RANK + r" of these (\d): (.+)", s)
    if m:
        legs = []
        for leg in m.group(4).split(", "):
            lm = re.fullmatch(_RANK + r" of (" + _GROUP + r")", leg)
            legs.append(leg if re.fullmatch(r"[A-Z]{3}", leg)
                        else _rank_node(lm.group(1), lm.group(2), lm.group(3).split("/")) if lm
                        else None)
        if None in legs or len(legs) != int(m.group(3)):
            return None
        return _rank_node(m.group(1), m.group(2), legs)
    m = re.fullmatch(_RANK + r" of (" + _GROUP + r")((?:, (?:or|then) [A-Z]{3} if (?:better|worse))*)", s)
    if not m:
        return None
    cur = _rank_node(m.group(1), m.group(2), m.group(3).split("/"))
    for i, (joiner, team, how) in enumerate(
            re.findall(r", (or|then) ([A-Z]{3}) if (better|worse)", m.group(4))):
        if joiner != ("or" if i == 0 else "then"):
            return None
        cur = ("best" if how == "better" else "worst", [cur, team])
    return cur


def _ev(t, order):
    if isinstance(t, str):
        return t
    vals = sorted((_ev(leg, order) for leg in t[-1]), key=lambda c: order[c])
    return vals[0] if t[0] == "best" else vals[-1] if t[0] == "worst" else vals[t[1] - 1]


def _codes(t):
    return {t} if isinstance(t, str) else set().union(*(_codes(leg) for leg in t[-1]))


def _conservation(rows):
    """(groups checked, problems). Picks named on one another's cards form a
    linked group; when none of its cards carries an extra condition, every
    draft order must hand each of its picks to exactly one card."""
    checked, problems, by_yr = 0, [], {}
    for r in rows:
        if r.get("kind") not in ("forfeited", "frozen"):
            by_yr.setdefault((str(r["year"]), str(r.get("round") or 1)), []).append(r)
    for (y, rd), rs in sorted(by_yr.items()):
        trees = {r["origin"]: _formula(r.get("card"), r["origin"]) for r in rs}
        comps = []
        for t in trees.values():
            if t is None or isinstance(t, str):
                continue
            cs = set(_codes(t))
            for c in [c for c in comps if c & cs]:
                comps.remove(c)
                cs |= c
            comps.append(cs)
        for comp in comps:
            members = [r for r in rs if r["origin"] in comp]
            if (len(members) != len(comp) or any(trees[r["origin"]] is None for r in members)
                    or any("(" in (r.get("card") or "") or "; " in (r.get("card") or "")
                           for r in members)):
                continue
            checked += 1
            cs = sorted(comp)
            for perm in itertools.permutations(range(len(cs))):
                order = dict(zip(cs, perm))
                if sorted(_ev(trees[r["origin"]], order) for r in members) != cs:
                    problems.append(f"{y} r{rd} {'/'.join(cs)}: in draft order {order} the cards give "
                                    + ", ".join(f"{r['controlled_by']} <- {_ev(trees[r['origin']], order)}"
                                                for r in members))
                    break
    return checked, problems


def test_linked_pick_cards_hand_out_every_pick_exactly_once():
    """Read every card's terms as a formula and play every draft order: in
    each linked group, each physical pick lands on exactly one card. This is
    how the 20 combined lines rewritten on 2026-12-02 were proved to say the
    same as before; groups whose cards add protections or further swaps are
    skipped (31 groups checked when this was written, one of 8 picks)."""
    checked, problems = _conservation(_committed())
    assert checked >= 25, f"positive control: only {checked} linked groups checked"
    assert not problems, chr(10).join(problems)


def test_conservation_check_catches_a_wrong_card():
    """Positive control on Milwaukee's 2030 web: flip one comparison and
    Portland's pick lands on two cards."""
    good = [dict(year=2030, round=1, origin="MIA", controlled_by="MIA", card="worst of MIA/MIL/POR"),
            dict(year=2030, round=1, origin="MIL", controlled_by="MIL",
                 card="worst of MIL/POR, or MIA if better"),
            dict(year=2030, round=1, origin="POR", controlled_by="POR", card="best of MIL/POR")]
    assert _conservation(good) == (1, [])
    bad = [dict(r) for r in good]
    bad[1]["card"] = "worst of MIL/POR, or MIA if worse"
    checked, problems = _conservation(bad)
    assert checked == 1 and len(problems) == 1, problems


def test_every_combined_share_reads_as_a_formula():
    """A card whose terms combine picks must parse in the step or list form,
    or the conservation check above silently skips it."""
    unread = [f"{r['year']} {r['origin']} r{r.get('round') or 1}: {r['card']!r}"
              for r in _committed()
              if r.get("kind") not in ("forfeited", "frozen")
              and re.search(r"(, (?:or|then) [A-Z]{3} if|of these \d: )", r.get("card") or "")
              and _formula(r.get("card"), r["origin"]) is None]
    assert not unread, chr(10).join(unread)


# ── the order of a team's pick cards ─────────────────────────────────────────
def test_pick_cards_sort_by_year_then_round_then_team():
    """Barrett, 2026-12-02, on the Knicks panel: 2027 firsts, then 2027
    seconds, then 2028 firsts, then 2028 seconds ("the Knicks 1st should be
    before the BOS 2nd"). Within a year and round, team code order as before."""
    from utils import pick_card_order
    knicks = [  # the panel as the old key (year, team, round) ordered it
        (2027, "IND", 2), (2027, "NYK", 2), (2027, "WAS", 2), (2028, "BOS", 2),
        (2028, "NYK", 1), (2028, "PHX", 2), (2029, "PHX", 2), (2029, "SAC", 2),
        (2030, "NYK", 1)]
    got = [(p["year"], p["origin"], p["round"]) for p in sorted(
        ({"year": y, "origin": o, "round": r} for y, o, r in knicks), key=pick_card_order)]
    assert got == [(2027, "IND", 2), (2027, "NYK", 2), (2027, "WAS", 2),
                   (2028, "NYK", 1), (2028, "BOS", 2), (2028, "PHX", 2),
                   (2029, "PHX", 2), (2029, "SAC", 2), (2030, "NYK", 1)]
    # a missing round is a first, and a year written as text sorts as a number
    mixed = sorted([{"year": "2028", "origin": "ATL", "round": 2},
                    {"year": 2028, "origin": "WAS"},
                    {"year": "2027", "origin": "WAS", "round": 2}], key=pick_card_order)
    assert [(p["origin"], int(p["year"])) for p in mixed] == \
        [("WAS", 2027), ("WAS", 2028), ("ATL", 2028)]


# ── Stepien coverage is a count per year (sender side) ───────────────────────
def test_covered_counts_agree_with_covered_years():
    teams = json.loads((ROOT / "cache" / "pick_ledger.json").read_text())["teams"]
    for t, led in teams.items():
        counts = {int(y): n for y, n in led["covered_count"].items()}
        assert all(n > 0 for n in counts.values()), t
        assert sorted(counts) == led["covered"], t
    # positive control: teams that hold two covering firsts in one year
    assert teams["HOU"]["covered_count"]["2029"] == 2      # own + DAL share
    # CLE 2031 + TOR 2031; LAC's own is forfeited, and CLE's came from DEN in the
    # Gordon trade (2026-12-16), which is why this control named DEN until then
    assert teams["LAC"]["covered_count"]["2031"] == 2


def test_builder_counts_each_covering_first(tmp_path):
    teams = _build(tmp_path, [
        _row(2029, "DAL", "HOU", guaranteed_first="1", protection="2nd-best of DAL/HOU/PHX"),
        _row(2029, "PHX", "HOU", protection="top-5"),        # might not convey: no count
    ])
    assert teams["HOU"]["covered_count"]["2029"] == 2        # its own + the DAL share
