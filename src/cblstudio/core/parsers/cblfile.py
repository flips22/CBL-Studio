"""A .cbl file as a starting point: its books become issue lines that keep their
ComicVine ids, so the list opens matched exactly as it was, ready to edit."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from ..models import ImportResult, ParsedLine, ParsedList
from ..normalize import norm_issue


class CBLError(Exception):
    pass


def _int(text: str | None) -> int | None:
    try:
        return int(str(text).strip())
    except (TypeError, ValueError):
        return None


def parse_cbl(text: str, filename: str = "") -> ImportResult:
    """Read a .cbl file's text into one list named after its <Name>."""
    try:
        root = ET.fromstring(text.lstrip("\ufeff"))
    except ET.ParseError as e:
        raise CBLError(f"That isn't a CBL file this app can read: {e}") from e
    stem = filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].removesuffix(".cbl").removesuffix(".CBL")
    title = (root.findtext("Name") or stem or "Reading List").strip()
    lines = []
    for b in root.iter("Book"):
        series, number = (b.get("Series") or "").strip(), (b.get("Number") or "").strip()
        volume, year = _int(b.get("Volume")), _int(b.get("Year"))
        db = b.find("Database")
        vid = _int(db.get("Series")) if db is not None else None
        iid = _int(db.get("Issue")) if db is not None else None
        text_line = f"{series}{f' ({volume})' if volume else ''} #{number}"
        if not series or not number:
            lines.append(ParsedLine(text_line, "skipped", "book without a series or number"))
            continue
        lines.append(ParsedLine(text_line, "issue", series=series, year=volume, numbers=[norm_issue(number)],
                                issue_year=year, volume_id=vid, issue_id=iid))
    if not any(l.kind == "issue" for l in lines):
        raise CBLError("That CBL file has no books in it.")
    return ImportResult(title=title, lists=[ParsedList(title=title, lines=lines, source_file=stem, original=text)],
                        preamble=[], source="cbl")


def parse_cbls(files: list[tuple[str, str]]) -> ImportResult:
    """Several .cbl files ((file name, text) each), one list per file, in the order given."""
    if not files:
        raise CBLError("Choose a CBL file first")
    lists = []
    for filename, text in files:
        try:
            lists += parse_cbl(text, filename).lists
        except CBLError as e:
            raise CBLError(f"{filename}: {e}" if filename and len(files) > 1 else str(e)) from e
    title = lists[0].title if len(lists) == 1 else f"{len(lists)} CBL files"
    return ImportResult(title=title, lists=lists, preamble=[], source="cbl")
