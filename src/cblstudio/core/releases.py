"""Weekly releases: the issues in each week's pack on getcomics.org, matched to localcv.db.

Since April 2020 each week has one page, other-comics/YYYY-MM-DD-weekly-pack/, dated
the Wednesday comics come out (a day either side now and then). It lists that week's
issues under DC, Marvel, Image and Indie, the Indie ones under smaller publishers
("DH:", "IDW:"). Before that, from 2015, each publisher had its own week post
(marvel/2017-11-08-marvel-week/, dc/2015-01-07-dc-week-free-download/; Indie from
July 2018). Their addresses vary, so they are found once from each publisher's
listing (tag/marvel-week/ and so on) and kept in releases.db. Only the titles are
read: no download link is ever followed.

They are kept in their own file, releases.db, so it can be shared, and each title is
matched to a localcv.db issue:
  1. among the issues ComicVine says went on sale within a few days of that week, by
     issue number and a loose series-name match (the site writes " – " for ":");
  2. otherwise by series name through the search index, the issue with that number
     whose date is closest to the week.
What still doesn't match waits for you to pick the issue (Data management), and those
picks are kept when matching runs again. The titles themselves are stored as the site
wrote them, so a newer localcv.db (or issues added in Data management) can be matched
without reading the site again.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable, Iterable

import requests
from bs4 import BeautifulSoup

from .normalize import clean_text, norm_issue, norm_name, strip_volume

SITE = "https://getcomics.org"
FIRST_WEEK = date(2015, 1, 7)  # the first DC Week post
PACKS_FROM = date(2020, 4, 1)  # weekly packs from here; one post per publisher before
OLD_TAGS = {"marvel-week": "Marvel", "dc-week": "DC", "image-week": "Image", "indie-week": "Indie"}
# Packs whose address and title both have the wrong date, so neither the address nor the
# site's search finds them: the week they are really for -> their address.
MISDATED_PACKS = {
    date(2026, 4, 22): f"{SITE}/other-comics/2025-04-22-weekly-pack/",  # posted 2026-04-22
}
PAUSE = 2.0  # seconds between pages, to go easy on the site
USER_AGENT = "Mozilla/5.0 (compatible; CBLStudio/0.1; reading list builder)"
GROUPS = {"DC COMICS": "DC", "MARVEL COMICS": "Marvel", "IMAGE COMICS": "Image", "INDIE COMICS": "Indie"}
GROUP_PUBLISHER = {"DC": "dc comics", "Marvel": "marvel", "Image": "image"}
OTHER_PUBLISHER_PENALTY = 0.15  # a DC, Marvel or Image title that is another publisher's needs its name almost exactly
SECTION_PUBLISHER = {"DC": "DC Comics", "Marvel": "Marvel", "Image": "Image"}  # as ComicVine names them
# Indie headings that aren't the start of the publisher's name in ComicVine
LABEL_PUBLISHER = {"dh": "dark horse", "2000ad": "rebellion", "boom": "boom", "titan": "titan",
                   "aftershock": "aftershock", "awa": "awa", "vault": "vault"}
SCHEMA = 1
RECHECK_DAYS = 14  # this week and the two before are read again (late packs, "(UPDATED)" ones)


class ReleasesError(Exception):
    pass


# ---------- reading the site ----------

@dataclass
class Entry:
    group: str  # DC, Marvel, Image, Indie
    label: str  # the Indie publisher heading ("DH", "IDW"), else ""
    title: str  # as the page wrote it
    series: str
    number: str | None
    extra: str = ""  # anything after the number ("Christmas Carols")
    year_hint: int | None = None  # the volume's start year from the Read Online link
    url: str = ""  # the page it was listed on


_TITLE_RE = re.compile(r"^(?P<series>.*\S)\s*#\s*(?P<num>[^\s#]+)(?:\s*(?:-|:)?\s*(?P<extra>.*))?$")
_YEAR_RE = re.compile(r"\s*\(?\b(19[3-9]\d|20[0-9]\d)\b\)?\s*")
_OF_RE = re.compile(r"\(\s*of\s*#?\s*\d+\s*\)", re.I)  # "#1 (of #5)"
_BARE_NUMBER_RE = re.compile(r"^(.*[A-Za-z].*?)\s+(\d{1,4})$")
_RANGE_END_RE = re.compile(r"^(.*[A-Za-z].*?)\s+(\d{1,4})\s+-\s+\d{1,4}$")
_NUMBER_WORD_RE = re.compile(r"\s+(?:vol\.?|volume|book|part|tome)\s*$", re.I)  # before the number
_SLUG_YEAR_RE = re.compile(r"/comic/[^/]*-((?:19|20)\d\d)/")


def parse_title(text: str) -> tuple[str, str | None, str]:
    """"Batman – Bad Seeds #2" -> ("Batman - Bad Seeds", "2", ""). Without a "#" (a
    collection, "Navigating with You Vol. 2"): its volume number, if any."""
    text = _OF_RE.sub(" ", clean_text(text)).strip()
    text = re.split(r"\s*:\s*(?:Zippyshare|Mediafire|Userscloud|Mega|Go To Post)\b", text, flags=re.I)[0]
    # "The Punisher 020 (2015)": the year (or years, "(2016-2018)") and "(TPB)" at the end
    text = re.sub(r"(\s*\((?:(?:19|20)\d\d(?:\s*-\s*(?:19|20)\d\d)?|TPB|digital[^)]*)\))+\s*$", "", text,
                  flags=re.I).strip()
    m = _TITLE_RE.match(text)
    if m:
        series = _NUMBER_WORD_RE.sub("", m.group("series")).strip(" -:")  # "Come Into Me Vol. #3"
        return series, m.group("num").rstrip(":.,"), (m.group("extra") or "").strip(" -:")
    name, vol = strip_volume(text)
    if vol is not None:
        return name.strip(" -:"), str(vol), ""
    m = _RANGE_END_RE.match(text)  # "Highlands Book 1 - 2", "Karmen Part 1 - 2": the first of them
    if m:
        return _NUMBER_WORD_RE.sub("", m.group(1)).strip(" -:"), m.group(2), ""
    m = _BARE_NUMBER_RE.match(text)  # "Nightwing 105"
    if m and not _YEAR_RE.fullmatch(m.group(2)):
        return m.group(1).strip(" -:"), m.group(2), ""
    return text.strip(" -:"), "1", ""  # a one-shot or graphic novel: ComicVine numbers those 1


_SIZE_RE = re.compile(r"\(\s*[\d.]+\s*[MG]B\s*\)", re.I)  # a download line: "DC Week (1.1 GB) :"
_END_RE = re.compile(r"^(notes|screenshots)\b|download\s*$|comics? download\b", re.I)
_NOT_LABEL_RE = re.compile(r"consist|contains|week|cheers|perfect|_{3}|language\s*:", re.I)


def _group_of(text: str) -> str | None:
    key = text.upper().rstrip(" :")
    return next((g for k, g in GROUPS.items() if key == k or (len(key) < 40 and k in key)), None)


def parse_page(page: str, group: str | None = None, url: str = "") -> list[Entry]:
    """The issues listed on a weekly pack page, or (with `group`) on one publisher's
    week post from before the packs ("Marvel Week+ for May 4th, 2016 consist of: ...").

    Packs head each section "DC COMICS" (a heading, or a bold line in 2020), and the
    indie publishers "DH:"; a publisher's own post may have sub-headings ("Vertigo"),
    which stay under that publisher. Issues are list items: "Title #1 : Download | Read
    Online" since 2018, the bare title or a link before that."""
    soup = BeautifulSoup(page, "html.parser")
    body = soup.select_one("section.post-contents") or soup.select_one("article") or soup
    pack = group is None
    out: list[Entry] = []
    label = ""
    for el in body.find_all(["h2", "h3", "h4", "p", "li"]):
        text = clean_text(el.get_text(" ", strip=True))
        if not text:
            continue
        if el.name in ("h2", "h3", "h4"):
            if pack:
                group, label = _group_of(text), ""
            elif out and _END_RE.search(text):
                break  # "Free Marvel Comic Download": the list is over
            continue
        if el.name == "p":
            if _END_RE.search(text) and (out or not pack):
                if out:
                    break
                continue
            name = text.rstrip(" :").strip()
            bold = el.find(["strong", "b"]) is not None and clean_text(
                "".join(t.get_text(" ", strip=True) for t in el.find_all(["strong", "b"]))) == text
            if pack and (g := _group_of(text)):
                group, label = g, ""
            elif (text.endswith(":") or bold) and 0 < len(name) < 40 and not _NOT_LABEL_RE.search(text):
                if pack and group is not None and group != "Indie":
                    group = "Indie"  # 2020 packs: publishers with no INDIE COMICS heading above them
                label = name
            continue
        if group is None or el.find_parent("li") is not None:
            continue
        if _SIZE_RE.search(text) or "Read Online" in text and "Download" not in text:
            continue
        if pack and "Download" not in text:
            continue  # pack pages: only issue lines
        title = re.split(r"\s*:\s*Download\b", text)[0].strip()
        if not title or len(title) > 150:
            continue
        hint = None
        for a in el.find_all("a", href=True):
            if (m := _SLUG_YEAR_RE.search(a["href"])):
                hint = int(m.group(1))
        series, number, extra = parse_title(title)
        out.append(Entry(group, label if (group == "Indie" or not pack) else "", title, series, number, extra,
                         hint, url))
    return out


def parse_pack(page: str, url: str = "") -> list[Entry]:
    """The issues listed in one weekly pack page."""
    return parse_page(page, None, url)


def pack_url(day: date) -> str:
    return f"{SITE}/other-comics/{day:%Y-%m-%d}-weekly-pack/"


_PACK_LINK_RE = re.compile(r"https?://getcomics\.[a-z]+/[a-z-]+/(\d{4}-\d{2}-\d{2})-weekly-pack/")


def recent_packs(page: str) -> dict[date, str]:
    """Pack pages linked from a listing page (the Marvel Week tag), by their date."""
    found: dict[date, str] = {}
    for m in _PACK_LINK_RE.finditer(page):
        try:
            found[date.fromisoformat(m.group(1))] = m.group(0).replace("getcomics.info", "getcomics.org")
        except ValueError:
            pass
    return found


def search_url(week: date) -> str:
    return f"{SITE}/?s={week:%Y.%m.%d}+weekly+pack"


def find_in_search(page: str, week: date) -> str | None:
    """The pack for this week among the site's search results: titled with its date
    ("2022.03.09 Weekly Pack", even when the address has a typo, 2020-03-09), or with an
    address dated within three days (a Saturday pack, 2022-03-19)."""
    soup = BeautifulSoup(page or "", "html.parser")
    dotted = f"{week:%Y.%m.%d}"
    near = []
    for a in soup.select("h1 a[href], h2 a[href], h3 a[href]"):
        href = a["href"]
        if "weekly-pack" not in href:
            continue
        if dotted in a.get_text():
            return href
        if (m := _PACK_LINK_RE.search(href)):
            try:
                off = abs((date.fromisoformat(m.group(1)) - week).days)
            except ValueError:
                continue
            if off <= 3:
                near.append((off, href))
    return min(near)[1] if near else None


_POST_LINK_RE = re.compile(r"https?://getcomics\.[a-z]+/[a-z-]+/(\d{4}-\d{2}-\d{2})-([a-z0-9-]+)/")
_LAST_PAGE_RE = re.compile(r"/page/(\d+)/")


def listed_posts(page: str, tag: str) -> list[tuple[date, str, str]]:
    """(day, url, publisher) of the week posts linked from a listing page. Weekly packs
    are left out: those are read week by week."""
    out = []
    for m in _POST_LINK_RE.finditer(page or ""):
        slug = m.group(2)
        if "week" not in slug or "weekly-pack" in slug:
            continue
        try:
            day = date.fromisoformat(m.group(1))
        except ValueError:
            continue
        grp = next((g for t, g in OLD_TAGS.items() if t in slug), OLD_TAGS[tag])
        out.append((day, m.group(0).replace("getcomics.info", "getcomics.org"), grp))
    return list(dict.fromkeys(out))


def find_old_posts(con: sqlite3.Connection, get: Callable[[str], str | None],
                   say: Callable[[str], None]) -> None:
    """Read each publisher's listing back to 2015, once, keeping its week posts from before
    the packs. The newest listing pages are all packs, so the first page with an older post
    is found by halving, then the pages from there on are read."""
    for tag in OLD_TAGS:
        if con.execute("SELECT 1 FROM meta WHERE key = ?", (f"listed:{tag}",)).fetchone():
            continue
        say(f"Finding the {tag.replace('-', ' ').title()} posts from before 2020…")
        first = get(f"{SITE}/tag/{tag}/") or ""
        last = max((int(n) for n in _LAST_PAGE_RE.findall(first)), default=1)
        pages: dict[int, str] = {1: first}

        def page(n: int) -> str:
            if n not in pages:
                pages[n] = get(f"{SITE}/tag/{tag}/page/{n}/") or ""
            return pages[n]

        def has_old(n: int) -> bool:
            days = [d for d, _u, _g in listed_posts(page(n), tag)]
            return bool(days) and min(days) < PACKS_FROM

        lo, hi = 1, last
        while lo < hi:  # the first page with a post from before the packs
            mid = (lo + hi) // 2
            if has_old(mid):
                hi = mid
            else:
                lo = mid + 1
        for n in range(lo, last + 1):
            say(f"Finding the {tag.replace('-', ' ').title()} posts from before 2020 (page {n} of {last})…")
            with con:
                con.executemany("INSERT OR IGNORE INTO post (url, day, grp) VALUES (?, ?, ?)",
                                [(u, d.isoformat(), g) for d, u, g in listed_posts(page(n), tag) if d < PACKS_FROM])
        with con:
            con.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                        (f"listed:{tag}", date.today().isoformat()))


def old_posts(con: sqlite3.Connection) -> dict[date, list[tuple[str, str, date]]]:
    """The week posts found so far, by the Wednesday of their week: [(url, publisher, day)]."""
    out: dict[date, list[tuple[str, str, date]]] = defaultdict(list)
    for url, day, grp in con.execute("SELECT url, day, grp FROM post ORDER BY day, url"):
        d = date.fromisoformat(day)
        out[week_start(d) + timedelta(days=2)].append((url, grp, d))
    return out


def http_get(url: str, timeout: float = 30) -> str | None:
    """The page, or None when the site says there's no such page (404)."""
    try:
        r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
    except requests.RequestException as e:
        raise ReleasesError(f"Couldn't reach {url}: {e}") from e
    if r.status_code == 404:
        return None
    if r.status_code >= 400:
        raise ReleasesError(f"{url} returned HTTP {r.status_code}.")
    return r.text


def wednesdays(start: date, end: date) -> list[date]:
    day = start + timedelta(days=(2 - start.weekday()) % 7)
    out = []
    while day <= end:
        out.append(day)
        day += timedelta(days=7)
    return out


def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


# ---------- releases.db ----------

DDL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS week (
    week TEXT PRIMARY KEY,          -- the Wednesday it's filed under (YYYY-MM-DD)
    pack_date TEXT,                 -- the date in the page's address (a day off now and then)
    url TEXT,
    status TEXT NOT NULL,           -- read | none (no pack found) | empty (no issues on the page)
    read_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS release (
    id INTEGER PRIMARY KEY,
    week TEXT NOT NULL,
    grp TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    series TEXT NOT NULL,
    number TEXT,
    extra TEXT NOT NULL DEFAULT '',
    year_hint INTEGER,
    issue_id INTEGER,
    volume_id INTEGER,
    how TEXT NOT NULL DEFAULT '',   -- date | name | user | skip | none (tried, no match); '' = not tried yet
    url TEXT,                       -- the page it was listed on
    UNIQUE (week, grp, label, title)
);
CREATE TABLE IF NOT EXISTS post (   -- the publishers' own week posts before the packs, from their listings
    url TEXT PRIMARY KEY,
    day TEXT NOT NULL,
    grp TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS release_issue ON release(issue_id);
CREATE INDEX IF NOT EXISTS release_volume ON release(volume_id);
"""


def connect(path: Path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript(DDL)
    if "url" not in {r[1] for r in con.execute("PRAGMA table_info(release)")}:  # a file from before 2015 support
        con.execute("ALTER TABLE release ADD COLUMN url TEXT")
    con.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('schema', ?)", (str(SCHEMA),))
    con.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('source', ?)", (SITE,))
    return con


def has_releases(path: Path | None) -> bool:
    if not path or not Path(path).is_file():
        return False
    try:
        with closing(sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)) as con:
            return bool(con.execute("SELECT 1 FROM release WHERE issue_id IS NOT NULL LIMIT 1").fetchone())
    except sqlite3.Error:
        return False


def _ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)


def save_week(con: sqlite3.Connection, week: date, url: str | None, pack_date: date | None,
              entries: list[Entry] | None) -> None:
    """Store one week's titles. Matches (and your picks) of titles still listed are kept."""
    now = datetime.now().isoformat(timespec="seconds")
    status = "none" if entries is None else "read" if entries else "empty"
    with con:
        con.execute("INSERT OR REPLACE INTO week (week, pack_date, url, status, read_at) VALUES (?, ?, ?, ?, ?)",
                    (week.isoformat(), pack_date.isoformat() if pack_date else None, url, status, now))
        if entries is None:
            return
        keep = set()
        for e in entries:
            keep.add((e.group, e.label, e.title))
            con.execute(
                """INSERT INTO release (week, grp, label, title, series, number, extra, year_hint, url)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (week, grp, label, title) DO UPDATE SET
                     series = excluded.series, number = excluded.number, extra = excluded.extra,
                     year_hint = excluded.year_hint, url = excluded.url""",
                (week.isoformat(), e.group, e.label, e.title, e.series, e.number, e.extra, e.year_hint,
                 e.url or url))
        for rid, g, lab, t in con.execute("SELECT id, grp, label, title FROM release WHERE week = ?",
                                          (week.isoformat(),)).fetchall():
            if (g, lab, t) not in keep:
                con.execute("DELETE FROM release WHERE id = ?", (rid,))


# ---------- matching ----------

@dataclass
class _Issue:
    id: int
    volume_id: int
    number: str
    day: date
    volume: str
    start_year: int | None
    publisher: str


_SPELLED_OUT = [(re.compile(r"\bDr\b\.?", re.I), "Doctor"), (re.compile(r"\bMr\b\.?", re.I), "Mister"),
                (re.compile(r"\bMs\b\.?", re.I), "Miss"), (re.compile(r"\bSt\b\.?", re.I), "Saint")]


def _variants(series: str) -> list[str]:
    """Normalized forms of a series name to compare: as written, without a year
    ("Batman 2026 Annual"), and without a bracketed part ("(Chapter 03)")."""
    out = [series, _YEAR_RE.sub(" ", series), re.sub(r"\([^)]*\)", " ", series), strip_volume(series)[0]]
    out.append(re.sub(r"\([^)]*\)", " ", _YEAR_RE.sub(" ", series)))
    for short, long in _SPELLED_OUT:  # "Dr Fate": Doctor Fate
        out += [short.sub(long, o) for o in list(out) if short.search(o)]
    return [n for n in dict.fromkeys(norm_name(s) for s in out) if n]


def similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    ratio = SequenceMatcher(None, a, b).ratio()
    wa, wb = set(a.split()), set(b.split())
    if wa and wb and (wa <= wb or wb <= wa):  # every word of one is in the other
        ratio = max(ratio, 0.8 + 0.2 * min(len(wa), len(wb)) / max(len(wa), len(wb)) - 0.05)
    return ratio


def publisher_fits(group: str, label: str, publisher: str) -> bool:
    """The DC, Marvel and Image sections are that publisher (ComicVine files their imprints,
    Vertigo, Icon, Skybound, under it); an indie title's heading is the start of its name."""
    pub = (publisher or "").lower().strip()
    if group in GROUP_PUBLISHER:
        return pub == GROUP_PUBLISHER[group]
    lab = norm_name(label)
    want = LABEL_PUBLISHER.get(lab.replace(" ", ""), lab)
    return bool(want) and norm_name(pub).startswith(norm_name(want).split(" ")[0])


def _parse_day(s) -> date | None:
    try:
        return date.fromisoformat(str(s)[:10])
    except (TypeError, ValueError):
        return None


def _dated_issues(cv, first: date, last: date) -> dict[str, list[_Issue]]:
    """Issues ComicVine says went on sale between these days, by issue number."""
    cols = {r[1] for r in cv.db.execute("PRAGMA table_info(cv_issue)")}
    if "store_date" not in cols:
        return {}
    rows = cv.db.execute(
        """SELECT i.id, i.volume_id, i.issue_number, i.store_date, v.name, v.start_year, p.name
           FROM cv_issue i JOIN cv_volume v ON v.id = i.volume_id
           LEFT JOIN cv_publisher p ON p.id = v.publisher_id
           WHERE i.store_date BETWEEN ? AND ?""", (first.isoformat(), last.isoformat())).fetchall()
    out: dict[str, list[_Issue]] = defaultdict(list)
    for iid, vid, num, store, vname, start, pub in rows:
        day = _parse_day(store)
        if day is None:
            continue
        try:
            start = int(start) if start else None
        except (TypeError, ValueError):
            start = None
        out[norm_issue(str(num or ""))].append(_Issue(iid, vid, str(num or ""), day, vname or "", start, pub or ""))
    return out


def _score(row, names: list[str], vol_names: list[str], publisher: str, start_year, days_off: int) -> float:
    sim = max((similarity(n, v) for n in names for v in vol_names), default=0.0)
    if sim < 0.78:
        return 0.0
    fits = publisher_fits(row["grp"], row["label"], publisher)
    score = sim
    if row["grp"] in GROUP_PUBLISHER and not fits:
        # A title in the Marvel section is a Marvel comic, unless another publisher's volume
        # has its name exactly: a co-publication (The Shadow/Batman from Dynamite, Marvel Action
        # from IDW), or an Image book the pack listed under Marvel.
        score -= OTHER_PUBLISHER_PENALTY
        if score < 0.78:
            return 0.0
    if fits:
        score += 0.06
    if row["year_hint"] and start_year == row["year_hint"]:
        score += 0.04
    return score - 0.002 * abs(days_off)


def match_by_date(row, week: date, dated: dict[str, list[_Issue]], window: int = 6) -> tuple[int, int] | None:
    if not row["number"]:
        return None
    names = _variants(row["series"])
    best, best_score = None, 0.0
    for iss in dated.get(norm_issue(row["number"]), []):
        off = (iss.day - week).days
        if abs(off) > window:
            continue
        s = _score(row, names, [norm_name(iss.volume)], iss.publisher, iss.start_year, off)
        if s > best_score:
            best, best_score = iss, s
    return (best.id, best.volume_id) if best else None


@dataclass
class Choice:
    """A volume to pick for a release title, with its issue of that number."""
    volume: object  # models.Volume
    issue: object | None  # models.CVIssue with the title's number, if the volume has one
    fits_publisher: bool
    days_off: int | None  # the issue's date against the week (store date, else cover date)
    near: bool  # dated around that week
    similarity: float


_CV_ISSUE_RE = re.compile(r"4000-(\d+)")
_CV_VOLUME_RE = re.compile(r"4050-(\d+)")


def choices(cv, row: dict, query: str | None = None, number: str | None = None,
            limit: int = 12, blacklist: Iterable[str] = ()) -> list[Choice]:
    """Volumes to pick from for a release title, best first: found by the title's series
    (or `query`, which may also be a ComicVine volume or issue link or id), then those of the
    section's publisher, that have the issue number, dated around the week, named closest.
    For a title in the DC, Marvel or Image section, other publishers' volumes come after all
    of that publisher's (a co-publication is still there to pick)."""
    from .matcher import GroupMatch, Matcher

    week = date.fromisoformat(row["week"])
    number = (number or row.get("number") or "1").strip().lstrip("#").strip() or "1"
    q = (query or "").strip()
    # An issue link (or a bare id that isn't a volume): its own number
    m = _CV_ISSUE_RE.search(q)
    issue_id = int(m.group(1)) if m else None
    if issue_id is None and q.lstrip("#").isdigit() and not cv.volumes([int(q.lstrip("#"))]):
        issue_id = int(q.lstrip("#"))
    if issue_id and (found := cv.db.execute("SELECT issue_number FROM cv_issue WHERE id = ?",
                                            (issue_id,)).fetchone()):
        number = str(found[0])
    group = GroupMatch(row["series"], row.get("year_hint"), [number])
    matcher = Matcher(cv)
    queries = [q] if q else _queries(row["series"])
    cands = {}
    for one in queries:
        for c in matcher.search(group, one, (week.year - 1, week.year + 1)):
            cands.setdefault(c.volume.id, c)
    names = _variants(q if q and not _CV_VOLUME_RE.search(q) and issue_id is None and not q.lstrip("#").isdigit()
                      else row["series"])
    want = norm_issue(number)
    out = []
    blacklist = set(blacklist)
    for c in cands.values():
        v = c.volume
        if v.publisher in blacklist:  # your publisher blacklist (foreign reprints)
            continue
        fits = publisher_fits(row["grp"], row.get("label") or "", v.publisher)
        issue = c.issues.get(want) or next((i for i in c.issues.values() if norm_issue(i.number) == want), None)
        off, near = None, False
        if issue:
            day = _parse_day(issue.store_date) or _parse_day(issue.cover_date)
            if day:
                off = (day - week).days
                near = -45 <= off <= (21 if issue.store_date else 120)
        vol_names = [norm_name(v.name), *(norm_name(a) for a in v.aliases)]
        sim = max((similarity(n, x) for n in names for x in vol_names), default=0.0)
        out.append(Choice(v, issue, fits, off, near, sim))

    def rank(ch: Choice):
        # Named about as closely (to the nearest 0.05) comes before having the number: "Batman:
        # Hush" before Batman (2016) #23 for "Batman - Hush #23".
        name = round((ch.similarity + (0.04 if row.get("year_hint") == ch.volume.start_year else 0)) * 20)
        return (ch.fits_publisher, ch.near, name, ch.issue is not None,
                -abs(ch.days_off) if ch.days_off is not None else -10 ** 6)
    out.sort(key=rank, reverse=True)
    return out[:limit]


def _queries(series: str) -> list[str]:
    """Names to search for a title: as written, without a year or bracketed part, and the
    part before " - " ("Lady Baltimore - The Constant Death of Dr. Rose")."""
    out = [series, _YEAR_RE.sub(" ", series), re.sub(r"\([^)]*\)", " ", series), strip_volume(series)[0]]
    if " - " in series:
        out.append(series.replace(" - ", ": "))
        out.append(series.split(" - ")[0])
    for short, long in _SPELLED_OUT:
        out += [short.sub(long, o) for o in list(out) if short.search(o)]
    return [x for x in dict.fromkeys(re.sub(r"\s+", " ", o).strip() for o in out) if x]


def match_by_name(row, week: date, cv) -> tuple[int, int] | None:
    """Volumes found by name; the issue with this number dated closest to the week
    (store date, else the cover date, which usually runs a month or two ahead)."""
    if not row["number"]:
        return None
    names = _variants(row["series"])
    vols = {}
    for n in names:
        for v in cv.find_volumes(n, limit=40):
            vols.setdefault(v.id, v)
    if not vols:
        return None
    want = norm_issue(row["number"])
    issues = cv.issues_for_volumes(list(vols))
    best, best_score = None, 0.0
    for vid, iss_list in issues.items():
        v = vols[vid]
        vol_names = [norm_name(v.name), *(norm_name(a) for a in v.aliases)]
        for iss in iss_list:
            if norm_issue(iss.number) != want:
                continue
            day = _parse_day(iss.store_date) or _parse_day(iss.cover_date)
            if day is None:
                continue
            off = (day - week).days
            if not (-45 <= off <= (21 if iss.store_date else 120)):
                continue
            s = _score(row, names, vol_names, v.publisher, v.start_year,
                       off if iss.store_date else max(0, off - 45))
            if s > best_score:
                best, best_score = iss, s
    return (best.id, best.volume_id) if best else None


@dataclass
class MatchResult:
    matched: int = 0
    unmatched: int = 0
    by_date: int = 0
    by_name: int = 0


def match(con: sqlite3.Connection, cv, weeks: Iterable[str] | None = None, again: bool = False,
          progress: Callable[[str], None] | None = None) -> MatchResult:
    """Match titles to localcv.db issues: the unmatched ones (all but your picks with
    `again`), in these weeks or all of them."""
    con.row_factory = sqlite3.Row
    where = ["how NOT IN ('user', 'skip')"]
    if not again:
        where.append("issue_id IS NULL")
    args: list = []
    weeks = list(weeks) if weeks is not None else None
    if weeks is not None:
        if not weeks:
            return MatchResult()
        where.append(f"week IN ({','.join('?' * len(weeks))})")
        args += weeks
    rows = [dict(r) for r in con.execute(f"SELECT * FROM release WHERE {' AND '.join(where)}", args)]
    con.row_factory = None
    reparsed = []
    for r in rows:  # titles read before a fix to parse_title get its benefit too
        series, number, extra = parse_title(r["title"])
        if (series, number, extra) != (r["series"], r["number"], r["extra"]):
            r.update(series=series, number=number, extra=extra)
            reparsed.append((series, number, extra, r["id"]))
    if reparsed:
        with con:
            con.executemany("UPDATE release SET series = ?, number = ?, extra = ? WHERE id = ?", reparsed)
    result = MatchResult()
    if not rows:
        if weeks is None:
            stamp_localcv(con, cv)
        return result
    days = [date.fromisoformat(r["week"]) for r in rows]
    if progress:
        progress("Reading the issues ComicVine dates in those weeks…")
    dated = _dated_issues(cv, min(days) - timedelta(days=8), max(days) + timedelta(days=8))
    updates = []
    for n, r in enumerate(rows, 1):
        week = date.fromisoformat(r["week"])
        hit = match_by_date(r, week, dated)
        how = "date"
        if hit is None:
            hit, how = match_by_name(r, week, cv), "name"
        if hit:
            result.matched += 1
            result.by_date += how == "date"
            result.by_name += how == "name"
            updates.append((hit[0], hit[1], how, r["id"]))
        else:
            result.unmatched += 1
            updates.append((None, None, "none", r["id"]))
        if progress and n % 50 == 0:
            progress(f"Matched {n:,} of {len(rows):,} titles…")
    with con:
        con.executemany("UPDATE release SET issue_id = ?, volume_id = ?, how = ? WHERE id = ?", updates)
    if weeks is None:  # every unmatched title has been tried against this localcv.db
        stamp_localcv(con, cv)
    return result


# ---------- after localcv.db changes ----------

def _localcv_stamp(path) -> dict[str, str]:
    st = Path(path).stat()
    return {"localcv_mtime": str(st.st_mtime), "localcv_size": str(st.st_size)}


def stamp_localcv(con: sqlite3.Connection, cv) -> None:
    """Note the localcv.db the unmatched titles were last tried against."""
    with con:
        con.executemany("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                        list(_localcv_stamp(cv.path).items()))


def localcv_changed(path: Path | None, localcv_path) -> bool:
    """True when releases.db has titles left to match and localcv.db isn't the file they
    were last tried against (a newer download, or issues added in Data management)."""
    if not path or not Path(path).is_file() or not localcv_path or not Path(localcv_path).is_file():
        return False
    with closing(_ro(path)) as con:
        if not con.execute("SELECT 1 FROM release WHERE issue_id IS NULL AND how NOT IN ('user', 'skip') "
                           "LIMIT 1").fetchone():
            return False
        meta = dict(con.execute("SELECT key, value FROM meta WHERE key LIKE 'localcv_%'"))
    now = _localcv_stamp(localcv_path)
    try:
        return (abs(float(meta.get("localcv_mtime", 0)) - float(now["localcv_mtime"])) > 0.001
                or meta.get("localcv_size") != now["localcv_size"])
    except ValueError:
        return True


# ---------- updating ----------

@dataclass
class UpdateResult:
    read: list[str] = field(default_factory=list)  # weeks read
    not_found: list[str] = field(default_factory=list)
    titles: int = 0
    match: MatchResult = field(default_factory=MatchResult)
    error: str = ""


def weeks_to_read(con: sqlite3.Connection, today: date, since: date = FIRST_WEEK) -> list[date]:
    """Every Wednesday from `since` that isn't read yet (weeks with no pack found are tried
    again; before the packs, the listings are complete, so not those), plus the last few
    weeks again."""
    done = {w: s for w, s in con.execute("SELECT week, status FROM week WHERE status != 'none' OR week < ?",
                                         (PACKS_FROM.isoformat(),))}
    out = []
    for w in wednesdays(since, today):
        recent = (today - w).days <= RECHECK_DAYS
        if w.isoformat() not in done or recent:
            out.append(w)
    return out


def update(path: Path, cv, today: date | None = None, since: date = FIRST_WEEK,
           progress: Callable[[str], None] | None = None, fetch: Callable[[str], str | None] = http_get,
           pause: float = PAUSE, stop: Callable[[], bool] | None = None) -> UpdateResult:
    """Read the weeks not read yet (and the last few again), then match their titles."""
    today = today or date.today()
    say = progress or (lambda _m: None)
    result = UpdateResult()
    with closing(connect(path)) as con:
        todo = weeks_to_read(con, today, since)
        known: dict[date, str] = {}
        downloads = 0

        def get(url):
            nonlocal downloads
            if downloads and pause:
                time.sleep(pause)
            downloads += 1
            return fetch(url)

        posts: dict[date, list[tuple[str, str, date]]] = {}
        if any(w < PACKS_FROM for w in todo):
            try:
                find_old_posts(con, get, say)
            except ReleasesError as e:
                result.error = str(e)
                todo = [w for w in todo if w >= PACKS_FROM]
            posts = old_posts(con)
        if any(w >= PACKS_FROM for w in todo):
            try:  # the newest packs, with their exact dates
                listing = get(f"{SITE}/tag/marvel-week/")
                known = recent_packs(listing or "")
            except ReleasesError:
                pass
        for n, week in enumerate(todo, 1):
            if stop and stop():
                break
            say(f"Reading the week of {week:%b %d, %Y} ({n} of {len(todo)})…")
            if week < PACKS_FROM:  # one post per publisher
                found = posts.get(week, [])
                entries: list[Entry] = []
                try:
                    for url, grp, _day in found:
                        entries += parse_page(get(url) or "", grp, url)
                except ReleasesError as e:
                    result.error = str(e)
                    break
                if found:
                    save_week(con, week, found[0][0], min(d for _u, _g, d in found), entries)
                    result.read.append(week.isoformat())
                    result.titles += len(entries)
                else:
                    save_week(con, week, None, None, None)
                    result.not_found.append(week.isoformat())
                continue
            near = sorted((d for d in known if abs((d - week).days) <= 3), key=lambda d: abs((d - week).days))
            tries = [(d, known[d]) for d in near] or [
                (d, pack_url(d)) for d in (week, week - timedelta(days=1), week + timedelta(days=1))]
            if week in MISDATED_PACKS:
                tries.insert(0, (week, MISDATED_PACKS[week]))
            page, found_url, found_day = None, None, None
            try:
                for d, url in tries:
                    page = get(url)
                    if page is not None:
                        found_url, found_day = url, d
                        break
                if page is None:  # a typo in the address, or an odd day: ask the site's search
                    url = find_in_search(get(search_url(week)) or "", week)
                    if url:
                        page = get(url)
                        found_url, found_day = url, week
                        if (m := _PACK_LINK_RE.search(url)):
                            day = date.fromisoformat(m.group(1))
                            found_day = day if abs((day - week).days) <= 3 else week
            except ReleasesError as e:
                result.error = str(e)
                break
            if page is None:
                if not con.execute("SELECT 1 FROM week WHERE week = ? AND status = 'read'",
                                   (week.isoformat(),)).fetchone():  # never forget a week read before
                    save_week(con, week, None, None, None)
                result.not_found.append(week.isoformat())
                continue
            entries = parse_pack(page, found_url or "")
            save_week(con, week, found_url, found_day, entries)
            result.read.append(week.isoformat())
            result.titles += len(entries)
        if result.read:
            result.match = match(con, cv, result.read, progress=say)
    return result


# ---------- reading releases.db (the review tabs, Data management) ----------

def release_counts(path: Path | None, volume_ids: Iterable[int]) -> dict[int, int]:
    """Per volume: how many of its issues were in a weekly pack."""
    ids = list(set(volume_ids))
    if not ids or not path or not Path(path).is_file():
        return {}
    out: dict[int, int] = {}
    with closing(_ro(path)) as con:
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            out.update(con.execute(
                f"SELECT volume_id, COUNT(DISTINCT issue_id) FROM release WHERE volume_id IN "
                f"({','.join('?' * len(chunk))}) GROUP BY volume_id", chunk).fetchall())
    return out


def released_issues(path: Path | None, issue_ids: Iterable[int]) -> dict[int, str]:
    """Of these issues, the ones in a weekly pack: {issue id: the week}."""
    ids = list(set(issue_ids))
    if not ids or not path or not Path(path).is_file():
        return {}
    out: dict[int, str] = {}
    with closing(_ro(path)) as con:
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            out.update(con.execute(
                f"SELECT issue_id, MIN(week) FROM release WHERE issue_id IN ({','.join('?' * len(chunk))}) "
                "GROUP BY issue_id", chunk).fetchall())
    return out


def unmatched_in(path: Path | None, first: date, last: date) -> list[dict]:
    """Titles from packs between these days that aren't matched to an issue."""
    if not path or not Path(path).is_file():
        return []
    with closing(_ro(path)) as con:
        con.row_factory = sqlite3.Row
        return [dict(r) for r in con.execute(
            "SELECT * FROM release WHERE how = 'none' AND week BETWEEN ? AND ? "
            "ORDER BY week, grp, label, title", (first.isoformat(), last.isoformat()))]


@dataclass
class Status:
    weeks: int = 0
    first: str | None = None
    last: str | None = None
    titles: int = 0
    matched: int = 0
    unmatched: int = 0
    skipped: int = 0
    pending: int = 0  # read but not matched yet (an update still running, or stopped)
    not_found: list[str] = field(default_factory=list)


def status(path: Path | None) -> Status:
    st = Status()
    if not path or not Path(path).is_file():
        return st
    with closing(_ro(path)) as con:
        st.weeks, st.first, st.last = con.execute(
            "SELECT COUNT(*), MIN(week), MAX(week) FROM week WHERE status = 'read'").fetchone()
        st.titles, st.matched, st.skipped, st.unmatched = con.execute(
            "SELECT COUNT(*), COUNT(issue_id), SUM(how = 'skip'), SUM(how = 'none') FROM release").fetchone()
        st.skipped, st.unmatched = st.skipped or 0, st.unmatched or 0
        st.pending = st.titles - st.matched - st.skipped - st.unmatched
        st.not_found = [w for (w,) in con.execute("SELECT week FROM week WHERE status != 'read' ORDER BY week")]
    return st


def unmatched(path: Path | None, limit: int = 2000) -> list[dict]:
    if not path or not Path(path).is_file():
        return []
    with closing(_ro(path)) as con:
        con.row_factory = sqlite3.Row
        return [dict(r) for r in con.execute(
            "SELECT * FROM release WHERE how = 'none' ORDER BY week DESC, grp, label, title "
            "LIMIT ?", (limit,))]


def set_issue(path: Path, release_ids: list[int], issue_id: int | None, volume_id: int | None) -> None:
    """Your pick for these titles (None: no ComicVine issue; it stops showing as unmatched)."""
    with closing(connect(path)) as con, con:
        con.executemany("UPDATE release SET issue_id = ?, volume_id = ?, how = ? WHERE id = ?",
                        [(issue_id, volume_id, "user" if issue_id else "skip", rid) for rid in release_ids])


def clear_pick(path: Path, release_ids: list[int]) -> None:
    with closing(connect(path)) as con, con:
        con.executemany("UPDATE release SET issue_id = NULL, volume_id = NULL, how = 'none' WHERE id = ?",
                        [(rid,) for rid in release_ids])


# ---------- with the settings (the app and the command line) ----------

def _cv(settings):
    from .localcv import LocalCV

    if not settings.localcv_path:
        raise ReleasesError("Set localcv_path in cblstudio.toml first.")
    return LocalCV(settings.localcv_path, settings.resolved_index_path)


def update_releases(settings, progress=None, stop=None, today: date | None = None,
                    since: date = FIRST_WEEK) -> UpdateResult:
    cv = _cv(settings)
    try:
        return update(settings.resolved_releases_path, cv, today=today, since=since, progress=progress, stop=stop)
    finally:
        cv.close()


def rematch(settings, again: bool = False, progress=None) -> MatchResult:
    """Match the titles that aren't matched yet (every title but your picks with `again`):
    after a new localcv.db, or after adding issues in Data management."""
    path = settings.resolved_releases_path
    if not Path(path).is_file():
        return MatchResult()
    cv = _cv(settings)
    try:
        with closing(connect(path)) as con:
            return match(con, cv, again=again, progress=progress)
    finally:
        cv.close()


_auto_lock = threading.Lock()


def rematch_if_localcv_changed(settings, progress=None) -> MatchResult | None:
    """Match the titles not matched yet when localcv.db has changed since they were last
    tried, and the search index is up to date (when it isn't, rebuilding the indexes
    matches them afterwards). None when there was nothing to do, or it's already running."""
    path = settings.resolved_releases_path
    if not localcv_changed(path, settings.localcv_path):
        return None
    if not _auto_lock.acquire(blocking=False):
        return None
    try:
        cv = _cv(settings)
        try:
            if cv.index_is_stale():
                return None
            with closing(connect(path)) as con:
                return match(con, cv, progress=progress)
        finally:
            cv.close()
    finally:
        _auto_lock.release()


def find_choices(settings, row: dict, query: str | None = None, number: str | None = None) -> list[Choice]:
    cv = _cv(settings)
    try:
        return choices(cv, row, query, number, blacklist=settings.matching.publisher_blacklist)
    finally:
        cv.close()


def pick_issue(settings, release_ids: list[int], issue_id: int) -> str:
    """Use this localcv.db issue for these titles. Returns the issue, as "Series (year) #n"."""
    cv = _cv(settings)
    try:
        row = cv.db.execute(
            "SELECT i.volume_id, v.name, v.start_year, i.issue_number FROM cv_issue i "
            "JOIN cv_volume v ON v.id = i.volume_id WHERE i.id = ?", (issue_id,)).fetchone()
    finally:
        cv.close()
    if not row:
        raise ReleasesError(f"localcv.db has no issue 4000-{issue_id}. Add it from ComicVine first "
                            "(Add issues localcv.db is missing, at the top of this tab).")
    set_issue(settings.resolved_releases_path, release_ids, issue_id, row[0])
    return f"{row[1]} ({row[2]}) #{row[3]}"
