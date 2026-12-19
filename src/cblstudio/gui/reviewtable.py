"""The chart + table + Mylar buttons shared by Year in Review and the People, Characters and Teams tabs."""

from __future__ import annotations

from collections import defaultdict
from typing import Callable

from nicegui import run as background, ui

from ..config import Settings
from .theme import neutral_chart, full_text_tooltips
from ..core.mylar import Mylar, MylarError
from ..core.releases import has_releases, release_counts
from ..core.yearreview import ReviewVolume, YearSummary, summarize

COLORS = {"have": "#1f8a4c", "missing": "#c0352b", "total": "#2a45c9"}


def mylar_client(settings: Settings) -> Mylar | None:
    if settings.mylar_url and settings.mylar_api_key:
        return Mylar(settings.mylar_url, settings.mylar_api_key)
    return None


def _mylar_ids(settings: Settings) -> set[int]:
    return mylar_client(settings).series_ids()


def _mylar_add(settings: Settings, ids: list[int]) -> tuple[list[int], list[str]]:
    """Add series one by one; returns (added, error messages)."""
    mylar = mylar_client(settings)
    added, errors = [], []
    for vid in ids:
        try:
            mylar.add(vid)
            added.append(vid)
        except MylarError as e:
            errors.append(f"{vid}: {e}")
    return added, errors


class ReviewTable:
    """Volumes in a table with a per-year chart, compared with Mylar.

    extra_columns are AG Grid column definitions for fields given to set_volumes()
    through `extras` ({volume id: {field: value}}). `keep` decides which volumes show
    (types, publishers, roles); call refresh() when what it depends on changes.

    With by_issue_year, the chart counts issues by the year they came out (given to
    set_volumes() as `issue_years`, {volume id: {year: issues}}) instead of volumes by
    start year: for the People, Characters and Teams tabs, where a 2015 cover for a 1937
    volume belongs in 2015.

    With weekly releases (releases.db, Data management), a Releases column counts each
    volume's issues that were in a weekly pack, and "Releases only" keeps those volumes.
    """

    def __init__(self, settings: Settings, dialogs_home, keep: Callable[[ReviewVolume], bool],
                 extra_columns: list[dict] | None = None, by_issue_year: bool = False):
        self.settings = settings
        self.by_issue_year = by_issue_year
        self.issue_years: dict[int, dict[int, int]] = {}
        self.dialogs_home = dialogs_home
        self.keep = keep
        self.volumes: list[ReviewVolume] = []
        self.extras: dict[int, dict] = {}
        self.mylar_ids: set[int] | None = None
        self.mylar = mylar_client(settings)
        self._checking = False
        self.release_counts: dict[int, int] = {}
        self.releases_on = has_releases(settings.resolved_releases_path)

        with ui.row().classes("w-full items-center gap-3"):
            if self.mylar:
                self.mylar_status = ui.label("Mylar: not checked yet").classes("text-sm")
                self.mylar_btn = ui.button("Check Mylar", icon="sync", on_click=self.check_mylar) \
                    .props("outline dense")
            else:
                self.mylar_status = ui.label(
                    "Mylar isn't set up, so the table can't show what you have. "
                    "Add url and api_key under [mylar] in cblstudio.toml.").classes("text-sm text-gray-500")
            self.spinner = ui.spinner(size="md")
            self.spinner.visible = False

        self.summary = ui.label("").classes("text-lg font-semibold")
        self.chart_box = ui.column().classes("w-full")

        with ui.row().classes("w-full items-center gap-2 no-wrap"):
            self.search = ui.input(placeholder="Search (any column)") \
                .props("dense outlined clearable").classes("grow")
            self.missing_only = None
            if self.mylar:
                self.missing_only = ui.switch("Missing only").props("dense") \
                    .tooltip("Show only volumes that aren't in Mylar")
            self.releases_only = ui.switch("Releases only").props("dense") \
                .tooltip("Only volumes with issues in a weekly pack (Weekly releases, on the Data management tab)")
            self.releases_only.visible = self.releases_on
            ui.button("Clear filters", on_click=self.clear_filters).props("flat dense")
            if self.mylar:
                ui.button("Add selected to Mylar", on_click=self.add_selected).props("outline dense")
                ui.button("Add all missing shown", on_click=self.add_missing_shown).props("outline dense")

        columns = [
            {"headerName": "", "field": "cover", "width": 64, "filter": False, "sortable": False,
             ":cellRenderer": "(p) => { if (!p.value) return ''; const i = document.createElement('img');"
                              " i.src = p.value; i.loading = 'lazy'; i.style.height = '56px';"
                              " i.style.borderRadius = '3px'; return i; }"},
            {"headerName": "Volume", "field": "name", "flex": 3, "minWidth": 220,
             ":cellRenderer": "(p) => { const a = document.createElement('a'); a.href = p.data.url;"
                              " a.target = '_blank'; a.textContent = p.value; return a; }"},
            {"headerName": "Year", "field": "year", "width": 100, "filter": "agNumberColumnFilter",
             "headerTooltip": "The year the volume started"},
            *([{"headerName": "Their years", "field": "cyears", "width": 130,
                "headerTooltip": "When the issues they're credited in came out",
                ":cellRenderer": "(p) => { const y = (p.value || '').split(', ').filter(Boolean);"
                                 " if (!y.length) return ''; return y.length == 1 ? y[0]"
                                 " : y[0] + '–' + y[y.length - 1]; }"}] if by_issue_year else []),
            {"headerName": "Publisher", "field": "publisher", "flex": 1, "minWidth": 120},
            {"headerName": "Type", "field": "type", "width": 110},
            {"headerName": "Issues", "field": "issues", "width": 100, "filter": "agNumberColumnFilter"},
            *(extra_columns or []),
            {"headerName": "Releases", "field": "releases", "width": 115, "filter": "agNumberColumnFilter",
             "hide": not self.releases_on,
             "headerTooltip": "How many of its issues were in a weekly pack (Weekly releases, Data management)"},
            {"headerName": "First issue", "field": "first", "width": 125},
            {"headerName": "In Mylar", "field": "mylar", "width": 115,
             ":cellRenderer": "(p) => { if (!p.data.mylar_url || p.value !== 'Yes') return p.value;"
                              " const a = document.createElement('a'); a.href = p.data.mylar_url;"
                              " a.target = '_blank'; a.textContent = 'Yes, view'; return a; }"},
        ]
        self.grid = ui.aggrid(full_text_tooltips({
            "defaultColDef": {"filter": "agTextColumnFilter", "floatingFilter": True, "sortable": True,
                              "resizable": True},
            "columnDefs": columns,
            "rowData": [],
            ":getRowId": "(params) => String(params.data.id)",
            "rowSelection": {"mode": "multiRow"},
            "rowHeight": 64,
            "rowClassRules": {"row-miss": 'data.mylar == "Missing"'},
        })).classes("w-full").style("height: 560px")
        self.search.on_value_change(self._on_search)
        if self.missing_only:
            self.missing_only.on_value_change(lambda _: self._apply_missing_filter())
        self.releases_only.on_value_change(lambda _: self.refresh() if self.volumes else None)

    # ---------- data ----------

    def set_volumes(self, volumes: list[ReviewVolume], extras: dict[int, dict] | None = None,
                    issue_years: dict[int, dict[int, int]] | None = None) -> None:
        self.volumes = volumes
        self.extras = extras or {}
        self.issue_years = issue_years or {}
        self._load_releases()
        self.refresh()

    def _load_releases(self) -> None:
        """Release counts for these volumes; the column shows once releases.db has some."""
        path = self.settings.resolved_releases_path
        on = has_releases(path)
        try:
            self.release_counts = release_counts(path, [v.id for v in self.volumes]) if on else {}
        except Exception:  # an unreadable releases.db never stops the table
            self.release_counts, on = {}, False
        if on != self.releases_on:
            self.releases_on = on
            self.releases_only.visible = on
            for col in self.grid.options["columnDefs"]:
                if col.get("field") == "releases":
                    col["hide"] = not on

    def shown(self) -> list[ReviewVolume]:
        # Releases only leaves out volumes here, not in the grid, so the chart and counts follow it.
        releases = self.releases_on and self.releases_only.value
        return [v for v in self.volumes if self.keep(v) and (not releases or self.release_counts.get(v.id))]

    def _rows(self, shown: list[ReviewVolume]) -> list[dict]:
        ids = self.mylar_ids
        out = []
        for v in shown:
            have = None if ids is None else v.id in ids
            out.append({
                "id": v.id, "cover": v.image_url, "name": v.name, "url": v.url, "year": v.start_year,
                "publisher": v.publisher, "type": v.type, "issues": v.issue_count,
                "first": (v.first_cover_date or "")[:10],
                "mylar": "—" if have is None else "Yes" if have else "Missing",
                "mylar_url": self.mylar.view_url(v.id) if (self.mylar and have) else "",
                "cyears": ", ".join(str(y) for y in sorted(self.issue_years.get(v.id, {}))),
                "releases": self.release_counts.get(v.id, 0),
                **self.extras.get(v.id, {}),
            })
        return out

    def refresh(self) -> None:
        shown = self.shown()
        self.grid.options["rowData"] = self._rows(shown)
        self.grid.options["quickFilterText"] = self.search.value or ""  # keep the search across reloads
        self.grid.update()
        self._apply_missing_filter()
        ids = self.mylar_ids
        years = summarize(shown, ids)
        total = len(shown)
        chart_years = self._issue_year_summary(shown) if self.by_issue_year else years
        hidden = len(self.volumes) - total
        note = f" ({hidden:,} hidden by the filters)" if hidden else ""
        if ids is None:
            self.summary.text = f"{total:,} volumes{note}"
        else:
            have = sum(y.in_mylar for y in years)
            self.summary.text = f"{total:,} volumes · {have:,} in Mylar · {total - have:,} missing{note}"
        self._chart(chart_years, ids is not None)

    def _issue_year_summary(self, shown: list[ReviewVolume]) -> list[YearSummary]:
        """Per cover year: their issues, and how many are in volumes you have in Mylar."""
        total: dict[int, int] = defaultdict(int)
        have: dict[int, int] = defaultdict(int)
        for v in shown:
            for year, n in self.issue_years.get(v.id, {}).items():
                total[year] += n
                if self.mylar_ids and v.id in self.mylar_ids:
                    have[year] += n
        if not total:
            return []
        # Every year in the span, so gaps in a career show as gaps.
        return [YearSummary(y, total.get(y, 0), have.get(y, 0)) for y in range(min(total), max(total) + 1)]

    def _chart(self, years, with_mylar: bool) -> None:
        self.chart_box.clear()
        if not years:
            return
        with self.chart_box:
            if with_mylar:
                series = [
                    {"name": "In Mylar", "type": "bar", "stack": "all", "data": [y.in_mylar for y in years],
                     "itemStyle": {"color": COLORS["have"]}},
                    {"name": "Missing", "type": "bar", "stack": "all", "data": [y.missing for y in years],
                     "itemStyle": {"color": COLORS["missing"]}},
                ]
            else:
                series = [{"name": self._unit(), "type": "bar", "data": [y.total for y in years],
                           "itemStyle": {"color": COLORS["total"]}}]
            options = {
                "animation": False,
                "grid": {"left": 56, "right": 16, "top": 32, "bottom": 56},
                "legend": {"top": 0},
                "tooltip": {"trigger": "axis"},
                "xAxis": {"type": "category", "data": [str(y.year) for y in years]},
                "yAxis": {"type": "value", "name": self._unit(), "minInterval": 1},
                "dataZoom": [{"type": "inside"}, {"type": "slider", "height": 14, "bottom": 8}],
                "series": series,
            }
            ui.echart(neutral_chart(options), on_point_click=self._on_bar).classes("w-full").style("height: 260px")

    def _unit(self) -> str:
        return "Issues" if self.by_issue_year else "Volumes"

    # ---------- filters ----------

    async def _on_bar(self, e) -> None:
        # Click a year: show just that year's volumes in the table (for people and
        # characters, the volumes with their issues from that year).
        year = int(e.name)
        if self.by_issue_year:
            column, model = "cyears", f'{{filterType: "text", type: "contains", filter: "{year}"}}'
        else:
            column, model = "year", f'{{filterType: "number", type: "equals", filter: {year}}}'
        await ui.run_javascript(f"""
            const api = getElement({self.grid.id})?.api;
            api.setColumnFilterModel("{column}", {model}).then(() => api.onFilterChanged());
        """)
        ui.notify(f"Showing {year}. “Clear filters” shows every year again.")

    def _on_search(self, e) -> None:
        self.grid.options["quickFilterText"] = e.value or ""
        self.grid.run_grid_method("setGridOption", "quickFilterText", e.value or "")

    def _apply_missing_filter(self) -> None:
        """Set or clear the In Mylar column filter to match the Missing only switch."""
        if not self.missing_only:
            return
        if self.missing_only.value and self.mylar_ids is None:
            if self._checking:
                return  # refresh() after the check applies the filter
            ui.notify("Checking Mylar first…")
            ui.timer(0.01, self.check_mylar, once=True)  # refresh() calls back here afterwards
            return
        model = ('{filterType: "text", type: "equals", filter: "Missing"}' if self.missing_only.value
                 else "null")
        ui.run_javascript(f"""
            const api = getElement({self.grid.id})?.api;
            if (api) api.setColumnFilterModel("mylar", {model}).then(() => api.onFilterChanged());
        """)

    def clear_filters(self) -> None:
        self.search.set_value("")
        self.releases_only.set_value(False)
        if self.missing_only:
            self.missing_only.set_value(False)
        self.grid.run_grid_method("setFilterModel", None)

    # ---------- Mylar ----------

    async def check_mylar(self) -> None:
        if not self.mylar or self._checking:
            return
        self._checking = True
        self.spinner.visible = True
        try:
            self.mylar_ids = await background.io_bound(_mylar_ids, self.settings)
            self.mylar_status.text = f"Mylar: {len(self.mylar_ids):,} series"
        except MylarError as e:
            ui.notify(str(e), type="negative", multi_line=True, timeout=10000)
            self.mylar_status.text = "Mylar: couldn't connect"
            if self.missing_only:
                self.missing_only.set_value(False)
        finally:
            self.spinner.visible = False
            self._checking = False
        self.refresh()

    async def check_mylar_once(self) -> None:
        """Check Mylar the first time there is something to compare."""
        if self.mylar and self.mylar_ids is None:
            await self.check_mylar()

    async def _shown_ids(self) -> list[int]:
        """IDs of the rows the column filters and search leave visible."""
        ids = await ui.run_javascript(f"""
            const api = getElement({self.grid.id})?.api; const out = [];
            api?.forEachNodeAfterFilter(n => out.push(n.data.id)); return out;
        """)
        return [int(i) for i in ids or []]

    def _confirm_add(self, ids: list[int], what: str) -> None:
        names = {v.id: f"{v.name} ({v.start_year})" for v in self.volumes}
        listing = ", ".join(names.get(i, str(i)) for i in ids[:8]) + (
            f", and {len(ids) - 8} more" if len(ids) > 8 else "")
        with self.dialogs_home, ui.dialog().props("no-backdrop-dismiss") as dialog, ui.card().classes("w-[40rem] max-w-full gap-3"):
            ui.label(f"Add {len(ids)} series to Mylar?").classes("text-lg font-semibold")
            ui.label(f"{what}: {listing}.").classes("text-sm")
            ui.label("Mylar starts tracking each one and may begin searching for issues, depending on your "
                     "Mylar settings. You can remove series in Mylar later.").classes("text-sm text-gray-500")
            progress = ui.label("").classes("text-sm")
            with ui.row().classes("gap-2"):
                go_btn = ui.button(f"Add {len(ids)} series")
                ui.button("Cancel", on_click=dialog.close).props("flat")

            async def do_add():
                go_btn.disable()
                progress.text = "Adding..."
                added, errors = await background.io_bound(_mylar_add, self.settings, ids)
                if self.mylar_ids is not None:
                    self.mylar_ids.update(added)
                ui.notify(f"Added {len(added)} series to Mylar"
                          + (f"; {len(errors)} failed: {errors[0]}" if errors else "."),
                          type="positive" if not errors else "warning", multi_line=True, timeout=10000)
                self.refresh()
                dialog.close()

            go_btn.on_click(do_add)
        dialog.on_value_change(lambda e: None if e.value else dialog.delete())
        dialog.open()

    def _need_mylar_check(self) -> bool:
        if self.mylar_ids is None:
            ui.notify("Click “Check Mylar” first, so series you already have aren't added again.",
                      type="warning")
            return True
        return False

    async def add_selected(self) -> None:
        if self._need_mylar_check():
            return
        selected = await self.grid.get_selected_rows()
        ids = [r["id"] for r in selected if r["mylar"] == "Missing"]
        if not ids:
            ui.notify("Tick the rows to add first (ones already in Mylar are skipped)", type="warning")
            return
        self._confirm_add(ids, "Selected")

    async def add_missing_shown(self) -> None:
        if self._need_mylar_check():
            return
        visible = set(await self._shown_ids())
        ids = [v.id for v in self.shown() if v.id in visible and v.id not in self.mylar_ids]
        if not ids:
            ui.notify("Nothing missing among the rows shown", type="positive")
            return
        self._confirm_add(ids, "Missing from Mylar, among the rows shown")
