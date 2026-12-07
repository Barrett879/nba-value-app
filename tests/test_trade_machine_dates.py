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
from utils import (JAN15_RULE_CSV, NameIndex, jan15_raises,  # noqa: E402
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
HOOPS_RUMORS_JAN15 = {
    ("Coby White", "CHA"), ("Spencer Jones", "DEN"), ("Jalen Duren", "DET"),
    ("Tari Eason", "HOU"), ("Jordan Miller", "LAC"), ("Austin Reaves", "LAL"),
    ("Gary Trent Jr.", "MIL"), ("Jaylen Clark", "MIN"), ("Ayo Dosunmu", "MIN"),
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
ON_TEAM = sorted(HOOPS_RUMORS_JAN15) + [("Draymond Green", "GSW"), ("Quinten Post", "MEM")]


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
    import requests
    net, bg = [], []

    def no_net(self, method, url, *a, **k):
        net.append(url)
        raise requests.ConnectionError(f"blocked in a test: {url}")

    before = _mtimes()
    with pytest.MonkeyPatch.context() as m:
        m.setattr(requests.sessions.Session, "request", no_net)
        m.setattr(utils, "_refresh_in_background", lambda key, work: bg.append(key))
        m.setattr(utils, "_dc_fresh", lambda *a, **k: False)
        out = {d: json.loads(build(d)) for d in dates}
    after = _mtimes()
    out["_tripwire"] = {"net": net, "bg": bg,
                        "wrote": sorted(f for f in after if after[f] != before.get(f))}
    return out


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
    State (a Bird re-signing at +6.9%) and stays on Dec 15; Quinten Post took
    Memphis' offer as an RFA and is not a re-signing at all."""
    teams = tm["2026-12-20"]["teams"]
    raised = {(p["n"], abbr) for abbr, t in teams.items() for p in t["players"]
              if "raise_pct" in p}
    assert len(raised) == len(HOOPS_RUMORS_JAN15), sorted(raised)
    green = next((p for p in teams["GSW"]["players"] if p["n"] == "Draymond Green"), None)
    assert green and green["signed_via"] == "bird_resign" and "raise_pct" not in green
    post = next((p for p in teams["MEM"]["players"] if p["n"] == "Quinten Post"), None)
    assert post and post["signed_via"] == "standard" and "raise_pct" not in post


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
