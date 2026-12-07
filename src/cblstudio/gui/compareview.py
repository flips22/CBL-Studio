"""Compare CBLs: two .cbl files side by side, and what is different between them."""

from __future__ import annotations

import inspect

from nicegui import ui

from ..core.cbldiff import Book, cbl_changes, compare_rows, read_books

STATUS = {"same": "Same", "changed": "Matched differently", "removed": "Only in the first",
          "added": "Only in the second", "moved": "Moved"}


async def _read_upload(e) -> tuple[str, str]:
    """(file name, text) of an uploaded file."""
    data = e.file.read() if hasattr(e, "file") else e.content.read()
    if inspect.isawaitable(data):
        data = await data
    name = getattr(getattr(e, "file", None), "name", "") or getattr(e, "name", "") or "file.cbl"
    return name, data.decode("utf-8-sig", errors="replace") if isinstance(data, bytes) else data


def _cell(b: Book | None) -> str:
    if b is None:
        return ""
    return b.label() + (f" · {b.year}" if b.year else "")


def compare_dialog(dialogs_home) -> None:
    files: dict[str, tuple[str, str]] = {}
    ui.add_css(".row-moved { background-color: rgba(66, 133, 244, 0.12) !important; }")
    with dialogs_home, ui.dialog().props("maximized") as dialog, ui.card().classes("w-full gap-3"):
        with ui.row().classes("w-full items-center"):
            ui.label("Compare CBLs").classes("text-lg font-semibold")
            ui.space()
            ui.button(icon="close", on_click=dialog.close).props("flat round dense")
        ui.label("Choose two .cbl files, for example the repository's version and your fixed one. Books are "
                 "lined up in order; ComicVine ids tell them apart.").classes("text-sm text-gray-500")
        with ui.row().classes("w-full gap-4 no-wrap"):
            for side, label in (("old", "First CBL (e.g. the original)"), ("new", "Second CBL (e.g. your fix)")):
                async def on_upload(e, side=side):
                    files[side] = await _read_upload(e)
                    await show()

                ui.upload(label=label, auto_upload=True, on_upload=on_upload) \
                    .props("accept=.cbl,.xml").classes("grow")
        result = ui.column().classes("w-full gap-2")

    async def show():
        result.clear()
        with result:
            if len(files) < 2:
                ui.label("Now choose the " + ("second" if "old" in files else "first") + " file.") \
                    .classes("text-sm")
                return
            (old_file, old_xml), (new_file, new_xml) = files["old"], files["new"]
            try:
                old_name, old = read_books(old_xml)
                new_name, new = read_books(new_xml)
            except ValueError as err:
                ui.label(f"Couldn't read a file: {err}").classes("text-red-700")
                return
            rows = compare_rows(old, new)
            counts = {k: sum(1 for r in rows if r.status == k) for k in STATUS}
            counts["moved"] //= 2  # each move shows where it left and where it arrived
            ui.label(f"{old_file} ({len(old)} books) → {new_file} ({len(new)} books)").classes("font-semibold")
            changes = cbl_changes(old_xml, new_xml)
            if not changes:
                ui.label("No difference: the same books in the same order"
                         + (f", and the same name ({old_name})." if old_name == new_name else ".")) \
                    .classes("text-positive")
                return
            ui.markdown("\n".join(changes)).classes("text-sm")
            with ui.row().classes("items-center gap-3"):
                only = ui.switch("Only differences", value=True)
                ui.label(" · ".join(f"{STATUS[k]}: {n}" for k, n in counts.items() if n)).classes("text-sm")
            data = [{"status": STATUS[r.status], "kind": r.status,
                     "old_pos": r.old_pos, "old": _cell(r.old), "old_id": r.old.issue_id if r.old else "",
                     "new_pos": r.new_pos, "new": _cell(r.new), "new_id": r.new.issue_id if r.new else ""}
                    for r in rows]
            grid = ui.aggrid({
                "columnDefs": [
                    {"headerName": "", "field": "status", "width": 170},
                    {"headerName": "#", "field": "old_pos", "width": 70},
                    {"headerName": f"First: {old_file}", "field": "old", "flex": 1, "tooltipField": "old"},
                    {"headerName": "CV id", "field": "old_id", "width": 100},
                    {"headerName": "#", "field": "new_pos", "width": 70},
                    {"headerName": f"Second: {new_file}", "field": "new", "flex": 1, "tooltipField": "new"},
                    {"headerName": "CV id", "field": "new_id", "width": 100},
                ],
                "rowData": [d for d in data if d["kind"] != "same"],
                "rowClassRules": {"row-review": "data.kind == 'changed'", "row-miss": "data.kind == 'removed'",
                                  "row-ok": "data.kind == 'added'", "row-moved": "data.kind == 'moved'"},
                "defaultColDef": {"sortable": False, "resizable": True},
            }).classes("w-full").style("height: 60vh")

            def toggle(e):
                grid.options["rowData"] = [d for d in data if not e.value or d["kind"] != "same"]
                grid.update()

            only.on_value_change(toggle)

    with result:
        ui.label("Choose the first file.").classes("text-sm")
    dialog.on_value_change(lambda e: None if e.value else dialog.delete())
    dialog.open()
