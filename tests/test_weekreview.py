"""Week in Review: issues by the week they went on sale (ComicVine's store date)."""

import sqlite3
from datetime import date

from cblstudio.core.localcv import LocalCV
from cblstudio.core.weekreview import load_week, week_label, week_start


def test_weeks_run_monday_to_sunday():
    assert week_start(date(2025, 3, 12)) == date(2025, 3, 10)  # a Wednesday
    assert week_start(date(2025, 3, 16)) == date(2025, 3, 10)  # the Sunday after
    assert week_start(date(2025, 3, 17)) == date(2025, 3, 17)
    assert week_label(date(2025, 3, 10)) == "Mar 10 – Mar 16, 2025"
    assert week_label(date(2024, 12, 30)) == "Dec 30, 2024 – Jan 5, 2025"


def test_load_week_by_store_date(localcv_path):
    con = sqlite3.connect(localcv_path)
    con.execute("ALTER TABLE cv_issue ADD COLUMN store_date TEXT")
    owud = con.execute("SELECT id FROM cv_issue WHERE volume_id = 162403 ORDER BY CAST(issue_number AS INT)").fetchall()
    con.execute("UPDATE cv_issue SET store_date = '2025-02-11' WHERE id = ?", owud[0])      # a Tuesday
    con.execute("UPDATE cv_issue SET store_date = '2025-02-16 00:00:00' WHERE id = ?", owud[1])  # the Sunday
    con.execute("UPDATE cv_issue SET store_date = '2025-02-17' WHERE id = ?", owud[2])      # the next week
    con.commit()
    con.close()
    cv = LocalCV(localcv_path)
    try:
        week = load_week(cv, [31], date(2025, 2, 10))
        assert [(i.volume_name, i.number, i.store_date) for i in week] == [
            ("One World Under Doom", "1", "2025-02-11"), ("One World Under Doom", "2", "2025-02-16")]
        first = week[0]
        assert first.publisher == "Marvel" and first.start_year == 2025 and first.type
        assert first.url.endswith(f"/4000-{first.id}/")
        assert load_week(cv, [10], date(2025, 2, 10)) == []  # another publisher
        assert load_week(cv, [], date(2025, 2, 10)) == []
    finally:
        cv.close()
