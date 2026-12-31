"""Classify single lines and group them into lists.

An issue line looks like "Series Name (1963) #1 - #5, 7". The text before the
first "#" is the series (with an optional start year in brackets and an optional
"Vol. 2"), and everything after it is the issue list.
"""

from __future__ import annotations

import re

from ..models import ImportResult, ParsedLine, ParsedList
from ..normalize import clean_text, expand_issue_spec, strip_series_mark, strip_volume, title_case

PART_RE = re.compile(r"^part\s+(\d+(?:\.\d+)*)\s*[:.\-]\s*(.+)$", re.I)
_BULLET_RE = re.compile(r"^(?:[-*•·▪►]+|\d+[.)])\s+")
# "(1963)", "(2020-2022)", "(2016-Present)", and How to Love Comics' "(2024 series)"
_YEAR_RE = re.compile(r"\((\d{4})(?:\s*-\s*(?:\d{4}|present)?|\s+(?:series|ongoing|run))?\)", re.I)
# "Avengers #25 Cover" (Marvel Guides) and "Venom #251 cover by Carlos Gomez." (How to Love Comics)
_CAPTION_RE = re.compile(r"\b(?:variant\s+)?cover\)?\s*$|\bcover(?:\s+art)?\s+by\b", re.I)
_COLLECTS_RE = re.compile(r"^(?:collects|collecting|reprints)\b", re.I)
MAX_TITLE_WORDS = 10  # longer "titles" are sentences that happen to contain a "#"
_STORY_RE = re.compile(r"\s*\[[A-Z]\]\s*$")  # "[A]", "[B]": one story within an issue (Redwing, CMRO)

# Headings for sections that aren't the reading order itself. Their lists are
# still parsed and shown, but left out of matching and export until you tick them.
OPTIONAL_RE = re.compile(
    r"^(?:background|before\b|catch[- ]?up|prelude reading|after\b|further reading|what to read|"
    r"where to go|recommended|related reading|collected editions?|collections?\b|trade paperbacks?|"
    r"tpbs?\b|omnibus|bonus|extras?\b|buy\b)", re.I)
_GENERIC_SUFFIX_RE = re.compile(
    r"\s*(?:event\s+)?(?:full\s+|complete\s+)?reading order(?:\s*(?:&|and)?\s*checklist)?(?:\s+guide)?\s*$", re.I)


# Marvel Guides' buttons beside each issue, picked up when its list is copied and pasted.
_READ_BUTTON_RE = re.compile(r"^(?:mark\s.+\sas\s+(?:un)?read|(?:un)?read|mark\s+as\s+(?:un)?read)\s*$", re.I)


def list_title(heading: str, page_title: str) -> str:
    """"Death Spiral reading order" -> "Death Spiral"; "Reading Order & Checklist" -> the page title."""
    name = _GENERIC_SUFFIX_RE.sub("", heading).strip(" :-")
    if not name or name.lower() in {"the", "checklist"}:
        return page_title
    return title_case(name)


def classify(raw: str, hint: str = "text") -> ParsedLine:
    """Read one line. `hint` is "heading", "caption" or "text" (from HTML tags)."""
    t = clean_text(raw)
    t = _BULLET_RE.sub("", t).strip()
    if not t:
        return ParsedLine(raw, "skipped", "blank")

    if _READ_BUTTON_RE.match(t):  # a site's "Mark X #1 as read" button, copied with the list
        return ParsedLine(raw, "skipped", "read button")
    m = PART_RE.match(t)
    if m and "#" not in t:
        return ParsedLine(raw, "heading", series=f"{m.group(1)}|{m.group(2).strip()}")
    if hint == "caption" or _CAPTION_RE.search(t):
        return ParsedLine(raw, "skipped", "image caption")
    if hint == "heading" and "#" not in t:
        return ParsedLine(raw, "heading", series=f"|{t}")
    if hint == "prose":
        return ParsedLine(raw, "skipped", "description")
    if "#" not in t:
        if hint == "issue":
            # The page marks this as an issue but gives no number: a one-shot or graphic
            # novel ("Avengers: Rage of Ultron (2015)"). ComicVine numbers those #1.
            t = _STORY_RE.sub("", t).strip() + " #1"
        else:
            return ParsedLine(raw, "skipped", "no issue number")
    if _COLLECTS_RE.match(t):
        return ParsedLine(raw, "skipped", "collected edition contents")

    title, spec = t.split("#", 1)
    title = title.strip().rstrip(",:-").strip()
    if not title:
        return ParsedLine(raw, "skipped", "no series name")
    if len(title.split()) > MAX_TITLE_WORDS and hint != "issue":  # the page marked it as an issue: trust it
        return ParsedLine(raw, "skipped", "looks like a sentence")

    year = None
    years = list(_YEAR_RE.finditer(title))
    if years:
        last = years[-1]
        year = int(last.group(1))
        title = (title[: last.start()] + title[last.end():]).strip()
    title, vol = strip_volume(title)
    title, series_mark = strip_series_mark(title)
    if vol and vol > 1 and not series_mark:  # a first volume is usually written without its number
        series_mark = f"Vol. {vol}"

    numbers = expand_issue_spec(spec)
    if not numbers:
        return ParsedLine(raw, "skipped", "could not read issue numbers")
    return ParsedLine(raw, "issue", series=title, year=year, numbers=numbers, series_mark=series_mark)


def group_lines(items: list[tuple], default_title: str, title: str = "",
                source: str = "", any_heading_splits: bool = False) -> ImportResult:
    """Split classified lines into lists at headings.

    "Part 3.1: Title" headings always start a new list. With `any_heading_splits`
    (used for HTML), every heading tag does. Sections with no issues are dropped
    and their lines are reported as skipped.
    """
    lists: list[ParsedList] = []
    preamble: list[ParsedLine] = []
    current: ParsedList | None = None

    for item in items:
        hint, text = item[0], item[1]
        if not text or not text.strip():
            continue
        if hint == "event":  # (kind, title, (link, what the card says)): another reading order
            link, tip = item[2]
            line = ParsedLine(text, "event", reason=tip, link=link)
        else:
            line = classify(text, hint)
        if len(item) > 2 and line.kind == "issue":
            line.issue_year = item[2]  # (kind, text, issue_year) from sites that state each issue's year
        if line.kind == "heading":
            part, _, name = line.series.partition("|")
            if part or any_heading_splits:
                optional = not part and bool(OPTIONAL_RE.match(clean_text(name)))
                current = ParsedList(title=list_title(name, title or default_title), part=part, lines=[line],
                                     optional=optional)
                lists.append(current)
                continue
            line = ParsedLine(text, "skipped", "heading")
        if current is None:
            if line.kind == "issue":
                current = ParsedList(title=default_title)
                lists.append(current)
            else:
                preamble.append(line)
                continue
        current.lines.append(line)

    kept = []
    for pl in lists:
        if pl.issue_count:
            kept.append(pl)
        else:
            preamble.extend(ParsedLine(l.text, "skipped", l.reason or "section without issues") for l in pl.lines)
    return ImportResult(title=title or default_title, lists=kept, preamble=preamble, source=source)


CROSSED_OUT = "crossed out by hand"


def suggested_issue_text(text: str) -> str:
    """What to offer when you bring back a skipped line: its text, with "#1" added when
    it has no issue number (a one-shot such as "G.O.D.S.: One World Under Doom")."""
    t = _BULLET_RE.sub("", clean_text(text)).strip()
    return t if "#" in t else f"{t} #1"


def bring_back(text: str) -> ParsedLine:
    """Read a line you brought back (and maybe edited) as an issue line. If it still
    can't be read, the result is "skipped" with the reason."""
    line = classify(text, "issue")
    line.text = text
    return line


def cross_out(line: ParsedLine) -> ParsedLine:
    return ParsedLine(line.text, "skipped", CROSSED_OUT)


def merge_lists(result: ImportResult, indices: list[int], title: str) -> int:
    """Put the lists at `indices` together, in page order, as one list called `title`
    (where the first of them was). Returns the merged list's position."""
    picked = sorted(set(indices))
    if len(picked) < 2:
        raise ValueError("Pick at least two lists to merge")
    parts = [result.lists[i] for i in picked]
    merged = ParsedList(title=title.strip() or parts[0].title,
                        lines=[line for pl in parts for line in pl.lines])
    at = picked[0]
    for i in reversed(picked):
        del result.lists[i]
    result.lists.insert(at, merged)
    return at


def apply_merges(result: ImportResult, merges: list[dict]) -> int:
    """Merge lists again as you merged them before ({"title": ..., "lists": [[part, title], ...]}),
    e.g. when a saved list is opened again. Returns how many merges still fit."""
    done = 0
    for m in merges or []:
        wanted = [tuple(x) for x in m.get("lists", [])]
        found = [i for i, pl in enumerate(result.lists) if (pl.part, pl.title) in wanted]
        if len(found) >= 2:
            merge_lists(result, found, m.get("title", ""))
            done += 1
    return done
