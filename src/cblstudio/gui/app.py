"""First working screen: import -> read lists -> match -> review -> export.

All matching runs in a worker thread with its own database connections, so the
page stays responsive. This screen only calls the core library.
"""

from __future__ import annotations

import inspect
import json
import re
from pathlib import Path

from nicegui import app as nicegui_app, run as background, ui

from ..config import Settings
from ..core.cbl import safe_filename
from ..core.models import ParsedList
from ..core.naming import DEFAULT_TEMPLATE, default_name, main_publisher, site_abbreviation
from ..core.normalize import norm_issue, norm_name
from ..core.replace import apply_replacements, collected_issue_lines, replacement_lines
from ..core.share import (
    build_files, clean_folder, folders_of, publisher_folder, pull_body, pull_title, suggest_folder,
)
from ..core.validate import CHECK_LABELS, check_list, out_of_place
from ..core.auth import session_secret
from .auth import logout_button, setup_login
from .theme import DARK_CSS, full_text_tooltips, neutral_chart, theme_switch
from .reviewtable import _mylar_add, mylar_client
from .blacklist import Blacklist
from .indexbanner import index_banner
from .compareview import compare_dialog
from .datamgmt import data_management_panel
from .savedview import saved_lists_panel
from .weekreview import week_review_panel
from .yearreview import credits_review_panel, year_review_panel
from ..core.export import export_cbl, export_xlsx
from ..core.cbldiff import cbl_changes
from ..core.github import GitHub, GitHubError
from ..core.learned import LearnedDB
from ..core.listedits import TOP, apply_edits, list_key, move_row, row_id
from ..core.localcv import LocalCV
from ..core.matcher import (
    MISS, OK, REVIEW, Candidate, GroupMatch, ListMatch, Matcher, apply_to_rows, apply_to_series, date_label, fits_window,
    month_label, review_order, row_window, same_series_rows, suggest_year_range, volume_span, year_range_window,
)
from ..core.models import ImportResult
from ..core.parsers import CBLError, FetchError, parse_cbls, parse_html, parse_text, parse_url
from ..core.pagecache import CachedFetch
from ..core.parsers.events import event_lines, expand_events, is_timeline
from ..core.parsers.web import fetch
from ..core.savedlists import open_saved
from ..core.mylar import HAVE as MYLAR_HAVE, ListCheck, MylarError, check_list as mylar_check_list
from ..core.parsers.lines import apply_merges, bring_back, cross_out, merge_lists, suggested_issue_text

CSS = """
.row-ok { background-color: #e1f3e8 !important; }
.row-review { background-color: #fbefd9 !important; }
.row-miss { background-color: #fbe3e1 !important; }
.row-deleted { background-color: #f3f4f7 !important; color: #8a90a2; }
.row-deleted .ag-cell { text-decoration: line-through; }  /* cells are positioned, so set it on each */
.row-deleted .ag-cell[col-id="act"] { text-decoration: none; }
.row-act { cursor: pointer; color: #8a90a2; font-size: 1.05rem; }
.row-act:hover { color: #c0352b; }
.row-deleted .row-act:hover { color: #1f8a4c; }
.mylar-have { color: #1f8a4c; font-weight: 600; }
.mylar-wanted { color: #b06f00; font-weight: 600; }
.mylar-missing { color: #c0352b; font-weight: 600; }
.mylar-other { color: #6b7280; }
.line-skip { color: #8a90a2; text-decoration: line-through; }
.line-issue { font-family: ui-monospace, Consolas, monospace; }
.ctx { display: grid; grid-template-columns: 2.5rem minmax(0,1.3fr) minmax(0,1.5fr) 6rem; gap: 0 .75rem;
       font-size: .85rem; width: 100%; }
.ctx > div { padding: .2rem 0; border-bottom: 1px solid #e5e7eb; overflow: hidden; text-overflow: ellipsis;
             white-space: nowrap; }
.ctx .head { font-weight: 600; color: #6b7280; font-size: .72rem; text-transform: uppercase; letter-spacing: .05em; }
.ctx .here { background: #fbefd9; font-weight: 600; }
.ctx .num { font-family: ui-monospace, Consolas, monospace; }
.chip { font: 500 .78rem ui-monospace, Consolas, monospace; padding: .1rem .45rem; border-radius: 999px;
        white-space: nowrap; border: 1px solid transparent; }
.chip-fit { background: #e1f3e8; color: #1f6b3c; }
.chip-off { background: #fbefd9; color: #8a5200; }
.chip-unknown { background: #eef1f6; color: #4b5563; }
.chip-missing { background: #fbe3e1; color: #9f2a21; }
.chip-this { border-color: currentColor; font-weight: 700; }
.ag-row-selected { box-shadow: inset 0 0 0 2px #2a45c9 !important; }
.cover-thumb { width: 64px; min-width: 64px; aspect-ratio: 2/3; object-fit: cover; border-radius: 3px;
               background: #eef1f6; }
"""
STATUS_LABEL = {OK: "Matched", REVIEW: "Review", MISS: "No match"}


FOLLOW_PAUSE = 0.5  # seconds between event / reading-order downloads, to go easy on the site
# Matched lists drawn open at once; with more, each is built when you open it.
OPEN_UP_TO = 6


def _follow_fetch(settings: Settings) -> CachedFetch:
    """fetch() for followed links: saved copies first (see core/pagecache.py)."""
    try:
        cache = settings.page_cache()
    except Exception:  # no cache is better than no reading
        cache = None
    return CachedFetch(fetch, cache, pause=FOLLOW_PAUSE)


def _match_all(settings: Settings, lists: list, years, source: str = "") -> list[ListMatch]:
    cv = LocalCV(settings.localcv_path, settings.resolved_index_path)
    learned = LearnedDB(settings.learned_path)
    try:
        matcher = Matcher(cv, learned, settings.matching)

        def find_volume(group: GroupMatch, volume_id: int) -> Candidate | None:
            return next(iter(matcher.search(group, str(volume_id), years)), None)

        def match_added(text: str) -> ListMatch:
            return matcher.match_list(ParsedList("added", lines=replacement_lines(text, note="added")), years)

        out = []
        for pl in lists:
            # Lines you replaced before (a TPB swapped for its issues) are swapped again first.
            lm = matcher.match_list(apply_replacements(pl, learned), years)
            lm.key, lm.parsed = list_key(source, pl), pl
            # Then your saved edits to this list: rows you deleted, lines you added,
            # volumes you picked for only some rows.
            edits = learned.list_edits(lm.key)
            if edits:
                lm.saved_edits, lm.skipped_edits = apply_edits(lm, edits, match_added, find_volume)
            out.append(lm)
        return out
    finally:
        cv.close()
        learned.close()


def _github(settings: Settings) -> GitHub:
    return GitHub(settings.github_token, settings.github_api)


def _share_prepare(settings: Settings) -> tuple[str, list[str], str]:
    """(your GitHub login, every file path in the repository, its default branch)."""
    gh = _github(settings)
    login = gh.login()
    branch = gh.repo(settings.github_repo).get("default_branch") or "main"
    return login, gh.tree_paths(settings.github_repo, branch), branch


def _share_send(settings: Settings, files: dict[str, str], title: str, body: str, hint: str, progress):
    return _github(settings).share(settings.github_repo, files, title, body, hint, progress)


def _share_update(settings: Settings, number: int, fork: str, branch: str, files: dict[str, str], message: str,
                  remove: list[str], progress):
    return _github(settings).update_pull(settings.github_repo, number, fork, branch, files, message, remove, progress)


def _track(settings: Settings, origin: dict | None, years, lists: list[tuple[ListMatch, str]]) -> None:
    """Remember these lists for the Saved lists tab: their source (as read) and progress.

    `lists` is (list, its file name). Lists without a key (nothing to tie edits to) are skipped."""
    if not origin or not any(lm.key for lm, _ in lists):
        return
    with open_saved(settings.learned_path) as saved:
        sid = saved.save_source(origin["kind"], origin.get("url", ""), origin.get("content", ""),
                                origin.get("title", ""), origin.get("list_title", ""), years,
                                origin.get("merges"), origin.get("options"))
        for lm, file_name in lists:
            if lm.key:
                saved.save_list(lm.key, sid, lm.title, lm.part, lm.name, file_name, lm.counts(), lm.deleted_count())


def _saved_cbls(content: str) -> dict[str, str]:
    """The CBL files a saved list was read from: {file name: text}. Older saves kept one
    file's text without its name."""
    try:
        files = json.loads(content) if content.lstrip().startswith("[") else None
    except ValueError:
        files = None
    if isinstance(files, list) and all(isinstance(f, dict) for f in files):
        return {f.get("name") or f"List {i + 1}": f.get("text", "") for i, f in enumerate(files)}
    return {"": content}


def _saved_names(settings: Settings, keys: list[str]) -> dict[str, str]:
    """The file names you typed for these lists, last time."""
    with open_saved(settings.learned_path) as saved:
        return {k: s.name for k in keys if (s := saved.get(k)) and s.name}


def _save_edit(settings: Settings, lm: ListMatch, kind: str, row: str, text: str = "") -> None:
    if not lm.key:
        return
    learned = LearnedDB(settings.learned_path)
    try:
        learned.add_list_edit(lm.key, kind, row, text, list_name=lm.title)
    finally:
        learned.close()


def _save_picks(settings: Settings, lm: ListMatch, idxs: list[int], volume_id: int, partial: bool) -> None:
    """Save a pick made for only some rows with the list, so it comes back with it. A pick for
    the whole series is remembered by name instead, and is only saved here for the rows that
    already have a saved pick, which would otherwise win over it next time."""
    if not lm.key or not idxs:
        return
    learned = LearnedDB(settings.learned_path)
    try:
        rids = [row_id(lm, i) for i in idxs]
        if not partial:
            had = {r.rpartition("|")[0] for kind, r, _ in learned.list_edits(lm.key) if kind == "match"}
            rids = [r for r in rids if r.rpartition("|")[0] in had]
        learned.add_list_picks(lm.key, rids, volume_id, list_name=lm.title)
    finally:
        learned.close()


def _replacements_in(settings: Settings, lm: ListMatch) -> list[tuple[str, str, int | None, str]]:
    """Lines of this list swapped for lines you remembered (a TPB for its issues, say):
    (label, series, year, number) each. They apply to every list with that line."""
    if lm.parsed is None or not any((r.entry.note or "").startswith("replaces ") for r in lm.rows):
        return []
    learned = LearnedDB(settings.learned_path)
    try:
        return [(f"{l.series}{f' ({l.year})' if l.year else ''} #{l.numbers[0]}", l.series, l.year, l.numbers[0])
                for l in lm.parsed.lines
                if l.kind == "issue" and len(l.numbers) == 1 and learned.replacement_for(l.series, l.year, l.numbers[0])]
    finally:
        learned.close()


def _edit_count(settings: Settings, lm: ListMatch) -> int:
    if not lm.key:
        return 0
    learned = LearnedDB(settings.learned_path)
    try:
        return len(learned.list_edits(lm.key))
    finally:
        learned.close()


_COLLECTION_WORDS_RE = re.compile(
    r"\b(?:tpb|hc|omnibus|trade paperback|graphic novel|vol(?:ume)?\.?\s*\d+)\b", re.I)


def _collected_lines(settings: Settings, volume_id: int | None, series: str = "",
                     year: int | None = None) -> tuple[list[str], str]:
    """Issue lines from a collected edition's ComicVine description, and which volume it was.

    Without a volume (the row didn't match), look up the title with "TPB", "HC" and the
    like removed: "Avengers: The Korvac Saga TPB (1991)" -> Avengers: The Korvac Saga (1991).
    """
    cv = LocalCV(settings.localcv_path, settings.resolved_index_path)
    try:
        if volume_id is None and series:
            title = _COLLECTION_WORDS_RE.sub("", series).strip(" -:")
            found = cv.find_volumes(title, limit=50)
            same_year = [v for v in found if year and v.start_year == year]
            pick = (same_year or found or [None])[0]
            volume_id = pick.id if pick else None
        if volume_id is None:
            return [], ""
        vol = cv.volumes([volume_id]).get(volume_id)
        label = f"{vol.name} ({vol.start_year})" if vol else str(volume_id)
        lines = collected_issue_lines(cv.descriptions(volume_id))
        return [_resolve_volume_number(cv, line, vol.publisher if vol else "", settings) for line in lines], label
    finally:
        cv.close()


_VOL_NUMBER_RE = re.compile(r"^(?P<name>.+?)\s+Vol\.\s*(?P<n>\d+)\s+#")


def _resolve_volume_number(cv: LocalCV, line: str, publisher: str, settings: Settings) -> str:
    """"Avengers Vol. 1 #167" -> "Avengers (1963) #167": the Nth volume of that name from the
    collection's publisher, by start year, so the issues match without guessing."""
    m = _VOL_NUMBER_RE.match(line)
    if not m:
        return line
    name, n = m.group("name"), int(m.group("n"))
    same = [v for v in cv.find_volumes(name, limit=200)
            if norm_name(v.name) == norm_name(name) and v.start_year
            and (not publisher or v.publisher == publisher)
            and v.publisher not in settings.matching.publisher_blacklist]
    same.sort(key=lambda v: v.start_year)
    if not 1 <= n <= len(same):
        return line
    return f"{name} ({same[n - 1].start_year}) #" + line[m.end():]


def _match_lines(settings: Settings, lines: list, years) -> ListMatch:
    """Match replacement lines on their own, in a worker thread."""
    cv = LocalCV(settings.localcv_path, settings.resolved_index_path)
    learned = LearnedDB(settings.learned_path)
    try:
        return Matcher(cv, learned, settings.matching).match_list(ParsedList("replacement", lines=lines), years)
    finally:
        cv.close()
        learned.close()


def _search(settings: Settings, group: GroupMatch, query: str, years) -> list[Candidate]:
    """Run a review-screen search in a worker thread with its own connections."""
    cv = LocalCV(settings.localcv_path, settings.resolved_index_path)
    learned = LearnedDB(settings.learned_path)
    try:
        return Matcher(cv, learned, settings.matching).search(group, query, years)
    finally:
        cv.close()
        learned.close()


def _pasted(r) -> str:
    return f"{r.entry.label}{f' ({r.entry.year})' if r.entry.year else ''} #{r.entry.number}"


COLORS = {"ok": "#1f8a4c", "review": "#d08a00", "miss": "#c0352b", "line": "#c5cad6", "select": "#2a45c9"}


DATE_KINDS = {"cover": "Cover date", "publish": "Publish date"}


def _timeline(lm: ListMatch, flags: dict[int, str], kind: str = "cover") -> dict | None:
    """ECharts options: cover or publish date (up) against list order (across).

    With publish dates, issues ComicVine has no publish date for use their cover date
    (common before 2000), and their tooltip says so.

    Green and yellow points are matched rows, red rings mark rows dated out of place,
    and red triangles along the bottom are rows with no match. Each point's value
    starts with its row number, which is how a click finds the grid row.
    """
    ok, review, flagged, line, dates = [], [], [], [], []
    for i, r in enumerate(lm.rows):
        if r.deleted or not (r.issue and r.issue.date(kind)):
            continue
        d = r.issue.date(kind)[:10]
        c = r.group.chosen
        which = ""
        if kind == "publish":
            which = " (published)" if r.issue.store_date else " (cover date: no publish date)"
        name = (f"Row {i + 1}: {_pasted(r)}<br>{c.volume.name} ({c.volume.start_year}) #{r.issue.number}"
                f" · {date_label(d)}{which}")
        if i in flags:
            name += f"<br><b>Out of place:</b> {flags[i]}"
        item = {"value": [i + 1, d], "name": name}
        (ok if r.status == OK else review).append(item)
        if i in flags:
            flagged.append(item)
        line.append([i + 1, d])
        dates.append(d)
    if len(line) < 2:
        return None
    floor = min(dates)
    missing = [{"value": [i + 1, floor], "name": f"Row {i + 1}: {_pasted(r)}<br>No match"}
               for i, r in enumerate(lm.rows) if not r.issue and not r.deleted]
    return {
        "animation": False,
        "grid": {"left": 64, "right": 24, "top": 36, "bottom": 58},
        "legend": {"top": 0, "data": ["Matched", "Review", "Out of place", "No match"]},
        "tooltip": {"trigger": "item", ":formatter": "p => p.name"},
        "xAxis": {"type": "value", "name": "List order", "nameLocation": "middle", "nameGap": 26,
                  "min": 1, "max": len(lm.rows), "minInterval": 1},
        "yAxis": {"type": "time", "name": DATE_KINDS.get(kind, "Cover date")},
        "dataZoom": [{"type": "inside", "xAxisIndex": 0}, {"type": "slider", "xAxisIndex": 0, "height": 14, "bottom": 8}],
        "series": [
            {"type": "line", "data": line, "showSymbol": False, "silent": True, "z": 1,
             "lineStyle": {"color": COLORS["line"], "width": 1}},
            {"name": "Matched", "type": "scatter", "data": ok, "symbolSize": 7, "z": 2,
             "itemStyle": {"color": COLORS["ok"]}},
            {"name": "Review", "type": "scatter", "data": review, "symbolSize": 9, "z": 3,
             "itemStyle": {"color": COLORS["review"]}},
            {"name": "Out of place", "type": "scatter", "data": flagged, "symbolSize": 17, "z": 4,
             "itemStyle": {"color": "rgba(0,0,0,0)", "borderColor": COLORS["miss"], "borderWidth": 2}},
            {"name": "No match", "type": "scatter", "data": missing, "symbol": "triangle", "symbolSize": 11, "z": 4,
             "itemStyle": {"color": COLORS["miss"]}},
        ],
    }


def _mylar_status(check: ListCheck | None, r) -> str:
    if check is None or r.deleted or not (r.issue and r.group.chosen):
        return ""
    return check.row_status(r.group.chosen.volume.id, r.issue.id, r.issue.number)


def _mylar_missing(status: str) -> bool:
    """A matched row you don't have yet, by Mylar's status."""
    return bool(status) and status.lower() not in MYLAR_HAVE


def _check_mylar(settings: Settings, volume_ids: list[int], progress) -> ListCheck:
    return mylar_check_list(mylar_client(settings), volume_ids, progress)


def _mylar_want(settings: Settings, issue_ids: list[str]) -> tuple[list[str], list[str]]:
    """Mark issues Wanted one by one; returns (marked, error messages)."""
    mylar = mylar_client(settings)
    done, errors = [], []
    for iid in issue_ids:
        try:
            mylar.want(iid)
            done.append(iid)
        except MylarError as e:
            errors.append(f"{iid}: {e}")
    return done, errors


def _grid_rows(lm: ListMatch, flags: dict[int, str] | None = None, mylar: ListCheck | None = None) -> list[dict]:
    flags = flags or {}
    rows = []
    for i, r in enumerate(lm.rows):
        c = r.group.chosen
        rows.append({
            "row": i,
            "flag": "⚠" if i in flags else "",
            "flag_why": flags.get(i, ""),
            "n": i + 1,
            "pasted": _pasted(r) + (f"   ({r.entry.note})" if r.entry.note else ""),
            "match": f"{c.volume.name} ({c.volume.start_year}) #{r.issue.number}" if c and r.issue else "",
            "publisher": c.volume.publisher if c else "",
            "cover": r.issue.cover_date if r.issue else "",
            "publish": (r.issue.store_date or "") if r.issue else "",
            "score": c.score if c else (r.group.candidates[0].score if r.group.candidates else None),
            "status": r.status,
            "label": "Deleted" if r.deleted else STATUS_LABEL[r.status],
            "deleted": r.deleted,
            "mylar": _mylar_status(mylar, r),
        })
    return rows


def run(settings: Settings, native: bool = False, host: str = "127.0.0.1", port: int = 8080,
        show: bool = True, password: str = "") -> None:
    """Open the app. With a password, every page asks for it first (see gui/auth.py)."""
    secret = session_secret(settings.learned_path.parent / "cblstudio-session.key")
    if password:
        setup_login(password, secret)

    @ui.page("/")
    def index():
        ui.add_css(CSS + DARK_CSS)
        state: dict = {"result": None, "matches": [], "html": "", "cbls": {}}
        # Dialogs live here, not inside whatever was clicked, so one dialog can close
        # itself and open another (a flagged row in the export checks opens its review).
        dialogs_home = ui.element("div")
        blacklist = Blacklist(settings, dialogs_home)

        async def on_upload(e):
            data = e.file.read() if hasattr(e, "file") else e.content.read()
            if inspect.isawaitable(data):
                data = await data
            state["html"] = data.decode("utf-8", errors="replace") if isinstance(data, bytes) else data
            ui.notify("HTML file loaded")

        async def on_cbl_upload(e):
            data = e.file.read() if hasattr(e, "file") else e.content.read()
            if inspect.isawaitable(data):
                data = await data
            name = getattr(getattr(e, "file", None), "name", "") or getattr(e, "name", "") or f"List {len(state['cbls']) + 1}"
            state["cbls"][name] = data.decode("utf-8-sig", errors="replace") if isinstance(data, bytes) else data
            show_cbls()

        def show_cbls():
            names = list(state["cbls"])
            cbl_loaded.text = (f"{len(names)} CBL file{'s' if len(names) != 1 else ''} loaded: "
                               + ", ".join(n or "(saved list)" for n in names) + ". Click Read lists.") if names else ""
            cbl_clear.visible = bool(names)

        def clear_cbls():
            state["cbls"].clear()
            cbl_upload.reset()
            show_cbls()

        async def do_parse():
            if state.get("adding_events"):
                ui.notify("Still reading the linked pages; wait for it to finish", type="warning")
                return
            try:
                if src.value == "url":
                    if not url.value:
                        ui.notify("Enter a page address first", type="warning")
                        return
                    address = url.value.strip()
                    pre = state.pop("prefetched", None)  # reopening a saved list: the page as it was read
                    page = pre[1] if pre and pre[0] == address else await background.io_bound(fetch, address)
                    result = parse_html(page, url=address)
                    origin = {"kind": "url", "url": address, "content": page}
                elif src.value == "cbl":
                    if not state["cbls"]:
                        ui.notify("Choose a CBL file first", type="warning")
                        return
                    files = list(state["cbls"].items())
                    result = parse_cbls(files)
                    # Kept with their file names, so a reopened list still replaces its file.
                    origin = {"kind": "cbl", "content": json.dumps([{"name": n, "text": t} for n, t in files])}
                elif src.value == "html":
                    if not state["html"]:
                        ui.notify("Choose a saved HTML file first", type="warning")
                        return
                    result = parse_html(state["html"])
                    origin = {"kind": "html", "content": state["html"]}
                else:
                    result = parse_text(text.value or "", title=list_title.value or "Reading List")
                    origin = {"kind": "text", "content": text.value or "", "list_title": list_title.value or ""}
            except (FetchError, CBLError) as e:
                ui.notify(str(e), type="negative", multi_line=True, timeout=10000)
                return
            state["result"], state["matches"] = result, []
            state["origin"] = {**origin, "title": result.title}
            state["merges"] = []
            state["source"] = url.value.strip() if src.value == "url" else result.source
            state["include"] = {i: not pl.optional for i, pl in enumerate(result.lists)}
            state["timeline"] = is_timeline(result)
            if result.year_range and not (y1.value and y2.value):
                y1.value, y2.value = result.year_range
                ui.notify(f"Year range {result.year_range[0]}-{result.year_range[1]} taken from the page")
            show_parsed(result)
            match_btn.enable()
            export_btn.disable()
            if is_timeline(result):  # a timeline is only links: read each reading order now
                await include_events(result)

        def list_head(pl) -> str:
            head = f"{'Part ' + pl.part + ' · ' if pl.part else ''}{pl.title} · {pl.issue_count} issues"
            if pl.optional:
                head += "  (looks like extra reading, so it's left out until you tick it)"
            return head

        def show_parsed(result: ImportResult):
            out.clear()
            with out:
                summary = ui.label().classes("text-lg font-semibold")

                def update_summary():
                    summary.text = (f"{result.title}: {len(result.lists)} list(s), "
                                    f"{sum(pl.issue_count for pl in result.lists)} issues")

                update_summary()
                ui.label("✕ crosses out a line; ↺ brings back a skipped one (a one-shot listed without "
                         "a number, say) so it's matched too.").classes("text-sm text-grey-7")
                cards = event_lines(result)
                if cards:
                    stated = sum(int(m.group(1)) for c in cards if (m := re.match(r"(\d+)\s+issues?", c.reason)))
                    with ui.row().classes("w-full items-center gap-3 p-2 rounded bg-blue-1 text-blue-10"):
                        ui.icon("call_split").classes("text-xl")
                        ui.label(f"This page links {len(cards)} event{'s' if len(cards) != 1 else ''} instead of listing "
                                 f"their issues" + (f" ({stated:,} issues by its cards)" if stated else "")
                                 + ": " + ", ".join(c.text for c in cards) + ".").classes("text-sm grow")
                        events_btn = ui.button("Include events", icon="playlist_add")
                        async def add_events(btn=events_btn):
                            btn.disable()  # one click: reading the events takes a while
                            await include_events(result)

                        events_btn.on_click(lambda: add_events())
                        events_btn.props("unelevated dense no-caps color=primary") \
                            .tooltip("Read each event's page and put its issues where its card is")
                for idx, pl in enumerate(result.lists):
                    with ui.row().classes("w-full items-start no-wrap gap-2"):
                        ui.checkbox(value=state["include"].get(idx, True)).props("dense").tooltip(
                            "Include this list when matching and exporting").on_value_change(
                            lambda e, idx=idx: state["include"].__setitem__(idx, e.value))
                        expansion = ui.expansion(list_head(pl)).classes("w-full border rounded grow")
                    with expansion:
                        box = ui.column().classes("w-full gap-0")
                    draw_lines(pl, box, expansion, update_summary)
                if len(result.lists) >= 2:
                    ui.button("Merge ticked lists…", icon="merge", on_click=lambda: merge_dialog(result)) \
                        .props("outline dense no-caps") \
                        .tooltip("Put the ticked lists together, in page order, as one list (one CBL)")
                if result.preamble:
                    with ui.expansion(f"Skipped outside any list · {len(result.preamble)} lines").classes("w-full"):
                        for line in result.preamble:
                            ui.label(f"{line.text[:120]}   ({line.reason})").classes("line-skip")

        async def include_events(result: ImportResult, quiet: bool = False):
            """Follow the page's event links and put each event's issues where its card is."""
            if state.get("adding_events"):
                return  # already running
            state["adding_events"] = True
            step = {"text": "Reading the events"}
            page_range = result.year_range
            note = ui.notification(step["text"] + "…", spinner=True, timeout=None)
            ticker = ui.timer(0.4, lambda: setattr(note, "message", step["text"] + "…"))
            pages = _follow_fetch(settings)
            match_btn.disable()  # the lists are still filling: matching now would match empty lists
            read_btn.disable()
            try:
                events, added, problems = await background.io_bound(
                    expand_events, result, pages, lambda t: step.__setitem__("text", t))
            finally:
                state["adding_events"] = False
                ticker.cancel()
                note.dismiss()
                match_btn.enable()
                read_btn.enable()
            if state.get("origin") is not None:
                state["origin"]["options"] = {**state["origin"].get("options", {}), "events": True}
            state["matches"] = []
            export_btn.disable()
            # Widen the year range to the events' years, unless you typed your own.
            mine = y1.value and y2.value and (int(y1.value), int(y2.value)) != tuple(page_range or ())
            if result.year_range and not mine:
                y1.value, y2.value = result.year_range
            show_parsed(result)
            if not quiet or problems:
                kind = "reading order" if state.get("timeline") else "event"
                saved = f" ({pages.hits} from saved copies)" if pages.hits else ""
                # show_parsed has just replaced the button that started this, and a message can't be
                # sent from a deleted element: send it from one that stays.
                with dialogs_home:
                    ui.notify(f"Added {added:,} issues from {events} {kind}{'s' if events != 1 else ''}{saved}"
                              + (f"; {len(problems)} couldn't be read: " + "; ".join(problems[:3]) if problems else "")
                              + ". Match to continue.", type="warning" if problems else "positive", multi_line=True)

        def merge_dialog(result: ImportResult):
            """Name the merged list, then put the ticked lists together."""
            picked = [i for i, _ in enumerate(result.lists) if state["include"].get(i)]
            if len(picked) < 2:
                ui.notify("Tick at least two lists to merge", type="warning")
                return
            with dialogs_home, ui.dialog().props("no-backdrop-dismiss") as dialog, \
                    ui.card().classes("w-[36rem] max-w-full gap-2"):
                ui.label(f"Merge {len(picked)} lists into one").classes("text-lg font-semibold")
                for i in picked:
                    pl = result.lists[i]
                    ui.label(f"{'Part ' + pl.part + ' · ' if pl.part else ''}{pl.title} · {pl.issue_count} issues") \
                        .classes("text-sm")
                name = ui.input("Name of the merged list", value=result.title).classes("w-full") \
                    .props("outlined autofocus")
                ui.label("The issues stay in page order. Reading the lists again undoes the merge.") \
                    .classes("text-xs text-gray-500")

                def go():
                    before = len(result.lists)
                    ids = [[result.lists[i].part, result.lists[i].title] for i in picked]
                    at = merge_lists(result, picked, name.value or result.title)
                    state.setdefault("merges", []).append({"title": result.lists[at].title, "lists": ids})
                    if state.get("origin") is not None:
                        state["origin"]["merges"] = state["merges"]
                    # The merged list is ticked; the others keep their ticks, in order.
                    old = state["include"]
                    others_old = [i for i in range(before) if i not in picked]
                    others_new = [i for i in range(len(result.lists)) if i != at]
                    state["include"] = {new: old.get(prev, True) for new, prev in zip(others_new, others_old)}
                    state["include"][at] = True
                    state["matches"] = []
                    export_btn.disable()
                    show_parsed(result)
                    ui.notify(f"Merged {len(picked)} lists into “{result.lists[at].title}”")
                    dialog.close()

                name.on("keydown.enter", go)
                with ui.row().classes("w-full justify-end"):
                    ui.button("Cancel", on_click=dialog.close).props("flat")
                    ui.button("Merge", icon="merge", on_click=go)
            dialog.on_value_change(lambda e: None if e.value else dialog.delete())
            dialog.open()

        def draw_lines(pl, box, expansion, update_summary):
            """A list's lines in Read lists, each with ✕ (cross out) or ↺ (bring back)."""
            def changed():
                state["matches"] = []
                export_btn.disable()
                expansion.text = list_head(pl)
                update_summary()
                draw_lines(pl, box, expansion, update_summary)

            def drop(i):
                pl.lines[i] = cross_out(pl.lines[i])
                changed()

            def restore(i):
                with dialogs_home, ui.dialog().props("no-backdrop-dismiss") as dialog, ui.card().classes("w-[36rem] max-w-full"):
                    ui.label("Bring back as an issue line").classes("text-lg font-semibold")
                    ui.label("Give it a series and an issue number, e.g. G.O.D.S.: One World Under Doom #1 "
                             "or Avengers (1963) #4-6.").classes("text-sm text-grey-7")
                    field = ui.input(value=suggested_issue_text(pl.lines[i].text)).props("autofocus outlined")                         .classes("w-full")
                    problem = ui.label().classes("text-negative text-sm")

                    def apply():
                        line = bring_back((field.value or "").strip())
                        if line.kind != "issue":
                            problem.text = f"Still can't read it as an issue line ({line.reason})."
                            return
                        pl.lines[i] = line
                        dialog.close()
                        changed()

                    field.on("keydown.enter", apply)
                    with ui.row().classes("w-full justify-end"):
                        ui.button("Cancel", on_click=dialog.close).props("flat")
                        ui.button("Bring back", on_click=apply)
                dialog.open()

            box.clear()
            with box:
                for i, line in enumerate(pl.lines):
                    if line.kind == "heading":
                        continue
                    if line.kind in ("event", "event-added"):
                        with ui.row().classes("w-full items-center no-wrap gap-1 pl-1"):
                            ui.icon("call_split").classes("text-primary")
                            text = (f"Event: {line.text}   ({line.reason})" if line.kind == "event-added" else
                                    f"Event: {line.text}   ({line.reason}; not included: Include events adds them)")
                            ui.label(text).classes("text-sm text-primary")
                        continue
                    with ui.row().classes("w-full items-center no-wrap gap-1"):
                        if line.kind == "issue":
                            ui.button(icon="close", on_click=lambda i=i: drop(i)).props("flat round dense size=sm")                                 .classes("text-grey-6").tooltip("Cross out: leave this line out")
                            n = len(line.numbers)
                            ui.label(f"{line.text}   →  {n} issue{'s' if n > 1 else ''}").classes("line-issue")
                        else:
                            ui.button(icon="undo", on_click=lambda i=i: restore(i))                                 .props("flat round dense size=sm").classes("text-grey-6")                                 .tooltip("Bring back as an issue line")
                            ui.label(f"{line.text}   ({line.reason})").classes("line-skip")

        async def do_match():
            if not settings.localcv_path:
                ui.notify("Set localcv_path in cblstudio.toml first", type="negative")
                return
            if state.get("adding_events"):
                ui.notify("Still reading the linked pages; Match when they're in", type="warning")
                return
            years = None
            if y1.value and y2.value:
                years = (int(y1.value), int(y2.value))
            spinner.visible = True
            try:
                chosen_lists = [pl for i, pl in enumerate(state["result"].lists) if state["include"].get(i)]
                if not chosen_lists:
                    ui.notify("Tick at least one list to match", type="warning")
                    return
                matches = await background.io_bound(_match_all, settings, chosen_lists, years,
                                                    state.get("source", ""))
            except FileNotFoundError as e:
                ui.notify(str(e), type="negative")
                return
            except Exception as e:  # show the problem instead of failing silently
                ui.notify(f"Matching failed: {type(e).__name__}: {e}", type="negative", multi_line=True, timeout=0,
                          close_button=True)
                raise
            finally:
                spinner.visible = False
            state["matches"] = matches
            state["years"] = years
            names = _saved_names(settings, [m.key for m in matches if m.key])
            from_cbl = (state.get("origin") or {}).get("kind") == "cbl"
            # A CBL file keeps its own file name, so sharing it replaces that file in the repository.
            for lm in matches:
                stem = lm.parsed.source_file if from_cbl and lm.parsed else ""
                lm.name = names.get(lm.key, lm.name) or ((stem or lm.title) if from_cbl else "")
                if stem:
                    lm.cbl_file = (stem, lm.title)
            track(*matches)
            state["opened"] = set()  # a new match starts with every list closed
            # A timeline's lists span decades: each is named by its own years instead.
            if not years and not state.get("timeline") and (suggested := suggest_year_range(matches, [set(out_of_place(m)) for m in matches])):
                y1.value, y2.value = suggested
                ui.notify(f"Suggested year range {suggested[0]}-{suggested[1]} from confident matches. "
                          "Match again to use it.")
            show_matches()
            export_btn.enable()
            replayed = sum(m.saved_edits for m in matches)
            skipped = sum(m.skipped_edits for m in matches)
            if replayed or skipped:
                ui.notify(f"Applied {replayed} of your saved edits to these lists"
                          + (f"; {skipped} no longer fit (their rows aren't in the list any more)" if skipped else "")
                          + ".", multi_line=True)

        def show_matches():
            """Every matched list. A few are drawn open; with more than OPEN_UP_TO (a timeline's
            32, say) each starts closed and its table is built when you open it: building
            them all at once froze the browser long enough to lose the connection."""
            out.clear()
            matches = state["matches"]
            heads = state["heads"] = {}
            opened = state.setdefault("opened", set())
            with out:
                if len(matches) <= OPEN_UP_TO:
                    for lm in matches:
                        with ui.column().classes("w-full gap-3") as box:
                            list_view(lm, box)
                    return
                ui.label(f"{len(matches)} lists: open one to see and fix its matches. "
                         "Export CBLs exports every ticked list, opened or not.").classes("text-sm text-gray-500")
                for lm in matches:
                    expansion = ui.expansion(list_summary(lm)).classes("w-full border rounded") \
                        .props("header-class=text-base")
                    with expansion:
                        box = ui.column().classes("w-full gap-3")
                    heads[id(box)] = (expansion, lm)

                    def on_open(e, lm=lm, box=box):
                        if e.value:
                            opened.add(id(lm))
                            if not box.default_slot.children:  # first time open: build it now
                                with box:
                                    list_view(lm, box)
                        else:
                            opened.discard(id(lm))

                    expansion.on_value_change(on_open)
                    if id(lm) in opened:  # drawn again (after a review, say): keep it open
                        expansion.value = True

        def track(*lists: ListMatch):
            """Save these lists' progress for the Saved lists tab."""
            try:
                _track(settings, state.get("origin"), state.get("years"), [(lm, list_name(lm)) for lm in lists])
            except Exception as e:  # never let bookkeeping get in the way of the work
                ui.notify(f"Couldn't update saved lists: {e}", type="warning")

        def redraw(lm: ListMatch, box, focus: int | None = None):
            """Draw one list again after a change, keeping your place (row `focus`).

            The page's scroll position is put back too: while the list is redrawn the
            page is briefly shorter, and the browser would otherwise jump up."""
            with box:  # works from a dialog that is about to close, too
                ui.run_javascript("window.__cblScrollY = window.scrollY")
            track(lm)
            box.clear()
            if head := state.get("heads", {}).get(id(box)):
                head[0].text = list_summary(lm)  # the closed list's counts, kept current
            with box:
                list_view(lm, box, focus)
                ui.timer(0.35, lambda: ui.run_javascript(
                    "if (window.__cblScrollY != null) window.scrollTo(0, window.__cblScrollY)"), once=True)

        def refresh(lm: ListMatch, box, row: int):
            """After a change made in the review window: redraw that list at that row, or
            every list when the window was opened from somewhere without one (export checks)."""
            if box is not None:
                redraw(lm, box, row)
            else:
                show_matches()

        def list_summary(lm: ListMatch, flags: dict | None = None) -> str:
            flags = out_of_place(lm) if flags is None else flags
            c = lm.counts()
            gone = lm.deleted_count()
            return (f"{'Part ' + lm.part + ' · ' if lm.part else ''}{lm.title}  ·  "
                    f"{c[OK]} matched, {c[REVIEW]} to review, {c[MISS]} unmatched"
                    + (f", {len(flags)} out of place" if flags else "")
                    + (f", {gone} deleted" if gone else ""))

        def list_view(lm: ListMatch, box, focus: int | None = None):
            """One list: summary, timeline chart, jump buttons, and the grid, all linked."""
            flags = out_of_place(lm)
            ui.label(list_summary(lm, flags)).classes("text-lg font-semibold")
            saved = _edit_count(settings, lm)
            if saved:
                with ui.row().classes("items-center gap-2"):
                    note = f"Your edits to this list are saved ({saved}) and come back when you match it again."
                    if lm.skipped_edits:
                        note += f" {lm.skipped_edits} didn't fit this time."
                    ui.label(note).classes("text-sm text-gray-500")
                    ui.button("Forget edits", icon="history", on_click=lambda: forget_edits(lm, box)) \
                        .props("flat dense color=negative")
            for label, series, year, number in _replacements_in(settings, lm):
                n = sum(1 for r in lm.rows if (r.entry.note or "") == f"replaces {label}")
                with ui.row().classes("items-center gap-2"):
                    ui.label(f"{label} is replaced by {n} line{'s' if n != 1 else ''} you remembered (in every "
                             "list that has it).").classes("text-sm text-gray-500")
                    ui.button("Forget replacement", icon="history",
                              on_click=lambda label=label, key=(series, year, number): forget_replacement(lm, box, label, key)) \
                        .props("flat dense color=negative")
            with ui.row().classes("w-full items-center no-wrap gap-2"):
                name_box = ui.input("List name (file name for the .cbl)", value=list_name(lm))                     .classes("grow").props("dense outlined")
                ui.label(".cbl").classes("text-sm text-gray-500")

                def on_name(e, lm=lm):
                    typed = (e.value or "").strip()
                    lm.name = "" if typed == suggested_name(lm) else typed  # matching the default = not overridden

                def reset_name(lm=lm, box=name_box):
                    lm.name = ""
                    box.value = suggested_name(lm)

                name_box.on_value_change(on_name)
                name_box.on("blur", lambda _, lm=lm: track(lm))
                # Show the name as it will be written: ":" and "/" become "-", and so on.
                name_box.on("blur", lambda _, box=name_box: box.set_value(safe_filename(box.value or "")))
                ui.button(icon="restart_alt", on_click=reset_name).props("flat dense round")                     .tooltip("Back to the default name from the template")

            mylar = state.setdefault("mylar", {}).get(id(lm))  # set by Check Mylar
            mylar_rows = [_mylar_status(mylar, r) for r in lm.rows]
            targets = {
                "miss": [i for i, r in enumerate(lm.rows) if r.status == MISS and not r.deleted],
                "review": [i for i, r in enumerate(lm.rows) if r.status == REVIEW and not r.deleted],
                "flag": sorted(flags),
                "mylar": [i for i, st in enumerate(mylar_rows) if _mylar_missing(st)],
            }
            cursor: dict = {"row": None}

            async def go(idx: int):
                """Scroll the grid to a row, select it, and remember it for "Open in review".

                Finds the row by its id, not its position, so it works while the grid is
                sorted, filtered or searched; says so if a filter is hiding the row.
                """
                cursor["row"] = idx
                r = lm.rows[idx]
                why = f" · {flags[idx]}" if idx in flags else ""
                label = "Deleted" if r.deleted else STATUS_LABEL[r.status]
                selected.text = f"Row {idx + 1}: {_pasted(r)} · {label}{why}"
                open_btn.enable()
                shown = await ui.run_javascript(f"""
                    const api = getElement({grid.id})?.api;
                    const node = api?.getRowNode("{idx}");
                    if (!node || !node.displayed) return false;
                    api.ensureNodeVisible(node, "middle");
                    node.setSelected(true, true);
                    return true;
                """)
                if not shown:
                    ui.notify(f"Row {idx + 1} is hidden by a column filter or the search. "
                              "Clear them to see it in the table.", type="warning")

            async def step(kind: str, direction: int):
                rows = targets[kind]
                if not rows:
                    return
                cur = cursor["row"]
                if direction > 0:
                    nxt = next((i for i in rows if cur is None or i > cur), rows[0])
                else:
                    nxt = next((i for i in reversed(rows) if cur is None or i < cur), rows[-1])
                await go(nxt)

            def set_chart_date(e):
                state["chart_date"] = e.value
                redraw(lm, box, cursor["row"])

            def sort_by(kind: str):
                lm.sort_rows(kind)
                _save_edit(settings, lm, "sort", "", kind)
                redraw(lm, box)
                ui.notify({"cover": "Sorted by cover date, earliest first",
                           "publish": "Sorted by publish date, earliest first",
                           "list": "Back in the list's own order"}[kind])

            chart_date = state.get("chart_date", "cover")
            with ui.row().classes("w-full items-center gap-3"):
                ui.label("Chart").classes("text-sm text-gray-500")
                ui.toggle(DATE_KINDS, value=chart_date, on_change=set_chart_date).props("dense no-caps")
                ui.space()
                with ui.button("Sort list", icon="sort").props("outline dense no-caps"):
                    with ui.menu():
                        ui.menu_item("By cover date, earliest first", on_click=lambda: sort_by("cover"))
                        ui.menu_item("By publish date, earliest first", on_click=lambda: sort_by("publish"))
                        back = ui.menu_item("Back to the list's own order", on_click=lambda: sort_by("list"))
                        if all(r.seq is None for r in lm.rows):
                            back.disable()
            options = _timeline(lm, flags, chart_date)
            if options:
                async def on_point(e):
                    value = e.value if isinstance(e.value, list) else (e.data or {}).get("value")
                    if value:
                        await go(int(value[0]) - 1)

                ui.echart(neutral_chart(options), on_point_click=on_point).classes("w-full").style("height: 260px")

            with ui.row().classes("w-full items-center gap-4 flex-wrap"):
                kinds = [("miss", "No match", "red-8"), ("review", "Review", "amber-9"),
                         ("flag", "Out of place", "red-8")]
                if mylar is not None:
                    kinds.append(("mylar", "Not in your collection", "red-8"))
                for kind, label, color in kinds:
                    n = len(targets[kind])
                    with ui.row().classes("items-center gap-0 no-wrap"):
                        prev_btn = ui.button(icon="chevron_left", on_click=lambda k=kind: step(k, -1)) \
                            .props(f"flat dense round color={color}").tooltip(f"Previous: {label.lower()}")
                        ui.label(f"{label} · {n}").classes("text-sm px-1")
                        next_btn = ui.button(icon="chevron_right", on_click=lambda k=kind: step(k, 1)) \
                            .props(f"flat dense round color={color}").tooltip(f"Next: {label.lower()}")
                        if not n:
                            prev_btn.disable()
                            next_btn.disable()
                open_btn = ui.button("Open in review", on_click=lambda: pick(lm, grid, cursor["row"], box)) \
                    .props("outline dense")
                open_btn.disable()
                mylar_btn = ui.button("Check Mylar again" if mylar is not None else "Check Mylar", icon="sync",
                                      on_click=lambda: check_mylar(lm, box, mylar_btn)).props("outline dense")
                if not (settings.mylar_url and settings.mylar_api_key):
                    mylar_btn.disable()
                    mylar_btn.tooltip("Set [mylar] url and api_key in cblstudio.toml (or CBLSTUDIO_MYLAR_URL "
                                      "and CBLSTUDIO_MYLAR_API_KEY) to compare this list with Mylar")
                else:
                    mylar_btn.tooltip("Which volumes Mylar tracks, and each issue's status there")
            if mylar is not None:
                mylar_summary(lm, box, mylar, mylar_rows)
            selected = ui.label("Click a point on the chart or use the arrows to jump to a row.") \
                .classes("text-sm text-gray-500")

            # Search across all columns, plus a filter box under every column header.
            with ui.row().classes("w-full items-center gap-2 no-wrap"):
                search = ui.input(placeholder="Search this list (any column)") \
                    .props("dense outlined clearable").classes("grow")
                ui.button("Clear filters", on_click=lambda: (
                    search.set_value(""), grid.run_grid_method("setFilterModel", None))).props("flat dense")
                async def open_add_lines():
                    # After the row selected in the table (a click selects it), else the last row
                    # you jumped to with the chart or arrows, else the end of the list.
                    selected_row = await ui.run_javascript(f"""
                        const n = getElement({grid.id})?.api?.getSelectedNodes()[0];
                        return n ? n.data.row : null;
                    """)
                    add_lines(lm, box, selected_row if selected_row is not None else cursor["row"])

                ui.button("Add lines", icon="playlist_add", on_click=open_add_lines).props("outline dense") \
                    .tooltip("Add issues to this list, after the selected row or anywhere you choose")
            search.on_value_change(lambda e: grid.run_grid_method("setGridOption", "quickFilterText", e.value or ""))

            grid = ui.aggrid(full_text_tooltips({
                "defaultColDef": {"filter": "agTextColumnFilter", "floatingFilter": True,
                                  "sortable": True, "resizable": True},
                "columnDefs": [
                    {"headerName": "", "colId": "act", "width": 52, "filter": False, "sortable": False,
                     "headerTooltip": "Delete a row (it stays, struck out, and isn't written) or bring it back",
                     ":cellRenderer": "(p) => { const s = document.createElement('span');"
                                      " s.className = 'row-act material-icons';"
                                      " s.textContent = p.data.deleted ? 'undo' : 'close';"
                                      " s.title = p.data.deleted ? 'Bring this row back' : 'Delete this row';"
                                      " return s; }"},
                    {"headerName": "#", "field": "n", "width": 80, "filter": "agNumberColumnFilter"},
                    {"headerName": "", "field": "flag", "width": 56, "tooltipField": "flag_why"},
                    {"headerName": "Pasted as", "field": "pasted", "flex": 2},
                    {"headerName": "ComicVine match", "field": "match", "flex": 2},
                    {"headerName": "Publisher", "field": "publisher", "flex": 1},
                    {"headerName": "Cover date", "field": "cover", "width": 130},
                    {"headerName": "Publish date", "field": "publish", "width": 130,
                     "headerTooltip": "When it went on sale (ComicVine's store date); often missing before 2000"},
                    {"headerName": "Score", "field": "score", "width": 100, "filter": "agNumberColumnFilter"},
                    {"headerName": "Status", "field": "label", "width": 120},
                    *([{"headerName": "Mylar", "field": "mylar", "width": 140,
                        "headerTooltip": "The issue's status in Mylar, or Not tracked when Mylar doesn't have "
                                         "the series",
                        "cellClassRules": {
                            "mylar-have": "['downloaded','archived'].includes((x || '').toLowerCase())",
                            "mylar-wanted": "['wanted','snatched'].includes((x || '').toLowerCase())",
                            "mylar-missing": "x == 'Not tracked' || x == 'Not in Mylar'",
                            "mylar-other": "x && !['downloaded','archived','wanted','snatched'].includes("
                                           "x.toLowerCase()) && x != 'Not tracked' && x != 'Not in Mylar'",
                        }}] if mylar is not None else []),
                ],
                "rowData": _grid_rows(lm, flags, mylar),
                ":getRowId": "(params) => String(params.data.row)",
                "rowClassRules": {
                    "row-ok": 'data.status == "ok" && !data.deleted',
                    "row-review": 'data.status == "review" && !data.deleted',
                    "row-miss": 'data.status == "miss" && !data.deleted',
                    "row-deleted": "data.deleted",
                },
                "rowSelection": "single",
                "tooltipShowDelay": 200,
            })).classes("w-full").style("height: 420px")

            def on_cell(e):
                idx = e.args["data"]["row"]
                if e.args.get("colId") == "act":
                    toggle_deleted(lm, box, idx)
                else:
                    pick(lm, grid, idx, box)

            grid.on("cellClicked", on_cell)
            if focus is not None and 0 <= focus < len(lm.rows):
                ui.timer(0.3, lambda: go(focus), once=True)

        async def check_mylar(lm: ListMatch, box, button):
            """Compare this list with Mylar and show each issue's status in the table."""
            volume_ids = [r.group.chosen.volume.id for r in lm.rows
                          if r.issue and r.group.chosen and not r.deleted]
            if not volume_ids:
                ui.notify("No matched rows to check", type="warning")
                return
            button.disable()
            step = {"text": "Asking Mylar which series you track"}
            note = ui.notification(step["text"] + "…", spinner=True, timeout=None)
            ticker = ui.timer(0.4, lambda: setattr(note, "message", step["text"] + "…"))
            try:
                check = await background.io_bound(_check_mylar, settings, volume_ids,
                                                  lambda t: step.__setitem__("text", t))
            except MylarError as e:
                ui.notify(str(e), type="negative", multi_line=True)
                button.enable()
                return
            finally:
                ticker.cancel()
                note.dismiss()
            state.setdefault("mylar", {})[id(lm)] = check
            if check.errors:
                ui.notify(f"{len(check.errors)} series couldn't be read from Mylar: " + "; ".join(check.errors[:3]),
                          type="warning", multi_line=True)
            redraw(lm, box, None)

        def mylar_summary(lm: ListMatch, box, check: ListCheck, statuses: list[str]):
            """What Check Mylar found: volumes tracked, issues by status, and missing volumes to add."""
            vols: dict[int, dict] = {}
            for r, st in zip(lm.rows, statuses):
                if not st:
                    continue
                v = r.group.chosen.volume
                entry = vols.setdefault(v.id, {"volume": v, "rows": 0})
                entry["rows"] += 1
            missing = [e for vid, e in vols.items() if vid not in check.tracked]
            counts: dict[str, int] = {}
            for st in statuses:
                if st:
                    counts[st] = counts.get(st, 0) + 1
            have = sum(n for st, n in counts.items() if st.lower() in MYLAR_HAVE)
            order = sorted(counts, key=lambda st: (st.lower() not in MYLAR_HAVE, st == "Not tracked", -counts[st]))
            with ui.row().classes("w-full items-center gap-3 flex-wrap"):
                ui.label(f"Mylar: {len(vols) - len(missing)} of {len(vols)} volumes tracked · "
                         f"you have {have} of {sum(counts.values())} issues").classes("text-sm font-semibold")
                ui.label(" · ".join(f"{counts[st]} {st.lower().replace('mylar', 'Mylar')}" for st in order)).classes("text-sm text-gray-500")
                skipped = [(i, r) for i, (r, st) in enumerate(zip(lm.rows, statuses)) if st.lower() == "skipped"]
                if skipped:
                    ui.button(f"Mark {len(skipped)} skipped as Wanted…", icon="playlist_add_check",
                              on_click=lambda: mark_wanted(lm, box, check, skipped))                         .props("outline dense color=primary")
                if missing:
                    ui.button(f"Add {len(missing)} missing volume{'s' if len(missing) != 1 else ''} to Mylar…",
                              icon="add", on_click=lambda: add_to_mylar(lm, box, missing)) \
                        .props("outline dense color=primary")

        def mark_wanted(lm: ListMatch, box, check: ListCheck, skipped: list[tuple[int, object]]):
            """Pick which skipped issues Mylar should want (and search for)."""
            with dialogs_home, ui.dialog().props("no-backdrop-dismiss") as dialog,                     ui.card().classes("w-[40rem] max-w-full gap-2"):
                ui.label("Mark as Wanted in Mylar").classes("text-lg font-semibold")
                ui.label("Mylar starts searching for each issue you mark, straight away, using your "
                         "download settings.").classes("text-sm text-gray-500")
                boxes = []
                with ui.column().classes("w-full gap-0 max-h-96 overflow-auto"):
                    for i, r in skipped:
                        v = r.group.chosen.volume
                        mid = check.mylar_issue(v.id, r.issue.id, r.issue.number)
                        cb = ui.checkbox(f"Row {i + 1}: {v.name} ({v.start_year}) #{r.issue.number}",
                                         value=mid is not None)
                        if mid is None:
                            cb.disable()
                            cb.tooltip("Mylar didn't give this issue's id, so it can't be marked from here")
                        boxes.append((cb, v.id, mid, r.issue.number))
                with ui.row().classes("w-full items-center gap-2 mt-2"):
                    want_btn = ui.button("Mark as Wanted", icon="playlist_add_check")
                    ui.button("Cancel", on_click=dialog.close).props("flat")

                async def go_want():
                    chosen = [(vid, mid, num) for cb, vid, mid, num in boxes if cb.value and mid]
                    if not chosen:
                        ui.notify("Tick at least one issue", type="warning")
                        return
                    want_btn.disable()
                    done, errors = await background.io_bound(_mylar_want, settings, [mid for _, mid, _ in chosen])
                    for vid, mid, num in chosen:
                        if mid in done:
                            check.set_status(vid, mid, num, "Wanted")
                    msg = f"Marked {len(done)} issue(s) Wanted; Mylar is searching for them."
                    if errors:
                        msg += f" {len(errors)} failed: " + "; ".join(errors[:3])
                    ui.notify(msg, type="warning" if errors else "positive", multi_line=True, timeout=8000)
                    redraw(lm, box, None)
                    dialog.close()

                want_btn.on_click(go_want)
            dialog.on_value_change(lambda e: None if e.value else dialog.delete())
            dialog.open()

        def add_to_mylar(lm: ListMatch, box, missing: list[dict]):
            """Pick which of the list's untracked volumes to add to Mylar."""
            with dialogs_home, ui.dialog().props("no-backdrop-dismiss") as dialog, \
                    ui.card().classes("w-[40rem] max-w-full gap-2"):
                ui.label("Add to Mylar").classes("text-lg font-semibold")
                ui.label("Mylar will start tracking these series and look for their issues, following "
                         "its own settings.").classes("text-sm text-gray-500")
                boxes = []
                for e in sorted(missing, key=lambda e: (e["volume"].name.lower(), e["volume"].start_year or 0)):
                    v = e["volume"]
                    boxes.append((v.id, ui.checkbox(
                        f"{v.name} ({v.start_year}) · {v.publisher or 'unknown publisher'} · "
                        f"{e['rows']} issue{'s' if e['rows'] != 1 else ''} in this list", value=True)))
                with ui.row().classes("w-full items-center gap-2 mt-2"):
                    add_btn = ui.button("Add to Mylar", icon="add")
                    ui.button("Cancel", on_click=dialog.close).props("flat")

                async def go_add():
                    ids = [vid for vid, cb in boxes if cb.value]
                    if not ids:
                        ui.notify("Tick at least one series", type="warning")
                        return
                    add_btn.disable()
                    added, errors = await background.io_bound(_mylar_add, settings, ids)
                    check = state.get("mylar", {}).get(id(lm))
                    if check is not None:
                        check.tracked.update(added)
                        for vid in added:
                            check.issues[vid] = {}  # Mylar fetches the issues in the background
                    msg = f"Added {len(added)} series to Mylar. It fetches their issues in the background: " \
                          "Check Mylar again in a minute for their status."
                    if errors:
                        msg += f" {len(errors)} failed: " + "; ".join(errors[:3])
                    ui.notify(msg, type="warning" if errors else "positive", multi_line=True, timeout=10000)
                    redraw(lm, box, None)
                    dialog.close()

                add_btn.on_click(go_add)
            dialog.on_value_change(lambda e: None if e.value else dialog.delete())
            dialog.open()

        def toggle_deleted(lm: ListMatch, box, idx: int):
            r = lm.rows[idx]
            lm.set_deleted(idx, not r.deleted)
            _save_edit(settings, lm, "delete" if r.deleted else "restore", row_id(lm, idx))
            ui.notify(f"Row {idx + 1} ({_pasted(r)}) " + (
                "deleted. It stays in the list, struck out, and won't be written." if r.deleted
                else "is back in the list."))
            redraw(lm, box, idx)

        def forget_edits(lm: ListMatch, box):
            saved = _edit_count(settings, lm)
            with dialogs_home, ui.dialog().props("no-backdrop-dismiss") as dialog, ui.card().classes("w-[34rem] max-w-full gap-3"):
                ui.label("Forget your edits to this list?").classes("text-lg font-semibold")
                ui.label(f"The {saved} saved edit(s) (deleted, added and moved rows, and volumes picked for only some rows) are removed and the list is "
                         "matched again as the page has it. Picks you remembered stay, and so do replacements "
                         "(each has its own Forget replacement button).") \
                    .classes("text-sm")
                with ui.row().classes("gap-2"):
                    go_btn = ui.button("Forget edits", color="negative")
                    ui.button("Cancel", on_click=dialog.close).props("flat")

                async def do_forget():
                    go_btn.disable()
                    learned = LearnedDB(settings.learned_path)
                    try:
                        learned.forget_list_edits(lm.key)
                    finally:
                        learned.close()
                    if lm.parsed is None:
                        ui.notify("Edits forgotten. Match again to see the list without them.")
                        dialog.close()
                        return
                    fresh = (await background.io_bound(_match_all, settings, [lm.parsed], state.get("years"),
                                                       state.get("source", "")))[0]
                    fresh.name, fresh.cbl_file = lm.name, lm.cbl_file
                    idx = state["matches"].index(lm)
                    state["matches"][idx] = fresh
                    ui.notify(f"Forgot {saved} edit(s); the list is back to how the page has it.")
                    dialog.close()
                    redraw(fresh, box)

                go_btn.on_click(do_forget)
            dialog.on_value_change(lambda e: None if e.value else dialog.delete())
            dialog.open()

        def forget_replacement(lm: ListMatch, box, label: str, key: tuple):
            """Stop swapping `label` for the lines you remembered, and match the list again."""
            with dialogs_home, ui.dialog().props("no-backdrop-dismiss") as dialog, \
                    ui.card().classes("w-[34rem] max-w-full gap-3"):
                ui.label(f"Forget the replacement for {label}?").classes("text-lg font-semibold")
                ui.label(f"{label} comes back as one line, in this list and every other list that has it. "
                         "You can replace it again from its row.").classes("text-sm")
                with ui.row().classes("gap-2"):
                    go_btn = ui.button("Forget replacement", color="negative")
                    ui.button("Cancel", on_click=dialog.close).props("flat")

                async def go():
                    go_btn.disable()
                    learned = LearnedDB(settings.learned_path)
                    try:
                        learned.forget_replacement(*key)
                    finally:
                        learned.close()
                    fresh = (await background.io_bound(_match_all, settings, [lm.parsed], state.get("years"),
                                                       state.get("source", "")))[0]
                    fresh.name, fresh.cbl_file = lm.name, lm.cbl_file
                    state["matches"][state["matches"].index(lm)] = fresh
                    ui.notify(f"Forgot the replacement: {label} is back as one line.")
                    dialog.close()
                    redraw(fresh, box)

                go_btn.on_click(go)
            dialog.on_value_change(lambda e: None if e.value else dialog.delete())
            dialog.open()

        def add_lines(lm: ListMatch, box, after: int | None):
            """Type issues to add, as you would paste them, and where they go."""
            with dialogs_home, ui.dialog().props("no-backdrop-dismiss") as dialog, ui.card().classes("w-[44rem] max-w-full gap-3"):
                ui.label("Add lines").classes("text-lg font-semibold")
                ui.label("One per line, as you would paste them: \"Amazing Spider-Man (1963) #203-206\", "
                         "\"Avengers (1963) #167-168, 170-177\". Each issue becomes a row.") \
                    .classes("text-sm text-gray-500")
                text_box = ui.textarea(placeholder="Amazing Spider-Man (1963) #203-206") \
                    .classes("w-full").props("outlined autogrow autofocus")
                with ui.row().classes("items-center gap-3"):
                    ui.label("Put them after row").classes("text-sm")
                    default = (after + 1) if after is not None else len(lm.rows)
                    pos_box = ui.number(value=default, min=0, max=len(lm.rows), precision=0) \
                        .classes("w-24").props("dense outlined")
                    ui.label(f"(0 = at the top, {len(lm.rows)} = at the end)").classes("text-xs text-gray-500")
                with ui.row().classes("gap-2"):
                    add_btn = ui.button("Add and match")
                    ui.button("Cancel", on_click=dialog.close).props("flat")

                async def do_add():
                    lines = replacement_lines(text_box.value or "", note="added")
                    if not lines:
                        ui.notify("No issue lines found. Use the form \"Series (Year) #1-3, 5\".", type="warning")
                        return
                    pos = int(pos_box.value if pos_box.value is not None else len(lm.rows))
                    pos = max(0, min(pos, len(lm.rows)))
                    add_btn.disable()
                    try:
                        sub = await background.io_bound(_match_lines, settings, lines, state.get("years"))
                    finally:
                        add_btn.enable()
                    if not sub.rows:
                        ui.notify("Those lines didn't give any issues to add", type="warning")
                        return
                    anchor = row_id(lm, pos - 1) if pos > 0 else TOP
                    new = lm.insert_rows(pos, sub)
                    _save_edit(settings, lm, "add", anchor, (text_box.value or "").strip())
                    c = sub.counts()
                    ui.notify(f"Added {len(new)} row(s) after row {pos}: {c[OK]} matched, {c[REVIEW]} to review, "
                              f"{c[MISS]} unmatched. Click a row to check or change its match.", multi_line=True)
                    dialog.close()
                    redraw(lm, box, new[0])

                add_btn.on_click(do_add)
            dialog.on_value_change(lambda e: None if e.value else dialog.delete())
            dialog.open()

        def pick(lm: ListMatch, grid, row_index: int, box=None):
            row = lm.rows[row_index]
            group = row.group
            # Each issue the group asks for, with the row it sits on and that row's date window.
            member_rows: dict[str, int] = {}
            for i in group.member_idxs:
                member_rows.setdefault(lm.rows[i].entry.number, i)
            windows = {n: row_window(lm, i) for n, i in member_rows.items()}
            here_window = row_window(lm, row_index)
            range_window = year_range_window(state.get("years"))
            # Rows without confirmed neighbors are judged against the list's year range.
            windows = {n: w or range_window for n, w in windows.items()}
            ordered = review_order(group, windows)

            with dialogs_home, ui.dialog().props("no-backdrop-dismiss") as dialog, ui.card().classes("w-[64rem] max-w-full gap-3"):
                with ui.row().classes("w-full items-center no-wrap"):
                    ui.label(f"Row {row_index + 1}: {_pasted(row)}"
                             + ("  (deleted)" if row.deleted else "")).classes("text-lg font-semibold grow")
                    ui.button(icon="close", on_click=dialog.close).props("flat round dense") \
                        .tooltip("Close (Esc)")

                # ---- where this row sits in the reading order ----
                ui.label("Nearby in the reading order").classes("text-sm font-semibold mt-1")
                with ui.element("div").classes("ctx"):
                    for head in ("#", "Pasted as", "Matched to", "Cover date"):
                        ui.label(head).classes("head")
                    lo, hi = max(0, row_index - 3), min(len(lm.rows), row_index + 4)
                    for j in range(lo, hi):
                        r = lm.rows[j]
                        here = " here" if j == row_index else ""
                        c = r.group.chosen
                        matched = (f"{c.volume.name} ({c.volume.start_year}) #{r.issue.number}"
                                   if c and r.issue else "")
                        if r.status != OK and matched:
                            matched += "  (unconfirmed)"
                        for text, cls in ((str(j + 1), "num"), (_pasted(r), ""), (matched, ""),
                                          (date_label(r.issue.cover_date) if r.issue else "", "num")):
                            ui.label(text).classes(f"{cls}{here}").tooltip(text) if text else \
                                ui.label("").classes(f"{cls}{here}")
                if here_window:
                    ui.label(f"Dates that fit between its confirmed neighbors: "
                             f"{month_label(here_window[0])} to {month_label(here_window[1])}").classes("text-sm")
                elif range_window:
                    ui.label(f"No confirmed neighbors yet, so dates are checked against the list's year range: "
                             f"{month_label(range_window[0])} to {month_label(range_window[1])}").classes("text-sm")
                else:
                    ui.label("No confirmed neighbors or year range, so there is no date window to compare against.") \
                        .classes("text-sm text-gray-500")

                # ---- which rows a pick applies to ----
                series_rows, usual = same_series_rows(lm, group)
                scope = rows_table = None

                def chosen_rows() -> list[int]:
                    if scope is None or scope.value == "usual":
                        return usual
                    if scope.value == "one":
                        return [row_index]
                    return sorted(r["idx"] for r in rows_table.selected) if rows_table else usual

                def is_partial() -> bool:
                    return set(chosen_rows()) != set(usual)

                def scope_changed():
                    partial = is_partial()
                    remember_pick.visible = not partial  # it would teach the name one of its volumes
                    partial_note.visible = partial

                def build_rows_table():
                    nonlocal rows_table
                    if rows_table is not None:
                        return
                    data = []
                    for i in series_rows:
                        r, c = lm.rows[i], lm.rows[i].group.chosen
                        pasted = _pasted(r) + (f" ({r.entry.issue_year})" if r.entry.issue_year else "")
                        data.append({
                            "idx": i, "row": i + 1,
                            "pasted": pasted + (f", {r.entry.note}" if r.entry.note else ""),
                            "match": (f"{c.volume.name} ({c.volume.start_year}) #{r.issue.number}"
                                      + ("" if r.status == OK else "  (unconfirmed)")) if c and r.issue else "No match",
                            "date": date_label(r.issue.cover_date) if r.issue else "",
                        })
                    with rows_box:
                        rows_table = ui.table(
                            columns=[{"name": n, "label": label, "field": n, "align": "left"} for n, label in
                                     (("row", "Row"), ("pasted", "In the list"), ("match", "Matched to now"),
                                      ("date", "Cover date"))],
                            rows=data, row_key="idx", selection="multiple", pagination=0,
                            on_select=lambda _: scope_changed()) \
                            .classes("w-full").props("dense flat bordered virtual-scroll hide-bottom") \
                            .style("max-height: 16rem")
                        rows_table.selected = [d for d in data if d["idx"] in set(usual)]

                def change_scope():
                    if scope.value == "choose":
                        build_rows_table()
                    rows_box.visible = scope.value == "choose"
                    scope_changed()

                def use(c: Candidate):
                    idxs, partial = chosen_rows(), is_partial()
                    if not idxs:
                        ui.notify("Tick the rows this volume is for first", type="warning")
                        return
                    vol = f"{c.volume.name} ({c.volume.start_year})"
                    covered = [i for i in idxs if lm.rows[i].entry.number in c.issues]
                    if not covered:
                        ui.notify(f"{vol} has none of these issue numbers.", type="warning")
                        return
                    if partial:
                        apply_to_rows(lm, idxs, c)
                        _save_picks(settings, lm, covered, c.volume.id, partial=True)
                        msg = f"Matched {len(covered)} row(s) of {group.series} to {vol}"
                        if left := len(idxs) - len(covered):
                            msg += f". {left} row(s) you chose aren't in that volume and keep their match"
                        ui.notify(msg + (". Saved with this list." if lm.key else "."), multi_line=True)
                        refresh(lm, box, row_index)
                        dialog.close()
                        return
                    target, more = apply_to_series(lm, group, c)
                    _save_picks(settings, lm, covered, c.volume.id, partial=False)
                    if remember_pick.value:
                        learned = LearnedDB(settings.learned_path)
                        learned.add(group.label, group.year, c.volume.id, c.volume.name, c.volume.start_year, "user")
                        learned.close()
                    moved = len(target.member_idxs)
                    left = len(group.member_idxs) if target is not group else 0
                    msg = f"Matched {moved} row(s) of {group.series} to {vol}"
                    if more:
                        msg += f", plus {more} more row(s) of the same series elsewhere in the list"
                    if left:
                        msg += f". {left} row(s) aren't in that volume and still need a pick"
                    # Notify before closing: the dialog deletes itself on close, and with it
                    # the context a notification would be sent from.
                    ui.notify(msg + (". Saved as a learned match." if remember_pick.value
                                     else ". Not remembered: only this list uses it."), multi_line=True)
                    refresh(lm, box, row_index)
                    dialog.close()

                def card(cand: Candidate):
                    v = cand.volume
                    this_issue = cand.issues.get(row.entry.number)
                    chosen = cand is group.chosen
                    with ui.row().classes("w-full items-start no-wrap gap-3 border rounded p-2"
                                          + (" border-amber-500" if chosen else "")):
                        if this_issue and this_issue.image_url:
                            ui.image(this_issue.image_url).classes("cover-thumb").props("fit=cover")
                        else:
                            ui.element("div").classes("cover-thumb")
                        with ui.column().classes("gap-1 grow min-w-0"):
                            ui.label(f"{v.name} ({v.start_year}) · {v.publisher} · {v.issue_count} issues"
                                     + (f" · {span}" if (span := volume_span(cand)) else "")
                                     + ("  · current pick" if chosen else "")).classes("font-medium")
                            with ui.row().classes("gap-1 flex-wrap"):
                                for n in group.numbers:
                                    iss = cand.issues.get(n)
                                    fit = fits_window(iss, windows.get(n))
                                    kind = ("missing" if not iss else "unknown" if fit is None
                                            else "fit" if fit else "off")
                                    label = f"#{n} · {date_label(iss.cover_date)}" if iss else f"#{n} · not in volume"
                                    this = " chip-this" if n == row.entry.number else ""
                                    ui.label(label).classes(f"chip chip-{kind}{this}").tooltip(
                                        {"fit": "Fits between its neighbors in the list",
                                         "off": "Outside the dates of its neighbors in the list",
                                         "unknown": "No confirmed neighbors to compare against",
                                         "missing": "This volume has no issue with that number"}[kind])
                            ui.label(f"Score {cand.score} · " + "; ".join(cand.reasons)).classes("text-xs text-gray-500")
                            with ui.row().classes("gap-3"):
                                if this_issue:
                                    ui.link(f"Issue #{this_issue.number} on ComicVine", this_issue.url, new_tab=True) \
                                        .classes("text-sm")
                                ui.link("Volume on ComicVine", f"https://comicvine.gamespot.com/volume/4050-{v.id}/",
                                        new_tab=True).classes("text-sm")
                        ui.button("Use this", on_click=lambda c=cand: use(c)).props("" if chosen else "outline")

                # ---- change this row's issue number (the list says 1.5, ComicVine has 1½) ----
                with ui.row().classes("w-full items-center gap-2 no-wrap"):
                    ui.label("Order").classes("text-sm font-semibold")
                    order_box = ui.number(value=row_index + 1, min=1, max=len(lm.rows), step=1, format="%d") \
                        .props("dense outlined").classes("w-24") \
                        .tooltip(f"Where this row goes in the list: 1 to {len(lm.rows)}")
                    order_btn = ui.button("Move").props("outline dense")
                    ui.separator().props("vertical").classes("mx-2")
                    ui.label("Issue number").classes("text-sm font-semibold")
                    number_box = ui.input(value=row.entry.number).props("dense outlined").classes("w-36") \
                        .tooltip("Fractions work too: 1 1/2, 1½ and 1.5 are the same issue")
                    remember_number = ui.checkbox("Remember", value=True) \
                        .tooltip("Use this number whenever this line appears in a list")
                    number_btn = ui.button("Change number").props("outline dense")

                async def change_number():
                    new = (number_box.value or "").strip().lstrip("#").strip()
                    if not new or norm_issue(new) == norm_issue(row.entry.number):
                        ui.notify("Type a different issue number first", type="warning")
                        return
                    line = f"{row.entry.label}{f' ({row.entry.year})' if row.entry.year else ''} #{new}"
                    lines = replacement_lines(line, note=f"was #{row.entry.number}")
                    if not lines:
                        ui.notify(f"“{new}” isn't an issue number I can read", type="warning")
                        return
                    for ln in lines:
                        ln.issue_year = row.entry.issue_year
                        ln.series_mark = row.entry.series_mark
                    number_btn.disable()
                    try:
                        sub = await background.io_bound(_match_lines, settings, lines, state.get("years"))
                    finally:
                        number_btn.enable()
                    if remember_number.value:
                        learned = LearnedDB(settings.learned_path)
                        learned.save_replacement(row.entry.series, row.entry.year, row.entry.number, line,
                                                 name=_pasted(row))
                        learned.close()
                    lm.replace_row(row_index, sub)
                    r0 = sub.rows[0] if sub.rows else None
                    found = (f"{r0.group.chosen.volume.name} ({r0.group.chosen.volume.start_year}) #{r0.issue.number}"
                             if r0 and r0.issue else "no match yet")
                    ui.notify(f"Row {row_index + 1} is now #{new}: {found}"
                              + (". Remembered for future lists." if remember_number.value else "."), multi_line=True)
                    refresh(lm, box, row_index)
                    dialog.close()

                def change_order():
                    try:
                        to = int(order_box.value)
                    except (TypeError, ValueError):
                        ui.notify("Type the row number this issue should be", type="warning")
                        return
                    to = max(1, min(to, len(lm.rows)))
                    if to == row_index + 1:
                        ui.notify(f"It is already row {to}; type a different row number", type="warning")
                        return
                    new_idx, rid, after = move_row(lm, row_index, to - 1)
                    _save_edit(settings, lm, "move", rid, after)
                    ui.notify(f"{_pasted(row)} moved from row {row_index + 1} to row {new_idx + 1}.")
                    refresh(lm, box, new_idx)
                    dialog.close()

                order_btn.on_click(change_order)
                order_box.on("keydown.enter", change_order)
                number_btn.on_click(change_number)
                number_box.on("keydown.enter", change_number)

                # ---- replace this row with other issues (a TPB with its individual issues) ----
                chosen_now = group.chosen
                is_collection = bool(chosen_now and chosen_now.collected) or bool(
                    re.search(r"\b(?:tpb|hc|omnibus|trade paperback|graphic novel)\b", row.entry.series, re.I))
                # Closed by default (an uncommon step); for a collection the issues are filled in
                # ahead of time, so they're ready if you open it.
                with ui.expansion("Replace with individual issues", value=False).classes("w-full border rounded"):
                    ui.label("Type the issues to use instead of this row, one per line, as you would paste them "
                             "(\"Avengers (1963) #167-168, 170-177\"). They take this row's place in the list.")                         .classes("text-sm text-gray-500")
                    replace_box = ui.textarea(placeholder="Avengers (1963) #167-168, 170-177").classes("w-full")                         .props("outlined autogrow")
                    collected_note = ui.label("").classes("text-xs text-gray-500")
                    with ui.row().classes("items-center gap-3"):
                        remember = ui.checkbox("Remember: always replace this line with these issues", value=True)
                        replace_btn = ui.button("Replace row").props("outline")
                        fill_btn = ui.button("Fill from ComicVine description").props("flat dense")

                async def fill_from_description():
                    volume = group.chosen or (group.candidates[0] if group.candidates else None)
                    lines, label = await background.io_bound(
                        _collected_lines, settings, volume.volume.id if volume else None,
                        row.entry.series, row.entry.year)
                    if lines:
                        replace_box.value = "\n".join(lines)
                        collected_note.text = f"From the ComicVine description of {label}. Check it and edit if needed."
                    elif label:
                        collected_note.text = f"The description of {label} doesn't list issues. Type them in."
                    else:
                        collected_note.text = "Couldn't find this collection on ComicVine. Type the issues in."

                async def do_replace():
                    text = (replace_box.value or "").strip()
                    lines = replacement_lines(text, note=f"replaces {_pasted(row)}")
                    if not lines:
                        ui.notify("No issue lines found. Use the form \"Series (Year) #1-3, 5\".", type="warning")
                        return
                    # Only the list's own year range: a collection sits at its publication date, so the
                    # rows around it are years later than the issues it reprints.
                    years = state.get("years")
                    replace_btn.disable()
                    try:
                        sub = await background.io_bound(_match_lines, settings, lines, years)
                    finally:
                        replace_btn.enable()
                    if remember.value:
                        learned = LearnedDB(settings.learned_path)
                        learned.save_replacement(row.entry.series, row.entry.year, row.entry.number, text,
                                                 name=_pasted(row))
                        learned.close()
                    lm.replace_row(row_index, sub)
                    c = sub.counts()
                    ui.notify(f"Replaced row {row_index + 1} with {len(sub.rows)} issue(s): {c[OK]} matched, "
                              f"{c[REVIEW]} to review, {c[MISS]} unmatched"
                              + (". Remembered for future lists." if remember.value else "."), multi_line=True)
                    refresh(lm, box, row_index)
                    dialog.close()

                replace_btn.on_click(do_replace)
                fill_btn.on_click(fill_from_description)
                if is_collection:
                    ui.timer(0.1, fill_from_description, once=True)

                # ---- which rows the pick is for: above the search and the volumes ----
                if len(series_rows) > 1:
                    options = {"one": "Only this row", "choose": "Choose rows"}
                    if len(usual) > 1:
                        options = {"usual": f"{len(usual)} rows of {group.label}", **options}
                    with ui.row().classes("w-full items-center gap-3"):
                        ui.label("Apply my pick to").classes("text-sm font-semibold")
                        scope = ui.toggle(options, value=next(iter(options)), on_change=change_scope) \
                            .props("no-caps dense unelevated padding='2px 12px'")
                    rows_box = ui.column().classes("w-full")
                    rows_box.visible = False
                    ui.label("Rows you leave out keep the match they have, and so do rows whose issue "
                             "the volume doesn't have.").classes("text-xs text-gray-500")

                # ---- search, for when none of the candidates is right ----
                ui.label("Not the right volume? Search").classes("text-sm font-semibold mt-2")
                with ui.row().classes("w-full items-center no-wrap gap-2"):
                    query = ui.input(
                        placeholder="Series name, or a ComicVine volume/issue link or ID",
                        value=group.series,
                    ).classes("grow").props("dense outlined clearable")
                    search_btn = ui.button("Search").props("outline")
                results = ui.column().classes("w-full gap-2")

                async def run_search():
                    q = (query.value or "").strip()
                    if not q:
                        return
                    search_btn.disable()
                    results.clear()
                    with results:
                        ui.spinner()
                    try:
                        found = await background.io_bound(_search, settings, group, q, state.get("years"))
                    except Exception as e:
                        results.clear()
                        with results:
                            ui.label(f"Search failed: {type(e).__name__}: {e}").classes("text-sm text-red-700")
                        raise
                    finally:
                        search_btn.enable()
                    found = review_order(GroupMatch(group.series, group.year, group.numbers, candidates=found),
                                         windows)
                    results.clear()
                    with results:
                        if not found:
                            ui.label(f"No volumes found for “{q}”. Try fewer words, or paste a "
                                     "ComicVine link.").classes("text-sm text-gray-500")
                            return
                        ui.label(f"{min(len(found), 12)} of {len(found)} result(s), those whose dates fit first") \
                            .classes("text-sm text-gray-500")
                        for c in found[:12]:
                            card(c)

                search_btn.on_click(run_search)
                query.on("keydown.enter", run_search)

                # ---- candidates: those whose dates fit come first ----
                shown = ordered[:8]
                if group.chosen and group.chosen not in shown:
                    shown.append(group.chosen)  # always show what the row is matched to now
                # ---- whether "Use this" teaches the matcher: right above the volumes it applies to ----
                remember_pick = ui.checkbox(
                    f"Remember the volume I pick for “{group.label}"
                    f"{f' ({group.year})' if group.year else ''}” in future lists", value=True) \
                    .classes("text-sm mt-2").tooltip("Unticked, your pick only applies to this list")
                partial_note = ui.label("A pick for only some of the rows is saved with this list, not for "
                                        "other lists.").classes("text-xs text-gray-500")
                partial_note.visible = False
                ui.label(f"Candidate volumes ({len(shown)} of {len(ordered)}), "
                         "those whose dates fit first, then the closest").classes("text-sm font-semibold mt-2")
                if not group.candidates:
                    ui.label("No candidate volumes found. Use the search above.").classes("text-sm")
                for cand in shown:
                    card(cand)
                # Delete row sits at the bottom left, well away from the ✕ that closes the window.
                with ui.row().classes("w-full items-center mt-2"):
                    if box is not None:
                        def flip():
                            toggle_deleted(lm, box, row_index)  # before closing: it shows a message
                            dialog.close()

                        ui.button("Bring back row" if row.deleted else "Delete row",
                                  icon="undo" if row.deleted else "delete", on_click=flip) \
                            .props("outline dense no-caps color=" + ("positive" if row.deleted else "negative")) \
                            .tooltip("Deleted rows stay in the list, struck out, and aren't written to the CBL")
                    ui.space()
                    ui.button("Close", on_click=dialog.close).props("flat")
            # Don't leave closed dialogs in the page (closing by button or Escape). A click
            # outside doesn't close it: ending a text selection out there would count as one.
            dialog.on_value_change(lambda e: None if e.value else dialog.delete())
            dialog.open()

        def show_learned():
            """Review learned matches (by default only the ones you picked) and delete them."""
            pending: dict = {"ids": []}

            def load():
                db = LearnedDB(settings.learned_path)
                try:
                    entries = db.entries(picked_only=picked.value)
                finally:
                    db.close()
                grid.options["rowData"] = [{
                    "id": e["id"],
                    "name": e["name"],
                    "year": e["year"] or "",
                    "volume": (e["cv_name"] or "?") if e["volume_id"] is None  # a remembered replacement
                    else f"{e['cv_name'] or '?'} ({e['start_year'] or '?'})",
                    "volume_id": e["volume_id"],
                    "from": "You, in review" if e["source"] == "user" else e["source"],
                    "added": (e["added"] or "").replace("T", " "),
                } for e in entries]
                grid.update()
                count.text = (f"{len(entries)} match(es) you picked" if picked.value
                              else f"{len(entries)} learned match(es), including those seeded from verified lists")
                confirm_row.visible = False

            async def ask_delete():
                rows = await grid.get_selected_rows()
                if not rows:
                    ui.notify("Tick the rows to delete first", type="warning")
                    return
                pending["ids"] = [r["id"] for r in rows]
                names = ", ".join(sorted({f"{r['name']} → {r['volume']}" for r in rows}))
                confirm_text.text = (f"Delete {len(rows)} learned match(es)? {names[:300]}"
                                     f"{'...' if len(names) > 300 else ''}. This can't be undone.")
                confirm_row.visible = True

            def do_delete():
                db = LearnedDB(settings.learned_path)
                try:
                    n = db.delete(pending["ids"])
                finally:
                    db.close()
                ui.notify(f"Deleted {n} learned match(es). Match again to see the effect on the current lists.",
                          multi_line=True)
                load()

            with dialogs_home, ui.dialog().props("no-backdrop-dismiss") as dialog, ui.card().classes("w-[64rem] max-w-full gap-3"):
                ui.label("Learned matches").classes("text-lg font-semibold")
                ui.label("When you pick a volume in review, the pasted name is remembered and used the next time "
                         "it appears. Delete any you no longer want; it only affects future matching.")                     .classes("text-sm text-gray-500")
                with ui.row().classes("w-full items-center gap-4 no-wrap"):
                    picked = ui.switch("Only matches I picked", value=True)
                    search = ui.input(placeholder="Filter by name or volume")                         .props("dense outlined clearable").classes("grow")
                count = ui.label("").classes("text-sm")
                grid = ui.aggrid(full_text_tooltips({
                    "defaultColDef": {"filter": "agTextColumnFilter", "floatingFilter": True,
                                      "sortable": True, "resizable": True},
                    "columnDefs": [
                        {"headerName": "Pasted name", "field": "name", "flex": 2},
                        {"headerName": "Year", "field": "year", "width": 100, "filter": "agNumberColumnFilter"},
                        {"headerName": "Matched to", "field": "volume", "flex": 2},
                        {"headerName": "Volume ID", "field": "volume_id", "width": 120,
                         "filter": "agNumberColumnFilter"},
                        {"headerName": "From", "field": "from", "flex": 1},
                        {"headerName": "Added", "field": "added", "width": 180},
                    ],
                    "rowData": [],
                    ":getRowId": "(params) => String(params.data.id)",
                    "rowSelection": {"mode": "multiRow"},
                })).classes("w-full").style("height: 420px")
                with ui.row().classes("w-full items-center gap-2 no-wrap") as confirm_row:
                    confirm_text = ui.label("").classes("text-sm text-red-800 grow")
                    ui.button("Delete", color="negative", on_click=do_delete)
                    ui.button("Keep them", on_click=lambda: confirm_row.set_visibility(False)).props("flat")
                with ui.row().classes("items-center gap-2"):
                    ui.button("Delete selected", color="negative", on_click=ask_delete).props("outline")
                    ui.button("Close", on_click=dialog.close).props("flat")
                picked.on_value_change(lambda _: load())
                search.on_value_change(
                    lambda e: grid.run_grid_method("setGridOption", "quickFilterText", e.value or ""))
                load()
            dialog.on_value_change(lambda e: None if e.value else dialog.delete())
            dialog.open()

        def current_years() -> tuple[int, int] | None:
            if y1.value and y2.value:
                return int(y1.value), int(y2.value)
            return state.get("years")

        def suggested_name(lm: ListMatch) -> str:
            result = state["result"]
            return safe_filename(default_name(lm, tpl.value or DEFAULT_TEMPLATE,
                                              source=result.source if result else "",
                                              year_range=current_years(), era=era.value or "",
                                              group=result.title if result else "", sites=settings.sites,
                                              site=result.site if result else ""))

        def list_name(lm: ListMatch) -> str:
            """The name you typed for this list, or the default from the template."""
            return lm.name.strip() or suggested_name(lm)

        def do_export():
            """Show the checks for every list, then write on confirmation."""
            with dialogs_home, ui.dialog().props("no-backdrop-dismiss") as dialog, ui.card().classes("w-[60rem] max-w-full gap-3"):
                ui.label("Ready to export").classes("text-lg font-semibold")
                ui.label("Click a row to open it in review. Fix what you need to, then export again.") \
                    .classes("text-sm text-gray-500")
                include = ui.switch("Include unconfirmed (yellow) rows", value=state.get("include_review", True))
                body = ui.column().classes("w-full gap-3")
                with ui.row().classes("items-center gap-2"):
                    write_btn = ui.button("Write")
                    share_btn = ui.button("Share on GitHub…", icon="ios_share").props("outline") \
                        .tooltip(f"Open a pull request to {settings.github_repo} with these lists, from your fork")
                    ui.button("Cancel", on_click=dialog.close).props("flat")

                def open_row(lm: ListMatch, row: int):
                    dialog.close()
                    pick(lm, None, row)

                def render():
                    body.clear()
                    reports = [(lm, check_list(lm, include.value)) for lm in state["matches"]]
                    with body:
                        for lm, rep in reports:
                            with ui.card().classes("w-full p-3 gap-1"):
                                ui.label(f"{safe_filename(list_name(lm))}.cbl").classes("font-medium")
                                parts = [f"Writes {rep.will_write} of {rep.rows} issues"]
                                if rep.duplicates_removed:
                                    parts.append(f"{rep.duplicates_removed} duplicate(s) removed")
                                left_out = sum(1 for p in rep.problems if p.severity == "left_out")
                                if left_out:
                                    parts.append(f"{left_out} left out")
                                ui.label(" · ".join(parts)).classes("text-sm")
                                if rep.clean:
                                    ui.label("No problems found").classes("text-sm text-green-700")
                                for kind, label in CHECK_LABELS.items():
                                    items = [p for p in rep.problems if p.kind == kind]
                                    if not items:
                                        continue
                                    open_by_default = kind in ("time_jump", "collected", "duplicate")
                                    with ui.expansion(f"{label} · {len(items)}", value=open_by_default) \
                                            .classes("w-full text-sm border rounded"):
                                        for p in items[:60]:
                                            ui.label(f"Row {p.row + 1}: {p.message}") \
                                                .classes("text-sm cursor-pointer hover:underline") \
                                                .on("click", lambda _, lm=lm, row=p.row: open_row(lm, row))
                                        if len(items) > 60:
                                            ui.label(f"and {len(items) - 60} more").classes("text-sm text-gray-500")
                    total = sum(rep.will_write for _, rep in reports)
                    write_btn.text = f"Write {len(reports)} CBL file(s), {total} issues"
                    state["reports"] = reports

                def write():
                    state["include_review"] = include.value
                    out_dir = Path(settings.output_dir)
                    written, sheets = [], []
                    for lm, rep in state["reports"]:
                        name = list_name(lm)
                        sheets.append((name, lm, rep))
                        written.append(export_cbl(lm, out_dir, name, include_review=include.value))
                        if lm.key:
                            track(lm)
                            with open_saved(settings.learned_path) as saved:
                                saved.mark_exported(lm.key, str(written[-1]))
                    sheet = export_xlsx(sheets, out_dir / f"{safe_filename(state['result'].title)}.xlsx")
                    ui.notify(f"Wrote {len(written)} CBL file(s) and the review sheet {sheet.name} to {out_dir}",
                              type="positive", multi_line=True, timeout=8000)
                    dialog.close()

                def share():
                    state["include_review"] = include.value
                    items = [(list_name(lm), lm, rep) for lm, rep in state["reports"]]
                    track(*(lm for _, lm, _ in items))
                    dialog.close()
                    share_dialog(items, include.value)

                include.on_value_change(lambda _: render())
                write_btn.on_click(write)
                share_btn.on_click(share)
                render()
            dialog.on_value_change(lambda e: None if e.value else dialog.delete())
            dialog.open()

        def share_dialog(items: list, include_review: bool):
            """Preview a pull request to the shared repository, and open it on your say-so."""
            repo = settings.github_repo
            result = state["result"]
            source = state.get("source", "") or (result.source if result else "")
            site = (result.site if result else "") or site_abbreviation(source, settings.sites)
            publisher = main_publisher(items[0][1]) if items else ""
            remember_key = f"share_folder:{publisher_folder(publisher)}:{site}"

            with dialogs_home, ui.dialog().props("persistent") as dialog, \
                    ui.card().classes("w-[60rem] max-w-full gap-3"):
                ui.label(f"Share on GitHub: a pull request to {repo}").classes("text-lg font-semibold")
                if not settings.github_token:
                    ui.markdown(
                        "Sharing needs a GitHub token that can fork and open pull requests. Create a **classic** "
                        "personal access token with the `public_repo` scope at "
                        "[github.com/settings/tokens](https://github.com/settings/tokens), then either set the "
                        "`GITHUB_TOKEN` environment variable (Docker: in `compose.yaml` or a `.env` file) or add "
                        "it to `cblstudio.toml`:\n\n```toml\n[github]\ntoken = \"ghp_...\"\n```\n\n"
                        "Restart the app afterwards.").classes("text-sm")
                    ui.button("Close", on_click=dialog.close).props("flat")
                    dialog.open()
                    return

                status = ui.label("Reading the repository's folders…").classes("text-sm")
                spinner = ui.spinner(size="md")
                form = ui.column().classes("w-full gap-3")
                form.visible = False
                with form:
                    folder = ui.select([], label="Folder in the repository", with_input=True,
                                       new_value_mode="add-unique").classes("w-full").props("dense outlined") \
                        .tooltip("Pick one of the repository's folders, or type a new one (it's used as soon "
                                 "as you click away or press Enter)")
                    # A list opened from a CBL file is usually a fix of that file: replace it where it is.
                    from_cbl = (state.get("origin") or {}).get("kind") == "cbl"
                    replace_box = ui.checkbox("Replace files with the same name where they are in the repository",
                                              value=from_cbl).props("dense")                         .tooltip("On: a list whose file name is already in the repository replaces that file, "
                                 "in its folder. Off: it goes in the folder above as a new file.")
                    replace_box.visible = False  # shown once a name is found in the repository
                    files_box = ui.column().classes("w-full gap-1")
                    title = ui.input("Pull request title").classes("w-full").props("dense outlined")
                    body = ui.textarea("Description").classes("w-full").props("outlined autogrow")
                    ui.label("Nothing is sent until you click “Open pull request”. The request is public and "
                             "shows your GitHub name; the repository's maintainers review it before merging.") \
                        .classes("text-xs text-gray-500")
                done_box = ui.column().classes("w-full gap-1")
                with ui.row().classes("items-center gap-2"):
                    send_btn = ui.button("Open pull request", icon="call_merge")
                    send_btn.disable()
                    close_btn = ui.button("Cancel", on_click=dialog.close).props("flat")
                ctx: dict = {"paths": [], "files": [], "picked": {}}
                # Lists already in one pull request of this repository: offer to update it.
                with open_saved(settings.learned_path) as saved:
                    before = [saved.get(lm.key) if lm.key else None for _, lm, _ in items]
                prs = {(b.pr_number, b.pr_fork, b.pr_branch) for b in before
                       if b and b.pr_number and b.pr_repo == repo and b.pr_state in ("", "open")}
                existing = next(iter(prs)) if len(prs) == 1 and all(b and b.pr_number for b in before) else None
                with form:
                    mode = ui.toggle({"update": f"Update pull request #{existing[0]}" if existing else "",
                                      "new": "Open a new pull request"},
                                     value="update" if existing else "new").props("dense no-caps")
                    mode.move(target_index=0)
                    mode.visible = bool(existing)
                    mode_note = ui.label("Adds a commit with these files to the pull request's branch, so "
                                         "reviewers see your changes in the same pull request.") \
                        .classes("text-xs text-gray-500")
                    mode_note.move(target_index=1)
                    mode_note.visible = bool(existing)

                def show_mode():
                    updating = mode.value == "update" and existing is not None
                    mode_note.visible = updating
                    body.visible = not updating
                    title.props(f'label="{"Commit message" if updating else "Pull request title"}"')
                    send_btn.text = f"Update pull request #{existing[0]}" if updating else "Open pull request"
                    if ctx["files"]:
                        title.value = (f"Update {ctx['files'][0].name}" if len(ctx["files"]) == 1
                                       else f"Update {len(ctx['files'])} reading lists") if updating \
                            else pull_title(ctx["files"], result.title if result else "")

                def file_changes() -> dict[str, list[str]]:
                    """For a fix of the CBL this list was opened from: what changed, by file."""
                    if not from_cbl:
                        return {}
                    return {f.path: cbl_changes(lm.parsed.original, f.xml)
                            for f, (_, lm, _) in zip(ctx["files"], items)
                            if f.exists and lm.parsed and lm.parsed.original}

                def update_body(old_paths: list[str]):
                    """The description lists each file's path: keep it in step with the folder. As
                    written by the app it's written again; edited by you, only the paths change."""
                    if "body_auto" not in ctx:
                        return  # not filled in yet
                    fresh = pull_body(ctx["files"], items, source, state.get("years"), file_changes())
                    if (body.value or "") == ctx["body_auto"]:
                        body.value = fresh
                    else:
                        text = body.value or ""
                        for old, new in zip(old_paths, (f.path for f in ctx["files"])):
                            text = text.replace(old, new)
                        body.value = text
                    ctx["body_auto"] = fresh

                def commit_typed():
                    """A folder typed into the box but not confirmed with Enter still counts: when
                    you click away from the box, and before anything is sent."""
                    typed = clean_folder(ctx.get("typed") or "")
                    ctx["typed"] = ""
                    if typed and typed != folder.value:
                        options = list(folder.options or [])
                        if typed not in options:
                            folder.set_options([*options, typed])
                        folder.set_value(typed)

                def render_files():
                    before = [f.path for f in ctx.get("files") or []]
                    ctx["files"] = build_files(items, folder.value or "", ctx["paths"], include_review,
                                               replace_same_name=replace_box.value, picked=ctx["picked"])
                    update_body(before)
                    files_box.clear()
                    with files_box:
                        with ui.row().classes("items-center gap-2"):
                            ui.label(f"{len(ctx['files'])} file(s)").classes("text-sm font-semibold")
                            if folder.value and folder.value not in set(folders_of(ctx["paths"])):
                                ui.badge("new folder", color="primary") \
                                    .tooltip(f"{folder.value} isn't in the repository yet; it's made with these files")
                        for f in ctx["files"]:
                            with ui.row().classes("items-center gap-2 no-wrap"):
                                ui.icon("description").classes("text-gray-500")
                                ui.label(f"{f.name}.cbl  ·  {f.issues} issues" if f.unpicked
                                         else f"{f.path}  ·  {f.issues} issues").classes("text-sm line-issue")
                                if f.exists and not f.unpicked:
                                    ui.badge("replaces the existing file", color="orange")
                                    if replace_box.value and not f.path.startswith((folder.value or "") + "/"):
                                        ui.label("(in its own folder)").classes("text-xs text-gray-500")
                                if f.same_name_elsewhere:
                                    ui.badge("same name already in the repo", color="orange") \
                                        .tooltip(f.same_name_elsewhere)
                            if f.choices:
                                # The same file name is in several folders: you say which one this fixes.
                                with ui.column().classes("w-full gap-0 pl-8"):
                                    ui.label(f"{len(f.choices)} files in the repository are called {f.name}.cbl. "
                                             "Which one does this replace?") \
                                        .classes("text-xs " + ("text-red-700" if f.unpicked else "text-gray-500"))
                                    ui.select({c: c for c in f.choices}, value=None if f.unpicked else f.path,
                                              label="File to replace",
                                              on_change=lambda e, key=f"{f.name}.cbl".lower(): pick_file(key, e.value)) \
                                        .classes("w-full").props("dense outlined")

                def pick_file(key: str, path: str | None):
                    if not path or ctx["picked"].get(key) == path:
                        return
                    ctx["picked"][key] = path
                    auto_title = (title.value or "") == pull_title(ctx["files"], result.title if result else "")
                    render_files()
                    if auto_title and not (mode.value == "update" and existing):
                        title.value = pull_title(ctx["files"], result.title if result else "")
                    if len(ctx["files"]) == 1 and not existing and "/" in path:
                        where = path.rsplit("/", 1)[0]  # the folder box shows where the replaced file is
                        if where != folder.value:
                            options = list(folder.options or [])
                            folder.set_options(options if where in options else [*options, where], value=where)

                async def load():
                    try:
                        login, paths, base = await background.io_bound(_share_prepare, settings)
                    except GitHubError as e:
                        spinner.visible = False
                        status.text = str(e)
                        status.classes("text-red-700")
                        return
                    ctx["paths"] = paths
                    folders = folders_of(paths)
                    start = nicegui_app.storage.general.get(remember_key) or suggest_folder(publisher, site, folders)
                    if existing and before[0] and before[0].pr_path and "/" in before[0].pr_path:
                        start = before[0].pr_path.rsplit("/", 1)[0]  # where it went in the pull request
                    folder.set_options(folders if start in folders else [*folders, start], value=start)
                    render_files()
                    replace_box.visible = any(f.exists or f.same_name_elsewhere
                                              for f in build_files(items, "", paths, include_review))
                    if replace_box.value and ctx["files"] and all(f.exists and not f.unpicked for f in ctx["files"])                             and "/" in ctx["files"][0].path and not existing:
                        # the folder box shows where the replaced file is
                        where = ctx["files"][0].path.rsplit("/", 1)[0]
                        folder.set_options(folders if where in folders else [*folders, where], value=where)
                        render_files()
                    title.value = pull_title(ctx["files"], result.title if result else "")
                    body.value = ctx["body_auto"] = pull_body(ctx["files"], items, source, state.get("years"), file_changes())
                    mine = repo.split("/")[0].lower() == login.lower()
                    status.text = (f"As {login}, on a new branch of {repo} (your repository)." if mine else
                                   f"As {login}, from your fork {login}/{repo.split('/')[1]} (made if you don't "
                                   f"have one yet) into {repo}'s {base} branch.")
                    spinner.visible = False
                    form.visible = True
                    send_btn.enable()
                    show_mode()

                async def send():
                    commit_typed()
                    render_files()
                    if not ctx["files"]:
                        ui.notify("Nothing to share", type="warning")
                        return
                    unpicked = [f.name for f in ctx["files"] if f.unpicked]
                    if unpicked:
                        ui.notify(f"Pick which file {unpicked[0]}.cbl replaces: that name is in more than one "
                                  "folder", type="warning")
                        return
                    if not (title.value or "").strip():
                        ui.notify("Give the pull request a title", type="warning")
                        return
                    send_btn.disable()
                    close_btn.disable()
                    folder.disable()
                    spinner.visible = True
                    step = {"text": "Starting"}
                    ticker = ui.timer(0.3, lambda: setattr(status, "text", step["text"] + "…"))
                    files = {f.path: f.xml for f in ctx["files"]}
                    updating = mode.value == "update" and existing is not None
                    try:
                        if updating:
                            old = [b.pr_path for b in before if b and b.pr_path]
                            await background.io_bound(
                                _share_update, settings, existing[0], existing[1], existing[2], files,
                                title.value.strip(), [p for p in old if p not in files],
                                lambda text: step.__setitem__("text", text))
                        else:
                            res = await background.io_bound(
                                _share_send, settings, files, title.value.strip(), body.value or "",
                                ctx["files"][0].name if len(files) == 1 else (result.title if result else "lists"),
                                lambda text: step.__setitem__("text", text))
                    except GitHubError as e:
                        ticker.cancel()
                        spinner.visible = False
                        status.text = str(e)
                        status.classes("text-red-700")
                        send_btn.enable()
                        close_btn.enable()
                        folder.enable()
                        return
                    ticker.cancel()
                    spinner.visible = False
                    nicegui_app.storage.general[remember_key] = folder.value
                    status.classes(remove="text-red-700")
                    with open_saved(settings.learned_path) as saved:
                        for f, (_, lm, _) in zip(ctx["files"], items):
                            if not lm.key:
                                continue
                            if updating:
                                saved.mark_pull_updated(lm.key, f.path)
                            else:
                                saved.mark_shared(lm.key, repo, res.pr_number, res.pr_url, res.fork, res.branch, f.path)
                    if updating:
                        b = before[0]
                        status.text = f"Pull request #{existing[0]} is updated with {len(files)} file(s)."
                        with done_box:
                            ui.link(b.pr_url, b.pr_url, new_tab=True).classes("text-base")
                        ui.notify(f"Updated pull request #{existing[0]}", type="positive")
                        form.visible = False
                        send_btn.visible = False
                        close_btn.text = "Close"
                        close_btn.enable()
                        return
                    status.text = f"Pull request #{res.pr_number} is open."
                    with done_box:
                        ui.link(res.pr_url, res.pr_url, new_tab=True).classes("text-base")
                        ui.label(f"Branch {res.branch} in {res.fork}.").classes("text-sm text-gray-500")
                        for w in res.warnings:
                            ui.label(w).classes("text-sm text-gray-500")
                    ui.notify(f"Opened pull request #{res.pr_number} on {repo}", type="positive")
                    form.visible = False
                    send_btn.visible = False
                    close_btn.text = "Close"
                    close_btn.enable()

                folder.on_value_change(lambda _: (ctx.__setitem__("typed", ""),
                                                  render_files() if ctx["paths"] else None))
                folder.on("input-value", lambda e: ctx.__setitem__("typed", e.args if isinstance(e.args, str) else ""))
                folder.on("blur", lambda _: commit_typed())
                mode.on_value_change(lambda _: show_mode())

                def on_replace(_):
                    if not ctx["paths"]:
                        return
                    auto_title = (title.value or "") == pull_title(ctx["files"], result.title if result else "")
                    render_files()
                    if auto_title and not (mode.value == "update" and existing):
                        title.value = pull_title(ctx["files"], result.title if result else "")

                replace_box.on_value_change(on_replace)
                send_btn.on_click(send)
                ui.timer(0.05, load, once=True)
            dialog.on_value_change(lambda e: None if e.value else dialog.delete())
            dialog.open()

        async def reopen(saved_list):
            """Saved lists → Open list: read its source as it was, tick that list, and match.

            Runs in the page (dialogs_home), not in the Saved lists window that started it:
            that window is gone by now, and messages need somewhere to come from."""
            with dialogs_home:
                await _reopen(saved_list)

        async def _reopen(saved_list):
            with open_saved(settings.learned_path) as saved:
                source = saved.source(saved_list.source_id)
                keys = {s.key for s in saved.lists() if s.source_id == saved_list.source_id}
            if not source:
                ui.notify("The source of this list wasn't kept", type="warning")
                return
            tabs.value = lists_tab
            y1.value, y2.value = source.years if source.years else (None, None)
            if source.kind == "url":
                src.value, url.value = "url", source.url
                state["prefetched"] = (source.url, source.content)
            elif source.kind == "html":
                src.value = "html"
                state["html"] = source.content
            elif source.kind == "cbl":
                src.value = "cbl"
                state["cbls"].clear()
                state["cbls"].update(_saved_cbls(source.content))
                show_cbls()
            else:
                src.value, text.value, list_title.value = "text", source.content, source.list_title or "Reading List"
            await do_parse()
            result = state.get("result")
            if not result:
                return
            if (source.options or {}).get("events") and event_lines(result):
                await include_events(result, quiet=True)
            if source.merges and apply_merges(result, source.merges):
                state["merges"] = list(source.merges)
                state["origin"]["merges"] = state["merges"]
            src_name = state.get("source", "")
            state["include"] = {i: list_key(src_name, pl) in keys for i, pl in enumerate(result.lists)}
            if not any(state["include"].values()):
                ui.notify("The source doesn't have that list any more (it may have been edited). "
                          "Tick the lists to match.", type="warning", multi_line=True)
                show_parsed(result)
                return
            await do_match()

        with ui.column().classes("w-full max-w-6xl mx-auto gap-4 p-4"):
            with ui.row().classes("w-full items-center justify-between"):
                ui.label("CBL Studio").classes("text-3xl font-bold")
                with ui.row().classes("items-center gap-1"):
                    theme_switch()
                    if password:
                        logout_button()
            index_banner(settings)
            with ui.tabs().classes("w-full").props("align=left") as tabs:
                lists_tab = ui.tab("Reading lists")
                review_tab = ui.tab("Year in Review")
                week_tab = ui.tab("Week in Review")
                people_tab = ui.tab("People")
                chars_tab = ui.tab("Characters")
                teams_tab = ui.tab("Teams")
                saved_tab = ui.tab("Saved lists")
                data_tab = ui.tab("Data management")
            with ui.tab_panels(tabs, value=lists_tab).classes("w-full"):
                with ui.tab_panel(lists_tab).classes("gap-4 px-0"):
                    src = ui.toggle({"url": "Web page", "text": "Paste text", "html": "HTML file", "cbl": "CBL file"},
                                    value="url")
                    url = ui.input("Page address", placeholder="https://marvelguides.com/...").classes("w-full")
                    url.bind_visibility_from(src, "value", value="url")
                    with ui.column().classes("w-full") as text_box:
                        list_title = ui.input("List name", value="Reading List").classes("w-96")
                        text = ui.textarea("Reading order", placeholder="Amazing Spider-Man (1963) #1 - #12\n"
                                                                        "Web of Spider-Man #1, 6-10").classes("w-full").props("rows=12")
                    text_box.bind_visibility_from(src, "value", value="text")
                    upload = ui.upload(label="Saved HTML page", auto_upload=True, on_upload=on_upload).props("accept=.html,.htm")
                    upload.bind_visibility_from(src, "value", value="html")
                    with ui.column().classes("w-full gap-1") as cbl_box:
                        cbl_upload = ui.upload(label="CBL files to edit", multiple=True, auto_upload=True,
                                               on_upload=on_cbl_upload).props("accept=.cbl,.xml")
                        with ui.row().classes("items-center gap-2"):
                            cbl_loaded = ui.label().classes("text-sm")
                            cbl_clear = ui.button("Clear", icon="clear_all", on_click=lambda: clear_cbls()) \
                                .props("flat dense no-caps")
                            cbl_clear.visible = False
                        ui.label("Pick one or several: each file is its own list. Their books keep their ComicVine "
                                 "ids, so they open matched as they were. Edit them, then export or share them "
                                 "(sharing replaces each file in the repository, in one pull request).") \
                            .classes("text-xs text-gray-500")
                    cbl_box.bind_visibility_from(src, "value", value="cbl")

                    with ui.row().classes("items-end gap-4 flex-wrap"):
                        y1 = ui.number("From year", precision=0).classes("w-28")
                        y2 = ui.number("To year", precision=0).classes("w-28")
                        era = ui.input("Era", placeholder="2024-Present").classes("w-40")
                        tpl = ui.input("Default list name", value=DEFAULT_TEMPLATE).classes("w-[30rem]").tooltip(
                            "Fields: {publisher} (most common in the list), {years} (year range, or the list's own span), "
                            "{part}, {title}, {site} (MG, LoCG, HTLC...), {era}, {group} (page title). "
                            "Empty fields are dropped, with their brackets.")
                        tpl.on("blur", lambda: show_matches() if state["matches"] else None)
                    with ui.row().classes("items-center gap-2"):
                        read_btn = ui.button("Read lists", on_click=do_parse)
                        match_btn = ui.button("Match", on_click=do_match)
                        export_btn = ui.button("Export CBLs", on_click=do_export)
                        ui.button("Learned matches", on_click=lambda: show_learned()).props("outline")                     .tooltip("Review and delete matches you picked by hand")
                        ui.button("Compare CBLs", icon="compare_arrows",
                                  on_click=lambda: compare_dialog(dialogs_home)).props("outline") \
                            .tooltip("Two .cbl files side by side: what's added, removed, moved or matched differently")
                        ui.button("Publisher blacklist", icon="block", on_click=blacklist.open).props("outline") \
                            .tooltip("Publishers whose volumes matching never suggests: see, add and remove them")
                        spinner = ui.spinner(size="lg")
                        spinner.visible = False
                        match_btn.disable()
                        export_btn.disable()
                    out = ui.column().classes("w-full gap-3")
                with ui.tab_panel(review_tab).classes("gap-4 px-0"):
                    year_review_panel(settings, dialogs_home)
                with ui.tab_panel(week_tab).classes("gap-4 px-0"):
                    week_review_panel(settings, dialogs_home)
                with ui.tab_panel(people_tab).classes("gap-4 px-0"):
                    credits_review_panel(settings, dialogs_home, "person", blacklist)
                with ui.tab_panel(chars_tab).classes("gap-4 px-0"):
                    credits_review_panel(settings, dialogs_home, "character", blacklist)
                with ui.tab_panel(teams_tab).classes("gap-4 px-0"):
                    credits_review_panel(settings, dialogs_home, "team", blacklist)
                with ui.tab_panel(saved_tab).classes("gap-4 px-0"):
                    redraw_saved = saved_lists_panel(settings, dialogs_home, reopen)
                with ui.tab_panel(data_tab).classes("gap-4 px-0"):
                    data_management_panel(settings, dialogs_home)
            tabs.on_value_change(lambda e: redraw_saved() if e.value == "Saved lists" or e.value is saved_tab else None)

    ui.run(title="CBL Studio", native=native, host=host, port=port, reload=False, show=show and not native,
           storage_secret=secret, reconnect_timeout=60)  # a busy browser comes back to its page, not a new one
