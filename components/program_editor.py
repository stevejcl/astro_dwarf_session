"""Program editor - builds/edits the exact JSON schema produced by
astro_dwarf_session's own tabs/create_session.py (save_to_json()),
verified against that source rather than guessed. Saving writes into
the SAME per-device ToDo directory astro_dwarf_scheduler.py's
check_and_execute_commands() actually scans (see
components/session_dirs.py) - a program saved here is picked up and run
exactly like one created from the legacy Tkinter "Create Session" tab.

SCOPE: covers create-from-blank and edit-existing (load an uploaded/
selected JSON file, prefill every field, save back either as a new
file or overwriting the original) - not a from-scratch reinvention of
the schema, a faithful port of the existing one to NiceGUI widgets."""
from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timedelta

from nicegui import app, run, ui

from components.coords import parse_dec_degrees, parse_ra_hours
from components.camera_settings import (
    _exposure_names,
    _gain_range,
    clean_gain,
    _GAIN_STEP,
    _ir_filter_index_by_name,
    _ir_filter_names,
    _ir_filter_table,
)
from components.datetime_picker import date_picker_input, time_picker_input
from components.current_activity import program_target
from components import end_of_night
from components.i18n import t
from components.json_files import write_json_atomic
from components.session_dirs import ensure_dirs
from components.site_time import site_now, site_tz
from components.dso_catalog import (
    describe as describe_catalog_entry,
    parse_dec_degrees,
    parse_ra_hours,
    short_name,
)
from components.eclipsing_binaries import describe as describe_minimum, feature as eclipsing_feature
from components.eclipsing_planner import open_minima_dialog
from components.stellarium import get_target_from_stellarium
from components.target_planner import build_altitude_panel, earliest_start, night_of, open_catalog_dialog
from dwarf_python_api.get_config_data import config_to_dwarf_id_str

_SOLAR_TARGETS = ["", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn", "Uranus", "Neptune", "Sun"]


def _blank_program(config=None) -> dict:
    """Mirrors save_to_json()'s own "data" dict shape exactly, with
    generic wait_before/wait_after (0) and empty/default values -
    astro_dwarf_session's own form reuses ONE wait_before/wait_after
    pair across eq_solving/auto_focus/infinite_focus/calibration, so
    this editor does too. config: the Dwarf's config - defaults are in
    its SITE time (components/site_time.py), the scheduler's clock."""
    now = site_now(config)
    return {
        "command": {
            "id_command": {
                "uuid": f"{uuid.uuid4()}-00001",
                "description": "",
                "date": now.strftime("%Y-%m-%d"),
                "time": (now + timedelta(minutes=5)).strftime("%H:%M:%S"),
                "process": "wait",
                "max_retries": 3,
                "result": False,
                "message": "",
                "nb_try": 1,
            },
            "eq_solving": {"do_action": False, "wait_before": 0, "wait_after": 0},
            "auto_focus": {"do_action": False, "wait_before": 0, "wait_after": 0},
            "infinite_focus": {"do_action": False, "wait_before": 0, "wait_after": 0},
            "calibration": {"do_action": False, "wait_before": 0, "wait_after": 0},
            "goto_solar": {"do_action": False, "target": "", "wait_after": 0},
            "goto_manual": {
                "do_action": False,
                "target": "",
                "ra_coord": "",
                "dec_coord": "",
                "wait_after": 10,
            },
            "setup_camera": {
                "do_action": True,
                "exposure": "15",
                "gain": "80",
                "binning": "0",
                "ircut": "1",
                "count": "20",
                "wait_after": 30,
                "end_time": "",
            },
            "setup_wide_camera": {
                "do_action": False,
                "exposure": "10",
                "gain": "90",
                "count": "10",
                "wait_after": 30,
                "end_time": "",
            },
        }
    }


def _refresh_past_date(program: dict, config) -> bool:
    """An existing program opened with its date/time already past (a result
    reopened to capture its target again): the date moves to the next
    occurrence of its time, the time is kept (user-reported Oct 2026: the
    old date went unnoticed, the program ran at once, and a resume after a
    network drop then took the old date's end time). True when changed."""
    id_command = program["command"].setdefault("id_command", {})
    try:
        when = datetime.strptime(f"{id_command.get('date', '')} {id_command.get('time', '')}", "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    now = site_now(config).replace(tzinfo=None)
    if when > now:
        return False
    when = now.replace(hour=when.hour, minute=when.minute, second=when.second, microsecond=0)
    if when <= now:
        when += timedelta(days=1)
    id_command["date"] = when.strftime("%Y-%m-%d")
    return True


def _filename_for(program: dict) -> str:
    id_command = program["command"]["id_command"]
    date = id_command.get("date", "")
    time_str = id_command.get("time", "").replace(":", "-")
    target = program_target(program) or "session"
    safe_target = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(target))
    return f"{date}-{time_str}-{safe_target}.json"


def build_program_editor(session, *, initial_program: dict | None = None, on_saved=None) -> None:
    """initial_program: load an existing script's dict for editing (None
    = blank template). on_saved(filepath): called after a successful
    save, e.g. to refresh a scripts list."""
    program = json.loads(json.dumps(initial_program)) if initial_program else _blank_program(session.config)
    cmd = program["command"]
    date_refreshed = bool(initial_program) and _refresh_past_date(program, session.config)

    # Wrapped in a card (user-reported Sep 2026, native-window
    # screenshot: "couleur identique" - this whole editor was a flat
    # form directly on the page's own tinted background, with zero
    # ui.card() anywhere in this file, unlike the rest of the app's
    # white/raised-panel look - most visible in the native window,
    # where there's no browser chrome around the content to hint at a
    # boundary either). Combined `with A(), B():` so the card wraps the
    # WHOLE existing column without re-indenting its entire body below.
    with ui.card().classes("w-full p-4"), ui.column().classes("w-full gap-3"):
        description = ui.input(t("prog_description"), value=cmd["id_command"]["description"]).classes("w-full")

        with ui.row().classes("w-full gap-2 flex-wrap"):
            date_input = date_picker_input(t("prog_date"), cmd["id_command"]["date"]).classes("flex-1 min-w-[140px]")
            if date_refreshed:
                ui.notify(t("prog_date_refreshed", date=cmd["id_command"]["date"]), type="info")
            time_input = time_picker_input(
                t("prog_time"), cmd["id_command"]["time"], with_seconds=True
            ).classes("flex-1 min-w-[140px]")
            retries_input = ui.number(
                t("prog_max_retries"), value=cmd["id_command"]["max_retries"], min=1, max=10
            ).classes("w-32")

        with ui.row().classes("w-full gap-2"):
            wait_before_input = ui.number(t("prog_wait_before"), value=cmd["auto_focus"]["wait_before"], min=0).classes("flex-1")
            wait_after_input = ui.number(t("prog_wait_after"), value=cmd["auto_focus"]["wait_after"], min=0).classes("flex-1")

        # Start position and what follows the session (components/end_of_night.py)
        end_session = cmd["id_command"].get("end_session") or {}
        exit_default = end_of_night.get_settings(session.dwarf_uid)["exit"]
        with ui.row().classes("w-full gap-x-4 gap-y-1 items-center flex-wrap"):
            start_position_select = ui.select(
                {end_of_night.START_NONE: t("prog_start_none"), end_of_night.START_SAVED: t("prog_start_saved"),
                 end_of_night.START_POLAR: t("prog_start_polar")},
                value=cmd["id_command"].get("start_position") or end_of_night.START_NONE,
                label=t("prog_start_position"),
            ).classes("min-w-56")
            ui.icon("info").classes("text-grey-6").tooltip(t("prog_start_position_hint"))
        with ui.row().classes("w-full gap-x-4 gap-y-1 items-center flex-wrap"):
            exit_mode_select = ui.select(
                {end_of_night.OVERRIDE_DEFAULT: t("prog_exit_default"), end_of_night.OVERRIDE_ON: t("prog_exit_on"),
                 end_of_night.OVERRIDE_OFF: t("prog_exit_off")},
                value=end_session.get("mode") or end_of_night.OVERRIDE_DEFAULT,
                label=t("prog_exit_label"),
            ).classes("min-w-56")
            exit_after_input = ui.number(
                t("eon_after_min"), value=end_session.get("after_min", exit_default["after_min"]),
                min=0, max=240, step=1, format="%d",
            ).classes("w-28")
            exit_stop_cb = ui.checkbox(t("eon_stop_tracking"),
                                       value=bool(end_session.get("stop_tracking", exit_default["stop_tracking"])))
            ui.icon("info").classes("text-grey-6").tooltip(t("prog_exit_hint"))
            for element in (exit_after_input, exit_stop_cb):
                element.bind_visibility_from(exit_mode_select, "value", value=end_of_night.OVERRIDE_ON)

        ui.label(t("prog_actions")).classes("text-sm text-grey-6 mt-2")
        with ui.row().classes("w-full justify-between gap-4"):
            auto_focus_cb = ui.checkbox(t("prog_auto_focus"), value=cmd["auto_focus"]["do_action"])
            infinite_focus_cb = ui.checkbox(t("prog_infinite_focus"), value=cmd["infinite_focus"]["do_action"])
            eq_solving_cb = ui.checkbox(t("prog_eq_solving"), value=cmd["eq_solving"]["do_action"])
            calibration_cb = ui.checkbox(t("prog_calibration"), value=cmd["calibration"]["do_action"])

        # auto_focus / infinite_focus are mutually exclusive in the
        # original form (one autofocus method OR the other) - enforced
        # here the same way.
        def _on_auto_focus_change(e) -> None:
            if e.value:
                infinite_focus_cb.set_value(False)

        def _on_infinite_focus_change(e) -> None:
            if e.value:
                auto_focus_cb.set_value(False)

        auto_focus_cb.on_value_change(_on_auto_focus_change)
        infinite_focus_cb.on_value_change(_on_infinite_focus_change)

        ui.label(t("prog_goto")).classes("text-sm text-grey-6 mt-2")
        goto_mode = ui.radio(
            {"none": t("prog_goto_none"), "solar": t("prog_goto_solar"), "manual": t("prog_goto_manual")},
            value=(
                "solar" if cmd["goto_solar"]["do_action"]
                else "manual" if cmd["goto_manual"]["do_action"]
                else "none"
            ),
        ).props("inline")

        with ui.column().classes("w-full gap-2") as solar_section:
            solar_target = ui.select(_SOLAR_TARGETS, value=cmd["goto_solar"]["target"], label=t("prog_solar_target")).classes("w-full")

        with ui.column().classes("w-full gap-2") as manual_section:
            # min-w on the name: on a phone it wraps onto its own full-width line
            # instead of being squeezed to a few characters; RA/Dec (~9 chars each)
            # stay together on the next line.
            with ui.row().classes("w-full gap-2 flex-wrap"):
                manual_target = ui.input(t("prog_target_name"), value=cmd["goto_manual"]["target"]).classes("flex-1 min-w-[240px]")
                with ui.row().classes("gap-2 no-wrap"):  # RA/Dec wrap together
                    # Decimal or sexagesimal ("18h 13m 40.3s", "-17° 36' 06\"", "18:13:40"...),
                    # saved as decimal hours / degrees (components/coords.py)
                    ra_input = ui.input(
                        t("prog_ra"), value=str(cmd["goto_manual"]["ra_coord"] or ""),
                        validation={t("prog_ra_invalid"): lambda v: not v or parse_ra_hours(v) is not None},
                    ).classes("w-36").tooltip(t("prog_ra_hint"))
                    dec_input = ui.input(
                        t("prog_dec"), value=str(cmd["goto_manual"]["dec_coord"] or ""),
                        validation={t("prog_dec_invalid"): lambda v: not v or parse_dec_degrees(v) is not None},
                    ).classes("w-36").tooltip(t("prog_dec_hint"))

            stellarium_status = ui.label("").classes("text-xs")
            # Where the target came from: "catalog" (already kept), else it can
            # be kept in "my objects" on save (user-requested Oct 2026, #162)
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
                manual_target.value = target.target_name
                ra_input.value = target.ra_hours
                dec_input.value = str(target.dec_degrees)
                description.value = target.description
                goto_mode.value = "manual"
                target_origin.update(source="stellarium", type="", mag=None)
                _update_goto_visibility()
                stellarium_status.set_text(t("prog_stellarium_fetched", name=target.target_name))
                stellarium_status.classes(replace="text-xs text-green-700")
                _refresh_altitude(open_panel=True)

            # Second target source next to Stellarium (user-requested Oct
            # 2026): the DSO catalog shared with Dwarfium Scope Archive -
            # see components/dso_catalog.py for where it's read from.
            def _apply_catalog_entry(entry: dict) -> None:
                name = short_name(entry)
                manual_target.value = name
                ra_input.value = f"{entry['ra_hours']:.6f}"
                dec_input.value = f"{entry['dec_deg']:.6f}"
                description.value = describe_catalog_entry(entry)
                goto_mode.value = "manual"
                target_origin.update(source="recent" if entry.get("_recentOnly") else "catalog", type="", mag=None)
                _update_goto_visibility()
                stellarium_status.set_text(t("prog_stellarium_fetched", name=name))
                stellarium_status.classes(replace="text-xs text-green-700")
                _refresh_altitude(open_panel=True)

            # An eclipsing binary's next minimum (user-requested Oct 2026,
            # components/eclipsing_binaries.py): the star, and the window
            # around its minimum as start / end time - measured afterwards
            # in Siril or AstroImageJ.
            def _apply_minimum(minimum) -> None:
                star = minimum.star
                manual_target.value = minimum.name
                ra_input.value = f"{float(star['ra_hours']):.6f}"
                dec_input.value = f"{float(star['dec_deg']):.6f}"
                description.value = describe_minimum(minimum)
                goto_mode.value = "manual"
                target_origin.update(source="variable-star", type="Variable Star", mag=star.get("mag"))
                _update_goto_visibility()
                if camera_choice.value == "none":
                    camera_choice.value = "tele"
                stellarium_status.set_text(t("prog_stellarium_fetched", name=minimum.name))
                stellarium_status.classes(replace="text-xs text-green-700")
                _apply_slot(minimum.window_start, minimum.window_end)
                _refresh_altitude(open_panel=True)
                # The filter cutting the infrared, which the sensor's green
                # pixels let through a bit (user-confirmed Oct 2026: VIS on the
                # D3, IR cut on the D2); the Mini has neither
                photometry_filter = {"3": "VIS Filter", "2": "IR_CUT"}.get(dwarf_type)
                if photometry_filter in _ir_filter_names(dwarf_type):
                    ir_filter_input.value = photometry_filter
                    ui.notify(t("eb_filter_set", name=photometry_filter))
                ui.notify(t("eb_exposure_hint"), type="info", multi_line=True, timeout=12000)

            # On a phone the icon stays left of its text, which wraps beside
            # it (user-reported Oct 2026: the variable star button's text
            # under its icon - longer still in French)
            ui.add_css(".icon-beside .q-btn__content { flex-wrap: nowrap; text-align: left; }")
            with ui.row().classes("gap-2"):
                ui.button(
                    t("prog_get_from_stellarium"), icon="explore", on_click=_fetch_from_stellarium
                ).props("flat dense").classes("icon-beside")
                ui.button(
                    t("prog_pick_from_catalog"),
                    icon="menu_book",
                    on_click=lambda: open_catalog_dialog(
                        session, _apply_catalog_entry, _current_night, tz=site_tz(session.config)
                    ),
                ).props("flat dense").classes("icon-beside")
                # Shown once turned on from the Programs page's top-right button
                ui.button(
                    t("prog_pick_eclipse"),
                    icon="contrast",
                    on_click=lambda: open_minima_dialog(
                        session, _apply_minimum, _current_night, tz=site_tz(session.config)
                    ),
                ).props("flat dense").classes("icon-beside").bind_visibility_from(eclipsing_feature, "enabled")

            # A target from Stellarium, typed in, a variable star or a recent
            # one: kept in "my objects" on save if ticked (the choice
            # remembered) - not shown for a catalog object, kept already
            keep_cb = ui.checkbox(
                t("prog_keep_my_objects"), value=bool(app.storage.general.get("keep_my_objects", False))
            ).props("dense").classes("text-sm").tooltip(t("prog_keep_my_objects_hint"))

            def _on_target_typed(_e=None) -> None:
                target_origin.update(source="manual", type="", mag=None)
                keep_cb.set_visibility(True)

            manual_target.on_value_change(_on_target_typed)
            # An edited program whose target the catalog has: nothing to keep
            from components.catalog_add_on import known_object
            if cmd["goto_manual"].get("target") and known_object(
                    cmd["goto_manual"]["target"], cmd["goto_manual"].get("ra_coord"), cmd["goto_manual"].get("dec_coord")):
                target_origin["source"] = "catalog"

            # Altitude over the night + best slot (user-requested Oct
            # 2026: "voir sa hauteur dans le ciel pour choisir le
            # meilleur creneau"). end_time_input is created further down
            # - fine, _apply_slot() only runs on a later click.
            def _current_target() -> tuple[float, float] | None:
                ra_text = str(ra_input.value or "").strip()
                dec_text = str(dec_input.value or "").strip()
                if not ra_text or not dec_text:
                    return None
                try:
                    ra = float(ra_text)
                except ValueError:
                    ra = parse_ra_hours(ra_text)
                try:
                    dec = float(dec_text)
                except ValueError:
                    dec = parse_dec_degrees(dec_text)
                if ra is None or dec is None or not -90 <= dec <= 90:
                    return None
                return ra % 24, dec

            def _current_night() -> datetime:
                return night_of(date_input.value, time_input.value)

            def _apply_slot(start: datetime, end: datetime | None) -> None:
                # A start already past becomes now + 5 min (site time)
                start = earliest_start(start, site_now(session.config))
                if end is not None and start >= end:
                    ui.notify(t("planner_slot_over", end=f"{end:%H:%M}"), type="warning")
                    return
                date_input.value = start.strftime("%Y-%m-%d")
                time_input.value = start.strftime("%H:%M:%S")
                if end is None:
                    ui.notify(t("planner_start_applied", start=f"{start:%Y-%m-%d %H:%M}"))
                    return
                end_time_input.value = end.strftime("%H:%M")
                # Image count filling the slot (user-reported Oct 2026: it
                # stayed at the default 20, so the program stopped long
                # before the chosen end time)
                count = _count_for_duration((end - start).total_seconds())
                if count is None:
                    ui.notify(t("planner_slot_applied", start=f"{start:%H:%M}", end=f"{end:%H:%M}"))
                    return
                _set_total_count(count)
                ui.notify(t("planner_slot_applied_count", start=f"{start:%H:%M}", end=f"{end:%H:%M}",
                            count=int(count_input.value or 0)))

            altitude_panel, _refresh_altitude_chart = build_altitude_panel(
                session,
                get_target=_current_target,
                get_night=_current_night,
                apply_slot=_apply_slot,
                tz=site_tz(session.config),
            )

            def _refresh_altitude(open_panel: bool = False) -> None:
                _refresh_altitude_chart()
                if open_panel and _current_target() is not None:
                    altitude_panel.open()

            ra_input.on_value_change(lambda _: _refresh_altitude())
            dec_input.on_value_change(lambda _: _refresh_altitude())
            date_input.on_value_change(lambda _: _refresh_altitude())
            time_input.on_value_change(lambda _: _refresh_altitude())
            _refresh_altitude()

        wait_after_target_input = ui.number(
            t("prog_wait_after_target"), value=cmd["goto_solar"]["wait_after"], min=0
        ).classes("w-full")

        def _update_goto_visibility() -> None:
            solar_section.set_visibility(goto_mode.value == "solar")
            manual_section.set_visibility(goto_mode.value == "manual")
            keep_cb.set_visibility(target_origin["source"] != "catalog")

        goto_mode.on_value_change(lambda _: _update_goto_visibility())
        _update_goto_visibility()

        ui.label(t("prog_camera")).classes("text-sm text-grey-6 mt-2")
        _initial_camera = (
            "wide" if cmd["setup_wide_camera"]["do_action"]
            else "tele" if cmd["setup_camera"]["do_action"]
            else "none"
        )
        camera_choice = ui.radio(
            {"none": t("prog_camera_none"), "tele": t("camera_tele"), "wide": t("camera_wide")},
            value=_initial_camera,
        ).props("inline").classes("gap-6")

        # Cross-device import validation (point B): a program authored
        # for a different Dwarf model can carry an exposure/gain value
        # that doesn't exist / isn't in range on THIS device - e.g. the
        # wide table's 180s step only exists on some models (see
        # camera_settings.py's data_wide_utils dispatch). Rather than
        # silently accepting an invalid value (which would just fail
        # when the program actually runs), the exposure field is a
        # dropdown of THIS device's own valid options - an out-of-range
        # imported value simply won't be pre-selected, and gain is
        # clamped into range with a visible warning either way.
        dwarf_type = config_to_dwarf_id_str(session.config.dwarf_model_id) or "2"
        import_warning_label = ui.label("").classes("text-xs text-amber-700")

        def _exposure_options(camera: str) -> list[str]:
            return _exposure_names(camera, dwarf_type)

        _camera_for_options = _initial_camera if _initial_camera != "none" else "tele"
        _initial_exposure_value = (
            cmd["setup_wide_camera"]["exposure"]
            if _initial_camera == "wide"
            else cmd["setup_camera"]["exposure"]
        )
        _initial_gain_raw = (
            cmd["setup_wide_camera"]["gain"]
            if _initial_camera == "wide"
            else cmd["setup_camera"]["gain"]
        )
        try:
            _initial_gain = int(float(_initial_gain_raw))
        except (TypeError, ValueError):
            _initial_gain = 40

        # IR filter (tele-only, user-requested Sep 2026): the schema's
        # own setup_camera.ircut field already existed and was already
        # read by dwarf_session.py at run time, but this editor never
        # exposed a way to actually CHOOSE it - it just silently carried
        # over whatever was already in a loaded file, defaulting to "0"
        # for a blank template. Stored as the per-model INDEX (string),
        # same convention dwarf_session.py's own IR_val already expects
        # - resolved to/from a NAME here purely for display, using the
        # SAME per-model table as the live camera_settings.py control
        # (not the single global D3-only table perform_set_ir_filter_v3()
        # would otherwise fall back to by name).
        try:
            _initial_ircut_index = int(cmd["setup_camera"].get("ircut", "0") or "0")
        except (TypeError, ValueError):
            _initial_ircut_index = 0
        _initial_ircut_name = next(
            (v["name"] for v in _ir_filter_table(dwarf_type).values if v["index"] == _initial_ircut_index),
            None,
        )

        with ui.row().classes("w-full gap-2") as camera_settings_section:
            exposure_input = ui.select(
                _exposure_options(_camera_for_options),
                value=_initial_exposure_value,
                label=t("prog_exposure"),
            ).classes("flex-1")
            gain_input = ui.number(
                t("prog_gain"),
                value=_initial_gain,
                step=_GAIN_STEP,
            ).classes("flex-1")
            count_input = ui.number(
                t("prog_count"),
                value=int(cmd["setup_wide_camera"]["count"] if cmd["setup_wide_camera"]["do_action"] else cmd["setup_camera"]["count"]),
                min=0,
            ).classes("w-24")
            wait_after_camera_input = ui.number(
                t("prog_wait_after_camera"), value=cmd["setup_camera"]["wait_after"], min=0
            ).classes("w-32")

        # Optional scheduled end time (user-requested Sep 2026): if the
        # image count set above isn't reached by this time, the capture
        # is stopped early (CMD_ASTRO_STOP_CAPTURE_RAW_LIVE_STACKING -
        # see dwarf_session.py's _wait_for_astro_end()) rather than
        # running indefinitely toward a count that won't be reached in
        # the available window. Blank (the default) means unchanged
        # behavior - wait for the full count, however long that takes.
        with ui.row().classes("w-full gap-2 items-center") as end_time_section:
            initial_end_time = (
                cmd["setup_wide_camera"].get("end_time", "")
                if cmd["setup_wide_camera"]["do_action"]
                else cmd["setup_camera"].get("end_time", "")
            )
            end_time_input = time_picker_input(t("prog_end_time"), initial_end_time)
            end_time_input.classes("w-32")
            ui.icon("info").classes("text-grey-5 cursor-help self-center").tooltip(
                t("prog_end_time_hint")
            )
            # Estimated total duration (user-requested Sep 2026: "le
            # temps total estime de la session (nombre images * duree
            # d'exposition)... qui se rafraichit si on modifie le
            # nombre d'expo") - count x exposure, recomputed live on
            # every change to either field below (and to end_time,
            # since which one actually governs depends on both). Never
            # blocks Save - a value it can't parse (only possible if
            # the exposure table's own "name" isn't a plain number or a
            # "num/denom" fraction, which the astro exposure tables
            # never use in practice) just leaves this blank instead of
            # erroring.
            duration_estimate_label = ui.label("").classes("text-xs text-grey-6 self-center")

        def _exposure_seconds() -> float | None:
            """Selected exposure in seconds ("30", "1/2"...), None if unparsable."""
            try:
                return float(exposure_input.value)
            except (TypeError, ValueError):
                try:
                    num, denom = str(exposure_input.value).split("/")
                    return float(num) / float(denom)
                except (TypeError, ValueError, ZeroDivisionError):
                    return None

        def _count_for_duration(seconds: float) -> int | None:
            """Number of exposures fitting in `seconds` (at least 1)."""
            exposure_seconds = _exposure_seconds()
            if not exposure_seconds or exposure_seconds <= 0:
                return None
            return max(1, int(seconds // exposure_seconds))

        def _update_duration_estimate() -> None:
            exposure_seconds = _exposure_seconds()
            if exposure_seconds is None:
                duration_estimate_label.set_text("")
                return

            count = int(count_input.value or 0)
            total_seconds = int(exposure_seconds * count)

            hours, remainder = divmod(total_seconds, 3600)
            minutes, seconds = divmod(remainder, 60)
            bits = []
            if hours:
                bits.append(f"{hours}h")
            if hours or minutes:
                bits.append(f"{minutes}min")
            bits.append(f"{seconds}s")
            duration_text = " ".join(bits)

            if end_time_input.value.strip():
                duration_estimate_label.set_text(
                    t("prog_estimated_duration_with_end", duration=duration_text)
                )
            else:
                duration_estimate_label.set_text(t("prog_estimated_duration", duration=duration_text))

        exposure_input.on_value_change(lambda _: _update_duration_estimate())
        count_input.on_value_change(lambda _: _update_duration_estimate())
        end_time_input.on_value_change(lambda _: _update_duration_estimate())
        _update_duration_estimate()

        # With an end time, the count must not be the default 20 left as it
        # is (user-reported Dec 2026): the program would stop after 20
        # images, long before the end time. So the count follows the window
        # - images fitting between the program's start time and the end
        # time - until the user edits the count by hand (then it is
        # deliberate, and left alone). A program opened with an end time
        # already set has a deliberate count. "update:model-value" is the
        # CLIENT's event (a typed value), not fired for the count set from
        # here or by the planner.
        # An upper bound: the goto, calibration and per-frame overhead come
        # out of it - the capture stops at the end time if the count isn't
        # reached (first of the two).
        count_edited_by_hand = [bool((initial_end_time or "").strip())]
        count_input.on("update:model-value", lambda _: count_edited_by_hand.__setitem__(0, True))

        def _fill_count_from_end_time() -> None:
            if count_edited_by_hand[0]:
                return
            end_text = (end_time_input.value or "").strip()
            if not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", end_text):
                return
            try:
                start = datetime.strptime(":".join((time_input.value or "").strip().split(":")[:2]), "%H:%M")
                end = datetime.strptime(end_text, "%H:%M")
            except ValueError:
                return
            seconds = (end - start).total_seconds()
            if seconds == 0:
                return                    # same time: no window (as the native schedule editor)
            if seconds < 0:
                seconds += 24 * 3600      # an end before the start is the next day
            count = _count_for_duration(seconds)
            if count is not None:
                _set_total_count(count)

        end_time_input.on_value_change(lambda _: _fill_count_from_end_time())
        exposure_input.on_value_change(lambda _: _fill_count_from_end_time())
        time_input.on_value_change(lambda _: _fill_count_from_end_time())

        with ui.row().classes("w-full gap-2") as ir_filter_section:
            ir_filter_input = ui.select(
                _ir_filter_names(dwarf_type),
                value=_initial_ircut_name,
                label=t("ir_filter"),
            ).classes("flex-1")

        # Stack binning (user-requested Sep 2026): D3-only, matching the
        # official DWARFLAB app itself - D2 and Mini don't expose this
        # control there either (confirmed by the user, not just an
        # assumption from D2's own observed 150s silent timeout on this
        # command - see dwarf_session.py's own matching gate). Hidden
        # entirely rather than shown-disabled for D2/Mini, since there's
        # nothing meaningful to explain about a control the official
        # app itself doesn't have.
        binning_names = {"0": t("prog_binning_4k"), "1": t("prog_binning_2k")}
        with ui.row().classes("w-full gap-2") as binning_section:
            binning_input = ui.select(
                binning_names,
                value=cmd["setup_camera"].get("binning", "0"),
                label=t("prog_binning"),
            ).classes("flex-1")
        binning_section.set_visibility(dwarf_type == "3")

        # Mosaic (tele-only, user-requested Sep 2026): a sub-section of
        # the tele capture settings - doMosaic off by default (a normal
        # single-target session). framingX/framingY are shown as the
        # REAL scale factor (1.00-1.80, step 0.1) for readability - the
        # API itself takes 100-180 in steps of 10 (multiply by 100),
        # confirmed via dwarf_python_api's own main_v3.py reference
        # tool. Both at 1.00x means nothing to mosaic - same rule as
        # that tool's own option_A17(), enforced again at save time
        # below (_collect_cmd()).
        _mosaic_cmd = cmd["setup_camera"]
        with ui.column().classes("w-full gap-2") as mosaic_section:
            mosaic_cb = ui.checkbox(
                t("prog_mosaic"), value=bool(_mosaic_cmd.get("doMosaic", False))
            )
            with ui.row().classes("w-full gap-2") as mosaic_fields:
                framing_x_input = ui.number(
                    t("prog_framing_x"),
                    value=int(_mosaic_cmd.get("framingX", 100)) / 100,
                    min=1.0,
                    max=1.8,
                    step=0.1,
                    format="%.1f",
                ).classes("flex-1")
                framing_y_input = ui.number(
                    t("prog_framing_y"),
                    value=int(_mosaic_cmd.get("framingY", 100)) / 100,
                    min=1.0,
                    max=1.8,
                    step=0.1,
                    format="%.1f",
                ).classes("flex-1")
                mosaic_count_input = ui.number(
                    t("prog_mosaic_count"),
                    # Falls back to matching count_input's own current
                    # value (not a hardcoded default) when mosaic_count
                    # was never set - user-requested consistency: a
                    # freshly-checked Mosaic at 1.0x/1.0x framing (1
                    # panel) should start showing the SAME total as the
                    # plain session it's replacing, not an arbitrary 45.
                    value=int(_mosaic_cmd.get("mosaic_count") or count_input.value or 1),
                    min=1,
                    max=249,
                ).classes("flex-1")

        def _panel_count(framing_x_pct: int, framing_y_pct: int) -> int:
            """Matches the official DWARFLAB app's own (undisplayed)
            behaviour, per the user's direct inspection of that app:
            2 panels if exactly one axis is extended past 1.0x, 4 if
            both are, 1 if neither (no extra framing at all - a
            "1-panel mosaic" is just a normal single capture, not a
            special case)."""
            x_extended = framing_x_pct != 100
            y_extended = framing_y_pct != 100
            if x_extended and y_extended:
                return 4
            if x_extended or y_extended:
                return 2
            return 1

        def _current_panels() -> int:
            try:
                fx_pct = int(round(float(framing_x_input.value or 1.0) * 100))
                fy_pct = int(round(float(framing_y_input.value or 1.0) * 100))
            except (TypeError, ValueError):
                fx_pct = fy_pct = 100
            return _panel_count(fx_pct, fy_pct)

        def _set_total_count(total: int) -> None:
            """Sets the number of images to take: count_input, or for a
            real mosaic (count locked to panels x per view) the count per
            view."""
            panels = _current_panels() if camera_choice.value == "tele" and mosaic_cb.value else 1
            if panels > 1:
                mosaic_count_input.value = max(1, total // panels)
            else:
                count_input.value = total

        def _sync_mosaic_stack_count() -> None:
            """User-requested (Sep 2026): in the official app, the total
            "subframes to stack" count for a Mosaic session isn't
            separately entered at all - it's silently computed from
            panel_count * count_per_view (mosaic_count) and shown in the
            regular camera stack-count field, without ever explaining
            the multiplication in that app's own interface either. This
            mirrors that.

            The formula is applied UNCONDITIONALLY whenever Mosaic is
            checked (panels=1 for framing 1.0/1.0 is just the formula's
            natural result, not a special case to skip) - so count_input
            stays consistent with mosaic_count even when framing is
            brought back down to 1.0/1.0 rather than being left at a
            stale value from when it was a real multi-panel mosaic.
            Only the EDITABLE/LOCKED state differs: a genuine mosaic
            (panels > 1) locks count_input via .disable() (a real
            NiceGUI element method - a raw "readonly" Quasar prop alone
            did not reliably block the number spinner's +/- arrows in
            testing); at panels == 1 it's not really a mosaic (see
            _collect_cmd()'s own fallback), so it's re-enabled for free
            editing, same as outside Mosaic mode entirely."""
            in_mosaic = camera_choice.value == "tele" and mosaic_cb.value
            if not in_mosaic:
                count_input.enable()
                return
            panels = _current_panels()
            per_view = int(mosaic_count_input.value or 0)
            count_input.value = panels * per_view
            if panels == 1:
                count_input.enable()
            else:
                count_input.disable()

        def _update_mosaic_visibility() -> None:
            is_tele = camera_choice.value == "tele"
            mosaic_section.set_visibility(is_tele)
            mosaic_fields.set_visibility(is_tele and mosaic_cb.value)
            _sync_mosaic_stack_count()

        camera_choice.on_value_change(lambda _: _update_mosaic_visibility())
        mosaic_cb.on_value_change(lambda _: _update_mosaic_visibility())
        framing_x_input.on_value_change(lambda _: _sync_mosaic_stack_count())
        framing_y_input.on_value_change(lambda _: _sync_mosaic_stack_count())
        mosaic_count_input.on_value_change(lambda _: _sync_mosaic_stack_count())
        # A mosaic's count per view typed by hand is deliberate too
        mosaic_count_input.on("update:model-value", lambda _: count_edited_by_hand.__setitem__(0, True))
        _update_mosaic_visibility()

        def _refresh_camera_validation() -> None:
            """Re-runs whenever the camera radio changes: repopulates the
            exposure dropdown for tele vs wide (their valid values
            differ), re-clamps gain into this device's range, and shows
            a warning if the value carried over from a different device/
            camera no longer fits."""
            camera = camera_choice.value if camera_choice.value != "none" else "tele"
            options = _exposure_options(camera)
            warnings = []

            current_exposure = exposure_input.value
            exposure_input.options = options
            if current_exposure in options:
                exposure_input.value = current_exposure
            else:
                exposure_input.value = None
                if current_exposure:
                    warnings.append(
                        t("prog_exposure_not_available", value=current_exposure)
                    )
            exposure_input.update()

            gain_min, gain_max = _gain_range(camera, dwarf_type, session.dwarf_uid)
            # not props("min=..."): text, on which leaving the field failed
            gain_input.min, gain_input.max = gain_min, gain_max
            try:
                current_gain = int(gain_input.value)
            except (TypeError, ValueError):
                current_gain = gain_min
            clamped_gain = max(gain_min, min(gain_max, current_gain))
            # Also snap to the nearest valid step (40, 50, 60...) - a
            # value imported from elsewhere (or hand-edited) might land
            # off-step even after clamping into range.
            snapped_gain = clean_gain(clamped_gain, (gain_min, gain_max))
            if snapped_gain != current_gain:
                warnings.append(
                    t("prog_gain_clamped", value=current_gain, clamped=snapped_gain)
                )
            gain_input.value = snapped_gain

            import_warning_label.set_text(" \u00b7 ".join(warnings))

        def _update_camera_visibility() -> None:
            camera_settings_section.set_visibility(camera_choice.value != "none")
            end_time_section.set_visibility(camera_choice.value != "none")
            # IR filter is TELE ONLY - no wide-camera equivalent command
            # exists at all (see camera_settings.py's own note on this).
            ir_filter_section.set_visibility(camera_choice.value == "tele")
            binning_section.set_visibility(camera_choice.value != "none" and dwarf_type == "3")

        camera_choice.on_value_change(
            lambda _: (_update_camera_visibility(), _refresh_camera_validation())
        )
        _update_camera_visibility()
        _refresh_camera_validation()

        status_label = ui.label("").classes("text-sm")

        def _collect_cmd(require_description: bool = True) -> dict | None:
            """Builds the "command" dict from the CURRENT widget values -
            shared by handle_save() (single program) and the Telescopius
            import button below (used as the TEMPLATE for a whole
            chained sequence). Returns None if required fields are
            missing (status_label is updated with the specifics either
            way).

            require_description=False (Telescopius import only, user-
            reported bug fix Sep 2026): each Telescopius/Mosaic CSV row
            gets its OWN generated description (generate_chained_
            programs() overwrites it per row), so the top-level
            Description field here is only a throwaway TEMPLATE value -
            requiring it to be filled in blocked every CSV import with
            "Please fill in: Description" whenever that field was
            reasonably left blank (there's nothing meaningful to put
            there when every row gets a different one anyway).

            Forces one final _sync_mosaic_stack_count() pass first
            (user-reported Sep 2026): count_input's on_value_change-
            driven sync could lag behind mosaic_count_input/framing
            changes made via the number spinner's +/- arrows rather
            than typed input, and _collect_cmd() reading a stale
            count_input.value would have SAVED the wrong number to the
            file, not just displayed it wrong - a correctness issue, not
            only a cosmetic one. Cheap and idempotent, safe to call
            unconditionally right before reading the fields it touches."""
            _sync_mosaic_stack_count()

            missing = []
            if require_description and not description.value.strip():
                missing.append(t("prog_description"))
            if not date_input.value.strip():
                missing.append(t("prog_date"))
            if not time_input.value.strip():
                missing.append(t("prog_time"))
            if camera_choice.value != "none":
                if not exposure_input.value:
                    missing.append(t("prog_exposure"))
                if gain_input.value is None:
                    missing.append(t("prog_gain"))
            if goto_mode.value == "solar" and not solar_target.value:
                missing.append(t("prog_solar_target"))
            if goto_mode.value == "manual" and not (manual_target.value and ra_input.value and dec_input.value):
                missing.append(t("prog_goto_manual"))
            elif goto_mode.value == "manual" and (
                parse_ra_hours(ra_input.value) is None or parse_dec_degrees(dec_input.value) is None
            ):
                # Unreadable coordinates used to be saved empty, silently
                missing.append(t("prog_goto_coords_invalid"))
            # Optional "end_time" (HH:MM, 24h) - blank is valid (no
            # scheduled early stop at all, the default), so this only
            # rejects a NON-blank value that isn't actually HH:MM -
            # doesn't check it's still in the future, same reasoning as
            # _parse_end_time()'s own docstring in dwarf_session.py (an
            # already-past time is a user mistake handled gracefully at
            # run time, not something worth blocking Save over here).
            if end_time_input.value.strip() and not re.fullmatch(
                r"([01]?\d|2[0-3]):[0-5]\d", end_time_input.value.strip()
            ):
                missing.append(t("prog_end_time"))
            # Mosaic requires a prior goto - confirmed by real testing
            # (Sep 2026): without one, the device rejects the mosaic
            # start with CODE_ASTRO_NEED_GOTO_DSO (-11518). Unlike a
            # plain single-target capture (which the device accepts
            # wherever the telescope happens to be pointed), Mosaic
            # apparently needs a confirmed DSO goto to compute its panel
            # grid around - this isn't optional the way it is for a
            # normal session, so it's a hard validation error here
            # rather than a soft warning.
            # Mosaic requires a prior MANUAL (DSO) goto specifically -
            # confirmed by real testing (Sep 2026): without one, the
            # device rejects the mosaic start with CODE_ASTRO_NEED_GOTO_
            # DSO (-11518) - "DSO" as in Deep Sky Object, i.e. a Solar
            # system target (goto_solar) does NOT satisfy this, only
            # goto_manual does. Mosaic is an Astro-only feature, not
            # applicable to Solar system targets at all.
            if camera_choice.value == "tele" and mosaic_cb.value and goto_mode.value != "manual":
                missing.append(t("prog_mosaic_needs_goto"))
            if missing:
                status_label.set_text(t("prog_missing_fields", fields=", ".join(missing)))
                status_label.classes(replace="text-sm text-red-700")
                return None

            is_wide = camera_choice.value == "wide"
            is_no_camera = camera_choice.value == "none"
            is_tele = camera_choice.value == "tele"
            wait_after_cam = int(wait_after_camera_input.value or 30)

            # Mosaic (tele-only): both framings at 1.00x means nothing
            # to mosaic - same rule dwarf_session.py enforces again at
            # run time (defense in depth, not relied on solely here) -
            # computed here too so a SAVED file already reflects the
            # effective state rather than a stale "requested but
            # ineffective" doMosaic=True.
            framing_x_pct = int(round(float(framing_x_input.value or 1.0) * 100))
            framing_y_pct = int(round(float(framing_y_input.value or 1.0) * 100))
            do_mosaic_effective = (
                is_tele and mosaic_cb.value and not (framing_x_pct == 100 and framing_y_pct == 100)
            )

            def _coord(value: float | None):
                return round(value, 6) if value is not None else ""

            return {
                "id_command": {
                    **cmd["id_command"],
                    "description": description.value.strip(),
                    "date": date_input.value.strip(),
                    "time": time_input.value.strip(),
                    "max_retries": int(retries_input.value or 3),
                    "start_position": start_position_select.value or end_of_night.START_NONE,
                    "end_session": {
                        "mode": exit_mode_select.value or end_of_night.OVERRIDE_DEFAULT,
                        "after_min": int(exit_after_input.value or 0),
                        "stop_tracking": bool(exit_stop_cb.value),
                    },
                },
                "eq_solving": {
                    "do_action": eq_solving_cb.value,
                    "wait_before": int(wait_before_input.value or 0),
                    "wait_after": int(wait_after_input.value or 0),
                },
                "auto_focus": {
                    "do_action": auto_focus_cb.value,
                    "wait_before": int(wait_before_input.value or 0),
                    "wait_after": int(wait_after_input.value or 0),
                },
                "infinite_focus": {
                    "do_action": infinite_focus_cb.value,
                    "wait_before": int(wait_before_input.value or 0),
                    "wait_after": int(wait_after_input.value or 0),
                },
                "calibration": {
                    "do_action": calibration_cb.value,
                    "wait_before": int(wait_before_input.value or 0),
                    "wait_after": int(wait_after_input.value or 0),
                },
                "goto_solar": {
                    "do_action": goto_mode.value == "solar",
                    "target": solar_target.value if goto_mode.value == "solar" else "",
                    "wait_after": int(wait_after_target_input.value or 0),
                },
                "goto_manual": {
                    "do_action": goto_mode.value == "manual",
                    "target": manual_target.value if goto_mode.value == "manual" else "",
                    "ra_coord": _coord(parse_ra_hours(ra_input.value)) if goto_mode.value == "manual" else "",
                    "dec_coord": _coord(parse_dec_degrees(dec_input.value)) if goto_mode.value == "manual" else "",
                    "wait_after": int(wait_after_target_input.value or 0),
                },
                "setup_camera": {
                    "do_action": (not is_wide and not is_no_camera) and int(count_input.value or 0) != 0,
                    "exposure": exposure_input.value or "",
                    "gain": str(clean_gain(gain_input.value, _gain_range("wide" if is_wide else "tele", dwarf_type, session.dwarf_uid))),
                    "binning": binning_input.value if dwarf_type == "3" else cmd["setup_camera"].get("binning", "0"),
                    "ircut": str(_ir_filter_index_by_name(dwarf_type, ir_filter_input.value))
                    if ir_filter_input.value
                    else cmd["setup_camera"].get("ircut", "0"),
                    "count": str(int(count_input.value or 0)),
                    "wait_after": wait_after_cam,
                    "doMosaic": do_mosaic_effective,
                    "framingX": framing_x_pct,
                    "framingY": framing_y_pct,
                    "mosaic_count": int(mosaic_count_input.value or 45),
                    "end_time": end_time_input.value.strip() if not is_wide else cmd["setup_camera"].get("end_time", ""),
                },
                "setup_wide_camera": {
                    "do_action": is_wide and int(count_input.value or 0) != 0,
                    "exposure": (exposure_input.value or "") if is_wide else cmd["setup_wide_camera"]["exposure"],
                    "gain": str(clean_gain(gain_input.value, _gain_range("wide" if is_wide else "tele", dwarf_type, session.dwarf_uid))) if is_wide else cmd["setup_wide_camera"]["gain"],
                    "count": str(int(count_input.value or 0)) if is_wide else cmd["setup_wide_camera"]["count"],
                    "wait_after": wait_after_cam,
                    "end_time": end_time_input.value.strip() if is_wide else cmd["setup_wide_camera"].get("end_time", ""),
                },
            }

        def handle_save() -> None:
            new_cmd = _collect_cmd()
            if new_cmd is None:
                return
            new_program = {"command": new_cmd}

            dirs = ensure_dirs(session)
            filename = _filename_for(new_program)
            filepath = os.path.join(dirs["TODO_DIR"], filename)
            write_json_atomic(filepath, new_program)

            message = t("prog_saved", filename=filename)
            if goto_mode.value == "manual" and keep_cb.visible:
                app.storage.general["keep_my_objects"] = bool(keep_cb.value)
                if keep_cb.value:
                    from components import catalog_add_on
                    goto = new_cmd["goto_manual"]
                    try:
                        added, name = catalog_add_on.add_target(
                            goto["target"], goto["ra_coord"], goto["dec_coord"], target_origin["source"],
                            type_name=target_origin["type"], magnitude=target_origin["mag"])
                        message += " " + t("my_objects_added" if added else "my_objects_known", name=name)
                    except (OSError, ValueError, TypeError) as e:
                        message += " " + t("my_objects_not_saved", error=e)
            # Soft, non-blocking heads-up: mosaic was checked but both
            # framings are 1.00x, so _collect_cmd() already saved it as
            # a normal (non-mosaic) session - matching what dwarf_
            # session.py itself would fall back to at run time anyway,
            # but worth surfacing here rather than silently differing
            # from what the checkbox showed.
            if camera_choice.value == "tele" and mosaic_cb.value and not new_cmd["setup_camera"]["doMosaic"]:
                message += " " + t("prog_mosaic_ineffective")
            status_label.set_text(message)
            status_label.classes(replace="text-sm text-green-700")
            if on_saved:
                on_saved(filepath)

        ui.button(t("prog_save"), icon="save", on_click=handle_save).props("color=primary")

        # --- Telescopius / Mosaic CSV import (point C) --------------------
        # Uses the CURRENT form's settings (calibration, camera exposure/
        # gain/count, wait times...) as a shared template, generating one
        # program per CSV row with only description/target/date/time/
        # goto_manual overridden - each row's start time is the previous
        # row's own estimated finish time (see components/
        # telescopius_import.py's generate_chained_programs()).
        ui.label(t("prog_telescopius_hint")).classes("text-xs text-grey-6 mt-3")
        telescopius_status = ui.label("").classes("text-xs")

        async def handle_telescopius_upload(e) -> None:
            from components.telescopius_import import generate_chained_programs, parse_csv_rows

            # require_description=False: each CSV row gets its own
            # generated description (see _collect_cmd()'s own docstring
            # for the bug this fixes) - the top-level field is just a
            # throwaway template value here, not meaningful to require.
            template_cmd = _collect_cmd(require_description=False)
            if template_cmd is None:
                return

            # Encoding fallback (user-reported Sep 2026): real Telescopius
            # CSV exports aren't guaranteed to be UTF-8 - try that first
            # (utf-8-sig also strips a BOM if present), and fall back to
            # Latin-1 (ISO-8859-1) if decoding fails, since Latin-1 can
            # decode ANY byte sequence without raising (unlike guessing
            # wrong the other way around, which would corrupt accented
            # characters silently rather than erroring loudly).
            try:
                csv_text = await e.file.text("utf-8-sig")
            except UnicodeDecodeError:
                csv_text = await e.file.text("latin-1")

            fmt, rows = parse_csv_rows(csv_text)
            if fmt is None:
                telescopius_status.set_text(t("prog_telescopius_bad_format"))
                telescopius_status.classes(replace="text-xs text-red-700")
                return
            if not rows:
                telescopius_status.set_text(t("prog_telescopius_empty"))
                telescopius_status.classes(replace="text-xs text-red-700")
                return

            start_dt = datetime.strptime(
                f"{template_cmd['id_command']['date']} {template_cmd['id_command']['time']}",
                "%Y-%m-%d %H:%M:%S",
            )
            programs = generate_chained_programs(template_cmd, rows, start_dt)

            dirs = ensure_dirs(session)
            for program in programs:
                filename = _filename_for(program)
                filepath = os.path.join(dirs["TODO_DIR"], filename)
                write_json_atomic(filepath, program)

            telescopius_status.set_text(
                t("prog_telescopius_generated", count=len(programs), format=fmt)
            )
            telescopius_status.classes(replace="text-xs text-green-700")
            if on_saved:
                on_saved(None)

        ui.upload(
            label=t("prog_telescopius_upload"),
            auto_upload=True,
            on_upload=handle_telescopius_upload,
        ).props("accept=.csv").classes("w-full")