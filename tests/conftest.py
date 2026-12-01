"""A tiny localcv.db with the same schema as the real dump, plus test helpers.

Volume and issue IDs are made up, except where they mirror real ComicVine IDs
seen in CBL-ReadingLists (e.g. 2127 Amazing Spider-Man, 145912 Fantastic Four 2022).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from cblstudio.config import MatchSettings
from cblstudio.core.learned import LearnedDB
from cblstudio.core.localcv import LocalCV
from cblstudio.core.matcher import Matcher

PUBLISHERS = {31: "Marvel", 2: "Marvel UK", 3: "Panini Comics", 2707: "Marvel Digital Comics Unlimited"}

# id: (name, start_year, publisher_id, {issue_number: cover_date})
def _monthly(first: int, last: int, year: int, month: int) -> dict[str, str]:
    out = {}
    for n in range(first, last + 1):
        out[str(n)] = f"{year:04d}-{month:02d}-01"
        month += 1
        if month > 12:
            year, month = year + 1, 1
    return out


VOLUMES = {
    # Mirrors the real dump: CV lists the 2022 Fantastic Four as starting 2023.
    145912: ("Fantastic Four", 2023, 31, _monthly(1, 33, 2023, 1)),    # #29 = 2025-05
    170000: ("Fantastic Four", 2025, 31, _monthly(1, 3, 2025, 9)),
    2045: ("Fantastic Four", 1961, 31, _monthly(1, 40, 1961, 11)),
    162403: ("One World Under Doom", 2025, 31, _monthly(1, 9, 2025, 4)),
    # Collected editions, as in the real dump: one "issue" titled TPB.
    170574: ("One World Under Doom", 2026, 31, {"1": ("2026-02-15", "TPB")}),
    162487: ("Thunderbolts: Doomstrike", 2025, 31, _monthly(1, 5, 2025, 4)),
    170622: ("Thunderbolts: Doomstrike", 2026, 31, {"1": ("2026-02-22", None)}),  # untitled TPB
    # Print one-shot vs. digital series, same name and year.
    42581: ("Spider-Island: I Love New York City", 2011, 2707, _monthly(1, 4, 2011, 8)),
    42657: ("Spider-Island: I Love New York City", 2011, 31, {"1": "2011-10-01"}),
    # True twins: same name and year, both with three issues.
    6001: ("Twin Series", 2011, 31, _monthly(1, 3, 2011, 1)),
    6002: ("Twin Series", 2011, 2, _monthly(1, 3, 2011, 1)),
    # A real one-issue annual decades after a long run of the same name: not a collection.
    7001: ("Fantastic Four Annual", 1963, 31, {**_monthly(1, 3, 1963, 6)}),
    7002: ("Fantastic Four Annual", 2014, 31, {"1": "2014-12-01"}),
    # Legacy numbering split across renamed volumes (Captain America #620-640).
    8000: ("Captain America and Bucky", 2011, 31, {str(n): f"2011-{n - 619:02d}-01" for n in range(620, 629)}),
    8001: ("Captain America and Hawkeye", 2012, 31, {str(n): f"2012-{n - 628:02d}-01" for n in range(629, 633)}),
    8002: ("Captain America and Iron Man", 2012, 31, {str(n): f"2012-{n - 628:02d}-01" for n in range(633, 636)}),
    8003: ("Captain America and Namor", 2012, 31, {"635.1": "2012-08-01"}),
    8004: ("Captain America and Black Widow", 2012, 31, {str(n): f"2012-{n - 627:02d}-01" for n in range(636, 641)}),
    # Decoy: a related name with matching numbers, but decades too early.
    8005: ("Captain America and the Falcon", 1971, 31, {str(n): f"1971-{(n % 12) + 1:02d}-01" for n in range(629, 641)}),
    # ComicVine writes Avengers #1 1/2 as "1½"; lists often write 1.5.
    9101: ("The Avengers", 1963, 31, {**_monthly(1, 3, 1963, 9), "1½": "1999-12-31"}),
    # A title change mid-run: West Coast Avengers #1-46, then Avengers West Coast #47 on.
    9001: ("West Coast Avengers", 1985, 31, _monthly(1, 46, 1985, 10)),     # #46 = 1989-07
    9002: ("Avengers West Coast", 1989, 31, _monthly(47, 60, 1989, 8)),
    # Same name, both in a 2025-2026 range, neither a collection: only neighbors can tell.
    6101: ("Echo Series", 2025, 31, _monthly(1, 3, 2025, 5)),
    6102: ("Echo Series", 2026, 31, _monthly(1, 3, 2026, 6)),
    170100: ("G.O.D.S.: One World Under Doom", 2025, 31, _monthly(1, 1, 2025, 4)),
    2127: ("The Amazing Spider-Man", 1963, 31, _monthly(1, 12, 1963, 3)),
    3000: ("Spider-Man", 1990, 31, _monthly(1, 60, 1990, 8)),
    3001: ("Spider-Man", 1990, 2, _monthly(1, 44, 1990, 8)),
    3002: ("Spider-Man", 1990, 3, _monthly(1, 60, 1990, 8)),
    4975: ("Web of Spider-Man", 1985, 31, _monthly(1, 12, 1985, 4)),
    5000: ("Storm", 2024, 31, _monthly(1, 9, 2025, 1)),
    2472: ("Fear", 1970, 31, _monthly(1, 31, 1970, 11)),  # "Adventure into Fear" from #10
    5001: ("Storm", 1996, 31, _monthly(1, 4, 1996, 2)),
}


def issue_id(volume_id: int, number: str) -> int:
    """Deterministic fake issue IDs ("1½" gets its own, so it can't clash with #1)."""
    if "½" in number:
        return volume_id * 1000 + 999
    return volume_id * 1000 + int(float(number))


# ComicVine stores aliases one per line.
ALIASES = {2472: "Adventure into Fear", 2133: "The Uncanny X-Men\nThe All-New All-Different X-Men"}


def build_localcv(path: Path) -> Path:
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE cv_publisher(id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE cv_volume(id INTEGER PRIMARY KEY, name TEXT, aliases TEXT, start_year TEXT,
                               count_of_issues INTEGER, publisher_id INTEGER);
        CREATE TABLE cv_issue(id INTEGER PRIMARY KEY, volume_id INTEGER, name TEXT, issue_number TEXT,
                              cover_date TEXT, image_url TEXT, site_detail_url TEXT);
        """
    )
    con.executemany("INSERT INTO cv_publisher VALUES (?,?)", PUBLISHERS.items())
    for vid, (name, year, pub, issues) in VOLUMES.items():
        con.execute("INSERT INTO cv_volume VALUES (?,?,?,?,?,?)",
                    (vid, name, ALIASES.get(vid), str(year), len(issues), pub))
        rows = []
        for n, val in issues.items():
            date, title = val if isinstance(val, tuple) else (val, f"Chapter {n}")
            iid = issue_id(vid, n)
            rows.append((iid, vid, title, n, date, "", f"https://comicvine.gamespot.com/issue/4000-{iid}/"))
        con.executemany("INSERT INTO cv_issue VALUES (?,?,?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return path


@pytest.fixture
def localcv_path(tmp_path: Path) -> Path:
    return build_localcv(tmp_path / "localcv.db")


@pytest.fixture
def cv(localcv_path: Path):
    cv = LocalCV(localcv_path)
    cv.build_index()
    yield cv
    cv.close()


@pytest.fixture
def learned(tmp_path: Path):
    db = LearnedDB(tmp_path / "learned.db")
    yield db
    db.close()


@pytest.fixture
def matcher(cv, learned) -> Matcher:
    return Matcher(cv, learned, MatchSettings(publisher_blacklist=["Panini Comics"], publisher_preferred=["Marvel"]))


# The Marvel Guides "One World Under Doom" page as pasted text. The summary
# paragraphs are replaced with placeholders; headings and issue lines are as on the page.
MARVEL_GUIDES_TEXT = """\
ENJOY MARVEL GUIDES? JOIN OUR PATREON!
Marvel Ash & Doom Reading Order
Part 3: One World Under Doom
Return to Introduction
One World Under Doom #1 Cover
PART 3.1: WELCOME TO UNITED LATVERIA
(Summary paragraph.)
Reading Order:
One World Under Doom #1
X-Factor #7
Thunderbolts: Doomstrike #1
G.O.D.S: One World Under Doom #1
Fantastic Four #29
Weapon X-Men #1 – #3
Doom Academy #1 – #5
Red Hulk #1 – #5
Doom’s Division #1 – #5
X-Manhunt Omega #1 Cover
PART 3.2: X-MANHUNT
(Summary paragraph.)
Reading Order:
Uncanny X-Men #11
NYX #9 – #10
X-Men #11 – #12
Storm #6
X-Men #13
X-Factor #8
X-Force #6 – #10
Exceptional X-Men #6 – #10
X-Manhunt Omega #1
Avengers #25 Cover
PART 3.3: DOOMED HEROES
(Summary paragraph.)
Reading Order:
One World Under Doom #2
Fantastic Four #30
One World Under Doom #3
Avengers #25
Weapon X-Men #4 – #5
Superior Avengers #1 – #2
One World Under Doom #4 – #5
Avengers #26 – #28
Superior Avengers #3 – #6
Thunderbolts: Doomstrike #2
Fantastic Four #31 – #33
Doomed 2099 #1
Doctor Strange of Asgard #1 Cover
PART 3.4: STRANGE GODS
(Summary paragraph.)
Reading Order:
Storm #7 – #9
Doctor Strange of Asgard #1 – #4
Immortal Thor #19 – #25
Doctor Strange of Asgard #5
Doctor Strange #450
One World Under Doom #9 Cover
PART 3.5: DOOMED EMPIRE
(Summary paragraph.)
Reading Order:
Thunderbolts: Doomstrike #3 – #5
Iron Man #6 – #10
X-Factor #9 – #10
Fantastic Four #1 – #3
Red Hulk #6 – #9
One World Under Doom #6
Red Hulk #10
Runaways #1 – #5
One World Under Doom #7 – #9
RETURN TO PART 2
"""
