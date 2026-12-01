"""Deleting (striking out) and adding rows in a matched list."""

import openpyxl

from cblstudio.core.export import export_xlsx
from cblstudio.core.matcher import MISS, OK
from cblstudio.core.models import ParsedList
from cblstudio.core.naming import main_publisher
from cblstudio.core.parsers import parse_text
from cblstudio.core.replace import replacement_lines
from cblstudio.core.validate import check_list, out_of_place


def _list(matcher, text):
    return matcher.match_list(parse_text(text).lists[0], (2025, 2026))


def _check_groups(lm):
    for g in lm.groups:
        for i in g.member_idxs:
            assert lm.rows[i].group is g
    assert sorted(i for g in lm.groups for i in g.member_idxs) == list(range(len(lm.rows)))


def test_deleted_row_stays_but_is_not_written(matcher):
    lm = _list(matcher, "Fantastic Four (2023) #28\nNo Such Series (1991) #1\nFantastic Four (2023) #29")
    assert lm.counts() == {OK: 2, "review": 0, MISS: 1}
    lm.set_deleted(1)
    assert len(lm.rows) == 3 and lm.rows[1].deleted
    assert lm.counts() == {OK: 2, "review": 0, MISS: 0} and lm.deleted_count() == 1
    report = check_list(lm)
    assert report.rows == 2 and not any(p.row == 1 for p in report.problems)
    assert [b.number for b in lm.to_reading_list().books] == ["28", "29"]

    lm.set_deleted(0)
    assert [b.number for b in lm.to_reading_list().books] == ["29"]
    lm.set_deleted(0, False)  # bring it back
    assert [b.number for b in lm.to_reading_list().books] == ["28", "29"]


def test_deleted_rows_skip_date_checks_and_naming(matcher):
    lm = _list(matcher, "Fantastic Four (2023) #28\nFantastic Four (2023) #29")
    for i in range(len(lm.rows)):
        lm.set_deleted(i)
    assert out_of_place(lm) == {}
    assert main_publisher(lm) == ""


def test_insert_rows_in_the_middle_and_at_the_ends(matcher):
    lm = _list(matcher, "Fantastic Four (2023) #28\nFantastic Four (2023) #29")

    def added(text):
        return matcher.match_list(ParsedList("added", lines=replacement_lines(text, note="added")), (2025, 2026))

    new = lm.insert_rows(1, added("One World Under Doom #1 - #2"))
    assert new == [1, 2]
    assert [(r.entry.series, r.entry.number) for r in lm.rows] == [
        ("Fantastic Four", "28"), ("One World Under Doom", "1"), ("One World Under Doom", "2"),
        ("Fantastic Four", "29")]
    assert lm.rows[1].entry.note == "added" and lm.rows[1].status == OK
    _check_groups(lm)

    assert lm.insert_rows(0, added("One World Under Doom #3")) == [0]
    assert lm.insert_rows(len(lm.rows), added("One World Under Doom #4")) == [5]
    assert [r.entry.number for r in lm.rows] == ["3", "28", "1", "2", "29", "4"]
    _check_groups(lm)
    assert [b.number for b in lm.to_reading_list().books] == ["3", "28", "1", "2", "29", "4"]


def test_review_sheet_marks_deleted_rows(matcher, tmp_path):
    lm = _list(matcher, "Fantastic Four (2023) #28\nFantastic Four (2023) #29")
    lm.set_deleted(1)
    path = export_xlsx([("List", lm, check_list(lm))], tmp_path / "review.xlsx")
    ws = openpyxl.load_workbook(path)["List"]
    header = [c.value for c in ws[1]]
    status = header.index("Status") + 1
    assert ws.cell(2, status).value == OK and ws.cell(3, status).value == "deleted"
    assert ws.cell(3, 2).font.strike


def test_sort_by_cover_or_publish_date_and_back(matcher):
    lm = _list(matcher, "Fantastic Four (2023) #30\nNo Such Series (1991) #1\nFantastic Four (2023) #28\n"
                        "Fantastic Four (2023) #29")
    nums = lambda: [r.entry.number for r in lm.rows]
    lm.sort_rows("cover")
    # The unmatched row has no date: it stays with the row above it in the list's order (#30).
    assert nums() == ["28", "29", "30", "1"]
    _check_groups(lm)
    # Publish dates where ComicVine has them; the cover date where it doesn't (#28).
    lm.rows[1].issue.store_date = "2020-01-01"  # #29
    lm.rows[2].issue.store_date = "2019-06-01"  # #30
    lm.sort_rows("publish")
    assert nums() == ["30", "1", "29", "28"]
    assert lm.rows[0].issue.date("publish") == "2019-06-01" and lm.rows[3].issue.date("publish")[:4] == "2025"
    lm.sort_rows("list")
    assert nums() == ["30", "1", "28", "29"]
    _check_groups(lm)


def test_rows_added_to_a_sorted_list_keep_their_place(matcher):
    lm = _list(matcher, "Fantastic Four (2023) #30\nFantastic Four (2023) #28")
    lm.sort_rows("cover")
    sub = matcher.match_list(ParsedList("added", lines=replacement_lines("Fantastic Four (2023) #31")), (2025, 2026))
    lm.insert_rows(0, sub)  # added at the top of the sorted list
    lm.sort_rows("list")
    assert [r.entry.number for r in lm.rows] == ["31", "30", "28"]
    _check_groups(lm)
