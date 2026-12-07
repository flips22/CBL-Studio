"""What changed between two versions of a CBL: for the notes of a pull request that fixes one.

Books are told apart by their ComicVine issue id (or series, volume and number when a
book has none). A book whose id changed but whose series and number didn't is a new
match for the same issue, not one removed and one added.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass

SHOW = 25  # lines shown per kind of change before "…and N more"


@dataclass(frozen=True)
class Book:
    series: str
    number: str
    volume: str
    year: str
    issue_id: str
    series_id: str

    @property
    def key(self) -> tuple:
        return ("cv", self.issue_id) if self.issue_id else ("name", self.series.lower(), self.volume, self.number)

    @property
    def same_issue(self) -> tuple:
        """Series name and number: the issue the line means, whichever volume it was matched to."""
        return self.series.strip().lower(), self.number.strip().lower()

    def label(self) -> str:
        vol = f" ({self.volume})" if self.volume else ""
        return f"{self.series}{vol} #{self.number}"


def read_books(xml: str) -> tuple[str, list[Book]]:
    """A CBL's name and books. Raises ValueError on a file that isn't a CBL."""
    try:
        root = ET.fromstring(xml.lstrip("﻿").encode("utf-8"))
    except ET.ParseError as e:
        raise ValueError(f"not a CBL: {e}") from e
    books = []
    for el in root.iter("Book"):
        db = next((d for d in el.iter("Database") if (d.get("Name") or "cv").lower() == "cv"), None)
        books.append(Book(el.get("Series", ""), el.get("Number", ""), el.get("Volume", ""), el.get("Year", ""),
                          (db.get("Issue") or "").strip() if db is not None else "",
                          (db.get("Series") or "").strip() if db is not None else ""))
    return (root.findtext("Name") or "").strip(), books


def _moved(positions: list[int]) -> int:
    """How many books changed place: those outside the longest run kept in order."""
    tails: list[int] = []
    for p in positions:
        i = bisect_left(tails, p)
        tails[i:i + 1] = [p]
    return len(positions) - len(tails)


def _capped(lines: list[str]) -> list[str]:
    return lines[:SHOW] + ([f"…and {len(lines) - SHOW} more"] if len(lines) > SHOW else [])


def cbl_changes(old_xml: str, new_xml: str) -> list[str]:
    """Markdown bullet lines saying what changed from `old_xml` to `new_xml`; [] if nothing did."""
    try:
        old_name, old = read_books(old_xml)
        new_name, new = read_books(new_xml)
    except ValueError:
        return []
    out = []
    if old_name and new_name and old_name != new_name:
        out.append(f"- Name: “{old_name}” → “{new_name}”")
    if len(old) != len(new):
        out.append(f"- Issues: {len(old)} → {len(new)}")

    new_keys = {b.key for b in new}
    old_keys = {b.key for b in old}
    gone = [b for b in old if b.key not in new_keys]
    came = [b for b in new if b.key not in old_keys]

    # The same issue (series and number) matched differently: a fix, not a remove + add.
    rematched = []
    waiting: dict[tuple, list[Book]] = {}
    for b in gone:
        waiting.setdefault(b.same_issue, []).append(b)
    added = []
    for b in came:
        if waiting.get(b.same_issue):
            a = waiting[b.same_issue].pop(0)
            what = []
            if a.volume != b.volume:
                what.append(f"volume {a.volume or '?'} → {b.volume or '?'}")
            if a.issue_id != b.issue_id:
                what.append(f"ComicVine issue {a.issue_id or 'none'} → {b.issue_id or 'none'}")
            rematched.append(f"  - {b.series} #{b.number}: {', '.join(what) or 'details'}")
        else:
            added.append(b)
    removed = [b for left in waiting.values() for b in left]

    pos: dict[tuple, int] = {}
    for i, b in enumerate(new):
        pos.setdefault(b.key, i)
    if added:
        out.append(f"- Added ({len(added)}):")
        out += _capped([f"  - {b.label()} (at {pos[b.key] + 1})" for b in added])
    if removed:
        out.append(f"- Removed ({len(removed)}):")
        out += _capped([f"  - {b.label()}" for b in removed])
    if rematched:
        out.append(f"- Matched to a different ComicVine issue ({len(rematched)}):")
        out += _capped(rematched)

    # A book listed more times than before (or fewer) is a duplicate added or taken out.
    old_n, new_n = Counter(b.key for b in old), Counter(b.key for b in new)
    label = {b.key: b.label() for b in old + new}
    dropped = [f"  - {label[k]}" + (f" (×{old_n[k] - new_n[k]})" if old_n[k] - new_n[k] > 1 else "")
               for k in old_n if new_n.get(k) and old_n[k] > new_n[k]]
    doubled = [f"  - {label[k]}" for k in new_n if old_n.get(k) and new_n[k] > old_n[k]]
    if dropped:
        out.append(f"- Duplicates taken out ({len(dropped)}):")
        out += _capped(dropped)
    if doubled:
        out.append(f"- Listed again ({len(doubled)}):")
        out += _capped(doubled)

    kept_old = list(dict.fromkeys(b.key for b in old if b.key in new_keys))  # first time each is listed
    moved = _moved([pos[k] for k in kept_old])
    if moved:
        out.append(f"- Reordered: {moved} issue{'s' if moved != 1 else ''} moved to a new place")

    # Same issue id, but its written details changed (series name, volume, year).
    old_by = {b.key: b for b in old}
    relabelled = [f"  - {old_by[b.key].label()} → {b.label()}" for b in new
                  if b.key in old_by and b.issue_id and (old_by[b.key].series, old_by[b.key].volume,
                                                          old_by[b.key].number) != (b.series, b.volume, b.number)]
    if relabelled:
        out.append(f"- Series name, volume or number corrected ({len(relabelled)}):")
        out += _capped(relabelled)
    return out


@dataclass
class CompareRow:
    """One line of a side-by-side comparison. `status` is same, changed (the same issue
    matched differently), removed (only in the first), added (only in the second), or
    moved (in both, at another place: shown where it left and where it arrived)."""
    status: str
    old: Book | None
    new: Book | None
    old_pos: int | None  # 1-based place in each file
    new_pos: int | None


def compare_rows(old: list[Book], new: list[Book]) -> list[CompareRow]:
    """The two lists of books lined up, in order, so the differences can be read down."""
    from difflib import SequenceMatcher

    old_keys = {b.key for b in old}
    new_keys = {b.key for b in new}
    rows: list[CompareRow] = []

    def gone(i):
        b = old[i]
        rows.append(CompareRow("moved" if b.key in new_keys else "removed", b, None, i + 1, None))

    def came(j):
        b = new[j]
        rows.append(CompareRow("moved" if b.key in old_keys else "added", None, b, None, j + 1))

    sm = SequenceMatcher(None, [b.key for b in old], [b.key for b in new], autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            rows += [CompareRow("same", old[i], new[j], i + 1, j + 1) for i, j in zip(range(i1, i2), range(j1, j2))]
            continue
        i, j = i1, j1
        while i < i2 and j < j2:  # side by side while both have lines here
            a, b = old[i], new[j]
            if a.same_issue == b.same_issue and a.key not in new_keys and b.key not in old_keys:
                rows.append(CompareRow("changed", a, b, i + 1, j + 1))
                i, j = i + 1, j + 1
            elif a.key in new_keys or a.same_issue not in {x.same_issue for x in new[j:j2]}:
                gone(i)
                i += 1
            else:
                came(j)
                j += 1
        for k in range(i, i2):
            gone(k)
        for k in range(j, j2):
            came(k)
    return rows
