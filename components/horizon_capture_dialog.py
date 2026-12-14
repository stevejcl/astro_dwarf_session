"""The "Capture the horizon" dialog of a site: pick the Dwarf, level it, turn
it towards South, follow the capture, then hand the zip to the review."""
from __future__ import annotations

from importlib.util import find_spec

from nicegui import run, ui

from components import connection_health, device_task, horizon_capture, scheduler_runner
from components.i18n import t
from device_registry import device_name
from dwarf_python_api.lib.dwarf_session import get_manager
import dwarf_python_api.lib.my_logger as log

SLOT = "sites.horizon_capture"


# import name -> package: without the first ones no horizon can be computed
NEEDED = {"numpy": "numpy", "PIL": "pillow",
          "dwarf_python_api.lib.horizon_builder": "dwarf_python_api"}


def _missing(modules: dict[str, str]) -> list[str]:
    return [package for name, package in modules.items() if find_spec(name) is None]


def _available() -> dict[str, str]:
    """uid -> name of the connected Dwarfs that can capture."""
    return {s.dwarf_uid: device_name(s) for s in get_manager().all()
            if s.is_connected and horizon_capture.model_of(s)}


def _busy(session) -> bool:
    return (scheduler_runner.is_running(session.dwarf_uid)
            or bool(device_task.busy_reason(session))
            or connection_health._device_busy(session))


async def open_capture_dialog(default_name: str, on_capture, keep) -> None:
    """`on_capture(zip bytes, spot name, built, saved name)` is awaited once
    photos were taken. `keep(zip bytes, spot name, saved name)` computes and
    saves the spot of a complete capture, blocking: nobody may be watching at
    the end of one. It returns (built, saved name)."""
    # said now rather than after a ten minute capture
    missing = _missing(NEEDED)
    if missing:
        ui.notify(t("spots_scan_missing", packages=" ".join(missing)), type="negative",
                  multi_line=True, timeout=15000)
        return
    devices = _available()
    if not devices:
        ui.notify(t("spots_scan_no_device"), type="warning")
        return

    state: dict = {"capture": None, "working": False}

    with ui.dialog().props("persistent") as dialog, ui.card().classes("w-full max-w-md"):
        ui.label(t("spots_scan_title")).classes("text-base")
        with ui.column().classes("w-full gap-2") as setup:
            device = ui.select(devices, value=next(iter(devices)), label=t("spots_scan_device")).classes("w-full")
            name_input = ui.input(t("spots_name"), value=default_name).classes("w-full")
            rows = ui.select([1, 2, 3, 4], value=3, label=t("spots_scan_rows")).classes("w-full")
            level = ui.number(t("spots_scan_level"), format="%.1f").classes("w-full")
            sun = ui.checkbox(t("spots_scan_sun"))
            ui.label(t("spots_scan_setup_hint")).classes("text-xs text-grey-6")
            if _missing({"cv2": "opencv-python-headless"}):
                ui.label(t("spots_scan_no_opencv")).classes("text-sm text-orange-700")
        message = ui.label("").classes("text-sm")
        progress = ui.linear_progress(value=0, show_value=False).classes("w-full")
        progress.set_visibility(False)
        with ui.row().classes("w-full justify-end"):
            close_button = ui.button(t("cancel")).props("flat")
            skip_button = ui.button(t("spots_scan_skip")).props("flat")
            next_button = ui.button(t("spots_scan_prepare")).props("color=primary")
        skip_button.set_visibility(False)

    def set_level() -> None:
        session = get_manager().get(device.value)
        level.value = horizon_capture.LEVEL_PITCH[horizon_capture.model_of(session)]

    device.on_value_change(lambda _: set_level())
    set_level()

    def tick() -> None:
        capture = state["capture"]
        if capture is not None and state["working"] and state["phase"] != "prepare":
            if capture.done >= capture.total:
                message.set_text(t("spots_capture_working"))
                return
            progress.value = capture.done / capture.total
            message.set_text(t("spots_scan_progress", done=capture.done, total=capture.total))

    timer = ui.timer(0.5, tick)

    async def phase(name: str) -> str | None:
        """Runs one step of the capture holding the command slot; returns the
        error text, "" when it went through, None when it did not start."""
        capture = state["capture"]
        session = capture.session
        uid = session.dwarf_uid
        if not session.is_connected or (name == "prepare" and _busy(session)) \
                or not connection_health.acquire_with_priority(uid, caller=SLOT):
            ui.notify(t("spots_scan_busy"), type="warning")
            return None

        def work() -> None:
            try:
                getattr(capture, name)()
            finally:
                if name != "prepare":
                    # saved even if the page was closed meanwhile
                    state["data"] = capture.archive()
            if name == "prepare":
                return
            # the Dwarf is not needed to compute the horizon
            connection_health.release_command_slot(uid)
            state["released"] = True
            try:
                state["built"], state["saved"] = keep(state["data"], capture.spot, state.get("saved"))
            except Exception as exc:  # the review computes it again and tells why
                log.error(f"[{uid}] Horizon not saved: {exc!r}")

        state.update(working=True, phase=name, released=False, built=None)
        next_button.set_visibility(False)
        skip_button.set_visibility(False)
        try:
            await run.io_bound(work)
        except horizon_capture.CaptureFailed as exc:
            return t(exc.key, detail=exc.detail)
        except Exception as exc:
            log.error(f"[{uid}] Horizon capture: {exc!r}")
            return t("spots_scan_error", detail=str(exc))
        finally:
            state["working"] = False
            if not state["released"]:
                connection_health.release_command_slot(uid)
        return ""

    def step(name: str, text: str, button: str) -> None:
        state["next"] = name
        message.set_text(text)
        next_button.set_text(button)
        next_button.set_visibility(True)

    async def done(error: str) -> None:
        capture = state["capture"]
        await run.io_bound(capture.finish)
        if error:
            ui.notify(error, type="negative", multi_line=True, timeout=10000)
        data, name = state.get("data"), capture.spot
        timer.cancel()
        dialog.close()
        if data:
            await on_capture(data, name, state.get("built"), state.get("saved"))

    async def advance() -> None:
        name = state.get("next", "prepare")
        if name == "prepare":
            spot = (name_input.value or "").strip()
            if not spot:
                ui.notify(t("sites_name_required"), type="negative")
                return
            if not sun.value:
                ui.notify(t("spots_scan_sun_required"), type="warning")
                return
            state["capture"] = horizon_capture.HorizonCapture(
                get_manager().get(device.value), spot, int(rows.value), level.value,
                heartbeat=lambda uid=device.value: connection_health.keep_alive(uid))
            setup.set_visibility(False)
            message.set_text(t("spots_scan_preparing"))

        error = await phase(name)
        if error is None:  # the Dwarf is busy: same step again
            if name == "prepare":
                setup.set_visibility(True)
                message.set_text("")
            next_button.set_visibility(True)
            return
        capture = state["capture"]
        if name == "prepare":
            if error:
                ui.notify(error, type="negative", multi_line=True, timeout=10000)
                timer.cancel()
                dialog.close()
                return
            step("scan", t("spots_scan_south"), t("spots_scan_start"))
            progress.set_visibility(True)
        elif name == "scan" and not error and capture.model == "dwarf3":
            step("scan_north", t("spots_scan_turn_north"), t("spots_scan_north"))
            skip_button.set_visibility(True)
        else:
            await done(error)

    async def close() -> None:
        capture = state["capture"]
        if state["working"]:
            capture.cancel.set()  # the running step ends, then done() follows
            message.set_text(t("spots_scan_stopping"))
            return
        if state.get("data"):
            await done("")
            return
        timer.cancel()
        dialog.close()

    next_button.on_click(advance)
    dialog.on("hide", dialog.delete)
    skip_button.on_click(lambda: done(""))
    close_button.on_click(close)
    dialog.open()
