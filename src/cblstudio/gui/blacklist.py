"""The publisher blacklist: see it, add to it and remove from it, from anywhere in the app.

Changes are written to [matching] publisher_blacklist in cblstudio.toml and used
straight away: matching never suggests those publishers' volumes, and the People and
Characters and Teams tabs hide them (with "Hide blacklisted publishers" ticked).
"""

from __future__ import annotations

from typing import Callable

from nicegui import run as background, ui

from ..config import Settings, save_publisher_blacklist


class Blacklist:
    """One per page: the editor window, and who to tell when the list changes."""

    def __init__(self, settings: Settings, dialogs_home):
        self.settings = settings
        self.dialogs_home = dialogs_home
        self.listeners: list[Callable[[], None]] = []
        self._all_publishers: list[str] | None = None

    @property
    def names(self) -> list[str]:
        return list(self.settings.matching.publisher_blacklist)

    def __contains__(self, publisher: str) -> bool:
        return publisher in self.settings.matching.publisher_blacklist

    def on_change(self, fn: Callable[[], None]) -> None:
        self.listeners.append(fn)

    def save(self, names: list[str]) -> bool:
        try:
            path = save_publisher_blacklist(self.settings, names)
        except (OSError, ValueError) as e:
            ui.notify(f"Couldn't save the blacklist to cblstudio.toml: {e}", type="negative", multi_line=True)
            return False
        for fn in self.listeners:
            fn()
        self.last_path = path
        return True

    def add(self, publishers: list[str]) -> list[str]:
        """Add these publishers; returns the ones that weren't on it yet."""
        new = [p for p in publishers if p and p not in self]
        if new and self.save(self.names + new):
            ui.notify(f"Added to the blacklist: {', '.join(new)}", type="positive", multi_line=True)
            return new
        return []

    def remove(self, publisher: str) -> None:
        if self.save([n for n in self.names if n != publisher]):
            ui.notify(f"Removed from the blacklist: {publisher}")

    async def _publisher_names(self) -> list[str]:
        if self._all_publishers is None:
            from .yearreview import _publishers, _with_cv

            try:
                pubs = await background.io_bound(_with_cv, self.settings, _publishers)
                self._all_publishers = sorted({name for _, name, _ in pubs if name}, key=str.lower)
            except Exception:  # no localcv.db yet: type names by hand
                self._all_publishers = []
        return self._all_publishers

    async def open(self) -> None:
        """The editor window."""
        options = await self._publisher_names()
        with self.dialogs_home, ui.dialog().props("no-backdrop-dismiss") as dialog, \
                ui.card().classes("w-[40rem] max-w-full gap-2"):
            ui.label("Publisher blacklist").classes("text-lg font-semibold")
            ui.label("Matching never suggests volumes from these publishers (mostly foreign reprints), and "
                     "the People, Characters and Teams tabs can hide them. Saved in cblstudio.toml.") \
                .classes("text-sm text-gray-500")
            with ui.row().classes("w-full items-center gap-2 no-wrap"):
                pick = ui.select([o for o in options if o not in self], with_input=True, multiple=True,
                                 new_value_mode="add-unique", label="Add publishers") \
                    .classes("grow").props("use-chips dense outlined") \
                    .tooltip("Pick from localcv.db's publishers, or type a name and press Enter")
                add_btn = ui.button("Add", icon="add")
            count = ui.label().classes("text-sm font-semibold")
            box = ui.column().classes("w-full gap-0 max-h-96 overflow-auto")

            def draw():
                box.clear()
                names = sorted(self.names, key=str.lower)
                count.text = f"{len(names)} publisher{'s' if len(names) != 1 else ''} on the blacklist"
                with box:
                    for name in names:
                        with ui.row().classes("w-full items-center gap-1 no-wrap"):
                            ui.button(icon="close", on_click=lambda n=name: (self.remove(n), refresh())) \
                                .props("flat round dense size=sm").classes("text-grey-6") \
                                .tooltip("Take it off the blacklist")
                            ui.label(name).classes("text-sm")

            def refresh():
                pick.set_options([o for o in options if o not in self], value=[])
                draw()

            def add():
                chosen = list(pick.value or [])
                if not chosen:
                    ui.notify("Pick or type a publisher first", type="warning")
                    return
                self.add(chosen)
                refresh()

            add_btn.on_click(add)
            draw()
            with ui.row().classes("w-full justify-end"):
                ui.button("Close", on_click=dialog.close).props("flat")
        dialog.on_value_change(lambda e: None if e.value else dialog.delete())
        dialog.open()
