"""Teams page (/Rosters) copy that Barrett asked removed, 2026-12-10.

"delete this from rosters page: Dead money is in committed salary but not in
the surplus ... and this: Rosters re-verified November 28, 2026. Cap sheet,
exceptions, dead money and picks verified as of July 27, 2026. and this: Swap
tags mean the year carries swap rights. and this: unsigned, model value shown
and this: · 2026-27 books as of 2026-09-04"

These pin the removals, so none returns as a tidy-up. The behaviour each
sentence described is unchanged: dead money still sits outside the surplus,
swap tags still show, free agents still carry model values.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = (ROOT / "templates" / "rosters.html").read_text(encoding="utf-8")
PAGE = (ROOT / "pages" / "Rosters.py").read_text(encoding="utf-8")


def test_the_removed_sentences_stay_removed():
    for gone in ("Dead money is in committed salary but not in the surplus",
                 "Swap tags mean the year carries swap rights",
                 "unsigned, model value shown",
                 "books as of"):
        assert gone not in TEMPLATE, gone


def test_the_page_publishes_no_freshness_stamp():
    for gone in ("re-verified", "verified as of", "_verified_as_of("):
        # the explanatory comment quotes the old caption; the code must not
        code = "\n".join(line for line in PAGE.splitlines() if not line.lstrip().startswith("#"))
        assert gone not in code, gone


def test_what_the_page_still_says_is_intact():
    # the note under Draft picks keeps its first sentence
    assert "Picks the team controls through ${CFG.next_draft_year + 6}.</div></div>" in TEMPLATE
    # free agents keep their section; only the hint went
    assert 'sec("Own free agents", fa)' in TEMPLATE and 'sec("Own free agents", fas)' in TEMPLATE
    # the header keeps conference, division and payroll rank
    assert "&middot; ${payrollRank(t)} highest payroll</div>" in TEMPLATE
