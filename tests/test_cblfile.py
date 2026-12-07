"""A CBL file as a starting point: its books keep their ComicVine ids."""

import pytest

from cblstudio.core.matcher import OK, REVIEW
from cblstudio.core.parsers import CBLError, parse_cbl

from .conftest import issue_id


def _cbl(books: str, name: str = "[Marvel] Doom Test") -> str:
    return (f'<?xml version="1.0"?>\n<ReadingList><Name>{name}</Name><NumIssues>2</NumIssues><Books>'
            f"{books}</Books><Matchers /></ReadingList>")


def _book(series, number, volume, year, vid=None, iid=None):
    db = f'<Database Name="cv" Series="{vid}" Issue="{iid}" />' if vid else ""
    return f'<Book Series="{series}" Number="{number}" Volume="{volume}" Year="{year}">{db}</Book>'


def test_read_a_cbl():
    res = parse_cbl("\ufeff" + _cbl(_book("Fantastic Four", "28", 2023, 2025, 145912, 1)
                                    + _book("", "3", 2025, 2025)), "x/My File.cbl")
    assert res.title == "[Marvel] Doom Test" and res.source == "cbl" and len(res.lists) == 1
    first, bad = res.lists[0].lines
    assert (first.kind, first.series, first.year, first.numbers, first.issue_year) == \
        ("issue", "Fantastic Four", 2023, ["28"], 2025)
    assert (first.volume_id, first.issue_id) == (145912, 1) and first.text == "Fantastic Four (2023) #28"
    assert bad.kind == "skipped"
    assert parse_cbl(_cbl(_book("X", "1", 2020, 2020), name=""), r"C:\lists\Named.cbl").title == "Named"
    with pytest.raises(CBLError):
        parse_cbl("not xml")
    with pytest.raises(CBLError):
        parse_cbl(_cbl(""))


def test_cbl_ids_are_kept_over_name_matching(matcher):
    # "Fantastic Four" #1-3 by name would go to another volume; the CBL says the 1961 one.
    books = (_book("Fantastic Four", "1", 1961, 1961, 2045, issue_id(2045, "1"))
             + _book("Fantastic Four", "2", 1961, 1962, 2045, issue_id(2045, "2"))
             + _book("Fantastic Four", "28", 2023, 2025, 145912, 999999999))  # an id ComicVine no longer has
    lm = matcher.match_list(parse_cbl(_cbl(books)).lists[0], (2025, 2026))
    assert [r.group.chosen.volume.id for r in lm.rows] == [2045, 2045, 145912]
    assert [r.issue.id for r in lm.rows[:2]] == [issue_id(2045, "1"), issue_id(2045, "2")]
    assert lm.rows[0].status == OK  # kept although 1961 is far outside the year range
    assert lm.rows[2].issue.number == "28" and lm.rows[2].status == OK  # by number in the same volume
    assert "from the CBL file" in lm.rows[0].group.chosen.reasons

    # A volume the database doesn't have: matched by name as usual.
    lm = matcher.match_list(parse_cbl(_cbl(_book("Fantastic Four", "28", 2023, 2025, 77777777, 1))).lists[0],
                            (2025, 2026))
    assert lm.rows[0].group.chosen.volume.id == 145912 and not lm.rows[0].group.pinned
    assert lm.rows[0].status in (OK, REVIEW)


def test_several_cbl_files_are_one_list_each():
    from cblstudio.core.parsers import parse_cbls
    a = _cbl(_book("X", "1", 2020, 2020), name="Alpha")
    b = _cbl(_book("Y", "2", 2021, 2021) + _book("Y", "3", 2021, 2021), name="Beta")
    res = parse_cbls([("A file.cbl", a), (r"C:\lists\B file.cbl", b)])
    assert res.title == "2 CBL files" and [pl.title for pl in res.lists] == ["Alpha", "Beta"]
    assert [pl.source_file for pl in res.lists] == ["A file", "B file"]
    assert res.lists[1].original == b and len(res.lists[1].entries) == 2
    assert parse_cbls([("A file.cbl", a)]).title == "Alpha"
    with pytest.raises(CBLError, match="bad.cbl"):
        parse_cbls([("A file.cbl", a), ("bad.cbl", "not xml")])


def test_saved_cbl_sources_old_and_new():
    import json
    from cblstudio.gui.app import _saved_cbls
    assert _saved_cbls("<ReadingList/>") == {"": "<ReadingList/>"}  # saved before file names were kept
    saved = json.dumps([{"name": "A.cbl", "text": "<a/>"}, {"name": "B.cbl", "text": "<b/>"}])
    assert _saved_cbls(saved) == {"A.cbl": "<a/>", "B.cbl": "<b/>"}
