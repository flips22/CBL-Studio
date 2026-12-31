"""Learned matches: series names you (or the community lists) already matched.

Each row says "this name, with this start year, was matched to this ComicVine
volume in this source". Seeding from the CBL-ReadingLists repo gives thousands of
verified matches up front; every match confirmed in the app adds one more.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from .cbl import read_cbl
from .normalize import norm_name

SCHEMA = """
CREATE TABLE IF NOT EXISTS alias(
    norm TEXT NOT NULL,
    year INTEGER NOT NULL,          -- series start year, 0 when unknown
    volume_id INTEGER NOT NULL,
    cv_name TEXT,
    start_year INTEGER,
    source TEXT NOT NULL,           -- CBL file stem, or "user"
    name TEXT,                      -- the name as pasted ("Captain America and Bucky")
    added TEXT,                     -- when it was learned (ISO date and time)
    PRIMARY KEY (norm, year, volume_id, source)
);
CREATE INDEX IF NOT EXISTS alias_norm ON alias(norm);
CREATE TABLE IF NOT EXISTS replacement(
    norm TEXT NOT NULL,             -- the replaced line's series name, normalized
    year INTEGER NOT NULL,          -- its start year, 0 when unknown
    number TEXT NOT NULL,           -- its issue number
    name TEXT,                      -- the line as it appeared ("Avengers: The Korvac Saga TPB (1991) #1")
    lines TEXT NOT NULL,            -- the issues to use instead, one line each
    added TEXT,
    PRIMARY KEY (norm, year, number)
);
CREATE TABLE IF NOT EXISTS list_edit(
    seq INTEGER PRIMARY KEY AUTOINCREMENT,  -- the order you made them in
    list_key TEXT NOT NULL,         -- which list (see listedits.list_key)
    list_name TEXT,                 -- the list's title, for showing
    kind TEXT NOT NULL,             -- delete, restore or add
    row TEXT NOT NULL,              -- the row it applies to, or the row added lines go after
    text TEXT,                      -- add: the lines you typed
    added TEXT
);
CREATE INDEX IF NOT EXISTS list_edit_key ON list_edit(list_key);
"""


class LearnedDB:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.executescript(SCHEMA)
        self._upgrade()

    def _upgrade(self) -> None:
        """Add the name and added columns to a learned.db from an earlier version."""
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(alias)")}
        for col in ("name", "added"):
            if col not in cols:
                self.db.execute(f"ALTER TABLE alias ADD COLUMN {col} TEXT")
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def add(self, name: str, year: int | None, volume_id: int, cv_name: str = "",
            start_year: int | None = None, source: str = "user") -> None:
        self.db.execute(
            """INSERT OR IGNORE INTO alias (norm, year, volume_id, cv_name, start_year, source, name, added)
               VALUES (?,?,?,?,?,?,?,?)""",
            (norm_name(name), year or 0, volume_id, cv_name, start_year, source, name,
             datetime.now().isoformat(timespec="seconds")),
        )
        self.db.commit()

    def lookup(self, name: str, year: int | None = None, exclude_source: str | tuple[str, ...] | None = None) -> dict[int, int]:
        """Volume IDs learned for this name -> number of sources that used it.

        With a year, only aliases whose year is within one year (or unknown) count.
        `exclude_source` hides one source (or several), so the benchmark can test a list
        without peeking at its own answers.
        """
        sql = "SELECT volume_id, COUNT(DISTINCT source) FROM alias WHERE norm = ?"
        args: list = [norm_name(name)]
        if year:
            sql += " AND (year = 0 OR year BETWEEN ? AND ?)"
            args += [year - 1, year + 1]
        if exclude_source:
            hidden = (exclude_source,) if isinstance(exclude_source, str) else exclude_source
            sql += f" AND source NOT IN ({','.join('?' * len(hidden))})"
            args += hidden
        sql += " GROUP BY volume_id"
        return dict(self.db.execute(sql, args).fetchall())

    def find(self, name: str) -> list[tuple[str, int, str, int | None, str]]:
        """Learned matches for a name: (norm, volume_id, cv_name, start_year, source)."""
        return self.db.execute(
            "SELECT norm, volume_id, cv_name, start_year, source FROM alias WHERE norm = ? ORDER BY source",
            (norm_name(name),)).fetchall()

    def forget(self, name: str, volume_id: int | None = None) -> int:
        """Remove learned matches for a name (optionally only to one volume)."""
        sql, args = "DELETE FROM alias WHERE norm = ?", [norm_name(name)]
        if volume_id:
            sql += " AND volume_id = ?"
            args.append(volume_id)
        n = self.db.execute(sql, args).rowcount
        self.db.commit()
        return n

    def save_replacement(self, series: str, year: int | None, number: str, lines: str, name: str = "") -> None:
        """Remember to swap this line for `lines` (one issue line each) in future lists."""
        self.db.execute(
            "INSERT OR REPLACE INTO replacement VALUES (?,?,?,?,?,?)",
            (norm_name(series), year or 0, number, name, lines.strip(), datetime.now().isoformat(timespec="seconds")))
        self.db.commit()

    def forget_replacement(self, series: str, year: int | None, number: str) -> int:
        n = self.db.execute("DELETE FROM replacement WHERE norm = ? AND year = ? AND number = ?",
                            (norm_name(series), year or 0, number)).rowcount
        self.db.commit()
        return n

    def replacement_for(self, series: str, year: int | None, number: str) -> str | None:
        row = self.db.execute("SELECT lines FROM replacement WHERE norm = ? AND year = ? AND number = ?",
                              (norm_name(series), year or 0, number)).fetchone()
        return row[0] if row else None

    def entries(self, picked_only: bool = True) -> list[dict]:
        """Learned matches for the review screen, newest first.

        `picked_only` keeps the ones you chose in the app (source "user") and hides
        the thousands seeded from verified lists.
        """
        sql = """SELECT rowid, coalesce(name, norm), year, volume_id, cv_name, start_year, source, added
                 FROM alias"""
        if picked_only:
            sql += " WHERE source = 'user'"
        sql += " ORDER BY added IS NULL, added DESC, norm"
        keys = ["id", "name", "year", "volume_id", "cv_name", "start_year", "source", "added"]
        rows = [dict(zip(keys, row)) for row in self.db.execute(sql)]
        # Remembered replacements (a TPB swapped for its issues) are listed too; their ids
        # start with "r" so `delete` can tell them apart.
        reps = [{"id": f"r{rid}", "name": name or f"{norm} #{number}", "year": year or None, "volume_id": None,
                 "cv_name": "Replaced by: " + "; ".join(lines.splitlines()), "start_year": None,
                 "source": "user", "added": added}
                for rid, norm, year, number, name, lines, added in self.db.execute(
                    "SELECT rowid, norm, year, number, name, lines, added FROM replacement ORDER BY added DESC")]
        return reps + rows

    def delete(self, ids: list[int]) -> int:
        """Delete learned matches by the ids `entries` returned."""
        if not ids:
            return 0
        rep_ids = [int(str(i)[1:]) for i in ids if str(i).startswith("r")]
        alias_ids = [int(i) for i in ids if not str(i).startswith("r")]
        n = 0
        if rep_ids:
            n += self.db.execute(
                f"DELETE FROM replacement WHERE rowid IN ({','.join('?' * len(rep_ids))})", rep_ids).rowcount
        if alias_ids:
            n += self.db.execute(
                f"DELETE FROM alias WHERE rowid IN ({','.join('?' * len(alias_ids))})", alias_ids).rowcount
        self.db.commit()
        return n

    # ---------- edits to a list (deleted and added rows) ----------

    def add_list_edit(self, key: str, kind: str, row: str, text: str = "", list_name: str = "") -> None:
        """Save one edit. Bringing back a row you deleted just drops the delete, and a sort
        right after another sort replaces it (back to the list's order then drops both)."""
        if kind == "sort":
            last = self.db.execute("SELECT seq, kind FROM list_edit WHERE list_key = ? ORDER BY seq DESC LIMIT 1",
                                   (key,)).fetchone()
            if last and last[1] == "sort":
                self.db.execute("DELETE FROM list_edit WHERE seq = ?", (last[0],))
                self.db.commit()
            sorted_before = self.db.execute("SELECT 1 FROM list_edit WHERE list_key = ? AND kind = 'sort'",
                                            (key,)).fetchone()
            if text == "list" and not sorted_before:
                return
        if kind == "restore":
            last = self.db.execute(
                "SELECT seq, kind FROM list_edit WHERE list_key = ? AND row = ? AND kind IN ('delete','restore') "
                "ORDER BY seq DESC LIMIT 1", (key, row)).fetchone()
            if last and last[1] == "delete":
                self.db.execute("DELETE FROM list_edit WHERE seq = ?", (last[0],))
                self.db.commit()
                return
        self.db.execute(
            "INSERT INTO list_edit (list_key, list_name, kind, row, text, added) VALUES (?,?,?,?,?,?)",
            (key, list_name, kind, row, text, datetime.now().isoformat(timespec="seconds")))
        self.db.commit()

    def add_list_picks(self, key: str, rows: list[str], volume_id: int, list_name: str = "") -> None:
        """Save the volume you picked for some of a list's rows (one "match" edit each)."""
        now = datetime.now().isoformat(timespec="seconds")
        self.db.executemany(
            "INSERT INTO list_edit (list_key, list_name, kind, row, text, added) VALUES (?,?,?,?,?,?)",
            [(key, list_name, "match", row, str(volume_id), now) for row in rows])
        self.db.commit()

    def list_edits(self, key: str) -> list[tuple[str, str, str]]:
        """(kind, row, text) for a list, in the order they were made."""
        return [(k, r, t or "") for k, r, t in self.db.execute(
            "SELECT kind, row, text FROM list_edit WHERE list_key = ? ORDER BY seq", (key,))]

    def forget_list_edits(self, key: str) -> int:
        n = self.db.execute("DELETE FROM list_edit WHERE list_key = ?", (key,)).rowcount
        self.db.commit()
        return n

    def count(self) -> tuple[int, int]:
        """(aliases, sources)"""
        return self.db.execute("SELECT COUNT(*), COUNT(DISTINCT source) FROM alias").fetchone()

    def seed_from_folder(self, folder: Path, progress: Callable[[int, Path], None] | None = None) -> tuple[int, int]:
        """Import every .cbl under `folder`. Returns (files read, aliases added)."""
        before = self.count()[0]
        files = 0
        for path in sorted(Path(folder).rglob("*.cbl")):
            try:
                rl = read_cbl(path)
            except Exception:
                continue  # malformed XML: skip it, the benchmark will report it
            files += 1
            rows = {
                (norm_name(b.series), int(b.volume) if b.volume.isdigit() else 0, b.series_id, b.series,
                 int(b.volume) if b.volume.isdigit() else None, path.stem, b.series)
                for b in rl.books
                if b.series_id
            }
            self.db.executemany(
                """INSERT OR IGNORE INTO alias (norm, year, volume_id, cv_name, start_year, source, name)
                   VALUES (?,?,?,?,?,?,?)""", rows)
            if progress:
                progress(files, path)
        self.db.commit()
        return files, self.count()[0] - before
