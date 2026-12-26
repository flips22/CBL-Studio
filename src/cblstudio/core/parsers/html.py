"""HTML pages (fetched or saved): headings split lists, list items are issue lines.

Layouts handled:
  - Marvel Guides (Squarespace): h3 per part, an li per issue line, figcaption captions.
  - How to Love Comics and similar WordPress pages: each issue is a paragraph whose
    bold text is the title ("**Venom #255** (Part 3) Written by ..."). Only the bold
    part is read, and paragraphs without one are treated as description.
  - League of Comic Geeks event pages: every issue carries data-sorting="Series #N",
    and the header states the year range.
  - Comic Book Reading Orders: each issue is an li.issue with a span.issue-title and a
    span.year, next to a read-tracking checkbox whose hidden label says "Mark ... as read".
  - Redwing (an app, so pages are saved as HTML): the list is div.List > an infinite
    scroll container with one entry per issue ("1." and a paragraph with the issue).
    An "UP NEXT" card above it repeats the first issue and is skipped.
  - DC Comics collection pages (dc.com): a heading per section over a grid of issue
    cards (span.thumb-issue__title) with each issue's release date. Cards for whole
    series are reported as skipped, and so are issues the page hadn't loaded yet.
  - Reading Orders (readingorders.com, a Next.js app): the page's own data, embedded in
    self.__next_f.push(...) scripts, has every issue in order with its release date and
    the collected edition it's in. The edition's contents ("Fantastic Four (1998)
    #570-588") give the series' start year when the issue's name and number are in it.
    A timeline page (readingorders.com/timeline/...) has no issues, only its reading
    orders in order: each becomes a list holding a link to its page, to be followed.
  - Comics Back Issues (comicsbackissues.com): sortable tables (TablePress) with a row
    per issue ("Amazing Spider-Man 2nd Series #1") and usually its year or release date.
Anything else falls back to reading headings, list items and paragraphs in order.
Text hidden from view (screen-reader labels, checkbox labels) is ignored everywhere.
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta

from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

from ..models import ImportResult, ParsedLine, ParsedList
from ..normalize import norm_issue, norm_name
from .lines import classify, group_lines

_TAGS = ["h1", "h2", "h3", "h4", "h5", "h6", "li", "p", "figcaption", "dt", "dd"]
_SITE_SUFFIX_RE = re.compile(r"\s+[—–|\-]\s+[^—–|]+$")  # " — Marvel Guides"
_PAGE_SUFFIX_RE = re.compile(
    r"\s*(?:\((?:marvel|dc)(?: comics)?\))?\s*(?:event\s+)?reading order(?:\s*(?:&|and)?\s*checklist)?(?:\s+guide)?\s*$",
    re.I)
_LOCG_YEARS_RE = re.compile(r"(\d{4})\s*-\s*(\d{4}|present)", re.I)
BOLD_PAGE_MIN = 3  # bold issue titles needed before a page counts as a bold-title layout
_LINE_BREAK = " "  # stands in for <br>; newlines in the page source are just spacing
# Visually hidden text: screen-reader labels, and labels of read-tracking checkboxes.
_HIDDEN_SELECTORS = (".sr", ".sr-only", ".screen-reader-text", ".visually-hidden", ".visuallyhidden",
                     "[aria-hidden=true]", "label:has(input[type=checkbox])", "input", "select")


def _text(el: Tag) -> list[str]:
    raw = el.get_text(" ")
    return [" ".join(part.split()) for part in raw.split(_LINE_BREAK) if part.strip()]


_NEVER_HIDDEN = {"html", "body", "main", "article", "section", "ul", "ol", "table"}
MAX_HIDDEN_TEXT = 150  # hidden labels are short; a container with more text is page structure


def _drop_hidden(soup: BeautifulSoup) -> None:
    """Remove small visually hidden elements (screen-reader labels, checkbox labels).

    Only small ones: some sites put a class like "sr" on <html> itself, and dialogs
    set aria-hidden on the whole page behind them. Removing those would lose the list.
    """
    for sel in _HIDDEN_SELECTORS:
        for el in soup.select(sel):
            if el.decomposed or el.name in _NEVER_HIDDEN:
                continue
            if len(el.get_text()) <= MAX_HIDDEN_TEXT:
                el.decompose()


def _bold_issue(el: Tag) -> str | None:
    """The bold issue title at the start of a paragraph, if it has one with a "#"."""
    b = el.find(["strong", "b"])
    if not b:
        return None
    text = " ".join(b.get_text(" ").split())
    return text if "#" in text else None


MAX_PLAIN_ISSUE_WORDS = 12


def _plain_issue(el: Tag) -> str | None:
    """A paragraph that is nothing but an issue line ("Storm #5", "Doctor Strange of
    Asgard #1 to #5"): Comic Book Herald bolds only the main series and leaves its
    tie-ins plain. Sentences that mention an issue are longer, or end like one."""
    text = " ".join(el.get_text(" ").split())
    if "#" not in text or len(text.split()) > MAX_PLAIN_ISSUE_WORDS or text.endswith((".", "!", "?", ":")):
        return None
    return text


def clean_page_title(title: str) -> str:
    title = _SITE_SUFFIX_RE.sub("", title).strip()
    return _PAGE_SUFFIX_RE.sub("", title).strip(" :-") or title or "Reading List"


def html_to_items(html: str) -> tuple[str, list[tuple[str, str]]]:
    """Return (page title, [(kind, text), ...]) in document order."""
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else ""
    for junk in soup(["script", "style", "noscript", "nav", "footer", "header", "form", "button", "aside"]):
        junk.decompose()
    for comments in soup.select("#comments, .comments-area, .comment-list, .commentlist"):
        comments.decompose()  # readers' comments ("where it says Iron Man #6 ...") aren't the list
    _drop_hidden(soup)
    for br in soup.find_all("br"):
        br.replace_with(_LINE_BREAK)
    root = soup.find("main") or soup.find("article") or soup.body or soup

    elements = [el for el in root.find_all(_TAGS)
                if not (el.name in ("p", "figcaption") and el.find_parent("li"))
                and not (el.name == "p" and el.find_parent("figcaption"))]
    bold_layout = sum(1 for el in elements if el.name == "p" and _bold_issue(el)) >= BOLD_PAGE_MIN

    items: list[tuple[str, str]] = []
    last_caption = None
    for el in elements:
        kind = "heading" if re.fullmatch(r"h\d", el.name) else "caption" if el.name == "figcaption" else "text"
        if bold_layout and el.name == "p" and kind == "text":
            bold = _bold_issue(el) or _plain_issue(el)
            if bold:
                items.append(("text", bold))
            else:
                items.append(("prose", " ".join(el.get_text(" ").split())[:200]))
            continue
        if el.name == "li" and el.find(["ul", "ol"]):
            # Parent of a nested list: keep only its own text.
            own = "".join(s for s in el.find_all(string=True, recursive=False))
            lines = [own.strip()] if own.strip() else []
        else:
            lines = _text(el)
        for line in lines:
            if kind == "text" and line == last_caption:
                continue
            if kind == "caption":
                last_caption = line
            items.append((kind, line))
    return title, items


def parse_locg(html: str, url: str = "") -> ImportResult | None:
    """League of Comic Geeks event page, or None if this isn't one."""
    if 'data-sorting="' not in html:
        return None
    soup = BeautifulSoup(html, "html.parser")
    seen: set[str] = set()
    items: list[tuple[str, str]] = []
    for el in soup.select("[data-sorting]"):
        text = " ".join(el["data-sorting"].split())
        if "#" in text and text not in seen:  # one entry per issue, not per variant cover
            seen.add(text)
            items.append(("text", text))
    if not items:
        return None
    raw_title = soup.title.get_text(strip=True) if soup.title else ""
    title = clean_page_title(raw_title)
    years = None
    header = soup.get_text(" ")
    if m := _LOCG_YEARS_RE.search(header):
        end = date.today().year if m.group(2).lower() == "present" else int(m.group(2))
        years = (int(m.group(1)), end)
    result = group_lines(items, default_title=title, title=title, source=url or "html")
    result.year_range = years
    result.site = "LoCG"
    return result


CBRO_HOME = "https://comicbookreadingorders.com/"


def is_cbro(url: str) -> bool:
    host = urlsplit(url or "").netloc.lower()
    return host == "comicbookreadingorders.com" or host.endswith(".comicbookreadingorders.com")


def parse_cbro(html: str, url: str = "") -> ImportResult | None:
    """Comic Book Reading Orders page, or None if this isn't one.

    Reads span.issue-title in each li.issue, keeps the page's section headings, and
    takes the year range from the issues' own years ("(2024)").
    """
    if 'class="issue-title' not in html:
        return None
    soup = BeautifulSoup(html, "html.parser")
    _drop_hidden(soup)
    root = soup.find("main") or soup.find("article") or soup.body or soup
    items: list[tuple[str, str]] = []
    years: list[int] = []
    base = url or ((soup.find("link", rel="canonical") or {}).get("href") if soup.find("link", rel="canonical")
                   else "") or CBRO_HOME
    for el in root.find_all(["h1", "h2", "h3", "h4", "li"]):
        if el.name == "li" and "evrow" in (el.get("class") or []):
            # An event card ("Read Infinity Gauntlet here. 51 issues"): the event's own
            # page has its issues. Kept in its place, so they can be added there.
            link = el.select_one(".ev-line a[href]") or el.select_one("a[href]")
            if link:
                tip = el.select_one(".tip")
                items.append(("event", " ".join(link.get_text(" ").split()),
                              (urljoin(base, link["href"]), " ".join(tip.get_text(" ").split()) if tip else "")))
            continue
        if el.name == "li":
            title = el.select_one(".issue-title")
            if not title:
                continue
            # The "(2024)" after the title is the issue's own year, not the series' start year.
            year = None
            if (y := el.select_one(".year")) and (m := re.search(r"\d{4}", y.get_text())):
                year = int(m.group())
                years.append(year)
            items.append(("issue", " ".join(title.get_text(" ").split()), year))
        else:
            items.append(("heading", " ".join(el.get_text(" ").split())))
    if not any(item[0] == "issue" for item in items):
        return None
    title = clean_page_title(soup.title.get_text(strip=True) if soup.title else "")
    result = group_lines(items, default_title=title, title=title, source=url or "html", any_heading_splits=True)
    result.year_range = (min(years), max(years)) if years else None
    result.site = "CBRO"
    return result


def parse_redwing(html: str, url: str = "") -> ImportResult | None:
    """Redwing reading order saved as HTML, or None if this isn't one."""
    if "infinite-scroll-component" not in html:
        return None
    soup = BeautifulSoup(html, "html.parser")
    scroll = soup.select_one("div.List .infinite-scroll-component")
    if not scroll:
        return None
    items: list[tuple[str, str]] = []
    for entry in scroll.find_all(recursive=False):
        p = entry.find("p")
        text = " ".join(p.get_text(" ").split()) if p else ""
        if text and not text.lower().startswith("this concludes"):
            items.append(("issue", text))  # every entry is an issue, even without a "#" (one-shots)
    if not items:
        return None
    heading = soup.find(["h1", "h2", "h3"])  # the character or event name, e.g. "Ant-Man (Henry Pym)"
    title = " ".join(heading.get_text(" ").split()) if heading else clean_page_title(
        soup.title.get_text(strip=True) if soup.title else "")
    result = group_lines(items, default_title=title, title=title, source=url or "html")
    result.site = "Redwing"
    return result


_DC_DATE_RE = re.compile(r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*\.? \d{1,2}, (\d{4})\b")
_COUNT_RE = re.compile(r"\s*\(\d+\)\s*$")  # "Starring Booster Gold! (29)"


def parse_dc(html: str, url: str = "") -> ImportResult | None:
    """DC Comics (dc.com) collection page, or None if this isn't one.

    Each section ("Starring Booster Gold! (29)", "Guest-Starring ...") is a heading
    over a grid of issue cards: span.thumb-issue__title "Mister Miracle (1988-) #7",
    then the creators and the release date ("Jun 20, 1989"), which gives the issue's year.
    """
    if "thumb-issue__title" not in html:
        return None
    soup = BeautifulSoup(html, "html.parser")
    for junk in soup(["script", "style", "noscript", "nav", "footer", "header", "aside"]):
        junk.decompose()
    root = soup.find("main") or soup.body or soup
    items: list[tuple] = []
    years: list[int] = []
    notes: list[ParsedLine] = []  # whole series, and issues the saved page didn't have
    section = {"name": "", "stated": None, "found": 0}

    def close_section():
        stated, found = section["stated"], section["found"]
        if stated and found and found < stated:
            notes.append(ParsedLine(
                f"{section['name']}: {stated - found} more issue(s) on the page", "skipped",
                f"not in the saved file ({found} of {stated}): DC loads them as you scroll, so scroll to "
                "the end of the section before saving the page"))

    for el in root.find_all(["h2", "h3", "a"]):
        if el.name != "a":
            if not el.find_parent(class_="thumb-issue"):
                close_section()
                text = " ".join(el.get_text(" ").split())
                m = re.search(r"\((\d+)\)\s*$", text)
                section.update(name=_COUNT_RE.sub("", text), stated=int(m.group(1)) if m else None, found=0)
                items.append(("heading", section["name"]))
            continue
        title = el.select_one(".thumb-issue__title")
        if not title:
            continue
        text = " ".join(title.get_text(" ").split())
        meta = [" ".join(m.get_text(" ").split()) for m in el.select(".thumb-issue__metadata")]
        card = el.find_parent(class_="thumb-issue")
        if (card and "thumb-issue--comicseries" in card.get("class", [])) or "/comics/series/" in el.get("href", ""):
            count = next((m for m in meta if m.lower().endswith("items")), "")
            notes.append(ParsedLine(text, "skipped", f"a whole series{f' ({count.lower()})' if count else ''}, "
                                                     "not single issues"))
            continue
        year = None
        for m in meta:
            if d := _DC_DATE_RE.search(m):
                year = int(d.group(1))
                years.append(year)
        section["found"] += 1
        items.append(("issue", text, year))
    close_section()
    if not any(item[0] == "issue" for item in items):
        return None
    h1 = soup.find("h1")
    title = " ".join(h1.get_text(" ").split()) if h1 else clean_page_title(
        soup.title.get_text(strip=True) if soup.title else "")
    title = re.sub(r"\s*[|_]\s*DC(?: Comics)?.*$", "", title).strip() or "Reading List"
    result = group_lines(items, default_title=title, title=title, source=url or "html", any_heading_splits=True)
    result.preamble = notes + result.preamble
    result.year_range = (min(years), max(years)) if years else None
    result.site = "DC.com"
    return result


_NEXT_PUSH_RE = re.compile(r"self\.__next_f\.push\((\[.*?\])\)\s*;?\s*</script>", re.S)
_ISSUES_KEY_RE = re.compile(r'"issues":\s*(?=\[\s*\{"id":\s*\d+,[^{}]*"order":)')
_MATERIAL_RE = re.compile(r"^(?:and\s+)?(?:material\s+from\s+)?", re.I)


def _next_payload(html: str) -> str:
    """The text a Next.js page streams to itself in self.__next_f.push([1, "..."]) scripts."""
    parts = []
    for chunk in _NEXT_PUSH_RE.findall(html):
        try:
            data = json.loads(chunk)
        except ValueError:
            continue
        if len(data) > 1 and isinstance(data[1], str):
            parts.append(data[1])
    return "".join(parts)


def _collected(contents: str) -> list[tuple[str, int, str]]:
    """"Fantastic Four (1998) #570-588; FF (2011) #1-5" -> [("Fantastic Four", 1998, "570"), ...].
    A piece with only numbers ("#605.1, #605-611", "#1-5, 7") belongs to the series before it."""
    out: list[tuple[str, int, str]] = []
    series = ""
    for part in re.split(r"[;,]", contents or ""):
        part = _MATERIAL_RE.sub("", part.strip())
        if part[:1].isdigit() or part.startswith("#"):
            part = f"{series} #{part.lstrip('#')}" if series else ""
        elif "#" in part:
            series = part.split("#", 1)[0].strip()
        line = classify(part)
        if line.kind == "issue" and line.year:
            out.extend((line.series, line.year, norm_issue(n)) for n in line.numbers)
    return out


def _with_start_year(text: str, contents: str, year: int | None) -> str:
    """"Fantastic Four #570" -> "Fantastic Four (1998) #570" when the collected edition it's
    in lists "Fantastic Four (1998) #570-588". Failing that, a series in the contents whose
    name starts with the issue's ("S.H.I.E.L.D. by Hickman & Weaver (2018) #5-6" for
    "S.H.I.E.L.D. Volume 2: #5") is used when it started the year the issue came out."""
    line = classify(text, "issue")
    if line.kind != "issue" or line.year or len(line.numbers) != 1:
        return text
    name, number = norm_name(line.series), norm_issue(line.numbers[0])
    pieces = [c for c in _collected(contents) if c[2] == number]
    exact = {c[1] for c in pieces if norm_name(c[0]) == name}
    if len(exact) == 1:
        name_part = text.rpartition("#")[0] if "#" in text else text  # a one-shot listed without "#1"
        return f"{name_part.strip()} ({exact.pop()}) #{line.numbers[0]}"
    longer = {(c[0], c[1]) for c in pieces if norm_name(c[0]).startswith(name + " ") and c[1] == year}
    if not exact and len(longer) == 1:
        series, start = longer.pop()
        return f"{series} ({start}) #{line.numbers[0]}"
    return text


_TITLE_YEARS_RE = re.compile(r"\s*\((\d{4})\s*-\s*(\d{4}|present)\)\s*$", re.I)


def parse_readingorders(html: str, url: str = "") -> ImportResult | None:
    """Reading Orders (readingorders.com) page, or None if this isn't one."""
    payload = _next_payload(html)
    m = _ISSUES_KEY_RE.search(payload)
    if not m:
        return None
    try:
        entries, _ = json.JSONDecoder().raw_decode(payload, m.end())
    except ValueError:
        return None
    items: list[tuple] = []
    years: list[int] = []
    for entry in sorted(entries, key=lambda e: e.get("order") or 0):
        issue = entry.get("issues") or {}
        text = " ".join((issue.get("title") or "").split())
        if not text:
            continue
        year = None
        if dm := re.match(r"(\d{4})-", issue.get("date") or ""):
            year = int(dm.group(1))  # the release (store) date
            years.append(year)
        text = _with_start_year(text, (issue.get("collection") or {}).get("contents", ""), year)
        items.append(("issue", text, year))
    if not items:
        return None
    title = clean_page_title(_page_title(html))
    year_range = (min(years), max(years)) if years else None
    if tm := _TITLE_YEARS_RE.search(title):  # "Hickman's Secret Warriors/Fantastic Four (2009-2012)"
        end = date.today().year if tm.group(2).lower() == "present" else int(tm.group(2))
        year_range = (int(tm.group(1)), end)
        title = title[: tm.start()].strip() or title
    result = group_lines(items, default_title=title, title=title, source=url or "html")
    result.year_range = year_range
    result.site = "RO"
    return result


RO_HOME = "https://www.readingorders.com/"


def is_readingorders(url: str) -> bool:
    host = urlsplit(url or "").netloc.lower()
    return host == "readingorders.com" or host.endswith(".readingorders.com")


def _array_after(payload: str, key: str, first_key: str) -> list | None:
    """The JSON array that follows "key": in the payload, when its items start with first_key."""
    for m in re.finditer(rf'"{key}":\s*(?=\[\s*\{{"{first_key}":)', payload):
        try:
            value, _ = json.JSONDecoder().raw_decode(payload, m.end())
        except ValueError:
            continue
        if isinstance(value, list):
            return value
    return None


def parse_readingorders_timeline(html: str, url: str = "") -> ImportResult | None:
    """A Reading Orders timeline page (readingorders.com/timeline/...), or None if this isn't one.

    One list per reading order, in the timeline's order, each holding only an "event"
    line: a link to that reading order's page (with ?timeline=, as the site links it)
    and how many issues the site says it has. Following the links fills the lists."""
    payload = _next_payload(html)
    tm = re.search(r'"timeline":\s*\{"id":\s*(\d+),', payload)
    events = _array_after(payload, "events", "id")
    if not tm or not events or not all(isinstance(e, dict) and e.get("slug") for e in events):
        return None
    timeline_id = tm.group(1)
    nm = re.search(r'"name":\s*"((?:[^"\\]|\\.)*)"', payload[tm.end():tm.end() + 500])
    title = json.loads(f'"{nm.group(1)}"') if nm else clean_page_title(_page_title(html))
    base = url or RO_HOME
    lists = []
    for n, e in enumerate(sorted(events, key=lambda e: e.get("event_order") or 0), 1):
        name = " ".join((e.get("title") or e["slug"]).split())
        counts = e.get("issue_counts") or {}
        total = sum(v for v in counts.values() if isinstance(v, int))
        link = urljoin(base, f"/reading-orders/{e['slug']}?timeline={timeline_id}")
        tip = f"{total} issue{'s' if total != 1 else ''}" if total else ""
        lists.append(ParsedList(title=name, part=str(n),
                                lines=[ParsedLine(name, "event", reason=tip, link=link)]))
    return ImportResult(title=title, lists=lists, source=url or "html", site="RO")


_TABLE_YEAR_COLUMNS = ("year", "date", "released")
_TABLE_ISSUE_COLUMNS = ("issue", "buy", "title")  # some of its tables head the issues "BUY"


def _table_year(text: str) -> int | None:
    """The year in "1999", "2018-06-20", "Sept. 1967" or "8/27/2014".

    "5/17/1905" is a year too: a spreadsheet took the bare number 1964 for a date, and
    1964 days into its calendar is May 17, 1905."""
    if m := re.fullmatch(r"(\d{1,2})/(\d{1,2})/(19\d\d|20\d\d)", text):
        month, day, year = map(int, m.groups())
        if year == 1905:
            try:
                return (date(year, month, day) - date(1899, 12, 30)) // timedelta(days=1)
            except ValueError:
                return None
        return year
    m = re.search(r"\b(19\d\d|20\d\d)\b", text)
    return int(m.group(1)) if m else None


def parse_comicsbackissues(html: str, url: str = "") -> ImportResult | None:
    """Comics Back Issues page, or None if it has no table of issues."""
    soup = BeautifulSoup(html, "html.parser")
    items: list[tuple] = []
    years: list[int] = []
    for table in soup.select("table.tablepress"):
        rows = table.find_all("tr")
        head = [" ".join(c.get_text(" ").split()).lower() for c in rows[0].find_all(["th", "td"])] if rows else []
        issue_col = next((head.index(c) for c in _TABLE_ISSUE_COLUMNS if c in head), None)
        number_col = head.index("#") if "#" in head else None  # Batman: the number has its own column
        year_col = next((head.index(c) for c in _TABLE_YEAR_COLUMNS if c in head), None)
        if number_col is not None and "title" in head:
            issue_col = head.index("title")
        if issue_col is None:
            continue
        for row in rows[1:]:
            cells = row.find_all("td")
            if len(cells) <= max(issue_col, number_col or 0, year_col or 0):
                continue
            cell = cells[issue_col]
            for button in cell.find_all("span"):  # "BUY", "ES1": links to shops and collections
                button.extract()
            text = " ".join(cell.get_text(" ").split())
            if number_col is not None and (number := " ".join(cells[number_col].get_text(" ").split())):
                text = f"{text} #{number.lstrip('#')}"
            if not text:
                continue
            year = _table_year(" ".join(cells[year_col].get_text(" ").split())) if year_col is not None else None
            if year:
                years.append(year)
            items.append(("issue", text, year))
    if not items:
        return None
    h1 = soup.select_one("h1.entry-title")
    title = clean_page_title(" ".join(h1.get_text(" ").split()) if h1 else _page_title(html))
    result = group_lines(items, default_title=title, title=title, source=url or "html")
    result.year_range = (min(years), max(years)) if years else None
    result.site = "CBI"
    return result


def _page_title(html: str) -> str:
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    return BeautifulSoup(m.group(1), "html.parser").get_text(strip=True) if m else ""


def parse_html(html: str, url: str = "") -> ImportResult:
    if "self.__next_f" in html:  # a Next.js page; only Reading Orders' carries its issue data
        if ro := parse_readingorders(html, url) or parse_readingorders_timeline(html, url):
            return ro
    if "thumb-issue__title" in html:
        if dc := parse_dc(html, url):
            return dc
    if "leagueofcomicgeeks" in url or 'data-sorting="' in html:
        if locg := parse_locg(html, url):
            return locg
    if "comicbookreadingorders" in url or 'class="issue-title' in html:
        if cbro := parse_cbro(html, url):
            return cbro
    if "infinite-scroll-component" in html:
        if redwing := parse_redwing(html, url):
            return redwing
    if "comicsbackissues.com" in (url or html) and "tablepress" in html:
        if cbi := parse_comicsbackissues(html, url):
            return cbi
    raw_title, items = html_to_items(html)
    title = clean_page_title(raw_title)
    return group_lines(items, default_title=title, title=title, source=url or "html", any_heading_splits=True)
