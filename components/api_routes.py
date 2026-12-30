"""
components/api_routes.py

Adds REST + page routes to the FastAPI server that NiceGUI is already
running (`from nicegui import app` — `app` IS the FastAPI instance; see
`astro_dwarf_ui.py`, which already uses it for `app.add_static_files`).

No second server, no second port, and no re-reading of `devices.json` on
every request: read the state IN MEMORY from `get_manager()`, the same state
that the UI itself displays.

```
GET  /api/dwarfs
    -> {"devices": [{"name", "dwarfUid", "model", "ip", "connected", "busy", "hasPending",
        "exposures"}, ...]}
    "exposures": the tele exposures that model accepts, by name.
    Name comes from `device_registry` (`devices.json`), while "ip" comes
    from that device's own config.ini (dwarf_ip) and "connected" from
    the actual DwarfSession in memory. Also includes a synthetic
    "auto:<model>" entry per model with 2+ known devices (see
    _devices_snapshot()'s own docstring) - these have no single "ip",
    since they don't resolve to one real device until send time.

GET  /api/spots?dwarfUid=...
    -> {"latitude", "longitude", "site", "spots": [{"site", "name",
        "horizon": [360 altitudes]}]} - where that Dwarf is set up (its
    settings, or another Dwarf's like target_planner.site_location())
    and the spots of the Sites around it (spot_registry.spots_near).

GET  /api/assigned
    -> {"devices": [{"dwarfUid", "name", "tasks": [{"name", "ra", "dec",
        "start", "end" (epoch ms), "source": "device"|"pending"}]}]}
    What each Dwarf already has to do (components/schedule_slots.py):
    its native schedule (read live when connected and idle, else the
    last read) and the schedule waiting to be synced.

POST /api/schedule
    body: {"dwarfUid": "...", "schedule": {...}}
    - Refused (409, "overlap") when a task overlaps a task already on
      the device.
    - If the device is connected: send it immediately via
      `perform_sync_shooting_schedule()` (run on a separate thread; see
      `components/connection_health.py::connect_and_enter_astro_mode`
      for the same `run.io_bound` pattern).
    - Otherwise: store it via `pending_schedules.set_pending()`; it will
      be offered for synchronization the next time THAT device connects
      (see the hook in `pages/session.py::_handle_connect`).
    - A task may carry a "catalogMeta" block (id, type, mag, size, con,
      commonName, messier - see js/dwarf-scheduler.js): the object is
      added to catalog_add_on.json (components/catalog_add_on.py) if
      not already known, and the block is removed before storing/sending.

    - A schedule queued while another one waits is added to it when
      their tasks do not overlap ("merged": true), else replaces it.

    -> {"ok": true, "mode": "sent"|"pending", ...}

POST /api/program
    body: {"dwarfUid": "...", "target": {"name", "ra", "dec"}, "camera":
           "wide"|"tele", "exposure", "gain", "count", "binning"?,
           "ircut"?, "date"?, "time"?, "endTime"?, "autofocus"?,
           "startNow"?}
    For the MILKY WAY MOSAIC use case (user-requested Sep 2026): the
    Wide camera - the whole point of using astro_dwarf_session over the
    official app for this - has NO equivalent in the on-device native
    schedule at all (ShootingTaskMsg's business fields, confirmed in
    dwarf_python_api's _build_shooting_task_msg(), carry no camera
    selector - it's implicitly Tele-only). So a Wide-camera plan can't
    go through /api/schedule above; this builds and saves an
    astro_dwarf_session PROGRAM instead (goto_manual + setup_camera/
    setup_wide_camera, matching components/program_editor.py's own
    _blank_program() shape), which DOES support Wide.

    Always writes the program as a ToDo file (components/session_dirs.py),
    same as saving from the editor - so components/scheduler_loop.py's
    existing background loop picks it up and runs it automatically at
    its own date/time, PROVIDED the device has been armed for that
    (pages/programs.py's toggle - this endpoint never arms a device on
    its own, matching that toggle's own "off by default" safety
    reasoning) AND, for a Milky Way mosaic, already in EQ mode - both
    are manual, physical/UI steps this API can't do for the caller.
    date/time default to now/now+5min if omitted.

    startNow=true additionally tries to start it RIGHT AWAY instead of
    only relying on the schedule - only if the device is connected and
    not already running something; otherwise it's silently left as a
    saved, scheduled file (not an error - the ToDo file is exactly as
    useful either way).

    -> {"ok": true, "mode": "started"|"scheduled"|"saved_not_connected"|
        "saved_busy", "filepath": "..."}

POST /api/pair-dwarf
    body: {"name", "site", "dwarfUid", "dwarfId", "ip", "blePsd"}
    A new Dwarf paired from the phone (/wake-dwarf page, see
    components/phone_pairing.py). Only from this app's own page.
    -> {"ok": true, "name"} or {"error": code, "name"}

POST /api/reconnect-dwarf
    body: {"dwarfUid", "ip"}
    A known Dwarf put back on the home Wi-Fi by the same page: its IP is
    updated and the app reconnects to it (components/phone_reconnect.py).
    Only from this app's own page. -> {"state"}, then followed with
GET  /api/reconnect-dwarf?dwarfUid=...
    -> {"state": "running"|"connected"|<why not>}
```

CORS: the catalogue page has a different origin (a local file or another
port), so `CORSMiddleware` is added here to allow `fetch()` requests from
that page. It is intentionally open (`allow_origins=["*"]`) because this is
a local, LAN-only use case, like the rest of this application — tighten it
if needed.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import timedelta
from pathlib import Path

from fastapi import Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from nicegui import app, run

from dwarf_python_api.lib.dwarf_config import DwarfConfig
from dwarf_python_api.lib.dwarf_session import get_manager
from dwarf_python_api.lib.dwarf_utils import perform_sync_shooting_schedule
from dwarf_python_api.lib.dwarf_utils import perform_get_last_sync_error
from dwarf_python_api.lib.dwarf_utils import perform_get_all_shooting_schedule_full
from dwarf_python_api.get_config_data import config_to_dwarf_id_str

from device_registry import list_device_entries
from site_registry import list_site_entries
from spot_registry import list_spot_entries, spots_near
from components import connection_health, scheduler_runner, scheduler_loop, native_schedule, catalog_add_on
from components import https_server, phone_pairing, phone_reconnect
from components import scope_archive, task_check, task_check_cache, schedule_slots
from components.i18n import get_language
from components.json_files import write_json_atomic
from components.device_card import _DEVICE_TYPE_ICONS
from components.program_editor import _blank_program, _filename_for
from components.session_dirs import ensure_dirs
from components.site_time import site_from_timestamp, site_now
from components.native_schedule import parse_native_schedule_info
import pending_schedules
import dwarf_python_api.lib.my_logger as log


def _bundled_path(relative: str) -> Path:
    """Resolves a data file bundled alongside the app - catalog.html,
    specifically (user-reported Sep 2026: copying it next to the built
    .exe did NOT work). In a normal source checkout, __file__ sits under
    the project root as usual. In a PyInstaller --onefile build, though,
    __file__ for a bundled module resolves inside the temporary
    extraction directory (sys._MEIPASS), NOT the folder the .exe
    actually lives in - so "next to the .exe" was never where this
    lookup was checking. Matches astro_dwarf_ui.py's own frozen-check
    for images_dir, and requires catalog.html to be bundled via
    buildAstroDwarfUI.py's --add-data (not just copied into dist/)."""
    if getattr(sys, "frozen", False):
        base_dir = Path(sys._MEIPASS)
    else:
        base_dir = Path(__file__).resolve().parent.parent
    return base_dir / relative


def _external_path(relative: str) -> Path:
    """Resolves a data file meant to be REPLACEABLE without rebuilding
    the .exe: today only catalog.html, third-party content from an
    external project that can be updated independently of this app
    (user-requested Sep 2026). Unlike _bundled_path() above, this reads
    from assets/ next to the ACTUAL RUNNING .exe (sys.executable's own
    folder) in a packaged build - not sys._MEIPASS, which is a fresh
    temp extraction dir every launch and can never be edited
    persistently. Copied there as a LOOSE file by buildAstroDwarfUI.py
    (dist/assets/), not baked in via --add-data, so replacing the file
    takes effect on the next launch with no rebuild at all. Pass only
    the file name (e.g. "catalog.html"): "assets/" is added here."""
    if getattr(sys, "frozen", False):
        base_dir = Path(sys.executable).resolve().parent
    else:
        base_dir = Path(__file__).resolve().parent.parent
    return base_dir / "assets" / relative


def _model_display_name(cfg: DwarfConfig) -> str:
    """Full model name ('Dwarf II' / 'Dwarf 3' / 'Dwarf Mini') for a
    device's config - reuses components/device_card.py's own icon table
    (already keyed by the SAME config_to_dwarf_id_str() runtime id) so
    this doesn't duplicate that mapping a third time. Used to group
    devices by model for the AUTO virtual entries below - see
    _devices_snapshot()'s own docstring."""
    dwarf_type = config_to_dwarf_id_str(cfg.dwarf_model_id) or "2"
    return _DEVICE_TYPE_ICONS.get(dwarf_type, _DEVICE_TYPE_ICONS["2"])[1]


def _exposure_names(cfg: DwarfConfig) -> list[str]:
    """Tele exposures this model accepts, by name ("60", "1/30"...) - the
    same tables perform_sync_shooting_schedule resolves a task's
    shutterName in, strictly (an unknown one fails the whole sync). The
    catalog page gives a Dwarf no target it could not shoot."""
    from dwarf_python_api.lib import data_utils

    dwarf_type = config_to_dwarf_id_str(cfg.dwarf_model_id) or "2"
    table = {"3": data_utils.allowed_exposuresD3, "5": data_utils.allowed_exposuresMini}.get(
        dwarf_type, data_utils.allowed_exposures)
    return [str(option["name"]) for option in table.values]


def _devices_snapshot() -> list[dict]:
    """Real devices (from devices.json), each tagged with its `model` -
    plus one SYNTHETIC \"auto:<model>\" entry per model that has 2+ real
    devices known (user-requested Sep 2026: \"si on en avait deux même
    type, on pourrait se répartir la charge\"). catalog.html is fully
    generic about what a dwarfUid IS - it just lists whatever this
    returns and POSTs back whichever `dwarfUid` was picked (verified by
    reading its own fetch('/api/dwarfs') / fetch('/api/schedule') code)
    - so a virtual entry works there with ZERO changes to that
    third-party file: catalog.html shows \"Any Dwarf 3 (auto)\" as just
    another option, the user picks it like any other device, and
    api_schedule() below (_resolve_auto_dwarf_uid()) is what actually
    turns \"auto:Dwarf 3\" into a REAL dwarfUid at send time - resolved
    THEN, not when this snapshot was fetched, so it reflects whichever
    device is actually free at the moment of sending, not whenever the
    catalog page happened to load."""
    manager = get_manager()
    sessions_by_uid = {s.dwarf_uid: s for s in manager.all()}
    out = []
    for entry in list_device_entries():
        try:
            cfg = DwarfConfig.from_files(entry.config_py, entry.config_ini)
        except FileNotFoundError:
            continue
        session = sessions_by_uid.get(cfg.dwarf_uid)
        out.append({
            "name": entry.name,
            "dwarfUid": cfg.dwarf_uid,
            "model": _model_display_name(cfg),
            "ip": cfg.dwarf_ip,
            "connected": bool(session and session.is_connected),
            "busy": bool(session and connection_health.is_busy(cfg.dwarf_uid)),
            "hasPending": pending_schedules.get_pending(cfg.dwarf_uid) is not None,
            "exposures": _exposure_names(cfg),
        })

    models_count: dict[str, int] = {}
    for d in out:
        models_count[d["model"]] = models_count.get(d["model"], 0) + 1
    for model, count in models_count.items():
        if count < 2:
            continue
        same_model = [d for d in out if d["model"] == model]
        out.append({
            "name": f"Any {model} (auto)",
            "dwarfUid": f"auto:{model}",
            "model": model,
            "connected": any(d["connected"] for d in same_model),
            "busy": False,  # a virtual entry is never itself "busy" - see resolution logic
            "hasPending": False,
            "virtual": True,
        })
    return out


def _resolve_auto_dwarf_uid(dwarf_uid: str) -> tuple[str | None, str | None]:
    """Turns a virtual 'auto:<model>' dwarfUid (see _devices_snapshot()'s
    synthetic entries) into a REAL device's dwarfUid, picking the best
    candidate of that model RIGHT NOW - not whichever was least busy
    when the catalog page loaded its dropdown, which could easily be
    stale by the time \"Send\" is actually clicked.

    Preference order: connected AND idle > connected but busy (queued
    as busy_pending, same as picking that device manually) > known but
    offline (queued as pending, offered on its next connect) - i.e. the
    exact same three outcomes api_schedule() already has for a manually-
    picked device, just with the device itself chosen automatically.
    Returns (resolved_uid, error_message) - error_message is set only
    when no device of that model is known at all."""
    if not dwarf_uid.startswith("auto:"):
        return dwarf_uid, None
    model = dwarf_uid[len("auto:"):]
    candidates = [d for d in _devices_snapshot() if d.get("model") == model and not d.get("virtual")]
    if not candidates:
        return None, f"No known device of model {model!r}"
    candidates.sort(key=lambda d: (not d["connected"], d["busy"], d["hasPending"]))
    return candidates[0]["dwarfUid"], None


def register_api_routes() -> None:
    """Appelez ceci une fois depuis astro_dwarf_ui.py::main(), après
    bootstrap_devices() (comme les autres build_*_page() calls)."""

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

    # Montage des fichiers statiques (JS, CSS...) du projet
    root_dir = _bundled_path("")
    js_dir = root_dir / "js"
    if js_dir.exists():
        app.mount("/js", StaticFiles(directory=str(js_dir)), name="js")
    @app.get("/catalog")
    def catalog_page():
        """Serves the DSO catalog page over THIS server's own http://,
        instead of file:// / content:// on the phone. User-reported (Sep
        2026): the catalog's own location step hung silently on mobile -
        the Geolocation API requires a SECURE CONTEXT (https, or
        localhost) and file:///content:// don't qualify, so the browser
        just never resolves the permission prompt. Visiting this route
        from the phone (http://<this PC's LAN IP>:<port>/catalog) makes
        the catalog and the /api/* routes same-origin too, which also
        sidesteps the earlier 127.0.0.1-means-the-phone-itself confusion
        in the "Program to Dwarf" panel's bridge URL field.

        Looks for catalog.html next to astro_dwarf_ui.py in a source
        checkout, or bundled into the .exe in a packaged build (see
        _external_path() above) - drop the downloaded catalog file at
        the project root under that exact name for this route to find
        it in dev mode; a packaged build needs it present at build time
        instead (buildAstroDwarfUI.py bundles it via --add-data).
        """
        catalog_path = _external_path("catalog.html")
        if not catalog_path.exists():
            return JSONResponse(
                {"error": f"catalog.html not found at {catalog_path} - place the DSO catalog HTML file there."},
                status_code=404,
            )
        return FileResponse(catalog_path, media_type="text/html")

    # The Milky Way mosaic planner and the combined programs page are pages of
    # the app itself (shell, i18n through t(), the language of a link in
    # ?lang=), not two standalone HTML copies per language any more.
    from components.mosaic_planner import register_mosaic_planner
    from components.program_schedule import register_program_schedule

    register_mosaic_planner()
    register_program_schedule()

    @app.get("/mosaic-planner-{lang}", include_in_schema=False)
    def mosaic_planner_legacy(lang: str):
        """The former /mosaic-planner-fr and -en links keep working (README,
        bookmarks): redirected to the page, in the language of the link."""
        from urllib.parse import urlencode
        from fastapi.responses import RedirectResponse
        return RedirectResponse("/mosaic-planner?" + urlencode({"lang": lang}), status_code=302)

    @app.get("/api/dwarfs")
    def api_dwarfs():
        return JSONResponse({"devices": _devices_snapshot()})

    @app.get("/api/app-info")
    def api_app_info():
        """Which app answers on this port, and its version (Dwarfium-Hub:
        tells this app from another program on the port, and learns the
        version of an installation it didn't make)."""
        from components.app_version import get_app_version
        return {"app": "astro_dwarf_session", "name": "Dwarfium Lite", "version": get_app_version()}

    @app.get("/api/identify")
    async def api_identify(ip: str = ""):
        """Flashes the ring light of the Dwarf at `ip` (components/identify.py):
        Scope Archive's Dwarf page and Dwarfium-Hub's Dwarfs tab ask for it.
        {"result": ok | busy | no_answer | occupied | failed}."""
        from components.identify import identify
        return {"result": await identify(ip)}

    @app.post("/api/open-page")
    async def api_open_page(request: Request):
        """Shows a page of this app where it is open on this PC - its own
        window, or a local browser tab: Dwarfium-Hub opens the manual
        configuration / pairing there instead of a new browser tab - the
        window brought to the front (components/window_front.py, Windows).
        Plain NiceGUI navigation of the pages connected from this computer:
        never the native window's own methods, whose answers can hang (a
        get_current_url() left Dwarfium Lite blocked, Oct 2026). This PC
        only. {"shown": false} when no page of this app is open here: the
        caller opens a browser instead."""
        from nicegui import Client, ui
        local = ("127.0.0.1", "::1", "localhost")
        if not request.client or request.client.host not in local:
            return JSONResponse({"error": "this computer only"}, status_code=403)
        try:
            path = str((await request.json()).get("path") or "")
        except (ValueError, AttributeError):
            path = ""
        if not path.startswith("/") or path.startswith("//"):
            return JSONResponse({"error": "path must start with /"}, status_code=400)
        shown = False
        for client in list(Client.instances.values()):
            try:
                if client.has_socket_connection and client.ip in local:
                    with client:
                        ui.navigate.to(path)
                    shown = True
            except Exception as e:      # a page closing meanwhile
                print(f"[open-page] {e}")
        if shown and app.native.main_window is not None:
            # This app's window to the front, through Win32 in a thread
            # (components/window_front.py) - not pywebview's own calls
            from components.window_front import bring_to_front
            try:
                await run.io_bound(bring_to_front)
            except Exception as e:
                print(f"[open-page] front: {e}")
        return {"shown": shown}

    @app.get("/Program-{lang}", include_in_schema=False)
    @app.get("/Program-{lang}/{dwarf_uid}", include_in_schema=False)
    def program_page_legacy(lang: str, dwarf_uid: str | None = None):
        """The former /Program-fr/<dwarf_uid> links (plan_target.html, Dwarfium
        Scope Archive, bookmarks) keep working: redirected to the page, with
        the language and the Dwarf of the link."""
        from urllib.parse import urlencode
        from fastapi.responses import RedirectResponse
        query = {"lang": lang}
        if dwarf_uid:
            query["dwarf_uid"] = dwarf_uid
        return RedirectResponse("/program-schedule?" + urlencode(query), status_code=302)

    @app.get("/plan-target")
    def plan_target_page():
        """One target to plan on a Dwarf - a program of this app or a
        native schedule (plan_target.html), opened by Dwarfium Scope
        Archive's "Recommended tonight" page with the target and its
        window tonight in the query (user-requested Oct 2026). One file,
        its texts in English and French: the app's language is set here."""
        page_path = _bundled_path("plan_target.html")
        if not page_path.exists():
            return JSONResponse({"error": f"plan_target.html not found at {page_path}"}, status_code=404)
        lang = "fr" if get_language() == "fr" else "en"
        html = page_path.read_text(encoding="utf-8").replace(
            "<head>", f"<head>\n<script>window.PT_LANG = {json.dumps(lang)};</script>", 1
        )
        return HTMLResponse(html)

    @app.get("/wake-dwarf")
    def wake_dwarf_page(request: Request):
        """Wakes up a Dwarf over Bluetooth from the PHONE's browser
        (wake_dwarf.html): hotspot mode, then optionally back to the home
        Wi-Fi - user-requested Oct 2026, a Dwarf mini no longer answering
        on the home Wi-Fi woke up once switched to its hotspot, and the PC
        is too far from the garden for its own Bluetooth (Settings' Force
        Bluetooth). One file, its texts in English and French: the app's
        language and the known Dwarfs (their Bluetooth password and home
        Wi-Fi from config.ini, as Settings shows them) are set here.
        ?uid= preselects a Dwarf, client-side. #add: its card that pairs a
        new Dwarf (components/phone_pairing.py), with the Sites' Wi-Fi.

        The page holds Wi-Fi passwords: not given to a script of another
        web site (Origin is sent by fetch(), not when the page is opened)."""
        origin = request.headers.get("origin")
        if origin and not phone_pairing.same_origin(origin, request.headers.get("host")):
            return JSONResponse({"error": "origin"}, status_code=403)
        page_path = _bundled_path("wake_dwarf.html")
        if not page_path.exists():
            return JSONResponse({"error": f"wake_dwarf.html not found at {page_path}"}, status_code=404)
        devices = []
        for entry in list_device_entries():
            try:
                cfg = DwarfConfig.from_files(entry.config_py, entry.config_ini)
            except FileNotFoundError:
                continue
            devices.append({
                "name": entry.name,
                "dwarfUid": cfg.dwarf_uid,
                "ip": cfg.dwarf_ip,
                "blePsd": cfg.ble_psd,
                "ssid": cfg.ble_sta_ssid,
                "pwd": cfg.ble_sta_pwd,
            })
        lang = "fr" if get_language() == "fr" else "en"
        sites = [{"name": s.name, "ssid": s.wifi_ssid, "pwd": s.wifi_password} for s in list_site_entries()]
        # The same page in HTTPS, at the address the phone already uses
        https_url = ""
        if https_server.is_running() and request.url.hostname:
            https_url = f"https://{request.url.hostname}:{https_server.HTTPS_PORT}/wake-dwarf"

        def js(value) -> str:
            # "<" escaped: a Wi-Fi name can't close the <script> early
            return json.dumps(value).replace("<", "\\u003c")

        html = page_path.read_text(encoding="utf-8").replace(
            "<head>",
            f"<head>\n<script>window.WD_LANG = {js(lang)}; window.WD_DEVICES = {js(devices)}; "
            f"window.WD_SITES = {js(sites)}; window.WD_HTTPS_URL = {js(https_url)};</script>",
            1,
        )
        return HTMLResponse(html)

    @app.post("/api/pair-dwarf")
    async def api_pair_dwarf(request: Request):
        """A new Dwarf paired from the phone - see phone_pairing.py."""
        if not phone_pairing.same_origin(request.headers.get("origin"), request.headers.get("host")):
            return JSONResponse({"error": "origin"}, status_code=403)
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return JSONResponse({"error": "data"}, status_code=400)
        try:
            name = await run.io_bound(phone_pairing.register_from_phone, body)
        except phone_pairing.PairingRefused as e:
            return JSONResponse({"error": e.code, "name": e.name}, status_code=409)
        except Exception as e:
            log.error(f"[pair-dwarf] {type(e).__name__}: {e}")
            return JSONResponse({"error": "save"}, status_code=500)
        log.notice(f"[pair-dwarf] {name} added from the phone.")
        return JSONResponse({"ok": True, "name": name})

    @app.post("/api/reconnect-dwarf")
    async def api_reconnect_dwarf(request: Request):
        """See phone_reconnect.py."""
        if not phone_pairing.same_origin(request.headers.get("origin"), request.headers.get("host")):
            return JSONResponse({"error": "origin"}, status_code=403)
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict) or not isinstance(body.get("dwarfUid"), str):
            return JSONResponse({"error": "data"}, status_code=400)
        return JSONResponse({"state": phone_reconnect.start(body["dwarfUid"], body.get("ip"))})

    @app.get("/api/reconnect-dwarf")
    async def api_reconnect_dwarf_state(dwarfUid: str):
        return JSONResponse({"state": phone_reconnect.state(dwarfUid)})

    def _fill_native_from_cache(device_entry: dict, dwarf_uid: str, error_code: str) -> None:
        """Falls back to the last successfully-read native schedule
        (native_schedule.py's persistent cache) when we can't read it
        live right now - device offline, busy, or the read itself
        failed. Marks it as stale so the page can say so rather than
        silently showing possibly-outdated data as if fresh."""
        cached = native_schedule.get_cached(dwarf_uid)
        if cached is not None:
            device_entry["nativeSchedule"] = cached
            device_entry["nativeScheduleStale"] = True
            device_entry["nativeScheduleFetchedAt"] = native_schedule.get_cached_fetched_at(dwarf_uid)
        else:
            device_entry["nativeScheduleError"] = error_code

    @app.get("/api/programs")
    async def api_programs():
        """Combined view for program_page() above: for each known
        device, its LOCAL astro_dwarf_session programs (scheduler_loop.
        list_upcoming_programs(), read from ToDo/ on disk) plus the
        DEVICE's own native on-device shooting schedule (perform_get_
        all_shooting_schedule_full(), live if reachable, otherwise the
        last cached read - see native_schedule.py)."""
        manager = get_manager()
        sessions_by_uid = {s.dwarf_uid: s for s in manager.all()}
        out = []
        for entry in list_device_entries():
            try:
                cfg = DwarfConfig.from_files(entry.config_py, entry.config_ini)
            except FileNotFoundError:
                continue
            dwarf_uid = cfg.dwarf_uid
            session = sessions_by_uid.get(dwarf_uid)
            connected = bool(session and session.is_connected)
            running = bool(session and scheduler_runner.is_running(dwarf_uid))
            run_state = scheduler_runner.get_run_state(dwarf_uid) if running else None
            busy = bool(session and connection_health.is_busy(dwarf_uid))

            device_entry = {
                "name": entry.name,
                "dwarfUid": dwarf_uid,
                "model": _model_display_name(cfg),
                "connected": connected,
                "busy": busy,
                "armed": scheduler_loop.is_armed(dwarf_uid),
                "runningProgram": {"description": run_state.program_name} if run_state else None,
                "localPrograms": (
                    scheduler_loop.list_upcoming_programs(dwarf_uid, session)
                    if session is not None else []
                ),
                "nativeSchedule": None,
                "nativeScheduleError": None,
            }

            if not connected:
                _fill_native_from_cache(device_entry, dwarf_uid, "not_connected")
            elif busy or not connection_health.try_acquire_command_slot(dwarf_uid, caller="api_routes.programs"):
                _fill_native_from_cache(device_entry, dwarf_uid, "device_busy")
            else:
                try:
                    info = await run.io_bound(perform_get_all_shooting_schedule_full, session=session)
                finally:
                    connection_health.release_command_slot(dwarf_uid)
                if info is not None:
                    log.info(f"schedule_info: {info}")
                    parsed = parse_native_schedule_info(info)
                    native_schedule.set_cached(dwarf_uid, parsed)
                    device_entry["nativeSchedule"] = parsed
                    device_entry["nativeScheduleFetchedAt"] = native_schedule.get_cached_fetched_at(dwarf_uid)
                else:
                    _fill_native_from_cache(device_entry, dwarf_uid, "read_failed")

            # Counts found by an earlier View / Check (task_check_cache.py),
            # on a copy: the native cache itself stays as read from the Dwarf
            if device_entry.get("nativeSchedule"):
                device_entry["nativeSchedule"] = [
                    {**sched, "tasks": [
                        {**task, "check": task_check_cache.get(dwarf_uid, task)}
                        for task in sched.get("tasks") or []
                    ]}
                    for sched in device_entry["nativeSchedule"]
                ]
            out.append(device_entry)
        return JSONResponse({"devices": out})

    @app.get("/api/task-check/{dwarf_uid}")
    async def api_task_check(dwarf_uid: str, start: int, end: int, name: str = ""):
        """What the Dwarf saved for a native task or a program run (the
        Program page's View / Check buttons) - task_check.summarize(),
        plus the stacked thumbnail's URL on the Dwarf itself."""
        try:
            session = get_manager().get(dwarf_uid)
        except KeyError:
            return JSONResponse({"status": "unknown_device"}, status_code=404)
        if not session.config.dwarf_ip:
            return JSONResponse({"status": "album_error"})
        task = {"name": name, "startTime": start, "endTime": end}
        result = await run.io_bound(task_check.summarize, session, task)
        if result.get("thumbnailPath"):
            result["thumbnailUrl"] = f"http://{session.config.dwarf_ip}{result['thumbnailPath']}"
            result["archiveUrl"] = scope_archive.transfer_url(session.config, result["thumbnailPath"])
        return JSONResponse(result)

    @app.get("/api/scope-archive/open/{dwarf_uid}")
    async def api_scope_archive_open(dwarf_uid: str, media: str, request: Request):
        """The Program page's "Archive" button: the URL for a phone to open
        when Scope Archive is on the LAN, else Scope Archive's window when it
        has one (opened=true, onPc when clicked from another device), else
        the URL for the page to open in a tab (scope_archive.open_for). The
        URL is rebuilt here from the device's settings, never taken from the
        request."""
        try:
            session = get_manager().get(dwarf_uid)
        except KeyError:
            return JSONResponse({"opened": False, "url": None}, status_code=404)
        url = scope_archive.transfer_url(session.config, media)
        if not url:
            return JSONResponse({"opened": False, "url": None})
        result = await run.io_bound(scope_archive.open_for, url, request)
        return JSONResponse({"opened": bool(result.get("opened")), "onPc": bool(result.get("on_pc")),
                             "busy": bool(result.get("busy")), "url": result.get("url")})

    @app.get("/api/sites")
    def api_sites():
        """User-requested Sep 2026: browser geolocation
        (navigator.geolocation) needs a secure context (HTTPS, or
        exactly localhost/127.0.0.1) - a LAN IP over plain HTTP never
        qualifies, so it silently fails on Android for the Milky Way
        mosaic planner and any other standalone HTML page. Sites
        already have lat/lon stored server-side (pages/sites.py) for
        exactly this purpose elsewhere in the app - exposing them here
        sidesteps the whole secure-context problem: no browser
        permission needed at all, just pick a Site by name. wifi_ssid/
        wifi_password are deliberately NOT included - irrelevant to
        any caller of this endpoint and no reason for them to leave
        the server."""
        sites = [
            {
                "name": s.name,
                "latitude": s.latitude,
                "longitude": s.longitude,
                "timezone": s.timezone,
                # the site's spots and their horizon (0 = N, 90 = E), for the
                # mosaic planner's sky limit
                "spots": [{"name": e.name, "horizon": e.horizon}
                          for e in list_spot_entries(s.name)],
            }
            for s in list_site_entries()
            if s.latitude is not None and s.longitude is not None
        ]
        return JSONResponse({"sites": sites})

    @app.get("/api/spots")
    def api_spots(dwarfUid: str = ""):
        """Where this Dwarf is set up and the spots around it, for the
        catalog page's spot choice (one spot per Dwarf)."""
        from components.target_planner import site_location
        from spot_registry import SITE_RADIUS_KM
        import math

        try:
            session = get_manager().get(dwarfUid)
        except KeyError:
            return JSONResponse({"error": f"unknown dwarfUid {dwarfUid!r}"}, status_code=404)
        location = site_location(session)
        if location is None:
            return JSONResponse({"latitude": None, "longitude": None, "site": None, "spots": []})
        lat, lon = location
        site_name, best = None, SITE_RADIUS_KM
        for site in list_site_entries():
            if site.latitude is None or site.longitude is None:
                continue
            km = math.hypot((site.latitude - lat) * 111.2,
                            (site.longitude - lon) * 111.2 * math.cos(math.radians(lat)))
            if km <= best:
                site_name, best = site.name, km
        spots = [{"site": e.site, "name": e.name, "horizon": e.horizon} for e in spots_near(lat, lon)]
        return JSONResponse({"latitude": lat, "longitude": lon, "site": site_name, "spots": spots})

    async def _refresh_native(dwarf_uid: str, session) -> None:
        """Reads the device's native schedule into the cache when it is
        connected and free; leaves the last read alone otherwise."""
        if not (session and session.is_connected) or connection_health.is_busy(dwarf_uid):
            return
        if not connection_health.try_acquire_command_slot(dwarf_uid, caller="api_routes.assigned"):
            return
        try:
            info = await run.io_bound(perform_get_all_shooting_schedule_full, session=session)
        except Exception as e:
            log.error(f"[{dwarf_uid}] Reading the native schedule failed: {e}")
            info = None
        finally:
            connection_health.release_command_slot(dwarf_uid)
        if info is not None:
            native_schedule.set_cached(dwarf_uid, parse_native_schedule_info(info))

    @app.get("/api/assigned")
    async def api_assigned():
        """Tasks still to come on each Dwarf (components/schedule_slots.py)."""
        sessions_by_uid = {s.dwarf_uid: s for s in get_manager().all()}
        out = []
        for entry in list_device_entries():
            try:
                cfg = DwarfConfig.from_files(entry.config_py, entry.config_ini)
            except FileNotFoundError:
                continue
            await _refresh_native(cfg.dwarf_uid, sessions_by_uid.get(cfg.dwarf_uid))
            out.append({"dwarfUid": cfg.dwarf_uid, "name": entry.name,
                        "tasks": schedule_slots.taken(cfg.dwarf_uid)})
        return JSONResponse({"devices": out})

    @app.post("/api/schedule")
    async def api_schedule(request: Request):
        try:
            body = await request.json()
        except json.JSONDecodeError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        dwarf_uid = body.get("dwarfUid")
        schedule = body.get("schedule", body)

        if not dwarf_uid:
            return JSONResponse({"error": "dwarfUid is required"}, status_code=400)

        if dwarf_uid.startswith("auto:"):
            resolved, err = _resolve_auto_dwarf_uid(dwarf_uid)
            if err:
                return JSONResponse({"error": err}, status_code=404)
            log.info(f"[{dwarf_uid}] Resolved to {resolved!r} (least busy of that model).")
            dwarf_uid = resolved

        try:
            session = get_manager().get(dwarf_uid)
        except KeyError:
            return JSONResponse({"error": f"unknown dwarfUid {dwarf_uid!r}"}, status_code=404)

        # No task may overlap one already on the device (user-asked Dec
        # 2026: the targets are shared between several Dwarfs and sent in
        # batches; the catalog page places its slots around these).
        clashes = schedule_slots.overlaps(schedule_slots.schedule_tasks(schedule),
                                          schedule_slots.device_tasks(dwarf_uid))
        if clashes:
            names = sorted({f"{a['name']} / {b['name']}" for a, b in clashes})
            log.info(f"[{dwarf_uid}] Schedule refused, overlaps the device's own tasks: {', '.join(names)}")
            return JSONResponse({"ok": False, "error": "overlap", "dwarfUid": dwarf_uid,
                                 "reason": "overlaps a task already on the Dwarf: " + ", ".join(names)},
                                status_code=409)

        # The /catalog page's targets go into catalog_add_on.json
        # (components/catalog_add_on.py) when the user ticked
        # "saveToCatalog" - their "catalogMeta" is stripped either way
        # before the schedule is stored or synced. Never blocks the send.
        added: list[str] = []
        try:
            added = await run.io_bound(
                catalog_add_on.add_from_schedule, schedule, bool(body.get("saveToCatalog"))
            )
            if added:
                log.info(f"[{dwarf_uid}] Added to catalog_add_on.json: {', '.join(added)}")
        except Exception as e:
            log.error(f"[{dwarf_uid}] catalog_add_on.json update failed: {e}")
            for task in schedule.get("shooting_tasks") or []:
                if isinstance(task, dict):
                    task.pop("catalogMeta", None)

        # Device-confirmed (Oct 2026): a sync is only accepted less than
        # 12 h before the schedule's start. Further out, keep it pending
        # and let scheduler_loop.check_pending_schedules() send it in time.
        if pending_schedules.is_too_early(schedule):
            schedule["autoSync"] = True
            merged = schedule_slots.queue(dwarf_uid, schedule)
            sync_at = pending_schedules.sync_opens_at(pending_schedules.get_pending(dwarf_uid) or schedule)
            log.info(f"[{dwarf_uid}] Schedule starts in more than 12 h — deferred, auto-sync from {sync_at}"
                     + (" (added to the waiting one)." if merged else "."))
            return JSONResponse({"ok": True, "dwarfUid": dwarf_uid, "mode": "deferred", "syncAt": sync_at * 1000, "merged": merged,
                                 "catalogAdded": added})

        if session.is_connected:
            # CONCURRENCY: don't fire CMD_SYNC_SHOOTING_SCHEDULE while
            # another command is in flight for this session - a manual
            # action from pages/session.py OR a scheduler_runner "program"
            # (astro_dwarf_session's own manual/scheduled session, which
            # holds this exact slot for its ENTIRE run - see scheduler_
            # runner.py's COMMAND SLOT note) both claim it via
            # connection_health.try_acquire_command_slot(). Racing that
            # unlocked client_instance.command field is the exact hazard
            # connection_health.py's CONCURRENCY NOTE warns about.
            if not connection_health.try_acquire_command_slot(dwarf_uid, caller="api_routes.sync"):
                log.info(f"[{dwarf_uid}] Busy (manual session or other command in flight) — queuing as pending instead of racing it.")
                merged = schedule_slots.queue(dwarf_uid, schedule)
                return JSONResponse({"ok": True, "dwarfUid": dwarf_uid, "mode": "busy_pending", "merged": merged, "catalogAdded": added})

            log.info(f"[{dwarf_uid}] Sending shooting schedule now (device connected).")
            try:
                ok = await run.io_bound(perform_sync_shooting_schedule, schedule, session=session)
            finally:
                connection_health.release_command_slot(dwarf_uid)
            if ok:
                # The waiting schedule is obsolete when this one covers the
                # same time (the same plan re-sent); a waiting schedule of
                # other times (an earlier batch) still has to be synced.
                if schedule_slots.overlaps(schedule_slots.schedule_tasks(schedule),
                                           schedule_slots.pending_tasks(dwarf_uid)) \
                        or not schedule_slots.pending_tasks(dwarf_uid):
                    pending_schedules.clear_pending(dwarf_uid)
                return JSONResponse({"ok": True, "dwarfUid": dwarf_uid, "mode": "sent", "catalogAdded": added})
            # User-requested (Sep 2026): "ce message m'intéresse plus
            # que... check the log" - the real DwarfErrorCode name
            # (e.g. "CODE_SHOOTING_SCHEDULE_TIME_CONFLICT") is now
            # available via perform_get_last_sync_error() right after a
            # failed sync - included here so the catalog page's own
            # toast can show it directly instead of sending the person
            # to the log file.
            reason = perform_get_last_sync_error(session=session)
            return JSONResponse(
                {"ok": False, "mode": "sent", "error": "perform_sync_shooting_schedule failed", "reason": reason},
                status_code=502,
            )

        log.info(f"[{dwarf_uid}] Device offline — storing schedule as pending.")
        merged = schedule_slots.queue(dwarf_uid, schedule)
        return JSONResponse({"ok": True, "dwarfUid": dwarf_uid, "mode": "pending", "merged": merged, "catalogAdded": added})

    def _native_mosaic_fields(body: dict):
        """Parse the native-mosaic request fields.

        The fields live ONLY in body["setup_camera"] (same layout as the saved
        program file); anything at the root of the body is ignored.

        framingX / framingY = size of the final capture in % of ONE tele frame
        per axis: 100 = single frame on that axis (no mosaic along it),
        180 = max (2 panels, 10% overlap). Panels = (X>100 ? 2 : 1) * (Y>100 ? 2 : 1).
        mosaic_count = images PER panel, so total images = mosaic_count * panels.

        Returns (fields, error). fields is None when no mosaic was requested.
        """
        src = body.get("setup_camera")
        if not isinstance(src, dict):
            return None, None

        if not src.get("doMosaic"):
            return None, None

        try:
            fx = int(src.get("framingX", 100))
            fy = int(src.get("framingY", 100))
        except (TypeError, ValueError):
            return None, "framingX / framingY must be integers (100-180)"
        if not (100 <= fx <= 180 and 100 <= fy <= 180):
            return None, "framingX / framingY must be between 100 and 180"

        try:
            per_panel = int(src["mosaic_count"])
        except KeyError:
            return None, "mosaic_count is required when doMosaic is true"
        except (TypeError, ValueError):
            return None, "mosaic_count must be an integer"
        if not (1 <= per_panel <= 249):
            return None, "mosaic_count must be >= 1 and <= 249"

        panels = (2 if fx > 100 else 1) * (2 if fy > 100 else 1)
        return {
            # both axes at 100 -> nothing to mosaic -> plain single-frame program
            "doMosaic": panels > 1,
            "framingX": fx,
            "framingY": fy,
            "mosaic_count": per_panel,
            "panels": panels,
        }, None

    @app.get("/api/megastack/preview/{dwarf_uid}")
    def api_megastack_preview(dwarf_uid: str):
        """The running megastack's stack: its last complete image, fetched
        from the Dwarf by components/megastack.py (refresh_preview)."""
        from fastapi.responses import Response
        from components import megastack

        data = megastack.preview_bytes(dwarf_uid)
        if not data:
            return JSONResponse({"error": "no preview"}, status_code=404)
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.post("/api/megastack")
    async def api_megastack(request: Request):
        """Megastack (components/megastack.py), asked by Scope Archive's
        Explore: {"dwarfUid", "sessions": [session folder names on the Dwarf,
        2 or more], "target": name shown}. Run now as a program - saved in
        ToDo first like /api/program, so it is tracked to Done / Error.
        {"ok": true, "mode": "started"} or {"error"} (409: the Dwarf is
        offline or busy - nothing saved)."""
        try:
            body = await request.json()
        except json.JSONDecodeError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        dwarf_uid = body.get("dwarfUid")
        sessions = [str(s).strip() for s in body.get("sessions") or [] if str(s).strip()]
        if not dwarf_uid:
            return JSONResponse({"error": "dwarfUid is required"}, status_code=400)
        if not sessions:  # one is enough: the Dwarf restacks it
            return JSONResponse({"error": "at least 1 session is required"}, status_code=400)
        try:
            session = get_manager().get(dwarf_uid)
        except KeyError:
            return JSONResponse({"error": f"unknown dwarfUid {dwarf_uid!r}"}, status_code=404)
        from components import megastack
        error = megastack.start(session, sessions, str(body.get("target") or "").strip())
        if error:
            return JSONResponse({"error": error}, status_code=409)
        return JSONResponse({"ok": True, "mode": "started"})

    @app.post("/api/program")
    async def api_program(request: Request):
        try:
            body = await request.json()
        except json.JSONDecodeError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        dwarf_uid = body.get("dwarfUid")
        if not dwarf_uid:
            return JSONResponse({"error": "dwarfUid is required"}, status_code=400)

        if dwarf_uid.startswith("auto:"):
            resolved, err = _resolve_auto_dwarf_uid(dwarf_uid)
            if err:
                return JSONResponse({"error": err}, status_code=404)
            log.info(f"[{dwarf_uid}] Resolved to {resolved!r} (least busy of that model).")
            dwarf_uid = resolved

        try:
            session = get_manager().get(dwarf_uid)
        except KeyError:
            return JSONResponse({"error": f"unknown dwarfUid {dwarf_uid!r}"}, status_code=404)

        target = body.get("target") or {}
        name = target.get("name") or "target"
        ra = target.get("ra")
        dec = target.get("dec")
        if ra is None or dec is None:
            return JSONResponse({"error": "target.ra and target.dec are required"}, status_code=400)

        camera = str(body.get("camera", "wide")).lower()
        if camera not in ("wide", "tele"):
            return JSONResponse({"error": "camera must be 'wide' or 'tele'"}, status_code=400)

        program = _blank_program(session.config)
        cmd = program["command"]
        cmd["id_command"]["description"] = name
        # Defaults in the Dwarf's SITE time (components/site_time.py), the
        # clock the scheduler checks programs against.
        site_clock = site_now(session.config)
        cmd["id_command"]["date"] = body.get("date") or site_clock.strftime("%Y-%m-%d")
        cmd["id_command"]["time"] = (
            body.get("time") or (site_clock + timedelta(minutes=5)).strftime("%H:%M:%S")
        )

        # Manual RA/Dec goto - a Milky Way mosaic tile (the driving use
        # case, user-requested Sep 2026) isn't a named catalog object, so
        # goto_solar (Sun/Moon/planets) doesn't apply here.
        cmd["goto_manual"] = {
            "do_action": True,
            "target": name,
            "ra_coord": str(ra),
            "dec_coord": str(dec),
            "wait_after": 10,
        }

        # Per-tile autofocus (user-requested Sep 2026, Milky Way mosaic
        # use case: focus can drift with temperature over a long night,
        # but re-focusing on EVERY tile wastes real integration time on
        # overhead). Deliberately just a plain per-request bool, no
        # "every N tiles" counter here - each /api/program call is
        # independent and stateless, so tracking "tiles since last
        # focus" across many separate saved files would need new shared
        # state for little benefit; the caller (the mosaic planner)
        # already knows its own tile order and can decide which ones
        # set autofocus=true (e.g. the first tile of each hour) when it
        # builds each request.
        cmd["infinite_focus"]["do_action"] = bool(body.get("autofocus", False))

        # Only ONE of setup_camera/setup_wide_camera is ever do_action=True
        # for a program built this way - matches how the editor itself
        # only lets you pick Tele XOR Wide, never both, for one program.
        active_key = "setup_wide_camera" if camera == "wide" else "setup_camera"
        inactive_key = "setup_camera" if camera == "wide" else "setup_wide_camera"
        active = cmd[active_key]
        active["do_action"] = True
        active["exposure"] = str(body.get("exposure", active["exposure"]))
        active["gain"] = str(body.get("gain", active["gain"]))
        active["count"] = str(body.get("count", active["count"]))
        active["end_time"] = body.get("endTime", "")
        # Absolute instants (optional, preferred): the sending page runs in
        # the BROWSER's timezone, which in a remote setup (Tailscale from
        # home...) isn't the site's - its "date"/"time"/"endTime" wall-
        # clock strings would then be off by the difference. Converted
        # here to the Dwarf's site time, the scheduler's clock.
        start_epoch_ms = body.get("startEpochMs")
        if start_epoch_ms is not None:
            try:
                start_site = site_from_timestamp(float(start_epoch_ms) / 1000, session.config)
            except (TypeError, ValueError, OverflowError, OSError):
                return JSONResponse({"error": "startEpochMs must be a number (ms since epoch)"}, status_code=400)
            cmd["id_command"]["date"] = start_site.strftime("%Y-%m-%d")
            cmd["id_command"]["time"] = start_site.strftime("%H:%M:%S")
        end_epoch_ms = body.get("endEpochMs")
        if end_epoch_ms is not None and active["end_time"]:
            try:
                active["end_time"] = site_from_timestamp(float(end_epoch_ms) / 1000, session.config).strftime("%H:%M")
            except (TypeError, ValueError, OverflowError, OSError):
                return JSONResponse({"error": "endEpochMs must be a number (ms since epoch)"}, status_code=400)
        mosaic, mosaic_err = _native_mosaic_fields(body)
        if mosaic_err:
            return JSONResponse({"error": mosaic_err}, status_code=400)
        if mosaic and camera != "tele":
            return JSONResponse({"error": "native mosaic requires camera 'tele'"}, status_code=400)

        if camera == "tele":
            active["binning"] = str(body.get("binning", active.get("binning", "0")))
            active["ircut"] = str(body.get("ircut", active.get("ircut", "1")))
            # Always write the four keys so a reused/blank program can never
            # keep a stale doMosaic=True from a previous template.
            active["doMosaic"] = bool(mosaic and mosaic["doMosaic"])
            active["framingX"] = mosaic["framingX"] if mosaic else 100
            active["framingY"] = mosaic["framingY"] if mosaic else 100
            if mosaic:
                active["mosaic_count"] = mosaic["mosaic_count"]
                # Server is the authority on the total: count = per-panel x panels
                # (client-sent count is ignored when doMosaic is true).
                if mosaic["doMosaic"]:
                    active["count"] = str(mosaic["mosaic_count"] * mosaic["panels"])
        cmd[inactive_key]["do_action"] = False

        # Always saved as a ToDo file first, START-NOW-or-not - see this
        # route's own docstring above for why (scheduler_loop.py picks it
        # up on its own once the device is armed, same as any program
        # saved from the editor).
        dirs = ensure_dirs(session)
        filename = _filename_for(program)
        filepath = os.path.join(dirs["TODO_DIR"], filename)
        write_json_atomic(filepath, program)
        log.info(f"[{dwarf_uid}] Program saved: {filepath}")

        if not body.get("startNow"):
            return JSONResponse({"ok": True, "mode": "scheduled", "filepath": filepath})

        if not session.is_connected:
            log.info(f"[{dwarf_uid}] startNow requested but device is offline - left as scheduled.")
            return JSONResponse({"ok": True, "mode": "saved_not_connected", "filepath": filepath})

        if scheduler_runner.is_running(dwarf_uid):
            log.info(f"[{dwarf_uid}] startNow requested but a program is already running - left as scheduled.")
            return JSONResponse({"ok": True, "mode": "saved_busy", "filepath": filepath})

        try:
            scheduler_runner.start_run(dwarf_uid, cmd, session, source_filepath=filepath)
        except RuntimeError as e:
            # Same race is possible as scheduler_loop.py's own start_run()
            # call (is_running() checked above, but something else could
            # have claimed it between that check and this call) -
            # RuntimeError here means it's STILL saved as a ToDo file, not
            # lost, so this is a soft "try again" rather than a hard error.
            log.info(f"[{dwarf_uid}] start_run() race: {e} - left as scheduled.")
            return JSONResponse({"ok": True, "mode": "saved_busy", "filepath": filepath})

        return JSONResponse({"ok": True, "mode": "started", "filepath": filepath})
