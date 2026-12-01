"""Week in Review: every issue that went on sale in one week, by ComicVine's store date.

A week runs Monday to Sunday, so a week's Tuesday (DC since 2020) and Wednesday
(Marvel) releases land together. Each issue carries its volume's type (the same
rules as Year in Review), so collections and reprints can be left out the same way.
Issues without a store date (most before 2000) can't be placed in a week.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from .localcv import LocalCV
from .yearreview import _number_key, load_volumes_by_id


@dataclass
class WeekIssue:
    id: int
    volume_id: int
    volume_name: str
    start_year: int | None
    publisher: str
    number: str
    name: str
    store_date: str
    cover_date: str
    type: str
    image_url: str | None

    @property
    def url(self) -> str:
        return f"https://comicvine.gamespot.com/issue/4000-{self.id}/"


def week_start(day: date) -> date:
    """The Monday of the week `day` is in."""
    return day - timedelta(days=day.weekday())


def week_label(start: date) -> str:
    end = start + timedelta(days=6)
    if start.year != end.year:
        return f"{start:%b} {start.day}, {start.year} – {end:%b} {end.day}, {end.year}"
    return f"{start:%b} {start.day} – {end:%b} {end.day}, {end.year}"


def load_week(cv: LocalCV, publisher_ids: list[int], start: date) -> list[WeekIssue]:
    """Issues from these publishers with a store date in the week starting `start` (a Monday)."""
    if not publisher_ids:
        return []
    end = start + timedelta(days=6)
    issue_cols = {r[1] for r in cv.db.execute("PRAGMA table_info(cv_issue)")}
    if "store_date" not in issue_cols:
        return []
    marks = ",".join("?" * len(publisher_ids))
    rows = cv.db.execute(
        f"""SELECT i.id, i.volume_id, i.issue_number, i.name, i.store_date, i.cover_date, i.image_url
            FROM cv_issue i JOIN cv_volume v ON v.id = i.volume_id
            WHERE i.store_date BETWEEN ? AND ? AND v.publisher_id IN ({marks})""",
        [start.isoformat(), end.isoformat() + "~", *publisher_ids]).fetchall()
    volumes = {v.id: v for v in load_volumes_by_id(cv, [r[1] for r in rows])}
    out = []
    for iid, vid, number, name, store, cover, image in rows:
        v = volumes.get(vid)
        if v is None:
            continue
        out.append(WeekIssue(iid, vid, v.name, v.start_year, v.publisher, str(number or ""), name or "",
                             str(store)[:10], str(cover or "")[:10], v.type, image or None))
    out.sort(key=lambda i: (i.store_date, i.publisher, i.volume_name.lower(), _number_key(i.number)))
    return out
