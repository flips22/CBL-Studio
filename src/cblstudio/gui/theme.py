"""Light and dark mode: the switch, and chart colors that read on both backgrounds."""

from __future__ import annotations

from nicegui import app, ui

MODES = {"auto": "Auto", "light": "Light", "dark": "Dark"}
_VALUES = {"auto": None, "light": False, "dark": True}  # ui.dark_mode: None follows the system

# Charts are drawn once, so instead of redrawing them when the mode changes, their
# text and lines use greys that work on white and on near-black.
TEXT = "#8a90a2"
AXIS = "rgba(128, 128, 128, 0.55)"
GRID = "rgba(128, 128, 128, 0.18)"


def theme_switch() -> None:
    """Auto / Light / Dark, remembered between sessions (in .nicegui next to where the app runs)."""
    mode = app.storage.general.get("theme", "auto")
    if mode not in MODES:
        mode = "auto"
    dark = ui.dark_mode(_VALUES[mode])

    def change(e) -> None:
        dark.set_value(_VALUES[e.value])
        app.storage.general["theme"] = e.value

    ui.toggle(MODES, value=mode, on_change=change).props("dense no-caps size=sm") \
        .tooltip("Light or dark screen; Auto follows your system setting")


def neutral_chart(options: dict) -> dict:
    """Give an ECharts option dict text and lines that read in light and dark mode."""
    options.setdefault("textStyle", {})["color"] = TEXT
    if "legend" in options:
        options["legend"].setdefault("textStyle", {})["color"] = TEXT
    for key in ("xAxis", "yAxis"):
        axes = options.get(key)
        for axis in axes if isinstance(axes, list) else [axes] if axes else []:
            axis.setdefault("axisLine", {}).setdefault("lineStyle", {})["color"] = AXIS
            axis.setdefault("axisTick", {}).setdefault("lineStyle", {})["color"] = AXIS
            axis.setdefault("axisLabel", {})["color"] = TEXT
            axis.setdefault("nameTextStyle", {})["color"] = TEXT
            axis.setdefault("splitLine", {}).setdefault("lineStyle", {})["color"] = GRID
    for zoom in options.get("dataZoom", []):
        if zoom.get("type") == "slider":
            zoom.update({
                "backgroundColor": "rgba(0, 0, 0, 0)",
                "borderColor": GRID,
                "fillerColor": "rgba(90, 120, 220, 0.22)",
                "dataBackground": {"lineStyle": {"color": AXIS}, "areaStyle": {"color": GRID}},
                "selectedDataBackground": {"lineStyle": {"color": AXIS}, "areaStyle": {"color": GRID}},
                "handleStyle": {"color": TEXT, "borderColor": TEXT},
                "moveHandleStyle": {"color": TEXT},
                "textStyle": {"color": TEXT},
            })
    return options


# Dark versions of the app's own colors (Quasar puts body--dark on <body> in dark mode).
DARK_CSS = """
body.body--light { background: #ffffff; }  /* explicit, so a dark browser default can't show through */
body.body--dark { background: #121212; }
.body--dark .row-ok { background-color: #173a28 !important; }
.body--dark .row-review { background-color: #3e3013 !important; }
.body--dark .row-miss { background-color: #42201d !important; }
.body--dark .row-deleted { background-color: #23262d !important; color: #7d8394; }
.body--dark .row-act:hover { color: #f0786d; }
.body--dark .row-deleted .row-act:hover { color: #4cc983; }
.body--dark .ctx > div { border-bottom-color: #343a46; }
.body--dark .ctx .head { color: #9aa1b2; }
.body--dark .ctx .here { background: #3e3013; }
.body--dark .chip-fit { background: #173a28; color: #7fdca4; }
.body--dark .chip-off { background: #3e3013; color: #f2c46b; }
.body--dark .chip-unknown { background: #2a2f3a; color: #c3c8d4; }
.body--dark .chip-missing { background: #42201d; color: #f6a198; }
.body--dark .ag-row-selected { box-shadow: inset 0 0 0 2px #7d93ff !important; }
.body--dark .cover-thumb { background: #2a2f3a; }
.body--dark .text-red-700, .body--dark .text-red-800 { color: #f6877c !important; }
.body--dark .text-green-700 { color: #6fd69a !important; }
.body--dark .text-gray-500 { color: #9aa1b2 !important; }
.body--dark a { color: #8fb0ff; }
"""


# ---------- tables ----------

_FULL_TEXT = ("p => { const v = p.valueFormatted ?? p.value;"
              " return (v === null || v === undefined || v === '' || typeof v === 'object') ? null : String(v); }")


def full_text_tooltips(options: dict) -> dict:
    """AG Grid options where hovering a cell shows its full text (handy when it's cut off).

    Columns with their own tooltip (tooltipField, e.g. why a row is out of place) keep it;
    columns drawn by a cellRenderer (icons, links, covers) get none."""
    options.setdefault("defaultColDef", {}).setdefault(":tooltipValueGetter", _FULL_TEXT)
    for col in options.get("columnDefs", []):
        if ":tooltipValueGetter" in col:
            continue
        if "tooltipField" in col:
            col[":tooltipValueGetter"] = f"p => (p.data && p.data[{col['tooltipField']!r}]) || null"
        elif ":cellRenderer" in col:
            col[":tooltipValueGetter"] = "p => null"
    options.setdefault("tooltipShowDelay", 400)
    return options
