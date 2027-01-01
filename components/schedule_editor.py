"""Native Dwarf shooting-schedule editor (module 13,
CMD_SYNC_SHOOTING_SCHEDULE) - builds a schedule and syncs it DIRECTLY to
the device, unlike program_editor.py's step-by-step "programs" (replayed
live by scheduler_runner.py from this PC, one command at a time). This
one lives ON the device once synced - it keeps running even if this app,
or the PC, disconnects or shuts down.

Reuses program_editor.py's target-input approach (Stellarium fetch,
DSO catalog shared with Dwarfium Scope Archive, manual RA/Dec, altitude
chart / best slot - components/target_planner.py) and camera_settings.py's exposure/gain/IR-filter tables -
not reinvented.

CONFIRMED PROTOCOL LIMITS (dwarf_python_api/proto/shooting_schedule.proto
+ live device testing, Sep 2026) - each one is why a field from program_
editor.py is deliberately ABSENT here, not an oversight:
  - TELE CAMERA ONLY. ShootingScheduleMode has exactly one value
    (SHOOTING_SCHEDULE_MODE_ASTRO_DEEP_SKY = 0) - no wide-camera
    equivalent exists in the protocol at all. No camera choice offered.
  - No calibration/eq_solving/auto_focus/infinite_focus fields exist in
    the protocol either - live testing showed the device runs its own
    calibration + plate-solving automatically before a task's exposures
    start, with no way to configure or skip that step from here.
  - No solar-system target support (program_editor.py's goto_solar) -
    every task needs explicit ra/dec (via Stellarium or typed by hand);
    there's no "Moon"/"Jupiter" name field in the native protocol.
  - Mosaic (horizontalScale/verticalScale/isMosaicMode, 100-180%, same
    convention as program_editor.py's framingX/framingY) IS included -
    present in real official-app schedule dumps (Sep 2026, a live
    CMD_GET_ALL_SHOOTING_SCHEDULE read-back) even though the DwarfLab
    PDF spec's own field table omits it entirely - confirmed from actual
    device data, not the documentation. `rotation` is also present in
    those dumps but user-confirmed (Sep 2026) as reserved for a future
    model, not currently functional on this one - always sent as -1
    (the value every observed real dump used), never exposed as an
    editable field here.
  - shutterIndex/gainIndex/filterModeIndex are intentionally left for
    dwarf_python_api's perform_sync_shooting_schedule() to resolve
    server-side from the Name fields (see its own docstring) - this
    editor only ever sends names, matching the catalog page's approach
    and avoiding a second, possibly-drifting copy of the index tables.
"""
from __future__ import annotations

import uuid
import time
from datetime import datetime, timedelta, timezone

from nicegui import app, run, ui

import pending_schedules
from components import connection_health, native_schedule
from components.camera_settings import _exposure_names, _gain_range, clean_gain, _GAIN_STEP, _ir_filter_names
from components.datetime_picker import date_picker_input, time_picker_input
from components.i18n import t
from components.native_schedule import schedule_tz
from components.dso_catalog import short_name
from components.eclipsing_binaries import feature as eclipsing_feature
from components.eclipsing_planner import open_minima_dialog
from components.stellarium import get_target_from_stellarium
from components.target_planner import build_altitude_panel, earliest_start, night_of, open_catalog_dialog
import dwarf_python_api.lib.my_logger as log
from dwarf_python_api.get_config_data import config_to_dwarf_id_str
from dwarf_python_api.lib.dwarf_utils import perform_get_all_shooting_schedule_full, perform_sync_shooting_schedule


# Device-tested (Oct 2026): tasks must not overlap - two targets starting
# the same minute were merged by the Dwarf into one uncontrollable run.
# A few minutes apart is accepted; 5 min also leaves time to slew and
# calibrate (same gap as js/dwarf-scheduler.js's _DWARF_TASK_GAP_MS).
TASK_GAP_MIN = 5

# The Dwarf's schedule list is read again when the editor opens if the
# cached copy is older than this (see build_schedule_editor()).
_DEVICE_LIST_MAX_AGE_S = 10 * 60


def _duration_min(start_hhmm: str, end_hhmm: str) -> int | None:
    """Minutes from start to end time (an end at or before the start is
    the next day, e.g. 22:00 -> 02:30), None if a time is unparseable."""
    try:
        start = datetime.strptime(start_hhmm.strip(), "%H:%M")
        end = datetime.strptime(end_hhmm.strip(), "%H:%M")
    except (ValueError, AttributeError):
        return None
    minutes = int((end - start).total_seconds() // 60)
    if minutes == 0:
        return None  # same time: no window
    return minutes if minutes > 0 else minutes + 24 * 60


def next_free_start(
    earliest: datetime, duration_min: int, busy: list[tuple[datetime, datetime]]
) -> datetime:
    """First start >= earliest (whole minute) where a task of duration_min
    keeps TASK_GAP_MIN from every busy (start, end) window - i.e. after
    the end of the task running then and of those chained right after
    it (user-requested Oct 2026)."""
    gap = timedelta(minutes=TASK_GAP_MIN)
    candidate = earliest.replace(second=0, microsecond=0)
    if candidate < earliest:
        candidate += timedelta(minutes=1)
    length = timedelta(minutes=duration_min)
    moved = True
    while moved:
        moved = False
        for start, end in sorted(busy):
            if candidate < end + gap and start < candidate + length + gap:
                candidate = end + gap
                moved = True
    return candidate


def _task_window(tk: dict) -> tuple[datetime, datetime]:
    """Naive local start/end of an editor task (all tasks share one tz)."""
    start = datetime.strptime(f"{tk['date']} {tk['startTime']}", "%Y-%m-%d %H:%M")
    return start, start + timedelta(minutes=int(tk["durationMin"]))


def _find_conflict(new_tk: dict, existing: list[dict]) -> dict | None:
    """First existing task closer than TASK_GAP_MIN to `new_tk` (overlap
    included), or None."""
    gap = timedelta(minutes=TASK_GAP_MIN)
    new_start, new_end = _task_window(new_tk)
    for tk in existing:
        start, end = _task_window(tk)
        if new_start < end + gap and start < new_end + gap:
            return tk
    return None


def _new_task_defaults(dwarf_type: str, tz) -> dict:
    exposures = _exposure_names("tele", dwarf_type)
    filters = _ir_filter_names(dwarf_type)
    gain_min, _gain_max = _gain_range("tele", "")
    return {
        "name": "",
        "ra": "",
        "dec": "",
        "shutterName": exposures[-3] if exposures else "",
        "gainName": str(gain_min),
        "filterModeName": filters[0] if filters else "",
        "mosaic": False,
        "horizontalScale": 1.0,
        "verticalScale": 1.0,
        "date": (datetime.now(tz) + timedelta(minutes=10)).strftime("%Y-%m-%d"),
        "startTime": (datetime.now(tz) + timedelta(minutes=10)).strftime("%H:%M"),
        "endTime": (datetime.now(tz) + timedelta(minutes=70)).strftime("%H:%M"),
    }


def build_schedule_editor(session) -> None:
    """Call once, inline in a tab panel (same pattern as
    build_program_editor()). Keeps its own in-memory task list across
    Add/Remove clicks within this render, synced to the device only on
    an explicit button press."""
    dwarf_type = config_to_dwarf_id_str(session.config.dwarf_model_id) or "2"
    dwarf_uid = session.dwarf_uid
    tasks: list[dict] = []

    schedule_name_input = ui.input(
        t("sched_name"), value=f"Session {datetime.now().strftime('%Y-%m-%d')}"
    ).classes("w-full")

    ui.label(t("sched_add_target")).classes("text-sm text-grey-6 mt-2")

    # Every date/time typed here is wall-clock time in the DEVICE's
    # configured timezone - defaults, "Now + 10min" and the UTC conversion
    # in _build_wire_tasks() all use this same tz, so they can't disagree
    # when this PC runs in another timezone than the device's site.
    user_tz = schedule_tz(session.config)
    draft = _new_task_defaults(dwarf_type, user_tz)

    # Reminder of what is already planned ON THE DWARF (user-requested Oct
    # 2026): its upcoming / running native schedule tasks, from the last
    # read of its list - so a new target can be fitted around them, and
    # _add_task() refuses one that would overlap them.
    def _device_windows() -> list[tuple[datetime, datetime, str]]:
        """Upcoming device tasks as naive device-tz (start, end, name)."""
        windows = []
        for tk in native_schedule.upcoming_tasks(dwarf_uid):
            start = datetime.fromtimestamp(tk["start"], user_tz).replace(tzinfo=None)
            end = datetime.fromtimestamp(tk["end"], user_tz).replace(tzinfo=None)
            windows.append((start, end, tk["name"]))
        return windows

    with ui.card().classes("w-full p-2 gap-1"):
        with ui.row().classes("w-full items-center justify-between"):
            ui.label(t("sched_on_device")).classes("text-sm font-medium")
            device_refresh_button = ui.button(t("sched_refresh"), icon="refresh").props("flat dense no-caps")

        @ui.refreshable
        def _render_device_schedules() -> None:
            upcoming = native_schedule.upcoming_tasks(dwarf_uid)
            fetched_at = native_schedule.get_cached_fetched_at(dwarf_uid)
            if not upcoming:
                ui.label(t("sched_on_device_none")).classes("text-xs text-grey-6")
            for tk in upcoming:
                start = datetime.fromtimestamp(tk["start"], user_tz)
                end = datetime.fromtimestamp(tk["end"], user_tz)
                running = tk["state_code"] == 1 or start.timestamp() <= time.time()
                state = t("sched_state_shooting") if running else t("sched_state_pending")
                with ui.row().classes("items-center gap-2 no-wrap"):
                    ui.icon("play_circle" if running else "event").classes(
                        "text-sm " + ("text-positive" if running else "text-grey-6")
                    )
                    ui.label(
                        f"{tk['name']} \u2014 {start:%d/%m %H:%M}\u2013{end:%H:%M} \u00b7 {state}"
                        + (f" \u00b7 {tk['schedule']}" if tk["schedule"] else "")
                    ).classes("text-xs")
            if fetched_at:
                ui.label(t("sched_on_device_read_at", time=f"{datetime.fromtimestamp(fetched_at):%d/%m %H:%M}")).classes(
                    "text-xs text-grey-5"
                )

        _render_device_schedules()

    async def _refresh_device_schedules(quiet: bool = False) -> None:
        """Reads the Dwarf's schedule list (same command as the device
        page's own Refresh) and updates the reminder and the chart.
        quiet: automatic read - no message when it can't be done, the
        cached list simply stays."""
        if not session.is_connected:
            if not quiet:
                ui.notify(t("disconnected"), type="warning")
            return
        if not connection_health.try_acquire_command_slot(dwarf_uid, caller="schedule_editor.refresh"):
            if not quiet:
                ui.notify(t("device_busy"), type="warning")
            return
        try:
            info = await run.io_bound(perform_get_all_shooting_schedule_full, session=session)
        finally:
            connection_health.release_command_slot(dwarf_uid)
        if info is None:
            if not quiet:
                ui.notify(t("sched_read_error"), type="negative")
            return
        native_schedule.set_cached(dwarf_uid, native_schedule.parse_native_schedule_info(info))
        _render_device_schedules.refresh()
        _refresh_altitude_chart()
        if not tasks:
            _set_next_free_slot()

    device_refresh_button.on_click(lambda: _refresh_device_schedules())

    # Cached list missing or older than _DEVICE_LIST_MAX_AGE_S: read it
    # from the Dwarf once when the editor opens (user-requested Oct 2026),
    # instead of waiting for a Refresh click.
    fetched_at = native_schedule.get_cached_fetched_at(dwarf_uid)
    if fetched_at is None or time.time() - fetched_at > _DEVICE_LIST_MAX_AGE_S:
        ui.timer(0.5, lambda: _refresh_device_schedules(quiet=True), once=True)

    with ui.row().classes("w-full gap-2 items-end"):
        date_input = date_picker_input(t("prog_date"), draft["date"]).classes("flex-1")
        start_time_input = time_picker_input(t("sched_start_time"), draft["startTime"]).classes("flex-1")
        # End time typed directly, like the official app (user-requested
        # Oct 2026): the device only gets start/end times (count is sent
        # as 0, as the official app does) and shoots until the end time.
        # The former count x exposure duration left no room for goto/
        # calibration and per-frame overhead: the window ended before
        # the last frame and the firmware then reported the task as
        # failed although the stack was saved (DwarfLab's analysis).
        end_time_input = time_picker_input(t("prog_end_time"), draft["endTime"]).classes("flex-1")

    def _set_next_free_slot(after: datetime | None = None) -> None:
        """Start = now + 5 min (or `after`), pushed past the tasks already
        on the Dwarf and in this editor's list (+ TASK_GAP_MIN), keeping
        the task's current length (user-requested Oct 2026: by default,
        right after the running task and the ones chained after it)."""
        duration = _duration_min(start_time_input.value or "", end_time_input.value or "") or 60
        earliest = after or (datetime.now(user_tz).replace(tzinfo=None) + timedelta(minutes=TASK_GAP_MIN))
        busy = [(start, end) for start, end, _name in _busy_windows()]
        start = next_free_start(earliest, duration, busy)
        date_input.value = start.strftime("%Y-%m-%d")
        start_time_input.value = start.strftime("%H:%M")
        end_time_input.value = (start + timedelta(minutes=duration)).strftime("%H:%M")

    ui.button(t("sched_next_free_slot"), icon="schedule", on_click=lambda: _set_next_free_slot()).props("flat dense")

    # min-w on the name: on a phone it wraps onto its own full-width line
    # instead of being squeezed to a few characters; RA/Dec (~9 chars each)
    # stay together on the next line.
    with ui.row().classes("w-full gap-2 flex-wrap"):
        target_name_input = ui.input(t("prog_target_name"), value=draft["name"]).classes("flex-1 min-w-[240px]")
        with ui.row().classes("gap-2 no-wrap"):  # RA/Dec wrap together
            ra_input = ui.input(t("prog_ra"), value=draft["ra"]).classes("w-24")
            dec_input = ui.input(t("prog_dec"), value=draft["dec"]).classes("w-24")

    stellarium_status = ui.label("").classes("text-xs")
    # Where the target came from, for "keep in my objects" (as in the program
    # editor): set AFTER the name, since typing a name resets it to manual.
    target_origin = {"source": "manual", "type": "", "mag": None}

    async def _fetch_from_stellarium() -> None:
        stellarium_status.set_text(t("prog_stellarium_fetching"))
        stellarium_status.classes(replace="text-xs text-grey-6")
        try:
            target = await run.io_bound(
                get_target_from_stellarium,
                session.config.stellarium_ip,
                session.config.stellarium_port,
            )
        except Exception as exc:
            stellarium_status.set_text(str(exc))
            stellarium_status.classes(replace="text-xs text-red-700")
            return
        target_name_input.value = target.target_name
        ra_input.value = target.ra_hours
        dec_input.value = str(target.dec_degrees)
        target_origin.update(source="stellarium", type="", mag=None)
        _update_keep_visibility()
        stellarium_status.set_text(t("prog_stellarium_fetched", name=target.target_name))
        stellarium_status.classes(replace="text-xs text-green-700")
        _refresh_altitude(open_panel=True)

    def _apply_catalog_entry(entry: dict) -> None:
        name = short_name(entry)
        target_name_input.value = name
        ra_input.value = f"{entry['ra_hours']:.6f}"
        dec_input.value = f"{entry['dec_deg']:.6f}"
        target_origin.update(source="recent" if entry.get("_recentOnly") else "catalog", type="", mag=None)
        _update_keep_visibility()
        stellarium_status.set_text(t("prog_stellarium_fetched", name=name))
        stellarium_status.classes(replace="text-xs text-green-700")
        _refresh_altitude(open_panel=True)

    # An eclipsing binary's next minimum, as in the program editor
    # (components/program_editor.py, user-requested Oct 2026): the star, the
    # window around its minimum as start / end time, and the filter cutting
    # the infrared (VIS on the D3, IR cut on the D2; the Mini has neither).
    def _apply_minimum(minimum) -> None:
        star = minimum.star
        target_name_input.value = minimum.name
        ra_input.value = f"{float(star['ra_hours']):.6f}"
        dec_input.value = f"{float(star['dec_deg']):.6f}"
        target_origin.update(source="variable-star", type="Variable Star", mag=star.get("mag"))
        _update_keep_visibility()
        stellarium_status.set_text(t("prog_stellarium_fetched", name=minimum.name))
        stellarium_status.classes(replace="text-xs text-green-700")
        _apply_slot(minimum.window_start, minimum.window_end)
        _refresh_altitude(open_panel=True)
        photometry_filter = {"3": "VIS Filter", "2": "IR_CUT"}.get(dwarf_type)
        if photometry_filter in _ir_filter_names(dwarf_type):
            filter_input.value = photometry_filter
            ui.notify(t("eb_filter_set", name=photometry_filter))
        ui.notify(t("eb_exposure_hint"), type="info", multi_line=True, timeout=12000)

    ui.add_css(".icon-beside .q-btn__content { flex-wrap: nowrap; text-align: left; }")
    with ui.row().classes("gap-2"):
        ui.button(
            t("prog_get_from_stellarium"), icon="explore", on_click=_fetch_from_stellarium
        ).props("flat dense").classes("icon-beside")
        ui.button(
            t("prog_pick_from_catalog"),
            icon="menu_book",
            on_click=lambda: open_catalog_dialog(session, _apply_catalog_entry, _current_night, tz=user_tz),
        ).props("flat dense").classes("icon-beside")
        # Shown once turned on from the Programs page's top-right button
        ui.button(
            t("prog_pick_eclipse"),
            icon="contrast",
            on_click=lambda: open_minima_dialog(session, _apply_minimum, _current_night, tz=user_tz),
        ).props("flat dense").classes("icon-beside").bind_visibility_from(eclipsing_feature, "enabled")

    # A target from Stellarium, typed in, a variable star or a recent one is
    # kept in "my objects" when the task is added, if ticked (the choice
    # remembered) - hidden for a catalog object, kept already.
    keep_cb = ui.checkbox(
        t("prog_keep_my_objects"), value=bool(app.storage.general.get("keep_my_objects", False))
    ).props("dense").classes("text-sm").tooltip(t("prog_keep_my_objects_hint"))

    def _update_keep_visibility() -> None:
        keep_cb.set_visibility(target_origin["source"] != "catalog")

    def _on_target_typed(_e=None) -> None:
        target_origin.update(source="manual", type="", mag=None)
        _update_keep_visibility()

    target_name_input.on_value_change(_on_target_typed)

    # Altitude over the night + best slot, in the DEVICE's timezone like
    # every other time on this form. Targets already in the list are
    # drawn on the chart so the next one can be fitted around them.
    def _current_target() -> tuple[float, float] | None:
        try:
            ra, dec = float(ra_input.value), float(dec_input.value)
        except (TypeError, ValueError):
            return None
        return (ra % 24, dec) if -90 <= dec <= 90 else None

    def _current_night() -> datetime:
        return night_of(date_input.value, start_time_input.value)

    def _apply_slot(start: datetime, end: datetime | None) -> None:
        # A start already past becomes now + 5 min (device time)
        start = earliest_start(start, datetime.now(user_tz).replace(tzinfo=None))
        if end is not None and start >= end:
            ui.notify(t("planner_slot_over", end=f"{end:%H:%M}"), type="warning")
            return
        date_input.value = start.strftime("%Y-%m-%d")
        start_time_input.value = start.strftime("%H:%M")
        if end is not None:
            end_time_input.value = end.strftime("%H:%M")
            ui.notify(t("planner_slot_applied", start=f"{start:%H:%M}", end=f"{end:%H:%M}"))
        else:
            ui.notify(t("planner_start_applied", start=f"{start:%Y-%m-%d %H:%M}"))

    def _busy_windows() -> list[tuple[datetime, datetime, str]]:
        windows = []
        for tk in tasks:
            try:
                start, end = _task_window(tk)
            except (KeyError, ValueError):
                continue
            windows.append((start, end, tk["name"]))
        return windows + _device_windows()

    altitude_panel, _refresh_altitude_chart = build_altitude_panel(
        session,
        get_target=_current_target,
        get_night=_current_night,
        apply_slot=_apply_slot,
        tz=user_tz,
        get_busy=_busy_windows,
    )

    def _refresh_altitude(open_panel: bool = False) -> None:
        _refresh_altitude_chart()
        if open_panel and _current_target() is not None:
            altitude_panel.open()

    for field in (ra_input, dec_input, date_input, start_time_input):
        field.on_value_change(lambda _e: _refresh_altitude())

    with ui.row().classes("w-full gap-2"):
        exposure_input = ui.select(_exposure_names("tele", dwarf_type), value=draft["shutterName"], label=t("prog_exposure")).classes("flex-1")
        gain_min, gain_max = _gain_range("tele", "", session.dwarf_uid)
        gain_input = ui.number(t("prog_gain"), value=int(draft["gainName"]), min=gain_min, max=gain_max, step=_GAIN_STEP).classes("flex-1")
        filter_input = ui.select(_ir_filter_names(dwarf_type), value=draft["filterModeName"], label=t("ir_filter")).classes("flex-1")

    mosaic_cb = ui.checkbox(t("prog_mosaic"), value=False)
    with ui.row().classes("w-full gap-2") as mosaic_fields:
        h_scale_input = ui.number(t("prog_framing_x"), value=1.0, min=1.0, max=1.8, step=0.1, format="%.1f").classes("flex-1")
        v_scale_input = ui.number(t("prog_framing_y"), value=1.0, min=1.0, max=1.8, step=0.1, format="%.1f").classes("flex-1")
    mosaic_fields.set_visibility(False)
    mosaic_cb.on_value_change(lambda e: mosaic_fields.set_visibility(e.value))

    task_list_container = ui.column().classes("w-full gap-1")
    add_status_label = ui.label("").classes("text-xs text-red-700")

    def _render_task_list() -> None:
        _refresh_altitude()
        task_list_container.clear()
        with task_list_container:
            if not tasks:
                ui.label(t("sched_no_targets")).classes("text-xs text-grey-6")
                return
            for i, tk in enumerate(tasks):
                with ui.row().classes("w-full items-center gap-2 q-pa-xs").style("border-bottom: 1px solid #4442"):
                    label = f"{i + 1}. {tk['name']} — {tk['date']} {tk['startTime']} ({tk['durationMin']}min) — {tk['shutterName']}s @ {tk['gainName']}, {tk['filterModeName']}"
                    if tk["mosaic"]:
                        label += f" [mosaic {tk['horizontalScale']:.1f}x{tk['verticalScale']:.1f}]"
                    ui.label(label).classes("text-xs flex-1")
                    ui.button(icon="delete", on_click=lambda _, idx=i: _remove_task(idx)).props("flat dense round size=sm color=negative")

    def _remove_task(idx: int) -> None:
        tasks.pop(idx)
        _render_task_list()

    def _add_task() -> None:
        missing = []
        if not target_name_input.value.strip():
            missing.append(t("prog_target_name"))
        if not ra_input.value or not dec_input.value:
            missing.append(t("sched_ra_dec"))
        if not date_input.value.strip() or not start_time_input.value.strip():
            missing.append(t("sched_start_time"))
        duration = _duration_min(start_time_input.value or "", end_time_input.value or "")
        if duration is None:
            missing.append(t("prog_end_time"))
        if missing:
            add_status_label.set_text(t("prog_missing_fields", fields=", ".join(missing)))
            return
        try:
            ra_val = float(ra_input.value)
            dec_val = float(dec_input.value)
        except (TypeError, ValueError):
            add_status_label.set_text(t("sched_invalid_coords"))
            return

        new_task = {
            "name": target_name_input.value.strip(),
            "ra": ra_val,
            "dec": dec_val,
            "shutterName": exposure_input.value or "",
            "gainName": str(gain_min if gain_input.value is None else clean_gain(gain_input.value, (gain_min, gain_max))),
            "filterModeName": filter_input.value or "",
            "count": 0,
            "mosaic": bool(mosaic_cb.value),
            "horizontalScale": float(h_scale_input.value or 1.0),
            "verticalScale": float(v_scale_input.value or 1.0),
            "date": date_input.value.strip(),
            "startTime": start_time_input.value.strip(),
            "durationMin": duration,
        }
        try:
            conflict = _find_conflict(new_task, tasks)
        except ValueError:
            add_status_label.set_text(t("prog_missing_fields", fields=t("sched_start_time")))
            return
        if conflict is not None:
            add_status_label.set_text(t("sched_task_overlap", name=conflict["name"], gap=TASK_GAP_MIN))
            return
        new_start, new_end = _task_window(new_task)
        gap = timedelta(minutes=TASK_GAP_MIN)
        for start, end, name in _device_windows():
            if new_start < end + gap and start < new_end + gap:
                add_status_label.set_text(t(
                    "sched_task_overlap_device", name=name, start=f"{start:%H:%M}", end=f"{end:%H:%M}", gap=TASK_GAP_MIN
                ))
                return
        keep_note = ""
        if keep_cb.visible:
            app.storage.general["keep_my_objects"] = bool(keep_cb.value)
            if keep_cb.value:
                from components import catalog_add_on
                try:
                    added, kept_name = catalog_add_on.add_target(
                        new_task["name"], ra_val, dec_val, target_origin["source"],
                        type_name=target_origin["type"], magnitude=target_origin["mag"])
                    keep_note = t("my_objects_added" if added else "my_objects_known", name=kept_name)
                except (OSError, ValueError, TypeError) as e:
                    keep_note = t("my_objects_not_saved", error=e)
        if keep_note:
            ui.notify(keep_note)
        tasks.append(new_task)
        tasks.sort(key=lambda tk: _task_window(tk)[0])
        # Pre-fill the next free slot: the next target usually follows
        # this one the same night.
        _set_next_free_slot(after=_task_window(new_task)[1])
        add_status_label.set_text("")
        target_name_input.value = ""
        ra_input.value = ""
        dec_input.value = ""
        stellarium_status.set_text("")
        _render_task_list()

    # Default slot: now + 5 min, after the tasks already on the Dwarf
    _set_next_free_slot()

    ui.button(t("sched_add_to_schedule"), icon="add", on_click=_add_task).props("flat")

    ui.label(t("sched_targets_label")).classes("text-sm text-grey-6 mt-2")
    _render_task_list()

    sync_status_label = ui.label("").classes("text-sm")

    def _dwarf_ids(n_tasks: int) -> tuple[str, list[str]]:
        """Schedule id + one id per task, in the official app's format
        (device dump, Oct 2026): every id is the SAME UUID followed by a
        millisecond timestamp - "<uuid><ms>.Android" for the schedule,
        "<uuid><ms>" (no suffix) for each task, with a distinct timestamp
        for each one so no id ever repeats."""
        raw_uuid = str(uuid.uuid4())
        ts_ms = int(time.time() * 1000)
        schedule_id = f"{raw_uuid}{ts_ms}.Android"
        task_ids = [f"{raw_uuid}{ts_ms + 1 + i}" for i in range(n_tasks)]
        return schedule_id, task_ids

    def _build_wire_tasks(task_ids: list[str]) -> list[dict]:
        wire_tasks = []
        for tk, task_id in zip(tasks, task_ids):
            # 1. Parsing locale hour from timezone
            local_dt = datetime.strptime(
                f"{tk['date']} {tk['startTime']}", "%Y-%m-%d %H:%M"
            ).replace(tzinfo=user_tz)

            # 2. Convert to UTC 
            utc_dt = local_dt.astimezone(timezone.utc)

            # 3. Timestamp Unix POSIX (10 digits)
            start_s = int(utc_dt.timestamp())
            # Whole minutes only: the device rejects any other duration
            # with CODE_SHOOTING_SCHEDULE_INVALID_SHOOTING_DURATION (-16301).
            end_s = start_s + int(tk["durationMin"]) * 60
            log.debug(
                f"Saisie locale ({user_tz}): {local_dt.strftime('%Y-%m-%d %H:%M %Z')} "
                f"-> UTC: {utc_dt.strftime('%Y-%m-%d %H:%M %Z')} (start_s: {start_s})"
            )

            is_mosaic = tk["mosaic"] and not (
                tk["horizontalScale"] == 1.0 and tk["verticalScale"] == 1.0
            )

            wire_tasks.append({
                "name": tk["name"],
                "wellknownName": tk["name"],
                "ra": tk["ra"],
                "dec": tk["dec"],
                "startTime": start_s,
                "endTime": end_s,
                "shutterName": tk["shutterName"],
                "gainName": tk["gainName"],
                "filterModeName": tk["filterModeName"],
                "count": 0,  
                "stacked": 0,
                "rotation": -1,
                "isMosaicMode": is_mosaic,
                "horizontalScale": int(round(tk["horizontalScale"] * 100))
                if is_mosaic
                else 100,
                "verticalScale": int(round(tk["verticalScale"] * 100))
                if is_mosaic
                else 100,
               "schedule_task_id": task_id,
               "createFrom": 2,
            })
        return wire_tasks

    async def _handle_sync() -> None:
        if not tasks:
            sync_status_label.set_text(t("sched_no_targets"))
            sync_status_label.classes(replace="text-sm text-red-700")
            return

        schedule_id, task_ids = _dwarf_ids(len(tasks))
        wire_tasks = _build_wire_tasks(task_ids)
        starts = [tk["startTime"] for tk in wire_tasks]
        ends = [tk["endTime"] for tk in wire_tasks]
        log.debug(f"_handle_sync: starts {starts} ends {ends}")
        # TIME WINDOW (device-confirmed Oct 2026): the Dwarf only accepts
        # a schedule synced less than 12 h before its start (-16308 CODE_
        # SHOOTING_SCHEDULE_START_TIME_TOO_FAR otherwise). A window that
        # has already ended is refused here; one starting further out is
        # NOT an error anymore - it's stored as pending and synced
        # automatically once in range (scheduler_loop.check_pending_
        # schedules()).
        now_s = int(datetime.now(timezone.utc).timestamp())
        if max(ends) <= now_s or min(starts) + 12 * 3600 < now_s:
            sync_status_label.set_text(t("sched_stale"))
            sync_status_label.classes(replace="text-sm text-red-700")
            return

        schedule = {
            "scheduleId": schedule_id,
            "scheduleName": schedule_name_input.value.strip() or "Schedule",
            "startTime": min(starts),
            "endTime": max(ends),
            "lock": 0,
            "password": "",
            "paramsMode": 0,
            "params": {
                "longitude": session.config.longitude,
                "latitude": session.config.latitude,
                # No city-name field existed at all on DwarfConfig until
                # user-requested (Sep 2026) - now set in Settings, read
                "cityName": session.config.city_name or "",
                "focusMode": 0,
            },
            "shooting_tasks": wire_tasks,
        }
        log.debug(f"Native schedule: {schedule}")
        if pending_schedules.is_too_early(schedule):
            schedule["autoSync"] = True
            replaced = pending_schedules.get_pending(dwarf_uid) is not None
            pending_schedules.set_pending(dwarf_uid, schedule)
            opens_at = datetime.fromtimestamp(pending_schedules.sync_opens_at(schedule), user_tz)
            msg = t("sched_deferred", time=f"{opens_at:%Y-%m-%d %H:%M}")
            if replaced:
                msg += " " + t("sched_deferred_replaced")
            sync_status_label.set_text(msg)
            sync_status_label.classes(replace="text-sm text-amber-8")
            tasks.clear()
            _render_task_list()
            return
        if not connection_health.try_acquire_command_slot(dwarf_uid, caller="schedule_editor.sync"):
            sync_status_label.set_text(t("device_busy"))
            sync_status_label.classes(replace="text-sm text-red-700")
            return
        sync_status_label.set_text(t("sched_syncing"))
        sync_status_label.classes(replace="text-sm text-grey-6")
        try:
            ok = await run.io_bound(perform_sync_shooting_schedule, schedule, session=session)
        finally:
            connection_health.release_command_slot(dwarf_uid)

        if ok:
            sync_status_label.set_text(t("sched_synced"))
            sync_status_label.classes(replace="text-sm text-green-700")
            tasks.clear()
            _render_task_list()
            # Show it in the "already on the Dwarf" reminder right away
            await _refresh_device_schedules()
        else:
            sync_status_label.set_text(t("sched_sync_failed"))
            sync_status_label.classes(replace="text-sm text-red-700")

    ui.button(t("sched_sync"), icon="cloud_upload", on_click=_handle_sync).props("color=primary")
