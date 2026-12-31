
"""Shared offline astronomical altitude visualization."""

from __future__ import annotations

import math

from datetime import timedelta, timezone
from html import escape
from zoneinfo import ZoneInfo

from nicegui import ui

from components.astronomy_visibility import (
    altitude,
    azimuth,
    validate_site,
    MIN_ALTITUDE,
    STEP_MINUTES,
    SUN_LIMIT,
)

from components.astronomy_moon import moon_state
from components.i18n import t

from spot_registry import horizon_at


LABELS = {
    "en": {
        "title": "Astronomical altitude",
        "object": "Object altitude",
        "moon": "Moon altitude",
        "minimum": "Minimum capture altitude",
        "optimal": "Optimal capture window",
        "maximum": "Maximum object altitude",
        "peak_time": "Time of maximum altitude",
        "details": "Astronomical details",
        "error": "Altitude chart unavailable",
        "moon_error": "Moon altitude unavailable",
        "estimate": "Approximate calculations; not a weather forecast.",
        "range": "Visibility window",
        "darkness": "Astronomical darkness",
        "sampling": "Sampling interval",
        "minutes": "minutes",
    },
    "nl": {
        "title": "Astronomische hoogte",
        "object": "Objecthoogte",
        "moon": "Maanhoogte",
        "minimum": "Minimale opnamehoogte",
        "optimal": "Optimale opnameperiode",
        "maximum": "Maximale objecthoogte",
        "peak_time": "Tijdstip maximale hoogte",
        "details": "Astronomische details",
        "error": "Hoogtegrafiek niet beschikbaar",
        "moon_error": "Maanhoogte niet beschikbaar",
        "estimate": "Benaderende berekeningen; geen weersvoorspelling.",
        "range": "Zichtbaarheidstijdslot",
        "darkness": "Astronomische duisternis",
        "sampling": "Meetinterval",
        "minutes": "minuten",
    },
    "fr": {
        "title": "Altitude astronomique",
        "object": "Altitude de l'objet",
        "moon": "Altitude lunaire",
        "minimum": "Altitude minimale de capture",
        "optimal": "Créneau optimal",
        "maximum": "Altitude maximale de l'objet",
        "peak_time": "Heure de l'altitude maximale",
        "details": "Détails astronomiques",
        "error": "Graphique indisponible",
        "moon_error": "Altitude lunaire indisponible",
        "estimate": "Calculs approximatifs, sans prévision météorologique.",
        "range": "Créneau de visibilité",
        "darkness": "Obscurité astronomique",
        "sampling": "Intervalle de mesure",
        "minutes": "minutes",
    },
}


def chart_text(language, key):
    return LABELS.get(language, LABELS["en"])[key]


def build_altitude_profile(
    ra, dec, latitude, longitude, start, end,
    *, step_minutes=STEP_MINUTES, horizon=None,
):
    latitude, longitude = validate_site(latitude, longitude)

    ra = float(ra)
    dec = float(dec)

    if not math.isfinite(ra) or not 0 <= ra < 24:
        raise ValueError("Invalid RA")

    if not math.isfinite(dec) or not -90 <= dec <= 90:
        raise ValueError("Invalid Dec")

    if start.utcoffset() is None or end.utcoffset() is None:
        raise ValueError("Timezone-aware datetimes required")

    start = start.astimezone(timezone.utc)
    end = end.astimezone(timezone.utc)

    if not timedelta(0) < end - start <= timedelta(hours=48):
        raise ValueError("Invalid observation window")

    if not 1 <= step_minutes <= 60:
        raise ValueError("Invalid sampling interval")

    moments = []
    current = start
    step = timedelta(minutes=step_minutes)

    while current < end:
        moments.append(current)
        current += step

    moments.append(end)

    samples = []

    for moment in moments:
        object_altitude = altitude(
            ra, dec, latitude, longitude, moment,
        )

        lunar_altitude = None

        try:
            lunar_altitude = moon_state(
                moment, latitude, longitude,
            )["altitude"]

            if not math.isfinite(lunar_altitude):
                lunar_altitude = None

        except (ValueError, TypeError, KeyError, OverflowError):
            lunar_altitude = None

        samples.append({
            "time": moment,
            "object": object_altitude,
            "moon": lunar_altitude,
            "horizon": horizon_at(horizon, azimuth(
                ra, dec, latitude, longitude, moment,
            )) if horizon else None,
        })

    return {
        "start": start,
        "end": end,
        "samples": samples,
        "peak": max(samples, key=lambda item: item["object"]),
        "moon_available": all(
            item["moon"] is not None for item in samples
        ),
    }


def clip_optimal_window(profile, optimal):
    if not optimal:
        return None

    start = max(profile["start"], optimal["start"])
    end = min(profile["end"], optimal["end"])

    return (start, end) if end > start else None


def altitude_svg(
    profile, optimal, timezone_name, language="en",
    *, show_moon=True, show_optimal=True, min_altitude=MIN_ALTITUDE,
):
    zone = ZoneInfo(timezone_name)

    start = profile["start"]
    end = profile["end"]
    samples = profile["samples"]

    duration = (end - start).total_seconds()

    if duration <= 0:
        raise ValueError("Invalid chart duration")

    left, right = 44, 624
    top, bottom = 24, 242

    width = right - left
    height = bottom - top

    def x(moment):
        return left + (moment - start).total_seconds() / duration * width

    def y(value):
        return bottom - (value + 90) / 180 * height

    title = escape(chart_text(language, "title"), quote=True)

    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" '
        'viewBox="0 0 640 282" role="img" '
        f'aria-label="{title}">',

        f'<rect x="{left}" y="{top}" width="{width}" '
        f'height="{height}" rx="5" class="ads-chart-plot"/>',
    ]

    if show_optimal:
        clipped = clip_optimal_window(profile, optimal)

        if clipped:
            first, last = clipped

            parts.append(
                f'<rect x="{x(first):.2f}" y="{top}" '
                f'width="{x(last)-x(first):.2f}" '
                f'height="{height}" class="ads-chart-optimal-zone"/>'
            )

    for value in sorted({-90, -60, -30, 0, min_altitude, 60, 90}):
        py = y(value)

        css = (
            "ads-chart-threshold" if value == min_altitude
            else "ads-chart-horizon" if value == 0
            else "ads-chart-grid"
        )

        parts.append(
            f'<line x1="{left}" x2="{right}" '
            f'y1="{py:.2f}" y2="{py:.2f}" class="{css}"/>'
        )

        parts.append(
            f'<text x="{left-8}" y="{py+4:.2f}" '
            'text-anchor="end" class="ads-chart-axis">'
            f'{value:g}&#176;</text>'
        )

    def add_curve(group, key, css):
        if len(group) < 2:
            return

        points = " ".join(
            f'{x(item["time"]):.2f},{y(item[key]):.2f}'
            for item in group
        )

        parts.append(
            f'<polyline points="{points}" '
            f'class="{css}" fill="none"/>'
        )

    if samples[0]["horizon"] is not None:
        # the trees and roofs in the target's direction
        outline = " ".join(
            f'{x(item["time"]):.2f},{y(item["horizon"]):.2f}'
            for item in samples
        )
        parts.append(
            f'<polygon points="{left},{bottom} {outline} {right},{bottom}" '
            'class="ads-chart-spot-horizon"/>'
        )

    add_curve(samples, "object", "ads-chart-object-line")

    if show_moon:
        group = []

        for item in samples:
            if item["moon"] is None:
                add_curve(group, "moon", "ads-chart-moon-line")
                group = []
            else:
                group.append(item)

        add_curve(group, "moon", "ads-chart-moon-line")

    peak = profile["peak"]

    px = x(peak["time"])
    py = y(peak["object"])

    parts.append(
        f'<circle cx="{px:.2f}" cy="{py:.2f}" r="4" '
        'class="ads-chart-peak"/>'
    )

    label_x = max(left + 22, min(right - 22, px))
    label_y = max(top + 12, py - 10)

    parts.append(
        f'<text x="{label_x:.2f}" y="{label_y:.2f}" '
        'text-anchor="middle" class="ads-chart-peak-label">'
        f'{peak["object"]:.0f}&#176;</text>'
    )

    for index in range(5):
        moment = start + (end - start) * (index / 4)
        local = moment.astimezone(zone)

        anchor = (
            "start" if index == 0
            else "end" if index == 4
            else "middle"
        )

        px = x(moment)

        parts.append(
            f'<text x="{px:.2f}" y="260" '
            f'text-anchor="{anchor}" class="ads-chart-axis">'
            + escape(local.strftime("%H:%M"))
            + '</text>'
        )

        parts.append(
            f'<text x="{px:.2f}" y="274" '
            f'text-anchor="{anchor}" class="ads-chart-date-axis">'
            + escape(local.strftime("%d/%m"))
            + '</text>'
        )

    parts.append("</svg>")

    return "".join(parts)


def render_altitude_chart(
    *, ra, dec, latitude, longitude, window,
    optimal=None, timezone_name, language="en", min_altitude=MIN_ALTITUDE,
    spot=None, horizon=None,
):
    if not window:
        return

    labels = LABELS.get(language, LABELS["en"])

    with ui.element("div").classes("ads-astronomy-chart w-full"):
        ui.label(labels["title"]).classes("ads-chart-title")

        try:
            zone = ZoneInfo(timezone_name)

            profile = build_altitude_profile(
                ra, dec, latitude, longitude,
                window["start"], window["end"],
                horizon=horizon,
            )

        except (ValueError, TypeError, KeyError, OverflowError):
            ui.label(labels["error"]).classes("ads-chart-error")
            return

        first = profile["start"].astimezone(zone)
        last = profile["end"].astimezone(zone)

        ui.label(
            labels["range"] + ": "
            + first.strftime("%d/%m/%Y %H:%M %Z")
            + " - "
            + last.strftime("%d/%m/%Y %H:%M %Z")
        ).classes("ads-chart-caption")

        toggles = {"moon": True, "optimal": True}

        graph = ui.html(
            altitude_svg(profile, optimal, timezone_name, language, min_altitude=min_altitude),
            sanitize=False,
        ).classes("ads-chart-svg w-full")

        def change_option(key, value):
            toggles[key] = bool(value)

            graph.set_content(
                altitude_svg(
                    profile, optimal, timezone_name, language,
                    show_moon=toggles["moon"],
                    show_optimal=toggles["optimal"],
                    min_altitude=min_altitude,
                )
            )

        with ui.row().classes("ads-chart-legend w-full"):
            for key, css in (
                ("object", "is-object"),
                ("minimum", "is-minimum"),
            ):
                with ui.row().classes("ads-chart-legend-item"):
                    ui.element("span").classes(
                        "ads-chart-swatch " + css
                    )

                    text = labels[key]

                    if key == "minimum":
                        text += f": {min_altitude:g} deg"

                    ui.label(text)

            if horizon:
                with ui.row().classes("ads-chart-legend-item"):
                    ui.element("span").classes(
                        "ads-chart-swatch is-spot-horizon"
                    )
                    ui.label(t("planner_horizon", name=spot or ""))

        with ui.row().classes("ads-chart-controls w-full"):
            if any(item["moon"] is not None for item in profile["samples"]):
                ui.checkbox(
                    labels["moon"],
                    value=True,
                    on_change=lambda event:
                        change_option("moon", event.value),
                ).props("dense").classes("ads-chart-moon-control")

            if not profile["moon_available"]:
                ui.label(
                    labels["moon_error"]
                ).classes("ads-chart-caption")

            if optimal:
                ui.checkbox(
                    labels["optimal"],
                    value=True,
                    on_change=lambda event:
                        change_option("optimal", event.value),
                ).props("dense").classes("ads-chart-optimal-control")

        peak = profile["peak"]

        with ui.element("div").classes("ads-chart-metrics"):
            with ui.column().classes("ads-chart-metric-cell"):
                ui.label(labels["maximum"]).classes("ads-chart-caption")

                ui.label(
                    f'{peak["object"]:.1f} deg'
                ).classes("ads-chart-metric-value")

            with ui.column().classes("ads-chart-metric-cell"):
                ui.label(labels["peak_time"]).classes("ads-chart-caption")

                ui.label(
                    peak["time"].astimezone(zone).strftime("%d/%m %H:%M %Z")
                ).classes("ads-chart-metric-value")

        ui.label(
            f'{labels["darkness"]}: Sun <= {SUN_LIMIT:g} deg'
            f' | {labels["sampling"]}: '
            f'{STEP_MINUTES} {labels["minutes"]}'
        ).classes("ads-chart-caption")

        ui.label(labels["estimate"]).classes("ads-chart-caption")
