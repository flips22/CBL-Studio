"""Read and write .cbl reading lists.

Output matches the layout used in the CBL-ReadingLists repo: one element per
line, no indentation, and NumIssues counted after duplicates are removed.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

from .models import Book, ReadingList

XSD = "http://www.w3.org/2001/XMLSchema"
XSI = "http://www.w3.org/2001/XMLSchema-instance"


def _int(v: str | None) -> int | None:
    try:
        return int(v) if v not in (None, "") else None
    except ValueError:
        return None


def read_cbl(path: Path) -> ReadingList:
    root = ET.parse(path).getroot()
    name = (root.findtext("Name") or Path(path).stem).strip()
    books = []
    for b in root.iter("Book"):
        db = b.find("Database")
        books.append(
            Book(
                series=b.get("Series", ""),
                number=b.get("Number", ""),
                volume=b.get("Volume", ""),
                year=b.get("Year", ""),
                series_id=_int(db.get("Series")) if db is not None else None,
                issue_id=_int(db.get("Issue")) if db is not None else None,
            )
        )
    return ReadingList(name, books)


def dedupe(books: list[Book]) -> tuple[list[Book], list[Book]]:
    """Drop repeated issue IDs, keeping the first. Returns (kept, removed)."""
    seen: set[int] = set()
    kept, removed = [], []
    for b in books:
        if b.issue_id and b.issue_id in seen:
            removed.append(b)
            continue
        if b.issue_id:
            seen.add(b.issue_id)
        kept.append(b)
    return kept, removed


def to_xml(rl: ReadingList) -> str:
    books, _ = dedupe(rl.books)
    root = ET.Element("ReadingList", {"xmlns:xsd": XSD, "xmlns:xsi": XSI})
    ET.SubElement(root, "Name").text = rl.name
    ET.SubElement(root, "NumIssues").text = str(len(books))
    books_el = ET.SubElement(root, "Books")
    for b in books:
        el = ET.SubElement(books_el, "Book", {"Series": b.series, "Number": b.number, "Volume": b.volume, "Year": b.year})
        if b.series_id or b.issue_id:
            ET.SubElement(el, "Database", {"Name": "cv", "Series": str(b.series_id or ""), "Issue": str(b.issue_id or "")})
    ET.SubElement(root, "Matchers")
    ET.indent(root, space="")
    return '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def write_cbl(rl: ReadingList, path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(to_xml(rl), encoding="utf-8")
    return path


_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                     *(f"LPT{i}" for i in range(1, 10))}
MAX_NAME_BYTES = 180  # well under the 255-byte limit of Windows, macOS and Linux file systems


def safe_filename(name: str) -> str:
    """A list name that works as a file name on Windows, macOS and Linux.

    ":" "/" "\\" and "|" become "-" (as in CBL-ReadingLists: "Superman- Doomed"),
    < > " ? * and control characters are dropped, trailing dots and spaces are
    trimmed (Windows), reserved Windows names get a "_", and very long names are
    shortened.
    """
    out = re.sub(r"[:/\\|]", "-", str(name))
    out = re.sub(r'[<>"?*\x00-\x1f\x7f]', "", out)
    out = " ".join(out.split()).strip(" .")
    if not out:
        return "Reading List"
    if out.split(".")[0].upper() in _WINDOWS_RESERVED:
        out += "_"
    while len(out.encode("utf-8")) > MAX_NAME_BYTES:
        out = out[:-1]
    return out.rstrip(" .")
