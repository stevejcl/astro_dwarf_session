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

from nicegui import app, context, run, ui

import dwarf_python_api.lib.my_logger as log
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

# Gain ranges of the astro mode, as the Dwarf lists them (HTTP API,
# dwarf_python_api's MIGRATION_V3.md): Tele 40-240 (not 0 as in the photo
# mode), Wide of a Dwarf 3 0-240 (user-confirmed Jan 2027). The Wide of the
# other models isn't known: the Tele's as a cautious placeholder, until the
# Dwarf itself gives its range (_range_from_http()).
_GAIN_RANGE = (40, 240)
_WIDE_GAIN_RANGE_D3 = (0, 240)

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


# (dwarf uid, camera) -> the range that Dwarf gave, for the program editor
# too: a firmware may change it. Known once its page has been opened.
_read_ranges: dict[tuple[str, str], tuple[int, int]] = {}


def _gain_range(camera: str, dwarf_type: str, dwarf_uid: str = "") -> tuple[int, int]:
    known = _read_ranges.get((dwarf_uid, camera))
    if known:
        return known
    return _WIDE_GAIN_RANGE_D3 if camera == "wide" and dwarf_type == "3" else _GAIN_RANGE


def _range_from_http(gain: dict) -> tuple[int, int] | None:
    """The range the Dwarf gives for stacking (techId 2) in the astro mode."""
    for entry in gain.get("range") or []:
        low, high = entry.get("minValue"), entry.get("maxValue")
        if entry.get("techId", 2) == 2 and isinstance(low, int) and isinstance(high, int) and low < high:
            return low, high
    return None


def clean_gain(value, bounds: tuple[int, int]) -> int | None:
    """The gain nearest to value within bounds, in steps of 10 (2 and 5 exist
    too where 0 does); None when value isn't a number."""
    low, high = bounds
    try:
        gain = float(value)
        if low <= gain and gain in (2, 5):
            return int(gain)
        gain = low + round((gain - low) / _GAIN_STEP) * _GAIN_STEP
    except (TypeError, ValueError, OverflowError):
        return None
    return max(low, min(high, gain))


# (dwarf uid, camera) -> the last gain seen with a manual exposure, put back
# when Auto ends: with Auto the Dwarf takes gains of the photo mode, down to
# 0 (user-reported Jan 2027: gain 6 by day), which the Tele doesn't offer in the astro mode
_manual_gains: dict[tuple[str, str], int] = {}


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
        "gain_range": _range_from_http(special.get("gain") or {}),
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


async def _put_back(session, camera: str, dwarf_type: str, field, known: dict, key: str, tried) -> None:
    """A change the Dwarf didn't take: the field goes back to the value known
    before, then to the one the Dwarf reports if it differs (user-requested
    Jan 2027: it kept the refused value). Nothing is changed in a field edited
    again meanwhile."""

    def show(value) -> None:
        known["value"] = value   # first: the lists send only what differs from it
        field.set_value(value)
        known["edited"] = False

    if field.is_deleted or field.value != tried:
        return
    show(known["value"])
    await asyncio.sleep(_SETTLE_S)
    params = await _read_from_dwarf(session, dwarf_type)
    if params is None or field.is_deleted or known.get("edited") or field.value != known["value"]:
        return
    read = _values_from_http(params, camera, dwarf_type)
    value = _AUTO if key == "exposure" and read["auto_exposure"] else read[key]
    if value is not None and value != known["value"] and value in getattr(field, "options", [value]):
        show(value)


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
            done = await _set_exposure_auto(session, camera, dwarf_type, turn_on, auto["index"])
            if done and not turn_on:
                await _gain_after_auto(session, camera, dwarf_type)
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
    if values.get("gain_range") and _read_ranges.get((session.dwarf_uid, camera)) != values["gain_range"]:
        _read_ranges[(session.dwarf_uid, camera)] = values["gain_range"]
        log.notice(f"[{session.dwarf_uid}] Gain range given by the Dwarf ({camera}, astro mode): {values['gain_range']}")
    bounds = gain_min, gain_max = _gain_range(camera, dwarf_type, session.dwarf_uid)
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
            if values.get("auto_exposure") is False and not auto_on and clean_gain(values["gain"], bounds) == values["gain"]:
                _manual_gains[(session.dwarf_uid, camera)] = values["gain"]
            choices = {_AUTO: t("auto"), **{name: name for name in exposures}}

            async def _read_again(field) -> None:
                """Sent, but the fields were rebuilt meanwhile, with what was read before."""
                if field.is_deleted:
                    await reread()

            exposure = {"value": _AUTO if is_auto else values["exposure"] if values["exposure"] in exposures else None}

            async def _on_exposure(e) -> None:
                if e.value == exposure["value"]:   # put back after a refusal
                    return
                if e.value == _AUTO:
                    done = await _set_exposure_auto(session, camera, dwarf_type, True, values.get("exposure_index"))
                elif auto_on or is_auto:
                    done = not auto_on or await _switch_auto_params(session, camera, False)
                    done = done and await _handle_set_exposure(session, camera, dwarf_type, e.value)
                    if done:
                        await _gain_after_auto(session, camera, dwarf_type)
                else:
                    if await _handle_set_exposure(session, camera, dwarf_type, e.value):
                        exposure["value"] = e.value
                        await _read_again(exposure_input)
                    else:
                        await _put_back(session, camera, dwarf_type, exposure_input, exposure, "exposure", e.value)
                    return
                if not done and not exposure_input.is_deleted and exposure_input.value == e.value:
                    exposure_input.set_value(exposure["value"])
                await reread()

            exposure_input = ui.select(
                choices,
                value=exposure["value"],
                label=t("exposure"),
                on_change=_on_exposure,
            ).classes("ads-form-field").props("outlined dense")

            gain_input = ui.number(
                label=f"{t('gain')} ({t('auto')})" if auto_on or is_auto else t("gain"),
                value=values["gain"],
                min=gain_min,
                max=gain_max,
                step=_GAIN_STEP,
            ).classes("ads-form-field").props("outlined dense")
            if auto_on or is_auto:
                # The Dwarf takes its own
                gain_input.disable()
                gain_input.tooltip(t("auto_gain_hint"))
            else:
                gain_input.tooltip(t("gain_hint", low=gain_min, high=gain_max, step=_GAIN_STEP))

            # Sent once typed (Enter / leaving the field), not at each keystroke: 40
            # being replaced sent 4 (user-reported Jan 2027)
            gain_sent = {"value": values["gain"], "edited": False}
            gain_input.on_value_change(lambda _e: gain_sent.update(edited=True))

            async def _send_gain() -> None:
                if not gain_sent["edited"]:
                    return
                gain = clean_gain(gain_input.value, bounds)
                gain_input.set_value(gain_sent["value"] if gain is None else gain)
                gain_sent["edited"] = False
                if gain is not None and gain != gain_sent["value"]:
                    if await _handle_set_gain(session, camera, gain):
                        gain_sent["value"] = _manual_gains[(session.dwarf_uid, camera)] = gain
                        await _read_again(gain_input)
                    else:
                        await _put_back(session, camera, dwarf_type, gain_input, gain_sent, "gain", gain)

            for event in ("blur", "keydown.enter"):
                gain_input.on(event, _send_gain)

            if camera == "tele":
                ir_filter = {"value": values["filter"] if values["filter"] in filters else None}

                async def _on_filter(e) -> None:
                    if e.value == ir_filter["value"]:   # put back after a refusal
                        return
                    if await _handle_set_ir_filter(session, dwarf_type, e.value):
                        ir_filter["value"] = e.value
                        await _read_again(filter_input)
                    else:
                        await _put_back(session, camera, dwarf_type, filter_input, ir_filter, "filter", e.value)

                filter_input = ui.select(
                    filters,
                    value=ir_filter["value"],
                    label=t("ir_filter"),
                    on_change=_on_filter,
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
            count_sent = {"value": values["count"], "edited": False}
            count_input.on_value_change(lambda _e: count_sent.update(edited=True))

            async def _send_count() -> None:
                if count_sent["edited"]:
                    count_sent["edited"] = False
                    count = count_input.value
                    if await _handle_set_stack_count(session, camera, count):
                        count_sent["value"] = count
                        await _read_again(count_input)
                    else:
                        await _put_back(session, camera, dwarf_type, count_input, count_sent, "count", count)

            for event in ("blur", "keydown.enter"):
                count_input.on(event, _send_count)

        if values.get("auto_params") is not None:
            async def _on_auto_params(e) -> None:
                on = bool(e.value)
                if on == auto_on:   # put back after a refusal
                    return
                if await _switch_auto_params(session, camera, on):
                    ui.notify(t("auto_params_on") if on else t("auto_params_off"), type="positive")
                elif not e.sender.is_deleted:
                    e.sender.set_value(auto_on)
                await reread()

            ui.switch(t("auto_params"), value=auto_on, on_change=_on_auto_params).props("dense").classes(
                "ads-auto-params mt-2"
            ).tooltip(t("auto_params_hint"))


def _notifier():
    """ui.notify for the page of this click: still shown when the settings were
    read again, so their fields rebuilt, while the command was waiting."""
    try:
        client = context.client
    except RuntimeError:   # rebuilt already
        return lambda *_args, **_kwargs: None

    def notify(message: str, **kwargs) -> None:
        with client:
            ui.notify(message, **kwargs)

    return notify


async def _handle_set_exposure(session, camera: str, dwarf_type: str, name) -> bool:
    if name is None:
        return False
    dwarf_uid = session.dwarf_uid
    notify = _notifier()
    if not await connection_health.wait_for_command_slot(dwarf_uid, caller="camera_settings"):
        notify(t("device_busy"), type="warning")
        return False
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
    notify(
        t("exposure_set", value=name) if success else t("command_failed"),
        type="positive" if success else "negative",
    )
    return success


async def _set_exposure_auto(session, camera: str, dwarf_type: str, on: bool, index) -> bool:
    """The exposure on automatic (mode 0: the Dwarf adapts it to the light,
    for the live image), or back to manual at the exposure it reports.
    The auto parameters go off first: with them the Dwarf keeps its own exposure."""
    notify = _notifier()
    status = get_client_status(session).get("fullStatus") or {}
    if on and (status.get("takePhotoStarted") or status.get("takeWidePhotoStarted")):
        notify(t("auto_not_in_capture"), type="warning")
        return False
    dwarf_uid = session.dwarf_uid
    if not await connection_health.wait_for_command_slot(dwarf_uid, caller="camera_settings"):
        notify(t("device_busy"), type="warning")
        return False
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
        notify(t("command_failed"), type="negative")
    else:
        notify(t("auto_set") if on else t("auto_off"), type="positive")
    return done


async def _gain_after_auto(session, camera: str, dwarf_type: str) -> None:
    """Auto just ended: the gain it took may stay on the Dwarf, below the
    minimum of the astro mode. Puts back the gain used before Auto, else the
    nearest the astro mode accepts."""
    await asyncio.sleep(_SETTLE_S)
    params = await _read_from_dwarf(session, dwarf_type)
    read = _values_from_http(params, camera, dwarf_type) if params is not None else {}
    current = read.get("gain")
    gain = _manual_gains.get((session.dwarf_uid, camera))
    if gain is None:
        gain = clean_gain(current, _gain_range(camera, dwarf_type, session.dwarf_uid))
    if gain is not None and gain != current:
        await _handle_set_gain(session, camera, gain)


async def _switch_auto_params(session, camera: str, on: bool) -> bool:
    dwarf_uid = session.dwarf_uid
    notify = _notifier()
    if not await connection_health.wait_for_command_slot(dwarf_uid, caller="camera_settings"):
        notify(t("device_busy"), type="warning")
        return False
    try:
        done = await run.io_bound(auto_params.set_auto, session, camera, on)
    finally:
        connection_health.release_command_slot(dwarf_uid)
    if not done:
        notify(t("command_failed"), type="negative")
    return bool(done)


async def _handle_set_gain(session, camera: str, value) -> bool:
    if value is None:
        return False
    dwarf_uid = session.dwarf_uid
    notify = _notifier()
    if not await connection_health.wait_for_command_slot(dwarf_uid, caller="camera_settings"):
        notify(t("device_busy"), type="warning")
        return False
    try:
        result = await run.io_bound(
            perform_set_astro_gain_v3, int(value), camera=camera, session=session
        )
    finally:
        connection_health.release_command_slot(dwarf_uid)
    success = result is not False  # see _handle_set_exposure() for why
    notify(
        t("gain_set", value=int(value)) if success else t("command_failed"),
        type="positive" if success else "negative",
    )
    return success


async def _handle_set_ir_filter(session, dwarf_type: str, name) -> bool:
    if name is None:
        return False
    dwarf_uid = session.dwarf_uid
    notify = _notifier()
    if not await connection_health.wait_for_command_slot(dwarf_uid, caller="camera_settings"):
        notify(t("device_busy"), type="warning")
        return False
    index = _ir_filter_index_by_name(dwarf_type, name)
    try:
        result = await run.io_bound(perform_set_astro_ir_filter_v3, index, session=session)
    finally:
        connection_health.release_command_slot(dwarf_uid)
    success = result is not False  # see _handle_set_exposure() for why
    notify(
        t("ir_filter_set", value=name) if success else t("command_failed"),
        type="positive" if success else "negative",
    )
    return success


async def _handle_set_stack_count(session, camera: str, value) -> bool:
    """The count of this camera: a capture from the Actions uses the one
    of the camera it starts."""
    if value is None or int(value) < 1:
        return False
    count = min(int(value), 999)
    dwarf_uid = session.dwarf_uid
    notify = _notifier()
    if not await connection_health.wait_for_command_slot(dwarf_uid, caller="camera_settings"):
        notify(t("device_busy"), type="warning")
        return False
    try:
        result = await run.io_bound(perform_set_astro_stack_count_v3, count, camera=camera, session=session)
    finally:
        connection_health.release_command_slot(dwarf_uid)
    success = result is not False  # see _handle_set_exposure() for why
    notify(
        t("stack_count_set", value=count) if success else t("command_failed"),
        type="positive" if success else "negative",
    )
    return success
