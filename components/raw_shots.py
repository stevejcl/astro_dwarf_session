"""Raw images of the running capture (user-requested Dec 2026): people
following a capture want to see the shots themselves, not only the stacked
image, to spot a problem (trails, clouds, lost tracking) while it runs.

The Dwarf writes one small JPG per shot in the "thumbnail" subfolder of the
capture's folder (listed over its anonymous FTP, as the explorer's session
files are). This page shows them as a grid - newest first, a click for the
large view - for the capture running now, like the explorer does for the
past sessions. Opened on demand (the session page's button); while it
is open it looks again every _REFRESH_S.

The images go through this app (/api/raw/<uid>/img), like the live view's:
one read from the Dwarf per thumbnail whatever the number of viewers (kept
in memory), a phone over HTTPS or Tailscale sees them too. Read only: this
module sends nothing to the Dwarf. Control app only, no spectator page
(user's choice, Dec 2026).

The folder is the live view's (live_view._capture_folder: FTP first, the
running capture is there from its start). A mosaic: the folder's own
thumbnail folder first, else its current panel's."""
from __future__ import annotations

import re
import threading
import time
from collections import OrderedDict
from urllib.parse import quote

from fastapi import HTTPException
from fastapi.responses import JSONResponse, Response
from nicegui import app, run, ui

import dwarf_python_api.lib.my_logger as log
from dwarf_python_api.lib.dwarf_session import get_manager
from dwarf_python_api.lib.dwarf_session_socket import get_client_status

from components import dwarf_media, live_view, scheduler_runner
from components.i18n import t
from components.pwa import add_pwa_head_tags
from components.theme import apply_theme

_REFRESH_S = 15          # the open page looks for new images this often
_LIST_TTL_S = 5          # one listing of the Dwarf's FTP for every viewer
_CACHE_MAX = 400         # thumbnails kept per Dwarf (a few KB each)
_CHECK_LAST = 3          # the newest files may still be written: checked before they are shown
_NAME_RE = re.compile(r"^[\w .()\-]+\.jpe?g$", re.IGNORECASE)

_lock = threading.Lock()
# {dwarf_uid: {"base": FTP/HTTP path of the thumbnail folder, "names": [...], "at": monotonic}}
_listings: dict[str, dict] = {}
# {dwarf_uid: OrderedDict[(base, name)] -> bytes}
_images: dict[str, OrderedDict] = {}


# ---------------------------------------------------------------- Dwarf side

def _natural_key(name: str) -> list:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", name)]


def _complete_jpeg(data: bytes | None) -> bool:
    return bool(data) and data[:2] == b"\xff\xd8" and data.rstrip(b"\x00")[-2:] == b"\xff\xd9"


def _is_ftp(base: str) -> bool:
    return base.startswith("ftp:")


def _thumb_base(folder: str) -> str:
    """The capture folder's thumbnail folder, same scheme as the folder
    ("ftp:/Astronomy/<session>/thumbnail" or "/DWARF3/Astronomy/<session>/thumbnail")."""
    return folder.rstrip("/") + "/thumbnail"


def _list_jpgs(ip: str, base: str) -> list[str]:
    path = base[len("ftp:"):] if _is_ftp(base) else base
    names = dwarf_media.list_session_files(ip, path)
    return sorted((n for n in names if _NAME_RE.match(n)), key=_natural_key)


def _find_thumbnails(session) -> tuple[str, list[str]] | None:
    """(thumbnail folder, its JPG names) of the running capture, None when
    there is no capture folder (yet). The names may be empty."""
    uid = session.dwarf_uid
    ip = session.config.dwarf_ip
    is_tele = scheduler_runner.resolve_active_camera_is_tele(uid, live_view._status(session))
    cam = 0 if is_tele else 1
    folder = live_view._capture_folder(session, cam)
    if not folder:
        return None
    base = _thumb_base(folder)
    names = _list_jpgs(ip, base)
    if not names and cam == 0:
        panel = live_view._mosaic_subfolder(ip, folder)
        if panel:
            panel_base = _thumb_base(panel)
            panel_names = _list_jpgs(ip, panel_base)
            if panel_names:
                return panel_base, panel_names
    return base, names


def _read_image(session, base: str, name: str) -> bytes | None:
    """One thumbnail, from this app's memory else the Dwarf (a complete JPEG
    only, a half-written one is tried again next time)."""
    uid = session.dwarf_uid
    key = (base, name)
    with _lock:
        cache = _images.setdefault(uid, OrderedDict())
        if key in cache:
            cache.move_to_end(key)
            return cache[key]
    ip = session.config.dwarf_ip
    if _is_ftp(base):
        data = dwarf_media._fetch_ftp_exact(ip, f"{base[len('ftp:'):]}/{name}")
    else:
        data = dwarf_media.fetch(ip, f"{base}/{name}")
    if not _complete_jpeg(data):
        return None
    with _lock:
        cache = _images.setdefault(uid, OrderedDict())
        cache[key] = data
        while len(cache) > _CACHE_MAX:
            cache.popitem(last=False)
    return data


def list_raw(session) -> dict:
    """{"session": capture's folder name or None, "files": [names, oldest
    first]} - what the page shows. The newest files are only listed once
    their image can be read completely."""
    uid = session.dwarf_uid
    if capture_active(session) and not capture_ready(session):
        # Settings of a new capture: the folder still found is the previous
        # one, nothing to show yet
        return {"session": None, "files": [], "base": None}
    now = time.monotonic()
    with _lock:
        known = _listings.get(uid)
        if known and now - known["at"] < _LIST_TTL_S:
            return known["result"]
    try:
        found = _find_thumbnails(session)
    except Exception as e:      # the Dwarf's FTP / HTTP: never a 500 for a page that polls
        log.debug(f"[{uid}] raw images: listing failed ({e})")
        found = None
    if found is None:
        result = {"session": None, "files": [], "base": None}
    else:
        base, names = found
        with _lock:
            cache = _images.get(uid) or {}
            uncached = [n for n in names if (base, n) not in cache]
        for name in uncached[-_CHECK_LAST:]:
            if _read_image(session, base, name) is None and name in names:
                names = [n for n in names if n != name]
        folder_name = base.rsplit("/thumbnail", 1)[0].rstrip("/").rsplit("/", 1)[-1]
        result = {"session": folder_name, "files": names, "base": base}
    with _lock:
        _listings[uid] = {"at": time.monotonic(), "result": result}
    return result


def capture_active(session) -> bool:
    """True while a capture runs (a program of this app, or the Dwarf's own
    shooting flags - a schedule, another app): the session page shows its
    raw images button only then. Reads the websocket's cached status, nothing
    is sent to the Dwarf."""
    if session is None:
        return False
    if scheduler_runner.is_running(session.dwarf_uid):
        return True
    if not session.is_connected:
        return False
    full_status = get_client_status(session).get("fullStatus", {})
    return bool(
        full_status.get("AstroCapture")
        or full_status.get("takePhotoStarted")
        or full_status.get("takeWidePhotoStarted")
    )


def capture_ready(session) -> bool:
    """True once the running capture has its first STACKED image: during the
    settings (goto, focus, calibration) the capture folder found is still the
    previous capture's (live_view._capture_folder keeps it until the stacked
    count goes back), so the button waits for the first shot (user-reported
    Dec 2026). Same counters as the live view's frame_key."""
    if not capture_active(session):
        return False
    is_tele = scheduler_runner.resolve_active_camera_is_tele(session.dwarf_uid, live_view._status(session))
    stacked = max((x or 0) for x in live_view.frame_key(session, 0 if is_tele else 1))
    return stacked > 0


# ---------------------------------------------------------------- routes

def _session_or_404(dwarf_uid: str):
    try:
        session = get_manager().get(dwarf_uid)
    except KeyError:
        session = None
    if session is None or not session.config.dwarf_ip:
        raise HTTPException(status_code=404)
    return session


def register_raw_routes() -> None:
    @app.get("/api/raw/{dwarf_uid}/list")
    def raw_list(dwarf_uid: str):
        session = _session_or_404(dwarf_uid)
        result = list_raw(session)
        return JSONResponse({"session": result["session"], "files": result["files"]},
                            headers={"Cache-Control": "no-store"})

    @app.get("/api/raw/{dwarf_uid}/img")
    def raw_img(dwarf_uid: str, name: str):
        session = _session_or_404(dwarf_uid)
        if not _NAME_RE.match(name):
            raise HTTPException(status_code=400)
        # The last listing's folder, no new listing per image (a grid asks
        # for dozens at once)
        with _lock:
            base = ((_listings.get(dwarf_uid) or {}).get("result") or {}).get("base")
        base = base or list_raw(session).get("base")
        if not base:
            raise HTTPException(status_code=404)
        data = _read_image(session, base, name)
        if data is None:
            raise HTTPException(status_code=404)
        # A shot's thumbnail never changes: the browser keeps it
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


# ---------------------------------------------------------------- page

def _img_url(dwarf_uid: str, name: str) -> str:
    return f"/api/raw/{dwarf_uid}/img?name={quote(name)}"


def _caption(name: str) -> str:
    return name.rsplit(".", 1)[0]


def build_raw_page(dwarf_uid: str, back_url: str) -> None:
    add_pwa_head_tags()
    apply_theme()
    ui.page_title(f"Astro Dwarf Session - {dwarf_uid} - {t('raw_title')}")
    try:
        session = get_manager().get(dwarf_uid)
    except KeyError:
        session = None

    with ui.column().classes("w-full max-w-md md:max-w-lg lg:max-w-xl xl:max-w-2xl 2xl:max-w-[900px] mx-auto gap-3 p-4"):
        with ui.row().classes("items-center justify-between w-full no-wrap"):
            ui.button(icon="arrow_back", on_click=lambda: ui.navigate.to(back_url)).props("flat round")
            ui.label(t("raw_title")).classes("text-xl")
            refresh_button = ui.button(icon="refresh").props("flat round").tooltip(t("raw_refresh"))

        if session is None or not session.config.dwarf_ip:
            ui.label(t("raw_no_ip")).classes("text-grey-6")
            return

        info_label = ui.label("").classes("text-sm text-grey-6 break-all")
        grid = ui.grid().classes("grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3 w-full")
        spinner = ui.spinner(size="lg").classes("mx-auto")
        empty_label = ui.label(t("raw_empty")).classes("text-grey-6 mx-auto")
        empty_label.set_visibility(False)

        names: list[str] = []          # oldest first, as listed
        tiles: dict[str, ui.element] = {}
        shown = {"session": None, "index": -1}

        with ui.dialog() as dialog, ui.card().classes("p-0 w-[80vw] max-w-none"):
            big = ui.image("").classes("w-full").props("fit=contain")
            with ui.row().classes("w-full items-center justify-between p-3 no-wrap"):
                ui.button(icon="chevron_left", on_click=lambda: _step(-1)).props("flat round dense")
                big_label = ui.label("").classes("text-sm text-grey-6 truncate")
                with ui.row().classes("items-center gap-1 no-wrap"):
                    ui.button(icon="chevron_right", on_click=lambda: _step(1)).props("flat round dense")
                    ui.button(icon="close", on_click=dialog.close).props("flat round dense")

        def _open(name: str) -> None:
            if name not in names:
                return
            shown["index"] = names.index(name)
            big.set_source(_img_url(dwarf_uid, name))
            big_label.set_text(f"{_caption(name)}  ({shown['index'] + 1}/{len(names)})")
            dialog.open()

        def _step(delta: int) -> None:
            # Newest first on screen: "previous" goes toward the newest
            index = shown["index"] - delta
            if 0 <= index < len(names):
                _open(names[index])

        def _make_tile(name: str) -> None:
            with grid:
                with ui.column().classes("gap-1 cursor-pointer rounded").on("click", lambda n=name: _open(n)) as tile:
                    ui.image(_img_url(dwarf_uid, name)).classes("w-full aspect-video rounded bg-neutral-900") \
                        .props("fit=contain")
                    ui.label(_caption(name)).classes("text-xs text-center text-grey-6 truncate w-full")
            tile.move(target_index=0)   # added oldest to newest: the newest ends up first
            tiles[name] = tile

        async def refresh() -> None:
            try:
                result = await run.io_bound(list_raw, session)
            except Exception as e:
                log.debug(f"[{dwarf_uid}] raw images page: {e}")
                return
            spinner.set_visibility(False)
            if result["session"] != shown["session"]:     # another capture: from scratch
                grid.clear()
                tiles.clear()
                shown["session"] = result["session"]
            names[:] = result["files"]
            for name in names:
                if name not in tiles:
                    _make_tile(name)
            for name in [n for n in tiles if n not in names]:
                grid.remove(tiles.pop(name))
            info_label.set_text(
                f"{result['session']} · {t('raw_count', count=len(names))}" if result["session"] else ""
            )
            empty_label.set_visibility(not names)

        refresh_button.on_click(refresh)
        ui.timer(0.3, refresh, once=True)
        ui.timer(_REFRESH_S, refresh)


def build_raw_pages() -> None:
    @ui.page("/session/{dwarf_uid}/raw", title="Astro Dwarf Session — Raw")
    def raw_page(dwarf_uid: str) -> None:
        build_raw_page(dwarf_uid, f"/session/{dwarf_uid}")
