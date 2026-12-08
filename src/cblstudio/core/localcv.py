"""Read access to localcv.db (the ComicVine dump) plus a fast name-search index.

Tables used in localcv.db:
  cv_volume(id, name, start_year, count_of_issues, publisher_id)
  cv_publisher(id, name)
  cv_issue(id, volume_id, issue_number, cover_date, image_url, site_detail_url)

The search index lives in its own file (cblstudio-index.db) so localcv.db can be
replaced by a fresh dump at any time; just rebuild the index afterwards.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from .models import CVIssue, Volume
from .normalize import norm_name


def _int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


INDEX_SCHEMA = 2  # 2: ComicVine aliases are searchable


def _split_aliases(aliases: str | None) -> list[str]:
    return [a.strip() for a in (aliases or "").replace("\r", "\n").split("\n") if a.strip()]


def _chunks(ids: list[int], size: int = 500) -> Iterable[list[int]]:
    for i in range(0, len(ids), size):
        yield ids[i : i + size]



def _index_row(vid, name, start, n, pub, aliases) -> tuple[tuple, list[tuple]]:
    """A volume's row in the search index, and its alias rows."""
    norm = norm_name(name or "")
    alias_list = _split_aliases(aliases)
    alias_norms = [a for a in dict.fromkeys(norm_name(a) for a in alias_list) if a and a != norm]
    return ((vid, name or "", norm, _int(start), _int(n) or 0, pub or "", "\n".join(alias_list),
             " | ".join([norm, *alias_norms])), [(vid, a) for a in alias_norms])


def source_changed(meta: dict, path: Path) -> bool:
    """True when localcv.db isn't the file an index was built from.

    Any change of modified time or size counts, not just a newer time: copying a newer
    database over the old one keeps the copy's original modified time on Windows, which
    can be older than the index."""
    st = Path(path).stat()
    try:
        if abs(float(meta.get("source_mtime", 0)) - st.st_mtime) > 0.001:
            return True
        size = meta.get("source_size")
        return size is not None and int(size) != st.st_size  # indexes built before this check don't record it
    except (TypeError, ValueError):
        return True

class LocalCV:
    def __init__(self, localcv_path: Path, index_path: Path | None = None):
        self.path = Path(localcv_path)
        if not self.path.is_file():
            raise FileNotFoundError(f"localcv.db not found at {self.path}")
        self.index_path = Path(index_path) if index_path else self.path.with_name("cblstudio-index.db")
        self.db = sqlite3.connect(f"file:{self.path.as_posix()}?mode=ro", uri=True)
        self.idx: sqlite3.Connection | None = None
        self.has_fts = False
        if self.index_path.is_file():
            self.idx = sqlite3.connect(self.index_path)
            self.has_fts = bool(
                self.idx.execute("SELECT 1 FROM sqlite_master WHERE name='volume_fts'").fetchone()
            )

    def close(self) -> None:
        self.db.close()
        if self.idx:
            self.idx.close()

    # ---------- index maintenance ----------

    def source_stamp(self) -> list[tuple[str, str]]:
        """What an index records about the localcv.db it was built from."""
        st = self.path.stat()
        return [("source_mtime", str(st.st_mtime)), ("source_size", str(st.st_size))]

    def index_is_stale(self) -> bool:
        if not self.idx:
            return True
        if self.index_schema() < INDEX_SCHEMA:
            return True  # built by an older version (no alias search)
        meta = dict(self.idx.execute("SELECT key, value FROM meta").fetchall())
        return source_changed(meta, self.path)

    def has_issue_index(self) -> bool:
        for (name,) in self.db.execute("SELECT name FROM pragma_index_list('cv_issue')").fetchall():
            cols = self.db.execute(f"SELECT name FROM pragma_index_info('{name}')").fetchall()
            if cols and cols[0][0] == "volume_id":
                return True
        return False

    def add_issue_index(self) -> None:
        """Create an index on cv_issue(volume_id). (The other write to localcv.db is cvadd's.)"""
        with closing(sqlite3.connect(self.path)) as rw, rw:
            rw.execute("CREATE INDEX IF NOT EXISTS cblstudio_issue_volume ON cv_issue(volume_id)")

    def build_index(self, progress: Callable[[int], None] | None = None) -> int:
        """(Re)build cblstudio-index.db from cv_volume. Returns the number of volumes."""
        if self.idx:
            self.idx.close()
        tmp = self.index_path.with_suffix(".tmp")
        tmp.unlink(missing_ok=True)
        out = sqlite3.connect(tmp)
        out.executescript(
            """
            CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE volume(
                id INTEGER PRIMARY KEY, name TEXT, norm TEXT,
                start_year INTEGER, issue_count INTEGER, publisher TEXT,
                aliases TEXT,   -- ComicVine's other titles, one per line
                search TEXT);   -- name and aliases, normalized, for full-text search
            CREATE TABLE alias(volume_id INTEGER, norm TEXT);
            """
        )
        alias_col = "v.aliases" if self._has_aliases_column() else "NULL"
        rows = self.db.execute(
            f"""SELECT v.id, v.name, v.start_year, v.count_of_issues, p.name, {alias_col}
                FROM cv_volume v LEFT JOIN cv_publisher p ON v.publisher_id = p.id"""
        )
        count = 0
        batch, alias_batch = [], []
        for row in rows:
            vol_row, alias_rows = _index_row(*row)
            alias_batch.extend(alias_rows)
            batch.append(vol_row)
            if len(batch) >= 5000:
                out.executemany("INSERT INTO volume VALUES (?,?,?,?,?,?,?,?)", batch)
                out.executemany("INSERT INTO alias VALUES (?,?)", alias_batch)
                count += len(batch)
                batch.clear()
                alias_batch.clear()
                if progress:
                    progress(count)
        out.executemany("INSERT INTO volume VALUES (?,?,?,?,?,?,?,?)", batch)
        out.executemany("INSERT INTO alias VALUES (?,?)", alias_batch)
        count += len(batch)
        out.execute("CREATE INDEX volume_norm ON volume(norm)")
        out.execute("CREATE INDEX alias_norm ON alias(norm)")
        try:
            out.execute("CREATE VIRTUAL TABLE volume_fts USING fts5(search, content='volume', content_rowid='id')")
            out.execute("INSERT INTO volume_fts(volume_fts) VALUES('rebuild')")
        except sqlite3.OperationalError:
            pass  # SQLite built without FTS5: fall back to LIKE searches on the search column
        out.executemany(
            "INSERT INTO meta VALUES (?,?)",
            [*self.source_stamp(), ("built_at", str(time.time())),
             ("volumes", str(count)), ("schema", str(INDEX_SCHEMA))],
        )
        out.commit()
        out.close()
        self.index_path.unlink(missing_ok=True)
        tmp.rename(self.index_path)
        self.idx = sqlite3.connect(self.index_path)
        self.has_fts = bool(self.idx.execute("SELECT 1 FROM sqlite_master WHERE name='volume_fts'").fetchone())
        return count

    def refresh_index_volumes(self, ids: Iterable[int]) -> None:
        """Bring these volumes' rows in the search index up to date with localcv.db (after
        issues were added to it here), and record that the index matches localcv.db again.
        Only for an index that matched localcv.db before the change."""
        if not self.idx:
            return
        ids = list(dict.fromkeys(ids))
        alias_col = "v.aliases" if self._has_aliases_column() else "NULL"
        for vid in ids:
            row = self.db.execute(
                f"""SELECT v.id, v.name, v.start_year, v.count_of_issues, p.name, {alias_col}
                    FROM cv_volume v LEFT JOIN cv_publisher p ON v.publisher_id = p.id WHERE v.id = ?""",
                (vid,)).fetchone()
            self.idx.execute("DELETE FROM alias WHERE volume_id = ?", (vid,))
            if self.has_fts:
                old = self.idx.execute("SELECT search FROM volume WHERE id = ?", (vid,)).fetchone()
                if old:
                    self.idx.execute("INSERT INTO volume_fts(volume_fts, rowid, search) VALUES('delete', ?, ?)",
                                     (vid, old[0]))
            self.idx.execute("DELETE FROM volume WHERE id = ?", (vid,))
            if not row:
                continue
            vol_row, alias_rows = _index_row(*row)
            self.idx.execute("INSERT INTO volume VALUES (?,?,?,?,?,?,?,?)", vol_row)
            self.idx.executemany("INSERT INTO alias VALUES (?,?)", alias_rows)
            if self.has_fts:
                self.idx.execute("INSERT INTO volume_fts(rowid, search) VALUES(?, ?)", (vid, vol_row[-1]))
        self.idx.executemany("INSERT OR REPLACE INTO meta VALUES (?,?)", self.source_stamp())
        self.idx.commit()

    def _has_aliases_column(self) -> bool:
        return any(r[1] == "aliases" for r in self.db.execute("PRAGMA table_info(cv_volume)"))

    def index_schema(self) -> int:
        if not self.idx:
            return 0
        try:
            row = self.idx.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
        except sqlite3.OperationalError:
            return 0
        return int(row[0]) if row else 1

    # ---------- lookups ----------

    def find_volumes(self, name: str, limit: int = 100) -> list[Volume]:
        """Volumes whose name or a ComicVine alias matches `name`, or contains all its words."""
        norm = norm_name(name)
        if not norm:
            return []
        words = norm.split()
        ids: list[int] = []
        if self.idx and self.index_schema() >= 2:
            ids += [r[0] for r in self.idx.execute("SELECT id FROM volume WHERE norm = ?", (norm,))]
            ids += [r[0] for r in self.idx.execute("SELECT volume_id FROM alias WHERE norm = ?", (norm,))]
            if self.has_fts:
                query = " ".join(f'"{w}"' for w in words)
                ids += [r[0] for r in self.idx.execute(
                    "SELECT rowid FROM volume_fts WHERE volume_fts MATCH ? ORDER BY rank LIMIT ?", (query, limit))]
            else:
                ids += [r[0] for r in self.idx.execute(
                    "SELECT id FROM volume WHERE search LIKE ? LIMIT ?", ("%" + "%".join(words) + "%", limit))]
        elif self.idx:
            # Index from an older version: names only. `cblstudio index` adds aliases.
            ids += [r[0] for r in self.idx.execute("SELECT id FROM volume WHERE norm = ?", (norm,))]
            if self.has_fts:
                query = " ".join(f'"{w}"' for w in words)
                ids += [r[0] for r in self.idx.execute(
                    "SELECT rowid FROM volume_fts WHERE volume_fts MATCH ? ORDER BY rank LIMIT ?", (query, limit))]
        else:
            # No index yet: slower scan of localcv.db.
            alias_col = "v.aliases" if self._has_aliases_column() else "''"
            pattern = "%" + "%".join(words) + "%"
            rows = self.db.execute(
                f"SELECT v.id, v.name, {alias_col} FROM cv_volume v WHERE v.name LIKE ? OR {alias_col} LIKE ? LIMIT ?",
                (pattern, pattern, limit * 3)).fetchall()
            ids = [vid for vid, vname, aliases in rows
                   if any(all(w in norm_name(t) for w in words) for t in [vname or "", *_split_aliases(aliases)])]
        found = self.volumes(dict.fromkeys(ids))
        return [found[i] for i in dict.fromkeys(ids) if i in found]

    def volumes(self, ids: Iterable[int]) -> dict[int, Volume]:
        ids = list(dict.fromkeys(ids))
        alias_col = "v.aliases" if self._has_aliases_column() else "NULL"
        result: dict[int, Volume] = {}
        for chunk in _chunks(ids):
            marks = ",".join("?" * len(chunk))
            rows = self.db.execute(
                f"""SELECT v.id, v.name, v.start_year, v.count_of_issues, p.name, {alias_col}
                    FROM cv_volume v LEFT JOIN cv_publisher p ON v.publisher_id = p.id
                    WHERE v.id IN ({marks})""",
                chunk,
            ).fetchall()
            for vid, name, start, n, pub, aliases in rows:
                result[vid] = Volume(vid, name or "", _int(start), _int(n) or 0, pub or "", _split_aliases(aliases))
        return result

    def issues_for_volumes(self, ids: Iterable[int]) -> dict[int, list[CVIssue]]:
        ids = list(set(ids))
        result: dict[int, list[CVIssue]] = {i: [] for i in ids}
        store_col = "store_date" if self._has_store_date() else "NULL"
        for chunk in _chunks(ids):
            marks = ",".join("?" * len(chunk))
            rows = self.db.execute(
                f"""SELECT id, volume_id, issue_number, cover_date, name, image_url, {store_col}
                    FROM cv_issue WHERE volume_id IN ({marks})""",
                chunk,
            ).fetchall()
            for iid, vid, num, cover, name, image, store in rows:
                result[vid].append(CVIssue(iid, vid, str(num or ""), str(cover) if cover else None, name,
                                           image or None, str(store) if store else None))
        return result

    def _has_store_date(self) -> bool:
        if not hasattr(self, "_store_date"):
            self._store_date = any(r[1] == "store_date" for r in self.db.execute("PRAGMA table_info(cv_issue)"))
        return self._store_date

    def descriptions(self, volume_id: int) -> str:
        """A volume's description plus its issues' descriptions (what a TPB collects)."""
        def has_description(table: str) -> bool:
            return any(c[1] == "description" for c in self.db.execute(f"PRAGMA table_info({table})"))

        parts: list[str] = []
        if has_description("cv_volume"):
            parts += [r[0] for r in self.db.execute(
                "SELECT description FROM cv_volume WHERE id = ?", (volume_id,)) if r[0]]
        if has_description("cv_issue"):
            parts += [r[0] for r in self.db.execute(
                "SELECT description FROM cv_issue WHERE volume_id = ? AND description IS NOT NULL", (volume_id,))
                      if r[0]]
        return "\n".join(parts)

    def issue_details(self, issue_id: int) -> dict | None:
        row = self.db.execute(
            "SELECT id, volume_id, issue_number, cover_date, image_url, site_detail_url FROM cv_issue WHERE id = ?",
            (issue_id,),
        ).fetchone()
        if not row:
            return None
        keys = ["id", "volume_id", "issue_number", "cover_date", "image_url", "site_detail_url"]
        return dict(zip(keys, row))
