"""The Year in Review, People, Characters and Teams tabs: volumes compared with your Mylar."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from nicegui import run as background, ui

from ..config import Settings
from ..core import credits as cr
from ..core.cbl import safe_filename, to_xml
from ..core.localcv import LocalCV
from ..core.yearreview import ALL_TYPES, DEFAULT_PUBLISHERS, DEFAULT_TYPES, load_volumes, publishers
from .reviewtable import ReviewTable

MIN_PUBLISHER_VOLUMES = 3  # keep the publisher list to ones with a few volumes


def _with_cv(settings: Settings, fn, *args):
    cv = LocalCV(settings.localcv_path, settings.resolved_index_path)
    try:
        return fn(cv, *args)
    finally:
        cv.close()


def _publishers(cv: LocalCV) -> list[tuple[int, str, int]]:
    return [p for p in publishers(cv) if p[2] >= MIN_PUBLISHER_VOLUMES]


def _types_box():
    return ui.select(ALL_TYPES, multiple=True, value=list(DEFAULT_TYPES), label="Types") \
        .classes("min-w-[18rem]").props("use-chips dense outlined") \
        .tooltip("From each volume's ComicVine description, with the rules of yearInReviewTypeMaker. "
                 "TPB, HC and Reprint are left out by default.")


def year_review_panel(settings: Settings, dialogs_home) -> None:
    """Build the Year in Review tab inside the current container."""
    this_year = date.today().year
    if not settings.localcv_path:
        ui.label("Set localcv_path in cblstudio.toml to use Year in Review.").classes("text-red-800")
        return

    ui.label("Every volume that started in the years you choose, from the publishers you choose, "
             "and which ones you already have in Mylar.").classes("text-sm text-gray-500")
    with ui.row().classes("w-full items-end gap-4 flex-wrap"):
        try:
            pubs = _with_cv(settings, _publishers)
        except Exception as e:  # a missing or unreadable localcv.db
            ui.label(f"Couldn't read the publishers from localcv.db: {e}").classes("text-red-800")
            return
        options = {pid: f"{name} ({count:,})" for pid, name, count in pubs}
        publisher_box = ui.select(options, multiple=True, with_input=True, label="Publishers",
                                  value=[p for p in DEFAULT_PUBLISHERS if p in options]) \
            .classes("min-w-[22rem] grow").props("use-chips dense outlined")
        year_from = ui.number("From year", value=this_year - 1, precision=0).classes("w-28").props("dense outlined")
        year_to = ui.number("To year", value=this_year, precision=0).classes("w-28").props("dense outlined")
        types_box = _types_box()
        show_btn = ui.button("Show")

    table = ReviewTable(settings, dialogs_home, keep=lambda v: v.type in set(types_box.value or []))

    async def show() -> None:
        pubs = list(publisher_box.value or [])
        if not pubs:
            ui.notify("Pick at least one publisher", type="warning")
            return
        y0, y1 = int(year_from.value or this_year), int(year_to.value or this_year)
        if y0 > y1:
            y0, y1 = y1, y0
        table.spinner.visible = True
        show_btn.disable()
        try:
            vols = await background.io_bound(_with_cv, settings, load_volumes, pubs, y0, y1)
        finally:
            table.spinner.visible = False
            show_btn.enable()
        table.set_volumes(vols)
        await table.check_mylar_once()

    show_btn.on_click(show)
    types_box.on_value_change(lambda _: table.refresh() if table.volumes else None)


# ---------- People, Characters and Teams ----------

def credits_review_panel(settings: Settings, dialogs_home, kind: str, blacklist=None) -> None:
    """The People tab (kind="person"), the Characters tab ("character") or the Teams tab ("team")."""
    noun = {"person": "person", "character": "character", "team": "team"}[kind]
    if not settings.localcv_path:
        ui.label("Set localcv_path in cblstudio.toml first.").classes("text-red-800")
        return
    if blacklist is None:  # no editor on this page: the list from cblstudio.toml
        from .blacklist import Blacklist

        blacklist = Blacklist(settings, dialogs_home)

    ui.label("Every volume a creator worked on, and which ones you have in Mylar."
             if kind == "person" else
             f"Every volume a {noun} appears in, and which ones you have in Mylar.") \
        .classes("text-sm text-gray-500")

    # The credits index has to exist first.
    build_row = ui.row().classes("w-full items-center gap-3")
    with build_row:
        build_label = ui.label("").classes("text-sm")
        build_btn = ui.button("Build credits index").props("outline dense")
        build_progress = ui.linear_progress(value=0, show_value=False).classes("w-64")
        build_progress.visible = False
    build_row.visible = False

    with ui.row().classes("w-full items-end gap-4 flex-wrap"):
        query = ui.input(f"Find a {noun}", placeholder="Name or ComicVine ID, then Enter") \
            .classes("min-w-[18rem]").props("dense outlined clearable")
        results = ui.select({}, label="Matches").classes("min-w-[24rem] grow").props("dense outlined")
        types_box = _types_box()
        roles_box = None
        if kind == "person":
            roles_box = ui.select(cr.ROLE_GROUPS, multiple=True, value=[], label="Roles (any when empty)") \
                .classes("min-w-[14rem]").props("use-chips dense outlined")
        hide_pubs = ui.checkbox("Hide blacklisted publishers", value=True) \
            .tooltip("The publisher blacklist (Panini, Marvel UK and others): Publisher blacklist on the "
                     "Reading lists tab, or [matching] in cblstudio.toml")
    with ui.row().classes("w-full items-end gap-2 flex-wrap") as pubs_row:
        pubs_box = ui.select({}, multiple=True, value=[], label="Publishers") \
            .classes("min-w-[24rem] grow").props("dense outlined options-dense") \
            .tooltip("Untick a publisher to hide its volumes")
        ui.button("All", on_click=lambda: pubs_box.set_value(list(pubs_box.options))).props("flat dense no-caps")
        ui.button("None", on_click=lambda: pubs_box.set_value([])).props("flat dense no-caps")
        bl_btn = ui.button("Add to blacklist…", icon="block").props("outline dense no-caps") \
            .tooltip("Put publishers from this list on the blacklist, for matching and these tabs")
    pubs_row.visible = False
    with ui.row().classes("w-full items-center gap-3"):
        heading = ui.html("").classes("text-base")
        export_btn = ui.button("Export CBL…", icon="download").props("outline dense no-caps") \
            .tooltip("Every issue in the volumes shown (Types, Roles and the blacklist apply), as a reading list")
        export_btn.visible = False

    def keep(v) -> bool:
        if v.type not in set(types_box.value or []):
            return False
        if hide_pubs.value and v.publisher in blacklist:
            return False
        if pubs_box.options and v.publisher not in set(pubs_box.value or []):
            return False
        if roles_box is not None and roles_box.value:
            groups = cr.role_groups(table.extras.get(v.id, {}).get("roles", ""))
            if not groups & set(roles_box.value):
                return False
        return True

    extra = [{"headerName": "With them" if kind == "person" else "Appears in", "field": "credited",
              "width": 120, "filter": "agNumberColumnFilter",
              "headerTooltip": "How many issues of this volume they're credited in"}]
    if kind == "person":
        extra.append({"headerName": "Roles", "field": "roles", "flex": 1, "minWidth": 140})
    table = ReviewTable(settings, dialogs_home, keep=keep, extra_columns=extra, by_issue_year=True)
    found: dict[int, cr.Credit] = {}

    async def check_index() -> bool:
        """True when the credits index can be used (even if older than localcv.db)."""
        status = await background.io_bound(_with_cv, settings, cr.credits_status)
        build_row.visible = status != "ok"
        if status == "old":
            build_label.text = ("Rebuild the credits index: this version also keeps teams and the years "
                                "their issues came out. It takes about a minute.")
        if status == "missing":
            build_label.text = ("The credits index hasn't been built yet. It reads every issue's credits "
                                "from localcv.db once, which takes about a minute.")
        elif status == "stale":
            build_label.text = ("localcv.db has changed since the credits index was built. Rebuild it to include new "
                                "issues (the old one still works meanwhile).")
        return status != "missing"

    async def build() -> None:
        build_btn.disable()
        build_progress.visible = True
        state = {"done": 0, "total": 1}

        def on_progress(done, total):
            state.update(done=done, total=total)

        def tick():
            build_progress.value = state["done"] / max(state["total"], 1)
            build_label.text = f"Reading credits: {state['done']:,} of {state['total']:,} issues"

        timer = ui.timer(0.5, tick)
        try:
            chars, people = await background.io_bound(_with_cv, settings, cr.build_credits, on_progress)
            ui.notify(f"Credits index built: {chars:,} characters and {people:,} people.", type="positive")
        except Exception as e:
            ui.notify(f"Couldn't build the credits index: {e}", type="negative", multi_line=True)
        finally:
            timer.cancel()
            build_progress.visible = False
            build_btn.enable()
        await check_index()

    async def find() -> None:
        text = (query.value or "").strip()
        if not text:
            return
        if not await check_index():
            ui.notify("Build the credits index first", type="warning")
            return
        hits = await background.io_bound(_with_cv, settings, cr.search, kind, text)
        found.clear()
        found.update({c.id: c for c in hits})
        results.set_options({c.id: f"{c.name} · {c.volumes:,} volumes, {c.issues:,} issues" for c in hits},
                            value=hits[0].id if hits else None)
        if not hits:
            ui.notify(f"No {noun} matches “{text}”", type="warning")

    async def show(credit_id) -> None:
        if credit_id not in found:
            return
        credit = found[credit_id]
        current["credit"] = credit
        export_btn.visible = True
        prefix = cr.URL_PREFIX[kind]
        heading.content = (f'<a href="{credit.url(kind)}" target="_blank"><b>{credit.name}</b></a> '
                           f"· ComicVine {prefix}-{credit.id}")
        table.spinner.visible = True
        try:
            rows = await background.io_bound(_with_cv, settings, cr.volumes_for, kind, credit.id)
        finally:
            table.spinner.visible = False
        extras = {r.volume.id: {"credited": r.issues, "roles": r.roles} for r in rows}
        pub_counts.clear()
        for r in rows:
            pub_counts[r.volume.publisher] = pub_counts.get(r.volume.publisher, 0) + 1
        set_publisher_options(select_all=True)
        table.set_volumes([r.volume for r in rows], extras, {r.volume.id: r.years for r in rows})
        await table.check_mylar_once()

    current: dict = {"credit": None}
    pub_counts: dict[str, int] = {}

    def set_publisher_options(select_all: bool = False) -> None:
        """This person's or character's publishers, busiest first (not the blacklisted ones while
        they're hidden). Ticked: all of them after a new search, else the ones ticked before."""
        names = sorted((p for p in pub_counts if not (hide_pubs.value and p in blacklist)),
                       key=lambda p: (-pub_counts[p], p.lower()))
        before = set(pubs_box.value or [])
        known = set(pubs_box.options or {})
        options = {p: f"{p or 'Unknown publisher'} ({pub_counts[p]:,})" for p in names}
        value = names if select_all else [p for p in names if p in before or p not in known]
        pubs_box.set_options(options, value=value)
        pubs_row.visible = bool(pub_counts)
        show_publisher_count()

    def show_publisher_count():
        n, total = len(pubs_box.value or []), len(pubs_box.options or {})
        text = f"All {total} publishers" if n == total else f"{n} of {total} publishers"
        pubs_box.props(f'display-value="{text}"')

    def blacklist_dialog():
        options = {p: f"{p} ({pub_counts[p]:,} volume{'s' if pub_counts[p] != 1 else ''})"
                   for p in sorted(pub_counts, key=lambda p: (-pub_counts[p], p.lower())) if p and p not in blacklist}
        if not options:
            ui.notify("Every publisher here is already on the blacklist", type="warning")
            return
        with dialogs_home, ui.dialog().props("no-backdrop-dismiss") as dialog, \
                ui.card().classes("w-[36rem] max-w-full gap-2"):
            ui.label("Add to the publisher blacklist").classes("text-lg font-semibold")
            ui.label("Their volumes are never suggested when matching, and are hidden here while "
                     "“Hide blacklisted publishers” is ticked. Saved in cblstudio.toml.").classes("text-sm text-gray-500")
            pick = ui.select(options, multiple=True, value=[], label="Publishers") \
                .classes("w-full").props("use-chips outlined")
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button("Cancel", on_click=dialog.close).props("flat")

                def go():
                    if not pick.value:
                        ui.notify("Pick at least one publisher", type="warning")
                        return
                    blacklist.add(list(pick.value))
                    dialog.close()

                ui.button("Add to blacklist", icon="block", on_click=go)
        dialog.on_value_change(lambda e: None if e.value else dialog.delete())
        dialog.open()

    def blacklist_changed():
        if pub_counts:
            set_publisher_options()
        if table.volumes:
            table.refresh()

    blacklist.on_change(blacklist_changed)
    bl_btn.on_click(blacklist_dialog)

    def export_dialog():
        credit = current["credit"]
        if credit is None:
            return
        vols = table.shown()
        roles = set(roles_box.value or []) if roles_box is not None else set()
        with dialogs_home, ui.dialog().props("no-backdrop-dismiss") as dialog, \
                ui.card().classes("w-[36rem] max-w-full gap-2"):
            ui.label(f"Export {credit.name}'s issues as a CBL").classes("text-lg font-semibold")
            what = "they're credited on" + (f" as {', '.join(sorted(roles)).lower()}" if roles else "") \
                if kind == "person" else "they appear in"
            ui.label(f"Every issue {what} in the {len(vols):,} volume(s) shown: Types"
                     + (", Roles" if kind == "person" else "")
                     + " and the blacklist apply, as in the table.").classes("text-sm text-gray-500")
            name = ui.input("List name", value=f"{credit.name} ({'Credits' if kind == 'person' else 'Appearances'})") \
                .classes("w-full").props("outlined")
            order = ui.radio({"cover": "Cover date", "publish": "Store date (in-store; the cover date when "
                              "ComicVine has none, as for most issues before 2000)"},
                             value="cover").props("dense")
            note = ui.label("").classes("text-sm")
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button("Cancel", on_click=dialog.close).props("flat")
                go_btn = ui.button("Export", icon="download")

            async def go():
                go_btn.disable()
                note.text = "Reading their issues…"
                found_issues = await background.io_bound(_with_cv, settings, cr.appearances, kind, credit.id,
                                                         vols, roles or None, order.value)
                if not found_issues:
                    note.text = "No issues found in the volumes shown."
                    go_btn.enable()
                    return
                list_name = safe_filename((name.value or credit.name).strip())
                xml = to_xml(cr.appearances_list(list_name, found_issues))
                out_dir = Path(settings.output_dir)
                out_dir.mkdir(parents=True, exist_ok=True)
                path = out_dir / f"{list_name}.cbl"
                path.write_text(xml, encoding="utf-8")
                undated = sum(1 for a in found_issues if not a.date(order.value))
                ui.download(xml.encode("utf-8"), f"{list_name}.cbl", "application/xml")
                ui.notify(f"Wrote {len(found_issues):,} issues to {path}"
                          + (f" ({undated} without a date are at the end)" if undated else ""),
                          type="positive", multi_line=True, timeout=8000)
                dialog.close()

            go_btn.on_click(go)
        dialog.on_value_change(lambda e: None if e.value else dialog.delete())
        dialog.open()

    export_btn.on_click(export_dialog)
    build_btn.on_click(build)
    query.on("keydown.enter", find)
    results.on_value_change(lambda e: show(e.value))
    for box in (types_box, pubs_box, *([roles_box] if roles_box else [])):
        box.on_value_change(lambda _: table.refresh() if table.volumes else None)
    hide_pubs.on_value_change(lambda _: blacklist_changed())
    pubs_box.on_value_change(lambda _: show_publisher_count())
    ui.timer(0.1, check_index, once=True)
