"""The Dwarf's "auto parameters" switch, for captures.

Not the automatic exposure of the live image, which is the mode of the exposure
itself (0 = automatic) and is set in components/camera_settings.py.

With it on, the Dwarf chooses the exposure AND the gain itself: it accepts any
value sent to it, then puts its own back when a capture starts (reported for a
Dwarf Mini: 15 s / gain 60 whatever was asked). One switch per camera and
shooting technique, listed under "autoParams" by the HTTP API; set with
CMD_PARAM_SET_AUTO_PARAMS (16706, ReqSetAutoParam), which acts on the current
shooting mode. A model that doesn't list it has no such switch.

dwarf_python_api does not know the reply to that command: waiting for it would
hold the connection until its timeout. So the command is only sent, and its
effect is read back with the HTTP API."""
from __future__ import annotations

import asyncio
import time

import dwarf_python_api.lib.my_logger as log
import dwarf_python_api.proto.param_pb2 as param
import dwarf_python_api.proto.protocol_pb2 as protocol
from dwarf_python_api.lib.dwarf_session_socket import _send_socket
from dwarf_python_api.lib.dwarf_utils import perform_get_param_and_setting_http

from components import exposure_table_check

ASTRO_MODE_ID = 2   # shootingMode id of the astro mode
_CMD_SET_AUTO_PARAMS = 16706
_CHECKS = 4
_CHECK_EVERY_S = 0.7


def read_astro_settings(session) -> dict | None:
    """The "data" of the astro mode's getParamAndSetting, or None. Blocking."""
    raw = perform_get_param_and_setting_http(ASTRO_MODE_ID, session=session)
    data = raw.get("data") if isinstance(raw, dict) else None
    if not isinstance(data, dict) or not data.get("cameraParams"):
        return None
    exposure_table_check.check(session, data)
    return data


def _switches(data: dict, camera: str) -> list[dict]:
    cam_id = 1 if camera == "wide" else 0
    return [
        a for a in (data.get("autoParams") or [])
        if isinstance(a, dict) and a.get("cameraId") == cam_id and isinstance(a.get("techId"), int)
        and a.get("modeId", ASTRO_MODE_ID) == ASTRO_MODE_ID
    ]


def auto_state(data: dict, camera: str) -> bool | None:
    """True / False, or None when this Dwarf has no Auto switch for the camera."""
    switches = _switches(data, camera)
    return any(a.get("isAuto") is True for a in switches) if switches else None


def set_auto(session, camera: str, on: bool, data: dict | None = None) -> bool:
    """Turns the switch on or off; True once the Dwarf reports it. Blocking, to
    be called with the command slot held."""
    data = data or read_astro_settings(session)
    client = session.client_instance
    if data is None or auto_state(data, camera) is None or not client or not getattr(client, "task", None):
        return False
    for switch in _switches(data, camera):
        if (switch.get("isAuto") is True) == on:
            continue
        message = param.ReqSetAutoParam(
            camera_type=switch["cameraId"], shooting_tech=switch["techId"], is_auto=on
        )
        try:
            asyncio.run_coroutine_threadsafe(
                _send_socket(session, message, _CMD_SET_AUTO_PARAMS, 0, protocol.MODULE_CAMERA_PARAMS),
                client.task.get_loop(),
            ).result(timeout=10)
        except Exception as e:
            log.warning(f"[{session.dwarf_uid}] Auto {camera}: not sent: {e}")
            return False
        finally:
            client.command = None
    for _ in range(_CHECKS):
        time.sleep(_CHECK_EVERY_S)
        after = read_astro_settings(session)
        if after is not None and all((a.get("isAuto") is True) == on for a in _switches(after, camera)):
            return True
    log.warning(f"[{session.dwarf_uid}] Auto {camera}: the Dwarf still doesn't report {'on' if on else 'off'}")
    return False


def turn_off_for_program(session, camera: str) -> None:
    """Before a program sets its exposure and gain: with Auto left on (from the
    official app or the Dwarf page) the Dwarf would shoot its own. Never
    raises: when it can't be read or changed, the program goes on as before."""
    try:
        if session is None:
            return
        data = read_astro_settings(session)
        if data is not None and auto_state(data, camera):
            if set_auto(session, camera, False, data):
                log.notice(f"Auto exposure and gain ({camera}) turned off: the program's values are used")
            else:
                log.warning(f"Auto exposure and gain ({camera}) is still on: the Dwarf may not use the program's values")
    except Exception as e:
        log.warning(f"Auto exposure and gain ({camera}): {e}")
