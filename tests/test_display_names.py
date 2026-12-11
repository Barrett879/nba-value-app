"""One accurate spelling for every player, on every page.

Barrett, 2026-12-10: "use accurate spelling for everything". Teams, the Trade
Machine and Redraft printed data/master_roster.csv's spelling (Spotrac's:
"Nikola Jokic", "C.J. McCollum", "Herb Jones") while Rankings, the homepage and
the player pages printed the board's ("Nikola Jokić", "CJ McCollum",
"Herbert Jones"): 39 players read two ways.

utils.display_name decides the spelling to SHOW: data/name_canon.csv (every
decision, recorded as data), then the current board's spelling through the
repo's name matcher, else the name as given. It is applied where a name is
emitted, after every join, so no lookup key changes.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import utils  # noqa: E402
from utils import NameIndex, display_name, face_img, normalize  # noqa: E402


# ── the rule ─────────────────────────────────────────────────────────────────

def test_display_name_rules(monkeypatch):
    board = NameIndex()
    for n in ("Nikola Jokić", "CJ McCollum", "Herbert Jones", "Nic Claxton",
              "Terrence Shannon Jr", "Jimmy Butler III"):
        board.add(n, n)
    monkeypatch.setattr(utils, "current_name_index", lambda: board)
    monkeypatch.setattr(utils, "_name_canon_memo", lambda: {
        "Tre Scott": "Trevon Scott", "Terrence Shannon Jr": "Terrence Shannon Jr."})
    cases = {
        "Nikola Jokic": "Nikola Jokić",          # the board's accents
        "C.J. McCollum": "CJ McCollum",          # the league's form of a name
        "Herb Jones": "Herbert Jones",
        "Nicolas Claxton": "Nic Claxton",
        "Jimmy Butler": "Jimmy Butler III",
        # the board's hit goes through the decisions too
        "Terrence Shannon Jr.": "Terrence Shannon Jr.",
        # a decision for a player only the roster file knows
        "Tre Scott": "Trevon Scott",
        "Nobody Here": "Nobody Here", "": "", None: "",
    }
    assert {k: display_name(k) for k in cases} == cases


def _roster_rows():
    import csv
    lines = [l for l in (ROOT / "data" / "master_roster.csv").read_text(encoding="utf-8").splitlines()
             if l.strip() and not l.lstrip().startswith("#")]
    return [r for r in csv.DictReader(lines) if (r.get("player") or "").strip()]


def test_every_roster_name_shows_as_the_same_player():
    """The board's spelling is attached by the name matcher, which matches a
    short first name to a longer one: every rostered player it renames must
    land on a board player of the same team, and no two roster names may come
    out as one."""
    meta = json.loads((ROOT / "cache" / "share_meta.json").read_text(encoding="utf-8"))
    canon = utils._name_canon_memo()
    shown, wrong_team = {}, []
    for r in _roster_rows():
        nm, kind, team = r["player"].strip(), (r.get("kind") or "").strip(), (r.get("team") or "").strip()
        out = display_name(nm)
        shown.setdefault(out, set()).add(normalize(nm))
        hit = utils.current_name_index().get(nm)
        if nm not in canon and hit and kind in ("standard", "two_way"):
            rec = meta.get(normalize(hit)) or {}
            if rec.get("tm") and rec["tm"] != team:
                wrong_team.append((nm, team, hit, rec["tm"]))
    assert not wrong_team, wrong_team[:10]
    merged = {out: names for out, names in shown.items() if len(names) > 1}
    assert not merged, merged
    want = {"Nikola Jokic": "Nikola Jokić", "Luka Doncic": "Luka Dončić",
            "Alperen Sengun": "Alperen Şengün", "C.J. McCollum": "CJ McCollum",
            "Herb Jones": "Herbert Jones", "Nicolas Claxton": "Nic Claxton",
            "Jimmy Butler": "Jimmy Butler III", "Bobby Portis": "Bobby Portis Jr.",
            "Terrence Shannon Jr.": "Terrence Shannon Jr."}
    assert {k: display_name(k) for k in want} == want


def test_one_league_id_one_spelling():
    """From 1996-97 (the league's own ids), a player is one spelling once
    data/name_canon.csv is applied. The NBA's 2026-27 feed renamed Bobby
    Portis and Terrence Shannon Jr, which split both careers in two until the
    canon rows. Read-only: the committed pools, canon applied as build_raw
    applies it on read (never scripts/check_name_canon.py, which rebuilds)."""
    for thr in (0, 500):
        df = utils._apply_name_canon(pd.read_parquet(utils.all_seasons_path(thr)))
        d = df[df["Season"] >= "1996-97"]
        g = d.groupby("PLAYER_ID")["Player"].nunique()
        assert int((g > 1).sum()) == 0, d[d["PLAYER_ID"].isin(g[g > 1].index)][
            ["PLAYER_ID", "Player", "Season"]].drop_duplicates().head(10).to_dict("records")


def test_a_respelling_keeps_the_hubs_prediction():
    """cache/player_hub_pcv_v2.json is keyed by the board spelling the night
    it was built, and it held a stale record under "terrence shannon jr."
    ($5.1M) beside the current one under "terrence shannon jr" ($10.6M). The
    canon row makes the hub look up the first; it must find the current one."""
    pcv = json.loads((ROOT / "cache" / "player_hub_pcv_v2.json").read_text(encoding="utf-8"))["players"]
    assert pcv["terrence shannon jr."]["pcv_M"] == 10.6
    assert "terrence shannon jr" not in pcv
    meta = json.loads((ROOT / "cache" / "share_meta.json").read_text(encoding="utf-8"))
    canon = utils._name_canon_memo()
    lost = [rec["n"] for rec in meta.values()
            if rec.get("pcv") is not None
            and (pcv.get(normalize(canon.get(rec["n"], rec["n"]))) or {}).get("pcv_M") != rec["pcv"]]
    assert not lost, lost


# ── where names are emitted ──────────────────────────────────────────────────

EMITS = {
    "pages/Rosters.py": [
        '"n": display_name(name), "kind": kind,',
        '"n": display_name(nm), "kind": "free_agent",',
        '"n": display_name((r.get("player") or "").strip()),',
        '"player": display_name((r.get("player") or "").strip()),',
    ],
    "pages/Trade_Machine.py": [
        '"n": display_name(p["n"]),',
        '**({"a": p["n"]} if display_name(p["n"]) != p["n"] else {}),',
        '"n": display_name(f["n"]),',
        '**({"a": f["n"]} if display_name(f["n"]) != f["n"] else {}),',
        '"player": display_name((r.get("player") or "").strip()),',
    ],
    "pages/Redraft.py": ['players = [{**q, "n": display_name(q["n"])} for q in players]'],
    "app.py": [
        '_known_player_keys = {normalize(str(n)) for n in _all_player_names}',
        '_qp_norm = player_param_key(st.query_params.get("player", ""), _known_player_keys)',
        '_sel = _by_norm.get(player_param_key(st.query_params.get("player", ""), _known_player_keys))',
    ],
    "pages/Search.py": ["target = player_param_key(qs_name, {normalize(n) for n in all_names})"],
    "pages/Contract_Predictor.py": [
        '_qp_key = player_param_key(st.query_params["player"], {normalize(n) for n in all_names})'],
}


@pytest.mark.parametrize("rel", sorted(EMITS))
def test_every_emit_point_shows_the_accurate_spelling(rel):
    src = (ROOT / rel).read_text(encoding="utf-8")
    for line in EMITS[rel]:
        assert line in src, f"{rel}: {line}"
    # and nothing still emits the roster spelling raw beside them
    for raw in ('"n": name, "kind": kind,', '"n": nm, "kind": "free_agent",',
                '"n": p["n"], "salary"', '"n": f["n"],\n',
                # a link resolved through display_name alone lands a historical
                # player on his modern namesake (Gary Payton -> Gary Payton II)
                'normalize(display_name(st.query_params', 'normalize(display_name(qs_name))'):
        assert raw not in src, f"{rel} still emits {raw!r}"


def test_a_link_to_a_historical_player_stays_with_him(monkeypatch):
    """A Career Twins list links /?player=Gary%20Payton, the 1990s Glove.
    display_name's matcher ignores suffixes and stretches short first names,
    so resolving a link through it alone opened Gary Payton II's page (review,
    2026-12-11: ten such names, linked from about 21 hub pages)."""
    board = NameIndex()
    for n in ("Gary Payton II", "Tim Hardaway Jr.", "Robert Williams III",
              "Larry Nance Jr.", "Jaren Jackson Jr.", "CJ McCollum", "Terrence Shannon Jr"):
        board.add(n, n)
    monkeypatch.setattr(utils, "current_name_index", lambda: board)
    pool = utils._apply_name_canon(pd.read_parquet(utils.all_seasons_path(0)))
    known = {normalize(str(n)) for n in pool["Player"]}
    old = [h for h in ("Gary Payton", "Tim Hardaway", "Rob Williams", "Larry Nance",
                       "Jaren Jackson") if normalize(h) in known]
    assert len(old) == 5, old                       # all five played in the pool
    for h in old:
        assert normalize(display_name(h)) != normalize(h)          # the trap
        assert utils.player_param_key(h, known) == normalize(h), h  # not taken
    # another spelling of a current player still reaches him
    assert utils.player_param_key("Gary Payton II", known) == "gary payton ii"
    assert utils.player_param_key("C.J. McCollum", known) == "cj mccollum"
    assert utils.player_param_key("Terrence Shannon Jr", known) == normalize("Terrence Shannon Jr.")
    assert utils.player_param_key(None, known) == ""


def test_a_respelled_players_career_keeps_its_box_scores(monkeypatch):
    """data/name_canon.csv renames Bobby Portis to Bobby Portis Jr. on read,
    and the league-stats feed is not canonicalised: matched by exact key, his
    eleven Milwaukee seasons found no box score and read 0.0 points (review,
    2026-12-11). The fast path runs on the committed files; anything that
    would build is patched to record itself and fail."""
    built = []

    def no_build(*a, **k):
        built.append(a)
        raise RuntimeError("the full-career test reached a builder")

    def disk_feed(season, season_type="Regular Season"):
        tag = "_playoff" if season_type == "Playoffs" else ""
        f = ROOT / "cache" / f"league_stats_{season.replace('-', '_')}{tag}.parquet"
        return pd.read_parquet(f) if f.exists() else pd.DataFrame()

    monkeypatch.setattr(utils, "fetch_league_stats", disk_feed)
    for fn in ("build_raw", "apply_rankings", "fetch_bref_player_stats"):
        monkeypatch.setattr(utils, fn, no_build)
    utils.fetch_player_full_career.clear()
    try:
        df = utils.fetch_player_full_career("Bobby Portis Jr.")
    finally:
        utils.fetch_player_full_career.clear()
    assert not built
    on_disk = [s for s in df["Season"]
               if s < "2026-27" and (ROOT / "cache" / f"league_stats_{s.replace('-', '_')}.parquet").exists()]
    assert {"2024-25", "2025-26"} <= set(on_disk)   # tracked in git
    pts = df.set_index("Season").loc[on_disk, "PTS"]
    assert (pts > 0).all(), pts.to_dict()
    src = (ROOT / "utils.py").read_text(encoding="utf-8")
    dist = src[src.index("def fetch_season_component_distribution"):]
    dist = dist[:dist.index("ranked = apply_rankings(build_raw(season, playoffs))")]
    assert "raw_stats = _apply_name_canon(raw_stats.copy())" in dist
    legacy = src[src.index("    rows: list[dict] = []\n    for season in SEASONS:"):]
    assert "stats = _apply_name_canon(stats.copy())" in legacy[:3000]


def _jsc(tmp_path, js: str) -> str:
    fp = tmp_path / "t.js"
    fp.write_text(js, encoding="utf-8")
    r = subprocess.run(["osascript", "-l", "JavaScript", str(fp)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-1500:]
    return r.stdout.strip()


@pytest.mark.parametrize("tpl", ["rosters.html", "redraft.html"])
def test_the_name_filters_ignore_accents(tmp_path, tpl):
    """Typing a name the way the roster file spelled it still finds the
    player. NFD takes most accents apart, but not \u0110 (Nikola \u0110uri\u0161i\u0107,
    whom the Teams filter found as "djurisic" before his canon row), \u0141 or \u00d8."""
    src = (ROOT / "templates" / tpl).read_text(encoding="utf-8")
    fold = next(l for l in src.splitlines() if l.startswith("const fold = "))
    cases = [("Nikola \u0110uri\u0161i\u0107", "djurisic"), ("Nikola \u0110uri\u0161i\u0107", "\u0110URI\u0160I\u0106"),
             ("Nikola Joki\u0107", "jokic"), ("Alperen \u015eeng\u00fcn", "sengun"),
             ("Kristaps Porzi\u0146\u0123is", "porzingis"), ("Dant\u00e9 Exum", "dante ex"),
             ("Marcin \u0141ukasz", "lukasz"), ("Nikola Joki\u0107", "jokicx")]
    out = json.loads(_jsc(tmp_path, fold + "\nJSON.stringify(" + json.dumps(cases)
                          + ".map(([n,q])=>fold(n).includes(fold(q))));"))
    assert out == [True] * 7 + [False], list(zip(cases, out))
    if tpl == "rosters.html":
        assert "fold(p.n).includes(q)" in src and "fold(d.n).includes(q)" in src
        assert "p.n.toLowerCase().includes(q)" not in src


# ── a trade link made before the respelling still restores ───────────────────

def _lift(src: str, start: str, end: str) -> str:
    i = src.find(start)
    j = src.find(end, i) if i >= 0 else -1
    assert i >= 0 and j >= 0, f"could not find {start!r} in templates/trade_machine.html"
    return src[i:j + len(end)]


def test_an_old_trade_link_finds_the_respelled_player(tmp_path):
    src = (ROOT / "templates" / "trade_machine.html").read_text(encoding="utf-8")
    data = {"teams": {
        "DEN": {"players": [{"n": "Nikola Jokić", "a": "Nikola Jokic"}, {"n": "Jamal Murray"}],
                "picks": []},
        "LAL": {"players": [{"n": "Luka Dončić", "a": "Luka Doncic"}], "picks": []},
        # a decision made after the link: the alias is gone, the folded key stays
        "MIN": {"players": [{"n": "Terrence Shannon Jr."}], "picks": []},
        "MIA": {"players": [{"n": "Jimmy Butler III"}], "picks": []}},
        "fas": {"DEN": [{"n": "Danté Exum", "a": "Dante Exum"}]}}
    token = json.dumps({"v": 1, "t": ["DEN", "LAL", "MIN", "MIA"], "m": [
        ["P", "DEN", "Nikola Jokic", "LAL"],      # the old spelling
        ["P", "DEN", "Jamal Murray", "LAL"],      # never respelled
        ["P", "LAL", "Luka Dončić", "DEN"],       # a link made after
        ["F", "DEN", "Dante Exum@2.5", "LAL"],
        ["P", "MIN", "Terrence Shannon Jr", "DEN"],
        ["P", "MIA", "Jimmy Butler", "DEN"]], "c": []})
    js = ("var window = {};\nconst DATA = " + json.dumps(data) + ";\n"
          "const b64uEnc=s=>s, b64uDec=s=>s;\n"
          + _lift(src, "const state={teams:", "tab:{}};") + "\n"
          + _lift(src, "const linkKey=", "}catch(e){/* bad token: start clean */}\n}")
          + "\nrestore(" + json.dumps(token) + ");\nJSON.stringify(Object.keys(state.moves).sort());")
    fp = tmp_path / "restore.js"
    fp.write_text(js, encoding="utf-8")
    r = subprocess.run(["osascript", "-l", "JavaScript", str(fp)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-1500:]
    assert json.loads(r.stdout.strip()) == sorted([
        "P|DEN|Nikola Jokić", "P|DEN|Jamal Murray", "P|LAL|Luka Dončić", "F|DEN|Danté Exum",
        "P|MIN|Terrence Shannon Jr.", "P|MIA|Jimmy Butler III"])


# ── headshots under the league's spelling ────────────────────────────────────

def test_a_suffix_variant_still_finds_his_headshot():
    ids = utils._headshot_id_map()
    portis = ids.get(normalize("Bobby Portis"))
    assert portis and f"/{portis}.png" in face_img("Bobby Portis Jr.", "x")
    shannon = ids.get(normalize("Terrence Shannon Jr."))
    assert shannon and f"/{shannon}.png" in face_img("Terrence Shannon Jr", "x")
    # an exact name is untouched, and the fallback never guesses a first name
    jok = ids.get(normalize("Nikola Jokic"))
    assert f"/{jok}.png" in face_img("Nikola Jokić", "x")
    assert face_img("Cliff Robinson", "x") == "" or ids.get(normalize("Cliff Robinson"))


def test_the_alltime_pool_takes_decisions_and_refuses_namesake_photos():
    src = (ROOT / "scripts" / "build_redraft_alltime.py").read_text(encoding="utf-8")
    assert "df = _apply_name_canon(pd.read_parquet(all_seasons_path(500)))" in src
    # the row's own NBA id first (the 1979-81 Hawks' Eddie Johnson showed the
    # Kings' one's photo by name), the name only for a made-up id
    assert '"pid": (int(pid) if pd.notna(pid) and int(pid) > 0 else head_of(name)),' in src
    rows = {(p["n"], p["yr"]): p for p in
            json.loads((ROOT / "cache" / "redraft_alltime_v1.json").read_text(encoding="utf-8"))["players"]}
    # Clifford Robinson's photo is not the 1981-82 Cliff Robinson's...
    assert rows[("Cliff Robinson", "1981-82")]["pid"] is None
    assert rows[("Clifford Robinson", "1993-94")]["pid"] == 361
    # ...while a first-name variant that is the same man keeps his
    assert rows[("Clarence Weatherspoon", "1995-96")]["pid"] == 221
    # and the guard itself, run on the committed pool (the JSON above only
    # changes when the builder is re-run)
    import importlib.util
    spec = importlib.util.spec_from_file_location("_alltime", ROOT / "scripts" / "build_redraft_alltime.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    pool = utils._apply_name_canon(pd.read_parquet(utils.all_seasons_path(500)))["Player"].astype(str)
    head_of = mod.headshot_finder(utils._headshot_id_map(), pool)
    assert head_of("Cliff Robinson") is None        # Clifford Robinson is in the pool
    assert head_of("Clifford Robinson") == 361
    assert head_of("Clarence Weatherspoon") == 221  # a prefix match, the same man
    assert head_of("Bobby Portis Jr.") == 1626171   # a suffix variant, exact stage


def test_the_spelling_decisions_are_well_formed():
    """data/name_canon.csv, read the way utils reads it (never through
    scripts/check_name_canon.py, which rebuilds the pooled board): every row
    maps a variant to a terminal spelling, once."""
    import csv
    lines = [l for l in (ROOT / "data" / "name_canon.csv").read_text(encoding="utf-8").splitlines()
             if l.strip() and not l.lstrip().startswith("#")]
    rows = list(csv.DictReader(lines))
    variants = [r["variant"].strip() for r in rows]
    assert len(variants) == len(set(variants)), "a variant mapped twice"
    for r in rows:
        v, c = r["variant"].strip(), r["canonical"].strip()
        assert v and c and v != c, r
        assert c not in variants, f"{c} is itself a variant: chained"
    assert utils._name_canon_map() == {r["variant"].strip(): r["canonical"].strip() for r in rows}
    # the one letter people type wrong: Đ (U+0110), never Ð (U+00D0)
    assert chr(0xD0) not in "".join(r["canonical"] for r in rows)


def test_every_board_reader_applies_the_decisions():
    """build_raw applies data/name_canon.csv on read; the readers that open
    the pooled parquet themselves must too, or a decision shows a night late
    beside the corrected name (the homepage's Career Twins list printed
    "Terrence Shannon Jr" under a "Terrence Shannon Jr." panel)."""
    app = (ROOT / "app.py").read_text(encoding="utf-8")
    hub = app[app.index("def _hub_career() -> pd.DataFrame:"):app.index("def _hub_career_agg()")]
    assert "df = _apply_name_canon(df)" in hub
    ut = (ROOT / "utils.py").read_text(encoding="utf-8")
    full = ut[ut.index("def fetch_player_full_career"):ut.index("def fetch_player_full_career") + 4000]
    assert "_apply_name_canon(pd.read_parquet(_cpath))" in full
    alltime = (ROOT / "scripts" / "build_redraft_alltime.py").read_text(encoding="utf-8")
    assert "return None                  # a different pool player's photo" in alltime


def test_the_spelling_memo_rereads_a_changed_file(monkeypatch):
    """_name_canon_map is lru_cached, so the memo must clear it when the file
    changes, or an edit waits for a server restart."""
    import functools
    reads = []

    @functools.lru_cache(maxsize=1)
    def fake_map():
        reads.append(1)
        return {"Old": f"New{len(reads)}"}

    monkeypatch.setattr(utils, "_name_canon_map", fake_map)
    monkeypatch.setattr(utils, "_CANON_MEMO", (None, None))
    assert utils._name_canon_memo() == {"Old": "New1"}
    assert utils._name_canon_memo() == {"Old": "New1"} and len(reads) == 1   # same file
    monkeypatch.setattr(utils, "_CANON_MEMO", (("an older stamp",), {"Old": "New1"}))
    assert utils._name_canon_memo() == {"Old": "New2"}                         # re-read


def test_a_short_given_name_is_a_recorded_decision():
    """OKC's trade exception records "Lu Dort"; the name matcher will not
    stretch a two-letter given name, so the decision is a canon row."""
    assert display_name("Lu Dort") == "Luguentz Dort"


def test_a_shared_link_preview_survives_a_respelling():
    """seo_selfheal builds a link's preview card from cache/share_meta.json,
    keyed by the spelling the nightly saw. A decision that changes a key
    (Terrence Shannon Jr -> Terrence Shannon Jr.) leaves one of the two URLs
    without a card before the nightly and the other after it."""
    import seo_selfheal as seo
    base = '<html><head><title>X</title><meta name="description" content="d"></head></html>'
    for q in ("Terrence Shannon Jr", "Terrence Shannon Jr.", "Bobby Portis", "Bobby Portis Jr."):
        assert seo.player_shell(base, q) != base, q
    assert seo.player_shell(base, "Nobody Here") == base


# the prose a page shows: a Teams card note, a dead-money or option tooltip,
# a hard-cap reason (its "why", read from `trigger` by Rosters and the Trade
# Machine). Lookup keys (the player columns) are not prose.
SHOWN_PROSE = {"master_roster.csv": "notes", "dead_money_2026_27.csv": "notes",
               "option_decisions_2026.csv": "note", "hard_caps_2026_27.csv": "trigger"}


def test_the_notes_a_page_shows_spell_names_as_the_board_does():
    import csv
    import re
    import unicodedata
    meta = json.loads((ROOT / "cache" / "share_meta.json").read_text(encoding="utf-8"))
    flat = str.maketrans({"\u0110": "Dj", "\u0111": "dj", "\u0141": "L", "\u0142": "l",
                          "\u00d8": "O", "\u00f8": "o"})

    def ascii_form(w):
        w = w.translate(flat)
        return "".join(c for c in unicodedata.normalize("NFKD", w) if not unicodedata.combining(c))

    words = {}
    for rec in meta.values():
        for w in (rec.get("n") or "").split():
            if any(ord(c) > 127 for c in w) and len(ascii_form(w)) >= 4:
                words.setdefault(ascii_form(w), w)
    assert len(words) > 15
    bad = []
    for fname, col in SHOWN_PROSE.items():
        lines = [l for l in (ROOT / "data" / fname).read_text(encoding="utf-8").splitlines()
                 if l.strip() and not l.lstrip().startswith("#")]
        rows = list(csv.DictReader(lines))
        # a misnamed column reads as "" and checks nothing: fail instead
        assert rows and col in rows[0], (fname, col, list(rows[0]) if rows else None)
        assert sum(bool((r.get(col) or "").strip()) for r in rows) >= 5, (fname, col)
        for r in rows:
            text = r.get(col) or ""
            for a, w in words.items():
                if re.search(r"\b" + re.escape(a) + r"\b", text):
                    bad.append((fname, r.get("player"), a, w))
            if re.search(r"\bBobby Portis\b(?! Jr\.)", text) or re.search(r"\bLu Dort\b", text):
                bad.append((fname, r.get("player"), text[:80]))
    assert not bad, bad
