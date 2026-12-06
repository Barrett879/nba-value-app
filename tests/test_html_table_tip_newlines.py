"""A header tip in utils.html_table may span lines without breaking the table.

html_table writes the whole table through st.markdown(unsafe_allow_html=True),
and under CommonMark a BLANK line ends a raw-HTML block. The Free Agent page's
Predicted tip gained a second paragraph on 2026-12-06 (the model's track record,
moved there from a caption at Barrett's request), so its "\\n\\n" would have
ended the HTML block at that header and left the rest of the table to be parsed
as markdown. html_table now writes each line break in a tip as &#10;, which the
browser shows as the same break and the markdown parser never sees.
"""
from __future__ import annotations

import html
import re
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import utils  # noqa: E402

TIP = ("The Contract Predictor's model projection.\n\n"
       "The model's 2026 projections landed within $4M on 78% of the 111 signings "
       "it projected (median miss $1.6M).")


def _render(monkeypatch, helps):
    out = []
    monkeypatch.setattr(utils.st, "markdown", lambda body, **kw: out.append(body))
    df = pd.DataFrame({"Player": ["A", "B"], "Predicted": [1.0, 2.0]})
    utils.html_table(df, helps=helps)
    assert len(out) == 1, "html_table should write the table in one st.markdown call"
    return out[0]


def test_a_multi_line_tip_leaves_no_line_break_in_the_table_html(monkeypatch):
    body = _render(monkeypatch, {"Predicted": TIP})
    head = body[body.index("<thead>"):body.index("</thead>")]
    assert "\n" not in head, "a raw line break in the header would end the HTML block"
    assert "&#10;&#10;" in head


def test_the_tip_still_reads_the_same_in_the_browser(monkeypatch):
    body = _render(monkeypatch, {"Predicted": TIP, "Player": "Who"})
    tips = re.findall(r'title="([^"]*)"', body)
    assert sorted(html.unescape(t) for t in tips) == sorted([TIP, "Who"])
