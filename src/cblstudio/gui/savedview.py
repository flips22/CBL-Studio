"""The Saved lists tab: lists you've worked on, how far each got, its export and its
pull request, with a way back into each one (to finish it, or to fix it after review
comments and update its pull request)."""

from __future__ import annotations

from datetime import datetime
from typing import Awaitable, Callable

from nicegui import run as background, ui

from ..config import Settings
from ..core.github import GitHub, GitHubError
from ..core.learned import LearnedDB
from ..core.savedlists import SavedList, open_saved
from .theme import full_text_tooltips

FILTERS = {"all": "All", "incomplete": "Incomplete", "progress": "In progress", "exported": "Exported",
           "shared": "Pull requests"}


def _edit_count(learned_path, key: str) -> int:
    """How many saved edits (deleted rows, added lines) a list has."""
    learned = LearnedDB(learned_path)
    try:
        return len(learned.list_edits(key))
    finally:
        learned.close()


def _when(stamp: str) -> str:
    try:
        return datetime.fromisoformat(stamp).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return ""


def _progress(s: SavedList) -> str:
    parts = [f"{s.ok} matched"]
    if s.review:
        parts.append(f"{s.review} to review")
    if s.miss:
        parts.append(f"{s.miss} unmatched")
    if s.deleted:
        parts.append(f"{s.deleted} deleted")
    return ", ".join(parts)


def _source_label(s: SavedList) -> str:
    if s.source_kind == "url":
        return s.source_url
    return {"text": "Pasted text", "html": "Saved HTML file", "cbl": "CBL file"}.get(s.source_kind, s.source_kind) \
        + (f": {s.source_title}" if s.source_title else "")


def _pr_label(s: SavedList) -> str:
    if not s.pr_number:
        return ""
    label = f"#{s.pr_number} {s.pr_state or 'open'}"
    if s.pr_comments:
        label += f" · {s.pr_comments} comment{'s' if s.pr_comments != 1 else ''}"
    return label


def _check_pulls(settings: Settings) -> tuple[int, list[str]]:
    """Ask GitHub where each saved pull request stands. Returns (checked, problems)."""
    gh = GitHub(settings.github_token, settings.github_api)
    with open_saved(settings.learned_path) as saved:
        pulls = saved.pulls()
    checked, problems = 0, []
    for repo, number in pulls:
        try:
            st = gh.pull_status(repo, number)
        except GitHubError as e:
            problems.append(f"#{number}: {e}")
            continue
        with open_saved(settings.learned_path) as saved:
            saved.set_pull_status(repo, number, st.state, st.comments)
        checked += 1
    return checked, problems


def saved_lists_panel(settings: Settings, dialogs_home, on_open: Callable[[SavedList], Awaitable[None]]):
    """Build the tab. Returns a function that redraws it (call it when the tab is shown)."""
    view = {"filter": "all"}
    with ui.row().classes("w-full items-center gap-3"):
        ui.label("Lists you've matched, exported or shared. Click one to open it again.") \
            .classes("text-sm text-gray-500 grow")
        filt = ui.toggle(FILTERS, value="all").props("dense no-caps")
        check_btn = ui.button("Check pull requests", icon="sync").props("outline dense no-caps") \
            .tooltip("Ask GitHub whether each pull request is open, merged or closed, and how many comments it has")
    table_box = ui.column().classes("w-full gap-2")

    def keep(s: SavedList) -> bool:
        f = view["filter"]
        return (f == "all" or (f == "incomplete" and s.incomplete)
                or (f == "progress" and s.status == "In progress")
                or (f == "exported" and s.status == "Exported")
                or (f == "shared" and bool(s.pr_number)))

    def draw():
        with open_saved(settings.learned_path) as saved:
            everything = saved.lists()
        shown = [s for s in everything if keep(s)]
        table_box.clear()
        with table_box:
            if not everything:
                ui.label("Nothing yet. Lists appear here once you've matched them on the Reading lists tab.") \
                    .classes("text-sm")
                return
            rows = [{
                "key": s.key,
                "name": s.file_name or s.title,
                "source": _source_label(s),
                "progress": _progress(s),
                "incomplete": s.incomplete,
                "status": s.status,
                "pr": _pr_label(s),
                "comments": s.pr_comments or 0,
                "updated": _when(s.pr_updated or s.exported or s.updated),
            } for s in shown]
            grid = ui.aggrid(full_text_tooltips({
                "defaultColDef": {"filter": True, "sortable": True, "resizable": True},
                "columnDefs": [
                    {"headerName": "List", "field": "name", "flex": 3, "tooltipField": "name"},
                    {"headerName": "Source", "field": "source", "flex": 2, "tooltipField": "source"},
                    {"headerName": "Progress", "field": "progress", "flex": 2},
                    {"headerName": "Status", "field": "status", "width": 130},
                    {"headerName": "Pull request", "field": "pr", "width": 190},
                    {"headerName": "Last change", "field": "updated", "width": 150, "sort": "desc"},
                ],
                "rowData": rows,
                ":getRowId": "(p) => p.data.key",
                "rowClassRules": {"row-review": "data.incomplete", "row-ok": "!data.incomplete"},
                "tooltipShowDelay": 300,
            })).classes("w-full").style("height: 480px")
            grid.on("cellClicked", lambda e: details(e.args["data"]["key"]))
            ui.label(f"{len(shown)} of {len(everything)} list(s). Yellow ones still have rows to review or "
                     "without a match.").classes("text-xs text-gray-500")

    def details(key: str):
        with open_saved(settings.learned_path) as saved:
            s = saved.get(key)
        if not s:
            return
        with dialogs_home, ui.dialog().props("no-backdrop-dismiss") as dialog, \
                ui.card().classes("w-[40rem] max-w-full gap-2"):
            ui.label(s.file_name or s.title).classes("text-lg font-semibold")
            if s.source_kind == "url":
                with ui.row().classes("items-center gap-1 no-wrap"):
                    ui.label("Source:").classes("text-sm")
                    ui.link(s.source_url, s.source_url, new_tab=True).classes("text-sm")
            else:
                ui.label(f"Source: {_source_label(s)} (kept, so it opens as you read it)").classes("text-sm")
            ui.label(f"{_progress(s)} · last matched {_when(s.updated)}").classes("text-sm")
            if s.exported:
                ui.label(f"Exported {_when(s.exported)} to {s.export_path}").classes("text-sm")
            if s.pr_number:
                with ui.row().classes("items-center gap-1 no-wrap"):
                    ui.label(f"Pull request #{s.pr_number} ({s.pr_state or 'open'}"
                             + (f", {s.pr_comments} comment(s)" if s.pr_comments is not None else "")
                             + "):").classes("text-sm")
                    ui.link(s.pr_url, s.pr_url, new_tab=True).classes("text-sm")
                ui.label(f"File {s.pr_path} on branch {s.pr_branch} of {s.pr_fork}"
                         + (f"; checked {_when(s.pr_checked)}" if s.pr_checked else "")) \
                    .classes("text-xs text-gray-500")
                if (s.pr_state or "open") == "open":
                    ui.label("To answer review comments: open the list, fix it, then Export CBLs → Share on "
                             "GitHub and choose “Update pull request”.").classes("text-xs text-gray-500")

            async def open_it():
                dialog.close()
                await on_open(s)

            def forget():
                n = _edit_count(settings.learned_path, key)
                with dialogs_home, ui.dialog().props("no-backdrop-dismiss") as confirm,                         ui.card().classes("w-[34rem] max-w-full gap-3"):
                    ui.label(f"Forget {s.file_name or s.title}?").classes("text-lg font-semibold")
                    ui.label("It's removed from this tab. Nothing is deleted on GitHub, and the matches "
                             "you picked by hand (Learned matches) stay.").classes("text-sm")
                    edits = ui.checkbox(f"Also forget my {n} edit{'s' if n != 1 else ''} to this list (deleted rows "
                                        "and added lines), so it starts from scratch next time", value=True)
                    edits.visible = n > 0
                    with ui.row().classes("gap-2"):
                        go_btn = ui.button("Forget", icon="delete", color="negative")
                        ui.button("Cancel", on_click=confirm.close).props("flat")

                def go():
                    with open_saved(settings.learned_path) as saved:
                        saved.forget(key)
                    dropped = 0
                    if n and edits.value:
                        learned = LearnedDB(settings.learned_path)
                        try:
                            dropped = learned.forget_list_edits(key)
                        finally:
                            learned.close()
                    ui.notify("Removed from saved lists" + (f" and forgot {dropped} edit(s): it starts from "
                                                            "scratch next time" if dropped else "")
                              + (". Its edits stay and come back when you open it again." if n and not dropped
                                 else "."))
                    confirm.close()
                    dialog.close()
                    draw()

                go_btn.on_click(go)
                confirm.on_value_change(lambda e: None if e.value else confirm.delete())
                confirm.open()

            with ui.row().classes("w-full items-center gap-2 mt-2"):
                ui.button("Open list", icon="open_in_new", on_click=open_it) \
                    .tooltip("Read the source again and match it, with your saved edits")
                ui.space()
                ui.button("Forget", icon="delete", on_click=forget).props("flat color=negative") \
                    .tooltip("Remove it from this tab (nothing is deleted on GitHub)")
                ui.button("Close", on_click=dialog.close).props("flat")
        dialog.on_value_change(lambda e: None if e.value else dialog.delete())
        dialog.open()

    async def check():
        if not settings.github_token:
            ui.notify("Set a GitHub token first (GITHUB_TOKEN or [github] token)", type="warning")
            return
        check_btn.disable()
        try:
            checked, problems = await background.io_bound(_check_pulls, settings)
        finally:
            check_btn.enable()
        ui.notify(f"Checked {checked} pull request(s)" + (f"; {len(problems)} couldn't be read: "
                                                         + "; ".join(problems[:3]) if problems else ""),
                  type="warning" if problems else "positive", multi_line=True)
        draw()

    def set_filter(e):
        view["filter"] = e.value
        draw()

    filt.on_value_change(set_filter)
    check_btn.on_click(check)
    draw()
    return draw
