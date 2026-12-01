"""Your edits to a list (deleted and added rows), saved so they come back next time.

Each list gets a key: the page address it came from (or, for pasted text and saved
HTML files, a fingerprint of its issues), its part and its title. Edits are saved in
learned.db in the order you made them and replayed after the list is matched again:

    delete  <row>          strike the row out
    restore <row>          bring it back (a delete followed by a restore cancels out)
    add     <row> <text>   match `text` and put the rows after <row> ("" = the top)
    sort    "" <how>       sort by "cover" or "publish" date, or back to the list's order

A row is named by its series, start year, issue number and which occurrence of that
issue it is, so the names stay the same when the list is matched again. An edit
whose row isn't in the list any more (the page changed) is skipped and counted.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from typing import Callable
from urllib.parse import urlsplit, urlunsplit

from .matcher import ListMatch
from .models import ParsedList
from .normalize import norm_name

TOP = ""  # "add" anchor for the start of the list


def list_key(source: str, pl: ParsedList) -> str:
    """Which saved edits belong to this list."""
    if source.startswith(("http://", "https://")):
        parts = urlsplit(source.strip())
        origin = urlunsplit((parts.scheme, parts.netloc.lower(), parts.path.rstrip("/"), parts.query, ""))
    else:
        # Pasted text and saved files have no address: tell lists apart by their issues.
        text = "\n".join(f"{norm_name(e.series)}|{e.year or 0}|{e.number}" for e in pl.entries)
        origin = f"{source or 'text'}:{hashlib.sha1(text.encode('utf-8')).hexdigest()[:16]}"
    return f"{origin}|{pl.part}|{norm_name(pl.title)}"


def row_id(lm: ListMatch, idx: int) -> str:
    """A name for row `idx` that stays the same when the list is matched again."""
    def ident(i: int) -> tuple:
        e = lm.rows[i].entry
        return norm_name(e.series), e.year or 0, e.number

    me = ident(idx)
    k = sum(1 for i in range(idx) if ident(i) == me)
    return f"{me[0]}|{me[1]}|{me[2]}|{k}"


def find_row(lm: ListMatch, rid: str) -> int | None:
    if rid == TOP:
        return None
    seen: Counter = Counter()
    for i, r in enumerate(lm.rows):
        e = r.entry
        base = f"{norm_name(e.series)}|{e.year or 0}|{e.number}"
        if f"{base}|{seen[base]}" == rid:
            return i
        seen[base] += 1
    return None


def apply_edits(lm: ListMatch, edits: list[tuple[str, str, str]],
                match_lines: Callable[[str], ListMatch]) -> tuple[int, int]:
    """Replay saved edits (kind, row, text) on a freshly matched list.

    `match_lines` matches the text of an added line. Returns (applied, skipped).
    """
    applied = skipped = 0
    for kind, rid, text in edits:
        if kind == "add":
            if rid == TOP:
                pos = 0
            else:
                at = find_row(lm, rid)
                if at is None:
                    skipped += 1
                    continue
                pos = at + 1
            sub = match_lines(text)
            if not sub.rows:
                skipped += 1
                continue
            lm.insert_rows(pos, sub)
            applied += 1
        elif kind == "sort":
            lm.sort_rows(text)
            applied += 1
        elif kind in ("delete", "restore"):
            at = find_row(lm, rid)
            if at is None:
                skipped += 1
                continue
            lm.set_deleted(at, kind == "delete")
            applied += 1
        else:
            skipped += 1
    return applied, skipped
