"""Swap a row (usually a trade paperback) for the individual issues it collects.

ComicVine descriptions say what a collected edition contains, in free text:
    'A trade paperback reprinting "Avengers" vol. 1 #167-168 and 170-177.'
`collected_issue_lines` turns that into lines the parser understands:
    'Avengers Vol. 1 #167-168, 170-177'
They are only a suggestion: the review screen shows them for editing.

`apply_replacements` swaps lines you replaced before, so a list with
"Avengers: The Korvac Saga TPB (1991) #1" gets the issues instead, every time.
"""

from __future__ import annotations

import html
import re

from .models import ParsedLine, ParsedList
from .parsers import parse_text

_KEYWORD_RE = re.compile(r"\b(?:collect(?:s|ing|ed)?|reprint(?:s|ing|ed)?|contain(?:s|ing|ed)?)\b", re.I)
# "#167-168 and 170-177", "#1, 3, 5-7", "#635.1": an issue list after a "#".
_SPEC_RE = re.compile(
    r"#\s*[\d.]+[a-z]?(?:\s*[-–]\s*#?\s*\d+)?"
    r"(?:\s*(?:,|&|\band\b)\s*#?\s*[\d.]+[a-z]?(?:\s*[-–]\s*#?\s*\d+)?)*", re.I)
# Words between one series and the next: ", and material from Spider-Man Unlimited #7"
_LEAD_RE = re.compile(r"^(?:[\s,;:&(]|\band\b|\bthe\s+issues\b|\bissues\b|\bstories\b|\bmaterial\b|\bfrom\b|\bof\b)+",
                      re.I)
MAX_SERIES_WORDS = 8


def _plain(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html.unescape(text or ""))
    return " ".join(text.replace("’", "'").replace("“", '"').replace("”", '"').split())


def collected_issue_lines(description: str) -> list[str]:
    """Issue lines from a collected edition's description, or [] if none are found."""
    text = _plain(description)
    m = _KEYWORD_RE.search(text)
    if not m:
        return []
    text = text[m.end():]
    lines: list[str] = []
    pos = 0
    for spec in _SPEC_RE.finditer(text):
        series = text[pos:spec.start()]
        pos = spec.end()
        series = _LEAD_RE.sub("", series).strip(' "\'.:')
        series = re.sub(r"\s+(?:vol(?:ume)?\.?)\s*(\d+)\s*$", r" Vol. \1", series, flags=re.I)
        if not series or len(series.split()) > MAX_SERIES_WORDS:
            if lines:
                break  # past the list of contents
            continue
        numbers = re.sub(r"\s*\band\b\s*|\s*&\s*", ", ", spec.group().lstrip("#"))
        numbers = re.sub(r"\s*,\s*", ", ", re.sub(r"\s*[-–]\s*#?\s*", "-", numbers)).strip(" ,.")
        lines.append(f"{series.replace('\"', '')} #{numbers}")
    return lines


def replacement_lines(text: str, note: str = "") -> list[ParsedLine]:
    """Parse the replacement text you typed into issue lines (other lines are ignored)."""
    out: list[ParsedLine] = []
    for pl in parse_text(text).lists:
        for line in pl.lines:
            if line.kind == "issue":
                line.note = note
                out.append(line)
    return out


def apply_replacements(pl: ParsedList, learned) -> ParsedList:
    """Swap lines that were replaced before (see LearnedDB.save_replacement)."""
    if learned is None:
        return pl
    new_lines: list[ParsedLine] = []
    changed = False
    for line in pl.lines:
        if line.kind == "issue" and len(line.numbers) == 1:
            text = learned.replacement_for(line.series, line.year, line.numbers[0])
            if text:
                new_lines.extend(replacement_lines(text, note=f"replaces {_label(line)}"))
                changed = True
                continue
        new_lines.append(line)
    if not changed:
        return pl
    return ParsedList(pl.title, pl.part, new_lines, pl.optional)


def _label(line: ParsedLine) -> str:
    return f"{line.series}{f' ({line.year})' if line.year else ''} #{line.numbers[0]}"
