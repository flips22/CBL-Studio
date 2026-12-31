"""Saved edits to a list: deleted and added rows come back when it's matched again."""

from cblstudio.core.listedits import TOP, apply_edits, find_row, list_key, row_id
from cblstudio.core.models import ParsedList
from cblstudio.core.parsers import parse_text
from cblstudio.core.replace import replacement_lines

TEXT = "Fantastic Four (2023) #28\nFantastic Four (2023) #29\nFantastic Four (2023) #28\nFantastic Four (2023) #30"


def _pl(text=TEXT, title="Doom Saga"):
    return parse_text(text, title=title).lists[0]


def _added(matcher):
    return lambda text: matcher.match_list(
        ParsedList("added", lines=replacement_lines(text, note="added")), (2025, 2026))


def test_list_key_by_address_or_by_issues():
    pl = _pl()
    assert list_key("https://Marvelguides.com/x/", pl) == list_key("https://marvelguides.com/x#top", pl)
    assert list_key("https://marvelguides.com/x", pl) != list_key("https://marvelguides.com/y", pl)
    # Pasted lists with the same title but different issues don't share edits.
    assert list_key("text", pl) == list_key("text", _pl())
    assert list_key("text", pl) != list_key("text", _pl(TEXT + "\nFantastic Four (2023) #31"))
    assert list_key("text", pl) != list_key("text", _pl(title="Other"))


def test_row_ids_tell_repeated_issues_apart(matcher):
    lm = matcher.match_list(_pl(), (2025, 2026))
    ids = [row_id(lm, i) for i in range(len(lm.rows))]
    assert ids[0] != ids[2] and ids[0].endswith("|28|0") and ids[2].endswith("|28|1")
    assert [find_row(lm, rid) for rid in ids] == [0, 1, 2, 3]
    assert find_row(lm, "nothing|0|1|0") is None


def test_saved_edits_replay_on_a_fresh_match(matcher, learned):
    pl = _pl()
    key = list_key("text", pl)
    lm = matcher.match_list(pl, (2025, 2026))

    # Edits as the app saves them: delete the second #28, add after #29, add at the top.
    learned.add_list_edit(key, "delete", row_id(lm, 2), list_name=lm.title)
    learned.add_list_edit(key, "add", row_id(lm, 1), "One World Under Doom #1 - #2")
    learned.add_list_edit(key, "add", TOP, "One World Under Doom #3")
    # Deleting and bringing back a row cancels out instead of piling up.
    learned.add_list_edit(key, "delete", row_id(lm, 3))
    learned.add_list_edit(key, "restore", row_id(lm, 3))
    assert [k for k, _, _ in learned.list_edits(key)] == ["delete", "add", "add"]

    fresh = matcher.match_list(_pl(), (2025, 2026))
    applied, skipped = apply_edits(fresh, learned.list_edits(key), _added(matcher))
    assert (applied, skipped) == (3, 0)
    assert [(r.entry.number, r.deleted, r.entry.note) for r in fresh.rows] == [
        ("3", False, "added"), ("28", False, ""), ("29", False, ""), ("1", False, "added"),
        ("2", False, "added"), ("28", True, ""), ("30", False, "")]
    assert [b.number for b in fresh.to_reading_list().books] == ["3", "28", "29", "1", "2", "30"]

    assert learned.forget_list_edits(key) == 3
    assert learned.list_edits(key) == []


def test_edits_whose_rows_are_gone_are_skipped(matcher, learned):
    key = "text:x|"
    learned.add_list_edit(key, "delete", "fantastic four|2023|99|0")
    learned.add_list_edit(key, "add", "fantastic four|2023|99|0", "One World Under Doom #1")
    lm = matcher.match_list(_pl(), (2025, 2026))
    assert apply_edits(lm, learned.list_edits(key), _added(matcher)) == (0, 2)
    assert len(lm.rows) == 4 and not any(r.deleted for r in lm.rows)


def test_learned_db_upgrade_keeps_old_files_working(tmp_path):
    import sqlite3

    from cblstudio.core.learned import LearnedDB

    path = tmp_path / "old.db"
    with sqlite3.connect(path) as db:  # a learned.db from before list edits existed
        db.execute("CREATE TABLE alias(norm TEXT, year INTEGER, volume_id INTEGER, cv_name TEXT, "
                   "start_year INTEGER, source TEXT)")
    db.close()
    learned = LearnedDB(path)
    learned.add_list_edit("k", "delete", "a|0|1|0")
    assert learned.list_edits("k") == [("delete", "a|0|1|0", "")]
    learned.close()


def test_saved_sort_replays_and_collapses(matcher, learned):
    from cblstudio.core.listedits import apply_edits

    key = "k"
    learned.add_list_edit(key, "sort", "", "cover")
    learned.add_list_edit(key, "sort", "", "publish")  # replaces the cover sort
    assert learned.list_edits(key) == [("sort", "", "publish")]
    learned.add_list_edit(key, "sort", "", "list")  # back to the list's order: nothing to keep
    assert learned.list_edits(key) == []
    learned.add_list_edit(key, "sort", "", "list")
    assert learned.list_edits(key) == []

    lm = matcher.match_list(parse_text("Fantastic Four (2023) #30\nFantastic Four (2023) #28").lists[0], (2025, 2026))
    assert apply_edits(lm, [("sort", "", "cover")], lambda t: None) == (1, 0)
    assert [r.entry.number for r in lm.rows] == ["28", "30"]


def test_moved_rows_replay_on_a_fresh_match(matcher, learned):
    from cblstudio.core.listedits import move_row

    pl = _pl()
    key = list_key("text", pl)
    lm = matcher.match_list(pl, (2025, 2026))
    # #30 (row 4) up to row 1, then the second #28 (now row 4) up to row 2.
    new, rid, after = move_row(lm, 3, 0)
    assert (new, after) == (0, TOP)
    learned.add_list_edit(key, "move", rid, after)
    new, rid, after = move_row(lm, 3, 1)
    assert new == 1 and rid.endswith("|28|1") and after.endswith("|30|0")
    learned.add_list_edit(key, "move", rid, after)
    order = [r.entry.number for r in lm.rows]
    assert order == ["30", "28", "28", "29"]
    # Each row stays in its group, so its match moves with it.
    assert all(i in r.group.member_idxs for i, r in enumerate(lm.rows))
    assert [b.number for b in lm.to_reading_list().books] == order

    fresh = matcher.match_list(_pl(), (2025, 2026))
    assert apply_edits(fresh, learned.list_edits(key), _added(matcher)) == (2, 0)
    assert [r.entry.number for r in fresh.rows] == order

    # Down the list, and past the end (it goes last).
    new, _, _ = move_row(fresh, 0, 99)
    assert new == 3 and [r.entry.number for r in fresh.rows] == ["28", "28", "29", "30"]


def test_a_move_survives_going_back_to_list_order(matcher):
    from cblstudio.core.listedits import move_row

    lm = matcher.match_list(_pl(), (2025, 2026))
    lm.sort_rows("cover")
    lm.sort_rows("list")
    move_row(lm, 3, 0)
    lm.sort_rows("cover")
    lm.sort_rows("list")
    assert [r.entry.number for r in lm.rows] == ["30", "28", "29", "28"]


def test_a_move_whose_anchor_is_gone_changes_nothing(matcher):
    lm = matcher.match_list(_pl(), (2025, 2026))
    edits = [("move", row_id(lm, 0), "fantastic four|2023|99|0")]
    assert apply_edits(lm, edits, lambda t: None) == (0, 1)
    assert [r.entry.number for r in lm.rows] == ["28", "29", "28", "30"]


def test_a_pick_for_some_rows_comes_back(matcher, learned):
    from cblstudio.core.matcher import OK, apply_to_rows, same_series_rows

    text = "Twin Series #3\nTwin Series #1 - #3\nFantastic Four (2023) #28"
    lm = matcher.match_list(_pl(text))
    g = lm.rows[0].group
    assert same_series_rows(lm, g) == ([0, 1, 2, 3], [0, 1, 2, 3])
    cand = {c.volume.id: c for c in g.candidates}
    assert apply_to_rows(lm, [0, 1, 2, 3], cand[6002]) == [0, 1, 2, 3]
    assert apply_to_rows(lm, [0], cand[6001]) == [0]  # one #3 of the two, though all are confirmed

    def volumes(m):
        return [r.issue.volume_id for r in m.rows]

    assert volumes(lm) == [6001, 6002, 6002, 6002, 145912]
    assert [r.status for r in lm.rows] == [OK] * 5
    assert sorted(i for grp in lm.groups for i in grp.member_idxs) == [0, 1, 2, 3, 4]

    # Saved row by row, and replayed on a fresh match; a volume that isn't found is skipped.
    learned.add_list_picks("k", [row_id(lm, i) for i in (1, 2, 3)], 6002)
    learned.add_list_picks("k", [row_id(lm, 0)], 6001)
    learned.add_list_picks("k", [row_id(lm, 4)], 999)
    learned.add_list_picks("k", ["gone|0|1|0"], 6001)
    fresh = matcher.match_list(_pl(text))
    assert apply_edits(fresh, learned.list_edits("k"), _added(matcher)) == (4, 2)
    assert volumes(fresh) == volumes(lm)
    assert fresh.rows[1].group is fresh.rows[3].group  # picked together, still one group


def test_rows_the_picked_volume_lacks_keep_their_match(matcher):
    from cblstudio.core.matcher import apply_to_rows

    lm = matcher.match_list(_pl("Fantastic Four #29 - #30\nFantastic Four #1"), (2025, 2026))
    relaunch = next(c for c in lm.rows[2].group.candidates if c.volume.id == 170000)
    before = [r.issue.id for r in lm.rows]
    assert apply_to_rows(lm, [0, 1, 2], relaunch) == [2]
    assert [r.issue.id for r in lm.rows] == [*before[:2], relaunch.issues["1"].id]
