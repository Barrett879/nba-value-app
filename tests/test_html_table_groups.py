"""html_table(group_col=...): groups that click-to-sort never mixes.

Barrett, 2026-12-06, on the Free Agent page's Available now list (each player
scored on the last season he played): "make an option for last played season
... once selected, the ordering, no matter what else will always include season
26-27 above 25-26, which is then always above 24-25. Then, it will be ordered by
what ever metric the user chooses, but the season gap remains consistant".

The ordering lives in the shared click-to-sort script (utils._HV_SORT_SCRIPT),
so the JS is RUN, not re-implemented: hvCompare and hvGroupStarts are lifted
verbatim and executed in JavaScriptCore via `osascript -l JavaScript`.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import utils  # noqa: E402
import fa_now  # noqa: E402


def _lift(src: str, start: str) -> str:
    """A whole `function name(...) { ... }` by brace matching."""
    i = src.find(start)
    if i < 0:
        pytest.fail(f"{start!r} not found in utils._HV_SORT_SCRIPT; repoint this test, never skip it")
    depth, j = 0, src.index("{", i)
    while True:
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[i:j + 1]
        j += 1


ROWS = [  # season, Barrett Score, GP
    ("2025-26", 9.25, 82), ("2024-25", 9.23, 20), ("2024-25", 9.18, 64),
    ("2026-27", 3.10, 6), ("2025-26", 6.91, 42), ("2026-27", 7.50, 12),
    ("2024-25", 5.23, 44), ("2025-26", 6.56, 40),
]

SCENARIO = r"""
var rows = %s;
function sortBy(col, numeric, asc, grouped) {
  return rows.slice().sort(function (a, b) {
    return hvCompare(String(a[col]), String(b[col]), numeric, asc,
                     grouped ? a[0] : undefined, grouped ? b[0] : undefined);
  });
}
var out = {
  scoreDesc: sortBy(1, true, false, true),
  scoreAsc:  sortBy(1, true, true,  true),
  gpDesc:    sortBy(2, true, false, true),
  seasonAsc: sortBy(0, false, true, true),
  plainScoreDesc: sortBy(1, true, false, false),
  starts: hvGroupStarts(sortBy(1, true, false, true).map(function (r) { return r[0]; })),
  ungroupedText: [hvCompare("b", "a", false, true), hvCompare("a", "b", false, true),
                  hvCompare("a", "A", false, true), hvCompare("2", "10", true, true)]
};
JSON.stringify(out);
"""


def _run(tmp_path):
    src = utils._HV_SORT_SCRIPT
    js = (_lift(src, "function hvCompare(") + "\n" + _lift(src, "function hvGroupStarts(") + "\n"
          + SCENARIO % json.dumps(ROWS))
    fp = tmp_path / "sort.js"
    fp.write_text(js, encoding="utf-8")
    r = subprocess.run(["osascript", "-l", "JavaScript", str(fp)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, f"JavaScriptCore failed:\n{r.stderr[-1200:]}"
    return json.loads(r.stdout.strip())


def _seasons(rows):
    return [r[0] for r in rows]


def test_groups_stay_newest_first_whatever_the_click(tmp_path):
    o = _run(tmp_path)
    newest_first = ["2026-27"] * 2 + ["2025-26"] * 3 + ["2024-25"] * 3
    for key in ("scoreDesc", "scoreAsc", "gpDesc", "seasonAsc"):
        assert _seasons(o[key]) == newest_first, key
    # within each season the clicked column decides, in the clicked direction
    assert [r[1] for r in o["scoreDesc"]] == [7.50, 3.10, 9.25, 6.91, 6.56, 9.23, 9.18, 5.23]
    assert [r[1] for r in o["scoreAsc"]] == [3.10, 7.50, 6.56, 6.91, 9.25, 5.23, 9.18, 9.23]
    assert [r[2] for r in o["gpDesc"]] == [12, 6, 82, 42, 40, 64, 44, 20]
    assert o["starts"] == [True, False, True, False, False, True, False, False]


def test_a_table_without_groups_sorts_as_it_always_did(tmp_path):
    o = _run(tmp_path)
    assert [r[1] for r in o["plainScoreDesc"]] == sorted((r[1] for r in ROWS), reverse=True)
    # text compares case-insensitively; numbers numerically, not as text
    assert o["ungroupedText"] == [1, -1, 0, -8]


def _render(monkeypatch, **kw):
    out = []
    monkeypatch.setattr(utils.st, "markdown", lambda body, **k: out.append(body))
    df = pd.DataFrame({"Player": list("ABCDE"),
                       "Season": ["2026-27", "2025-26", "2025-26", "2024-25", "2024-25"],
                       "Barrett Score": [3.0, 9.0, 6.0, 9.2, 5.0]})
    utils.html_table(df, numeric={"Barrett Score"}, **kw)
    return out[0]


def test_html_table_marks_where_each_group_starts(monkeypatch):
    body = _render(monkeypatch, group_col="Season")
    # hv-sticky1: the first column is the name, which a phone keeps frozen
    assert '<table class="hv-table hv-sticky1" data-group="1">' in body
    rows = re.findall(r"<tr(?: class=\"hv-grp-start\")?>", body.split("<tbody>")[1])
    starts = ['class="hv-grp-start"' in r for r in rows]
    assert starts == [True, True, False, True, False]


def test_html_table_without_a_group_is_unchanged(monkeypatch):
    body = _render(monkeypatch)
    assert '<table class="hv-table hv-sticky1">' in body
    assert "data-group" not in body and "hv-grp-start" not in body


def test_the_available_now_order_follows_the_switch():
    rows = pd.DataFrame({"Player": list("ABCDEF"),
                         "score_season": ["2025-26", "2024-25", "2026-27", "2025-26", "2024-25", "2026-27"],
                         "barrett_score": [9.25, 9.23, 3.1, 6.9, 5.2, 7.5]})
    plain = fa_now.order_available_now(rows, by_season=False)
    assert list(plain["Player"]) == ["A", "B", "F", "D", "E", "C"]          # score alone
    grouped = fa_now.order_available_now(rows, by_season=True)
    assert list(grouped["score_season"]) == ["2026-27"] * 2 + ["2025-26"] * 2 + ["2024-25"] * 2
    assert list(grouped["Player"]) == ["F", "C", "A", "D", "B", "E"]        # score within season


def test_the_view_hands_the_switch_to_the_table():
    src = (ROOT / "fa_now.py").read_text(encoding="utf-8")
    assert 'group_col="Season" if by_season else None' in src
    assert "order_available_now(shown, by_season)" in src


def test_the_host_is_named_after_the_content(monkeypatch):
    """Streamlit patches a markdown table's rows BY POSITION, and the sorter
    moves rows, so a header click followed by a filter change used to scramble
    the new rows (Free Agent class board, 12-06: #1, #2, #4, #3, #10, #15). An
    element named after the content's hash is a new element once the content
    changes (rows drawn fresh) and the same element while it does not (a sort
    survives a rerun that changes nothing)."""
    tag = lambda body: re.search(r'<div class="hv-tbl-host"><(hv-t-[0-9a-f]{12}) style="display:contents">', body).group(1)
    same_a = _render(monkeypatch)
    same_b = _render(monkeypatch)
    other = _render(monkeypatch, group_col="Season")
    assert tag(same_a) == tag(same_b)
    assert tag(other) != tag(same_a)
    assert same_a.endswith(f"</{tag(same_a)}></div>")
    # the wrap still holds the table directly: app.py styles `.hv-table-wrap > table`
    assert re.search(r'<div class="hv-table-wrap"[^>]*><table class="hv-table[^"]*"', same_a)


def test_an_unknown_number_sorts_last_whichever_way_it_is_clicked(tmp_path):
    """A season's unpriced players have no market gap (NaN, printed as a dash).
    As -Infinity they led every ascending sort, so they topped "most
    underpaid" on the first click of the column."""
    src = utils._HV_SORT_SCRIPT
    js = (_lift(src, "function hvCompare(") + "\n" + r"""
var vals = ["-5.8", "nan", "3", "", "-12", "0", "nan"];
function by(asc) { return vals.slice().sort(function (a, b) { return hvCompare(a, b, true, asc); }); }
JSON.stringify({asc: by(true), desc: by(false),
                pair: [hvCompare("nan", "3", true, true), hvCompare("3", "nan", true, true),
                       hvCompare("nan", "3", true, false), hvCompare("nan", "", true, true)]});
""")
    fp = tmp_path / "nan.js"
    fp.write_text(js, encoding="utf-8")
    r = subprocess.run(["osascript", "-l", "JavaScript", str(fp)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-800:]
    o = json.loads(r.stdout.strip())
    assert o["asc"][:4] == ["-12", "-5.8", "0", "3"] and set(o["asc"][4:]) == {"nan", ""}
    assert o["desc"][:4] == ["3", "0", "-5.8", "-12"] and set(o["desc"][4:]) == {"nan", ""}
    assert o["pair"] == [1, -1, 1, 0]


def test_an_empty_text_cell_sorts_last_too(tmp_path, monkeypatch):
    """A text column's dash (Team Analysis's Best Value for a team nobody is
    priced on) sorted first on a descending click: U+2014 is above every
    ASCII letter."""
    src = utils._HV_SORT_SCRIPT
    js = (_lift(src, "function hvCompare(") + "\n" + r"""
var vals = ["Cy", "", "ann", "Bo", ""];
function by(asc) { return vals.slice().sort(function (a, b) { return hvCompare(a, b, false, asc); }); }
JSON.stringify({asc: by(true), desc: by(false)});
""")
    fp = tmp_path / "text.js"
    fp.write_text(js, encoding="utf-8")
    r = subprocess.run(["osascript", "-l", "JavaScript", str(fp)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-800:]
    o = json.loads(r.stdout.strip())
    assert o["asc"] == ["ann", "Bo", "Cy", "", ""] and o["desc"] == ["Cy", "Bo", "ann", "", ""]
    out = []
    monkeypatch.setattr(utils.st, "markdown", lambda body, **k: out.append(body))
    utils.html_table(pd.DataFrame({"Team": ["A", "B"], "Best": ["Joe", "—"]}))
    assert re.findall(r'<td data-v="([^"]*)"[^>]*>(?:—|Joe)</td>', out[0]) == ["Joe", ""]
