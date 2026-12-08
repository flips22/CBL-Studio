"""The Data management tab: add an issue localcv.db is missing, fetched from ComicVine with
your own API key, and put the issues you added back into a newly downloaded localcv.db."""

from __future__ import annotations

import sqlite3

from nicegui import run as background, ui

from ..config import Settings, save_comicvine_key
from ..core import cvadd


def data_management_panel(settings: Settings) -> None:
    if not settings.localcv_path:
        ui.label("Set localcv_path in cblstudio.toml first: this tab adds issues to it.").classes("text-sm")
        return

    ui.label("Add issues localcv.db is missing").classes("text-lg font-semibold")
    ui.label("The daily updates of localcv.db sometimes miss an issue that ComicVine has. Type its ComicVine id "
             "(12345, 4000-12345 or the issue's address; several at once is fine): it's fetched from ComicVine "
             "with your API key and written into localcv.db, with its volume (and the volume's publisher when "
             "localcv.db doesn't have it). Matching finds it straight away.") \
        .classes("text-sm text-gray-600")
    with ui.row().classes("w-full items-end gap-3 no-wrap"):
        key = ui.input("Your ComicVine API key", value=settings.comicvine_api_key, password=True,
                       password_toggle_button=True).classes("w-96").props("dense outlined")
        remember = ui.checkbox("Remember it in cblstudio.toml", value=True).props("dense")
        ui.link("Get a key", "https://comicvine.gamespot.com/api/", new_tab=True).classes("text-sm")
    with ui.row().classes("w-full items-start gap-3 no-wrap"):
        ids = ui.textarea("Issue ids", placeholder="4000-123456\nhttps://comicvine.gamespot.com/x/4000-654321/") \
            .classes("w-[32rem]").props("dense outlined autogrow")
        with ui.column().classes("gap-1"):
            add_btn = ui.button("Add from ComicVine", icon="cloud_download")
            spinner = ui.spinner(size="md")
            spinner.visible = False
    status = ui.label().classes("text-sm")
    results = ui.column().classes("w-full gap-1")

    ui.separator()
    ui.label("Issues you added").classes("text-lg font-semibold")
    ui.label("They're kept in learned.db as ComicVine sent them. When you download a new localcv.db, "
             "\"Put back\" writes the ones it doesn't have into it, without asking ComicVine again; rebuilding "
             "the indexes does that too. Rows the new localcv.db already has are left as they are. Forget "
             "stops putting an issue back (localcv.db keeps it).").classes("text-sm text-gray-600")
    with ui.row().classes("items-center gap-2"):
        reinject_btn = ui.button("Put back", icon="restore").props("outline")
        forget_btn = ui.button("Forget selected", icon="delete_outline").props("flat")
        kept_note = ui.label().classes("text-sm")
    columns = [
        {"name": "id", "label": "ComicVine id", "field": "id", "align": "left", "sortable": True},
        {"name": "issue", "label": "Issue", "field": "issue", "align": "left", "sortable": True},
        {"name": "cover_date", "label": "Cover date", "field": "cover_date", "align": "left", "sortable": True},
        {"name": "added", "label": "Added", "field": "added", "align": "left", "sortable": True},
        {"name": "where", "label": "In localcv.db", "field": "where", "align": "left", "sortable": True},
    ]
    table = ui.table(columns=columns, rows=[], row_key="id", selection="multiple").classes("w-full") \
        .props("dense flat bordered")
    table.add_slot("body-cell-id", r'''
        <q-td :props="props"><a :href="props.row.url" target="_blank" class="text-primary">4000-{{ props.value }}</a></q-td>
    ''')
    table.add_slot("body-cell-where", r'''
        <q-td :props="props"><span :class="props.row.in_localcv ? '' : 'text-red-700 font-semibold'">{{ props.value }}</span></q-td>
    ''')

    async def refresh():
        try:
            rows = await background.io_bound(cvadd.kept_issues, settings)
        except (OSError, sqlite3.Error) as e:
            kept_note.text = f"Couldn't read them: {e}"
            return
        for r in rows:
            r["where"] = "yes" if r["in_localcv"] else "missing"
        table.rows = rows
        table.selected = []
        table.update()
        missing = sum(1 for r in rows if not r["in_localcv"])
        kept_note.text = (f"{len(rows)} issue(s); {missing} missing from this localcv.db" if missing
                          else f"{len(rows)} issue(s), all in localcv.db" if rows else "None yet.")
        reinject_btn.set_enabled(bool(missing))
        forget_btn.set_enabled(bool(rows))

    async def add():
        try:
            wanted = cvadd.parse_ids(ids.value or "")
        except ValueError as e:
            ui.notify(str(e), type="warning")
            return
        api_key = (key.value or "").strip()
        if not wanted:
            ui.notify("Type an issue id", type="warning")
            return
        if not api_key:
            ui.notify("Type your ComicVine API key", type="warning")
            return
        add_btn.disable()
        spinner.visible = True
        step = {"text": "Starting"}
        ticker = ui.timer(0.3, lambda: setattr(status, "text", step["text"] + "…"))
        try:
            done = await background.io_bound(cvadd.add_issues, settings, api_key, wanted,
                                             lambda t: step.__setitem__("text", t))
        except (cvadd.ComicVineError, OSError, sqlite3.Error) as e:
            ticker.cancel()
            status.text = f"Nothing was added: {e}"
            status.classes("text-red-700")
            return
        finally:
            add_btn.enable()
            spinner.visible = False
        ticker.cancel()
        ok = [a for a in done if not a.error]
        status.classes(remove="text-red-700")
        status.text = f"{len(ok)} of {len(done)} issue(s) are in localcv.db now."
        results.clear()
        with results:
            for a in done:
                with ui.row().classes("items-center gap-2 no-wrap"):
                    if a.error:
                        ui.icon("error_outline").classes("text-red-700")
                        ui.label(f"4000-{a.issue_id}: {a.error}").classes("text-sm")
                    else:
                        ui.icon("check_circle").classes("text-green-700")
                        ui.label(f"4000-{a.issue_id}: {a.label} "
                                 f"{'added' if a.new else 'was already there; updated from ComicVine'}"
                                 f"{', with its volume' if a.new_volume else ''}").classes("text-sm")
        if ok and api_key != settings.comicvine_api_key:  # a key ComicVine accepted
            if remember.value:
                try:
                    save_comicvine_key(settings, api_key)
                except (OSError, ValueError) as e:
                    ui.notify(f"Couldn't save the key in cblstudio.toml: {e}", type="warning")
            settings.comicvine_api_key = api_key
        if ok:
            ids.value = "\n".join(f"4000-{a.issue_id}" for a in done if a.error)
            ui.notify(f"Added {len(ok)} issue(s) to localcv.db", type="positive")
        await refresh()

    async def put_back():
        reinject_btn.disable()
        try:
            res = await background.io_bound(cvadd.reinject, settings)
        except (OSError, sqlite3.Error) as e:
            ui.notify(f"Couldn't write localcv.db: {e}", type="negative", multi_line=True)
            await refresh()
            return
        ui.notify(f"Put back {len(res.written['issue'])} issue(s) into localcv.db", type="positive")
        await refresh()

    async def forget():
        chosen = list(table.selected or [])
        if not chosen:
            ui.notify("Tick the issues to forget", type="warning")
            return
        for r in chosen:
            await background.io_bound(cvadd.forget_issue, settings.learned_path, r["id"])
        ui.notify(f"Forgot {len(chosen)} issue(s); localcv.db keeps them", type="info")
        await refresh()

    add_btn.on_click(add)
    reinject_btn.on_click(put_back)
    forget_btn.on_click(forget)
    ui.timer(0.1, refresh, once=True)
