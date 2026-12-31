"""Reusable telemetry icons for all ADS themes."""
from __future__ import annotations

from nicegui import ui


_PATHS = {
    "battery": (
        '<rect x="2" y="7" width="18" height="10" rx="2"/>'
        '<path d="M22 10v4"/>'
        '<path class="ads-battery-bars" '
        'd="M6 10v4 M10 10v4 M14 10v4"/>'
        '<path class="ads-battery-bolt" '
        'd="M13 2L7 13h5l-1 9 7-13h-5l1-7Z" '
        'transform="translate(-1.5 0)"/>'
    ),
    "temperature": (
        '<path d="M9 14V5a3 3 0 0 1 6 0v9a5 5 0 1 1-6 0Z"/>'
        '<path d="M12 9v8"/>'
    ),
    "storage": (
        '<rect x="3" y="4" width="18" height="16" rx="3"/>'
        '<path d="M3 12h18"/>'
        '<path d="M7 16h.01 M11 16h.01"/>'
    ),
}

_MATERIAL = {
    "battery": "battery_full",
    "temperature": "thermostat",
    "storage": "sd_card",
}


def _svg(kind: str) -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" '
        'viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round" '
        'aria-hidden="true">'
        + _PATHS[kind] + '</svg>'
    )


class TelemetryIcon:
    """One logical icon with theme-selectable presentation."""

    def __init__(self, kind: str, classes: str = ""):
        self.kind = kind
        self._charging = False
        self.element = ui.element("span").classes(
            f"ads-telemetry-icon ads-telemetry-{kind}"
        )
        with self.element:
            self.material = ui.icon(_MATERIAL[kind]).classes(
                "ads-telemetry-material"
            )
            self.vector = ui.html(
                _svg(kind), sanitize=False
            ).classes("ads-telemetry-vector")

        self.classes(classes)

    def classes(self, add=None, *, remove=None, replace=None):
        if replace is not None:
            persistent = (
                f"ads-telemetry-icon ads-telemetry-{self.kind}"
            )
            if self._charging:
                persistent += " is-charging"
            self.element.classes(
                replace=f"{persistent} {replace}"
            )
        else:
            self.element.classes(add=add, remove=remove)
        return self

    def props(self, props: str):
        self.material.props(props)
        if self.kind == "battery" and props.startswith("name="):
            self.set_charging(
                props == "name=battery_charging_full"
            )
        return self

    def set_charging(self, charging: bool):
        charging = bool(charging)
        if charging != self._charging:
            self._charging = charging
            self.element.classes(
                add="is-charging" if charging else None,
                remove=None if charging else "is-charging",
            )
        self.material.props(
            "name=battery_charging_full"
            if charging else "name=battery_full"
        )
        return self
