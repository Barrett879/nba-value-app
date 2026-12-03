"""When an offseason signing may be traded, as the Trade Machine reads it.

The Trade Machine takes each player's signing date and kind from
data/real_signings_2026.csv through utils.trade_signing. A free-agent deal
waits for the later of Dec 15 and three months after signing; an EXTENSION
does not wait at all, because it was signed while the old contract still ran.

Added 2026-12-03 after Barrett asked to double-check Zach Collins' card: his
2yr/$17M deal with Chicago was a veteran extension signed June 30, 2026
(Basketball-Reference transactions; Hoops Rumors' special trade eligibility
dates: "anytime"), but this file typed it "resign", so the site refused every
Collins trade until Dec 15. Robert Williams III, Kristaps Porzingis and Julian
Champagnie had the same error. data/master_roster.csv's notes already called
all four extensions; nothing compared the two files.
"""
from __future__ import annotations

import csv
import io
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from utils import normalize, trade_signing  # noqa: E402


def _rows(path: Path) -> list[dict]:
    text = "".join(ln for ln in path.read_text(encoding="utf-8").splitlines(keepends=True)
                   if not ln.lstrip().startswith("#"))
    return list(csv.DictReader(io.StringIO(text)))


def test_trade_signing_maps_each_type():
    # a month becomes its 1st; a re-signing goes through Bird rights
    assert trade_signing({"type": "resign", "signed_date": "2026-07"}) == ("2026-07-01", "bird_resign")
    assert trade_signing({"type": "ufa", "signed_date": "2026-08"}) == ("2026-08-01", "standard")
    assert trade_signing({"type": "new", "signed_date": "2026-07-14"}) == ("2026-07-14", "standard")
    # an extension, or a row with no date, puts no free-agent wait on the player
    assert trade_signing({"type": "extension", "signed_date": "2026-06"}) == (None, "standard")
    assert trade_signing({"type": "Extension ", "signed_date": "2026-06"}) == (None, "standard")
    assert trade_signing({"type": "resign", "signed_date": ""}) == (None, "standard")


def test_an_extension_in_the_roster_is_typed_extension_in_signings():
    """Two files, one fact: when master_roster's note calls a player's deal an
    extension, the signings file must not type it as a free-agent signing, or
    the Trade Machine blocks a tradeable player until Dec 15."""
    roster = {normalize(r["player"]): r for r in _rows(ROOT / "data" / "master_roster.csv")
              if (r.get("player") or "").strip()}
    checked, bad = 0, []
    for r in _rows(ROOT / "data" / "real_signings_2026.csv"):
        note = (roster.get(normalize(r["player"])) or {}).get("notes") or ""
        if re.search(r"\bextension\b", note, re.I):
            checked += 1
            if (r.get("type") or "").strip().lower() != "extension":
                bad.append(f"{r['player']} ({r['team']}): typed {r.get('type')!r}, roster says {note!r}")
    assert checked >= 4, f"positive control: only {checked} extension notes found"
    assert not bad, "\n".join(bad)


def test_the_june_extensions_can_be_traded_now_and_free_agents_still_wait():
    sig = {normalize(r["player"]): r for r in _rows(ROOT / "data" / "real_signings_2026.csv")}
    for name in ("Zach Collins", "Robert Williams III", "Kristaps Porzingis", "Julian Champagnie"):
        assert trade_signing(sig[normalize(name)]) == (None, "standard"), name
    # control: July free-agent signings still carry a date, so Dec 15 still applies
    for name in ("Trae Young", "Al Horford", "Dean Wade"):
        date, _ = trade_signing(sig[normalize(name)])
        assert date is not None, name
