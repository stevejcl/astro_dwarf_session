"""UI themes: a theme is a CSS file in assets/themes/ (colours and decoration),
on top of assets/themes/base.css (the structure every theme shares) and
palette.css (the default colours of the shared blocks, as variables: a theme
changes one by setting the same variable).

  - the first line of a theme file names it:  /* theme-name: Observatory */
  - a theme can build on another: /* extends: observatory */ (second line or
    anywhere in the first 300 characters) loads that theme first, the file
    then only holds what it changes
  - a file dropped in assets/themes/ (next to the exe too) is a new theme,
    offered by the theme button of the dashboard - no code change
  - the choice is kept per browser, like the light / dark mode
    (app.storage.user["ui_theme"]); light / dark stays independent of it

section_panel() is how a page marks a block of its own: the structure (order
and grouping) is the same in every theme, the theme decides whether the title
is shown (observatory) or not (minimal).
"""
from __future__ import annotations

import re
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from fastapi import HTTPException
from fastapi.responses import FileResponse
from nicegui import app, ui

from components.i18n import t

DEFAULT_THEME = "minimal"
_SHARED = ("palette", "base")    # loaded before every theme, never offered as one
_NAME = re.compile(r"/\*\s*theme-name:\s*(.+?)\s*\*/")
_EXTENDS = re.compile(r"/\*\s*extends:\s*([\w-]+)\s*\*/")


def _theme_dirs() -> list[Path]:
    """assets/themes folders, in priority order: next to the exe (a theme
    added or edited there wins), then the bundle, then the source tree."""
    dirs: list[Path] = []
    if getattr(sys, "frozen", False):
        dirs.append(Path(sys.executable).parent / "assets" / "themes")
        if hasattr(sys, "_MEIPASS"):
            dirs.append(Path(sys._MEIPASS) / "assets" / "themes")
    dirs.append(Path(__file__).resolve().parent.parent / "assets" / "themes")
    return dirs


def _read(theme_id: str) -> str | None:
    for d in _theme_dirs():
        path = d / f"{theme_id}.css"
        if path.is_file():
            try:
                return path.read_text(encoding="utf-8")
            except OSError:
                return None
    return None


def _chain(theme_id: str) -> list[str]:
    """The theme and the ones it extends, the farthest parent first."""
    chain: list[str] = []
    while theme_id and theme_id not in chain and len(chain) < 5:
        chain.append(theme_id)
        css = _read(theme_id) or ""
        match = _EXTENDS.search(css[:300])
        theme_id = match.group(1) if match else ""
    return chain[::-1]


def available_themes() -> dict[str, str]:
    """{id: display name} of the themes found, the default one first."""
    found: dict[str, str] = {}
    for d in reversed(_theme_dirs()):          # a closer folder overrides a farther one
        if not d.is_dir():
            continue
        for path in sorted(d.glob("*.css")):
            if path.stem in _SHARED:
                continue
            try:
                head = path.read_text(encoding="utf-8")[:300]
            except OSError:
                continue
            match = _NAME.search(head)
            found[path.stem] = match.group(1) if match else path.stem.replace("_", " ").title()
    if DEFAULT_THEME not in found:
        found[DEFAULT_THEME] = "Minimal"
    return dict(sorted(found.items(), key=lambda kv: (kv[0] != DEFAULT_THEME, kv[1].lower())))


def current_theme() -> str:
    try:
        chosen = app.storage.user.get("ui_theme", DEFAULT_THEME)
    except Exception:
        return DEFAULT_THEME
    return chosen if chosen in available_themes() else DEFAULT_THEME


_PICTURES = (".webp", ".png", ".jpg", ".jpeg", ".svg")


def _find_picture(name: str) -> Path | None:
    """A picture of a theme (assets/themes/<name>), closest folder first."""
    if "/" in name or "\\" in name or Path(name).suffix.lower() not in _PICTURES:
        return None
    for d in _theme_dirs():
        path = d / name
        if path.is_file():
            return path
    return None


@app.get("/theme-files/{name}", include_in_schema=False)
def _theme_file(name: str) -> FileResponse:
    """The pictures a theme brings along (its banner)."""
    path = _find_picture(name)
    if path is None:
        raise HTTPException(status_code=404)
    return FileResponse(path, headers={"Cache-Control": "public, max-age=3600"})


def apply_theme_css() -> None:
    """Call once per page (components/theme.py's apply_theme() does): the
    structure, then the chosen theme."""
    theme = current_theme()
    for shared in _SHARED:
        css = _read(shared)
        if css:
            ui.add_css(css)
    chain = _chain(theme)
    for theme_id in chain:
        css = _read(theme_id)
        if css:
            ui.add_css(css)
    # the banner picture of the theme (or of the theme it extends): assets/themes/<id>_banner.(webp|png|jpg|svg)
    for theme_id in reversed(chain):
        found = next((f"{theme_id}_banner{ext}" for ext in _PICTURES if _find_picture(f"{theme_id}_banner{ext}")), None)
        if found:
            ui.add_css(f":root {{ --ads-banner-image: url(/theme-files/{found}); }}")
            break
    ui.query("body").classes(f"ads-theme-{theme}")


def theme_banner() -> None:
    """The brand banner at the top of a page. Always built; a theme shows it
    (observatory) or not (minimal, as base.css hides it by default)."""
    with ui.element("div").classes("ads-banner w-full"):
        ui.html('Dwarf<span>ium</span> Lite').classes("ads-banner-brand")


def page_kicker() -> None:
    """The small line above a page title (shown by the observatory theme)."""
    ui.label("Astro Dwarf Session").classes("ads-kicker")


@contextmanager
def section_panel(
    title_key: str | None = None, *, kicker_key: str | None = None, icon: str | None = None, classes: str = ""
) -> Iterator[ui.column]:
    """A titled block of a page; what is built inside goes in its body.

        with section_panel("section_live_title", kicker_key="section_live_kicker", icon="videocam"):
            ...

    title_key / kicker_key are locale keys. The heading is always built, a
    theme hides it or shows it. Yields the panel (to show / hide it as a
    whole, e.g. while a program runs)."""
    panel = ui.column().classes(f"ads-panel w-full gap-0 {classes}".strip())
    with panel:
        if title_key or kicker_key:
            with ui.row().classes("ads-panel-head items-center no-wrap gap-3 w-full"):
                if icon:
                    ui.icon(icon).classes("ads-panel-icon")
                with ui.column().classes("ads-panel-titles gap-0"):
                    if kicker_key:
                        ui.label(t(kicker_key)).classes("ads-panel-kicker")
                    if title_key:
                        ui.label(t(title_key)).classes("ads-panel-title")
        with ui.column().classes("ads-panel-body w-full gap-3"):
            yield panel


def theme_picker_button() -> None:
    """An icon button listing the themes; a choice is kept and the page
    reloaded (same as the light / dark button next to it)."""
    themes = available_themes()
    if len(themes) < 2:
        return
    chosen = current_theme()

    def _pick(theme_id: str) -> None:
        app.storage.user["ui_theme"] = theme_id
        ui.navigate.reload()

    with ui.button(icon="palette").props("flat round dense").tooltip(t("theme_picker")):
        with ui.menu():
            for theme_id, name in themes.items():
                with ui.menu_item(on_click=lambda _, i=theme_id: _pick(i)):
                    with ui.row().classes("items-center no-wrap gap-2"):
                        if theme_id == chosen:
                            ui.icon("check").classes("text-sm")
                        else:
                            ui.element("span").style("width: 1.2em")
                        ui.label(name)
