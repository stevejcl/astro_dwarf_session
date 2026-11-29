"""Read-only single-device 'watch' page: /watch/{dwarf_uid}

Companion to pages/session.py, but strictly for spectators on the local
network. Deliberately NOT a variant of session_page() with buttons hidden -
this file imports zero action/control components (no components/
actions_section.py, no perform_set_*/perform_disconnect calls) so there is
no code path here that could ever send a command to the device, regardless
of future edits.

Reused as-is from the control app, both already read-only by construction:
- components.live_view.build_stacked_preview(session): the stacked image
  (not the stream, user-asked Oct 2026), as adjusted from the control app;
  a click opens the full-screen view (/watch/<uid>/live), display only.
- dwarf_python_api.lib.dwarf_session_socket.get_client_status(session): the
  same status cache pages/session.py reads for battery/temperature/storage,
  here also read for the capture counters - takePhotoCount/takeWidePhotoCount
  are "captured so far" under a misleading cache key, NOT the requested
  total (user-reported Sep 2026 - see components/scheduler_runner.py's
  RunState.requested_count_tele/requested_count_wide, read here too, purely
  a local state lookup with no command sent, so it doesn't break this
  page's read-only guarantee).

NOW SHOWN: IR filter, exposure and gain, via perform_read_camera_params_http_v3()
(port 8082, live HTTP - NOT the WebSocket cache) - the same call
dwarf_session.py and components/scheduler_runner.py already use to verify
camera settings after setup (user-reported Sep 2026: this HTTP read
already exists in the codebase for that purpose - the earlier claim here
that IR filter had no read path at all was wrong). Requires the device to
be in astro/DSO mode (mode_id=2) to return camera params at all - falls
back to "—" otherwise, same as when nothing has been captured yet. A GET-
like query (no state-changing side effect), so this doesn't break this
page's read-only guarantee despite being a real HTTP request rather than
a passive cache read.

Each ui.page() call below builds its OWN @ui.refreshable-free view function
instead of a module-level one - see pages/session.py's own docstring for
why a shared refreshable across two open tabs/devices would leak one
device's data into another's page.
"""
from __future__ import annotations

import time

from nicegui import background_tasks, run, ui

from dwarf_python_api.lib.dwarf_session import get_manager
from dwarf_python_api.lib.dwarf_session_socket import get_client_status
from dwarf_python_api.lib.dwarf_utils import perform_read_camera_params_http_v3

from components.camera_stream import build_camera_stream_section
from components.live_view import build_stacked_preview
from components.camera_settings import ir_filter_display_label
from components import current_activity, device_task, scheduler_runner
from dwarf_python_api.get_config_data import config_to_dwarf_id_str
from components.i18n import t
from components.pwa import add_pwa_head_tags
from components.theme import apply_theme, theme_toggle_button
from components.themes import page_kicker, theme_banner
from components.status_banner import status_banner
from device_registry import device_name
from dwarf_session import _ir_filter_display_name

_POLL_INTERVAL_S = 2.0
# The camera's settings read over HTTP at most this often (_http_params)
_HTTP_EVERY_S = 30


def _metric(
    label: str, value, unit: str = "", *,
    stacked_icon: str | None = None, stacked_value=None,
    value_classes: str | None = None,
) -> None:
    # When a stacked count is shown too (Tele/Wide cards), it's the
    # more important number to glance at - flip the emphasis: shrink
    # the current/total value, enlarge the icon+stacked pair (user-
    # requested Sep 2026). Cards without a stacked_icon (battery,
    # temperature, exposure, gain, filter) keep the original single big
    # value - except filter, which passes its own smaller value_classes
    # (user-reported Sep 2026, mobile screenshot: "Filtre Astro" at the
    # same text-3xl size as a two-digit number wrapped onto two lines
    # and overflowed the card).
    # h-full: stretches every card in a row to match its tallest sibling
    # (user-reported Sep 2026, mode watch screenshot: the Filter card -
    # shorter content, no stacked-icon row - looked visually shorter
    # than Exposure/Gain next to it) - the row's default flex cross-
    # axis alignment (stretch) already sizes each flex-1 COLUMN to the
    # tallest, but the card inside only filled its own content height
    # unless told to fill that column too.
    with ui.card().classes("flex-1 items-center justify-center p-4 w-full h-full"):
        ui.label(label).classes("text-sm text-grey-6")
        if value_classes is None:
            value_classes = "text-lg font-medium" if stacked_icon else "text-3xl font-semibold"
        ui.label(f"{value if value is not None else '\u2014'}{unit}").classes(
            f"{value_classes} text-center"
        )
        if stacked_icon and stacked_value is not None:
            with ui.row().classes("items-center gap-2 mt-1"):
                ui.icon(stacked_icon).classes("text-3xl text-primary")
                ui.label(str(stacked_value)).classes("text-3xl font-semibold")


def _first_nonzero(*vals):
    """First truthy value, else the first one (keeps a plain 0 / None as is)."""
    for v in vals:
        if v:
            return v
    return vals[0]


def _capture_kind(full_status: dict) -> str | None:
    """i18n key describing what is being captured, or None if nothing is."""
    if not (
        full_status.get("AstroCapture")
        or full_status.get("takePhotoStarted")
        or full_status.get("takeWidePhotoStarted")
    ):
        return None
    # takeMosaicCount = global number of images taken during a mosaic.
    # (0 before the very first frame -> "Astro capture" until then.)
    if full_status.get("takeMosaicCount"):
        return "watch_capture_mosaic"
    if full_status.get("takeWidePhotoStarted") and not full_status.get("takePhotoStarted"):
        return "watch_capture_wide"
    return "watch_capture_astro"
 
 
def _activity_banner(text: str, detail: str = "") -> None:
    """Text + small spinner, readable in light and dark theme. Display only.
    detail: optional second line (current target, schedule task)."""
    with ui.row().classes("items-center gap-2 w-full px-3 py-2 rounded-borders no-wrap").style(
        "background: rgba(25, 118, 210, 0.15)"
    ):
        ui.spinner(size="sm").classes("shrink-0")
        with ui.column().classes("gap-0 min-w-0"):
            ui.label(text).classes("text-sm font-medium")
            if detail:
                ui.label(detail).classes("text-xs opacity-80")


def _activity_detail(session, activity: dict | None) -> str:
    """Second banner line: the program's target, or "Schedule · task
    (2/3, 21:05-22:30)" for a native schedule task - see
    components/current_activity.py (cache read only, no command sent)."""
    if not activity or not activity["target"]:
        return ""
    if activity["source"] != "schedule":
        return t("watch_target", target=activity["target"])
    text = t("card_schedule_target", schedule=activity["title"], target=activity["target"])
    window = current_activity.format_window(session, activity["start"], activity["end"])
    task = t("card_schedule_task", index=activity["index"], total=activity["total"])
    return f"{text} ({task}{', ' + window if window else ''})"
 

def build_watch_device_page() -> None:
    @ui.page("/watch/{dwarf_uid}", title="Astro Dwarf Session — Watch")
    def watch_device_page(dwarf_uid: str) -> None:
        add_pwa_head_tags()
        apply_theme()
        manager = get_manager()
        session = manager.get(dwarf_uid)

        with ui.column().classes(
            "ads-page w-full max-w-md md:max-w-lg lg:max-w-xl xl:max-w-2xl 2xl:max-w-[900px] mx-auto gap-3 p-4"
        ):
            theme_banner()
            with ui.row().classes("items-center justify-between w-full"):
                ui.button(icon="arrow_back", on_click=lambda: ui.navigate.to("/watch")).props(
                    "flat round"
                )
                theme_toggle_button()

            if session is None:
                ui.label(t("device_not_found")).classes("text-negative")
                return

            name = device_name(session)
            page_kicker()
            ui.label(name).classes("text-xl font-medium")
            ui.label(" · ".join(x for x in (
                dwarf_uid if name != dwarf_uid else "",
                session.config.dwarf_ip or t("unknown_ip")) if x)).classes(
                "text-xs text-grey-6"
            )

            status_row = ui.row().classes("items-center gap-2")
            with status_row:
                connected_icon = ui.icon("circle").classes("text-xs")
                connected_label = ui.label("")

            banner_col = ui.column().classes("w-full")

            # The image: the stacked one while a capture runs (user-asked Oct
            # 2026, issue #164 - as adjusted from the control app, a click
            # opens the full-screen view with the session's info), the live
            # view when nothing is captured (user-reported Nov 2026: "No
            # stacked image yet" outside a session). Rebuilt by _refresh()
            # when the capture starts or ends. The live view is the control
            # page's camera section, no capture controls inside it; show_links=
            # False (user-requested Sep 2026): the RTSP-URL-to-copy block is
            # for opening the stream in an external player, not useful to a
            # read-only spectator here.
            preview_col = ui.column().classes("w-full gap-1")
            preview_mode: list[str | None] = [None]

            def _sync_preview(capturing: bool) -> None:
                mode = "stacked" if capturing else "live"
                if preview_mode[0] == mode:
                    return
                preview_mode[0] = mode
                preview_col.clear()
                with preview_col:
                    if mode == "stacked":
                        build_stacked_preview(session, f"/watch/{dwarf_uid}/live")
                    else:
                        build_camera_stream_section(session, show_links=False)

            # ui.grid(), not ui.row() (user-reported Sep 2026: cards
            # still weren't matching heights within a row despite
            # h-full on the card itself) - a real CSS grid gives every
            # cell in the same row equal height natively, rather than
            # relying on flex "items-stretch" propagating correctly
            # through row -> column -> card, which - column stretch
            # applies to WIDTH by default, not height - never actually
            # reached the card in the first place.
            with ui.grid(columns=2).classes("w-full gap-3"):
                battery_metric = ui.column()
                temperature_metric = ui.column()
            with ui.grid(columns=2).classes("w-full gap-3"):
                tele_count_metric = ui.column()
                wide_count_metric = ui.column()

            ui.label(t("watch_exposure_gain")).classes("text-sm text-grey-6 mt-2")
            with ui.grid(columns=3).classes("w-full gap-3"):
                exposure_metric = ui.column()
                gain_metric = ui.column()
                filter_metric = ui.column()

            # The camera's exposure / gain / filter from the Dwarf's HTTP API:
            # read in the background at most every _HTTP_EVERY_S, the last
            # answer shown meanwhile - read here on each 2 s refresh, its
            # 5 s timeout froze the whole app while the Dwarf was busy (user-
            # reported Nov 2026: a megastack, the app hardly answering). Not
            # read during a megastack (no camera settings then).
            http_cache = {"at": 0.0, "params": False, "busy": False}

            def _http_params():
                if (not http_cache["busy"] and time.monotonic() - http_cache["at"] >= _HTTP_EVERY_S
                        and not device_task.megastack_running(session)):
                    http_cache["busy"] = True

                    async def _read() -> None:
                        try:
                            http_cache["params"] = await run.io_bound(
                                perform_read_camera_params_http_v3, mode_id=2, session=session)
                        finally:
                            http_cache["at"], http_cache["busy"] = time.monotonic(), False
                    background_tasks.create(_read(), name=f"watch-http-params-{dwarf_uid}")
                return http_cache["params"]

            def _refresh() -> None:
                connected_icon.classes(
                    replace="text-xs " + ("text-positive" if session.is_connected else "text-grey-5")
                )
                connected_label.text = t("connected") if session.is_connected else t("disconnected")

                if not session.is_connected:
                    preview_mode[0] = None
                    preview_col.clear()
                    for col in (
                        banner_col,
                        battery_metric, temperature_metric,
                        tele_count_metric, wide_count_metric,
                        exposure_metric, gain_metric, filter_metric,
                    ):
                        col.clear()
                    return

                status = get_client_status(session)
                full_status = status.get("fullStatus", {})
                _sync_preview(bool(_capture_kind(full_status)) or scheduler_runner.is_running(dwarf_uid))

                for col, label, key, unit in (
                    (battery_metric, t("battery"), "BatteryLevelDwarf", "%"),
                    (temperature_metric, t("temperature"), "TemperatureLevelDwarf", "°C"),
                ):
                    col.clear()
                    with col:
                        _metric(label, full_status.get(key), unit)

                # NOT the requested total - see RunState's own per-camera
                # requested_count_tele/wide docstring (components/
                # scheduler_runner.py): these cache keys are current_count
                # under a misleading name, i.e. "captured so far", not the
                # target - same mix-up fixed on the dashboard card
                # (components/device_card.py).
                tele_current = _first_nonzero(
                    full_status.get("takePhotoCount"), full_status.get("takeMosaicCount")
                )
                tele_stacked = _first_nonzero(
                    full_status.get("takePhotoStacked"), full_status.get("takeMosaicStacked")
                )
                wide_current = full_status.get("takeWidePhotoCount")
                wide_stacked = full_status.get("takeWidePhotoStacked")
 
                run_state = scheduler_runner.get_run_state(dwarf_uid)
                # Two SEPARATE totals now (user-reported Sep 2026: a
                # single shared total wrongly showed "0/20" on Wide when
                # only Tele actually had count=20 configured) - each is
                # "" when that camera wasn't part of the run at all, so
                # the fallback (no "/total") applies independently per
                # card.
                tele_total = (run_state.requested_count_tele if run_state else "") or ""
                wide_total = (run_state.requested_count_wide if run_state else "") or ""

                # A megastack (this app's or another's): its progress in
                # the banner and the Tele card, its stack in the Tele frame
                # (camera_stream) - as on the device page and the card
                megastack_on = device_task.megastack_running(session)
                megastack_counts = device_task.megastack_counts(session) if megastack_on else None
                if megastack_counts:
                    tele_stacked, tele_current, total = megastack_counts
                    tele_total = str(total) if total else ""

                error = full_status.get("ErrorConnection")
                capture_key = _capture_kind(full_status)
                activity = current_activity.current_activity(session, full_status)
                banner_col.clear()
                with banner_col:
                    if error:
                        status_banner(t("error_with_detail", error=error), kind="danger")
                    elif megastack_on:
                        _activity_banner(
                            device_task.megastack_progress_text(megastack_counts) if megastack_counts
                            else t("device_task_megastack"),
                            _activity_detail(session, activity),
                        )
                    elif capture_key:
                        _activity_banner(t(capture_key), _activity_detail(session, activity))
                    elif scheduler_runner.is_running(dwarf_uid):
                        # goto / calibration / camera-setup phases, before capturing starts
                        _activity_banner(t("program_running_banner"), _activity_detail(session, activity))
                    elif activity:
                        # Native schedule task window, before its capture starts
                        _activity_banner(t("watch_schedule_running"), _activity_detail(session, activity))
  
                tele_count_metric.clear()
                with tele_count_metric:
                    _metric(
                        t("camera_tele"),
                        f"{tele_current}/{tele_total}" if tele_total else tele_current,
                        stacked_icon="layers",
                        stacked_value=tele_stacked,
                    )
                wide_count_metric.clear()
                with wide_count_metric:
                    _metric(
                        t("camera_wide"),
                        f"{wide_current}/{wide_total}" if wide_total else wide_current,
                        stacked_icon="layers",
                        stacked_value=wide_stacked,
                    )

                # Live HTTP read (port 8082, NOT the WebSocket cache -
                # user-reported Sep 2026: "elle existe puisque l'on
                # utilise lors d'une capture pour verifier, c'est une
                # requete http") - same call dwarf_session.py and
                # scheduler_runner.py already use to verify exposure/
                # gain/filter after setup. Best-effort: returns False or
                # an unexpected shape if the device isn't currently in
                # astro/DSO mode (mode_id=2) - see that function's own
                # docstring - so every read below falls back to the
                # existing "—" placeholder rather than raising.
                #
                # Skipped entirely for the Dwarf II while a capture is
                # actively running (user-reported Sep 2026, real
                # incident: this exact poll, hitting a Dwarf II every
                # _POLL_INTERVAL_S while it was also mid-capture and a
                # second device was connected, reproducibly crashed the
                # Dwarf II at the firmware level - solid red status LED,
                # needed a physical power cycle - three times in a row
                # under that combination, never otherwise; root cause
                # still not pinned down, see protocol-learnings.md, but
                # this value doesn't change mid-capture anyway, so there
                # is nothing to lose by not polling it then). Shows a
                # live-echoed value instead of polling - see
                # skip_http_poll's own block below for where that comes
                # from - so the display stays accurate for the whole
                # run, not just blank/stale until it finishes.
                skip_http_poll = (
                    config_to_dwarf_id_str(session.config.dwarf_model_id) == "2"
                    and scheduler_runner.is_running(dwarf_uid)
                )
                if skip_http_poll:
                    # Live echo instead of a live HTTP poll (user-
                    # requested Sep 2026: "les parametres affiches ne
                    # sont pas bon, il se rafraichissent juste a la
                    # fin") - dwarf_session.py sends the exact same
                    # Exposure/Gain/IR Filter values via progress_
                    # callback right when it configures them, moments
                    # before capture actually starts; on_progress()
                    # (scheduler_runner.py) already parses those into
                    # RunState, so this is a real value for the whole
                    # run, not a blank placeholder - just not a fresh
                    # per-tick device read, which is exactly the point.
                    exposure_metric.clear()
                    with exposure_metric:
                        _metric(t("exposure"), run_state.exposure_actual if run_state else None)
                    gain_metric.clear()
                    with gain_metric:
                        _metric(t("gain"), run_state.gain_actual if run_state else None)
                    filter_metric.clear()
                    with filter_metric:
                        _metric(
                            t("watch_filter"),
                            run_state.ir_filter_actual if run_state else None,
                            value_classes="text-lg font-medium",
                        )
                http_params = _http_params() if not skip_http_poll else False
                # Which camera's params to actually read (user-reported
                # Sep 2026: this used to always read cameras[0] - Tele -
                # even during a Wide-only capture, so exposure/gain
                # showed nothing useful/wrong while Wide was running).
                # Same resolver device_card.py's own dashboard banner
                # and the Results-tab mirroring already use.
                #
                # The whole block below (through the widget updates) is
                # skipped when skip_http_poll is set, leaving whatever
                # was last shown on screen untouched rather than
                # blanking it to "—" - see skip_http_poll's own comment
                # above for why.
                if not skip_http_poll:
                    is_tele = scheduler_runner.resolve_active_camera_is_tele(dwarf_uid, full_status)
                    active_cam = (
                        http_params.get("cameras", {}).get(0 if is_tele else 1)
                        if isinstance(http_params, dict)
                        else None
                    )

                    exposure_name = None
                    gain_value = None
                    filter_name = None
                    if active_cam:
                        exposure_info = active_cam.get("exposure")
                        if exposure_info:
                            exposure_name = exposure_info.get("name")
                        gain_info = active_cam.get("gain")
                        if gain_info:
                            gain_value = gain_info.get("value")
                        # Wide has no IR filter selection at all (user-
                        # confirmed Sep 2026: "pas de filtres alors") -
                        # left as the existing "—" placeholder rather than
                        # reading a filterType that wouldn't mean anything
                        # for this camera.
                        if is_tele and "filterType" in active_cam:
                            filter_name = ir_filter_display_label(
                                _ir_filter_display_name(
                                    session.config.dwarf_model_id, str(active_cam["filterType"])
                                )
                            )

                    exposure_metric.clear()
                    with exposure_metric:
                        _metric(t("exposure"), exposure_name)
                    gain_metric.clear()
                    with gain_metric:
                        _metric(t("gain"), gain_value)
                    filter_metric.clear()
                    with filter_metric:
                        _metric(t("watch_filter"), filter_name, value_classes="text-lg font-medium")

            _refresh()
            ui.timer(_POLL_INTERVAL_S, _refresh)
