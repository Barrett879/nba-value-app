"""Notes a visitor reads, and the roster facts behind them (2026-12-27).

A live check of the Trent move found Gary Trent Jr.'s Rosters card printing his
whole master_roster note, about 1,600 characters naming four repo files. The
notes column IS public: the Rosters card prints it, and its tooltip, which a
phone shows as text; so are depth_order.csv's pin notes, in the depth card's
"Pinned: ..." tooltip. Notes had named repo files, scripts, internal fields
(cmpD, ord, unavailable_players rows) and "this file". The same check found pin
notes in a present tense that had expired, Bruce Brown listed as an own free
agent of both Denver and the Knicks, and the Trade Machine giving no sign that
Trent cannot be traded until a trade was tried.

After the push, a scan of every string the live page carries found 48 more
in fields the first version of this file never read: the option chip's and
the dead-money line's tooltips, 17 pick protections ("This row carries..."),
and roster notes its case-sensitive pattern missed ("ABSENT FROM THIS FILE",
"BBRef /contracts/CLE.html", "utils.TWO_WAY_SALARY", "Was HOU/free_agent").
So the check now reads every field a page prints, ignoring case.

The checks run over EVERY row, so an ordinary transaction (a player traded,
waived, re-noted) cannot turn them red; where one player's facts are checked,
he is found by name on any team, and a missing row skips with its reason.
"""
from __future__ import annotations

import csv
import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _commented(path):
    with open(path, newline="", encoding="utf-8") as fh:
        yield from csv.DictReader(l for l in fh if l.strip()
                                  and not l.lstrip().startswith("#"))


MASTER = list(_commented(ROOT / "data" / "master_roster.csv"))
PINS = list(_commented(ROOT / "data" / "depth_order.csv"))
OPTIONS = list(_commented(ROOT / "data" / "option_decisions_2026.csv"))
DEAD = list(_commented(ROOT / "data" / "dead_money_2026_27.csv"))
CAPS = list(_commented(ROOT / "data" / "hard_caps_2026_27.csv"))
UNTRADEABLE = list(_commented(ROOT / "data" / "untradeable_2026_27.csv"))
PICKS = [dict(pk, team=ab, player=f"{pk.get('year')} round {pk.get('round')}")
         for ab, t in json.loads((ROOT / "cache" / "pick_ledger.json").read_text(encoding="utf-8"))["teams"].items()
         for pk in t.get("controls", [])]
REPO_WORDS = re.compile(
    r"\b(?:data|cache|scripts|tests|docs|pages|templates)/"            # a repo folder
    r"|\.(?:csv|json|py|pkl|parquet|html)\b|/contracts/|/teams/|/leagues/"  # a file, a URL path
    r"|\bbuild_\w+|\bcheck_\w+|\butils\.\w+|\bpcv\b|\bmaster_roster\b"  # code
    r"|\breal_signings\b|\bunavailable_players\b|\bnba_contract\b|\bamount_M\b|\bsalary_M\b"
    r"|\b(?:free_agent|two_way|non_guaranteed|team_option|player_option)\b"   # stored kinds
    r"|\b(?:po|to)_(?:in|out)\b|\bapron[12]\b"
    r"|<TEAM>|\bthis file\b|\brows? here\b|\bon TEAM only\b"              # file talk
    r"|\b(?:this|our|an older|older) rows?\b|\bthe [\w-]+ row\b|\bthe \d+/\d+ row\b"
    r"|\bcmpD\b|\borderD\b|\bord\b|\bposition_overrides\b|\bdord\b|\biout\b",
    re.I)

# EVERY field a page prints, with where it prints: the Rosters card and its
# tooltip (notes), the depth card's "Pinned:" tooltip, the option chip's
# tooltip, the dead-money line and its tooltip, the hard-cap chip's tooltip,
# the PROT tag's tooltip on a pick, and the Trade Machine's Untradeable badge.
PUBLIC = [(MASTER, "notes", "roster notes"), (PINS, "note", "depth pins"),
          (OPTIONS, "note", "option chip"), (DEAD, "notes", "dead-money notes"),
          (DEAD, "status", "dead-money status"), (CAPS, "trigger", "hard-cap reason"),
          (UNTRADEABLE, "cite", "untradeable reason"), (PICKS, "protection", "pick protection")]


@pytest.mark.parametrize("rows,field,label", PUBLIC, ids=[p[2] for p in PUBLIC])
def test_no_public_note_names_the_repo(rows, field, label):
    assert rows and any(r.get(field) for r in rows), f"{label}: nothing read; the check would pass on nothing"
    bad = [(r.get("team", ""), r.get("player", ""), REPO_WORDS.findall(r.get(field) or "")) for r in rows
           if REPO_WORDS.search(r.get(field) or "")]
    assert not bad, f"{label}: text a visitor reads names repo internals: {bad}"


def test_the_check_catches_what_it_is_for():
    """A positive control on planted text, so the test above cannot pass by
    matching nothing. Every pattern here once stood in a public note."""
    for planted in ("recorded in data/contract_years_2026_27.csv", "see untradeable_2026_27.csv",
                    "(cache/player_hub_pcv_v2.json)", "est value $2.4M (model pcv)",
                    "build_redraft_pool drops him", "which check_roster_invariants refuses",
                    "the aggregator real_signings cited", "His unavailable_players nba_contract row",
                    "from BBRef /contracts/<TEAM>.html", "MISSING from this file entirely",
                    "ABSENT FROM THIS FILE ENTIRELY", "already a free_agent row here", "Row was stale on TEAM only.",
                    "because cmpD sorts on ord, not the printed score", "so orderD places him",
                    "per position_overrides", "verified from BBRef /contracts/CLE.html payroll notes",
                    "his absence from /teams/UTA/2027.html", "(BBRef /leagues/NBA_2027_transactions.html)",
                    "utils.TWO_WAY_SALARY prices him", "This row had him as a standard contract",
                    "our row had him on an LAC two-way", "an older row had him on HOU",
                    "mis-set the hard-cap row to apron1", "The 10/24 row pinned him",
                    "Was HOU/free_agent.", "leaving him as two_way", "The po_in decision stands",
                    "the amount_M above", "his master_roster row"):
        assert REPO_WORDS.search(planted), planted
    for clean in ("est value $2.4M (model estimate)", "verified from BBRef's team contract pages",
                  "the Redraft pool keeps him", "MISSING from the roster record entirely",
                  "the automatic order ranks each player by his larger-sample season",
                  "Coordinates the offense", "his order of play", "verified from BBRef's Cleveland contracts page",
                  "Previously listed as a Houston free agent", "Kept as a free agent rather than removed",
                  "the site had him on an LAC two-way", "hard-capped at the first apron",
                  "The 10/24 pin placed him", "three straight wins in a row", "This listing is ATL's share"):
        assert not REPO_WORDS.search(clean), clean


def test_the_reworded_sentences_start_with_a_capital():
    """Replacing a file name that opened a sentence once left ". the site's
    contract-type record" and ". no dead-money charge" (review, 2026-12-27).
    A general lowercase-after-period check is noise here: notes keep the
    lowercase "est value $X" phrase the pricing code reads, and "Jr. and"."""
    for frag in (". the site's", ". no dead-money", ". the roster record", ". the player hub"):
        assert not [r["player"] for r in MASTER if frag in (r.get("notes") or "")], frag


def _note_of(player):
    hits = [r for r in MASTER if r["player"] == player]
    if not hits:
        pytest.skip(f"{player} has no master_roster row any more (released or retired)")
    return hits[0]["notes"]


def test_trents_note_is_a_visitors_note():
    note = _note_of("Gary Trent Jr.")
    assert len(note) <= 700, len(note)
    assert "12/25/26" in note and "$1.52M" in note


def test_no_pin_note_claims_a_present_that_has_passed():
    """"no NBA score yet" was true on 2026-08-23 and false by November; a pin
    note is a public tooltip, so it says when it was set instead."""
    stale = [(r["team"], r["player"]) for r in PINS if "no NBA score yet" in (r.get("note") or "")]
    assert not stale, stale


def test_the_pelicans_notes_match_their_contracts():
    """Saddiq Bey signed an extension 9/17/26 through 2029-30 (Hoops Rumors);
    the note said "final year" only. Herb Jones's $24.2M player option is on
    2029-30, the end of his July 2025 extension; the note put it on 2027-28.
    Both now date the extension by its signing."""
    bey = _note_of("Saddiq Bey")
    assert "extension 9/17/26" in bey and "through 2029-30" in bey, bey
    herb = _note_of("Herb Jones")
    assert "extension 7/14/25" in herb and "player option on 2029-30" in herb, herb
    assert "2027-28 player option" not in herb


def test_bruce_browns_note_says_how_his_camp_deal_ended():
    """It said he was on a Knicks camp deal "until he makes the opening-night
    roster"; the Knicks waived him 10/17/26. The est value phrase stays:
    utils.free_agent_value prices him from it."""
    note = _note_of("Bruce Brown")
    assert "waived 10/17/26" in note and "until he makes" not in note, note
    assert re.search(r"est value \$\d", note), note


# ── Bruce Brown: an "unsigned" name the master roster files elsewhere ─────────

def test_an_unsigned_name_filed_under_another_team_is_dropped():
    """The rule itself, on planted rows: a free_agent row under ANOTHER team is
    a newer fact than an offseason "unsigned" claim; one under the SAME team
    says nothing new; rostered or out of the league ends the claim too."""
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    from build_roster_spine import filed_teams, unsigned_still_true, _hard
    from utils import NameIndex
    filed = filed_teams([{"player": "Bruce Brown", "team": "NYK", "kind": "free_agent"},
                         {"player": "Kept Here", "team": "DEN", "kind": "free_agent"},
                         {"player": "player", "team": "team"}])
    assert filed == {_hard("Bruce Brown"): "NYK", _hard("Kept Here"): "DEN"}
    none = NameIndex()
    assert not unsigned_still_true("DEN", "Bruce Brown", set(), none, filed)
    assert unsigned_still_true("DEN", "Kept Here", set(), none, filed)
    assert unsigned_still_true("DEN", "Never Filed", set(), none, filed)
    assert not unsigned_still_true("DEN", "Never Filed", {_hard("Never Filed")}, none, filed)
    assert not unsigned_still_true("DEN", "Retired Man", set(), NameIndex({"Retired Man": 1}), filed)


def test_no_committed_unsigned_name_is_filed_under_another_team():
    from utils import NameIndex
    filed = NameIndex({r["player"].strip(): r["team"].strip() for r in MASTER
                       if (r.get("player") or "").strip()})
    for rel in ("cache/team_rosters_2627.json", "cache/team_pages.json"):
        teams = json.loads((ROOT / rel).read_text(encoding="utf-8"))["teams"]
        clash = [(ab, u["n"], filed.get(u["n"])) for ab, t in teams.items()
                 for u in t.get("unsigned", []) if filed.get(u["n"]) not in (None, "", ab)]
        assert not clash, f"{rel}: {clash}"


def test_the_spine_and_rosters_use_the_rule():
    spine = (ROOT / "scripts" / "build_roster_spine.py").read_text(encoding="utf-8")
    assert "return unsigned_still_true(abbr, u.get(\"n\", \"\"), seen, gone, filed)" in spine
    assert "if not still_unsigned(_a, _u):" in spine and "if still_unsigned(abbr, u)]" in spine
    ros = (ROOT / "pages" / "Rosters.py").read_text(encoding="utf-8")
    assert "if have.get(nm) or _GONE.get(nm) or filed_anywhere.get(nm):" in ros


# ── the Trade Machine says "Untradeable" on the card ──────────────────────────

def _card_html(player: dict, tmp_path) -> str:
    src = (ROOT / "templates" / "trade_machine.html").read_text(encoding="utf-8")
    i = src.find("function cardHTML(p,src,key,inZone,tpe){")
    j = src.find("\n}\n", i)
    k = src.find("function escAttr(s){")
    m = src.find("}\n", k)
    assert i >= 0 and j > i and k >= 0 and m > k, "cardHTML or escAttr moved; repoint this test"
    # esc() needs a DOM, so it is stubbed; the badge's title goes through the
    # template's OWN escAttr, lifted verbatim
    stubs = ("function avatar(){return '';}function picked(){return ['POR','MIL'];}"
             "function teamWash(){return '';}function fmtM(v){return '$'+v.toFixed(1)+'M';}"
             "function statBits(p){return {chip:'',stats:[fmtM(p.salary)]};}"
             "function esc(s){return String(s);}\n")
    fp = tmp_path / "card.js"
    fp.write_text(stubs + src[k:m + 2] + "\n" + src[i:j + 2] + "\nJSON.stringify(cardHTML("
                  + json.dumps(player) + ",'POR','P|POR|X',false,null));\n", encoding="utf-8")
    r = subprocess.run(["osascript", "-l", "JavaScript", str(fp)],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-600:]
    return json.loads(r.stdout.strip())


def test_an_untradeable_player_says_so_on_his_card(tmp_path):
    why = "his three-month wait ends Mar 25, after the deadline, so no trade this season"
    html = _card_html({"n": "Gary Trent Jr.", "salary": 1.52, "untradeable": why}, tmp_path)
    assert '<span class="untr" title="' + why + '">Untradeable</span>' in html, html
    assert html.index("Untradeable") < html.index("$1.5M"), "first on the line, never cut off"
    plain = _card_html({"n": "Sidy Cissoko", "salary": 4.0, "untradeable": ""}, tmp_path)
    assert "Untradeable" not in plain and "untr" not in plain, plain


def test_a_quote_in_the_reason_cannot_end_the_title_early(tmp_path):
    """esc() goes through textContent, which leaves quotes alone; the badge's
    title takes escAttr (review, 2026-12-27)."""
    html = _card_html({"n": "X", "salary": 1.0, "untradeable": 'NBA ruling: "no trades" <b>'}, tmp_path)
    assert 'title="NBA ruling: &quot;no trades&quot; &lt;b&gt;"' in html, html


def test_the_badge_is_styled():
    src = (ROOT / "templates" / "trade_machine.html").read_text(encoding="utf-8")
    assert ".card .untr{" in src
