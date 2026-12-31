"""Comic Book Reading Orders event cards, and adding the linked events' issues in their place."""

from cblstudio.core.parsers import parse_html
from cblstudio.core.parsers.events import event_lines, expand_events
from cblstudio.core.savedlists import SavedLists


def _issue(title, year):
    return (f'<li class="issue"><label class="check"><input type="checkbox"><span class="sr">Mark {title} as read'
            f'</span></label><div class="issue-main"><span class="issue-title">{title}</span> '
            f'<span class="year">({year})</span></div></li>')


def _card(name, href, count):
    return (f'<li class="evrow"><div class="evcard"><label class="check"><input type="checkbox">'
            f'<span class="sr">Mark {name} as read</span></label><div class="ev-main"><span class="lab">Event</span>'
            f'<p class="ev-line">Read <a href="{href}">{name}</a> here.</p><span class="tip">{count} issues</span>'
            f'</div></div></li>')


def _page(title, rows, heading="Reading Order"):
    return (f"<html><head><title>{title} Reading Order</title></head><body><main><h2>{heading}</h2>"
            f'<ol class="issues">{"".join(rows)}</ol></main></body></html>')


THANOS = _page("Thanos", [_issue("Iron Man #55", 1973),
                          _card("Infinity Gauntlet", "/marvel/events/infinity-gauntlet-reading-order/", 3),
                          _issue("Thanos #1", 2003),
                          _card("Elsewhere", "https://example.com/not-cbro/", 9)])
GAUNTLET = (
    "<html><head><title>Infinity Gauntlet Reading Order</title></head><body><main>"
    '<h2>Prelude reading</h2><ol class="issues">' + _issue("Silver Surfer Vol. 3 #34", 1990) + "</ol>"
    '<h2>Reading Order</h2><ol class="issues">' + _issue("Infinity Gauntlet #1", 1991)
    + _issue("Silver Surfer Vol. 3 #50", 1991) + _card("Nested", "/marvel/events/nested/", 2) + "</ol>"
    "</main></body></html>")


def test_event_cards_are_read_in_place():
    res = parse_html(THANOS, url="https://comicbookreadingorders.com/marvel/characters/thanos-reading-order/")
    lines = res.lists[0].lines
    assert [l.kind for l in lines if l.kind != "heading"] == ["issue", "event", "issue", "event"]
    card = next(l for l in lines if l.kind == "event")
    assert card.text == "Infinity Gauntlet" and card.reason == "3 issues"
    assert card.link == "https://comicbookreadingorders.com/marvel/events/infinity-gauntlet-reading-order/"
    assert [l.text for l in event_lines(res)] == ["Infinity Gauntlet"]  # only links to the same site
    assert res.lists[0].issue_count == 2


def test_expand_events_puts_their_issues_where_the_card_is():
    res = parse_html(THANOS, url="https://comicbookreadingorders.com/marvel/characters/thanos-reading-order/")
    fetched = []

    def fake_fetch(url):
        fetched.append(url)
        return GAUNTLET

    events, added, problems = expand_events(res, fake_fetch)
    assert [l.series_mark for l in res.lists[0].lines if l.series == "Silver Surfer"] == ["Vol. 3"]
    assert (events, added, problems) == (1, 2, [])
    assert fetched == ["https://comicbookreadingorders.com/marvel/events/infinity-gauntlet-reading-order/"]
    issues = [(l.text, l.issue_year, l.note) for l in res.lists[0].lines if l.kind == "issue"]
    assert issues == [("Iron Man #55", 1973, ""), ("Infinity Gauntlet #1", 1991, "from Infinity Gauntlet"),
                      ("Silver Surfer Vol. 3 #50", 1991, "from Infinity Gauntlet"), ("Thanos #1", 2003, "")]
    # The prelude (extra reading) and the event page's own event cards aren't followed.
    assert res.year_range == (1973, 2003)
    assert [l.kind for l in res.lists[0].lines if l.kind.startswith("event")] == ["event-added", "event"]
    assert event_lines(res) == []

    res2 = parse_html(THANOS, url="https://comicbookreadingorders.com/x/")
    events, added, problems = expand_events(res2, lambda url: (_ for _ in ()).throw(OSError("offline")))
    assert events == 0 and problems == ["Infinity Gauntlet: offline"]


def test_saved_source_remembers_included_events(tmp_path):
    with SavedLists(tmp_path / "learned.db") as saved:
        sid = saved.save_source("url", "https://comicbookreadingorders.com/x/", "<html/>", "Thanos",
                                options={"events": True})
        assert saved.source(sid).options == {"events": True}
        saved.save_source("url", "https://comicbookreadingorders.com/x/", "<html/>", "Thanos")
        assert saved.source(sid).options == {}


def test_events_are_added_once_even_if_asked_twice():
    res = parse_html(THANOS, url="https://comicbookreadingorders.com/marvel/characters/thanos-reading-order/")
    second = {}

    def fetch_and_ask_again(url):
        # A second click while the first is still reading the event pages.
        second["result"] = expand_events(res, lambda u: GAUNTLET)
        return GAUNTLET

    assert expand_events(res, fetch_and_ask_again) == (1, 2, [])
    assert second["result"] == (0, 0, [])  # nothing left for it: the card was already being added
    assert expand_events(res, lambda u: GAUNTLET) == (0, 0, [])  # and nothing when asked again later
    froms = [l.text for l in res.lists[0].lines if l.note == "from Infinity Gauntlet"]
    assert froms == ["Infinity Gauntlet #1", "Silver Surfer Vol. 3 #50"]


def _next_page(title: str, data: dict) -> str:
    """A Reading Orders (Next.js) page: its data streamed in self.__next_f.push scripts."""
    import json

    payload = f'5:["$","div",null,{json.dumps(data)}]\n'
    return (f"<html><head><title>{title} | Reading Orders</title></head><body>"
            f"<script>self.__next_f.push({json.dumps([1, payload])})</script></body></html>")


def _ro_event(order, title, slug, essential, optional=0):
    return {"id": 200 + order, "title": title, "slug": slug, "event_order": order,
            "issue_counts": {"essential": essential, "recommended": 0, "optional": optional}}


def _ro_reading_order(title, issues):
    return _next_page(f"{title} Reading Order", {"issues": [
        {"id": i, "event_id": 1, "order": i, "issues": {"title": t, "date": d, "collection": None},
         "type": {"name": "essential"}} for i, (t, d) in enumerate(issues, 1)]})


TIMELINE = _next_page("Batman Essentials Timeline", {
    "events": [_ro_event(2, "Batman: The Man Who Laughs", "batman-the-man-who-laughs", 1),
               _ro_event(1, "Batman: Year One", "batman-year-one", 4)],
    "timeline": {"id": 18, "name": "Batman Essentials", "slug": "batman-essentials"}})
PAGES = {
    "https://www.readingorders.com/reading-orders/batman-year-one?timeline=18": _ro_reading_order(
        "Batman: Year One (1987)", [("Batman #404", "1987-02-01"), ("Batman #405", "1987-03-01"),
                                    ("Batman #406", "1987-04-01"), ("Batman #407", "1987-05-01")]),
    "https://www.readingorders.com/reading-orders/batman-the-man-who-laughs?timeline=18": _ro_reading_order(
        "Batman: The Man Who Laughs (2005)", [("Batman: The Man Who Laughs #1", "2005-02-09")]),
}


def test_timeline_is_one_list_per_reading_order():
    from cblstudio.core.parsers.events import is_timeline

    res = parse_html(TIMELINE, url="https://www.readingorders.com/timeline/batman-essentials")
    assert res.title == "Batman Essentials" and res.site == "RO" and res.year_range is None
    assert [(pl.part, pl.title) for pl in res.lists] == [("1", "Batman: Year One"),
                                                          ("2", "Batman: The Man Who Laughs")]
    assert [(l.kind, l.reason, l.link) for l in event_lines(res)] == [
        ("event", "4 issues", "https://www.readingorders.com/reading-orders/batman-year-one?timeline=18"),
        ("event", "1 issue", "https://www.readingorders.com/reading-orders/batman-the-man-who-laughs?timeline=18")]
    assert is_timeline(res)


def test_following_a_timeline_fills_each_list():
    from cblstudio.core.parsers.events import is_timeline

    res = parse_html(TIMELINE, url="https://www.readingorders.com/timeline/batman-essentials")
    fetched = []

    def fetch(url):
        fetched.append(url)
        return PAGES[url]

    events, added, problems = expand_events(res, fetch)
    assert (events, added, problems) == (2, 5, [])
    assert fetched == list(PAGES)  # in timeline order
    assert [[l.text for l in pl.lines if l.kind == "issue"] for pl in res.lists] == [
        ["Batman #404", "Batman #405", "Batman #406", "Batman #407"], ["Batman: The Man Who Laughs #1"]]
    assert [l.issue_year for l in res.lists[0].lines if l.kind == "issue"] == [1987] * 4
    assert res.year_range is None  # each list is named by its own years, not 1987-2005
    assert not is_timeline(res) and not event_lines(res)
