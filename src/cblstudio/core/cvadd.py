"""Issues added to localcv.db by hand, from ComicVine's API.

The daily updates of localcv.db sometimes miss an issue. Data management fetches it
(and its volume and publisher, when localcv.db doesn't have them) with your own
ComicVine API key, and writes it into localcv.db.

What was fetched is also kept in learned.db (table cv_added, ComicVine's answers as
they came), so a freshly downloaded localcv.db can get the same issues again without
asking ComicVine: `reinject`. That never replaces a row the new localcv.db already has.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from collections.abc import Callable, Iterable
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import requests

API = "https://comicvine.gamespot.com/api/"
HEADERS = {"User-Agent": "CBLStudio/0.1"}
DELAY = 1.0  # seconds between calls: ComicVine allows about 200 an hour per resource

KINDS = ("publisher", "volume", "issue")
PREFIX = {"issue": "4000", "volume": "4050", "publisher": "4010"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS cv_added(
    kind TEXT NOT NULL,      -- issue, volume or publisher
    id INTEGER NOT NULL,     -- its ComicVine id
    data TEXT NOT NULL,      -- ComicVine's answer (the "results" object), JSON
    added TEXT,              -- when it was fetched
    PRIMARY KEY (kind, id)
);
"""

VOLUME_FIELDS = "id,name,aliases,start_year,publisher,count_of_issues,description,image,site_detail_url"
PUBLISHER_FIELDS = "id,name,image,site_detail_url"


class ComicVineError(Exception):
    pass


def parse_ids(text: str) -> list[int]:
    """Issue ids from what you typed: 12345, 4000-12345 or a ComicVine issue address,
    several separated by spaces, commas or lines."""
    ids: list[int] = []
    for part in re.split(r"[\s,;]+", text or ""):
        if not part:
            continue
        m = re.search(r"4000-(\d+)", part) or re.fullmatch(r"(\d+)", part)
        if not m:
            raise ValueError(f"{part!r} isn't an issue id (a number, 4000-number or an issue's address)")
        ids.append(int(m.group(1)))
    return list(dict.fromkeys(ids))


class ComicVine:
    def __init__(self, api_key: str, session: requests.Session | None = None, delay: float = DELAY):
        if not api_key:
            raise ComicVineError("A ComicVine API key is needed (comicvine.gamespot.com/api).")
        self.api_key = api_key
        self.session = session or requests.Session()
        self.delay = delay
        self._last = 0.0

    def get(self, kind: str, cv_id: int, field_list: str = "") -> dict:
        wait = self._last + self.delay - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        params = {"api_key": self.api_key, "format": "json"}
        if field_list:
            params["field_list"] = field_list
        try:
            r = self.session.get(f"{API}{kind}/{PREFIX[kind]}-{cv_id}/", params=params, headers=HEADERS, timeout=30)
        except requests.RequestException as e:
            raise ComicVineError(f"Couldn't reach ComicVine: {e.__class__.__name__}") from None
        finally:
            self._last = time.monotonic()
        if r.status_code in (420, 429):
            raise ComicVineError("ComicVine says too many requests for now; try again in a while.")
        try:
            data = r.json()
        except ValueError:
            raise ComicVineError(f"ComicVine answered {r.status_code} without data.") from None
        code = data.get("status_code")
        if code == 100:
            raise ComicVineError("ComicVine doesn't accept that API key.")
        if code == 101:
            raise ComicVineError(f"ComicVine has no {kind} {PREFIX[kind]}-{cv_id}.")
        if code != 1 or not isinstance(data.get("results"), dict) or not data["results"].get("id"):
            raise ComicVineError(f"ComicVine couldn't give {kind} {cv_id}: {data.get('error') or r.status_code}")
        return data["results"]


# ---------- what's kept in learned.db ----------

def _store(learned_path: Path) -> sqlite3.Connection:
    Path(learned_path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(learned_path)
    db.executescript(SCHEMA)
    return db


def save_records(learned_path: Path, records: Iterable[tuple[str, dict]]) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    with closing(_store(learned_path)) as db, db:
        db.executemany("INSERT OR REPLACE INTO cv_added VALUES (?,?,?,?)",
                       [(kind, int(data["id"]), json.dumps(data, ensure_ascii=False), now)
                        for kind, data in records])


def load_records(learned_path: Path) -> list[tuple[str, dict, str]]:
    """(kind, data, added), publishers first, then volumes, then issues."""
    if not Path(learned_path).is_file():
        return []
    with closing(_store(learned_path)) as db:
        rows = db.execute("SELECT kind, data, added FROM cv_added").fetchall()
    rows.sort(key=lambda r: KINDS.index(r[0]) if r[0] in KINDS else 9)
    return [(kind, json.loads(data), added) for kind, data, added in rows]


def forget_issue(learned_path: Path, issue_id: int) -> int:
    """Stop re-injecting this issue (localcv.db keeps it). Its volume and publisher are
    forgotten too when no other kept issue needs them."""
    records = load_records(learned_path)
    keep_vols = {(d.get("volume") or {}).get("id") for k, d, _ in records if k == "issue" and d["id"] != issue_id}
    vols = {d["id"]: d for k, d, _ in records if k == "volume"}
    keep_pubs = {(vols[v].get("publisher") or {}).get("id") for v in keep_vols if v in vols}
    with closing(_store(learned_path)) as db, db:
        n = db.execute("DELETE FROM cv_added WHERE kind = 'issue' AND id = ?", (issue_id,)).rowcount
        for vid, data in vols.items():
            if vid not in keep_vols:
                db.execute("DELETE FROM cv_added WHERE kind = 'volume' AND id = ?", (vid,))
                pub = (data.get("publisher") or {}).get("id")
                if pub and pub not in keep_pubs:
                    db.execute("DELETE FROM cv_added WHERE kind = 'publisher' AND id = ?", (pub,))
    return n


# ---------- writing into localcv.db ----------

def _image(data: dict) -> str | None:
    return (data.get("image") or {}).get("original_url")


def _json(value) -> str:
    return json.dumps(value or [], ensure_ascii=False)


def _row(kind: str, d: dict) -> dict:
    if kind == "publisher":
        return {"id": d["id"], "name": d.get("name"), "image_url": _image(d), "site_detail_url": d.get("site_detail_url")}
    if kind == "volume":
        return {"id": d["id"], "name": d.get("name"), "aliases": d.get("aliases"), "start_year": d.get("start_year"),
                "publisher_id": (d.get("publisher") or {}).get("id"), "count_of_issues": d.get("count_of_issues"),
                "description": d.get("description"), "image_url": _image(d),
                "site_detail_url": d.get("site_detail_url")}
    return {"id": d["id"], "volume_id": (d.get("volume") or {}).get("id"), "name": d.get("name"),
            "issue_number": d.get("issue_number"), "cover_date": d.get("cover_date"),
            "store_date": d.get("store_date"), "description": d.get("description"), "image_url": _image(d),
            "site_detail_url": d.get("site_detail_url"),
            "character_credits": _json(d.get("character_credits")), "person_credits": _json(d.get("person_credits")),
            "team_credits": _json(d.get("team_credits")), "location_credits": _json(d.get("location_credits")),
            "story_arc_credits": _json(d.get("story_arc_credits")),
            "associated_images": _json(d.get("associated_images"))}


@dataclass
class WriteResult:
    written: dict[str, list[int]] = field(default_factory=lambda: {k: [] for k in KINDS})
    kept: dict[str, list[int]] = field(default_factory=lambda: {k: [] for k in KINDS})  # already there
    volumes: set[int] = field(default_factory=set)  # volumes whose issues or row changed


def write_records(localcv_path: Path, records: Iterable[tuple[str, dict]], replace: bool) -> WriteResult:
    """Put these ComicVine records into localcv.db. With `replace`, rows already there are
    overwritten (fresh from ComicVine); without, they are left alone (re-injecting into a
    newer localcv.db). Volumes that got an issue have their issue count recounted."""
    res = WriteResult()
    with closing(sqlite3.connect(localcv_path, timeout=30)) as db:
        cols = {k: {r[1] for r in db.execute(f"PRAGMA table_info(cv_{k})")} for k in KINDS}
        if not cols["issue"]:
            raise sqlite3.OperationalError(f"{localcv_path} has no cv_issue table")
        with db:
            for kind, data in records:
                row = {k: v for k, v in _row(kind, data).items() if k in cols[kind]}
                there = db.execute(f"SELECT 1 FROM cv_{kind} WHERE id = ?", (row["id"],)).fetchone()
                if there and not replace:
                    res.kept[kind].append(row["id"])
                    continue
                names = ", ".join(row)
                db.execute(f"INSERT OR REPLACE INTO cv_{kind} ({names}) VALUES ({', '.join('?' * len(row))})",
                           list(row.values()))
                res.written[kind].append(row["id"])
                if kind == "volume":
                    res.volumes.add(row["id"])
                elif kind == "issue" and row.get("volume_id"):
                    res.volumes.add(row["volume_id"])
            if "count_of_issues" in cols["volume"]:
                for vid in res.volumes:
                    db.execute("UPDATE cv_volume SET count_of_issues = (SELECT COUNT(*) FROM cv_issue "
                               "WHERE volume_id = ?) WHERE id = ?", (vid, vid))
        try:
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # into the main file, so its date and size change
        except sqlite3.Error:
            pass
    return res


def _keep_indexes_in_step(settings, write: Callable[[], WriteResult]) -> WriteResult:
    """Write, then bring the search and credits indexes up to date for the volumes touched,
    when they matched localcv.db before. Indexes already out of date are left for a rebuild."""
    from .credits import credits_status, refresh_credits_volumes
    from .localcv import LocalCV

    cv = LocalCV(settings.localcv_path, settings.resolved_index_path)
    try:
        search_ok = cv.idx is not None and not cv.index_is_stale()
        credits_ok = credits_status(cv) == "ok"
    finally:
        cv.close()
    res = write()
    if res.volumes and (search_ok or credits_ok):
        cv = LocalCV(settings.localcv_path, settings.resolved_index_path)
        try:
            if search_ok:
                cv.refresh_index_volumes(res.volumes)
            if credits_ok:
                refresh_credits_volumes(cv, res.volumes)
        finally:
            cv.close()
    return res


# ---------- what the app and the command line do ----------

@dataclass
class Added:
    issue_id: int
    label: str = ""            # "Havok & Wolverine: Meltdown (1988) #1"
    error: str = ""
    new: bool = False          # wasn't in localcv.db before
    new_volume: bool = False


def describe(issue: dict, volume: dict | None) -> str:
    vol = (volume or issue.get("volume") or {})
    year = f" ({vol['start_year']})" if (volume or {}).get("start_year") else ""
    return f"{vol.get('name') or '?'}{year} #{issue.get('issue_number') or '?'}"


def add_issues(settings, api_key: str, ids: list[int], progress: Callable[[str], None] | None = None,
               client: ComicVine | None = None) -> list[Added]:
    """Fetch these issues from ComicVine (with their volume, and its publisher when
    localcv.db doesn't have it), write them into localcv.db and keep them in learned.db."""
    say = progress or (lambda _: None)
    cv_api = client or ComicVine(api_key)
    with closing(sqlite3.connect(f"file:{Path(settings.localcv_path).as_posix()}?mode=ro", uri=True)) as db:
        def have(kind: str, cv_id: int) -> bool:
            return db.execute(f"SELECT 1 FROM cv_{kind} WHERE id = ?", (cv_id,)).fetchone() is not None

        out: list[Added] = []
        records: list[tuple[str, dict]] = []
        volumes: dict[int, dict] = {}
        publishers: set[int] = set()
        for n, iid in enumerate(ids, 1):
            item = Added(iid)
            out.append(item)
            try:
                say(f"Issue {n} of {len(ids)}: {PREFIX['issue']}-{iid}")
                issue = cv_api.get("issue", iid)
                vid = (issue.get("volume") or {}).get("id")
                item.new = not have("issue", iid)
                if vid and vid not in volumes:
                    say(f"Issue {n} of {len(ids)}: its volume {PREFIX['volume']}-{vid}")
                    volumes[vid] = cv_api.get("volume", vid, VOLUME_FIELDS)
                    records.append(("volume", volumes[vid]))
                    item.new_volume = not have("volume", vid)
                    pid = (volumes[vid].get("publisher") or {}).get("id")
                    if pid and pid not in publishers and not have("publisher", pid):
                        say(f"Issue {n} of {len(ids)}: its publisher {PREFIX['publisher']}-{pid}")
                        records.append(("publisher", cv_api.get("publisher", pid, PUBLISHER_FIELDS)))
                    publishers.add(pid)
                records.append(("issue", issue))
                item.label = describe(issue, volumes.get(vid))
            except ComicVineError as e:
                item.error = str(e)
                if "API key" in str(e) or "too many" in str(e):
                    for rest in ids[n:]:
                        out.append(Added(rest, error="not tried: " + str(e)))
                    break
    if records:
        records.sort(key=lambda r: KINDS.index(r[0]))
        say("Writing into localcv.db")
        _keep_indexes_in_step(settings, lambda: write_records(settings.localcv_path, records, replace=True))
        save_records(settings.learned_path, records)
    return out


def missing_issues(settings) -> list[int]:
    """Kept issues that localcv.db doesn't have (a newly downloaded one, say)."""
    ids = [d["id"] for kind, d, _ in load_records(settings.learned_path) if kind == "issue"]
    if not ids or not settings.localcv_path or not Path(settings.localcv_path).is_file():
        return []
    with closing(sqlite3.connect(f"file:{Path(settings.localcv_path).as_posix()}?mode=ro", uri=True)) as db:
        return [i for i in ids if not db.execute("SELECT 1 FROM cv_issue WHERE id = ?", (i,)).fetchone()]


def reinject(settings) -> WriteResult:
    """Write every kept issue (and volume and publisher) that localcv.db doesn't have."""
    records = [(kind, d) for kind, d, _ in load_records(settings.learned_path)]
    if not records:
        return WriteResult()
    return _keep_indexes_in_step(settings, lambda: write_records(settings.localcv_path, records, replace=False))


def kept_issues(settings) -> list[dict]:
    """The kept issues for showing: id, label, cover date, added, in localcv.db or not."""
    records = load_records(settings.learned_path)
    vols = {d["id"]: d for kind, d, _ in records if kind == "volume"}
    missing = set(missing_issues(settings))
    out = []
    for kind, d, added in records:
        if kind != "issue":
            continue
        vid = (d.get("volume") or {}).get("id")
        out.append({"id": d["id"], "issue": describe(d, vols.get(vid)), "volume_id": vid,
                    "cover_date": d.get("cover_date") or "", "added": (added or "").replace("T", " "),
                    "in_localcv": d["id"] not in missing,
                    "url": d.get("site_detail_url") or f"https://comicvine.gamespot.com/issue/4000-{d['id']}/"})
    out.sort(key=lambda r: r["added"], reverse=True)
    return out
