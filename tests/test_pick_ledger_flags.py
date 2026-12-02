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
}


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
    stray = []
    for r in _committed():
        key = (r["year"], r["origin"], (r.get("round") or "1"))
        m = shape.match(r.get("protection") or "")
        if m and key not in PROTECTED_RECIPIENT:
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


EM_DASH = chr(0x2014)


def _card_style_problem(t):
    """Why a card line breaks house style, or "" when it is fine."""
    if len(t) > 90:
        return "over 90 chars"
    if EM_DASH in t:
        return "em dash"
    if " you" in t.lower() or t.lower().startswith("you"):
        return "addresses the reader"
    return ""


def test_card_style_check_catches_what_it_claims():
    # positive controls: the check must fire on each thing it bans
    assert _card_style_problem("x" * 91) == "over 90 chars"
    assert _card_style_problem("Boston keeps it " + EM_DASH + " unless 1-4.") == "em dash"
    assert _card_style_problem("You can swap it for Boston's 1st.") == "addresses the reader"
    assert _card_style_problem("Swap it if you like.") == "addresses the reader"
    assert _card_style_problem("San Antonio can swap it for Boston's 1st.") == ""


def test_every_card_line_is_short_and_house_style():
    bad = []
    for r in _committed():
        for f in ("card", "card_right"):
            t = r.get(f) or ""
            why = _card_style_problem(t) if t else ""
            if why:
                bad.append(f"{r['year']} {r['origin']} {f} ({why}): {t!r}")
    assert not bad, "card lines breaking house style:" + chr(10) + chr(10).join(bad)
