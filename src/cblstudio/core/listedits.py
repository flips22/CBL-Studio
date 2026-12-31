"""Your edits to a list (deleted and added rows), saved so they come back next time.

Each list gets a key: the page address it came from (or, for pasted text and saved
HTML files, a fingerprint of its issues), its part and its title. Edits are saved in
learned.db in the order you made them and replayed after the list is matched again:

    delete  <row>          strike the row out
    restore <row>          bring it back (a delete followed by a restore cancels out)
    add     <row> <text>   match `text` and put the rows after <row> ("" = the top)
    sort    "" <how>       sort by "cover" or "publish" date, or back to the list's order
    move    <row> <after>  move the row to just after row <after> ("" = the top)
    match   <row> <volume> use this ComicVine volume for the row (a pick for only some rows)

A row is named by its series, start year, issue number and which occurrence of that
issue it is, so the names stay the same when the list is matched again. An edit
whose row isn't in the list any more (the page changed) is skipped and counted.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from typing import Callable
from urllib.parse import urlsplit, urlunsplit

from .matcher import Candidate, GroupMatch, ListMatch, apply_to_rows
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


def _move_after(lm: ListMatch, idx: int, anchor_of: Callable[[], int | None]) -> int | None:
    """Move row `idx` to just after the row `anchor_of()` names (None = the top), with the
    anchor looked up while the moved row is out of the way (put last), so a move gives the
    same names when it is made and when it is replayed. Returns its new position, or None
    (nothing moved) if the anchor isn't there."""
    n = len(lm.rows)
    lm.reorder([i for i in range(n) if i != idx] + [idx])
    try:
        at = anchor_of()
    except LookupError:
        lm.reorder([n - 1 if i == idx else (i if i < idx else i - 1) for i in range(n)])  # put it back
        return None
    to = 0 if at is None else at + 1
    lm.reorder(list(range(to)) + [n - 1] + list(range(to, n - 1)))
    rows = lm.rows
    if rows[to].seq is not None:  # a sorted list: keep the move when it goes back to its own order
        before = rows[to - 1].seq if to > 0 and rows[to - 1].seq is not None else None
        after = rows[to + 1].seq if to + 1 < n and rows[to + 1].seq is not None else None
        if before is not None and after is not None:
            rows[to].seq = (before + after) / 2
        elif before is not None:
            rows[to].seq = before + 1e-6
        elif after is not None:
            rows[to].seq = after - 1e-6
    return to


def move_row(lm: ListMatch, idx: int, position: int) -> tuple[int, str, str]:
    """Move row `idx` so it becomes row `position` (0-based, clamped to the list).
    Returns (its new position, the moved row's name, the name of the row it now follows
    or TOP), the last two for the saved "move" edit."""
    rid = row_id(lm, idx)
    to = max(0, min(position, len(lm.rows) - 1))
    anchor = [TOP]

    def name_anchor() -> int | None:
        if to == 0:
            return None
        anchor[0] = row_id(lm, to - 1)
        return to - 1

    new = _move_after(lm, idx, name_anchor)
    return new, rid, anchor[0]


def apply_edits(lm: ListMatch, edits: list[tuple[str, str, str]],
                match_lines: Callable[[str], ListMatch],
                find_volume: Callable[[GroupMatch, int], Candidate | None] = lambda g, v: None) -> tuple[int, int]:
    """Replay saved edits (kind, row, text) on a freshly matched list.

    `match_lines` matches the text of an added line; `find_volume` looks up a picked volume
    that isn't among a row's candidates. Returns (applied, skipped).
    """
    applied = skipped = 0
    picks: list[int] = []  # rows of one pick, saved row by row: applied together, as they were made
    for n, (kind, rid, text) in enumerate(edits):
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
        elif kind == "move":
            at = find_row(lm, rid)
            if at is None:
                skipped += 1
                continue

            def find_anchor(after=text) -> int | None:
                if after == TOP:
                    return None
                i = find_row(lm, after)
                if i is None:
                    raise LookupError(after)
                return i

            if _move_after(lm, at, find_anchor) is None:
                skipped += 1
                continue
            applied += 1
        elif kind == "match":
            at = find_row(lm, rid)
            if at is None:
                skipped += 1
            else:
                picks.append(at)
            following = edits[n + 1] if n + 1 < len(edits) else ("", "", "")
            if picks and (following[0], following[2]) != (kind, text):
                group, vid = lm.rows[picks[0]].group, int(text)
                cand = next((c for c in group.candidates if c.volume.id == vid), None) or find_volume(group, vid)
                done = len(apply_to_rows(lm, picks, cand)) if cand else 0
                applied += done
                skipped += len(picks) - done
                picks = []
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
