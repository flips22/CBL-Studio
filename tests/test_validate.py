from pathlib import Path

import openpyxl

from cblstudio.core.export import export_xlsx
from cblstudio.core.parsers import parse_text
from cblstudio.core.validate import check_list


def _match(matcher, text, years=None):
    return matcher.match_list(parse_text(text).lists[0], years)


def test_clean_list_has_no_problems(matcher):
    lm = _match(matcher, "The Amazing Spider-Man (1963) #1 - #3")
    rep = check_list(lm)
    assert rep.clean and rep.will_write == 3 and rep.duplicates_removed == 0


def test_duplicate_is_flagged_and_counted_once(matcher):
    lm = _match(matcher, "The Amazing Spider-Man (1963) #1 - #3\nThe Amazing Spider-Man (1963) #2")
    rep = check_list(lm)
    dupes = [p for p in rep.problems if p.kind == "duplicate"]
    assert [(p.row, p.message) for p in dupes] == [(3, "The Amazing Spider-Man #2: same issue as row 2")]
    assert rep.will_write == 3 and rep.duplicates_removed == 1


def test_time_jump_between_consecutive_issues(matcher):
    lm = _match(matcher, "The Amazing Spider-Man (1963) #1\nFantastic Four (2023) #29\nThe Amazing Spider-Man (1963) #2")
    jumps = [p for p in check_list(lm).problems if p.kind == "time_jump"]
    assert [p.row for p in jumps] == [1, 2]
    assert "jumps ahead 62 yr" in jumps[0].message and "from row 1 (Mar 1963)" in jumps[0].message
    assert "jumps back" in jumps[1].message


def test_unmatched_and_unconfirmed_rows(matcher):
    lm = _match(matcher, "No Such Series Anywhere #1\nStorm #2")  # Storm alone is ambiguous: yellow
    kinds = {p.kind: p.severity for p in check_list(lm).problems}
    assert kinds["unmatched"] == "left_out"
    assert kinds["unconfirmed"] == "warn"
    rep = check_list(lm, include_review=False)
    assert rep.will_write == 0
    assert all(p.severity == "left_out" for p in rep.problems)


def test_collected_edition_pick_is_flagged(matcher):
    lm = _match(matcher, "One World Under Doom #1", (2025, 2026))
    g = lm.groups[0]
    tpb = next(c for c in g.candidates if c.collected)
    lm.apply_choice(g, tpb)  # someone picks the TPB by hand
    assert [p.kind for p in check_list(lm).problems] == ["collected"]


def test_review_sheet_has_checks(matcher, tmp_path: Path):
    lm = _match(matcher, "The Amazing Spider-Man (1963) #1 - #2\nThe Amazing Spider-Man (1963) #1")
    path = export_xlsx([("Test List", lm)], tmp_path / "out.xlsx")
    wb = openpyxl.load_workbook(path)
    assert wb.sheetnames == ["Checks", "Test List"]
    rows = list(wb["Checks"].iter_rows(min_row=2, values_only=True))
    assert rows == [("Test List", 3, "Duplicate issue: only the first is written",
                     "The Amazing Spider-Man #1: same issue as row 1")]
    sheet = list(wb["Test List"].iter_rows(min_row=2, values_only=True))
    assert sheet[2][-1] == "Duplicate issue: only the first is written"


# ---------- out of place ----------

from cblstudio.core.validate import out_of_place  # noqa: E402


def test_a_run_of_wrong_era_issues_is_out_of_place(matcher):
    # Four 1963 issues between 2025 issues: the whole run is flagged, not just its edges.
    text = ("Fantastic Four (2023) #28 - #29\nThe Amazing Spider-Man (1963) #1 - #4\n"
            "Fantastic Four (2023) #30 - #31")
    lm = _match(matcher, text)
    flags = out_of_place(lm)
    assert sorted(flags) == [2, 3, 4, 5]
    # Between FF #29 (May 2025) and FF #30 (Jun 2025) in the fixture.
    assert flags[2] == "dated Mar 1963, but the issues around it are from May 2025 to Jun 2025"
    assert [p.row for p in check_list(lm).problems if p.kind == "out_of_place"] == [2, 3, 4, 5]


def test_a_list_that_changes_era_is_not_flagged(matcher):
    # 1963 issues followed by 2025 issues is a change of era, not an outlier.
    lm = _match(matcher, "The Amazing Spider-Man (1963) #1 - #4\nFantastic Four (2023) #28 - #31")
    assert out_of_place(lm) == {}


def test_a_stray_issue_at_the_start_is_flagged(matcher):
    lm = _match(matcher, "The Amazing Spider-Man (1963) #1\nFantastic Four (2023) #28 - #31")
    assert list(out_of_place(lm)) == [0]


def test_timeline_chart_data(matcher):
    from cblstudio.gui.app import _timeline

    lm = _match(matcher, "Fantastic Four (2023) #28 - #29\nThe Amazing Spider-Man (1963) #1\n"
                         "Fantastic Four (2023) #30\nNo Such Series Anywhere #1")
    flags = out_of_place(lm)
    opts = _timeline(lm, flags)
    series = {s.get("name", "line"): s for s in opts["series"]}
    assert [d["value"][0] for d in series["Matched"]["data"]] == [1, 2, 3, 4]
    assert [d["value"][0] for d in series["Out of place"]["data"]] == [3]
    assert [d["value"][0] for d in series["No match"]["data"]] == [5]  # row number used to jump
    assert opts["xAxis"]["max"] == 5
