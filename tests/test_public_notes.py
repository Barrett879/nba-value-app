"""Notes a visitor reads, and the roster facts behind them (2026-12-27).

A live check of the Trent move found Gary Trent Jr.'s Rosters card printing his
whole master_roster note, about 1,600 characters, naming four repo files. The
notes column IS public: the Rosters card prints it, and its tooltip, which a
phone shows as text. Ten older notes named files too, and seven used internal
shorthand ("model pcv", a script name). The same check found pin notes in a
present tense that had expired ("no NBA score yet" on players printing 18.1
and 24.2), Bruce Brown listed as an own free agent of both Denver and the
Knicks, and the Trade Machine giving no sign that Trent cannot be traded until
a trade was tried.
"""
from __future__ import annotations

import csv
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _commented(path):
    with open(path, newline="", encoding="utf-8") as fh:
        yield from csv.DictReader(l for l in fh if l.strip()
                                  and not l.lstrip().startswith("#"))


MASTER = list(_commented(ROOT / "data" / "master_roster.csv"))
REPO_WORDS = re.compile(
    r"\b(?:data|cache|scripts|tests|docs|pages|templates)/"     # a repo folder
    r"|\.(?:csv|json|py|pkl|parquet)\b"                          # a repo file
    r"|\bbuild_\w+|\bpcv\b")                                     # a script, internal shorthand


def test_no_public_note_names_the_repo():
    bad = [(r["team"], r["player"], REPO_WORDS.findall(r["notes"])) for r in MASTER
           if REPO_WORDS.search(r.get("notes") or "")]
    assert not bad, f"a master_roster note a visitor reads names repo internals: {bad}"


def test_the_check_catches_what_it_is_for():
    """A positive control on planted text, so the test above cannot pass by
    matching nothing."""
    for planted in ("recorded in data/contract_years_2026_27.csv", "see untradeable_2026_27.csv",
                    "(cache/player_hub_pcv_v2.json)", "est value $2.4M (model pcv)",
                    "build_redraft_pool drops him"):
        assert REPO_WORDS.search(planted), planted
    for clean in ("est value $2.4M (model estimate)", "verified from BBRef /contracts/TOR.html",
                  "the Redraft pool keeps him"):
        assert not REPO_WORDS.search(clean), clean


def test_trents_note_is_a_visitors_note():
    note = next(r["notes"] for r in MASTER
                if r["player"] == "Gary Trent Jr." and r["team"] == "POR")
    assert len(note) <= 700, len(note)
    for fact in ("12/25/26", "$1.52M", "$15.2M", "dead money", "Not tradeable this season"):
        assert fact in note, fact


def test_no_pin_note_claims_a_present_that_has_passed():
    """"no NBA score yet" was true on 2026-08-23 and false by November; a pin
    note is a public tooltip, so it says when it was set instead."""
    pins = list(_commented(ROOT / "data" / "depth_order.csv"))
    stale = [(r["team"], r["player"]) for r in pins if "no NBA score yet" in (r.get("note") or "")]
    assert not stale, stale
    gid = next(r["note"] for r in pins if r["player"] == "Josh Giddey")
    assert "that day Giddey printed" in gid and " ord " not in gid, gid
    nes = next(r["note"] for r in pins if r["player"] == "Aaron Nesmith")
    assert "Haliburton" in nes, "Nesmith's start follows him to SG while Haliburton is out"


# ── Bruce Brown: an "unsigned" name the master roster files elsewhere ─────────

def _filed():
    return {r["player"].strip(): r["team"].strip() for r in MASTER if (r.get("player") or "").strip()}


def test_no_committed_unsigned_name_is_filed_under_another_team():
    from utils import NameIndex
    filed = NameIndex(_filed())
    for rel in ("cache/team_rosters_2627.json", "cache/team_pages.json"):
        teams = json.loads((ROOT / rel).read_text(encoding="utf-8"))["teams"]
        clash = [(ab, u["n"], filed.get(u["n"])) for ab, t in teams.items()
                 for u in t.get("unsigned", [])
                 if filed.get(u["n"]) not in (None, "", ab)]
        assert not clash, f"{rel}: {clash}"


def test_the_spine_drops_a_name_filed_elsewhere_by_one_rule():
    """Both the dropped-names report and the filter go through still_unsigned,
    and it checks every master_roster row, not only rostered ones."""
    src = (ROOT / "scripts" / "build_roster_spine.py").read_text(encoding="utf-8")
    assert "def still_unsigned(abbr: str, u: dict) -> bool:" in src
    assert "if not still_unsigned(_a, _u):" in src
    assert "if still_unsigned(abbr, u)]" in src
    assert "return filed.get(key) in (None, \"\", abbr)" in src


def test_rosters_skips_an_extra_the_roster_file_already_has():
    src = (ROOT / "pages" / "Rosters.py").read_text(encoding="utf-8")
    assert "if have.get(nm) or _GONE.get(nm) or filed_anywhere.get(nm):" in src


# ── the Trade Machine says "Untradeable" on the card ──────────────────────────

def _card_html(player: dict, tmp_path) -> str:
    src = (ROOT / "templates" / "trade_machine.html").read_text(encoding="utf-8")
    i = src.find("function cardHTML(p,src,key,inZone,tpe){")
    j = src.find("\n}\n", i)
    assert i >= 0 and j > i, "cardHTML moved in templates/trade_machine.html; repoint this test"
    stubs = ("function avatar(){return '';}function picked(){return ['POR','MIL'];}"
             "function teamWash(){return '';}function fmtM(v){return '$'+v.toFixed(1)+'M';}"
             "function statBits(p){return {chip:'',stats:[fmtM(p.salary)]};}"
             "function esc(s){return String(s).replace(/[&<>\"']/g,function(c){return "
             "({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',\"'\":'&#39;'})[c];});}\n")
    fp = tmp_path / "card.js"
    fp.write_text(stubs + src[i:j + 2] + "\nJSON.stringify(cardHTML("
                  + json.dumps(player) + ",'POR','P|POR|X',false,null));\n", encoding="utf-8")
    r = subprocess.run(["osascript", "-l", "JavaScript", str(fp)],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-600:]
    return json.loads(r.stdout.strip())


def test_an_untradeable_player_says_so_on_his_card(tmp_path):
    why = "Signed Dec 25, 2026 for this season only; tradeable Mar 25, after the deadline"
    html = _card_html({"n": "Gary Trent Jr.", "salary": 1.52, "untradeable": why}, tmp_path)
    assert '<span class="untr" title="' + why + '">Untradeable</span>' in html, html
    assert html.index("Untradeable") < html.index("$1.5M"), "first on the line, never cut off"
    plain = _card_html({"n": "Sidy Cissoko", "salary": 4.0, "untradeable": ""}, tmp_path)
    assert "Untradeable" not in plain and "untr" not in plain, plain


def test_the_badge_is_styled():
    src = (ROOT / "templates" / "trade_machine.html").read_text(encoding="utf-8")
    assert ".card .untr{" in src


# ── three notes the live check found contradicting the contract file ─────────

def _note(team, player):
    return next(r["notes"] for r in MASTER if r["team"] == team and r["player"] == player)


def test_the_pelicans_notes_match_their_contracts():
    """Saddiq Bey extended 9/17/26 through 2029-30 (Hoops Rumors); the note said
    "final year" only. Herb Jones's $24.2M player option is on 2029-30, the end
    of his July 2025 extension; the note put it on 2027-28."""
    bey = _note("NOP", "Saddiq Bey")
    assert "Extended 9/17/26" in bey and "through 2029-30" in bey, bey
    herb = _note("NOP", "Herb Jones")
    assert "player option on 2029-30" in herb and "2027-28 player option" not in herb, herb


def test_bruce_browns_note_says_how_his_camp_deal_ended():
    """It said he was on a Knicks camp deal "until he makes the opening-night
    roster"; the Knicks waived him 10/17/26 and he is unsigned since. The est
    value phrase stays: utils.free_agent_value prices him from it."""
    note = _note("NYK", "Bruce Brown")
    assert "waived 10/17/26" in note and "until he makes" not in note, note
    assert "est value $4.4M" in note
