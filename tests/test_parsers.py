from cblstudio.core.parsers import parse_html, parse_text
from cblstudio.core.parsers.lines import classify

from .conftest import MARVEL_GUIDES_TEXT


def test_marvel_guides_text_splits_into_five_lists():
    result = parse_text(MARVEL_GUIDES_TEXT)
    assert [pl.part for pl in result.lists] == ["3.1", "3.2", "3.3", "3.4", "3.5"]
    assert [pl.issue_count for pl in result.lists] == [23, 19, 22, 16, 27]
    assert result.lists[0].title == "Welcome to United Latveria"


def test_cover_captions_are_not_issues():
    result = parse_text(MARVEL_GUIDES_TEXT)
    issue_lines = [l.text for pl in result.lists for l in pl.lines if l.kind == "issue"]
    assert not any(t.endswith("Cover") for t in issue_lines)
    skipped = [(l.text, l.reason) for pl in result.lists for l in pl.lines if l.kind == "skipped"]
    assert ("X-Manhunt Omega #1 Cover", "image caption") in skipped


def test_classify_issue_line_with_year_and_volume():
    line = classify("Amazing Spider-Man (1963) #1-#12")
    assert (line.kind, line.series, line.year, len(line.numbers)) == ("issue", "Amazing Spider-Man", 1963, 12)
    line = classify("• Spider-Man Unlimited Vol 1 #7")
    assert (line.series, line.numbers) == ("Spider-Man Unlimited", ["7"])


def test_text_without_headings_is_one_list():
    result = parse_text("Web of Spider-Man #1, 6-10\nThe Amazing Spider-Man (1963) #1", title="Mine")
    assert len(result.lists) == 1
    assert result.lists[0].title == "Mine"
    assert result.lists[0].issue_count == 7


SQUARESPACE_HTML = """
<html><head><title>One World Under Doom Reading Order — Marvel Guides</title></head>
<body><header><nav>Menu</nav></header><main>
<h2>Enjoy Marvel Guides? Join our Patreon!</h2>
<figure><img alt=""><figcaption><p>Marvel Ash &amp; Doom Reading Order</p></figcaption></figure>
<p>Part 3: One World Under Doom</p>
<figure><img alt=""><figcaption><p>One World Under Doom #1 Cover</p></figcaption></figure>
<p>One World Under Doom #1 Cover</p>
<h3>Part 3.1: Welcome to United Latveria</h3>
<p>Summary paragraph.</p>
<p>Reading Order:</p>
<ul><li><p>One World Under Doom #1</p></li><li><p>Weapon X-Men #1 &ndash; #3</p></li></ul>
<figure><img alt=""><figcaption><p>X-Manhunt Omega #1 Cover</p></figcaption></figure>
<h3>Part 3.2: X-Manhunt</h3>
<p>Reading Order:</p>
<ul><li><p>NYX #9 &ndash; #10</p></li><li><p>Storm #6</p></li></ul>
</main><footer>Footer #1</footer></body></html>
"""


def test_html_squarespace_layout():
    result = parse_html(SQUARESPACE_HTML, url="https://marvelguides.com/one-world-under-doom-reading-order")
    assert result.title == "One World Under Doom"  # " Reading Order" and the site name are dropped
    assert [(pl.part, pl.title, pl.issue_count) for pl in result.lists] == [
        ("3.1", "Welcome to United Latveria", 4),
        ("3.2", "X-Manhunt", 3),
    ]
    reasons = {l.reason for l in result.preamble}
    assert "image caption" in reasons


# ---------- How to Love Comics: bold issue titles with credits run on ----------

HTLC_HTML = """
<html><head><title>Spider-Man/Venom: Death Spiral Reading Order Checklist</title></head><body><article>
<h1>Spider-Man/Venom: Death Spiral Reading Order Checklist</h1>
<p>Marvel Comics is building up to Amazing Spider-Man #1000. That's an incredible milestone.</p>
<figure><img alt=""><figcaption>Venom #251 cover by Carlos Gomez.</figcaption></figure>
<h2>Background reading</h2>
<p><strong>Venom #251-254</strong>Written by Al Ewing. Art by Paco Medina and Carlos Gomez.</p>
<p>Check out Venom #251-254 if you want to know what happening with Venom.</p>
<h2>Death Spiral reading order</h2>
<p><strong>Amazing Spider-Man/Venom: Death Spiral #1</strong> (Part 1)Written by Joe Kelly, Al Ewing, and Charles Soule. Art by Jesus Saiz.</p>
<p><strong>Amazing Spider-Man (2024 series) #23</strong> (Part 2)Written by Joe Kelly. Art by Ed McGuiness.</p>
<p><strong>Venom #255</strong> (Part 3)Written by Al Ewing. Art by Carlos Gomez.</p>
<h2>After Death Spiral</h2>
<p><strong>Venom #258-259</strong>Written by Al Ewing.</p>
<h2>Collected edition</h2>
<p>Collects: Amazing Spider-Man/Venom: Death Spiral #1, Amazing Spider-Man (2025 series) #23-27, Venom #255-257</p>
</article></body></html>
"""


def test_htlc_reads_bold_titles_only():
    result = parse_html(HTLC_HTML, url="https://www.howtolovecomics.com/2026/02/11/x/")
    assert result.title == "Spider-Man/Venom: Death Spiral"
    main = next(pl for pl in result.lists if pl.title == "Death Spiral")
    lines = [(l.series, l.year, l.numbers) for l in main.lines if l.kind == "issue"]
    assert lines == [
        ("Amazing Spider-Man/Venom: Death Spiral", None, ["1"]),  # not "al", "charles" from the credits
        ("Amazing Spider-Man", 2024, ["23"]),                     # "(2024 series)" is the year
        ("Venom", None, ["255"]),
    ]


def test_htlc_extra_sections_are_optional():
    result = parse_html(HTLC_HTML, url="https://www.howtolovecomics.com/x/")
    flags = {pl.title: pl.optional for pl in result.lists}
    assert flags == {"Background reading": True, "Death Spiral": False, "After Death Spiral": True}
    # The "Collects: ..." prose and the cover caption are not issues anywhere.
    reasons = {l.reason for l in result.preamble} | {l.reason for pl in result.lists for l in pl.lines}
    assert "image caption" in reasons and "description" in reasons


# ---------- League of Comic Geeks event pages ----------

LOCG_HTML = """
<html><head><title>March to Hulk War (Marvel Comics) Event Reading Order &amp; Checklist</title></head>
<body><main>
<div class="header">Marvel Comics &nbsp;&nbsp;·&nbsp;&nbsp; 2026 - 2027 &nbsp;&nbsp;·&nbsp;&nbsp; 4 Issues</div>
<p>Before HULK WAR erupts next year, the saga will tear across the Marvel Universe in INFERNAL HULK VS. WOLVERINE #1 and more.</p>
<ul>
 <li data-sorting="Infernal Hulk vs. Wolverine #1"><a>Infernal Hulk vs. Wolverine #1</a>
   <ul><li data-sorting="Infernal Hulk vs. Wolverine #1">Variant A</li><li data-sorting="Infernal Hulk vs. Wolverine #1">Variant B</li></ul></li>
 <li data-sorting="Infernal Hulk vs. Fantastic Four #1"><a>Infernal Hulk vs. Fantastic Four #1</a></li>
 <li data-sorting="Infernal Hulk vs. Spider-Man #1"><a>Infernal Hulk vs. Spider-Man #1</a></li>
 <li data-sorting="Infernal Hulk vs. Avengers #1"><a>Infernal Hulk vs. Avengers #1</a></li>
</ul></main></body></html>
"""


def test_locg_event_page():
    result = parse_html(LOCG_HTML, url="https://leagueofcomicgeeks.com/event/1/march-to-hulk-war")
    assert result.title == "March to Hulk War"
    assert result.year_range == (2026, 2027)
    assert len(result.lists) == 1
    assert [(e.series, e.number) for e in result.lists[0].entries] == [
        ("Infernal Hulk vs. Wolverine", "1"),  # once, not once per variant cover
        ("Infernal Hulk vs. Fantastic Four", "1"),
        ("Infernal Hulk vs. Spider-Man", "1"),
        ("Infernal Hulk vs. Avengers", "1"),
    ]


def test_sentences_with_a_hash_are_not_issues():
    line = classify("Before HULK WAR erupts next year, the saga will tear across the Marvel Universe in "
                    "INFERNAL HULK VS. WOLVERINE #1 and more.")
    assert (line.kind, line.reason) == ("skipped", "looks like a sentence")
    assert classify("Collects: Venom #255-257").reason == "collected edition contents"


def test_generic_headings_take_the_page_title():
    from cblstudio.core.parsers.lines import list_title
    assert list_title("Reading Order & Checklist", "Death Spiral") == "Death Spiral"
    assert list_title("Death Spiral reading order", "x") == "Death Spiral"
    assert list_title("WELCOME TO UNITED LATVERIA", "x") == "Welcome to United Latveria"


# ---------- Comic Book Reading Orders: read-tracking checkboxes, issue years ----------

CBRO_HTML = """
<html><head><title>Venom War Reading Order</title></head><body><main>
<h1>Venom War Reading Order</h1>
<p>Eddie Brock and his son, Dylan Brock, clash in a brutal battle.</p>
<ul>
<li class="issue"> <label class="check"> <input type="checkbox" data-id="carnage-v4-8">
  <span class="box" aria-hidden="true"></span> <span class="sr">Mark Carnage Vol. 4 #8 as read</span> </label>
  <div class="issue-main"> <span class="issue-title">Carnage Vol. 4 #8</span> <span class="year">(2024)</span> </div>
  <a class="read-link" href="#" aria-label="Read Carnage Vol. 4 #8">Read</a> </li>
<li class="issue gap"> <label class="check"> <input type="checkbox" data-id="black-widow-venomous-1">
  <span class="sr">Mark Black Widow: Venomous #1 as read</span> </label>
  <div class="issue-main"> <span class="issue-title k-oneshot">Black Widow: Venomous #1<span class="sr"> (one-shot)</span></span>
  <span class="year">(2024)</span> </div> <a class="read-link" href="#">Read</a> </li>
<li class="issue"> <label class="check"> <input type="checkbox"> <span class="sr">Mark Venom War #5 as read</span> </label>
  <div class="issue-main"> <span class="issue-title">Venom War #5</span> <span class="year">(2025)</span> </div> </li>
</ul></main></body></html>
"""


def test_cbro_ignores_hidden_checkbox_labels():
    result = parse_html(CBRO_HTML, url="https://comicbookreadingorders.com/marvel/events/venom-war-reading-order/")
    assert result.title == "Venom War"
    assert len(result.lists) == 1
    lines = [(l.series, l.numbers, l.year, l.issue_year) for l in result.lists[0].lines if l.kind == "issue"]
    assert lines == [
        ("Carnage", ["8"], None, 2024),               # "Vol. 4" dropped; 2024 is the issue's year, not a start year
        ("Black Widow: Venomous", ["1"], None, 2024),
        ("Venom War", ["5"], None, 2025),
    ]
    assert not any(l.series.startswith("Mark") for pl in result.lists for l in pl.lines)
    assert result.year_range == (2024, 2025)


def test_hidden_text_is_ignored_on_any_site():
    html = """<html><body><main><ul>
      <li><span class="screen-reader-text">Mark as read:</span> Avengers #1</li>
      <li><span class="visually-hidden">Hidden</span> Avengers #2</li>
    </ul></main></body></html>"""
    lines = [(l.series, l.numbers) for pl in parse_html(html).lists for l in pl.lines if l.kind == "issue"]
    assert lines == [("Avengers", ["1"]), ("Avengers", ["2"])]


def test_source_newlines_do_not_split_a_line():
    html = """<html><body><main><ul><li>Amazing
         Spider-Man #1</li><li>Web of Spider-Man #1<br>Web of Spider-Man #2</li></ul></main></body></html>"""
    lines = [(l.series, l.numbers) for pl in parse_html(html).lists for l in pl.lines if l.kind == "issue"]
    assert lines == [("Amazing Spider-Man", ["1"]), ("Web of Spider-Man", ["1"]), ("Web of Spider-Man", ["2"])]


# ---------- Redwing (saved from the app) ----------

def _redwing_entry(n, text):
    return (f'<div class="css-14g5953"><div class="css-1jagptf">{n}.</div><div class="css-dqm0it">'
            f'<p class="chakra-text css-pqdgad">{text} </p></div><div class="css-1jagptf"><div class="chakra-stack">'
            '<div class="css-1ikoflp" title="Mark as read"></div><div class="css-1ikoflp" title="Skip"></div>'
            '</div></div></div>')


REDWING_HTML = f"""
<html class="no-js sr"><head><title>Log in to Redwing</title></head><body>
<div><h3 class="chakra-heading">Ant-Man (Henry Pym)</h3><p class="chakra-text"> 5 comics</p></div>
<div class="css-17a0zrq"><p class="chakra-text">UP NEXT · 1 OF 5</p>
  <img alt="Tales to Astonish (1959) #27"><p class="chakra-text css-np76tv">Tales to Astonish (1959) #27</p></div>
<div class="List"><div class="infinite-scroll-component__outerdiv"><div class="infinite-scroll-component">
{_redwing_entry(1, "Tales to Astonish (1959) #27")}
{_redwing_entry(2, "Tales to Astonish (1959) #51 [A]")}
{_redwing_entry(3, "Avengers: Rage of Ultron (2015)")}
{_redwing_entry(4, "Civil War: Choosing Sides (2006) [B]")}
{_redwing_entry(5, "Fantastic Four (1961) #16")}
<div class="css-x"><p>This concludes our reading order, 'nuff said!</p></div>
</div></div></div></body></html>
"""


def test_redwing_list():
    result = parse_html(REDWING_HTML)
    assert (result.title, result.site, len(result.lists)) == ("Ant-Man (Henry Pym)", "Redwing", 1)
    lines = [(l.series, l.year, l.numbers) for l in result.lists[0].lines if l.kind == "issue"]
    assert lines == [
        ("Tales to Astonish", 1959, ["27"]),          # once: the "UP NEXT" card is skipped
        ("Tales to Astonish", 1959, ["51"]),          # "[A]" story marker ignored
        ("Avengers: Rage of Ultron", 2015, ["1"]),    # no number: a one-shot, read as #1
        ("Civil War: Choosing Sides", 2006, ["1"]),
        ("Fantastic Four", 1961, ["16"]),
    ]


def test_a_root_element_with_a_hidden_class_keeps_the_page():
    # <html class="sr"> once made the "hidden text" rule drop the whole page.
    html = '<html class="sr"><body><main><ul><li>Avengers #1</li></ul></main></body></html>'
    assert [pl.issue_count for pl in parse_html(html).lists] == [1]


def test_long_one_shot_title_on_an_issue_list_is_kept():
    line = classify("Marvel Monsters: From the Files of Ulysses Bloodstone & the Monster Hunters (2005)", "issue")
    assert (line.kind, line.series, line.year, line.numbers) == (
        "issue", "Marvel Monsters: From the Files of Ulysses Bloodstone & the Monster Hunters", 2005, ["1"])


def test_collected_edition_contents_pasted_as_text():
    text = ("Spider-Man: The Complete Clone Saga Epic Book 1\n"
            "Collects Spider-Man: The Lost Years #0-3, Web Of Spider-Man #117-119, Amazing Spider-Man #394, "
            "Spider-Man #51-53, Spectacular Spider-Man #217, Material From Spider-Man Unlimited #7.\n"
            "\n"
            "Spider-Man: The Complete Clone Saga Epic Book 2\n"
            "Collecting Amazing Spider-Man (1963) #395-396 and Spider-Man Unlimited #8.\n")
    res = parse_text(text)
    assert [pl.title for pl in res.lists] == ["Spider-Man: The Complete Clone Saga Epic Book 1",
                                              "Spider-Man: The Complete Clone Saga Epic Book 2"]
    first = [(l.series, l.numbers) for l in res.lists[0].lines if l.kind == "issue"]
    assert first == [("Spider-Man: The Lost Years", ["0", "1", "2", "3"]),
                     ("Web Of Spider-Man", ["117", "118", "119"]), ("Amazing Spider-Man", ["394"]),
                     ("Spider-Man", ["51", "52", "53"]), ("Spectacular Spider-Man", ["217"]),
                     ("Spider-Man Unlimited", ["7"])]
    second = [(l.series, l.year, l.numbers) for l in res.lists[1].lines if l.kind == "issue"]
    assert second == [("Amazing Spider-Man", 1963, ["395", "396"]), ("Spider-Man Unlimited", None, ["8"])]


def test_collects_line_under_an_issue_stays_skipped():
    res = parse_text("Avengers: The Korvac Saga TPB #1\nCollects Avengers #167-168\nThor #5")
    assert [(l.kind, l.series) for l in res.lists[0].lines] == [
        ("issue", "Avengers: The Korvac Saga TPB"), ("skipped", ""), ("issue", "Thor")]


def test_first_line_names_a_pasted_list():
    res = parse_text("One World Under Doom Reading Order Checklist\nFantastic Four #28\n\nOne World Under Doom #1\n")
    assert res.title == "One World Under Doom" and [pl.title for pl in res.lists] == ["One World Under Doom"]
    assert res.lists[0].issue_count == 2
    # A name typed in the app wins; a first line that is an issue names nothing.
    assert parse_text("Doom stuff\nStorm #5", title="Mine").lists[0].title == "Mine"
    assert parse_text("Storm #5\nX-Factor #7").lists[0].title == "Reading List"


def test_issue_ranges_with_to():
    assert classify("Doctor Strange of Asgard #1 to #5").numbers == ["1", "2", "3", "4", "5"]
    assert classify("Avengers #26 thru 28").numbers == ["26", "27", "28"]
    assert classify("Amazing Spider-Man #69 (nice)").numbers == ["69"]


CBH_PAGE = """<html><head><title>One World Under Doom Reading Order</title></head><body><article>
<h2><strong>One World Under Doom Reading Order Checklist</strong></h2>
<p>Fantastic Four #28</p>
<p><strong>One World Under Doom #1</strong></p>
<p>Storm #5</p>
<p>Doctor Strange of Asgard #1 to #5</p>
<p style="padding-left: 40px;">If you must, this series takes place between Blood Hunt #5 and Doom's announcement.</p>
<p><strong>One World Under Doom #2</strong></p>
<p>Amazing Spider-Man #69 (nice)</p>
<p><strong>One World Under Doom #3</strong></p>
<p>The story continues in Avengers: Armageddon!</p>
</article>
<div id="comments"><h3>Comments</h3><ol class="comment-list"><li><p>where it says Invincible Iron Man #6 it should be Iron Man #6</p></li></ol></div>
</body></html>"""


def test_comic_book_herald_plain_tie_ins_are_issues():
    res = parse_html(CBH_PAGE)
    assert [pl.title for pl in res.lists] == ["One World Under Doom"]
    issues = [(l.series, l.numbers) for l in res.lists[0].lines if l.kind == "issue"]
    assert issues == [("Fantastic Four", ["28"]), ("One World Under Doom", ["1"]), ("Storm", ["5"]),
                      ("Doctor Strange of Asgard", ["1", "2", "3", "4", "5"]), ("One World Under Doom", ["2"]),
                      ("Amazing Spider-Man", ["69"]), ("One World Under Doom", ["3"])]


def test_bring_back_and_cross_out_lines():
    from cblstudio.core.parsers.lines import CROSSED_OUT, bring_back, cross_out, suggested_issue_text

    assert suggested_issue_text("G.O.D.S.: One World Under Doom") == "G.O.D.S.: One World Under Doom #1"
    assert suggested_issue_text("• Storm #5") == "Storm #5"
    line = bring_back("G.O.D.S.: One World Under Doom #1")
    assert (line.kind, line.series, line.numbers) == ("issue", "G.O.D.S.: One World Under Doom", ["1"])
    assert bring_back("Collects Avengers #1").kind == "skipped"

    pl = parse_text("Storm #5\nX-Factor #7").lists[0]
    pl.lines[0] = cross_out(pl.lines[0])
    assert pl.lines[0].reason == CROSSED_OUT and pl.issue_count == 1
    assert [e.series for e in pl.entries] == ["X-Factor"]


def _dc_card(title, meta, kind="book", href="/comics/book/x"):
    spans = "".join(f'<span class="thumb-issue__metadata">{m}</span>' for m in meta)
    return (f'<div class="thumb-issue thumb-issue--{kind}"><a class="thumb-issue__item" href="{href}" title="{title}">'
            f'<span class="thumb-issue__description"><span class="h5 thumb-issue__title">{title}</span>{spans}'
            f'</span></a></div>')


DC_PAGE = (
    '<html><head><title>Get to Know! Booster Gold | DC Comics Collection</title></head><body><main>'
    '<h1 class="h2 masthead-slide__title">Get to Know! Booster Gold</h1>'
    '<section><h2 class="h3 heading-row__title">Starring Booster Gold! <!--[--> (3) <!--]--></h2>'
    + _dc_card("Mister Miracle (1988-) #7", ["Wein, Phillips", "Jun 20, 1989"])
    + _dc_card("JLA: Classified #4", ["Giffen, Maguire", "Feb 16, 2005"])
    + '</section><section><h2 class="h3 heading-row__title">Guest-Starring Booster Gold! (1)</h2>'
    + _dc_card("Booster Gold (1986-1988)", ["27 Items"], kind="comicseries", href="/comics/series/booster-gold")
    + '</section></main></body></html>')


def test_dc_collection_page():
    res = parse_html(DC_PAGE)
    assert res.site == "DC.com" and res.title == "Get to Know! Booster Gold" and res.year_range == (1989, 2005)
    assert [pl.title for pl in res.lists] == ["Starring Booster Gold!"]
    issues = [(l.series, l.year, l.numbers, l.issue_year) for l in res.lists[0].lines if l.kind == "issue"]
    assert issues == [("Mister Miracle", 1988, ["7"], 1989), ("JLA: Classified", None, ["4"], 2005)]
    reasons = [l.reason for l in res.preamble]
    assert any("not in the saved file (2 of 3)" in r for r in reasons)  # DC loads the rest on scroll
    assert any(r.startswith("a whole series (27 items)") for r in reasons)


def test_merge_lists_and_merge_again():
    from cblstudio.core.parsers.lines import apply_merges, merge_lists

    text = ("Part 1: Prelude\nStorm #5\nPart 2: Main\nOne World Under Doom #1\nX-Factor #7\n"
            "Part 3: After\nRed Hulk #1\n")
    res = parse_text(text)
    assert [(pl.part, pl.title) for pl in res.lists] == [("1", "Prelude"), ("2", "Main"), ("3", "After")]
    at = merge_lists(res, [2, 0], "Doom")  # any order: the issues stay in page order
    assert at == 0 and [pl.title for pl in res.lists] == ["Doom", "Main"]
    merged = res.lists[0]
    assert merged.part == "" and [e.series for e in merged.entries] == ["Storm", "Red Hulk"]

    again = parse_text(text)
    assert apply_merges(again, [{"title": "Doom", "lists": [["1", "Prelude"], ["3", "After"]]}]) == 1
    assert [pl.title for pl in again.lists] == ["Doom", "Main"]
    assert apply_merges(parse_text(text), [{"title": "X", "lists": [["9", "Gone"], ["1", "Prelude"]]}]) == 0


def _readingorders_page(entries: list[dict], title: str) -> str:
    """A Reading Orders page as the site sends it: the data streamed in Next.js scripts."""
    import json

    data = json.dumps({"event": {"title": title}, "issues": entries})
    payload = f'5:["$","div",null,{data}]\n'
    half = len(payload) // 2  # the site splits its data over several scripts
    scripts = "".join(f"<script>self.__next_f.push({json.dumps([1, part])})</script>"
                      for part in (payload[:half], payload[half:]))
    return (f"<html><head><title>{title} Reading Order | Reading Orders</title></head>"
            f"<body><div>All Issues (4)</div>{scripts}</body></html>")


def _ro_issue(order: int, title: str, date: str, contents: str = "", kind: str = "essential") -> dict:
    return {"id": 100 + order, "event_id": 1, "issue_id": 200 + order, "type_id": 1, "order": order,
            "issues": {"id": 200 + order, "date": date, "title": title,
                       "collection": {"title": "A book", "contents": contents} if contents else None},
            "type": {"id": 1, "name": kind}}


def test_readingorders_page_reads_embedded_issues():
    ff = "Dark Reign: Fantastic Four (2009) #1-5; Fantastic Four (1998) #570-588, #605.1"
    shield = "S.H.I.E.L.D. (2011) #1-4; S.H.I.E.L.D. by Hickman & Weaver (2018) #5-6"
    html = _readingorders_page([
        _ro_issue(3, "Fantastic Four #605.1", "2012-04-11", ff),
        _ro_issue(1, "Dark Reign: New Nation #1", "2008-12-17"),
        _ro_issue(2, "Fantastic Four #570", "2009-09-02", ff),
        _ro_issue(4, "S.H.I.E.L.D. Volume 2: #5", "2018-05-23", shield),
        _ro_issue(5, "Astonishing Tales #1", "2009-02-04", "material from Astonishing Tales: Mojoworld (2008) #1-6"),
        _ro_issue(6, "S.H.I.E.L.D. Volume 2: #∞", "2018-07-25", shield),
        _ro_issue(7, "Batman: The Man Who Laughs", "2005-02-09", "Batman: The Man Who Laughs (2005) #1"),
    ],"Hickman's Secret Warriors/Fantastic Four (2009-2012)")
    result = parse_html(html, url="https://www.readingorders.com/reading-orders/x?timeline=9")
    assert result.site == "RO"
    assert result.title == "Hickman's Secret Warriors/Fantastic Four"
    assert result.year_range == (2009, 2012)  # from the title, not the issues' 2008-2018
    lines = result.lists[0].lines
    issues = [l for l in lines if l.kind == "issue"]
    assert [l.text for l in issues] == [
        "Dark Reign: New Nation #1",  # in page order, not the data's order
        "Fantastic Four (1998) #570",  # start year from the collected edition's contents
        "Fantastic Four (1998) #605.1",  # "#605.1" after a comma belongs to Fantastic Four (1998)
        "S.H.I.E.L.D. by Hickman & Weaver (2018) #5",  # the series the edition names, started that year
        "Astonishing Tales #1",  # Mojoworld started in 2008, not the issue's 2009: left alone
        "Batman: The Man Who Laughs (2005) #1",  # a one-shot the site lists without a number
    ]
    assert [l.issue_year for l in issues] == [2008, 2009, 2012, 2018, 2009, 2005]  # the release years
    assert [(l.text, l.reason) for l in lines if l.kind == "skipped"] == [
        ("S.H.I.E.L.D. Volume 2: #∞", "could not read issue numbers")]


def test_next_js_page_without_reading_order_data_falls_back():
    html = ("<html><head><title>Some page</title></head><body><ul><li>Avengers (1963) #1</li></ul>"
            '<script>self.__next_f.push([1,"nothing useful"])</script></body></html>')
    result = parse_html(html)
    assert result.site != "RO"
    assert [l.text for pl in result.lists for l in pl.lines if l.kind == "issue"] == ["Avengers (1963) #1"]


def _cbi_page(head: list[str], rows: list[list[str]], title: str = "Spider-Man Timeline Reading Order") -> str:
    def tr(tag, cells):
        return "<tr>" + "".join(f"<{tag}>{c}</{tag}>" for c in cells) + "</tr>"
    return (f"<html><head><title>{title}</title></head><body><article><h1 class='entry-title'>{title}</h1>"
            "<ul><li>Start with Amazing Spider-Man #1</li></ul>"
            "<table><tr><td>Amazing Spider-Man 1st series</td></tr></table>"
            f"<table class='tablepress'><thead>{tr('th', head)}</thead><tbody>"
            + "".join(tr("td", r) for r in rows) + "</tbody></table></article></body></html>")


def _cbi_issue(text: str) -> str:  # as on the site, with its unclosed last span
    return (f'<a href="http://shop/x">{text}</a> <span class=button><a href="http://shop/x">BUY</a></span> '
            '<span class=redbutton>ES1</span> <span class=orangebutton>')


def test_comics_back_issues_table():
    html = _cbi_page(["Order", "Year", "Age", "Issue", "Creators"], [
        ["442.01", "1999", "Modern", _cbi_issue("Amazing Spider-Man 2nd Series #1"), "Mackie, Byrne"],
        ["1", "5/17/1905", "", _cbi_issue("Avengers 1st series #4"), ""],  # 1964, mangled by a spreadsheet
        ["2", "8/27/2014", "", _cbi_issue("Uncanny Avengers #23"), ""],
        ["3", "2018-06-20", "", _cbi_issue("Captain America #704"), ""],
        ["4", "Sept. 1967", "", _cbi_issue("Avengers Annual #1"), ""],
        ["5", "", "", _cbi_issue("Wolverine Limited Series #1"), ""],
        ["6", "", "", "", ""],
    ])
    result = parse_html(html, url="http://www.comicsbackissues.com/some-page/")
    assert (result.site, result.title, result.year_range) == ("CBI", "Spider-Man Timeline", (1964, 2018))
    assert len(result.lists) == 1  # only the table's rows, not the text around it
    assert [(l.series, l.series_mark, l.numbers, l.issue_year) for l in result.lists[0].lines] == [
        ("Amazing Spider-Man", "2nd series", ["1"], 1999),
        ("Avengers", "1st series", ["4"], 1964),
        ("Uncanny Avengers", "", ["23"], 2014),
        ("Captain America", "", ["704"], 2018),
        ("Avengers Annual", "", ["1"], 1967),
        ("Wolverine", "limited series", ["1"], None),
    ]


def test_comics_back_issues_other_columns():
    url = "http://www.comicsbackissues.com/some-page/"
    batman = _cbi_page(["Year", "Title", "#", "Buy"], [["1987", "Batman", "404", _cbi_issue("")]])
    assert [(l.series, l.numbers, l.issue_year) for l in parse_html(batman, url=url).lists[0].lines] == [
        ("Batman", ["404"], 1987)]
    starman = _cbi_page(["Buy", "Creators"], [[_cbi_issue("Golden Age #1"), "James Robinson"]])
    assert [(l.series, l.numbers, l.issue_year) for l in parse_html(starman, url=url).lists[0].lines] == [
        ("Golden Age", ["1"], None)]


def test_series_that_only_contain_the_word_keep_their_name():
    result = parse_text("DC Special Series #21\nWeb of Spider-Man #1")
    assert [l.series for l in result.lists[0].lines] == ["DC Special Series", "Web of Spider-Man"]


def test_volume_number_is_kept_as_a_mark():
    from cblstudio.core.parsers.lines import classify
    got = [(l.series, l.series_mark, l.year) for l in map(classify, (
        "Damage Control #4", "Damage Control Vol. 1 #4", "Damage Control Vol. 2 #4", "Thor v3 (2007) #1"))]
    assert got == [("Damage Control", "", None), ("Damage Control", "", None),
                   ("Damage Control", "Vol. 2", None), ("Thor", "Vol. 3", 2007)]
