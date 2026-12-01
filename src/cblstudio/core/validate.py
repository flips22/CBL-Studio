"""Sanity checks for a reading list (from cblSanityChecker.py, plus a few more).

`check` works on a finished ReadingList (a .cbl). `check_list` works on match
results before export, so problems can be fixed in the review screen instead of
turning up later in the corpus report.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .matcher import REVIEW, ListMatch, date_label
from .models import ReadingList

JUMP_MONTHS = 24  # consecutive issues further apart than this are flagged


@dataclass
class RowProblem:
    kind: str  # "unmatched", "unconfirmed", "duplicate", "time_jump", "collected", "no_date"
    row: int  # 0-based row in the ListMatch
    message: str
    severity: str  # "warn": will be written as is, worth a look; "info": FYI; "left_out": not written


@dataclass
class ListReport:
    title: str
    rows: int
    will_write: int
    duplicates_removed: int
    problems: list[RowProblem] = field(default_factory=list)

    def count(self, kind: str) -> int:
        return sum(1 for p in self.problems if p.kind == kind)

    @property
    def clean(self) -> bool:
        return not self.problems


CHECK_LABELS = {
    "unmatched": "No match: left out of the CBL",
    "unconfirmed": "Not confirmed yet (yellow)",
    "out_of_place": "Out of place: dated far from the issues around it",
    "duplicate": "Duplicate issue: only the first is written",
    "time_jump": f"Jumps more than {JUMP_MONTHS // 12} years from the issue before",
    "collected": "Matched to a collected edition (TPB/HC)",
    "no_date": "No cover date on ComicVine",
}


def _month(cover_date: str | None) -> int | None:
    try:
        return int(cover_date[:4]) * 12 + int(cover_date[5:7]) - 1 if cover_date else None
    except (ValueError, IndexError):
        return None


def _span(months: int) -> str:
    y, m = divmod(abs(months), 12)
    parts = [f"{y} yr" if y else "", f"{m} mo" if m else ""]
    return " ".join(p for p in parts if p) or "0 mo"


MAX_OUTLIER_ROWS = 10  # a stretch longer than this is a real change of era, not a mistake


def out_of_place(lm: ListMatch) -> dict[int, str]:
    """Rows dated far from the issues on both sides of them: row -> explanation.

    Matched rows are split into stretches wherever consecutive dates are more than
    JUMP_MONTHS apart. A short stretch is out of place when the stretches before and
    after it agree with each other but not with it, like four Amazing Spider-Man
    (1963) issues between 2026 Venom issues. A whole run of them is caught, not just
    single spikes. At the ends of the list, a stretch of one or two rows that is far
    from a longer stretch next to it is flagged too.
    """
    # Rows you put in place of a collection are older than the issues around them on purpose.
    dated = [(i, m) for i, r in enumerate(lm.rows)
             if r.issue and not r.deleted and not r.entry.note.startswith("replaces")
             and (m := _month(r.issue.cover_date)) is not None]
    stretches: list[list[tuple[int, int]]] = []
    for i, m in dated:
        if stretches and abs(m - stretches[-1][-1][1]) <= JUMP_MONTHS:
            stretches[-1].append((i, m))
        else:
            stretches.append([(i, m)])

    def label(m: int) -> str:
        return f"{['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'][m % 12]} {m // 12}"

    out: dict[int, str] = {}
    flagged: set[int] = set()  # stretch numbers judged out of place

    def flag(k: int, lo: int, hi: int) -> None:
        flagged.add(k)
        for i, m in stretches[k]:
            out[i] = f"dated {label(m)}, but the issues around it are from {label(lo)}" + \
                     (f" to {label(hi)}" if hi != lo else "")

    # Middle stretches first: both sides agree with each other but not with it.
    for k in range(1, len(stretches) - 1):
        s, before, after = stretches[k], stretches[k - 1], stretches[k + 1]
        if len(s) <= MAX_OUTLIER_ROWS and abs(before[-1][1] - after[0][1]) <= JUMP_MONTHS:
            flag(k, min(before[-1][1], after[0][1]), max(before[-1][1], after[0][1]))
    # Then the ends: one or two rows next to a longer stretch that is itself in place.
    last = len(stretches) - 1
    for k, other in ((0, 1), (last, last - 1)):
        if last < 1 or k in flagged or other in flagged:
            continue
        if len(stretches[k]) <= 2 and len(stretches[other]) >= 3:
            m = stretches[other][0][1] if other > k else stretches[other][-1][1]
            flag(k, m, m)
    # Matches the matcher already doubted for the same reason.
    for i, r in enumerate(lm.rows):
        c = r.group.chosen
        if r.issue and not r.deleted and c and c.far_from_neighbors and i not in out:
            out[i] = "dated years away from the confirmed issues around it"
    return out


def check_list(lm: ListMatch, include_review: bool = True) -> ListReport:
    """Everything worth a look before writing this list as a CBL."""
    problems: list[RowProblem] = []
    written: list[int] = []  # rows that will be written, in order
    seen: dict[int, int] = {}
    dupes = 0

    for i, r in enumerate(lm.rows):
        if r.deleted:
            continue  # struck out: not written, nothing to check
        label = f"{r.entry.series} #{r.entry.number}"
        if not r.issue:
            problems.append(RowProblem("unmatched", i, f"{label}: no ComicVine match", "left_out"))
            continue
        if r.status == REVIEW:
            if include_review:
                problems.append(RowProblem("unconfirmed", i, f"{label}: matched but not confirmed", "warn"))
            else:
                problems.append(RowProblem("unconfirmed", i, f"{label}: not confirmed, left out", "left_out"))
                continue
        if r.issue.id in seen:
            dupes += 1
            problems.append(RowProblem("duplicate", i, f"{label}: same issue as row {seen[r.issue.id] + 1}", "info"))
            continue
        seen[r.issue.id] = i
        chosen = r.group.chosen
        if chosen and chosen.collected:
            problems.append(RowProblem("collected", i, f"{label}: {chosen.volume.name} ({chosen.volume.start_year}) "
                                                       "looks like a collected edition", "warn"))
        if not r.issue.cover_date:
            problems.append(RowProblem("no_date", i, f"{label}: no cover date, so date checks skip it", "info"))
        written.append(i)

    prev_row, prev_month = None, None
    for i in written:
        m = _month(lm.rows[i].issue.cover_date)
        if m is None or lm.rows[i].entry.note.startswith("replaces"):
            continue  # rows replacing a collection are older on purpose; don't measure jumps from them
        if prev_month is not None and abs(m - prev_month) > JUMP_MONTHS:
            r = lm.rows[i]
            direction = "back" if m < prev_month else "ahead"
            problems.append(RowProblem(
                "time_jump", i,
                f"{r.entry.series} #{r.entry.number} ({date_label(r.issue.cover_date)}) jumps {direction} "
                f"{_span(m - prev_month)} from row {prev_row + 1} "
                f"({date_label(lm.rows[prev_row].issue.cover_date)})", "warn"))
        prev_row, prev_month = i, m

    written_set = set(written)
    for i, why in out_of_place(lm).items():
        if i in written_set:
            r = lm.rows[i]
            problems.append(RowProblem("out_of_place", i, f"{r.entry.series} #{r.entry.number}: {why}", "warn"))

    problems.sort(key=lambda p: (p.row, p.kind))
    kept = sum(1 for r in lm.rows if not r.deleted)
    return ListReport(lm.title, kept, len(written), dupes, problems)


@dataclass
class Problem:
    kind: str  # "duplicate", "time_jump", "missing_ids", "no_books"
    index: int  # 0-based position in the list, -1 for whole-list problems
    message: str


def check(rl: ReadingList, jump_years: int = 2) -> list[Problem]:
    problems: list[Problem] = []
    if not rl.books:
        return [Problem("no_books", -1, "The list has no issues.")]

    seen: dict[int, int] = {}
    for i, b in enumerate(rl.books):
        label = f"{b.series} ({b.volume}) #{b.number}"
        if not b.issue_id or not b.series_id:
            problems.append(Problem("missing_ids", i, f"{label} has no ComicVine IDs"))
        elif b.issue_id in seen:
            problems.append(Problem("duplicate", i, f"{label} repeats position {seen[b.issue_id] + 1}"))
        else:
            seen[b.issue_id] = i

    prev = None
    for i, b in enumerate(rl.books):
        if not b.year.isdigit():
            continue
        year = int(b.year)
        if prev is not None and abs(year - prev) >= jump_years:
            problems.append(Problem("time_jump", i, f"{b.series} #{b.number} jumps from {prev} to {year}"))
        prev = year
    return problems
