"""The People and Characters tabs: every volume a creator worked on or a character appears in.

localcv.db keeps the credits as JSON on each issue (character_credits, person_credits).
Reading all of them takes a few minutes, so they are gathered once into
cblstudio-credits.db, next to the search index:

    character(id, name, volumes, issues)
    person(id, name, volumes, issues)
    character_volume(character_id, volume_id, issues, years)
    person_volume(person_id, volume_id, issues, roles, years)   -- roles: "writer, cover"

years is when those issues came out, "2015:3,2016:1" (cover year: issue count), so a
2015 cover for a 1937 volume counts in 2015.

Rebuild it after refreshing localcv.db (the app and `cblstudio index` offer to).
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .localcv import LocalCV, source_changed
from .yearreview import ReviewVolume, load_volumes_by_id

CREDITS_SCHEMA = 2  # 2: years of the credited issues
KINDS = ("character", "person")


def credits_path(cv: LocalCV) -> Path:
    return cv.index_path.with_name("cblstudio-credits.db")


def credits_status(cv: LocalCV) -> str:
    """"ok", "missing", "old" (built by an older version) or "stale" (older than localcv.db)."""
    path = credits_path(cv)
    if not path.is_file():
        return "missing"
    try:
        with closing(sqlite3.connect(path)) as db:
            meta = dict(db.execute("SELECT key, value FROM meta").fetchall())
    except sqlite3.Error:
        return "missing"
    if int(meta.get("schema", 0)) < CREDITS_SCHEMA:
        return "old"
    if source_changed(meta, cv.path):
        return "stale"
    return "ok"


def _credits(text: str | None) -> list[dict]:
    if not text or text == "[]":
        return []
    try:
        data = json.loads(text)
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def _year(cover) -> int | None:
    text = str(cover or "")[:4]
    return int(text) if text.isdigit() and text != "0000" else None


def _years_text(years: Counter | None) -> str:
    return ",".join(f"{y}:{n}" for y, n in sorted((years or {}).items()))


def parse_years(text: str | None) -> dict[int, int]:
    """"2015:3,2016:1" -> {2015: 3, 2016: 1}"""
    out = {}
    for part in (text or "").split(","):
        year, _, n = part.partition(":")
        if year.isdigit() and n.isdigit():
            out[int(year)] = int(n)
    return out


def _roles(role: str | None) -> list[str]:
    return [r.strip().lower() for r in (role or "").split(",") if r.strip()]


def build_credits(cv: LocalCV, progress: Callable[[int, int], None] | None = None) -> tuple[int, int]:
    """Gather every issue's credits into cblstudio-credits.db.

    Returns (characters, people). progress(done, total) is called with issue counts.
    """
    cols = {r[1] for r in cv.db.execute("PRAGMA table_info(cv_issue)")}
    char_col = "character_credits" if "character_credits" in cols else "NULL"
    person_col = "person_credits" if "person_credits" in cols else "NULL"
    total = cv.db.execute("SELECT COUNT(*) FROM cv_issue").fetchone()[0]

    path = credits_path(cv)
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    out = sqlite3.connect(tmp)
    out.executescript(
        """
        PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE character(id INTEGER PRIMARY KEY, name TEXT, volumes INTEGER, issues INTEGER);
        CREATE TABLE person(id INTEGER PRIMARY KEY, name TEXT, volumes INTEGER, issues INTEGER);
        CREATE TABLE character_volume(character_id INTEGER, volume_id INTEGER, issues INTEGER, years TEXT);
        CREATE TABLE person_volume(person_id INTEGER, volume_id INTEGER, issues INTEGER, roles TEXT,
                                   years TEXT);
        """
    )
    names: dict[str, dict[int, str]] = {"character": {}, "person": {}}
    totals: dict[str, Counter] = {"character": Counter(), "person": Counter()}
    vol_counts: dict[str, Counter] = {"character": Counter(), "person": Counter()}
    char_rows: list[tuple] = []
    person_rows: list[tuple] = []

    def flush_volume(vid, chars: Counter, people: Counter, roles: dict[int, set[str]],
                     years: dict[tuple, Counter]) -> None:
        for cid, n in chars.items():
            char_rows.append((cid, vid, n, _years_text(years.get(("c", cid)))))
            vol_counts["character"][cid] += 1
            totals["character"][cid] += n
        for pid, n in people.items():
            person_rows.append((pid, vid, n, ", ".join(sorted(roles[pid])), _years_text(years.get(("p", pid)))))
            vol_counts["person"][pid] += 1
            totals["person"][pid] += n

    current = None
    chars: Counter = Counter()
    people: Counter = Counter()
    roles: dict[int, set[str]] = defaultdict(set)
    years: dict[tuple, Counter] = defaultdict(Counter)
    done = 0
    rows = cv.db.execute(
        f"SELECT volume_id, cover_date, {char_col}, {person_col} FROM cv_issue ORDER BY volume_id")
    for vid, cover, ctext, ptext in rows:
        if vid != current:
            if current is not None:
                flush_volume(current, chars, people, roles, years)
            current, chars, people = vid, Counter(), Counter()
            roles, years = defaultdict(set), defaultdict(Counter)
        year = _year(cover)
        for c in _credits(ctext):
            cid = c.get("id")
            if isinstance(cid, int):
                chars[cid] += 1
                if year:
                    years[("c", cid)][year] += 1
                names["character"].setdefault(cid, c.get("name") or "")
        seen = set()
        for p in _credits(ptext):
            pid = p.get("id")
            if isinstance(pid, int):
                if pid not in seen:  # one person can have several roles on an issue
                    people[pid] += 1
                    seen.add(pid)
                    if year:
                        years[("p", pid)][year] += 1
                roles[pid].update(_roles(p.get("role")))
                names["person"].setdefault(pid, p.get("name") or "")
        done += 1
        if done % 20000 == 0:
            if len(char_rows) > 50000 or len(person_rows) > 50000:
                out.executemany("INSERT INTO character_volume VALUES (?,?,?,?)", char_rows)
                out.executemany("INSERT INTO person_volume VALUES (?,?,?,?,?)", person_rows)
                char_rows.clear()
                person_rows.clear()
            if progress:
                progress(done, total)
    if current is not None:
        flush_volume(current, chars, people, roles, years)
    out.executemany("INSERT INTO character_volume VALUES (?,?,?,?)", char_rows)
    out.executemany("INSERT INTO person_volume VALUES (?,?,?,?,?)", person_rows)

    # Prefer cv_person's spelling of names when it has one.
    try:
        for pid, name in cv.db.execute("SELECT id, name FROM cv_person"):
            if pid in names["person"] and name:
                names["person"][pid] = name
    except sqlite3.OperationalError:
        pass
    for kind in KINDS:
        out.executemany(f"INSERT INTO {kind} VALUES (?,?,?,?)",
                        [(i, n, vol_counts[kind][i], totals[kind][i]) for i, n in names[kind].items()])
    out.execute("CREATE INDEX character_volume_id ON character_volume(character_id)")
    out.execute("CREATE INDEX person_volume_id ON person_volume(person_id)")
    out.executemany("INSERT INTO meta VALUES (?,?)", [
        ("schema", str(CREDITS_SCHEMA)), *cv.source_stamp(),
        ("built_at", str(time.time()))])
    out.commit()
    out.close()
    path.unlink(missing_ok=True)
    tmp.rename(path)
    if progress:
        progress(total, total)
    return len(names["character"]), len(names["person"])


@dataclass
class Credit:
    id: int
    name: str
    volumes: int
    issues: int

    def url(self, kind: str) -> str:
        return f"https://comicvine.gamespot.com/{kind}/{'4005' if kind == 'character' else '4040'}-{self.id}/"


def search(cv: LocalCV, kind: str, query: str, limit: int = 50) -> list[Credit]:
    """Characters or people whose name contains every word of the query, busiest first.

    A number finds that ComicVine ID ("4005-1443" or "1443").
    """
    assert kind in KINDS
    query = query.strip()
    with closing(sqlite3.connect(credits_path(cv))) as db:
        digits = query.split("-")[-1]
        if digits.isdigit():
            rows = db.execute(f"SELECT id, name, volumes, issues FROM {kind} WHERE id = ?", (int(digits),)).fetchall()
            if rows:
                return [Credit(*r) for r in rows]
        words = query.split()
        if not words:
            return []
        where = " AND ".join(["name LIKE ?"] * len(words))
        rows = db.execute(
            f"SELECT id, name, volumes, issues FROM {kind} WHERE {where} ORDER BY volumes DESC, name LIMIT ?",
            [*(f"%{w}%" for w in words), limit]).fetchall()
    return [Credit(*r) for r in rows]


@dataclass
class CreditVolume:
    volume: ReviewVolume
    issues: int          # issues of this volume the character appears in / the person worked on
    roles: str           # people only: "writer, cover"
    years: dict[int, int]  # cover year of those issues: how many


def volumes_for(cv: LocalCV, kind: str, credit_id: int) -> list[CreditVolume]:
    """Every volume with this character or person, with its type."""
    assert kind in KINDS
    table, col = f"{kind}_volume", f"{kind}_id"
    roles_col = "roles" if kind == "person" else "''"
    with closing(sqlite3.connect(credits_path(cv))) as db:
        has_years = any(r[1] == "years" for r in db.execute(f"PRAGMA table_info({table})"))
        years_col = "years" if has_years else "''"  # an index built before years were kept
        rows = db.execute(f"SELECT volume_id, issues, {roles_col}, {years_col} FROM {table} WHERE {col} = ?",
                          (credit_id,)).fetchall()
    extra = {vid: (n, roles, parse_years(years)) for vid, n, roles, years in rows}
    vols = load_volumes_by_id(cv, extra)
    return [CreditVolume(v, *extra[v.id]) for v in vols]


def role_groups(roles: str) -> set[str]:
    """Plain role names for filtering: writer, artist, cover, colorist, letterer, editor, other."""
    out = set()
    for r in _roles(roles):
        if "writer" in r or "plot" in r or "script" in r:
            out.add("Writer")
        elif r in ("artist", "penciler", "penciller", "inker", "pencils", "inks") or "pencil" in r or "ink" in r:
            out.add("Artist")
        elif "cover" in r:
            out.add("Cover")
        elif "color" in r or "colour" in r:
            out.add("Colorist")
        elif "letter" in r:
            out.add("Letterer")
        elif "editor" in r:
            out.add("Editor")
        else:
            out.add("Other")
    return out


ROLE_GROUPS = ["Writer", "Artist", "Cover", "Colorist", "Letterer", "Editor", "Other"]


# ---------- every issue, for a CBL of someone's appearances ----------

@dataclass
class Appearance:
    issue_id: int
    volume: ReviewVolume
    number: str
    cover_date: str
    store_date: str

    def date(self, order: str) -> str:
        """The date to sort by: "cover", or "publish" (the store date, else the cover date)."""
        return (self.store_date or self.cover_date) if order == "publish" else self.cover_date


def appearances(cv: LocalCV, kind: str, credit_id: int, volumes: list[ReviewVolume],
                roles: set[str] | None = None, order: str = "cover") -> list[Appearance]:
    """Every issue of these volumes this character appears in, or this person is credited
    on (in one of `roles`, the ROLE_GROUPS, when given), earliest first by `order`.

    Reads the issues' credits from localcv.db, volume by volume, so it only touches the
    volumes you pass (the ones the tab shows)."""
    assert kind in KINDS
    cols = {r[1] for r in cv.db.execute("PRAGMA table_info(cv_issue)")}
    credit_col = "character_credits" if kind == "character" else "person_credits"
    if credit_col not in cols:
        return []
    store_col = "store_date" if "store_date" in cols else "NULL"
    by_id = {v.id: v for v in volumes}
    out: list[Appearance] = []
    ids = list(by_id)
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        rows = cv.db.execute(
            f"SELECT id, volume_id, issue_number, cover_date, {store_col}, {credit_col} FROM cv_issue "
            f"WHERE volume_id IN ({','.join('?' * len(chunk))})", chunk)
        for iid, vid, number, cover, store, text in rows:
            mine = [c for c in _credits(text) if c.get("id") == credit_id]
            if not mine:
                continue
            if roles and kind == "person" and not (role_groups(", ".join(c.get("role") or "" for c in mine)) & roles):
                continue
            out.append(Appearance(iid, by_id[vid], str(number or ""), str(cover or "")[:10], str(store or "")[:10]))
    from .yearreview import _number_key

    out.sort(key=lambda a: (a.date(order) or "9999", a.volume.start_year or 0, a.volume.name.lower(),
                            _number_key(a.number)))
    return out


def appearances_list(name: str, found: list[Appearance]):
    """A ReadingList (for a .cbl) of these issues, in the order given."""
    from .models import Book, ReadingList

    return ReadingList(name, [
        Book(series=a.volume.name, number=a.number, volume=str(a.volume.start_year or ""),
             year=a.cover_date[:4] if a.cover_date[:4].isdigit() else "", series_id=a.volume.id, issue_id=a.issue_id)
        for a in found])


def refresh_credits_volumes(cv: LocalCV, volume_ids) -> None:
    """Bring these volumes' credits in cblstudio-credits.db up to date with localcv.db (after
    issues were added to it here), and record that it matches localcv.db again. Only for a
    credits index that matched localcv.db before the change."""
    cols = {r[1] for r in cv.db.execute("PRAGMA table_info(cv_issue)")}
    char_col = "character_credits" if "character_credits" in cols else "NULL"
    person_col = "person_credits" if "person_credits" in cols else "NULL"
    with closing(sqlite3.connect(credits_path(cv))) as out, out:
        touched: dict[str, set[int]] = {"character": set(), "person": set()}
        names: dict[str, dict[int, str]] = {"character": {}, "person": {}}
        for vid in dict.fromkeys(volume_ids):
            for kind, col in (("character", "character_id"), ("person", "person_id")):
                touched[kind].update(r[0] for r in out.execute(
                    f"SELECT {col} FROM {kind}_volume WHERE volume_id = ?", (vid,)))
                out.execute(f"DELETE FROM {kind}_volume WHERE volume_id = ?", (vid,))
            chars: Counter = Counter()
            people: Counter = Counter()
            roles: dict[int, set[str]] = defaultdict(set)
            years: dict[tuple, Counter] = defaultdict(Counter)
            for cover, ctext, ptext in cv.db.execute(
                    f"SELECT cover_date, {char_col}, {person_col} FROM cv_issue WHERE volume_id = ?", (vid,)):
                year = _year(cover)
                for c in _credits(ctext):
                    cid = c.get("id")
                    if isinstance(cid, int):
                        chars[cid] += 1
                        if year:
                            years[("c", cid)][year] += 1
                        names["character"].setdefault(cid, c.get("name") or "")
                seen = set()
                for p in _credits(ptext):
                    pid = p.get("id")
                    if isinstance(pid, int):
                        if pid not in seen:
                            people[pid] += 1
                            seen.add(pid)
                            if year:
                                years[("p", pid)][year] += 1
                        roles[pid].update(_roles(p.get("role")))
                        names["person"].setdefault(pid, p.get("name") or "")
            out.executemany("INSERT INTO character_volume VALUES (?,?,?,?)",
                            [(cid, vid, n, _years_text(years.get(("c", cid)))) for cid, n in chars.items()])
            out.executemany("INSERT INTO person_volume VALUES (?,?,?,?,?)",
                            [(pid, vid, n, ", ".join(sorted(roles[pid])), _years_text(years.get(("p", pid))))
                             for pid, n in people.items()])
            touched["character"].update(chars)
            touched["person"].update(people)
        for kind, col in (("character", "character_id"), ("person", "person_id")):
            for i in touched[kind]:
                vols, issues = out.execute(
                    f"SELECT COUNT(*), COALESCE(SUM(issues), 0) FROM {kind}_volume WHERE {col} = ?", (i,)).fetchone()
                row = out.execute(f"SELECT name FROM {kind} WHERE id = ?", (i,)).fetchone()
                name = (row[0] if row and row[0] else names[kind].get(i, ""))
                if vols:
                    out.execute(f"INSERT OR REPLACE INTO {kind} VALUES (?,?,?,?)", (i, name, vols, issues))
                else:
                    out.execute(f"DELETE FROM {kind} WHERE id = ?", (i,))
        out.executemany("INSERT OR REPLACE INTO meta VALUES (?,?)", cv.source_stamp())
