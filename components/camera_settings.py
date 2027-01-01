"""Astro camera settings (exposure + gain, tele + wide) for the session
page. Split out from session.py: this section has its own non-trivial
data (per-model exposure tables) and deliberately does NOT live inside
session_view's auto-refreshing body (see session.py) - it's built ONCE
per page load instead, with an explicit reload button. If it were part
of the view that re-renders every ~2s on every poll tick, an open
dropdown or a gain field mid-edit would get torn down and rebuilt out
from under the user's cursor.

V3 has NO WebSocket "GET" command for these params (see dwarf_utils.py's
docstring above perform_read_exposure_v3) - the firmware only BROADCASTS
a value when it changes, cached in
session.client_instance.cameraParamsDwarf: empty fields after a connection,
and a reload button that did nothing (user-reported Jan 2027). The current
values are therefore read with the Dwarf's HTTP API, when the section is
built and by the reload button; the cache fills what it doesn't give. It's
only the WRITE side (perform_set_astro_*)
that needs run.io_bound() and the shared command-slot lock, same as
every other command in this app (see components/connection_health.py's
CONCURRENCY NOTE for why that lock exists)."""
from __future__ import annotations

import asyncio

from nicegui import app, run, ui

from dwarf_python_api.get_config_data import config_to_dwarf_id_str
from dwarf_python_api.lib.data_utils import (
    allowed_exposures,
    allowed_exposuresD3,
    allowed_exposuresMini,
    allowed_ir_filter,
    allowed_ir_filterD2,
    allowed_ir_filterMini,
)
from dwarf_python_api.lib.data_wide_utils import (
    allowed_wide_exposures,
    allowed_wide_exposuresD3,
    allowed_wide_exposuresMini,
)
from dwarf_python_api.lib.dwarf_session_socket import get_client_status
from dwarf_python_api.lib.dwarf_utils import (
    PARAM_ID_ASTRO_EXPOSURE,
    PARAM_ID_ASTRO_GAIN,
    PARAM_ID_ASTRO_IR_FILTER_TELE,
    PARAM_ID_ASTRO_WIDE_EXPOSURE,
    PARAM_ID_ASTRO_WIDE_GAIN,
    PARAM_ID_ASTRO_STACK_COUNT_TELE,
    PARAM_ID_ASTRO_STACK_COUNT_WIDE,
    perform_read_gain_v3,
    perform_set_astro_exposure_by_name_v3,
    perform_set_astro_exposure_v3,
    perform_set_astro_gain_v3,
    perform_set_ir_filter_v3,
    perform_set_astro_ir_filter_v3,
    perform_set_astro_stack_count_v3,
)

from components import auto_params, connection_health
from components.i18n import t

# IR/Astro filter - TELE ONLY: the underlying command is
# CMD_CAMERA_TELE_SET_IRCUT (dwarf_utils.py), there is no wide-camera
# equivalent at all, confirmed by there being no CAMERA_WIDE-module
# counterpart anywhere in websockets_utils.py.
#
# NOT the same across models (user-confirmed Sep 2026, corrected from
# an earlier "single shared table" assumption): the numeric index
# (0/1/2) is shared, but the NAMES differ by model, and D2 only has 2
# valid positions (IR_PASS/IR_CUT), not 3 like D3 (VIS/Astro/Duo-Band)
# or Mini (DARK/Astro/Duo-Band) - see data_utils.py's AllowedIRFilter/
# AllowedIRFilterD2/AllowedIRFilterMini. _ir_filter_table() below
# dispatches by dwarf_type, same pattern as _exposure_table().
#
# perform_set_astro_ir_filter_v3() is called with the raw INTEGER index here,
# never the name string - it also accepts a name via a single SHARED
# global table (get_ir_filter_index_by_name(), matching D3's table
# only), which would silently resolve a D2/Mini name to the wrong
# index (or fall back to index 0) since that lookup has no model
# awareness at all. Passing the index directly, already resolved from
# the correct PER-MODEL table here, sidesteps that entirely.
#


def _ir_filter_table(dwarf_type: str):
    if dwarf_type == "5":
        return allowed_ir_filterMini
    if dwarf_type == "2":
        return allowed_ir_filterD2
    return allowed_ir_filter  # D3 - also the fallback for an unrecognized dwarf_type


def _ir_filter_names(dwarf_type: str) -> list[str]:
    names = [v["name"] for v in _ir_filter_table(dwarf_type).values]
    if dwarf_type == "5":
        # DARK excluded from the Mini's own SELECTABLE list (user-
        # confirmed Sep 2026, real network capture): it's never sent as
        # a manual filter-adjust value at all - only Astro(1)/Duo-Band
        # (2) are, via the same CMD_PARAM_SET_GENERAL_INT_PARAM path
        # already confirmed for the D3 (see dwarf_python_api's
        # PARAM_ID_ASTRO_IR_FILTER_TELE). DARK only ever showed up
        # bundled inside the official app's dedicated "Take Dark"
        # calibration action, not as something this dropdown should
        # offer to set directly. allowed_ir_filterMini itself is left
        # untouched (still used for index lookups/display labels
        # elsewhere, e.g. if the device ever reports DARK back mid-
        # calibration) - only the user-facing option LIST drops it.
        names = [n for n in names if n != "DARK"]
    return names


def _ir_filter_index_by_name(dwarf_type: str, name: str) -> int:
    table = _ir_filter_table(dwarf_type)
    found = next((v for v in table.values if v["name"] == name), None)
    return found["index"] if found else table.default_value_index


# Translated display labels for the raw filter constants (user-reported
# Sep 2026: "VIS_FILTER et ASTRO_FILTER, pb traduction" on pages/
# watch_device.py) - separate from _ir_filter_names() above, which feeds
# the SETTINGS dropdown and must keep matching dwarf_session.py's
# _ir_filter_display_name() / the allowed_ir_filter* tables' own "name"
# field exactly (round-tripped back to an index on save) - translating
# THOSE would break that lookup. This is purely cosmetic, for read-only
# displays (pages/watch_device.py) that already have the raw name (from
# _ir_filter_display_name()) and just want it shown nicely.
_IR_FILTER_LABEL_KEYS = {
    "IR_CUT": "ir_filter_ircut",
    "IR_PASS": "ir_filter_irpass",
    "VIS_FILTER": "ir_filter_vis",
    "ASTRO_FILTER": "ir_filter_astro",
    "DUAL_BAND": "ir_filter_dualband",
    "DARK": "ir_filter_dark",
}


def ir_filter_display_label(raw_name: str) -> str:
    key = _IR_FILTER_LABEL_KEYS.get(raw_name)
    return t(key) if key else raw_name

# Astro TELE gain range confirmed via the live HTTP API (Aug 2026): 40 is
# the minimum in astro mode specifically (different from 0 in normal
# photo mode). WIDE's range is NOT independently confirmed yet - reusing
# tele's as a cautious placeholder, per dwarf_utils.py's
# perform_set_astro_gain_v3() docstring ("use with the same caution as
# tele until cross-checked").
_TELE_GAIN_RANGE = (40, 240)
_WIDE_GAIN_RANGE = (40, 240)  # unconfirmed for wide

# User-confirmed (Sep 2026): astro gain only steps in increments of 10
# (40, 50, 60, ... 240), not every integer - both the live camera_
# settings field and the program editor's gain field need to snap to
# this, otherwise a value like 45 could be typed/scrolled to but never
# actually corresponds to a real gain setting on the device.
_GAIN_STEP = 10


def _exposure_table(camera: str, dwarf_type: str):
    if camera == "wide":
        if dwarf_type == "5":
            return allowed_wide_exposuresMini
        if dwarf_type == "3":
            return allowed_wide_exposuresD3
        return allowed_wide_exposures
    if dwarf_type == "5":
        return allowed_exposuresMini
    if dwarf_type == "3":
        return allowed_exposuresD3
    return allowed_exposures


def _exposure_names(camera: str, dwarf_type: str) -> list[str]:
    return [v["name"] for v in _exposure_table(camera, dwarf_type).values]


def _param_ids(camera: str) -> tuple[int, int]:
    if camera == "wide":
        return PARAM_ID_ASTRO_WIDE_EXPOSURE, PARAM_ID_ASTRO_WIDE_GAIN
    return PARAM_ID_ASTRO_EXPOSURE, PARAM_ID_ASTRO_GAIN


def _gain_range(camera: str) -> tuple[int, int]:
    return _WIDE_GAIN_RANGE if camera == "wide" else _TELE_GAIN_RANGE


def _name_at(table, index) -> str | None:
    return next((v["name"] for v in table.values if v["index"] == index), None)


def _cached_values(session, camera: str, dwarf_type: str) -> dict:
    """Exposure, gain, IR filter (tele) and number of frames the Dwarf has
    broadcast since the connection - None for one not received. No request."""
    wide = camera == "wide"
    exposure_id, gain_id = _param_ids(camera)

    def cached(param_id):
        info = perform_read_gain_v3(param_id=param_id, session=session)   # the raw value of any parameter
        return info["value"] if info else None

    return {
        "exposure": _name_at(_exposure_table(camera, dwarf_type), cached(exposure_id)),
        "gain": cached(gain_id),
        "filter": None if wide else _name_at(_ir_filter_table(dwarf_type), cached(PARAM_ID_ASTRO_IR_FILTER_TELE)),
        "count": cached(PARAM_ID_ASTRO_STACK_COUNT_WIDE if wide else PARAM_ID_ASTRO_STACK_COUNT_TELE),
    }


def _values_from_http(data: dict, camera: str, dwarf_type: str) -> dict:
    """The same four values out of read_astro_settings(), plus:
    "auto_exposure": the exposure alone is on automatic (the live image);
    "auto_params": the Dwarf's "auto parameters" for captures, True / False,
    None for a Dwarf without that switch (components/auto_params.py)."""
    cam_id = 1 if camera == "wide" else 0

    def of_camera(key) -> dict:
        return next((c for c in (data.get(key) or []) if c.get("cameraId") == cam_id), {})

    def general(entry: dict, name: str):
        return next((p.get("currentValue") for p in (entry.get("generalParams") or []) if p.get("name") == name), None)

    cam = of_camera("cameraParams")
    special = cam.get("specialParams") or {}
    exposure = special.get("exp") or {}
    index = exposure.get("currentValue")
    table = _exposure_table(camera, dwarf_type)
    name = _name_at(table, index)
    if name is None:   # an index our table doesn't have: the Dwarf's own list
        own = next((v.get("name") for v in (exposure.get("values") or []) if v.get("value") == index), None)
        name = own if own in [v["name"] for v in table.values] else None
    return {
        "exposure": name,
        "gain": (special.get("gain") or {}).get("currentValue"),
        "filter": None if cam_id else _name_at(_ir_filter_table(dwarf_type), general(cam, "filterType")),
        "count": general(of_camera("shootingTechSettings"), "stackCount"),
        "auto_params": auto_params.auto_state(data, camera),
        "auto_exposure": exposure.get("currentMode") == 0,
        "exposure_index": index,
    }


async def _read_from_dwarf(session, dwarf_type: str) -> dict | None:
    """The astro settings asked to the Dwarf itself (HTTP API, as the display
    source and the watch page do; no WebSocket command, no command slot).
    None when it doesn't answer, is not connected, or is a Dwarf II running a
    program (HTTP requests during its capture crashed it in the field)."""
    from components import scheduler_runner

    if not session.is_connected or (dwarf_type == "2" and scheduler_runner.is_running(session.dwarf_uid)):
        return None
    return await run.io_bound(auto_params.read_astro_settings, session)


# Value of the "Auto" choice of the exposure list
_AUTO = "auto"
# Before reading back: the Dwarf applies a change a moment after its reply
_SETTLE_S = 1.0

# app.storage.user, one per camera: its block is unfolded or folded (default)
_OPEN_KEYS = {"tele": "camera_settings_open_tele", "wide": "camera_settings_open_wide"}


def build_camera_settings(session) -> None:
    """Call once, inline in the page - not inside a periodically
    refreshed container. One block per camera (tele, wide), folded on its
    own, each with its exposure, gain and number of frames, plus a reload
    button. Shown at once with what the Dwarf has broadcast (often nothing
    right after the connection), then completed with the values read from
    the Dwarf."""
    dwarf_type = config_to_dwarf_id_str(session.config.dwarf_model_id) or "2"
    blocks = [_camera_block(session, camera, dwarf_type) for camera in ("tele", "wide")]

    async def _first_read() -> None:
        params = await _read_from_dwarf(session, dwarf_type)
        if params is not None:
            for show in blocks:
                show(params)

    ui.timer(0.5, _first_read, once=True)


def _camera_block(session, camera: str, dwarf_type: str):
    """Returns show(params), which puts values read from the Dwarf in the fields."""
    # Foldable, like the actions and the positioning. The choice is kept per
    # browser: these blocks are rebuilt after every (re)connection.
    key = _OPEN_KEYS[camera]
    name = t("camera_tele") if camera == "tele" else t("camera_wide")

    auto = {"on": False, "index": None}

    def _show(params: dict) -> None:
        if container.is_deleted:
            return
        broadcast = _cached_values(session, camera, dwarf_type)
        read = _values_from_http(params, camera, dwarf_type)
        values = {k: v if v is not None else broadcast.get(k) for k, v in read.items()}
        auto.update(on=values["auto_exposure"] and not values["auto_params"], index=values["exposure_index"])
        auto_button.set_visibility(True)
        if auto["on"]:
            auto_button.props(remove="outline").props("unelevated")
        else:
            auto_button.props(remove="unelevated").props("outline")
        # Rebuilt, not set_value(): that would send the values back to the Dwarf
        container.clear()
        with container:
            _camera_row(session, camera, dwarf_type, values, _reread)

    async def _reread() -> None:
        """After an Auto went on or off: the Dwarf changes exposure and gain itself."""
        await asyncio.sleep(_SETTLE_S)
        params = await _read_from_dwarf(session, dwarf_type)
        if params is not None:
            _show(params)

    async def _toggle_auto() -> None:
        turn_on = not auto["on"]
        auto_button.props("loading")
        try:
            await _set_exposure_auto(session, camera, dwarf_type, turn_on, auto["index"])
        finally:
            auto_button.props(remove="loading")
        await _reread()

    async def _reload() -> None:
        reload_button.props("loading")
        try:
            params = await _read_from_dwarf(session, dwarf_type)
        finally:
            reload_button.props(remove="loading")
        if params is None:
            ui.notify(t("camera_settings_not_read"), type="warning")
            return
        _show(params)
        ui.notify(t("camera_settings_read"), type="positive")

    with ui.card().classes("ads-form-card ads-camera-settings w-full"), ui.expansion(
        value=app.storage.user.get(key, False),
        on_value_change=lambda e: app.storage.user.__setitem__(key, bool(e.value)),
    ).classes("ads-camera-settings-expansion w-full") as expansion:
        # The reload button is in the header, no line of its own; .stop: it must not fold the block
        with expansion.add_slot("header"):
            with ui.element("q-item-section").props("avatar"):
                ui.icon("tune")
            with ui.element("q-item-section"):
                with ui.element("div"):
                    # the first part only where the panel has no title of its own (ads-inner-title)
                    ui.label(f"{t('camera_settings')} - ").classes("ads-inner-title inline whitespace-pre-wrap")
                    ui.label(name).classes("inline")
            with ui.element("q-item-section").props("side"), ui.row().classes("items-center gap-1 no-wrap"):
                # Automatic exposure of the live image; shown once the Dwarf's settings are read
                auto_button = ui.button(t("auto")).props("dense no-caps outline size=sm").classes("ads-auto-button")
                auto_button.tooltip(t("auto_hint"))
                auto_button.set_visibility(False)
                auto_button.on("click.stop", _toggle_auto)
                auto_button.on("keydown.enter.stop", lambda: None)
                auto_button.on("keyup.space.stop", lambda: None)
                reload_button = ui.button(icon="refresh").props("flat round dense").classes(
                    "ads-form-refresh"
                ).tooltip(t("camera_settings_reload"))
                reload_button.on("click.stop", _reload)
                reload_button.on("keydown.enter.stop", lambda: None)
                reload_button.on("keyup.space.stop", lambda: None)
        with ui.column().classes("ads-form-body w-full"):
            container = ui.column().classes(
                "ads-form-sections w-full"
            )
            with container:
                _camera_row(session, camera, dwarf_type, _cached_values(session, camera, dwarf_type), _reread)
    return _show


def _camera_row(session, camera: str, dwarf_type: str, values: dict, reread) -> None:
    """reread: shows again what the Dwarf reports, after Auto went on or off."""
    gain_min, gain_max = _gain_range(camera)
    exposures = _exposure_names(camera, dwarf_type)
    filters = _ir_filter_names(dwarf_type)

    with ui.column().classes("ads-form-section w-full"):
        with ui.element("div").classes("ads-form-grid"):

            # Two different things: the exposure on automatic (live image, also the
            # button in the header), and the auto parameters (captures, the switch
            # below), with which the Dwarf takes its own exposure and gain.
            # Choosing an exposure goes back to manual for both.
            auto_on = bool(values.get("auto_params"))
            is_auto = bool(values.get("auto_exposure")) and not auto_on
            choices = {_AUTO: t("auto"), **{name: name for name in exposures}}

            async def _on_exposure(e) -> None:
                if e.value == _AUTO:
                    await _set_exposure_auto(session, camera, dwarf_type, True, values.get("exposure_index"))
                    await reread()
                elif auto_on or is_auto:
                    if not auto_on or await _switch_auto_params(session, camera, False):
                        await _handle_set_exposure(session, camera, dwarf_type, e.value)
                    await reread()
                else:
                    await _handle_set_exposure(session, camera, dwarf_type, e.value)

            ui.select(
                choices,
                value=_AUTO if is_auto else values["exposure"] if values["exposure"] in exposures else None,
                label=t("exposure"),
                on_change=_on_exposure,
            ).classes("ads-form-field").props("outlined dense")

            async def _on_gain(e) -> None:
                await _handle_set_gain(session, camera, e.value)
                if is_auto and e.value is not None:
                    # The Dwarf puts an automatic exposure back to manual when a gain is set
                    await _set_exposure_auto(session, camera, dwarf_type, True, values.get("exposure_index"), quiet=True)

            gain_input = ui.number(
                label=f"{t('gain')} ({t('auto')})" if auto_on else t("gain"),
                value=values["gain"],
                min=gain_min,
                max=gain_max,
                step=_GAIN_STEP,
                on_change=_on_gain,
            ).classes("ads-form-field").props("outlined dense")
            if auto_on:
                # A gain sent now would be replaced by the Dwarf's own
                gain_input.disable()
                gain_input.tooltip(t("auto_gain_hint"))

            if camera == "tele":
                ui.select(
                    filters,
                    value=values["filter"] if values["filter"] in filters else None,
                    label=t("ir_filter"),
                    on_change=lambda e: _handle_set_ir_filter(session, dwarf_type, e.value),
                ).classes("ads-form-field").props("outlined dense")

            # Number of frames of a capture started from the Actions (user-
            # requested Oct 2026), of this camera. Sent on Enter / leaving the
            # field, not at each keystroke.
            count_input = ui.number(
                label=t("stack_count"),
                value=values["count"],
                min=1,
                max=999,
                step=1,
                format="%d",
            ).classes("ads-form-field" if camera == "tele" else "ads-form-field ads-form-field-wide").props(
                "outlined dense"
            ).tooltip(t("stack_count_hint"))
            # Only once edited: the field shows the Dwarf's own count, leaving it
            # untouched must send nothing
            edited = {"value": False}
            count_input.on_value_change(lambda _e: edited.update(value=True))

            async def _send_count() -> None:
                if edited["value"]:
                    edited["value"] = False
                    await _handle_set_stack_count(session, camera, count_input.value)

            for event in ("blur", "keydown.enter"):
                count_input.on(event, _send_count)

        if values.get("auto_params") is not None:
            async def _on_auto_params(e) -> None:
                on = bool(e.value)
                if await _switch_auto_params(session, camera, on):
                    ui.notify(t("auto_params_on") if on else t("auto_params_off"), type="positive")
                await reread()

            ui.switch(t("auto_params"), value=auto_on, on_change=_on_auto_params).props("dense").classes(
                "ads-auto-params mt-2"
            ).tooltip(t("auto_params_hint"))


async def _handle_set_exposure(session, camera: str, dwarf_type: str, name) -> None:
    if name is None:
        return
    dwarf_uid = session.dwarf_uid
    if not connection_health.try_acquire_command_slot(dwarf_uid):
        ui.notify(t("device_busy"), type="warning")
        return
    try:
        result = await run.io_bound(
            perform_set_astro_exposure_by_name_v3,
            name,
            dwarf_id=dwarf_type,
            camera=camera,
            session=session,
        )
    finally:
        connection_health.release_command_slot(dwarf_uid)
    # is not False, NOT a plain truthy check: these perform_* functions
    # return the protocol response code directly on success, and 0
    # (OK) is a valid success value that happens to be Python-falsy -
    # `if result:` would misreport a genuine success as a failure
    # (confirmed via a real log: SET EXPOSURE (V3) -> 0 / SUCCESS, but
    # the UI showed "command failed" because of exactly this).
    success = result is not False
    ui.notify(
        t("exposure_set", value=name) if success else t("command_failed"),
        type="positive" if success else "negative",
    )


async def _set_exposure_auto(session, camera: str, dwarf_type: str, on: bool, index, quiet: bool = False) -> None:
    """The exposure on automatic (mode 0: the Dwarf adapts it to the light and
    its live video goes on), or back to manual at the exposure it reports.
    The auto parameters go off first: with them the Dwarf keeps its own exposure."""
    status = get_client_status(session).get("fullStatus") or {}
    if on and (status.get("takePhotoStarted") or status.get("takeWidePhotoStarted")):
        ui.notify(t("auto_not_in_capture"), type="warning")
        return
    dwarf_uid = session.dwarf_uid
    if not connection_health.try_acquire_command_slot(dwarf_uid):
        ui.notify(t("device_busy"), type="warning")
        return
    if index is None:
        index = _exposure_table(camera, dwarf_type).default_value_index

    def _send() -> bool:
        data = auto_params.read_astro_settings(session) if on else None
        if data is not None and auto_params.auto_state(data, camera) and not auto_params.set_auto(
            session, camera, False, data
        ):
            return False
        return perform_set_astro_exposure_v3(
            int(index), camera=camera, mode=0 if on else 1, session=session
        ) is not False

    try:
        done = await run.io_bound(_send)
    finally:
        connection_health.release_command_slot(dwarf_uid)
    if not done:
        ui.notify(t("command_failed"), type="negative")
    elif not quiet:
        ui.notify(t("auto_set") if on else t("auto_off"), type="positive")


async def _switch_auto_params(session, camera: str, on: bool) -> bool:
    dwarf_uid = session.dwarf_uid
    if not connection_health.try_acquire_command_slot(dwarf_uid):
        ui.notify(t("device_busy"), type="warning")
        return False
    try:
        done = await run.io_bound(auto_params.set_auto, session, camera, on)
    finally:
        connection_health.release_command_slot(dwarf_uid)
    if not done:
        ui.notify(t("command_failed"), type="negative")
    return bool(done)


async def _handle_set_gain(session, camera: str, value) -> None:
    if value is None:
        return
    dwarf_uid = session.dwarf_uid
    if not connection_health.try_acquire_command_slot(dwarf_uid):
        ui.notify(t("device_busy"), type="warning")
        return
    try:
        result = await run.io_bound(
            perform_set_astro_gain_v3, int(value), camera=camera, session=session
        )
    finally:
        connection_health.release_command_slot(dwarf_uid)
    success = result is not False  # see _handle_set_exposure() for why
    ui.notify(
        t("gain_set", value=int(value)) if success else t("command_failed"),
        type="positive" if success else "negative",
    )


async def _handle_set_ir_filter(session, dwarf_type: str, name) -> None:
    if name is None:
        return
    dwarf_uid = session.dwarf_uid
    if not connection_health.try_acquire_command_slot(dwarf_uid):
        ui.notify(t("device_busy"), type="warning")
        return
    index = _ir_filter_index_by_name(dwarf_type, name)
    try:
        result = await run.io_bound(perform_set_astro_ir_filter_v3, index, session=session)
    finally:
        connection_health.release_command_slot(dwarf_uid)
    success = result is not False  # see _handle_set_exposure() for why
    ui.notify(
        t("ir_filter_set", value=name) if success else t("command_failed"),
        type="positive" if success else "negative",
    )


async def _handle_set_stack_count(session, camera: str, value) -> None:
    """The count of this camera: a capture from the Actions uses the one
    of the camera it starts."""
    if value is None or int(value) < 1:
        return
    count = int(value)
    dwarf_uid = session.dwarf_uid
    if not connection_health.try_acquire_command_slot(dwarf_uid):
        ui.notify(t("device_busy"), type="warning")
        return
    try:
        result = await run.io_bound(perform_set_astro_stack_count_v3, count, camera=camera, session=session)
    finally:
        connection_health.release_command_slot(dwarf_uid)
    success = result is not False  # see _handle_set_exposure() for why
    ui.notify(
        t("stack_count_set", value=count) if success else t("command_failed"),
        type="positive" if success else "negative",
    )
