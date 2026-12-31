"""Comic Book Reading Orders pages link to events instead of listing their issues
("Read Infinity Gauntlet here. 51 issues"), and Reading Orders timelines are nothing but
links to reading orders. Following those links puts each one's issues where its link
was, the way the site means it to be read.

Only links to those two sites are followed, one level deep: an event page's own event
cards are left as they are, so nothing loops.
"""

from __future__ import annotations

from collections.abc import Callable

from ..models import ImportResult, ParsedLine
from .html import is_cbro, is_readingorders, parse_html


def event_lines(result: ImportResult) -> list[ParsedLine]:
    """The event cards still waiting to be followed."""
    return [l for pl in result.lists for l in pl.lines
            if l.kind == "event" and (is_cbro(l.link) or is_readingorders(l.link))]


def is_timeline(result: ImportResult) -> bool:
    """Every list is only a link to follow (a Reading Orders timeline): nothing to read
    until they're followed."""
    return bool(result.lists) and all(pl.issue_count == 0 for pl in result.lists) and bool(event_lines(result))


def expand_events(result: ImportResult, fetch: Callable[[str], str],
                  progress: Callable[[str], None] = lambda _: None) -> tuple[int, int, list[str]]:
    """Fetch each linked event page and put its issues in place of the card.

    The card stays (as "included", to show where they came from). Sections the event page
    marks as extra reading (prelude, aftermath) are left out, as when you read that page.
    The year range is
    widened to the events' issue years only when the page had one (a timeline doesn't:
    its lists span decades, so each is named by its own years).
    Returns (events added, issues added, problems)."""
    had_range = result.year_range is not None
    events, added, problems = 0, 0, []
    todo = event_lines(result)
    for card in todo:
        card.kind = "event-adding"  # claimed: a second run at the same time leaves these alone
    pages: dict[str, ImportResult] = {}
    for n, card in enumerate(todo, 1):
        progress(f"Reading {'reading order' if is_readingorders(card.link) else 'event'} {n} of {len(todo)}: {card.text}")
        try:
            if card.link not in pages:
                pages[card.link] = parse_html(fetch(card.link), url=card.link)
            page = pages[card.link]
        except Exception as e:  # one event that can't be read doesn't stop the rest
            card.kind = "event"  # still there to try again
            problems.append(f"{card.text}: {e}")
            continue
        lines = []
        for pl in page.lists:
            if pl.optional:
                continue
            for line in pl.lines:
                if line.kind == "issue":
                    lines.append(ParsedLine(line.text, "issue", series=line.series, year=line.year,
                                            numbers=list(line.numbers), issue_year=line.issue_year,
                                            series_mark=line.series_mark,
                                            note=f"from {card.text}"))
        for pl in result.lists:
            if card in pl.lines:
                at = pl.lines.index(card)
                pl.lines[at + 1:at + 1] = lines
                break
        card.kind = "event-added"
        card.reason = f"{sum(len(l.numbers) for l in lines)} issues added from its page"
        events += 1
        added += sum(len(l.numbers) for l in lines)
    years = [l.issue_year for pl in result.lists for l in pl.lines if l.kind == "issue" and l.issue_year]
    if years and had_range:
        result.year_range = (min(years), max(years))
    return events, added, problems
