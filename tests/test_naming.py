import sqlite3
from pathlib import Path

from cblstudio.core.learned import LearnedDB
from cblstudio.core.naming import (DEFAULT_TEMPLATE, default_name, format_name, list_years, main_publisher,
                                   site_abbreviation)
from cblstudio.core.parsers import parse_text


def test_marvel_guides_style_name():
    assert format_name(DEFAULT_TEMPLATE, publisher="Marvel", years="2012-2015", part="6.5",
                       title="World of Avengers", site="MG") == "[Marvel] 2012-2015 Part 6.5 World of Avengers (MG)"


def test_empty_fields_drop_with_their_brackets():
    # A pasted list: no part and no site.
    assert format_name(DEFAULT_TEMPLATE, publisher="Marvel", years="2025", title="Reading List") \
        == "[Marvel] 2025 Reading List"
    assert format_name(DEFAULT_TEMPLATE, title="Reading List") == "Reading List"


def test_site_abbreviations():
    assert site_abbreviation("https://marvelguides.com/one-world-under-doom-reading-order") == "MG"
    assert site_abbreviation("https://www.howtolovecomics.com/2026/02/11/x/") == "HTLC"
    assert site_abbreviation("https://leagueofcomicgeeks.com/event/1/x") == "LoCG"
    assert site_abbreviation("https://example.org/list", {"example.org": "EX"}) == "EX"
    assert site_abbreviation("https://unknown-site.net/x") == "unknown-site.net"
    assert site_abbreviation("text") == ""


def test_default_name_from_a_matched_list(matcher):
    pl = parse_text("PART 3.1: WELCOME TO UNITED LATVERIA\nOne World Under Doom #1 - #3\nFantastic Four #29").lists[0]
    lm = matcher.match_list(pl, (2025, 2026))
    assert main_publisher(lm) == "Marvel"
    assert list_years(lm) == "2025"                # the list's own span
    assert list_years(lm, (2024, 2026)) == "2024-2026"  # the year range you gave
    name = default_name(lm, source="https://marvelguides.com/x", year_range=(2024, 2026))
    assert name == "[Marvel] 2024-2026 Part 3.1 Welcome to United Latveria (MG)"


def test_learned_entries_and_delete(learned):
    learned.add("Captain America and Bucky", None, 8001, "Captain America and Hawkeye", 2012)  # picked in review
    learned.add("Storm", 2024, 5000, "Storm", 2024, source="some verified list")             # seeded
    mine = learned.entries()
    assert [(e["name"], e["volume_id"], e["source"]) for e in mine] == [("Captain America and Bucky", 8001, "user")]
    assert mine[0]["added"]
    assert len(learned.entries(picked_only=False)) == 2
    assert learned.delete([mine[0]["id"]]) == 1
    assert learned.entries() == [] and learned.lookup("Captain America and Bucky") == {}
    assert learned.lookup("Storm") == {5000: 1}  # the seeded one is untouched


def test_learned_db_from_an_older_version_is_upgraded(tmp_path: Path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript("""CREATE TABLE alias(norm TEXT NOT NULL, year INTEGER NOT NULL, volume_id INTEGER NOT NULL,
                         cv_name TEXT, start_year INTEGER, source TEXT NOT NULL,
                         PRIMARY KEY (norm, year, volume_id, source));
                         INSERT INTO alias VALUES ('hulk', 0, 2954, 'Hulk!', 1978, 'user');""")
    con.commit()
    con.close()
    db = LearnedDB(path)
    entries = db.entries()
    assert [(e["name"], e["volume_id"], e["added"]) for e in entries] == [("hulk", 2954, None)]  # old row kept
    db.add("Incredible Hulk", 1968, 2406, "The Incredible Hulk", 1968)
    assert db.entries()[0]["name"] == "Incredible Hulk"  # newest first
    db.close()
