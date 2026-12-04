"""Saved copies of pages that links were followed to (CBRO events, Reading Orders timelines).

Reading a Reading Orders timeline means downloading every reading order on it, one page
each. Those pages are kept here, so reading the timeline again (to match it again, or
when a saved list is reopened) takes them from disk instead of the site. A copy older
than `max_days` is downloaded again; 0 days turns the cache off.

The page you type in the address box is always downloaded fresh: it's one page, and it's
how new reading orders or events turn up.
"""

from __future__ import annotations

import sqlite3
import time
import zlib
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

DAY = 86400.0


class PageCache:
    def __init__(self, path: Path, max_days: float = 14):
        self.path = Path(path)
        self.max_days = max_days

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.path)
        con.execute("CREATE TABLE IF NOT EXISTS page (url TEXT PRIMARY KEY, fetched REAL NOT NULL, "
                    "content BLOB NOT NULL)")
        return con

    def get(self, url: str, now: float | None = None) -> str | None:
        """The saved copy of `url`, or None when there's none or it's too old."""
        if self.max_days <= 0:
            return None
        with closing(self._connect()) as con:
            row = con.execute("SELECT fetched, content FROM page WHERE url = ?", (url,)).fetchone()
        if not row or (now or time.time()) - row[0] > self.max_days * DAY:
            return None
        return zlib.decompress(row[1]).decode("utf-8")

    def put(self, url: str, content: str, now: float | None = None) -> None:
        if self.max_days <= 0:
            return
        with closing(self._connect()) as con, con:
            con.execute("INSERT OR REPLACE INTO page (url, fetched, content) VALUES (?, ?, ?)",
                        (url, now or time.time(), zlib.compress(content.encode("utf-8"))))

    def clear(self) -> int:
        """Forget every saved page. Returns how many there were."""
        if not self.path.exists():
            return 0
        with closing(self._connect()) as con, con:
            return con.execute("DELETE FROM page").rowcount


class CachedFetch:
    """A fetch(url) that uses the cache first. `hits` and `downloads` count what it did.

    `pause` seconds pass between downloads (not before the first, and not for saved
    copies), to go easy on the site."""

    def __init__(self, fetch: Callable[[str], str], cache: PageCache | None, pause: float = 0.0):
        self.fetch, self.cache, self.pause = fetch, cache, pause
        self.hits = self.downloads = 0

    def __call__(self, url: str) -> str:
        if self.cache:
            try:
                if (page := self.cache.get(url)) is not None:
                    self.hits += 1
                    return page
            except (sqlite3.Error, zlib.error, UnicodeDecodeError):
                pass  # a damaged cache never stops a download
        if self.downloads and self.pause:
            time.sleep(self.pause)
        page = self.fetch(url)
        self.downloads += 1
        if self.cache:
            try:
                self.cache.put(url, page)
            except sqlite3.Error:
                pass
        return page
