"""Compares the exposures the Dwarf announces with dwarf_python_api's tables.

An exposure is sent as an index, not as a duration, and the index comes from
the tables of dwarf_python_api: a firmware that changes them (a higher
maximum, other indexes) isn't followed by itself, unlike the gain, sent as its
value within the range the Dwarf gives. So it is said in the log, once per
connection (user-asked Jan 2027)."""
from __future__ import annotations

import time
from fractions import Fraction

import dwarf_python_api.lib.my_logger as log
from dwarf_python_api.get_config_data import config_to_dwarf_id_str

_MODELS = {"2": "Dwarf II", "3": "Dwarf 3", "5": "Dwarf Mini"}
_STACKING = 2   # techId of the range of the astro captures
_SHOWN = 8      # values listed in a message, at most

_checked_at: dict[str, float] = {}


def _seconds(name) -> float | None:
    try:
        return float(Fraction(str(name).strip()))
    except (ValueError, ZeroDivisionError):
        return None


def _same(a, b) -> bool:
    """"1" and "1.0", "1/4" and "0.25" are the same exposure."""
    x, y = _seconds(a), _seconds(b)
    return str(a) == str(b) if x is None or y is None else abs(x - y) <= 0.01 * max(x, y)


def _listed(items: list[str]) -> str:
    return ", ".join(items[:_SHOWN]) + (f" and {len(items) - _SHOWN} more" if len(items) > _SHOWN else "")


def compare(exposure: dict, table: list[dict]) -> tuple[list[str], str | None]:
    """(the differences, in words; the longest exposure the Dwarf announces) of
    one camera. exposure: the "exp" of its specialParams; table: [{"index",
    "name"}]. ([], None) when the Dwarf doesn't list its exposures."""
    dwarf = {
        v["value"]: str(v["name"]) for v in exposure.get("values") or []
        if isinstance(v, dict) and isinstance(v.get("value"), int) and v.get("name")
    }
    if not dwarf or not table:
        return [], None
    # The list is the camera's, the range what the astro captures accept of it
    limits = next((r for r in exposure.get("range") or [] if isinstance(r, dict) and r.get("techId") == _STACKING), {})
    low, high = limits.get("minValue"), limits.get("maxValue")
    accepted = {
        i: n for i, n in dwarf.items()
        if (not isinstance(low, int) or i >= low) and (not isinstance(high, int) or i <= high)
    } or dwarf
    ours = {v["index"]: str(v["name"]) for v in table}
    top = max(accepted)

    differences = []
    renamed = [f"{i}: {n} s, {ours[i]} s in the table" for i, n in sorted(accepted.items())
               if i in ours and not _same(n, ours[i])]
    if renamed:
        differences.append(f"other durations for the same index ({_listed(renamed)})")
    unknown = [f"{n} s (index {i})" for i, n in sorted(accepted.items(), reverse=True) if i not in ours]
    if unknown:
        differences.append(f"exposures missing from the table ({_listed(unknown)})")
    # Above the maximum only: the table also holds short exposures of the other modes
    refused = [f"{n} s (index {i})" for i, n in sorted(ours.items()) if i > top]
    if refused:
        differences.append(f"exposures of the table above the Dwarf's maximum of {accepted[top]} s ({_listed(refused)})")
    return differences, accepted[top]


def check(session, data: dict) -> None:
    """data: the astro settings just read (auto_params.read_astro_settings()).
    Writes in the log, once per connection. Never raises."""
    from components import connection_health
    from components.camera_settings import _exposure_table

    try:
        uid = session.dwarf_uid
        if uid in _checked_at and not connection_health.connected_since(uid, _checked_at[uid]):
            return
        dwarf_type = config_to_dwarf_id_str(session.config.dwarf_model_id) or "2"
        longest = []
        for cam_id, camera in ((0, "tele"), (1, "wide")):
            cam = next((c for c in data.get("cameraParams") or [] if c.get("cameraId") == cam_id), {})
            exposure = (cam.get("specialParams") or {}).get("exp") or {}
            differences, top = compare(exposure, _exposure_table(camera, dwarf_type).values)
            if top is None:
                continue
            _checked_at[uid] = time.monotonic()
            if differences:
                log.warning(
                    f"[{uid}] The exposures of this Dwarf differ from the table of dwarf_python_api "
                    f"({_MODELS.get(dwarf_type, dwarf_type)}, {camera}, astro mode): {'; '.join(differences)}. "
                    "Exposures are sent by index: the firmware may have changed, the table is to be updated."
                )
            else:
                longest.append(f"{camera} up to {top} s")
        if longest:
            log.notice(f"[{uid}] Exposures of the Dwarf as in the table of dwarf_python_api (astro mode): {', '.join(longest)}")
    except Exception as e:
        log.warning(f"Exposures of the Dwarf not compared: {e}")
