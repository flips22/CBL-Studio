"""Plain data classes passed between parsers, matcher and exporters."""

from __future__ import annotations

from dataclasses import dataclass, field


# ---------- Parsing ----------

@dataclass
class ParsedLine:
    """One line of the source, and how the parser read it."""

    text: str
    kind: str  # "issue", "heading" or "skipped"
    reason: str = ""  # why a line was skipped, e.g. "image caption"
    series: str = ""
    year: int | None = None  # the series' start year, "(1963)" in "Amazing Spider-Man (1963) #1"
    numbers: list[str] = field(default_factory=list)
    issue_year: int | None = None  # the issue's own year, when the site gives it (Comic Book Reading Orders)
    note: str = ""  # e.g. "replaces Avengers: The Korvac Saga TPB (1991) #1"
    volume_id: int | None = None  # ComicVine ids the source already gives (a CBL file's Database element)
    issue_id: int | None = None
    # "Vol. 2" or "2nd series" after the name: which of the volumes sharing that name. It keeps them apart;
    # the issue's year is what picks the volume, as ComicVine doesn't number volumes.
    series_mark: str = ""
    link: str = ""  # kind "event": the event's own reading-order page (Comic Book Reading Orders)


@dataclass
class IssueRef:
    """A single issue requested by the list, in reading order."""

    series: str
    year: int | None
    number: str
    line: str  # the source line it came from
    issue_year: int | None = None  # the issue's own year, when the site gives it
    note: str = ""  # shown next to the row, e.g. what it replaced
    volume_id: int | None = None  # from a CBL file: keep this volume ...
    issue_id: int | None = None  # ... and this issue, instead of matching by name
    series_mark: str = ""  # "Vol. 2" or "2nd series", when the list says so

    @property
    def label(self) -> str:
        """The series as the list names it: "Damage Control Vol. 2"."""
        return f"{self.series} {self.series_mark}".strip()


@dataclass
class ParsedList:
    title: str
    part: str = ""  # e.g. "3.1" for "Part 3.1: ..."
    lines: list[ParsedLine] = field(default_factory=list)
    # Background reading, "After ...", collected editions: shown, but not matched or
    # exported unless you include them.
    optional: bool = False
    # Read from a CBL file: its file name (without .cbl) and its text as it was, so a fix
    # can replace that file and say what changed.
    source_file: str = ""
    original: str = field(default="", repr=False)

    @property
    def entries(self) -> list[IssueRef]:
        return [
            IssueRef(l.series, l.year, n, l.text, l.issue_year, l.note, l.volume_id, l.issue_id, l.series_mark)
            for l in self.lines
            if l.kind == "issue"
            for n in l.numbers
        ]

    @property
    def issue_count(self) -> int:
        return sum(len(l.numbers) for l in self.lines if l.kind == "issue")


@dataclass
class ImportResult:
    """Everything read from one source (a page, a paste or a file)."""

    title: str
    lists: list[ParsedList]
    preamble: list[ParsedLine] = field(default_factory=list)  # skipped lines outside any list
    source: str = ""
    year_range: tuple[int, int] | None = None  # when the page states it (League of Comic Geeks)
    site: str = ""  # site abbreviation when recognized from the page itself (saved HTML files)


# ---------- ComicVine ----------

@dataclass
class Volume:
    id: int
    name: str
    start_year: int | None
    issue_count: int
    publisher: str
    # Other titles ComicVine knows the volume by: "The Uncanny X-Men" for The X-Men (1963),
    # "Adventure into Fear" for Fear (1970).
    aliases: list[str] = field(default_factory=list)


@dataclass
class CVIssue:
    id: int
    volume_id: int
    number: str  # as ComicVine writes it
    cover_date: str | None  # "YYYY-MM-DD"
    name: str | None = None  # issue title; "TPB" / "HC" marks a collected edition
    image_url: str | None = None  # cover image
    store_date: str | None = None  # "YYYY-MM-DD", when it went on sale; often missing before 2000

    def date(self, kind: str = "cover") -> str | None:
        """The publish (store) date or the cover date. Without a publish date, the cover date."""
        return (self.store_date or self.cover_date) if kind == "publish" else self.cover_date

    @property
    def url(self) -> str:
        return f"https://comicvine.gamespot.com/issue/4000-{self.id}/"

    @property
    def cover_year(self) -> int | None:
        try:
            return int(self.cover_date[:4]) if self.cover_date else None
        except ValueError:
            return None

    @property
    def store_year(self) -> int | None:
        try:
            return int(self.store_date[:4]) if self.store_date else None
        except ValueError:
            return None

    def year_gap(self, year: int) -> int | None:
        """How far a stated year is from this issue's cover or store year, whichever is
        closer (sites give one or the other). None when ComicVine has neither."""
        gaps = [abs(y - year) for y in (self.cover_year, self.store_year) if y]
        return min(gaps) if gaps else None


# ---------- CBL ----------

@dataclass
class Book:
    series: str
    number: str
    volume: str  # series start year, as written in the CBL
    year: str  # cover year
    series_id: int | None = None
    issue_id: int | None = None


@dataclass
class ReadingList:
    name: str
    books: list[Book] = field(default_factory=list)
