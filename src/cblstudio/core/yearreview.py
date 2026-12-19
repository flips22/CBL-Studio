"""Year in Review: every new volume per publisher and year, and which ones you have in Mylar.

Reads straight from localcv.db, so no separate cache database is needed. Each volume
gets a type from its ComicVine description, using the rules of findType in
mylar-league (themselves adapted from Mylar): Print, Digital, TPB, GN, HC, One-Shot,
Reprint, or None when the description says nothing either way. Marvel's Infinity Comics
(a volume named "... Infinity Comic") are a type of their own, Infinity.
"""

from __future__ import annotations

import html
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from .localcv import LocalCV, _int

ALL_TYPES = ["Print", "One-Shot", "Digital", "Infinity", "GN", "TPB", "HC", "Reprint", "None"]
# The old config's default: leave out collections and reprints.
DEFAULT_TYPES = ["One-Shot", "Print", "None", "Digital", "Infinity", "GN"]
INFINITY_RE = re.compile(r"\binfinity comics?\b", re.I)
DEFAULT_PUBLISHERS = [31, 10]  # Marvel, DC Comics


@dataclass
class ReviewVolume:
    id: int
    name: str
    start_year: int | None
    publisher: str
    issue_count: int
    type: str
    first_cover_date: str | None
    image_url: str | None

    @property
    def url(self) -> str:
        return f"https://comicvine.gamespot.com/volume/4050-{self.id}/"


def _plain(description: str | None) -> str:
    """Description text without HTML tags, like drophtml in the type maker ("None" when empty)."""
    if description is None:
        return "None"  # an empty description still counts as text, as in the type maker
    return html.unescape(re.sub(r"<[^>]+>", "", description))


_REPRINT_DESC_HEAD = ("value priced reprint", "digest book which reprints", "epic collection",
                      "collection collecting", "facsimile edition")
_REPRINT_NAME = ("facsimile", "omnibus", "epic collection", "collection")
_ONE_SHOT_AVOID = ("preceding", "after the special", "following the", "continued from")


def classify(name: str | None, description: str | None, issue_count: int, start_year: int | None,
             first_issue_name: str | None = None, first_issue_description: str | None = None,
             this_year: int | None = None, deck: str | None = None, issue_deck: str | None = None) -> str:
    """A volume's type, using the rules of yearInReviewTypeMaker.py (from Mylar's findType).

    In order: a first issue titled "TPB"; the volume's deck; the first 60 characters of
    its description ("A digital series...", "Trade paperback collecting..."); a one-issue
    volume from an earlier year becomes a One-Shot; then anything that reprints or
    collects (in the description, the first issue's description, or the series name,
    such as Omnibus, Epic Collection, Facsimile Edition) becomes a Reprint.
    localcv.db has no decks, so deck and issue_deck are usually None.
    A volume named "... Infinity Comic" is Infinity, whatever else it says.
    """
    if INFINITY_RE.search(name or ""):
        return "Infinity"
    this_year = this_year or date.today().year
    desc = _plain(description)
    head = desc[:60].lower()
    low = desc.lower()
    issue_desc = (first_issue_description or "None").lower()
    series = (name or "").lower()
    kind = "None"

    if first_issue_name and "tpb" in first_issue_name.lower():
        kind = "TPB"

    if deck and kind == "None":
        d = deck.lower()
        no_dash = d.replace("-", "").strip()
        if any(("print" in d, "digital" in d, "paperback" in d, "one shot" in no_dash, "hardcover" in d)):
            if "print" in d and "reprint" not in d:
                kind = "Print"
            elif "digital" in d:
                kind = "Digital"
            elif "paperback" in d:
                kind = "TPB"
            elif "graphic novel" in d:
                kind = "GN"
            elif "hardcover" in d:
                kind = "HC"
            elif "oneshot" in no_dash:
                kind = "One-Shot"
            else:
                kind = "Print"

    if desc != "None" and kind == "None":
        if "print" in head and not any(p in low for p in (
                "also available as a print", "for the printed edition", "print edition can be found", "reprints")):
            kind = "Print"
        elif "digital" in head and "graphic novel" not in head and "digital edition can be found" not in low:
            kind = "Digital"
        elif ("paperback" in head and "paperback can be found" not in low) or (
                "hardcover" not in head and "collects" in head):
            kind = "TPB"
        elif "graphic novel" in head and "graphic novel can be found" not in low:
            kind = "GN"
        elif "hardcover" in head and "hardcover can be found" not in low:
            kind = "HC"
        elif "one-shot" in head or "one shot" in head:
            kind = "One-Shot"
            for word in ("one-shot", "one shot"):
                at = head.find(word)
                if at != -1 and any(w in low[:at] for w in _ONE_SHOT_AVOID):
                    kind = "Print"  # "following the one-shot..." is about another book
                    break
        else:
            kind = "Print"

    year = start_year if start_year is not None else 0
    if issue_count == 1 and year < this_year and kind not in ("One-Shot", "TPB", "HC", "GN"):
        kind = "One-Shot"

    if (any(p in head for p in _REPRINT_DESC_HEAD)
            or "reprint " in low
            or "collects" in low[:20] or "collecs" in low[:20]
            or "digital preview" in low[:30]
            or "collecting" in low or "collects" in low
            or "collecting" in issue_desc or "collects" in issue_desc
            or any(p in series for p in _REPRINT_NAME)):
        kind = "Reprint"

    if issue_deck and ("HC" in issue_deck or "TPB" in issue_deck):
        kind = "TPB"
    return kind


def publishers(cv: LocalCV) -> list[tuple[int, str, int]]:
    """(id, name, number of volumes), most volumes first."""
    return cv.db.execute(
        """SELECT p.id, p.name, COUNT(*) FROM cv_volume v JOIN cv_publisher p ON p.id = v.publisher_id
           GROUP BY p.id ORDER BY COUNT(*) DESC""").fetchall()


def load_volumes(cv: LocalCV, publisher_ids: list[int], year_from: int, year_to: int) -> list[ReviewVolume]:
    """All volumes from these publishers that started in the year range, with their type."""
    if not publisher_ids:
        return []
    marks = ",".join("?" * len(publisher_ids))
    rows = cv.db.execute(
        f"""{_volume_select(cv)}
            WHERE v.publisher_id IN ({marks}) AND CAST(v.start_year AS INTEGER) BETWEEN ? AND ?""",
        [*publisher_ids, year_from, year_to]).fetchall()
    return _review_volumes(cv, rows)


def load_volumes_by_id(cv: LocalCV, volume_ids) -> list[ReviewVolume]:
    """These volumes, with their type (for the People and Characters tabs)."""
    ids = list(dict.fromkeys(volume_ids))
    rows = []
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        rows += cv.db.execute(f"{_volume_select(cv)} WHERE v.id IN ({','.join('?' * len(chunk))})",
                              chunk).fetchall()
    return _review_volumes(cv, rows)


def _number_key(number) -> float:
    try:
        return float(number)
    except (TypeError, ValueError):
        return float("inf")


def _volume_select(cv: LocalCV) -> str:
    cols = {r[1] for r in cv.db.execute("PRAGMA table_info(cv_volume)")}
    desc_col = "v.description" if "description" in cols else "NULL"
    image_col = "v.image_url" if "image_url" in cols else "NULL"
    return f"""SELECT v.id, v.name, v.start_year, v.count_of_issues, p.name, {desc_col}, {image_col}
               FROM cv_volume v LEFT JOIN cv_publisher p ON p.id = v.publisher_id"""


def _review_volumes(cv: LocalCV, rows) -> list[ReviewVolume]:
    ids = [r[0] for r in rows]
    # Each volume's first issue (earliest cover date, then lowest number): its date, and
    # its title and description, which the type rules look at. One light pass over the
    # issues finds them; only those issues' descriptions are read.
    best: dict[int, tuple] = {}
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        q = ",".join("?" * len(chunk))
        for vid, iid, cover, number in cv.db.execute(
                f"SELECT volume_id, id, cover_date, issue_number FROM cv_issue WHERE volume_id IN ({q})", chunk):
            key = (str(cover) if cover else "9999", _number_key(number), iid)
            if vid not in best or key < best[vid]:
                best[vid] = key
    first_dates = {vid: key[0] for vid, key in best.items() if key[0] != "9999"}
    first_issue: dict[int, tuple[str, str | None]] = {}
    issue_cols = {r[1] for r in cv.db.execute("PRAGMA table_info(cv_issue)")}
    idesc_col = "description" if "description" in issue_cols else "NULL"
    by_issue = {key[2]: vid for vid, key in best.items()}
    issue_ids = list(by_issue)
    for start in range(0, len(issue_ids), 500):
        chunk = issue_ids[start:start + 500]
        q = ",".join("?" * len(chunk))
        for iid, iname, idesc in cv.db.execute(
                f"SELECT id, name, {idesc_col} FROM cv_issue WHERE id IN ({q})", chunk):
            first_issue[by_issue[iid]] = (iname or "", idesc)
    this_year = date.today().year
    out = []
    for vid, name, start, count, pub, desc, image in rows:
        start_year, n = _int(start), _int(count) or 0
        out.append(ReviewVolume(
            vid, name or "", start_year, pub or "", n,
            classify(name, desc, n, start_year, *first_issue.get(vid, (None, None)), this_year=this_year),
            str(first_dates[vid]) if first_dates.get(vid) else None, image or None))
    out.sort(key=lambda v: (v.start_year or 0, v.first_cover_date or "", v.name))
    return out


@dataclass
class YearSummary:
    year: int
    total: int
    in_mylar: int

    @property
    def missing(self) -> int:
        return self.total - self.in_mylar


def summarize(volumes: list[ReviewVolume], in_mylar: set[int] | None) -> list[YearSummary]:
    """Per start year: how many volumes, and how many you have in Mylar."""
    total: dict[int, int] = defaultdict(int)
    have: dict[int, int] = defaultdict(int)
    for v in volumes:
        if v.start_year is None:
            continue
        total[v.start_year] += 1
        if in_mylar and v.id in in_mylar:
            have[v.start_year] += 1
    return [YearSummary(y, total[y], have[y]) for y in sorted(total)]
