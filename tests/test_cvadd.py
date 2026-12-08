"""Data management: issues added to localcv.db from ComicVine, kept and put back."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from cblstudio.config import Settings, load_settings, save_comicvine_key
from cblstudio.core import credits as cr
from cblstudio.core import cvadd
from cblstudio.core.localcv import LocalCV

from conftest import build_localcv

PUB = {"id": 9999, "name": "Epic", "image": {"original_url": "http://x/epic.jpg"},
       "site_detail_url": "https://comicvine.gamespot.com/epic/4010-9999/"}
VOL = {"id": 990001, "name": "Havok & Wolverine: Meltdown", "aliases": "Meltdown", "start_year": "1988",
       "publisher": {"id": 9999, "name": "Epic"}, "count_of_issues": 4, "description": "<p>Four issues.</p>",
       "image": None, "site_detail_url": "https://comicvine.gamespot.com/x/4050-990001/"}


def issue(iid: int, vid: int, number: str, vol_name: str, cover: str, people=()) -> dict:
    return {"id": iid, "volume": {"id": vid, "name": vol_name}, "issue_number": number, "name": None,
            "cover_date": cover, "store_date": None, "description": "", "image": {"original_url": f"http://x/{iid}.jpg"},
            "site_detail_url": f"https://comicvine.gamespot.com/x/4000-{iid}/",
            "character_credits": [{"id": 1443, "name": "Wolverine"}],
            "person_credits": [{"id": p, "name": f"Person {p}", "role": "writer"} for p in people]}


class FakeCV:
    def __init__(self, records: dict[tuple[str, int], dict]):
        self.records = records
        self.calls: list[tuple[str, int]] = []

    def get(self, kind: str, cv_id: int, field_list: str = "") -> dict:
        self.calls.append((kind, cv_id))
        if (kind, cv_id) not in self.records:
            raise cvadd.ComicVineError(f"ComicVine has no {kind} {cv_id}.")
        return self.records[(kind, cv_id)]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    path = build_localcv(tmp_path / "localcv.db")
    with sqlite3.connect(path) as db:  # the real dump keeps credits on each issue
        for col in ("store_date", "description", "character_credits", "person_credits"):
            db.execute(f"ALTER TABLE cv_issue ADD COLUMN {col} TEXT")
    cv = LocalCV(path)
    cv.build_index()
    cr.build_credits(cv)  # both indexes match localcv.db before anything is added
    cv.close()
    return Settings(localcv_path=path, learned_path=tmp_path / "learned.db")


def fake() -> FakeCV:
    return FakeCV({("issue", 501): issue(501, 990001, "1", VOL["name"], "1988-03-01", people=[77]),
                   ("issue", 502): issue(502, 990001, "2", VOL["name"], "1988-04-01"),
                   ("issue", 2127013): issue(2127013, 2127, "13", "The Amazing Spider-Man", "1964-06-01"),
                   ("volume", 990001): VOL, ("publisher", 9999): PUB,
                   ("volume", 2127): {"id": 2127, "name": "The Amazing Spider-Man", "start_year": "1963",
                                      "publisher": {"id": 31}, "count_of_issues": 12}})


def test_parse_ids():
    assert cvadd.parse_ids("123, 4000-456\nhttps://comicvine.gamespot.com/havok/4000-789/ 123") == [123, 456, 789]
    assert cvadd.parse_ids("  ") == []
    with pytest.raises(ValueError):
        cvadd.parse_ids("4050-123")  # a volume, not an issue


def test_add_issue_with_new_volume_and_publisher(settings):
    client = fake()
    done = cvadd.add_issues(settings, "key", [501, 502, 31337], client=client)
    assert [(a.issue_id, a.new, bool(a.error)) for a in done] == [(501, True, False), (502, True, False),
                                                                    (31337, False, True)]
    assert done[0].label == "Havok & Wolverine: Meltdown (1988) #1" and done[0].new_volume
    assert client.calls.count(("volume", 990001)) == 1 and client.calls.count(("publisher", 9999)) == 1
    with sqlite3.connect(settings.localcv_path) as db:
        assert db.execute("SELECT volume_id, issue_number, cover_date FROM cv_issue WHERE id = 501").fetchone() \
            == (990001, "1", "1988-03-01")
        # counted from the issues localcv.db has, not ComicVine's 4
        assert db.execute("SELECT name, start_year, count_of_issues, publisher_id FROM cv_volume WHERE id = 990001") \
            .fetchone() == ("Havok & Wolverine: Meltdown", "1988", 2, 9999)
        assert db.execute("SELECT name FROM cv_publisher WHERE id = 9999").fetchone() == ("Epic",)
    # Matching finds it straight away: the search and credits indexes were kept in step.
    cv = LocalCV(settings.localcv_path)
    try:
        assert not cv.index_is_stale() and cr.credits_status(cv) == "ok"
        assert [v.id for v in cv.find_volumes("Havok & Wolverine: Meltdown")][:1] == [990001]
        assert [v.id for v in cv.find_volumes("Meltdown")][:1] == [990001]  # its alias
        assert sorted(i.number for i in cv.issues_for_volumes([990001])[990001]) == ["1", "2"]
        assert [c.id for c in cr.search(cv, "person", "Person 77")] == [77]
    finally:
        cv.close()
    kept = cvadd.kept_issues(settings)
    assert {r["id"] for r in kept} == {501, 502} and all(r["in_localcv"] for r in kept)


def test_add_issue_to_known_volume_recounts(settings):
    cvadd.add_issues(settings, "key", [2127013], client=fake())
    with sqlite3.connect(settings.localcv_path) as db:
        assert db.execute("SELECT count_of_issues FROM cv_volume WHERE id = 2127").fetchone() == (13,)
        assert db.execute("SELECT count(*) FROM cv_publisher").fetchone()[0] == 4  # Marvel was there already


def test_reinject_into_a_new_localcv(settings, tmp_path):
    cvadd.add_issues(settings, "key", [501, 2127013], client=fake())
    (tmp_path / "new").mkdir()
    fresh = build_localcv(tmp_path / "new" / "localcv.db")
    new = Settings(localcv_path=fresh, learned_path=settings.learned_path)
    assert sorted(cvadd.missing_issues(new)) == [501, 2127013]
    # A newer localcv.db has its own Amazing Spider-Man row: it's left as it is.
    with sqlite3.connect(fresh) as db:
        db.execute("UPDATE cv_volume SET name = 'Amazing Spider-Man (newer)' WHERE id = 2127")
    res = cvadd.reinject(new)
    assert sorted(res.written["issue"]) == [501, 2127013] and res.kept["volume"] == [2127]
    assert cvadd.missing_issues(new) == []
    with sqlite3.connect(fresh) as db:
        assert db.execute("SELECT name, count_of_issues FROM cv_volume WHERE id = 2127").fetchone() \
            == ("Amazing Spider-Man (newer)", 13)
        assert db.execute("SELECT count_of_issues FROM cv_volume WHERE id = 990001").fetchone() == (1,)
    again = cvadd.reinject(new)
    assert again.written["issue"] == [] and sorted(again.kept["issue"]) == [501, 2127013]


def test_forget_issue(settings):
    cvadd.add_issues(settings, "key", [501, 502], client=fake())
    assert cvadd.forget_issue(settings.learned_path, 501) == 1
    kinds = sorted((k, d["id"]) for k, d, _ in cvadd.load_records(settings.learned_path))
    assert kinds == [("issue", 502), ("publisher", 9999), ("volume", 990001)]  # 502 still needs them
    cvadd.forget_issue(settings.learned_path, 502)
    assert cvadd.load_records(settings.learned_path) == []
    with sqlite3.connect(settings.localcv_path) as db:  # localcv.db keeps them
        assert db.execute("SELECT count(*) FROM cv_issue WHERE id IN (501, 502)").fetchone() == (2,)


class FakeResponse:
    def __init__(self, status: int, data):
        self.status_code, self._data = status, data

    def json(self):
        if self._data is None:
            raise ValueError
        return self._data


class FakeSession:
    def __init__(self, response):
        self.response = response
        self.urls = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.urls.append((url, params))
        return self.response


def test_comicvine_answers():
    ok = FakeSession(FakeResponse(200, {"status_code": 1, "results": {"id": 5, "name": "x"}}))
    assert cvadd.ComicVine("k", ok, delay=0).get("issue", 5) == {"id": 5, "name": "x"}
    assert ok.urls[0][0].endswith("/issue/4000-5/") and ok.urls[0][1]["api_key"] == "k"
    for status, data, says in [(200, {"status_code": 100}, "API key"), (404, {"status_code": 101}, "has no issue"),
                               (420, None, "too many"), (502, None, "without data")]:
        with pytest.raises(cvadd.ComicVineError, match=says):
            cvadd.ComicVine("k", FakeSession(FakeResponse(status, data)), delay=0).get("issue", 5)
    with pytest.raises(cvadd.ComicVineError):
        cvadd.ComicVine("")


def test_a_bad_key_stops_the_rest(settings):
    class BadKey(FakeCV):
        def get(self, kind, cv_id, field_list=""):
            self.calls.append((kind, cv_id))
            raise cvadd.ComicVineError("ComicVine doesn't accept that API key.")

    client = BadKey({})
    done = cvadd.add_issues(settings, "key", [501, 502, 503], client=client)
    assert len(client.calls) == 1 and all(a.error for a in done) and done[2].error.startswith("not tried")
    assert cvadd.load_records(settings.learned_path) == []


def test_save_comicvine_key(tmp_path):
    cfg = tmp_path / "cblstudio.toml"
    cfg.write_text('localcv_path = "x.db"\n\n[mylar]\nurl = "http://m"\n', encoding="utf-8")
    s = load_settings(cfg)
    save_comicvine_key(s, " abc ")
    assert load_settings(cfg).comicvine_api_key == "abc" and s.comicvine_api_key == "abc"
    save_comicvine_key(s, "def")
    text = cfg.read_text(encoding="utf-8")
    assert text.count("[comicvine]") == 1 and 'api_key = "def"' in text and 'url = "http://m"' in text
    cfg.write_text('[comicvine]\n# my key\napi_key = "old"\n\n[gui]\npassword = "p"\n', encoding="utf-8")
    save_comicvine_key(load_settings(cfg), "new")
    s2 = load_settings(cfg)
    assert s2.comicvine_api_key == "new" and s2.password == "p" and "# my key" in cfg.read_text(encoding="utf-8")
