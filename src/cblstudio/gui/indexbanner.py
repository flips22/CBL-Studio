"""A banner at the top of the app when the indexes don't match localcv.db (after you
copy in a newer one), with a button that rebuilds them."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

from nicegui import run as background, ui

from ..config import Settings
from ..core import credits as cr
from ..core import cvadd
from ..core import releases as rel
from ..core.localcv import LocalCV


def index_status(settings: Settings) -> tuple[bool, str, int]:
    """(search index out of date or missing, credits index status: ok / missing / old / stale,
    issues you added in Data management that localcv.db doesn't have)."""
    cv = LocalCV(settings.localcv_path, settings.resolved_index_path)
    try:
        return cv.index_is_stale(), cr.credits_status(cv), len(cvadd.missing_issues(settings))
    finally:
        cv.close()


def rebuild(settings: Settings, progress) -> tuple[int, int, int]:
    """What `cblstudio index` does: the issues you added put back, search index, then credits.
    Returns (volumes, characters, people)."""
    if cvadd.missing_issues(settings):
        progress("Putting back the issues you added in Data management")
        cvadd.reinject(settings)
    cv = LocalCV(settings.localcv_path, settings.resolved_index_path)
    try:
        if not cv.has_issue_index():
            progress("Adding an index on cv_issue(volume_id) to localcv.db")
            cv.add_issue_index()
        volumes = cv.build_index(progress=lambda n: progress(f"Search index: {n:,} volumes"))
        chars, people = cr.build_credits(cv, progress=lambda d, t: progress(f"Credits: {d:,} of {t:,} issues"))
        if Path(settings.resolved_releases_path).is_file():  # a new localcv.db may have issues they lacked
            progress("Weekly releases: matching the titles not matched yet")
            with closing(rel.connect(settings.resolved_releases_path)) as con:
                rel.match(con, cv)
        return volumes, chars, people
    finally:
        cv.close()


def index_banner(settings: Settings) -> None:
    """Build the (hidden) banner and check the indexes once the page is up."""
    if not settings.localcv_path:
        return
    with ui.row().classes("w-full items-center gap-3 no-wrap p-3 rounded bg-amber-1 text-amber-10") as banner:
        ui.icon("update").classes("text-2xl")
        label = ui.label().classes("grow text-sm")
        button = ui.button("Rebuild indexes", icon="build")             .props("unelevated dense color=amber-9 no-caps").classes("shrink-0 whitespace-nowrap px-3")
        later = ui.button(icon="close", on_click=lambda: banner.set_visibility(False)) \
            .props("flat round dense").tooltip("Hide until the app is opened again")
    banner.visible = False

    async def check():
        try:
            search_stale, credits, missing = await background.io_bound(index_status, settings)
        except Exception:  # a missing or unreadable localcv.db is reported where it's used
            return
        if not search_stale and not missing:
            await rematch_releases()
        if not search_stale and credits == "ok" and not missing:
            return
        parts = []
        if search_stale:
            parts.append("matching may miss series added since")
        if credits in ("stale", "missing"):
            parts.append("the People, Characters and Teams tabs won't include new credits")
        added = (f"{missing} issue(s) you added in Data management aren't in localcv.db; rebuilding puts "
                 "them back first. ") if missing else ""
        old = ("The credits index was built by an older version: rebuild it for the Teams tab. "
               if credits == "old" else "")
        label.text = (("localcv.db has changed since the indexes were built, so " + " and ".join(parts) + ". "
                       if parts else "") + old + added
                      + "Rebuilding takes a couple of minutes; avoid matching while it runs.")
        banner.visible = True

    async def rematch_releases():
        """A new localcv.db (or issues added) may have the weekly releases that weren't matched."""
        try:
            res = await background.io_bound(rel.rematch_if_localcv_changed, settings)
        except Exception:  # Data management shows what's wrong with releases.db
            return
        if res and res.matched:
            ui.notify(f"localcv.db has changed: {res.matched:,} more weekly release title(s) matched an issue "
                      f"({res.unmatched:,} still not matched, in Data management).", type="positive",
                      multi_line=True)

    async def run():
        button.disable()
        later.disable()
        step = {"text": "Starting"}
        ticker = ui.timer(0.5, lambda: setattr(label, "text", f"Rebuilding: {step['text']}…"))
        try:
            volumes, chars, people = await background.io_bound(
                rebuild, settings, lambda text: step.__setitem__("text", text))
        except Exception as e:
            ticker.cancel()
            label.text = f"Couldn't rebuild the indexes: {e}. Close anything else using them and try again."
            button.enable()
            later.enable()
            return
        ticker.cancel()
        ui.notify(f"Indexes rebuilt: {volumes:,} volumes, credits for {chars:,} characters and "
                  f"{people:,} people.", type="positive", multi_line=True)
        banner.visible = False

    button.on_click(run)
    ui.timer(0.5, check, once=True)
