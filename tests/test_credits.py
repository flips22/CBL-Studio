import json
import os
import sqlite3
from contextlib import closing

import pytest

from cblstudio.core import credits as cr
from cblstudio.core.localcv import LocalCV


def _chars(*pairs):
    return json.dumps([{"id": i, "name": n} for i, n in pairs])


def _people(*triples):
    return json.dumps([{"id": i, "name": n, "role": r} for i, n, r in triples])


@pytest.fixture
def credit_cv(tmp_path):
    path = tmp_path / "localcv.db"
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE cv_publisher(id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE cv_volume(id INTEGER PRIMARY KEY, name TEXT, aliases TEXT, start_year TEXT,
            publisher_id INTEGER, count_of_issues INTEGER, description TEXT, image_url TEXT);
        CREATE TABLE cv_issue(id INTEGER PRIMARY KEY, volume_id INTEGER, name TEXT, issue_number TEXT,
            cover_date TEXT, description TEXT, character_credits TEXT, person_credits TEXT);
        CREATE TABLE cv_person(id INTEGER PRIMARY KEY, name TEXT);
        INSERT INTO cv_publisher VALUES (31, 'Marvel'), (99, 'Panini Comics');
        INSERT INTO cv_person VALUES (100, 'Jonathan Hickman');
        """
    )
    con.executemany("INSERT INTO cv_volume VALUES (?,?,?,?,?,?,?,?)", [
        (1, "Fantastic Four", None, "2009", 31, 2, "The ongoing series.", None),
        (2, "FF", None, "2011", 31, 1, "A spin-off series.", None),
        (3, "Fantastic Four Omnibus", None, "2015", 31, 1, "Collects Fantastic Four #570-588.", None),
        (4, "Fantastastici Quattro", None, "2010", 99, 1, "Italian edition.", None),
    ])
    con.executemany("INSERT INTO cv_issue VALUES (?,?,?,?,?,?,?,?)", [
        (11, 1, None, "570", "2009-10-01", None,
         _chars((4337, "Alicia Masters"), (2048, "Reed Richards")),
         _people((100, "J. Hickman", "writer"), (200, "Dale Eaglesham", "penciler, inker"))),
        (12, 1, None, "571", "2009-11-01", None,
         _chars((2048, "Reed Richards")),
         _people((100, "J. Hickman", "writer, cover"))),
        (21, 2, None, "1", "2011-03-01", None, _chars((2048, "Reed Richards")),
         _people((100, "J. Hickman", "writer"))),
        (31, 3, None, "1", "2015-01-01", None, "[]", _people((100, "J. Hickman", "writer"))),
        (41, 4, None, "1", "2010-01-01", None, "", None),
    ])
    con.commit()
    con.close()
    cv = LocalCV(path, tmp_path / "cblstudio-index.db")
    yield cv
    cv.close()


def test_build_and_search(credit_cv):
    assert cr.credits_status(credit_cv) == "missing"
    assert cr.build_credits(credit_cv) == (2, 2)
    assert cr.credits_status(credit_cv) == "ok"

    reed = cr.search(credit_cv, "character", "reed rich")
    assert [(c.id, c.name, c.volumes, c.issues) for c in reed] == [(2048, "Reed Richards", 2, 3)]
    assert cr.search(credit_cv, "character", "4005-4337")[0].name == "Alicia Masters"
    hickman = cr.search(credit_cv, "person", "hickman")[0]
    assert hickman.name == "Jonathan Hickman"  # cv_person's spelling wins
    assert (hickman.volumes, hickman.issues) == (3, 4)
    assert hickman.url("person") == "https://comicvine.gamespot.com/person/4040-100/"


def test_volumes_for_person_with_roles_and_types(credit_cv):
    cr.build_credits(credit_cv)
    rows = {r.volume.name: r for r in cr.volumes_for(credit_cv, "person", 100)}
    assert set(rows) == {"Fantastic Four", "FF", "Fantastic Four Omnibus"}
    assert rows["Fantastic Four"].issues == 2 and rows["Fantastic Four"].roles == "cover, writer"
    assert rows["Fantastic Four Omnibus"].volume.type == "Reprint"
    assert rows["Fantastic Four"].years == {2009: 2}
    assert rows["FF"].years == {2011: 1}
    reed = {r.volume.name: r.years for r in cr.volumes_for(credit_cv, "character", 2048)}
    assert reed == {"Fantastic Four": {2009: 2}, "FF": {2011: 1}}
    artist = cr.volumes_for(credit_cv, "person", 200)
    assert [(r.volume.name, r.roles) for r in artist] == [("Fantastic Four", "inker, penciler")]
    assert cr.role_groups("inker, penciler") == {"Artist"}
    assert cr.role_groups("cover, writer") == {"Cover", "Writer"}


def test_years_text_round_trip():
    assert cr.parse_years("1940:2,2015:1") == {1940: 2, 2015: 1}
    assert cr.parse_years("") == {}
    assert cr._year("2015-03-01") == 2015 and cr._year(None) is None and cr._year("0000-00-00") is None


def test_old_index_is_flagged_and_still_readable(credit_cv):
    cr.build_credits(credit_cv)
    with closing(sqlite3.connect(cr.credits_path(credit_cv))) as db, db:  # make it look like a version-1 index
        db.execute("UPDATE meta SET value='1' WHERE key='schema'")
        db.execute("ALTER TABLE person_volume DROP COLUMN years")
    assert cr.credits_status(credit_cv) == "old"
    rows = cr.volumes_for(credit_cv, "person", 100)
    assert len(rows) == 3 and all(r.years == {} for r in rows)


def test_stale_after_localcv_changes(credit_cv):
    cr.build_credits(credit_cv)
    later = credit_cv.path.stat().st_mtime + 10
    os.utime(credit_cv.path, (later, later))
    assert cr.credits_status(credit_cv) == "stale"


def test_appearances_as_a_reading_list(localcv_path):
    import json
    import sqlite3

    from cblstudio.core import credits as cr
    from cblstudio.core.cbl import to_xml
    from cblstudio.core.localcv import LocalCV
    from cblstudio.core.yearreview import load_volumes_by_id

    con = sqlite3.connect(localcv_path)
    for col in ("character_credits", "person_credits", "store_date"):
        con.execute(f"ALTER TABLE cv_issue ADD COLUMN {col} TEXT")
    issues = con.execute("SELECT id, cover_date FROM cv_issue WHERE volume_id = 162403 "
                         "ORDER BY CAST(issue_number AS INT)").fetchall()
    doom = json.dumps([{"id": 7, "name": "Doctor Doom"}])
    writer = json.dumps([{"id": 9, "name": "Ryan North", "role": "writer"}])
    artist = json.dumps([{"id": 9, "name": "Ryan North", "role": "cover"}])
    con.execute("UPDATE cv_issue SET character_credits = ?, person_credits = ?, store_date = '2025-03-05' "
                "WHERE id = ?", (doom, writer, issues[0][0]))
    con.execute("UPDATE cv_issue SET character_credits = ?, person_credits = ?, store_date = '2025-01-01' "
                "WHERE id = ?", (doom, artist, issues[2][0]))
    con.commit()
    con.close()
    cv = LocalCV(localcv_path)
    try:
        vols = load_volumes_by_id(cv, [162403])
        by_cover = cr.appearances(cv, "character", 7, vols, order="cover")
        assert [a.number for a in by_cover] == ["1", "3"]
        by_store = cr.appearances(cv, "character", 7, vols, order="publish")
        assert [a.number for a in by_store] == ["3", "1"]  # #3's store date is earlier here
        assert [a.number for a in cr.appearances(cv, "person", 9, vols, roles={"Writer"})] == ["1"]
        assert len(cr.appearances(cv, "person", 9, vols)) == 2
        assert cr.appearances(cv, "character", 8, vols) == []

        rl = cr.appearances_list("Doom (Appearances)", by_cover)
        xml = to_xml(rl)
        assert "<Name>Doom (Appearances)</Name>" in xml and xml.count("<Book ") == 2
        assert f'Issue="{issues[0][0]}"' in xml and 'Series="162403"' in xml
        assert rl.books[0].volume == "2025" and rl.books[0].year == issues[0][1][:4]
    finally:
        cv.close()


def test_teams_like_characters(credit_cv):
    with closing(sqlite3.connect(credit_cv.path)) as con, con:
        con.execute("ALTER TABLE cv_issue ADD COLUMN team_credits TEXT")
        ff = json.dumps([{"id": 1621, "name": "Fantastic Four"}])
        con.execute("UPDATE cv_issue SET team_credits = ? WHERE id IN (11, 12, 21)", (ff,))
        con.execute("UPDATE cv_issue SET team_credits = ? WHERE id = 31",
                    (json.dumps([{"id": 1621, "name": "Fantastic Four"}, {"id": 1621, "name": "Fantastic Four"}]),))
    os.utime(credit_cv.path)
    cr.build_credits(credit_cv)
    team = cr.search(credit_cv, "team", "fantastic")
    assert [(t.id, t.volumes, t.issues) for t in team] == [(1621, 3, 4)]  # listed twice on #31: one issue
    assert team[0].url("team") == "https://comicvine.gamespot.com/team/4060-1621/"
    rows = {r.volume.name: (r.issues, r.years) for r in cr.volumes_for(credit_cv, "team", 1621)}
    assert rows == {"Fantastic Four": (2, {2009: 2}), "FF": (1, {2011: 1}), "Fantastic Four Omnibus": (1, {2015: 1})}
    vols = [r.volume for r in cr.volumes_for(credit_cv, "team", 1621)]
    assert [a.number for a in cr.appearances(credit_cv, "team", 1621, vols)] == ["570", "571", "1", "1"]
    # Characters and people are unchanged.
    assert cr.search(credit_cv, "character", "reed")[0].issues == 3


def test_a_localcv_without_team_credits_has_no_teams(credit_cv):
    cr.build_credits(credit_cv)
    assert cr.search(credit_cv, "team", "fantastic") == []
    with closing(sqlite3.connect(cr.credits_path(credit_cv))) as db, db:  # an index from before teams
        db.execute("DROP TABLE team_volume")
    assert cr.volumes_for(credit_cv, "team", 1621) == []


def test_added_issues_update_team_credits(credit_cv):
    with closing(sqlite3.connect(credit_cv.path)) as con, con:
        con.execute("ALTER TABLE cv_issue ADD COLUMN team_credits TEXT")
    cr.build_credits(credit_cv)
    with closing(sqlite3.connect(credit_cv.path)) as con, con:
        con.execute("INSERT INTO cv_issue VALUES (13, 1, NULL, '572', '2009-12-01', NULL, '[]', NULL, ?)",
                    (json.dumps([{"id": 1621, "name": "Fantastic Four"}]),))
    cr.refresh_credits_volumes(credit_cv, [1])
    assert [(t.volumes, t.issues) for t in cr.search(credit_cv, "team", "fantastic")] == [(1, 1)]
    assert cr.search(credit_cv, "character", "reed")[0].issues == 3
