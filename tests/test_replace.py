import pytest

from cblstudio.core.matcher import MISS, OK
from cblstudio.core.parsers import parse_text
from cblstudio.core.replace import apply_replacements, collected_issue_lines, replacement_lines


@pytest.mark.parametrize(
    "description, want",
    [
        # The real ComicVine description of Avengers: The Korvac Saga (1991).
        ('A trade paperback reprinting &quot;Avengers&quot; vol. 1 #167-168 and 170-177. Also contained an '
         'all-new epilogue to the storyline, intended to make the story less ambiguous.',
         ["Avengers Vol. 1 #167-168, 170-177"]),
        ("<p>Collects Amazing Spider-Man #1-10, Amazing Fantasy #15 and Strange Tales Annual #2.</p>",
         ["Amazing Spider-Man #1-10", "Amazing Fantasy #15", "Strange Tales Annual #2"]),
        ("Collecting Captain America #629–632; Captain America and Hawkeye #1 &amp; 3. Cover by Steve McNiven.",
         ["Captain America #629-632", "Captain America and Hawkeye #1, 3"]),
        ("Reprints X-Men (1963) #94-96, Giant-Size X-Men #1", ["X-Men (1963) #94-96", "Giant-Size X-Men #1"]),
        ("A great story with no issue list.", []),
    ],
)
def test_collected_issue_lines(description, want):
    assert collected_issue_lines(description) == want


def test_suggested_lines_parse_back_into_issues():
    lines = replacement_lines("Avengers Vol. 1 #167-168, 170-177", note="replaces Korvac Saga TPB #1")
    assert [(l.series, l.numbers, l.note) for l in lines] == [
        ("Avengers", ["167", "168", "170", "171", "172", "173", "174", "175", "176", "177"],
         "replaces Korvac Saga TPB #1")]


def test_replace_row_puts_issues_in_its_place(matcher):
    from cblstudio.core.models import ParsedList

    lm = matcher.match_list(parse_text(
        "Fantastic Four (2023) #28\nNo Such TPB (1991) #1\nFantastic Four (2023) #29").lists[0], (2025, 2026))
    assert [r.status for r in lm.rows] == [OK, MISS, OK]
    sub = matcher.match_list(ParsedList("r", lines=replacement_lines(
        "One World Under Doom #1 - #3", note="replaces No Such TPB (1991) #1")), (2025, 2026))
    new = lm.replace_row(1, sub)
    assert new == [1, 2, 3]
    assert [(r.entry.series, r.entry.number) for r in lm.rows] == [
        ("Fantastic Four", "28"), ("One World Under Doom", "1"), ("One World Under Doom", "2"),
        ("One World Under Doom", "3"), ("Fantastic Four", "29")]
    assert lm.rows[2].entry.note == "replaces No Such TPB (1991) #1"
    # Every group's rows still point at the right places.
    for g in lm.groups:
        for i in g.member_idxs:
            assert lm.rows[i].group is g
    assert sorted(i for g in lm.groups for i in g.member_idxs) == [0, 1, 2, 3, 4]
    assert lm.to_reading_list().books[1].series == "One World Under Doom"


def test_remembered_replacement_is_used_next_time(matcher, learned):
    learned.save_replacement("Avengers: The Korvac Saga TPB", 1991, "1", "One World Under Doom #1 - #2",
                             name="Avengers: The Korvac Saga TPB (1991) #1")
    pl = parse_text("Fantastic Four (2023) #28\nAvengers: The Korvac Saga TPB (1991) #1").lists[0]
    swapped = apply_replacements(pl, learned)
    assert [(e.series, e.number, e.note) for e in swapped.entries] == [
        ("Fantastic Four", "28", ""),
        ("One World Under Doom", "1", "replaces Avengers: The Korvac Saga TPB (1991) #1"),
        ("One World Under Doom", "2", "replaces Avengers: The Korvac Saga TPB (1991) #1"),
    ]
    # It's listed with the learned matches, and can be deleted there.
    entry = next(e for e in learned.entries() if str(e["id"]).startswith("r"))
    assert entry["cv_name"] == "Replaced by: One World Under Doom #1 - #2"
    assert learned.delete([entry["id"]]) == 1
    assert apply_replacements(pl, learned) is pl


def test_replacement_rows_are_not_flagged_out_of_place(matcher):
    from cblstudio.core.models import ParsedList
    from cblstudio.core.validate import check_list, out_of_place

    lm = matcher.match_list(parse_text(
        "Fantastic Four (2023) #28\nSome Collection TPB (2025) #1\nFantastic Four (2023) #29").lists[0], (2025, 2026))
    sub = matcher.match_list(ParsedList("r", lines=replacement_lines(
        "The Amazing Spider-Man (1963) #1 - #2", note="replaces Some Collection TPB (2025) #1")))
    lm.replace_row(1, sub)
    assert out_of_place(lm) == {}
    assert [p.kind for p in check_list(lm).problems if p.kind in ("time_jump", "out_of_place")] == []


def test_read_buttons_in_pasted_lists_are_skipped(learned):
    # Copied from Marvel Guides, each issue comes with its "Mark ... as read" button.
    text = ("X-Men Vol. 2 #200 (2007)\nRead\n\nMark Uncanny X-Men #488 as read\nUncanny X-Men #488 (2007)\n"
            "Read\nMark X-Factor Vol. 3 #21 as unread")
    assert [l.text for l in replacement_lines(text)] == ["X-Men Vol. 2 #200 (2007)", "Uncanny X-Men #488 (2007)"]
    learned.save_replacement("X-Men: Endangered Species", None, "1", text)
    pl = parse_text("X-Men: Endangered Species #1").lists[0]
    assert len(apply_replacements(pl, learned).entries) == 2
    assert learned.forget_replacement("X-Men: Endangered Species", None, "1") == 1
    assert apply_replacements(pl, learned) is pl
