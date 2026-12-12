"""The Week in Review tab: every issue released in one week, with its status in Mylar."""

from __future__ import annotations

from datetime import date, timedelta

from nicegui import run as background, ui

from ..config import Settings
from ..core.mylar import HAVE, ListCheck, MylarError, check_list
from ..core import releases as rel
from ..core.weekreview import WeekIssue, load_week, week_label, week_start
from ..core.yearreview import DEFAULT_PUBLISHERS
from .reviewtable import _mylar_add, mylar_client
from .yearreview import _publishers, _types_box, _with_cv
from .theme import full_text_tooltips

# Statuses of issues in a volume Mylar tracks: these open the volume in Mylar.
LINKED = {"wanted", "snatched", "downloaded", "archived"}

STATUS_CLASSES = {
    "mylar-have": "['downloaded','archived'].includes((x || '').toLowerCase())",
    "mylar-wanted": "['wanted','snatched'].includes((x || '').toLowerCase())",
    "mylar-missing": "x == 'Not tracked' || x == 'Not in Mylar'",
    "mylar-other": "x && !['downloaded','archived','wanted','snatched'].includes(x.toLowerCase()) "
                   "&& x != 'Not tracked' && x != 'Not in Mylar'",
}


def _check(settings: Settings, volume_ids: list[int]) -> ListCheck:
    return check_list(mylar_client(settings), volume_ids)


def _want(settings: Settings, ids: list[str]) -> tuple[list[str], list[str]]:
    mylar = mylar_client(settings)
    done, errors = [], []
    for iid in ids:
        try:
            mylar.want(iid)
            done.append(iid)
        except MylarError as e:
            errors.append(f"{iid}: {e}")
    return done, errors


def week_review_panel(settings: Settings, dialogs_home) -> None:
    """Build the Week in Review tab inside the current container."""
    if not settings.localcv_path:
        ui.label("Set localcv_path in cblstudio.toml to use Week in Review.").classes("text-red-800")
        return
    has_mylar = bool(settings.mylar_url and settings.mylar_api_key)
    mylar = mylar_client(settings)
    st: dict = {"start": week_start(date.today()), "issues": [], "check": None, "loaded": False,
                "released": {}, "unmatched": [], "releases": False}

    ui.label("Every issue released in one week (Monday to Sunday, by ComicVine's store date), from the "
             "publishers you choose, and its status in Mylar.").classes("text-sm text-gray-500")
    with ui.row().classes("w-full items-end gap-4 flex-wrap"):
        try:
            pubs = _with_cv(settings, _publishers)
        except Exception as e:
            ui.label(f"Couldn't read the publishers from localcv.db: {e}").classes("text-red-800")
            return
        options = {pid: f"{name} ({count:,})" for pid, name, count in pubs}
        publisher_box = ui.select(options, multiple=True, with_input=True, label="Publishers",
                                  value=[p for p in DEFAULT_PUBLISHERS if p in options]) \
            .classes("min-w-[22rem] grow").props("use-chips dense outlined")
        types_box = _types_box()
    with ui.row().classes("w-full items-center gap-2 flex-wrap"):
        ui.button(icon="chevron_left", on_click=lambda: move(-7)).props("flat round dense").tooltip("Previous week")
        week_name = ui.label().classes("text-lg font-semibold min-w-[15rem] text-center")
        ui.button(icon="chevron_right", on_click=lambda: move(7)).props("flat round dense").tooltip("Next week")
        with ui.input("Go to the week of", value=st["start"].isoformat()).props("dense outlined") \
                .classes("w-44") as day_box:
            with ui.menu().props("no-parent-event") as menu:
                ui.date(mask="YYYY-MM-DD").bind_value(day_box).props("first-day-of-week=1")
            with day_box.add_slot("append"):
                ui.icon("event").on("click", menu.open).classes("cursor-pointer")
        ui.button("This week", on_click=lambda: jump(date.today())).props("flat dense no-caps")
        ui.space()
        releases_only = ui.switch("Releases only").props("dense") \
            .tooltip("Only issues in this week's weekly pack (Weekly releases, on the Data management tab)")
        releases_only.visible = False
        missing_only = ui.switch("Missing only").props("dense") \
            .tooltip("Only issues you don't have: not Downloaded or Archived in Mylar")
        spinner = ui.spinner(size="md")
        spinner.visible = False
    summary = ui.row().classes("w-full items-center gap-3 flex-wrap")
    table_box = ui.column().classes("w-full gap-2")

    # ---------- what's shown ----------

    def kept() -> list[WeekIssue]:
        types = set(types_box.value or [])
        return [i for i in st["issues"] if i.type in types]

    def release_label(issue_id: int) -> str:
        week = st["released"].get(issue_id)
        if not week:
            return ""
        in_week = st["start"].isoformat() <= week <= (st["start"] + timedelta(days=6)).isoformat()
        return "Yes" if in_week else week

    def status(i: WeekIssue) -> str:
        check = st["check"]
        return check.row_status(i.volume_id, i.id, i.number) if check else ""

    def draw():
        week_name.text = f"Week of {week_label(st['start'])}"
        shown = kept()
        statuses = {i.id: status(i) for i in shown}
        summary.clear()
        table_box.clear()
        if not st["loaded"]:
            with summary:
                ui.button("Show this week", on_click=load)
            return
        with summary:
            left_out = len(st["issues"]) - len(shown)
            ui.label(f"{len(shown)} issue{'s' if len(shown) != 1 else ''}"
                     + (f" ({left_out} more left out by type)" if left_out else "")).classes("text-sm font-semibold")
            if st["releases"]:
                n_rel = sum(1 for i in shown if i.id in st["released"])
                ui.label(f"{n_rel} in the weekly pack").classes("text-sm font-semibold")
                if st["unmatched"]:
                    titles = "\n".join(f"{r['grp']}{' · ' + r['label'] if r['label'] else ''}: {r['title']}"
                                       for r in st["unmatched"])
                    ui.label(f"· {len(st['unmatched'])} pack title{'s' if len(st['unmatched']) != 1 else ''} "
                             "not matched to an issue").classes("text-sm text-gray-500 cursor-help") \
                        .tooltip(titles + "\n\nPick their issues under Weekly releases on the Data management tab.") \
                        .props('content-style="white-space: pre-line"')
            if st["check"] is not None:
                counts: dict[str, int] = {}
                for s in statuses.values():
                    counts[s] = counts.get(s, 0) + 1
                have = sum(n for s, n in counts.items() if s.lower() in HAVE)
                ui.label(f"Mylar: you have {have} of {len(shown)}").classes("text-sm font-semibold")
                ui.label(" · ".join(f"{n} {s.lower().replace('mylar', 'Mylar')}" for s, n in
                                    sorted(counts.items(), key=lambda kv: (kv[0].lower() not in HAVE, -kv[1])))) \
                    .classes("text-sm text-gray-500")
                untracked = {}
                for i in shown:
                    if statuses[i.id] == "Not tracked":
                        untracked.setdefault(i.volume_id, []).append(i)
                skipped = [i for i in shown if statuses[i.id].lower() == "skipped"]
                if skipped:
                    ui.button(f"Mark {len(skipped)} skipped as Wanted…", icon="playlist_add_check",
                              on_click=lambda: mark_wanted(skipped)).props("outline dense color=primary")
                if untracked:
                    ui.button(f"Add {len(untracked)} untracked volume{'s' if len(untracked) != 1 else ''} to Mylar…",
                              icon="add", on_click=lambda: add_volumes(untracked)).props("outline dense color=primary")
            if has_mylar:
                ui.button("Check Mylar again" if st["check"] else "Check Mylar", icon="sync",
                          on_click=check_mylar).props("outline dense")
        with table_box:
            if not st["issues"]:
                ui.label("ComicVine has no issues with a store date in this week for these publishers.") \
                    .classes("text-sm")
                return
            rows = [{
                "id": i.id,
                "day": f"{date.fromisoformat(i.store_date):%a %b} {date.fromisoformat(i.store_date).day}",
                "store": i.store_date,
                "series": f"{i.volume_name} ({i.start_year})" if i.start_year else i.volume_name,
                "number": i.number,
                "title": i.name,
                "publisher": i.publisher,
                "type": i.type,
                "cover": i.cover_date,
                "mylar": statuses[i.id],
                "mylar_url": mylar.view_url(i.volume_id)
                if mylar and statuses[i.id].lower() in LINKED else "",
                "release": release_label(i.id),
                "url": i.url,
            } for i in shown if not (missing_only.value and st["check"] and statuses[i.id].lower() in HAVE)
                and not (releases_only.value and st["releases"] and i.id not in st["released"])]
            ui.aggrid(full_text_tooltips({
                "defaultColDef": {"filter": True, "sortable": True, "resizable": True, "floatingFilter": True},
                "columnDefs": [
                    {"headerName": "Released", "field": "day", "width": 120, "sort": "asc", ":valueGetter": "p => p.data.store + ' ' + p.data.day",
                     ":valueFormatter": "p => p.data.day"},
                    {"headerName": "Series", "field": "series", "flex": 3, "tooltipField": "series", "minWidth": 220},
                    {"headerName": "#", "field": "number", "width": 80},
                    {"headerName": "Title", "field": "title", "flex": 2, "tooltipField": "title", "minWidth": 140},
                    {"headerName": "Publisher", "field": "publisher", "width": 130},
                    {"headerName": "Type", "field": "type", "width": 110},
                    {"headerName": "Cover date", "field": "cover", "width": 120},
                    *([{"headerName": "Release", "field": "release", "width": 105,
                        "headerTooltip": "In this week's weekly pack (or the date of the pack it was in)"}] if st["releases"] else []),
                    *([{"headerName": "Mylar", "field": "mylar", "width": 140, "cellClassRules": STATUS_CLASSES,
                        "headerTooltip": "Click Wanted, Snatched, Downloaded or Archived to open the volume in Mylar",
                        ":cellRenderer": "p => { if (!p.data.mylar_url) return p.value; const a = document.createElement('a');"
                                         " a.href = p.data.mylar_url; a.target = '_blank'; a.textContent = p.value;"
                                         " a.style.color = 'inherit'; a.style.textDecoration = 'underline'; return a; }"}]
                      if st["check"] is not None else []),
                    {"headerName": "", "field": "url", "width": 110, "filter": False, "sortable": False,
                     ":cellRenderer": "p => { const a = document.createElement('a'); a.href = p.value; "
                                      "a.target = '_blank'; a.textContent = 'ComicVine'; return a; }"},
                ],
                "rowData": rows,
                ":getRowId": "p => String(p.data.id)",
                "tooltipShowDelay": 300,
            })).classes("w-full").style("height: 520px")
            if st["check"] is not None and st["check"].errors:
                ui.label(f"{len(st['check'].errors)} series couldn't be read from Mylar.") \
                    .classes("text-xs text-red-700")

    # ---------- loading ----------

    async def load():
        pubs = list(publisher_box.value or [])
        if not pubs:
            ui.notify("Pick at least one publisher", type="warning")
            return
        week_name.text = f"Week of {week_label(st['start'])}"
        day_box.value = st["start"].isoformat()
        spinner.visible = True
        try:
            st["issues"] = await background.io_bound(_with_cv, settings, load_week, pubs, st["start"])
            st["check"], st["loaded"] = None, True
            await background.io_bound(load_releases)
            releases_only.visible = st["releases"]
        finally:
            spinner.visible = False
        draw()
        if has_mylar and st["issues"]:
            await check_mylar()

    def load_releases():
        """This week's pack: which of its issues are in it, and the titles that didn't match."""
        path = settings.resolved_releases_path
        try:
            st["releases"] = rel.has_releases(path)
            st["released"] = rel.released_issues(path, [i.id for i in st["issues"]]) if st["releases"] else {}
            st["unmatched"] = rel.unmatched_in(path, st["start"], st["start"] + timedelta(days=6)) \
                if st["releases"] else []
        except Exception:  # an unreadable releases.db never stops the tab
            st["releases"], st["released"], st["unmatched"] = False, {}, []

    async def check_mylar():
        volume_ids = [i.volume_id for i in st["issues"]]  # all of them, so changing Types needs no new check
        if not volume_ids:
            return
        spinner.visible = True
        try:
            st["check"] = await background.io_bound(_check, settings, volume_ids)
        except MylarError as e:
            ui.notify(str(e), type="negative", multi_line=True)
            return
        finally:
            spinner.visible = False
        draw()

    async def move(days: int):
        st["start"] += timedelta(days=days)
        await load()

    async def jump(day: date):
        st["start"] = week_start(day)
        await load()

    async def on_day(e):
        try:
            day = date.fromisoformat(str(e.value)[:10])
        except ValueError:
            return
        if week_start(day) != st["start"]:
            menu.close()
            await jump(day)

    # ---------- Mylar actions ----------

    def checklist(title: str, note: str, items: list[tuple[str, object, bool, str]], button: str, action):
        """A dialog of ticked items; `action(values)` runs on the ones you keep."""
        with dialogs_home, ui.dialog().props("no-backdrop-dismiss") as dialog, \
                ui.card().classes("w-[40rem] max-w-full gap-2"):
            ui.label(title).classes("text-lg font-semibold")
            ui.label(note).classes("text-sm text-gray-500")
            boxes = []
            with ui.column().classes("w-full gap-0 max-h-96 overflow-auto"):
                for label, value, enabled, why in items:
                    cb = ui.checkbox(label, value=enabled)
                    if not enabled:
                        cb.disable()
                        cb.tooltip(why)
                    boxes.append((cb, value))
            with ui.row().classes("w-full items-center gap-2 mt-2"):
                go_btn = ui.button(button)
                ui.button("Cancel", on_click=dialog.close).props("flat")

            async def go():
                values = [v for cb, v in boxes if cb.value]
                if not values:
                    ui.notify("Tick at least one", type="warning")
                    return
                go_btn.disable()
                await action(values)
                dialog.close()

            go_btn.on_click(go)
        dialog.on_value_change(lambda e: None if e.value else dialog.delete())
        dialog.open()

    def mark_wanted(skipped: list[WeekIssue]):
        check = st["check"]
        items = []
        for i in skipped:
            mid = check.mylar_issue(i.volume_id, i.id, i.number)
            items.append((f"{i.volume_name} ({i.start_year}) #{i.number}", (i, mid), mid is not None,
                          "Mylar didn't give this issue's id, so it can't be marked from here"))

        async def action(values):
            done, errors = await background.io_bound(_want, settings, [mid for _, mid in values])
            for i, mid in values:
                if mid in done:
                    check.set_status(i.volume_id, mid, i.number, "Wanted")
            ui.notify(f"Marked {len(done)} issue(s) Wanted; Mylar is searching for them."
                      + (f" {len(errors)} failed: " + "; ".join(errors[:3]) if errors else ""),
                      type="warning" if errors else "positive", multi_line=True)
            draw()

        checklist("Mark as Wanted in Mylar", "Mylar starts searching for each issue you mark, straight away, "
                  "using your download settings.", items, "Mark as Wanted", action)

    def add_volumes(untracked: dict[int, list[WeekIssue]]):
        check = st["check"]
        items = [(f"{iss[0].volume_name} ({iss[0].start_year}) · {iss[0].publisher} · "
                  f"{len(iss)} issue{'s' if len(iss) != 1 else ''} this week", vid, True, "")
                 for vid, iss in sorted(untracked.items(), key=lambda kv: kv[1][0].volume_name.lower())]

        async def action(values):
            added, errors = await background.io_bound(_mylar_add, settings, values)
            check.tracked.update(added)
            for vid in added:
                check.issues[vid] = {}  # Mylar fetches the issues in the background
            ui.notify(f"Added {len(added)} series to Mylar. It fetches their issues in the background: "
                      "Check Mylar again in a minute for their status."
                      + (f" {len(errors)} failed: " + "; ".join(errors[:3]) if errors else ""),
                      type="warning" if errors else "positive", multi_line=True, timeout=10000)
            draw()

        checklist("Add to Mylar", "Mylar will start tracking these series and look for their issues, following "
                  "its own settings.", items, "Add to Mylar", action)

    day_box.on_value_change(on_day)
    types_box.on_value_change(lambda _: draw())
    missing_only.on_value_change(lambda _: draw())
    releases_only.on_value_change(lambda _: draw())
    publisher_box.on("blur", lambda: load() if st["loaded"] else None)
    draw()
