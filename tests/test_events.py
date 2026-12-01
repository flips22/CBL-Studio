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
