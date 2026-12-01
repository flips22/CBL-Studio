"""Saved lists: where each list came from, how far it got, its export and pull request."""

from cblstudio.core.savedlists import SavedLists


def test_save_reopen_and_track_a_list(tmp_path):
    saved = SavedLists(tmp_path / "learned.db")
    page = "<html>" + "x" * 5000 + "</html>"
    sid = saved.save_source("url", "https://example.com/doom", page, "Doom", years=(2024, 2026))
    assert saved.save_source("url", "https://example.com/doom", page, "Doom", years=(2024, 2025)) == sid  # same page
    saved.save_list("k1", sid, "Doom", "", "", "[Marvel] Doom (CBH)", {"ok": 80, "review": 1, "miss": 2}, 3)

    (one,) = saved.lists()
    assert one.status == "In progress" and one.incomplete and (one.ok, one.review, one.miss, one.deleted) == (80, 1, 2, 3)
    assert one.source_kind == "url" and one.source_url == "https://example.com/doom" and one.pr_number is None
    src = saved.source(sid)
    assert src.content == page and src.years == (2024, 2025) and src.kind == "url"

    saved.save_list("k1", sid, "Doom", "", "My name", "My name", {"ok": 83}, 3)
    saved.mark_exported("k1", "output/My name.cbl")
    one = saved.get("k1")
    assert one.status == "Exported" and not one.incomplete and one.name == "My name"

    saved.mark_shared("k1", "DieselTech/CBL-ReadingLists", 401, "https://github.com/x/pull/401",
                      "me/CBL-ReadingLists", "cblstudio/doom", "Marvel/Events/CBH/My name.cbl")
    assert saved.get("k1").status == "PR open" and saved.pulls() == [("DieselTech/CBL-ReadingLists", 401)]
    saved.set_pull_status("DieselTech/CBL-ReadingLists", 401, "merged", 4)
    one = saved.get("k1")
    assert one.status == "PR merged" and one.pr_comments == 4 and one.pr_checked

    saved.forget("k1")
    assert saved.lists() == [] and saved.source(sid) is None
    saved.close()


def test_pasted_text_is_told_apart_by_its_contents(tmp_path):
    with SavedLists(tmp_path / "l.db") as saved:
        a = saved.save_source("text", "", "Storm #5", "Reading List", list_title="Mine")
        b = saved.save_source("text", "", "Storm #6", "Reading List")
        assert a != b and saved.source(a).list_title == "Mine" and saved.source(a).years is None


def test_merges_are_kept_with_the_source(tmp_path):
    import sqlite3

    path = tmp_path / "learned.db"
    con = sqlite3.connect(path)  # a saved_source table from before merges were kept
    con.execute("CREATE TABLE saved_source(id INTEGER PRIMARY KEY AUTOINCREMENT, fingerprint TEXT UNIQUE NOT NULL, "
                "kind TEXT NOT NULL, url TEXT, content BLOB, title TEXT, list_title TEXT, year_from INTEGER, "
                "year_to INTEGER, created TEXT, updated TEXT)")
    con.commit()
    con.close()
    with SavedLists(path) as saved:
        merges = [{"title": "Doom", "lists": [["1", "Prelude"], ["3", "After"]]}]
        sid = saved.save_source("url", "https://example.com/x", "<html/>", "X", merges=merges)
        assert saved.source(sid).merges == merges
        saved.save_source("url", "https://example.com/x", "<html/>", "X")
        assert saved.source(sid).merges == []
