"""Pasted text: one issue line per line, optional "Part 3.1: Title" headings.

A collected edition's contents work too, as a publisher or shop lists them:

    Spider-Man: The Complete Clone Saga Epic Book 1
    Collects Spider-Man: The Lost Years #0-3, Web Of Spider-Man #117-119, ...

The "Collects" line becomes one issue line per series, and the line above it (the
book's name) becomes the list's name, so several books pasted together make
several lists.

When you haven't named the list, a first line without an issue number names it:
"One World Under Doom Reading Order Checklist" -> "One World Under Doom".
"""

from __future__ import annotations

from ..models import ImportResult
from ..normalize import clean_text
from .lines import _COLLECTS_RE, MAX_TITLE_WORDS, PART_RE, group_lines

DEFAULT_TITLE = "Reading List"


def _expand_collects(lines: list[str]) -> tuple[list[tuple[str, str]], bool]:
    """(hint, text) items, with "Collects ..." lines turned into issue lines.

    A "Collects" line right under an issue line (a TPB in a reading order, followed by
    what it holds) is left alone, as before: that issue is already the row to match.
    """
    from ..replace import collected_issue_lines  # replace imports this module

    items: list[tuple[str, str]] = []
    expanded = False
    last = -1  # index in items of the last non-blank line
    for line in lines:
        t = clean_text(line).strip()
        if t and _COLLECTS_RE.match(t) and not (last >= 0 and items[last][0] == "issue-line"):
            found = collected_issue_lines(t)
            if found:
                if last >= 0 and "#" not in items[last][1]:
                    items[last] = ("heading", items[last][1])  # the book's name
                items += [("text", f) for f in found]
                expanded = True
                last = len(items) - 1
                continue
        items.append(("issue-line" if "#" in t and not _COLLECTS_RE.match(t) else "text", line))
        if t:
            last = len(items) - 1
    return [("text" if h == "issue-line" else h, s) for h, s in items], expanded


def _title_line(items: list[tuple[str, str]]) -> bool:
    """Mark the first line as the list's name if it looks like one. True if it did."""
    for i, (hint, line) in enumerate(items):
        t = clean_text(line).strip()
        if not t:
            continue
        if hint == "heading":
            return True  # a book name above "Collects"
        if "#" in t or PART_RE.match(t) or _COLLECTS_RE.match(t) or len(t.split()) > MAX_TITLE_WORDS:
            return False
        items[i] = ("heading", line)
        return True
    return False


def parse_text(text: str, title: str = DEFAULT_TITLE) -> ImportResult:
    items, headings = _expand_collects(text.splitlines())
    if not title or title == DEFAULT_TITLE:
        headings = _title_line(items) or headings
    # Plain text lines are never marked "heading"; only book names (above "Collects")
    # and the first line naming the list are, so only they start lists.
    res = group_lines(items, default_title=title or DEFAULT_TITLE, title=title or DEFAULT_TITLE, source="text",
                      any_heading_splits=headings)
    if res.lists and res.title == DEFAULT_TITLE:
        res.title = res.lists[0].title
    return res
