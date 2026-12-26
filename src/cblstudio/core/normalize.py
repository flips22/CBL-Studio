"""Text clean-up shared by the parsers, the matcher and the search index.

Series names are compared in a normalized form so that "The Spectacular
Spider-Man", "Spectacular Spider-Man" and "SPECTACULAR SPIDER MAN" all match.
"""

from __future__ import annotations

import html
import re
import unicodedata

_DASHES = dict.fromkeys(map(ord, "‐‑‒–—―−"), "-")
_QUOTES = {ord("‘"): "'", ord("’"): "'", ord("“"): '"', ord("”"): '"'}
STOP_WORDS = {"the", "and"}

_VOLUME_RE = re.compile(r"[\s,]*\b(?:vol(?:ume)?\.?\s*|v)(\d+)\b", re.I)
# "251-254Written by" still reads 251-254; "1 to #5" (Comic Book Herald) and "1 thru 5" too
_RANGE_RE = re.compile(r"^(-?\d+)\s*(?:-|\bto\b|\bthru\b|\bthrough\b)\s*#?\s*(\d+)(?!\d)", re.I)
# 1 1/2, 1½, ½, 1/2, 12, 0.1, 1.MU (mixed fractions first, so "1 1/2" isn't read as "1")
_NUMBER_TOKEN_RE = re.compile(r"^(-?\d+\s+[13]/[24](?!\d)|-?\d*[¼½¾]|-?\d+/\d+|-?\d+(?:\.\w+)?)")
_WORD_TOKEN_RE = re.compile(r"^([A-Za-z]+\d*)\b")  # Alpha, AU: only right after a "#"
_SPLIT_RE = re.compile(r"\s*(?:,|;|&|\band\b)\s*", re.I)


def clean_text(s: str) -> str:
    """Normalize HTML entities ("&amp;" in text copied from a page), dashes, curly quotes
    and non-breaking spaces."""
    return html.unescape(str(s)).translate(_DASHES).translate(_QUOTES).replace("\xa0", " ").strip()


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def norm_name(name: str) -> str:
    """Comparable form of a series name: lower case, no punctuation, no "the"/"and"."""
    s = strip_accents(clean_text(name)).lower().replace("&", " and ")
    s = re.sub(r"[.']", "", s)  # G.O.D.S. -> gods, Doom's -> dooms
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(w for w in s.split() if w not in STOP_WORDS)


_SERIES_MARK_RE = re.compile(
    r"[\s,]*\(?\b(\d{1,2}(?:st|nd|rd|th)\s+(?:(?:limited|mini)[\s-]*)?series|(?:limited|mini)[\s-]*series)\b\)?", re.I)


def strip_series_mark(name: str) -> tuple[str, str]:
    """Remove a "2nd Series" or "Limited Series" marker (Comics Back Issues), which
    ComicVine doesn't have in its names. Returns (name, "2nd series")."""
    m = _SERIES_MARK_RE.search(name)
    if not m or not name[: m.start()].strip():
        return name.strip(), ""
    mark = " ".join(m.group(1).lower().replace("-", " ").split())
    return (name[: m.start()] + name[m.end():]).strip(" ,-"), mark


def strip_volume(name: str) -> tuple[str, int | None]:
    """Remove a "Vol. 2" / "Volume 2" / "v2" marker. Returns (name, volume number)."""
    m = _VOLUME_RE.search(name)
    if not m:
        return name.strip(), None
    return (name[: m.start()] + name[m.end():]).strip(" ,-"), int(m.group(1))


_FRACTIONS = {"½": "5", "1/2": "5", "¼": "25", "1/4": "25", "¾": "75", "3/4": "75"}
_FRACTION_RE = re.compile(r"(-?)(\d*)\s*(½|¼|¾|1/2|1/4|3/4)")


def norm_issue(number: str) -> str:
    """Comparable form of an issue number: "001" -> "1", "1.0" -> "1", "1.MU" -> "1.mu".

    Fractions become decimals, so "1½", "1 1/2" and "1.5" are the same issue, and so are
    "½", "1/2" and "0.5". (ComicVine stores Avengers #1½ as "1½"; lists often write 1.5.)
    Only halves and quarters: other slashes ("1/12") are left as they are.
    """
    s = clean_text(number).lstrip("#").strip()
    f = _FRACTION_RE.fullmatch(s)
    if f:
        sign, whole, frac = f.groups()
        s = f"{sign}{whole or '0'}.{_FRACTIONS[frac]}"
    m = re.fullmatch(r"(-?)(\d+)(?:\.(\d+))?", s)
    if m:
        sign, whole, frac = m.groups()
        whole = whole.lstrip("0") or "0"
        frac = (frac or "").rstrip("0")
        return f"{sign}{whole}" + (f".{frac}" if frac else "")
    return s.casefold()


def expand_issue_spec(spec: str) -> list[str]:
    """Turn "1 - #5, 7, 9-10" into ["1", "2", "3", "4", "5", "7", "9", "10"].

    Stops at the first piece that isn't an issue number, so credits run on after
    the number ("#1 (Part 1) Written by Joe Kelly, Al Ewing, and Charles Soule")
    don't turn into issues called "Al" and "Charles".
    """
    out: list[str] = []
    for i, piece in enumerate(_SPLIT_RE.split(clean_text(spec))):
        piece = piece.strip()
        if not piece:
            continue
        hashed = i == 0 or piece.startswith("#")  # the first piece follows the line's "#"
        piece = piece.lstrip("#").strip()
        m = _RANGE_RE.match(piece)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a <= b <= a + 999:
                out.extend(str(n) for n in range(a, b + 1))
                continue
        m = _NUMBER_TOKEN_RE.match(piece) or (hashed and _WORD_TOKEN_RE.match(piece))
        if not m:
            break
        tok = m.group(1).rstrip(".")
        if tok:
            out.append(norm_issue(tok))
    return out


def title_case(s: str) -> str:
    """Title-case an ALL CAPS heading, keeping small words lower case."""
    if s != s.upper():
        return s
    small = {"a", "an", "and", "of", "the", "to", "in", "on", "for", "at", "by", "or"}
    words = s.lower().split()
    return " ".join(w if i and w in small else w[:1].upper() + w[1:] for i, w in enumerate(words))
