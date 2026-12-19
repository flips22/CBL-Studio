"""The Data management tab: add an issue localcv.db is missing, fetched from ComicVine with
your own API key, and put the issues you added back into a newly downloaded localcv.db.
Also Weekly releases: read the weekly packs into releases.db and match them to localcv.db."""

from __future__ import annotations

import sqlite3
from datetime import date

from nicegui import run as background, ui

from ..config import Settings, save_comicvine_key
from ..core import cvadd
from ..core import releases as rel


def data_management_panel(settings: Settings, dialogs_home=None) -> None:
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
        if ok and releases_refresh:  # the weekly releases they belong to
            await releases_refresh(rematch=True)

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

    releases_refresh = None  # set below, once the Weekly releases section is built
    add_btn.on_click(add)
    reinject_btn.on_click(put_back)
    forget_btn.on_click(forget)
    ui.timer(0.1, refresh, once=True)

    ui.separator()
    releases_refresh = weekly_releases_section(settings, dialogs_home)


def weekly_releases_section(settings: Settings, dialogs_home=None):
    """Read each week's pack from getcomics.org into releases.db and match its titles to localcv.db.
    Returns its refresh, which (with rematch=True) first matches the titles not matched yet
    when localcv.db has changed since they were last tried."""
    path = settings.resolved_releases_path
    ui.label("Weekly releases").classes("text-lg font-semibold")
    ui.label("Each week's pack on getcomics.org lists that week's new issues from DC, Marvel, Image and the "
             "indie publishers (before April 2020, each publisher's own week post). \"Update weeks\" reads every "
             "week since 2015 that isn't read yet (and the last three again, for late or updated packs), a page "
             "every couple of seconds, and matches each title "
             "to a localcv.db issue. Only the titles are read. Year in Review, Week in Review, People, "
             "Characters and Teams can then show just the releases.").classes("text-sm text-gray-600")
    ui.label(f"Kept in {path}: a file of its own, so it can be shared. Someone who gets it runs "
             "\"Update weeks\" for the newer weeks.").classes("text-xs text-gray-500")
    st_label = ui.label().classes("text-sm font-semibold")
    with ui.row().classes("items-center gap-2"):
        update_btn = ui.button("Update weeks", icon="event_repeat")
        stop_btn = ui.button("Stop", icon="stop", on_click=lambda: flags.update(stop=True)).props("flat")
        stop_btn.visible = False
        rematch_btn = ui.button("Match again", icon="sync").props("outline") \
            .tooltip("Match the titles that aren't matched yet: after a new localcv.db, or adding issues above")
        spinner = ui.spinner(size="md")
        spinner.visible = False
    progress = ui.label().classes("text-sm")
    flags = {"stop": False, "busy": False}

    ui.label("Titles not matched to an issue").classes("text-base font-semibold mt-2")
    ui.label("Usually an issue localcv.db doesn't have yet (add it above, then Match again), or a collection "
             "ComicVine names differently. Click a title to search for its volume, or tick titles and type the "
             "ComicVine issue to use, or mark them as having none. Your picks are kept when matching runs again.") \
        .classes("text-sm text-gray-600")
    with ui.row().classes("w-full items-end gap-2"):
        search = ui.input(placeholder="Filter").props("dense outlined clearable").classes("w-64")
        pick_id = ui.input("ComicVine issue", placeholder="4000-123456 or its address") \
            .props("dense outlined").classes("w-72")
        use_btn = ui.button("Use this issue", icon="link").props("outline dense")
        none_btn = ui.button("No ComicVine issue", icon="block").props("flat dense") \
            .tooltip("Stop showing them here (a magazine, a digital-only chapter, …)")
    columns = [
        {"name": "week", "label": "Week", "field": "week", "align": "left", "sortable": True},
        {"name": "grp", "label": "Section", "field": "grp", "align": "left", "sortable": True},
        {"name": "label", "label": "Publisher", "field": "label", "align": "left", "sortable": True},
        {"name": "title", "label": "Title", "field": "title", "align": "left", "sortable": True},
    ]
    table = ui.table(columns=columns, rows=[], row_key="id", selection="multiple",
                     pagination={"rowsPerPage": 25, "sortBy": "week", "descending": True}) \
        .classes("w-full").props("dense flat bordered")
    table.add_slot("body-cell-week", r'''
        <q-td :props="props"><a :href="props.row.url" target="_blank" class="text-primary">{{ props.value }}</a></q-td>
    ''')
    table.add_slot("body-cell-title", r'''
        <q-td :props="props"><a href="#" class="text-primary" @click.prevent="$parent.$emit('pick', props.row)"
          >{{ props.value }}</a></q-td>
    ''')
    search.bind_value_to(table, "filter")

    async def refresh(rematch: bool = False):
        if rematch and not flags["busy"]:
            flags["busy"] = True
            spinner.visible = True
            progress.text = "localcv.db has changed: matching the titles not matched yet…"
            try:
                res = await background.io_bound(rel.rematch_if_localcv_changed, settings)
            except (rel.ReleasesError, OSError, sqlite3.Error) as e:
                res, progress.text = None, f"Couldn't match: {e}"
            finally:
                flags["busy"] = False
                spinner.visible = False
            if res is not None:
                progress.text = (f"localcv.db has changed: matched {res.matched:,} more title(s); "
                                 f"{res.unmatched:,} still not matched.")
            elif progress.text.startswith("localcv.db has changed"):
                progress.text = ""
        try:
            st = await background.io_bound(rel.status, path)
            rows = await background.io_bound(rel.unmatched, path)
        except (OSError, sqlite3.Error) as e:
            st_label.text = f"Couldn't read {path}: {e}"
            return
        if not st.weeks:
            st_label.text = "No weeks read yet."
        else:
            st_label.text = (f"{st.weeks:,} weeks, {st.first} to {st.last} · {st.titles:,} titles: "
                             f"{st.matched:,} matched, {st.unmatched:,} not matched"
                             + (f", {st.skipped:,} with no ComicVine issue" if st.skipped else "")
                             + (f", {st.pending:,} not tried yet (Match again)" if st.pending else ""))
        for r in rows:
            r["url"] = r.get("url") or rel.pack_url(date.fromisoformat(r["week"]))
        table.rows = rows
        table.selected = []
        table.update()
        rematch_btn.set_enabled(bool(st.titles))

    async def run_update():
        if flags["busy"]:
            return
        flags.update(busy=True, stop=False)
        update_btn.disable()
        rematch_btn.disable()
        stop_btn.visible = spinner.visible = True
        step = {"text": "Starting"}
        ticker = ui.timer(0.3, lambda: setattr(progress, "text", step["text"]))
        try:
            res = await background.io_bound(rel.update_releases, settings,
                                            lambda t: step.__setitem__("text", t), lambda: flags["stop"])
        except (rel.ReleasesError, OSError, sqlite3.Error) as e:
            ticker.cancel()
            progress.text = f"Stopped: {e}"
            return
        finally:
            flags["busy"] = False
            update_btn.enable()
            stop_btn.visible = spinner.visible = False
        ticker.cancel()
        parts = [f"Read {len(res.read)} week(s), {res.titles:,} titles: {res.match.matched:,} matched, "
                 f"{res.match.unmatched:,} not."]
        if res.not_found:
            parts.append(f"No pack found for {len(res.not_found)} week(s): {', '.join(res.not_found[-5:])}.")
        if res.error:
            parts.append(f"Stopped early: {res.error} Update again to carry on.")
        elif flags["stop"]:
            parts.append("Stopped; Update weeks carries on from there.")
        progress.text = " ".join(parts)
        await refresh()

    async def run_rematch():
        rematch_btn.disable()
        spinner.visible = True
        try:
            res = await background.io_bound(rel.rematch, settings)
        except (rel.ReleasesError, OSError, sqlite3.Error) as e:
            ui.notify(f"Couldn't match: {e}", type="negative", multi_line=True)
            return
        finally:
            spinner.visible = False
            rematch_btn.enable()
        progress.text = (f"Matched {res.matched:,} more title(s); {res.unmatched:,} still not matched."
                         if res.matched or res.unmatched else "Nothing to match.")
        await refresh()

    async def use_issue():
        chosen = [r["id"] for r in table.selected or []]
        if not chosen:
            ui.notify("Tick the titles first", type="warning")
            return
        try:
            wanted = cvadd.parse_ids(pick_id.value or "")
        except ValueError as e:
            ui.notify(str(e), type="warning")
            return
        if len(wanted) != 1:
            ui.notify("Type one ComicVine issue", type="warning")
            return
        try:
            label = await background.io_bound(rel.pick_issue, settings, chosen, wanted[0])
        except rel.ReleasesError as e:
            ui.notify(str(e), type="warning", multi_line=True)
            return
        pick_id.value = ""
        ui.notify(f"{len(chosen)} title(s) are {label} now", type="positive")
        await refresh()

    async def no_issue():
        chosen = [r["id"] for r in table.selected or []]
        if not chosen:
            ui.notify("Tick the titles first", type="warning")
            return
        await background.io_bound(rel.set_issue, path, chosen, None, None)
        ui.notify(f"{len(chosen)} title(s) won't show here again", type="info")
        await refresh()

    def pick_dialog(row: dict) -> None:
        """Volumes for one title, found by its name and ranked for its section and week, as in a
        reading list's review: click Use this on the right one."""
        home = dialogs_home if dialogs_home is not None else ui.element("div")
        with home, ui.dialog().props("no-backdrop-dismiss") as dialog, ui.card().classes("w-[56rem] max-w-full gap-3"):
            with ui.row().classes("w-full items-center no-wrap"):
                ui.label(row["title"]).classes("text-lg font-semibold grow")
                ui.button(icon="close", on_click=dialog.close).props("flat round dense").tooltip("Close (Esc)")
            section = rel.SECTION_PUBLISHER.get(row["grp"])
            with ui.row().classes("items-center gap-3 text-sm"):
                ui.label(f"Week of {row['week']} · {row['grp']} section"
                         + (f" · {row['label']}" if row.get("label") and not section else ""))
                ui.link("Page it's listed on", row["url"], new_tab=True)
            notes = []
            if section:
                notes.append(f"In the {row['grp']} section, so {section} volumes come first; other "
                             "publishers' (a co-publication) after them.")
            if "#" not in row["title"] and row["number"] == "1":
                notes.append("The page gives no issue number, so it's #1.")
            if notes:
                ui.label(" ".join(notes)).classes("text-sm text-gray-500")
            with ui.row().classes("w-full items-center no-wrap gap-2"):
                query = ui.input(placeholder="Series name, or a ComicVine volume/issue link or ID",
                                 value=row["series"]).classes("grow").props("dense outlined clearable")
                number = ui.input("Issue", value=row["number"] or "1").props("dense outlined").classes("w-24")
                search_btn = ui.button("Search").props("outline")
            results = ui.column().classes("w-full gap-2")
            with ui.row().classes("w-full items-center mt-2"):
                async def none_here():
                    await background.io_bound(rel.set_issue, path, [row["id"]], None, None)
                    ui.notify(f"{row['title']} won't show here again", type="info")
                    dialog.close()
                    await refresh()

                ui.button("No ComicVine issue", icon="block", on_click=none_here) \
                    .props("outline dense no-caps").tooltip("A magazine, a digital-only chapter, …")
                ui.space()
                ui.button("Close", on_click=dialog.close).props("flat")

            async def use(ch) -> None:
                try:
                    label = await background.io_bound(rel.pick_issue, settings, [row["id"]], ch.issue.id)
                except rel.ReleasesError as e:
                    ui.notify(str(e), type="warning", multi_line=True)
                    return
                ui.notify(f"{row['title']} is {label} now", type="positive")
                dialog.close()
                await refresh()

            def card(ch) -> None:
                v, iss = ch.volume, ch.issue
                with ui.row().classes("w-full items-start no-wrap gap-3 border rounded p-2"):
                    if iss and iss.image_url:
                        ui.image(iss.image_url).classes("cover-thumb").props("fit=cover")
                    else:
                        ui.element("div").classes("cover-thumb")
                    with ui.column().classes("gap-1 grow min-w-0"):
                        ui.label(f"{v.name} ({v.start_year}) · {v.publisher} · {v.issue_count} issues") \
                            .classes("font-medium")
                        with ui.row().classes("gap-1 flex-wrap items-center"):
                            if iss:
                                day = iss.store_date or iss.cover_date
                                kind = "fit" if ch.near else "off"
                                which = "on sale" if iss.store_date else "cover date"
                                ui.label(f"#{iss.number} · {day or 'no date'}").classes(f"chip chip-{kind} chip-this") \
                                    .tooltip(f"{'Around' if ch.near else 'Not around'} the week of {row['week']} "
                                             f"({which})")
                            else:
                                ui.label(f"#{number.value} · not in volume").classes("chip chip-missing chip-this") \
                                    .tooltip("This volume has no issue with that number in localcv.db")
                            if not ch.fits_publisher:
                                ui.label("other publisher").classes("chip chip-off")
                        with ui.row().classes("gap-3"):
                            if iss:
                                ui.link(f"Issue #{iss.number} on ComicVine", iss.url, new_tab=True).classes("text-sm")
                            ui.link("Volume on ComicVine", f"https://comicvine.gamespot.com/volume/4050-{v.id}/",
                                    new_tab=True).classes("text-sm")
                    btn = ui.button("Use this", on_click=lambda c=ch: use(c)).props("" if ch.near else "outline")
                    if not iss:
                        btn.disable()
                        btn.tooltip("No issue with this number: change the number, or add the issue from "
                                    "ComicVine at the top of this tab")

            async def run_search(_=None) -> None:
                q = (query.value or "").strip()
                search_btn.disable()
                results.clear()
                with results:
                    ui.spinner()
                try:
                    found = await background.io_bound(rel.find_choices, settings, row,
                                                      None if q == row["series"] else q or None, number.value)
                except Exception as e:  # shown in the dialog; the log has the rest
                    results.clear()
                    with results:
                        ui.label(f"Search failed: {type(e).__name__}: {e}").classes("text-sm text-red-700")
                    raise
                finally:
                    search_btn.enable()
                results.clear()
                with results:
                    if not found:
                        ui.label(f"No volumes found for “{q or row['series']}”. Try fewer words, or paste a ComicVine link.").classes("text-sm text-gray-500")
                        return
                    ui.label(f"{len(found)} volume(s): those with issue #{number.value} around that week first") \
                        .classes("text-sm text-gray-500")
                    for ch in found:
                        card(ch)

            search_btn.on_click(run_search)
            query.on("keydown.enter", run_search)
            number.on("keydown.enter", run_search)
            ui.timer(0.05, run_search, once=True)
        dialog.on_value_change(lambda e: None if e.value else dialog.delete())
        dialog.open()

    table.on("pick", lambda e: pick_dialog(e.args))
    update_btn.on_click(run_update)
    rematch_btn.on_click(run_rematch)
    use_btn.on_click(use_issue)
    none_btn.on_click(no_issue)
    ui.timer(0.2, lambda: refresh(rematch=True), once=True)
    return refresh
