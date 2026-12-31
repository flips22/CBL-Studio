"""Match parsed lists to ComicVine volumes and issues.

Rows that share a series name (and year, if given) form a group. Each group gets
a ranked list of candidate volumes with a 0-100 score and the reasons behind it,
so the review screen can show why a match was picked and what the runner-up was.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from ..config import MatchSettings
from .learned import LearnedDB
from .localcv import LocalCV
from .models import Book, CVIssue, IssueRef, ParsedList, ReadingList, Volume
from .normalize import norm_issue, norm_name

# Points per signal. The first pass uses name, issues, year, dates and publisher
# (max 90). Continuity and neighbors are added in a second pass for groups still in
# doubt, and the total is capped at 100.
WEIGHTS = {"name": 30, "issues": 25, "year": 15, "dates": 15, "publisher": 5,
           "learned": 10, "continuity": 10, "neighbors": 10}
COLLECTED_PENALTY = 20
COLLECTED_WINDOW = 24  # months after the collected issues
COLLECTED_LEAD = 3  # cover dates can run a little ahead
# Issue titles ComicVine uses for collected editions.
COLLECTED_NAME_RE = re.compile(
    r"^\s*(?:tpb|hc|trade paperback|hardcover|omnibus|graphic novel|(?:vol(?:ume)?\.?|book)\s*\d+)\b", re.I
)
NEIGHBOR_SLACK = 6  # months either side of the neighboring rows' dates
TIME_JUMP_MONTHS = 36  # beyond the neighbor window, a confident match is doubted again
NEIGHBOR_ONE_SIDE = 9  # months, when only one neighbor is known


def _month(cover_date: str | None) -> int | None:
    """"2025-04-01" -> months since year 0, for date distances."""
    try:
        return int(cover_date[:4]) * 12 + int(cover_date[5:7]) - 1 if cover_date else None
    except (ValueError, IndexError):
        return None


def _window(i: int, anchors: dict[int, int]) -> tuple[int, int] | None:
    """Plausible cover-date window for row i, from the nearest confident rows around it."""
    before = [j for j in anchors if j < i]
    after = [j for j in anchors if j > i]
    prev = anchors[max(before)] if before else None
    nxt = anchors[min(after)] if after else None
    if prev is not None and nxt is not None:
        return min(prev, nxt) - NEIGHBOR_SLACK, max(prev, nxt) + NEIGHBOR_SLACK
    one = prev if prev is not None else nxt
    return None if one is None else (one - NEIGHBOR_ONE_SIDE, one + NEIGHBOR_ONE_SIDE)
MAX_CANDIDATES = 40
LONG_RUN_CANDIDATES = 15  # extra long-running volumes kept when the issue numbers are high

OK, REVIEW, MISS = "ok", "review", "miss"


@dataclass
class Candidate:
    volume: Volume
    score: float
    reasons: list[str]
    issues: dict[str, CVIssue]  # normalized issue number -> issue
    found: int  # how many of the group's issue numbers exist in this volume
    learned_hits: int = 0
    collected: bool = False  # looks like a TPB/HC collecting another volume
    dates_off: bool = False  # every found issue is dated over a year outside the year range
    far_from_neighbors: bool = False  # dated years away from the confident rows around it


@dataclass
class GroupMatch:
    series: str
    year: int | None
    numbers: list[str]
    candidates: list[Candidate] = field(default_factory=list)
    status: str = MISS
    chosen: Candidate | None = None
    member_idxs: list[int] = field(default_factory=list)  # positions in the list's entries
    # Each issue's own year, when the site states it ("(2024)" on Comic Book Reading Orders).
    issue_years: dict[str, int] = field(default_factory=dict)
    auto_split: bool = False  # made by splitting a run across renamed volumes; needs review
    series_mark: str = ""  # "Vol. 2" or "2nd series", when the list says so
    # The list has this name with other marks too ("Damage Control" and "Damage Control Vol. 2").
    mixed: bool = False
    pinned: int | None = None  # the volume a CBL file already gave these rows
    pinned_complete: bool = False  # ... and it has every one of their issues (by id or number)

    @property
    def label(self) -> str:
        """The series as the list names it: "Damage Control Vol. 2"."""
        return f"{self.series} {self.series_mark}".strip()


@dataclass
class RowMatch:
    entry: IssueRef
    group: GroupMatch
    issue: CVIssue | None
    status: str
    deleted: bool = False  # struck out in the app: kept in place, left out of the CBL
    seq: float | None = None  # place in the list's own order, set once the list is sorted by date


@dataclass
class ListMatch:
    title: str
    part: str
    rows: list[RowMatch]
    groups: list[GroupMatch]
    name: str = ""  # file name you typed in the app; empty means use the default
    key: str = ""  # which saved edits belong to it (listedits.list_key)
    parsed: ParsedList | None = None  # what it was matched from, to match it again
    saved_edits: int = 0  # saved edits replayed on it
    skipped_edits: int = 0  # saved edits whose row isn't in the list any more
    # Opened from a CBL file: (its file name, its <Name>). Written under that file name, it
    # keeps its own <Name>, so fixing a file changes only what you changed.
    cbl_file: tuple[str, str] | None = None

    def counts(self) -> dict[str, int]:
        """Rows per status, leaving out deleted rows."""
        c = {OK: 0, REVIEW: 0, MISS: 0}
        for r in self.rows:
            if not r.deleted:
                c[r.status] += 1
        return c

    def deleted_count(self) -> int:
        return sum(1 for r in self.rows if r.deleted)

    def set_deleted(self, idx: int, deleted: bool = True) -> None:
        """Strike a row out (or bring it back). It stays in the list but isn't written."""
        self.rows[idx].deleted = deleted

    def reorder(self, order: list[int]) -> None:
        """Put the rows in a new order: `order` lists the current positions, new order."""
        new_pos = {old: new for new, old in enumerate(order)}
        self.rows = [self.rows[i] for i in order]
        for g in self.groups:
            g.member_idxs = sorted(new_pos[i] for i in g.member_idxs)
        self.groups.sort(key=lambda g: min(g.member_idxs) if g.member_idxs else len(self.rows))

    def sort_rows(self, kind: str) -> None:
        """Sort by "cover" or "publish" date, earliest first, or back to the list's own
        order ("list"). Rows without a date (no match, or ComicVine has none) stay with
        the row above them in the list's own order. Equal dates keep the list's order."""
        if all(r.seq is None for r in self.rows):  # remember the list's own order the first time
            for i, r in enumerate(self.rows):
                r.seq = float(i)
        prev = -1.0
        for r in self.rows:  # (rows that came in some other way go after the row above)
            if r.seq is None:
                r.seq = prev + 1e-6
            prev = r.seq
        by_seq = sorted(range(len(self.rows)), key=lambda i: self.rows[i].seq)
        if kind not in ("cover", "publish"):
            self.reorder(by_seq)
            return
        dates: dict[int, str | None] = {}
        last = None
        for i in by_seq:
            d = self.rows[i].issue.date(kind) if self.rows[i].issue else None
            last = d[:10] if d else last
            dates[i] = last
        first = next((d for d in dates.values() if d), "")
        self.reorder(sorted(by_seq, key=lambda i: (dates[i] or first, self.rows[i].seq)))

    def insert_rows(self, pos: int, sub: "ListMatch") -> list[int]:
        """Put the rows of `sub` (matched separately) before row `pos` (len(rows) adds them
        at the end). Returns the new rows' positions."""
        n = len(sub.rows)
        pos = max(0, min(pos, len(self.rows)))
        for g in self.groups:
            g.member_idxs = [i + n if i >= pos else i for i in g.member_idxs]
        for g in sub.groups:
            g.member_idxs = [i + pos for i in g.member_idxs]
        self.rows[pos:pos] = sub.rows
        self._place(pos, n)
        # Keep the groups roughly in list order: after the group of the row before.
        at = len(self.groups)
        if pos > 0:
            before = self.rows[pos - 1].group
            if before in self.groups:
                at = self.groups.index(before) + 1
        else:
            at = 0
        self.groups[at:at] = sub.groups
        return list(range(pos, pos + n))

    def _place(self, pos: int, n: int) -> None:
        """New rows in a list that has been sorted: in its own order, after the row above."""
        if all(r.seq is None for r in self.rows):
            return
        above = self.rows[pos - 1].seq if pos > 0 else None
        base = above if above is not None else -1.0
        for k in range(n):
            self.rows[pos + k].seq = base + (k + 1) * 1e-6

    def to_reading_list(self, name: str | None = None, include_review: bool = True) -> ReadingList:
        books = []
        for r in self.rows:
            if r.deleted or not r.issue or (r.status == REVIEW and not include_review):
                continue
            vol = r.group.chosen.volume
            books.append(
                Book(
                    series=vol.name,
                    number=r.issue.number,
                    volume=str(vol.start_year or ""),
                    year=str(r.issue.cover_year or ""),
                    series_id=vol.id,
                    issue_id=r.issue.id,
                )
            )
        if self.cbl_file and name and name == self.cbl_file[0] and self.cbl_file[1]:
            name = self.cbl_file[1]
        return ReadingList(name or self.title, books)

    def replace_row(self, idx: int, sub: "ListMatch") -> list[int]:
        """Put the rows of `sub` (matched separately) where row `idx` is, e.g. the issues a
        trade paperback collects in place of the TPB. Returns the new rows' positions."""
        n = len(sub.rows)
        old = self.rows[idx].group
        old.member_idxs = [i for i in old.member_idxs if i != idx]
        shift = n - 1
        for g in self.groups:
            g.member_idxs = [i + shift if i > idx else i for i in g.member_idxs]
        for g in sub.groups:
            g.member_idxs = [i + idx for i in g.member_idxs]
        seq = self.rows[idx].seq
        self.rows[idx:idx + 1] = sub.rows
        if seq is not None:
            for k, r in enumerate(sub.rows):
                r.seq = seq + k * 1e-6
        pos = self.groups.index(old) + 1
        if old.member_idxs:
            old.numbers = _unique_numbers(self.rows, old.member_idxs)
        else:
            self.groups.remove(old)
            pos -= 1
        self.groups[pos:pos] = sub.groups
        return list(range(idx, idx + n))

    def apply_choice(self, group: GroupMatch, cand: Candidate) -> GroupMatch | None:
        """Confirm `cand` for a group's rows, from the review screen.

        Rows whose issue number exists in the volume move to it. If the volume has
        only some of them (a run split across renamed volumes, like legacy-numbered
        Captain America #629-640), those rows become their own group and the rest
        stay open for another pick. Returns the group that now holds the confirmed
        rows, or None if the volume has none of the issue numbers.
        """
        covered = [i for i in group.member_idxs if self.rows[i].entry.number in cand.issues]
        if not covered:
            return None
        rest = [i for i in group.member_idxs if i not in covered]
        others = [c for c in group.candidates if c is not cand and c.volume.id != cand.volume.id]
        if rest:
            target = GroupMatch(group.series, group.year, _unique_numbers(self.rows, covered),
                                candidates=[cand] + others, status=OK, chosen=cand, member_idxs=covered,
                                series_mark=group.series_mark, mixed=group.mixed)
            group.member_idxs = rest
            group.numbers = _unique_numbers(self.rows, rest)
            if group.chosen is cand or (group.chosen and group.chosen.volume.id == cand.volume.id):
                group.chosen, group.status = None, MISS
            self.groups.insert(self.groups.index(group) + 1, target)
        else:
            target = group
            target.candidates = [cand] + others
            target.chosen, target.status = cand, OK
        for i in target.member_idxs:
            row = self.rows[i]
            row.group = target
            row.issue = cand.issues.get(row.entry.number)
            row.status = OK if row.issue else MISS
        for i in rest:  # rows left behind keep the group's remaining pick, if any
            row = self.rows[i]
            row.issue = group.chosen.issues.get(row.entry.number) if group.chosen else None
            row.status = group.status if row.issue else MISS
        return target


def _same_series(a: GroupMatch, b: GroupMatch) -> bool:
    return norm_name(a.series) == norm_name(b.series) and a.year == b.year and a.series_mark == b.series_mark


def apply_to_series(lm: ListMatch, group: GroupMatch, cand: Candidate) -> tuple[GroupMatch | None, int]:
    """Confirm `cand` for a group, then for the rest of the list's unconfirmed rows of the
    same series name and year that the volume has.

    One pick in review then covers a series that appears in many places in the list
    (West Coast Avengers (1985) #48, #49, ... spread through a character reading order).
    Rows already confirmed, and rows the volume doesn't have, are left alone.
    Returns (the group now holding the picked rows, how many more rows were matched).
    """
    target = lm.apply_choice(group, cand)
    if target is None:
        return None, 0
    more = 0
    for other in list(lm.groups):
        if other is target or other is group or other.status == OK or not _same_series(other, target):
            continue
        before = sum(1 for i in other.member_idxs if lm.rows[i].status == OK)
        moved = lm.apply_choice(other, cand)
        if moved is not None:
            more += sum(1 for i in moved.member_idxs if lm.rows[i].status == OK) - (before if moved is other else 0)
    return target, more


def same_series_rows(lm: ListMatch, group: GroupMatch) -> tuple[list[int], list[int]]:
    """For the review screen: (every row with this series name, whatever its year or "Vol. 2",
    and the ones a pick covers unless you choose otherwise, as apply_to_series does)."""
    name = norm_name(group.series)
    names: dict[str, bool] = {}
    rows, usual = [], []
    for i, r in enumerate(lm.rows):
        g = r.group
        if g.series not in names:
            names[g.series] = norm_name(g.series) == name
        if not names[g.series] or (r.deleted and g is not group):
            continue
        rows.append(i)
        if g is group or (g.status != OK and _same_series(g, group)):
            usual.append(i)
    return rows, usual


def apply_to_rows(lm: ListMatch, idxs: list[int], cand: Candidate) -> list[int]:
    """Confirm `cand` for just these rows, confirmed before or not.

    Every other row keeps the match it has, and so does a row in `idxs` whose issue number
    the volume doesn't have. Returns the rows that were matched.
    """
    picked = sorted({i for i in idxs if lm.rows[i].entry.number in cand.issues})
    by_group: dict[int, list[int]] = {}
    for i in picked:
        by_group.setdefault(id(lm.rows[i].group), []).append(i)
    for take in by_group.values():
        group = lm.rows[take[0]].group
        if len(take) < len(group.member_idxs):  # part of a group: give those rows their own
            part = GroupMatch(group.series, group.year, _unique_numbers(lm.rows, take),
                              candidates=group.candidates, member_idxs=take,
                              series_mark=group.series_mark, mixed=group.mixed,
                              issue_years={lm.rows[i].entry.number: lm.rows[i].entry.issue_year
                                           for i in take if lm.rows[i].entry.issue_year})
            group.member_idxs = [i for i in group.member_idxs if i not in take]
            group.numbers = _unique_numbers(lm.rows, group.member_idxs)
            lm.groups.insert(lm.groups.index(group) + 1, part)
            group = part
        lm.apply_choice(group, cand)
    return picked


def _unique_numbers(rows: list[RowMatch], idxs: list[int]) -> list[str]:
    out: list[str] = []
    for i in idxs:
        if rows[i].entry.number not in out:
            out.append(rows[i].entry.number)
    return out


_CV_VOLUME_RE = re.compile(r"4050-(\d+)")
_CV_ISSUE_RE = re.compile(r"4000-(\d+)")


STATED_YEAR_GAP = 2  # issues of one volume, by their stated years, stay this close to each other


def _split_by_stated_year(entries: list[IssueRef], idxs: list[int]) -> list[list[int]]:
    """Lines with the same series name that the list dates years apart are different
    volumes: "Thanos #1 (2003)" and "Thanos Vol. 4 #1 (2024)" both read as "Thanos #1".

    Only when the list states each issue's year. An issue joins the first part that
    doesn't already have its number (unless with the same year: the issue listed twice)
    and has an issue within STATED_YEAR_GAP years of it; otherwise it starts a new part.
    """
    if not any(entries[i].issue_year for i in idxs):
        return [idxs]
    parts: list[dict] = []
    for i in idxs:
        e = entries[i]
        y = e.issue_year
        home = None
        for part in parts:
            clash = any(entries[j].number == e.number and entries[j].issue_year != y for j in part["idxs"])
            near = y is None or not part["years"] or min(abs(y - py) for py in part["years"]) <= STATED_YEAR_GAP
            if not clash and near:
                home = part
                break
        if home is None:
            home = {"idxs": [], "years": []}
            parts.append(home)
        home["idxs"].append(i)
        if y:
            home["years"].append(y)
    return [part["idxs"] for part in parts]


def _stated_gaps(g: GroupMatch, issues: dict[str, CVIssue]) -> list[int]:
    """How many years each issue is from the year the list gives it, where both are known."""
    gaps = [issues[n].year_gap(y) for n, y in g.issue_years.items() if n in issues]
    return [gap for gap in gaps if gap is not None]


class Matcher:
    def __init__(self, cv: LocalCV, learned: LearnedDB | None = None, settings: MatchSettings | None = None):
        self.cv = cv
        self.learned = learned
        self.s = settings or MatchSettings()
        self._mixed: set[str] = set()  # names the current list has with more than one mark

    # ---------- public ----------

    def match_list(self, plist: ParsedList, year_range: tuple[int, int] | None = None,
                   exclude_source: str | None = None) -> ListMatch:
        entries = plist.entries
        members: dict[tuple, list[int]] = {}
        marks: dict[str, set[str]] = {}
        for e in entries:
            marks.setdefault(norm_name(e.series), set()).add(e.series_mark)
        self._mixed = {name for name, m in marks.items() if len(m) > 1}
        for idx, e in enumerate(entries):
            members.setdefault((norm_name(e.series), e.year, e.volume_id, e.series_mark), []).append(idx)

        groups: list[GroupMatch] = []
        entry_group: dict[int, GroupMatch] = {}
        for idxs in (part for idxs in members.values() for part in _split_by_stated_year(entries, idxs)):
            merged = self._build_group(entries, idxs, year_range, exclude_source)
            chosen = [merged]
            by_line: dict[str, list[int]] = {}
            for i in idxs:
                by_line.setdefault(entries[i].line, []).append(i)
            # A volume can win on the name and numbers of most lines while the years the list
            # states for the others say they belong elsewhere: Amazing Spider-Man (1963) has
            # every number, but not a #1 from 1999.
            doubtful = merged.status != OK or any(gap > 1 for gap in _stated_gaps(merged, merged.chosen.issues))
            if doubtful and len(by_line) > 1 and not merged.pinned:
                # One name can cover two volumes in one list (Fantastic Four #29 and the
                # 2025 relaunch's #1-3). Score each source line on its own and keep the
                # split only if the lines really prefer different volumes.
                split = [self._build_group(entries, li, year_range, exclude_source) for li in by_line.values()]
                tops = {g.candidates[0].volume.id for g in split if g.candidates}
                if len(tops) > 1:
                    # Merge lines that prefer the same volume back into one group, so a
                    # list with one issue per line (Redwing) gives one group per volume,
                    # not one per line: West Coast Avengers #1-46 and its continuation
                    # Avengers West Coast #47 on are two groups, not sixty.
                    by_top: dict[int | None, list[int]] = {}
                    for sg in split:
                        top_id = sg.candidates[0].volume.id if sg.candidates else None
                        by_top.setdefault(top_id, []).extend(sg.member_idxs)
                    chosen = [self._build_group(entries, sorted(ix), year_range, exclude_source)
                              for ix in by_top.values()]
            final: list[GroupMatch] = []
            for g in chosen:
                # One line can also span several volumes by issue number: a run whose
                # numbering continues under new titles (see _split_run).
                pieces = self._split_run(entries, g, year_range, exclude_source) \
                    if g.status != OK and not g.pinned else None
                final.extend(pieces or [g])
            for g in final:
                groups.append(g)
                for i in g.member_idxs:
                    entry_group[i] = g

        # Second pass, for groups still in doubt. Two signals use the confident rows:
        #  - continuity: the same series name already matched this volume elsewhere
        #    ("Spider-Man #52" after "Spider-Man (1990) #51");
        #  - neighbors: a reading order moves forward in time, so the right volume's
        #    cover dates sit near the confident rows before and after it. This breaks
        #    ties like One World Under Doom (2025) vs. a 2026 one-shot of the same name.
        def confident_anchors() -> dict[int, int]:
            out: dict[int, int] = {}
            for g in groups:
                if g.status == OK and g.chosen:
                    for i in g.member_idxs:
                        iss = g.chosen.issues.get(entries[i].number)
                        if iss and (m := _month(iss.cover_date)) is not None:
                            out[i] = m
            return out

        # Time-jump check: a confident match whose cover dates sit years away from the
        # confident rows around it is doubted again, unless the pasted line named that
        # start year. This catches a learned match to The Amazing Spider-Man (1963)
        # between 2026 Venom issues when the page meant the 2025 volume.
        anchors = confident_anchors()
        for g in groups:
            if g.status != OK or not g.chosen or (g.year and g.chosen.volume.start_year == g.year):
                continue
            stated = _stated_gaps(g, g.chosen.issues)
            if stated and max(stated) <= 1:
                continue  # the list itself says these came out then
            others = {i: m for i, m in anchors.items() if i not in g.member_idxs}
            far = checked = 0
            for i in g.member_idxs:
                win = _two_sided_window(i, others)
                m = anchors.get(i)
                if win and m is not None:
                    checked += 1
                    far += m < win[0] - TIME_JUMP_MONTHS or m > win[1] + TIME_JUMP_MONTHS
            if checked and far * 2 > checked:
                g.status = REVIEW
                g.chosen.far_from_neighbors = True
                g.chosen.reasons.append("dates are years away from the issues around it")
        used = {(norm_name(g.series), g.series_mark, g.chosen.volume.id) for g in groups if g.status == OK and g.chosen}
        anchors = confident_anchors()
        for g in groups:
            if g.status == OK:
                continue
            windows = {i: _window(i, anchors) for i in g.member_idxs}
            for c in g.candidates:
                if (norm_name(g.series), g.series_mark, c.volume.id) in used and not (g.issue_years and c.dates_off):
                    c.score += WEIGHTS["continuity"]
                    c.reasons.append("used elsewhere in this list")
                checked = inside = 0
                for i, win in windows.items():
                    iss = c.issues.get(entries[i].number)
                    m = _month(iss.cover_date) if iss else None
                    if win and m is not None:
                        checked += 1
                        inside += win[0] <= m <= win[1]
                if checked:
                    c.score += WEIGHTS["neighbors"] * inside / checked
                    c.reasons.append("dates fit neighboring issues" if inside == checked
                                     else f"{checked - inside} date(s) far from neighboring issues")
                c.score = round(min(100.0, c.score), 1)
            g.candidates.sort(key=_rank, reverse=True)
            self._decide(g)

        rows = []
        for idx, e in enumerate(entries):
            g = entry_group[idx]
            issue = None
            if g.chosen and e.issue_id:  # a CBL's issue id wins over the number
                issue = next((i for i in g.chosen.issues.values() if i.id == e.issue_id), None)
            if issue is None and g.chosen:
                issue = g.chosen.issues.get(e.number)
            rows.append(RowMatch(e, g, issue, g.status if issue else MISS))
        return ListMatch(plist.title, plist.part, rows, groups)

    def search(self, group: GroupMatch, query: str, year_range: tuple[int, int] | None = None,
               limit: int = 40) -> list[Candidate]:
        """Volumes for the review screen's search box, scored against this group.

        `query` can be a series name (searched across all of localcv.db), a ComicVine
        volume link (.../4050-12345/), an issue link (.../4000-67890/, which finds its
        volume), or a bare volume ID.
        """
        q = query.strip()
        if not q:
            return []
        ids: list[int] = []
        if m := _CV_VOLUME_RE.search(q):
            ids = [int(m.group(1))]
        elif m := _CV_ISSUE_RE.search(q):
            details = self.cv.issue_details(int(m.group(1)))
            ids = [int(details["volume_id"])] if details else []
        elif q.lstrip("#").isdigit():
            vid = int(q.lstrip("#"))
            ids = [vid] if self.cv.volumes([vid]) else []
            if not ids and (details := self.cv.issue_details(vid)):
                ids = [int(details["volume_id"])]  # an issue ID typed bare
        if ids:
            vols = self.cv.volumes(ids)
        else:
            found = self.cv.find_volumes(q, limit=200)
            qn = norm_name(q)
            found.sort(key=lambda v: (name_similarity(qn, v)[0], v.issue_count), reverse=True)
            vols = {v.id: v for v in found[:limit]}
        if not vols:
            return []
        learned = self._learned_for(group)
        issues = self.cv.issues_for_volumes(list(vols))
        cands = []
        for vid, vol in vols.items():
            imap = {norm_issue(i.number): i for i in issues.get(vid, [])}
            cands.append(self._score(group, vol, imap, learned.get(vid, 0), year_range))
        _flag_collected_editions(group, cands)
        cands.sort(key=_rank, reverse=True)
        return cands

    def choose(self, group: GroupMatch, volume_id: int, remember_as: str | None = "user") -> None:
        """Confirm a candidate by hand (from the review screen) and remember it."""
        cand = next(c for c in group.candidates if c.volume.id == volume_id)
        group.chosen, group.status = cand, OK
        if self.learned and remember_as:
            self.learned.add(group.label, group.year, volume_id, cand.volume.name, cand.volume.start_year, remember_as)

    # ---------- internals ----------

    def _learned_for(self, g: GroupMatch, exclude_source: str | None = None) -> dict[int, int]:
        """Volumes learned for a group's name. A pick for "Damage Control Vol. 2" is remembered
        under that name. Without one, the plain name's matches count too, but not your own
        picks for it when the list has both: those are for the other rows."""
        if not self.learned:
            return {}
        if not g.series_mark:
            return self.learned.lookup(g.series, g.year, exclude_source)
        hits = self.learned.lookup(g.label, g.year, exclude_source)
        hidden = tuple(s for s in (exclude_source, "user" if g.mixed else None) if s)
        return hits or self.learned.lookup(g.series, g.year, hidden)

    def _build_group(self, entries: list[IssueRef], idxs: list[int], year_range, exclude_source) -> GroupMatch:
        first = entries[idxs[0]]
        numbers: list[str] = []
        for i in idxs:
            if entries[i].number not in numbers:
                numbers.append(entries[i].number)
        g = GroupMatch(first.series, first.year, numbers, member_idxs=list(idxs),
                       issue_years={entries[i].number: entries[i].issue_year for i in idxs if entries[i].issue_year},
                       series_mark=first.series_mark, mixed=norm_name(first.series) in self._mixed)
        g.candidates = self._candidates(g, year_range, exclude_source)
        pinned = {entries[i].volume_id for i in idxs}
        if len(pinned) == 1 and (vid := pinned.pop()):
            self._pin(g, vid, [entries[i] for i in idxs], year_range)
        self._decide(g)
        return g

    def _pin(self, g: GroupMatch, volume_id: int, entries: list[IssueRef], year_range) -> None:
        """Rows from a CBL file that already name their volume: put it first, and keep it."""
        cand = next((c for c in g.candidates if c.volume.id == volume_id), None)
        if cand is None:
            vols = self.cv.volumes([volume_id])
            if volume_id not in vols:
                return  # not in localcv.db: match by name as usual
            issues = self.cv.issues_for_volumes([volume_id]).get(volume_id, [])
            cand = self._score(g, vols[volume_id], {norm_issue(i.number): i for i in issues}, 0, year_range)
        cand.reasons = ["from the CBL file", *cand.reasons]
        g.candidates = [cand, *[c for c in g.candidates if c is not cand]]
        g.pinned = volume_id
        ids = {i.id for i in cand.issues.values()}
        g.pinned_complete = all((e.issue_id in ids) or (e.number in cand.issues) for e in entries)

    def _candidates(self, g: GroupMatch, year_range, exclude_source) -> list[Candidate]:
        learned = self._learned_for(g, exclude_source)
        vols = {v.id: v for v in self.cv.find_volumes(g.series)}
        missing = [vid for vid in learned if vid not in vols]
        vols.update(self.cv.volumes(missing))

        bl_pub = set(self.s.publisher_blacklist)
        bl_ids = set(self.s.series_blacklist)
        vols = {vid: v for vid, v in vols.items() if vid not in bl_ids and (v.publisher not in bl_pub or vid in learned)}

        norm = norm_name(g.series)
        sims = {vid: name_similarity(norm, v)[0] for vid, v in vols.items()}
        keep = sorted(vols, key=lambda vid: (vid in learned, sims[vid], vols[vid].issue_count), reverse=True)
        keep = keep[:MAX_CANDIDATES]
        # High issue numbers can only come from long runs, which a short pasted name
        # ("Hulk #163") may not resemble closely ("The Incredible Hulk"). Keep the
        # longest volumes too.
        high = max((int(n) for n in g.numbers if n.isdigit()), default=0)
        if high > 20:
            longest = sorted((vid for vid in vols if vols[vid].issue_count >= high // 2),
                             key=lambda vid: vols[vid].issue_count, reverse=True)
            keep += [vid for vid in longest[:LONG_RUN_CANDIDATES] if vid not in keep]
        issues = self.cv.issues_for_volumes(keep)

        cands = []
        for vid in keep:
            imap = {norm_issue(i.number): i for i in issues.get(vid, [])}
            cands.append(self._score(g, vols[vid], imap, learned.get(vid, 0), year_range))
        _flag_collected_editions(g, cands)
        cands.sort(key=_rank, reverse=True)
        return cands

    def _score(self, g: GroupMatch, vol: Volume, imap: dict[str, CVIssue],
               learned_hits: int, year_range) -> Candidate:
        W = WEIGHTS
        reasons = []
        score = 0.0
        sim, alias = name_similarity(norm_name(g.series), vol)

        stated = _stated_gaps(g, imap)
        # Every issue here came out in another year than the list says: another volume of the
        # name, so having confirmed it before for the bare name doesn't count.
        contradicted = bool(stated) and all(gap > 1 for gap in stated)

        if learned_hits and not contradicted:
            # Full name credit plus a bonus: a match you (or a verified list) confirmed
            # should beat an unconfirmed volume with the same name.
            score += W["name"] + W["learned"]
            reasons.append(f"learned match ({learned_hits} list{'s' if learned_hits > 1 else ''})")
        else:
            # Cubed so near-misses fall off fast: "G.O.D.S.: One World Under Doom" is
            # 89% similar to "One World Under Doom" but should lose clearly to the exact name.
            score += W["name"] * sim**3
            label = "name exact" if sim >= 0.999 else f"name {sim:.0%} similar"
            reasons.append(f"{label} (ComicVine alias “{alias}”)" if alias else label)

        found = [imap[n] for n in g.numbers if n in imap]
        frac = len(found) / len(g.numbers) if g.numbers else 0
        score += W["issues"] * frac
        if frac == 1:
            reasons.append("all issues exist" if len(g.numbers) > 1 else f"issue #{g.numbers[0]} exists")
        else:
            reasons.append(f"{len(found)} of {len(g.numbers)} issues exist")

        start = vol.start_year
        if g.year and start:
            dy = abs(start - g.year)
            score += W["year"] if dy == 0 else W["year"] * 0.5 if dy == 1 else 0
            reasons.append("year exact" if dy == 0 else f"year off by {dy}")
        elif year_range and start:
            lo, hi = year_range
            if start <= hi + 1:
                score += W["year"]
            else:
                reasons.append("starts after the list's years")
        else:
            score += W["year"] / 2  # no year information either way

        # The list states each issue's year (Comic Book Reading Orders' "(2019)"): its cover
        # or its release year. Compare issue by issue: the same year is full credit, a year
        # either side (a December release with a January cover) half.
        if stated:
            exact = sum(gap == 0 for gap in stated)
            near = sum(gap == 1 for gap in stated)
            score += W["dates"] * (exact + 0.5 * near) / len(stated)
            far = len(stated) - exact - near
            reasons.append("issue years match the list's" if exact == len(stated)
                           else "issue years within a year of the list's" if not far
                           else f"{far} issue year(s) differ from the list's")
        elif year_range and found:
            lo, hi = year_range
            dated = [i for i in found if i.cover_year]
            if dated:
                # Full credit inside the range, half credit up to a year outside
                # (cover dates run ahead of release dates), none beyond that.
                inside = sum(lo <= i.cover_year <= hi for i in dated)
                near = sum(lo - 1 <= i.cover_year <= hi + 1 for i in dated) - inside
                outside = len(dated) - inside - near
                score += W["dates"] * (inside + 0.5 * near) / len(dated)
                if inside == len(dated):
                    reasons.append("cover dates in range")
                else:
                    parts = []
                    if near:
                        parts.append(f"{near} within a year of {lo}-{hi}")
                    if outside:
                        parts.append(f"{outside} outside {lo}-{hi}")
                    reasons.append("cover dates: " + ", ".join(parts))
        elif g.year and found:
            dated = [i for i in found if i.cover_year]
            if dated:
                ok = [i for i in dated if i.cover_year >= g.year - 1]
                score += W["dates"] * len(ok) / len(dated)
        else:
            score += W["dates"] / 2

        if not self.s.publisher_preferred or vol.publisher in self.s.publisher_preferred:
            score += W["publisher"]

        dates_off = False
        if stated:
            dates_off = contradicted
        elif year_range and found:
            lo, hi = year_range
            dated = [i.cover_year for i in found if i.cover_year]
            dates_off = bool(dated) and all(y < lo - 1 or y > hi + 1 for y in dated)
        return Candidate(vol, round(min(100.0, score), 1), reasons, imap, len(found), learned_hits,
                         dates_off=dates_off)

    def _decide(self, g: GroupMatch) -> None:
        if not g.candidates:
            g.status, g.chosen = MISS, None
            return
        if g.pinned and g.candidates[0].volume.id == g.pinned:
            # The CBL said which volume: keep it. Rows whose issue it doesn't have go to review.
            top = g.candidates[0]
            g.chosen = top
            g.status = OK if g.pinned_complete or top.found == len(g.numbers) else REVIEW
            return
        top = g.candidates[0]
        second = g.candidates[1].score if len(g.candidates) > 1 else 0
        complete = top.found == len(g.numbers)
        # Two volumes with the same name and start year that both have the issues are
        # a real tie (print vs. digital, duplicates on ComicVine). Only a learned match
        # may settle it; otherwise the user decides.
        twin = len(g.candidates) > 1 and _is_twin(top, g.candidates[1]) and top.learned_hits <= g.candidates[1].learned_hits
        # A match dated well outside the year range you gave is never confirmed on its
        # own, however strong the name or learned match (Avengers (2010) #1 in a 2025 list).
        if (top.score >= self.s.ok_threshold and complete and top.score - second >= self.s.margin
                and not twin and not top.dates_off and not top.far_from_neighbors):
            g.status = OK
        elif top.score >= self.s.review_threshold and top.found:
            g.status = REVIEW
        else:
            g.status = MISS
        if g.auto_split and g.status == OK:
            g.status = REVIEW  # an automatic split is a suggestion until you confirm it
        if g.auto_split and g.status == MISS and top.found == len(g.numbers):
            g.status = REVIEW  # a renamed volume scores low on name, but it has every issue
        g.chosen = top if g.status != MISS else None

    def _split_run(self, entries: list[IssueRef], g: GroupMatch, year_range,
                   exclude_source) -> list[GroupMatch] | None:
        """Split a group whose issues live in several volumes, by issue number.

        Marvel often continues a numbering under new titles: "Captain America and
        Bucky #629-640" on a reading-order page is really Captain America and
        Hawkeye #629-632, ... and Iron Man #633-635, ... and Namor #635.1 and
        ... and Black Widow #636-640, each its own ComicVine volume. When the best
        volume lacks some of the group's issues, look for volumes that have them and
        are related to the name: a learned match, the same name, or a name sharing
        its opening words ("Captain America and ..."). Each volume's issues must also
        be dated within the year range. Returns the pieces, or None if no split helps.
        """
        top = g.candidates[0] if g.candidates else None
        if top and top.found == len(g.numbers):
            return None
        norm = norm_name(g.series)
        prefix = _run_prefix(norm)

        def related(c: Candidate) -> bool:
            vn = norm_name(c.volume.name)
            return bool(c.learned_hits) or vn == norm or bool(prefix and vn.startswith(prefix + " "))

        pool: dict[int, Candidate] = {
            c.volume.id: c for c in g.candidates if c.found and not c.collected and related(c)
        }
        if top and top.found and not top.collected:
            pool.setdefault(top.volume.id, top)

        remaining = [n for n in g.numbers if not top or n not in top.issues or top.volume.id not in pool]
        if prefix and remaining:
            # Renamed volumes don't contain the pasted name, so they weren't candidates.
            extra = [v for v in self.cv.find_volumes(prefix, limit=150)
                     if v.id not in pool and _plausible_start(v.start_year, top, year_range)
                     and v.publisher not in self.s.publisher_blacklist and v.id not in self.s.series_blacklist]
            if extra:
                learned = self._learned_for(g, exclude_source)
                issues = self.cv.issues_for_volumes([v.id for v in extra])
                for v in extra:
                    imap = {norm_issue(i.number): i for i in issues.get(v.id, [])}
                    if any(n in imap for n in remaining):
                        pool[v.id] = self._score(g, v, imap, learned.get(v.id, 0), year_range)

        def dated_ok(c: Candidate, n: str) -> bool:
            if not year_range:
                return True
            y = c.issues[n].cover_year
            return y is None or year_range[0] - 1 <= y <= year_range[1] + 1

        # Greedy: the volume covering the most still-unassigned issues takes them.
        pieces: list[tuple[Candidate, list[str]]] = []
        left = list(g.numbers)
        while left and pool:
            best, best_nums = None, []
            for c in pool.values():
                nums = [n for n in left if n in c.issues and dated_ok(c, n)]
                if len(nums) > len(best_nums) or (nums and len(nums) == len(best_nums) and c.score > best.score):
                    best, best_nums = c, nums
            if not best_nums:
                break
            pieces.append((best, best_nums))
            left = [n for n in left if n not in best_nums]
            del pool[best.volume.id]
        if len(pieces) == 1 and top and pieces[0][0].volume.id == top.volume.id:
            if not left:
                return None
            # The best volume has all but a few issues (Avengers (1963) without #1.5): judge
            # the ones it has on their own, so they can be confirmed, and leave the rest open.
            covered = self._piece(entries, g, pieces[0][1], year_range, auto=False)
            rest = self._piece(entries, g, left, year_range)
            return sorted([covered, rest], key=lambda p: min(p.member_idxs))
        if len(pieces) < 2 and not (pieces and top and pieces[0][0].volume.id != top.volume.id):
            return None  # one volume still covers what it can: nothing to split

        out: list[GroupMatch] = []
        for cand, nums in pieces:
            piece = self._piece(entries, g, nums, year_range, chosen_id=cand.volume.id, extra=[cand])
            piece.chosen.reasons.append(
                f"run continues in this volume: #{nums[0]}" + (f" to #{nums[-1]}" if len(nums) > 1 else ""))
            out.append(piece)
        if left:  # issues no related volume has: leave them open
            out.append(self._piece(entries, g, left, year_range))
        out.sort(key=lambda p: min(p.member_idxs))
        return out

    def _piece(self, entries: list[IssueRef], g: GroupMatch, nums: list[str], year_range,
               chosen_id: int | None = None, extra: list[Candidate] = (), auto: bool = True) -> GroupMatch:
        """A sub-group for some of `g`'s issue numbers, with its candidates rescored."""
        idxs = [i for i in g.member_idxs if entries[i].number in nums]
        piece = GroupMatch(g.series, g.year, list(nums), member_idxs=idxs, auto_split=auto,
                           issue_years={n: y for n, y in g.issue_years.items() if n in nums},
                           series_mark=g.series_mark, mixed=g.mixed)
        seen: set[int] = set()
        cands = []
        for c in list(extra) + g.candidates:
            if c.volume.id in seen:
                continue
            seen.add(c.volume.id)
            cands.append(self._score(piece, c.volume, c.issues, c.learned_hits, year_range))
        _flag_collected_editions(piece, cands)
        cands.sort(key=lambda c: (c.volume.id == chosen_id, c.score, c.volume.issue_count), reverse=True)
        piece.candidates = cands
        if chosen_id is None:
            self._decide(piece)
            if auto and piece.status == OK:
                piece.status = REVIEW
        else:
            piece.chosen = cands[0]
            piece.status = REVIEW
        return piece


def name_similarity(norm: str, vol: Volume) -> tuple[float, str | None]:
    """0-1 similarity of a normalized name to a volume's name or best ComicVine alias.

    Returns (similarity, the alias that matched best, or None if the name itself did).
    "Adventure into Fear" matches Fear (1970) through its alias.
    """
    best, alias = fuzz.ratio(norm, norm_name(vol.name)) / 100, None
    for a in vol.aliases:
        s = fuzz.ratio(norm, norm_name(a)) / 100
        if s > best:
            best, alias = s, a
    return best, alias


def _run_prefix(norm: str) -> str | None:
    """Opening words a renamed continuation keeps: "captain america bucky" -> "captain america".

    Only for names of three or more words; "red hulk" -> "red" would match far too much.
    """
    words = norm.split()
    return " ".join(words[:-1]) if len(words) >= 3 else None


def _plausible_start(start: int | None, top: Candidate | None, year_range) -> bool:
    """Is a volume's start year close enough to be part of this run?"""
    if start is None:
        return True
    if year_range:
        return year_range[0] - 3 <= start <= year_range[1] + 1
    if top and top.volume.start_year:
        return abs(start - top.volume.start_year) <= 5
    return True


def _first_date(c: Candidate) -> str | None:
    dates = [i.cover_date for i in c.issues.values() if i.cover_date]
    return min(dates) if dates else None


def _flag_collected_editions(g: GroupMatch, cands: list[Candidate]) -> None:
    """Push collected editions (TPBs, HCs) below the series they collect.

    Marvel often collects a whole mini-series as a one-"issue" volume with the same
    name, e.g. One World Under Doom (2026), whose only issue is titled "TPB". Two signs:
      1. the requested issues are titled like a collection ("TPB", "HC", "Vol. 2");
      2. a one-issue volume shares its name with a volume that started earlier,
         has more issues, and also has the requested issues.
    A relaunch with several issues (Fantastic Four 2025) is never flagged.
    """
    for c in cands:
        found = [c.issues[n] for n in g.numbers if n in c.issues]
        why = ""
        if found and all(COLLECTED_NAME_RE.match(i.name or "") for i in found):
            why = f"issue is titled “{found[0].name}”"
        elif c.volume.issue_count <= 1 and found and (mine := _month(found[0].cover_date)) is not None:
            for o in cands:
                if (o is c or o.volume.issue_count <= c.volume.issue_count or o.found < c.found
                        or norm_name(o.volume.name) != norm_name(c.volume.name)):
                    continue
                # A collection comes out shortly after the issues it collects. Without
                # this window, Fantastic Four Annual (2014) would look like a collection
                # of Fantastic Four Annual (1963).
                theirs = [m for n in g.numbers if n in o.issues and (m := _month(o.issues[n].cover_date)) is not None]
                if theirs and -COLLECTED_LEAD <= mine - max(theirs) <= COLLECTED_WINDOW:
                    why = (f"one issue, same name as {o.volume.name} ({o.volume.start_year}), "
                           f"dated just after the issues it would collect")
                    break
        if why:
            c.collected = True
            c.score = round(max(0.0, c.score - COLLECTED_PENALTY), 1)
            c.reasons.append(f"likely a collected edition: {why}")


def _rank(c: Candidate) -> tuple:
    """Sort key: a volume with none of the requested issues never outranks one that has some."""
    return (c.found > 0, c.score, c.volume.issue_count)


def _two_sided_window(i: int, anchors: dict[int, int]) -> tuple[int, int] | None:
    """Like _window, but only when row i has confident rows on both sides that agree.

    Used to doubt a confident match: one neighbor alone can't say which side is out
    of place, and neighbors far apart from each other (a list that jumps eras) can't
    either.
    """
    before = [j for j in anchors if j < i]
    after = [j for j in anchors if j > i]
    if not before or not after:
        return None
    prev, nxt = anchors[max(before)], anchors[min(after)]
    if abs(prev - nxt) > TIME_JUMP_MONTHS:
        return None
    return min(prev, nxt) - NEIGHBOR_SLACK, max(prev, nxt) + NEIGHBOR_SLACK


def month_label(month: int | None) -> str:
    """Months-since-year-0 -> "Apr 2025"."""
    if month is None:
        return "no date"
    names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    return f"{names[month % 12]} {month // 12}"


def date_label(cover_date: str | None) -> str:
    return month_label(_month(cover_date))


def volume_span(c: Candidate) -> str:
    """When a volume came out, "Dec 1989 – Feb 1990": tells apart volumes with the same name
    and start year."""
    months = [m for i in c.issues.values() if (m := _month(i.cover_date)) is not None]
    if not months:
        return ""
    first, last = month_label(min(months)), month_label(max(months))
    return first if first == last else f"{first} – {last}"


def row_window(lm: ListMatch, i: int) -> tuple[int, int] | None:
    """Cover-date window (in months) that fits row i, from the confident rows around it.

    The same window the matcher's neighbor signal uses, for showing in the review screen.
    """
    anchors = {
        j: m for j, r in enumerate(lm.rows)
        if j != i and not r.deleted and r.status == OK and r.issue and (m := _month(r.issue.cover_date)) is not None
    }
    return _window(i, anchors)


def fits_window(issue: CVIssue | None, window: tuple[int, int] | None) -> bool | None:
    """True/False if the issue's date is inside/outside the window, None if unknown."""
    m = _month(issue.cover_date) if issue else None
    if m is None or window is None:
        return None
    return window[0] <= m <= window[1]


def year_range_window(year_range: tuple[int, int] | None) -> tuple[int, int] | None:
    """The list's year range as a month window (Jan of the first year to Dec of the last)."""
    if not year_range:
        return None
    return year_range[0] * 12, year_range[1] * 12 + 11


def review_order(group: GroupMatch, windows: dict[str, tuple[int, int] | None],
                 fallback: tuple[int, int] | None = None) -> list[Candidate]:
    """Candidates for the review screen: those whose dates fit first, then by score.

    `windows` maps each issue number in the group to the date window of its row
    (from row_window). Rows with no confirmed neighbors use `fallback`, usually the
    list's year range. Ordering: most issues inside their window, then fewest issues
    missing from the volume, then closest dates (months outside the window), then score.
    When nothing fits, the nearest volumes still come first.
    """
    def key(c: Candidate):
        fit = missing = distance = 0
        for n in group.numbers:
            iss = c.issues.get(n)
            if not iss:
                missing += 1
                continue
            win = windows.get(n) or fallback
            m = _month(iss.cover_date)
            if win is None or m is None:
                continue
            if win[0] <= m <= win[1]:
                fit += 1
            else:
                distance += win[0] - m if m < win[0] else m - win[1]
        return (-fit, missing, distance, -c.score)

    return sorted(group.candidates, key=key)


def _is_twin(a: Candidate, b: Candidate) -> bool:
    return (
        not a.collected and not b.collected
        and norm_name(a.volume.name) == norm_name(b.volume.name)
        and a.volume.start_year == b.volume.start_year
        and a.found == b.found
    )


def suggest_year_range(matches: list[ListMatch],
                       skip: list[set[int]] | None = None) -> tuple[int, int] | None:
    """Cover-year span of the confident matches, to pre-fill the year range.

    `skip` holds, per list, rows to leave out (the out-of-place ones), so one wrong
    1965 match doesn't stretch a 2025 list's range back sixty years.
    """
    skip = skip or [set() for _ in matches]
    for wanted in (OK, REVIEW):  # confident rows first; if there are none, the suggestions
        years = [r.issue.cover_year for m, sk in zip(matches, skip) for i, r in enumerate(m.rows)
                 if i not in sk and not r.deleted and r.status == wanted and r.issue and r.issue.cover_year]
        if years:
            return min(years), max(years)
    return None
