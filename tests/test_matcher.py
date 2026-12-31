from cblstudio.core.matcher import MISS, OK, REVIEW, Matcher
from cblstudio.core.parsers import parse_text

from .conftest import MARVEL_GUIDES_TEXT, issue_id


def _one(text: str):
    return parse_text(text).lists[0]


def test_same_name_two_volumes_split_by_dates(matcher):
    # Fantastic Four #29 is the 2022 volume; #1-3 here is the 2025 relaunch.
    lm = matcher.match_list(_one("Fantastic Four #29\nFantastic Four #1 – #3"), year_range=(2025, 2026))
    got = [(r.entry.number, r.issue.volume_id if r.issue else None) for r in lm.rows]
    assert got == [("29", 145912), ("1", 170000), ("2", 170000), ("3", 170000)]


def test_wide_year_range_still_prefers_dates_inside_it(matcher):
    # A 2024-2027 range used to give the 2023 volume's #1-3 full date credit and tie.
    lm = matcher.match_list(_one("Fantastic Four #1 – #3"), year_range=(2024, 2027))
    assert lm.groups[0].chosen.volume.id == 170000


def test_neighbor_dates_break_same_name_tie(matcher):
    alone = matcher.match_list(_one("Echo Series #1"), year_range=(2025, 2026)).groups[0]
    assert alone.status == REVIEW  # both volumes fit the range equally
    text = "Fantastic Four #29\nEcho Series #1\nFantastic Four #30"
    lm = matcher.match_list(_one(text), year_range=(2025, 2026))
    echo = lm.rows[1]
    assert (echo.issue.volume_id, echo.status) == (6101, OK)
    assert "dates fit neighboring issues" in echo.group.chosen.reasons


def test_learned_match_far_outside_year_range_is_not_green(matcher, learned):
    # Learned from a 1963 list, but this list is 2025-2026: show it, don't confirm it.
    learned.add("The Amazing Spider-Man", 1963, 2127, source="old list")
    lm = matcher.match_list(_one("The Amazing Spider-Man #1"), year_range=(2025, 2026))
    g = lm.groups[0]
    assert g.chosen.volume.id == 2127
    assert g.status == REVIEW
    assert g.chosen.dates_off


def test_review_helpers_show_dates_against_neighbors(matcher):
    from cblstudio.core.matcher import date_label, fits_window, month_label, row_window

    text = "Fantastic Four #29\nEcho Series #1\nFantastic Four #30"
    lm = matcher.match_list(_one(text), year_range=(2025, 2026))
    win = row_window(lm, 1)  # between FF #29 (May 2025) and #30 (Jun 2025), +/- 6 months
    assert (month_label(win[0]), month_label(win[1])) == ("Nov 2024", "Dec 2025")
    cands = {c.volume.id: c for c in lm.rows[1].group.candidates}
    assert fits_window(cands[6101].issues["1"], win) is True   # May 2025
    assert fits_window(cands[6102].issues["1"], win) is False  # Jun 2026
    assert date_label("2025-05-01") == "May 2025"
    assert row_window(matcher.match_list(_one("Echo Series #1"), (2025, 2026)), 0) is None


def test_review_order_puts_date_fits_first(matcher, learned):
    from cblstudio.core.matcher import review_order, row_window, year_range_window

    # Learned from an old list and matched without a year range, the 1961 volume
    # scores highest, but its #1 is dated 1961.
    learned.add("Fantastic Four", None, 2045, source="old list")
    g = matcher.match_list(_one("Fantastic Four #1")).groups[0]
    assert g.candidates[0].volume.id == 2045  # by score

    # In review, with a 2025-2026 window, the relaunch whose #1 fits comes first.
    win = year_range_window((2025, 2026))
    assert review_order(g, {"1": win})[0].volume.id == 170000
    # A row with no confirmed neighbors falls back to the year range.
    assert review_order(g, {"1": None}, win)[0].volume.id == 170000

    # When nothing fits, the nearest dates come first: 2023 is closer to 2030 than 1961.
    far = year_range_window((2030, 2031))
    order = [c.volume.id for c in review_order(g, {"1": far})]
    assert order.index(170000) < order.index(145912) < order.index(2045)

    # Neighbor windows work the same way: between 2025 rows, the 2025 volume fits.
    lm = matcher.match_list(_one("Fantastic Four #29\nEcho Series #1\nFantastic Four #30"), (2025, 2026))
    assert review_order(lm.rows[1].group, {"1": row_window(lm, 1)})[0].volume.id == 6101


def test_tpb_titled_volume_loses_to_the_series(matcher):
    # One World Under Doom (2026) has one issue titled "TPB": it collects the 2025 series.
    lm = matcher.match_list(_one("One World Under Doom #1"), year_range=(2025, 2026))
    g = lm.groups[0]
    assert (g.chosen.volume.id, g.status) == (162403, OK)
    tpb = next(c for c in g.candidates if c.volume.id == 170574)
    assert tpb.collected and "titled “TPB”" in tpb.reasons[-1]


def test_one_issue_volume_after_a_longer_one_is_a_collection(matcher):
    # Thunderbolts: Doomstrike (2026) has one untitled issue; the 2025 series started
    # earlier and has more issues, so the 2026 volume is treated as its collection.
    lm = matcher.match_list(_one("Thunderbolts: Doomstrike #1"), year_range=(2025, 2026))
    g = lm.groups[0]
    assert (g.chosen.volume.id, g.status) == (162487, OK)
    assert next(c for c in g.candidates if c.volume.id == 170622).collected


def test_relaunch_is_not_mistaken_for_a_collection(matcher):
    # Fantastic Four (2025) is later and shorter than the 2023 volume, but it has
    # several issues, so the collected-edition rule must leave it alone.
    lm = matcher.match_list(_one("Fantastic Four #1 – #3"), year_range=(2025, 2026))
    g = lm.groups[0]
    assert (g.chosen.volume.id, g.status) == (170000, OK)
    assert not any(c.collected for c in g.candidates)


def test_one_issue_volume_decades_later_is_not_a_collection(matcher):
    lm = matcher.match_list(_one("Fantastic Four Annual #1"), year_range=(2014, 2015))
    g = lm.groups[0]
    assert (g.chosen.volume.id, g.status) == (7002, OK)
    assert not any(c.collected for c in g.candidates)


def test_digital_series_beats_print_one_shot_collecting_it(matcher):
    # The verified list uses the 4-issue digital series; the later 1-issue print
    # one-shot with the same name is treated as its collection.
    lm = matcher.match_list(_one("Spider-Island: I Love New York City #1"), year_range=(2011, 2011))
    g = lm.groups[0]
    assert (g.chosen.volume.id, g.status) == (42581, OK)


def test_same_name_and_year_twins_need_review(matcher):
    lm = matcher.match_list(_one("Twin Series #1 - #3"), year_range=(2011, 2011))
    g = lm.groups[0]
    assert {c.volume.id for c in g.candidates[:2]} == {6001, 6002}
    assert g.status == REVIEW


def test_learned_match_settles_twins(matcher, learned):
    learned.add("Spider-Island: I Love New York City", 2011, 42581, source="verified list")
    lm = matcher.match_list(_one("Spider-Island: I Love New York City (2011) #1"))
    assert (lm.groups[0].chosen.volume.id, lm.groups[0].status) == (42581, OK)


def test_marvel_guides_part_matches_known_volumes(matcher):
    parts = parse_text(MARVEL_GUIDES_TEXT).lists
    lm = matcher.match_list(parts[0], year_range=(2025, 2026))
    by_line = {r.entry.line: r for r in lm.rows}
    assert by_line["One World Under Doom #1"].issue.id == issue_id(162403, "1")
    assert by_line["One World Under Doom #1"].status == OK
    assert by_line["Fantastic Four #29"].issue.volume_id == 145912
    assert by_line["G.O.D.S: One World Under Doom #1"].issue.volume_id == 170100
    # Series that aren't in the fixture database stay unmatched instead of guessing.
    assert by_line["Red Hulk #1 – #5"].status == MISS


def test_explicit_year_picks_volume(matcher):
    lm = matcher.match_list(_one("The Amazing Spider-Man (1963) #1 - #3"))
    assert {r.issue.volume_id for r in lm.rows} == {2127}
    assert all(r.status == OK for r in lm.rows)


def test_close_candidates_need_review_and_blacklist_applies(matcher):
    lm = matcher.match_list(_one("Spider-Man (1990) #51"))
    g = lm.groups[0]
    ids = [c.volume.id for c in g.candidates]
    assert 3002 not in ids  # Panini is blacklisted
    assert ids[0] == 3000  # Marvel preferred and has #51; Marvel UK stops at #44
    assert g.status in (OK, REVIEW)


def test_learned_match_resolves_ambiguous_name(matcher, learned):
    # "Storm" alone matches two volumes; with no year it is ambiguous.
    before = matcher.match_list(_one("Storm #2")).groups[0]
    assert before.status != OK
    learned.add("Storm", None, 5000, "Storm", 2024, source="some list")
    after = matcher.match_list(_one("Storm #2")).groups[0]
    assert after.chosen.volume.id == 5000
    assert "learned match" in after.chosen.reasons[0]


def test_holdout_hides_a_sources_own_answers(matcher, learned):
    learned.add("Storm", None, 5000, source="list-a")
    assert learned.lookup("Storm") == {5000: 1}
    assert learned.lookup("Storm", exclude_source="list-a") == {}


def test_choose_records_learned_match(matcher, learned):
    lm = matcher.match_list(_one("Storm #2"))
    matcher.choose(lm.groups[0], 5000)
    assert learned.lookup("Storm") == {5000: 1}


def test_reading_list_export(matcher):
    lm = matcher.match_list(_one("The Amazing Spider-Man (1963) #1 - #2\nThe Amazing Spider-Man (1963) #1"))
    rl = lm.to_reading_list("Test")
    assert [b.number for b in rl.books] == ["1", "2", "1"]
    assert rl.books[0].series == "The Amazing Spider-Man"
    assert rl.books[0].volume == "1963"


# ---------- review-screen search ----------

def _cap_group(matcher):
    # A made-up name with no related volumes, so nothing is matched or split automatically
    # and the search and manual-pick paths can be tested on their own.
    lm = matcher.match_list(_one("Sentinel of Liberty Legacy #629 - #635"), year_range=(2012, 2012))
    return lm, lm.groups[0]


def test_search_by_name_finds_volumes_outside_the_candidates(matcher):
    lm, g = _cap_group(matcher)
    assert g.status == MISS
    found = matcher.search(g, "Captain America and Hawkeye", (2012, 2012))
    assert found[0].volume.id == 8001
    assert found[0].found == 4  # #629-632 of the 7 requested


def test_search_by_comicvine_links_and_ids(matcher):
    lm, g = _cap_group(matcher)
    by_volume_link = matcher.search(g, "https://comicvine.gamespot.com/x/4050-8002/")
    by_issue_link = matcher.search(g, "https://comicvine.gamespot.com/x/4000-8001630/")
    by_bare_id = matcher.search(g, "8001")
    by_bare_issue_id = matcher.search(g, "8002634")
    assert [c.volume.id for c in by_volume_link] == [8002]
    assert [c.volume.id for c in by_issue_link] == [8001]
    assert [c.volume.id for c in by_bare_id] == [8001]
    assert [c.volume.id for c in by_bare_issue_id] == [8002]
    assert matcher.search(g, "no such series anywhere") == []


def test_partial_pick_splits_the_group(matcher):
    lm, g = _cap_group(matcher)
    hawkeye = matcher.search(g, "Captain America and Hawkeye", (2012, 2012))[0]
    target = lm.apply_choice(g, hawkeye)
    assert target is not g and target.status == OK
    assert [lm.rows[i].entry.number for i in target.member_idxs] == ["629", "630", "631", "632"]
    assert g.numbers == ["633", "634", "635"] and g.status == MISS
    assert [r.status for r in lm.rows] == [OK] * 4 + [MISS] * 3
    # The rest can then go to the next volume, leaving nothing unmatched.
    iron_man = matcher.search(g, "Captain America and Iron Man", (2012, 2012))[0]
    assert lm.apply_choice(g, iron_man) is g
    assert [r.status for r in lm.rows] == [OK] * 7
    assert [r.issue.volume_id for r in lm.rows] == [8001] * 4 + [8002] * 3
    assert len(lm.to_reading_list().books) == 7


def test_pick_of_a_volume_without_the_issues_is_refused(matcher):
    lm, g = _cap_group(matcher)
    storm = matcher.search(g, "Storm")[0]
    assert lm.apply_choice(g, storm) is None
    assert all(r.status == MISS for r in lm.rows)


# ---------- automatic split of a run across renamed volumes ----------

CAP_LINE = "Captain America and Bucky #628 - #635, #635.1, #636 - #640"


def test_run_is_split_across_renamed_volumes(matcher):
    lm = matcher.match_list(_one(CAP_LINE), year_range=(2011, 2012))
    by_number = {r.entry.number: r.issue.volume_id if r.issue else None for r in lm.rows}
    assert by_number == {
        "628": 8000,
        **{str(n): 8001 for n in range(629, 633)},
        **{str(n): 8002 for n in range(633, 636)},
        "635.1": 8003,
        **{str(n): 8004 for n in range(636, 641)},
    }
    # Each volume is its own group, in reading order, waiting for one confirmation.
    assert [g.chosen.volume.id for g in lm.groups] == [8000, 8001, 8002, 8003, 8004]
    assert all(g.auto_split and g.status == REVIEW for g in lm.groups)
    assert "run continues in this volume: #633 to #635" in lm.groups[2].chosen.reasons
    # The 1971 decoy has the same numbers but is far outside the year range.
    assert all(r.issue.volume_id != 8005 for r in lm.rows)


def test_confirming_one_piece_leaves_the_others(matcher):
    lm = matcher.match_list(_one(CAP_LINE), year_range=(2011, 2012))
    iron_man = lm.groups[2]
    lm.apply_choice(iron_man, iron_man.chosen)
    assert [r.status for r in lm.rows if r.group is iron_man] == [OK] * 3
    assert sum(r.status == REVIEW for r in lm.rows) == 14 - 3


def test_issues_no_related_volume_has_stay_open(matcher):
    lm = matcher.match_list(_one("Captain America and Bucky #627 - #629, #641"), year_range=(2011, 2012))
    by_number = {r.entry.number: (r.issue.volume_id if r.issue else None, r.status) for r in lm.rows}
    assert by_number["627"] == (8000, REVIEW)
    assert by_number["629"] == (8001, REVIEW)
    assert by_number["641"] == (None, MISS)


def test_no_split_when_one_volume_has_everything(matcher):
    lm = matcher.match_list(_one("Captain America and Bucky #620 - #628"), year_range=(2011, 2011))
    assert len(lm.groups) == 1 and not lm.groups[0].auto_split
    assert lm.groups[0].status == OK


def test_short_names_are_not_split_by_prefix(matcher):
    # "Storm #1 - #12": Storm (2024) has #1-9 and nothing else is related, so the
    # missing #10-12 stay unmatched instead of being pulled from unrelated volumes.
    lm = matcher.match_list(_one("Storm #1 - #12"), year_range=(2025, 2026))
    assert {r.issue.volume_id for r in lm.rows if r.issue} == {5000}
    assert [r.entry.number for r in lm.rows if not r.issue] == ["10", "11", "12"]


# ---------- ComicVine aliases and the time-jump check ----------

def test_comicvine_alias_finds_renamed_title(matcher):
    # Fear (1970) is "Adventure into Fear" from #10 on; ComicVine keeps that as an alias.
    lm = matcher.match_list(_one("Adventure into Fear #10 - #12"), year_range=(1971, 1972))
    g = lm.groups[0]
    assert (g.chosen.volume.id, g.status) == (2472, OK)
    assert "alias" in g.chosen.reasons[0]


def test_confident_match_years_from_its_neighbors_is_doubted(matcher, learned):
    # Learned "Amazing Spider-Man" -> 1963 from an old list. Between 2025 issues,
    # #2 of the 1963 volume (dated 1963) is a time jump, so it isn't left green.
    learned.add("The Amazing Spider-Man", 1963, 2127, source="old list")
    learned.add("Fantastic Four", 2023, 145912, source="another list")  # confident neighbors
    text = "Fantastic Four #29\nThe Amazing Spider-Man #2\nFantastic Four #30"
    lm = matcher.match_list(_one(text))
    assert [r.status for r in lm.rows] == [OK, REVIEW, OK]
    asm = lm.rows[1]
    assert "dates are years away from the issues around it" in asm.group.candidates[0].reasons \
        or asm.group.chosen is None or asm.group.chosen.far_from_neighbors


def test_explicit_year_is_not_doubted_for_a_time_jump(matcher):
    # A flashback issue the page names with its year stays confirmed.
    text = "Fantastic Four #29\nThe Amazing Spider-Man (1963) #2\nFantastic Four #30"
    lm = matcher.match_list(_one(text))
    assert lm.rows[1].status == OK


def test_issue_years_from_the_list_pick_the_volume(matcher):
    # As on Comic Book Reading Orders: no year range, but each issue's own year is stated.
    from cblstudio.core.models import ParsedLine, ParsedList
    pl = ParsedList("x", lines=[ParsedLine("Fantastic Four #1", "issue", series="Fantastic Four",
                                           numbers=["1"], issue_year=2025)])
    g = matcher.match_list(pl).groups[0]
    assert g.chosen.volume.id == 170000  # the 2025 relaunch, not the 1961 or 2023 volume
    assert "issue years match the list's" in g.chosen.reasons
    # A volume whose issue is decades away from the stated year can't be confirmed.
    wrong = next(c for c in g.candidates if c.volume.id == 2045)
    assert wrong.dates_off


def test_issues_the_best_volume_lacks_are_split_off(matcher):
    # As with Avengers (1963) #1-#178 plus a #1.5 the volume doesn't have: the issues it
    # has are judged on their own (and can go green); the missing one is left open.
    lm = matcher.match_list(_one("The Amazing Spider-Man (1963) #1 - #3, #1.5"))
    by_number = {r.entry.number: r.status for r in lm.rows}
    assert by_number == {"1": OK, "2": OK, "3": OK, "1.5": MISS}
    assert len(lm.groups) == 2


# ---------- one issue per line (Redwing): one group per volume, one pick per series ----------

WCA_LINES = "\n".join(f"West Coast Avengers (1985) #{n}" for n in range(44, 51))


def test_one_issue_per_line_gives_one_group_per_volume(matcher):
    lm = matcher.match_list(_one(WCA_LINES))
    by_number = {r.entry.number: r.issue.volume_id for r in lm.rows}
    assert by_number == {"44": 9001, "45": 9001, "46": 9001, "47": 9002, "48": 9002, "49": 9002, "50": 9002}
    assert len(lm.groups) == 2  # not seven
    awc = next(g for g in lm.groups if g.chosen.volume.id == 9002)
    assert awc.numbers == ["47", "48", "49", "50"]


def test_a_pick_applies_to_the_rest_of_the_series(matcher):
    from cblstudio.core.matcher import ListMatch, apply_to_series

    # Two separate unconfirmed groups of the same series, as when a character list
    # visits a title in several places.
    a = matcher.match_list(_one("West Coast Avengers (1985) #47 - #48"))
    b = matcher.match_list(_one("West Coast Avengers (1985) #49 - #50"))
    gb = b.groups[0]
    gb.member_idxs = [i + len(a.rows) for i in gb.member_idxs]
    lm = ListMatch("t", "", a.rows + b.rows, a.groups + [gb])
    ga = a.groups[0]
    awc = next(c for c in ga.candidates if c.volume.id == 9002)
    target, more = apply_to_series(lm, ga, awc)
    assert target is not None and more == 2
    assert [r.status for r in lm.rows] == [OK] * 4
    assert {r.issue.volume_id for r in lm.rows} == {9002}


def test_fraction_issue_numbers_match_decimals(matcher):
    # The list says #1.5 (or #1 1/2); ComicVine stores "1½".
    from .conftest import issue_id
    for written in ("1.5", "1 1/2", "1½"):
        lm = matcher.match_list(_one(f"The Avengers (1963) #{written}"))
        assert lm.rows[0].issue is not None, written
        assert lm.rows[0].issue.id == issue_id(9101, "1½")
        assert lm.rows[0].issue.number == "1½"  # written to the CBL as ComicVine has it


def test_changed_issue_number_is_remembered(matcher, learned):
    from cblstudio.core.replace import apply_replacements

    # "Change number" in review saves the line with the new number as a replacement.
    learned.save_replacement("Avengers", 1963, "1.25", "The Avengers (1963) #1 1/2", name="Avengers (1963) #1.25")
    pl = apply_replacements(_one("Avengers (1963) #1.25"), learned)
    lm = matcher.match_list(pl)
    assert lm.rows[0].issue.number == "1½" and lm.rows[0].status == OK


def test_same_name_dated_years_apart_are_different_volumes(matcher):
    # Comic Book Reading Orders: "Fantastic Four #1 (1961)" ... "Fantastic Four Vol. 7 #1 (2025)"
    # both read as "Fantastic Four #1"; the stated years keep them apart.
    from cblstudio.core.models import ParsedLine, ParsedList

    def line(n, y):
        return ParsedLine(f"Fantastic Four #{n}", "issue", series="Fantastic Four", numbers=[n], issue_year=y)

    pl = ParsedList("x", lines=[line("1", 1961), line("2", 1962), line("28", 2025), line("1", 2025),
                                line("2", 2025), line("1", 1961)])
    lm = matcher.match_list(pl)
    assert [r.group.chosen.volume.id for r in lm.rows] == [2045, 2045, 145912, 170000, 170000, 2045]
    assert len({id(r.group) for r in lm.rows}) == 3  # the 1961 #1 listed twice stays in its group


def _dated(name, n, y, mark=""):
    from cblstudio.core.models import ParsedLine
    return ParsedLine(f"{name} {mark} #{n}", "issue", series=name, numbers=[n], issue_year=y, series_mark=mark)


def test_stated_year_beats_a_remembered_pick(cv, learned):
    # "Fantastic Four" was confirmed as the 1961 volume before; this list's #1 is from 2025.
    from cblstudio.core.models import ParsedList
    learned.add("Fantastic Four", None, 2045, "Fantastic Four", 1961, "user")
    g = Matcher(cv, learned).match_list(ParsedList("x", lines=[_dated("Fantastic Four", "1", 2025)]),
                                        year_range=(2025, 2025)).groups[0]
    assert (g.chosen.volume.id, g.status) == (170000, OK)


def test_one_volume_having_every_number_is_split_when_years_disagree(cv, learned):
    # Amazing Spider-Man 2nd series #1 (1999) ... #500 (2003): one volume has all the numbers,
    # but its #1 came out in another year.
    from cblstudio.core.models import ParsedList
    learned.add("Fantastic Four", None, 145912, "Fantastic Four", 2023, "user")
    lines = [_dated("Fantastic Four", str(n), 2024, "7th series") for n in range(13, 25)]
    lines += [_dated("Fantastic Four", "1", 2025, "7th series")]
    lm = Matcher(cv, learned).match_list(ParsedList("x", lines=lines))
    assert [r.group.chosen.volume.id for r in lm.rows] == [145912] * 12 + [170000]


def test_marked_series_are_matched_apart(matcher):
    from cblstudio.core.models import ParsedList
    lm = matcher.match_list(ParsedList("x", lines=[
        _dated("Fantastic Four", "29", 2025, "7th series"), _dated("Fantastic Four", "2", 2025, "8th series")]))
    assert [r.group.chosen.volume.id for r in lm.rows] == [145912, 170000]
    assert [r.group.series_mark for r in lm.rows] == ["7th series", "8th series"]


def test_year_gap_uses_cover_or_store_year():
    from cblstudio.core.models import CVIssue

    i = CVIssue(1, 1, "1", "2020-01-01", store_date="2019-11-20")
    assert i.year_gap(2019) == 0 and i.year_gap(2020) == 0 and i.year_gap(2022) == 2
    assert CVIssue(2, 1, "1", None).year_gap(2020) is None


def test_volume_numbers_keep_rows_apart(matcher, learned):
    # Damage Control #4 and Damage Control Vol. 2 #4 in one list: two volumes, both from 1989.
    from cblstudio.core.matcher import apply_to_series, same_series_rows
    text = "Twin Series #3\nTwin Series Vol. 2 #1 - #3"
    lm = matcher.match_list(_one(text))
    first, second = lm.rows[0].group, lm.rows[1].group
    assert (first.label, second.label) == ("Twin Series", "Twin Series Vol. 2")
    assert same_series_rows(lm, second) == ([0, 1, 2, 3], [1, 2, 3])
    before = lm.rows[0].issue.id
    apply_to_series(lm, second, next(c for c in second.candidates if c.volume.id == 6002))
    assert lm.rows[0].issue.id == before and lm.rows[0].status == REVIEW

    # A pick is remembered for the name it was made for, not for the other one.
    learned.add(first.label, None, 6001)
    rows = matcher.match_list(_one(text)).rows
    assert [(r.status, r.group.chosen.learned_hits) for r in rows] == [(OK, 1)] + [(REVIEW, 0)] * 3
    learned.add(second.label, None, 6002)
    rows = matcher.match_list(_one(text)).rows
    assert [(r.status, r.issue.volume_id) for r in rows] == [(OK, 6001)] + [(OK, 6002)] * 3
    # On its own, "Vol. 3" still uses what was picked for the plain name.
    assert matcher.match_list(_one("Twin Series Vol. 3 #1")).rows[0].issue.volume_id == 6001


def test_volume_span(matcher):
    from cblstudio.core.matcher import volume_span
    c = next(c for c in matcher.match_list(_one("Twin Series #1")).groups[0].candidates if c.volume.id == 6001)
    assert volume_span(c) == "Jan 2011 – Mar 2011"
