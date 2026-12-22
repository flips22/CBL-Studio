"""Weekly releases: reading weekly pack pages, keeping them in releases.db, matching to localcv.db."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

from cblstudio.config import Settings
from cblstudio.core import releases as rel
from cblstudio.core.localcv import LocalCV

PAGE = """<html><body><article><section class="post-contents">
<p>2026.11.25 Weekly Pack</p>
<ul><li><strong>2026.11.25 DC Week (1.1 GB) : <a href="https://x/dl">PIXELDRAIN</a></strong></li></ul>
<h3><span>DC COMICS</span></h3>
<ul><li><strong>Batman &#8211; Bad Seeds #2 : <a href="https://getcomics.org/dc/b-2/">Download</a> |
 <a href="https://readcomicsonline.ru/comic/batman-bad-seeds-2026/2">Read Online</a></strong></li>
<li><strong>Batman 2026 Annual #1 : <a href="https://getcomics.org/dc/ba/">Download</a></strong></li></ul>
<h3>MARVEL COMICS</h3>
<ul><li>Uncanny X-Men #39 : <a href="https://getcomics.org/marvel/u/">Download</a> |
 <a href="https://readcomicsonline.ru/comic/uncanny-x-men-2024/39">Read Online</a></li>
<li>The Last Witch #1 (of #5) : <a href="https://getcomics.org/x/">Download</a></li></ul>
<h3>INDIE COMICS</h3>
<p>DH:</p>
<ul><li>Concrete &#8211; Stars Over Sand #5 : <a href="https://getcomics.org/o/c/">Download</a></li></ul>
<p>&nbsp;</p>
<p>MAD CAVE:</p>
<ul><li>Navigating with You Vol. 2 : <a href="https://getcomics.org/o/n/">Download</a></li>
<li>Hotel REM : <a href="https://getcomics.org/o/h/">Download</a></li></ul>
<p>Notes : If you have any difficulties to download the files, see the how-to page.</p>
</section></article></body></html>"""

WEEK = date(2026, 11, 25)


def test_parse_pack_reads_sections_and_publishers():
    entries = rel.parse_pack(PAGE)
    assert [(e.group, e.label, e.title) for e in entries] == [
        ("DC", "", "Batman - Bad Seeds #2"),
        ("DC", "", "Batman 2026 Annual #1"),
        ("Marvel", "", "Uncanny X-Men #39"),
        ("Marvel", "", "The Last Witch #1 (of #5)"),
        ("Indie", "DH", "Concrete - Stars Over Sand #5"),
        ("Indie", "MAD CAVE", "Navigating with You Vol. 2"),
        ("Indie", "MAD CAVE", "Hotel REM"),
    ]
    assert entries[0].year_hint == 2026 and entries[2].year_hint == 2024 and entries[1].year_hint is None


@pytest.mark.parametrize("title, expected", [
    ("Batman - Bad Seeds #2", ("Batman - Bad Seeds", "2", "")),
    ("Archie Digital Comics Presents - The Word of Archie #1 - Christmas Carols",
     ("Archie Digital Comics Presents - The Word of Archie", "1", "Christmas Carols")),
    ("The Last Witch #1 (of #5)", ("The Last Witch", "1", "")),
    ("Navigating with You Vol. 2", ("Navigating with You", "2", "")),
    ("Nightwing 105", ("Nightwing", "105", "")),
    ("Hotel REM", ("Hotel REM", "1", "")),
    ("Green Arrow 2024 Annual", ("Green Arrow 2024 Annual", "1", "")),
    ("2000AD #2510", ("2000AD", "2510", "")),
    ("The Punisher 020 (2015)", ("The Punisher", "020", "")),  # older posts
    ("Green Valley #09: Zippyshare | Mediafire | Mega", ("Green Valley", "09", "")),
    ("Spawn #275 : Go To Post", ("Spawn", "275", "")),
    ("Telos (TPB) (2016)", ("Telos", "1", "")),
    ("Highlands Book 1 - 2", ("Highlands", "1", "")),  # books 1 and 2: the first
    ("Karmen Part 1 - 2", ("Karmen", "1", "")),
    ("Come Into Me Vol. #3", ("Come Into Me", "3", "")),
])
def test_parse_title(title, expected):
    assert rel.parse_title(title) == expected


def test_recent_packs_and_urls():
    listing = ('<a href="https://getcomics.org/other-comics/2026-12-09-weekly-pack/">x</a>'
               '<a href="https://getcomics.org/other-comics/2020-10-13-weekly-pack/#comments">y</a>')
    assert rel.recent_packs(listing) == {
        date(2026, 12, 9): "https://getcomics.org/other-comics/2026-12-09-weekly-pack/",
        date(2020, 10, 13): "https://getcomics.org/other-comics/2020-10-13-weekly-pack/"}
    assert rel.pack_url(WEEK) == "https://getcomics.org/other-comics/2026-11-25-weekly-pack/"
    assert rel.wednesdays(date(2026, 11, 23), date(2026, 12, 9)) == [
        date(2026, 11, 25), date(2026, 12, 2), date(2026, 12, 9)]


def build_cv(path: Path) -> Path:
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE cv_publisher(id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE cv_volume(id INTEGER PRIMARY KEY, name TEXT, aliases TEXT, start_year TEXT,
                               count_of_issues INTEGER, publisher_id INTEGER);
        CREATE TABLE cv_issue(id INTEGER PRIMARY KEY, volume_id INTEGER, name TEXT, issue_number TEXT,
                              cover_date TEXT, store_date TEXT, image_url TEXT);
    """)
    con.executemany("INSERT INTO cv_publisher VALUES (?,?)",
                    [(10, "DC Comics"), (31, "Marvel"), (364, "Dark Horse Comics"), (2000, "Mad Cave Studios")])
    con.executemany("INSERT INTO cv_volume VALUES (?,?,?,?,?,?)", [
        (1, "Batman: Bad Seeds", None, "2026", 6, 10),
        (2, "Batman 2026 Annual", None, "2027", 1, 10),
        (3, "Uncanny X-Men", None, "2024", 40, 31),
        (4, "Uncanny X-Men", None, "1963", 544, 31),  # same name, no issue that week
        (5, "Concrete: Stars Over Sand", None, "2026", 6, 364),
        (6, "Hotel REM", None, "2023", 1, 2000),
        (7, "The Last Witch", None, "2021", 5, 2000),
    ])
    con.executemany("INSERT INTO cv_issue VALUES (?,?,?,?,?,?,?)", [
        (101, 1, None, "2", "2027-01-01", "2026-11-25", None),
        (102, 1, None, "1", "2026-12-01", "2026-10-28", None),
        (201, 2, None, "1", "2027-01-01", "2026-11-25", None),
        (339, 3, None, "39", "2027-01-01", "2026-11-25", None),
        (439, 4, None, "39", "1967-12-01", None, None),
        (505, 5, None, "5", "2027-01-01", None, None),  # no store date: found by name
        (601, 6, None, "1", "2023-06-21", "2023-06-21", None),  # years away: not this one
    ])
    con.commit()
    con.close()
    return path


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    path = build_cv(tmp_path / "localcv.db")
    cv = LocalCV(path)
    cv.build_index()
    cv.close()
    return Settings(localcv_path=path, learned_path=tmp_path / "learned.db")


def _ids(path: Path) -> dict[str, int | None]:
    with closing(sqlite3.connect(path)) as con:
        return dict(con.execute("SELECT title, issue_id FROM release"))


def test_update_reads_weeks_and_matches(settings, tmp_path):
    asked = []

    def fetch(url):
        asked.append(url)
        if "tag/marvel-week" in url:
            return '<a href="https://getcomics.org/other-comics/2026-12-01-weekly-pack/">x</a>'
        if url == rel.pack_url(WEEK):
            return PAGE
        if url.endswith("2026-12-01-weekly-pack/"):  # posted on the Tuesday
            return PAGE.replace("Uncanny X-Men #39", "Uncanny X-Men #40")
        return None

    res = rel.update(settings.resolved_releases_path, LocalCV(settings.localcv_path), today=date(2026, 12, 3),
                     since=date(2026, 11, 18), fetch=fetch, pause=0)
    assert res.read == ["2026-11-25", "2026-12-02"]
    assert res.not_found == ["2026-11-18"]
    # Wednesday, then a day either side; the listing gave 12-02's exact address
    assert rel.pack_url(date(2026, 11, 17)) in asked and rel.pack_url(date(2026, 12, 2)) not in asked
    with closing(sqlite3.connect(settings.resolved_releases_path)) as con:
        got = dict(con.execute("SELECT title, issue_id FROM release WHERE week = '2026-11-25'"))
        assert con.execute("SELECT pack_date FROM week WHERE week = '2026-12-02'").fetchone() == ("2026-12-01",)
    assert got["Batman - Bad Seeds #2"] == 101
    assert got["Batman 2026 Annual #1"] == 201
    assert got["Uncanny X-Men #39"] == 339  # the 2024 volume, with that week's store date
    assert got["Concrete - Stars Over Sand #5"] == 505  # by name: no store date in ComicVine
    assert got["Hotel REM"] is None  # the only Hotel REM #1 came out in 2023
    assert got["Navigating with You Vol. 2"] is None

    # releases for the review tabs
    assert rel.release_counts(settings.resolved_releases_path, [1, 3, 4]) == {1: 1, 3: 1}
    assert rel.released_issues(settings.resolved_releases_path, [101, 102, 339]) == {101: "2026-11-25",
                                                                                     339: "2026-11-25"}
    assert rel.has_releases(settings.resolved_releases_path)


def test_a_pack_with_the_wrong_year_in_its_address(settings):
    """The April 22, 2026 pack is at 2025-04-22; the 2025 week keeps its own page."""
    misdated = "https://getcomics.org/other-comics/2025-04-22-weekly-pack/"
    pages = {misdated: PAGE, rel.pack_url(date(2025, 4, 23)): PAGE}
    path = settings.resolved_releases_path
    cv = LocalCV(settings.localcv_path)
    for today in (date(2025, 4, 23), date(2026, 4, 22)):
        res = rel.update(path, cv, today=today, since=today, fetch=pages.get, pause=0)
        assert res.read == [today.isoformat()]
    with closing(sqlite3.connect(path)) as con:
        assert con.execute("SELECT week, pack_date, url FROM week ORDER BY week").fetchall() == [
            ("2025-04-23", "2025-04-23", rel.pack_url(date(2025, 4, 23))),
            ("2026-04-22", "2026-04-22", misdated)]


def test_weeks_read_are_not_read_again_unless_recent(settings):
    path = settings.resolved_releases_path
    with closing(rel.connect(path)) as con:
        rel.save_week(con, date(2026, 1, 7), "u", date(2026, 1, 7), rel.parse_pack(PAGE))
        rel.save_week(con, date(2026, 1, 14), None, None, None)
        todo = rel.weeks_to_read(con, date(2026, 2, 4), since=date(2026, 1, 1))
    # Jan 7 is done; Jan 14 had no pack, so it's tried again; the last three weeks are read again
    assert todo == [date(2026, 1, 14), date(2026, 1, 21), date(2026, 1, 28), date(2026, 2, 4)]


def test_search_finds_packs_with_odd_addresses():
    results = """<h2><a href="https://getcomics.org/other-comics/2020-03-09-weekly-pack/">2022.03.09 Weekly Pack</a></h2>
    <h2><a href="https://getcomics.org/other-comics/2022-03-19-weekly-pack/">2022.03.19 Weekly Pack</a></h2>
    <h2><a href="https://getcomics.org/marvel/x-men-1/">X-Men #1</a></h2>"""
    assert rel.find_in_search(results, date(2022, 3, 9)).endswith("2020-03-09-weekly-pack/")  # by its title
    assert rel.find_in_search(results, date(2022, 3, 16)).endswith("2022-03-19-weekly-pack/")  # 3 days off
    assert rel.find_in_search(results, date(2022, 3, 2)) is None
    assert rel.search_url(date(2022, 3, 9)) == "https://getcomics.org/?s=2022.03.09+weekly+pack"


def test_picks_survive_matching_and_reading_again(settings):
    path = settings.resolved_releases_path
    cv = LocalCV(settings.localcv_path, settings.resolved_index_path)
    with closing(rel.connect(path)) as con:
        rel.save_week(con, WEEK, "u", WEEK, rel.parse_pack(PAGE))
        rel.match(con, cv)
    cv.close()
    with closing(sqlite3.connect(path)) as con:
        ids = dict(con.execute("SELECT title, id FROM release"))
    assert rel.pick_issue(settings, [ids["Hotel REM"]], 601) == "Hotel REM (2023) #1"
    rel.set_issue(path, [ids["Navigating with You Vol. 2"]], None, None)
    with pytest.raises(rel.ReleasesError, match="no issue 4000-999"):
        rel.pick_issue(settings, [ids["The Last Witch #1 (of #5)"]], 999)

    rel.rematch(settings, again=True)
    cv = LocalCV(settings.localcv_path, settings.resolved_index_path)
    with closing(rel.connect(path)) as con:  # the page read again, one title gone
        rel.save_week(con, WEEK, "u", WEEK, rel.parse_pack(PAGE.replace("Batman 2026 Annual #1", "")))
    cv.close()
    got = _ids(path)
    assert got["Hotel REM"] == 601 and got["Batman - Bad Seeds #2"] == 101
    assert "Batman 2026 Annual #1" not in got
    st = rel.status(path)
    assert (st.weeks, st.titles, st.skipped) == (1, 6, 1)
    assert [r["title"] for r in rel.unmatched(path)] == ["The Last Witch #1 (of #5)"]


def test_similarity_and_publishers():
    assert rel.similarity("batman bad seeds gotham general", "batman bad seeds gotham general") == 1.0
    assert rel.similarity("cruel kingdom", "ec cruel kingdom") >= 0.78
    assert rel.similarity("superman", "batman") < 0.78
    assert rel.publisher_fits("DC", "", "DC Comics")
    assert not rel.publisher_fits("Marvel", "", "DC Comics")
    assert not rel.publisher_fits("Marvel", "", "Marvel UK/Panini UK")
    assert rel.publisher_fits("Indie", "DH", "Dark Horse Comics")
    assert rel.publisher_fits("Indie", "BOOM STUDIOS", "Boom! Studios")
    assert rel.publisher_fits("Indie", "2000AD", "Rebellion")


def test_no_releases_file(tmp_path):
    missing = tmp_path / "none.db"
    assert not rel.has_releases(missing)
    assert rel.release_counts(missing, [1]) == {}
    assert rel.status(missing).weeks == 0
    assert not missing.exists()


# ---------- before the weekly packs (2015 to March 2020) ----------

OLD_DC = """<article><section class="post-contents"><h2>The Story</h2>
<p>This DC Week+ for 1st April, 2015 contains :</p>
<ul><li>Arkham Manor Endgame #1 (One Shot)</li><li>Batman Eternal #52</li></ul>
<p><strong>Vertigo</strong></p>
<ul><li>Names #8 (of 9)</li></ul>
<h2>Free DC Comic Download</h2>
<p><strong>2015.04.01 DC Week+ Free Download</strong><br/><strong>Language :</strong> English</p>
<ul><li>Some sidebar thing</li></ul>
<p>Notes :</p><ul><li>If you have any difficulties to download the files, see the how-to page.</li></ul>
</section></article>"""

OLD_MARVEL = """<article><section class="post-contents"><h2>The Story – 2018.10.17 Marvel Week+</h2>
<p><strong>Marvel Week+ for October 17th, 2018 consist of : </strong></p>
<ul><li><strong>Daredevil #609 : <a href="https://getcomics.org/marvel/daredevil-609-2018/">Download</a> |
 <a href="https://readcomicsonline.ru/comic/daredevil-2016/609">Read Online</a></strong></li>
<li><strong><a href="https://getcomics.org/marvel/falcon-2-2017/">Falcon #2</a></strong></li></ul>
<h2>Free Marvel Comic Download</h2></section></article>"""

PACK_2020 = """<article><section class="post-contents"><h2>The Story – 2020.04.01 Weekly Pack</h2>
<p><strong>Weekly Pack for April 1st, 2020 consist of :</strong></p>
<p><span><strong>DC COMICS:</strong></span></p>
<ul><li><strong>gen-Lock #13 : <a href="https://getcomics.info/dc/gen-lock-13-2020/">Download</a></strong></li></ul>
<p><span><strong>2000AD:</strong></span></p>
<ul><li><strong>2000AD #2175 : <a href="https://getcomics.info/x/">Download</a></strong></li></ul>
</section></article>"""


def test_parse_old_posts():
    dc = rel.parse_page(OLD_DC, "DC", "u")
    assert [(e.group, e.label, e.title) for e in dc] == [
        ("DC", "", "Arkham Manor Endgame #1 (One Shot)"), ("DC", "", "Batman Eternal #52"),
        ("DC", "Vertigo", "Names #8 (of 9)")]
    assert dc[2].number == "8" and dc[0].url == "u"
    marvel = rel.parse_page(OLD_MARVEL, "Marvel")
    assert [(e.title, e.number, e.year_hint) for e in marvel] == [("Daredevil #609", "609", 2016),
                                                                  ("Falcon #2", "2", None)]
    pack = rel.parse_pack(PACK_2020)  # section names in bold lines, no INDIE COMICS heading
    assert [(e.group, e.label, e.title) for e in pack] == [("DC", "", "gen-Lock #13"),
                                                           ("Indie", "2000AD", "2000AD #2175")]


def _listing(urls, last=3):
    return "".join(f'<h2><a href="https://getcomics.org/{u}/">x</a></h2>' for u in urls) + \
        "".join(f'<a href="https://getcomics.org/tag/t/page/{n}/">{n}</a>' for n in range(2, last + 1))


def test_listed_posts():
    page = _listing(["dc/2015-01-07-dc-week-free-download", "other-comics/2018-08-01-indie-week-2",
                     "other-comics/2020-04-22-weekly-pack", "dc/batman-1-2015"])
    assert rel.listed_posts(page, "dc-week") == [
        (date(2015, 1, 7), "https://getcomics.org/dc/2015-01-07-dc-week-free-download/", "DC"),
        (date(2018, 8, 1), "https://getcomics.org/other-comics/2018-08-01-indie-week-2/", "Indie")]


def test_update_reads_old_weeks_from_the_listings(settings):
    pages = {  # one listing each; Marvel's has packs on page 1 and the old posts on page 2
        "tag/marvel-week/": _listing(["other-comics/2020-04-22-weekly-pack"], last=2),
        "tag/marvel-week/page/2/": _listing(["marvel/2018-10-17-marvel-week"], last=2),
        "tag/dc-week/": _listing(["dc/2018-10-16-dc-week", "dc/2018-10-10-dc-week"], last=1),
        "tag/image-week/": _listing([], last=1),
        "tag/indie-week/": _listing([], last=1),
        "marvel/2018-10-17-marvel-week/": OLD_MARVEL,
        "dc/2018-10-16-dc-week/": OLD_DC,
        "dc/2018-10-10-dc-week/": OLD_DC.replace("Batman Eternal #52", "Batman Eternal #51"),
    }
    asked = []

    def fetch(url):
        asked.append(url)
        return pages.get(url.replace("https://getcomics.org/", ""))

    path = settings.resolved_releases_path
    res = rel.update(path, LocalCV(settings.localcv_path), today=date(2018, 10, 24), since=date(2018, 10, 3),
                     fetch=fetch, pause=0)
    assert res.read == ["2018-10-10", "2018-10-17"] and res.not_found == ["2018-10-03", "2018-10-24"]
    with closing(sqlite3.connect(path)) as con:
        rows = con.execute("SELECT week, grp, label, title, url FROM release ORDER BY week, grp, title").fetchall()
        assert ("2018-10-17", "DC", "Vertigo", "Names #8 (of 9)",
                "https://getcomics.org/dc/2018-10-16-dc-week/") in rows
        assert ("2018-10-17", "Marvel", "", "Daredevil #609",
                "https://getcomics.org/marvel/2018-10-17-marvel-week/") in rows
        assert con.execute("SELECT pack_date FROM week WHERE week = '2018-10-17'").fetchone() == ("2018-10-16",)
    # The listings are read once, and old weeks with no post aren't tried again.
    with closing(rel.connect(path)) as con:
        # (the last three weeks are read again, as always; Oct 3 had no post and stays done)
        assert rel.weeks_to_read(con, date(2018, 10, 24), since=date(2018, 10, 3)) == [
            date(2018, 10, 10), date(2018, 10, 17), date(2018, 10, 24)]
    asked.clear()
    rel.update(path, LocalCV(settings.localcv_path), today=date(2018, 10, 24), since=date(2018, 10, 3),
               fetch=fetch, pause=0)
    assert not [u for u in asked if "/tag/" in u]


def test_opens_a_file_from_before_the_page_column(tmp_path):
    path = tmp_path / "old.db"
    with closing(sqlite3.connect(path)) as con:
        con.executescript("""CREATE TABLE release (id INTEGER PRIMARY KEY, week TEXT NOT NULL, grp TEXT NOT NULL,
            label TEXT NOT NULL DEFAULT '', title TEXT NOT NULL, series TEXT NOT NULL, number TEXT,
            extra TEXT NOT NULL DEFAULT '', year_hint INTEGER, issue_id INTEGER, volume_id INTEGER,
            how TEXT NOT NULL DEFAULT '', UNIQUE (week, grp, label, title));""")
    with closing(rel.connect(path)) as con:
        assert "url" in {r[1] for r in con.execute("PRAGMA table_info(release)")}
        rel.save_week(con, WEEK, "u", WEEK, rel.parse_pack(PAGE))
        assert con.execute("SELECT DISTINCT url FROM release").fetchall() == [("u",)]


def _row(title, grp="DC", label="", week="2026-11-25"):
    series, number, extra = rel.parse_title(title)
    return {"id": 1, "week": week, "grp": grp, "label": label, "title": title, "series": series,
            "number": number, "extra": extra, "year_hint": None, "url": ""}


def test_a_section_is_its_publisher(settings):
    """A title in the Marvel section is matched to a Marvel volume, unless another's has its name."""
    cv = LocalCV(settings.localcv_path, settings.resolved_index_path)
    try:
        dated = rel._dated_issues(cv, date(2026, 11, 17), date(2026, 12, 3))
        assert rel.match_by_date(_row("Uncanny X-Men #39", "Marvel"), date(2026, 11, 25), dated) == (339, 3)
        # In the DC section, Marvel's only with the name exactly (a co-publication)
        assert rel.match_by_date(_row("Uncanny X-Men #39", "DC"), date(2026, 11, 25), dated) == (339, 3)
        assert rel.match_by_date(_row("X-Men #39", "DC"), date(2026, 11, 25), dated) is None
        assert rel.match_by_date(_row("X-Men #39", "Marvel"), date(2026, 11, 25), dated) == (339, 3)
    finally:
        cv.close()


def test_choices_for_a_title(settings):
    with closing(sqlite3.connect(settings.localcv_path)) as con:  # as localcv.db has it
        con.execute("ALTER TABLE cv_issue ADD COLUMN site_detail_url TEXT")
        con.commit()
    cv = LocalCV(settings.localcv_path, settings.resolved_index_path)
    try:
        # The volume with that issue on sale that week first; the 1963 one has no such date
        got = rel.choices(cv, _row("Uncanny X-Men #39", "Marvel"))
        assert [(c.volume.id, c.issue.id if c.issue else None, c.near) for c in got][:2] == \
            [(3, 339, True), (4, 439, False)]
        # In the DC section: Marvel's volumes are there, marked; a volume link finds just it
        assert not any(c.fits_publisher for c in rel.choices(cv, _row("Uncanny X-Men #39", "DC")))
        assert [c.volume.id for c in rel.choices(cv, _row("Uncanny X-Men #39", "DC"), query="4050-3")] == [3]
        # An issue link: that issue's number; no number on the page: #1
        got = rel.choices(cv, _row("Batman - Bad Seeds"), query="https://comicvine.gamespot.com/x/4000-101/")
        assert got[0].issue.id == 101
        got = rel.choices(cv, _row("Batman - Bad Seeds", week="2026-10-28"))
        assert got[0].volume.id == 1 and got[0].issue.id == 102 and got[0].near
        # A different number typed in
        assert rel.choices(cv, _row("Batman - Bad Seeds"), number="2")[0].issue.id == 101
    finally:
        cv.close()


def test_matched_again_when_localcv_changes(settings):
    """Titles localcv.db didn't have are matched once it does: a newer localcv.db, or issues added."""
    path = settings.resolved_releases_path
    cv = LocalCV(settings.localcv_path, settings.resolved_index_path)
    with closing(rel.connect(path)) as con:
        rel.save_week(con, WEEK, "u", WEEK, rel.parse_pack(PAGE))
        rel.match(con, cv)
    cv.close()
    assert "The Last Witch #1 (of #5)" in [r["title"] for r in rel.unmatched(path)]
    assert not rel.localcv_changed(path, settings.localcv_path)  # just tried against this one
    assert rel.rematch_if_localcv_changed(settings) is None

    # localcv.db gets The Last Witch #1, on sale that week
    with closing(sqlite3.connect(settings.localcv_path)) as con:
        con.execute("INSERT INTO cv_issue VALUES (701, 7, NULL, '1', '2027-01-01', '2026-11-25', NULL)")
        con.commit()
    assert rel.localcv_changed(path, settings.localcv_path)
    # The search index is out of date now: rebuilding the indexes matches them instead
    assert rel.rematch_if_localcv_changed(settings) is None
    cv = LocalCV(settings.localcv_path, settings.resolved_index_path)
    cv.build_index()
    cv.close()
    res = rel.rematch_if_localcv_changed(settings)
    assert res.matched >= 1 and _ids(path)["The Last Witch #1 (of #5)"] == 701
    assert not rel.localcv_changed(path, settings.localcv_path)
    assert rel.rematch_if_localcv_changed(settings) is None


def test_nothing_to_match_means_no_change(settings, tmp_path):
    assert not rel.localcv_changed(tmp_path / "none.db", settings.localcv_path)
    path = settings.resolved_releases_path
    with closing(rel.connect(path)) as con:
        rel.save_week(con, WEEK, "u", WEEK, [])
    assert not rel.localcv_changed(path, settings.localcv_path)  # no titles waiting
