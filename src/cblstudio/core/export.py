"""Write match results as .cbl files and as an .xlsx review sheet."""

from __future__ import annotations

import re
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from .cbl import safe_filename, write_cbl
from .matcher import MISS, OK, REVIEW, ListMatch
from .validate import CHECK_LABELS, check_list

FILLS = {
    OK: PatternFill("solid", fgColor="E1F3E8"),
    REVIEW: PatternFill("solid", fgColor="FBEFD9"),
    MISS: PatternFill("solid", fgColor="FBE3E1"),
}


def list_file_name(lm: ListMatch, template: str = "{title}", **fields) -> str:
    name = template.format(title=lm.title, part=lm.part, **fields)
    return safe_filename(name)


def export_cbl(lm: ListMatch, out_dir: Path, name: str, include_review: bool = True) -> Path:
    name = safe_filename(name)  # the file name and the <Name> inside it match
    rl = lm.to_reading_list(name, include_review=include_review)
    return write_cbl(rl, Path(out_dir) / f"{name}.cbl")


def sheet_title(name: str, taken: set[str]) -> str:
    """An Excel sheet name: no [ ] : * ? / or backslash, at most 31 characters, unique in the workbook."""
    title = safe_filename(name).replace("[", "(").replace("]", ")")
    title = re.sub(r"[:*?/\\[\]]", "", title)[:31].strip() or "List"
    base, n = title, 2
    while title.lower() in taken:
        suffix = f" {n}"
        title = base[:31 - len(suffix)].rstrip() + suffix
        n += 1
    taken.add(title.lower())
    return title


def export_xlsx(matches: list[tuple], path: Path) -> Path:
    """A "Checks" sheet first, then one sheet per list: what was pasted, what it
    matched, how sure, and any check that flagged the row.

    `matches` holds (name, ListMatch) or (name, ListMatch, ListReport) tuples.
    """
    wb = Workbook()
    wb.remove(wb.active)
    headers = ["#", "Pasted", "Series ID", "Issue ID", "CV Series", "CV Year", "CV Issue",
               "Publisher", "Cover Date", "Status", "Score", "Why", "CV Link", "Checks"]
    items = [(m[0], m[1], m[2] if len(m) > 2 else check_list(m[1])) for m in matches]

    summary = wb.create_sheet("Checks")
    taken = {"checks"}
    summary.append(["List", "Row", "Check", "Details"])
    for cell in summary[1]:
        cell.font = Font(bold=True)
    for name, lm, rep in items:
        if rep.clean:
            summary.append([name, None, "OK", f"No problems found; writes {rep.will_write} issues"])
        for prob in rep.problems:
            summary.append([name, prob.row + 1, CHECK_LABELS[prob.kind], prob.message])
    for col, w in zip("ABCD", [40, 6, 44, 90]):
        summary.column_dimensions[col].width = w
    summary.freeze_panes = "A2"

    for name, lm, rep in items:
        by_row: dict[int, list[str]] = {}
        for prob in rep.problems:
            by_row.setdefault(prob.row, []).append(CHECK_LABELS[prob.kind])
        ws = wb.create_sheet(sheet_title(name, taken))
        ws.append(headers)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for i, r in enumerate(lm.rows, 1):
            c = r.group.chosen
            pasted = f"{r.entry.series}{f' ({r.entry.year})' if r.entry.year else ''} #{r.entry.number}"
            url = f"https://comicvine.gamespot.com/issue/4000-{r.issue.id}/" if r.issue else ""
            ws.append([
                i, pasted,
                c.volume.id if c else None, r.issue.id if r.issue else None,
                c.volume.name if c else "", c.volume.start_year if c else None,
                r.issue.number if r.issue else "", c.volume.publisher if c else "",
                r.issue.cover_date if r.issue else "", "deleted" if r.deleted else r.status,
                c.score if c else (r.group.candidates[0].score if r.group.candidates else None),
                "; ".join(c.reasons) if c else "", url, "; ".join(by_row.get(i - 1, [])),
            ])
            for cell in ws[ws.max_row]:
                if r.deleted:
                    cell.font = Font(strike=True, color="8A90A2")
                else:
                    cell.fill = FILLS[r.status]
            if url:
                link = ws.cell(ws.max_row, headers.index("CV Link") + 1)
                link.hyperlink = url
                link.style = "Hyperlink"
        widths = [5, 40, 10, 10, 34, 8, 8, 16, 12, 8, 7, 50, 46, 40]
        for col, w in zip("ABCDEFGHIJKLMN", widths):
            ws.column_dimensions[col].width = w
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path
