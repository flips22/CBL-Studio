"""Your lists, so you can come back to them: where each came from, how far it got,
where it was exported, and the pull request it went into.

Kept in learned.db next to your learned matches and saved edits:

    saved_source  one page, pasted text or HTML file you read lists from. Its contents
                  are kept (compressed), so a list opens again exactly as it was read,
                  even if the page has changed or gone since.
    saved_list    one list from a source, by its list key (see listedits.list_key):
                  rows matched / to review / unmatched when last saved, the file name,
                  the last export, and the pull request (repository, number, branch,
                  file path, and its state and comment count when last checked).

A list is "in progress" until it's exported; "incomplete" while it still has rows to
review or without a match.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import zlib
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS saved_source(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint TEXT UNIQUE NOT NULL,   -- the page address, or a hash of pasted text / an HTML file
    kind TEXT NOT NULL,                 -- url, text or html
    url TEXT,                           -- the page address (url)
    content BLOB,                       -- the page, text or file as read (zlib)
    title TEXT,                         -- e.g. the page title
    list_title TEXT,                    -- pasted text: the name typed for it
    year_from INTEGER, year_to INTEGER, -- the year range used for matching
    merges TEXT,                        -- lists you merged into one (JSON), done again on reopening
    options TEXT,                       -- other choices made while reading (JSON), e.g. {"events": true}
    created TEXT, updated TEXT
);
CREATE TABLE IF NOT EXISTS saved_list(
    key TEXT PRIMARY KEY,               -- listedits.list_key
    source_id INTEGER NOT NULL,
    title TEXT, part TEXT,
    name TEXT,                          -- the .cbl file name you gave it ("" = from the template)
    file_name TEXT,                     -- the file name it had when last saved
    ok INTEGER, review INTEGER, miss INTEGER, deleted INTEGER,
    updated TEXT,
    exported TEXT, export_path TEXT,
    pr_repo TEXT, pr_number INTEGER, pr_url TEXT, pr_fork TEXT, pr_branch TEXT, pr_path TEXT,
    pr_state TEXT,                      -- open, merged or closed, when last checked
    pr_comments INTEGER,                -- comments and review comments, when last checked
    pr_checked TEXT, pr_updated TEXT
);
CREATE INDEX IF NOT EXISTS saved_list_source ON saved_list(source_id);
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


@dataclass
class SavedSource:
    id: int
    kind: str
    url: str
    content: str
    title: str
    list_title: str
    years: tuple[int, int] | None
    merges: list | None = None  # [{"title": ..., "lists": [[part, title], ...]}]
    options: dict | None = None  # {"events": True}: linked events were added (Comic Book Reading Orders)


@dataclass
class SavedList:
    key: str
    source_id: int
    title: str
    part: str
    name: str
    file_name: str
    ok: int
    review: int
    miss: int
    deleted: int
    updated: str
    exported: str
    export_path: str
    pr_repo: str
    pr_number: int | None
    pr_url: str
    pr_fork: str
    pr_branch: str
    pr_path: str
    pr_state: str
    pr_comments: int | None
    pr_checked: str
    pr_updated: str
    source_kind: str = ""
    source_url: str = ""
    source_title: str = ""

    @property
    def incomplete(self) -> bool:
        return bool(self.review or self.miss)

    @property
    def status(self) -> str:
        if self.pr_number:
            return {"merged": "PR merged", "closed": "PR closed"}.get(self.pr_state, "PR open")
        return "Exported" if self.exported else "In progress"


_LIST_COLS = ("key, source_id, title, part, name, file_name, ok, review, miss, deleted, updated, exported, "
              "export_path, pr_repo, pr_number, pr_url, pr_fork, pr_branch, pr_path, pr_state, pr_comments, "
              "pr_checked, pr_updated")


def fingerprint(kind: str, url: str, content: str) -> str:
    if kind == "url":
        return "url:" + url.strip()
    return f"{kind}:" + hashlib.sha1(content.encode("utf-8")).hexdigest()


class SavedLists:
    def __init__(self, path: Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(saved_source)")}
        for col in ("merges", "options"):  # saved by an earlier version
            if col not in cols:
                self.db.execute(f"ALTER TABLE saved_source ADD COLUMN {col} TEXT")
                self.db.commit()

    def close(self) -> None:
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ---------- saving ----------

    def save_source(self, kind: str, url: str, content: str, title: str, list_title: str = "",
                    years: tuple[int, int] | None = None, merges: list | None = None,
                    options: dict | None = None) -> int:
        """Remember where lists came from (again: updated in place). Returns its id."""
        fp = fingerprint(kind, url, content)
        blob = zlib.compress(content.encode("utf-8"))
        y1, y2 = years or (None, None)
        merged = json.dumps(merges or [])
        opts = json.dumps(options or {})
        now = _now()
        row = self.db.execute("SELECT id FROM saved_source WHERE fingerprint = ?", (fp,)).fetchone()
        if row:
            self.db.execute("UPDATE saved_source SET content=?, title=?, list_title=?, year_from=?, year_to=?, "
                            "merges=?, options=?, updated=? WHERE id=?",
                            (blob, title, list_title, y1, y2, merged, opts, now, row[0]))
            sid = row[0]
        else:
            sid = self.db.execute(
                "INSERT INTO saved_source (fingerprint, kind, url, content, title, list_title, year_from, year_to, "
                "merges, options, created, updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (fp, kind, url, blob, title, list_title, y1, y2, merged, opts, now, now)).lastrowid
        self.db.commit()
        return sid

    def save_list(self, key: str, source_id: int, title: str, part: str, name: str, file_name: str,
                  counts: dict[str, int], deleted: int) -> None:
        """Remember a list's progress (rows matched, to review, unmatched) and its name."""
        now = _now()
        values = (source_id, title, part, name, file_name, counts.get("ok", 0), counts.get("review", 0),
                  counts.get("miss", 0), deleted, now)
        if self.db.execute("SELECT 1 FROM saved_list WHERE key = ?", (key,)).fetchone():
            self.db.execute("UPDATE saved_list SET source_id=?, title=?, part=?, name=?, file_name=?, ok=?, review=?, "
                            "miss=?, deleted=?, updated=? WHERE key=?", (*values, key))
        else:
            self.db.execute("INSERT INTO saved_list (source_id, title, part, name, file_name, ok, review, miss, "
                            "deleted, updated, key) VALUES (?,?,?,?,?,?,?,?,?,?,?)", (*values, key))
        self.db.commit()

    def mark_exported(self, key: str, path: str) -> None:
        self.db.execute("UPDATE saved_list SET exported=?, export_path=? WHERE key=?", (_now(), path, key))
        self.db.commit()

    def mark_shared(self, key: str, repo: str, number: int, url: str, fork: str, branch: str, path: str) -> None:
        now = _now()
        self.db.execute("UPDATE saved_list SET pr_repo=?, pr_number=?, pr_url=?, pr_fork=?, pr_branch=?, pr_path=?, "
                        "pr_state='open', pr_updated=? WHERE key=?", (repo, number, url, fork, branch, path, now, key))
        self.db.commit()

    def mark_pull_updated(self, key: str, path: str) -> None:
        self.db.execute("UPDATE saved_list SET pr_path=?, pr_updated=? WHERE key=?", (path, _now(), key))
        self.db.commit()

    def set_pull_status(self, repo: str, number: int, state: str, comments: int) -> None:
        self.db.execute("UPDATE saved_list SET pr_state=?, pr_comments=?, pr_checked=? WHERE pr_repo=? AND pr_number=?",
                        (state, comments, _now(), repo, number))
        self.db.commit()

    def forget(self, key: str) -> None:
        """Drop a list from the saved lists (its source too, once no list uses it)."""
        row = self.db.execute("SELECT source_id FROM saved_list WHERE key = ?", (key,)).fetchone()
        self.db.execute("DELETE FROM saved_list WHERE key = ?", (key,))
        if row and not self.db.execute("SELECT 1 FROM saved_list WHERE source_id = ?", (row[0],)).fetchone():
            self.db.execute("DELETE FROM saved_source WHERE id = ?", (row[0],))
        self.db.commit()

    # ---------- reading ----------

    def lists(self) -> list[SavedList]:
        """Every saved list, most recently worked on first."""
        rows = self.db.execute(
            f"SELECT {', '.join('l.' + c.strip() for c in _LIST_COLS.split(','))}, s.kind, s.url, s.title "
            "FROM saved_list l JOIN saved_source s ON s.id = l.source_id "
            "ORDER BY COALESCE(l.pr_updated, l.exported, l.updated) DESC, l.updated DESC").fetchall()
        return [SavedList(*(v if v is not None else _blank(i) for i, v in enumerate(r))) for r in rows]

    def get(self, key: str) -> SavedList | None:
        return next((s for s in self.lists() if s.key == key), None)

    def source(self, source_id: int) -> SavedSource | None:
        r = self.db.execute("SELECT id, kind, url, content, title, list_title, year_from, year_to, merges, options "
                            "FROM saved_source WHERE id = ?", (source_id,)).fetchone()
        if not r:
            return None
        content = zlib.decompress(r[3]).decode("utf-8") if r[3] else ""
        years = (r[6], r[7]) if r[6] and r[7] else None
        try:
            merges = json.loads(r[8]) if r[8] else []
        except ValueError:
            merges = []
        try:
            options = json.loads(r[9]) if r[9] else {}
        except ValueError:
            options = {}
        return SavedSource(r[0], r[1], r[2] or "", content, r[4] or "", r[5] or "", years, merges, options)

    def pulls(self) -> list[tuple[str, int]]:
        """(repository, number) of every pull request a saved list went into."""
        return [(r, n) for r, n in self.db.execute(
            "SELECT DISTINCT pr_repo, pr_number FROM saved_list WHERE pr_number IS NOT NULL")]


# Number columns that may be NULL read as None; text columns as "".
_NULLABLE_NUMBERS = {14, 20}  # pr_number, pr_comments


def _blank(i: int):
    if i in _NULLABLE_NUMBERS:
        return None
    if 6 <= i <= 9:  # ok, review, miss, deleted
        return 0
    return ""


def open_saved(path: Path) -> closing:
    """`with open_saved(path) as saved:` (closed afterwards, so Windows doesn't keep the file locked)."""
    return closing(SavedLists(path))
