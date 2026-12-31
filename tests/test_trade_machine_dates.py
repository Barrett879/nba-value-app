"""The Trade Machine's clock, its trade exceptions, and the January 15 rule.

A review of the Trade Machine (2026-12-06) found three bugs, and Barrett asked
for them fixed ("do the bug fixes and the grid"):
  - DATA.today froze at the day the server process started. The cached
    _payload() read a module global, and st.cache_data keys on a function's
    source and arguments, never on the globals it reads. /Rosters had the
    same pattern for its exception expiry.
  - An expired trade exception stayed usable: ATL's $4.50M Kobe Bufkin
    exception expired 2026-09-16 and the engine still absorbed salary into it.
  - The Jan 15 rule could never fire: the page sent raise_pct null for every
    player, so from Dec 15 thirteen re-signed players read as tradeable a
    month early.
And, 2026-12-21 (Barrett: "fix saddiq"), the special trade-eligibility dates:
each row of data/special_trade_dates_2026_27.csv reaches its card, and the
browser's engine holds Saddiq Bey's extension six months. The file's own
checks are in tests/test_special_trade_dates.py.

PRODUCTION CODE IS RUN, NOT RE-IMPLEMENTED. A Streamlit page cannot be
imported, so each page's real _payload() is lifted from its source (the
pattern of test_position_chain's _read_csv) and called with two dates; only
the network-backed helpers are stubbed. The client half is the template's
own buildTrade() and engine, lifted into JavaScriptCore (the pattern of
test_trade_vectors_js.py).

THE CONTROLS ARE PLANTED. The payload runs on the real data with a few
rows planted in a scratch copy (_planted_root): rows the data's own upkeep
removes, a lapsed exception or a traded player, must not turn a correct
build red. And it runs behind a tripwire: no network, no background
refresh, no file written (review, 2026-12-07).
"""
from __future__ import annotations

import ast
import csv
import datetime as dt
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import utils  # noqa: E402
from utils import (JAN15_RULE_CSV, SPECIAL_TRADE_DATES_CSV,  # noqa: E402
                   TRADE_ACQUISITIONS_CSV, NameIndex, display_name, jan15_raises,
                   today_et, trade_exception_live)

TEMPLATE = ROOT / "templates" / "trade_machine.html"
UTC = dt.timezone.utc


def _rows(rel: str) -> list:
    """A data CSV the way the Trade Machine reads one: # comments and blank
    lines out, the first remaining line is the header."""
    with (ROOT / rel).open(encoding="utf-8") as f:
        return list(csv.DictReader(
            x for x in f if x.strip() and not x.lstrip().startswith("#")))


# ── the clock ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("instant, day", [
    # winter, EST (UTC-5): 7 PM in New York is already tomorrow in UTC
    (dt.datetime(2026, 12, 15, 4, 59, tzinfo=UTC), "2026-12-14"),
    (dt.datetime(2026, 12, 15, 5, 0, tzinfo=UTC), "2026-12-15"),
    (dt.datetime(2027, 1, 15, 4, 59, tzinfo=UTC), "2027-01-14"),
    (dt.datetime(2027, 1, 15, 5, 0, tzinfo=UTC), "2027-01-15"),
    # summer, EDT (UTC-4)
    (dt.datetime(2026, 7, 1, 3, 59, tzinfo=UTC), "2026-06-30"),
    (dt.datetime(2026, 7, 1, 4, 0, tzinfo=UTC), "2026-07-01"),
])
def test_the_date_is_new_yorks_not_the_servers(instant, day):
    assert today_et(instant) == day


def test_the_date_defaults_to_now():
    assert today_et() == today_et(dt.datetime.now(UTC))


# ── trade exceptions ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("expires, today, live", [
    ("2026-09-16", "2026-09-15", True),
    ("2026-09-16", "2026-09-16", True),      # usable through the anniversary
    ("2026-09-16", "2026-09-17", False),
    ("2026-09-16", "2026-12-06", False),     # ATL's Bufkin exception, today
    (" 2026-09-16 ", "2026-09-17", False),   # stray spaces in the CSV
    ("", "2026-12-06", True),                # no expiry recorded: kept
    (None, "2026-12-06", True),
])
def test_an_exception_lives_through_its_expiry_date(expires, today, live):
    assert trade_exception_live(expires, today) is live


# ── the Jan 15 rule, planted rows ────────────────────────────────────────────

SIGNINGS = [
    {"player": "Austin Reaves", "team": "LAL", "yr1_M": "41.24", "type": "resign",
     "signed_date": "2026-07"},
    {"player": "Tari Eason", "team": "HOU", "yr1_M": "14.05", "type": "rfa",
     "signed_date": "2026-07"},
    {"player": "P.J. Hall", "team": "DAL", "yr1_M": "6.0", "type": "resign",
     "signed_date": "2026-07"},
    {"player": "Moved Guy", "team": "BOS", "yr1_M": "9.0", "type": "resign",
     "signed_date": "2026-07"},
]


def test_the_raise_is_computed_from_the_two_salaries():
    out = jan15_raises(
        [{"player": "Austin Reaves", "team": "LAL", "prior_M": "13.937574"},
         {"player": "Tari Eason", "team": "HOU", "prior_M": "5.675766"},
         {"player": "PJ Hall", "team": "DAL", "prior_M": "4.0"}],
        SIGNINGS)
    assert out["LAL"].get("Austin Reaves") == pytest.approx(195.9)
    assert out["HOU"].get("Tari Eason") == pytest.approx(147.5)
    # a spelling the two files disagree on still joins (NameIndex)
    assert out["DAL"].get("P.J. Hall") == pytest.approx(50.0)


def test_a_row_the_signings_cannot_price_yields_nothing():
    out = jan15_raises(
        [{"player": "Nobody Signed", "team": "LAL", "prior_M": "5.0"},
         {"player": "Moved Guy", "team": "NYK", "prior_M": "3.0"},   # wrong team
         {"player": "Austin Reaves", "team": "LAL", "prior_M": ""},
         {"player": "Tari Eason", "team": "HOU", "prior_M": "0"}],
        SIGNINGS)
    assert out == {}


# ── the Jan 15 rule, the real file ───────────────────────────────────────────

# Hoops Rumors' list as checked on 2026-12-06. Pinned on purpose: a row
# dropped from the file by accident would otherwise just quietly unlock a
# player a month early.
# Gary Trent Jr. (MIL) left it on 2026-12-27: his Jan 15 wait belonged to the
# contract Milwaukee terminated on 12-25, and he plays for Portland now on a
# December signing (data/special_trade_dates_2026_27.csv).
HOOPS_RUMORS_JAN15 = {
    ("Coby White", "CHA"), ("Spencer Jones", "DEN"), ("Jalen Duren", "DET"),
    ("Tari Eason", "HOU"), ("Jordan Miller", "LAC"), ("Austin Reaves", "LAL"),
    ("Jaylen Clark", "MIN"), ("Ayo Dosunmu", "MIN"),
    ("Landry Shamet", "NYK"), ("Collin Gillespie", "PHX"), ("Jordan Goodwin", "PHX"),
    ("Mark Williams", "PHX"),
}


def test_the_file_is_the_hoops_rumors_list():
    rows = _rows(f"data/{JAN15_RULE_CSV}")
    assert {(r["player"], r["team"]) for r in rows} == HOOPS_RUMORS_JAN15


def test_every_listed_player_has_a_dated_signing_and_a_raise_over_20_percent():
    """The rule needs a signing date (the engine skips a player without one)
    and a raise above 20% (at 20.0 or below the engine applies Dec 15). A
    failure here means the file and real_signings disagree; fix the data."""
    rules, signings = _rows(f"data/{JAN15_RULE_CSV}"), _rows("data/real_signings_2026.csv")
    raises = jan15_raises(rules, signings)
    for r in rules:
        rp = (raises.get(r["team"]) or NameIndex()).get(r["player"])
        assert rp is not None, f"{r['player']} ({r['team']}): no real_signings row to price"
        assert rp > 20.0, f"{r['player']}: computes a {rp}% raise, not over 20%"
        sig = [s for s in signings if s["team"] == r["team"]
               and NameIndex({s["player"]: 1}).get(r["player"])]
        assert sig and (sig[0].get("signed_date") or "").strip(), (
            f"{r['player']}: no signed_date, so the engine would never test him")


def _month_moves_the_day(row: dict, today: str):
    """For a real_signings row dated to the MONTH, the first day the engine
    lets him be traded if he signed on its 1st and on its last day, when those
    differ and the later is still ahead of `today`; else None. Asked of the
    engine's own rule (trade_rules._tradeable_from) with the signing as the
    page sends it (utils.trade_signing); a re-signing is asked both with and
    without a raise over 20%, since the Jan 15 file says which."""
    from trade_rules import CBAConfig, TradePlayer, _tradeable_from
    cfg = CBAConfig.load("2026-27")
    month = (row.get("signed_date") or "").strip()
    if len(month) != 7:
        return None
    first, via = utils.trade_signing(row)
    if first is None:
        return None
    y, m = int(month[:4]), int(month[5:])
    last = (dt.date(y + m // 12, m % 12 + 1, 1) - dt.timedelta(days=1)).isoformat()
    two_way = (row.get("type") or "").strip().lower() == "two-way"
    for raise_pct in ((None, 21.0) if via == "bird_resign" else (None,)):
        a, b = (_tradeable_from(TradePlayer(row["player"], 1.0, signed_date=d, signed_via=via,
                                            raise_pct=raise_pct, two_way=two_way), cfg)[0]
                for d in (first, last))
        if a != b and b.isoformat() > today:
            return a, b
    return None


def test_a_signing_month_never_moves_the_day_a_player_may_be_traded():
    """Review, 2026-12-11: Kevin Porter Jr. (signed 2026-11-25) and Gabe Vincent
    (2026-11-23) were stored as "2026-11". utils.trade_signing reads a month as
    its 1st, so the page let both be traded from 2027-02-01, though their real
    days fall after the 2027-02-11 deadline. A month is harmless only where
    every day of it gives the engine the same answer, or where the answers are
    all behind us. Today's date only lets this test pass MORE as time goes on:
    a month that matters today fails it at once, never later on its own."""
    today = today_et()
    late = {r["player"]: _month_moves_the_day(r, today)
            for r in _rows("data/real_signings_2026.csv")}
    late = {k: v for k, v in late.items() if v}
    assert not late, ("give these signings their exact day (signed_date YYYY-MM-DD); "
                      f"read as the month's 1st, they move the day they may be traded: {late}")


@pytest.mark.parametrize("row, moves", [
    # the two rows the review found, as they were: the 1st gives Feb 1, the 30th Feb 28
    ({"player": "Kevin Porter Jr.", "type": "new", "signed_date": "2026-11"},
     (dt.date(2027, 2, 1), dt.date(2027, 2, 28))),
    # a July free agent waits for Dec 15 whatever day he signed
    ({"player": "July Signing", "type": "ufa", "signed_date": "2026-07"}, None),
    # a July re-signing with a big raise waits for Jan 15 whatever the day
    ({"player": "July Bird", "type": "resign", "signed_date": "2026-07"}, None),
    # a two-way's 30 days move with the day, but every answer is long past
    ({"player": "July Two-Way", "type": "two-way", "signed_date": "2026-07"}, None),
    # an extension puts no wait on him; an exact day is never in doubt
    ({"player": "Extended", "type": "extension", "signed_date": "2026-11"}, None),
    ({"player": "Exact", "type": "new", "signed_date": "2026-11-25"}, None),
])
def test_the_month_check_on_planted_rows(row, moves):
    assert _month_moves_the_day(row, "2026-12-11") == moves


# ── the real payloads ────────────────────────────────────────────────────────

def _lift_payload(page: str, stubs: dict, root: Path | None = None):
    """The page's REAL _payload(), lifted from its source with the page's own
    imports and _ROOT; the cache decorator is dropped so each call builds.
    `root` points the payload at another tree (_planted_root)."""
    path = ROOT / "pages" / page
    tree = ast.parse(path.read_text(encoding="utf-8"))
    keep = []
    for n in tree.body:
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            keep.append(n)
        elif (isinstance(n, ast.Assign)
              and any(isinstance(t, ast.Name) and t.id == "_ROOT" for t in n.targets)):
            keep.append(n)
        elif isinstance(n, ast.FunctionDef) and n.name in ("_payload", "_read_csv"):
            n.decorator_list = []
            keep.append(n)
    names = {getattr(n, "name", None) for n in keep}
    assert "_payload" in names, f"pages/{page} no longer defines _payload"
    # Never run a builder from here: build_raw and friends refresh caches over
    # the network and rewrite committed files. If the payload grows a builder
    # call, this test has to stop running it rather than quietly do so.
    fn = next(n for n in keep if getattr(n, "name", None) == "_payload")
    builders = sorted({getattr(c.func, "id", None) or getattr(c.func, "attr", "")
                       for c in ast.walk(fn) if isinstance(c, ast.Call)}
                      | {a.name for i in ast.walk(fn) if isinstance(i, ast.ImportFrom)
                         for a in i.names})
    builders = [b for b in builders if b and b.startswith("build_")]
    assert not builders, (f"pages/{page}: _payload now calls {builders}; do not run "
                          "it from a test (see the /Rosters note below)")
    ns: dict = {"__file__": str(path), "__name__": f"lifted_{page}"}
    exec(compile(ast.Module(keep, []), str(path), "exec"), ns)
    ns.update(stubs)            # globals resolve at call time
    if root is not None:
        ns["_ROOT"] = root
    return ns["_payload"]


# The Trade Machine payload's network-backed helpers. Nothing under test reads
# what they return, and each one, given a stale cache, refreshes over the
# network and can rewrite a tracked file: position_override_index reaches
# fetch_injuries, which scrapes ESPN on a background thread and saves over
# cache/injuries_v1.pkl (review, 2026-12-07). The tripwire in tm() proves the
# list is complete. Its _payload calls no builder (unlike /Rosters', below).
_STUBS = {"fetch_dlebron": lambda season: {}, "_headshot_id_map": lambda: {},
          "position_override_index": lambda: NameIndex()}

# Planted into the scratch copy. Upkeep deletes a lapsed exception's row (the
# 2026-08-20 round removed Niang's and Highsmith's), so the expiry control is
# a pair of ATL rows on either side of the 2026-12-20 build. And from Jan 15
# any listed player may be traded or waived, so every player a test names is
# put on the team it names.
PLANTED_TPES = [("Planted Lapsed", "2026-12-19"), ("Planted Last Day", "2026-12-20")]
# the special trade dates' players too: from his own day each may be traded
SPECIAL_ROWS = _rows(f"data/{SPECIAL_TRADE_DATES_CSV}")
ON_TEAM = (sorted(HOOPS_RUMORS_JAN15) + [("Draymond Green", "WAS"), ("Quinten Post", "MEM")]
           + sorted({(r["player"], r["team"]) for r in SPECIAL_ROWS}))


def _planted_root(tmp: Path) -> Path:
    """A tree the payload can read as _ROOT: every entry of the real cache/,
    data/ and templates/ linked in, with two files replaced by planted copies."""
    for sub in ("cache", "data", "templates"):
        (tmp / sub).mkdir()
        for e in (ROOT / sub).iterdir():
            (tmp / sub / e.name).symlink_to(e)
    # trade exceptions: the real file plus the two planted ATL rows
    name = "trade_exceptions_2026_27.csv"
    src = (ROOT / "data" / name).read_text(encoding="utf-8")
    head = next(ln for ln in src.splitlines() if ln.strip() and not ln.lstrip().startswith("#"))
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=next(csv.reader([head])), lineterminator="\n")
    for player, exp in PLANTED_TPES:
        w.writerow({"team": "ATL", "amount_M": "1.0", "player": player,
                    "created": "2025-12-20", "expires": exp})
    (tmp / "data" / name).unlink()
    (tmp / "data" / name).write_text(src.rstrip("\n") + "\n" + buf.getvalue(), encoding="utf-8")
    # team pages: the real file, every named player on his named team
    pages = json.loads((ROOT / "cache" / "team_pages.json").read_text())
    teams = pages["teams"]
    for player, abbr in ON_TEAM:
        home = [(t, p) for t in teams.values() for p in t["players"]
                if NameIndex({p["n"]: 1}).get(player)]
        if any(t is teams[abbr] for t, _ in home):
            continue
        for t, p in home:
            t["players"].remove(p)
        teams[abbr]["players"].append(
            dict(home[0][1]) if home else
            dict(teams[abbr]["players"][0], n=player, salary=10.0, real=True, two_way=False))
    (tmp / "cache" / "team_pages.json").unlink()
    (tmp / "cache" / "team_pages.json").write_text(json.dumps(pages), encoding="utf-8")
    return tmp


def _mtimes() -> dict:
    return {str(f): f.stat().st_mtime_ns for sub in ("cache", "data")
            for f in (ROOT / sub).rglob("*") if f.is_file()}


def _tripwired(build, dates) -> dict:
    """{date: payload} built behind a tripwire: network calls and background
    refreshes are blocked and RECORDED, and every disk cache reads as stale, so
    a network-backed reader anywhere in the payload is reached every run rather
    than only when its file happens to be old. The records ride along under
    "_tripwire", with any file under cache/ or data/ the build wrote."""
    import threading

    import requests
    net, bg = [], []

    def no_net(self, method, url, *a, **k):
        # A refresh an EARLIER test left running on its own thread is not this
        # build's call: utils._refresh_in_background names its threads
        # bg-refresh-<file>, and the build cannot start one here (stubbed
        # below). With cache/contract_end_years_v2.pkl a day old, such a
        # thread's BBRef request landed in this window about one suite run in
        # eight (2026-12-16). It is still blocked, only not counted.
        if not threading.current_thread().name.startswith("bg-refresh-"):
            net.append(url)
        raise requests.ConnectionError(f"blocked in a test: {url}")

    import time
    before = _mtimes()
    start = time.time_ns() - 2_000_000_000
    with pytest.MonkeyPatch.context() as m:
        m.setattr(requests.sessions.Session, "request", no_net)
        m.setattr(utils, "_refresh_in_background", lambda key, work: bg.append(key))
        m.setattr(utils, "_dc_fresh", lambda *a, **k: False)
        out = {d: json.loads(build(d)) for d in dates}
    after = _mtimes()
    # A file the build wrote carries an mtime from during the build. Twice on
    # 2026-12-11, under load, a file written minutes BEFORE the run (by the
    # nightly, then by the vector exporter) was reported with its mtime
    # unchanged to the nanosecond: the directory walk missed it on the way in,
    # most likely while iCloud was syncing it. Such a listing gap is not a write.
    out["_tripwire"] = {"net": net, "bg": bg,
                        "wrote": sorted(f for f in after if after[f] != before.get(f)
                                        and after[f] >= start)}
    return out


def test_the_tripwire_counts_the_builds_calls_and_not_a_left_over_refresh():
    """The tripwire's own control: a request the build makes is blocked and
    recorded; one from a bg-refresh thread an earlier test left running is
    blocked but not counted (the one-run-in-eight failure of 2026-12-16)."""
    import threading

    import requests

    def build(_day):
        def left_over():
            try:
                requests.get("https://example.invalid/left-over")
            except requests.ConnectionError:
                pass
        th = threading.Thread(target=left_over, name="bg-refresh-planted.pkl")
        th.start()
        th.join()
        try:
            requests.get("https://example.invalid/own")
        except requests.ConnectionError:
            pass
        return "{}"
    assert _tripwired(build, ["2026-12-20"])["_tripwire"]["net"] == ["https://example.invalid/own"]


@pytest.fixture(scope="module")
def tm(tmp_path_factory):
    """Both payloads, built on the planted tree, behind the tripwire."""
    root = _planted_root(tmp_path_factory.mktemp("tmroot"))
    return _tripwired(_lift_payload("Trade_Machine.py", _STUBS, root),
                      ("2026-09-16", "2026-12-20"))


def test_building_the_payload_touches_nothing_outside(tm):
    """No network, no background refresh, no file written. A stub missing from
    _STUBS shows up here first (drop position_override_index from it and this
    records fetch_injuries' refresh)."""
    assert tm["_tripwire"] == {"net": [], "bg": [], "wrote": []}


def test_the_payload_date_is_the_argument(tm):
    """The bug: a global read inside a cached function. Two dates in, two
    dates out, from the same function."""
    assert tm["2026-09-16"]["today"] == "2026-09-16"
    assert tm["2026-12-20"]["today"] == "2026-12-20"


def test_an_expired_exception_leaves_the_trade_machine(tm):
    def atl(day):
        return {x["player"] for x in tm[day]["teams"]["ATL"].get("tpes", [])}
    assert "Planted Last Day" in atl("2026-12-20"), "usable through its expiry date"
    assert "Planted Lapsed" not in atl("2026-12-20")
    assert {"Planted Lapsed", "Planted Last Day"} <= atl("2026-09-16")
    assert "Kobe Bufkin" not in atl("2026-12-20")    # the real one: lapsed 2026-09-16


def test_the_jan15_players_reach_the_page_as_bird_resignings_with_a_raise(tm):
    teams = tm["2026-12-20"]["teams"]
    for name, team in HOOPS_RUMORS_JAN15:
        p = next((x for x in teams[team]["players"]
                  if NameIndex({x["n"]: 1}).get(name)), None)
        assert p is not None, f"{name} is not on {team}'s trade card list"
        assert p.get("signed_via") == "bird_resign", (name, p.get("signed_via"))
        assert p.get("raise_pct", 0) > 20.0, (name, p.get("raise_pct"))
        assert p.get("signed_date"), name


def test_no_one_else_gets_a_raise(tm):
    """Only the list carries a raise. Draymond Green re-signed with Golden
    State (a Bird re-signing at +6.9%) and stays on Dec 15, now on Washington
    after the Anthony Davis trade (entered 2026-12-31, before it is official);
    Quinten Post took Memphis' offer as an RFA and is not a re-signing at all."""
    teams = tm["2026-12-20"]["teams"]
    raised = {(p["n"], abbr) for abbr, t in teams.items() for p in t["players"]
              if "raise_pct" in p}
    assert len(raised) == len(HOOPS_RUMORS_JAN15), sorted(raised)
    green = next((p for p in teams["WAS"]["players"] if p["n"] == "Draymond Green"), None)
    assert green and green["signed_via"] == "bird_resign" and "raise_pct" not in green
    post = next((p for p in teams["MEM"]["players"] if p["n"] == "Quinten Post"), None)
    assert post and post["signed_via"] == "standard" and "raise_pct" not in post


SPECIAL_VIA = {"extension": "extension", "signing": "standard"}


def test_the_special_dates_reach_their_cards(tm):
    """data/special_trade_dates_2026_27.csv (utils.special_trade_dates): every
    row reaches its player's card on its team with the day he signed and the
    engine's kind, over whatever real_signings says (an extension there gives
    no date at all). Saddiq Bey is the case Barrett sent (2026-12-21, "fix
    saddiq"); only listed players carry signed_via "extension"."""
    teams = tm["2026-12-20"]["teams"]
    for r in SPECIAL_ROWS:
        p = next((x for x in teams[r["team"]]["players"]
                  if NameIndex({x["n"]: 1}).get(r["player"])), None)
        assert p is not None, f"{r['player']} is not on {r['team']}'s trade card list"
        assert (p.get("signed_date"), p.get("signed_via")) == (
            r["signed"], SPECIAL_VIA[r["kind"]]), (r["player"], p.get("signed_date"),
                                                   p.get("signed_via"))
    bey = next(p for p in teams["NOP"]["players"] if p["n"] == "Saddiq Bey")
    assert (bey["signed_date"], bey["signed_via"]) == ("2026-09-17", "extension")
    ext = sorted(p["n"] for t in teams.values() for p in t["players"]
                 if p.get("signed_via") == "extension")
    assert len(ext) == sum(r["kind"] == "extension" for r in SPECIAL_ROWS), ext


def _with_signings(root: Path, rows: list) -> None:
    """The planted tree's real_signings: the real file plus `rows` at its end
    (the page reads it newest row first, so they are the ones it keeps)."""
    name = "real_signings_2026.csv"
    src = (ROOT / "data" / name).read_text(encoding="utf-8")
    head = next(ln for ln in src.splitlines() if ln.strip() and not ln.lstrip().startswith("#"))
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=next(csv.reader([head])), lineterminator="\n")
    for r in rows:
        w.writerow(dict({"years": "1", "total_M": "1.0", "yr1_M": "1.0",
                         "source": "planted", "note": "planted"}, **r))
    (root / "data" / name).unlink()
    (root / "data" / name).write_text(src.rstrip("\n") + "\n" + buf.getvalue(), encoding="utf-8")


def test_a_special_row_outranks_the_signings_row(tmp_path):
    """Review, 2026-12-21: on today's data no listed player has a signings row
    that disagrees (twelve have none; Porter Jr., Thomas and Vincent have the
    same day), so the join turned round, signings first, passed every other
    test. Planted disagreements: Bey typed `extension` to the month (the
    signings mapping gives no date, in a dict that is still truthy) and Porter
    Jr. to the month only (read as Nov 1). The special rows win both. Without
    the special file Porter Jr.'s planted row decides (Nov 1), which shows the
    planted rows reach the page; Bey's reads no date with or without his, so
    his half of the control only confirms the fallback."""
    root = _planted_root(tmp_path)
    _with_signings(root, [
        {"player": "Saddiq Bey", "team": "NOP", "type": "extension", "signed_date": "2026-09"},
        {"player": "Kevin Porter Jr.", "team": "ORL", "type": "new", "signed_date": "2026-11"}])

    def cards(build_root):
        out = _tripwired(_lift_payload("Trade_Machine.py", _STUBS, build_root), ["2026-12-20"])
        assert out["_tripwire"] == {"net": [], "bg": [], "wrote": []}
        teams = out["2026-12-20"]["teams"]
        return {name: next((p.get("signed_date"), p.get("signed_via"))
                           for p in teams[team]["players"] if NameIndex({p["n"]: 1}).get(name))
                for name, team in (("Saddiq Bey", "NOP"), ("Kevin Porter Jr.", "ORL"))}
    assert cards(root) == {"Saddiq Bey": ("2026-09-17", "extension"),
                           "Kevin Porter Jr.": ("2026-11-25", "standard")}
    (root / "data" / SPECIAL_TRADE_DATES_CSV).unlink()
    assert cards(root) == {"Saddiq Bey": (None, "standard"),
                           "Kevin Porter Jr.": ("2026-11-01", "standard")}


def test_a_missing_special_file_costs_the_rule_not_the_page(tmp_path):
    """Optional like the Jan 15 file: the page still builds, and no card
    carries an extension. Being tracked in git (tests/test_special_trade_dates)
    is what keeps it from going missing."""
    root = _planted_root(tmp_path)
    (root / "data" / SPECIAL_TRADE_DATES_CSV).unlink()
    out = _tripwired(_lift_payload("Trade_Machine.py", _STUBS, root), ["2026-12-20"])
    assert out["_tripwire"] == {"net": [], "bg": [], "wrote": []}
    teams = out["2026-12-20"]["teams"]
    assert not [p["n"] for t in teams.values() for p in t["players"]
                if p.get("signed_via") == "extension"]
    bey = next(p for p in teams["NOP"]["players"] if p["n"] == "Saddiq Bey")
    assert bey["signed_via"] == "standard"


ACQUISITIONS_CSV = TRADE_ACQUISITIONS_CSV


def _acquisition_rows():
    with (ROOT / "data" / ACQUISITIONS_CSV).open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(x for x in fh if x.strip() and not x.lstrip().startswith("#")))


def test_a_trade_acquisition_reaches_its_card_with_the_date(tm):
    """The engine's two-month aggregation freeze reads acquired_date; every card
    sent null until 2026-12-11, so the rule never fired. Every non-room row of
    the file reaches its card, and no other card carries a date. Keyed by the
    roster's spelling (the card's `a` where it shows another), the spelling the
    file keeps, so Herb Jones and Herbert Jones are one player here as they
    are on the page (review, 2026-12-11: the two tests wanted opposite ones)."""
    teams = tm["2026-12-20"]["teams"]
    want = {(r["team"], r["player"]): r["acquired"] for r in _acquisition_rows()
            if r["via"] != "room"}
    got = {(abbr, p.get("a", p["n"])): p["acquired_date"] for abbr, t in teams.items()
           for p in t["players"] if "acquired_date" in p}
    assert got == want


def _real_cards(teams: dict, abbr: str) -> list:
    """A team's salaried standard contracts in the planted tree's team pages."""
    return [p for p in teams[abbr]["players"]
            if p.get("real", True) and p.get("salary") is not None and not p.get("two_way")]


def test_the_page_reads_the_file_as_the_engine_needs_it(tmp_path):
    """Planted rows, so this does not hang on who is on which team today. A
    `room` row gives no date (absorbed into cap space, spec 1.11); of two rows
    for one player and team the LAST counts, room or not (NameIndex keeps the
    first value, and the page reads newest first); a date that is not ISO is
    dropped, because the browser compares dates as text; a row may spell a
    name either way. A missing file costs the rule, not the page."""
    root = _planted_root(tmp_path)
    teams = json.loads((root / "cache" / "team_pages.json").read_text())["teams"]
    a, b, c, d = (p["n"] for p in _real_cards(teams, "NOP")[:4])
    vteam, vroster = next((abbr, p["n"]) for abbr in sorted(teams) for p in _real_cards(teams, abbr)
                          if abbr != "NOP" and display_name(p["n"]) != p["n"])
    rows = [(a, "NOP", "2026-12-11", "room"),
            (b, "NOP", "2026-12-03", "exception"), (b, "NOP", "2026-12-11", "room"),
            (c, "NOP", "2026-12-03", "exception"), (c, "NOP", "2026-12-11", "exception"),
            (d, "NOP", "2026/12/11", "exception"),
            (display_name(vroster), vteam, "2026-12-08", "exception")]
    head = "player,team,acquired,from,via,source\n"
    body = "".join(f'"{n}",{t},{w},BKN,{v},planted\n' for n, t, w, v in rows)
    path = root / "data" / ACQUISITIONS_CSV
    path.unlink()
    path.write_text("# planted\n" + head + body, encoding="utf-8")
    out = _tripwired(_lift_payload("Trade_Machine.py", _STUBS, root), ["2026-12-20"])
    assert out["_tripwire"] == {"net": [], "bg": [], "wrote": []}
    got = {(abbr, p.get("a", p["n"])): p["acquired_date"]
           for abbr, t in out["2026-12-20"]["teams"].items()
           for p in t["players"] if "acquired_date" in p}
    assert got == {("NOP", c): "2026-12-11", (vteam, vroster): "2026-12-08"}
    path.unlink()
    out = _tripwired(_lift_payload("Trade_Machine.py", _STUBS, root), ["2026-12-20"])
    assert out["_tripwire"] == {"net": [], "bg": [], "wrote": []}
    assert not [x["n"] for t in out["2026-12-20"]["teams"].values()
                for x in t["players"] if "acquired_date" in x]


def test_the_acquisitions_file_is_tracked_so_it_ships_with_the_code():
    name = f"data/{ACQUISITIONS_CSV}"
    tracked = subprocess.run(["git", "ls-files", "--", name], cwd=ROOT,
                             capture_output=True, text=True).stdout.strip()
    assert tracked == name, f"{name} is not tracked in git; commit it with the code"


def test_the_jan15_file_is_tracked_so_it_ships_with_the_code():
    """The payload opens it on every build, and the file existing HERE proves
    nothing: the working tree is exactly where it does exist. Untracked, a
    commit of the code alone (the nightly stages utils.py and the pages whole)
    ships a Trade Machine without the rule. Reads the index, as
    test_option_status_season's rookie-scale check does."""
    name = f"data/{JAN15_RULE_CSV}"
    tracked = subprocess.run(["git", "ls-files", "--", name], cwd=ROOT,
                             capture_output=True, text=True).stdout.strip()
    assert tracked == name, f"{name} is not tracked in git; commit it with the code"


def test_a_missing_jan15_file_costs_the_rule_not_the_page(tmp_path):
    """Optional the way the hard-cap and exception files are: the page still
    builds and no one carries a raise. Being tracked in git (above) is what
    keeps it from going missing."""
    root = _planted_root(tmp_path)
    (root / "data" / JAN15_RULE_CSV).unlink()
    out = _tripwired(_lift_payload("Trade_Machine.py", _STUBS, root), ["2026-12-20"])
    assert out["_tripwire"] == {"net": [], "bg": [], "wrote": []}
    teams = out["2026-12-20"]["teams"]
    assert not [p["n"] for t in teams.values() for p in t["players"] if "raise_pct" in p]
    reaves = next(p for p in teams["LAL"]["players"] if p["n"] == "Austin Reaves")
    assert reaves["signed_via"] == "bird_resign"     # his own row: a re-signing


def test_the_payload_carries_the_divisions_for_the_grid(tm):
    assert tm["2026-12-20"]["divs"] == utils.NBA_DIVISIONS
    flat = [ab for divs in utils.NBA_DIVISIONS.values() for abbrs in divs.values()
            for ab in abbrs]
    assert sorted(flat) == sorted(tm["2026-12-20"]["teams"])


@pytest.mark.parametrize("page", ["Trade_Machine.py", "Rosters.py"])
def test_the_cached_payload_reads_its_date_from_its_argument_only(page):
    """The clock fix, held by the code's SHAPE. /Rosters' _payload cannot be
    run here: it calls build_raw and build_ranked_projected, the nightly's
    builders, and running them refreshes caches over the network (the first
    draft of this file did, and rewrote the committed raw parquet). So, for
    both pages: the cached function takes `today`, never reads the _TODAY
    global (the frozen read that was the bug), filters trade exceptions by
    `today`, and every caller passes the per-request Eastern date."""
    tree = ast.parse((ROOT / "pages" / page).read_text(encoding="utf-8"))
    fn = next(n for n in tree.body
              if isinstance(n, ast.FunctionDef) and n.name == "_payload")
    assert [a.arg for a in fn.args.args] == ["today"]
    inside = list(ast.walk(fn))
    assert not [n for n in inside if isinstance(n, ast.Name) and n.id == "_TODAY"], (
        f"pages/{page}: _payload reads the _TODAY global again; inside a cached "
        "function that freezes the date for the life of the server process")
    live = [n for n in inside if isinstance(n, ast.Call)
            and getattr(n.func, "id", None) == "trade_exception_live"]
    assert live and all(isinstance(c.args[1], ast.Name) and c.args[1].id == "today"
                        for c in live), f"pages/{page}: exceptions not expired by `today`"
    # ...and each call DROPS a lapsed row. /Rosters' loop is held by shape
    # alone, and an inverted test (keep only the lapsed ones) passed the checks
    # above (review, 2026-12-07).
    drops = [n for n in inside if isinstance(n, ast.If)
             and isinstance(n.test, ast.UnaryOp) and isinstance(n.test.op, ast.Not)
             and isinstance(n.test.operand, ast.Call)
             and getattr(n.test.operand.func, "id", None) == "trade_exception_live"
             and len(n.body) == 1 and isinstance(n.body[0], ast.Continue) and not n.orelse]
    assert len(drops) == len(live), (
        f"pages/{page}: write the filter as `if not trade_exception_live(..., today): "
        "continue`, the shape this test can read")
    callers = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
               and getattr(n.func, "id", None) == "_payload"]
    assert callers and all(len(c.args) == 1 and getattr(c.args[0], "id", None) == "_TODAY"
                           for c in callers), f"pages/{page}: a _payload call without _TODAY"
    assigns = [n for n in tree.body if isinstance(n, ast.Assign)
               and any(getattr(t, "id", None) == "_TODAY" for t in n.targets)]
    assert len(assigns) == 1 and ast.unparse(assigns[0].value) == "today_et()"


# ── the client: the template's own buildTrade() and engine ───────────────────

def _lift(src: str, start: str, end: str) -> str:
    i = src.find(start)
    j = src.find(end, i) if i >= 0 else -1
    if i < 0 or j < 0:
        pytest.fail(f"could not find {start!r} .. {end!r} in "
                    "templates/trade_machine.html; if the code moved, repoint "
                    "this test, never skip it")
    return src[i:j + len(end)]


CFG_JSON = {k: v for k, v in json.loads(
    (ROOT / "data" / "cba_config_2026_27.json").read_text()).items()
    if not k.startswith("_")}


def _team(abbr, players):
    return {"name": abbr, "committed": 150.0, "size": 14, "std_size": 14,
            "two_way_size": 0, "covered": [], "covered_count": {},
            "hard_cap": None, "apron_salary": None, "tpes": [], "picks": [],
            "players": players}


def _verdicts(scenarios: dict, tmp_path) -> dict:
    """{scenario: [violation text, ...]} from the template's own code."""
    src = TEMPLATE.read_text(encoding="utf-8")
    engine = _lift(src, "function matchingLimit(out){",
                   "return {legal:V.length===0,violations:V,notes:N,impact};\n}")
    build = _lift(src, "function buildTrade(){",
                  "return {trade_date:DATA.today,teams:picked().map(a=>tt[a])};\n}")
    committed = _lift(src, "function committedOf(T){", "}")
    state = _lift(src, "const state={teams:", "};")
    picked = _lift(src, "const picked=()=>", ";")
    out = {}
    for name, (today, reaves) in scenarios.items():
        data = {"cfg": CFG_JSON, "today": today, "fas": {}, "teams": {
            "LAL": _team("LAL", [reaves]),
            "BKN": _team("BKN", [{"n": "Filler", "salary": 30.0, "two_way": False}])}}
        js = ("const DATA = " + json.dumps(data) + ";\nconst CFG = DATA.cfg;\n"
              + engine + "\n" + committed + "\n" + state + "\n" + picked + "\n"
              + build + "\n"
              + 'state.teams=["LAL","BKN"];\n'
              + 'state.moves={"P|LAL|' + reaves["n"] + '":{to:"BKN"},'
              + '"P|BKN|Filler":{to:"LAL"}};\n'
              + "const t=buildTrade();\n"
              + "JSON.stringify({sent:t.teams[0].out_players[0].raise_pct,"
              + "v:validateTrade(t).violations.filter(x=>x.code==='RECENTLY_SIGNED')"
              + ".map(x=>x.message)});\n")
        fp = tmp_path / f"{name}.js"
        fp.write_text(js, encoding="utf-8")
        r = subprocess.run(["osascript", "-l", "JavaScript", str(fp)],
                           capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, f"JavaScriptCore failed:\n{r.stderr[-1500:]}"
        out[name] = json.loads(r.stdout.strip())
    return out


REAVES = {"n": "Austin Reaves", "salary": 41.24, "two_way": False,
          "signed_date": "2026-07-01", "signed_via": "bird_resign", "raise_pct": 195.9}


UNTIL_JAN15 = "Austin Reaves signed recently and cannot be traded until 2027-01-15."
UNTIL_DEC15 = "Austin Reaves signed recently and cannot be traded until 2026-12-15."


def test_build_trade_sends_the_raise_and_the_engine_holds_him_to_jan_15(tmp_path):
    no_raise = {k: v for k, v in REAVES.items() if k != "raise_pct"}
    got = _verdicts({
        "dec20": ("2026-12-20", REAVES),
        "jan14": ("2027-01-14", REAVES),
        "jan15": ("2027-01-15", REAVES),
        # positive control: the same player with no raise is free from Dec 15
        "dec20_no_raise": ("2026-12-20", no_raise),
        "dec14_no_raise": ("2026-12-14", no_raise),
        # the line is strictly MORE than 20% (trade_rules S9.10)
        "dec20_raise_20": ("2026-12-20", dict(REAVES, raise_pct=20.0)),
        "dec20_raise_20_1": ("2026-12-20", dict(REAVES, raise_pct=20.1)),
    }, tmp_path)
    assert got["dec20"]["sent"] == pytest.approx(195.9)
    assert got["dec20"]["v"] == [UNTIL_JAN15]
    assert got["jan14"]["v"] == [UNTIL_JAN15]
    assert got["jan15"]["v"] == []
    assert got["dec20_no_raise"]["sent"] is None
    assert got["dec20_no_raise"]["v"] == []
    assert got["dec14_no_raise"]["v"] == [UNTIL_DEC15]
    assert got["dec20_raise_20"]["v"] == []
    assert got["dec20_raise_20_1"]["v"] == [UNTIL_JAN15]


MPJ_WAIT = ("Michael Porter Jr. was acquired on 2026-12-11 and cannot be combined "
            "with other salaries until 2027-02-10.")


def test_build_trade_sends_the_acquisition_date_and_the_engine_freezes_him(tmp_path):
    """The page path, end to end in JavaScriptCore: a card's acquired_date goes
    through the template's own buildTrade() into its validateTrade(). Porter
    (acquired 2026-12-11) and Jones for a $55.0M player combines Porter, who
    waits until Feb 10. The same cards without the date, which is what every
    card sent before 2026-12-11, wait for nothing: the rule that never fired."""
    src = TEMPLATE.read_text(encoding="utf-8")
    engine = _lift(src, "function matchingLimit(out){",
                   "return {legal:V.length===0,violations:V,notes:N,impact};\n}")
    build = _lift(src, "function buildTrade(){",
                  "return {trade_date:DATA.today,teams:picked().map(a=>tt[a])};\n}")
    committed = _lift(src, "function committedOf(T){", "}")
    state = _lift(src, "const state={teams:", "};")
    picked = _lift(src, "const picked=()=>", ";")
    out = {}
    for label, extra in (("dated", {"acquired_date": "2026-12-11"}), ("undated", {})):
        nop = _team("NOP", [dict({"n": "Michael Porter Jr.", "salary": 40.81, "two_way": False}, **extra),
                            {"n": "Herbert Jones", "salary": 14.9, "two_way": False}])
        lal = _team("LAL", [{"n": "Big Salary", "salary": 55.0, "two_way": False}])
        nop["committed"], lal["committed"] = 195.119, 205.0
        data = {"cfg": CFG_JSON, "today": "2026-12-20", "fas": {}, "teams": {"NOP": nop, "LAL": lal}}
        js = ("const DATA = " + json.dumps(data) + ";\nconst CFG = DATA.cfg;\n"
              + engine + "\n" + committed + "\n" + state + "\n" + picked + "\n" + build + "\n"
              + 'state.teams=["NOP","LAL"];\n'
              + 'state.moves={"P|NOP|Michael Porter Jr.":{to:"LAL"},"P|NOP|Herbert Jones":{to:"LAL"},'
              + '"P|LAL|Big Salary":{to:"NOP"}};\n'
              + "const t=buildTrade();\n"
              + "JSON.stringify({sent:Object.fromEntries(t.teams.find(x=>x.abbr==='NOP')"
              + ".out_players.map(p=>[p.name,p.acquired_date])),"
              + "v:validateTrade(t).violations.filter(x=>x.code==='AGGREGATION_WAIT')"
              + ".map(x=>x.message)});\n")
        fp = tmp_path / f"acq_{label}.js"
        fp.write_text(js, encoding="utf-8")
        r = subprocess.run(["osascript", "-l", "JavaScript", str(fp)],
                           capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, f"JavaScriptCore failed:\n{r.stderr[-1500:]}"
        out[label] = json.loads(r.stdout.strip())
    assert out["dated"] == {"sent": {"Michael Porter Jr.": "2026-12-11", "Herbert Jones": None},
                            "v": [MPJ_WAIT]}
    assert out["undated"] == {"sent": {"Michael Porter Jr.": None, "Herbert Jones": None}, "v": []}


@pytest.mark.parametrize("raise_pct, message", [
    (195.9, UNTIL_JAN15), (20.1, UNTIL_JAN15), (20.0, None), (None, None)])
def test_the_python_engine_draws_the_same_line(raise_pct, message):
    """trade_rules.py is the reference the page's engine was ported from; the
    parity vectors compare codes only and hold no Jan 15 case, so the boundary
    and the sentence are pinned here for both engines."""
    from trade_rules import CBAConfig, Trade, TradePlayer, TradeTeam, validate
    a = TradeTeam(abbr="LAL", payroll=150.0, roster_size=14)
    b = TradeTeam(abbr="BKN", payroll=150.0, roster_size=14)
    pa = [TradePlayer("Austin Reaves", 41.24, signed_date="2026-07-01",
                      signed_via="bird_resign", raise_pct=raise_pct)]
    pb = [TradePlayer("Filler", 41.0)]
    a.out_players, b.in_players = pa, pa
    b.out_players, a.in_players = pb, pb
    r = validate(Trade(teams=[a, b], trade_date="2026-12-20"), CBAConfig.load("2026-27"))
    got = [v.message for v in r.violations if v.code == "RECENTLY_SIGNED"]
    assert got == ([message] if message else [])


BEY_WAITS = ("Saddiq Bey signed an extension on 2026-09-17 and cannot be traded "
             "until 2027-03-17.")


def test_build_trade_sends_the_extension_and_the_engine_holds_him(tmp_path):
    """The trade Barrett sent (2026-12-21, "fix saddiq"), end to end in
    JavaScriptCore: Bey's card goes through the template's own buildTrade()
    into its validateTrade(). With the card as the page now builds it he waits
    until 2027-03-17; the card as it was built before, with no date, waits for
    nothing, which is what read "Trade works"."""
    src = TEMPLATE.read_text(encoding="utf-8")
    engine = _lift(src, "function matchingLimit(out){",
                   "return {legal:V.length===0,violations:V,notes:N,impact};\n}")
    build = _lift(src, "function buildTrade(){",
                  "return {trade_date:DATA.today,teams:picked().map(a=>tt[a])};\n}")
    committed = _lift(src, "function committedOf(T){", "}")
    state = _lift(src, "const state={teams:", "};")
    picked = _lift(src, "const picked=()=>", ";")
    out = {}
    card = {"n": "Saddiq Bey", "salary": 6.56, "two_way": False}
    cases = {"dec21": ("2026-12-21", dict(card, signed_date="2026-09-17", signed_via="extension")),
             "mar16": ("2027-03-16", dict(card, signed_date="2026-09-17", signed_via="extension")),
             "mar17": ("2027-03-17", dict(card, signed_date="2026-09-17", signed_via="extension")),
             "before": ("2026-12-21", card)}
    for label, (today, bey) in cases.items():
        nop = _team("NOP", [bey])
        lal = _team("LAL", [{"n": "Sandro Mamukelashvili", "salary": 13.0, "two_way": False}])
        data = {"cfg": CFG_JSON, "today": today, "fas": {}, "teams": {"NOP": nop, "LAL": lal}}
        js = ("const DATA = " + json.dumps(data) + ";\nconst CFG = DATA.cfg;\n"
              + engine + "\n" + committed + "\n" + state + "\n" + picked + "\n" + build + "\n"
              + 'state.teams=["NOP","LAL"];\n'
              + 'state.moves={"P|NOP|Saddiq Bey":{to:"LAL"},"P|LAL|Sandro Mamukelashvili":{to:"NOP"}};\n'
              + "const t=buildTrade(), p=t.teams[0].out_players[0];\n"
              + "JSON.stringify({sent:[p.signed_date,p.signed_via],"
              + "v:validateTrade(t).violations.filter(x=>x.code==='RECENTLY_SIGNED')"
              + ".map(x=>x.message)});\n")
        fp = tmp_path / f"bey_{label}.js"
        fp.write_text(js, encoding="utf-8")
        r = subprocess.run(["osascript", "-l", "JavaScript", str(fp)],
                           capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, f"JavaScriptCore failed:\n{r.stderr[-1500:]}"
        out[label] = json.loads(r.stdout.strip())
    assert out["dec21"] == {"sent": ["2026-09-17", "extension"], "v": [BEY_WAITS]}
    assert out["mar16"]["v"] == [BEY_WAITS]
    assert out["mar17"]["v"] == []
    assert out["before"] == {"sent": [None, "standard"], "v": []}


def test_the_cash_already_moved_this_season_reaches_the_page(tm):
    """data/trade_cash_2026_27.csv reaches every team on the page (2026-12-15:
    until then buildTrade started every team at $0 sent and nothing knew what
    a team had received). Cleveland has sent $7.35M, New Orleans received
    $3.2M from Phoenix, and a team with nothing listed reads $0 both ways."""
    teams = tm["2026-12-20"]["teams"]
    assert len(teams) == 30
    assert (teams["CLE"]["cash_sent"], teams["CLE"]["cash_received"]) == (7.35, 0.0)
    assert (teams["NOP"]["cash_sent"], teams["NOP"]["cash_received"]) == (0.0, 3.2)
    assert (teams["BKN"]["cash_sent"], teams["BKN"]["cash_received"]) == (0.0, 0.0)
    assert round(sum(t["cash_sent"] for t in teams.values()), 6) == 18.91
    assert round(sum(t["cash_received"] for t in teams.values()), 6) == 18.91


# ── 2026-12-24: a player no trade may send (spec 7.9) ──────────────────────
# Barrett: "fix all of those". The NBA's 2026-12-19 ruling bars Milwaukee from
# trading Gary Trent Jr.'s amended contract; he is on the Jan 15 list too, and
# the page let him go from that day. The file's own checks and the Python
# engine are in tests/test_untradeable.py.
TRENT_CITE = "NBA ruling, Dec 19, 2026 (salary-cap circumvention)"
TRENT_REFUSED = "Gary Trent Jr. cannot be traded this season."
TRENT_JAN15 = "Gary Trent Jr. signed recently and cannot be traded until 2027-01-15."


def test_a_player_no_trade_may_send_carries_the_ruling_to_his_card(tm):
    """Every row of data/untradeable_2026_27.csv reaches its card on its team
    with the cite the refusal prints, and no other card carries one. Since
    2026-12-27 Trent's card is on Portland: a December signing that waits until
    2027-03-25, past the deadline, refused through his POR row (8(c), which
    neither engine models)."""
    rows = _rows(f"data/{utils.UNTRADEABLE_CSV}")
    teams = tm["2026-12-20"]["teams"]
    for r in rows:
        p = next((x for x in teams[r["team"]]["players"]
                  if NameIndex({x["n"]: 1}).get(r["player"])), None)
        assert p is not None, f"{r['player']} is not on {r['team']}'s trade card list"
        assert p.get("untradeable") == r["cite"], (r["player"], p.get("untradeable"))
    carried = sorted((p["n"], abbr) for abbr, t in teams.items() for p in t["players"]
                     if "untradeable" in p)
    assert len(carried) == len(rows), carried
    assert not [p for p in teams["MIL"]["players"] if p["n"] == "Gary Trent Jr."]
    trent = next(p for p in teams["POR"]["players"] if p["n"] == "Gary Trent Jr.")
    assert trent["untradeable"].endswith("(CBA Art. VII 8(c), 8(d))"), trent.get("untradeable")
    assert "raise_pct" not in trent
    assert (trent["signed_date"], trent["signed_via"]) == ("2026-12-25", "standard")


def test_a_planted_ruling_reaches_its_card_and_no_other(tmp_path):
    """The page's half of the rule on a planted file that REPLACES the real one,
    so a new real row cannot break it (review, 2026-12-27): a row reaches its
    player's card on its team with its cite; the same player named for another
    team (DEN) and a player on no card add nothing; and a ruling planted on a
    Jan 15 player (Reaves) sits on his card beside his raise, both facts sent,
    the engine left to decide which one is told (the shape of the 12-24 bug)."""
    root = _planted_root(tmp_path)
    f = root / "data" / utils.UNTRADEABLE_CSV
    f.unlink()
    f.write_text("player,team,cite,source\n"
                 "Gary Trent Jr.,POR,A planted ruling,https://example.test/\n"
                 "Gary Trent Jr.,DEN,Wrong team,https://example.test/\n"
                 "Austin Reaves,LAL,Planted beside a raise,https://example.test/\n"
                 "Nobody Here,MIL,Acts on no card,https://example.test/\n", encoding="utf-8")
    out = _tripwired(_lift_payload("Trade_Machine.py", _STUBS, root), ["2026-12-20"])
    assert out["_tripwire"] == {"net": [], "bg": [], "wrote": []}
    teams = out["2026-12-20"]["teams"]
    carried = sorted((p["n"], abbr, p["untradeable"]) for abbr, t in teams.items()
                     for p in t["players"] if "untradeable" in p)
    assert carried == [("Austin Reaves", "LAL", "Planted beside a raise"),
                       ("Gary Trent Jr.", "POR", "A planted ruling")], carried
    reaves = next(p for p in teams["LAL"]["players"] if p["n"] == "Austin Reaves")
    assert reaves["signed_via"] == "bird_resign" and reaves["raise_pct"] > 20.0, reaves


def test_a_missing_untradeable_file_costs_the_rule_not_the_page(tmp_path):
    """Optional like the other season files: the page still builds and no card
    carries a ruling. Being tracked in git (tests/test_untradeable.py) is what
    keeps it from going missing."""
    root = _planted_root(tmp_path)
    (root / "data" / utils.UNTRADEABLE_CSV).unlink()
    out = _tripwired(_lift_payload("Trade_Machine.py", _STUBS, root), ["2026-12-20"])
    assert out["_tripwire"] == {"net": [], "bg": [], "wrote": []}
    teams = out["2026-12-20"]["teams"]
    assert not [p["n"] for t in teams.values() for p in t["players"] if "untradeable" in p]


def test_build_trade_sends_the_ruling_and_the_engine_refuses_him(tmp_path):
    """End to end in JavaScriptCore: Trent's card as the page builds it goes
    through the template's own buildTrade() into its validateTrade(). With the
    ruling he is refused on every day and his Jan 15 wait is not told beside
    it; without it (the card as it was) he waits for Jan 15 and then goes."""
    src = TEMPLATE.read_text(encoding="utf-8")
    engine = _lift(src, "function matchingLimit(out){",
                   "return {legal:V.length===0,violations:V,notes:N,impact};\n}")
    build = _lift(src, "function buildTrade(){",
                  "return {trade_date:DATA.today,teams:picked().map(a=>tt[a])};\n}")
    committed = _lift(src, "function committedOf(T){", "}")
    state = _lift(src, "const state={teams:", "};")
    picked = _lift(src, "const picked=()=>", ";")
    card = {"n": "Gary Trent Jr.", "salary": 15.2, "two_way": False,
            "signed_date": "2026-07-01", "signed_via": "bird_resign", "raise_pct": 31.4}
    cases = {"dec24": ("2026-12-24", dict(card, untradeable=TRENT_CITE)),
             "jan15": ("2027-01-15", dict(card, untradeable=TRENT_CITE)),
             "dec24_before": ("2026-12-24", card),
             "jan15_before": ("2027-01-15", card)}
    out = {}
    for label, (today, trent) in cases.items():
        mil = _team("MIL", [trent])
        bkn = _team("BKN", [{"n": "Back", "salary": 15.0, "two_way": False}])
        data = {"cfg": CFG_JSON, "today": today, "fas": {}, "teams": {"MIL": mil, "BKN": bkn}}
        js = ("const DATA = " + json.dumps(data) + ";\nconst CFG = DATA.cfg;\n"
              + engine + "\n" + committed + "\n" + state + "\n" + picked + "\n" + build + "\n"
              + 'state.teams=["MIL","BKN"];\n'
              + 'state.moves={"P|MIL|Gary Trent Jr.":{to:"BKN"},"P|BKN|Back":{to:"MIL"}};\n'
              + "const t=buildTrade(), p=t.teams[0].out_players[0];\n"
              + "JSON.stringify({sent:p.untradeable,"
              + "v:validateTrade(t).violations.filter(x=>/Trent/.test(x.message))"
              + ".map(x=>[x.code,x.team,x.message,x.cite])});\n")
        fp = tmp_path / f"trent_{label}.js"
        fp.write_text(js, encoding="utf-8")
        r = subprocess.run(["osascript", "-l", "JavaScript", str(fp)],
                           capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, f"JavaScriptCore failed:\n{r.stderr[-1500:]}"
        out[label] = json.loads(r.stdout.strip())
    refused = [["UNTRADEABLE", "MIL", TRENT_REFUSED, TRENT_CITE]]
    assert out["dec24"] == {"sent": TRENT_CITE, "v": refused}
    assert out["jan15"] == {"sent": TRENT_CITE, "v": refused}
    assert out["dec24_before"]["sent"] == ""
    assert [m for _c, _t, m, _x in out["dec24_before"]["v"]] == [TRENT_JAN15]
    assert out["jan15_before"]["v"] == []
