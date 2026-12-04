"""Saved copies of followed pages (events, a timeline's reading orders)."""

from cblstudio.config import Settings
from cblstudio.core.pagecache import DAY, CachedFetch, PageCache


def test_saved_copy_is_used_until_it_is_too_old(tmp_path):
    cache = PageCache(tmp_path / "pages.db", max_days=14)
    cache.put("https://example.com/a", "<html>Ä page</html>", now=1000.0)
    assert cache.get("https://example.com/a", now=1000.0 + 13 * DAY) == "<html>Ä page</html>"
    assert cache.get("https://example.com/a", now=1000.0 + 15 * DAY) is None
    assert cache.get("https://example.com/other", now=1000.0) is None
    assert cache.clear() == 1


def test_zero_days_turns_the_cache_off(tmp_path):
    cache = PageCache(tmp_path / "pages.db", max_days=0)
    cache.put("u", "page")
    assert cache.get("u") is None
    assert not (tmp_path / "pages.db").exists()


def test_cached_fetch_downloads_once(tmp_path):
    downloads = []

    def fetch(url):
        downloads.append(url)
        return f"page for {url}"

    first = CachedFetch(fetch, PageCache(tmp_path / "pages.db"))
    assert [first("a"), first("b")] == ["page for a", "page for b"]
    assert (first.downloads, first.hits) == (2, 0)

    again = CachedFetch(fetch, PageCache(tmp_path / "pages.db"))  # reading the timeline again
    assert again("a") == "page for a" and again("b") == "page for b"
    assert (again.downloads, again.hits) == (0, 2)
    assert downloads == ["a", "b"]


def test_cached_fetch_pauses_only_between_downloads(tmp_path, monkeypatch):
    slept = []
    monkeypatch.setattr("cblstudio.core.pagecache.time.sleep", slept.append)
    cache = PageCache(tmp_path / "pages.db")
    cache.put("saved", "x")
    pages = CachedFetch(lambda u: "y", cache, pause=0.5)
    for url in ["saved", "new1", "new2", "saved"]:
        pages(url)
    assert slept == [0.5]  # before new2 only: not before the first download, not for saved copies


def test_failed_download_is_not_saved(tmp_path):
    def fetch(url):
        raise OSError("site down")

    cache = PageCache(tmp_path / "pages.db")
    pages = CachedFetch(fetch, cache)
    try:
        pages("u")
    except OSError:
        pass
    assert cache.get("u") is None


def test_settings_put_the_cache_next_to_learned_db(tmp_path):
    s = Settings(learned_path=tmp_path / "data" / "learned.db")
    assert s.resolved_page_cache_path == tmp_path / "data" / "cblstudio-pages.db"
    assert s.page_cache().max_days == 14
