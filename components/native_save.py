"""Saving a file from the app's own window (pywebview), where a browser
download does nothing - shared by the session explorer and the Sites page."""
from __future__ import annotations

import inspect
from pathlib import Path

from nicegui import app

import dwarf_python_api.lib.my_logger as log


async def in_app_window(client) -> bool:
    """The click comes from this app's own window on the PC (pywebview),
    not from a browser - a phone included (user-reported Nov 2026: with the
    app in its window on the PC, a download asked from a phone opened the
    Save dialog on the PC and saved the image there, nothing on the phone)."""
    if getattr(app.native, "main_window", None) is None:
        return False
    try:
        return bool(await client.run_javascript("!!window.pywebview", timeout=2.0))
    except Exception:
        return False


async def save_path(name: str) -> Path | None:
    """Where to save in the native window (pywebview): the user's own
    Save dialog, else the Downloads folder (user-reported Oct 2026: the
    browser download does nothing there, unlike in a real browser).
    NiceGUI's window proxy is async: its create_file_dialog() is awaited
    (user-reported Oct 2026: called in a thread, it returned a coroutine
    and the save failed)."""
    window = getattr(app.native, "main_window", None)
    if window is not None:
        try:
            import webview  # only present with the native window
            chosen = window.create_file_dialog(webview.FileDialog.SAVE, save_filename=name)
            if inspect.isawaitable(chosen):
                chosen = await chosen
        except Exception as e:  # any pywebview/platform failure: the fallback below
            log.debug(f"Native save dialog unavailable ({e})")
        else:
            if not chosen:
                return None  # cancelled
            return Path(chosen[0] if isinstance(chosen, (list, tuple)) else chosen)
    return Path.home() / "Downloads" / name
