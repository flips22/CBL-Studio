"""Measure matching accuracy against lists that are already verified.

For each .cbl: rebuild the text a user would paste ("Series #1, #2, #3"), run it
through the parser and matcher, and compare the issue IDs with the real ones.
With `holdout`, the learned matches from that same file are hidden, so the
benchmark doesn't grade a list against its own answers.
"""

from __future__ import annotations

import csv
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .cbl import read_cbl
from .matcher import OK, Matcher
from .models import Book
from .parsers import parse_text


@dataclass
class FileResult:
    path: Path
    total: int
    correct: int = 0
    wrong: int = 0
    unmatched: int = 0
    confident_wrong: int = 0  # marked green but wrong: the costly mistakes
    parse_error: str = ""


@dataclass
class BenchmarkResult:
    files: list[FileResult] = field(default_factory=list)
    mistakes: list[dict] = field(default_factory=list)

    def totals(self) -> dict[str, int]:
        keys = ["total", "correct", "wrong", "unmatched", "confident_wrong"]
        return {k: sum(getattr(f, k) for f in self.files) for k in keys}

    def summary(self) -> str:
        t = self.totals()
        n = t["total"] or 1
        bad = sum(1 for f in self.files if f.parse_error)
        return (
            f"{len(self.files)} lists, {t['total']} issues\n"
            f"  correct:            {t['correct']:>7}  ({t['correct'] / n:.1%})\n"
            f"  wrong:              {t['wrong']:>7}  ({t['wrong'] / n:.1%})\n"
            f"    wrong but green:  {t['confident_wrong']:>7}  ({t['confident_wrong'] / n:.1%})\n"
            f"  unmatched:          {t['unmatched']:>7}  ({t['unmatched'] / n:.1%})\n"
            f"  lists that failed to parse: {bad}"
        )


def books_to_text(books: list[Book], with_years: bool = True) -> str:
    """Group consecutive issues of the same volume into one pasted line.

    The key includes the ComicVine series ID, because some CBLs label several
    volumes with one name (legacy-numbered Captain America issues spread across
    "Captain America and Hawkeye", "... and Iron Man", and so on).
    """
    lines: list[str] = []
    prev_key = None
    for b in books:
        key = (b.series, b.volume, b.series_id)
        if key == prev_key:
            lines[-1] += f", #{b.number}"
        else:
            year = f" ({b.volume})" if with_years and b.volume.isdigit() else ""
            lines.append(f"{b.series}{year} #{b.number}")
        prev_key = key
    return "\n".join(lines)


def year_range(books: list[Book]) -> tuple[int, int] | None:
    years = [int(b.year) for b in books if b.year.isdigit() and int(b.year) > 0]
    return (min(years), max(years)) if years else None


def run(cbl_dir: Path, matcher: Matcher, with_years: bool = True, holdout: bool = True,
        limit: int | None = None, progress: Callable[[int, Path], None] | None = None) -> BenchmarkResult:
    result = BenchmarkResult()
    paths = sorted(Path(cbl_dir).rglob("*.cbl"))[:limit]
    for n, path in enumerate(paths, 1):
        if progress:
            progress(n, path)
        try:
            books = [b for b in read_cbl(path).books if b.issue_id]
        except Exception as e:
            result.files.append(FileResult(path, 0, parse_error=f"unreadable CBL: {e}"))
            continue
        fr = FileResult(path, len(books))
        result.files.append(fr)
        if not books:
            continue
        parsed = parse_text(books_to_text(books, with_years), title=path.stem)
        entries = [e for pl in parsed.lists for e in pl.entries]
        if len(entries) != len(books) or len(parsed.lists) != 1:
            fr.parse_error = f"parsed {len(entries)} issues in {len(parsed.lists)} lists, expected {len(books)}"
            fr.unmatched = len(books)
            continue
        lm = matcher.match_list(parsed.lists[0], year_range(books), exclude_source=path.stem if holdout else None)
        for book, row in zip(books, lm.rows):
            got = row.issue.id if row.issue else None
            if got == book.issue_id:
                fr.correct += 1
                continue
            if got is None:
                fr.unmatched += 1
            else:
                fr.wrong += 1
                if row.status == OK:
                    fr.confident_wrong += 1
            cand = row.group.chosen
            result.mistakes.append({
                "list": path.stem,
                "line": row.entry.line,
                "issue": row.entry.number,
                "expected_series_id": book.series_id,
                "expected_issue_id": book.issue_id,
                "got_series_id": cand.volume.id if cand else "",
                "got_series": f"{cand.volume.name} ({cand.volume.start_year})" if cand else "",
                "got_issue_id": got or "",
                "status": row.status,
                "score": cand.score if cand else "",
                "why": "; ".join(cand.reasons) if cand else "",
            })
    return result


def write_mistakes(result: BenchmarkResult, path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = ["list", "line", "issue", "expected_series_id", "expected_issue_id", "got_series_id",
              "got_series", "got_issue_id", "status", "score", "why"]
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(result.mistakes)
    return path
